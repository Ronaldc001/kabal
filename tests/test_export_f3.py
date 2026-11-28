"""Phase 8d step F3 without a browser: the recipe embedded in SVG / PNG / PDF / TIFF bytes, the source-data CSV, the export settings
and the Export dialog (the kaleido renders themselves are checked in ``test_visual_export_f3.py``)."""

from __future__ import annotations

import io
import json
import os
from collections.abc import Generator
from pathlib import Path

import numpy as np
import pytest

from kabal.core import figure_recipe as fr
from kabal.core import figure_template as ft
from kabal.core import plotspec as ps
from kabal.core.analysis.profiles import ProfileTraceData
from kabal.core.png_dpi import read_png_dpi, set_png_dpi
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import app_style, figure_cache
from kabal.ui import plot_export as pe
from kabal.ui.app import KabalApp
from kabal.ui.app_style import AppStyle, StyledPlotly
from kabal.ui.export_dialog import ExportButton, ExportDialog, ExportRequest, safe_filename
from kabal.ui.plot_style import build_profile_figure
from tests.test_style_panel import _cycling

RECIPE = fr.make_recipe({"kind": "profile"}, ft.SCREEN_BASELINE.to_dict(), app_version="9.9", export={"format": "x"}, title="Cell A · Ω")


def _png(w: int = 40, h: int = 30) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), (255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _pdf(width_pt: float = 240.94, height_pt: float = 180.71) -> bytes:
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width_pt} {height_pt}] >>".encode(),
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 4\n0000000000 65535 f \n" + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


# ---------------------------------------------------------------------------------------------------------- core: recipes


def test_svg_recipe_round_trip_keeps_the_svg_valid() -> None:
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><text>a &lt; b</text></svg>'
    out = fr.embed_svg(svg, RECIPE)
    assert fr.read_svg_recipe(out) == RECIPE
    assert out.startswith("<svg ") and "data-kabal-recipe=" in out and "<metadata>" in out and out.endswith("</svg>")
    import xml.dom.minidom

    xml.dom.minidom.parseString(out)  # still well-formed XML


def test_png_recipe_round_trip_keeps_the_dpi_tag() -> None:
    png = set_png_dpi(_png(), 600)
    out = fr.embed_png(png, RECIPE)
    assert fr.read_png_recipe(out) == RECIPE and round(read_png_dpi(out)) == 600
    again = fr.embed_png(out, {**RECIPE, "title": "second"})
    assert fr.read_png_recipe(again)["title"] == "second" and again.count(b"kabal-recipe") == 1  # replaced, not added
    from PIL import Image

    assert Image.open(io.BytesIO(out)).size == (40, 30)  # still a readable PNG
    with pytest.raises(fr.RecipeError):
        fr.read_png_recipe(png)


def test_pdf_recipe_is_an_incremental_update_and_the_page_size_is_read() -> None:
    pdf = _pdf()
    out = fr.embed_pdf(pdf, RECIPE)
    assert out.startswith(pdf) and fr.read_pdf_recipe(out) == RECIPE
    assert fr.pdf_page_size_pt(out) == pytest.approx((240.94, 180.71))
    with pytest.raises(fr.RecipeError):
        fr.read_pdf_recipe(pdf)


def test_tiff_holds_dpi_and_recipe() -> None:
    tiff = pe._tiff(_png(80, 60), 300, RECIPE)
    recipe, dpi, size = pe.read_tiff(tiff)
    assert recipe == RECIPE and dpi == pytest.approx((300.0, 300.0)) and size == (80, 60)


def test_a_foreign_json_is_not_a_recipe() -> None:
    with pytest.raises(fr.RecipeError):
        fr.recipe_from_text(json.dumps({"format": "other"}))


# ---------------------------------------------------------------------------------------------------------- source data


def _trace(exp: str, cycle: int, direction: str) -> ProfileTraceData:
    q = np.linspace(0.0, 1.0, 5 + cycle)
    return ProfileTraceData(
        experiment_id=exp, display_name=f"Cell {exp}", cycle=cycle, half_cycle=2 * cycle, direction=direction, voltage_V=3.0 + q,
        capacity_display=q, raw_max_capacity=1.0, raw_point_count=len(q), mode="nominal",
    )  # fmt: skip


def test_source_csv_wide_and_long_from_a_built_profile() -> None:
    fig = build_profile_figure(traces=[_trace("A", c, d) for c in (1, 2) for d in ("charge", "discharge")], is_single_exp=True)
    series = pe.source_series(fig)
    assert [s.name for s in series] == ["Cell A · cycle 1 · charge", "Cell A · cycle 1 · discharge", "Cell A · cycle 2 · charge", "Cell A · cycle 2 · discharge"]
    assert series[0].x_title == "Capacity (mAh)" and series[0].y_title.startswith("Voltage")
    wide = pe.source_csv(fig, "wide", title="Profile").decode("utf-8-sig").splitlines()
    assert wide[0].startswith("Cell A · cycle 1 · charge · Capacity (mAh),")  # no "#" lines by default
    assert len(wide) == 1 + 7  # the column row, the longest curve (7 points)
    with_meta = pe.source_csv(fig, "wide", title="Profile", metadata=True).decode("utf-8-sig").splitlines()
    assert with_meta[0].startswith("# Kabal") and with_meta[2].startswith("Cell A · cycle 1 · charge · Capacity (mAh),")
    long = pe.source_csv(fig, "long").decode("utf-8-sig").splitlines()
    assert long[0] == "curve,Capacity (mAh),Voltage (V)" and len(long) == 1 + 6 + 6 + 7 + 7
    assert fr.plain("mAh g<sup>−1</sup>") == "mAh g^−1"


# ---------------------------------------------------------------------------------------------------------- settings


def test_size_presets_and_dpi() -> None:
    s = pe.ExportSettings(ft.SCREEN_BASELINE, "Double column", 300)
    tpl = pe.sized_template(s)
    assert (tpl.figure.width_cm, tpl.figure.aspect, tpl.export.dpi) == (17.5, "4:3", 300)
    assert pe.sized_template(pe.ExportSettings(ft.SCREEN_BASELINE)).figure.width_cm == ft.SCREEN_BASELINE.figure.width_cm
    assert safe_filename("Cell A / B · 1 µA") == "Cell_A_B_1_µA" and safe_filename("///") == "kabal_plot"


def test_the_export_figure_is_vector_only_and_the_recipe_names_the_spec() -> None:
    import plotly.graph_objects as go

    fig = go.Figure(go.Scattergl(x=[0, 1], y=[0, 1]))
    out = pe.export_figure(fig, pe.ExportSettings(ft.SCREEN_BASELINE, "Single column"))
    assert [t.type for t in out.data] == ["scatter"] and out.layout.width == round(ft.cm_to_px(8.5))
    spec = ps.default_spec("profile", ["EXP-1"])
    r = pe.make_recipe(spec, pe.ExportSettings(ft.SCREEN_BASELINE, dpi=300), "T", "png")
    assert r["plot_spec"]["kind"] == "profile" and r["export"]["dpi"] == 300 and r["template"]["name"] == ft.SCREEN_BASELINE.name
    assert "EXP-1" in json.dumps(r) and "voltage_V" not in json.dumps(r)  # ids and parameters, never data


# ---------------------------------------------------------------------------------------------------------- the dialog


def _dialog() -> ExportDialog:
    return ExportDialog(lambda: {"Current look": ft.SCREEN_BASELINE, **{t.name: t for t in ft.BUILTIN_TEMPLATES}}, lambda: ft.SCREEN_BASELINE, lambda: None)


def test_the_dialog_names_the_files_states_the_size_and_writes_csv_and_recipe() -> None:
    app_style.set_active_style(AppStyle(), refresh=False)
    fig = build_profile_figure(traces=[_trace("A", 1, "charge")], is_single_exp=True)
    pane = StyledPlotly(fig, style_group="experiment", style_kind="profile", style_label="Voltage profile")
    spec = ps.default_spec("profile", ["EXP-1"])
    d = _dialog()
    d.open_for(ExportRequest(lambda: pane, lambda _p: spec, "Cell A profile"))
    assert d.downloads["svg"].filename == "Cell_A_profile.svg" and d.csv_btn.filename == "Cell_A_profile_data.csv"
    assert "8.50 × 6.38 cm" in d.size_note.object and "2008 × 1507 px at 600 dpi" in d.size_note.object
    d.size_select.value = "Full slide"
    assert "33.87 ×" in d.size_note.object and "lowered to stay under 4000 px" in d.copy_note.object
    csv_text = d._csv().getvalue().decode("utf-8-sig")
    assert "Cell A · cycle 1 · charge" in csv_text
    recipe = json.loads(d._recipe().getvalue())
    assert recipe["plot_spec"]["kind"] == "profile" and recipe["export"]["size"] == "Full slide"
    d.answer_copy("")  # an empty request does nothing (no render)
    assert d._copy_src.value == ""


def test_a_plot_without_a_figure_disables_the_exports() -> None:
    d = _dialog()
    d.open_for(ExportRequest(lambda: StyledPlotly(None), None, "Empty"))
    assert d.downloads["png"].disabled and d.copy_btn.disabled and "nothing drawn" in d.what.object


def test_the_export_button_hands_the_request_to_the_hooks() -> None:
    seen: list[ExportRequest] = []

    class Hooks:
        export = staticmethod(seen.append)

    pane = StyledPlotly(None)
    b = ExportButton(lambda: pane, lambda: Hooks(), None, lambda: "Title")
    b.widget.clicks += 1
    assert len(seen) == 1 and seen[0].pane() is pane and seen[0].title == "Title"


# ---------------------------------------------------------------------------------------------------------- in the app


@pytest.fixture()
def app(tmp_path: Path) -> Generator[KabalApp, None, None]:
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "export.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    _cycling(cat, "EXP-0001", "D1")
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def test_every_card_star_has_an_export_button_that_opens_the_dialog(app: KabalApp) -> None:
    app.mode_switch.value = "Experiment"
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    ev.refresh()
    assert all(s.export is not None for s in ev._star_buttons)
    card = next(s for s in ev._star_buttons if s.export is not None and s.export._pane() is ev._profiles_pane)
    card.export.widget.clicks += 1
    dlg = app._export_dialog
    assert dlg.content in list(app._action_modal.objects)
    assert dlg.template_select.value.startswith("Current look") and dlg._spec is not None and dlg._spec.kind == "profile"
    assert app._export_active_template().id == ft.DEFAULT_TEMPLATE_ID
