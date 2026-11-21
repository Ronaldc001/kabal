"""2026-11-21 (second round): no plot titles (screen and exports; "Show plot title" off by default), the description names the downloaded
file, editable axis titles (fields and a click in "✎ Edit legend" mode) and sample-axis labels (mode + one label per sample), all in the
plot's look and so in its PlotSpec (``plot_text``)."""

from __future__ import annotations

from dataclasses import replace

import plotly.graph_objects as go
import pytest

from kabal.core import figure_template as ft
from kabal.core import plot_text as ptx
from kabal.core import plotspec as ps
from kabal.ui import app_style
from kabal.ui import plot_export as pe
from kabal.ui.app_style import AppStyle, PlotLook, StyledPlotly
from kabal.ui.export_dialog import ExportDialog, ExportRequest


def _samples_fig() -> go.Figure:
    fig = go.Figure(go.Bar(x=["A1", "A2", "A3"], y=[10, 20, 30], name="sulfide"))
    fig.update_layout(title_text="S 2p chemical states vs reaction path")
    fig.update_xaxes(title_text="")
    fig.update_yaxes(title_text="Share of S 2p (%)")
    items = [
        {"key": "A1", "tick": "A1", "labels": {"state_potential": "P 1.65 V", "potential": "1.65 V", "display_name": "B21 prist",
                                               "full_name": "B21_prist_01"}},
        {"key": "A2", "tick": "A2", "labels": {"state_potential": "D 0.50 V", "potential": "0.50 V", "display_name": "B21 0.5V",
                                               "full_name": "B21_050V_01"}},
        {"key": "A3", "tick": "A3", "labels": {"state_potential": "? 1.00 V", "potential": "1.00 V", "display_name": "B21 x",
                                               "full_name": "B21_x_01"}, "amber": True},
    ]  # fmt: skip
    fig.update_layout(meta=ptx.sample_axis_meta("x", items))
    return fig


@pytest.mark.parametrize(
    ("text", "stem"),
    [
        ("S 2p chemical states vs reaction path", "S2p_chemical-states_vs-reaction-path"),
        ("S 2p: chemical states by name", "S2p_chemical-states-by-name"),
        ("<b>Capacity</b> · B21 · T01", "capacity_B21_T01"),
        ("Cl 2p3/2 share of LPSCl vs potential", "Cl2p3-2_share-of-LPSCl_vs-potential"),
        ("", "kabal_plot"),
    ],
)
def test_the_description_becomes_the_file_name(text: str, stem: str) -> None:
    assert ptx.file_stem(text) == stem


def test_plot_text_is_cleaned() -> None:
    raw = {"show_title": True, "axis_titles": {"x": "  Potential  (V) ", "bogus": "no", "yaxis2": ""}, "label_mode": "state_potential",
           "sample_labels": {"A1": " Pristine ", "A2": ""}, "other": 1}  # fmt: skip
    assert ptx.clean_plot_text(raw) == {"show_title": True, "axis_titles": {"x": "Potential (V)"}, "sample_labels": {"A1": "Pristine"}}
    assert ptx.clean_plot_text({"show_title": False, "label_mode": "potential"}) == {"label_mode": "potential"}
    assert ptx.clean_plot_text("nonsense") == {}


def test_no_title_by_default_on_screen_and_in_exports() -> None:
    fig = _samples_fig()
    out = app_style.styled_copy(fig, AppStyle(), None, PlotLook())
    assert out is not fig and not out.layout.title.text  # the screen copy loses its title
    assert fig.layout.title.text  # the figure as built keeps it (it names the file)
    exp = pe.export_figure(fig, pe.ExportSettings(ft.SCREEN_BASELINE))
    assert not exp.layout.title.text
    shown = pe.export_figure(fig, pe.ExportSettings(ft.SCREEN_BASELINE), look=PlotLook.of(text={"show_title": True}))
    assert shown.layout.title.text == "S 2p chemical states vs reaction path"


def test_axis_titles_and_sample_labels_reach_the_figure() -> None:
    fig = _samples_fig()
    look = PlotLook.of(text={"axis_titles": {"x": "Sample", "y": "Share (%)"}, "label_mode": "potential", "sample_labels": {"A2": "0.5 V (D)"}})
    out = app_style.restyle(go.Figure(fig), AppStyle(), None, look)
    assert out.layout.xaxis.title.text == "Sample" and out.layout.yaxis.title.text == "Share (%)"
    assert list(out.layout.xaxis.tickvals) == ["A1", "A2", "A3"]
    assert list(out.layout.xaxis.ticktext) == ["1.65 V", "0.5 V (D)", f"<span style='color:{ptx.AMBER}'>1.00 V</span>"]
    full = app_style.restyle(go.Figure(fig), AppStyle(), None, PlotLook.of(text={"label_mode": "full_name"}))
    assert list(full.layout.xaxis.ticktext) == ["B21_prist_01", "B21_050V_01", "B21_x_01"]  # amber only for state labels
    default = app_style.restyle(go.Figure(fig), AppStyle(), None, PlotLook())
    assert list(default.layout.xaxis.ticktext)[:2] == ["P 1.65 V", "D 0.50 V"]


def test_plot_text_round_trips_in_the_plotspec() -> None:
    spec = ps.PlotSpec(kind="xps_shares", experiments=(ps.ExperimentRef("A1", "B21"),), analysis={"samples": ["A1"], "line": "S 2p"})
    text = {"show_title": True, "axis_titles": {"y": "Share (%)"}, "label_mode": "display_name", "sample_labels": {"A1": "Pristine"}}
    spec = replace(spec, plot_text=text)
    back = ps.parse(ps.to_json(spec))
    assert back.ok and back.spec.plot_text == text
    assert PlotLook.from_fields(back.spec).text == text
    assert ps.recipe_key(spec) == ps.recipe_key(replace(spec, plot_text={}))  # a look, not a recipe
    plain = replace(spec, plot_text={})
    assert "plot_text" not in ps.to_dict(plain)  # a spec without texts serialises as before


@pytest.fixture
def view_pane():
    app_style.clear_view_looks()
    pane = StyledPlotly(_samples_fig(), style_group="compare", style_kind="xps_shares")
    yield pane
    app_style.clear_view_looks()


def test_an_axis_title_clicked_on_the_plot_is_stored(view_pane: StyledPlotly) -> None:
    view_pane.legend_edit = True
    assert view_pane.config["edits"]["axisTitleText"] is True
    view_pane.relayout_data = {"yaxis.title.text": "S 2p share (%)"}
    assert app_style.view_look("compare", "xps_shares").text == {"axis_titles": {"yaxis": "S 2p share (%)"}}
    assert view_pane.object.layout.yaxis.title.text == "Share of S 2p (%)"  # the figure as built is not changed
    view_pane.relayout_data = {"yaxis.title.text": ""}  # emptied: back to the title as built
    assert app_style.view_look("compare", "xps_shares").text == {}


def test_the_camera_and_the_export_dialog_name_the_file_after_the_description(view_pane: StyledPlotly) -> None:
    assert view_pane.config["toImageButtonOptions"]["filename"] == "S2p_chemical-states_vs-reaction-path"
    dialog = ExportDialog(lambda: {ft.SCREEN_BASELINE.name: ft.SCREEN_BASELINE}, lambda: ft.SCREEN_BASELINE, lambda: None)
    dialog.open_for(ExportRequest(lambda: view_pane, None, "XPS chemical states"))
    assert dialog.file_stem == "S2p_chemical-states_vs-reaction-path"
    assert dialog.downloads["png"].filename == "S2p_chemical-states_vs-reaction-path.png"


def test_the_top_margin_kept_for_a_removed_title_is_given_back() -> None:
    """2026-11-21 (second round): a plot whose builder reserved a top band for its title loses that band with the title; whatever sits
    above the plot area (a paper annotation at the top edge) keeps its room; "Show plot title" keeps the margin as built."""
    built = go.Figure(go.Scatter(x=[0, 1], y=[0, 1]))
    built.update_layout(title={"text": "XRD phase signal share by scan", "font": {"size": 13}}, margin={"t": 46})
    out = app_style.restyle(go.Figure(built), AppStyle(), None, PlotLook.of())
    assert out.layout.margin.t == 19  # 46 − the 13-px title (1.3 line height + 10 px)
    kept = app_style.restyle(go.Figure(built), AppStyle(), None, PlotLook.of(text={"show_title": True}))
    assert kept.layout.margin.t == 46
    noted = go.Figure(built)
    noted.add_annotation(text="Calibration: C 1s 284.8 eV", xref="paper", yref="paper", x=1, y=1.0, yanchor="bottom", yshift=20,
                         font={"size": 10}, showarrow=False)  # fmt: skip
    out = app_style.restyle(noted, AppStyle(), None, PlotLook.of())
    assert out.layout.margin.t == 37  # 20 px shift + one 10-px line (1.3 line height) + 4 px: the note keeps its room
    fixed = go.Figure(built)
    fixed.update_layout(margin={"autoexpand": False})
    assert app_style.restyle(fixed, AppStyle(), None, PlotLook.of()).layout.margin.t == 46
