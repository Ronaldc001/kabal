"""Phase 10b: Compare ▸ XRD overlay with a reference phase ticked: the patterns on one baseline and the phase's sticks in a lane under
them. Claims are read from the Plotly figure in the running app; screenshot ``test-artifacts/p10b_overlay_refs.png``."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _wait_count,
    configure_page,
    enforce_test_timeout,
    server,
)

pytestmark = [pytest.mark.visual]


def test_visual_overlay_with_reference_lanes(page: Page, server: str) -> None:  # noqa: F811
    _open_app(page, server)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-exp-row:not(.kabal-xrd-row) .kabal-exp-checkbox input").first.check()
    visual_wait.idle(page)
    visual_wait.compare_plot(page, "XRD overlay")
    page.wait_for_selector(".kabal-xrd-compare-controls", timeout=10000)
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")  # the Reference phases section is offered in the overlay now
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()
    visual_wait.idle(page)
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    info = page.locator(".kabal-compare-main-container .js-plotly-plot").first.evaluate(
        """e => ({
            refs: e.data.filter(t => t.yaxis === 'y2').map(t => t.name),
            pats: e.data.filter(t => (t.yaxis || 'y') === 'y').length,
            y: e._fullLayout.yaxis.domain, y2: e._fullLayout.yaxis2 ? e._fullLayout.yaxis2.domain : null,
            labels: (e.layout.annotations || []).filter(a => a.yref === 'y2').map(a => a.text),
        })"""
    )
    assert info["refs"] and info["pats"] >= 1, info
    assert info["y2"] is not None and info["y2"][1] < info["y"][0], info  # the lane strip is under the patterns
    assert info["labels"] == [r[:26] if len(r) <= 26 else info["labels"][0] for r in info["refs"]], info
    assert "Reference phases" in _deep_text(page, ".kabal-xrd-compare-controls")
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "p10b_overlay_refs.png"), full_page=True)
