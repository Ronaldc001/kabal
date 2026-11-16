"""Phase 14b in the running app: the XPS card's Background step (Shirley by default, method change, subtracted view). Claims come from
the Plotly figure and the DOM; the screenshot is ``test-artifacts/xps_card_14b_1280.png``."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xps import (  # noqa: F401  (fixture used by name)
    _continue_as_measured,
    _open_xps_row,
    _until,
    xps_server,
)
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _plot_info,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]


def test_visual_xps_background_step(page: Page, xps_server: str) -> None:  # noqa: F811
    _open_xps_row(page, xps_server, "B25_prist_01", (1280, 720))
    page.set_viewport_size({"width": 1280, "height": 1150})
    visual_wait.idle(page)
    _continue_as_measured(page)  # ① done: ② Background opens
    visual_wait.idle(page)
    _until(page, lambda: _plot_info(page, ".kabal-xps-card")["traces"] == 2)
    info = _plot_info(page, ".kabal-xps-card")
    assert info["names"][1] == "Shirley background"
    assert "Shirley background" in _deep_text(page, ".kabal-xps-bg-line") and "Coming in step" not in _deep_text(page, ".kabal-xps-step-help")
    page.mouse.move(1275, 1145)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / "xps_card_14b_1280.png"))
    page.locator(".kabal-xps-bg-method .bk-btn").filter(has_text="Linear").first.click()
    visual_wait.idle(page)
    _until(page, lambda: _plot_info(page, ".kabal-xps-card")["names"][-1] == "Linear background")
    assert _plot_info(page, ".kabal-xps-card")["names"][-1] == "Linear background"
    page.locator(".kabal-xps-bg-view .bk-btn").filter(has_text="Subtracted").first.click()
    visual_wait.idle(page)
    _until(page, lambda: _plot_info(page, ".kabal-xps-card")["traces"] == 1)
    assert _plot_info(page, ".kabal-xps-card")["traces"] == 1
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / "xps_card_14b_1280_subtracted.png"))
