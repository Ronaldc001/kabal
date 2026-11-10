"""Phase 8d review round, request 4: the colour-vision simulation and "Use my data" in the Figures view; the DRT and XRD workspace plots in
the Style panel's curve list."""

from __future__ import annotations

from pathlib import Path

import plotly.graph_objects as go
import pytest

from kabal.core import color_vision as cv
from kabal.core import figure_template as ft
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache
from kabal.ui.figure_style import map_figure_colours, scale_template, simulate_colour_vision, style_app_figure
from kabal.ui.figures_view import FiguresView
from tests.test_style_panel import _cycling

# ---------------------------------------------------------------------------------------------------------- core


def test_greyscale_and_the_dichromat_simulations() -> None:
    assert cv.simulate("#FFFFFF", "greyscale") == "#FFFFFF" and cv.simulate("#000000", "deuteranopia") == "#000000"
    grey = cv.simulate("#D55E00", "greyscale")
    assert grey[1:3] == grey[3:5] == grey[5:7]
    assert cv.simulate("#D55E00", "none") == "#D55E00" and cv.simulate("not a colour", "protanopia") == "not a colour"
    # red and green collapse for a red-green dichromat, not for normal vision
    assert cv.delta_e("#FF0000", "#00A000") > 50
    assert cv.delta_e(cv.simulate("#FF0000", "deuteranopia"), cv.simulate("#00A000", "deuteranopia")) < cv.delta_e("#FF0000", "#00A000") / 2


def test_similar_pairs_flags_colours_that_merge() -> None:
    assert cv.similar_pairs(["#FF0000", "#FF0001"], "none")[0][:2] == (0, 1)
    assert cv.similar_pairs(["#000000", "#FFFFFF"], "greyscale") == []
    assert all(d < cv.SIMILAR_DELTA_E for _i, _j, d in cv.similar_pairs(list(ft.OKABE_ITO), "tritanopia"))


def test_the_lab_of_white_and_black() -> None:
    assert [round(v, 1) for v in cv.to_lab("#FFFFFF")] == [100.0, 0.0, 0.0]
    assert [round(v, 1) for v in cv.to_lab("#000000")] == [0.0, 0.0, 0.0]


# ---------------------------------------------------------------------------------------------------------- figure helpers


def test_colours_of_a_figure_are_mapped_everywhere() -> None:
    fig = go.Figure(go.Scatter(x=[1], y=[1], line={"color": "#FF0000"}, marker={"color": ["#00FF00"], "colorscale": [[0, "#0000FF"], [1, "#FFFFFF"]]}))
    map_figure_colours(fig, lambda c: "#123456")
    t = fig.data[0]
    assert t.line.color == "#123456" and list(t.marker.color) == ["#123456"] and t.marker.colorscale[0][1] == "#123456"
    g = simulate_colour_vision(go.Figure(go.Scatter(x=[1], y=[1], line={"color": "#D55E00"})), "greyscale")
    c = g.data[0].line.color
    assert c[1:3] == c[3:5] == c[5:7]


def test_an_app_figure_takes_the_templates_size_and_a_scaled_preview_keeps_proportions() -> None:
    tpl = next(t for t in ft.BUILTIN_TEMPLATES if t.name.startswith("Single column"))
    fig = go.Figure(go.Scatter(x=[0, 1], y=[0, 1], line={"color": "#0072B2", "width": 2}))
    fig.update_xaxes(tickfont={"size": 14})
    real = style_app_figure(fig, tpl, 1.0)
    small = style_app_figure(fig, tpl, 0.75)  # (text is never drawn below 4 pt, so a large scale step is used here)
    assert real.layout.width == round(ft.cm_to_px(tpl.figure.width_cm)) and abs(small.layout.width - real.layout.width * 0.75) <= 1
    assert abs(small.layout.xaxis.tickfont.size - real.layout.xaxis.tickfont.size * 0.75) < 0.01
    assert fig.layout.width is None  # the original is not changed
    assert scale_template(tpl, 1.0) is tpl


# ---------------------------------------------------------------------------------------------------------- the Figures view


@pytest.fixture()
def project_with_data(tmp_path: Path):
    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "mine.batdb")
    catalog = CatalogManager(db)
    catalog.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    _cycling(catalog, "EXP-0001", "D1")
    yield catalog
    db.close()
    figure_cache.clear()


def test_use_my_data_fills_the_profile_slot_from_the_project_and_keeps_the_samples_it_cannot_fill(project_with_data) -> None:
    v = FiguresView()
    v.set_catalog(project_with_data)
    v.refresh()
    sample_profile = v.cards[0][1].object
    v.my_data.value = True
    mine = v.cards[0][1].object
    assert mine is not sample_profile and mine.data[0].customdata is not None  # the experiment's own curves (the samples carry no hover data)
    assert sample_profile.data[0].customdata is None
    caption = v.caption.object
    assert "Your data: EXP-0001" in caption and "synthetic sample kept for" in caption and "Nyquist" in caption
    assert mine.layout.width == v.cards[1][1].object.layout.width  # drawn at the same preview size as the samples
    v.my_data.value = False
    assert "Your data" not in v.caption.object


def test_a_starred_panel_is_preferred_and_keeps_its_look(project_with_data) -> None:
    from dataclasses import replace

    from kabal.core import plotspec as ps

    store = DashboardStore(project_with_data)
    d = store.create_dashboard("Board")
    spec = replace(ps.default_spec("profile", ["EXP-0001"]), curve_gradient={"start": "#000000", "end": "#FF0000"})
    spec = replace(spec, display={**spec.display, "color_by": "cycle"})
    store.add_panel(d.dashboard_id, spec, w=1, h=1)
    v = FiguresView()
    v.set_catalog(project_with_data)
    v.refresh()
    v.my_data.value = True
    assert "Dashboard &#x27;Board&#x27;" in v.caption.object
    colours = {t.line.color for t in v.cards[0][1].object.data if t.line is not None and t.line.color}
    assert "#000000" in colours and "#FF0000" in colours  # the panel's gradient: first cycle black, last red


def test_the_colour_vision_preview_recolours_the_samples_and_reports_merging_colours(project_with_data) -> None:
    v = FiguresView()
    v.set_catalog(project_with_data)
    v.refresh()
    before = [t.line.color for t in v.cards[1][1].object.data if t.line is not None and t.line.color]
    v.vision.value = "greyscale"
    after = [t.line.color for t in v.cards[1][1].object.data if t.line is not None and t.line.color]
    assert after != before and all(c[1:3] == c[3:5] == c[5:7] for c in after if c.startswith("#"))
    note = v.vision_note.object
    assert "Greyscale" in note and ("look alike" in note or "stay distinct" in note)
    v.vision.value = "none"
    assert v.vision_note.object == ""


def test_the_xrd_workspace_plots_are_listed_under_their_own_kind() -> None:
    from kabal.ui.xrd_view import plot_pane

    p = plot_pane(kind="xrd_pattern", label="XRD pattern")
    assert p.style_group == "experiment" and p.effective_kind == "xrd_pattern"
    assert plot_pane().style_group == ""  # an untagged plot is not listed
