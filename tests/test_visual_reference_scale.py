"""Potential scale in the running app: the Project menu default, the per-plot chip (vs reference / vs Li+/Li), the axis title naming the scale.

The batch of the XRD-only experiment gets the Li-In reference (default of the batch, inherited by its experiment and scans). Claims come
from the Plotly figure in the DOM; the screenshot goes to ``test-artifacts/reference_scale_li.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import test_visual_xrd_ux as _ux
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _no_page_scroll,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_consolidation import _open_xrd_compare

pytestmark = [pytest.mark.visual]

_PLOT = ".kabal-compare-main-container .js-plotly-plot"
_READ = """gd => ({
    xtitle: gd.layout.xaxis.title ? gd.layout.xaxis.title.text : null,
    x: (gd.data.find(d => d.name && d.name.startsWith('Si list') && d.mode === 'lines+markers') || {x: []}).x
        .filter(v => v !== null).map(Number),
})"""


@pytest.fixture()
def li_in_server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = _ux._ux_project(tmp_path)
    db = ProjectDatabase.open(db_file)
    try:
        CatalogManager(db).set_batch_reference_electrode("B22", "Li-In")
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def _read(page: Page) -> dict:
    return dict(page.locator(_PLOT).first.evaluate(_READ))


def test_visual_the_potential_scale_toggle_converts_li_in_to_lithium_and_names_the_scale(
    page: Page, li_in_server: str
) -> None:
    _open_xrd_compare(page, li_in_server)
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Phase evolution")
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()
    visual_wait.idle(page)
    before = _read(page)
    assert before["xtitle"] == "Potential (V vs Li-In)", before  # inherited from the batch, named
    assert sorted(before["x"]) == pytest.approx([0.1, 0.9, 1.5]), before
    page.locator(".kabal-scale-chip button", has_text="Li-In").click()  # the chip of this plot flips it to Li+/Li
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    after = _read(page)
    assert after["xtitle"] == "Potential (V vs Li<sup>+</sup>/Li)", after  # typeset (Phase 8d review 2026-11-10): Li⁺
    assert sorted(after["x"]) == pytest.approx([0.72, 1.52, 2.12]), after  # + 0.62 V
    page.screenshot(path=str(ARTIFACTS / "reference_scale_li.png"), full_page=True)
    page.locator(".kabal-scale-chip button", has_text="Li+/Li").click()  # and back
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    assert _read(page)["xtitle"] == "Potential (V vs Li-In)"
    _no_page_scroll(page)


def test_visual_project_menu_holds_the_default_scale_and_the_chip_follows_it(page: Page, li_in_server: str) -> None:
    _open_xrd_compare(page, li_in_server)
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Phase evolution")
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()
    visual_wait.idle(page)
    assert page.locator(".kabal-potential-scale").count() == 0  # the header toggle is gone
    assert _read(page)["xtitle"] == "Potential (V vs Li-In)"
    page.get_by_role("button", name="Project").first.click()
    page.get_by_text("✓ Potential scale: vs reference").first.wait_for(state="visible", timeout=5000)
    page.get_by_text("Potential scale: vs Li+/Li").first.click()  # the project default
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    assert _read(page)["xtitle"] == "Potential (V vs Li<sup>+</sup>/Li)"
    chip = page.locator(".kabal-scale-chip button").first
    assert "Li+/Li" in chip.inner_text() and "⇄" in chip.inner_text()
    page.screenshot(path=str(ARTIFACTS / "reference_scale_project_default.png"), full_page=True)


def test_visual_scale_chip_sits_in_the_star_row_not_above_the_plot(page: Page, li_in_server: str) -> None:
    _open_xrd_compare(page, li_in_server)
    page.locator(".kabal-xrd-view-select select").first.select_option(label="Phase evolution")
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()
    visual_wait.idle(page)
    chip = page.locator(".kabal-scale-chip button").first
    assert page.locator(".kabal-one-plot-card .kabal-scale-chip").count() == 0  # not in the plot card: no extra row above the plot
    card = page.locator(".kabal-one-plot-card").first.bounding_box()
    wrapper = page.locator(".kabal-one-plot-card .kabal-one-plot-wrapper").first.bounding_box()
    # round 1128 attached the XRD view toolbar to the top of an XRD plot (by design): the plot starts right under it, or at the card's
    # padding without it; the scale chip adds no row of its own (2026-12-01: this test predates the toolbar)
    bar = page.locator(".kabal-one-plot-card .kabal-xrd-cmp-toolbar:visible").first
    top = card["y"] if card else 0.0
    if bar.count():
        bb = bar.bounding_box()
        top = bb["y"] + bb["height"] if bb else top
    assert card and wrapper and wrapper["y"] - top <= 16, (card, wrapper, top)  # the plot starts at the card's padding / under the bar
    cb = chip.bounding_box()
    assert cb and 20 <= cb["height"] <= 34, cb
    assert page.locator(".kabal-expanded-actions .kabal-scale-chip").count() == 1  # in the existing Close / ☆ row
