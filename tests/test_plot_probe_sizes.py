"""A plot measured while hidden (2026-11-19): Panel writes the measured size into the layout without validation, so a hidden pane
carries height 0; the restyled copy must not fail on it, and a size probe never passes a hidden size on as the plot's size."""

from __future__ import annotations

from types import SimpleNamespace

import plotly.graph_objects as go

from kabal.ui.app_style import AppStyle, _without_zero_size, styled_copy
from kabal.ui.plot_probe import size_probe_for


def test_a_zero_height_from_panel_is_dropped_before_the_restyled_copy() -> None:
    fig = go.Figure(go.Scatter(x=[0, 1, 2], y=[1.0, 2.5, 4.0]))
    fig.update_xaxes(title_text="Capacity (mAh)")
    fig.layout._props["height"] = 0  # what Panel leaves on a figure measured while hidden
    out = styled_copy(_without_zero_size(fig), AppStyle(), None, None, [400, 300])  # must not raise
    assert out.layout.height is None and out.layout.yaxis.nticks is not None


def test_a_probe_ignores_a_size_measured_while_hidden() -> None:
    pane = SimpleNamespace(size_hint=[0, 0])
    probe = size_probe_for(pane, "kabal-x")
    probe.size = [420, 0]
    assert pane.size_hint == [0, 0]
    probe.size = [421, 318]
    assert pane.size_hint == [420, 320]
    probe.size = [0, 0]  # hidden again: the last real size stays
    assert pane.size_hint == [420, 320]
