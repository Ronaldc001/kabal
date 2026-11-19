"""Visual: loading the Compare selection in a real session (2026-11-19). Select-all of 12 synthetic rows asks "Load 12 experiments?",
Load draws the plot once without the full-screen overlay (the Library stays usable), and "select none" clears it at once.
Saved: ``test-artifacts/compare_load_ask.png``, ``compare_load_done.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.model import DatasetMetadata
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_compare_load import _df
from tests.test_visual_current_note import _deep_text
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = pytest.mark.visual
N = 12


def _traces(page: Page) -> int:
    """The traces drawn in the Compare plot (an emptied plot keeps its element, without traces)."""
    plots = page.locator(".kabal-one-plot .js-plotly-plot")
    return sum(int(plots.nth(i).evaluate("gd => (gd.data || []).length")) for i in range(plots.count()))


@pytest.fixture
def server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = tmp_path / "load.batdb"
    db = ProjectDatabase.create_new(db_file)
    try:
        catalog = CatalogManager(db)
        for i in range(N):
            eid = f"EXP-{i:02d}"
            catalog.create_experiment(experiment_id=eid, name=f"B01 · C{i:02d}", batch="B01", cell_id=f"C{i:02d}", active_mass_g=0.002)
            ds = catalog.create_dataset(DatasetMetadata(source_filename=f"c{i:02d}.mpt", technique="cycling"))
            catalog.store_timeseries(ds, _df())
            catalog.update_experiment(eid, merged_dataset_id=ds)
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_select_all_asks_loads_once_without_overlay_and_select_none_clears(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _open_app(page, server, (1500, 950))
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.evaluate("() => { window.__busySeen = false; new MutationObserver(() => { if (document.body.classList.contains('kabal-busy')) "
                  "window.__busySeen = true; }).observe(document.body, { attributes: true, attributeFilter: ['class'] }); }")  # fmt: skip
    page.locator(".kabal-tick-all-library button, .kabal-tick-all-library input").first.click()
    page.locator(".kabal-compare-ask").first.wait_for(state="visible", timeout=20000)
    page.wait_for_timeout(300)
    assert "Load 12 experiments?" in _deep_text(page, ".kabal-compare-ask")
    assert _traces(page) == 0  # nothing drawn before Load
    page.screenshot(path=str(ARTIFACTS / "compare_load_ask.png"))
    page.evaluate("() => { window.__busySeen = false; }")
    page.locator(".kabal-compare-ask-load button").first.click()
    for _ in range(150):  # at most 30 s
        if _traces(page) > 0:
            break
        page.wait_for_timeout(200)
    visual_wait.idle(page)
    assert _traces(page) > 0
    assert page.evaluate("() => window.__busySeen") is False  # the load never covered the app with the overlay
    page.mouse.move(5, 5)
    page.screenshot(path=str(ARTIFACTS / "compare_load_done.png"))
    # select none: the plot goes at once
    page.locator(".kabal-tick-all-library button, .kabal-tick-all-library input").first.click()
    for _ in range(50):  # at most 10 s
        if _traces(page) == 0:
            break
        page.wait_for_timeout(200)
    assert _traces(page) == 0
