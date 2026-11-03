"""Screenshots at 1280 x 720 of the header, the Experiment metadata and scan list, the Library action bar and a plot with the scale chip.
Images go to ``test-artifacts/step7_*.png`` (git-ignored); the review reads them."""

from __future__ import annotations

import re
from collections.abc import Generator

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_reference_scale import li_in_server  # noqa: F401
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_consolidation import _open_xrd_compare
from tests.test_visual_xrd_ux import _open_row, _tick
from tests.test_visual_xrd_ux2 import open_action

pytestmark = [pytest.mark.visual]

SIZE = (1280, 720)


def test_visual_step7_screens(page: Page, li_in_server: str) -> None:  # noqa: F811
    _open_app(page, li_in_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "step7_header.png"), clip={"x": 0, "y": 0, "width": 1280, "height": 110})
    # Experiment: metadata editor (reference dropdown, batch autocomplete) and the XRD scan list
    _open_row(page, "BBB1")
    page.get_by_role("button", name="Edit experiment info").first.click()
    visual_wait.idle(page)
    ref = page.locator(".kabal-ref-electrode-input").first
    ref.scroll_into_view_if_needed()
    page.screenshot(path=str(ARTIFACTS / "step7_metadata.png"))
    page.keyboard.press("Escape")  # closes the Edit Experiment Info drawer: back to the experiment cards
    visual_wait.idle(page)
    # round 4: state and cycle are two chips of the scan's metadata line in the XRD workspace
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-state-chip").first.scroll_into_view_if_needed()
    page.screenshot(path=str(ARTIFACTS / "step7_scan_state_chips.png"))
    page.locator(".kabal-xrd-workspace button:has-text('Close')").first.click()
    visual_wait.idle(page)
    # Compare: Library action bar with the reference editor open
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "AAA1")
    _tick(page, "BBB1")
    open_action(page, "Set reference electrode…")
    visual_wait.idle(page, start_timeout_ms=300)
    page.screenshot(path=str(ARTIFACTS / "step7_library_bar.png"))


def test_visual_step7_plot_with_the_scale_chip(page: Page, li_in_server: str) -> None:  # noqa: F811
    _open_xrd_compare(page, li_in_server)
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Phase evolution")
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()
    visual_wait.idle(page)
    chip = page.locator(".kabal-scale-chip button").first
    chip.scroll_into_view_if_needed()
    box = chip.bounding_box()
    print("CHIP", box)
    page.screenshot(path=str(ARTIFACTS / "step7_plot_chip.png"))


@pytest.fixture()
def composition_server(tmp_path) -> Generator[str, None, None]:
    """The ux project plus four sample-only scans named like the real files; their composition is read from the name (amber)."""
    from kabal.core.xrd.filename import parse_xrd_filename
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd_service import XrdService
    from tests import test_visual_xrd_ux as ux
    from tests.test_visual_xrd import _serve, _stop

    db_file = ux._ux_project(tmp_path)
    db = ProjectDatabase.open(db_file)
    try:
        svc = XrdService(CatalogManager(db))
        for i, name in enumerate(
            (
                "2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V",
                "2026_10_13_RC_B21_V2S3-LI2S_1-1M_Dischargeat_-0p40V",  # the same composition, another spelling
                "2026_10_13_RC_B21_V2S3Li2S_1-3M_Chargeat_1p6V",  # another concentration
                "2026_10_06_LPSCL_RC",
            )
        ):
            tok = parse_xrd_filename(name)
            parsed, kw = ux._xrd_scan(name, 28.4 + 0.1 * i, 40 + i)
            svc.store.add_scan(parsed, scan_type="ex-situ", batch=tok.batch, composition=tok.composition, state=tok.state, **kw)
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_step7_library_grouped_by_composition(page: Page, composition_server: str) -> None:
    _open_app(page, composition_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-group-by-select select").first.select_option(label="Composition")
    visual_wait.idle(page)
    text = _deep_text(page, ".kabal-data-panel")
    groups = re.findall(r"Composition:\s*([^()]+?)\s*\((\d+)\)", text)
    # the two spellings of V2S3Li2S_1-1M are one group; 1-3M, LPSCL and the experiments without a composition are others
    assert sum(1 for g, _n in groups if g == "1-1M V2S3-Li2S") == 1, groups  # both spellings of the name, one canonical group
    assert any("1-3M" in g for g, _n in groups) and any(g == "LPSCl" for g, _n in groups), groups
    assert "No composition" in text
    page.screenshot(path=str(ARTIFACTS / "step6_library_by_composition.png"))
