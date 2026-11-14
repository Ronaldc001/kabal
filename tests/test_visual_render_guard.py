"""Review 2026-11-14 in the running app at 1280 px: switching Experiment / Compare / Dashboard raises a full-view overlay at once that
blocks clicks until the new view has drawn its plots (``body.kabal-rendering``, the render guard in ``kabal.html``). A click during the
switch does nothing; when the overlay drops, every visible plot has its SVG. Screenshot ``test-artifacts/review1114_switch_overlay.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests import visual_wait
from tests.test_visual_series_editor import _project
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

SIZE = (1280, 720)

#: records, at the moment the overlay drops, how many visible plots there are and how many have not drawn their SVG yet
_RECORDER_JS = """() => {
  const deep = (root, out) => { const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); let n = w.currentNode;
    while (n) { if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n); if (n.shadowRoot) deep(n.shadowRoot, out); n = w.nextNode(); }
    return out; };
  window.__drops = [];
  let was = document.body.classList.contains('kabal-rendering');
  new MutationObserver(() => {
    const now = document.body.classList.contains('kabal-rendering');
    if (was && !now) {
      const vis = deep(document, []).filter((g) => { const r = g.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
      window.__drops.push({ plots: vis.length, undrawn: vis.filter((g) => !g.querySelector('.main-svg')).length,
                            busy: document.body.classList.contains('kabal-busy') });
    }
    was = now;
  }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
}"""


@pytest.fixture()
def guard_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _segment(page: Page, name: str):
    return page.locator(".kabal-mode-switcher button").filter(has_text=name).first


def _active(page: Page) -> str:
    return page.locator(".kabal-mode-switcher button.bk-active").first.inner_text()


def test_visual_switch_overlay_blocks_clicks_until_plots_are_drawn(page: Page, guard_server: str) -> None:
    _open_app(page, guard_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    # a comparison of two experiments (kept when leaving Compare, Phase 10e), then back to Experiment
    _segment(page, "Compare").click()
    visual_wait.idle(page)
    ticks = page.locator(".kabal-exp-checkbox input")
    ticks.nth(0).check()
    visual_wait.idle(page)
    ticks.nth(1).check()
    visual_wait.idle(page)
    _segment(page, "Experiment").click()
    visual_wait.idle(page)
    assert "Experiment" in _active(page)

    page.evaluate(_RECORDER_JS)
    dash_box = _segment(page, "Dashboard").bounding_box()
    assert dash_box
    # what the next click lands on, and whether the overlay is up at that moment
    page.evaluate("""() => { window.__clicks = [];
      document.addEventListener('mousedown', (ev) => window.__clicks.push({
        rendering: document.body.classList.contains('kabal-rendering'), target: ev.target.id || String(ev.target.className || ev.target.tagName) }), true); }""")
    _segment(page, "Compare").click()
    # the overlay is up at once (raised by the click itself, before the server answered)
    assert page.evaluate("() => document.body.classList.contains('kabal-rendering')")
    # a click on Dashboard while the overlay is up lands on the overlay and does nothing
    page.mouse.click(dash_box["x"] + dash_box["width"] / 2, dash_box["y"] + dash_box["height"] / 2)
    clicks = page.evaluate("() => window.__clicks")
    blocked = clicks[-1]
    assert blocked["rendering"] and "kabal-busy" in blocked["target"], clicks
    if page.evaluate("() => document.body.classList.contains('kabal-rendering')"):
        page.screenshot(path=str(ARTIFACTS / "review1114_switch_overlay.png"))

    page.wait_for_selector("body:not(.kabal-rendering)", timeout=25000)
    visual_wait.idle(page)
    assert "Compare" in _active(page)  # the click during the switch did nothing
    drops = page.evaluate("() => window.__drops")
    assert drops, "the overlay never dropped"
    first = drops[0]
    assert first["plots"] >= 1 and first["undrawn"] == 0 and not first["busy"], drops
    expect(page.locator(".kabal-one-plot svg.main-svg").first).to_be_visible()
    stats = page.evaluate("() => window.__kabalRenderGuard")
    assert stats["timeouts"] == 0, stats

    # and back: switching to Experiment raises it again and drops it with the plots drawn
    page.evaluate("() => { window.__drops = []; }")
    _segment(page, "Experiment").click()
    assert page.evaluate("() => document.body.classList.contains('kabal-rendering')")
    page.wait_for_selector("body:not(.kabal-rendering)", timeout=25000)
    drops = page.evaluate("() => window.__drops")
    assert drops and drops[0]["undrawn"] == 0, drops
    assert "Experiment" in _active(page)
