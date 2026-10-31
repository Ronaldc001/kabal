"""UX round 3 visual tests: several ticked Library entries are all drawn, collapsible side panels, real viewport sizes, ⓘ recipes.
Claims are read from the DOM; screenshots go to ``test-artifacts/`` (ux3_*.png)."""


# ruff: noqa: F811  (the ux_server fixture is imported from the other visual test file)

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _plot_info,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_ux import _open_row, _tick, _xrd_scan, ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]


def _mixed_xrd_project(tmp_path: Path) -> Path:
    """Two experiments with one XRD scan each, and three sample-only entries (two share a name; one is in no batch)."""
    db_file = tmp_path / "ux3.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="MIX one", batch="B21", cell_id="MIX1")
    cat.create_experiment(experiment_id="EXP-0002", name="MIX two", batch="B22", cell_id="MIX2")
    svc = XrdService(cat)
    for i, exp in enumerate(("EXP-0001", "EXP-0002")):
        parsed, kw = _xrd_scan(f"op{i}", 28.4 + 0.1 * i, 40 + i, 0.5 * i)
        svc.store.add_scan(parsed, batch=f"B0{4 + i}", scan_type="ex-situ", experiment_id=exp, **kw)
    for i, (name, batch) in enumerate((("pristine", None), ("pristine", "B22"), ("precursor", "B21"))):
        parsed, _ = _xrd_scan(name, 28.2 + 0.05 * i, 50 + i)
        svc.store.add_scan(parsed, batch=batch, scan_type="pristine", name=name)
    db.close()
    return db_file


@pytest.fixture()
def mixed_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_mixed_xrd_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _tick_sample(page: Page, nth: int) -> None:
    page.locator(".kabal-xrd-row").nth(nth).locator(".kabal-exp-checkbox input").first.check()
    visual_wait.idle(page)


def _untick_sample(page: Page, nth: int) -> None:
    page.locator(".kabal-xrd-row").nth(nth).locator(".kabal-exp-checkbox input").first.uncheck()
    visual_wait.idle(page)


def _rows(page: Page) -> int:
    return page.locator(".kabal-xrd-cmp-pattern-row").count()


def test_visual_ticking_mixed_xrd_entries_draws_every_one(page: Page, mixed_server: str) -> None:
    _open_app(page, mixed_server)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "MIX1")  # an experiment with XRD
    visual_wait.compare_plot(page, "XRD cascade")
    visual_wait.idle(page)
    _wait_count(page, ".kabal-one-plot .js-plotly-plot", 1)
    assert _plot_info(page, ".kabal-one-plot")["traces"] == 1 and _rows(page) == 1
    _tick_sample(page, 0)  # sample-only, no batch ("pristine")
    _tick_sample(page, 1)  # sample-only in a batch, same name as the first
    assert _plot_info(page, ".kabal-one-plot")["traces"] == 3, _plot_info(page, ".kabal-one-plot")
    assert _rows(page) == 3
    page.screenshot(path=str(ARTIFACTS / "ux3_multi_tick_3.png"), full_page=True)
    _untick_sample(page, 0)
    assert _plot_info(page, ".kabal-one-plot")["traces"] == 2 and _rows(page) == 2
    _tick_sample(page, 2)  # a third kind of entry
    assert _plot_info(page, ".kabal-one-plot")["traces"] == 3 and _rows(page) == 3


# ------------------------------------------------------------------------------------------------ item 4: the ⓘ recipe popups


@pytest.fixture()
def recipe_server(tmp_path: Path) -> Generator[str, None, None]:
    from kabal.storage.dashboards import DashboardStore
    from tests.test_visual_dashboard import _project, _spec

    db_file = _project(tmp_path, "recipe.batdb")
    db = ProjectDatabase.open(db_file)
    store = DashboardStore(CatalogManager(db))
    d = store.create_dashboard("Recipes", columns=2)
    for kind in ("profile", "nyquist", "drt_overlay"):
        store.add_panel(d.dashboard_id, _spec(kind), w=1, h=1)
    store.set_last_dashboard_id(d.dashboard_id)
    db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_dashboard_info_recipe_popup_of_cycling_eis_and_drt_panels(page: Page, recipe_server: str) -> None:
    from tests.test_visual_dashboard import _open_app as _open_dash
    from tests.test_visual_dashboard import _to_dashboard

    _open_dash(page, recipe_server)
    ARTIFACTS.mkdir(exist_ok=True)
    _to_dashboard(page)
    _wait_count(page, ".kabal-dash-panel", 3)
    visual_wait.idle(page)
    panels = page.locator(".kabal-dash-panel")
    deep = """el => { let t = ''; const w = (n) => { if (n.nodeName === 'STYLE') return; if (n.nodeType === 3) { t += n.textContent + ' '; return; }
        if (n.shadowRoot) n.shadowRoot.childNodes.forEach(w); n.childNodes.forEach(w); }; w(el); return t; }"""
    for i, word in enumerate(("profile", "nyquist", "drt")):
        info = panels.nth(i).locator(".kabal-dash-info button").first
        info.wait_for(state="visible", timeout=10000)
        pane = panels.nth(i).locator(".kabal-dash-recipe-pane").first
        assert not pane.is_visible(), word
        info.click()
        pane.wait_for(state="visible", timeout=10000)
        text = str(pane.evaluate(deep))
        assert "Plot" in text and word in text.lower(), (word, text)
        assert "Display settings" in text or "Analysis settings" in text, (word, text)
        panels.nth(i).screenshot(
            path=str(ARTIFACTS / f"ux3_recipe_{word}.png")
        )  # the element: the DRT panel is below the fold
        info.click()
        pane.wait_for(state="hidden", timeout=10000)


# ------------------------------------------------------------------------------- items 1-3: collapsible cards, real viewport sizes

SIZES = [(1903, 960), (1280, 720)]


def _head(page: Page, css: str) -> str:
    """The title of a card as shown (the CSS upper-cases it, so it is compared in lower case)."""
    return page.locator(f".{css}:visible .kabal-xrd-section-toggle button").first.inner_text().strip().lower()


def _body_visible(page: Page, css: str) -> bool:
    return page.locator(f".{css}:visible .kabal-xrd-section-body").first.is_visible()


def _summary(page: Page, css: str) -> str:
    from tests.test_visual_xrd import _deep_text

    return _deep_text(page, f".{css}:visible .kabal-xrd-section-summary").strip()


def _toggle(page: Page, css: str) -> None:
    page.locator(f".{css}:visible .kabal-xrd-section-toggle button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)


@pytest.mark.parametrize("size", SIZES)
def test_visual_compare_plot_card_folds_after_a_choice_and_controls_start_near_the_top(
    page: Page, ux_server: str, size: tuple[int, int]
) -> None:
    _open_app(page, ux_server, size)
    assert page.evaluate("[window.innerWidth, window.innerHeight]") == list(
        size
    )  # the viewport really has the size asked for
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-card", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "AAA1")
    assert _head(page, "kabal-compare-plot-card").startswith("▾") and _body_visible(
        page, "kabal-compare-plot-card"
    )  # open on the first visit
    assert "plot: profile" in _head(page, "kabal-compare-plot-card")
    page.locator(".kabal-compare-plot-buttons button", has_text="dQ/dV").first.click()
    visual_wait.idle(page)
    assert _head(page, "kabal-compare-plot-card").startswith("▸") and "plot: dq/dv" in _head(
        page, "kabal-compare-plot-card"
    )
    assert not _body_visible(page, "kabal-compare-plot-card")
    assert "Shape 4:3" in _summary(page, "kabal-compare-plot-card")
    assert _head(page, "kabal-compare-experiments-toggle").startswith("▸") and "experiments (1)" in _head(
        page, "kabal-compare-experiments-toggle"
    )
    # the shared controls start near the top: the Cycles card is open and the Experiments + Plot cards above it are folded
    cycles = page.locator(".kabal-compare-controls-card:visible .kabal-sec-cycles:visible").first.bounding_box()
    panel = page.locator(".kabal-compare-controls-card:visible").first.bounding_box()
    assert cycles is not None and panel is not None
    assert cycles["y"] - panel["y"] <= 122 + 230, (cycles, panel)  # 122 px in the Experiment expand + the parity limit
    assert _head(page, "kabal-sec-cycles").startswith("▾")
    for css in ("kabal-sec-direction", "kabal-sec-units", "kabal-sec-options"):
        assert _head(page, css).startswith("▸") and not _body_visible(page, css), css
    assert "Direction: " in _summary(page, "kabal-sec-direction") and "mAh" in _summary(page, "kabal-sec-units")
    page.screenshot(path=str(ARTIFACTS / f"ux3_compare_cards_{size[0]}.png"))
    # open again by hand, then click the button that is ALREADY selected: it changes no value, the browser reports the click and the card folds
    _toggle(page, "kabal-compare-plot-card")
    assert _body_visible(page, "kabal-compare-plot-card")
    page.locator(".kabal-compare-plot-buttons button.bk-active").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    page.wait_for_timeout(300)
    assert not _body_visible(page, "kabal-compare-plot-card") and _head(page, "kabal-compare-plot-card").startswith("▸")


@pytest.mark.parametrize("size", SIZES)
def test_visual_experiment_expand_and_eis_workspace_use_the_same_cards(
    page: Page, ux_server: str, size: tuple[int, int]
) -> None:
    _open_app(page, ux_server, size)
    ARTIFACTS.mkdir(exist_ok=True)
    _open_row(page, "AAA1")
    _wait_count(page, ".js-plotly-plot", 4)
    page.locator(".kabal-plot-card:has-text('Capacity & efficiency') .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    # cycling expand: Cycles open, the others folded with a one-line summary; the plot's own options folded too
    assert _head(page, "kabal-sec-cycles").startswith("▾")
    for css in ("kabal-sec-direction", "kabal-sec-units", "kabal-sec-options", "kabal-ce-options"):
        assert _head(page, css).startswith("▸") and not _body_visible(page, css), css
    assert _summary(page, "kabal-ce-options") != ""
    page.screenshot(path=str(ARTIFACTS / f"ux3_cycling_expand_cards_{size[0]}.png"))
    _toggle(page, "kabal-ce-options")
    assert _body_visible(page, "kabal-ce-options")
    page.locator(".kabal-expanded-close-btn button:visible").first.click()
    visual_wait.idle(page)
    # the EIS workspace: the shared cards are folded, the section of the tab is open
    page.locator(".kabal-eis-card button:has-text('Analyze')").first.click()
    page.wait_for_selector(".kabal-eis-ws-side", timeout=10000)
    visual_wait.idle(page)
    for css in ("kabal-eis-filter-box", "kabal-eis-ws-selection", "kabal-eis-ws-kk-shared", "kabal-eis-ws-display"):
        assert _head(page, css).startswith("▸") and not _body_visible(page, css), css
    assert "Filter: All" in _summary(page, "kabal-eis-filter-box") and "All spectra" in _summary(
        page, "kabal-eis-ws-selection"
    )
    assert _head(page, "kabal-eis-ws-nyquist").startswith("▾")
    page.screenshot(path=str(ARTIFACTS / f"ux3_eis_workspace_cards_{size[0]}.png"))
    page.locator(".kabal-eis-ws-tabs button:has-text('DRT')").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    assert _head(page, "kabal-drt-main").startswith("▾") and _head(page, "kabal-drt-kk-input").startswith("▸")
    assert _head(page, "kabal-drt-details").startswith("▸") and not _body_visible(page, "kabal-drt-details")
    page.screenshot(path=str(ARTIFACTS / f"ux3_drt_cards_{size[0]}.png"))
    page.locator(".kabal-eis-ws-tabs button:has-text('KK')").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    assert _head(page, "kabal-eis-ws-kk").startswith("▾")
