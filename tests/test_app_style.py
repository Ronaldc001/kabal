"""Phase 8d F2: the active style template restyles the app's own plots (``ui/app_style.py``), without a browser.

The central claim is golden equality: ``Kabal (screen)`` (the baseline) changes **nothing** in a figure a builder produced.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace

import numpy as np
import plotly.graph_objects as go
import pytest

from kabal.core import figure_template as ft
from kabal.core.analysis.profiles import ProfileTraceData
from kabal.ui.app_style import AppStyle, StyledPlotly, curve_keys, restyle, styled_copy, trace_key
from kabal.ui.figure_cache import fresh_copy
from kabal.ui.plot_style import OKABE_ITO_PALETTE, VIRIDIS_TRUNCATED, build_profile_figure


def _trace(exp: str, cycle: int, direction: str = "discharge", half: int = 1) -> ProfileTraceData:
    q = np.linspace(0.0, 2.0, 40)
    v = 3.0 + 0.5 * np.sin(q) * (1 if direction == "charge" else -1) + 0.1 * cycle
    return ProfileTraceData(
        experiment_id=exp, display_name=f"Cell {exp}", cycle=cycle, half_cycle=half, direction=direction,
        voltage_V=v, capacity_display=q, raw_max_capacity=2.0, raw_point_count=40, mode="nominal",
    )  # fmt: skip


def single_figure() -> go.Figure:
    traces = [_trace("EXP-A", c, d, h) for c, h in ((1, 1), (2, 3), (3, 5)) for d in ("charge", "discharge")]
    return build_profile_figure(traces=traces, is_single_exp=True)


def multi_figure() -> go.Figure:
    traces = [_trace(e, 1, d) for e in ("EXP-A", "EXP-B", "EXP-C") for d in ("charge", "discharge")]
    return build_profile_figure(traces=traces, is_single_exp=False)


def _json(fig: go.Figure) -> str:
    return json.dumps(fig.to_plotly_json(), sort_keys=True, default=lambda o: o.tolist() if hasattr(o, "tolist") else str(o))


def _template(slug: str) -> ft.FigureTemplate:
    return next(t for t in ft.BUILTIN_TEMPLATES if t.id == f"builtin:{slug}")


# ------------------------------------------------------------------------------------------------ golden equality


@pytest.mark.parametrize("make", [single_figure, multi_figure])
def test_kabal_screen_changes_nothing(make) -> None:
    """The baseline template is the identity: the restyle code runs and leaves the figure's JSON byte for byte as built."""
    fig = make()
    before = _json(fig)
    style = AppStyle(template=_template("kabal-screen"))
    assert style.is_identity()
    assert _json(restyle(fresh_copy(fig), style)) == before
    assert styled_copy(fig, style) is fig  # no copy at all for the default look


def test_the_ratio_code_is_a_no_op_at_ratio_one() -> None:
    """Not only the shortcut: forced through the whole restyle with an equal-valued but not identical template (a renamed copy), still nothing changes."""
    fig = multi_figure()
    before = _json(fig)
    clone = replace(_template("kabal-screen"), id="project:x", name="Copy", origin=ft.ORIGIN_PROJECT)
    out = restyle(fresh_copy(fig), AppStyle(template=clone, font_delta_pt=0.0))
    assert _json(out) == before


def test_baseline_values_are_todays_screen_constants() -> None:
    """``Kabal (screen)`` in points x 96/72 = the ``SCREEN_*`` pixel constants of plot_style."""
    from kabal.ui import plot_style as ps

    b = ft.SCREEN_BASELINE
    px = ft.pt_to_px
    assert px(b.sizes.axis_title) == pytest.approx(ps.SCREEN_AXIS_FONT_PX)
    assert px(b.sizes.tick) == pytest.approx(ps.SCREEN_TICK_FONT_PX)
    assert px(b.sizes.legend) == pytest.approx(ps.SCREEN_LEGEND_FONT_PX)
    assert px(b.sizes.title) == pytest.approx(ps.SCREEN_TITLE_FONT_PX)
    assert px(b.lines.width_pt) == pytest.approx(ps.SCREEN_LINE_WIDTH)
    assert px(b.ticks.major_len_pt) == pytest.approx(ps.SCREEN_TICK_LEN)
    assert px(b.ticks.line_pt) == pytest.approx(ps.SCREEN_TICK_WIDTH)
    assert b.palette.categorical == tuple(OKABE_ITO_PALETTE)
    assert b.font_stack == ps.PLOT_FONT_FAMILY


# ------------------------------------------------------------------------------------------------ sizes


def test_a_larger_template_scales_text_lines_and_ticks_by_the_ratio() -> None:
    fig = single_figure()
    slide = _template("slide-16x9")
    out = restyle(fresh_copy(fig), AppStyle(template=slide))
    r_tick = slide.sizes.tick / ft.SCREEN_BASELINE.sizes.tick
    r_axis = slide.sizes.axis_title / ft.SCREEN_BASELINE.sizes.axis_title
    r_line = slide.lines.width_pt / ft.SCREEN_BASELINE.lines.width_pt
    assert out.layout.xaxis.tickfont.size == pytest.approx(fig.layout.xaxis.tickfont.size * r_tick, abs=0.01)
    assert out.layout.yaxis.title.font.size == pytest.approx(fig.layout.yaxis.title.font.size * r_axis, abs=0.01)
    assert out.layout.xaxis.ticklen == pytest.approx(fig.layout.xaxis.ticklen * slide.ticks.major_len_pt / 6.0, abs=0.01)
    widths_before = [t.line.width for t in fig.data if t.line.width]
    widths_after = [t.line.width for t in out.data if t.line.width]
    assert widths_after == [pytest.approx(w * r_line, abs=0.01) for w in widths_before]


def test_the_font_step_changes_every_text_size_and_zero_is_the_identity() -> None:
    fig = single_figure()
    style = AppStyle(template=ft.SCREEN_BASELINE, font_delta_pt=1.0)
    assert not style.is_identity()
    out = restyle(fresh_copy(fig), style)
    assert out.layout.xaxis.tickfont.size == pytest.approx(fig.layout.xaxis.tickfont.size * 11.5 / 10.5, abs=0.01)
    assert AppStyle(template=ft.SCREEN_BASELINE, font_delta_pt=0.0).is_identity()


def test_the_original_figure_is_never_modified() -> None:
    fig = multi_figure()
    before = _json(fig)
    styled_copy(fig, AppStyle(template=_template("slide-16x9"), font_delta_pt=2.0), {"EXP-A": "#112233"})
    assert _json(fig) == before


# ------------------------------------------------------------------------------------------------ colours


def _line_colors(fig: go.Figure) -> dict[str, str]:
    return {t.legendgroup: t.line.color for t in fig.data if t.line.color}


def test_a_different_categorical_palette_recolours_experiments_by_position() -> None:
    fig = multi_figure()
    origin = _template("origin-like")
    out = restyle(fresh_copy(fig), AppStyle(template=origin))
    before, after = _line_colors(fig), _line_colors(out)
    assert before["EXP-A"] == OKABE_ITO_PALETTE[0] and after["EXP-A"] == origin.palette.categorical[0]
    assert after["EXP-B"] == origin.palette.categorical[1] and after["EXP-C"] == origin.palette.categorical[2]


def test_cycle_colours_keep_the_sequential_palette_when_only_the_categorical_one_changes() -> None:
    fig = single_figure()
    out = restyle(fresh_copy(fig), AppStyle(template=_template("origin-like")))  # categorical differs, sequential is viridis as before
    assert [t.line.color for t in out.data] == [t.line.color for t in fig.data]
    assert all(t.line.color in VIRIDIS_TRUNCATED for t in out.data if t.line.color)


def test_a_different_sequential_palette_recolours_the_cycles() -> None:
    fig = single_figure()
    t = replace(ft.SCREEN_BASELINE, id="project:p", origin=ft.ORIGIN_PROJECT, palette=replace(ft.SCREEN_BASELINE.palette, sequential="plasma"))
    out = restyle(fresh_copy(fig), AppStyle(template=t))
    assert [x.line.color for x in out.data] != [x.line.color for x in fig.data]


def test_per_curve_overrides_win_and_apply_to_the_whole_legend_group() -> None:
    fig = multi_figure()
    out = restyle(fresh_copy(fig), AppStyle(), {"EXP-B": "#123456"})
    for trace in out.data:
        if trace.legendgroup == "EXP-B":
            assert trace.line.color == "#123456"
        else:
            assert trace.line.color == next(t for t in fig.data if t.legendgroup == trace.legendgroup).line.color


def test_consistent_experiment_colours_come_from_the_palette_and_overrides_beat_them() -> None:
    fig = multi_figure()
    tpl = ft.SCREEN_BASELINE
    style = AppStyle(template=tpl, consistent_colors=True, experiment_colors={"EXP-A": 3, "EXP-B": 0})
    out = restyle(fresh_copy(fig), style, {"EXP-B": "#ABCDEF"})
    colors = _line_colors(out)
    assert colors["EXP-A"] == tpl.palette.categorical[3]
    assert colors["EXP-B"] == "#ABCDEF"
    assert colors["EXP-C"] == _line_colors(fig)["EXP-C"]  # no colour assigned: untouched


def test_consistent_colours_do_not_touch_cycle_coloured_plots() -> None:
    fig = single_figure()  # legend groups are cycles, not experiments
    style = AppStyle(consistent_colors=True, experiment_colors={"EXP-A": 2})
    assert [t.line.color for t in restyle(fresh_copy(fig), style).data] == [t.line.color for t in fig.data]


def test_palette_index_wraps_when_the_palette_is_shorter() -> None:
    fig = multi_figure()
    style = AppStyle(consistent_colors=True, experiment_colors={"EXP-A": 11})
    assert _line_colors(restyle(fresh_copy(fig), style))["EXP-A"] == ft.SCREEN_BASELINE.palette.categorical[11 % 8]


def test_cycle_coloured_curves_get_a_cycle_key_and_can_be_overridden() -> None:
    fig = single_figure()
    assert curve_keys(fig) == ["Cycle 1", "Cycle 2", "Cycle 3"]  # charge and discharge of a cycle share one key
    assert trace_key(fig.data[0]) == trace_key(fig.data[1]) == "Cycle 1"
    out = restyle(fresh_copy(fig), AppStyle(), {"Cycle 2": "#FF00FF"})
    assert [t.line.color for t in out.data if trace_key(t) == "Cycle 2"] == ["#FF00FF", "#FF00FF"]
    assert [t.line.color for t in out.data if trace_key(t) == "Cycle 1"] == [t.line.color for t in fig.data if trace_key(t) == "Cycle 1"]


def test_style_key_traces_and_the_colour_bar_dummy_have_no_curve_key() -> None:
    fig = multi_figure()
    assert curve_keys(fig) == ["EXP-A", "EXP-B", "EXP-C"]  # "Charge" / "Discharge" style keys are not curves


# ------------------------------------------------------------------------------------------------ frame, ticks, grid


def test_frame_ticks_minor_and_grid_follow_the_template_only_where_it_differs() -> None:
    fig = single_figure()
    t = replace(
        ft.SCREEN_BASELINE, id="project:f", origin=ft.ORIGIN_PROJECT, frame=replace(ft.SCREEN_BASELINE.frame, mode="left_bottom"),
        ticks=replace(ft.SCREEN_BASELINE.ticks, direction="out", minor=True), grid=replace(ft.SCREEN_BASELINE.grid, show=True),
    )
    out = restyle(fresh_copy(fig), AppStyle(template=t))
    assert out.layout.xaxis.mirror is False and out.layout.xaxis.ticks == "outside"
    assert out.layout.xaxis.minor.ticks == "outside" and out.layout.xaxis.showgrid is True


# ------------------------------------------------------------------------------------------------ the pane


def test_the_pane_shows_a_restyled_copy_and_keeps_its_object() -> None:
    from kabal.ui import app_style

    fig = multi_figure()
    pane = StyledPlotly(fig)
    before = _json(fig)
    assert pane._to_figure(fig) is fig  # default look: the very same object
    app_style.set_active_style(AppStyle(template=_template("origin-like")), refresh=False)
    try:
        shown = pane._to_figure(fig)
        assert shown is not fig and _line_colors(shown)["EXP-A"] != _line_colors(fig)["EXP-A"]
        assert _json(fig) == before and pane.object is fig
        pane.curve_colors = {"EXP-C": "#0A0B0C"}
        assert _line_colors(pane._to_figure(fig))["EXP-C"] == "#0A0B0C"
    finally:
        app_style.set_active_style(AppStyle(), refresh=False)


def test_changing_the_active_style_redraws_the_live_panes() -> None:
    from kabal.ui import app_style

    pane = StyledPlotly(multi_figure())
    seen: list[int] = []
    pane.param.watch(lambda _e: seen.append(1), "object")
    try:
        app_style.set_active_style(AppStyle(template=_template("slide-16x9")))
        assert seen, "the pane was not told to redraw"
        n = len(seen)
        app_style.set_active_style(AppStyle(template=_template("slide-16x9")))  # same style: nothing to redraw
        assert len(seen) == n
    finally:
        app_style.set_active_style(AppStyle(), refresh=False)


def test_copy_of_a_figure_with_numpy_data_is_independent() -> None:
    fig = single_figure()
    clone = copy.deepcopy(styled_copy(fig, AppStyle(template=_template("slide-16x9"))))
    assert len(clone.data) == len(fig.data)


def test_the_pane_renders_a_bokeh_model_with_its_custom_params_set() -> None:
    """Regression (2026-11-10): the custom params must not be synced to the Bokeh PlotlyPlot model (``uv run kabal`` failed with
    ``AttributeError: PlotlyPlot.curve_colors property descriptor does not exist``)."""
    pane = StyledPlotly(go.Figure(go.Scatter(x=[1, 2], y=[3, 4], name="a")), style_group="experiment", style_kind="profiles", style_label="P")
    root = pane.get_root()
    pane.curve_colors = {"a": "#123456"}  # a change after rendering must not reach the model either
    assert type(root).__name__ == "PlotlyPlot"
    for name in ("curve_colors", "style_group", "style_kind", "style_label"):
        assert name not in root.properties()


def test_the_size_panel_measured_is_never_written_into_the_figure() -> None:
    """2026-11-23: Panel wrote the measured width / height into the server's figure and every later redraw sent the old size back
    (a 999-px figure in a 503-px box; a Compare plot whose height swung between two old values for ever). Zoom ranges still apply."""
    import plotly.graph_objects as go

    from kabal.ui.app_style import StyledPlotly

    fig = go.Figure(go.Scatter(x=[0, 1], y=[0, 1]))
    pane = StyledPlotly(fig, sizing_mode="stretch_both")
    pane.relayout_data = {"width": 999, "height": 630, "autosize": True, "xaxis.range[0]": 0.2, "xaxis.range[1]": 0.8}
    assert fig.layout.width is None and fig.layout.height is None
    assert list(fig.layout.xaxis.range) == [0.2, 0.8]
