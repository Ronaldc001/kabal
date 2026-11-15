"""XPS acquisitions, regions and points (Phase 14a, schema v17): CRUD over ``xps_acquisitions`` / ``xps_regions`` / ``xps_points``.

UI-independent. An acquisition (one PHI file) belongs to a batch / sample like an XRD scan; the experiment link, state and potential are
optional. The stored points never change: the energy calibration is a stored choice (``calibration_json``) applied on read. Values read
from the file name are flagged in ``meta["filename_tokens"]`` (amber until confirmed). Invalid requests raise :class:`XpsStoreError`
with a message fit for the user (no silent failures).
"""

from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.xps import XPS_PARSER_VERSION
from kabal.core.xps.calibration import Calibration, CalibrationResult, compute_shift
from kabal.core.xps.filename import CHECK_SIGN_BELOW_V, CHECK_SIGN_MAX_V, check_sign_hint
from kabal.core.xps.lines import region_labels
from kabal.core.xps.model import STATES, ParsedXps
from kabal.core.xps.presets import CalibrationPreset, PresetError, make_preset, presets_from_json, presets_to_json
from kabal.core.xps.profile import KIND_LABELS, sample_kind, sputter_info
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

NAME_MAX_LEN = 200
#: ``filename`` = read from the file name and not confirmed yet (amber); ``user`` = typed or confirmed
POTENTIAL_SOURCES = ("user", "filename")
#: the tokens a file name can suggest (``meta["filename_tokens"]`` keys)
TOKEN_FIELDS = ("batch", "potential", "state", "composition")


class XpsStoreError(ValueError):
    """An XPS request that cannot be honoured (message for the user)."""


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class XpsAcquisition:
    """One ``xps_acquisitions`` row (without the file bytes)."""

    acq_id: str
    name: str
    batch: str | None
    composition: str | None
    experiment_id: str | None
    state: str | None
    potential_V: float | None
    potential_source: str | None
    position_id: int | None
    position_name: str | None
    file_type: str
    n_cycles: int
    acquired_date: str | None
    source_filename: str | None
    file_hash: str | None
    file_format: str | None
    parser_version: str | None
    photon_energy_eV: float | None
    source_label: str | None
    calibration_json: str | None
    meta: dict[str, Any]
    notes: str | None
    created_at: str
    updated_at: str

    @property
    def calibration(self) -> Calibration:
        return Calibration.from_json(self.calibration_json)

    @property
    def unconfirmed_tokens(self) -> dict[str, Any]:
        """Values read from the file name that the user has not confirmed yet (``{"batch": "B25", "potential": 0.35, ...}``)."""
        tokens = self.meta.get("filename_tokens") or {}
        return {k: v.get("value") for k, v in tokens.items() if isinstance(v, dict) and not v.get("confirmed", True)}

    @property
    def state_label(self) -> str:
        return (self.state or "unknown").capitalize()

    @property
    def sample_kind(self) -> str:
        """``surface-only`` or ``sputtered`` (a depth profile whose SputterMode is not NoSputter); shown in the Library and Compare."""
        return sample_kind(self.file_type, self.meta.get("sputter_mode"))

    @property
    def sample_kind_label(self) -> str:
        return KIND_LABELS[self.sample_kind]


@dataclass(frozen=True)
class XpsRegionRow:
    """One ``xps_regions`` row; ``label`` is unique inside the acquisition (``Ti 2p (2)`` when a region repeats)."""

    acq_id: str
    region_index: int
    name: str
    atomic_number: int | None
    n_points: int
    start_eV: float
    step_eV: float
    pass_energy_eV: float | None
    raw_fields: dict[str, Any]
    label: str


_COLUMNS = [
    "acq_id", "name", "batch", "composition", "experiment_id", "state", "potential_V", "potential_source", "position_id",
    "position_name", "file_type", "n_cycles", "acquired_date", "source_filename", "file_hash", "file_format", "parser_version",
    "photon_energy_eV", "source_label", "calibration_json", "meta_json", "notes", "created_at", "updated_at",
]  # fmt: skip
_SELECT = ", ".join(_COLUMNS)

#: Fields a caller may change with :meth:`XpsStore.update_acquisition`.
EDITABLE_FIELDS = {"name", "batch", "composition", "experiment_id", "state", "potential_V", "potential_source", "notes"}


def _row_to_acq(row: tuple[Any, ...]) -> XpsAcquisition:
    d = dict(zip(_COLUMNS, row, strict=True))
    meta_json = d.pop("meta_json")
    try:
        meta = json.loads(meta_json) if meta_json else {}
    except ValueError:
        meta = {}
    d["n_cycles"] = int(d["n_cycles"])
    return XpsAcquisition(meta=meta if isinstance(meta, dict) else {}, **d)


def _clean(text: str | None) -> str | None:
    s = " ".join((text or "").split())
    return s or None


class XpsStore:
    """CRUD of XPS acquisitions on top of a :class:`CatalogManager` connection."""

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
                    logger.exception("Rollback of an XPS change failed")
                raise

    def _next_id(self) -> str:
        row = self._con.execute("SELECT value FROM app_meta WHERE key = 'next_xps_seq'").fetchone()
        seq = 1
        if row and row[0]:
            try:
                seq = int(row[0])
            except ValueError:
                seq = 1
        top = self._con.execute("SELECT max(acq_id) FROM xps_acquisitions WHERE acq_id LIKE 'XPS-%'").fetchone()
        if top and top[0]:
            try:
                seq = max(seq, int(str(top[0]).split("-")[1]) + 1)
            except (ValueError, IndexError):
                pass
        self._con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('next_xps_seq', ?)", [str(seq + 1)])
        return f"XPS-{seq:04d}"

    # ----------------------------------------------------------------------------------------------------------- write

    def add_acquisition(
        self,
        parsed: ParsedXps,
        file_bytes: bytes | None = None,
        *,
        name: str | None = None,
        batch: str | None = None,
        composition: str | None = None,
        experiment_id: str | None = None,
        state: str | None = None,
        potential_V: float | None = None,
        potential_from_filename: bool = False,
        filename_tokens: dict[str, dict[str, Any]] | None = None,
        notes: str | None = None,
    ) -> XpsAcquisition:
        """Store a parsed PHI file with its regions and points. ``filename_tokens`` flags the values read from the name
        (``{"batch": {"value": "B25", "confirmed": False}, ...}``); an unconfirmed filename potential gets source ``filename``."""
        clean_name = _clean(name or parsed.position_name or parsed.source_filename)
        if not clean_name:
            raise XpsStoreError("Enter a name for the acquisition.")
        if len(clean_name) > NAME_MAX_LEN:
            raise XpsStoreError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        if experiment_id and self.catalog.get_experiment(experiment_id) is None:
            raise XpsStoreError(f"Experiment {experiment_id} does not exist in this project.")
        st = state if state and state != "unknown" else None
        if st is not None and st not in STATES:
            raise XpsStoreError(f"Unknown state '{state}' (use one of {', '.join(STATES)}).")
        if potential_V is not None and not math.isfinite(potential_V):
            raise XpsStoreError("The potential must be a finite number of volts.")
        if not parsed.regions:
            raise XpsStoreError("The file has no regions.")
        meta: dict[str, Any] = {
            "header": parsed.header,
            "position_comment": parsed.position_comment,
            "sputter_mode": parsed.sputter_mode,
            # the ion source exactly as the header gives it (user's answer 11: monatomic Ar+ for the profiles, not GCIB)
            "sputter_source": sputter_info(parsed.header).source_text if parsed.is_depth_profile else None,
            "work_function_eV": parsed.work_function_eV,
            "analyser_angle_deg": parsed.analyser_angle_deg,
            "tables": {k: v.tolist() for k, v in parsed.tables.items()},
        }
        if parsed.warnings:
            meta["parser_warnings"] = list(parsed.warnings)
        if filename_tokens:
            meta["filename_tokens"] = filename_tokens
        frames = []
        for r in parsed.regions:
            be = r.binding_energy
            for c in range(r.n_cycles):
                frames.append(
                    pd.DataFrame(
                        {
                            "acq_id": "",
                            "region_index": np.int32(r.index),
                            "cycle_index": np.int32(c),
                            "point_index": np.arange(r.n_points, dtype=np.int32),
                            "be_eV": be,
                            "intensity_cps": r.intensity[c],
                        }
                    )
                )
        points = pd.concat(frames, ignore_index=True)
        pot_source = None if potential_V is None else ("filename" if potential_from_filename else "user")

        def _do() -> str:
            acq_id = self._next_id()
            now = _now()
            self._con.execute(
                f"INSERT INTO xps_acquisitions ({_SELECT}, file_blob) VALUES ({', '.join('?' * (len(_COLUMNS) + 1))})",
                [
                    acq_id, clean_name, _clean(batch), _clean(composition), experiment_id or None, st, potential_V, pot_source,
                    parsed.position_id, parsed.position_name, parsed.file_type, parsed.n_cycles, parsed.acquired_date,
                    parsed.source_filename or None, parsed.file_hash or None, parsed.file_format, XPS_PARSER_VERSION,
                    parsed.photon_energy_eV, parsed.source_label, Calibration().to_json(), json.dumps(meta, default=str),
                    _clean(notes), now, now, file_bytes,
                ],
            )  # fmt: skip
            for r in parsed.regions:
                self._con.execute(
                    "INSERT INTO xps_regions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        acq_id, r.index, r.name, r.atomic_number, r.n_points, r.start_eV, r.step_eV, r.pass_energy_eV,
                        json.dumps(r.raw_fields, default=str),
                    ],
                )  # fmt: skip
            points["acq_id"] = acq_id
            self._con.register("_xps_points_in", points)
            try:
                self._con.execute(
                    "INSERT INTO xps_points SELECT acq_id, region_index, cycle_index, point_index, be_eV, intensity_cps "
                    "FROM _xps_points_in ORDER BY region_index, cycle_index, point_index"
                )
            finally:
                self._con.unregister("_xps_points_in")
            return acq_id

        acq_id = self._tx(_do)
        return self.require(acq_id)

    def update_acquisition(self, acq_id: str, **fields: Any) -> XpsAcquisition:
        """Change editable fields (see ``EDITABLE_FIELDS``); validated. A value the user sets counts as confirmed: its
        file-name flag is cleared."""
        bad = set(fields) - EDITABLE_FIELDS
        if bad:
            raise XpsStoreError(f"These acquisition fields cannot be edited here: {', '.join(sorted(bad))}.")
        acq = self.require(acq_id)
        vals = dict(fields)
        if "name" in vals:
            vals["name"] = _clean(vals["name"])
            if not vals["name"]:
                raise XpsStoreError("Enter a name for the acquisition.")
            if len(vals["name"]) > NAME_MAX_LEN:
                raise XpsStoreError(f"The name is too long (at most {NAME_MAX_LEN} characters).")
        for key in ("batch", "composition", "notes"):
            if key in vals:
                vals[key] = _clean(vals[key])
        if vals.get("experiment_id"):
            if self.catalog.get_experiment(vals["experiment_id"]) is None:
                raise XpsStoreError(f"Experiment {vals['experiment_id']} does not exist in this project.")
        elif "experiment_id" in vals:
            vals["experiment_id"] = None
        if "state" in vals:
            st = vals["state"]
            st = None if st in (None, "", "unknown") else st
            if st is not None and st not in STATES:
                raise XpsStoreError(f"Unknown state '{vals['state']}' (use one of {', '.join(STATES)}).")
            vals["state"] = st
        if "potential_V" in vals:
            v = vals["potential_V"]
            if v is not None and (not isinstance(v, int | float) or not math.isfinite(v)):
                raise XpsStoreError("The potential must be a finite number of volts.")
            vals.setdefault("potential_source", None if v is None else "user")
        if vals.get("potential_source") is not None and vals["potential_source"] not in POTENTIAL_SOURCES:
            raise XpsStoreError("The potential source must be 'user' or 'filename'.")
        meta = dict(acq.meta)
        tokens = dict(meta.get("filename_tokens") or {})
        touched = {"batch": "batch", "composition": "composition", "state": "state", "potential_V": "potential"}
        for field_name, token in touched.items():
            keep_amber = token == "potential" and vals.get("potential_source") == "filename"
            if field_name in vals and token in tokens and isinstance(tokens[token], dict) and not keep_amber:
                tokens[token] = {**tokens[token], "confirmed": True}
        meta["filename_tokens"] = tokens
        sets = ", ".join(f"{k} = ?" for k in vals)

        def _do() -> None:
            self._con.execute(
                f"UPDATE xps_acquisitions SET {sets}, meta_json = ?, updated_at = ? WHERE acq_id = ?",
                [*vals.values(), json.dumps(meta, default=str), _now(), acq_id],
            )

        self._tx(_do)
        return self.require(acq_id)

    def confirm_filename_tokens(self, acq_id: str) -> XpsAcquisition:
        """Confirm every value read from the file name as it is now (the potential's source becomes ``user``)."""
        acq = self.require(acq_id)
        meta = dict(acq.meta)
        tokens = {
            k: ({**v, "confirmed": True} if isinstance(v, dict) else v) for k, v in (meta.get("filename_tokens") or {}).items()
        }
        meta["filename_tokens"] = tokens
        pot_source = "user" if acq.potential_V is not None else None

        def _do() -> None:
            self._con.execute(
                "UPDATE xps_acquisitions SET meta_json = ?, potential_source = ?, updated_at = ? WHERE acq_id = ?",
                [json.dumps(meta, default=str), pot_source, _now(), acq_id],
            )

        self._tx(_do)
        return self.require(acq_id)

    def set_calibration(self, acq_id: str, cal: Calibration) -> XpsAcquisition:
        self.require(acq_id)

        def _do() -> None:
            self._con.execute(
                "UPDATE xps_acquisitions SET calibration_json = ?, updated_at = ? WHERE acq_id = ?",
                [cal.to_json(), _now(), acq_id],
            )

        self._tx(_do)
        return self.require(acq_id)

    def delete_acquisition(self, acq_id: str) -> bool:
        """Delete an acquisition with its regions and points (one transaction). False when it did not exist."""
        if self.get(acq_id) is None:
            return False

        def _do() -> None:
            self._con.execute("DELETE FROM xps_points WHERE acq_id = ?", [acq_id])
            self._con.execute("DELETE FROM xps_regions WHERE acq_id = ?", [acq_id])
            self._con.execute("DELETE FROM xps_acquisitions WHERE acq_id = ?", [acq_id])

        self._tx(_do)
        return True

    # ------------------------------------------------------------------------------------------------------------ read

    def get(self, acq_id: str) -> XpsAcquisition | None:
        with self.catalog.lock:
            row = self._con.execute(f"SELECT {_SELECT} FROM xps_acquisitions WHERE acq_id = ?", [acq_id]).fetchone()
        return _row_to_acq(row) if row else None

    def require(self, acq_id: str) -> XpsAcquisition:
        acq = self.get(acq_id)
        if acq is None:
            raise XpsStoreError(f"XPS acquisition {acq_id} no longer exists.")
        return acq

    def list_acquisitions(self, experiment_id: str | None = None, batch: str | None = None) -> list[XpsAcquisition]:
        """Acquisitions in batch / date / name order; ``batch=""`` selects the ones without a batch."""
        where, params = [], []
        if experiment_id:
            where.append("experiment_id = ?")
            params.append(experiment_id)
        if batch is not None:
            where.append("coalesce(batch, '') = ?")
            params.append(batch)
        sql = f"SELECT {_SELECT} FROM xps_acquisitions" + (" WHERE " + " AND ".join(where) if where else "")
        with self.catalog.lock:
            rows = self._con.execute(
                sql + " ORDER BY coalesce(batch, ''), coalesce(acquired_date, ''), name, acq_id", params
            ).fetchall()
        return [_row_to_acq(r) for r in rows]

    def find_by_hash(self, file_hash: str) -> list[XpsAcquisition]:
        with self.catalog.lock:
            rows = self._con.execute(f"SELECT {_SELECT} FROM xps_acquisitions WHERE file_hash = ?", [file_hash]).fetchall()
        return [_row_to_acq(r) for r in rows]

    def file_bytes(self, acq_id: str) -> bytes | None:
        with self.catalog.lock:
            row = self._con.execute("SELECT file_blob FROM xps_acquisitions WHERE acq_id = ?", [acq_id]).fetchone()
        return bytes(row[0]) if row and row[0] is not None else None

    def regions(self, acq_id: str) -> list[XpsRegionRow]:
        with self.catalog.lock:
            rows = self._con.execute(
                "SELECT acq_id, region_index, name, atomic_number, n_points, start_eV, step_eV, pass_energy_eV, raw_fields_json "
                "FROM xps_regions WHERE acq_id = ? ORDER BY region_index",
                [acq_id],
            ).fetchall()
        labels = region_labels([r[2] for r in rows], [r[3] for r in rows])
        out = []
        for r, label in zip(rows, labels, strict=True):
            try:
                raw = json.loads(r[8]) if r[8] else {}
            except ValueError:
                raw = {}
            out.append(XpsRegionRow(r[0], int(r[1]), r[2], r[3], int(r[4]), float(r[5]), float(r[6]), r[7], raw, label))
        return out

    def region_data(self, acq_id: str, region_index: int, cycle_index: int = 0) -> tuple[np.ndarray, np.ndarray]:
        """``(binding energy as stored, counts per second)`` of one region and cycle, full resolution."""
        with self.catalog.lock:
            rows = self._con.execute(
                "SELECT be_eV, intensity_cps FROM xps_points WHERE acq_id = ? AND region_index = ? AND cycle_index = ? "
                "ORDER BY point_index",
                [acq_id, region_index, cycle_index],
            ).fetchnumpy()
        if rows["be_eV"].size == 0:
            raise XpsStoreError(f"Region {region_index} (cycle {cycle_index}) of {acq_id} has no data points.")
        return np.asarray(rows["be_eV"], dtype=float), np.asarray(rows["intensity_cps"], dtype=float)

    def calibration_result(self, acq_id: str, cycle_index: int = 0, cal: Calibration | None = None) -> CalibrationResult:
        """The shift of the stored calibration (or of ``cal``) for one cycle of an acquisition."""
        acq = self.require(acq_id)
        use = cal if cal is not None else acq.calibration
        regs = self.regions(acq_id)
        data = {r.region_index: self.region_data(acq_id, r.region_index, cycle_index) for r in regs}
        return compute_shift(use, [(r.region_index, r.name, r.atomic_number) for r in regs], data)

    def composition_names(self) -> list[str]:
        """Compositions in use by experiments, XRD scans and XPS acquisitions (for the autocomplete)."""
        return self.catalog.composition_names()

    # ------------------------------------------------------------------------------------------------- project settings

    def check_sign_threshold(self) -> float:
        """The project's "check sign" threshold (V): a discharged sample with 0 < E < this value is flagged (default 0.2 V)."""
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_check_sign_below_V'").fetchone()
        try:
            v = float(row[0]) if row and row[0] not in (None, "") else CHECK_SIGN_BELOW_V
        except ValueError:
            v = CHECK_SIGN_BELOW_V
        return v if 0.0 < v <= CHECK_SIGN_MAX_V else CHECK_SIGN_BELOW_V

    def set_check_sign_threshold(self, value: float) -> float:
        """Store the "check sign" threshold (0 < value <= 5 V)."""
        try:
            v = float(value)
        except (TypeError, ValueError) as e:
            raise XpsStoreError("The check-sign threshold must be a number of volts.") from e
        if not (0.0 < v <= CHECK_SIGN_MAX_V):
            raise XpsStoreError(f"The check-sign threshold must be above 0 V and at most {CHECK_SIGN_MAX_V:g} V.")
        with self.catalog.lock:
            self._con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_check_sign_below_V', ?)", [str(v)])
        return v

    # ---- calibration presets (project setting: the user's own references with their sources)

    def list_presets(self) -> list[CalibrationPreset]:
        with self.catalog.lock:
            row = self._con.execute("SELECT value FROM app_meta WHERE key = 'xps_calibration_presets'").fetchone()
        return presets_from_json(row[0] if row else None)

    def _write_presets(self, presets: list[CalibrationPreset]) -> None:
        with self.catalog.lock:
            self._con.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('xps_calibration_presets', ?)", [presets_to_json(presets)]
            )

    def save_preset(
        self, name: str, line: str, reference_eV: float | None, source: str, preset_id: str | None = None
    ) -> CalibrationPreset:
        """Add a preset (or replace the one with ``preset_id``). Names are unique (case ignored). Raises ``XpsStoreError``."""
        try:
            preset = make_preset(name, line, reference_eV, source, preset_id)
        except PresetError as e:
            raise XpsStoreError(str(e)) from e
        presets = self.list_presets()
        if any(p.name.casefold() == preset.name.casefold() and p.preset_id != preset.preset_id for p in presets):
            raise XpsStoreError(f"A preset called '{preset.name}' already exists.")
        kept = [p for p in presets if p.preset_id != preset.preset_id]
        self._write_presets([*kept, preset])
        return preset

    def delete_preset(self, preset_id: str) -> bool:
        """Remove a preset. Calibrations already made from it keep their snapshot."""
        presets = self.list_presets()
        kept = [p for p in presets if p.preset_id != preset_id]
        if len(kept) == len(presets):
            return False
        self._write_presets(kept)
        return True

    def needs_sign_check(self, acq: XpsAcquisition) -> bool:
        return check_sign_hint(acq.state, acq.potential_V, self.check_sign_threshold())


__all__ = ["EDITABLE_FIELDS", "XpsAcquisition", "XpsRegionRow", "XpsStore", "XpsStoreError"]
