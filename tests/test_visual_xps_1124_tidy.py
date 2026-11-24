"""Round 1124 (XPS step ③ usability): screenshots of step ③ at 1280 px on the synthetic mixed O 1s + V 2p window, to compare before / after.

``KABAL_SHOT_TAG`` (default ``after``) names the files: ``test-artifacts/xps1124_<tag>_step3.png`` (the whole step), ``..._details.png``
(a selected component), ``..._library.png`` (the Chemical states editor). The page must not scroll sideways (nothing passes the right edge
of step ③ at 1280 px). Values read in the browser go to ``xps1124_<tag>_values.txt``."""

# ruff: noqa: F811  (the server fixture is imported from the 1122g test)

from __future__ import annotations

import os

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xps_1122c import OVERFLOW_JS, _to_fit
from tests.test_visual_xps_1122g import g_server  # noqa: F401
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

TAG = os.environ.get("KABAL_SHOT_TAG", "after")


def _shot(page: Page, css: str, name: str) -> None:
    page.mouse.move(1275, 5)
    page.locator(css).first.screenshot(path=str(ARTIFACTS / f"xps1124_{TAG}_{name}.png"))


def test_visual_step3_screenshots(page: Page, g_server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _to_fit(page, g_server, "B23_mixed_01", "O 1s")  # 1280 px wide
    _until(page, lambda: "V5+" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    page.locator(".kabal-xps-fit-table .tabulator-row").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    bad = page.locator(".kabal-xps-step-fit").first.evaluate(OVERFLOW_JS)
    scroll = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    _shot(page, ".kabal-xps-card", "step3")
    if page.locator(".kabal-xps-fit-details").first.is_visible():
        _shot(page, ".kabal-xps-fit-details", "details")
    page.locator(".kabal-xps-fit-states .bk-btn").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    _shot(page, ".kabal-xps-state-popover", "library")
    (ARTIFACTS / f"xps1124_{TAG}_values.txt").write_text(
        f"overflow: {bad}\npage scroll/client width: {scroll}\n", encoding="utf-8", newline="\n"
    )
    assert bad == [], bad
    assert scroll[0] <= scroll[1] + 1, scroll
