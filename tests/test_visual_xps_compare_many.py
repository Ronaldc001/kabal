"""Compare ▸ XPS with seven ticked samples at 1280 px: every ticked sample is drawn (it was reported to show at most three).
Claims come from the Plotly figure read in the browser; screenshots ``test-artifacts/xps_compare_many_1280*.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.calibration import Calibration
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _plot_info,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_compare import _sample
from tests.test_xps_compare_many import SPEC

pytestmark = [pytest.mark.visual]
SIZE = (1280, 1000)


@pytest.fixture()
def many_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_many.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    for row in SPEC:
        store.set_calibration(_sample(store, *row), Calibration("c1s", reference_eV=284.8))
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_seven_ticked_xps_samples_are_all_drawn(page: Page, many_server: str) -> None:
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    page.goto(many_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xps-checkbox input", state="attached", timeout=10000)
    visual_wait.idle(page)
    boxes = page.locator(".kabal-xps-checkbox input")
    assert boxes.count() == len(SPEC)
    for i in range(boxes.count()):
        boxes.nth(i).check()
        visual_wait.idle(page)
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.compare_plot(page, "XPS")
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    _until(page, lambda: len(_plot_info(page, ".kabal-compare-main-container")["names"]) >= 1, tries=100)
    names = _plot_info(page, ".kabal-compare-main-container")["names"]
    page.mouse.move(5, SIZE[1] - 5)
    page.screenshot(path=str(ARTIFACTS / "xps_compare_many_1280.png"))
    print("TRACES", len(names), names)
    assert len(names) == len(SPEC), names


def test_visual_align_window_drag_and_calibrate_all_preview(page: Page, many_server: str) -> None:
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    page.goto(many_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xps-checkbox input", state="attached", timeout=10000)
    visual_wait.idle(page)
    boxes = page.locator(".kabal-xps-checkbox input")
    for i in range(boxes.count()):
        boxes.nth(i).check()
        visual_wait.idle(page)
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.compare_plot(page, "XPS")
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    _until(page, lambda: len(_plot_info(page, ".kabal-compare-main-container")["names"]) >= 1, tries=100)
    page.locator(".kabal-xps-cmp-align input").first.check()
    visual_wait.idle(page)
    lo_box = page.locator(".kabal-xps-cmp-align-lo input").first
    hi_box = page.locator(".kabal-xps-cmp-align-hi input").first
    _until(page, lambda: lo_box.input_value() != "", tries=100)
    start = (lo_box.input_value(), hi_box.input_value())
    print("DEFAULT WINDOW", start)
    assert float(start[0]) < float(start[1])
    # drag a window on the plot (the plot area, horizontally)
    plot = page.locator(".kabal-compare-main-container .js-plotly-plot").first
    plot.scroll_into_view_if_needed()
    box = plot.bounding_box()
    assert box is not None
    y = box["y"] + box["height"] * 0.7
    print("DRAGMODE", plot.evaluate("gd => gd.layout.dragmode"))
    plot.evaluate("gd => { window.__sel = 'none'; gd.on('plotly_selected', e => { window.__sel = JSON.stringify(e ? (e.range || 'norange') : 'null'); }); }")
    pa = plot.evaluate("gd => { const r = gd.querySelector('.nsewdrag').getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }")
    print("PLOT AREA", pa, "BOX", box)
    y = pa[1] + pa[3] * 0.5
    box = {"x": pa[0], "width": pa[2], "y": pa[1], "height": pa[3]}
    page.mouse.move(box["x"] + box["width"] * 0.35, y)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] * 0.55, y, steps=8)
    page.mouse.up()
    visual_wait.idle(page)
    print("SELECTED EVENT", page.evaluate("() => window.__sel"))
    _until(page, lambda: (lo_box.input_value(), hi_box.input_value()) != start, tries=100)
    dragged = (lo_box.input_value(), hi_box.input_value())
    print("DRAGGED WINDOW", dragged)
    assert float(dragged[0]) < float(dragged[1]) and dragged != start
    page.mouse.move(5, SIZE[1] - 5)
    page.screenshot(path=str(ARTIFACTS / "xps_compare_1280_align_window.png"))
    # Calibrate all ticked samples: preview table, then the apply button
    page.locator(".kabal-xps-cmp-cal-preview button").first.scroll_into_view_if_needed()
    page.locator(".kabal-xps-cmp-cal-preview button").first.click()
    page.wait_for_selector(".kabal-xps-cmp-cal-rows", state="attached", timeout=10000)
    visual_wait.idle(page)
    text = _deep_text(page, ".kabal-xps-cmp-cal-table")
    print("PREVIEW", text.replace("\n", " | "))
    assert "Peak eV" in text and "B21_prist_01" in text
    assert page.locator(".kabal-xps-cmp-cal-apply button").first.inner_text().startswith("Apply to 7 samples")
    page.screenshot(path=str(ARTIFACTS / "xps_compare_1280_calibrate_all_preview.png"), full_page=True)
