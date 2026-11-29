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
(within) => {
  const deep = (root, out) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    for (let n = w.currentNode; n; n = w.nextNode()) {
      if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n);
      if (n.shadowRoot) deep(n.shadowRoot, out);
    }
    return out;
  };
  window.__deepPlots = () => deep(document, []);
  const inside = (el, sel) => {  // an ancestor (across shadow-root hosts) matches sel
    for (let n = el; n; n = n.parentElement || (n.getRootNode && n.getRootNode().host) || null) {
      if (n.matches && n.matches(sel)) return true;
    }
    return false;
  };
  const gds = deep(document, []).filter(g => {
    if (within && !inside(g, within)) return false;
    const r = g.getBoundingClientRect();
    return r.width > 100 && r.height > 100 && g.querySelector('.scatterlayer .js-line, .scatterlayer .point');
  });
  if (!gds.length) return null;
  const gd = gds[0];
  gd.scrollIntoView({block: 'center'});  // the plot may start below the fold (Compare)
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
  const pts = gd.querySelectorAll('.scatterlayer .point');
  if (pts.length) {  // a marker is always a data point that takes the hover (a line may be a guide drawn without hover)
    const r = pts[Math.floor(pts.length * 0.4)].getBoundingClientRect();
    return {x: r.x + r.width / 2, y: r.y + r.height / 2};
  }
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


def _hover_rests(page: Page, within: str | None = None) -> None:
    """Hover a point of the first drawn plot (inside ``within``), rest 5 s; the label stays and nothing redraws the figure."""
    page.wait_for_timeout(2000)  # the view has settled
    target = page.evaluate(_HOOK_JS, within)
    if not target:  # diagnostic: every plot on the page with its size, trace types and whether it is inside ``within``
        diag = page.evaluate("""(within) => window.__deepPlots().map(g => { const r = g.getBoundingClientRect();
            let n = g, ins = false; for (; n; n = n.parentElement || (n.getRootNode && n.getRootNode().host) || null) { if (within && n.matches && n.matches(within)) { ins = true; break; } }
            return [Math.round(r.width), Math.round(r.height), (g.data || []).map(d => d.type || 'scatter').join(','), ins,
                    g.querySelectorAll('.scatterlayer .js-line').length, g.querySelectorAll('.scatterlayer .point').length]; })""", within)
        raise AssertionError(f"no drawn plot with a curve in {within or 'the page'}: plots (w, h, types, inside, lines, points) {diag}")
    page.mouse.move(target["x"] - 30, target["y"] - 30)
    page.mouse.move(target["x"], target["y"], steps=8)
    try:
        page.wait_for_function(f"({_LABELS_JS})() >= 1", timeout=5000)
    except Exception as exc:  # diagnostic: what the hover layer holds, the hover mode and the point aimed at
        info = page.evaluate("""() => window.__deepPlots().filter(g => g.querySelector('.hoverlayer')).map(g =>
            [g.layout && g.layout.hovermode, g.querySelector('.hoverlayer').innerHTML.slice(0, 300)])""")
        top = page.evaluate("""(t) => { let e = document.elementFromPoint(t.x, t.y), out = [];
            while (e && e.shadowRoot) { const d = e.shadowRoot.elementFromPoint(t.x, t.y); if (!d || d === e) break; e = d; }
            for (let n = e, i = 0; n && i < 6; n = n.parentElement || (n.getRootNode && n.getRootNode().host) || null, i++) out.push(n.tagName + '.' + String(n.className && n.className.baseVal !== undefined ? n.className.baseVal : n.className).slice(0, 60));
            return out; }""", target)
        raise AssertionError(f"no hover label at {target}: {info}; element there: {top}") from exc
    page.wait_for_timeout(500)  # the hover events of the last mouse steps have fired
    page.evaluate("() => { window.__hov.unhover = 0; window.__hov.redraws = 0; }")  # from here on the pointer rests
    log: list[tuple[int, int, int]] = []
    for _ in range(20):  # 5 s without moving
        page.wait_for_timeout(250)
        log.append((page.evaluate(_LABELS_JS), page.evaluate("() => window.__hov.redraws"), page.evaluate("() => window.__hov.unhover")))
    assert all(row[0] >= 1 for row in log), f"the hover label disappeared (labels, redraw calls, unhovers): {log}"
    assert log[-1][1] == 0, f"the figure was redrawn {log[-1][1]} times while hovering: {log}"
    assert log[-1][2] == 0, log


def test_hover_label_stays_and_the_figure_is_not_redrawn(page: Page, app_server: str) -> None:
    visual_wait.install(page)
    page.set_viewport_size({"width": 1600, "height": 1000})
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-exp-row", timeout=30000)
    page.locator(".kabal-exp-row").first.locator("button").first.click()
    visual_wait.idle(page)
    page.wait_for_function("() => (window.__kabalDraw || {}).count > 0", timeout=30000)
    visual_wait.idle(page)
    _hover_rests(page)


# ---------------------------------------------------------------- Part 0 of 2026-11-29: the same check on Compare and on the XRD views


@pytest.fixture()
def xrd_server(tmp_path: Any) -> Generator[str, None, None]:
    from tests.test_visual_xrd import _serve, _stop
    from tests.test_visual_xrd_ux import _ux_project

    srv, url = _serve(_ux_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _open(page: Page, url: str) -> None:
    visual_wait.install(page)
    page.set_viewport_size({"width": 1600, "height": 1000})
    page.goto(url, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-exp-row", timeout=30000)
    visual_wait.idle(page)


def _to_compare(page: Page, row: str) -> None:
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text=row).first.locator(".kabal-exp-checkbox input").first.check()
    visual_wait.idle(page)
    visual_wait.open_plot_card(page)
    visual_wait.idle(page)


def test_hover_label_stays_on_the_compare_view(page: Page, xrd_server: str) -> None:
    _open(page, xrd_server)
    _to_compare(page, "AAA1")  # a cycling + EIS experiment
    visual_wait.compare_plot(page, "Nyquist")  # its EIS spectra (the synthetic profile has one charge half-cycle only)
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-compare-main-container .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    _hover_rests(page, ".kabal-compare-main-container")


def test_hover_label_stays_on_the_xrd_experiment_view(page: Page, xrd_server: str) -> None:
    _open(page, xrd_server)
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text="BBB1").first.locator("button").first.click()
    page.wait_for_selector(".kabal-xrd-card .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    _hover_rests(page, ".kabal-xrd-card")


def test_hover_label_stays_on_the_xrd_compare_view(page: Page, xrd_server: str) -> None:
    _open(page, xrd_server)
    _to_compare(page, "BBB1")  # XRD only: the cascade
    page.wait_for_selector(".kabal-xrd-view-select select", timeout=20000)
    page.wait_for_selector(".kabal-compare-main-container .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    _hover_rests(page, ".kabal-compare-main-container")
