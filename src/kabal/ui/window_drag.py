"""Drag a window on a line plot (user's request of 2026-11-18, like the XPS Align window).

Plotly's box selection only reports a range when there are points to select, and spectra are lines: :func:`make_draggable` adds an
invisible row of markers along the bottom of the data (``meta = HELPER_META``; never in a legend) and switches the plot to horizontal
box selection. :func:`dragged_range` reads the ``selected_data`` of the Panel pane.
"""

from __future__ import annotations

from typing import Any

HELPER_META = "window-drag-helper"
#: the shortest window a drag may set (in x units)
MIN_WIDTH = 0.05


def make_draggable(fig: Any) -> bool:
    """Let ``fig`` accept a dragged horizontal window. Returns False (figure unchanged) when it has no x data to select on."""
    import numpy as np
    import plotly.graph_objects as go

    if fig is None or any(getattr(t, "meta", None) == HELPER_META for t in fig.data):
        return fig is not None
    xs = [np.asarray(t.x, dtype=float) for t in fig.data if getattr(t, "x", None) is not None and len(t.x)]
    ys = [np.asarray(t.y, dtype=float) for t in fig.data if getattr(t, "y", None) is not None and len(t.y)]
    if not xs or not ys:
        return False
    try:
        lo, hi = min(float(np.nanmin(a)) for a in xs), max(float(np.nanmax(a)) for a in xs)
        floor = min(float(np.nanmin(a)) for a in ys)
    except ValueError:  # all NaN
        return False
    if not (np.isfinite(lo) and np.isfinite(hi) and np.isfinite(floor)) or hi <= lo:
        return False
    grid = np.linspace(lo, hi, 240)
    fig.add_trace(
        go.Scatter(
            x=grid, y=np.full(grid.shape, floor), mode="markers", marker={"size": 6, "opacity": 0}, showlegend=False,
            hoverinfo="skip", name="", meta=HELPER_META,
        )
    )
    fig.update_layout(dragmode="select", selectdirection="h")
    return True


def dragged_range(selected: Any, min_width: float = MIN_WIDTH) -> tuple[float, float] | None:
    """``(low, high)`` of a box selection reported by the pane (``None`` for nothing, a malformed event or a window narrower than
    ``min_width``, :data:`MIN_WIDTH` by default; Q and d windows are narrower numbers than degrees)."""
    rng = ((selected or {}).get("range") or {}).get("x") if isinstance(selected, dict) else None
    if not rng or len(rng) != 2:
        return None
    try:
        lo, hi = sorted(float(v) for v in rng)
    except (TypeError, ValueError):
        return None
    return (lo, hi) if hi - lo >= min_width else None


__all__ = ["HELPER_META", "MIN_WIDTH", "dragged_range", "make_draggable"]
