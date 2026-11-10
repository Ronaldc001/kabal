"""Phase 8d review 2026-11-10: line and marker styles (template defaults and per-curve overrides) and typesetting in the restyle."""

from __future__ import annotations

import json
from dataclasses import replace

import plotly.graph_objects as go

from kabal.core import figure_template as ft
from kabal.core import plot_look as pl
from kabal.core import plotspec as ps
from kabal.core.typeset import MINUS
from kabal.ui import app_style
from kabal.ui.app_style import AppStyle, PlotLook


def _half(cycle: int, direction: str, group: str = "") -> go.Scatter:
    """A profile half-cycle as the builders draw it: charge solid, discharge dashed, hover data (name, cycle, direction, unit)."""
    return go.Scatter(
        x=[0.0, 1.0], y=[3.0, 3.5], mode="lines", line={"color": "#0072B2", "dash": "solid" if direction == "charge" else "dash", "width": 2},
        customdata=[["Cell A", cycle, direction, "mAh"]] * 2, legendgroup=group or None, showlegend=False,
    )  # fmt: skip


def _profile() -> go.Figure:
    fig = go.Figure([_half(c, d) for c in (1, 2) for d in ("charge", "discharge")])
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="lines", name="Discharge", legendgroup="__style_discharge", line={"dash": "dash"}))
    return fig


# ---------------------------------------------------------------------------------------------------------- model


def test_clean_line_style_keeps_only_valid_fields_and_bounds_sizes() -> None:
    raw = {"mode": "markers", "dash": "dashdot", "dash_discharge": "zigzag", "symbol": "square", "width_pt": 40, "marker_pt": "6", "x": 1}
    assert pl.clean_line_style(raw) == {"mode": "markers", "dash": "dashdot", "symbol": "square", "width_pt": 12.0, "marker_pt": 6.0}
    assert pl.clean_line_style({"mode": "wiggle", "width_pt": -1}) == {}
    assert pl.clean_line_styles({"*": {"mode": "lines"}, "A": {"bad": 1}, "": {"mode": "lines"}}) == {"*": {"mode": "lines"}}


def test_the_most_specific_style_wins_per_field() -> None:
    styles = {"*": {"mode": "lines+markers", "symbol": "circle"}, "A": {"symbol": "square"}, "A@1 µA": {"dash": "dot"}}
    assert pl.resolve_line_style(styles, "A@1 µA", "A") == {"mode": "lines+markers", "symbol": "square", "dash": "dot"}
    assert pl.resolve_line_style(styles, "B@1 µA", "B") == {"mode": "lines+markers", "symbol": "circle"}
    assert pl.line_style_text({}) == "As built"
    assert pl.line_style_text({"mode": "markers", "symbol": "square", "marker_pt": 6}) == "Markers · square · marker 6 pt"


def test_curve_styles_round_trip_in_the_plotspec_and_stay_out_of_the_recipe() -> None:
    spec = ps.PlotSpec(kind="profile", experiments=[ps.ExperimentRef(id="EXP-0001", name="B21 · T01")])
    styled = replace(spec, curve_styles={"*": {"mode": "markers", "symbol": "diamond"}})
    text = ps.to_json(styled)
    assert json.loads(text)["curve_styles"] == {"*": {"mode": "markers", "symbol": "diamond"}}
    back = ps.parse(text).spec
    assert back is not None and back.curve_styles == {"*": {"mode": "markers", "symbol": "diamond"}}
    assert ps.recipe_key(back) == ps.recipe_key(ps.parse(ps.to_json(spec)).spec)  # the look is not part of the recipe
    assert "curve_styles" not in json.loads(ps.to_json(spec))  # a spec without styles serialises as before
    look = PlotLook.from_fields(back)
    assert look.styles == {"*": {"mode": "markers", "symbol": "diamond"}} and look.spec_fields()["curve_styles"] == back.curve_styles


def test_a_template_stored_before_the_line_fields_reads_without_warnings() -> None:
    old = ft.SCREEN_BASELINE.to_dict()
    for name in ("dash_charge", "curve_mode", "marker_symbol"):
        old["lines"].pop(name)
    tpl, warnings = ft.from_dict(old)
    assert not [w for w in warnings if "lines." in w], warnings
    assert (tpl.lines.dash_charge, tpl.lines.curve_mode, tpl.lines.marker_symbol) == ("solid", "as_built", "as_built")
    assert ft.check_value("lines", "dash_charge", "dashdot") == ("dashdot", None)
    assert ft.check_value("lines", "curve_mode", "zigzag")[1] is not None


# ---------------------------------------------------------------------------------------------------------- restyle


def test_the_baseline_draws_charge_solid_and_discharge_dashed_as_built() -> None:
    fig = _profile()
    assert app_style.styled_copy(fig, AppStyle()) is fig  # nothing to do: no copy


def test_template_defaults_change_charge_discharge_dash_mode_and_symbol() -> None:
    tpl = replace(ft.SCREEN_BASELINE, lines=replace(ft.SCREEN_BASELINE.lines, dash_charge="dot", dash_discharge="dashdot",
                                                       curve_mode="lines+markers", marker_symbol="square"))  # fmt: skip
    out = app_style.styled_copy(_profile(), AppStyle(template=tpl))
    halves = [t for t in out.data if app_style.trace_key(t)]
    assert {app_style.trace_direction(t): t.line.dash for t in halves} == {"charge": "dot", "discharge": "dashdot"}
    assert all(t.mode == "lines+markers" and t.marker.symbol == "square" for t in halves)
    style_key = next(t for t in out.data if t.legendgroup == "__style_discharge")
    assert style_key.mode == "lines"  # a legend style key is not a curve: left as built


def test_a_curve_style_overrides_the_plot_style_and_its_width_is_real_points() -> None:
    look = PlotLook.of(styles={"*": {"mode": "markers", "marker_pt": 6}, "Cycle 2": {"mode": "lines", "dash": "dot", "width_pt": 3}})
    out = app_style.styled_copy(_profile(), AppStyle(), None, look)
    c1 = [t for t in out.data if app_style.trace_key(t) == "Cycle 1"]
    c2 = [t for t in out.data if app_style.trace_key(t) == "Cycle 2"]
    assert all(t.mode == "markers" and t.marker.size == round(ft.pt_to_px(6), 3) for t in c1)
    assert all(t.mode == "lines" and t.line.dash == "dot" and t.line.width == round(ft.pt_to_px(3), 3) for t in c2)


def test_discharge_dash_of_a_curve_style_applies_to_its_discharge_half_only() -> None:
    look = PlotLook.of(styles={"*": {"dash": "solid", "dash_discharge": "dot"}})
    out = app_style.styled_copy(_profile(), AppStyle(), None, look)
    halves = [t for t in out.data if app_style.trace_key(t)]
    assert {app_style.trace_direction(t): t.line.dash for t in halves} == {"charge": "solid", "discharge": "dot"}


def test_a_group_style_covers_the_experiment_x_current_curves_of_its_experiment() -> None:
    fig = go.Figure()
    for eid in ("A", "B"):
        for label in ("1 µA", "5 µA"):
            fig.add_trace(go.Scatter(x=[1, 2], y=[1, 2], mode="lines", legendgroup=eid, line={"color": "#0072B2"},
                                     meta={"kabal_key": f"{eid}@{label}", "kabal_group": eid, "kabal_label": label, "kabal_group_label": f"Cell {eid}"}))  # fmt: skip
    out = app_style.styled_copy(fig, AppStyle(), None, PlotLook.of(styles={"A": {"mode": "markers"}}))
    assert [t.mode for t in out.data] == ["markers", "markers", "lines", "lines"]
    # a colour for the whole experiment, and one (experiment, current) colour by hand
    out = app_style.styled_copy(fig, AppStyle(), {"B": "#111111", "A@5 µA": "#222222"})
    assert [t.line.color for t in out.data] == ["#0072B2", "#222222", "#111111", "#111111"]


def test_typesetting_is_applied_to_titles_names_and_legend_groups() -> None:
    fig = go.Figure(go.Scatter(x=[1], y=[1], name="1 M LiPF6", legendgrouptitle_text="B22 · Li2S"))
    fig.update_layout(xaxis_title_text="Capacity (mAh g-1)", yaxis_title_text="Potential (V vs Li+/Li)")
    assert app_style.needs_typesetting(fig)
    out = app_style.styled_copy(fig, AppStyle())
    assert out is not fig and not app_style.needs_typesetting(out)
    assert out.layout.xaxis.title.text == f"Capacity (mAh g<sup>{MINUS}1</sup>)"
    assert out.layout.yaxis.title.text == "Potential (V vs Li<sup>+</sup>/Li)"
    assert out.data[0].name == "1 M LiPF<sub>6</sub>" and out.data[0].legendgrouptitle.text == "B22 · Li<sub>2</sub>S"
    assert fig.data[0].name == "1 M LiPF6"  # the figure held by the view stays as built


def test_a_figure_with_nothing_to_typeset_is_not_copied() -> None:
    fig = go.Figure(go.Scatter(x=[1], y=[1], name="B21 · T01"))
    fig.update_layout(xaxis_title_text="Capacity (mAh·g⁻¹)")
    assert app_style.styled_copy(fig, AppStyle()) is fig


def test_curve_entries_name_curves_by_display_name_and_keep_the_id_as_key() -> None:
    fig = go.Figure([
        go.Scatter(x=[1], y=[1], name="B21 · T01", legendgroup="exp_EXP-0001"),
        go.Scatter(x=[1], y=[1], name="B22 · XCL08", legendgroup="exp_EXP-0002"),
    ])  # fmt: skip
    entries = app_style.curve_entries(fig)
    assert [(e.key, e.label) for e in entries] == [("exp_EXP-0001", "B21 · T01"), ("exp_EXP-0002", "B22 · XCL08")]
