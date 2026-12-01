"""2026-11-30: a figure with very many line points is thinned for display only (``app_style.display_budget``); its figure, exports and
analyses keep every point, and an ordinary figure is sent unchanged."""

from __future__ import annotations

import numpy as np
import plotly.graph_objects as go

from kabal.ui.app_style import DISPLAY_MIN_POINTS, DISPLAY_POINT_BUDGET, StyledPlotly, display_budget


def _trace(n: int, k: int) -> dict:
    x = np.linspace(0.0, 1.0, n)
    y = np.sin(10 * x + k) + 0.001 * np.arange(n) / n
    return {"type": "scatter", "mode": "lines", "x": x, "y": y, "customdata": np.arange(n), "name": f"c{k}"}


def test_small_figures_are_sent_unchanged() -> None:
    data = [_trace(2000, k) for k in range(9)]  # 18 000 points, like a real 9-trace profile
    assert display_budget(data) is data


def test_a_large_figure_is_thinned_keeping_ends_and_extremes() -> None:
    data = [_trace(2000, k) for k in range(160)]  # 320 000 points
    out = display_budget(data)
    sent = sum(len(t["y"]) for t in out)
    assert sent <= max(DISPLAY_POINT_BUDGET, len(data) * (DISPLAY_MIN_POINTS + 2)) * 1.05  # the floor of each trace may exceed it
    assert sent < 0.2 * sum(len(t["y"]) for t in data)
    for full, thin in zip(data, out, strict=True):
        assert len(thin["y"]) >= DISPLAY_MIN_POINTS
        assert thin["y"][0] == full["y"][0] and thin["y"][-1] == full["y"][-1]
        assert thin["y"].max() == full["y"].max() and thin["y"].min() == full["y"].min()
        assert len(thin["x"]) == len(thin["y"]) == len(thin["customdata"])  # per-point arrays stay aligned
        assert np.all(np.diff(thin["customdata"]) > 0) and thin["name"] == full["name"]


def test_markers_and_gaps_are_never_thinned() -> None:
    marked = {**_trace(50_000, 0), "mode": "lines+markers"}
    gap = _trace(50_000, 1)
    gap["y"] = gap["y"].copy()
    gap["y"][100] = np.nan
    out = display_budget([marked, gap, _trace(50_000, 2)])
    assert len(out[0]["y"]) == 50_000 and len(out[1]["y"]) == 50_000
    assert len(out[2]["y"]) < 50_000


def test_the_pane_keeps_the_full_figure() -> None:
    fig = go.Figure([go.Scatter(x=t["x"], y=t["y"], mode="lines") for t in (_trace(2000, k) for k in range(60))])
    pane = StyledPlotly(fig)
    sent = pane._plotly_json_wrapper(pane.object)
    assert sum(len(t["y"]) for t in sent["data"]) < 120_000
    assert all(len(t.y) == 2000 for t in pane.object.data)  # what exports read
