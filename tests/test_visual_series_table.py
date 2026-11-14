"""Visual (review of 2026-11-15) at 1280 px: the ONE series table of the Style panel's curve list and of Compare's "Series…" editor,
on the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent: 2 / 5 / 10 / 20 µA and a post-rate step)
compared with a synthetic cell, coloured "Exp. × current".

Claims come from the DOM (``test-artifacts/review1115_values.txt``) and the screenshots ``test-artifacts/review1115_style_table.png``
and ``review1115_series_editor_table.png``: no label shows markup; the currents of the rate cell go light -> dark; no experiment-level
colour bar above the groups; the swatch and the two dropdowns of every row sit in fixed columns; one help line at the top,
"Shade cycles" and "Reset this plot" at the bottom."""

from __future__ import annotations

from collections.abc import Generator
from itertools import pairwise
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui import app_style
from kabal.ui.app_style import AppStyle
from tests import visual_wait
from tests.test_style_panel import _cycling
from tests.test_visual_export_f3 import _first_plot, open_plot_options
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

DATA = Path("tests/data/rate_bcd")
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"
pytestmark = [
    pytest.mark.visual,
    pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/"),
]
SIZE = (1280, 800)
VALUES = ARTIFACTS / "review1115_values.txt"


def _log(line: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with VALUES.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_looks()
    db_file = tmp_path / "table.batdb"
    db = ProjectDatabase.create_new(db_file)
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files(sorted(p for p in DATA.iterdir() if p.is_file()), skip_format_duplicates=True)
        assert not res.failed_files, res.failed_files
        catalog.set_composition_capacities({"LFP": 170.0})
        catalog.create_experiment(experiment_id="EXP-9001", name="Cell B", batch="B22", cell_id="XCL08")
        _cycling(catalog, "EXP-9001", "D9001")
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)
        app_style.set_active_style(AppStyle(), refresh=False)
        app_style.clear_view_looks()


#: the table inside a drawer sheet, read through every shadow root: rows in order with their boxes, texts, colours and tooltips
_TABLE_JS = """(sheetCls) => {
  const deepAll = (root, pred, out) => { const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); let n = w.currentNode;
    while (n) { if (n.nodeType === 1 && pred(n)) out.push(n); if (n.shadowRoot) deepAll(n.shadowRoot, pred, out); n = w.nextNode(); }
    return out; };
  const has = (c) => (n) => n.classList && n.classList.contains(c);
  const sheet = deepAll(document, has(sheetCls), []).find((s) => s.getBoundingClientRect().width > 0);
  if (!sheet) return null;
  const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; };
  const inner = (host, sel) => deepAll(host, (n) => n.matches && n.matches(sel), [])[0];
  const items = deepAll(sheet, (n) => has('kabal-series-row')(n) || has('kabal-series-header')(n), [])
    .filter((n) => n.getBoundingClientRect().height > 0);
  const rows = items.map((n) => {
    const header = has('kabal-series-header')(n);
    const label = header ? inner(n, '.kabal-series-group') : inner(n, 'div[title]');
    const colour = inner(n, 'input[type="color"]');
    const selects = deepAll(n, (m) => m.tagName === 'SELECT', []);
    return {header, text: label ? label.textContent : '', title: label ? (label.getAttribute('title') || '') : '',
            colour: colour ? colour.value : null, swatch: box(colour), line: box(selects[0]), marker: box(selects[1]), row: box(n)};
  });
  const deepText = (el) => deepAll(el, (m) => m.childElementCount === 0 && m.tagName !== 'STYLE', []).map((m) => m.textContent.trim())
    .filter((x) => x).join(' ');
  const text = (cls) => { const el = deepAll(sheet, has(cls), []).find((e) => e.getBoundingClientRect().height > 0); return el ? deepText(el) : null; };
  const markup = deepAll(sheet, () => true, []).some((n) => /<br|&lt;br/i.test((n.childElementCount === 0 ? n.textContent : '') + (n.getAttribute ? (n.getAttribute('title') || '') : '')));
  const shade = deepAll(sheet, has('kabal-series-shade'), []).find((e) => e.getBoundingClientRect().height > 0);
  const reset = deepAll(sheet, has('kabal-series-reset-all'), []).find((e) => e.getBoundingClientRect().height > 0);
  return {rows, help: text('kabal-series-help'), markup, shade: box(shade), reset: box(reset),
          resetText: reset ? deepText(reset) : null};
}"""


def _lum(hex_colour: str) -> float:
    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _check_table(t: dict, where: str) -> None:
    assert t is not None, where
    rows = t["rows"]
    _log(f"{where}: help {t['help']!r}; markup {t['markup']}; shade {t['shade']}; reset {t['reset']}")
    for r in rows:
        _log(f"  {'H' if r['header'] else ' '} {r['text']!r} title={r['title']!r} colour={r['colour']} swatch={r['swatch']} line={r['line']} marker={r['marker']}")
    assert rows and rows[0]["header"], "a row above the first experiment header (an experiment-level colour bar)"
    assert not t["markup"], "a label or tooltip shows <br>"
    assert t["help"] and "Colour, line and marker" in t["help"]
    # fixed columns: every series row's swatch, Line and Marker at the same x and width
    series = [r for r in rows if not r["header"]]
    for col in ("swatch", "line", "marker"):
        xs = {round(r[col]["x"]) for r in series}
        ws = {round(r[col]["w"]) for r in series}
        assert max(xs) - min(xs) <= 1 and max(ws) - min(ws) <= 1, (col, xs, ws)
    assert all(abs(r["swatch"]["w"] - 20) <= 1 and abs(r["swatch"]["h"] - 20) <= 1 for r in series)
    # a header's base swatch sits right after its caret, where the series labels start; the name gets the rest of the row
    for h in (r for r in rows if r["header"] and r["swatch"]):
        assert h["swatch"]["x"] < series[0]["swatch"]["x"] and abs(h["swatch"]["w"] - 20) <= 1, h
    assert "Reset this plot" in (t["resetText"] or "")
    # the rate cell: its currents go light -> dark (post-rate excluded), all distinct
    start = next(i for i, r in enumerate(rows) if r["header"] and "PROJA" in r["title"])
    group = []
    for r in rows[start + 1 :]:
        if r["header"]:
            break
        group.append(r)
    rate = [r for r in group if "post-rate" not in r["text"]]
    assert [r["text"].split(" ·")[0] for r in rate][:4] == ["2 µA", "5 µA", "10 µA", "20 µA"], [r["text"] for r in rate]
    lum = [_lum(r["colour"]) for r in rate]
    assert all(a > b + 10 for a, b in pairwise(lum)), (lum, [r["colour"] for r in rate])
    # bottom: Shade cycles then Reset this plot, under the last row
    assert t["shade"] and t["reset"] and t["shade"]["y"] > rows[-1]["row"]["y"] and t["reset"]["y"] > t["shade"]["y"]


def test_visual_one_series_table_in_the_style_panel_and_the_series_editor(page: Page, server: str) -> None:
    VALUES.unlink(missing_ok=True)
    _open_app(page, server, SIZE)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    boxes = page.locator(".kabal-exp-row input[type='checkbox']")
    for i in range(boxes.count()):
        boxes.nth(i).check()
        visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=20000)
    open_plot_options(page)
    page.locator(".kabal-compare-color-by .bk-btn", has_text="Exp. × current").first.click()
    for _ in range(100):
        if len(_first_plot(page, ".kabal-one-plot")["groups"]) == 2:
            break
        page.wait_for_timeout(150)
    visual_wait.idle(page)

    # the Style panel's curve list
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-style-curves-btn .bk-btn").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-style-curves select").first.select_option(label="Voltage profile")
    visual_wait.idle(page)
    page.locator(".kabal-drawer-sheet-style .kabal-series-header").first.wait_for(state="attached", timeout=15000)
    page.locator(".kabal-drawer-sheet-style .kabal-series-help").first.scroll_into_view_if_needed()
    page.mouse.move(400, SIZE[1] - 5)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "review1115_style_table.png"))
    _check_table(page.evaluate(_TABLE_JS, "kabal-drawer-sheet-style"), "style panel")

    # no plot of the panel lists a label with markup (the long name wraps with <br> in the legends), in either colour mode
    plot_select = page.locator(".kabal-style-curves select").first
    for label in [o.strip() for o in plot_select.locator("option").all_text_contents()]:
        plot_select.select_option(label=label)
        visual_wait.idle(page)
        page.wait_for_timeout(200)
        t = page.evaluate(_TABLE_JS, "kabal-drawer-sheet-style")
        _log(f"style panel, {label}: {len(t['rows'])} rows, markup {t['markup']}, labels {[r['text'] for r in t['rows']]}")
        assert not t["markup"], label

    # the same table in the Series… editor
    page.keyboard.press("Escape")
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="hidden", timeout=10000)
    btn = page.locator(".kabal-series-btn button").first
    btn.scroll_into_view_if_needed()
    btn.click()
    visual_wait.idle(page, start_timeout_ms=500)
    page.locator(".kabal-drawer-sheet-series .kabal-series-header").first.wait_for(state="visible", timeout=10000)
    page.mouse.move(400, SIZE[1] - 5)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "review1115_series_editor_table.png"))
    _check_table(page.evaluate(_TABLE_JS, "kabal-drawer-sheet-series"), "series editor")

    # Colour by Experiment: the rate cell is one experiment with several currents; still no markup in any label
    page.keyboard.press("Escape")
    page.locator(".kabal-drawer-sheet-series").first.wait_for(state="hidden", timeout=10000)
    open_plot_options(page)
    page.locator(".kabal-compare-color-by .bk-btn", has_text="Experiment").first.click()
    visual_wait.idle(page)
    btn.click()
    visual_wait.idle(page, start_timeout_ms=500)
    page.locator(".kabal-drawer-sheet-series .kabal-series-header").first.wait_for(state="visible", timeout=10000)
    t = page.evaluate(_TABLE_JS, "kabal-drawer-sheet-series")
    _log(f"series editor, colour by experiment: labels {[r['text'] for r in t['rows']]}, titles {[r['title'] for r in t['rows']]}")
    assert not t["markup"] and t["rows"][0]["header"]
