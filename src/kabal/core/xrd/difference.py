"""Difference of two XRD patterns: optional 2θ alignment (cross-correlation) and optional smoothing of the difference.

Pure functions on arrays: no Panel, DuckDB or storage imports.
"""

from __future__ import annotations

import numpy as np

from kabal.core._lazy import lazy_func

savgol_filter = lazy_func("scipy.signal", "savgol_filter")  # imported on first use

#: Largest 2θ shift (degrees) the alignment looks for; a bigger offset is not a sample displacement and is left alone.
MAX_SHIFT_DEG = 1.0


def estimate_shift(
    ref_tt: np.ndarray, ref_y: np.ndarray, tt: np.ndarray, y: np.ndarray, max_shift_deg: float = MAX_SHIFT_DEG
) -> float:
    """The 2θ shift (degrees) of a scan relative to a reference: the scan's features sit at (reference position + shift).

    Both patterns are put on one uniform grid and their cross-correlation is searched within ``±max_shift_deg`` (peak refined by a
    parabola). Subtract the result from the scan's 2θ to align it. Returns 0 when the patterns overlap too little to tell."""
    rt, ry = np.asarray(ref_tt, dtype=float), np.asarray(ref_y, dtype=float)
    st, sy = np.asarray(tt, dtype=float), np.asarray(y, dtype=float)
    if rt.size < 8 or st.size < 8:
        return 0.0
    lo, hi = max(rt[0], st[0]), min(rt[-1], st[-1])
    step = min(float(np.median(np.diff(rt))), float(np.median(np.diff(st))))
    if not (hi - lo > 4 * max_shift_deg) or step <= 0:
        return 0.0
    grid = np.arange(lo, hi, step)
    a = np.interp(grid, rt, ry)
    b = np.interp(grid, st, sy)
    a = (a - a.mean()) / (a.std() or 1.0)
    b = (b - b.mean()) / (b.std() or 1.0)
    k = max(1, round(max_shift_deg / step))
    corr = np.correlate(
        b, a, mode="full"
    )  # corr[mid + n] = sum b[i + n] a[i]: the peak lag n is the scan's shift in samples
    mid = a.size - 1
    window = corr[mid - k : mid + k + 1]
    j = int(np.argmax(window))
    frac = 0.0
    if 0 < j < window.size - 1:
        l, c, r = window[j - 1], window[j], window[j + 1]
        den = l - 2.0 * c + r
        frac = 0.5 * (l - r) / den if den != 0 else 0.0
    return float((j - k + frac) * step)


def smooth_difference(diff: np.ndarray, points: int) -> np.ndarray:
    """Savitzky–Golay (order 2) smoothing of a difference; ``points`` below 5 returns it unchanged. NaN stretches are left as NaN."""
    d = np.asarray(diff, dtype=float)
    if points < 5:
        return d
    win = int(points) | 1  # odd
    ok = np.isfinite(d)
    if ok.sum() <= win:
        return d
    out = np.full_like(d, np.nan)
    out[ok] = savgol_filter(d[ok], win, 2)
    return out


def difference(
    ref_tt: np.ndarray, ref_y: np.ndarray, tt: np.ndarray, y: np.ndarray, shift: float = 0.0, smooth_points: int = 0
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(2θ of the scan after the shift, reference interpolated onto it, scan − reference)``.

    The reference is NaN (and so is the difference) where the shifted scan leaves the reference's range."""
    x = np.asarray(tt, dtype=float) - shift
    ref_i = np.interp(x, np.asarray(ref_tt, dtype=float), np.asarray(ref_y, dtype=float), left=np.nan, right=np.nan)
    diff = np.asarray(y, dtype=float) - ref_i
    return x, ref_i, smooth_difference(diff, smooth_points)
