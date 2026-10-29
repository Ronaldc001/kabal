"""Display-only helpers: windowing and min/max decimation of large patterns. Computations and exports never use these."""

from __future__ import annotations

from itertools import pairwise

import numpy as np

DEFAULT_MAX_POINTS = 6000


def window_mask(
    two_theta: np.ndarray, window: tuple[float, float] | list[float] | None, pad: float = 0.0
) -> np.ndarray:
    """Boolean mask of the points inside ``window`` (degrees 2θ, padded by ``pad``); all points for ``None``."""
    if window is None:
        return np.ones(two_theta.shape, dtype=bool)
    lo, hi = float(window[0]) - pad, float(window[1]) + pad
    return (two_theta >= lo) & (two_theta <= hi)


def decimate(x: np.ndarray, y: np.ndarray, max_points: int = DEFAULT_MAX_POINTS) -> tuple[np.ndarray, np.ndarray]:
    """At most ``max_points`` points that keep the envelope: each bin contributes its minimum and maximum (in x order).

    Peaks survive (a plain stride would cut them); a series that is short enough is returned unchanged.
    """
    n = x.size
    if max_points < 4 or n <= max_points:
        return x, y
    n_bins = max_points // 2
    edges = np.linspace(0, n, n_bins + 1).astype(int)
    keep: list[int] = []
    for a, b in pairwise(edges):
        if b <= a:
            continue
        seg = y[a:b]
        i_min, i_max = int(np.argmin(seg)) + a, int(np.argmax(seg)) + a
        keep.extend(sorted({i_min, i_max}))
    idx = np.asarray(keep)
    return x[idx], y[idx]


def nice_step(width: float) -> float:
    """A navigator step for a window of ``width`` degrees (the width itself: ◀ ▶ move by whole windows)."""
    return max(float(width), 0.01)
