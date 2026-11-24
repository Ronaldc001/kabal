"""Round 1122g in the running app at 1280 px: the step ③ redesign on the synthetic mixed O 1s + V 2p window of
``tests/test_xps_mixed_regions.py`` (library energies = the synthetic peaks' calibrated positions, source "synthetic").

Screenshots (``test-artifacts/``): the full step ③ (``xps_1122g_step3.png``), the details card (``xps_1122g_details.png``), the
Templates card (``xps_1122g_templates.png``), the "Chemical states to seed" popover open (``xps_1122g_state_picker_open.png``) and
the colour editing in "✎ Edit legend" mode (``xps_1122g_colors.png``). Also checked in the browser: Fit is the one 40 px primary button
of the toolbar, nothing passes the right edge of step ③, the row's trash icon removes a component and the 5-s Undo brings it back,
"Next: ④ Quantify →" sits at the bottom right under the plot. Claims come from the DOM and the Plotly figure read in the browser.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xps_1122c import OVERFLOW_JS, _to_fit
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _plot_info,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_mixed_regions import MIXED_LIB, TEMPLATE, mixed_sample

pytestmark = [pytest.mark.visual]

#: the toolbar buttons' heights and whether they are filled with the accent (``rgb(31, 58, 95)`` = #1f3a5f)
TOOLBAR_JS = """
el => Array.from((function all(root, out) {
  const walk = n => { if (!n) return; if (n.nodeType === 1 && n.matches && n.matches('button.bk-btn')) out.push(n);
    if (n.shadowRoot) walk(n.shadowRoot); for (const c of n.childNodes || []) walk(c); };
  walk(root); return out; })(el, [])).filter(b => b.offsetWidth > 0).map(b => {
    const s = getComputedStyle(b); return [b.textContent.trim(), Math.round(b.getBoundingClientRect().height), s.backgroundColor]; })
"""


@pytest.fixture()
def g_server(tmp_path: Path) -> Generator[str, None, None]:
    from kabal.storage.xps import XpsStore

    path = tmp_path / "xps_1122g.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    store.save_state_names(MIXED_LIB)
    src, skey = mixed_sample(store, "B23_mixed_01")
    store.seed_states(src, skey, 0.3)
    store.save_fit_template(src, skey, TEMPLATE)
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _shot(page: Page, css: str, name: str) -> None:
    page.mouse.move(1275, 5)
    page.locator(css).first.screenshot(path=str(ARTIFACTS / name))


def test_visual_step3_redesign(page: Page, g_server: str) -> None:
    _to_fit(page, g_server, "B23_mixed_01", "O 1s")  # 1280 px wide
    _until(page, lambda: "V5+" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    # toolbar: Fit is the only 40 px accent-filled button
    rows = page.locator(".kabal-xps-fit-toolbar").first.evaluate(TOOLBAR_JS)
    big = [r[0] for r in rows if r[1] >= 38]
    filled = [r[0] for r in rows if r[2] == "rgb(31, 58, 95)"]
    assert big == ["Fit"] and filled == ["Fit"], rows
    names = [r[0] for r in rows]
    assert all(n in names for n in ("Detect peaks", "Seed from chemical states", "+ Add", "Place peak", "Doublet table…",
                                    "Chemical states…", "Constraints ▸")), names  # fmt: skip
    assert "Remove all" not in names  # behind the ⋯ menu
    bad = page.locator(".kabal-xps-step-fit").first.evaluate(OVERFLOW_JS)
    assert bad == [], bad
    # Next: bottom right of the step, under the plot
    nxt = page.locator(".kabal-xps-fit-next .bk-btn").first
    plot = page.locator(".kabal-xps-card-plot").first.bounding_box()
    box = nxt.bounding_box()
    card = page.locator(".kabal-xps-card").first.bounding_box()
    assert box is not None and plot is not None and card is not None
    assert box["y"] > plot["y"] + plot["height"] and box["x"] + box["width"] > card["x"] + card["width"] - 60, (box, plot, card)
    assert "Fit quality" in _deep_text(page, ".kabal-xps-fit-quality-header")
    _shot(page, ".kabal-xps-card", "xps_1122g_step3.png")
    _shot(page, ".kabal-xps-fit-details", "xps_1122g_details.png")
    page.locator(".kabal-xps-fit-advanced-toggle").first.click()  # round 1124: the constraints are collapsed until asked for
    visual_wait.idle(page)
    _shot(page, ".kabal-xps-fit-details", "xps_1122g_details_open.png")
    details = _deep_text(page, ".kabal-xps-fit-details").upper()
    assert all(t in details for t in ("CHEMICAL STATE", "LINE SHAPE", "CENTRE", "FWHM", "AREA", "DOUBLET")), details
    _shot(page, ".kabal-xps-templates", "xps_1122g_templates.png")
    # "Chemical states to seed": the popover open, grouped by line
    page.locator(".kabal-xps-fit-seed-states-toggle .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-fit-seed-states-popover").first.is_visible(), tries=100)
    pop = _deep_text(page, ".kabal-xps-fit-seed-states-popover")
    assert all(t in pop for t in ("All", "None", "O 1s", "V 2p", "Lattice O", "OH", "V5+")), pop
    bad = page.locator(".kabal-xps-step-fit").first.evaluate(OVERFLOW_JS)
    assert bad == [], bad
    _shot(page, ".kabal-xps-fit-seed-choose", "xps_1122g_state_picker_open.png")
    page.locator(".kabal-xps-fit-seed-states-done .bk-btn").first.click()
    visual_wait.idle(page)


def test_visual_row_trash_undo_and_colours(page: Page, g_server: str) -> None:
    _to_fit(page, g_server, "B23_mixed_01", "O 1s")
    _until(page, lambda: "V5+" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    traces = _plot_info(page, ".kabal-xps-card")["names"]
    assert any(str(n).startswith("OH") for n in traces)
    # the row's trash icon: OH goes, the toast offers Undo, Undo brings it back
    row = page.locator(".kabal-xps-fit-table .tabulator-row").filter(has_text="OH").first
    row.locator(".kabal-xps-fit-row-trash").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "OH" not in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    _until(page, lambda: page.locator(".kabal-xps-fit-undo").first.is_visible(), tries=50)
    assert "Removed “" in _deep_text(page, ".kabal-xps-fit-undo")
    page.locator(".kabal-xps-fit-undo-undo .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "OH" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    # the toast hides itself after 5 s (condition-based wait, at most 10 s)
    page.locator(".kabal-xps-fit-table .tabulator-row").filter(has_text="Lattice O").first.locator(".kabal-xps-fit-row-trash").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-fit-undo").first.is_visible(), tries=50)
    page.wait_for_function(
        "() => { const all = []; const walk = n => { if (!n) return; if (n.nodeType === 1 && n.classList.contains('kabal-xps-fit-undo')) "
        "all.push(n); if (n.shadowRoot) walk(n.shadowRoot); for (const c of n.childNodes || []) walk(c); }; walk(document.body); "
        "return all.length === 0 || all.every(n => n.offsetParent === null); }", timeout=10_000)
    # colours: "✎ Edit legend" shows one swatch per chemical state
    page.locator(".kabal-xps-card .kabal-legend-mode").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-fit-colors").first.is_visible(), tries=100)
    box = _deep_text(page, ".kabal-xps-fit-colors")
    assert "Colours of the chemical states" in box and "OH" in box and "V5+" in box
    page.mouse.move(1275, 5)
    page.locator(".kabal-xps-fit-colors").first.screenshot(path=str(ARTIFACTS / "xps_1122g_colors.png"))
