"""Review of 2026-11-17 (D): screenshots at 1280 px of the three STATIC mockups of the XPS guided-workflow area
(``docs/mockups/xps_stepper/variant_*.html``; synthetic plot, no user data, no app code). The user picks one; only that one is then
built. Screenshots: ``test-artifacts/xps_stepper_variant_a.png`` / ``_b`` / ``_c``."""

from __future__ import annotations

from pathlib import Path

import pytest
from playwright.sync_api import Page

from tests.test_visual_xrd import ARTIFACTS, configure_page, enforce_test_timeout  # noqa: F401  (autouse fixtures)

MOCKUPS = Path(__file__).resolve().parents[1] / "docs" / "mockups" / "xps_stepper"
pytestmark = [pytest.mark.visual]


@pytest.mark.parametrize("variant", ["a", "b", "c"])
def test_visual_stepper_mockup(page: Page, variant: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 1100})
    page.goto((MOCKUPS / f"variant_{variant}.html").as_uri(), wait_until="load", timeout=15000)
    card = page.locator(".card").first
    assert card.is_visible() and "Calibrate" in card.inner_text() and "Next: ③ Fit →" in card.inner_text()
    box = card.bounding_box()
    assert box is not None and box["width"] <= 1280
    page.screenshot(path=str(ARTIFACTS / f"xps_stepper_variant_{variant}.png"), full_page=True)
