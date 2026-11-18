"""XRD scans, points and the phase library (Phase 11, schema v11): CRUD over ``xrd_scans`` / ``xrd_points`` / ``xrd_references``.

UI-independent. A scan belongs to a batch / sample (free text, like the experiments' batch) and needs no electrochemistry; the
experiment link, the potential and the timestamp are optional. The stored points are never modified: processing parameters live
in ``xrd_scans.processing_json`` and results are derived on read. Invalid requests raise :class:`XrdStoreError` with a message
fit for the user (no silent failures).
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.xrd import XRD_PARSER_VERSION
from kabal.core.xrd.model import GEOMETRIES, SCAN_TYPES, ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.core.xrd.versions import XRD_PROCESSING_VERSION, PatternVersion, next_version_id
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

NAME_MAX_LEN = 200
#: ``filename`` = read from the file name and not yet confirmed by the user (shown amber); ``user`` = typed or confirmed
POTENTIAL_SOURCES = ("user", "cycling", "filename")


@dataclass(frozen=True)
class FilenameChange:
    """One proposed change of a scan's metadata from re-reading its file name with the current parser.

    ``field`` is ``batch`` | ``cell`` | ``potential`` | ``composition`` | ``state`` | ``cycle``; ``locked`` = the stored value was typed or confirmed by the user, so the change is
    only a suggestion (never applied unless the user ticks it).
    """

    scan_id: str
    scan_name: str
    field: str
    current: str | float | None
    proposed: str | float | None
    locked: bool
    #: where a value comes from (always the file name now; kept for stored records of the older "suggested" batches)
    kind: str = "filename"

    @property
    def label(self) -> str:
        def show(v: Any) -> str:
            return "(none)" if v is None else (f"{v:+.3f} V" if self.field == "potential" else str(v))

        return (
            f"{self.scan_name}: {self.field} {show(self.current)} → {show(self.proposed)}"
            + (" · confirmed value" if self.locked else "")
        )


class XrdStoreError(ValueError):
    """An XRD request that cannot be honoured (message for the user)."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class XrdScan:
    """One ``xrd_scans`` row."""

    scan_id: str
    name: str
    batch: str | None
    sample_name: str | None
    scan_type: str
    experiment_id: str | None
    potential_V: float | None
    potential_source: str | None
    reference_electrode: str | None
    acquired_at: str | None
    source_filename: str | None
    file_hash: str | None
    file_format: str | None
    parser_version: str | None
    radiation: str | None
    wavelength_ka1_A: float | None
    wavelength_ka2_A: float | None
    ka2_ka1_ratio: float | None
    wavelength_source: str
    ratio_source: str | None
    two_theta_min: float | None
    two_theta_max: float | None
    step_deg: float | None
    time_per_step_s: float | None
    geometry: str | None
    n_points: int
    notes: str | None
    meta: dict[str, Any]
    processing_json: str | None
    created_at: str
    updated_at: str
    composition: str | None = None

    @property
    def cycle(self) -> int:
        """The cycle the scan was taken in (``meta["cycle"]``; 1 when none is stored)."""
        try:
            return max(1, int(self.meta.get("cycle") or 1))
        except (TypeError, ValueError):
            return 1

    @property
    def wavelength(self) -> Wavelength:
        return Wavelength(
            self.wavelength_ka1_A,
            self.wavelength_ka2_A,
            self.ka2_ka1_ratio,
            self.wavelength_source,
            self.ratio_source or "none",
        )

    @property
    def processing(self) -> ProcessingParams:
        return ProcessingParams.from_json(self.processing_json)

    @property
    def has_wavelength(self) -> bool:
        return self.wavelength.known

    @property
    def label(self) -> str:
        return self.name

    @property
    def unconfirmed_tokens(self) -> dict[str, Any]:
        """Values read from the file name that the user has not confirmed yet (``{"batch": "B22", "potential": 2.4, ...}``)."""
        tokens = self.meta.get("filename_tokens") or {}
        return {k: v.get("value") for k, v in tokens.items() if isinstance(v, dict) and not v.get("confirmed", True)}


_COLUMNS = [
    "scan_id", "name", "batch", "sample_name", "scan_type", "experiment_id", "potential_V", "potential_source",
    "reference_electrode", "acquired_at", "source_filename", "file_hash", "file_format", "parser_version", "radiation",
    "wavelength_ka1_A", "wavelength_ka2_A", "ka2_ka1_ratio", "wavelength_source", "ratio_source", "two_theta_min",
    "two_theta_max", "step_deg", "time_per_step_s", "geometry", "n_points", "notes", "meta_json", "processing_json",
    "created_at", "updated_at", "composition",
]  # fmt: skip
_SELECT = ", ".join(_COLUMNS)

#: Fields a caller may change with :meth:`XrdStore.update_scan`.
EDITABLE_FIELDS = {
    "name", "batch", "sample_name", "scan_type", "experiment_id", "potential_V", "potential_source", "reference_electrode",
    "acquired_at", "geometry", "time_per_step_s", "notes", "composition",
}  # fmt: skip


def _row_to_scan(row: tuple[Any, ...]) -> XrdScan:
    d = dict(zip(_COLUMNS, row, strict=True))
    meta_json = d.pop("meta_json")
    try:
        meta = json.loads(meta_json) if meta_json else {}
    except ValueError:
        meta = {}
    d["n_points"] = int(d["n_points"])
    return XrdScan(meta=meta if isinstance(meta, dict) else {}, **d)


@dataclass(frozen=True)
class XrdReference:
    ref_id: str
    name: str
    source: str  # cif | peaklist
    source_filename: str | None
    file_hash: str | None
    content: str
    created_at: str


class XrdStore:
    """CRUD of XRD scans, their points and the phase library on top of a :class:`CatalogManager` connection."""

    def __init__(self, catalog: CatalogManager) -> None:
        self.catalog = catalog

    @property
    def _con(self) -> Any:
        return self.catalog.con

    def _tx(self, fn: Any) -> Any:
        con = self._con
        with self.catalog.lock:
            con.execute("BEGIN TRANSACTION")
            try:
                result = fn()
                con.execute("COMMIT")
                return result
            except Exception:
                try:
                    con.execute("ROLLBACK")
                except Exception:
                    logger.exception("Rollback of an XRD change failed")
                raise

    # ------------------------------------------------------------------- project settings: reference peak and peak windows (2026-11-17)

    def _meta(self, key: str) -> str | None:
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = ?", [key]).fetchone()
        return str(row[0]) if row and row[0] else None

    def _set_meta(self, key: str, value: str | None) -> None:
        with self.catalog.lock:
            if value is None:
                self._con.execute("DELETE FROM app_meta WHERE key = ?", [key])
            else:
                self._con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", [key, value])

    def _default_wavelength_A(self) -> float:
        """The wavelength used to migrate a window stored in 2θ: the first scan that has one, else Cu Kα1."""
        from kabal.core.xrd.geometry import DEFAULT_WAVELENGTH_A

        for scan in self.list_scans():
            if scan.has_wavelength and scan.wavelength.ka1:
                return float(scan.wavelength.ka1)
        return DEFAULT_WAVELENGTH_A

    def _migrate_windows_to_q(self) -> None:
        """One-off, idempotent (2026-11-18): windows stored in degrees 2θ (``xrd_reference_window``, ``xrd_peak_windows``) become Q
        windows (``*_q``) with the first known wavelength of the project (Cu Kα1 when none), then the old keys are removed."""
        import json

        from kabal.core.xrd.geometry import window_to_q
        from kabal.core.xrd.windows import parse_windows, windows_text, windows_to_q

        old_ref, old_wins = self._meta("xrd_reference_window"), self._meta("xrd_peak_windows")
        if old_ref is None and old_wins is None:
            return
        lam = self._default_wavelength_A()
        if old_ref is not None:
            try:
                lo, hi = (float(v) for v in json.loads(old_ref))
                if self._meta("xrd_reference_window_q") is None:
                    q = window_to_q(lo, hi, "2theta", lam)
                    self._set_meta("xrd_reference_window_q", json.dumps([round(q[0], 7), round(q[1], 7)]))
                    logger.info("XRD reference window %.3f–%.3f° 2θ migrated to Q with λ = %.5f Å", lo, hi, lam)
            except (TypeError, ValueError):
                logger.warning("The stored XRD reference window %r could not be migrated to Q; dropped", old_ref)
            self._set_meta("xrd_reference_window", None)
        if old_wins is not None:
            try:
                if self._meta("xrd_peak_windows_q") is None:
                    self._set_meta("xrd_peak_windows_q", windows_text(windows_to_q(parse_windows(old_wins), "2theta", lam)) or None)
                    logger.info("XRD peak windows migrated from 2θ to Q with λ = %.5f Å", lam)
            except ValueError:
                logger.warning("The stored XRD peak windows could not be migrated to Q; dropped")
            self._set_meta("xrd_peak_windows", None)

    def reference_window_q(self) -> tuple[float, float] | None:
        """The window of the "Reference peak (area)" normalisation in Q (Å⁻¹), a project setting, or ``None``. Stored in Q so that
        it means the same reflection whatever the radiation of a scan; each scan converts it with its own wavelength."""
        import json

        self._migrate_windows_to_q()
        raw = self._meta("xrd_reference_window_q")
        try:
            lo, hi = (float(v) for v in json.loads(raw)) if raw else (None, None)
        except (TypeError, ValueError):
            return None
        return (lo, hi) if (lo is not None and hi is not None and hi > lo) else None

    def set_reference_window_q(self, lo: float | None, hi: float | None) -> tuple[float, float] | None:
        """Store the reference window in Q (``None`` clears it); validated: two finite values with 0 < from < to."""
        import json
        import math

        self._migrate_windows_to_q()
        if lo is None or hi is None:
            self._set_meta("xrd_reference_window_q", None)
            return None
        if not (math.isfinite(lo) and math.isfinite(hi) and 0 < lo < hi < 40):
            raise XrdStoreError("The reference window needs two values with from < to.")
        self._set_meta("xrd_reference_window_q", json.dumps([round(float(lo), 7), round(float(hi), 7)]))
        logger.info("XRD reference window set to %.4f–%.4f Å⁻¹ (Q)", lo, hi)
        return round(float(lo), 7), round(float(hi), 7)

    def peak_windows_q_text(self) -> str:
        """The project's named peak windows in Q (``name: from–to`` per line, Å⁻¹) for peak-window tracking."""
        self._migrate_windows_to_q()
        return self._meta("xrd_peak_windows_q") or ""

    def set_peak_windows_q_text(self, text: str) -> str:
        """Store the named windows given in Q (validated by ``core.xrd.windows.parse_windows``; raises ``XrdStoreError``)."""
        from kabal.core.xrd.windows import parse_windows, windows_text

        self._migrate_windows_to_q()
        try:
            clean = windows_text(parse_windows(text))
        except ValueError as exc:
            raise XrdStoreError(str(exc)) from exc
        self._set_meta("xrd_peak_windows_q", clean or None)
        return clean

    # ------------------------------------------------------------------------------------------------------- scans

    def _next_id(self) -> str:
        row = self._con.execute("SELECT value FROM app_meta WHERE key = 'next_xrd_seq'").fetchone()
        seq = 1
        if row and row[0]:
            try:
                seq = int(row[0])
            except ValueError:
                seq = 1
        top = self._con.execute("SELECT max(scan_id) FROM xrd_scans WHERE scan_id LIKE 'XRD-%'").fetchone()
        if top and top[0]:
            try:
                seq = max(seq, int(str(top[0]).split("-")[1]) + 1)
            except (ValueError, IndexError):
                pass
        self._con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('next_xrd_seq', ?)", [str(seq + 1)])
        return f"XRD-{seq:04d}"

    def add_scan(
        self,
        parsed: ParsedScan,
        *,
        name: str | None = None,
        batch: str | None = None,
        sample_name: str | None = None,
        scan_type: str = "ex-situ",
        experiment_id: str | None = None,
        potential_V: float | None = None,
        reference_electrode: str | None = None,
        wavelength: Wavelength | None = None,
        geometry: str | None = None,
        notes: str | None = None,
        composition: str | None = None,
        state: str | None = None,
        cycle: int | None = None,
    ) -> XrdScan:
        """Store a parsed scan with its points. ``wavelength`` (the user's choice) replaces what the file had.

        ``composition`` is free text, ``state`` is ``charged`` / ``discharged`` / ``pristine`` and ``cycle`` a positive integer (stored in
        the metadata; none = cycle 1). The caller flags the ones read from a file name in ``parsed.meta["filename_tokens"]``."""
        if scan_type not in SCAN_TYPES:
            raise XrdStoreError(f"Scan type must be one of {', '.join(SCAN_TYPES)}.")
        clean_name = " ".join((name or parsed.name or parsed.source_filename or "").split())
        if not clean_name:
            raise XrdStoreError("Enter a name for the scan.")
        if len(clean_name) > NAME_MAX_LEN:
            raise XrdStoreError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        if experiment_id and self.catalog.get_experiment(experiment_id) is None:
            raise XrdStoreError(f"Experiment {experiment_id} does not exist in this project.")
        wl = wavelength if wavelength is not None else parsed.wavelength
        geo = geometry or parsed.geometry or "unknown"
        if geo not in GEOMETRIES:
            raise XrdStoreError(f"Geometry must be one of {', '.join(GEOMETRIES)}.")
        n = parsed.n_points
        meta = dict(parsed.meta)
        if state and state != "unknown":
            from kabal.core.xrd.evolution import STATES

            if state not in STATES:
                raise XrdStoreError(f"Unknown state '{state}' (use one of {', '.join(STATES)}).")
            meta["state"] = state
        if cycle is not None:
            if int(cycle) < 1:
                raise XrdStoreError("The cycle must be 1 or higher.")
            meta["cycle"] = int(cycle)
        if parsed.comment:
            meta["comment"] = parsed.comment
        if parsed.warnings:
            meta["parser_warnings"] = list(parsed.warnings)
        tt = np.asarray(parsed.two_theta, dtype=float)
        frame = pd.DataFrame(
            {
                "scan_id": "",
                "point_index": np.arange(n, dtype=np.int32),
                "two_theta_deg": tt,
                "intensity": np.asarray(parsed.intensity, dtype=float),
                "esd": np.asarray(parsed.esd, dtype=float) if parsed.esd is not None else np.full(n, np.nan),
            }
        )

        def _do() -> str:
            scan_id = self._next_id()
            now = _now()
            self._con.execute(
                f"INSERT INTO xrd_scans ({_SELECT}) VALUES ({', '.join('?' * len(_COLUMNS))})",
                [
                    scan_id, clean_name, batch or None, sample_name or None, scan_type, experiment_id or None, potential_V,
                    "user" if potential_V is not None else None, reference_electrode or None, parsed.acquired_at,
                    parsed.source_filename or None, parsed.file_hash or None, parsed.format or None, XRD_PARSER_VERSION,
                    wl.radiation if wl.known else None, wl.ka1, wl.ka2, wl.ratio, wl.source if wl.known else "none",
                    wl.ratio_source if wl.ratio is not None else "none", float(tt.min()), float(tt.max()),
                    parsed.step, parsed.time_per_step_s, geo, n, notes or None, json.dumps(meta, default=str), None, now, now,
                    " ".join(composition.split()) if composition else None,
                ],
            )  # fmt: skip
            frame["scan_id"] = scan_id
            self._con.register("_xrd_points_in", frame)
            try:
                self._con.execute(
                    "INSERT INTO xrd_points SELECT scan_id, point_index, two_theta_deg, intensity, "
                    "CASE WHEN isnan(esd) THEN NULL ELSE esd END FROM _xrd_points_in ORDER BY point_index"
                )
            finally:
                self._con.unregister("_xrd_points_in")
            return scan_id

        scan_id = self._tx(_do)
        return self.get_scan(scan_id)  # type: ignore[return-value]

    def get_scan(self, scan_id: str) -> XrdScan | None:
        with self.catalog.lock:
            row = self._con.execute(f"SELECT {_SELECT} FROM xrd_scans WHERE scan_id = ?", [scan_id]).fetchone()
        return _row_to_scan(row) if row else None

    def require_scan(self, scan_id: str) -> XrdScan:
        scan = self.get_scan(scan_id)
        if scan is None:
            raise XrdStoreError(f"XRD scan {scan_id} no longer exists.")
        return scan

    def list_scans(
        self, batch: str | None = None, scan_type: str | None = None, experiment_id: str | None = None
    ) -> list[XrdScan]:
        """Scans in batch / name order; ``batch=""`` selects the scans without a batch."""
        where, params = [], []
        if batch is not None:
            where.append("coalesce(batch, '') = ?")
            params.append(batch)
        if scan_type:
            where.append("scan_type = ?")
            params.append(scan_type)
        if experiment_id:
            where.append("experiment_id = ?")
            params.append(experiment_id)
        sql = f"SELECT {_SELECT} FROM xrd_scans" + (" WHERE " + " AND ".join(where) if where else "")
        with self.catalog.lock:
            rows = self._con.execute(
                sql + " ORDER BY coalesce(batch, ''), coalesce(acquired_at, ''), name, scan_id", params
            ).fetchall()
        return [_row_to_scan(r) for r in rows]

    def find_by_hash(self, file_hash: str) -> list[XrdScan]:
        with self.catalog.lock:
            rows = self._con.execute(f"SELECT {_SELECT} FROM xrd_scans WHERE file_hash = ?", [file_hash]).fetchall()
        return [_row_to_scan(r) for r in rows]

    def get_points(self, scan_id: str) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
        """Full-resolution ``(two_theta, intensity, esd or None)`` of a scan."""
        with self.catalog.lock:
            rows = self._con.execute(
                "SELECT two_theta_deg, intensity, esd FROM xrd_points WHERE scan_id = ? ORDER BY point_index", [scan_id]
            ).fetchnumpy()
        if rows["two_theta_deg"].size == 0:
            raise XrdStoreError(f"XRD scan {scan_id} has no data points.")
        esd = rows["esd"]
        esd_arr = None if np.ma.is_masked(esd) and esd.mask.all() else np.ma.filled(esd.astype(float), np.nan)
        if esd_arr is not None and np.isnan(esd_arr).all():
            esd_arr = None
        return np.asarray(rows["two_theta_deg"], dtype=float), np.asarray(rows["intensity"], dtype=float), esd_arr

    def update_scan(self, scan_id: str, **fields: Any) -> XrdScan:
        """Change editable fields (see ``EDITABLE_FIELDS``); validated."""
        self.require_scan(scan_id)
        bad = set(fields) - EDITABLE_FIELDS
        if bad:
            raise XrdStoreError(f"These scan fields cannot be edited here: {', '.join(sorted(bad))}.")
        vals = dict(fields)
        if "name" in vals:
            vals["name"] = " ".join((vals["name"] or "").split())
            if not vals["name"]:
                raise XrdStoreError("Enter a name for the scan.")
            if len(vals["name"]) > NAME_MAX_LEN:
                raise XrdStoreError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        if "scan_type" in vals and vals["scan_type"] not in SCAN_TYPES:
            raise XrdStoreError(f"Scan type must be one of {', '.join(SCAN_TYPES)}.")
        if "geometry" in vals and vals["geometry"] not in GEOMETRIES:
            raise XrdStoreError(f"Geometry must be one of {', '.join(GEOMETRIES)}.")
        if vals.get("experiment_id") and self.catalog.get_experiment(vals["experiment_id"]) is None:
            raise XrdStoreError(f"Experiment {vals['experiment_id']} does not exist in this project.")
        if "potential_V" in vals:
            if vals["potential_V"] is not None and not np.isfinite(float(vals["potential_V"])):
                raise XrdStoreError("The potential must be a finite number of volts.")
            vals.setdefault("potential_source", "user" if vals["potential_V"] is not None else None)
        if vals.get("potential_source") not in (None, *POTENTIAL_SOURCES):
            raise XrdStoreError("The potential source must be 'user', 'cycling' or 'filename'.")
        if vals.get("acquired_at"):
            try:
                datetime.fromisoformat(vals["acquired_at"])
            except ValueError as e:
                raise XrdStoreError("The timestamp must look like 2026-10-05T15:49:00.") from e
        if "time_per_step_s" in vals and vals["time_per_step_s"] is not None:
            try:
                t = float(vals["time_per_step_s"])
            except (TypeError, ValueError) as e:
                raise XrdStoreError("The counting time must be a number of seconds per point.") from e
            if not np.isfinite(t) or t <= 0:
                raise XrdStoreError("The counting time must be a positive number of seconds per point.")
            vals["time_per_step_s"] = t
        if "composition" in vals:
            vals["composition"] = " ".join((vals["composition"] or "").split())
        for k in ("batch", "sample_name", "experiment_id", "reference_electrode", "notes", "acquired_at", "composition"):
            if k in vals and not vals[k]:
                vals[k] = None
        if not vals:
            return self.require_scan(scan_id)
        sets = ", ".join(f"{k} = ?" for k in vals)
        self._tx(
            lambda: self._con.execute(
                f"UPDATE xrd_scans SET {sets}, updated_at = ? WHERE scan_id = ?", [*vals.values(), _now(), scan_id]
            )
        )
        scan = self.require_scan(scan_id)
        if vals.get("composition"):
            self.catalog.learn_composition(vals["composition"])  # typed or assigned by the user
        for key, field_name in (("batch", "batch"), ("composition", "composition")):
            token = (scan.meta.get("filename_tokens") or {}).get(key)
            if vals.get(field_name) and isinstance(token, dict) and not token.get("confirmed", True):
                # a value typed or assigned by the user (the metadata field, Assign batch…) is manual from now on: "Re-read" never overwrites it
                meta = dict(scan.meta)
                meta["filename_tokens"] = {**meta["filename_tokens"], key: {**token, "value": vals[field_name], "confirmed": True}}
                self._write_meta(scan_id, meta)
                scan = self.require_scan(scan_id)
        return scan

    def confirm_filename_tokens(self, scan_id: str) -> XrdScan:
        """The user confirms the values read from the file name: they stop being amber (a filename potential becomes the user's)."""
        scan = self.require_scan(scan_id)
        meta = dict(scan.meta)
        tokens = {
            k: ({**v, "confirmed": True} if isinstance(v, dict) else v)
            for k, v in (meta.get("filename_tokens") or {}).items()
        }
        meta["filename_tokens"] = tokens
        self._tx(
            lambda: self._con.execute(
                "UPDATE xrd_scans SET meta_json = ?, updated_at = ? WHERE scan_id = ?",
                [json.dumps(meta, default=str), _now(), scan_id],
            )
        )
        if scan.composition:
            self.catalog.learn_composition(scan.composition)  # confirmed: its unknown parts are recognised next time
        if scan.potential_source == "filename":
            return self.update_scan(scan_id, potential_source="user")
        return self.require_scan(scan_id)

    def pending_batch(self, scan: XrdScan, existing: list[str] | None = None) -> tuple[str, str]:
        """``(batch, state)`` of a scan: ``manual`` (typed, assigned or confirmed), ``filename`` (a B<number> token, unconfirmed, amber) or ``none``."""
        from kabal.core.xrd.filename import batch_state

        token = (scan.meta.get("filename_tokens") or {}).get("batch")
        return batch_state(scan.batch, token, scan.source_filename, existing if existing is not None else self.catalog.batch_names())

    def confirm_batches(self, scan_ids: list[str]) -> int:
        """Confirm the batch of the scans that only have an amber one (read from the file name or suggested): it becomes the user's, so
        "Re-read filename metadata" never overwrites it. Scans with a manual batch or none to confirm are left alone. Returns how many."""
        existing = self.catalog.batch_names()
        n = 0
        for sid in scan_ids:
            scan = self.require_scan(sid)
            batch, state = self.pending_batch(scan, existing)
            if state != "filename":
                continue
            if not scan.batch:
                scan = self.update_scan(sid, batch=batch)
            if batch not in existing:
                existing.append(batch)  # the next scan of the same batch reuses this spelling instead of making a second one
            meta = dict(scan.meta)
            tokens = dict(meta.get("filename_tokens") or {})
            tokens["batch"] = {"value": batch, "confirmed": True, "kind": state}
            meta["filename_tokens"] = tokens
            self._write_meta(sid, meta)
            n += 1
        return n

    def filename_changes(self, scan_ids: list[str] | None = None) -> list[FilenameChange]:
        """Re-read the source file name of the scans (all when ``scan_ids`` is None) with the current parser and list what would change.

        Nothing is written. A change is ``locked`` when the stored value was typed or confirmed by the user. The batch comes only from a
        B<number> token (or from the user); the composition, state and cycle are read as described in ``core/filename_tokens.py``.
        """
        from kabal.core.filename_tokens import composition_key, match_composition
        from kabal.core.xrd.evolution import state_of
        from kabal.core.xrd.filename import parse_xrd_filename

        out: list[FilenameChange] = []
        existing = self.catalog.batch_names()
        compositions = self.composition_names()
        for scan in (self.require_scan(i) for i in scan_ids) if scan_ids is not None else self.list_scans():
            if not scan.source_filename:
                continue
            tok = parse_xrd_filename(scan.source_filename)
            flags = scan.meta.get("filename_tokens") or {}

            def pending(key: str, _flags: dict[str, Any] = flags) -> bool:
                f = _flags.get(key)
                return isinstance(f, dict) and not f.get("confirmed", True)

            # batch: a batch the user typed, assigned or confirmed is never touched; otherwise only a B<number> token proposes one
            if tok.batch and not (scan.batch and not pending("batch")):
                new_batch = tok.batch
                if new_batch not in existing:
                    existing.append(new_batch)
                if (scan.batch or "").casefold() != new_batch.casefold():
                    out.append(FilenameChange(scan.scan_id, scan.name, "batch", scan.batch, new_batch, False, "filename"))
            if tok.cell_id is not None and (scan.sample_name or "").casefold() != tok.cell_id.casefold():
                out.append(
                    FilenameChange(
                        scan.scan_id, scan.name, "cell", scan.sample_name, tok.cell_id,
                        locked=bool(scan.sample_name) and not pending("cell"),
                    )
                )  # fmt: skip
            cur_e, new_e = scan.potential_V, tok.potential_V
            differs = (new_e is not None and (cur_e is None or abs(cur_e - new_e) > 1e-9)) or (
                new_e is None and scan.potential_source == "filename"
            )
            if differs:
                out.append(
                    FilenameChange(
                        scan.scan_id,
                        scan.name,
                        "potential",
                        cur_e,
                        new_e,
                        locked=cur_e is not None and scan.potential_source in ("user", "cycling"),
                    )
                )
            if tok.composition:
                # an existing spelling of the same composition is reused instead of making a second one
                new_comp = match_composition(tok.composition, compositions) or tok.composition
                if new_comp not in compositions:
                    compositions.append(new_comp)
                if composition_key(scan.composition) != composition_key(new_comp):
                    out.append(
                        FilenameChange(
                            scan.scan_id, scan.name, "composition", scan.composition, new_comp,
                            locked=bool(scan.composition) and not pending("composition"),
                        )
                    )  # fmt: skip
            cur_state = state_of(scan.meta)
            if tok.state and cur_state != tok.state:
                out.append(
                    FilenameChange(
                        scan.scan_id, scan.name, "state", cur_state, tok.state,
                        locked=cur_state != "unknown" and not pending("state"),
                    )
                )  # fmt: skip
            if tok.cycle is not None and scan.cycle != tok.cycle:
                out.append(
                    FilenameChange(
                        scan.scan_id, scan.name, "cycle", scan.cycle, tok.cycle,
                        locked="cycle" in scan.meta and not pending("cycle"),
                    )
                )  # fmt: skip
        return out

    def composition_names(self) -> list[str]:
        """Every composition in the project (experiments and XRD scans), without duplicates, alphabetical."""
        return self.catalog.composition_names()

    def apply_filename_changes(self, changes: list[FilenameChange]) -> int:
        """Store the given changes as **unconfirmed** values read from the file name (amber until the user confirms them)."""
        applied = 0
        for ch in changes:
            self.require_scan(ch.scan_id)
            if ch.field == "batch":
                self.update_scan(ch.scan_id, batch=ch.proposed)
            elif ch.field == "cell":
                self.update_scan(ch.scan_id, sample_name=ch.proposed)
            elif ch.field == "composition":
                self.update_scan(ch.scan_id, composition=ch.proposed)
            elif ch.field == "state":
                self.set_scan_state([ch.scan_id], str(ch.proposed))
            elif ch.field == "cycle":
                meta = dict(self.require_scan(ch.scan_id).meta)
                meta["cycle"] = int(ch.proposed)  # type: ignore[arg-type]
                self._write_meta(ch.scan_id, meta)
            elif ch.field == "potential":
                self.update_scan(
                    ch.scan_id,
                    potential_V=ch.proposed,
                    potential_source="filename" if ch.proposed is not None else None,
                )
            else:
                raise XrdStoreError(f"Unknown file-name field {ch.field!r}.")
            if ch.proposed is not None:
                meta = dict(self.require_scan(ch.scan_id).meta)
                tokens = dict(meta.get("filename_tokens") or {})
                tokens[ch.field] = {"value": ch.proposed, "confirmed": False}
                if ch.field == "batch":
                    tokens[ch.field]["kind"] = ch.kind
                meta["filename_tokens"] = tokens
                self._write_meta(ch.scan_id, meta)
            applied += 1
        return applied

    def set_wavelength(self, scan_ids: list[str], wavelength: Wavelength) -> None:
        """Set the radiation of one or several scans (the source becomes 'user')."""
        if not wavelength.known:
            raise XrdStoreError("Choose a radiation or enter a wavelength.")
        for sid in scan_ids:
            self.require_scan(sid)
        ratio = wavelength.ratio
        if ratio is not None and not 0 <= ratio <= 1:
            raise XrdStoreError("The Kα2/Kα1 ratio must be between 0 and 1.")

        def _do() -> None:
            now = _now()
            for sid in scan_ids:
                self._con.execute(
                    "UPDATE xrd_scans SET radiation = ?, wavelength_ka1_A = ?, wavelength_ka2_A = ?, ka2_ka1_ratio = ?, "
                    "wavelength_source = 'user', ratio_source = ?, updated_at = ? WHERE scan_id = ?",
                    [
                        wavelength.radiation,
                        wavelength.ka1,
                        wavelength.ka2,
                        ratio,
                        "user" if ratio is not None else "none",
                        now,
                        sid,
                    ],
                )

        self._tx(_do)

    def clear_wavelength(self, scan_ids: list[str]) -> None:
        """Forget the wavelength of scans (the radiation becomes unknown: 2θ display only)."""
        for sid in scan_ids:
            self.require_scan(sid)

        def _do() -> None:
            now = _now()
            for sid in scan_ids:
                self._con.execute(
                    "UPDATE xrd_scans SET radiation = NULL, wavelength_ka1_A = NULL, wavelength_ka2_A = NULL, ka2_ka1_ratio = NULL, "
                    "wavelength_source = 'none', ratio_source = 'none', updated_at = ? WHERE scan_id = ?",
                    [now, sid],
                )

        self._tx(_do)

    def set_processing(self, scan_id: str, params: ProcessingParams) -> None:
        """Store processing parameters (validated; the stored points are untouched)."""
        self.require_scan(scan_id)
        params.validate()
        self._tx(
            lambda: self._con.execute(
                "UPDATE xrd_scans SET processing_json = ?, updated_at = ? WHERE scan_id = ?",
                [params.to_json(), _now(), scan_id],
            )
        )

    # ------------------------------------------------------------------------------------------------ electrochemical state

    def set_scan_state(self, scan_ids: list[str], state: str) -> int:
        """Set the electrochemical state (``charged`` / ``discharged`` / ``pristine`` / ``unknown``) of several scans at once.

        Stored in each scan's ``meta["state"]`` (``unknown`` removes it); the older ``leg`` key is dropped. Returns how many scans changed."""
        from kabal.core.xrd.evolution import STATES

        if state not in STATES:
            raise XrdStoreError(f"Unknown state '{state}' (use one of {', '.join(STATES)}).")
        n = 0
        for sid in scan_ids:
            scan = self.require_scan(sid)
            meta = dict(scan.meta)
            meta.pop("leg", None)
            if state == "unknown":
                meta.pop("state", None)
            else:
                meta["state"] = state
            tokens = dict(meta.get("filename_tokens") or {})
            flag = tokens.get("state")
            if isinstance(flag, dict) and not flag.get("confirmed", True):
                tokens["state"] = {**flag, "value": state, "confirmed": True}  # the user picked it: no longer a file-name suggestion
                meta["filename_tokens"] = tokens
            if meta != scan.meta:
                self._write_meta(sid, meta)
                n += 1
        return n

    def set_scan_cycle(self, scan_ids: list[str], cycle: int) -> int:
        """Set the cycle a scan was taken in (1 and up; stored in ``meta["cycle"]``, 1 is the default). Returns how many scans changed."""
        if int(cycle) < 1:
            raise XrdStoreError("The cycle must be 1 or higher.")
        n = 0
        for sid in scan_ids:
            scan = self.require_scan(sid)
            meta = dict(scan.meta)
            meta["cycle"] = int(cycle)
            tokens = dict(meta.get("filename_tokens") or {})
            flag = tokens.get("cycle")
            if isinstance(flag, dict) and not flag.get("confirmed", True):
                tokens["cycle"] = {**flag, "value": int(cycle), "confirmed": True}
                meta["filename_tokens"] = tokens
            if meta != scan.meta:
                self._write_meta(sid, meta)
                n += 1
        return n

    # ------------------------------------------------------------------------------------------------ pattern versions

    def _write_meta(self, scan_id: str, meta: dict[str, Any]) -> None:
        self._tx(
            lambda: self._con.execute(
                "UPDATE xrd_scans SET meta_json = ?, updated_at = ? WHERE scan_id = ?",
                [json.dumps(meta, default=str), _now(), scan_id],
            )
        )

    def list_versions(self, scan_id: str) -> list[PatternVersion]:
        """The saved processed patterns of a scan (recipe + metadata; the arrays are derived from the raw points on read)."""
        return [
            PatternVersion.from_dict(d)
            for d in (self.require_scan(scan_id).meta.get("pattern_versions") or [])
            if isinstance(d, dict) and "version_id" in d
        ]

    def get_version(self, scan_id: str, version_id: str) -> PatternVersion | None:
        return next((v for v in self.list_versions(scan_id) if v.version_id == version_id), None)

    def save_version(self, scan_id: str, name: str, processing: ProcessingParams, note: str = "") -> PatternVersion:
        """Save the processing as a named version of the scan. A name already used by the scan is refused (the user renames or deletes)."""
        from kabal import __version__

        scan = self.require_scan(scan_id)
        name = (name or "").strip()
        if not name:
            raise XrdStoreError("Give the processed pattern a name.")
        if len(name) > NAME_MAX_LEN:
            raise XrdStoreError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        processing.validate()
        existing = self.list_versions(scan_id)
        if any(v.name.casefold() == name.casefold() for v in existing):
            raise XrdStoreError(f"This scan already has a processed pattern called '{name}'.")
        bg = self.get_scan(processing.background_scan_id) if processing.background_scan_id else None
        ver = PatternVersion(
            next_version_id(existing), name, processing, _now(), scan.parser_version or "", XRD_PROCESSING_VERSION, __version__,
            bg.name if bg is not None else None, note,
        )  # fmt: skip
        meta = dict(scan.meta)
        meta["pattern_versions"] = [*(v.to_dict() for v in existing), ver.to_dict()]
        self._write_meta(scan_id, meta)
        return ver

    def rename_version(self, scan_id: str, version_id: str, name: str) -> None:
        name = (name or "").strip()
        if not name:
            raise XrdStoreError("Give the processed pattern a name.")
        scan = self.require_scan(scan_id)
        versions = self.list_versions(scan_id)
        if not any(v.version_id == version_id for v in versions):
            raise XrdStoreError("This processed pattern no longer exists.")
        if any(v.name.casefold() == name.casefold() and v.version_id != version_id for v in versions):
            raise XrdStoreError(f"This scan already has a processed pattern called '{name}'.")
        meta = dict(scan.meta)
        meta["pattern_versions"] = [
            {**v.to_dict(), "name": name} if v.version_id == version_id else v.to_dict() for v in versions
        ]
        self._write_meta(scan_id, meta)

    def delete_version(self, scan_id: str, version_id: str) -> bool:
        scan = self.require_scan(scan_id)
        versions = self.list_versions(scan_id)
        kept = [v for v in versions if v.version_id != version_id]
        if len(kept) == len(versions):
            return False
        meta = dict(scan.meta)
        meta["pattern_versions"] = [v.to_dict() for v in kept]
        self._write_meta(scan_id, meta)
        return True

    def delete_scan(self, scan_id: str) -> bool:
        """Delete a scan and its points; processing that used it as a holder background is cleared."""
        if self.get_scan(scan_id) is None:
            return False

        def _do() -> None:
            self._con.execute("DELETE FROM xrd_points WHERE scan_id = ?", [scan_id])
            self._con.execute("DELETE FROM xrd_scans WHERE scan_id = ?", [scan_id])
            for other in self.list_scans():
                prm = other.processing
                if prm.background_scan_id == scan_id:
                    from dataclasses import replace

                    self._con.execute(
                        "UPDATE xrd_scans SET processing_json = ?, updated_at = ? WHERE scan_id = ?",
                        [replace(prm, background_scan_id=None).to_json(), _now(), other.scan_id],
                    )
                vers = other.meta.get("pattern_versions") or []
                if any(
                    isinstance(v, dict)
                    and ProcessingParams.from_json(v.get("processing")).background_scan_id == scan_id
                    for v in vers
                ):
                    from dataclasses import replace as _replace

                    fixed = [
                        {**v, "processing": _replace(ProcessingParams.from_json(v.get("processing")), background_scan_id=None).to_json(), "background_name": None}
                        if ProcessingParams.from_json(v.get("processing")).background_scan_id == scan_id else v
                        for v in vers
                    ]  # fmt: skip
                    self._con.execute(
                        "UPDATE xrd_scans SET meta_json = ?, updated_at = ? WHERE scan_id = ?",
                        [json.dumps({**other.meta, "pattern_versions": fixed}, default=str), _now(), other.scan_id],
                    )

        self._tx(_do)
        return True

    def data_stamp(self, scan_id: str) -> str:
        """Hash of what the figures of a scan depend on in the data: file hash, parser version and a fingerprint of the points."""
        scan = self.require_scan(scan_id)
        with self.catalog.lock:
            n, s_tt, s_i, max_i = self._con.execute(
                "SELECT count(*), sum(two_theta_deg), sum(intensity), max(intensity) FROM xrd_points WHERE scan_id = ?",
                [scan_id],
            ).fetchone()
        raw = f"{scan.file_hash}|{scan.parser_version}|{n}|{s_tt:.9g}|{s_i:.9g}|{max_i:.9g}"
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    def meta_stamp(self, scan_id: str) -> str:
        """Hash of the metadata that changes computed numbers: wavelength(s) and ratio, plus the stored processing parameters."""
        scan = self.require_scan(scan_id)
        raw = f"{scan.wavelength_ka1_A}|{scan.wavelength_ka2_A}|{scan.ka2_ka1_ratio}|{scan.processing.digest()}"
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    # --------------------------------------------------------------------------------------------------- references

    def add_reference(
        self, name: str, source: str, content: str, source_filename: str | None = None, file_hash: str | None = None
    ) -> XrdReference:
        if source not in ("cif", "peaklist"):
            raise XrdStoreError("A reference is a 'cif' or a 'peaklist'.")
        clean = " ".join((name or "").split())
        if not clean:
            raise XrdStoreError("Enter a name for the reference phase.")
        if not content.strip():
            raise XrdStoreError("The reference is empty.")
        if any(r.name.casefold() == clean.casefold() for r in self.list_references()):
            raise XrdStoreError(f"A reference called '{clean}' already exists.")

        def _do() -> str:
            ref_id = f"REF-{secrets.token_hex(4)}"
            self._con.execute(
                "INSERT INTO xrd_references (ref_id, name, source, source_filename, file_hash, content, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [ref_id, clean, source, source_filename, file_hash, content, _now()],
            )
            return ref_id

        return self.get_reference(self._tx(_do))  # type: ignore[return-value]

    def get_reference(self, ref_id: str) -> XrdReference | None:
        with self.catalog.lock:
            r = self._con.execute(
                "SELECT ref_id, name, source, source_filename, file_hash, content, created_at FROM xrd_references WHERE ref_id = ?",
                [ref_id],
            ).fetchone()
        return XrdReference(*r) if r else None

    def list_references(self) -> list[XrdReference]:
        with self.catalog.lock:
            rows = self._con.execute(
                "SELECT ref_id, name, source, source_filename, file_hash, content, created_at FROM xrd_references "
                "ORDER BY lower(name), ref_id"
            ).fetchall()
        return [XrdReference(*r) for r in rows]

    def delete_reference(self, ref_id: str) -> bool:
        if self.get_reference(ref_id) is None:
            return False
        self._tx(lambda: self._con.execute("DELETE FROM xrd_references WHERE ref_id = ?", [ref_id]))
        return True
