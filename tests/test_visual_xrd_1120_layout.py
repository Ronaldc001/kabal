"""2026-11-20 at 1280 px: the XRD Compare side panel has no overlapping sections in any view (Identify peaks on, references added,
"vs state of charge" included). Every claim is measured in the browser (bounding boxes of the side panel's sections and of their
children); screenshots go to ``test-artifacts/xrd1120_layout_*.png`` and the measures to ``xrd1120_layout_values.txt``."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import json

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

#: every section of the XRD side panel (visible ones), each child of its body, and whether a title is cut
OVERLAPS_JS = """box => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  // Panel puts every component in its own shadow root: walk the light and the shadow trees
  const deep = (root, cls) => { const got = []; const walk = n => { for (const c of (n.children || [])) {
      if (c.classList && c.classList.contains(cls)) got.push(c); if (c.shadowRoot) walk(c.shadowRoot); walk(c); } };
    if (root.shadowRoot) walk(root.shadowRoot); walk(root); return got; };
  const up = n => n.parentNode || n.host || null;
  const inside = (a, b) => { for (let n = b; n; n = up(n)) if (n === a) return true; return false; };
  const secs = deep(box, 'kabal-xrd-section').filter(vis);
  const out = {sections: [], overlaps: [], outside: [], cut_titles: []};
  const rects = secs.map(s => { const r = s.getBoundingClientRect();
    const btn = deep(s, 'bk-btn')[0];
    return {title: btn ? btn.textContent.trim() : '?', top: r.top, bottom: r.bottom, el: s, btn}; });
  rects.sort((a, b) => a.top - b.top);
  for (const r of rects) out.sections.push([r.title, Math.round(r.top), Math.round(r.bottom)]);
  for (let i = 0; i < rects.length; i++) for (let j = i + 1; j < rects.length; j++) {
    const a = rects[i], b = rects[j];
    if (inside(a.el, b.el) || inside(b.el, a.el)) continue;
    if (a.bottom > b.top + 1 && b.bottom > a.top + 1) out.overlaps.push([a.title, b.title, Math.round(a.bottom - b.top)]);
  }
  for (const r of rects) {
    const body = deep(r.el, 'kabal-xrd-section-body')[0];
    if (!body || !vis(body)) continue;
    const kids = [...(body.shadowRoot ? body.shadowRoot.children : body.children)].filter(c => c.tagName !== 'STYLE' && c.tagName !== 'LINK' && vis(c));
    for (const c of kids) {
      const cr = c.getBoundingClientRect();
      if (cr.bottom > r.bottom + 1 || cr.top < r.top - 1) out.outside.push([r.title, (c.className || '').toString().slice(0, 60), Math.round(cr.bottom - r.bottom)]);
    }
    const kr = kids.map(c => c.getBoundingClientRect()).sort((p, q) => p.top - q.top);
    for (let i = 0; i + 1 < kr.length; i++) if (kr[i].bottom > kr[i + 1].top + 1) out.overlaps.push([r.title, 'children', Math.round(kr[i].bottom - kr[i + 1].top)]);
    if (r.btn && r.btn.scrollWidth > r.btn.clientWidth + 1) out.cut_titles.push(r.title);
  }
  return out;
}"""


def _choose_view(page: Page, label: str) -> None:
    page.locator(".kabal-xrd-view-select select").first.select_option(label=label)
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    visual_wait.idle(page)


def _measure(page: Page) -> dict:
    return page.locator(".kabal-xrd-compare-controls").first.evaluate(OVERLAPS_JS)


def _add_peak_lists(page: Page, tmp_path) -> None:
    files = []
    for name, body in (("Si_1120lay.csv", "d,I\n3.1356,100\n1.9201,55\n1.6375,30\n"), ("Other_1120lay.csv", "d,I\n4.05,100\n2.61,60\n1.71,40\n")):
        p = tmp_path / name
        p.write_text(body, encoding="ascii")
        files.append(str(p))
    page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first.set_input_files(files)
    page.wait_for_timeout(1500)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    visual_wait.idle(page)
    for name in ("Si_1120lay", "Other_1120lay"):
        page.get_by_text(name, exact=False).locator("visible=true").first.click()
        visual_wait.idle(page)


def _to_compare(page: Page, server: str) -> None:
    _open_app(page, server, (1280, 900))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "BBB1")
    visual_wait.open_plot_card(page)
    page.wait_for_selector(".kabal-xrd-view-select select", timeout=10000)


def _check_views(page: Page, views: list[str], out_name: str, shots: dict[str, str]) -> list:
    bad = []
    with (ARTIFACTS / out_name).open("w", encoding="utf-8", newline="\n") as fh:
        for view in views:
            _choose_view(page, view)
            got = _measure(page)
            fh.write(f"{view}: {json.dumps(got, ensure_ascii=False)}\n")
            fh.flush()
            if got["overlaps"] or got["outside"] or got["cut_titles"]:
                bad.append((view, got["overlaps"], got["outside"], got["cut_titles"]))
            if view in shots:
                page.locator(".kabal-xrd-compare-controls").first.screenshot(path=str(ARTIFACTS / f"xrd1120_layout_{shots[view]}_panel.png"))
                page.screenshot(path=str(ARTIFACTS / f"xrd1120_layout_{shots[view]}_page_1280.png"))
    return bad


def _identify_on(page: Page, server: str, tmp_path) -> None:
    _to_compare(page, server)
    _choose_view(page, "vs state of charge")
    _add_peak_lists(page, tmp_path)
    toggle = page.locator(".kabal-xrd-id-toggle input").first
    toggle.scroll_into_view_if_needed()
    toggle.check()
    visual_wait.idle(page)
    page.wait_for_timeout(800)
    visual_wait.idle(page)


def test_visual_no_overlap_with_identify_peaks(page: Page, ux_server: str, tmp_path) -> None:
    """"vs state of charge" and the cascade with two references ticked and Identify peaks on (the reported overlap)."""
    _identify_on(page, ux_server, tmp_path)
    bad = _check_views(page, ["vs state of charge", "Cascade"], "xrd1120_layout_values_identify.txt", {"vs state of charge": "soc"})
    assert not bad, bad


def test_visual_identify_results_under_the_plot(page: Page, ux_server: str, tmp_path) -> None:
    """Part 2: the results are a full-width card under the plot, not in the side panel."""
    _identify_on(page, ux_server, tmp_path)
    # round 1128: the results are the identify cards under the plot (Phases card, peaks line and table, Settings ⚙)
    card = page.locator(".kabal-xrd-cmp-below").first
    card.scroll_into_view_if_needed()
    visual_wait.idle(page)
    plot = page.locator(".kabal-one-plot-card").first.bounding_box()
    res = card.bounding_box()
    side = page.locator(".kabal-xrd-compare-controls").first.bounding_box()
    in_side = page.locator(".kabal-xrd-compare-controls .kabal-xrd-id-ranked").count()
    info = {"plot": plot, "results": res, "side": side, "ranked tables inside the side panel": in_side}
    (ARTIFACTS / "xrd1120_layout_values_results.txt").write_text(f"results under the plot: {json.dumps(info)}\n", encoding="utf-8", newline="\n")
    assert res is not None and plot is not None and side is not None, info
    assert res["y"] >= plot["y"] + plot["height"] - 1, info  # below the plot card
    assert abs(res["x"] - plot["x"]) <= 3 and abs(res["width"] - plot["width"]) <= 3, info  # as wide as the plot card (borders differ)
    assert res["x"] >= side["x"] + side["width"], info  # right of the side panel
    assert in_side == 0, info
    assert page.locator(".kabal-xrd-cmp-below .kabal-xrd-peaks-table").count() == 1  # round 1128: the peaks table (closed by default)
    card.screenshot(path=str(ARTIFACTS / "xrd1120_identify_results_below.png"))
    page.screenshot(path=str(ARTIFACTS / "xrd1120_identify_results_page_1280.png"))


def test_visual_soc_section_help_and_linked_note(page: Page, ux_server: str) -> None:
    """Part 3: the help line and the note under "Voltage profile of experiment" (the BBB scans are linked to an experiment without
    cycling data, so the note says no scan is linked to a cycling experiment)."""
    _to_compare(page, ux_server)
    _choose_view(page, "vs state of charge")
    sec = page.locator(".kabal-xrd-cmp-sec-soc").first
    sec.scroll_into_view_if_needed()
    help_loc = sec.get_by_text("Draw the voltage profile of a cycling experiment next to the patterns", exact=False)
    text = help_loc.first.inner_text() if help_loc.count() else ""
    note = page.locator(".kabal-xrd-prof-msg").first.inner_text()
    (ARTIFACTS / "xrd1120_layout_values_soc.txt").write_text(f"help: {text!r}\nnote: {note!r}\n", encoding="utf-8", newline="\n")
    assert help_loc.count() == 1 and help_loc.first.is_visible(), text
    assert "None of the scans is linked to a cycling experiment" in note
    got = _measure(page)
    assert not got["overlaps"] and not got["outside"] and not got["cut_titles"], got
    sec.screenshot(path=str(ARTIFACTS / "xrd1120_soc_section.png"))


@pytest.mark.parametrize("view", ["Overlay", "Heatmap vs potential", "Difference", "Phase evolution", "Peak windows"])
def test_visual_no_overlap_in_the_other_views(page: Page, ux_server: str, view: str) -> None:
    """One view per test: each run must stay under the 60-s limit."""
    _to_compare(page, ux_server)
    offered = page.locator(".kabal-xrd-view-select select").first.evaluate("s => [...s.options].map(o => o.textContent)")
    assert view in offered, offered
    bad = _check_views(page, [view], f"xrd1120_layout_values_{view.split()[0].lower()}.txt", {})
    assert not bad, bad
