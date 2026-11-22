"""Round 1122c in the running app at 1280 px, on synthetic samples (known answers; the library energies are the synthetic peaks'
calibrated positions, source "synthetic", never literature values):

* part 1: Seed from chemical states with library entries typed ``P 2p3/2`` / ``P 2p1/2`` / ``P2p 3/2`` / ``p 2p`` on a P 2p region
  (``xps_1122c_seed_p2p.png``);
* part 3: the "Choose chemical states" checklist and the constraint columns (``xps_1122c_constraints.png``), a fit template applied
  in the browser to 3 samples, one without PS4 3- (``xps_1122c_template_applied.png``);
* part 4: Compare ▸ Chemical states, Lines and Bars with the n.d. point and PS₄³⁻ in the legend (``xps_1122c_states_lines.png``,
  ``xps_1122c_states_bars.png``).

Claims come from the DOM and the Plotly figures read in the browser."""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.states import StateName
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _open_xps_row, _step, _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _plot_info,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_line_match import _p2p_sample
from tests.test_xps_templates import LIB, _key, _s2p_sample

pytestmark = [pytest.mark.visual]


@pytest.fixture()
def seed_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_1122c_seed.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    aid, key = _p2p_sample(store, "B22_prist_01")  # P 2p3/2 at 129.5 eV as measured, + 2.5 eV calibration: 132.0 eV
    store.set_background(aid, key, BackgroundSpec())
    store.save_state_names([
        StateName("PS4 3-", line="P 2p3/2", be_eV=132.0, source="synthetic"),
        StateName("PS4 3-", line="P 2p1/2", be_eV=132.86, source="synthetic"),
        StateName("P2S7 4-", line="P2p 3/2", be_eV=133.0, source="synthetic"),
        StateName("Li3P / P3-", line="p 2p", be_eV=127.5, source="synthetic"),
    ])  # fmt: skip
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _to_fit(page: Page, url: str, sample: str, line: str) -> None:
    _open_xps_row(page, url, sample, (1280, 720))
    page.set_viewport_size({"width": 1280, "height": 2300})
    visual_wait.idle(page)
    page.locator(".kabal-xps-region .bk-btn").filter(has_text=line).first.click()
    visual_wait.idle(page)
    _step(page, "③ Fit").click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-fit-seed").count() > 0, tries=100)


def _expand_constraints(page: Page) -> None:
    """Round 1122d: the constraint columns are behind "Constraints ▸"."""
    page.locator(".kabal-xps-fit-constraints .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Constraints ▾" in _deep_text(page, ".kabal-xps-fit-constraints"), tries=100)


def _visible_headers(page: Page) -> list[str]:
    return page.locator(".kabal-xps-fit-table").first.evaluate(
        "el => { const r = el.shadowRoot || el; const out = []; const walk = n => { if (!n) return; "
        "if (n.classList && n.classList.contains('tabulator-col') && n.offsetWidth > 0) { "
        "const t = n.querySelector('.tabulator-col-title'); if (t && t.textContent.trim()) out.push(t.textContent.trim()); } "
        "if (n.shadowRoot) walk(n.shadowRoot); for (const c of n.children || []) walk(c); }; walk(r); return out; }"
    )


def _table_overflow(page: Page) -> list[int]:
    """``[scrollWidth, clientWidth]`` of the table's scrolling body."""
    return page.locator(".kabal-xps-fit-table .tabulator-tableholder").first.evaluate("el => [el.scrollWidth, el.clientWidth]")


def _choose_samples(page: Page) -> None:
    """Round 1122e: "Apply to" → "Choose samples…" (the in-card checklist, pre-ticked from the Library ticks)."""
    page.locator(".kabal-xps-templates-target label").filter(has_text="Choose samples").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "B21_050V_Dch_01" in _deep_text(page, ".kabal-xps-templates-samples-list"), tries=100)


#: every element with its own text whose right edge passes the right edge of ``.kabal-xps-step-fit`` (open shadow roots included)
OVERFLOW_JS = """
el => {
  const limit = el.getBoundingClientRect().right + 1;
  const out = [];
  const walk = n => {
    if (!n) return;
    if (n.nodeType === 1) {
      const own = Array.from(n.childNodes).some(c => c.nodeType === 3 && c.textContent.trim());
      const r = n.getBoundingClientRect();
      if (own && r.width > 0 && r.right > limit) out.push(`${n.tagName} ${Math.round(r.right)} > ${Math.round(limit)}: ${n.textContent.trim().slice(0, 60)}`);
      if (n.shadowRoot) walk(n.shadowRoot);
    }
    for (const c of n.childNodes || []) walk(c);
  };
  walk(el);
  return out;
}
"""


def test_visual_seed_with_p2p3_2_entries(page: Page, seed_server: str) -> None:
    _to_fit(page, seed_server, "B22_prist_01", "P 2p")
    _until(page, lambda: "PS4 3-" in _deep_text(page, ".kabal-xps-fit-seed-choose"), tries=100)
    choose = _deep_text(page, ".kabal-xps-fit-seed-choose")
    assert all(n in choose for n in ("PS4 3-", "P2S7 4-", "Li3P / P3-"))  # one entry per state: the 1/2 row is the partner
    page.locator(".kabal-xps-fit-seed .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "implied splitting" in _deep_text(page, ".kabal-xps-fit-seed-note"), tries=150)
    note = _deep_text(page, ".kabal-xps-fit-seed-note")
    assert "implied splitting 0.86 eV (doublet table 0.86 eV)" in note and "taken as the main peak (2p3/2): Li3P / P3-" in note
    _until(page, lambda: "P2S7 4-" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    table = _deep_text(page, ".kabal-xps-fit-table")
    assert "PS4 3-" in table and "No P 2p entry" not in _deep_text(page, "body")
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / "xps_1122c_seed_p2p.png"))


@pytest.fixture()
def series_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_1122c_series.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    store.save_state_names(LIB)
    ids = [_s2p_sample(store, "B21_prist_01"), _s2p_sample(store, "B21_050V_Dch_01"), _s2p_sample(store, "B21_21V_Ch_01", ps4=False)]
    _s2p_sample(store, "B21_pe40_01", pe=40.0)  # round 1122e: not ticked, S 2p only at PE 40 eV: greyed in "Choose samples…"
    store.seed_states(ids[0], _key(store, ids[0]), 0.3)
    store.set_fwhm_link(ids[0], _key(store, ids[0]), "c1", "shared")
    store.run_fit(ids[0], _key(store, ids[0]))
    store.save_fit_template(ids[0], _key(store, ids[0]), "S 2p, 2 states")
    store.catalog.set_meta("compare_selection", json.dumps({"experiments": [], "scans": [], "xps": ids}))  # ticked when opened
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_constraints_and_template_applied_to_three_samples(page: Page, series_server: str) -> None:
    _to_fit(page, series_server, "B21_prist_01", "S 2p")
    _until(page, lambda: "Li2S" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    _expand_constraints(page)
    _until(page, lambda: "FWHM min" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    table = _deep_text(page, ".kabal-xps-fit-table")
    assert all(h in table for h in ("± eV", "FWHM min", "FWHM max", "FWHM lock", "FWHM link")) and "shared (region)" in table
    assert "Li2S" in _deep_text(page, ".kabal-xps-fit-seed-choose") and "PS4 3-" in _deep_text(page, ".kabal-xps-fit-seed-choose")
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-step-fit").first.screenshot(path=str(ARTIFACTS / "xps_1122c_constraints.png"))
    _until(page, lambda: "S 2p, 2 states" in _deep_text(page, ".kabal-xps-templates-select"), tries=100)
    _choose_samples(page)
    page.locator(".kabal-xps-templates-preview .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-templates-apply").first.is_visible(), tries=100)
    assert "Apply to 3 samples" in _deep_text(page, ".kabal-xps-templates-apply")
    page.locator(".kabal-xps-templates-apply .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "applied and fitted" in _deep_text(page, ".kabal-xps-templates-table"), tries=200)
    res = _deep_text(page, ".kabal-xps-templates-table")
    assert "in 3 samples" in res and "PS4 3- n.d. (area ≤" in res
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-templates").first.screenshot(path=str(ARTIFACTS / "xps_1122c_template_applied.png"))


@pytest.fixture()
def nd_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_1122c_nd.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    store.save_state_names(LIB)
    ids = [_s2p_sample(store, "B21_prist_01"), _s2p_sample(store, "B21_050V_Dch_01"), _s2p_sample(store, "B21_21V_Ch_01", ps4=False)]
    store.seed_states(ids[0], _key(store, ids[0]), 0.3)
    store.save_fit_template(ids[0], _key(store, ids[0]), "S 2p, 2 states")
    store.apply_template("S 2p, 2 states", ids, prune=True)
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _shares_info(page: Page) -> dict:
    return page.locator(".kabal-compare-main-container .js-plotly-plot").first.evaluate(
        "gd => ({names: gd.data.map(t => t.name), types: gd.data.map(t => t.type), y: gd.data.map(t => Array.from(t.y || [])),"
        " text: gd.data.map(t => Array.from(t.text || [])), sym: gd.data.map(t => (t.marker && t.marker.symbol) || null),"
        " notes: (gd.layout.annotations || []).map(a => a.text).join(' | ')})"
    )


def test_visual_chemical_states_lines_and_bars_with_nd(page: Page, nd_server: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(nd_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xps-checkbox input", state="attached", timeout=10000)
    visual_wait.idle(page)
    page.locator(".kabal-tick-all-library button").first.click()  # every entry in one step
    visual_wait.idle(page)
    _until(page, lambda: all(b.is_checked() for b in page.locator(".kabal-xps-checkbox input").all()))
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.compare_plot(page, "XPS")
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    page.locator(".kabal-xps-cmp-view .bk-btn").filter(has_text="Chemical states").first.click()
    visual_wait.idle(page)
    _until(page, lambda: any(str(n).startswith("PS") for n in _shares_info(page)["names"]), tries=150)
    page.locator(".kabal-xps-cmp-chart .bk-btn").filter(has_text="Lines").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "scatter" in _shares_info(page)["types"], tries=150)
    info = _shares_info(page)
    ps4 = next(i for i, n in enumerate(info["names"]) if str(n).startswith("PS"))
    assert info["names"][ps4] == "PS<sub>4</sub><sup>3−</sup>"  # PS₄³⁻ in the legend
    hollow = [i for i, m in enumerate(info["sym"][ps4]) if m == "circle-open"]
    assert len(hollow) == 1 and info["y"][ps4][hollow[0]] == 0  # B21_21V_Ch_01 (no PS4 3- peak): n.d., hollow at 0
    assert "Sample models differ" in _deep_text(page, ".kabal-compare-main-container") or "Sample models differ" in info["notes"]
    page.mouse.move(5, 995)
    page.screenshot(path=str(ARTIFACTS / "xps_1122c_states_lines.png"))
    page.locator(".kabal-xps-cmp-chart .bk-btn").filter(has_text="Bars").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "bar" in _shares_info(page)["types"], tries=150)
    info = _shares_info(page)
    ps4 = next(i for i, n in enumerate(info["names"]) if str(n).startswith("PS"))
    labelled = [i for i, t in enumerate(info["text"][ps4]) if t == "n.d."]
    assert len(labelled) == 1 and info["y"][ps4][labelled[0]] == 0
    page.mouse.move(5, 995)
    page.screenshot(path=str(ARTIFACTS / "xps_1122c_states_bars.png"))


# ---------------------------------------------------------------------------------------------------------------- follow-up: links


@pytest.fixture()
def links_server(tmp_path: Path) -> Generator[str, None, None]:
    from tests.test_xps_template_links import LI3P, LIB_P, P2S7, PS4, _by_state, _p2p

    path = tmp_path / "xps_1122c_links.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    store.save_state_names(LIB_P)
    aid = _p2p(store, "B22_prist_01", 2.5)
    key = next(r.key for r in store.sample_regions(aid) if r.line == "P 2p")
    store.seed_states(aid, key, 0.3)
    c = _by_state(store, aid)
    store.set_center_link(aid, key, c[P2S7].cid, c[PS4].cid, 1.30)
    store.set_fwhm_link(aid, key, c[LI3P].cid, c[PS4].cid)
    store.set_area_link(aid, key, c[LI3P].cid, c[PS4].cid, 0.25)
    store.run_fit(aid, key)
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_components_table_compact_and_constraints(page: Page, links_server: str) -> None:
    """Round 1122d: nine columns by default with no sideways scroll at 1280 px; "Constraints ▸" adds the nine constraint columns after
    them and hides them again; Status = the constraints in short, the full list in its hover."""
    from kabal.ui.xps_fit_step import COMPACT_COLUMNS, CONSTRAINT_COLUMNS

    COMPACT_COLUMNS = [c for c in COMPACT_COLUMNS if c != "Line"]  # (round 1122f: Line hidden in a one-line region)
    _to_fit(page, links_server, "B22_prist_01", "P 2p")  # 1280 px wide
    _until(page, lambda: "→ PS4 3- +1.30 eV" in _deep_text(page, ".kabal-xps-fit-table"), tries=150)
    _until(page, lambda: _visible_headers(page) == COMPACT_COLUMNS, tries=100)
    assert _visible_headers(page) == COMPACT_COLUMNS
    sw, cw = _table_overflow(page)
    assert sw <= cw + 1, f"sideways overflow at 1280 px: {sw} > {cw}"
    table = _deep_text(page, ".kabal-xps-fit-table")
    assert "area = 0.25 × PS4 3-" in table and "FWHM = PS4 3-" in table
    titles = page.locator(".kabal-xps-fit-table").first.evaluate(
        "el => { const r = el.shadowRoot || el; const out = []; const walk = n => { if (!n) return; "
        "if (n.classList && n.classList.contains('kabal-xps-fit-status')) out.push(n.getAttribute('title') || ''); "
        "if (n.shadowRoot) walk(n.shadowRoot); for (const c of n.children || []) walk(c); }; walk(r); return out; }"
    )
    assert any("Centre: linked, = PS4 3- +1.30 eV" in t for t in titles) and any("FWHM: free between" in t for t in titles)
    assert "Constraints ▸" in _deep_text(page, ".kabal-xps-fit-constraints")
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-step-fit").first.screenshot(path=str(ARTIFACTS / "xps_1122d_table_collapsed.png"))
    _expand_constraints(page)
    _until(page, lambda: _visible_headers(page) == [*COMPACT_COLUMNS, *CONSTRAINT_COLUMNS], tries=100)
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-step-fit").first.screenshot(path=str(ARTIFACTS / "xps_1122d_table_expanded.png"))
    holder = page.locator(".kabal-xps-fit-table .tabulator-tableholder").first  # expanded, the table scrolls sideways in the card
    holder.evaluate("el => { el.scrollLeft = el.scrollWidth; }")
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-table").first.screenshot(path=str(ARTIFACTS / "xps_1122d_table_expanded_right.png"))
    holder.evaluate("el => { el.scrollLeft = 0; }")
    page.locator(".kabal-xps-fit-constraints .bk-btn").first.click()  # the same button hides them again
    visual_wait.idle(page)
    _until(page, lambda: _visible_headers(page) == COMPACT_COLUMNS, tries=100)
    assert "Constraints ▸" in _deep_text(page, ".kabal-xps-fit-constraints")


def test_visual_components_table_shows_links(page: Page, links_server: str) -> None:
    _to_fit(page, links_server, "B22_prist_01", "P 2p")
    page.set_viewport_size({"width": 1920, "height": 2300})  # the 18 columns side by side
    visual_wait.idle(page)
    _until(page, lambda: "→ PS4 3- +1.30 eV" in _deep_text(page, ".kabal-xps-fit-table"), tries=150)
    _expand_constraints(page)
    _until(page, lambda: "Area k" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    table = _deep_text(page, ".kabal-xps-fit-table")
    assert all(h in table for h in ("Centre link", "ΔBE (eV)", "Area link", "Area k"))
    assert "→ PS4 3- ×0.25" in table and "→ PS4 3- +1.30 eV" in table
    hovers = page.locator(".kabal-xps-card .js-plotly-plot").first.evaluate("gd => gd.data.map(t => t.hovertemplate || '')")
    assert any("centre → PS4 3- +1.30 eV" in h for h in hovers) and any("area → PS4 3- ×0.25 · FWHM = PS4 3-" in h for h in hovers)
    page.mouse.move(1915, 2295)
    page.locator(".kabal-xps-fit-table").first.screenshot(path=str(ARTIFACTS / "xps_1122c_links_table.png"))
    holder = page.locator(".kabal-xps-fit-table .tabulator-tableholder").first  # the table scrolls sideways in the card
    holder.evaluate("el => { el.scrollLeft = el.scrollWidth; }")
    visual_wait.idle(page)
    assert holder.evaluate("el => el.scrollLeft") > 0
    page.locator(".kabal-xps-fit-table").first.screenshot(path=str(ARTIFACTS / "xps_1122c_links_table_right.png"))


# ---------------------------------------------------------------------------------------------------------------- round 1122e


def test_visual_templates_card_both_apply_to_modes(page: Page, series_server: str) -> None:
    """One Templates card: contents table, Apply to "This sample" (default) | "Choose samples…" (in-card checklist, pre-ticked from
    the Library ticks, the PE-40 sample greyed with its reason), the parsimony option on, Save current fit as template below; no
    text past the right edge of step ③ at 1280 px."""
    _to_fit(page, series_server, "B21_prist_01", "S 2p")  # 1280 px wide
    _until(page, lambda: "S 2p, 2 states" in _deep_text(page, ".kabal-xps-templates-select"), tries=100)
    _until(page, lambda: "Li2S" in _deep_text(page, ".kabal-xps-templates-summary"), tries=100)
    card = _deep_text(page, ".kabal-xps-templates")
    assert all(t in card for t in ("Templates", "State", "Centre", "FWHM", "Links", "Apply to", "This sample", "Choose samples",
                                   "Remove non-significant components and refit", "Save current fit as template"))  # fmt: skip
    assert page.locator(".kabal-xps-templates-prune input").first.is_checked()  # on in a new session
    assert page.locator(".kabal-xps-templates-target input").first.is_checked()  # "This sample"
    assert not page.locator(".kabal-xps-templates-samples-list").first.is_visible()
    bad = page.locator(".kabal-xps-step-fit").first.evaluate(OVERFLOW_JS)
    assert bad == [], bad
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-templates").first.screenshot(path=str(ARTIFACTS / "xps_1122e_templates_this_sample.png"))
    _choose_samples(page)
    lst = _deep_text(page, ".kabal-xps-templates-samples-list")
    assert "Select all" in lst and "Select none" in lst and "B21_pe40_01" in lst and "only at PE 40 eV, not 27 eV" in lst
    checks = page.locator(".kabal-xps-templates-samples-checks input")
    assert checks.count() == 3 and all(checks.nth(i).is_checked() for i in range(3))  # pre-ticked from the Library ticks
    bad = page.locator(".kabal-xps-step-fit").first.evaluate(OVERFLOW_JS)
    assert bad == [], bad
    page.mouse.move(1275, 2295)
    page.locator(".kabal-xps-templates").first.screenshot(path=str(ARTIFACTS / "xps_1122e_templates_choose_samples.png"))
    page.locator(".kabal-xps-fit-transfer").first.screenshot(path=str(ARTIFACTS / "xps_1122e_apply_fit_model.png"))
