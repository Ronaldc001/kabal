"""Review 2026-11-14 in the running app at 1280 px: Compare's "Series…" editor, opened from Plot Options and from the ✎ icon next to
the legend title; a click on a legend entry keeps Plotly's standard behaviour (it toggles the series). "Shade cycles" on / off.
Claims come from the DOM; screenshots ``test-artifacts/review1114_legend_icon.png``, ``review1114_series_editor.png``,
``review1114_shade_off.png`` and ``review1114_series_button.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_style_panel import _cycling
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


def _project(tmp_path: Path) -> Path:
    path = tmp_path / "series.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-0002", name="Cell B", batch="B22", cell_id="XCL08")
    _cycling(cat, "EXP-0001", "D1")
    _cycling(cat, "EXP-0002", "D2")
    db.close()
    return path


@pytest.fixture()
def series_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


_LEGEND_JS = """() => {
  const deep = (root, out) => { const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); let n = w.currentNode;
    while (n) { if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n); if (n.shadowRoot) deep(n.shadowRoot, out); n = w.nextNode(); }
    return out; };
  const gds = deep(document, []).filter((g) => g.getBoundingClientRect().width > 0);
  const gd = gds[gds.length - 1];
  const items = gd ? Array.from(gd.querySelectorAll('.legend .traces')) : [];
  const vis = gd ? gd.data.map((t) => t.visible === undefined ? true : t.visible) : [];
  // an experiment's entry (the line-style keys "Charge" / "Discharge" have a legend group starting with "__")
  const exp = items.filter((it) => { const d = it.__data__ && it.__data__[0] && it.__data__[0].trace;
    return d && !String(d.legendgroup || '').startsWith('__'); });
  if (!exp.length) return null;
  const r = exp[0].querySelector('.legendtoggle').getBoundingClientRect();
  return { x: r.x + r.width / 2, y: r.y + r.height / 2, hidden: vis.filter((v) => v === 'legendonly').length, n: exp.length };
}"""


def test_visual_series_editor_from_plot_options_and_legend(page: Page, series_server: str) -> None:
    _open_app(page, series_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button").filter(has_text="Compare").first.click()
    visual_wait.idle(page)
    ticks = page.locator(".kabal-exp-checkbox input")
    ticks.nth(0).check()
    visual_wait.idle(page)
    ticks.nth(1).check()
    visual_wait.idle(page)
    expect(page.locator(".kabal-one-plot svg.main-svg").first).to_be_visible(timeout=15000)

    # a legend click toggles that series (standard Plotly behaviour) and opens nothing; a second click shows it again
    legend = page.evaluate(_LEGEND_JS)
    assert legend and legend["n"] >= 2 and legend["hidden"] == 0, legend
    page.mouse.click(legend["x"], legend["y"])
    page.wait_for_timeout(600)
    sheet = page.locator(".kabal-drawer-sheet-series").first
    assert page.evaluate(_LEGEND_JS)["hidden"] >= 1
    assert not sheet.is_visible()
    page.mouse.click(legend["x"], legend["y"])
    page.wait_for_timeout(600)
    assert page.evaluate(_LEGEND_JS)["hidden"] == 0

    # the ✎ icon next to the legend title opens the editor
    icon = page.locator(".kabal-one-plot .kabal-legend-edit").first
    expect(icon).to_be_visible(timeout=5000)
    ib = icon.bounding_box()
    lb = page.evaluate("""() => {
      const deep = (root, out) => { const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); let n = w.currentNode;
        while (n) { if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n); if (n.shadowRoot) deep(n.shadowRoot, out); n = w.nextNode(); }
        return out; };
      const gd = deep(document, []).filter((g) => g.getBoundingClientRect().width > 0).pop();
      const r = gd.querySelector('.legend .bg').getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height };
    }""")
    assert ib and lb["x"] - 30 <= ib["x"] <= lb["x"] + lb["width"] + 30 and lb["y"] - 30 <= ib["y"] <= lb["y"] + 30, (ib, lb)
    page.screenshot(path=str(ARTIFACTS / "review1114_legend_icon.png"))
    icon.click()
    visual_wait.idle(page, start_timeout_ms=500)
    expect(sheet).to_be_visible(timeout=5000)
    rows = page.locator(".kabal-drawer-sheet-series .kabal-series-row")
    assert rows.count() == 2  # two experiments, one current each: one row each (not one per cycle)
    groups = page.locator(".kabal-drawer-sheet-series .kabal-series-group")
    assert groups.count() == 2 and "B21 · ZQ6" in groups.nth(0).inner_text()
    shade = page.locator(".kabal-drawer-sheet-series .kabal-series-shade input").first
    expect(shade).to_be_checked()  # two cycles per series: shaded by default
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "review1114_series_editor.png"))

    # Shade cycles off: both cycles of a series in the same (base) colour
    colours_js = """() => {
      const deep = (root, out) => { const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); let n = w.currentNode;
        while (n) { if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n); if (n.shadowRoot) deep(n.shadowRoot, out); n = w.nextNode(); }
        return out; };
      const gd = deep(document, []).filter((g) => g.getBoundingClientRect().width > 0).pop();
      const out = {}; gd.data.filter((t) => t.meta && t.meta.kabal_cycle).forEach((t) => {
        (out[t.meta.kabal_key] = out[t.meta.kabal_key] || []).push(String(t.line.color).toLowerCase()); });
      return Object.values(out).map((cs) => new Set(cs).size);
    }"""
    assert max(page.evaluate(colours_js)) >= 2  # shaded: two colours in a series
    shade.uncheck()
    visual_wait.idle(page, start_timeout_ms=500)
    page.wait_for_timeout(300)
    assert page.evaluate(colours_js) == [1, 1]
    page.screenshot(path=str(ARTIFACTS / "review1114_shade_off.png"))
    shade.check()
    visual_wait.idle(page, start_timeout_ms=500)

    # a line style chosen in the editor redraws the plot (the other series keeps its own)
    page.locator(".kabal-drawer-sheet-series .kabal-series-row .kabal-series-line select").first.select_option("Dot")
    visual_wait.idle(page, start_timeout_ms=500)
    dashes = page.evaluate("""() => {
      const deep = (root, out) => { const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); let n = w.currentNode;
        while (n) { if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n); if (n.shadowRoot) deep(n.shadowRoot, out); n = w.nextNode(); }
        return out; };
      const gd = deep(document, []).filter((g) => g.getBoundingClientRect().width > 0).pop();
      return gd.data.filter((t) => t.meta && t.meta.kabal_cycle).map((t) => [t.meta.kabal_key, t.line.dash]);
    }""")
    keys = {k for k, _d in dashes}
    assert len(keys) == 2
    dotted = {k for k, d in dashes if d == "dot"}
    assert len(dotted) == 1, dashes

    # Close; "Series…" in Plot Options opens it again
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden(timeout=5000)
    btn = page.locator(".kabal-series-btn button").first
    if not btn.is_visible():  # Plot Options is folded: open it
        page.locator(".kabal-sec-options .kabal-xrd-section-toggle button").first.click()
        visual_wait.idle(page, start_timeout_ms=300)
    btn.scroll_into_view_if_needed()
    page.screenshot(path=str(ARTIFACTS / "review1114_series_button.png"))
    btn.click()
    visual_wait.idle(page, start_timeout_ms=500)
    expect(sheet).to_be_visible(timeout=5000)
