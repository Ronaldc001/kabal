"""UX round 3 visual tests: several ticked Library entries are all drawn, collapsible side panels, real viewport sizes, ⓘ recipes.
Claims are read from the DOM; screenshots go to ``test-artifacts/`` (ux3_*.png)."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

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
from tests.test_visual_xrd_ux import _cycling, _open_row, _tick, _xrd_scan  # noqa: F401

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
    page.wait_for_selector(".kabal-compare-plot-buttons", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "MIX1")  # an experiment with XRD
    page.locator(".kabal-compare-plot-buttons button", has_text="XRD").first.click()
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
