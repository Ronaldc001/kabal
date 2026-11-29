"""From XRD state to figures, shared by the XRD views and the dashboard panels (Phase 11).

The views keep their state (selected scans, processing, axis, window, ...) and call the ``figure_*`` functions here; the
dashboard renderer reads the same values from a stored :class:`~kabal.core.plotspec.PlotSpec` and calls the same functions, so
a panel draws exactly what the view draws. Nothing here shows UI. A request that cannot be honoured (no wavelength for the d
axis, a bad parameter, a missing holder scan) comes back as a message figure plus a note, never as an exception.
"""

from __future__ import annotations

import html
import json
import logging
from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import Any

import numpy as np
import plotly.graph_objects as go

from kabal.core import plotspec as ps
from kabal.core import reference_electrode as rel
from kabal.core.plotspec import PlotSpec
from kabal.core.xrd import peaks as pk
from kabal.core.xrd.geometry import comparison_plan
from kabal.core.xrd.model import WavelengthRequired
from kabal.core.xrd.processing import PROCESSING_VERSION, ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.xrd import XrdScan, XrdStoreError
from kabal.storage.xrd_service import XrdService
from kabal.ui import figure_cache
from kabal.ui import potential_scale as pscale
from kabal.ui import xrd_plots as xp
from kabal.ui.panel_render import RenderResult

logger = logging.getLogger(__name__)

KIND_LABELS = {
    "xrd_pattern": "XRD pattern", "xrd_compare": "XRD comparison", "xrd_cascade": "XRD cascade",
    "xrd_operando": "XRD operando", "xrd_peak_track": "XRD peak tracking", "xrd_phase_evol": "XRD phase evolution",
    "xrd_window_track": "XRD peak windows",
    "xrd_soc": "Ex-situ XRD at selected states of charge", "xrd_heatmap": "XRD heatmap vs potential",
    "xrd_diff": "XRD difference",
}  # fmt: skip
#: Per-field defaults of the displayed things the views and the dashboard share.
DEFAULT_PEAK_PROMINENCE = pk.DEFAULT_PROMINENCE
DEFAULT_PEAK_MIN_DISTANCE = pk.DEFAULT_MIN_DISTANCE
DEFAULT_FIT_WINDOW = 1.0


@dataclass
class FigureOut:
    """A figure plus what it says about itself: notes for the user, the axis really used, the peaks found."""

    figure: go.Figure
    notes: list[str] = field(default_factory=list)
    axis: str = "2theta"
    peaks: list[pk.DetectedPeak] = field(default_factory=list)
    fits: list[pk.PeakFit] = field(default_factory=list)
    #: (found, kept after the Poisson test) when peaks were detected, else ``None``
    peak_counts: tuple[int, int] | None = None
    #: "Identify peaks" (2026-11-19): {scan id: (scan name, Identification)} of the scans drawn, and each phase's (colour, symbol)
    identifications: dict[str, tuple[str, Any]] = field(default_factory=dict)
    phase_styles: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: semi-quantification (2026-11-20): {scan id: core.xrd.semiquant.ScanSignals} of the identified scans (cascade, vs state of charge)
    semiquant: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------------------------- Identify peaks (Part 4)


def identify_settings(d: dict[str, Any] | None) -> Any:
    """``IdentifySettings`` from the PlotSpec / controls dictionary (``analysis.identify``)."""
    from kabal.core.xrd.identify import IdentifySettings

    d = d or {}
    return IdentifySettings(
        tolerance_deg=float(d.get("tolerance_deg") or 0.15), zero_shift_deg=float(d.get("zero_shift_deg") or 0.0),
        k_strongest=int(d.get("k") or 5), use_intensity=bool(d.get("use_intensity", True)), threshold=float(d.get("threshold", 0.5)),
        shown=tuple(d.get("shown") or ()),
    )  # fmt: skip


def phase_styles(refs: list[str]) -> dict[str, tuple[str, str]]:
    """``{reference id: (colour, symbol)}``: the colour of its reference bars and one symbol per position in the checked list."""
    from kabal.core.xrd.identify import PHASE_SYMBOLS

    return {
        rid: (xp.REFERENCE_COLORS[i % len(xp.REFERENCE_COLORS)], PHASE_SYMBOLS[i % len(PHASE_SYMBOLS)]) for i, rid in enumerate(refs)
    }


#: round 1123h: the project-meta key of every reference phase's symbol and colour ({reference id: [colour, symbol]})
PHASE_STYLE_META = "xrd_phase_styles"


def stable_phase_styles(svc: Any, refs: list[str]) -> dict[str, tuple[str, str]]:
    """``{reference id: (colour, symbol)}`` that never changes with the order the phases are ticked in (round 1123h: before, the style
    was the phase's position in the list, so two phases swapped symbol and colour when they were ticked in another order). A phase gets
    its style the first time it is drawn (the first colour / symbol pair not yet used by another phase) and keeps it: stored in the
    project (``PHASE_STYLE_META``). Without a project, the positional styles."""
    from kabal.core.xrd.identify import PHASE_SYMBOLS

    catalog = getattr(svc, "catalog", None)
    if catalog is None or not hasattr(catalog, "get_meta"):
        return phase_styles(refs)
    try:
        stored = json.loads(catalog.get_meta(PHASE_STYLE_META) or "{}")
    except (TypeError, ValueError):
        logger.warning("The stored phase styles could not be read; they are assigned again")
        stored = {}
    stored = {str(k): (str(v[0]), str(v[1])) for k, v in stored.items() if isinstance(v, (list, tuple)) and len(v) == 2}
    changed = False
    nc, ns = len(xp.REFERENCE_COLORS), len(PHASE_SYMBOLS)
    for rid in refs:
        if rid in stored:
            continue
        used = set(stored.values())
        used_c = {c for c, _s in used}
        used_s = {s for _c, s in used}
        pick = next((i for i in range(nc * ns) if xp.REFERENCE_COLORS[i % nc] not in used_c and PHASE_SYMBOLS[i % ns] not in used_s), None)
        if pick is None:
            pick = next((i for i in range(nc * ns) if (xp.REFERENCE_COLORS[i % nc], PHASE_SYMBOLS[i % ns]) not in used), len(stored))
        stored[rid] = (xp.REFERENCE_COLORS[pick % nc], PHASE_SYMBOLS[pick % ns])
        changed = True
    if changed:
        try:
            catalog.set_meta(PHASE_STYLE_META, json.dumps({k: list(v) for k, v in stored.items()}))
        except Exception:  # a read-only project still draws (the styles are the same this session); logged
            logger.exception("Could not store the phase styles in the project")
    return {rid: stored[rid] for rid in refs}


def set_phase_style(svc: Any, rid: str, color: str | None = None, symbol: str | None = None) -> tuple[str, str]:
    """Change one phase's stored colour and / or symbol (round 1123h); returns the new ``(colour, symbol)``."""
    style = stable_phase_styles(svc, [rid])[rid]
    new = (color or style[0], symbol or style[1])
    stored = json.loads(svc.catalog.get_meta(PHASE_STYLE_META) or "{}")
    stored[rid] = list(new)
    svc.catalog.set_meta(PHASE_STYLE_META, json.dumps(stored))
    return new


def identify_scan(
    svc: XrdService, scan: XrdScan, prm: ProcessingParams, refs: list[str], settings: dict[str, Any] | None,
    processing: ProcSel | None = None,
) -> tuple[Any | None, list[str]]:  # fmt: skip
    """Identify the peaks of one scan's processed pattern (the data version drawn) against the checked references (CIF phases and
    measured spectra; a scan is never its own reference). Peaks: the Peaks-tab defaults (prominence 2 %, 0.2°, counting test k = 3).
    Returns ``(Identification or None, notes)``."""
    ident, notes, _signals = identify_scan_signals(svc, scan, prm, refs, settings, processing, with_signals=False)
    return ident, notes


def identify_scan_signals(
    svc: XrdService, scan: XrdScan, prm: ProcessingParams, refs: list[str], settings: dict[str, Any] | None,
    processing: ProcSel | None = None, with_signals: bool = True, pattern_out: dict[str, Any] | None = None,
) -> tuple[Any | None, list[str], Any | None]:  # fmt: skip
    """:func:`identify_scan` plus the semi-quantification of the scan (``core.xrd.semiquant.ScanSignals``, 2026-11-20): the matched
    peaks integrated on the baseline-corrected counts (before smoothing and normalisation), 1σ from the measured counts.

    Round 1123g: the peaks are detected by the noise rule (:func:`identify_peaks_of`). ``pattern_out`` (a dict) receives the processed
    pattern the peaks were detected on, by scan id (the cross-scan tracking looks for weak peaks in it)."""
    from kabal.core.xrd.identify import ObservedPeak, PhaseInput, identify

    notes: list[str] = []
    if not scan.has_wavelength:
        return None, [f"{scan.name}: identifying peaks needs the X-ray wavelength."], None
    res = svc.pattern(scan.scan_id, prm)
    if pattern_out is not None:
        pattern_out[scan.scan_id] = res
    found = identify_peaks_of(res, settings)
    peaks = [ObservedPeak(d.two_theta, float(res.final[d.index]), getattr(d, 'significance', None), d.fwhm_estimate) for d in found]
    known = set((settings or {}).get("known") or [])
    if (settings or {}).get("internal_standard"):  # 2026-11-20: the internal standard takes its peaks first, like a known phase
        known.add(str(settings["internal_standard"]))  # type: ignore[index]
    lo, hi = float(res.two_theta[0]), float(res.two_theta[-1])
    phases = []
    for rid in refs:
        if rid == f"scan:{scan.scan_id}" or not svc.reference_exists(rid):
            continue
        try:
            st = svc.stick(rid, scan.wavelength, (max(lo - 2.0, 0.5), min(hi + 2.0, 179.0)), ref_params(svc, rid, processing))
        except Exception as exc:  # noqa: BLE001 - one broken library entry must not stop the others
            notes.append(f"Reference {rid} could not be used to identify peaks: {exc}")
            continue
        phases.append(PhaseInput(rid, st.name, st.two_theta, st.d, st.intensity, list(st.hkl), rid in known))
    if not phases:
        return None, [f"{scan.name}: tick at least one reference phase to identify its peaks."], None
    try:
        ident = identify(peaks, phases, float(scan.wavelength.ka1), (lo, hi), identify_settings(settings))  # type: ignore[union-attr,arg-type]
    except ValueError as exc:
        return None, [f"{scan.name}: {exc}"], None
    signals = None
    if with_signals:
        from kabal.core.xrd.semiquant import peak_areas, phase_signals

        areas = peak_areas(res.two_theta, res.corrected, [d.two_theta for d in found], [d.fwhm_estimate for d in found], res.raw)
        signals = phase_signals(ident, areas)
    return ident, notes + ident.notes, signals


def detection_settings(settings: dict[str, Any] | None) -> tuple[float, float]:
    """``(sensitivity in σ, min FWHM in °2θ)`` of "Identify peaks" (round 1123g; a panel saved before: the defaults)."""
    d = settings or {}
    lo, hi = pk.SENSITIVITY_RANGE
    sens = float(d.get("sensitivity") or pk.DEFAULT_SENSITIVITY)
    width = d.get("min_width_deg")
    return min(hi, max(lo, sens)), float(pk.DEFAULT_MIN_WIDTH_DEG if width is None else width)


def identify_peaks_of(res: Any, settings: dict[str, Any] | None) -> list[Any]:
    """The peaks "Identify peaks" works with (round 1123g): prominence ≥ N × the LOCAL noise σ and FWHM ≥ the min width, on the
    processed (normalised) pattern the scan is drawn from, before the display's vertical scale; never relative to the scan's maximum
    (``core.xrd.peaks.detect_peaks_noise``)."""
    sens, width = detection_settings(settings)
    return pk.detect_peaks_noise(res.two_theta, res.final, sens, width, DEFAULT_PEAK_MIN_DISTANCE)


def detection_report(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, settings: dict[str, Any] | None = None, near: float | None = None,
    tolerance_deg: float = 0.2,
) -> list[dict[str, Any]]:
    """Per scan, what the "Identify peaks" detection saw (round 1123h, to diagnose a false or a missing peak): the step, whether the
    processing smooths (and its window), the median point-to-point σ and peak-scale σ (``core.xrd.peaks.detection_sigma``), the number
    of peaks, and (``near`` given) the detected peak within ``tolerance_deg`` of ``near``: its 2θ, prominence in σ, FWHM and width in
    points. Read-only."""
    sens, width = detection_settings(settings)
    rows: list[dict[str, Any]] = []
    for sid in scan_ids:
        scan = svc.store.require_scan(sid)
        prm = pick(processing, sid)
        res = svc.pattern(sid, prm)
        tt, y = np.asarray(res.two_theta, dtype=float), np.asarray(res.final, dtype=float)
        step = float(np.median(np.diff(tt))) if tt.size > 1 else float("nan")
        fine = pk.local_noise(tt, y)
        curve, sigma = pk.detection_sigma(tt, y, width)
        scale = pk.scale_noise(tt, curve, max(0.06, width))
        found = pk.detect_peaks_noise(tt, y, sens, width, DEFAULT_PEAK_MIN_DISTANCE)
        row: dict[str, Any] = {
            "scan": scan.name, "step_deg": step, "smoothing": (f"window {prm.smooth_window}" if prm.smooth else "off"),
            "sigma_fine": float(np.median(fine)), "sigma_scale": float(np.median(scale)), "sigma_used": float(np.median(sigma)),
            "n_peaks": len(found), "peak": None,
        }  # fmt: skip
        if near is not None:
            hits = [p for p in found if abs(p.two_theta - near) <= tolerance_deg]
            if hits:
                p = max(hits, key=lambda h: h.significance)
                row["peak"] = {"two_theta": p.two_theta, "significance": p.significance, "fwhm_deg": p.fwhm_estimate,
                               "width_points": p.fwhm_estimate / step if step > 0 else None}  # fmt: skip
        rows.append(row)
    return rows


def estimate_scan_zero_shift(
    svc: XrdService, scan: XrdScan, prm: ProcessingParams, refs: list[str], settings: dict[str, Any] | None
) -> float | None:
    """"Estimate from known phases": the median offset of the known phases' lines in this scan (±0.3°), or None."""
    from kabal.core.xrd.identify import estimate_zero_shift

    ident, _notes = identify_scan(svc, scan, prm, refs, {**(settings or {}), "zero_shift_deg": 0.0})
    if ident is None:
        return None
    known = set((settings or {}).get("known") or [])
    if not known:
        return None
    from kabal.core.xrd.identify import PhaseInput

    phases = []
    lo, hi = float(scan.two_theta_min or 0.5), float(scan.two_theta_max or 179.0)
    for rid in refs:
        if rid in known and rid != f"scan:{scan.scan_id}" and svc.reference_exists(rid):  # never the scan itself
            st = svc.stick(rid, scan.wavelength, (max(lo - 2.0, 0.5), min(hi + 2.0, 179.0)))
            phases.append(PhaseInput(rid, st.name, st.two_theta, st.d, st.intensity, list(st.hkl), True))
    return estimate_zero_shift(ident.peaks, phases, float(scan.wavelength.ka1))  # type: ignore[union-attr,arg-type]


#: the "Show unidentified peaks (?)" default of each place (round 1123d): off in Compare and its ☆ panels, on in the workspace's
#: identification step (the single-pattern figure, PlotSpec kind ``xrd_pattern``)
UNIDENTIFIED_DEFAULT = {"xrd_pattern": True}


def show_unidentified(settings: dict[str, Any] | None, kind: str = "xrd_cascade") -> bool:
    """Whether the "?" marks are drawn: the saved choice (``analysis.identify.show_unidentified``), else the default of ``kind``."""
    value = (settings or {}).get("show_unidentified")
    return bool(UNIDENTIFIED_DEFAULT.get(kind, False)) if value is None else bool(value)


def hidden_phases(settings: dict[str, Any] | None) -> set[str]:
    """The reference ids whose markers the user hid (``analysis.identify.hidden``; round 1123d)."""
    return {str(v) for v in (settings or {}).get("hidden") or []}


def shown_refs(references: list[str] | None, identify: dict[str, Any] | None) -> list[str]:
    """The references whose sticks are drawn: every ticked one except those hidden with their eye toggle in the Phases card (round 1128;
    ``analysis.identify.hidden``). Identification still uses every ticked reference, so hiding a phase never changes an assignment."""
    hidden = hidden_phases(identify)
    return [r for r in references or [] if r not in hidden]


def identification_marks(
    ident: Any, styles: dict[str, tuple[str, str]], hidden: set[str] | frozenset[str] = frozenset(), show_unknown: bool = True,
    sources: dict[str, str] | None = None,
) -> list[xp.PeakMark]:  # fmt: skip
    """The symbols of an identification: the phases drawn on each peak (round 1128: the present phase it is assigned to, the present
    phases of an overlap side by side, or, on a peak no present phase explains, the possible phases), each in its colour; the hover says
    which and lists every candidate with its Δ2θ (shift-corrected for a present phase) and score. ``hidden`` phases draw nothing (their
    candidacy stays in the hover); "?" on the peaks no phase is near only when ``show_unknown``. A phase with no peak draws nothing."""
    from kabal.core.xrd.identify import candidate_text

    out = []
    for lab in ident.labels:
        hover = f"2θ {lab.two_theta:.3f}° (measured peak)"
        peak = ident.peaks[lab.peak] if lab.peak < len(ident.peaks) else None
        sig, fwhm = getattr(peak, "significance", None), getattr(peak, "fwhm", None)
        if sig is not None or fwhm is not None:  # 1123h: every marker says how strong and how wide its peak is
            hover += "<br>prominence " + (f"{sig:.1f}σ" if sig is not None else "–") + " · FWHM " + (f"{fwhm:.3f}°" if fwhm is not None else "–")
        cands = list(getattr(lab, "matches", []) or [])
        status = getattr(lab, "status", "")
        if status == "overlap":
            hover += f"<br>overlap: {len(lab.phases)} present phases about equally close (left out of the semi-quantification)"
        elif status == "unexplained" and lab.phases:
            hover += "<br>no present phase explains this peak; possible: " + html.escape(", ".join(c.name for c in cands if c.key in lab.phases))
        src = sources or {}  # 1123e: the source of each candidate (CIF / measured, file, lattice) in the hover, never in its name
        hover += "".join(
            "<br>" + html.escape(candidate_text(c) + ("" if getattr(c, "present", True) else " · not present")
                                 + (f" — {src[c.key]}" if src.get(c.key) else ""))
            for c in cands
        )  # fmt: skip
        if not lab.phases:
            if not show_unknown:
                continue
            out.append(xp.PeakMark(lab.two_theta, [], hover + "<br>no phase explains this peak (unidentified)"))
            continue
        keys = [k for k in lab.phases if k not in hidden]
        if not keys:
            continue  # every phase on it is hidden: nothing (it is not unidentified)
        names = {c.key: c.name for c in cands}
        # 1123g: hollow means "weak" (tracked from other scans); an ambiguous peak is filled, its symbols side by side
        phases = [(names.get(k, k), styles.get(k, ("#111827", "circle"))[0], styles.get(k, ("#111827", "circle"))[1], False)
                  for k in keys]  # fmt: skip
        out.append(xp.PeakMark(lab.two_theta, phases, hover, ambiguous=lab.ambiguous, keys=keys))
    return out


def weak_marks(weak: list[Any], styles: dict[str, tuple[str, str]], hidden: set[str] | frozenset[str] = frozenset()) -> list[xp.PeakMark]:
    """The hollow symbols of the weak peaks of a scan (round 1123g; ``core.xrd.tracking.WeakPeak``): hover "weak: 2.6σ, tracked from
    5 of 7 scans"."""
    out = []
    for w in weak:
        if w.key in hidden:
            continue
        color, symbol = styles.get(w.key, ("#111827", "circle"))
        hover = f"2θ {w.two_theta:.3f}°<br>{html.escape(w.name)}{f' ({html.escape(w.hkl)})' if w.hkl else ''}<br>{html.escape(w.hover())}"
        out.append(xp.PeakMark(w.two_theta, [(w.name, color, symbol, True)], hover, keys=[w.key]))
    return out


#: round 1123h: how weak (tracked) peaks are drawn: hollow with their own "(weak)" legend entry, like the detected ones, or not at all
WEAK_STYLES = ("hollow", "same", "hide")


def weak_style(settings: dict[str, Any] | None) -> str:
    value = str((settings or {}).get("weak_style") or "hollow")
    return value if value in WEAK_STYLES else "hollow"


def track_settings(settings: dict[str, Any] | None) -> tuple[bool, bool]:
    """``(track across scans, include weak peaks in the semi-quantification)`` (round 1123g; defaults ON / OFF)."""
    d = settings or {}
    return bool(d.get("track", True)), bool(d.get("include_weak", False))


def _identify_traces(
    svc: XrdService, traces: list[xp.Trace], kept: list[XrdScan], processing: ProcSel, refs: list[str], settings: dict[str, Any] | None,
    notes: list[str], signals: dict[str, Any] | None = None, kind: str = "xrd_cascade",
) -> tuple[dict[str, tuple[str, Any]], dict[str, tuple[str, str]]]:  # fmt: skip
    """Identify every drawn scan and put its symbols on its trace; returns ``(identifications, phase styles)``. With ``signals`` (a
    dict), each scan's semi-quantification (``core.xrd.semiquant.ScanSignals``) is put in it by scan id."""
    styles = stable_phase_styles(svc, refs)  # 1123h: each phase keeps its symbol and colour (stored in the project)
    out: dict[str, tuple[str, Any]] = {}
    if not settings or not settings.get("enabled"):
        return out, styles
    if not refs:
        notes.append("Identify peaks: tick reference phases (CIF or measured) first.")
        return out, styles
    hidden, unknown = hidden_phases(settings), show_unidentified(settings, kind)
    sources = {rid: svc.reference_source(rid) for rid in refs if svc.reference_exists(rid)}
    patterns: dict[str, Any] = {}
    by_scan: dict[str, tuple[xp.Trace, XrdScan]] = {}
    for tr, scan in zip(traces, kept, strict=True):
        ident, n, sig = identify_scan_signals(svc, scan, pick(processing, scan.scan_id), refs, settings, processing, signals is not None,
                                              pattern_out=patterns)  # fmt: skip
        notes.extend(n)
        if ident is not None:
            tr.marks = identification_marks(ident, styles, hidden, unknown, sources)
            out[scan.scan_id] = (scan.name, ident)
            by_scan[scan.scan_id] = (tr, scan)
            if signals is not None and sig is not None:
                signals[scan.scan_id] = sig
    track, include_weak = track_settings(settings)
    if track and len(out) >= 2:  # 1123g: reflections identified in half of the scans are looked for in the others at 2σ
        _track_weak(out, by_scan, patterns, settings, styles, hidden, signals if include_weak else None, notes)
    return out, styles  # the caveat ("a hint, not proof") is shown under the results and in the CSV


def _track_weak(
    out: dict[str, tuple[str, Any]], by_scan: dict[str, tuple[xp.Trace, XrdScan]], patterns: dict[str, Any], settings: dict[str, Any] | None,
    styles: dict[str, tuple[str, str]], hidden: set[str], signals: dict[str, Any] | None, notes: list[str],
) -> None:  # fmt: skip
    """The weak peaks of the cross-scan tracking (``core.xrd.tracking``): on each identification (``ident.weak``), drawn hollow on its
    trace, and (``signals`` given = "Include weak peaks") added to the scan's semi-quantification."""
    from kabal.core.xrd.semiquant import peak_areas, with_weak_peaks
    from kabal.core.xrd.tracking import ScanPattern, track_weak_peaks

    st = identify_settings(settings)
    pats = {
        sid: ScanPattern(np.asarray(patterns[sid].two_theta), np.asarray(patterns[sid].final), float(scan.wavelength.ka1))  # type: ignore[union-attr]
        for sid, (_tr, scan) in by_scan.items() if sid in patterns and scan.has_wavelength
    }  # fmt: skip
    try:
        weak = track_weak_peaks({sid: out[sid][1] for sid in pats}, pats, st.tolerance_deg, st.zero_shift_deg)
    except Exception:  # an extra layer of hints: never stops the figure; logged and said
        logger.exception("Cross-scan tracking failed")
        notes.append("Cross-scan tracking of weak peaks could not run (see the log).")
        return
    for sid, found in weak.items():
        if not found:
            continue
        tr, _scan = by_scan[sid]
        out[sid][1].weak = list(found)
        style = weak_style(settings)
        if style != "hide":  # 1123h: Hollow (default) | Same as detected | Hide (still counted)
            marks = weak_marks(found, styles, hidden)
            if style == "same":
                marks = [xp.PeakMark(m.two_theta, [(n, c, s, False) for n, c, s, _h in m.phases], m.hover, keys=m.keys) for m in marks]
            tr.marks = [*tr.marks, *marks]
        if signals is not None and sid in signals:
            res = patterns[sid]
            areas = peak_areas(res.two_theta, res.corrected, [w.two_theta for w in found], [WEAK_FWHM_DEG] * len(found), res.raw)
            signals[sid] = with_weak_peaks(signals[sid], [(w.key, w.name, a) for w, a in zip(found, areas, strict=True)])


#: the integration width assumed for a weak peak (its FWHM cannot be measured at 2σ), degrees 2θ
WEAK_FWHM_DEG = 0.15


def detect_scan_peaks(
    res: Any, prominence: float, min_distance: float, poisson_k: float | None = pk.POISSON_K
) -> pk.PoissonResult:
    """Peaks of a processed pattern: prominence / noise floor first, then the counting-statistics test (height above the baseline
    greater than k x sqrt(raw counts))."""
    found = pk.detect_peaks(res.two_theta, res.final, prominence, min_distance)
    return pk.poisson_filter(found, res.corrected, res.raw, poisson_k)


def peak_count_note(result: pk.PoissonResult, poisson_k: float | None) -> str:
    if not poisson_k:
        return f"{result.n_before} peak(s) found (counting-statistics test off)."
    return f"{result.n_before} peak(s) found before the counting-statistics test, {result.n_after} after it (height above baseline > {poisson_k:g} x sqrt(raw counts))."


def processing_from_dict(d: dict[str, Any] | None) -> ProcessingParams:
    """ProcessingParams from the ``analysis.processing`` group of a spec (unknown keys ignored)."""
    if not d:
        return ProcessingParams()
    names = set(ProcessingParams.__dataclass_fields__) - {"extra"}
    return ProcessingParams(**{k: v for k, v in d.items() if k in names})


def processing_to_dict(p: ProcessingParams) -> dict[str, Any]:
    d = {k: getattr(p, k) for k in ProcessingParams.__dataclass_fields__ if k != "extra"}
    return d


#: What a figure function takes as processing: one setting for every scan, or ``{scan_id: setting}`` (a scan missing from it is drawn as measured)
ProcSel = ProcessingParams | dict[str, ProcessingParams]


def pick(sel: ProcSel, scan_id: str) -> ProcessingParams:
    """The processing of one scan out of a :data:`ProcSel`."""
    return sel.get(scan_id, ProcessingParams()) if isinstance(sel, dict) else sel


#: "Normalise patterns to" of Compare and of the Experiment card (``scan`` = each scan's own active normalisation)
NORMALISE_CHOICES = {
    "Maximum": "max", "Area": "area", "Reference peak (area)": "ref_area", "Counts per second": "cps", "None": "none",
    "As processed in each scan": "scan",
}  # fmt: skip
CPS_DISABLED_TIP = (
    "Counts per second needs the counting time (s per point) of every scan shown: set it in the scan's properties, "
    "or with Library ▸ Actions ▸ Set counting time…"
)


def missing_counting_time(svc: XrdService, scan_ids: list[str]) -> list[str]:
    """Names of the scans (of ``scan_ids``) that have no counting time."""
    out = []
    for sid in scan_ids:
        s = svc.store.get_scan(sid)
        if s is not None and not s.time_per_step_s:
            out.append(s.name)
    return out


def set_cps_availability(widget: Any, svc: XrdService | None, scan_ids: list[str], description: str) -> None:
    """Enable the "Counts per second" option of a normalisation ``Select`` only when every scan has a counting time; when it is
    disabled the widget's tooltip says why. A selected "cps" stays selected (the figure then reports the missing time)."""
    missing = missing_counting_time(svc, scan_ids) if svc is not None else []
    widget.disabled_options = ["cps"] if missing else []
    widget.description = (
        description + " — " + CPS_DISABLED_TIP + f" (missing: {', '.join(missing[:4])}{'…' if len(missing) > 4 else ''})"
        if missing
        else description
    )


def counting_time_note(svc: XrdService, sel: ProcSel, scan_ids: list[str]) -> str | None:
    """A visible warning when patterns shown as counts (normalisation None) were measured with different counting times."""
    if len(scan_ids) < 2:
        return None
    norms = {v.normalise for v in sel.values()} if isinstance(sel, dict) else {sel.normalise}
    if norms != {"none"}:
        return None
    times: dict[float, list[str]] = {}
    for sid in scan_ids:
        s = svc.store.get_scan(sid)
        if s is not None and s.time_per_step_s:
            times.setdefault(float(s.time_per_step_s), []).append(s.name)
    if len(times) < 2:
        return None
    parts = "; ".join(f"{t:g} s: {', '.join(n)}" for t, n in sorted(times.items()))
    return (
        f"⚠ These scans were counted for different times per point ({parts}): as raw counts their intensities are not "
        "comparable. Choose Counts per second."
    )


def _is_normalised(p: ProcSel) -> bool:
    if isinstance(p, dict):
        return bool(p) and all(v.normalise != "none" for v in p.values())
    return p.normalise != "none"


def norm_revision(fig: Any, sel: ProcSel) -> Any:
    """Append the normalisation of ``sel`` to the figure's ``uirevision``: a y zoom made on counts must not be kept once the patterns
    are normalised (the curves would sit outside the kept range and the change would look like it had no effect)."""
    vals = sorted({v.normalise for v in sel.values()}) if isinstance(sel, dict) else [sel.normalise]
    fig.update_layout(uirevision=f"{fig.layout.uirevision or ''}-n:{'+'.join(vals)}")
    return cps_axis_titles(fig, sel)


def cps_axis_titles(fig: Any, sel: ProcSel) -> Any:
    """When every pattern is in counts per second the y titles say so (not "a.u." / "Relative intensity")."""
    vals = {v.normalise for v in sel.values()} if isinstance(sel, dict) else {sel.normalise}
    if vals != {"cps"}:
        return fig

    def _retitle(ax: Any) -> None:
        t = ax.title.text if ax.title is not None else None
        if t:
            for old in ("Intensity (a.u.)", "Relative intensity", "Intensity (counts)"):
                t = t.replace(old, "Intensity (counts/s)")
            ax.title.text = t

    fig.for_each_yaxis(_retitle)
    return fig


def _count_noted(svc: XrdService, sel: ProcSel, scan_ids: list[str], notes: list[str]) -> list[str]:
    """``notes`` with the different-counting-times warning first (when it applies)."""
    note = counting_time_note(svc, sel, scan_ids)
    return [note, *notes] if note else notes


def without_normalisation(sel: ProcSel) -> ProcSel:
    """The same selection with the normalisation stage off (the heatmap normalises its rows itself)."""
    if isinstance(sel, dict):
        return {k: replace(v, normalise="none") for k, v in sel.items()}
    return replace(sel, normalise="none")


def window_for_scan(scan: XrdScan | None, q_window: tuple[float, float] | list[float] | None) -> tuple[float, float] | None:
    """A project window stored in Q (Å⁻¹) as degrees 2θ for ONE scan, with that scan's own wavelength (Cu Kα1 when the scan has none,
    which is what the controls show a window in then). ``None`` when there is no window or it does not exist for this radiation."""
    from kabal.core.xrd.geometry import DEFAULT_WAVELENGTH_A, window_from_q

    if not q_window:
        return None
    lam = float(scan.wavelength.ka1) if (scan is not None and scan.has_wavelength and scan.wavelength.ka1) else DEFAULT_WAVELENGTH_A
    return window_from_q(float(q_window[0]), float(q_window[1]), "2theta", lam)


def scan_selection(
    svc: XrdService,
    scan_ids: list[str],
    per_scan: dict[str, Any] | None,
    fallback: ProcessingParams,
    raw: list[str] | None = None,
    normalise: str = "scan",
    from_stored: bool = False,
    versions: dict[str, str] | None = None,
    norm_window: tuple[float, float] | list[float] | None = None,
    norm_window_q: tuple[float, float] | list[float] | None = None,
) -> dict[str, ProcessingParams]:
    """``{scan_id: ProcessingParams}`` of a comparison.

    Each scan takes, in this order: the processing captured with the panel (``per_scan``), else its own stored processing when
    ``from_stored`` (a live Compare view), else ``fallback`` (the single setting of a spec made before Phase 11c). Scans listed in
    ``raw`` are used as measured. ``normalise`` other than ``scan`` puts every pattern on the same scale (``max`` / ``area`` / ``none``).

    The "Reference peak (area)" window comes as ``norm_window_q`` (Q, Å⁻¹; each scan converts it with its own wavelength) or, for a
    panel saved before 2026-11-18, as ``norm_window`` (degrees 2θ, the same for every scan).
    """
    out: dict[str, ProcessingParams] = {}
    for sid in scan_ids:
        if sid in (raw or []):
            prm = ProcessingParams()
        elif per_scan and sid in per_scan:
            prm = processing_from_dict(per_scan[sid])
        elif versions and sid in versions and svc.store.get_version(sid, versions[sid]) is not None:
            prm = svc.store.get_version(sid, versions[sid]).processing  # type: ignore[union-attr]  # a saved processed pattern of the scan
        elif from_stored:
            scan = svc.store.get_scan(sid)
            prm = scan.processing if scan is not None else fallback
        else:
            prm = fallback
        if normalise != "scan":
            win = None
            if normalise == "ref_area":
                win = window_for_scan(svc.store.get_scan(sid), norm_window_q) if norm_window_q else (tuple(norm_window) if norm_window else None)
            prm = replace(prm, normalise=normalise, norm_peak_two_theta=None, norm_window=win)
        out[sid] = prm
    return out


def _need_wavelength(axis: str, scans: list[XrdScan]) -> str | None:
    if axis != "2theta" and any(not s.has_wavelength for s in scans):
        names = ", ".join(s.name for s in scans if not s.has_wavelength)
        return f"The {axis} axis needs the X-ray wavelength; set the radiation of: {names}."
    return None


def _trace(
    svc: XrdService, scan: XrdScan, prm: ProcSel, color: str | None = None, label: str | None = None
) -> xp.Trace:
    res = svc.pattern(scan.scan_id, pick(prm, scan.scan_id))
    return xp.Trace(
        label or scan.name, res.two_theta, res.final, scan.wavelength if scan.has_wavelength else None, color
    )


def _guard(fn: Any, *args: Any, **kwargs: Any) -> FigureOut:
    """Run a figure function; turn the expected failures into a message figure with a note."""
    try:
        return fn(*args, **kwargs)
    except (WavelengthRequired, XrdStoreError, ValueError) as exc:
        return FigureOut(xp.message_figure(str(exc)), [str(exc)])


# -------------------------------------------------------------------------------------------------------- single pattern


def figure_pattern(
    svc: XrdService,
    scan_id: str,
    processing: ProcessingParams,
    axis: str = "2theta",
    window: list[float] | None = None,
    log_y: bool = False,
    show_peaks: bool = False,
    peak_prominence: float = DEFAULT_PEAK_PROMINENCE,
    peak_min_distance: float = DEFAULT_PEAK_MIN_DISTANCE,
    references: list[str] | None = None,
    show_raw: bool = False,
    show_grid: bool = False,
    legend_position: str = "auto",
    poisson_k: float | None = pk.POISSON_K,
    identify: dict[str, Any] | None = None,
    show_sticks: bool = True,
    ref_display: dict[str, Any] | None = None,
) -> FigureOut:
    """One scan's pattern. ``show_sticks`` (round 1123e, "Reference sticks: Show | Hide"): False leaves out the reference lanes (the
    pattern takes their height); the identification symbols and their legend stay."""
    return _guard(
        _figure_pattern, svc, scan_id, processing, axis, window, log_y, show_peaks, peak_prominence, peak_min_distance,
        references or [], show_raw, show_grid, legend_position, poisson_k, identify, show_sticks, ref_display,
    )  # fmt: skip


def _figure_pattern(
    svc: XrdService, scan_id: str, processing: ProcessingParams, axis: str, window: list[float] | None, log_y: bool, show_peaks: bool,
    prominence: float, min_distance: float, references: list[str], show_raw: bool, show_grid: bool, legend_position: str,
    poisson_k: float | None = pk.POISSON_K, identify: dict[str, Any] | None = None, show_sticks: bool = True,
    ref_display: dict[str, Any] | None = None,
) -> FigureOut:  # fmt: skip
    scan = svc.store.require_scan(scan_id)
    msg = _need_wavelength(axis, [scan])
    if msg:
        return FigureOut(xp.message_figure(msg), [msg], axis)
    res = svc.pattern(scan_id, processing)
    notes = list(res.notes)
    traces = [xp.Trace(scan.name, res.two_theta, res.final, scan.wavelength if scan.has_wavelength else None)]
    if show_raw and processing != ProcessingParams():
        raw = res.raw / res.norm_factor if res.norm_factor else res.raw
        traces.append(xp.Trace("raw", res.two_theta, raw, scan.wavelength if scan.has_wavelength else None, "#9ca3af"))
    found: list[pk.DetectedPeak] = []
    counts = None
    if show_peaks:
        detected = detect_scan_peaks(res, prominence, min_distance, poisson_k)
        found, counts = detected.kept, (detected.n_before, detected.n_after)
        notes.append(peak_count_note(detected, poisson_k))
    sticks = []
    if references and show_sticks:
        if not scan.has_wavelength:
            notes.append("Reference phases need the X-ray wavelength; set the radiation of this scan.")
        else:
            for i, rid in enumerate(shown_refs(references, identify)):  # round 1128: a phase hidden with its eye toggle draws no sticks
                try:
                    sticks.append(
                        (
                            with_info(svc, rid, svc.stick(rid, scan.wavelength, (float(res.two_theta[0]), float(res.two_theta[-1])))),
                            stable_phase_styles(svc, references)[rid][0],  # 1123h: the phase's own colour
                        )
                    )
                except Exception as exc:  # noqa: BLE001 - a broken library entry must not hide the pattern
                    notes.append(f"Reference {rid} could not be drawn: {exc}")
    idents, styles = _identify_traces(svc, traces[:1], [scan], processing, references, identify, notes, kind="xrd_pattern")
    fig = xp.build_pattern_figure(
        traces, axis, window, log_y, show_grid, [(f.two_theta, f.height) for f in found] or None, None, sticks or None,
        legend_position, _is_normalised(processing), ref_display=ref_display,
    )  # fmt: skip
    return FigureOut(cps_axis_titles(fig, processing), notes, axis, found, peak_counts=counts, identifications=idents, phase_styles=styles)


# -------------------------------------------------------------------------------------------------------------- baseline


def figure_baseline(
    svc: XrdService,
    scan_id: str,
    processing: ProcessingParams,
    candidates: dict[str, ProcessingParams],
    axis: str = "2theta",
    window: list[float] | None = None,
    show_grid: bool = False,
    full_height: bool = False,
) -> FigureOut:
    return _guard(_figure_baseline, svc, scan_id, processing, candidates, axis, window, show_grid, full_height)


def _figure_baseline(svc: XrdService, scan_id: str, processing: ProcessingParams, candidates: dict[str, ProcessingParams], axis: str,
                     window: list[float] | None, show_grid: bool, full_height: bool) -> FigureOut:  # fmt: skip
    from kabal.core.xrd.processing import baseline_comparison

    scan = svc.store.require_scan(scan_id)
    msg = _need_wavelength(axis, [scan])
    if msg:
        return FigureOut(xp.message_figure(msg), [msg], axis)
    # the comparison starts from the pattern after the holder background and Kα2 stripping, before any baseline
    stage = replace(processing, baseline="none", smooth=False, normalise="none")
    res = svc.pattern(scan_id, stage)
    comp = baseline_comparison(res.two_theta, res.after_ka2, candidates)
    # the preview sits beside the smoothing controls: when smoothing is on, the smoothed pattern is drawn over the measured one
    smoothed = None
    if processing.smooth:
        sm = svc.pattern(scan_id, replace(processing, baseline="none", normalise="none"))
        smoothed = (sm.smoothed, f"smoothed ({processing.smooth_window}/{processing.smooth_order})")
    fig = xp.build_baseline_figure(
        res.two_theta,
        res.after_ka2,
        comp,
        axis,
        window,
        scan.wavelength if scan.has_wavelength else None,
        show_grid,
        clip_to_baselines=not full_height,
        smoothed=smoothed,
    )
    notes = list(res.notes)
    if not full_height:
        notes.append(
            "The top panel is cut off just above the baselines so that they can be compared; tick “Show full peak height” to see the peaks."
        )
    return FigureOut(fig, notes, axis)


# -------------------------------------------------------------------------------------------------------------- peaks


def fit_scan_peaks(
    svc: XrdService, scan_id: str, processing: ProcessingParams, prominence: float, min_distance: float, fit_window: float, mode: str,
    positions: list[float] | None = None, poisson_k: float | None = pk.POISSON_K,
) -> tuple[list[pk.DetectedPeak], list[pk.PeakFit]]:  # fmt: skip
    """Detect (on the displayed pattern) and fit (on the baseline-corrected, unsmoothed counts, weighted by the counting
    statistics of the raw counts) the reflections of a scan."""
    res = svc.pattern(scan_id, processing)
    found = detect_scan_peaks(res, prominence, min_distance, poisson_k).kept
    starts = positions if positions is not None else [f.two_theta for f in found]
    sigma = np.sqrt(np.maximum(res.raw, 1.0))
    fits = pk.fit_peaks(res.two_theta, res.corrected, starts, fit_window, mode, sigma) if starts else []
    return found, fits


def figure_peaks(
    svc: XrdService, scan_id: str, processing: ProcessingParams, prominence: float, min_distance: float, fit_window: float, mode: str,
    axis: str = "2theta", window: list[float] | None = None, show_grid: bool = False, poisson_k: float | None = pk.POISSON_K,
) -> FigureOut:  # fmt: skip
    def _do() -> FigureOut:
        scan = svc.store.require_scan(scan_id)
        msg = _need_wavelength(axis, [scan])
        if msg:
            return FigureOut(xp.message_figure(msg), [msg], axis)
        res = svc.pattern(scan_id, processing)
        detected = detect_scan_peaks(res, prominence, min_distance, poisson_k)
        found = detected.kept
        _f, fits = fit_scan_peaks(
            svc, scan_id, processing, prominence, min_distance, fit_window, mode, poisson_k=poisson_k
        )
        # fits are in counts of the corrected pattern: draw them over the corrected (not normalised) curve
        trace = xp.Trace(scan.name, res.two_theta, res.corrected, scan.wavelength if scan.has_wavelength else None)
        fig = xp.build_pattern_figure([trace], axis, window, False, show_grid, [(f.two_theta, float(res.corrected[f.index])) for f in found] or None,
                                      fits, None, "auto", False)  # fmt: skip
        return FigureOut(
            fig,
            [*res.notes, peak_count_note(detected, poisson_k)],
            axis,
            found,
            fits,
            (detected.n_before, detected.n_after),
        )

    return _guard(_do)


# ------------------------------------------------------------------------------------------------------------ compare


def _compare_traces(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, axis: str
) -> tuple[list[xp.Trace], str, list[str], list[XrdScan]]:
    scans = [svc.store.require_scan(s) for s in scan_ids]
    plan_axis, included, notes = comparison_plan([s.wavelength if s.has_wavelength else None for s in scans])
    use_axis = axis
    if plan_axis == "d" and axis == "2theta":
        use_axis = "d"
    if any(not scans[i].has_wavelength for i in included) and use_axis != "2theta":
        use_axis = "2theta"
    kept = [scans[i] for i in included]
    traces = [_trace(svc, s, processing, xp.get_dataset_color(i)) for i, s in enumerate(kept)]
    return traces, use_axis, notes, kept


def figure_compare(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, axis: str = "2theta", window: list[float] | None = None,
    log_y: bool = False, show_grid: bool = False, legend_position: str = "auto", references: list[str] | None = None,
    measured_mode: str = "sticks", show_sticks: bool = True, ref_display: dict[str, Any] | None = None,
) -> FigureOut:  # fmt: skip
    """Overlay: every pattern on one shared baseline; the reference phases (``references``) in lanes under the patterns (``show_sticks``
    False, round 1123e: no lanes; the patterns take their height)."""

    def _do() -> FigureOut:
        traces, use_axis, notes, kept = _compare_traces(svc, scan_ids, processing, axis)
        if not traces:
            return FigureOut(xp.message_figure("Choose at least one scan."), notes)
        if use_axis != axis:
            notes.append(_axis_note(use_axis, bool(references)))
        sticks = reference_sticks(svc, references or [], kept[0], _ref_range(kept), notes, measured_mode, processing)
        bands = reference_bands(svc, references or [], notes, measured_mode, processing)
        if not show_sticks:
            sticks, bands = [], []
        fig = xp.build_pattern_figure(
            traces, use_axis, window, log_y, show_grid, None, None, sticks or None, legend_position, _is_normalised(processing),
            bands=bands or None, ref_display=ref_display,
        )  # fmt: skip
        return FigureOut(norm_revision(fig, processing), _count_noted(svc, processing, scan_ids, notes), use_axis)

    return _guard(_do)


def ref_params(svc: XrdService, ref_id: str, processing: ProcSel | None) -> ProcessingParams | None:
    """The data version a measured reference is read from: the one chosen for that scan when it is among the compared scans (a saved
    processed pattern, or the counts as measured), else ``None`` (its active processing). Library phases have none."""
    if processing is None or not svc.is_measured(ref_id):
        return None
    sid = ref_id[len("scan:") :]
    return processing.get(sid) if isinstance(processing, dict) else None


def reference_sticks(
    svc: XrdService, refs: list[str], scan: XrdScan, tt_range: tuple[float, float], notes: list[str], measured_mode: str = "sticks",
    processing: ProcSel | None = None,
) -> list[tuple[Any, str]]:  # fmt: skip
    """``(StickPattern, colour)`` for each reference (a library phase, or a measured scan as a peak list), calculated for the scan's
    wavelength; problems go to ``notes``. Measured references drawn as patterns (``measured_mode="pattern"``) are left to
    :func:`reference_bands`. The colour follows the position in ``refs``; ``processing`` picks the data version of a measured one."""
    out: list[tuple[Any, str]] = []
    if not refs:
        return out
    if not scan.has_wavelength:
        notes.append("Reference phases need the X-ray wavelength; set the radiation of the scans.")
        return out
    for i, rid in enumerate(refs):
        if not svc.reference_exists(rid):
            notes.append(
                f"measured reference {rid} no longer exists"
                if svc.is_measured(rid)
                else f"reference phase {rid} is no longer in the library"
            )
            continue
        if svc.is_measured(rid) and measured_mode == "pattern":
            continue
        try:
            out.append(
                (
                    with_info(svc, rid, svc.stick(rid, scan.wavelength, tt_range, ref_params(svc, rid, processing))),
                    stable_phase_styles(svc, refs)[rid][0],  # 1123h: the phase's own colour, the same as its markers
                )
            )
        except Exception as exc:  # noqa: BLE001 - one broken library entry must not hide the patterns
            notes.append(f"Reference {rid} could not be drawn: {exc}")
    return out


def with_info(svc: XrdService, rid: str, st: Any) -> Any:
    """``st`` with its source for the hover (round 1123e: "CIF · file · lattice" / "measured pattern · file"); the name stays."""
    from dataclasses import replace

    try:
        return replace(st, info=svc.reference_source(rid), key=rid, file=svc.reference_file(rid))  # 1123i: guide key, file name
    except Exception:  # only a hover text: logged
        logger.exception("Could not describe the reference %s", rid)
        return st


def reference_bands(
    svc: XrdService, refs: list[str], notes: list[str], measured_mode: str = "sticks", processing: ProcSel | None = None,
) -> list[tuple[str, Any, Any, Any, str]]:  # fmt: skip
    """``(name, 2θ, intensity 0-1, wavelength, colour)`` of the measured references drawn as their processed pattern (scaled)."""
    out: list[tuple[str, Any, Any, Any, str]] = []
    if measured_mode != "pattern":
        return out
    for i, rid in enumerate(refs):
        if not svc.is_measured(rid) or not svc.reference_exists(rid):
            continue
        sid = rid[len("scan:") :]
        try:
            tt, y, name = svc.measured_curve(sid, ref_params(svc, rid, processing))
        except Exception as exc:  # noqa: BLE001 - one broken scan must not hide the patterns
            notes.append(f"Measured reference {rid} could not be drawn: {exc}")
            continue
        out.append(
            (name, tt, y, svc.store.require_scan(sid).wavelength, stable_phase_styles(svc, refs)[rid][0], svc.reference_file(rid))  # 1123i
        )
    return out


def _scan_range(svc: XrdService, kept: list[XrdScan]) -> tuple[float, float]:
    return (min(float(s.two_theta_min or 0.0) for s in kept), max(float(s.two_theta_max or 180.0) for s in kept))


def _axis_note(use_axis: str, with_refs: bool) -> str:
    note = f"Drawn against {use_axis} because the scans use different (or no) wavelengths."
    if with_refs and use_axis != "2theta":
        note += " The reference reflections are placed by their d spacing, valid for every wavelength (2θ would differ per scan)."
    return note


def _ref_range(kept: list[XrdScan]) -> tuple[float, float]:
    """The 2θ range, for the FIRST scan's wavelength, over which the reference reflections are calculated: the scans' own 2θ range
    when they share one wavelength; with mixed wavelengths (drawn against d or Q) the 2θ that covers the d range of EVERY scan, so a
    reflection seen only by a scan of another wavelength is not cut off."""
    wls = {(s.wavelength.ka1 if s.has_wavelength else None) for s in kept}
    lo, hi = (min(float(s.two_theta_min or 0.0) for s in kept), max(float(s.two_theta_max or 180.0) for s in kept))
    if len(wls) <= 1 or None in wls:
        return lo, hi
    lam0 = float(kept[0].wavelength.ka1)
    d_lo = min(s.wavelength.ka1 / (2.0 * np.sin(np.radians(float(s.two_theta_max or 180.0)) / 2.0)) for s in kept)
    d_hi = max(s.wavelength.ka1 / (2.0 * np.sin(np.radians(max(float(s.two_theta_min or 0.0), 1e-3)) / 2.0)) for s in kept)
    tt_hi = 180.0 if lam0 / (2.0 * d_lo) >= 1.0 else float(2.0 * np.degrees(np.arcsin(lam0 / (2.0 * d_lo))))
    tt_lo = float(2.0 * np.degrees(np.arcsin(min(lam0 / (2.0 * d_hi), 1.0))))
    return tt_lo, tt_hi


def _label_traces(traces: list[xp.Trace], kept: list[XrdScan], seq: OrderedScans) -> None:
    """Prefix each trace's label with its order label ("D 0.50 · scan"), amber when its state / time is missing."""
    pos = {sid: k for k, sid in enumerate(seq.ids)}
    for tr, scan in zip(traces, kept, strict=True):
        k = pos.get(scan.scan_id)
        if k is None or not seq.labels[k]:
            continue
        tr.label = f"{seq.labels[k]} · {tr.label}"
        if seq.amber[k]:
            tr.label_color = AMBER


def figure_cascade(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, axis: str = "2theta", window: list[float] | None = None,
    offset: float | None = None, show_grid: bool = False, references: list[str] | None = None, measured_mode: str = "sticks",
    order: str = "potential", identify: dict[str, Any] | None = None, direction: str = "auto", y_labels: str = "intensity",
    label_text: str = "state_potential", side_names: bool = True, y_scale: float = 1.0, clip_next: bool = False,
    show_sticks: bool = True, show_scale: bool = False, ref_display: dict[str, Any] | None = None,
) -> FigureOut:  # fmt: skip
    """Cascade in ``order`` (2026-11-19: ``potential`` / ``path`` / ``acquisition``).

    ``y_scale`` / ``clip_next`` (round 1123c): the "Vertical scale ×" factor and "Clip at the next trace" (``core.xrd.stack_scale``).

    ``label_text`` (2026-11-20, second round) = what the ticks say (``core.xrd.path.LABEL_TEXTS``); long ones are cut with "…" (full
    text on hover). ``side_names``: with ``y_labels = "potential"`` also the names right of the plot (off in new panels).

    ``potential``: the lowest potential at the bottom. ``path`` / ``acquisition`` (2026-11-20): read from the TOP down (pristine at the
    top, then the path). ``y_labels`` (2026-11-20): ``intensity`` = the relative-intensity axis with the order label in front of each
    scan's name on the right (amber when the scan's state / time is missing); ``potential`` = one tick per trace at its offset baseline
    ("Pristine", "D 0.50 V", "C 1.65 V"; amber when the state is missing), no numeric scale, the names on the right; ``name`` = the scan
    names as the ticks."""

    def _do() -> FigureOut:
        seq = ordered_scans(svc, scan_ids, order, direction)
        traces, use_axis, notes, kept = _compare_traces(svc, seq.ids, processing, axis)
        notes = [*seq.notes, *notes]
        if not traces:
            return FigureOut(xp.message_figure("Choose at least one scan."), notes)
        if y_labels == "intensity":
            _label_traces(traces, kept, seq)
        signals: dict[str, Any] = {}
        idents, styles = _identify_traces(svc, traces, kept, processing, references or [], identify, notes, signals)
        ticks: list[tuple[str, bool]] | None = None
        if y_labels in ("potential", "name"):
            texts, ambers = seq.ticks(y_labels, label_text)
            pos = {sid: k for k, sid in enumerate(seq.ids)}
            ticks = [(texts[pos[s.scan_id]], ambers[pos[s.scan_id]]) for s in kept]
        if order in TOP_DOWN_ORDERS:  # the first scan of the order at the top: the builder stacks from the bottom
            traces, kept = traces[::-1], kept[::-1]
            ticks = ticks[::-1] if ticks is not None else None
        y_title = {"path": "Reaction path", "acquisition": "Acquisition order"}.get(order, "Potential") if y_labels == "potential" else (
            "Scan" if y_labels == "name" else None)  # fmt: skip
        if use_axis != axis:
            notes.append(_axis_note(use_axis, bool(references)))
        sticks = reference_sticks(svc, shown_refs(references, identify), kept[0], _ref_range(kept), notes, measured_mode, processing)
        bands = reference_bands(svc, shown_refs(references, identify), notes, measured_mode, processing)
        if not show_sticks:  # 1123e: "Reference sticks: Hide"
            sticks, bands = [], []
        fig = xp.build_cascade_figure(
            traces,
            use_axis,
            window,
            offset,
            show_grid,
            _is_normalised(processing),
            sticks=sticks or None,
            bands=bands or None,
            y_title=y_title,
            y_ticks=ticks,
            side_labels=y_labels == "intensity" or (y_labels == "potential" and side_names),
            y_scale=y_scale,
            clip_next=clip_next,
            show_scale=show_scale,
            ref_display=ref_display,
        )
        if ticks is not None and fig.layout.yaxis.tickvals is not None:  # 2026-11-21: per-sample labels (Style ▸ Titles & labels)
            pos = {sid: k for k, sid in enumerate(seq.ids)}
            set_sample_axis(fig, seq, [(s.scan_id, pos[s.scan_id]) for s in kept], list(fig.layout.yaxis.tickvals), y_labels, label_text)
        return FigureOut(norm_revision(fig, processing), _count_noted(svc, processing, scan_ids, notes), use_axis,
                         identifications=idents, phase_styles=styles, semiquant=signals)  # fmt: skip

    return _guard(_do)


# ------------------------------------------------------------------------------- ex-situ XRD at states of charge


def profile_curve(
    svc: XrdService, experiment_id: str, cycle: int, direction: str
) -> tuple[xp.ProfileCurve | None, list[str]]:
    """The voltage profile (capacity in mAh) of one half-cycle of an experiment, or ``None`` and a note saying why not."""
    from kabal.core.analysis.profiles import prepare_profile_series

    exp = svc.catalog.get_experiment(experiment_id)
    if exp is None:
        return None, [f"experiment {experiment_id} no longer exists, so there is no voltage profile"]
    df = svc.catalog.get_experiment_timeseries(experiment_id, apply_origin=False)
    if df is None or df.empty:
        return None, [f"experiment {experiment_id} has no cycling data, so there is no voltage profile"]
    traces = prepare_profile_series(df, exp, "nominal", cycle_filter=[int(cycle)], step_types=(direction,))
    if not traces:
        return None, [f"cycle {cycle} of {exp.get('name') or experiment_id} has no {direction} data"]
    t = traces[0]
    ref, _src = svc.catalog.effective_reference_electrode(experiment_id)
    sh = rel.shift_for(ref, pscale.get_scale())
    notes = [f"voltage profile: {sh.warning}"] if sh.warning else []
    return xp.ProfileCurve(
        np.asarray(t.capacity_display),
        np.asarray(t.voltage_V) + sh.offset_V,
        "Capacity (mAh)",
        f"{t.display_name} · cycle {cycle} {direction}",
        sh.label,
    ), notes


def figure_soc(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, axis: str = "2theta", window: list[float] | None = None,
    profile: dict[str, Any] | None = None, references: list[str] | None = None, show_grid: bool = False, measured_mode: str = "sticks",
    order: str = "potential", identify: dict[str, Any] | None = None, direction: str = "auto", y_labels: str = "intensity",
    label_text: str = "state_potential", side_names: bool = True, y_scale: float = 1.0, clip_next: bool = False,
    show_sticks: bool = True, show_scale: bool = False, ref_display: dict[str, Any] | None = None,
) -> FigureOut:  # fmt: skip
    """Ex-situ XRD at selected states of charge: the voltage profile and the patterns on one shared voltage axis.

    ``y_scale`` / ``clip_next`` (round 1123c): only for the stacked orders (path / acquisition); the shared voltage axis has none.

    ``y_labels`` (2026-11-20; ``path`` / ``acquisition`` only, read from the top down): ``potential`` = "Pristine", "D 0.50 V", ...;
    ``name`` = the scan names (no names on the right); ``intensity`` = the short order labels ("P 1.65", "D 0.50") as before.

    Each pattern's baseline sits at the potential of its scan (the stored one, or interpolated from the cycling data) and the profile
    has a marker at the same potential. ``profile`` = ``{experiment_id, cycle, direction}``.

    ``order`` (2026-11-19): ``potential`` (the shared voltage axis above, default); ``path`` / ``acquisition`` stack the patterns in that
    order with its labels as ticks (:func:`xp.build_soc_ordered_figure`), the profile on its own voltage axis.
    """
    if order in ("path", "acquisition"):
        return _guard(lambda: _soc_ordered(svc, scan_ids, processing, axis, window, profile, references, show_grid, measured_mode, order,
                                           identify, direction, y_labels, label_text, side_names, y_scale, clip_next, show_sticks,
                                           show_scale, ref_display))  # fmt: skip

    def _do() -> FigureOut:
        traces, use_axis, notes, kept = _compare_traces(svc, scan_ids, processing, axis)
        signals: dict[str, Any] = {}
        idents, styles = _identify_traces(svc, traces, kept, processing, references or [], identify, notes, signals)
        items: list[tuple[xp.Trace, float]] = []
        flagged = 0
        infos = [svc.potential(scan) for scan in kept]
        pot_values, pot_label = scaled_potentials(infos, notes)
        for tr, scan, pot, value in zip(traces, kept, infos, pot_values, strict=True):
            if value is None:
                notes.append(f"{scan.name}: no potential ({pot.note}), left out")
                continue
            flagged += int(pot.flagged)
            items.append((tr, float(value)))
        if not items:
            msg = "None of the chosen scans has a potential. Set it in the scan's properties, or link the scan to an experiment with cycling data."
            return FigureOut(xp.message_figure(msg), [msg, *notes])
        if flagged:
            notes.append(
                f"{flagged} potential(s) are interpolated from the cycling data at the scan time (assumes the instrument clocks agree)."
            )
        if use_axis != axis:
            notes.append(f"Drawn against {use_axis} because the scans use different (or no) wavelengths.")
        curve = None
        if profile and profile.get("experiment_id"):
            curve, pnotes = profile_curve(
                svc,
                str(profile["experiment_id"]),
                int(profile.get("cycle") or 1),
                str(profile.get("direction") or "charge"),
            )
            notes += pnotes
            if curve is not None and curve.scale_label != pot_label:
                pot_label = rel.common_label([pot_label, curve.scale_label])
                notes.append(
                    "The scans and the voltage profile are against different references; choose “vs Li+/Li” to put them on one scale."
                )
            if curve is not None:
                outside = [tr.label for tr, e in items if not (curve.voltage.min() <= e <= curve.voltage.max())]
                if outside:
                    notes.append("Outside the voltage range of this half-cycle (marked x): " + ", ".join(outside))
        else:
            notes.append(
                "No voltage profile chosen: pick the experiment, cycle and direction to show it beside the patterns."
            )
        pots = sorted(e for _t, e in items)
        span = (max(pots) - min(pots)) or 1.0
        if any(b - a < 0.02 * span for a, b in pairwise(pots)):
            notes.append(
                "Some scans have almost the same potential: their patterns overlap on the shared voltage axis (use the cascade instead)."
            )
        sticks = reference_sticks(
            svc, shown_refs(references, identify), kept[0], _scan_range(svc, kept), notes, measured_mode, processing
        )
        bands = reference_bands(svc, shown_refs(references, identify), notes, measured_mode, processing)
        if not show_sticks:  # 1123e: "Reference sticks: Hide"
            sticks, bands = [], []
        fig = xp.build_soc_figure(
            items, curve, use_axis, window, sticks or None, show_grid, bands=bands or None, potential_label=pot_label,
            ref_display=ref_display,
        )
        return FigureOut(norm_revision(fig, processing), _count_noted(svc, processing, scan_ids, notes), use_axis,
                         identifications=idents, phase_styles=styles, semiquant=signals)  # fmt: skip

    return _guard(_do)


def _soc_ordered(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, axis: str, window: list[float] | None, profile: dict[str, Any] | None,
    references: list[str] | None, show_grid: bool, measured_mode: str, order: str, identify: dict[str, Any] | None = None,
    direction: str = "auto", y_labels: str = "intensity", label_text: str = "state_potential", side_names: bool = True,
    y_scale: float = 1.0, clip_next: bool = False, show_sticks: bool = True, show_scale: bool = False,
    ref_display: dict[str, Any] | None = None,
) -> FigureOut:  # fmt: skip
    seq = ordered_scans(svc, scan_ids, order, direction)
    texts, tick_amber = seq.ticks(y_labels, label_text)
    traces, use_axis, notes, kept = _compare_traces(svc, seq.ids, processing, axis)
    notes = [*seq.notes, *notes]
    if not traces:
        return FigureOut(xp.message_figure("Choose at least one scan."), notes)
    signals: dict[str, Any] = {}
    idents, styles = _identify_traces(svc, traces, kept, processing, references or [], identify, notes, signals)
    if use_axis != axis:
        notes.append(f"Drawn against {use_axis} because the scans use different (or no) wavelengths.")
    pot_values, pot_label = scaled_potentials([svc.potential(s) for s in kept], notes)
    pos = {sid: k for k, sid in enumerate(seq.ids)}
    items = []
    for tr, scan, e in zip(traces, kept, pot_values, strict=True):
        k = pos[scan.scan_id]
        if texts:
            items.append(xp.OrderedPattern(tr, e, seq.labels[k], tick_amber[k], texts[k]))
        else:
            items.append(xp.OrderedPattern(tr, e, seq.labels[k], seq.amber[k]))
    items.reverse()  # 2026-11-20: the first scan of the order at the top (the builder stacks from the bottom)
    curve = None
    if profile and profile.get("experiment_id"):
        curve, pnotes = profile_curve(svc, str(profile["experiment_id"]), int(profile.get("cycle") or 1), str(profile.get("direction") or "charge"))
        notes += pnotes
    title = "Reaction path" if order == "path" else "Acquisition order"
    notes.append(f"Patterns stacked in {title.lower()} order; the voltage profile keeps its own axis (one potential can occur on both branches).")
    sticks = reference_sticks(svc, shown_refs(references, identify), kept[0], _scan_range(svc, kept), notes, measured_mode, processing)
    bands = reference_bands(svc, shown_refs(references, identify), notes, measured_mode, processing)
    if not show_sticks:  # 1123e: "Reference sticks: Hide"
        sticks, bands = [], []
    title = "Scan" if y_labels == "name" else title
    fig = xp.build_soc_ordered_figure(items, curve, use_axis, window, sticks or None, show_grid, bands or None, pot_label, title,
                                      side_labels=y_labels == "intensity" or (y_labels == "potential" and side_names),
                                      y_scale=y_scale, clip_next=clip_next, show_scale=show_scale, ref_display=ref_display)  # fmt: skip
    return FigureOut(norm_revision(fig, processing), _count_noted(svc, processing, scan_ids, notes), use_axis,
                     identifications=idents, phase_styles=styles, semiquant=signals)  # fmt: skip


def _same_sample(a: XrdScan, b: XrdScan) -> bool:
    """Two scans are the same sample when they belong to the same experiment (else, when they carry the same sample name)."""
    if a.experiment_id or b.experiment_id:
        return a.experiment_id == b.experiment_id
    return (a.sample_name or "").casefold() == (b.sample_name or "").casefold()


def figure_diff(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, reference_id: str | None, axis: str = "2theta", window: list[float] | None = None,
    offset: float | None = None, show_grid: bool = False, align: bool = False, smooth: int = 0,
) -> FigureOut:  # fmt: skip
    """Every chosen scan against a reference scan (for example the pristine one), one stacked pair per scan: the scan and the reference
    overlaid on top, their difference (with a zero line, one common scale for all scans) below.

    Both patterns are processed as chosen and are put on the same scale (when they are not normalised the same way, each is divided
    by its maximum; both un-normalised give a difference in counts); the reference is interpolated onto the 2θ points of each scan. ``align`` first shifts each scan in 2θ to the
    reference (cross-correlation, the shift is part of the label), ``smooth`` (points, 0 = off) smooths the difference. The scans must
    share one wavelength: a difference between different wavelengths has no meaning on a 2θ axis. ``offset`` is unused (kept so that
    panels made before the stacked layout still open).
    """
    from kabal.core.xrd.difference import MAX_SHIFT_DEG, difference, estimate_shift

    def _do() -> FigureOut:
        if not reference_id:
            msg = "Choose the reference scan (for example the pristine one) to subtract."
            return FigureOut(xp.message_figure(msg), [msg])
        ids = [s for s in scan_ids if s != reference_id]
        if not ids:
            msg = "Choose at least one scan besides the reference."
            return FigureOut(xp.message_figure(msg), [msg])
        ref = svc.store.get_scan(reference_id)
        if ref is None:
            msg = "The reference scan no longer exists."
            return FigureOut(xp.message_figure(msg), [msg])
        scans = [svc.store.require_scan(s) for s in ids]
        plan_axis, _inc, notes = comparison_plan([s.wavelength if s.has_wavelength else None for s in [ref, *scans]])
        if plan_axis == "d":
            msg = "A difference needs scans with the same wavelength."
            return FigureOut(xp.message_figure(msg), [msg, *notes])
        rpat = svc.pattern(reference_id, pick(processing, reference_id))
        panels = []
        same_norm = True
        for i, s in enumerate(scans):
            pat = svc.pattern(s.scan_id, pick(processing, s.scan_id))
            ry, sy = np.asarray(rpat.final, dtype=float), np.asarray(pat.final, dtype=float)
            if rpat.params.normalise != pat.params.normalise:  # both "none": the difference is in counts, as chosen
                same_norm = False
                ry = ry / (float(np.nanmax(ry)) or 1.0)  # same scale: each pattern divided by its own maximum
                sy = sy / (float(np.nanmax(sy)) or 1.0)
            shift = estimate_shift(rpat.two_theta, ry, pat.two_theta, sy) if align else 0.0
            x, ref_i, diff = difference(rpat.two_theta, ry, pat.two_theta, sy, shift, smooth)
            if not np.isfinite(diff).all():
                notes.append(f"{s.name}: outside the range of the reference scan, not compared there")
            if align and abs(shift) >= 0.95 * MAX_SHIFT_DEG:
                notes.append(
                    f"{s.name}: the 2θ shift found ({shift:+.2f}°) is at the search limit; check the alignment."
                )
            if not _same_sample(s, ref):
                notes.append(f"{s.name} and the reference “{ref.name}” are different samples (experiment {s.experiment_id or 'none'} vs {ref.experiment_id or 'none'}): "
                             "the difference contains the difference between the samples, not only the change of one.")  # fmt: skip
            panels.append(
                xp.DiffPanel(
                    s.name,
                    x,
                    sy,
                    ref_i,
                    diff,
                    s.wavelength if s.has_wavelength else None,
                    xp.get_dataset_color(i),
                    shift if align else None,
                )
            )
        if not same_norm:
            notes.append(
                "The patterns were not normalised the same way: each was divided by its maximum so that they share a scale (choose a normalisation to control this)."
            )
        use_axis = axis if all(s.has_wavelength for s in [ref, *scans]) else "2theta"
        if use_axis != axis:
            notes.append("Drawn against 2θ because a scan has no wavelength.")
        if smooth >= 5:
            notes.append(
                f"The difference is smoothed (Savitzky–Golay, {int(smooth) | 1} points); the overlaid patterns are not."
            )
        fig = xp.build_difference_figure(
            panels,
            ref.name,
            use_axis,
            window,
            show_grid,
            "Relative intensity" if _is_normalised(processing) or not same_norm else "Intensity (counts)",
        )
        ids = [*scan_ids, *([reference_id] if reference_id and reference_id not in scan_ids else [])]
        return FigureOut(norm_revision(fig, processing), _count_noted(svc, processing, ids, notes), use_axis)

    return _guard(_do)


def figure_heatmap(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, window: list[float] | None = None, norm: dict[str, Any] | None = None,
    color_scale: str = "sqrt", show_grid: bool = False, axis: str = "2theta", order: str = "potential", direction: str = "auto",
    y_labels: str = "intensity", label_text: str = "state_potential",
) -> FigureOut:  # fmt: skip
    """Heatmap of the scans against their potential (``order = "potential"``, the default) or, one row per scan, in reaction-path or
    acquisition order (2026-11-19; the order labels are the y ticks, amber when the scan's state / time is missing; 2026-11-20: the
    first scan of the order is the top row, and ``y_labels`` = ``potential`` / ``name`` gives "D 0.50 V" / the scan names as the ticks,
    ``intensity`` the "D 0.50 · name" labels as before). The rows are normalised (REQUIRED: area / maximum / internal reference peak)
    and the figure says that the intensities are relative.

    ``axis`` (2026-11-18): ``2theta`` (the scans must share one wavelength), or ``Q`` / ``d``: every scan is converted with its OWN
    wavelength, so Cu and Mo scans can share one map. Then ``window`` (degrees 2θ, as the navigator keeps it) is converted with the first
    scan's wavelength, and the peak / reference-peak normalisations (typed in 2θ) are measured on each scan's own 2θ axis before it is
    resampled."""
    from kabal.core.xrd.geometry import two_theta_to_q
    from kabal.core.xrd.heatmap import DEFAULT_NORMALISATION, NormalisedRows, normalise_rows
    from kabal.core.xrd.operando import q_grid

    def _do() -> FigureOut:
        scans = [svc.store.require_scan(s) for s in scan_ids]
        if len(scans) < 2:
            return FigureOut(
                xp.message_figure("Choose at least two scans for the heatmap."), ["Choose at least two scans."]
            )
        wls = [s.wavelength if s.has_wavelength else None for s in scans]
        plan_axis, _inc, notes = comparison_plan(wls)
        by_wavelength = axis in ("Q", "d")
        if plan_axis == "d" and not by_wavelength:
            msg = "The scans use different wavelengths: choose the Q or d x axis (each scan is converted with its own wavelength)."
            return FigureOut(xp.message_figure(msg), [msg, *notes])
        n = norm or {}
        q_ref = n.get("ref_window_q")
        common_ref = window_for_scan(scans[0], q_ref) if q_ref else n.get("ref_window")
        if by_wavelength:
            if any(w is None or not w.known for w in wls):
                msg = "The Q and d axes need the wavelength of every scan (set it in the scan's properties)."
                return FigureOut(xp.message_figure(msg), [msg, *notes])
            series = svc.series(scan_ids, without_normalisation(processing))  # the heatmap does its own normalisation
            pats = [(p.pattern.two_theta, p.pattern.final) for p in series]
            lams = [float(w.ka1) for w in wls]  # type: ignore[union-attr,arg-type]
            grid, mat = q_grid(pats, lams)
            if plan_axis == "d":
                notes[:] = [t for t in notes if "different wavelengths" not in t]
                notes.append("The scans use different wavelengths: each is converted to Q with its own wavelength.")
            if axis == "d":
                notes.append("d = 2π / Q is not linear: the columns are uniform in Q, so they widen towards large d.")
        else:
            grid, mat, series = svc.operando_grid(scan_ids, without_normalisation(processing))
            pats, lams = [], []
        pot_values, pot_label = scaled_potentials([p.potential for p in series], notes)
        row_labels: list[str] | None = None
        row_amber: list[bool] | None = None
        seq = None
        if order in ("path", "acquisition"):  # 2026-11-19: every scan is a row, in that order, at 0, 1, 2 ... with its label as the tick
            seq = ordered_scans(svc, [p.scan.scan_id for p in series], order, direction)
            notes.extend(seq.notes)
            at = {p.scan.scan_id: i for i, p in enumerate(series)}
            top = len(seq.ids) - 1  # 2026-11-20: the first scan of the order is the TOP row
            rows = [(at[sid], float(top - k), series[at[sid]].potential.flagged) for k, sid in enumerate(seq.ids)]
            texts, tick_amber = seq.ticks(y_labels, label_text)
            if texts:  # "Potential labels" / "Sample name"
                row_labels, row_amber = texts, tick_amber
            else:
                row_labels = [f"{lab} · {series[at[sid]].scan.name}" if lab else series[at[sid]].scan.name for lab, sid in zip(seq.labels, seq.ids, strict=True)]
                row_amber = list(seq.amber)
        else:
            rows = [(i, pot_values[i], p.potential.flagged) for i, p in enumerate(series) if pot_values[i] is not None]
            for p in series:
                if p.potential.value_V is None:
                    notes.append(f"{p.scan.name}: no potential ({p.potential.note}), left out")
            if len(rows) < 2:
                msg = "At least two of the scans need a potential (set it in the scan's properties or link the scan to an experiment)."
                return FigureOut(xp.message_figure(msg), [msg, *notes])
            rows.sort(
                key=lambda r: r[1]
            )  # ordered by potential (the vertical axis), whatever the order the scans were chosen in
        method = n.get("normalise") or DEFAULT_NORMALISATION
        sel_rows = [r[0] for r in rows]
        if by_wavelength and method in ("peak", "ref_area"):
            # these are typed in 2θ: measured on each scan's own 2θ axis, then the resampled row is divided by it
            factors = np.full(len(sel_rows), np.nan)
            base_note, errors = "", []
            for j, i in enumerate(sel_rows):
                tt, y = pats[i]
                try:
                    one = normalise_rows(
                        np.asarray(tt, dtype=float), np.asarray(y, dtype=float)[None, :], method, None, n.get("ref_two_theta"),
                        ref_window=window_for_scan(series[i].scan, q_ref) if q_ref else n.get("ref_window"),
                    )  # fmt: skip
                except ValueError as exc:
                    errors.append(f"{series[i].scan.name}: {exc}")
                    continue
                factors[j], base_note = one.factors[0], one.note
            if not base_note:
                raise ValueError(errors[0] if errors else "No pattern could be normalised.")
            ok = np.isfinite(factors) & (factors > 0)
            matrix = np.full((len(sel_rows), mat.shape[1]), np.nan)
            matrix[ok] = mat[sel_rows][ok] / factors[ok, None]
            skipped = [int(j) for j in np.flatnonzero(~ok)]
            note = base_note + " Measured on each scan's own 2θ axis."
            if skipped:
                note += f" {len(skipped)} pattern(s) could not be normalised and are left out."
            notes.extend(errors)
            res = NormalisedRows(matrix, np.where(ok, factors, np.nan), note, skipped)
        else:
            res = normalise_rows(
                grid, mat[sel_rows], method, n.get("range"), n.get("ref_two_theta"), ref_window=common_ref,
            )  # fmt: skip
            if by_wavelength:  # area / maximum were taken over the Q range, not over degrees
                res.note = res.note.replace(f"{float(grid[0]):.1f}–{float(grid[-1]):.1f}° 2θ", f"{float(grid[0]):.2f}–{float(grid[-1]):.2f} Å⁻¹ (Q)")
        good = [k for k in range(len(rows)) if k not in res.skipped]
        if len(good) < 2:
            msg = "Fewer than two patterns could be normalised: " + res.note
            return FigureOut(xp.message_figure(msg), [msg, *notes])
        notes.append(res.note)
        if any(r[2] for r in rows):
            notes.append("Some potentials are interpolated from the cycling data at the scan time (open markers).")
        from kabal.core.xrd.heatmap import difference_rows, noise_floor

        mat_good = res.matrix[good]
        mode = n.get("mode") or "intensity"
        ref_label = ""
        if mode == "difference":
            ref_sid = n.get("ref_scan_id")
            ids_good = [series[rows[k][0]].scan.scan_id for k in good]
            ref_pos = ids_good.index(ref_sid) if ref_sid in ids_good else 0
            if ref_sid not in ids_good:
                notes.append("Difference: the reference scan is not among the rows; the first row (lowest potential) is used.")
            ref_label = series[rows[good[ref_pos]][0]].scan.name
            mat_good = difference_rows(np.nan_to_num(mat_good), ref_pos)
            notes.append(f"Difference to {ref_label}: red = grows, blue = shrinks (relative intensities, linear colour scale).")
        column_norm = bool(n.get("column_norm")) and mode != "difference"
        k_noise = float(n.get("noise_k") or 3.0)
        sigma = noise_floor(np.nan_to_num(res.matrix[good]))
        win_x, fit_x = window, n.get("fit_range")
        if by_wavelength:  # the navigator keeps degrees 2θ: convert them with the first scan's wavelength, as it shows them
            lam0 = lams[0]

            def _to_axis(pair: Any) -> list[float] | None:
                if not pair:
                    return None
                vals = two_theta_to_q(np.asarray(pair, dtype=float), lam0)
                if axis == "d":
                    vals = 2.0 * np.pi / vals
                return sorted(float(v) for v in vals if np.isfinite(v)) or None

            win_x, fit_x = _to_axis(window), _to_axis(fit_x)
            if len(set(lams)) > 1 and window:
                notes.append(f"The 2θ window is converted with the wavelength of the first scan ({lam0:.5g} Å).")
        fig = xp.build_potential_heatmap_figure(
            grid, mat_good, [rows[k][1] for k in good], win_x, color_scale, res.note, show_grid, [rows[k][2] for k in good],
            pot_label, clip_pct=float(n.get("clip_pct") or 99.0), mode=mode, fit_range=fit_x,
            noise=sigma if mode != "difference" else None, reference_label=ref_label, column_norm=column_norm, noise_k=k_noise,
            axis=axis if by_wavelength else "2theta",
            saturate_pct=float(n.get("saturate_pct") or 100.0), colour_mode=str(n.get("colour_mode") or "single"),
            split_pct=float(n.get("split_pct") or 20.0),
            row_labels=[row_labels[k] for k in good] if row_labels else None, row_amber=[row_amber[k] for k in good] if row_amber else None,
            y_title=("Scan" if y_labels == "name" else "Reaction path" if order == "path" else "Acquisition order") if row_labels else None,
        )  # fmt: skip
        if row_labels and seq is not None:  # 2026-11-21: per-sample labels (Style ▸ Titles & labels); rows are in the order's sequence
            at_seq = {sid: k for k, sid in enumerate(seq.ids)}
            picked = [(series[rows[k][0]].scan.scan_id, at_seq[series[rows[k][0]].scan.scan_id]) for k in good]
            texts_now = None if seq.ticks(y_labels, label_text)[0] else [row_labels[k] for k in good]
            set_sample_axis(fig, seq, picked, [rows[k][1] for k in good], y_labels, label_text, texts_now)
        if mode != "difference" and float(n.get("saturate_pct") or 100.0) < 100.0:
            notes.append(
                f"Colour saturated above {float(n['saturate_pct']):g} % of the maximum shown: brighter values take the top colour."
            )
        if mode != "difference" and n.get("colour_mode") == "two_scale":
            notes.append(
                f"Two colour scales: below {float(n.get('split_pct') or 20.0):g} % of the maximum Viridis, above it a red scale "
                f"with its own gradient (the split is marked on the colour bar)."
            )
        if column_norm:
            notes.append(
                f"Each 2θ column is divided by its own maximum over the scans (0–1, linear scale): the colour shows how each peak "
                f"changes with potential, not how strong it is. Columns whose maximum is below {k_noise:g} × noise are black."
            )
        elif color_scale in ("sqrt", "log") and mode != "difference":
            notes.append(f"{'√' if color_scale == 'sqrt' else 'Log'} colour scale: values below {k_noise:g} × the noise of the rows are black.")
        return FigureOut(fig, notes)

    return _guard(_do)


# ----------------------------------------------------------------------------------------------------------- operando


def _series_y(series: list[Any], y_mode: str) -> tuple[list[float], str]:
    if y_mode == "time" and any(p.scan.acquired_at for p in series):
        return [p.time_s / 3600.0 for p in series], "Time (h)"
    return [float(i + 1) for i in range(len(series))], "Scan index"


def figure_operando(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, window: list[float] | None = None, y_mode: str = "time",
    color_scale: str = "sqrt", show_voltage: bool = True, show_grid: bool = False,
) -> FigureOut:  # fmt: skip
    def _do() -> FigureOut:
        scans = [svc.store.require_scan(s) for s in scan_ids]
        if len(scans) < 2:
            return FigureOut(
                xp.message_figure("Choose at least two scans for the operando map."), ["Choose at least two scans."]
            )
        plan_axis, _inc, notes = comparison_plan([s.wavelength if s.has_wavelength else None for s in scans])
        if plan_axis == "d":
            msg = "The operando map needs scans with the same wavelength."
            return FigureOut(xp.message_figure(msg), [msg, *notes])
        grid, mat, series = svc.operando_grid(scan_ids, processing)
        y_values, y_title = _series_y(series, y_mode)
        notes = list(notes)
        if y_mode == "time" and y_title.startswith("Scan"):
            notes.append("The scans have no timestamps: the vertical axis is the scan index.")
        pot_values, pot_label = scaled_potentials([p.potential for p in series], notes)
        pots = [
            (v, y, p.potential.flagged) for p, y, v in zip(series, y_values, pot_values, strict=True) if v is not None
        ]
        flagged = sum(1 for p in series if p.potential.flagged)
        if flagged:
            notes.append(
                f"{flagged} potential(s) are interpolated from the cycling data at the scan time (open markers)."
            )
        voltage = None
        if show_voltage and y_title.startswith("Time"):
            voltage = _voltage_profile(svc, series)
            if voltage is not None:
                first = next((p.scan for p in series if p.scan.experiment_id), None)
                ref, _src = svc.catalog.effective_reference_electrode(first.experiment_id if first else None)
                sh = rel.shift_for(ref, pscale.get_scale())
                voltage = (voltage[0] + sh.offset_V, voltage[1])
                if sh.warning and sh.warning not in notes:
                    notes.append("Voltage profile: " + sh.warning + ".")
                pot_label = rel.common_label([pot_label, sh.label]) if pots else sh.label
            if voltage is None and not pots:
                notes.append("No voltage profile: the scans are not linked to an experiment with cycling data.")
        fig = xp.build_operando_figure(
            grid, mat, y_values, y_title, window, color_scale, voltage if show_voltage else None, pots if show_voltage else None, show_grid,
            pot_label,
        )  # fmt: skip
        return FigureOut(fig, notes)

    return _guard(_do)


def _voltage_profile(svc: XrdService, series: list[Any]) -> tuple[np.ndarray, np.ndarray] | None:
    """Voltage (V) against hours since the first scan, from the experiment the first linked scan points to."""
    from kabal.core.linking import parse_datetime_flexible

    first = next((p.scan for p in series if p.scan.experiment_id and p.scan.acquired_at), None)
    t0_scan = next((p.scan for p in series if p.scan.acquired_at), None)
    if first is None or t0_scan is None:
        return None
    start = svc.experiment_start(first.experiment_id)  # type: ignore[arg-type]
    if start is None:
        return None
    df = svc.catalog.get_experiment_timeseries(first.experiment_id, apply_origin=False)  # type: ignore[arg-type]
    if df.empty:
        return None
    t0 = parse_datetime_flexible(t0_scan.acquired_at)
    assert t0 is not None
    shift_h = (start - t0).total_seconds() / 3600.0
    t_h = df["time_s"].to_numpy(dtype=float) / 3600.0 + shift_h
    v = df["voltage_V"].to_numpy(dtype=float)
    lo = min(0.0, float(series[0].time_s) / 3600.0)
    hi = float(series[-1].time_s) / 3600.0
    pad = max((hi - lo) * 0.1, 0.1)
    m = (t_h >= lo - pad) & (t_h <= hi + pad)
    return (v[m], t_h[m]) if m.any() else None


# ---------------------------------------------------------------------------------------------------------- tracking


def scaled_potentials(infos: list[Any], notes: list[str] | None = None) -> tuple[list[float | None], str]:
    """The potentials of ``PotentialInfo`` objects on the chosen potential scale (``potential_scale``): ``(values, scale label)``.

    Each value is shifted by the offset of the reference electrode it is against (``vs Li+/Li``) or kept (``vs reference``); the label is
    the one scale every value ends up on (``"mixed references"`` when they differ, blank when no reference is stated). What could not
    be converted is added to ``notes``."""
    mode = pscale.get_scale()
    values: list[float | None] = []
    labels: list[str] = []
    for p in infos:
        if p.value_V is None:
            values.append(None)
            continue
        sh = rel.shift_for(p.reference, mode)
        values.append(float(p.value_V) + sh.offset_V)
        labels.append(sh.label)
        if sh.warning and notes is not None and sh.warning not in notes:
            notes.append("Potential scale: " + sh.warning + ".")
    label = rel.common_label(labels)
    if label == "mixed references" and notes is not None:
        notes.append(
            "The potentials are against different reference electrodes; choose “vs Li+/Li” to put them on one scale (offsets known for: "
            + ", ".join(k for k in rel.KNOWN_OFFSETS_V)
            + ")."
        )
    return values, label


def set_sample_axis(
    fig: Any, seq: OrderedScans, picked: list[tuple[str, int]], ticks: list[Any], y_labels: str, label_text: str,
    as_drawn: list[str] | None = None,
) -> None:
    """In place: the y axis of an ordered XRD figure described as a sample axis (``core.plot_text.sample_axis_meta``) so each scan's
    label can be typed in Style ▸ Titles & labels (2026-11-21, second round). ``picked`` = ``(scan id, index in seq)`` per tick in
    ``ticks`` order. The mode stays the one of the XRD panel (``y_labels`` / ``label_text``). ``as_drawn``: labels that are no mode of
    their own (the heatmap's "P 1.65 · name"), used for every mode."""
    from kabal.core import plot_text as ptx
    from kabal.core.xrd.path import LABEL_MAX_CHARS

    if y_labels == "name":
        mode = "full_name" if label_text == "full_name" else "display_name"
    else:
        mode = label_text if label_text in ptx.LABEL_MODES else ptx.DEFAULT_LABEL_MODE
    texts = {m: seq.texts(m) for m in ptx.LABEL_MODES}
    items = []
    for j, ((sid, k), tick) in enumerate(zip(picked, ticks, strict=True)):
        labels = dict.fromkeys(ptx.LABEL_MODES, as_drawn[j]) if as_drawn is not None else {
            m: (t[k] if k < len(t) else "") for m, t in texts.items()}  # fmt: skip
        amber = bool(seq.amber[k]) if as_drawn is not None and k < len(seq.amber) else (
            bool(seq.state_amber[k]) if k < len(seq.state_amber) else False)  # fmt: skip
        items.append({"key": sid, "tick": float(tick), "labels": labels, "amber": amber})
    fig.update_layout(meta=ptx.sample_axis_meta("y", items, mode=ptx.DEFAULT_LABEL_MODE if as_drawn is not None else mode,
                                                max_chars=LABEL_MAX_CHARS))  # fmt: skip


@dataclass
class OrderedScans:
    """Scans in the order chosen for "vs state of charge", the cascade or the heatmap (2026-11-19)."""

    ids: list[str]
    labels: list[str]  # reaction-path labels ("P 1.65", "D 0.50", ...) in path order; acquisition: "#1", "#2", ...; potential: ""
    amber: list[bool]  # the label's state is missing (reaction path only)
    notes: list[str]
    #: the reaction path's direction used (2026-11-20) and whether Auto fell back to discharge first (shown amber)
    direction: str = "discharge_first"
    direction_fallback: bool = False
    direction_note: str = ""
    #: 2026-11-20, in the same order: "Potential labels" ticks ("Pristine", "D 0.50 V", "C 1.65 V"; any order), amber when the state is
    #: missing, and the scans' names ("Sample name")
    pot_labels: list[str] = field(default_factory=list)
    state_amber: list[bool] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    #: 2026-11-20 (second round): "Potential only" texts ("0.50 V"; the state word without a potential) and the full names (the file
    #: name without its extension, else the scan's name)
    pot_only: list[str] = field(default_factory=list)
    full_names: list[str] = field(default_factory=list)

    def texts(self, label_text: str = "state_potential") -> list[str]:
        """The label of each scan for ``label_text`` (``core.xrd.path.LABEL_TEXTS``), full length (the builders shorten them)."""
        if label_text == "potential":
            return list(self.pot_only)
        if label_text == "display_name":
            return list(self.names)
        if label_text == "full_name":
            return list(self.full_names)
        return list(self.pot_labels)

    def ticks(self, mode: str, label_text: str = "state_potential") -> tuple[list[str], list[bool]]:
        """``(tick texts, amber flags)`` of the y axis in ``mode``: ``potential`` = the labels chosen by ``label_text`` (amber when the
        scan's state is missing and the label is about the state); ``name`` = the names (the full ones with ``label_text = full_name``);
        ``intensity`` has no ticks: empty."""
        if mode == "potential":
            amber = list(self.state_amber) if label_text in ("state_potential", "potential") else [False] * len(self.names)
            return self.texts(label_text), amber
        if mode == "name":
            return (list(self.full_names) if label_text == "full_name" else list(self.names)), [False] * len(self.names)
        return [], []


#: whether an order is drawn top to bottom (2026-11-20: the reaction path and the acquisition order read from the top down;
#: "potential" keeps the potential rising upwards, like an axis)
TOP_DOWN_ORDERS = ("path", "acquisition")


AMBER = "#b45309"


def _acquired_s(scan: XrdScan) -> float | None:
    from kabal.core.linking import parse_datetime_flexible

    if not scan.acquired_at:
        return None
    try:
        when = parse_datetime_flexible(scan.acquired_at)
    except (TypeError, ValueError):
        return None
    return when.timestamp() if when is not None else None


def path_direction(svc: XrdService, scans: list[XrdScan], choice: str = "auto") -> tuple[str, bool, str]:
    """`(direction, fallback, note)` of the reaction path (`core.xrd.path.resolve_direction`): Auto reads the first half-cycle of
    the cycling data of the experiments the scans are linked to."""
    from kabal.core.analysis.profiles import first_half_cycle_direction
    from kabal.core.xrd.path import resolve_direction

    firsts: list[str | None] = []
    if choice == "auto":
        for eid in dict.fromkeys(s.experiment_id for s in scans if s.experiment_id):
            try:
                firsts.append(first_half_cycle_direction(svc.catalog.get_experiment_timeseries(eid, apply_origin=False)))
            except Exception:
                logger.exception("Could not read the first half-cycle of %s", eid)
                firsts.append(None)
    return resolve_direction(choice, firsts)


def ordered_scans(svc: XrdService, scan_ids: list[str], mode: str = "potential", direction: str = "auto") -> OrderedScans:
    """The scans of a comparison in ``mode`` order (``core.xrd.path.scan_order``) with their labels. Reaction path: each scan's state
    (amber when missing) and potential; scans without a state go last. Acquisition: the scans' acquisition times; scans without one last."""
    from kabal.core.xrd.evolution import state_of
    from kabal.core.xrd.path import path_labels, potential_labels, potential_only_labels, scan_order, state_missing

    scans = [svc.store.require_scan(s) for s in scan_ids]
    states = [state_of(s.meta) for s in scans]
    cycles = [s.cycle for s in scans]
    pots, _label = scaled_potentials([svc.potential(s) for s in scans])
    times = [_acquired_s(s) for s in scans]
    way, fallback, way_note = path_direction(svc, scans, direction) if mode == "path" else ("discharge_first", False, "")
    order = scan_order(mode, states, cycles, pots, times, way)
    notes: list[str] = [way_note] if way_note else []
    if mode == "path":
        labels = path_labels([states[i] for i in order], [cycles[i] for i in order], [pots[i] for i in order])
        amber = [state_missing(states[i]) for i in order]
        if any(amber):
            notes.append(
                f"Reaction path: {sum(amber)} scan(s) have no state (amber labels; set Charged / Discharged / Pristine in the Experiment "
                f"view): placed last."
            )
    elif mode == "acquisition":
        labels = [f"#{k + 1}" for k in range(len(order))]
        amber = [times[i] is None for i in order]
        if any(amber):
            notes.append(f"Acquisition order: {sum(amber)} scan(s) have no acquisition time: placed last, in the list order.")
    else:
        labels, amber = [""] * len(order), [False] * len(order)
    pot_labels = potential_labels([states[i] for i in order], [cycles[i] for i in order], [pots[i] for i in order])
    state_amber = [state_missing(states[i]) for i in order]
    names = [scans[i].name for i in order]
    pot_only = potential_only_labels([states[i] for i in order], [pots[i] for i in order])
    full = [_full_name(scans[i]) for i in order]
    # 1123c: a scan with neither a state nor a potential would be labelled by a lone "?" (or nothing): it gets its name after the "?"
    pot_labels = [named_label(t, n, j) for j, (t, n) in enumerate(zip(pot_labels, names, strict=True))]
    pot_only = [named_label(t, n, j) for j, (t, n) in enumerate(zip(pot_only, names, strict=True))]
    return OrderedScans([scan_ids[i] for i in order], labels, amber, notes, way, fallback, way_note, pot_labels, state_amber, names,
                        pot_only, full)  # fmt: skip


def named_label(text: str, name: str, index: int) -> str:
    """An ordered-figure label that says something (1123c): ``?`` alone (no state, no potential) -> ``? name``; empty -> the name (else
    ``#n``). Every other label is returned as it is."""
    text = (text or "").strip()
    name = (name or "").strip()
    if text == "?":
        return f"? {name}" if name else f"? #{index + 1}"
    if not text:
        return name or f"#{index + 1}"
    return text


def _full_name(scan: XrdScan) -> str:
    """The name a scan was read from: its file name without the extension (else its own name)."""
    from pathlib import PurePath

    src = (scan.source_filename or "").strip()
    return PurePath(src.replace("\\", "/")).stem if src else scan.name


def path_sequence(svc: XrdService, scan_ids: list[str], direction: str = "discharge_first") -> tuple[list[str], list[str], list[str]]:
    """``(scan ids in reaction-path order, their tick labels, notes)``: pristine, then per cycle the discharge branch by falling potential
    and the charge branch by rising potential (``core.xrd.path``). Scans of unknown state go last and are not joined."""
    from kabal.core.xrd.evolution import state_of
    from kabal.core.xrd.path import path_labels, path_order

    scans = [svc.store.require_scan(s) for s in scan_ids]
    states = [state_of(s.meta) for s in scans]
    cycles = [s.cycle for s in scans]
    pots = [svc.potential(s).value_V for s in scans]
    way, _fallback, way_note = path_direction(svc, scans, direction)
    order = path_order(states, cycles, pots, way)
    labels = path_labels([states[i] for i in order], [cycles[i] for i in order], [pots[i] for i in order])
    notes = [way_note] if way_note else []
    unknown = [scans[i].name for i in order if states[i] == "unknown"]
    if unknown:
        notes.append(
            f"{len(unknown)} scan(s) have no state (set Charged / Discharged / Pristine): placed last on the path and not joined by lines."
        )
    return [scan_ids[i] for i in order], labels, notes


def _x_axis(scans: list[XrdScan], series: list[Any], x_mode: str, notes: list[str]) -> tuple[list[float], str] | str:
    """Horizontal values of a series figure: potential, time or scan index. A string is returned instead when nothing can be drawn."""
    if x_mode == "potential":
        vals, label = scaled_potentials([p.potential for p in series], notes)
        xs = [v if v is not None else np.nan for v in vals]
        miss = sum(1 for v in xs if not np.isfinite(v))
        if miss == len(xs):
            return (
                "None of the scans has a potential (set it in the scan's properties or link the scan to an experiment)."
            )
        if miss:
            notes.append(f"{miss} scan(s) have no potential and are not drawn.")
        if any(p.potential.flagged for p in series):
            notes.append("Some potentials are interpolated from the cycling data at the scan time.")
        return list(xs), rel.axis_title("Potential (V)", label)
    if x_mode == "time" and any(s.acquired_at for s in scans):
        return [p.time_s / 3600.0 for p in series], "Time (h)"
    if x_mode == "time":
        notes.append("The scans have no timestamps: the horizontal axis is the scan index.")
    return [float(i + 1) for i in range(len(series))], "Scan index"


def figure_phase_evolution(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, references: list[str], window_deg: float = 1.0, normalise: str = "max",
    x_mode: str = "potential", show_grid: bool = False, direction: str = "discharge_first",
) -> FigureOut:  # fmt: skip
    """How much of each chosen phase is in each scan, against potential / time / scan index: one line per phase.

    The FITTED peaks (pseudo-Voigt, on the chosen data version of each scan, counting-statistics test applied) are matched to the strongest
    reflections of each phase within ``window_deg / 2``; see ``core.xrd.evolution`` for detected / not detected / overlapped. The points are
    joined in the order of measurement (acquisition time when every scan has one, else the order given), not sorted by the x axis."""
    from kabal.core.linking import parse_datetime_flexible
    from kabal.core.xrd.evolution import (
        DETECTED,
        NORMALISATION_LABELS,
        OVERLAPPED,
        Y_TITLES,
        ScanInput,
        leg_of_state,
        legs_from_potentials,
        normalise_reference,
        state_of,
        track_phases,
    )

    def _do() -> FigureOut:
        notes: list[str] = []
        if not references:
            msg = "Choose at least one reference phase (CIF) to follow."
            return FigureOut(xp.message_figure(msg), [msg])
        if not scan_ids:
            return FigureOut(xp.message_figure("Choose at least one scan."), ["Choose at least one scan."])
        scans0 = [svc.store.require_scan(s) for s in scan_ids]
        path_ticks: list[str] | None = None
        if x_mode == "path":  # the reaction path decides the order, not the time of measurement
            ids, path_ticks, path_notes = path_sequence(svc, list(scan_ids), direction)
            notes.extend(path_notes)
            scans = [svc.store.require_scan(s) for s in ids]
        else:
            order = list(range(len(scans0)))
            whens = [parse_datetime_flexible(s.acquired_at) if s.acquired_at else None for s in scans0]
            if len(scans0) > 1 and all(w is not None for w in whens):
                order = sorted(order, key=lambda i: whens[i])  # type: ignore[arg-type,return-value]  # measurement order
            ids = [scan_ids[i] for i in order]
            scans = [scans0[i] for i in order]
        # areas are compared across scans, so the per-scan normalisation stage is off (the normalisation of this figure is its own)
        series = svc.series(ids, without_normalisation(processing))
        if path_ticks is not None:
            xs, x_title = [float(i) for i in range(len(series))], "Reaction path"
        else:
            xa = _x_axis(scans, series, x_mode, notes)
            if isinstance(xa, str):
                return FigureOut(xp.message_figure(xa), [xa])
            xs, x_title = xa
        no_wl = [s.name for s in scans if not s.has_wavelength]
        if no_wl:
            notes.append("Phases need the X-ray wavelength; not used for: " + ", ".join(no_wl) + ".")
        live = []
        for i, rid in enumerate(references):
            if svc.reference_exists(rid):
                live.append((i, rid))
            else:
                notes.append(f"reference phase {rid} is no longer in the library")
        names = [svc.reference_name(rid) for _i, rid in live]
        inputs: list[ScanInput] = []
        for p in series:
            scan, pat = p.scan, p.pattern
            tt = pat.two_theta
            sticks: list[Any] = []
            for _i, rid in live:
                if not scan.has_wavelength:
                    sticks.append(None)
                    continue
                try:
                    sticks.append(
                        svc.stick(rid, scan.wavelength, (float(tt[0]), float(tt[-1])), ref_params(svc, rid, processing))
                    )
                except Exception as exc:  # noqa: BLE001 - one broken library entry must not hide the others
                    note = f"{svc.reference_name(rid)}: {exc}"
                    if note not in notes:
                        notes.append(note)
                    sticks.append(None)
            inputs.append(ScanInput(tt, pat.final, pat.corrected, pat.raw, sticks))
        tracked = (
            track_phases(inputs, names, window_deg, DEFAULT_PEAK_PROMINENCE, DEFAULT_PEAK_MIN_DISTANCE, pk.POISSON_K)
            if names
            else []
        )
        # Charge / discharge is only known from cycling data (the scans were taken during it, so their potentials come from it) or when
        # the user set the scan's state (Compare: "Scan state"); anything else (an ex-situ series with stored potentials) is "state unknown".
        inferred = (
            legs_from_potentials(
                [p.potential.value_V if p.potential.value_V is not None else float("nan") for p in series]
            )
            if series and all(p.potential.source == "cycling" for p in series)
            else [""] * len(series)
        )
        legs = [leg_of_state(state_of(p.scan.meta)) or inferred[k] for k, p in enumerate(series)]
        lines: list[xp.PhaseLine] = []
        for (i, _rid), ps_ in zip(live, tracked, strict=True):
            if not ps_.reflection:
                notes.append(f"{ps_.name}: no reflection inside the scanned range.")
                continue
            areas = [
                pt.area if pt.status == DETECTED else (0.0 if pt.status == "not_detected" else float("nan"))
                for pt in ps_.points
            ]
            errs = [pt.area_err if pt.status == DETECTED else 0.0 for pt in ps_.points]
            abs_areas, abs_errs = list(areas), list(errs)  # counts · degrees, for the tooltip
            ref_val = normalise_reference(areas, normalise)
            if ref_val is not None:
                areas = [a / ref_val for a in areas]
                errs = [e / ref_val for e in errs]
            elif normalise != "none" and not any(pt.status == DETECTED for pt in ps_.points):
                notes.append(f"{ps_.name}: not detected in any scan (every point is 0).")
            for pt in ps_.points:
                if pt.status == OVERLAPPED:
                    msg = f"{ps_.name}: overlapped with {pt.overlapped_with} in some scans (no area assigned there)."
                    if msg not in notes:
                        notes.append(msg)
            detail = []
            for pt, p in zip(ps_.points, series, strict=True):
                tt = p.pattern.two_theta
                if pt.status == "out_of_range":
                    detail.append(
                        f"reflection {ps_.reflection.split(' ')[0]} is outside the measured 2θ range ({tt[0]:.1f}–{tt[-1]:.1f}°)"
                    )
                elif pt.status == "no_data":
                    detail.append("no X-ray wavelength for this scan: the reflection cannot be placed")
                else:
                    detail.append("")
            if any(pt.status == "out_of_range" for pt in ps_.points):
                notes.append(
                    f"{ps_.name}: the reflection is outside the measured 2θ range of some scans (grey dash below 0)."
                )
            lines.append(xp.PhaseLine(
                ps_.name, xp.REFERENCE_COLORS[i % len(xp.REFERENCE_COLORS)], ps_.reflection, areas, errs,
                [pt.status for pt in ps_.points], [pt.overlapped_with for pt in ps_.points], abs_areas, abs_errs, detail,
            ))  # fmt: skip
            if any(pt.weak for pt in ps_.points):
                msg = f"{ps_.name}: weak fit (uncertainty ≥ area) in some scans: semi-transparent markers."
                if msg not in notes:
                    notes.append(msg)
        if not lines:
            msg = "None of the chosen phases has a reflection inside the scanned range."
            return FigureOut(xp.message_figure(msg), [msg, *notes])
        fig = xp.build_phase_evolution_figure(
            xs, x_title, lines, Y_TITLES[normalise], show_grid, legs, x_ticks=path_ticks, join_path=path_ticks is not None
        )
        notes.append(f"Fitted pseudo-Voigt area of each phase's reflection (peak within ±{window_deg / 2:g}° of its calculated position, passing the "
                     f"counting-statistics test), {NORMALISATION_LABELS[normalise]}; points joined in the order of measurement. "
                     "Hollow = not detected (0), cross below 0 = overlapped with another phase (no area), grey dash = reflection outside the scan. "
                     "▲ charge / ▼ discharge only for scans measured during cycling (or with the scan's state set under \"Scan state\": charged ▲, discharged ▼, pristine ■); "
                     "● = state unknown: markers only, no line."
                     + (" Reaction path: pristine (P), then per cycle the discharge branch (D) by falling potential and the charge branch (C) by rising potential; "
                        "consecutive steps are joined across branches." if path_ticks is not None else ""))  # fmt: skip
        return FigureOut(fig, notes)

    return _guard(_do)


def figure_peak_track(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, center: float, window_deg: float = 1.0, gate_deg: float = 0.3,
    max_gap: int = 2, x_mode: str = "potential", show_grid: bool = False,
) -> FigureOut:  # fmt: skip
    def _do() -> FigureOut:
        scans = [svc.store.require_scan(s) for s in scan_ids]
        if len(scans) < 2:
            return FigureOut(
                xp.message_figure("Choose at least two scans to track a reflection."), ["Choose at least two scans."]
            )
        notes: list[str] = []
        path_ticks: list[str] | None = None
        ids_in_order = list(scan_ids)
        if x_mode == "path":  # tracked in path order, drawn against the step number with the step labels as ticks
            ids_in_order, path_ticks, path_notes = path_sequence(svc, list(scan_ids))
            notes.extend(path_notes)
            scans = [svc.store.require_scan(s) for s in ids_in_order]
        track, series = svc.track(ids_in_order, center, processing, window_deg, gate_deg, max_gap)
        if path_ticks is not None:
            xs = [float(i) for i in range(len(series))]
            title = "Reaction path"
        elif x_mode == "potential":
            vals, label = scaled_potentials([p.potential for p in series], notes)
            xs = [v if v is not None else np.nan for v in vals]
            title = rel.axis_title("Potential (V)", label)
            miss = sum(1 for v in xs if not np.isfinite(v))
            if miss == len(xs):
                msg = "None of the scans has a potential (set it in the scan's properties or link the scan to an experiment)."
                return FigureOut(xp.message_figure(msg), [msg])
            if miss:
                notes.append(f"{miss} scan(s) have no potential and are not drawn.")
            if any(p.potential.flagged for p in series):
                notes.append("Some potentials are interpolated from the cycling data at the scan time.")
        elif x_mode == "time" and any(s.acquired_at for s in scans):
            xs = [p.time_s / 3600.0 for p in series]
            title = "Time (h)"
        else:
            xs = [float(i + 1) for i in range(len(series))]
            title = "Scan index"
            if x_mode == "time":
                notes.append("The scans have no timestamps: the horizontal axis is the scan index.")
        has_wl = all(s.has_wavelength for s in scans)
        fig = xp.build_peak_track_figure(track, list(xs), title, show_grid, has_wl, x_ticks=path_ticks)
        if xp.missing_fit_note(track):  # 1123h: under the plot, not in it
            notes.append(xp.missing_fit_note(track))
        if not has_wl:
            notes.append("d is not shown for scans without a wavelength.")
        return FigureOut(fig, notes)

    return _guard(_do)


def figure_window_track(
    svc: XrdService, scan_ids: list[str], processing: ProcSel, windows: list[Any], ref_window: tuple[float, float] | list[float] | None,
    relative_to_ref: bool = True, x_mode: str = "potential", show_grid: bool = False, axis: str = "2theta", legacy_2theta: bool = False,
) -> FigureOut:  # fmt: skip
    """Peak-window tracking (2026-11-17; no CIF needed): for each named 2θ window the baseline-corrected integrated area (÷ the
    reference peak's area when one is set and ``relative_to_ref``), the centre and the FWHM of every scan, ±1σ, against potential,
    reaction path, time or scan index. Measured on each scan's processed pattern before any normalisation; the counting noise of
    its raw counts gives the 1σ (``core.xrd.windows``).

    ``axis`` (2026-11-18): the unit of the centre and the FWHM, ``2theta``, ``Q`` or ``d``. The windows (and the reference window) are
    project settings stored in Q (Å⁻¹): each scan converts them to its own 2θ with its own wavelength, and its fitted centre and width
    are converted back with the same wavelength (``geometry.peak_in_axis``), which is what makes Cu and Mo scans comparable. A scan
    without a wavelength is treated as Cu Kα1 for the windows and has no Q / d value. ``legacy_2theta``: the windows were saved in
    degrees 2θ (a panel made before this), the same for every scan."""
    from dataclasses import replace

    from kabal.core.xrd.geometry import peak_in_axis
    from kabal.core.xrd.windows import PeakWindow, WindowMetrics, window_area, window_metrics

    def _do() -> FigureOut:
        if not windows:
            msg = "Type a peak window (name: from–to) in the controls."
            return FigureOut(xp.message_figure(msg), [msg])
        if len(scan_ids) < 2:
            return FigureOut(xp.message_figure("Choose at least two scans to track windows."), ["Choose at least two scans."])
        notes: list[str] = []
        ids = list(scan_ids)
        ticks: list[str] | None = None
        if x_mode == "path":
            ids, ticks, path_notes = path_sequence(svc, ids)
            notes.extend(path_notes)
        params = (
            {k: replace(v, normalise="none", norm_window=None, smooth=False) for k, v in processing.items()}
            if isinstance(processing, dict) else replace(processing, normalise="none", norm_window=None, smooth=False)
        )  # fmt: skip
        series = svc.series(ids, params)
        scans = [p.scan for p in series]
        if ticks is not None:
            xs: list[float] = [float(i) for i in range(len(series))]
            x_title = "Reaction path"
        else:
            got = _x_axis(scans, series, x_mode, notes)
            if isinstance(got, str):
                return FigureOut(xp.message_figure(got), [got])
            xs, x_title = got
        refs: list[float | None] = [None] * len(series)
        use_ref = bool(ref_window) and relative_to_ref

        def own(scan: Any, w: PeakWindow) -> PeakWindow | None:
            """The window ``w`` (Q) in degrees 2θ for this scan's radiation."""
            if legacy_2theta:
                return w
            got = window_for_scan(scan, (w.lo, w.hi))
            return PeakWindow(w.name, got[0], got[1]) if got else None

        if use_ref:
            for i, p in enumerate(series):
                rw = own(p.scan, PeakWindow("reference", float(ref_window[0]), float(ref_window[1])))  # type: ignore[index]
                a = window_area(p.pattern.two_theta, p.pattern.final, rw.lo, rw.hi).area if rw else float("nan")
                refs[i] = a if (np.isfinite(a) and a > 0) else None
                if refs[i] is None:
                    notes.append(f"{p.scan.name}: no reference peak in the reference window: its areas are not drawn")
        out_series = []
        no_wl: list[str] = []
        for w in windows:
            mets = []
            for i, p in enumerate(series):
                ow = own(p.scan, w)
                if ow is None:
                    m = WindowMetrics(float("nan"), None, None, None, None, None, "the window does not exist for this radiation")
                else:
                    m = window_metrics(p.pattern.two_theta, p.pattern.final, ow, p.pattern.raw)
                if m.note:
                    notes.append(f"{w.name}, {p.scan.name}: {m.note}")
                if use_ref:
                    r = refs[i]
                    m = WindowMetrics(
                        m.area / r if r else float("nan"), (m.area_err / r) if (r and m.area_err is not None) else None,
                        m.centre, m.centre_err, m.fwhm, m.fwhm_err, m.note,
                    )  # fmt: skip
                if axis != "2theta":
                    wl = p.scan.wavelength if p.scan.has_wavelength else None
                    if wl is None or not wl.known:
                        c = (float("nan"), None, float("nan"), None)
                        if p.scan.name not in no_wl:
                            no_wl.append(p.scan.name)
                    elif m.centre is None or m.fwhm is None:
                        c = (float("nan"), None, float("nan"), None)  # the fit failed (the note says why)
                    else:
                        c = peak_in_axis(float(m.centre), m.centre_err, float(m.fwhm), m.fwhm_err, axis, float(wl.ka1))  # type: ignore[arg-type]
                    m = WindowMetrics(m.area, m.area_err, c[0], c[1], c[2], c[3], m.note)
                mets.append(m)
            out_series.append((w.name, mets))
        area_title = "Area ÷ reference peak area" if use_ref else "Area (deg × intensity)"
        if use_ref:
            notes.append("Areas relative to the reference peak; 1σ of the window's counts only.")
        notes.append("Area: integral above a straight line through the window ends; centre and FWHM: pseudo-Voigt fit; ±1σ.")
        if axis != "2theta":
            notes.append(
                f"Centre and FWHM are shown as {'Q (Å⁻¹)' if axis == 'Q' else 'd (Å)'}, converted with each scan's own wavelength."
                + (" d is not linear in 2θ: a width is exact at the centre only." if axis == "d" else "")
            )
            if no_wl:
                notes.append(f"No wavelength, so no {axis} value for: {', '.join(no_wl)}.")
        fig = xp.build_window_track_figure(list(xs), x_title, out_series, area_title, show_grid, ticks, axis)
        return FigureOut(fig, notes)

    return _guard(_do)


# ------------------------------------------------------------------------------------------------------------------ specs


def scan_refs(svc: XrdService, scan_ids: list[str]) -> tuple[ps.ExperimentRef, ...]:
    return tuple(ps.ExperimentRef(s, svc.store.require_scan(s).name) for s in scan_ids)


def xrd_provenance(svc: XrdService, scan_ids: list[str]) -> dict[str, Any]:
    stamps: dict[str, tuple[str, str]] = {}
    for sid in scan_ids:
        if svc.store.get_scan(sid) is not None:
            stamps[sid] = (svc.store.data_stamp(sid), svc.store.meta_stamp(sid))
    prov = ps.make_provenance(
        app_version=str(figure_cache._APP_VERSION), engine="xrd", engine_version=PROCESSING_VERSION, tracking_version="1",
        figure_builder_revision=figure_cache.FIGURE_BUILDER_REVISION, experiment_stamps=stamps,
    )  # fmt: skip
    prov["xrd_processing_version"] = PROCESSING_VERSION
    return prov


def make_spec(
    svc: XrdService, kind: str, scan_ids: list[str], processing: ProcessingParams, display: dict[str, Any], analysis_extra: dict[str, Any] | None = None,
    with_provenance: bool = True,
) -> PlotSpec:  # fmt: skip
    """A validated spec for an XRD kind from view state (resolved values); raises ``ValueError`` naming what is wrong."""
    if kind not in ps.XRD_KINDS:
        raise ValueError(f"{kind} is not an XRD plot kind")
    if not scan_ids:
        raise ValueError("Choose at least one scan first.")
    analysis = ps.default_analysis(kind)
    analysis["processing"] = processing_to_dict(processing)
    analysis.update(analysis_extra or {})
    disp = ps.default_display(kind)
    disp.update({k: v for k, v in display.items() if k in disp})
    spec = PlotSpec(
        kind=kind, experiments=scan_refs(svc, scan_ids), analysis=analysis, display=disp,
        potential_scale=pscale.get_scale() if kind in ps.POTENTIAL_KINDS else pscale.SCALE_REFERENCE,
        provenance=xrd_provenance(svc, scan_ids) if with_provenance else {},
    )  # fmt: skip
    result = ps.parse(ps.to_json(spec))
    errors = [i for i in result.issues if i.level == "error"]
    if result.spec is None or errors:
        raise ValueError("This plot's options cannot be saved: " + "; ".join(i.message for i in errors))
    return PlotSpec(**{**result.spec.__dict__, "title": None})


def auto_title(spec: PlotSpec, catalog: CatalogManager) -> str:
    from kabal.storage.xrd import XrdStore

    store = XrdStore(catalog)
    names = []
    for ref in spec.experiments:
        scan = store.get_scan(ref.id)
        names.append(scan.name if scan else (ref.name or ref.id))
    shown = ", ".join(names[:3]) + (f" + {len(names) - 3} more" if len(names) > 3 else "")
    return f"{KIND_LABELS.get(spec.kind, spec.kind)} · {shown}"


def auto_subtitle(spec: PlotSpec) -> str:
    d = spec.display
    prm = processing_from_dict(spec.analysis.get("processing"))
    bits: list[str] = []
    if spec.kind not in ("xrd_operando", "xrd_peak_track", "xrd_phase_evol", "xrd_window_track"):
        bits.append({"2theta": "2θ", "d": "d", "Q": "Q"}[d.get("axis", "2theta")])
    win = d.get("window")
    bits.append(f"window {win[0]:g}–{win[1]:g}°" if win else "full range")
    proc = [x for x in prm.describe() if x != "none"]
    per_scan, raw = spec.analysis.get("scan_processing"), spec.analysis.get("raw_scans")
    if spec.kind != "xrd_pattern" and (per_scan or raw):  # a comparison: each scan keeps its own processing
        bits.append("each scan as processed" + (f", {len(raw)} raw" if raw else ""))
    elif spec.analysis.get("data") == "raw":
        bits.append("raw counts")
    else:
        bits.append("; ".join(proc) if proc else "no processing")
    if spec.kind == "xrd_phase_evol":
        e = spec.analysis.get("evolution", {})
        bits.insert(0, f"{len(d.get('references') or [])} phase(s), ±{e.get('window_deg', 1.0) / 2:g}° window")
    if spec.kind == "xrd_peak_track":
        t = spec.analysis.get("tracking", {})
        bits.insert(0, f"reflection near {t.get('center', 0):g}° (±{t.get('window_deg', 1) / 2:g}°)")
    return " · ".join(bits)


def recipe_html(spec: PlotSpec, svc: XrdService) -> str:
    """How a panel's figure was computed (the ⓘ button): the pattern behind each scan, every method with its values, the display and
    analysis settings and the engine / parser versions. Everything comes from the spec and the stored scans, nothing is recomputed."""
    from kabal.core.xrd.versions import recipe_lines

    d, a, prov = spec.display, spec.analysis, spec.provenance or {}

    def sect(title: str, lines: list[str]) -> str:
        items = "".join(f"<li>{html.escape(x)}</li>" for x in lines)
        return f"<div style='font-weight:600; margin-top:6px;'>{html.escape(title)}</div><ul style='margin:2px 0 2px 16px; padding:0;'>{items}</ul>"

    def name_of(sid: str) -> str:
        sc = svc.store.get_scan(sid)
        return sc.name if sc is not None else sid

    plot_lines = [KIND_LABELS.get(spec.kind, spec.kind)]
    if spec.kind in ps.POTENTIAL_KINDS:
        plot_lines.append("Potential scale: " + pscale.SCALE_LABELS.get(spec.potential_scale, spec.potential_scale))
    out = [sect("Plot", plot_lines)]
    refs = [r.id for r in spec.experiments]
    if spec.kind == "xrd_pattern":
        sid = refs[0]
        ver = a.get("version") or {}
        if a.get("data") == "raw":
            out.append(sect("Pattern", [f"{name_of(sid)} ({sid}): raw counts, no processing"]))
        else:
            what = (
                f"saved processed pattern “{ver['name']}” ({ver.get('id')}, saved {str(ver.get('created_at') or '')[:19].replace('T', ' ')})"
                if ver.get("name")
                else "active processing at the time of the ☆"
            )
            out.append(
                sect(
                    "Pattern",
                    [f"{name_of(sid)} ({sid}): {what}", *recipe_lines(processing_from_dict(a.get("processing")))],
                )
            )
    else:
        labels = {p.split("|")[0]: p for p in a.get("patterns") or []}
        per = a.get("scan_processing") or {}
        raw = set(a.get("raw_scans") or [])
        groups: dict[
            tuple[str, tuple[str, ...]], list[str]
        ] = {}  # scans with the same pattern and recipe are listed once
        for sid in refs:
            parts = labels.get(sid, "").split("|")
            if sid in raw:
                groups.setdefault(("raw counts", ()), []).append(name_of(sid))
                continue
            kind = (
                f"saved pattern “{parts[2]}” ({parts[1]})"
                if len(parts) == 3 and parts[1] != "raw"
                else "active processing"
            )
            groups.setdefault(
                (kind, tuple(recipe_lines(processing_from_dict(per.get(sid) or a.get("processing"))))), []
            ).append(name_of(sid))
        lines: list[str] = []
        for (kind, recipe), names in groups.items():
            lines.append(f"{', '.join(names)}: {kind}")
            lines += ["    " + x for x in recipe]
        out.append(sect("Patterns", lines))
        if d.get("normalise") not in (None, "scan"):
            out.append(sect("Display normalisation", [str(d["normalise"])]))
    shown = []
    if "axis" in d:
        shown.append(f"x axis: {d['axis']}")
    shown.append(f"window: {d['window'][0]:g}–{d['window'][1]:g}° 2θ" if d.get("window") else "window: full range")
    for k in (
        "offset",
        "color_scale",
        "x_mode",
        "y_mode",
        "log_y",
        "show_peaks",
        "peak_prominence",
        "peak_min_distance",
        "peak_poisson_k",
        "fit_window",
        "fit_mode",
    ):
        if k in d and d[k] not in (None, False):
            shown.append(f"{k}: {d[k]}")
    if d.get("y_scale") not in (None, 1, 1.0):  # 1123c
        shown.append(f"vertical scale: ×{float(d['y_scale']):g}" + (" (clipped at the next trace)" if d.get("clip_next") else ""))
    refnames = [svc.reference_name(r) for r in d.get("references") or []]
    if refnames:
        shown.append("reference phases: " + ", ".join(refnames))
    out.append(sect("Display", shown))
    for key in ("evolution", "diff", "heatmap", "tracking", "profile"):
        if a.get(key):
            out.append(sect(key.capitalize(), [f"{k}: {v}" for k, v in a[key].items()]))
    parsers = sorted({(svc.store.get_scan(s).parser_version or "?") for s in refs if svc.store.get_scan(s) is not None})
    out.append(sect("Versions", [
        f"Kabal {prov.get('app_version', '?')}", f"XRD processing engine {prov.get('xrd_processing_version', prov.get('engine_version', '?'))}",
        "file parser " + ", ".join(parsers), f"figure builder {prov.get('figure_builder_revision', '?')}",
    ]))  # fmt: skip
    return (
        "<div class='kabal-dash-recipe' style='font-size:12px; color:#334155; background:#f8fafc; border:1px solid #e8edf3; border-radius:6px; padding:6px 10px;'>"
        + "".join(out)
        + "</div>"
    )


def render_xrd_spec(spec: PlotSpec, catalog: CatalogManager, result: RenderResult) -> None:
    """Fill ``result`` for an XRD spec (the same figure functions as the views)."""
    svc = XrdService(catalog)
    ids = [r.id for r in spec.experiments]
    present = [i for i in ids if svc.store.get_scan(i) is not None]
    result.title = auto_title(spec, catalog)
    result.subtitle = auto_subtitle(spec)
    try:
        result.recipe = recipe_html(spec, svc)
    except Exception:
        logger.exception("Could not build the recipe of a panel")
    for r in spec.experiments:
        if r.id not in present:
            result.notes.append(f"scan {r.id}{' (' + r.name + ')' if r.name else ''} no longer exists")
    if not present:
        result.message = "The scans of this plot no longer exist."
        return
    result.badges = ps.compare_provenance(spec.provenance, xrd_provenance(svc, present), spec)
    prm = processing_from_dict(spec.analysis.get("processing"))
    d = spec.display
    win = d.get("window")
    out: FigureOut
    if (
        spec.kind != "xrd_pattern"
    ):  # a comparison: each scan has the processing captured with the panel (older panels: the one shared setting)
        prm = scan_selection(
            svc,
            present,
            spec.analysis.get("scan_processing"),
            prm,
            spec.analysis.get("raw_scans"),
            d.get("normalise", "scan"),
            norm_window=d.get("norm_window"),
            norm_window_q=d.get("norm_window_q"),
        )
    if spec.kind == "xrd_pattern":
        if spec.analysis.get("data") == "raw":
            prm = ProcessingParams()  # the Raw choice of the panel: the counts as measured
        if d.get("show_fits"):
            out = figure_peaks(
                svc, present[0], prm, d["peak_prominence"], d["peak_min_distance"], d.get("fit_window", DEFAULT_FIT_WINDOW), d.get("fit_mode", "window"),
                d["axis"], win, d["show_grid"], d.get("peak_poisson_k"),
            )  # fmt: skip
        else:
            out = figure_pattern(
                svc, present[0], prm, d["axis"], win, d["log_y"], d["show_peaks"], d["peak_prominence"], d["peak_min_distance"],
                [r for r in d["references"] if svc.reference_exists(r)], d["show_raw"], d["show_grid"], d["legend_position"],
                d.get("peak_poisson_k"), spec.analysis.get("identify"), bool(d.get("show_sticks", True)), d,
            )  # fmt: skip
        missing_refs = [r for r in d["references"] if not svc.reference_exists(r)]
        if missing_refs:
            out.notes.append("reference phase(s) no longer in the library: " + ", ".join(missing_refs))
    elif spec.kind == "xrd_compare":
        out = figure_compare(
            svc, present, prm, d["axis"], win, d["log_y"], d["show_grid"], d["legend_position"], d.get("references") or [],
            d.get("measured_mode", "sticks"), bool(d.get("show_sticks", True)), d,
        )  # fmt: skip
    elif spec.kind == "xrd_cascade":
        out = figure_cascade(
            svc,
            present,
            prm,
            d["axis"],
            win,
            d["offset"],
            d["show_grid"],
            d.get("references") or [],
            d.get("measured_mode", "sticks"),
            order=d.get("order") or "potential",
            identify=spec.analysis.get("identify"),
            direction=d.get("path_direction") or "auto",
            y_labels=d.get("y_labels") or "intensity",
            label_text=d.get("label_text") or "state_potential",
            side_names=bool(d.get("side_names")),
            y_scale=d.get("y_scale") or 1.0,
            clip_next=bool(d.get("clip_next")),
            show_sticks=bool(d.get("show_sticks", True)),
            show_scale=bool(d.get("show_scale")),
            ref_display=d,
        )
    elif spec.kind == "xrd_soc":
        out = figure_soc(
            svc,
            present,
            prm,
            d["axis"],
            win,
            spec.analysis.get("profile"),
            d.get("references") or [],
            d["show_grid"],
            d.get("measured_mode", "sticks"),
            order=d.get("order") or "potential",
            identify=spec.analysis.get("identify"),
            direction=d.get("path_direction") or "auto",
            y_labels=d.get("y_labels") or "intensity",
            label_text=d.get("label_text") or "state_potential",
            side_names=bool(d.get("side_names")),
            y_scale=d.get("y_scale") or 1.0,
            clip_next=bool(d.get("clip_next")),
            show_sticks=bool(d.get("show_sticks", True)),
            show_scale=bool(d.get("show_scale")),
            ref_display=d,
        )
    elif spec.kind == "xrd_heatmap":
        out = figure_heatmap(svc, present, prm, win, spec.analysis.get("heatmap"), d["color_scale"], d["show_grid"], d.get("axis", "2theta"),
                           order=d.get("order") or "potential", direction=d.get("path_direction") or "auto",
                           y_labels=d.get("y_labels") or "intensity", label_text=d.get("label_text") or "state_potential")  # fmt: skip
    elif spec.kind == "xrd_diff":
        df_ = spec.analysis.get("diff") or {}
        out = figure_diff(
            svc,
            present,
            prm,
            df_.get("reference_scan_id"),
            d["axis"],
            win,
            None,
            d["show_grid"],
            bool(df_.get("align")),
            int(df_.get("smooth") or 0),
        )
    elif spec.kind == "xrd_phase_evol":
        e = spec.analysis.get("evolution") or {}
        refs = [r for r in d.get("references") or [] if svc.reference_exists(r)]
        out = figure_phase_evolution(
            svc, present, prm, refs, e.get("window_deg", 1.0), e.get("normalise", "max"), d["x_mode"], d["show_grid"],
            d.get("path_direction") or "auto",
        )
    elif spec.kind == "xrd_operando":
        out = figure_operando(svc, present, prm, win, d["y_mode"], d["color_scale"], d["show_voltage"], d["show_grid"])
    elif spec.kind == "xrd_window_track":
        from kabal.core.xrd.windows import parse_windows

        a = spec.analysis
        try:
            wins = parse_windows("\n".join(a.get("windows_q") or a.get("windows") or []))
            legacy_2theta = not (a.get("windows_q") or a.get("ref_window_q"))  # a panel saved before 2026-11-18: windows (and reference) in degrees 2θ
        except ValueError as exc:
            wins, legacy_2theta = [], False
            result.notes.append(str(exc))
        out = figure_window_track(
            svc, present, prm, wins, a.get("ref_window_q") or a.get("ref_window"), bool(a.get("relative_to_ref", True)), d["x_mode"],
            d["show_grid"], d.get("axis", "2theta"), legacy_2theta=legacy_2theta,
        )
    else:
        t = spec.analysis["tracking"]
        out = figure_peak_track(
            svc, present, prm, t["center"], t["window_deg"], t["gate_deg"], t["max_gap"], d["x_mode"], d["show_grid"]
        )
    if d.get("normalise") == "ref_area" and (d.get("norm_window") or d.get("norm_window_q")):  # the reference window drawn on the panel too
        from kabal.ui.xrd_reference_peak import decorate

        decorate(out.figure, d.get("norm_window") or window_for_scan(svc.store.get_scan(present[0]), d.get("norm_window_q")), d.get("axis", "2theta"))
    result.figure = out.figure
    result.notes += out.notes
