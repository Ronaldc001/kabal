"""Retention reference cycle (2026-11-17) in the running app at 1280 px, on a synthetic cell whose first cycle is partial: the
Retention card says "retention vs cycle 2 (first full cycle, suggested)" in amber and plots ~100 % (not 3000 %); its Analyze view
offers the experiment's reference with ✓ Confirm. Screenshots ``test-artifacts/retention_ref_1280_*.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.retention_fixtures import create_partial_first_cycle_experiment
from tests.test_visual_xps import _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]


@pytest.fixture()
def ret_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "ret.batdb"
    db = ProjectDatabase.create_new(path)
    create_partial_first_cycle_experiment(CatalogManager(db))
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_retention_reference(page: Page, ret_server: str) -> None:
    _open_app(page, ret_server, (1280, 1000))
    page.locator(".kabal-exp-row:has-text('B22')").first.locator("button").first.click()
    visual_wait.idle(page)
    card = page.locator(".kabal-plot-card:has-text('Retention')").first
    card.wait_for(state="visible", timeout=20000)
    _until(page, lambda: "first full cycle" in _deep_text(page, ".kabal-plot-card:has-text('Retention') .kabal-card-active-line"), tries=150)
    text = _deep_text(page, ".kabal-plot-card:has-text('Retention') .kabal-card-active-line")
    assert "retention vs cycle 2 (first full cycle, suggested)" in text and "cycle 1 is partial" in text
    ys = card.locator(".js-plotly-plot").first.evaluate(
        "gd => gd.data.filter(t => t.y && t.y.length > 1).flatMap(t => Array.from(t.y)).filter(v => v !== null)"
    )
    assert ys and max(ys) < 110 and min(ys) > 90
    card.scroll_into_view_if_needed()
    page.mouse.move(1270, 990)
    card.screenshot(path=str(ARTIFACTS / "retention_ref_1280_card.png"))
    card.locator(".kabal-expand-btn button").first.click()
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-retention-options")
    visual_wait.idle(page)
    page.locator(".kabal-ret-exp:visible").first.wait_for(state="visible", timeout=20000)
    assert "first full cycle, suggested" in _deep_text(page, ".kabal-ret-exp:visible")
    # the obvious controls (2026-11-17): "Reference cycle [ Auto ▾ ]" and "Skip partial first cycle" (ticked)
    assert page.locator(".kabal-ref-cycle:visible select").first.evaluate("e => e.options[e.selectedIndex].text") == "Auto (each experiment)"
    assert page.locator(".kabal-skip-partial:visible input").first.is_checked()
    assert not page.locator(".kabal-ret-own:visible").count()  # the older checkbox is replaced by the selector
    page.screenshot(path=str(ARTIFACTS / "retention_ref_1280_analyze.png"))
    page.locator(".kabal-ret-exp-confirm:visible button").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "(chosen)" in _deep_text(page, ".kabal-ret-exp:visible"), tries=100)
    assert "retention vs cycle 2 (chosen)" in _deep_text(page, ".kabal-ret-exp:visible")
    page.screenshot(path=str(ARTIFACTS / "retention_ref_1280_confirmed.png"))


def test_visual_cycle_numbering_controls(page: Page, ret_server: str) -> None:
    """"Treat cycle N as cycle 1" in the Analyze view of the Capacity & CE card: amber suggestion, then the numbering is applied to the
    plot (x axis from 1) and the tooltip carries the file's cycle. Screenshots ``cycle_numbering_1280_*.png``."""
    _open_app(page, ret_server, (1280, 1000))
    page.locator(".kabal-exp-row:has-text('B22')").first.locator("button").first.click()
    visual_wait.idle(page)
    card = page.locator(".kabal-plot-card:has-text('Capacity & efficiency')").first
    card.wait_for(state="visible", timeout=20000)
    card.locator(".kabal-expand-btn button").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-cycle-numbering:visible").first.wait_for(state="visible", timeout=20000)
    text = _deep_text(page, ".kabal-cycle-numbering:visible")
    assert "Suggestion: treat cycle 2 as cycle 1" in text, text
    page.screenshot(path=str(ARTIFACTS / "cycle_numbering_1280_suggestion.png"))
    page.locator(".kabal-cycle-first-use:visible button").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Not confirmed yet" in _deep_text(page, ".kabal-cycle-numbering:visible"), tries=150)
    xs = page.locator(".js-plotly-plot").evaluate_all(
        """els => { const gd = els.find(g => g.offsetParent !== null && g.layout && g.layout.xaxis && g.layout.xaxis.title
                                            && g.layout.xaxis.title.text === 'Cycle');
            return gd ? gd.data.filter(t => t.x && t.x.length && t.name !== 'Earlier cycles').flatMap(t => Array.from(t.x)).filter(v => v !== null) : []; }"""
    )
    assert xs, "no visible plot with a Cycle axis"
    assert min(xs) == 1 and max(xs) == 5, (min(xs), max(xs))  # file cycles 2-6 are shown as 1-5
    page.screenshot(path=str(ARTIFACTS / "cycle_numbering_1280_applied.png"))
    page.locator(".kabal-cycle-first-confirm:visible button").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Not confirmed yet" not in _deep_text(page, ".kabal-cycle-numbering:visible"), tries=150)
    assert "Cycle 2 of the file is cycle 1" in _deep_text(page, ".kabal-cycle-numbering:visible")
    page.screenshot(path=str(ARTIFACTS / "cycle_numbering_1280_confirmed.png"))
