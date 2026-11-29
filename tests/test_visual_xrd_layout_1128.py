"""Visual (round 1128 xrd-ux, part 1): the XRD Compare cascade at 1280 px wide with two reference phases and Identify peaks on.

Checks: the toolbar (View, Window) is attached to the top of the plot card with nothing between it and the plot; under the plot come the
Phases card, the peaks line (table closed) and Settings ⚙ (closed), in that order; one Phases row per phase with a status pill and an eye
toggle; the table opens with one row per observed peak, its filter chips and right-aligned numbers; no horizontal scroll at 1280 px.

Screenshots (``test-artifacts/``): ``xrd1128_<prefix>_identify.png`` (table closed, settings closed), ``xrd1128_<prefix>_table_open.png``;
measured boxes in ``xrd1128_layout_values.txt``. The viewport is 1280 × 1800 so the plot and everything under it fit in one image (the
plots region scrolls by itself at a normal height)."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import json
import os

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_1119 import _to_compare_xrd
from tests.test_visual_xrd_ux import ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]
PREFIX = os.environ.get("KABAL_SHOT_PREFIX", "after")

#: the boxes of the plots region's visible children and of the parts of the block under the plot
_BOXES_JS = """() => {
  const deep = (root, sel, out) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    for (let n = w.currentNode; n; n = w.nextNode()) {
      if (n.matches && n.matches(sel)) out.push(n);
      if (n.shadowRoot) deep(n.shadowRoot, sel, out);
    }
    return out;
  };
  const box = el => { if (!el) return null; const r = el.getBoundingClientRect(); return r.width || r.height ? {x: r.x, y: r.y, w: r.width, h: r.height} : null; };
  const one = sel => box(deep(document, sel, [])[0] || null);
  // what sits between the plot card and the block under it: the visible siblings up the chain from the block (diagnostic)
  const kids = [];
  let el = deep(document, '.kabal-xrd-cmp-below', [])[0];
  for (let up = 0; el && up < 4; up++) {
    const parent = el.parentElement || (el.getRootNode && el.getRootNode().host) || null;
    if (!parent) break;
    const scope = parent.shadowRoot || parent;
    [...scope.children].forEach(k => { const b = box(k); if (b && b.h > 0) kids.push([up, k.tagName, String(k.className).slice(0, 50), Math.round(b.y), Math.round(b.h)]); });
    el = parent;
  }
  return {
    toolbar: one('.kabal-xrd-cmp-toolbar'), card: one('.kabal-one-plot-card'), wrapper: one('.kabal-one-plot-wrapper'), plot: one('.kabal-one-plot .js-plotly-plot'),
    phases: one('.kabal-xrd-phases-card'), peaks: one('.kabal-xrd-peaks-card'), settings: one('.kabal-xrd-settings-card'),
    settings_body: one('.kabal-xrd-settings-body'), table: one('.kabal-xrd-peaks-body'), below: one('.kabal-xrd-cmp-below'),
    rows: deep(document, '.kabal-xrd-phase-row', []).filter(e => box(e)).length,
    eyes: deep(document, '.kabal-xrd-eye', []).filter(e => box(e)).length,
    pills: deep(document, '.kabal-xrd-phase-status', []).map(e => e.textContent.trim()),
    scroll: [document.documentElement.scrollWidth, window.innerWidth],
    over: deep(document, '.kabal-xrd-cmp-below, .kabal-xrd-phases-card, .kabal-xrd-peaks-card', []).map(e => [e.scrollWidth, e.clientWidth]),
    region_kids: kids,
    container_kids: (() => { const c = deep(document, '.kabal-one-plot-container', [])[0]; if (!c) return [];
      const s = c.shadowRoot || c; return [...s.children].filter(k => k.tagName === 'DIV').map(k => [k.tagName, String(k.className).slice(0, 50), box(k)]); })(),
    container_style: (() => { const c = deep(document, '.kabal-one-plot-container', [])[0]; if (!c) return null; const cs = getComputedStyle(c);
      return [c.getAttribute('style'), cs.height, cs.minHeight, cs.flex, cs.display, cs.justifyContent, c.parentElement ? getComputedStyle(c.parentElement).display : null]; })(),
  };
}"""

_TABLE_JS = """() => {
  const deep = (root, sel, out) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    for (let n = w.currentNode; n; n = w.nextNode()) {
      if (n.matches && n.matches(sel)) out.push(n);
      if (n.shadowRoot) deep(n.shadowRoot, sel, out);
    }
    return out;
  };
  const t = deep(document, '.kx', [])[0];
  if (!t) return null;
  const rows = [...t.querySelectorAll('.kx-r')].filter(r => r.getBoundingClientRect().height > 0);
  const num = t.querySelector('.kx-r .kx-num');
  const cs = num ? getComputedStyle(num) : null;
  const row = rows[0] ? rows[0].getBoundingClientRect().height : 0;
  return {rows: rows.length, chips: [...t.querySelectorAll('.kx-chip')].map(c => c.textContent.trim()),
          align: cs ? cs.textAlign : null, style: cs ? cs.fontStyle : null, size: cs ? cs.fontSize : null, row_h: row,
          status: rows.map(r => r.querySelector('.kx-st').textContent.trim()), sw: t.scrollWidth, cw: t.clientWidth};
}"""


def _identify_two_phases(page: Page, server: str, tmp_path) -> None:
    _to_compare_xrd(page, server, "Cascade")
    files = []
    for name, body in (("Alpha_1128.csv", "d,I\n3.1356,100\n1.6375,30\n"), ("Beta_1128.csv", "d,I\n1.9201,100\n4.05,40\n")):
        p = tmp_path / name
        p.write_text(body, encoding="ascii")
        files.append(str(p))
    page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first.set_input_files(files)
    page.wait_for_timeout(1500)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    visual_wait.idle(page)
    for name in ("Alpha_1128", "Beta_1128"):
        page.get_by_text(name, exact=False).locator("visible=true").first.click()
        visual_wait.idle(page)
    toggle = page.locator(".kabal-xrd-id-toggle input").first
    toggle.scroll_into_view_if_needed()
    toggle.check()
    visual_wait.idle(page)
    page.wait_for_timeout(800)
    visual_wait.idle(page)


def test_visual_compare_layout(page: Page, ux_server: str, tmp_path) -> None:
    _identify_two_phases(page, ux_server, tmp_path)
    page.set_viewport_size({"width": 1280, "height": 1800})
    page.wait_for_timeout(800)
    visual_wait.idle(page)
    page.mouse.move(5, 5)
    page.screenshot(path=str(ARTIFACTS / f"xrd1128_{PREFIX}_identify.png"))
    got = page.evaluate(_BOXES_JS)
    lines = [f"closed: {json.dumps(got)}"]
    try:
        tb, wrapper, card = got["toolbar"], got["wrapper"], got["card"]
        assert tb and wrapper and card, got
        # the toolbar is inside the plot card, at its top, and the plot follows it with nothing between (8 px of margin)
        assert card["y"] <= tb["y"] and tb["y"] + tb["h"] <= wrapper["y"] <= tb["y"] + tb["h"] + 9, got
        # under the plot: Phases, then the peaks line, then Settings; the table and the settings closed
        assert got["phases"]["y"] >= card["y"] + card["h"] - 1, got
        assert got["phases"]["y"] < got["peaks"]["y"] < got["settings"]["y"], got
        assert got["settings_body"] is None and got["table"] is None, got
        assert got["rows"] == 2 and got["eyes"] == 2 and all(p in ("Present", "Possible", "Not found") for p in got["pills"]), got
        assert got["scroll"][0] <= got["scroll"][1] + 1, got  # no horizontal page scroll at 1280 px
        assert all(sw <= cw + 1 for sw, cw in got["over"]), got
        opener = page.locator(".kabal-xrd-peaks-toggle button").first
        opener.click()
        visual_wait.idle(page)
        page.wait_for_timeout(500)
        page.mouse.move(5, 5)
        page.screenshot(path=str(ARTIFACTS / f"xrd1128_{PREFIX}_table_open.png"))
        table = page.evaluate(_TABLE_JS)
        lines.append(f"table: {json.dumps(table)}")
        assert table and table["rows"] >= 2, table
        assert [c.split()[0] for c in table["chips"]] == ["All", "Unexplained", "Overlap"], table
        assert table["align"] == "right" and table["style"] == "normal" and table["size"] == "14px", table
        assert 31 <= table["row_h"] <= 34, table  # one row height
        assert table["sw"] <= table["cw"] + 1, table  # no horizontal scroll inside the table
        assert "Hide table" in opener.inner_text()
        # the filter chip "Unexplained" keeps only the unexplained rows (pure CSS)
        page.locator(".kx-chip").filter(has_text="Unexplained").first.click()
        page.wait_for_timeout(200)
        filt = page.evaluate(_TABLE_JS)
        lines.append(f"unexplained only: {json.dumps(filt)}")
        assert all(s == "unexplained" for s in filt["status"]), filt
        # "+ Add phase" brings the side panel's Reference phases section (open) into view, at a normal window height
        page.set_viewport_size({"width": 1280, "height": 900})
        side = page.locator(".kabal-xrd-compare-controls").first
        side.evaluate("e => { for (let n = e; n; n = n.parentElement || (n.getRootNode && n.getRootNode().host)) { if (n.scrollHeight > n.clientHeight + 4) { n.scrollTop = 0; } } }")
        page.locator(".kabal-xrd-add-phase button").first.click()
        page.wait_for_timeout(1200)
        sec = page.locator(".kabal-xrd-cmp-sec-refs").first.bounding_box()
        lines.append(f"after + Add phase: refs section {sec}")
        assert sec is not None and sec["y"] < 900 and sec["y"] + 40 > 0, sec  # its top is on screen
        assert page.locator(".kabal-xrd-cmp-ref-search input").first.is_visible()
    finally:
        (ARTIFACTS / "xrd1128_layout_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


_WS_JS = """() => {
  const deep = (root, sel, out) => {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
    for (let n = w.currentNode; n; n = w.nextNode()) {
      if (n.matches && n.matches(sel)) out.push(n);
      if (n.shadowRoot) deep(n.shadowRoot, sel, out);
    }
    return out;
  };
  const box = el => { if (!el) return null; const r = el.getBoundingClientRect(); return r.width || r.height ? {x: r.x, y: r.y, w: r.width, h: r.height} : null; };
  const vis = sel => deep(document, sel, []).map(box).filter(b => b);
  const main = deep(document, '.kabal-xrd-ws-main', [])[0];
  const plots = vis('.js-plotly-plot').sort((a, b) => b.w * b.h - a.w * a.h);  // the workspace's plot is the largest one drawn
  return {toolbar: vis('.kabal-xrd-toolbar')[0] || null, status: vis('.kabal-xrd-status-line')[0] || null,
          plot: plots[0] || null, phases: vis('.kabal-xrd-ws-id-phases-card')[0] || null,
          peaks: vis('.kabal-xrd-peaks-card')[0] || null, settings: vis('.kabal-xrd-settings-card')[0] || null,
          settings_open: vis('.kabal-xrd-settings-body').length, library: vis('.kabal-xrd-sec-refs')[0] || null,
          main: main ? [main.scrollWidth, main.clientWidth] : null, pills: deep(document, '.kabal-xrd-phase-status', []).map(e => e.textContent.trim())};
}"""


def test_visual_workspace_phases_tab_layout(page: Page, ux_server: str, tmp_path) -> None:
    """The XRD workspace (Experiment view), Phases tab: the toolbar right above the plot, then Phases, peaks, Settings ⚙ (closed),
    the reference library last. Screenshot ``xrd1128_<prefix>_workspace_phases.png``."""
    from tests.test_visual_xrd import _open_app
    from tests.test_visual_xrd_ux import _open_row, _wait_count

    _open_app(page, ux_server, (1280, 900))
    _open_row(page, "BBB1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-tabs").get_by_text("Phases", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    p = tmp_path / "SiWs_1128.csv"
    p.write_text("d,I\n3.1356,100\n1.9201,55\n1.6375,30\n", encoding="ascii")
    page.locator(".kabal-xrd-ref-file input[type=file]").first.set_input_files([str(p)])
    page.wait_for_timeout(1500)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-ref-add button").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xrd-sec-refs").get_by_text("SiWs_1128", exact=False).locator("visible=true").first.click()
    visual_wait.idle(page)
    toggle = page.locator(".kabal-xrd-ws-id-toggle input").first
    toggle.scroll_into_view_if_needed()
    toggle.check()
    visual_wait.idle(page)
    page.wait_for_timeout(800)
    page.set_viewport_size({"width": 1280, "height": 1800})
    page.wait_for_timeout(800)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-workspace .js-plotly-plot").first.scroll_into_view_if_needed()
    page.mouse.move(5, 5)
    page.screenshot(path=str(ARTIFACTS / f"xrd1128_{PREFIX}_workspace_phases.png"))
    got = page.evaluate(_WS_JS)
    (ARTIFACTS / "xrd1128_workspace_values.txt").write_text(json.dumps(got) + "\n", encoding="utf-8", newline="\n")
    tb, plot = got["toolbar"], got["plot"]
    assert tb and plot and got["status"], got
    assert got["status"]["y"] < tb["y"], got  # the status line is above the toolbar ...
    assert tb["y"] + tb["h"] <= plot["y"] <= tb["y"] + tb["h"] + 24, got  # ... and nothing sits between the toolbar and the plot
    assert plot["y"] + plot["h"] <= got["phases"]["y"] < got["peaks"]["y"] < got["settings"]["y"] < got["library"]["y"], got
    assert got["settings_open"] == 0 and got["pills"] == ["Present"], got
    assert got["main"][0] <= got["main"][1] + 1, got  # no horizontal scroll at 1280 px
