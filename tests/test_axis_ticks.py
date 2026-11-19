"""Manual axis ticks (2026-11-19): ``core.ticks`` settings, their PlotSpec round-trip, the restyle and the Style panel's Axis ticks section."""

from __future__ import annotations

import dataclasses

import plotly.graph_objects as go
import pytest

from kabal.core import figure_template as ft
from kabal.core import plotspec as ps
from kabal.core import ticks as tk
from kabal.ui import app_style
from kabal.ui.app import KabalApp
from kabal.ui.app_style import AppStyle, PlotLook, StyledPlotly
from tests.test_style_panel import _clean_style, _open_experiment, app  # noqa: F401  (fixtures)


def test_clean_ticks_keeps_only_valid_non_default_settings() -> None:
    assert tk.clean_ticks({"x": {"every": 0.5, "start": 1, "minor": True, "format": "0.00"}}) == {
        "x": {"every": 0.5, "start": 1.0, "minor": True, "format": "0.00"}
    }
    assert tk.clean_ticks({"x": {"every": 0, "format": "auto"}, "y": {"start": 2}, "z": {"every": 1}}) == {}  # a start needs a step
    assert tk.clean_ticks({"y": {"every": "wide", "minor": "yes", "format": "13"}}) == {}
    assert tk.clean_ticks({"y": {"minor": False}}) == {"y": {"minor": False}}
    assert tk.clean_ticks(None) == {} and tk.clean_ticks([1]) == {}


def test_ticks_text_and_plotly_settings() -> None:
    assert tk.ticks_text({}) == "Automatic"
    assert tk.ticks_text({"x": {"every": 0.5, "start": 1.0}, "y": {"minor": False, "format": "sci"}}) == "X every 0.5 from 1 · Y minor off, Scientific"
    s = tk.plotly_tick_settings({"every": 2.0, "start": 1.0, "format": "0.0", "minor": True})
    assert s == {"tickmode": "linear", "dtick": 2.0, "tick0": 1.0, "tickformat": ".1f", "minor": True}
    assert tk.plotly_tick_settings({}, template_format="0.00") == {"tickformat": ".2f"}
    assert tk.plotly_tick_settings({"format": "auto"}, template_format="0.00") == {"tickformat": ".2f"}  # auto = the template's


def test_the_spec_stores_ticks_only_when_used_and_round_trips() -> None:
    plain = ps.default_spec("profile", ["EXP-1"])
    assert "axis_ticks" not in ps.to_json(plain)  # a spec without ticks serialises exactly as before
    spec = dataclasses.replace(plain, axis_ticks={"x": {"every": 0.5, "minor": True}})
    back = ps.parse(ps.to_json(spec)).spec
    assert back is not None and back.axis_ticks == {"x": {"every": 0.5, "minor": True}}
    assert ps.recipe_key(spec) == ps.recipe_key(plain)  # a look, not a recipe: the "already in a dashboard" star ignores it
    bad = ps.parse({**ps.to_dict(plain), "axis_ticks": {"x": {"every": -1, "format": "0.0"}}})
    assert bad.spec is not None and bad.spec.axis_ticks == {"x": {"format": "0.0"}}
    assert any(i.path == "axis_ticks" and i.level == "warning" for i in bad.issues)


def _fig(**axes: object) -> go.Figure:
    fig = go.Figure(go.Scatter(x=[0.0, 1.0, 2.0, 3.0], y=[1.0, 2.0, 3.0, 4.0]))
    fig.update_xaxes(title_text="Capacity", ticks="inside", **{k[2:]: v for k, v in axes.items() if k.startswith("x_")})
    fig.update_yaxes(title_text="Voltage", ticks="inside", **{k[2:]: v for k, v in axes.items() if k.startswith("y_")})
    return fig


def test_every_start_and_format_are_applied_to_the_main_axes() -> None:
    look = PlotLook.of(ticks={"x": {"every": 0.5, "start": 0.25, "format": "0.00"}, "y": {"format": "sci"}})
    out = app_style.styled_copy(_fig(), AppStyle(), None, look)
    assert (out.layout.xaxis.tickmode, out.layout.xaxis.dtick, out.layout.xaxis.tick0, out.layout.xaxis.tickformat) == ("linear", 0.5, 0.25, ".2f")
    assert out.layout.yaxis.tickformat == ".2~e" and out.layout.yaxis.dtick is None
    assert _fig().layout.xaxis.dtick is None  # the figure as built is untouched


def test_minor_ticks_on_and_off() -> None:
    on = app_style.styled_copy(_fig(), AppStyle(), None, PlotLook.of(ticks={"x": {"minor": True}}))
    assert on.layout.xaxis.minor.ticks == "inside" and on.layout.xaxis.minor.ticklen and not on.layout.yaxis.minor.ticks
    built = _fig(x_minor={"ticks": "outside"})
    off = app_style.styled_copy(built, AppStyle(), None, PlotLook.of(ticks={"x": {"minor": False}}))
    assert off.layout.xaxis.minor.ticks == ""
    same = app_style.styled_copy(built, AppStyle(), None, PlotLook.of(ticks={"x": {"minor": True}}))
    assert same.layout.xaxis.minor.ticks == "outside"  # already drawn: kept


def test_a_manual_step_wins_over_the_automatic_whole_numbers() -> None:
    fig = go.Figure(go.Scatter(x=[1, 2, 3], y=[1, 2, 3]))
    fig.update_xaxes(title_text="Cycle number")
    auto = app_style.styled_copy(fig, AppStyle())
    assert auto.layout.xaxis.dtick == 1
    manual = app_style.styled_copy(fig, AppStyle(), None, PlotLook.of(ticks={"x": {"every": 2, "start": 1}}))
    assert manual.layout.xaxis.dtick == 2 and manual.layout.xaxis.tick0 == 1.0


def test_log_axes_take_the_step_in_decades_and_category_axes_are_left_alone() -> None:
    fig = go.Figure(go.Scatter(x=[1e-3, 1.0], y=[1, 2]))
    fig.update_xaxes(type="log")
    out = app_style.styled_copy(fig, AppStyle(), None, PlotLook.of(ticks={"x": {"every": 2, "start": 0.01}}))
    assert out.layout.xaxis.dtick == 2 and out.layout.xaxis.tick0 == pytest.approx(-2.0)
    cat = go.Figure(go.Bar(x=["a", "b"], y=[1, 2]))
    cat.update_xaxes(type="category")
    out = app_style.styled_copy(cat, AppStyle(), None, PlotLook.of(ticks={"x": {"every": 2, "format": "0.0"}}))
    assert out.layout.xaxis.dtick is None and not out.layout.xaxis.tickformat


def test_the_template_number_format_is_the_default_and_the_plot_wins() -> None:
    base = ft.SCREEN_BASELINE
    tpl = dataclasses.replace(base, id="t", name="t", origin="project", ticks=dataclasses.replace(base.ticks, number_format="0.0"))
    assert not AppStyle(template=tpl).is_identity()
    out = app_style.styled_copy(_fig(), AppStyle(template=tpl))
    assert out.layout.xaxis.tickformat == ".1f" and out.layout.yaxis.tickformat == ".1f"
    out = app_style.styled_copy(_fig(), AppStyle(template=tpl), None, PlotLook.of(ticks={"y": {"format": "0.00"}}))
    assert out.layout.xaxis.tickformat == ".1f" and out.layout.yaxis.tickformat == ".2f"
    own = app_style.styled_copy(_fig(x_tickformat=".3f"), AppStyle(template=tpl))
    assert own.layout.xaxis.tickformat == ".3f"  # the builder's own format is kept
    back, warnings = ft.from_dict(tpl.to_dict())
    assert back.ticks.number_format == "0.0" and not warnings
    old = tpl.to_dict()
    old["ticks"].pop("number_format")  # a template saved before the field existed
    assert ft.from_dict(old)[0].ticks.number_format == "auto"


def test_the_pane_keeps_ticks_in_its_own_params_for_a_dashboard_panel() -> None:
    pane = StyledPlotly(_fig(), style_group="dashboard", style_kind="P1")
    pane.set_look(PlotLook.of(ticks={"x": {"every": 1.0}}))
    assert pane.axis_ticks == {"x": {"every": 1.0}}
    assert pane._to_figure(pane.object).layout.xaxis.dtick == 1.0
    assert pane.look().ticks == {"x": {"every": 1.0}}


def test_a_dashboard_panel_stores_its_ticks_in_its_plotspec(app: KabalApp) -> None:  # noqa: F811
    from kabal.storage.dashboards import DashboardStore
    from tests.test_style_panel import _profile_panel

    _dash, pid = _profile_panel(app)
    app.mode_switch.value = "Dashboard"
    sp = app.style_panel
    sp.open()
    sp.ticks_btn.clicks += 1
    assert sp.ticks.key == pid
    sp.ticks.y.mode.value = "Every"
    sp.ticks.y.every.value = 0.25
    sp.ticks.x.fmt.value = "0.0"
    stored = DashboardStore(app.catalog).get_panel(pid).load_spec().spec
    assert stored is not None and stored.axis_ticks == {"x": {"format": "0.0"}, "y": {"every": 0.25}}
    card = app.dashboard_view.cards[pid]
    shown = card.plot._to_figure(card.plot.object)
    assert shown.layout.yaxis.dtick == 0.25 and shown.layout.xaxis.tickformat == ".1f"
    # the measured plot area (a probe sets it) decides the automatic tick count of the panel; a manual step still wins
    card.plot.size_hint = [240, 160]
    small = card.plot._to_figure(card.plot.object)
    card.plot.size_hint = [1000, 600]
    big = card.plot._to_figure(card.plot.object)
    assert small.layout.yaxis.dtick == big.layout.yaxis.dtick == 0.25
    assert small.layout.xaxis.nticks < big.layout.xaxis.nticks


def test_the_style_panel_sets_ticks_per_plot_and_axis(app: KabalApp) -> None:  # noqa: F811
    _open_experiment(app)
    sp = app.style_panel
    sp.open()
    sp.ticks_btn.clicks += 1
    assert sp.ticks.box.visible
    sp.ticks.plot_select.value = "profile"
    sp.ticks.x.mode.value = "Every"
    assert app_style.view_look("experiment", "profile").ticks == {}  # Every without a step stores nothing yet
    assert sp.ticks.x.mode.value == "Every" and "Type a step" in sp.ticks.note.object
    sp.ticks.x.every.value = 0.5
    sp.ticks.y.minor.value = "On"
    sp.ticks.y.fmt.value = "0.00"
    look = app_style.view_look("experiment", "profile")
    assert look.ticks == {"x": {"every": 0.5}, "y": {"minor": True, "format": "0.00"}}
    assert "X every 0.5" in sp.ticks.summary.object
    shown = app_style.styled_copy(app.experiment_view._profiles_pane.object, app_style.active_style(), None, look)
    assert shown.layout.xaxis.dtick == 0.5 and shown.layout.yaxis.tickformat == ".2f"
    # another plot is untouched, and the star carries the ticks into the PlotSpec
    assert app_style.view_look("experiment", "dqdv").ticks == {}
    assert app.experiment_view.to_plot_spec("profile").axis_ticks == look.ticks
    # back to automatic on one axis, then the whole plot
    sp.ticks.x.mode.value = "Auto"
    assert app_style.view_look("experiment", "profile").ticks == {"y": {"minor": True, "format": "0.00"}}
    sp.ticks.reset_btn.clicks += 1
    assert app_style.view_look("experiment", "profile").ticks == {} and sp.ticks.reset_btn.disabled
    app_style.clear_view_looks()
