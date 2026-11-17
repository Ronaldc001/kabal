"""Phase 14f in the running app at 1280 px: Compare ▸ XPS (overlay with Align spectra, stacked with a sputtered profile and the
calibration-reference warning, chemical states by name) on synthetic samples, and the ☆ panel in a dashboard. Screenshots
``test-artifacts/xps_compare_1280_*.png``; claims come from the DOM and the Plotly figures read in the browser."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

import kabal.core.plotspec as ps
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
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
from tests.test_xps_compare import _named_fit, _sample
from tests.test_xps_profile import profile_bytes

pytestmark = [pytest.mark.visual]
SIZE = (1280, 1000)


@pytest.fixture()
def xps_cmp_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_cmp.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    store = XpsStore(cat)
    ids = [
        _sample(store, "B21_prist_01", 160.5, 282.0, "pristine", None),
        _sample(store, "B21_-013V_Dch_03", 160.2, 281.6, "discharged", -0.13),
        _sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1),
    ]
    for i in ids[:2]:
        store.set_calibration(i, Calibration("c1s", reference_eV=284.8))  # the charged sample stays as measured: the warning shows
    for i in ids:
        _named_fit(store, i, 6000.0, 3000.0 if i != ids[2] else 6000.0)
    data = profile_bytes(position="B21_05V_Dch_02")
    store.add_acquisition(parse_phi_bytes(data, "p.pro"), data, batch="B21", state="discharged", potential_V=0.5)
    spec = ps.PlotSpec(
        kind="xps_shares", experiments=tuple(ps.ExperimentRef(i, store.require(i).name) for i in ids),
        analysis={"samples": ids, "line": "S 2p", "x_mode": "samples"}, display={"show_grid": False},
    )  # fmt: skip
    ds = DashboardStore(cat)
    board = ds.create_dashboard("XPS board")
    ds.add_panel(board.dashboard_id, spec)
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _shot(page: Page, name: str) -> None:
    page.mouse.move(5, SIZE[1] - 5)
    page.screenshot(path=str(ARTIFACTS / name))


def test_visual_xps_compare_views(page: Page, xps_cmp_server: str) -> None:
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    page.goto(xps_cmp_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xps-checkbox input", state="attached", timeout=10000)
    visual_wait.idle(page)
    boxes = page.locator(".kabal-xps-checkbox input")  # the XPS samples are the Library ticks (2026-11-17)
    for i in range(boxes.count()):
        boxes.nth(i).check()
        visual_wait.idle(page)
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    visual_wait.compare_plot(page, "XPS")
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    _until(page, lambda: page.locator(".kabal-compare-main-container .js-plotly-plot").count() >= 1, tries=100)
    # align on the S 2p3/2 peaks (window 162–164.5 eV on the calibrated axis)
    page.locator(".kabal-xps-cmp-align input").first.check()
    visual_wait.idle(page)
    page.locator(".kabal-xps-cmp-align-lo input").first.fill("162")
    page.locator(".kabal-xps-cmp-align-lo input").first.press("Enter")
    page.locator(".kabal-xps-cmp-align-hi input").first.fill("164.5")
    page.locator(".kabal-xps-cmp-align-hi input").first.press("Enter")
    visual_wait.idle(page)
    _until(page, lambda: any("align" in n for n in _plot_info(page, ".kabal-compare-main-container")["names"]), tries=100)
    names = _plot_info(page, ".kabal-compare-main-container")["names"]
    assert names[0].startswith("B21_prist_01") and all("align" in n for n in names if n)
    notes = page.locator(".kabal-compare-main-container .js-plotly-plot").first.evaluate(
        "gd => (gd.layout.annotations || []).map(a => a.text).join(' | ')"
    )
    assert "different energy references" in notes and "Aligned on S 2p" in notes
    _shot(page, "xps_compare_1280_overlay_aligned.png")
    page.locator(".kabal-xps-cmp-view .bk-btn").filter(has_text="Stacked").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-cmp-offset").first.is_visible(), tries=100)
    _shot(page, "xps_compare_1280_stacked.png")
    page.locator(".kabal-xps-cmp-view .bk-btn").filter(has_text="Chemical states").first.click()
    visual_wait.idle(page)
    _until(page, lambda: any("Li" in n for n in _plot_info(page, ".kabal-compare-main-container")["names"]), tries=100)
    shares = _plot_info(page, ".kabal-compare-main-container")["names"]  # typeset: Li<sub>2</sub>S
    assert len(shares) == 2 and any(n.startswith("Li") for n in shares) and any(n.startswith("PS") for n in shares)
    _shot(page, "xps_compare_1280_shares.png")
    # the dashboard panel saved from the shares
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".js-plotly-plot").count() >= 1, tries=150)
    assert "XPS chemical states" in _deep_text(page, "body")
    _shot(page, "xps_compare_1280_dashboard.png")
