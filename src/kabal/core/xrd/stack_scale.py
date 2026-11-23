"""The vertical scale of the stacked XRD figures (round 1123c): one global factor ``k`` for every trace of the cascade (and of the ordered
"vs state of charge" stack), applied AFTER processing and normalisation and BEFORE the vertical offsets, so the spacing between the
traces does not change:

    shown = base + k × (normalised − base) + offset

``base`` is the trace's own baseline level (the 5th percentile of its visible points, where its tick sits). For a pattern whose
background is subtracted ``base`` ≈ 0 and this is ``k × normalised + offset``; scaling about the baseline keeps a pattern that still
has its background from being lifted into the next one by ``(k − 1) × background``.

"Clip at the next trace" (off by default) cuts each trace at the baseline of the trace above it (one spacing above its own baseline);
the top trace has no next trace and is never cut.

Pure functions; no Plotly, no Panel.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

#: the range of the factor (the control and the PlotSpec field)
Y_SCALE_MIN = 1.0
Y_SCALE_MAX = 20.0
Y_SCALE_DEFAULT = 1.0


def clean_scale(value: Any) -> float:
    """``value`` as a factor in [1, 20]; missing, blank or not a number = 1 (old panels, an emptied field)."""
    try:
        k = float(value)
    except (TypeError, ValueError):
        return Y_SCALE_DEFAULT
    if not math.isfinite(k):
        return Y_SCALE_DEFAULT
    return min(Y_SCALE_MAX, max(Y_SCALE_MIN, k))


def is_scaled(value: Any) -> bool:
    """True when the factor changes the plot (k ≠ 1)."""
    return abs(clean_scale(value) - 1.0) > 1e-9


def scale_tag(value: Any) -> str:
    """``×5``, ``×2.5``; empty for ×1 (nothing to say)."""
    k = clean_scale(value)
    return f"×{k:g}" if is_scaled(k) else ""


def stacked(y: np.ndarray, base: float, k: Any, shift: float, ceiling: float | None = None) -> np.ndarray:
    """The drawn values of one trace: ``base + k × (y − base) + shift``, cut at ``ceiling`` (a drawn value) when given."""
    out = base + clean_scale(k) * (np.asarray(y, dtype=float) - base) + shift
    if ceiling is not None:
        out = np.minimum(out, ceiling)
    return out


def axis_title_with_scale(title: str, value: Any) -> str:
    """``Intensity (a.u.)`` -> ``Intensity (a.u.) ×5`` (unchanged for ×1)."""
    tag = scale_tag(value)
    return f"{title} {tag}" if tag and title else title


__all__ = [
    "Y_SCALE_DEFAULT",
    "Y_SCALE_MAX",
    "Y_SCALE_MIN",
    "axis_title_with_scale",
    "clean_scale",
    "is_scaled",
    "scale_tag",
    "stacked",
]
