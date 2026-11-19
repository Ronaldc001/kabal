"""Automatic axis ticks (core.ticks and their application by app_style): tick count from the plot size, whole numbers on cycle axes."""

from __future__ import annotations

import plotly.graph_objects as go

from kabal.core import ticks as tk
from kabal.ui import app_style
from kabal.ui.app_style import AppStyle


def test_target_count_follows_the_length_and_the_font() -> None:
    wide = tk.target_count(900, 12, horizontal=True)
    narrow = tk.target_count(250, 12, horizontal=True)
    assert narrow < wide
    assert tk.target_count(250, 18, horizontal=True) < narrow  # bigger labels, fewer ticks
    assert tk.MIN_TICKS <= tk.target_count(5, 12, horizontal=True) and tk.target_count(5000, 6, horizontal=False) == tk.MAX_TICKS
    # a vertical axis needs only a line height per label: more ticks than a horizontal one of the same length
    assert tk.target_count(300, 12, horizontal=False) > tk.target_count(300, 12, horizontal=True)


def test_nice_step_values() -> None:
    assert tk.nice_step(10, 5) == 2.0
    assert tk.nice_step(1.0, 4) == 0.25
    assert tk.nice_step(7, 5) == 2.0
    assert tk.nice_step(3, 8, integer=True) == 1.0  # a whole-number axis never steps below 1
    assert tk.nice_step(130, 6, integer=True) == 25.0
    assert tk.nice_step(0, 5) == 1.0


def test_cycle_axis_titles_are_whole_number_axes() -> None:
    for title in ("Cycle", "Cycle number", "cycle", "Cycle (-)", "<b>Cycle</b>"):
        assert tk.is_integer_axis(title), title
    for title in ("Capacity (mAh/g)", "Cycle time (h)", "", None, "Voltage"):
        assert not tk.is_integer_axis(title), title


def test_auto_axis_ticks() -> None:
    assert tk.auto_axis_ticks(None, None, None, 12, horizontal=True) == {}  # unknown length, not integer: Plotly's own choice
    got = tk.auto_axis_ticks(None, None, 600, 12, horizontal=True)
    assert set(got) == {"nticks"} and got["nticks"] == tk.target_count(600, 12, horizontal=True)
    few = tk.auto_axis_ticks(1, 4, 600, 12, horizontal=True, integer=True)  # 3 cycles: every cycle, never 1.5
    assert few["tickmode"] == "linear" and few["dtick"] == 1 and few["tickformat"] == "d"
    many = tk.auto_axis_ticks(1, 500, 600, 12, horizontal=True, integer=True)  # many cycles: Plotly's nice steps, whole numbers only
    assert "dtick" not in many and many["tickformat"] == "d" and many["nticks"] >= tk.MIN_TICKS
    unknown = tk.auto_axis_ticks(1, 4, None, 12, horizontal=True, integer=True)  # no size: still whole numbers
    assert unknown["dtick"] == 1 and "nticks" not in unknown


def _cycle_fig(n: int = 3) -> go.Figure:
    fig = go.Figure(go.Scatter(x=list(range(1, n + 1)), y=[1.0] * n, mode="lines+markers"))
    fig.update_xaxes(title_text="Cycle number")
    fig.update_yaxes(title_text="Capacity (mAh/g)")
    return fig


def test_a_cycle_axis_only_labels_whole_cycles_without_a_size() -> None:
    fig = _cycle_fig(3)
    out = app_style.styled_copy(fig, AppStyle())
    assert out is not fig and out.layout.xaxis.dtick == 1 and out.layout.xaxis.tickformat == "d"
    assert out.layout.yaxis.nticks is None and fig.layout.xaxis.dtick is None  # the figure as built is not touched


def test_the_tick_count_follows_the_measured_size() -> None:
    fig = _cycle_fig(40)
    small = app_style.styled_copy(fig, AppStyle(), None, None, [220, 160])
    big = app_style.styled_copy(fig, AppStyle(), None, None, [1000, 600])
    assert small.layout.xaxis.nticks < big.layout.xaxis.nticks
    assert small.layout.yaxis.nticks < big.layout.yaxis.nticks
    assert big.layout.xaxis.tickformat == "d"
    assert big.layout.xaxis.dtick is None  # 40 cycles: Plotly picks the step, whole numbers only


def test_a_plain_figure_without_a_size_is_not_copied() -> None:
    fig = go.Figure(go.Scatter(x=[0.0, 1.0], y=[0.0, 1.0]))
    fig.update_xaxes(title_text="Capacity (mAh/g)")
    assert app_style.styled_copy(fig, AppStyle()) is fig


def test_the_builders_own_ticks_are_kept() -> None:
    fig = _cycle_fig(40)
    fig.update_xaxes(dtick=10)
    fig.update_yaxes(tickvals=[0, 1], type="linear")
    out = app_style.styled_copy(fig, AppStyle(), None, None, [800, 500])
    assert out.layout.xaxis.dtick == 10 and out.layout.xaxis.nticks is None
    assert out.layout.yaxis.nticks is None
    log_fig = go.Figure(go.Scatter(x=[1e-3, 1.0], y=[1.0, 2.0]))
    log_fig.update_xaxes(type="log")
    assert app_style.styled_copy(log_fig, AppStyle(), None, None, [800, 500]).layout.xaxis.nticks is None


def test_an_export_figure_of_fixed_size_gets_a_count_from_its_own_size() -> None:
    fig = _cycle_fig(40)
    fig.update_layout(width=300, height=220, margin={"l": 50, "r": 10, "t": 10, "b": 40})
    narrow = app_style.styled_copy(fig, AppStyle())
    fig.update_layout(width=1200, height=800)
    wide = app_style.styled_copy(fig, AppStyle())
    assert narrow.layout.xaxis.nticks < wide.layout.xaxis.nticks


def test_subplot_axes_use_their_own_domain_and_data() -> None:
    from plotly.subplots import make_subplots

    fig = make_subplots(rows=1, cols=2, shared_yaxes=False)
    fig.add_trace(go.Scatter(x=[1, 2, 3], y=[1, 2, 3]), row=1, col=1)
    fig.add_trace(go.Scatter(x=[1, 2, 3], y=[1, 2, 3]), row=1, col=2)
    fig.update_xaxes(title_text="Cycle", row=1, col=2)
    out = app_style.styled_copy(fig, AppStyle(), None, None, [900, 500])
    assert out.layout.xaxis.nticks and out.layout.xaxis2.dtick == 1 and out.layout.xaxis.dtick is None
