"""2026-11-20: the Export dialog's live preview, its look controls in points, "Save as template", and every text of an export at its
physical size in points (no text left at the size a builder chose for the screen)."""

from __future__ import annotations

import json

import plotly.graph_objects as go

from kabal.core import figure_template as ft
from kabal.ui import app_style
from kabal.ui import plot_export as pe
from kabal.ui.app_style import AppStyle, PlotLook, StyledPlotly
from kabal.ui.export_dialog import ExportDialog, ExportRequest
from kabal.ui.figure_style import figure_size_px


def _fig() -> go.Figure:
    fig = go.Figure(go.Scatter(x=[0, 1, 2], y=[1, 3, 2], mode="lines+markers", name="Cell A"))
    fig.add_trace(go.Heatmap(z=[[1, 2], [3, 4]], colorbar={"title": {"text": "I"}}))
    fig.update_xaxes(title_text="2θ (°)", tickfont={"size": 11}, title_font={"size": 11})
    fig.update_yaxes(title_text="Intensity", tickfont={"size": 11})
    fig.add_annotation(x=1, y=2, text="B21 pristine", showarrow=False, font={"size": 11})
    fig.update_layout(title_text="Title", legend={"font": {"size": 11}})
    return fig


def test_every_text_is_at_its_size_in_points_whatever_the_preset() -> None:
    tpl = ft.SCREEN_BASELINE
    px = lambda pt: round(ft.pt_to_px(pt), 3)
    for size in ("Single column", "Full slide"):
        out = pe.export_figure(_fig(), pe.ExportSettings(tpl, size))
        s = tpl.sizes
        assert out.layout.xaxis.tickfont.size == px(s.tick) and out.layout.yaxis.tickfont.size == px(s.tick)
        assert out.layout.xaxis.title.font.size == px(s.axis_title)
        assert out.layout.legend.font.size == px(s.legend)
        assert out.layout.annotations[0].font.size == px(s.annotation)
        assert not out.layout.title.text  # 2026-11-21: no plot title in an export unless "Show plot title"
        shown = pe.export_figure(_fig(), pe.ExportSettings(tpl, size), look=PlotLook.of(text={"show_title": True}))
        assert shown.layout.title.text == "Title" and shown.layout.title.font.size == px(s.title)
        hm = next(t for t in out.data if t.type == "heatmap")
        assert hm.colorbar.tickfont.size == px(s.tick) and hm.colorbar.title.font.size == px(s.axis_title)


def _dialog(saved: list) -> ExportDialog:
    def save(name: str, tpl: ft.FigureTemplate) -> ft.FigureTemplate:
        from dataclasses import replace

        out = replace(tpl, id=f"tpl-{len(saved)}", name=name, origin=ft.ORIGIN_PROJECT)
        saved.append(out)
        return out

    return ExportDialog(lambda: {"Current look": ft.SCREEN_BASELINE, **{t.name: t for t in ft.BUILTIN_TEMPLATES}}, lambda: ft.SCREEN_BASELINE,
                        lambda: None, save_template=save)  # fmt: skip


def test_the_preview_is_the_export_at_the_presets_aspect_and_follows_the_controls() -> None:
    app_style.set_active_style(AppStyle(), refresh=False)
    pane = StyledPlotly(_fig(), style_group="experiment", style_kind="profile", style_label="Profile")
    saved: list = []
    d = _dialog(saved)
    d.open_for(ExportRequest(lambda: pane, None, "Cell A"))
    # the controls start from the template
    assert d.pt_inputs["tick"].value == ft.SCREEN_BASELINE.sizes.tick and d.line_input.value == ft.SCREEN_BASELINE.lines.width_pt
    for size, aspect in (("Single column", 4 / 3), ("Double column", 4 / 3), ("Full slide", 16 / 9), ("Half slide", 4 / 3)):
        d.size_select.value = size
        w, h = figure_size_px(pe.sized_template(d.settings()), 1.0)
        assert (d.preview.width, d.preview.height) == (w, h)  # drawn at its real size ...
        k = float(d.preview.stylesheets[0].split("scale(")[1].split(")")[0])
        assert k <= 1.0 and abs(d.preview_box.width / d.preview_box.height - aspect) < 0.02  # ... and scaled to fit, same aspect
        # the files are rendered from exactly the figure the preview shows
        assert json.loads(d.preview.object.to_json()) == json.loads(pe.export_figure(d._fig, d.settings(), d._look).to_json())
    # live: a text size in points reaches the preview
    d.pt_inputs["tick"].value = 14.0
    assert d.preview.object.layout.xaxis.tickfont.size == round(ft.pt_to_px(14.0), 3)
    d.pt_inputs["axis_title"].value = 16.0
    assert d.preview.object.layout.xaxis.title.font.size == round(ft.pt_to_px(16.0), 3)
    d.line_input.value, d.marker_input.value = 3.0, 9.0
    assert d.settings().template.lines.width_pt == 3.0 and d.settings().template.lines.marker_size_pt == 9.0
    d.dpi_select.value = "300"
    assert "300 dpi" in d.size_note.object
    # out-of-range values are clamped to the template's limits
    d.pt_inputs["legend"].value = 72.0
    assert d.settings().template.sizes.legend == 72.0
    # "Save as template": the adjusted look with the chosen size and dpi
    d.save_name.value = ""
    assert d.save_as_template() is None and "Type a name" in d.status.object
    d.save_name.value = "Slide, big fonts"
    tpl = d.save_as_template()
    assert tpl is not None and saved == [tpl]
    assert (tpl.sizes.tick, tpl.sizes.axis_title, tpl.lines.width_pt, tpl.export.dpi) == (14.0, 16.0, 3.0, 300)
    half = next(w for label, w, _a in ft.SIZE_CHOICES if label == "Half slide")
    assert (tpl.figure.width_cm, tpl.figure.aspect) == (half, "4:3")  # the size preset chosen last
    assert d.template_select.value == "Slide, big fonts" and d.size_select.value == pe.TEMPLATE_SIZE
    # choosing another template loads its values into the controls
    d.template_select.value = ft.BUILTIN_TEMPLATES[1].name
    assert d.pt_inputs["tick"].value == ft.BUILTIN_TEMPLATES[1].sizes.tick


def test_save_needs_a_project() -> None:
    d = ExportDialog(lambda: {"Current look": ft.SCREEN_BASELINE}, lambda: ft.SCREEN_BASELINE, lambda: None)
    d.open_for(ExportRequest(lambda: StyledPlotly(_fig()), None, "x"))
    assert d.save_btn.disabled
