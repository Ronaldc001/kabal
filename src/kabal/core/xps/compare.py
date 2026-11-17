"""Comparing one XPS region across samples (Phase 14f; design 10.2 and 17.5). Pure functions: no Panel, no storage.

* **Normalisation** of each spectrum: ``none`` (counts per second as stored), ``max`` (maximum = 1) or ``area`` (integrated area = 1).
* **Align spectra** (design 17.5): in a window of the calibrated axis, each spectrum's peak is measured with the calibration's own
  method (``calibration.measure_peak``: smoothed maximum, parabola-refined); its alignment shift = target − measured. The target is the
  first sample's peak, or a typed energy. A spectrum without a peak in the window is left unshifted and flagged; it is never moved by
  a guess. The shifts are a display choice of one comparison: they are never stored with a sample and never change a calibration.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from kabal.core.xps.calibration import measure_peak
from kabal.core.xps.quant import integrated_area

NORMALISATIONS = ("none", "max", "area")
NORM_LABELS = {"none": "None (counts/s)", "max": "Maximum = 1", "area": "Area = 1"}


@dataclass(frozen=True)
class AlignResult:
    """The alignment of one spectrum: its shift (0 when not aligned), the peak measured, and why it was not aligned."""

    shift_eV: float
    measured_eV: float | None
    note: str | None = None

    @property
    def ok(self) -> bool:
        return self.note is None


def normalise(x: np.ndarray, y: np.ndarray, mode: str) -> tuple[np.ndarray, float]:
    """``(y / factor, factor)``; the factor is 1 for ``none``. A spectrum without a positive maximum / area keeps factor 1."""
    y = np.asarray(y, dtype=float)
    if mode == "max":
        top = float(np.nanmax(y)) if y.size else 0.0
        return (y / top, top) if top > 0 and math.isfinite(top) else (y, 1.0)
    if mode == "area":
        area = integrated_area(x, y)
        return (y / area, area) if area > 0 and math.isfinite(area) else (y, 1.0)
    return y, 1.0


def peak_in_window(x: np.ndarray, y: np.ndarray, lo: float, hi: float) -> float | None:
    """The peak of ``(x, y)`` inside ``[lo, hi]`` (calibrated axis), or ``None`` when the window holds fewer than 7 points or its
    maximum sits on the window edge (no peak inside, only a flank)."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    lo, hi = min(lo, hi), max(lo, hi)
    m = (x >= lo) & (x <= hi) & np.isfinite(y)
    if m.sum() < 7:
        return None
    xs, ys = x[m], y[m]
    order = np.argsort(xs)
    xs, ys = xs[order], ys[order]
    i = int(np.argmax(ys))
    if i in (0, len(ys) - 1):
        return None
    try:
        p = measure_peak(xs, ys)
    except (ValueError, IndexError):
        return None
    return float(p) if (p is not None and math.isfinite(p) and lo <= p <= hi) else None


#: the default Align window reaches this far (eV) beyond the lowest and the highest dominant peak
DEFAULT_WINDOW_PAD_EV = 2.0


def dominant_peak(x: np.ndarray, y: np.ndarray) -> float | None:
    """The position of the strongest peak of a spectrum over its whole range (smoothed maximum, parabola-refined), or ``None`` when the
    maximum sits at an end of the range (a flank, no peak)."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    if ok.sum() < 7:
        return None
    xs, ys = x[ok], y[ok]
    order = np.argsort(xs)
    xs, ys = xs[order], ys[order]
    try:
        p = measure_peak(xs, ys)
    except (ValueError, IndexError):
        return None
    return float(p) if math.isfinite(p) else None


def default_window(spectra: list[tuple[np.ndarray, np.ndarray]], pad_eV: float = DEFAULT_WINDOW_PAD_EV) -> tuple[float, float] | None:
    """The Align window to start from: around the dominant peak of every spectrum, from the lowest to the highest of them, ``pad_eV``
    beyond each side (the user can drag it on the plot). ``None`` when no spectrum has a dominant peak."""
    peaks = [p for p in (dominant_peak(x, y) for x, y in spectra) if p is not None]
    if not peaks:
        return None
    return float(min(peaks) - pad_eV), float(max(peaks) + pad_eV)


def align_shifts(
    spectra: list[tuple[np.ndarray, np.ndarray]], window: tuple[float, float], target_eV: float | None = None
) -> tuple[list[AlignResult], float | None]:
    """The alignment shift of every spectrum (on its calibrated axis) and the target used. ``target_eV`` ``None`` = the peak of the
    first spectrum that has one in the window."""
    lo, hi = min(window), max(window)  # the window is order-agnostic: from / to in any order
    peaks = [peak_in_window(x, y, lo, hi) for x, y in spectra]
    target = target_eV if target_eV is not None else next((p for p in peaks if p is not None), None)
    out = []
    for p in peaks:
        if p is None:
            out.append(AlignResult(0.0, None, "no peak in window"))
        elif target is None:
            out.append(AlignResult(0.0, p, "no target"))
        else:
            out.append(AlignResult(float(target - p), p))
    return out, target


def stack_offsets(maxima: list[float], fraction: float) -> list[float]:
    """Vertical offsets of a stacked plot: spectrum ``i`` is lifted by ``i × fraction × the largest maximum``."""
    top = max([m for m in maxima if math.isfinite(m)] or [1.0])
    return [i * float(fraction) * top for i in range(len(maxima))]


__all__ = [
    "DEFAULT_WINDOW_PAD_EV",
    "NORMALISATIONS",
    "NORM_LABELS",
    "AlignResult",
    "align_shifts",
    "default_window",
    "dominant_peak",
    "normalise",
    "peak_in_window",
    "stack_offsets",
]
