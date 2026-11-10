"""Phase 8d review round: a plot's look apart from its template — the cycle gradient and the axis ranges (core model, PlotSpec storage,
the restyle that applies them)."""

from __future__ import annotations

import numpy as np
import plotly.graph_objects as go
import pytest

from kabal.core import plot_look as pl
from kabal.core import plotspec as ps
from kabal.core.analysis.profiles import ProfileTraceData
from kabal.ui import app_style
from kabal.ui.app_style import AppStyle, PlotLook, StyledPlotly
from kabal.ui.plot_style import VIRIDIS_TRUNCATED, build_profile_figure


def _trace(exp: str, cycle: int, direction: str = "discharge") -> ProfileTraceData:
    q = np.linspace(0.0, 2.0, 30)
    v = 3.0 + 0.4 * np.sin(q) * (1 if direction == "charge" else -1) + 0.05 * cycle
    return ProfileTraceData(
        experiment_id=exp, display_name=f"Cell {exp}", cycle=cycle, half_cycle=2 * cycle - (direction == "charge"), direction=direction,
        voltage_V=v, capacity_display=q, raw_max_capacity=2.0, raw_point_count=30, mode="nominal",
    )  # fmt: skip


def _cycles_figure(cycles: tuple[int, ...] = (1, 2, 50)) -> go.Figure:
    return build_profile_figure(traces=[_trace("A", c, d) for c in cycles for d in ("charge", "discharge")], is_single_exp=True)


@pytest.fixture(autouse=True)
def _clean() -> None:
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_looks()
    yield
    app_style.clear_view_looks()


# ---------------------------------------------------------------------------------------------------------- core


def test_gradients_are_cleaned_to_a_preset_or_two_colours() -> None:
    assert pl.clean_gradient({"map": "Plasma"}) == {"map": "plasma"}
    assert pl.clean_gradient({"start": "#f00", "end": "0000ff"}) == {"start": "#FF0000", "end": "#0000FF"}
    assert pl.clean_gradient({"map": "rainbow"}) == {} and pl.clean_gradient({"start": "#f00"}) == {} and pl.clean_gradient("x") == {}


def test_ranges_keep_set_ends_swap_reversed_pairs_and_drop_empty_axes() -> None:
    assert pl.clean_ranges({"x": [0, 150], "y": [None, None]}) == {"x": [0.0, 150.0]}
    assert pl.clean_ranges({"x": [5, 1]}) == {"x": [1.0, 5.0]}
    assert pl.clean_ranges({"y": [None, 4.2]}) == {"y": [None, 4.2]}
    assert pl.clean_ranges({"x": [1, 1], "y": ["a", float("nan")]}) == {}
    assert pl.ranges_text({"x": [0.0, 150.0], "y": [None, 4.2]}) == "X 0 – 150 · Y auto – 4.2"
    assert pl.ranges_text({}) == "Automatic"


def test_spread_mix_and_shades() -> None:
    assert pl.spread(3) == [0.0, 0.5, 1.0] and pl.spread(1) == [0.0] and pl.spread(0) == []
    assert pl.mix("#000000", "#FFFFFF", 0.5) == "#808080"
    light_to_dark = pl.shades("#0072B2", 3)
    assert light_to_dark[1] == "#0072B2"  # the middle shade is the hue itself
    lum = [sum(int(c[i : i + 2], 16) for i in (1, 3, 5)) for c in light_to_dark]
    assert lum[0] > lum[1] > lum[2]  # lowest current lightest, highest darkest


def test_the_look_is_stored_in_the_spec_but_not_in_the_recipe_key() -> None:
    plain = ps.default_spec("profile", ["EXP-1"])
    looked = ps.PlotSpec(**{**plain.__dict__, "curve_gradient": {"map": "plasma"}, "axis_ranges": {"x": [0.0, None]}})
    assert ps.recipe_key(looked) == ps.recipe_key(plain)
    back = ps.parse(ps.to_json(looked)).spec
    assert back.curve_gradient == {"map": "plasma"} and back.axis_ranges == {"x": [0.0, None]}
    assert "curve_gradient" not in ps.to_json(plain) and "axis_ranges" not in ps.to_json(plain)  # old specs serialise as before
    bad = ps.parse({**ps.to_dict(plain), "curve_gradient": {"map": "nope"}, "axis_ranges": {"x": "wide"}})
    assert bad.spec.curve_gradient == {} and bad.spec.axis_ranges == {}
    assert {i.path for i in bad.issues if i.level == "warning"} >= {"curve_gradient", "axis_ranges"}


# ---------------------------------------------------------------------------------------------------------- gradient


def _line_colour_of_cycle(fig: go.Figure, cycle: int) -> set[str]:
    return {t.line.color for t in fig.data if app_style.trace_key(t) == f"Cycle {cycle}"}


def test_the_built_profile_is_coloured_by_cycle_and_detected_as_such() -> None:
    fig = _cycles_figure()
    assert app_style.is_cycle_colored(fig)
    assert {c.lower() for c in _line_colour_of_cycle(fig, 1)} <= {v.lower() for v in VIRIDIS_TRUNCATED}
    multi = build_profile_figure(traces=[_trace("A", 1), _trace("B", 1)], is_single_exp=False)
    assert not app_style.is_cycle_colored(multi)  # Compare colours by experiment


def test_a_gradient_spreads_the_cycles_evenly_from_start_to_end() -> None:
    fig = _cycles_figure((1, 2, 50))  # uneven cycle numbers: still evenly spread along the gradient
    out = app_style.styled_copy(fig, AppStyle(), None, PlotLook.of(gradient={"start": "#000000", "end": "#FFFFFF"}))
    assert _line_colour_of_cycle(out, 1) == {"#000000"}
    assert _line_colour_of_cycle(out, 2) == {"#808080"}
    assert _line_colour_of_cycle(out, 50) == {"#FFFFFF"}
    bar = next(t for t in out.data if t.marker is not None and t.marker.showscale)
    assert list(bar.marker.colorbar.ticktext) == ["1", "2", "50"] and (bar.marker.cmin, bar.marker.cmax) == (0, 2)
    assert bar.marker.colorscale[0][1] == "#000000" and bar.marker.colorscale[-1][1] == "#FFFFFF"
    assert fig is not out and _line_colour_of_cycle(fig, 1) != {"#000000"}  # the built figure is untouched


def test_a_preset_map_and_a_single_curve_on_top_of_it() -> None:
    fig = _cycles_figure((1, 2, 3))
    look = PlotLook.of(colors={"Cycle 2": "#FF00FF"}, gradient={"map": "plasma"})
    out = app_style.styled_copy(fig, AppStyle(), None, look)
    assert _line_colour_of_cycle(out, 1) == {app_style.gradient_color({"map": "plasma"}, 0.0)}
    assert _line_colour_of_cycle(out, 3) == {app_style.gradient_color({"map": "plasma"}, 1.0)}
    assert _line_colour_of_cycle(out, 2) == {"#FF00FF"}  # the advanced override wins


def test_no_gradient_leaves_the_builders_colours() -> None:
    fig = _cycles_figure()
    assert app_style.styled_copy(fig, AppStyle(), None, PlotLook()) is fig


# ---------------------------------------------------------------------------------------------------------- ranges


def test_ranges_fix_both_ends_or_leave_one_automatic() -> None:
    fig = _cycles_figure()
    out = app_style.styled_copy(fig, AppStyle(), None, PlotLook.of(ranges={"x": [0.5, 1.5], "y": [None, 4.0]}))
    assert list(out.layout.xaxis.range) == [0.5, 1.5] and out.layout.xaxis.autorange is False
    assert list(out.layout.yaxis.range) == [None, 4.0] and out.layout.yaxis.autorange == "min"
    assert "ranges" in str(out.layout.uirevision)  # a zoom kept by the browser does not hide the new range


def test_a_log_axis_takes_data_units() -> None:
    fig = go.Figure(go.Scatter(x=[1e-5, 1.0], y=[0, 1]))
    fig.update_xaxes(type="log")
    out = app_style.styled_copy(fig, AppStyle(), None, PlotLook.of(ranges={"x": [1e-4, 10.0]}))
    assert [round(v, 6) for v in out.layout.xaxis.range] == [-4.0, 1.0]


def test_a_reversed_axis_keeps_its_direction() -> None:
    fig = go.Figure(go.Scatter(x=[0, 1], y=[0, 1]))
    fig.update_xaxes(autorange="reversed")
    out = app_style.styled_copy(fig, AppStyle(), None, PlotLook.of(ranges={"x": [0.2, 0.8]}))
    assert list(out.layout.xaxis.range) == [0.8, 0.2]


def test_the_view_store_keeps_each_part_of_the_look_apart() -> None:
    pane = StyledPlotly(_cycles_figure(), style_group="experiment", style_kind="profile")
    app_style.set_view_curve_colors("experiment", "profile", {"Cycle 1": "#123456"})
    app_style.set_view_gradient("experiment", "profile", {"map": "cividis"})
    app_style.set_view_ranges("experiment", "profile", {"x": [0, 1]})
    app_style.set_view_curve_colors("experiment", "profile", {})
    look = pane.look()
    assert look.colors == {} and look.gradient == {"map": "cividis"} and look.ranges == {"x": [0.0, 1.0]}
    dash = StyledPlotly(_cycles_figure(), style_group="dashboard", style_kind="P1")
    dash.set_look(PlotLook.of(gradient={"map": "magma"}, ranges={"y": [2.5, 4.5]}))
    assert dash.curve_gradient == {"map": "magma"} and dash.axis_ranges == {"y": [2.5, 4.5]}
    shown = dash._to_figure(dash.object)
    assert list(shown.layout.yaxis.range) == [2.5, 4.5]
