"""Visual (Phase 12b): the Current section, a voltage profile coloured by current and the Rate capability card, on the user's real rate
cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent). 1C = LFP 170 mAh/g (composition dictionary) × 1.7 mg.

Saved images (``test-artifacts/``): ``rate_current_section.png`` (the Experiment control bar), ``rate_profile_by_current.png`` (the
Voltage profile card, Colour by: Current), ``rate_summary_card.png`` / ``rate_summary_row.png`` (the Rate capability card and its step
table) and ``rate_current_analyze.png`` (the Analyze side panel with the Current section open). The values asserted are read from the
DOM and the Plotly figures in the browser; ``rate_12b_values.txt`` lists them."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

DATA = Path("tests/data/rate_bcd")
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"

pytestmark = [
    pytest.mark.visual,
    pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/"),
]

CHIPS = ["All", "2 µA · C/145", "5 µA · C/58", "10 µA · C/29", "20 µA · C/14", "post-rate · 1 µA · C/289"]
PROFILE = ".kabal-plot-card:has-text('Voltage profile')"
RATE = ".kabal-rate-card"


@pytest.fixture
def server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = tmp_path / "rate.batdb"
    db = ProjectDatabase.create_new(db_file)
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files(sorted(p for p in DATA.iterdir() if p.is_file()), skip_format_duplicates=True)
        assert not res.failed_files, res.failed_files
        catalog.set_composition_capacities({"LFP": 170.0})
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def _open_experiment(page: Page, url: str) -> None:
    _open_app(page, url, (1600, 1000))
    page.locator(".kabal-exp-row").first.locator("button").first.click()
    visual_wait.idle(page)
    page.mouse.move(1590, 990)  # away from the Library row: its tooltip must not cover the images
    page.locator(".kabal-current-bar-bar").first.wait_for(state="visible", timeout=20000)


def _wait_figure(page: Page, selector: str, js_ready: str) -> None:
    plot = page.locator(f"{selector} .js-plotly-plot").first
    plot.wait_for(state="visible", timeout=20000)
    for _ in range(80):
        if plot.evaluate(f"gd => !!({js_ready})"):
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"figure of {selector} not ready: {js_ready}")


def test_visual_current_section_profile_by_current_and_rate_card(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _open_experiment(page, server)
    chips = page.locator(".kabal-current-bar-chips .bk-btn").all_inner_texts()
    bar = page.locator(".kabal-exp-controls-bar").first
    bar.screenshot(path=str(ARTIFACTS / "rate_current_section.png"))
    assert [c.strip() for c in chips] == CHIPS, chips

    page.locator(".kabal-current-bar-colour .bk-btn", has_text="Current").first.click()
    visual_wait.idle(page)
    _wait_figure(page, PROFILE, "gd.data && gd.data.filter(t => t.showlegend).length === 5")
    profile = page.locator(f"{PROFILE} .js-plotly-plot").first.evaluate(
        """gd => ({
            legend: gd.data.filter(t => t.showlegend).map(t => [t.name, t.line.color]),
            colorbar: gd.data.some(t => t.marker && t.marker.showscale),
        })"""
    )
    page.mouse.move(1590, 990)
    page.wait_for_timeout(300)
    page.locator(PROFILE).first.screenshot(path=str(ARTIFACTS / "rate_profile_by_current.png"))
    assert [n for n, _c in profile["legend"]] == CHIPS[1:], profile
    assert len({c for _n, c in profile["legend"]}) == 5 and not profile["colorbar"], profile

    page.locator(RATE).first.scroll_into_view_if_needed()
    _wait_figure(page, RATE, "gd.layout && gd.layout.xaxis && gd.layout.xaxis.ticktext")
    page.wait_for_timeout(300)
    summary = page.locator(f"{RATE} .js-plotly-plot").first.evaluate(
        """gd => ({
            ticks: gd.layout.xaxis.ticktext, type: gd.layout.xaxis.type,
            traces: gd.data.filter(t => t.x && t.x.length && t.x[0] !== null).map(t => [t.name || '', t.x.length, t.mode]),
            notes: (gd.layout.annotations || []).map(a => a.name),
            y2: !!gd.layout.yaxis2,
        })"""
    )
    page.locator(RATE).first.screenshot(path=str(ARTIFACTS / "rate_summary_card.png"))
    page.locator(".kabal-exp-grid-row-rate").first.screenshot(path=str(ARTIFACTS / "rate_summary_row.png"))
    rows = page.locator(".kabal-rate-steps-table tr.kabal-rate-step-row").all_inner_texts()
    (ARTIFACTS / "rate_12b_values.txt").write_text(
        "\n".join(repr(x) for x in (chips, profile, summary, rows)), encoding="utf-8"
    )
    assert summary["type"] == "log" and summary["ticks"] == ["C/289", "C/145", "C/58", "C/29", "C/14"], summary
    assert "no-capacity-4" in summary["notes"] and summary["y2"], summary
    assert len(rows) == 5 and "post-rate" in rows[-1], rows


def test_visual_current_section_in_the_analyze_view(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _open_experiment(page, server)
    page.locator(f"{PROFILE} .kabal-expand-btn button").first.click()
    visual_wait.idle(page)
    section = ".kabal-sec-current:visible"
    page.locator(section).first.wait_for(state="visible", timeout=20000)
    page.locator(f"{section} .kabal-xrd-section-toggle button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    chips = page.locator(f"{section} .kabal-current-chips .bk-btn").all_inner_texts()
    page.mouse.move(1590, 990)
    page.wait_for_timeout(300)
    page.locator(".kabal-cycling-controls:visible").first.screenshot(path=str(ARTIFACTS / "rate_current_analyze.png"))
    assert [c.strip() for c in chips] == CHIPS, chips
