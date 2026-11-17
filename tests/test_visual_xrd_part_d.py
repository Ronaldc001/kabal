"""Part D (2026-11-17) visual smoke: the Compare XRD heatmap controls (percentile clip, difference, noise gate, column mode), the
reference-peak window card and the Peak windows view at 1280 px. Claims come from the DOM and the figure data; screenshots go to
``test-artifacts/xrd_partd_*.png``."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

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
from tests.test_visual_xrd_ux import _tick, ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]


def _choose_view(page: Page, label: str) -> None:
    sel = page.locator(".kabal-xrd-view-select select").first
    sel.select_option(label=label)
    visual_wait.idle(page)


def _visible(page: Page, css: str) -> bool:
    loc = page.locator(css)
    return loc.count() > 0 and loc.first.is_visible()


def test_visual_heatmap_controls_reference_window_and_peak_windows(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server, (1280, 900))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "BBB1")
    visual_wait.open_plot_card(page)
    page.wait_for_selector(".kabal-xrd-view-select select", timeout=10000)
    _choose_view(page, "Heatmap vs potential")
    for css in (".kabal-xrd-hm-mode", ".kabal-xrd-hm-clip", ".kabal-xrd-hm-column", ".kabal-xrd-hm-noisek"):
        assert _visible(page, css), css
    assert not _visible(page, ".kabal-xrd-hm-ref") and not _visible(page, ".kabal-xrd-cmp-sec-ref")
    page.screenshot(path=str(ARTIFACTS / "xrd_partd_heatmap_controls_1280.png"), full_page=True)
    # column mode: the heatmap is drawn with a 0-1 scale
    page.locator(".kabal-xrd-hm-column input").first.check()
    visual_wait.idle(page)
    assert page.locator(".js-plotly-plot").count() >= 1
    page.screenshot(path=str(ARTIFACTS / "xrd_partd_heatmap_column_1280.png"), full_page=True)
    # difference mode shows the reference-scan selector and disables the column checkbox
    page.get_by_role("button", name="Difference to a reference scan").first.click()
    visual_wait.idle(page)
    assert _visible(page, ".kabal-xrd-hm-ref")
    assert page.locator(".kabal-xrd-hm-column input").first.is_disabled()
    page.screenshot(path=str(ARTIFACTS / "xrd_partd_heatmap_difference_1280.png"), full_page=True)
    # the reference peak card appears for "Reference peak (area)"
    page.get_by_role("button", name="Intensity", exact=True).first.click()
    page.locator(".kabal-xrd-hm-norm select").first.select_option(label="Reference peak (area)")
    visual_wait.idle(page)
    assert _visible(page, ".kabal-xrd-cmp-sec-ref") and _visible(page, ".kabal-xrd-ref-lo")
    page.screenshot(path=str(ARTIFACTS / "xrd_partd_reference_window_1280.png"), full_page=True)
    # peak windows
    _choose_view(page, "Peak windows")
    assert _visible(page, ".kabal-xrd-win-text") and _visible(page, ".kabal-xrd-win-rel")
    page.screenshot(path=str(ARTIFACTS / "xrd_partd_peak_windows_1280.png"), full_page=True)
