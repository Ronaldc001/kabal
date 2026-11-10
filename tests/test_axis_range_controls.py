"""Phase 8d review round: axis ranges in a plot's options (X / Y from-to, "Use current zoom", "Reset"), kept with the plot's look and stored
in the PlotSpec when it is starred."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import plotly.graph_objects as go
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import app_style, figure_cache
from kabal.ui.app import KabalApp
from kabal.ui.app_style import AppStyle, StyledPlotly
from kabal.ui.axis_range_controls import AxisRangeControls, parse_bound, zoom_ranges
from tests.test_style_panel import _cycling


@pytest.fixture(autouse=True)
def _clean() -> Generator[None, None, None]:
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_looks()
    yield
    app_style.clear_view_looks()


def _pane(kind: str = "profile", group: str = "experiment", log_x: bool = False) -> StyledPlotly:
    fig = go.Figure(go.Scatter(x=[1e-3, 10.0], y=[2.0, 4.0]))
    if log_x:
        fig.update_xaxes(type="log")
    return StyledPlotly(fig, style_group=group, style_kind=kind)


def test_typed_values_set_the_ranges_of_the_plot_kind_and_empty_is_automatic() -> None:
    pane = _pane()
    c = AxisRangeControls(lambda: pane)
    c.x_lo.value, c.x_hi.value = "0", "1.5"
    c.y_hi.value = "4,2"  # a decimal comma is read as a point
    assert app_style.view_look("experiment", "profile").ranges == {"x": [0.0, 1.5], "y": [None, 4.2]}
    shown = pane._to_figure(pane.object)
    assert list(shown.layout.xaxis.range) == [0.0, 1.5] and shown.layout.yaxis.autorange == "min"
    c.y_hi.value = "abc"
    assert "not a number" in c.note.object and app_style.view_look("experiment", "profile").ranges["y"] == [None, 4.2]  # kept
    c.reset()
    assert app_style.view_look("experiment", "profile").ranges == {} and c.x_lo.value == "" and c.reset_btn.disabled


def test_use_current_zoom_copies_the_browsers_ranges_and_converts_a_log_axis() -> None:
    pane = _pane("nyquist", log_x=True)
    c = AxisRangeControls(lambda: pane)
    c.use_zoom()
    assert "Zoom the plot first" in c.note.object
    pane.viewport = {"xaxis.range": [-2.0, 0.0], "yaxis.range": [2.5, 3.5]}
    c.use_zoom()
    look = app_style.view_look("experiment", "nyquist")
    assert [round(v, 9) for v in look.ranges["x"]] == [0.01, 1.0] and look.ranges["y"] == [2.5, 3.5]
    assert c.x_lo.value == "0.01" and c.y_hi.value == "3.5"
    pane.relayout_data = {"xaxis.range[0]": 0.0, "xaxis.range[1]": 1.0}
    pane.viewport = {}
    assert zoom_ranges(pane) == {"x": [1.0, 10.0]}


def test_bounds_and_kinds() -> None:
    assert parse_bound("") == (None, True) and parse_bound(" 2.5 ") == (2.5, True) and parse_bound("x") == (None, False)
    c = AxisRangeControls(lambda: _pane("bode"))
    assert not c.box.visible  # Bode has two plots: no single range
    assert not AxisRangeControls(lambda: None).box.visible


# ---------------------------------------------------------------------------------------------------------- in the app


@pytest.fixture()
def app(tmp_path: Path) -> Generator[KabalApp, None, None]:
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "ranges.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-0002", name="Cell B", batch="B22", cell_id="XCL08")
    _cycling(cat, "EXP-0001", "D1")
    _cycling(cat, "EXP-0002", "D2")
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def test_the_expanded_plot_options_set_the_ranges_that_travel_with_the_star(app: KabalApp) -> None:
    app.mode_switch.value = "Experiment"
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    ev.refresh()
    ev._expand_plot("profiles", "Voltage profile")
    controls = ev._cycling.ranges
    assert controls.box.visible
    controls.x_lo.value, controls.x_hi.value = "0", "0.5"
    assert app_style.view_look("experiment", "profile").ranges == {"x": [0.0, 0.5]}
    shown = ev._profiles_pane._to_figure(ev._profiles_pane.object)  # the card shows the same plot kind: the same ranges
    assert list(shown.layout.xaxis.range) == [0.0, 0.5]
    spec = ev.to_plot_spec("profile")
    assert spec.axis_ranges == {"x": [0.0, 0.5]}
    assert ev.to_plot_spec("dqdv").axis_ranges == {}


def test_compare_one_plot_has_ranges_per_plot_type(app: KabalApp) -> None:
    app.sidebar.set_comparison(["EXP-0001", "EXP-0002"])
    app.mode_switch.value = "Compare"
    cv = app.compare_view
    r = cv._cycling.ranges
    assert r.box.visible
    r.y_lo.value, r.y_hi.value = "2.5", "3.5"
    assert app_style.view_look("compare", "profile").ranges == {"y": [2.5, 3.5]}
    assert cv.to_plot_spec("profile").axis_ranges == {"y": [2.5, 3.5]}
    cv.apply_plot_spec(cv.to_plot_spec("retention"))  # another kind: its own (empty) ranges
    assert app_style.view_look("compare", "retention").ranges == {}
    cv.active_one_plot_type = "DRT"
    assert cv._one_plot_pane.effective_kind == "drt_overlay"  # the DRT view shown (Overlay) is the key of its look
    cv._drt_cmp.evo.view_sel.value = "Cascade"
    assert cv._one_plot_pane.effective_kind == "drt_cascade"
