"""2026-11-21 at 1280 px: Compare ▸ XPS ▸ "Calibrate all ticked samples" offers C 1s, every saved preset and "Internal peak" (a region of
the ticked samples + the typed BE). Synthetic samples (one without S 2p, listed and skipped). The Reference options are read from the
DOM (``test-artifacts/x1121_p4_values.txt``); the box with the preview is saved as ``x1121_p4_internal_preview.png``."""


from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_compare import _sample
from tests.xps_fixtures import Region, axis, build_phi, gaussian

pytestmark = [pytest.mark.visual]


@pytest.fixture()
def cal_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_cal_all.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    _sample(store, "B21_prist_01", 160.5, 282.0, "pristine", None)
    _sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1)
    be_c = axis(296.0, -0.1, 201)
    data = build_phi([Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, 282.0, 1.2, 2e4))], position_name="B21_noS")
    store.add_acquisition(parse_phi_bytes(data, "noS.spe"), data, batch="B21", state="charged", potential_V=2.0)
    store.save_preset("Cl 2p3/2 (LPSCl)", "Cl 2p", 198.8, "typed for this test")
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_calibrate_all_offers_presets_and_an_internal_peak(page: Page, cal_server: str) -> None:
    lines: list[str] = []
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(cal_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xps-checkbox input", state="attached", timeout=10000)
    visual_wait.idle(page)
    boxes = page.locator(".kabal-xps-checkbox input")
    for i in range(boxes.count()):
        boxes.nth(i).check()
        visual_wait.idle(page)
    visual_wait.compare_plot(page, "XPS")
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    # named analyses (2026-11-21): Compare draws the ★ primary analysis of each sample unless a name is chosen
    an_opts = page.locator(".kabal-xps-cmp-analysis select").first.evaluate("s => [...s.options].map(o => o.textContent)")
    lines.append(f"Analysis options: {an_opts!r}")
    assert an_opts == ["★ Primary analysis of each sample", "Default (all)"]
    page.locator(".kabal-xps-cmp-analysis").first.scroll_into_view_if_needed()
    page.mouse.move(5, 995)
    page.locator(".kabal-xps-compare-box").first.screenshot(path=str(ARTIFACTS / "x1121_p5_compare_analysis.png"))
    sel = page.locator(".kabal-xps-cmp-cal-source select").first
    sel.scroll_into_view_if_needed()
    options = sel.evaluate("s => [...s.options].map(o => o.textContent)")
    lines.append(f"Reference options: {options!r}")
    (ARTIFACTS / "x1121_p4_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert options[0] == "C 1s (adventitious carbon)" and any(o.startswith("Cl 2p3/2 (LPSCl)") for o in options)
    assert options[-1].startswith("Internal peak")
    sel.select_option(label=options[-1])
    visual_wait.idle(page)
    line_sel = page.locator(".kabal-xps-cmp-cal-int-line select").first
    line_sel.wait_for(state="visible", timeout=10000)
    regions = line_sel.evaluate("s => [...s.options].map(o => o.textContent)")
    lines.append(f"Internal peak regions: {regions!r}")
    assert "S 2p (2 of 3 samples)" in regions and "C 1s (all 3 samples)" in regions
    line_sel.select_option(label="S 2p (2 of 3 samples)")
    visual_wait.idle(page)
    ev = page.locator(".kabal-xps-cmp-cal-int-ev input").first
    ev.fill("161.5")
    ev.press("Enter")
    visual_wait.idle(page)
    page.locator(".kabal-xps-cmp-cal-preview .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Peak of S 2p" in _deep_text(page, ".kabal-xps-cmp-cal-table"), tries=100)
    table = _deep_text(page, ".kabal-xps-cmp-cal-table")
    lines.append(f"preview: {' '.join(table.split())}")
    (ARTIFACTS / "x1121_p4_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert "Skipped" in table and "B21_noS" in table and "no S 2p region" in table
    page.mouse.move(5, 995)
    page.locator(".kabal-xps-cmp-cal-box").first.screenshot(path=str(ARTIFACTS / "x1121_p4_internal_preview.png"))
