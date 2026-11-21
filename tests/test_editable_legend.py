"""Editable legends (2026-11-19): the legend box dragged on the plot, a legend name edited on the plot, entries hidden from the legend
(the curve stays), vertical / horizontal, multi-line names; all of it in the plot's look, the PlotSpec, the Dashboard panel and exports."""

from __future__ import annotations

import plotly.graph_objects as go
import pytest

from kabal.core import figure_template as ft
from kabal.core import plot_look as pl
from kabal.core import plotspec as ps
from kabal.ui import app_style
from kabal.ui import plot_export as pe
from kabal.ui.app_style import PlotLook, StyledPlotly, restyle, trace_key


def _fig() -> go.Figure:
    fig = go.Figure()
    for name in ("Cell A", "Cell B", "Cell C"):
        fig.add_trace(go.Scatter(x=[0, 1, 2], y=[1, 2, 3], name=name, legendgroup=name, showlegend=True))
    fig.update_layout(legend={"x": 1.02, "y": 1.0, "xanchor": "left", "yanchor": "top"})
    return fig


def test_multi_line_names_and_the_legend_layout_are_cleaned() -> None:
    assert pl.clean_legend_name("  Cell   A \r\n 1 M LiTFSI  \n\n") == "Cell A\n1 M LiTFSI"
    assert pl.clean_legend_name("Cell A<br>1 M") == "Cell A\n1 M"  # a name edited in the plot's legend
    assert pl.clean_legend_names({"k": "a\nb", "e": "  "}) == {"k": "a\nb"}
    lay = pl.clean_legend_layout({"x": 0.21234567, "y": 0.8, "xanchor": "left", "yanchor": "bogus", "orientation": "h", "hidden": ["b", "a", "a", 3]})
    assert lay == {"x": 0.2123, "y": 0.8, "xanchor": "left", "orientation": "h", "hidden": ["a", "b"]}
    assert pl.clean_legend_layout({"x": 0.5}) == {} and pl.clean_legend_layout({"x": 9, "y": 0}) == {}  # both or neither, in range


def test_the_restyle_moves_lays_out_hides_and_renames() -> None:
    look = PlotLook.of(legends={"Cell A": "Cell A\n1 M"}, legend_layout={"x": 0.1, "y": 0.9, "xanchor": "left", "yanchor": "top",
                                                                            "orientation": "h", "hidden": ["Cell B"]})  # fmt: skip
    out = restyle(_fig(), app_style.AppStyle(), None, look)
    assert (out.layout.legend.x, out.layout.legend.y, out.layout.legend.orientation) == (0.1, 0.9, "h")
    assert [t.showlegend for t in out.data] == [True, False, True]  # Cell B is out of the legend ...
    assert len(out.data) == 3 and list(out.data[1].y) == [1, 2, 3]  # ... and still drawn
    assert out.data[0].name == "Cell A<br>1 M"


def test_the_legend_layout_is_in_the_plotspec_and_round_trips() -> None:
    spec = ps.default_spec("capacity_ce", ["EXP-1"])
    from dataclasses import replace

    lay = {"x": 0.2, "y": 0.7, "orientation": "h", "hidden": ["EXP-1"]}
    spec = replace(spec, legend_layout=lay, legend_names={"EXP-1": "Two\nlines"})
    back = ps.parse(ps.to_json(spec))
    assert back.ok and back.spec.legend_layout == lay and back.spec.legend_names == {"EXP-1": "Two\nlines"}
    assert "legend_layout" in ps.LOOK_KEYS and ps.recipe_key(spec) == ps.recipe_key(replace(spec, legend_layout={}))  # a look only
    assert PlotLook.from_fields(back.spec).legend_layout == lay


@pytest.fixture
def view_pane():
    app_style.clear_view_looks()
    pane = StyledPlotly(_fig(), style_group="compare", style_kind="capacity_ce", style_label="Capacity & CE")
    yield pane
    app_style.clear_view_looks()


def test_dragging_the_legend_and_editing_a_name_on_the_plot_store_the_look(view_pane: StyledPlotly) -> None:
    assert not view_pane.config.get("edits")  # normal mode: the legend is not draggable, a click toggles a curve
    view_pane.legend_edit = True  # "✎ Edit legend"
    assert view_pane.config["edits"] == {"legendPosition": True, "legendText": True, "axisTitleText": True}  # 2026-11-21: axis titles too
    view_pane.relayout_data = {"legend.x": 0.25, "legend.y": 0.6}
    lay = app_style.view_look("compare", "capacity_ce").legend_layout
    assert (lay["x"], lay["y"], lay["xanchor"], lay["yanchor"]) == (0.25, 0.6, "left", "top")  # the anchors of the figure as built
    view_pane.relayout_data = {"xaxis.range[0]": 0, "xaxis.range[1]": 1}  # a zoom is not a legend move
    assert app_style.view_look("compare", "capacity_ce").legend_layout["x"] == 0.25
    view_pane.restyle_data = [{"name": ["Cell B<br>slow"]}, [1]]
    key = trace_key(_fig().data[1])
    assert app_style.view_look("compare", "capacity_ce").legends == {key: "Cell B\nslow"}
    # the options section follows what was done on the plot
    from kabal.ui.legend_name_controls import LegendNameControls

    controls = LegendNameControls(lambda: view_pane)
    assert controls.rows[key]["input"].value == "Cell B\nslow" and not controls.reset_position.disabled
    controls.rows["Cell C"]["show"].value = False
    controls.layout.value = "Horizontal"
    look = app_style.view_look("compare", "capacity_ce")
    assert look.legend_layout["hidden"] == ["Cell C"] and look.legend_layout["orientation"] == "h"
    controls.rows["Cell A"]["input"].value = "Cell A\n1 M LiTFSI"  # a multi-line field: Enter = a new line
    assert app_style.view_look("compare", "capacity_ce").legends["Cell A"] == "Cell A\n1 M LiTFSI"
    controls.reset_position.clicks += 1
    assert "x" not in app_style.view_look("compare", "capacity_ce").legend_layout
    controls.reset_all.clicks += 1
    assert app_style.view_look("compare", "capacity_ce").is_empty()


def test_a_dashboard_pane_hands_the_edited_legend_to_its_panel() -> None:
    got: list[PlotLook] = []
    pane = StyledPlotly(_fig(), style_group="dashboard", style_kind="P-1")
    pane.on_look_edited = got.append
    pane.relayout_data = {"legend.x": 0.4, "legend.y": 0.3}
    assert got and got[-1].legend_layout["x"] == 0.4


def test_exports_apply_the_legend_layout_and_names() -> None:
    look = PlotLook.of(legends={"Cell A": "A\nline 2"}, legend_layout={"x": 0.05, "y": 0.95, "orientation": "h", "hidden": ["Cell C"]})
    out = pe.export_figure(_fig(), pe.ExportSettings(ft.SCREEN_BASELINE), look)
    assert (out.layout.legend.x, out.layout.legend.orientation) == (0.05, "h")
    assert [t.showlegend for t in out.data] == [True, True, False] and out.data[0].name == "A<br>line 2"


def test_an_explanatory_entry_can_be_renamed_on_the_plot_too(view_pane: StyledPlotly) -> None:
    fig = _fig()
    fig.add_trace(go.Scatter(x=[None], y=[None], name="Discharge", legendgroup="__style_Discharge", showlegend=True))
    view_pane.object = fig
    view_pane.restyle_data = [{"name": ["Discharge (filled)"]}, [3]]
    assert app_style.view_look("compare", "capacity_ce").legends == {"name:Discharge": "Discharge (filled)"}
    out = restyle(fig, app_style.AppStyle(), None, app_style.view_look("compare", "capacity_ce"))
    assert out.data[3].name == "Discharge (filled)"


def test_legend_clicks_are_standard_in_normal_mode_and_edit_in_edit_mode(view_pane: StyledPlotly) -> None:
    fig = _fig()
    before = fig.to_json()
    normal = view_pane._plotly_json_wrapper(fig)["layout"]["legend"]
    assert "itemclick" not in normal and "itemdoubleclick" not in normal  # Plotly's standard: toggle / isolate
    view_pane.legend_edit = True
    sent = view_pane._plotly_json_wrapper(fig)["layout"]["legend"]
    assert sent["itemclick"] is False and sent["itemdoubleclick"] is False and sent["x"] == 1.02  # what the browser gets
    assert fig.to_json() == before  # the figure as built is never changed
    exported = pe.export_figure(_fig(), pe.ExportSettings(ft.SCREEN_BASELINE), None)
    assert exported.layout.legend.itemclick is None  # the files are not affected
    view_pane.legend_edit = False  # "✓ Done": back to the standard clicks
    assert not view_pane.config.get("edits") and "itemclick" not in view_pane._plotly_json_wrapper(fig)["layout"]["legend"]


def test_the_bridge_toggles_the_plot_it_names(view_pane: StyledPlotly) -> None:
    from kabal.ui.legend_mode import LegendModeBridge

    other = StyledPlotly(_fig(), style_group="compare", style_kind="profile")
    bridge = LegendModeBridge()
    assert app_style.pane_css_class(view_pane.style_order) in view_pane.css_classes
    bridge.toggle = f"{view_pane.style_order}:1"
    assert view_pane.legend_edit and not other.legend_edit
    assert view_pane.style_order in bridge.editing and other.style_order not in bridge.editing
    bridge.toggle = f"{view_pane.style_order}:2"
    assert not view_pane.legend_edit and view_pane.style_order not in bridge.editing
    before = list(bridge.editing)
    bridge.toggle = "999999:3"  # a plot that is gone: nothing happens
    assert bridge.editing == before
