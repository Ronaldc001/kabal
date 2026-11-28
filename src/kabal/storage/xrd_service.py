"""XRD computations on stored scans: processed patterns (cached), potential at a scan's time, series for operando, CSV exports.

Everything here is derived on read from the stored points and parameters; nothing is written back except by the explicit
``XrdStore`` calls. Full-resolution data is always used (downsampling is a display matter of the UI).
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache

import numpy as np

from kabal import __version__
from kabal.core.linking import parse_datetime_flexible
from kabal.core.xrd import peaks as _pk
from kabal.core.xrd.geometry import two_theta_to_d, two_theta_to_q
from kabal.core.xrd.model import Wavelength
from kabal.core.xrd.operando import TrackResult, common_grid, heatmap_matrix, track_reflection
from kabal.core.xrd.peaks import PeakFit
from kabal.core.xrd.phases import (
    CifBlockChoice,
    CifUnavailableError,
    PhaseInputError,
    ReferencePeaks,
    StickPattern,
    cif_available,
    parse_peak_list,
    reference_from_cif,
    reference_from_peaks,
    stick_pattern,
)
from kabal.core.xrd.processing import (
    PROCESSING_VERSION,
    ProcessedPattern,
    ProcessingParams,
    process,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.xrd import XrdScan, XrdStore, XrdStoreError

logger = logging.getLogger(__name__)

CACHE_SIZE = 64
#: Above this gap (s) between the cycling samples around a scan the interpolated potential is flagged as uncertain.
WIDE_GAP_S = 600.0


@dataclass(frozen=True)
class PotentialInfo:
    """The potential associated with a scan and where it came from (never mixes the stored and the looked-up value silently)."""

    value_V: float | None
    source: str  # "stored" | "cycling" | "none"
    note: str = ""
    flagged: bool = False  # True for an interpolated value (or one taken across a wide gap)
    reference: str = ""  # the reference electrode the value is against ("" when none is stated)


@dataclass
class SeriesPoint:
    scan: XrdScan
    pattern: ProcessedPattern
    potential: PotentialInfo
    time_s: float  # since the first scan of the series (0 when no timestamp)


MEASURED_PREFIX = "scan:"



def cif_lattice_text(content: str) -> str:
    """``a = 5.431 Å`` or ``a = 3.2, b = 4.1, c = 5.0 Å`` from a CIF's ``_cell_length_*`` lines (the uncertainty in brackets dropped);
    empty when the CIF states none (round 1123e: the hover of a reference)."""
    import re

    vals = {}
    for axis in ("a", "b", "c"):
        m = re.search(rf"^\s*_cell_length_{axis}\s+([0-9.]+)", content or "", flags=re.MULTILINE)
        if m:
            vals[axis] = m.group(1)
    if not vals:
        return ""
    if len(set(vals.values())) == 1:
        return f"a = {next(iter(vals.values()))} Å"
    return ", ".join(f"{k} = {v}" for k, v in vals.items()) + " Å"

def cif_temperature_text(content: str) -> str:
    """``T = 100 K`` from a CIF's measurement temperature (always shown in the hover when the file states one); empty otherwise."""
    t = cif_temperature(content)
    return f"T = {t:g} K" if t is not None else ""


@lru_cache(maxsize=256)
def cif_temperature(content: str) -> float | None:
    """The temperature (K) the first structure of ``content`` was measured at, or ``None`` (not stated, or not a readable CIF)."""
    if not cif_available():
        return None
    from kabal.core.xrd import cif as cifmod

    try:
        return cifmod.structures_in(content)[0].temperature_K
    except cifmod.CifError:
        return None


class XrdService:
    """Processed patterns, potentials, series and exports for the scans of one project."""

    def __init__(self, catalog: CatalogManager) -> None:
        self.catalog = catalog
        self.store = XrdStore(catalog)
        self._cache: OrderedDict[tuple, ProcessedPattern] = OrderedDict()
        self._refs: dict[tuple[str, str], ReferencePeaks] = {}
        self.pending_blocks: dict[str, list[tuple[str, str]]] = {}

    # ---------------------------------------------------------------------------------------------- processed pattern

    def pattern(self, scan_id: str, params: ProcessingParams | None = None) -> ProcessedPattern:
        """The scan processed with ``params`` (default: the scan's stored parameters). Cached; copies are not made, treat as read-only."""
        scan = self.store.require_scan(scan_id)
        prm = scan.processing if params is None else params
        if prm.normalise == "cps" and not scan.time_per_step_s:
            raise ValueError(
                f"Counts per second needs the counting time of scan '{scan.name}' (s per point): set it in the scan's properties "
                "or with Library ▸ Actions ▸ Set counting time…"
            )
        bg_key: tuple = ()
        if prm.background_scan_id:
            bg = self.store.require_scan(prm.background_scan_id)
            bg_key = (bg.scan_id, bg.updated_at)
        key = (scan.scan_id, scan.updated_at, prm.digest(), bg_key, PROCESSING_VERSION)
        hit = self._cache.get(key)
        if hit is not None:
            self._cache.move_to_end(key)
            return hit
        tt, y, _esd = self.store.get_points(scan_id)
        background = None
        if prm.background_scan_id:
            btt, by, _ = self.store.get_points(prm.background_scan_id)
            background = (btt, by)
        res = process(tt, y, prm, scan.wavelength, background, scan.time_per_step_s)
        self._cache[key] = res
        while len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)
        return res

    def clear_cache(self) -> None:
        self._cache.clear()
        self._refs.clear()

    # ------------------------------------------------------------------------------------------------ references

    @staticmethod
    def is_measured(ref_id: str) -> bool:
        """A measured reference is a scan of the project used like a library phase: its id is ``scan:<scan_id>``."""
        return ref_id.startswith(MEASURED_PREFIX)

    def reference_exists(self, ref_id: str) -> bool:
        """True when ``ref_id`` is a library entry or a scan of the project (measured reference)."""
        if self.is_measured(ref_id):
            return self.store.get_scan(ref_id[len(MEASURED_PREFIX) :]) is not None
        return self.store.get_reference(ref_id) is not None

    def reference_name(self, ref_id: str) -> str:
        """The display name of a reference: the library name, or the scan's name for a measured one (round 1123e: no "(measured)"
        suffix in any plot; the source is in :meth:`reference_source`); the id when it no longer exists."""
        if self.is_measured(ref_id):
            scan = self.store.get_scan(ref_id[len(MEASURED_PREFIX) :])
            return scan.name if scan is not None else ref_id
        ref = self.store.get_reference(ref_id)
        return ref.name if ref is not None else ref_id

    def reference_file(self, ref_id: str) -> str:
        """The file name a reference was read from (round 1123i: the compact hover of its sticks / profile): never a path; the scan's
        name for a measured reference without one; empty when it no longer exists."""
        from pathlib import PurePath

        if self.is_measured(ref_id):
            scan = self.store.get_scan(ref_id[len(MEASURED_PREFIX) :])
            if scan is None:
                return ""
            src = (scan.source_filename or "").replace("\\", "/")
            return PurePath(src).name if src else scan.name
        ref = self.store.get_reference(ref_id)
        if ref is None:
            return ""
        return PurePath((ref.source_filename or "").replace("\\", "/")).name

    def reference_source(self, ref_id: str) -> str:
        """Where a reference comes from, for the hover and the phase list (round 1123e): "measured pattern · scan.xy",
        "CIF · LPSCl.cif · a = 9.86 Å" (the cell lengths the CIF states), "peak list · Si.csv"; empty when it no longer exists."""
        if self.is_measured(ref_id):
            scan = self.store.get_scan(ref_id[len(MEASURED_PREFIX) :])
            if scan is None:
                return ""
            return " · ".join(p for p in ("measured pattern", scan.source_filename or "") if p)
        ref = self.store.get_reference(ref_id)
        if ref is None:
            return ""
        if ref.source == "cif":
            return " · ".join(p for p in ("CIF", ref.source_filename or "", cif_lattice_text(ref.content), cif_temperature_text(ref.content)) if p)
        return " · ".join(p for p in ("peak list", ref.source_filename or "") if p)

    def measured_peaks(self, scan_id: str, params: ProcessingParams | None = None) -> ReferencePeaks:
        """The peaks detected in a scan's processed pattern as a peak list.

        ``params`` is the data version chosen for the scan (a saved processed pattern, or ``ProcessingParams()`` for the counts as
        measured); without it the scan's active processing is used. Detection uses the settings the Peaks tab starts with (these are
        not stored per scan) and the counting-statistics test."""
        scan = self.store.require_scan(scan_id)
        if not scan.has_wavelength:
            raise PhaseInputError(
                f"The X-ray wavelength of '{scan.name}' is not known, so its peaks cannot be used as a reference. Set the radiation in its properties."
            )
        res = self.pattern(scan_id, params)
        found = _pk.detect_peaks(res.two_theta, res.final, _pk.DEFAULT_PROMINENCE, _pk.DEFAULT_MIN_DISTANCE)
        kept = _pk.poisson_filter(found, res.corrected, res.raw, _pk.POISSON_K).kept
        ref = reference_from_peaks(
            scan.name,  # 1123e: the display name; "measured pattern" is said in the hover
            np.array([p.two_theta for p in kept]),
            np.array([p.height for p in kept]),
            float(scan.wavelength.ka1 or 0.0),
        )
        return ref

    def measured_curve(
        self, scan_id: str, params: ProcessingParams | None = None
    ) -> tuple[np.ndarray, np.ndarray, str]:
        """``(2θ, intensity scaled to 0-1, name)`` of a scan's processed pattern, to draw a measured reference as a pattern."""
        scan = self.store.require_scan(scan_id)
        res = self.pattern(scan_id, params)
        y = np.asarray(res.final, dtype=float)
        lo, hi = float(np.nanmin(y)), float(np.nanmax(y))
        return (
            np.asarray(res.two_theta, dtype=float),
            (y - lo) / (hi - lo if hi > lo else 1.0),
            scan.name,  # 1123e: the display name; "measured pattern" is said in the hover
        )

    def add_reference_file(self, filename: str, data: bytes, name: str | None = None, block: str | None = None) -> str:
        """Add an uploaded CIF or peak list to the project's library (the one library of the Experiment and Compare views).

        Validates the content first; returns the name it was stored under. Raises ``PhaseInputError`` / ``CifUnavailableError`` /
        ``XrdStoreError`` with a message fit for the user. A CIF with several structures raises :class:`CifBlockChoice` (the choices
        in it) unless ``block`` names one; the library then stores that data block alone."""
        text = data.decode("utf-8", "replace")
        is_cif = filename.lower().endswith(".cif") or "_cell_length_a" in text
        use = (name or "").strip() or filename.rsplit(".", 1)[0] or "reference"
        if is_cif:
            text = self._cif_single_structure(text, block)
            reference_from_cif(text, use)
        else:
            parse_peak_list(text, use)
        self.store.add_reference(
            use, "cif" if is_cif else "peaklist", text, filename, hashlib.sha256(text.encode()).hexdigest()
        )
        return use

    @staticmethod
    def _cif_single_structure(text: str, block: str | None) -> str:
        """``text`` as it is when it has one structure; the chosen data block alone when it has several (``block`` names it)."""
        if not cif_available():
            return text
        from kabal.core.xrd import cif as cifmod

        try:
            found = cifmod.structures_in(text)
        except cifmod.CifError as exc:
            raise PhaseInputError(str(exc)) from exc
        if len(found) <= 1 and not block:
            return text
        if block is None:
            raise CifBlockChoice([(st.block, st.label) for st in found])
        try:
            cifmod.choose_structure(found, block)
            return cifmod.single_block_text(text, block)
        except cifmod.CifError as exc:
            raise PhaseInputError(str(exc)) from exc

    def add_reference_files(
        self, files: list[tuple[str, bytes]], name: str | None = None, block: str | None = None
    ) -> tuple[list[str], list[tuple[str, str]]]:
        """Add several uploaded CIF / peak-list files at once (2026-11-19). Each file is validated and stored on its own, so a bad file
        never stops the others. ``name`` is used only when there is ONE file; with several, each is named after its file.

        Returns ``(names added, [(file name, error message)])``. Errors are logged. A CIF with several structures is not added unless
        ``block`` names one of them: its structures are left in :attr:`pending_blocks` (file name -> ``[(block, label)]``) for the
        caller to ask the user and call again with ``block``."""
        added: list[str] = []
        errors: list[tuple[str, str]] = []
        self.pending_blocks = {}
        use_name = name if len(files) == 1 else None
        for filename, data in files:
            try:
                added.append(self.add_reference_file(filename or "reference", data, use_name, block))
            except CifBlockChoice as exc:
                logger.info("CIF %s holds %d structures: waiting for the user's choice", filename, len(exc.choices))
                self.pending_blocks[filename or "reference"] = exc.choices
                errors.append((filename or "reference", str(exc)))
            except (PhaseInputError, CifUnavailableError, XrdStoreError) as exc:
                logger.warning("Could not add the reference %s: %s", filename, exc)
                errors.append((filename or "reference", str(exc)))
        return added, errors

    def reference(self, ref_id: str, params: ProcessingParams | None = None) -> ReferencePeaks:
        """The wavelength-independent reflections of a library entry (a CIF is evaluated once and cached) or of a measured scan.

        ``params`` only matters for a measured scan: the data version its peaks are detected on (default: its active processing)."""
        if self.is_measured(ref_id):
            scan = self.store.require_scan(ref_id[len(MEASURED_PREFIX) :])
            mkey = (ref_id, f"{scan.updated_at}|{(params or scan.processing).digest()}")
            mhit = self._refs.get(mkey)
            if mhit is None:
                mhit = self.measured_peaks(scan.scan_id, params)
                self._refs[mkey] = mhit
            return mhit
        ref = self.store.get_reference(ref_id)
        if ref is None:
            raise XrdStoreError(f"Reference {ref_id} no longer exists.")
        key = (ref.ref_id, hashlib.sha1(ref.content.encode()).hexdigest())
        hit = self._refs.get(key)
        if hit is None:
            hit = (
                reference_from_cif(ref.content, ref.name)
                if ref.source == "cif"
                else parse_peak_list(ref.content, ref.name)
            )
            hit.name = ref.name
            self._refs[key] = hit
        return hit

    def stick(
        self,
        ref_id: str,
        wavelength: Wavelength,
        two_theta_range: tuple[float, float],
        params: ProcessingParams | None = None,
    ) -> StickPattern:
        """The reference on the 2θ axis of ``wavelength`` (needs λ). ``params``: see :meth:`reference`."""
        return stick_pattern(self.reference(ref_id, params), wavelength, two_theta_range)

    # --------------------------------------------------------------------------------------------------- potential

    def experiment_start(self, experiment_id: str) -> datetime | None:
        """Wall-clock start of the experiment's cycling (the first member with a parseable start), the zero of its ``time_s``."""
        for m in self.catalog.get_experiment_members(experiment_id):
            if m.get("is_duplicate"):
                continue
            meta = self.catalog.get_dataset_metadata(m["dataset_id"])
            hdr = meta.header_extra if meta and meta.header_extra else {}
            dt = parse_datetime_flexible(
                hdr.get("started") or hdr.get("startdate") or hdr.get("acquisition_started_on") or hdr.get("timestamp")
            )
            if dt is not None:
                return dt
        return None

    def potential(self, scan: XrdScan) -> PotentialInfo:
        """The stored potential if the user set one, else the cycling voltage at the scan's timestamp (interpolated, flagged)."""
        if scan.potential_V is not None:
            ref = self.scan_reference(scan)
            return PotentialInfo(
                float(scan.potential_V),
                "stored",
                f"set by the user ({ref or 'reference electrode not stated'})",
                reference=ref,
            )
        if not scan.experiment_id:
            return PotentialInfo(None, "none", "no potential and no linked experiment")
        if not scan.acquired_at:
            return PotentialInfo(None, "none", "no potential and the scan has no timestamp")
        start = self.experiment_start(scan.experiment_id)
        if start is None:
            return PotentialInfo(
                None, "none", "the experiment has no start time, so the scan time cannot be placed in the cycling"
            )
        when = parse_datetime_flexible(scan.acquired_at)
        assert when is not None
        t = (when - start).total_seconds()
        df = self.catalog.get_experiment_timeseries(scan.experiment_id, apply_origin=False)
        if df.empty or "time_s" not in df.columns or "voltage_V" not in df.columns:
            return PotentialInfo(None, "none", "the linked experiment has no cycling data")
        ts = df["time_s"].to_numpy(dtype=float)
        vs = df["voltage_V"].to_numpy(dtype=float)
        order = np.argsort(ts, kind="stable")
        ts, vs = ts[order], vs[order]
        if t < ts[0] or t > ts[-1]:
            return PotentialInfo(
                None,
                "none",
                f"the scan was taken {'before' if t < ts[0] else 'after'} the cycling data (t = {t:.0f} s of {ts[0]:.0f}–{ts[-1]:.0f} s)",
            )
        v = float(np.interp(t, ts, vs))
        j = int(np.searchsorted(ts, t))
        gap = float(ts[min(j, ts.size - 1)] - ts[max(j - 1, 0)])
        note = f"interpolated from the cycling data at {scan.acquired_at} (t = {t / 3600:.2f} h after the experiment started; assumes the instrument clocks agree)"
        if gap > WIDE_GAP_S:
            note += f"; the nearest cycling samples are {gap:.0f} s apart"
        return PotentialInfo(v, "cycling", note, True, self.scan_reference(scan))

    def scan_reference(self, scan: XrdScan) -> str:
        """The reference electrode a scan's potential is against: its own field, else its experiment's (or that experiment's batch default),
        else the default of the scan's own batch; '' when none is stated."""
        own = (scan.reference_electrode or "").strip()
        if own:
            return own
        inherited, _src = self.catalog.effective_reference_electrode(scan.experiment_id)
        return inherited or self.catalog.batch_reference_electrode(scan.batch)

    def time_in_cycling(self, scan: XrdScan) -> bool:
        """The scan has a timestamp that lies inside the cycling data of its experiment (so it was measured during the cycling)."""
        if not scan.experiment_id or not scan.acquired_at:
            return False
        start = self.experiment_start(scan.experiment_id)
        when = parse_datetime_flexible(scan.acquired_at)
        if start is None or when is None:
            return False
        df = self.catalog.get_experiment_timeseries(scan.experiment_id, apply_origin=False)
        if df.empty or "time_s" not in df.columns:
            return False
        t = (when - start).total_seconds()
        return bool(float(df["time_s"].min()) <= t <= float(df["time_s"].max()))

    # ------------------------------------------------------------------------------------------------- series

    def series(
        self, scan_ids: list[str], params: ProcessingParams | dict[str, ProcessingParams] | None = None
    ) -> list[SeriesPoint]:
        """Scans in the given order with their processed pattern, potential and time since the first timestamp.

        ``params`` is one setting for every scan, or ``{scan_id: params}`` (a scan missing from it uses its stored processing)."""
        out: list[SeriesPoint] = []
        t0: datetime | None = None
        for sid in scan_ids:
            scan = self.store.require_scan(sid)
            when = parse_datetime_flexible(scan.acquired_at) if scan.acquired_at else None
            if t0 is None and when is not None:
                t0 = when
            t = (when - t0).total_seconds() if when is not None and t0 is not None else 0.0
            prm = params.get(sid) if isinstance(params, dict) else params
            out.append(SeriesPoint(scan, self.pattern(sid, prm), self.potential(scan), t))
        return out

    def operando_grid(
        self, scan_ids: list[str], params: ProcessingParams | dict[str, ProcessingParams] | None = None
    ) -> tuple[np.ndarray, np.ndarray, list[SeriesPoint]]:
        """``(2θ grid, matrix scans x grid, series)`` of the processed (final) intensities."""
        series = self.series(scan_ids, params)
        pats = [(p.pattern.two_theta, p.pattern.final) for p in series]
        grid = common_grid(pats)
        return grid, heatmap_matrix(pats, grid), series

    def track(
        self,
        scan_ids: list[str],
        center: float,
        params: ProcessingParams | dict[str, ProcessingParams] | None = None,
        window_deg: float = 1.0,
        gate_deg: float = 0.3,
        max_gap: int = 2,
    ) -> tuple[TrackResult, list[SeriesPoint]]:
        """Follow the reflection near ``center`` through the series (fits the processed, un-normalised baseline-corrected pattern)."""
        if isinstance(params, dict):
            prm = {k: replace(v, normalise="none", smooth=False) for k, v in params.items()}
        else:
            prm = replace(params or ProcessingParams(), normalise="none", smooth=False)
        series = self.series(scan_ids, prm)
        pats = [(p.pattern.two_theta, p.pattern.final) for p in series]
        wls = [p.scan.wavelength for p in series]
        res = track_reflection(pats, center, window_deg, gate_deg, max_gap, wls)
        return res, series

    # ---------------------------------------------------------------------------------------------------- exports

    def _header(self, scan: XrdScan, prm: ProcessingParams, extra: list[str]) -> list[str]:
        wl = scan.wavelength
        pot = self.potential(scan)
        lines = [
            "Kabal XRD export",
            f"Kabal version: {__version__}",
            f"scan_id: {scan.scan_id}",
            f"name: {scan.name}",
            f"batch: {scan.batch or ''}",
            f"sample: {scan.sample_name or ''}",
            f"scan_type: {scan.scan_type}",
            f"experiment: {scan.experiment_id or ''}",
            f"acquired_at: {scan.acquired_at or ''}",
            f"potential_V: {'' if pot.value_V is None else format(pot.value_V, '.6g')} ({pot.source}{'; ' + pot.note if pot.note else ''})",
            f"file: {scan.source_filename or ''}",
            f"file_sha256: {scan.file_hash or ''}",
            f"file_format: {scan.file_format or ''} (parser version {scan.parser_version or ''})",
            f"radiation: {wl.radiation if wl.known else 'unknown'}",
            f"wavelength_Ka1_A: {'' if wl.ka1 is None else format(wl.ka1, '.6f')}",
            f"wavelength_Ka2_A: {'' if wl.ka2 is None else format(wl.ka2, '.6f')}",
            f"Ka2_Ka1_ratio: {'' if wl.ratio is None else format(wl.ratio, 'g')} (source: {wl.ratio_source})",
            f"wavelength_source: {wl.source}",
            f"processing_version: {PROCESSING_VERSION}",
            "processing: " + "; ".join(prm.describe()),
            f"processing_json: {prm.to_json()}",
            *extra,
        ]
        return [f"# {ln}" for ln in lines]

    def export_pattern_csv(self, scan_id: str, params: ProcessingParams | None = None) -> str:
        """Processed pattern as CSV: ``#`` header with every parameter, then 2θ, d, Q (with λ), raw, background-corrected, Kα2-stripped, baseline, corrected, smoothed, final."""
        scan = self.store.require_scan(scan_id)
        prm = scan.processing if params is None else params
        res = self.pattern(scan_id, prm)
        wl = scan.wavelength
        cols = ["two_theta_deg"]
        data = [res.two_theta]
        if wl.known:
            cols += ["d_A", "Q_invA"]
            data += [two_theta_to_d(res.two_theta, float(wl.ka1)), two_theta_to_q(res.two_theta, float(wl.ka1))]  # type: ignore[arg-type]
        cols += ["raw", "after_background", "after_ka2", "baseline", "corrected", "smoothed", "final"]
        data += [
            res.raw, res.after_background, res.after_ka2,
            res.baseline if res.baseline is not None else np.full_like(res.raw, np.nan),
            res.corrected, res.smoothed, res.final,
        ]  # fmt: skip
        extra = [f"normalisation_factor: {res.norm_factor:.9g}", *[f"note: {n}" for n in res.notes]]
        buf = io.StringIO()
        buf.write("\n".join(self._header(scan, prm, extra)) + "\n")
        buf.write(",".join(cols) + "\n")
        mat = np.column_stack(data)
        for row in mat:
            buf.write(",".join("" if not math.isfinite(v) else format(v, ".9g") for v in row) + "\n")
        return buf.getvalue()

    def export_peaks_csv(
        self, scan_id: str, fits: list[PeakFit], fit_settings: str, params: ProcessingParams | None = None
    ) -> str:
        """Peak table as CSV with the same header; one row per fitted reflection (d with λ)."""
        scan = self.store.require_scan(scan_id)
        prm = scan.processing if params is None else params
        wl = scan.wavelength
        buf = io.StringIO()
        buf.write("\n".join(self._header(scan, prm, [f"peak_fit: {fit_settings}"])) + "\n")
        buf.write(
            "position_2theta,position_err,d_A,fwhm_deg,fwhm_err,eta,eta_err,area,area_err,height,"
            "window_lo,window_hi,n_points,reduced_chi2,converged,flags\n"
        )
        for f in fits:
            d = float(two_theta_to_d(f.position, float(wl.ka1))) if wl.known and math.isfinite(f.position) else math.nan  # type: ignore[arg-type]
            vals = [f.position, f.position_err, d, f.fwhm, f.fwhm_err, f.eta, f.eta_err, f.area, f.area_err, f.height,
                    f.window[0], f.window[1], f.n_points, f.reduced_chi2]  # fmt: skip
            buf.write(",".join("" if not math.isfinite(float(v)) else format(float(v), ".9g") for v in vals))
            buf.write(f",{f.converged},{' '.join(f.flags)}\n")
        return buf.getvalue()


__all__ = ["PotentialInfo", "SeriesPoint", "Wavelength", "XrdService", "XrdStoreError"]
