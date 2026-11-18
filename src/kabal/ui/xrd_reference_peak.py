"""The XRD "Normalise patterns to" explanations and the "Reference peak (area)" normalisation (2026-11-17), shared by Compare, the
Experiment card and the dashboard panels.

The reference window is a **project setting** (``XrdStore.reference_window_q``, stored in Q in Å⁻¹ since 2026-11-18 so that it means
the same reflection for every radiation; each scan converts it with its own wavelength): chosen once in Compare ▸ Reference peak, used
by the Experiment card, the heatmap ("Reference peak (area)" row normalisation) and peak-window tracking; a ☆ panel stores its own copy.
"""

from __future__ import annotations

import logging
from typing import Any

from kabal.core.xrd.processing import ProcessingParams
from kabal.core.xrd.windows import PeakWindow, WindowMetrics, reference_warnings, window_metrics

logger = logging.getLogger(__name__)

#: D1: what each choice does (the Select's tooltip; a dropdown option has no tooltip of its own)
NORM_TIP = (
    "Puts every pattern on one scale, at the END of each scan's processing (after its holder background, Kα2 stripping, baseline "
    "subtraction and smoothing; a scan shown Raw: the counts as measured, nothing subtracted). "
    "Maximum: divided by its highest point. "
    "Area: divided by its integrated intensity (trapezoid ∫I d2θ) over the WHOLE measured 2θ range of that scan, not the window "
    "shown, so scans measured over different ranges are not strictly comparable. "
    "Reference peak (area): divided by the area of one reflection of an internal standard, in a 2θ window you choose, above a local "
    "straight baseline (the window is drawn on the plot). "
    "Counts per second: divided by the counting time. None: counts as measured. As processed in each scan: each scan's own setting."
)


def ref_window_label(window: tuple[float, float] | None, axis: str = "2theta") -> str:
    unit = {"2theta": "° 2θ", "Q": " Å⁻¹", "d": " Å"}.get(axis, "")
    return f"{window[0]:g}–{window[1]:g}{unit}" if window else "not set"


def decorate(fig: Any, window: tuple[float, float] | list[float] | None, axis: str = "2theta") -> None:
    """Shade the reference window on a pattern figure; ``window`` is given in the units of the figure's x ``axis``."""
    if fig is None or not window:
        return
    try:
        fig.add_vrect(
            x0=float(window[0]), x1=float(window[1]), fillcolor="#f59e0b", opacity=0.14, line_width=0, layer="below",
            annotation_text="reference peak", annotation_position="top left", annotation_font={"size": 10, "color": "#92400e"},
        )  # fmt: skip
    except Exception:  # a figure with subplots / no x axis: the note names the window
        logger.debug("Could not shade the reference window", exc_info=True)


def checks(svc: Any, scan_ids: list[str], sel: dict[str, ProcessingParams] | ProcessingParams, window: tuple[float, float]) -> list[str]:
    """The reference-peak warnings of the scans shown (missing, shifted, broadened), measured on each processed pattern before its
    normalisation, with the counting noise of its raw counts. ``window`` is in Q (Å⁻¹): each scan measures it in its own 2θ, and the
    centres and widths are compared in Q so that scans with different radiation are comparable."""
    from dataclasses import replace

    from kabal.core.xrd.geometry import DEFAULT_WAVELENGTH_A, peak_in_axis
    from kabal.ui.xrd_render import window_for_scan

    if not scan_ids or not window:
        return []
    params = (
        {k: replace(v, normalise="none", norm_window=None) for k, v in sel.items()}
        if isinstance(sel, dict) else replace(sel, normalise="none", norm_window=None)
    )  # fmt: skip
    try:
        series = svc.series(scan_ids, params)
    except Exception as exc:
        logger.exception("Reference-peak checks failed")
        return [f"The reference peak could not be checked: {exc}"]
    w = PeakWindow("reference", float(window[0]), float(window[1]))
    names, metrics = [], []
    for p in series:
        names.append(p.scan.name)
        own = window_for_scan(p.scan, window)
        if own is None:
            metrics.append(WindowMetrics(float("nan"), None, None, None, None, None, "no such window for this radiation"))
            continue
        m = window_metrics(p.pattern.two_theta, p.pattern.final, PeakWindow("reference", own[0], own[1]), p.pattern.raw)
        if m.centre is not None and m.fwhm is not None:
            lam = float(p.scan.wavelength.ka1) if (p.scan.has_wavelength and p.scan.wavelength.ka1) else DEFAULT_WAVELENGTH_A
            c, ce, f, fe = peak_in_axis(m.centre, m.centre_err, m.fwhm, m.fwhm_err, "Q", lam)
            m = WindowMetrics(m.area, m.area_err, c, ce, f, fe, m.note)
        metrics.append(m)
    return reference_warnings(names, metrics, w, unit=" Å⁻¹")


__all__ = ["NORM_TIP", "checks", "decorate", "ref_window_label"]
