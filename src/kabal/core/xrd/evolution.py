"""Phase evolution (Phase 11d): the integrated area of a phase's strongest reflection in a series of patterns.

For each reference phase the strongest reflection (by its calculated intensity) is located at its calculated 2θ; in every pattern the
area above the straight line joining the two ends of a window around that position is integrated (trapezoid rule). Pure functions:
no Panel, DuckDB or storage imports.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from kabal.core.xrd.phases import StickPattern

NORMALISATIONS = ("max", "first", "none")
NORMALISATION_LABELS = {
    "max": "relative to the largest area of each phase",
    "first": "relative to the first scan",
    "none": "integrated area (counts · °)",
}
#: vertical axis title for each normalisation
Y_TITLES = {
    "max": "Relative area (largest of each phase = 1)",
    "first": "Relative area (first scan = 1)",
    "none": "Integrated area (counts · °)",
}


@dataclass(frozen=True)
class Reflection:
    """The strongest calculated reflection of a phase inside a 2θ range."""

    two_theta: float
    d: float
    hkl: str
    intensity: float


def strongest_reflection(stick: StickPattern, two_theta_range: tuple[float, float] | None = None) -> Reflection | None:
    """The calculated reflection with the highest intensity (inside ``two_theta_range`` when given); ``None`` when there is none."""
    tt = np.asarray(stick.two_theta, dtype=float)
    inten = np.asarray(stick.intensity, dtype=float)
    ok = np.isfinite(tt) & np.isfinite(inten)
    if two_theta_range is not None:
        ok &= (tt >= two_theta_range[0]) & (tt <= two_theta_range[1])
    if not ok.any():
        return None
    i = int(np.flatnonzero(ok)[np.argmax(inten[ok])])
    return Reflection(float(tt[i]), float(stick.d[i]), stick.hkl[i] if i < len(stick.hkl) else "", float(inten[i]))


def integrate_window(two_theta: np.ndarray, y: np.ndarray, center: float, width: float) -> float:
    """Area of ``y`` over ``center ± width/2`` above the line through the two window ends (counts · degrees).

    Returns NaN when the window is not covered by the data (fewer than 3 points inside, or a window end outside the pattern).
    """
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    lo, hi = center - width / 2.0, center + width / 2.0
    if tt.size < 3 or lo < tt[0] or hi > tt[-1]:
        return float("nan")
    m = (tt >= lo) & (tt <= hi)
    if m.sum() < 3:
        return float("nan")
    x, v = tt[m], yy[m]
    line = v[0] + (v[-1] - v[0]) * (x - x[0]) / (x[-1] - x[0])
    return float(np.trapezoid(v - line, x))


def normalise_series(values: list[float], mode: str) -> list[float]:
    """Put one phase's areas on a common scale: ``max`` (largest = 1), ``first`` (first finite value = 1) or ``none``."""
    arr = np.asarray(values, dtype=float)
    if mode == "none" or not np.isfinite(arr).any():
        return [float(v) for v in arr]
    if mode == "first":
        ref = next((v for v in arr if np.isfinite(v)), np.nan)
    elif mode == "max":
        ref = np.nanmax(np.abs(arr))
    else:
        raise ValueError(f"Unknown normalisation '{mode}' (use one of {NORMALISATIONS}).")
    if not np.isfinite(ref) or ref == 0:
        return [float(v) for v in arr]
    return [float(v / ref) for v in arr]
