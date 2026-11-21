"""2026-11-21 at 1280 px: "✎ Edit legend" under the legend of every plot shown, in EIS (Nyquist, Bode, DRT; card, Analyze workspace,
Compare), XPS (Experiment card) and XRD (Compare, with the semi-quantification plot); a name renamed in edit mode is stored in that
plot's look, and a normal click toggles the curve again after Done.

Every plot with a visible legend is listed with whether its toggle is displayed (read from the DOM); the lists go to
``test-artifacts/x1121_p3_<part>.txt``, screenshots to ``x1121_p3_<part>.png``."""

# ruff: noqa: F811  (server fixtures imported from other visual test files)

from __future__ import annotations

import json
import time
from collections.abc import Callable

import pytest
from playwright.sync_api import Page

from kabal.ui import app_style
from tests import visual_wait
from tests.test_visual_drt import (  # noqa: F401
    _compute_drt,
    _open_compare_with_all_experiments,
    _open_experiment,
    _open_ws,
    _tab,
    _wait_idle,
    drt_server,
)
from tests.test_visual_xps import _open_xps_row, _step, _until
from tests.test_visual_xps_guide import FILE_149, _calibrate_c1s, guide_server  # noqa: F401
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_1120_semiquant import real_server  # noqa: F401

pytestmark = [pytest.mark.visual]

#: every visible Plotly plot with a visible legend box: its pane class and whether its "✎ Edit legend" toggle is displayed
AUDIT_JS = """() => {
  const deep = (root, out) => { const w = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT); let n = w.currentNode;
    while (n) { if (n.classList && n.classList.contains('js-plotly-plot')) out.push(n); if (n.shadowRoot) deep(n.shadowRoot, out); n = w.nextNode(); }
    return out; };
  const pane = el => { let n = el; while (n) { if (n.classList) for (const c of n.classList) if (/^kabal-sp-\\d+$/.test(c)) return c;
    n = n.parentNode || n.host; } return null; };
  return deep(document, []).map(gd => {
    const g = gd.getBoundingClientRect(); const bg = gd.querySelector('.legend .bg'); const b = bg ? bg.getBoundingClientRect() : null;
    const btn = gd.querySelector(':scope > .kabal-legend-mode');
    return {pane: pane(gd), visible: g.width > 0 && g.height > 0, legend: !!(b && b.width > 0 && b.height > 0),
            toggle: !!(btn && btn.style.display !== 'none'), label: btn ? btn.textContent : null,
            names: [...gd.querySelectorAll('.legend .legendtext')].slice(0, 4).map(t => t.textContent)};
  }).filter(p => p.visible && p.legend);
}"""


def _audit(page: Page, part: str, lines: list[str]) -> list[dict]:
    visual_wait.idle(page)
    page.wait_for_timeout(900)  # the bridge places the toggles every 400 ms
    plots = page.evaluate(AUDIT_JS)
    lines.append(f"{part}: {json.dumps(plots, ensure_ascii=False)}")
    (ARTIFACTS / f"x1121_p3_{part.split(' ')[0]}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert plots, f"{part}: no plot with a legend"
    assert all(p["toggle"] for p in plots), f"{part}: a legend without its ✎ Edit legend toggle: {plots}"
    return plots


def _wait(cond: Callable[[], bool], page: Page, timeout_s: float = 10.0) -> bool:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if cond():
            return True
        page.wait_for_timeout(100)
    return bool(cond())


#: 2026-11-21 (second round): the "✓ Done" / "✎ Edit legend" button never covers an axis title, a tick label or an annotation
TOGGLE_OVERLAPS_JS = """(host) => {
  const deep = (root, sel, out) => { root.querySelectorAll(sel).forEach((n) => out.push(n));
    root.querySelectorAll('*').forEach((n) => { if (n.shadowRoot) deep(n.shadowRoot, sel, out); }); return out; };
  const plot = deep(host, '.js-plotly-plot', [])[0] || (host.shadowRoot && deep(host.shadowRoot, '.js-plotly-plot', [])[0]);
  const btn = plot && plot.querySelector(':scope > .kabal-legend-mode');
  if (!btn) return {error: 'no toggle'};
  const b = btn.getBoundingClientRect();
  const hits = [];
  for (const el of plot.querySelectorAll('.g-xtitle, .g-ytitle, .xtick text, .ytick text, .annotation')) {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && !(b.right <= r.left || b.left >= r.right || b.bottom <= r.top || b.top >= r.bottom))
      hits.push({cls: el.getAttribute('class'), text: (el.textContent || '').slice(0, 40)});
  }
  return {label: btn.textContent, rect: [b.left, b.top, b.width, b.height], hits};
}"""


def _rename_first_entry(page: Page, scope: str, new: str, stored: Callable[[], dict]) -> None:
    """Edit mode on the plot in ``scope``, rename its first legend entry, check the look, Done."""
    toggle = page.locator(f"{scope} .kabal-legend-mode").first
    toggle.click()
    assert _wait(lambda: "Done" in (toggle.text_content() or ""), page)
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    page.locator(f"{scope} .legend .legendtext").first.click()
    page.locator(".plugin-editable.editable").first.wait_for(state="visible", timeout=5000)
    page.keyboard.press("Control+A")
    page.keyboard.type(new)
    page.mouse.click(3, 3)
    assert _wait(lambda: new in stored().values(), page), stored()
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    assert new in [(t.text_content() or "").strip() for t in page.locator(f"{scope} .legend .legendtext").all()]


def test_visual_edit_legend_on_eis_card_workspace_and_drt(page: Page, drt_server: str) -> None:
    app_style.clear_view_looks()
    lines: list[str] = []
    page.set_viewport_size({"width": 1280, "height": 900})
    _open_experiment(page, drt_server)
    _audit(page, "eis card (Nyquist)", lines)
    _rename_first_entry(page, ".kabal-eis-card", "Nyquist renamed", lambda: app_style.view_look("experiment", "nyquist").legends)
    page.locator(".kabal-eis-card").first.screenshot(path=str(ARTIFACTS / "x1121_p3_eis_card.png"))
    page.locator(".kabal-eis-card .kabal-legend-mode").first.click()  # Done
    _open_ws(page)
    _audit(page, "eis workspace Nyquist", lines)
    _tab(page, "Bode")
    _audit(page, "eis workspace Bode", lines)
    page.screenshot(path=str(ARTIFACTS / "x1121_p3_eis_bode.png"))
    _tab(page, "DRT")
    _compute_drt(page)
    _audit(page, "eis workspace DRT", lines)
    page.screenshot(path=str(ARTIFACTS / "x1121_p3_eis_drt.png"))


def test_visual_edit_legend_in_compare_eis_and_drt(page: Page, drt_server: str) -> None:
    lines: list[str] = []
    page.set_viewport_size({"width": 1280, "height": 900})
    _open_compare_with_all_experiments(page, drt_server)
    for label in ("Nyquist", "Bode"):
        visual_wait.open_plot_card(page)  # it folds after a choice
        page.locator(".kabal-compare-plot-buttons button", has_text=label).first.click()
        _wait_idle(page)
        _audit(page, f"compare {label}", lines)
    page.screenshot(path=str(ARTIFACTS / "x1121_p3_compare_bode.png"))


@pytest.mark.skipif(not FILE_149.exists(), reason="user XPS files not present")
def test_visual_edit_legend_on_the_xps_card(page: Page, guide_server: str) -> None:
    app_style.clear_view_looks()
    lines: list[str] = []
    _open_xps_row(page, guide_server, "B25_prist_01", (1280, 900))
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click()
    visual_wait.idle(page)
    _calibrate_c1s(page)
    _step(page, "③ Fit").click()
    _until(page, lambda: "now" in (_step(page, "③ Fit").get_attribute("class") or ""))
    page.locator(".kabal-xps-fit-detect .bk-btn").first.click()  # a fit: components in the legend
    visual_wait.idle(page)
    _until(page, lambda: "✓ Fitted" in _deep_text(page, ".kabal-xps-step-status"), tries=150)
    page.locator(".kabal-xps-card-plot").first.scroll_into_view_if_needed()
    _audit(page, "xps card", lines)
    _rename_first_entry(page, ".kabal-xps-card", "S 2p measured", lambda: app_style.view_look("experiment", "xps_region").legends)
    page.locator(".kabal-xps-card-plot").first.screenshot(path=str(ARTIFACTS / "x1121_p3_xps_card.png"))


def test_visual_edit_legend_on_the_xrd_semiquant_plot(page: Page, real_server: str) -> None:
    """XRD Compare ▸ vs state of charge on the user's patterns (skipped without them): the semi-quantification plot gets the toggle."""
    from tests.test_visual_xrd_1120_semiquant import DATA, SCANS, _setup_real

    if not all((DATA / f).exists() for f, *_r in SCANS.values()):
        pytest.skip("the user's local XRD files are not here")
    app_style.clear_view_looks()
    lines: list[str] = []
    _setup_real(page, real_server, [], standard=False)
    page.locator(".kabal-xrd-sq-plot").first.scroll_into_view_if_needed()
    plots = _audit(page, "xrd compare", lines)
    assert any("LPSCl" in " ".join(p["names"]) for p in plots), plots  # the semi-quantification legend is one of them
    _rename_first_entry(page, ".kabal-xrd-sq-plot", "LPSCl (internal std)",
                        lambda: app_style.view_look("compare", "xrd_semiquant").legends)  # fmt: skip
    page.mouse.move(3, 3)
    page.wait_for_timeout(900)  # the bridge places the button every 400 ms
    placed = page.locator(".kabal-xrd-sq-plot").first.evaluate(TOGGLE_OVERLAPS_JS)
    (ARTIFACTS / "x1121b_p7_done_button.txt").write_text(json.dumps(placed, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    assert "Done" in placed.get("label", "") and placed["hits"] == [], placed  # in edit mode, clear of the axis titles and tick labels
    page.locator(".kabal-xrd-cmp-sq").first.screenshot(path=str(ARTIFACTS / "x1121b_p7_done_button.png"))
