"""Operando helpers: a common 2θ grid / heatmap matrix for a series of scans and the tracking of one reflection through the series.

The tracking follows the ideas of the DRT peak tracking: a link gate (how far the position may move between neighbouring scans),
a maximum number of consecutive misses before the track counts as lost, and a flag for every point that was not a clean fit.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from kabal.core.xrd.geometry import two_theta_to_d, two_theta_to_q
from kabal.core.xrd.model import Wavelength
from kabal.core.xrd.peaks import fit_peaks

DEFAULT_GATE_DEG = 0.3
DEFAULT_MAX_GAP = 2
DEFAULT_TRACK_WINDOW_DEG = 1.0
#: A fitted area must exceed this many times its own 1σ uncertainty, otherwise the 'peak' is noise and the scan counts as a miss.
MIN_SIGNIFICANCE = 5.0


def common_grid(patterns: list[tuple[np.ndarray, np.ndarray]], step: float | None = None) -> np.ndarray:
    """A uniform 2θ grid over the range shared by every pattern (step = the coarsest step of the series unless given)."""
    if not patterns:
        raise ValueError("There are no scans to put on a grid.")
    lo = max(float(tt[0]) for tt, _ in patterns)
    hi = min(float(tt[-1]) for tt, _ in patterns)
    if not hi > lo:
        raise ValueError("The scans of the series have no 2θ range in common.")
    st = step if step else max(float(np.median(np.diff(tt))) for tt, _ in patterns)
    n = int(np.floor((hi - lo) / st + 1e-9)) + 1
    return lo + st * np.arange(n)


def heatmap_matrix(patterns: list[tuple[np.ndarray, np.ndarray]], grid: np.ndarray) -> np.ndarray:
    """Rows = scans (in the given order), columns = ``grid``; linear interpolation of each pattern."""
    return np.vstack([np.interp(grid, tt, y) for tt, y in patterns])


def q_grid(patterns: list[tuple[np.ndarray, np.ndarray]], wavelengths_A: list[float]) -> tuple[np.ndarray, np.ndarray]:
    """``(Q grid, matrix)`` of patterns measured with DIFFERENT wavelengths (2026-11-18): each 2θ axis is converted to Q (Å⁻¹) with
    its own wavelength, a uniform Q grid is laid over the range every pattern covers (step = the coarsest median step), and every
    pattern is interpolated onto it (rows in the given order). Q grows with 2θ, so every converted axis stays increasing."""
    if not patterns or len(patterns) != len(wavelengths_A):
        raise ValueError("There are no scans to put on a grid.")
    qs = [np.asarray(two_theta_to_q(tt, lam), dtype=float) for (tt, _y), lam in zip(patterns, wavelengths_A, strict=True)]
    lo = max(float(q[0]) for q in qs)
    hi = min(float(q[-1]) for q in qs)
    if not hi > lo:
        raise ValueError("The scans of the series have no Q range in common.")
    step = max(float(np.median(np.diff(q))) for q in qs)
    n = int(np.floor((hi - lo) / step + 1e-9)) + 1
    grid = lo + step * np.arange(n)
    return grid, np.vstack([np.interp(grid, q, y) for q, (_tt, y) in zip(qs, patterns, strict=True)])


@dataclass
class TrackResult:
    """One tracked reflection through a series. Arrays have one entry per scan; NaN where the reflection was not found."""

    position: np.ndarray
    position_err: np.ndarray
    fwhm: np.ndarray
    fwhm_err: np.ndarray
    area: np.ndarray
    area_err: np.ndarray
    d: np.ndarray  # NaN without a wavelength
    status: list[str]  # "ok" | "missed" | "lost" | "bad_fit"
    flags: list[list[str]] = field(default_factory=list)

    @property
    def n_found(self) -> int:
        return int(np.sum(np.isfinite(self.position)))


def track_reflection(
    patterns: list[tuple[np.ndarray, np.ndarray]],
    center: float,
    window_deg: float = DEFAULT_TRACK_WINDOW_DEG,
    gate_deg: float = DEFAULT_GATE_DEG,
    max_gap: int = DEFAULT_MAX_GAP,
    wavelength: Wavelength | list[Wavelength | None] | None = None,
    sigma: list[np.ndarray | None] | None = None,
) -> TrackResult:
    """Fit the reflection near ``center`` in every scan, following it from scan to scan.

    A fit is accepted when it converged, its position moved less than ``gate_deg`` from the previous accepted position (or from
    ``center`` at the start), its area is positive and the FWHM is smaller than the window. After ``max_gap`` consecutive
    rejected scans the track is *lost*; a lost track looks for the reflection again around ``center``.
    """
    n = len(patterns)
    nan = np.full(n, np.nan)
    pos, pos_e, fw, fw_e, ar, ar_e = (nan.copy() for _ in range(6))
    status: list[str] = []
    flags: list[list[str]] = []
    last = center
    misses = 0
    lost = False
    for i, (tt, y) in enumerate(patterns):
        start = center if lost else last
        fl: list[str] = []
        if tt[0] > start + window_deg / 2 or tt[-1] < start - window_deg / 2:
            status.append("missed")
            flags.append(["outside_range"])
            misses += 1
            lost = lost or misses > max_gap
            continue
        sg = sigma[i] if sigma is not None and sigma[i] is not None else None
        fit = fit_peaks(tt, y, [start], window_deg=window_deg, mode="peak", sigma=sg)[0]
        ok = bool(fit.converged and np.isfinite(fit.position) and fit.area > 0 and fit.fwhm < window_deg * 0.95)
        if ok and not (np.isfinite(fit.area_err) and fit.area_err > 0 and fit.area / fit.area_err >= MIN_SIGNIFICANCE):
            ok = False
            fl.append("not_significant")
        gate_ref = center if lost else last
        if ok and abs(fit.position - gate_ref) > gate_deg:
            ok = False
            fl.append("outside_gate")
        if ok:
            pos[i], pos_e[i], fw[i], fw_e[i], ar[i], ar_e[i] = (
                fit.position,
                fit.position_err,
                fit.fwhm,
                fit.fwhm_err,
                fit.area,
                fit.area_err,
            )
            fl.extend(fit.flags)
            last = fit.position
            misses = 0
            lost = False
            status.append("ok")
        else:
            misses += 1
            if misses > max_gap:
                lost = True
            status.append("lost" if lost else ("bad_fit" if fit.converged is False else "missed"))
            fl.extend(fit.flags)
        flags.append(fl)
    d = np.full(n, np.nan)
    for i in range(n):
        wl = wavelength[i] if isinstance(wavelength, list) else wavelength
        if wl is not None and wl.known and np.isfinite(pos[i]):
            d[i] = float(two_theta_to_d(pos[i], float(wl.ka1)))  # type: ignore[arg-type]
    return TrackResult(pos, pos_e, fw, fw_e, ar, ar_e, d, status, flags)
