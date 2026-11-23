"""Visual (round 1123f): "Clean plots" in the browser.

The Experiment view of the test project is opened (its cycling plots). With "Clean plots" ON (the top-bar toggle) every plot is marked
``kabal-clean``: its mode bar, its "✎ Edit legend" button and any Plotly placeholder text are not displayed, and every plot keeps its
size. Ctrl+Shift+L turns it off again. Values are read from the DOM (through the shadow roots); screenshots
``test-artifacts/clean_plots_off.png`` and ``clean_plots_on.png``; values in ``clean_plots_values.txt``."""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_overnight_a import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _project,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

READ_JS = """() => {
  const deep = (root, out) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    let n = w.currentNode;
    while (n) { if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n); if (n.shadowRoot) deep(n.shadowRoot, out); n = w.nextNode(); }
    return out;
  };
  const shown = (el) => el && getComputedStyle(el).display !== 'none';
  return deep(document, []).filter(gd => gd.getBoundingClientRect().width > 0).map(gd => {
    const r = gd.getBoundingClientRect();
    return {w: Math.round(r.width), h: Math.round(r.height), clean: gd.classList.contains('kabal-clean'),
            chrome: [...gd.querySelectorAll('.modebar-container, .kabal-legend-mode, .js-placeholder')].filter(shown).length};
  });
}"""


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, "clean.batdb"))
    try:
        yield url
    finally:
        _stop(srv)


def _plots(page: Page) -> list[dict]:
    return page.evaluate(READ_JS)


def _wait_clean(page: Page, on: bool) -> list[dict]:
    plots: list[dict] = []
    for _ in range(40):
        plots = _plots(page)
        if plots and all(p["clean"] is on for p in plots):
            break
        page.wait_for_timeout(250)
    return plots


def test_visual_clean_plots_hides_the_chrome_and_keeps_the_size(page: Page, server: str) -> None:
    lines: list[str] = []
    _open_app(page, server)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    page.locator(".kabal-plot-card .js-plotly-plot").first.hover()  # the mode bar shows on hover
    page.wait_for_timeout(400)
    off = _plots(page)
    lines.append(f"off: {json.dumps(off)}")
    page.screenshot(path=str(ARTIFACTS / "clean_plots_off.png"))
    assert off and any(p["chrome"] for p in off), off  # there is chrome to hide

    page.locator(".kabal-clean-toggle button").first.click()
    visual_wait.idle(page)
    on = _wait_clean(page, True)
    page.locator(".kabal-plot-card .js-plotly-plot").first.hover()
    page.wait_for_timeout(400)
    on = _plots(page)
    lines.append(f"on: {json.dumps(on)}")
    page.screenshot(path=str(ARTIFACTS / "clean_plots_on.png"))
    assert on and all(p["clean"] and p["chrome"] == 0 for p in on), on
    assert [(p["w"], p["h"]) for p in on] == [(p["w"], p["h"]) for p in off], (off, on)  # every plot keeps its size

    page.keyboard.press("Control+Shift+L")
    visual_wait.idle(page)
    back = _wait_clean(page, False)
    lines.append(f"after Ctrl+Shift+L: {json.dumps(back)}")
    (ARTIFACTS / "clean_plots_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert back and not any(p["clean"] for p in back), back
