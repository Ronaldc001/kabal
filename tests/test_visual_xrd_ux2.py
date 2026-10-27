"""Phase 11e visual tests (XRD UX round 2): Compare plot buttons in one column, the XRD-only summary card.
Claims are read from the DOM; screenshots go to ``test-artifacts/`` (xrd_ux2_*.png)."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_ux import _open_row, _tick, ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]


def test_visual_compare_plot_buttons_are_one_column_without_overlap(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "AAA1")
    _tick(page, "BBB1")
    boxes = [b.bounding_box() for b in page.locator(".kabal-compare-plot-buttons button").all()]
    assert len(boxes) == 8 and all(b is not None for b in boxes)
    xs = {round(b["x"]) for b in boxes if b}
    widths = {round(b["width"]) for b in boxes if b}
    assert len(xs) == 1 and len(widths) == 1, (xs, widths)  # one column, one width
    ys = [b["y"] for b in boxes if b]
    assert ys == sorted(ys) and all(b2["y"] >= b1["y"] + b1["height"] - 1 for b1, b2 in zip(boxes, boxes[1:], strict=False) if b1 and b2)
    shape = page.locator("text=Shape").first.bounding_box()
    assert shape is not None and shape["y"] >= ys[-1] + boxes[-1]["height"] - 1, (shape, boxes[-1])  # the "Shape" label is below the last button
    page.screenshot(path=str(ARTIFACTS / "xrd_ux2_compare_buttons.png"), full_page=True)


def test_visual_xrd_only_summary_card_shows_sample_info(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    _open_row(page, "BBB1")
    page.wait_for_selector(".kabal-xrd-summary-grid", timeout=10000)
    text = page.locator(".kabal-xrd-summary-grid").first.inner_text()
    for needle in ("Batch", "B22", "XRD scans", "3", "Radiation", "Cu"):
        assert needle in text, text
    assert "Missing mass" not in page.locator("body").inner_text()
    page.screenshot(path=str(ARTIFACTS / "xrd_ux2_summary_xrd_only.png"), full_page=True)
    _open_row(page, "AAA1")
    visual_wait.idle(page)
    assert page.locator(".kabal-xrd-summary-grid").count() == 0 or not page.locator(".kabal-xrd-summary-grid").first.is_visible()
