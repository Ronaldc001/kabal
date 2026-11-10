"""Visual (Phase 8d review round and step F3) at 1280 px: exports rendered by kaleido and read back, the Export dialog in the app (copy as
picture, a PNG download), and the new controls (cycle gradient, axis ranges, Compare colour modes, template preview, Figures view).

Saved in ``test-artifacts/``:

* ``f3_export_dialog.png``: the Export dialog of the voltage-profile card; ``f3_export_copied.png``: after "Copy as picture".
* ``review_gradient.png``: Style panel, Curve colours of the voltage profile with the Plasma gradient.
* ``review_axis_ranges.png``: the expanded voltage profile with its Plot Options axis ranges set.
* ``review_compare_colour.png``: Compare, voltage profile coloured "Exp. × current" (two rate-series cells).
* ``review_template_preview.png``: Style panel previewing "Slide 16:9" (with Set as project default).
* ``review_figures_vision.png``: Figures view with "Use my data" and the deuteranopia simulation.
* ``f3_values.txt``: the sizes, dpi and recipe checks, and values read from the figures in the browser.
"""

from __future__ import annotations

import base64
from collections.abc import Generator
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from playwright.sync_api import Page

from kabal.core import figure_recipe as fr
from kabal.core import figure_template as ft
from kabal.core.png_dpi import png_pixel_size, read_png_dpi
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import app_style
from kabal.ui import plot_export as pe
from kabal.ui.app_style import AppStyle, PlotLook
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

SIZE = (1280, 800)
VALUES = ARTIFACTS / "f3_values.txt"


def _log(line: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with VALUES.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


def _rate_series(cat: CatalogManager, exp_id: str, ds: str, currents_mA: tuple[float, ...]) -> None:
    """Two cycles at each current (charge then discharge), so the rate steps are detected from the measured current."""
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES (?, ?, 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')", [ds, ds],
    )  # fmt: skip
    cat.link_dataset_to_experiment(exp_id, ds, sequence_order=1)
    rows, t0, cycle, half = [], 0.0, 0, 0
    for i_mA in currents_mA:
        for _rep in range(2):
            cycle += 1
            for step, sign in (("cc_charge", 1.0), ("cc_discharge", -1.0)):
                half += 1
                dur = 3600.0 * 1.0 / i_mA  # 1 mAh at each current (a lower capacity at a higher current would be nicer, not needed)
                t = np.linspace(0.0, dur, 60)
                v = 3.0 + sign * 0.6 * t / dur + (0.0 if sign > 0 else 0.6) - 0.05 * np.log(i_mA) * sign
                rows.append(pd.DataFrame({
                    "time_s": t0 + t, "voltage_V": v, "current_A": sign * i_mA * 1e-3, "capacity_Ah": i_mA * 1e-3 * t / 3600.0,
                    "step_index": half, "step_type": step, "half_cycle": half, "cycle": cycle, "temperature_C": 25.0,
                }))  # fmt: skip
                t0 += dur + 60.0
    cat.store_timeseries(ds, pd.concat(rows, ignore_index=True))


def _project(tmp_path: Path) -> Path:
    db_file = tmp_path / "f3.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell 1", batch="B21", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-0002", name="Cell 2", batch="B22", cell_id="XCL08")
    _rate_series(cat, "EXP-0001", "rs1", (0.5, 1.0, 2.0))
    _rate_series(cat, "EXP-0002", "rs2", (0.5, 1.0, 2.0))
    db.close()
    return db_file


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_looks()
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)
        app_style.set_active_style(AppStyle(), refresh=False)
        app_style.clear_view_looks()


def _open_experiment(page: Page, url: str) -> None:
    _open_app(page, url, SIZE)
    page.locator(".kabal-exp-row").first.locator("button").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-canvas-container .js-plotly-plot").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    page.mouse.move(SIZE[0] - 60, SIZE[1] - 5)
    page.wait_for_timeout(500)


def open_plot_options(page: Page) -> None:
    """Open the Plot Options section of the side panel (it remembers its state, so it is clicked only when closed)."""
    toggle = page.locator(".kabal-sec-options .kabal-xrd-section-toggle button").first
    toggle.wait_for(state="visible", timeout=10000)
    if not page.locator(".kabal-compare-color-by .bk-btn").first.is_visible():
        toggle.click()
        visual_wait.idle(page)
    page.locator(".kabal-compare-color-by .bk-btn").first.wait_for(state="visible", timeout=10000)


def _first_plot(page: Page, container: str = ".kabal-canvas-container") -> dict:
    return page.locator(f"{container} .js-plotly-plot").first.evaluate(
        """gd => ({x: gd.layout.xaxis.range, y: gd.layout.yaxis.range, colours: gd.data.map(t => (t.line && t.line.color) || null),
                   groups: gd.data.filter(t => t.showlegend && t.legendgrouptitle && t.legendgrouptitle.text).map(t => t.legendgrouptitle.text),
                   tick: gd.layout.xaxis.tickfont && gd.layout.xaxis.tickfont.size})"""
    )


# ---------------------------------------------------------------------------------------------------------- kaleido round trips


def test_visual_exports_have_the_template_size_dpi_and_recipe() -> None:
    """Every format rendered by kaleido from an app figure: size in cm, dpi, recipe read back (no browser page; kaleido runs Chrome)."""
    from kabal.core import plotspec as ps
    from kabal.core.analysis.profiles import ProfileTraceData
    from kabal.ui.plot_style import build_profile_figure

    q = np.linspace(0.0, 1.0, 40)
    traces = [
        ProfileTraceData(experiment_id="A", display_name="Cell A", cycle=c, half_cycle=2 * c, direction=d, voltage_V=3.0 + 0.5 * q * (1 if d == "charge" else -1) + 0.02 * c,
                         capacity_display=q, raw_max_capacity=1.0, raw_point_count=40, mode="nominal")
        for c in (1, 2, 3) for d in ("charge", "discharge")
    ]  # fmt: skip
    fig = build_profile_figure(traces=traces, is_single_exp=True)
    spec = ps.default_spec("profile", ["EXP-0001"])
    settings = pe.ExportSettings(ft.SCREEN_BASELINE, "Single column", 600)
    look = PlotLook.of(gradient={"map": "plasma"})
    out = {fmt: pe.render(fig, fmt, settings, look=look, spec=spec, title="Cell A profile") for fmt in pe.FORMATS}
    ARTIFACTS.mkdir(exist_ok=True)
    for fmt, data in out.items():
        (ARTIFACTS / f"f3_profile.{fmt}").write_bytes(data)

    w_px = ft.export_pixels(8.5, 600)
    h_px = round(w_px / (4 / 3))
    assert png_pixel_size(out["png"]) == (w_px, pytest.approx(h_px, abs=1)) and round(read_png_dpi(out["png"])) == 600
    png_cm = (w_px / 600 * 2.54, png_pixel_size(out["png"])[1] / 600 * 2.54)
    rp = fr.read_png_recipe(out["png"])
    assert rp["plot_spec"]["kind"] == "profile" and rp["export"]["dpi"] == 600
    tiff_recipe, tiff_dpi, tiff_size = pe.read_tiff(out["tiff"])
    assert tiff_size[0] == w_px and tiff_dpi == pytest.approx((600.0, 600.0)) and tiff_recipe["export"]["format"] == "tiff"
    svg = out["svg"].decode("utf-8")
    rs = fr.read_svg_recipe(svg)
    assert rs["template"]["name"] == ft.SCREEN_BASELINE.name and "<image" not in svg and svg.count("<text") > 5
    import re

    svg_w = float(re.search(r'<svg[^>]*\swidth="([\d.]+)', svg).group(1))
    assert svg_w == round(ft.cm_to_px(8.5))
    pdf_w, pdf_h = fr.pdf_page_size_pt(out["pdf"])
    assert pdf_w == pytest.approx(8.5 / 2.54 * 72, abs=1.0)
    rpdf = fr.read_pdf_recipe(out["pdf"])
    assert rpdf["export"]["format"] == "pdf"
    first = app_style.gradient_color({"map": "plasma"}, 0.0)  # the look's gradient is drawn: the first cycle's colour is in the SVG
    rgb = f"rgb({int(first[1:3], 16)}, {int(first[3:5], 16)}, {int(first[5:7], 16)})"
    assert rgb in svg or first.lower() in svg.lower()
    _log(f"PNG {png_pixel_size(out['png'])} px, dpi {read_png_dpi(out['png']):.1f} -> {png_cm[0]:.3f} x {png_cm[1]:.3f} cm; recipe kind {rp['plot_spec']['kind']}")
    _log(f"TIFF {tiff_size} px, dpi {tiff_dpi}; recipe format {tiff_recipe['export']['format']}")
    _log(f"SVG width {svg_w} px (8.5 cm at 96 dpi = {ft.cm_to_px(8.5):.2f}); <text> elements {svg.count('<text')}; <image> {svg.count('<image')}")
    _log(f"PDF page {pdf_w:.2f} x {pdf_h:.2f} pt (8.5 cm = {8.5 / 2.54 * 72:.2f} pt); recipe format {rpdf['export']['format']}")
    _log("file sizes: " + ", ".join(f"{k} {len(v) / 1024:.0f} kB" for k, v in out.items()))


# ---------------------------------------------------------------------------------------------------------- the Export dialog


def test_visual_export_dialog_copy_and_download(page: Page, server: str) -> None:
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=server.rstrip("/"))
    _open_experiment(page, server)
    page.locator(".kabal-export-btn .bk-btn").first.click()
    page.locator(".kabal-export-dialog").first.wait_for(state="visible", timeout=10000)
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "f3_export_dialog.png"))
    text = _deep_text(page, ".kabal-export-dialog")
    _log(f"dialog text: {' '.join(text.split())}")
    assert "SVG" in text and "TIFF" in text and "Copy as picture" in text and "2008 × 1507 px at 600 dpi" in text

    page.locator(".kabal-export-copy .bk-btn").first.click()
    for _ in range(150):
        status = _deep_text(page, ".kabal-export-status")
        if "Copied" in status or "could not" in status:
            break
        page.wait_for_timeout(200)
    _log(f"after Copy as picture: {' '.join(status.split())}")
    page.screenshot(path=str(ARTIFACTS / "f3_export_copied.png"))
    clip = page.evaluate(
        """async () => { const items = await navigator.clipboard.read(); const out = [];
           for (const it of items) { for (const t of it.types) { const b = await it.getType(t); out.push([t, b.size]); } } return out; }"""
    )
    _log(f"clipboard: {clip}")
    assert "Copied" in status and any(t == "image/png" and size > 1000 for t, size in clip)

    with page.expect_download(timeout=30000) as dl:
        page.locator(".kabal-export-png .bk-btn").first.click()
    data = Path(dl.value.path()).read_bytes()
    recipe = fr.read_png_recipe(data)
    _log(f"downloaded {dl.value.suggested_filename}: {png_pixel_size(data)} px at {read_png_dpi(data):.0f} dpi; recipe {recipe['plot_spec']['kind']}")
    assert dl.value.suggested_filename.endswith(".png") and round(read_png_dpi(data)) == 600 and recipe["plot_spec"]["kind"] == "profile"
    assert base64.b64encode(data[:8]) == base64.b64encode(b"\x89PNG\r\n\x1a\n")


# ---------------------------------------------------------------------------------------------------------- the review-round controls


def test_visual_gradient_and_axis_ranges(page: Page, server: str) -> None:
    _open_experiment(page, server)
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    page.locator(".kabal-style-curves-btn .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-style-gradient-select select").first.select_option(label="Plasma")
    for _ in range(50):
        if app_style.gradient_color({"map": "plasma"}, 0.0).upper() in [str(c).upper() for c in _first_plot(page)["colours"]]:
            break
        page.wait_for_timeout(100)
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "review_gradient.png"))
    colours = _first_plot(page)["colours"]
    _log(f"profile colours with Plasma: {colours}")
    assert app_style.gradient_color({"map": "plasma"}, 0.0).upper() in [str(c).upper() for c in colours]
    assert app_style.gradient_color({"map": "plasma"}, 1.0).upper() in [str(c).upper() for c in colours]
    page.locator(".kabal-drawer-sheet-style .kabal-drawer-close .bk-btn").first.click()  # close the drawer (it covers the tab)
    visual_wait.idle(page)

    page.locator(".kabal-expand-btn .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-sec-options").first.wait_for(state="visible", timeout=10000)
    page.locator(".kabal-sec-options .kabal-xrd-section-toggle button").first.click()
    visual_wait.idle(page)
    boxes = page.locator(".kabal-axis-ranges .kabal-range-input input")
    boxes.nth(0).fill("0")
    boxes.nth(0).press("Enter")
    boxes.nth(1).fill("1.2")
    boxes.nth(1).press("Enter")
    boxes.nth(3).fill("4.5")
    boxes.nth(3).press("Enter")
    for _ in range(50):
        info = _first_plot(page, ".kabal-fullscreen-overlay") if page.locator(".kabal-fullscreen-overlay .js-plotly-plot").count() else {}
        if info and info.get("x") and info.get("y") and abs(float(info["x"][1]) - 1.2) < 1e-6 and abs(float(info["y"][1]) - 4.5) < 1e-6:
            break
        page.wait_for_timeout(100)
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "review_axis_ranges.png"))
    _log(f"expanded profile ranges: x {info.get('x')} y {info.get('y')}")
    assert [round(float(v), 6) for v in info["x"]] == [0.0, 1.2] and float(info["y"][1]) == pytest.approx(4.5)


def test_visual_compare_colour_and_template_preview(page: Page, server: str) -> None:
    _open_app(page, server, SIZE)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(0).check()
    visual_wait.idle(page)
    page.locator(".kabal-exp-row input[type='checkbox']").nth(1).check()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=20000)
    open_plot_options(page)  # "Colour by" is in the plot's own Plot Options since the review of 2026-11-10
    page.locator(".kabal-compare-color-by .bk-btn", has_text="Exp. × current").first.click()
    for _ in range(80):
        groups = _first_plot(page, ".kabal-one-plot")["groups"]
        if len(groups) == 2:
            break
        page.wait_for_timeout(150)
    visual_wait.idle(page)
    page.mouse.move(SIZE[0] - 60, SIZE[1] - 5)
    page.wait_for_timeout(500)
    page.screenshot(path=str(ARTIFACTS / "review_compare_colour.png"))
    info = _first_plot(page, ".kabal-one-plot")
    distinct = sorted({c for c in info["colours"] if c and c.startswith("#")})
    _log(f"compare exp x current: legend groups {info['groups']}; distinct colours {distinct}")
    assert len(info["groups"]) == 2 and len(distinct) >= 6  # 2 cells x 3 currents

    page.locator(".kabal-style-tab-btn .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    page.locator(".kabal-style-panel select").first.select_option(label="Slide 16:9")
    visual_wait.idle(page)
    page.locator(".kabal-style-set-default .bk-btn").first.wait_for(state="visible", timeout=10000)
    page.wait_for_timeout(500)
    page.screenshot(path=str(ARTIFACTS / "review_template_preview.png"))
    sheet = _deep_text(page, ".kabal-drawer-sheet-style")
    _log(f"style drawer while previewing: {' '.join(sheet.split())[:300]}")
    assert "Set as project default" in sheet and "Previewing" in sheet


def test_visual_figures_view_my_data_and_colour_vision(page: Page, server: str) -> None:
    _open_app(page, server, SIZE)
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()  # the STYLE tab, then "Edit templates…" (review 2026-11-10)
    visual_wait.idle(page)
    page.locator(".kabal-style-edit-templates .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-figures-my-data input").first.wait_for(state="attached", timeout=15000)
    page.locator(".kabal-figures-my-data input").first.check()
    visual_wait.idle(page)
    page.locator(".kabal-figures-vision select").first.select_option(label="Deuteranopia (green-blind)")
    visual_wait.idle(page)
    page.wait_for_timeout(800)
    page.screenshot(path=str(ARTIFACTS / "review_figures_vision.png"), full_page=False)
    caption = _deep_text(page, ".kabal-figures-caption")
    note = _deep_text(page, ".kabal-figures-vision-note")
    _log(f"figures caption: {' '.join(caption.split())}")
    _log(f"vision note: {' '.join(note.split())}")
    assert "Your data: EXP-0001" in caption and "Deuteranopia" in note
