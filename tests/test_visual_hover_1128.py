"""Visual (round 1128, part 2): a Plotly hover label stays while the pointer rests on the point, and nothing redraws the figure meanwhile.

Reported: the label vanished after about 1 s with the pointer still on the point. Cause (measured with this test's event log):
a hover makes Panel toggle a ``loader spin`` class on hidden HTML panes; the page's body-wide ``MutationObserver`` (``app.py``,
``setupCanvasObserver``) took that for a layout change and called ``Plotly.Plots.resize`` on every plot, which ends in a
``relayout({autosize: true})`` that redraws the plot ~100 ms later and wipes the hover label.

The check: hover a point of the first drawn plot, wait 5 s; the label is still in ``.hoverlayer``, and since the pointer arrived no
``Plotly.react`` / ``newPlot`` / ``relayout`` / ``restyle`` / ``update`` / ``Plots.resize`` call was made and no ``plotly_unhover`` fired.
"""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.visual_smoke_common import (  # noqa: F401  (fixtures are used by name / autouse)
    FIRST_PAGE_TIMEOUT_MS,
    configure_page_timeouts,
    enforce_test_timeout,
    serve_smoke_app,
)

pytestmark = [pytest.mark.visual]
CARDS_OPEN = True

#: finds the first drawn plot with a curve (Plotly graph divs sit in the shadow roots of the Panel components), counts every call that
#: can redraw a figure and the hover events, and returns a page point on the curve
_HOOK_JS = """
() => {
  const deep = (root, out) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    for (let n = w.currentNode; n; n = w.nextNode()) {
      if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n);
      if (n.shadowRoot) deep(n.shadowRoot, out);
    }
    return out;
  };
  window.__deepPlots = () => deep(document, []);
  const gds = deep(document, []).filter(g => {
    const r = g.getBoundingClientRect();
    return r.width > 100 && r.height > 100 && g.querySelector('.scatterlayer .js-line, .scatterlayer .point');
  });
  if (!gds.length) return null;
  const gd = gds[0];
  window.__hov = { unhover: 0, redraws: 0 };
  gd.on('plotly_unhover', () => { window.__hov.unhover++; });
  const count = (obj, fn) => {
    const orig = obj && obj[fn];
    if (typeof orig !== 'function' || orig.__counted) return;
    const w = function () { window.__hov.redraws++; return orig.apply(this, arguments); };
    w.__counted = true;
    obj[fn] = w;
  };
  ['react', 'newPlot', 'relayout', 'restyle', 'update', 'redraw'].forEach(fn => count(Plotly, fn));
  count(Plotly.Plots, 'resize');
  let best = null;
  gd.querySelectorAll('.scatterlayer .js-line').forEach(p => { const l = p.getTotalLength(); if (!best || l > best.l) best = {p, l}; });
  if (best) {
    const pt = best.p.getPointAtLength(best.l * 0.4);
    const m = best.p.getScreenCTM();
    return {x: pt.x * m.a + pt.y * m.c + m.e, y: pt.x * m.b + pt.y * m.d + m.f};
  }
  const r = gd.querySelector('.scatterlayer .point').getBoundingClientRect();
  return {x: r.x + r.width / 2, y: r.y + r.height / 2};
}
"""
_LABELS_JS = "() => window.__deepPlots().reduce((n, g) => n + g.querySelectorAll('.hoverlayer .hovertext').length, 0)"


@pytest.fixture(scope="module")
def app_server(tmp_path_factory: pytest.TempPathFactory, browser: Any) -> Generator[str, None, None]:
    yield from serve_smoke_app(tmp_path_factory, browser)


def test_hover_label_stays_and_the_figure_is_not_redrawn(page: Page, app_server: str) -> None:
    visual_wait.install(page)
    page.set_viewport_size({"width": 1600, "height": 1000})
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-exp-row", timeout=30000)
    page.locator(".kabal-exp-row").first.locator("button").first.click()
    visual_wait.idle(page)
    page.wait_for_function("() => (window.__kabalDraw || {}).count > 0", timeout=30000)
    visual_wait.idle(page)
    page.wait_for_timeout(2000)  # the view has settled
    target = page.evaluate(_HOOK_JS)
    assert target, "no drawn plot with a curve"
    page.mouse.move(target["x"] - 30, target["y"] - 30)
    page.mouse.move(target["x"], target["y"], steps=8)
    page.wait_for_function(f"({_LABELS_JS})() >= 1", timeout=5000)
    page.wait_for_timeout(500)  # the hover events of the last mouse steps have fired
    page.evaluate("() => { window.__hov.unhover = 0; window.__hov.redraws = 0; }")  # from here on the pointer rests
    log: list[tuple[int, int, int]] = []
    for _ in range(20):  # 5 s without moving
        page.wait_for_timeout(250)
        log.append((page.evaluate(_LABELS_JS), page.evaluate("() => window.__hov.redraws"), page.evaluate("() => window.__hov.unhover")))
    assert all(row[0] >= 1 for row in log), f"the hover label disappeared (labels, redraw calls, unhovers): {log}"
    assert log[-1][1] == 0, f"the figure was redrawn {log[-1][1]} times while hovering: {log}"
    assert log[-1][2] == 0, log
