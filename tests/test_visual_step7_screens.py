"""Screenshots at 1280 x 720 of the header, the Experiment metadata and scan list, the Library action bar and a plot with the scale chip.
Images go to ``test-artifacts/step7_*.png`` (git-ignored); the review reads them."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_reference_scale import li_in_server  # noqa: F401
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_consolidation import _open_xrd_compare
from tests.test_visual_xrd_ux import _open_row, _tick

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
    page.get_by_role("button", name="Close").first.click()  # back to the experiment cards
    visual_wait.idle(page)
    lst = page.locator(".kabal-xrd-scan-list").first
    lst.scroll_into_view_if_needed()
    page.screenshot(path=str(ARTIFACTS / "step7_scan_list.png"))
    # Compare: Library action bar with the reference editor open
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "AAA1")
    _tick(page, "BBB1")
    bar = page.locator(".kabal-lib-actionbar").first
    bar.locator(".kabal-lib-action-reference button").first.click()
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
