"""Visual (Phase 12b, rounds 1 and 2): the controls bar, the Capacity & CE card with every rate step, a voltage profile coloured by current
and the Rate capability card, on the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent). 1C = LFP
170 mAh/g (composition dictionary) × 1.7 mg.

Saved images (``test-artifacts/``): ``rate_controls_bar.png`` (Cycles | Direction | Units | Current, Colour by), ``rate_capacity_all_steps.png``
(Capacity & CE with every step, also after Cycles = Last), ``rate_profile_by_current.png``, ``rate_summary_row.png`` and
``rate_current_analyze.png`` (the Analyze side panel). The values asserted are read from the DOM and the Plotly figures in the browser;
``rate_12b_values.txt`` lists them."""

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

CHIPS = ["All", "2 µA · C/150", "5 µA · C/58", "10 µA · C/29", "20 µA · C/14", "post-rate · 1 µA · C/290"]
PROFILE = ".kabal-plot-card:has-text('Voltage profile')"
CAPACITY = ".kabal-plot-card:has-text('Capacity & efficiency')"
RATE = ".kabal-rate-card"
BAR = ".kabal-exp-controls-bar"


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


def _capacity_info(page: Page) -> dict:
    return page.locator(f"{CAPACITY} .js-plotly-plot").first.evaluate(
        r"""gd => ({
            labels: (gd.layout.annotations || []).filter(a => /^rate-step-\d+$/.test(a.name || '')).map(a => a.text),
            notes: (gd.layout.annotations || []).filter(a => /-note$/.test(a.name || '')).map(a => a.text),
            cycles: [...new Set(gd.data.filter(t => t.x && t.x.length && t.x[0] !== null && !t.yaxis).flatMap(t => t.x))].sort((a, b) => a - b),
            legend: gd.data.filter(t => t.showlegend).map(t => t.name),
        })"""
    )


def test_visual_controls_capacity_all_steps_and_profile_by_current(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _open_experiment(page, server)
    chips = [c.strip() for c in page.locator(".kabal-current-bar-chips .bk-btn").all_inner_texts()]
    chips = [c.removeprefix("✓ ").strip() for c in chips]
    # one control style: chips, Cycles and Colour by have one height; every group label sits on one line box
    def heights(sel: str) -> list[int]:
        return page.locator(f"{BAR} {sel}").evaluate_all("els => els.map(e => Math.round(e.getBoundingClientRect().height)).filter(h => h > 0)")

    geo = {"chip": heights(".kabal-current-chip .bk-btn"), "cycles": heights(".kabal-cycles-mode .bk-btn"),
           "colour": heights(".kabal-current-bar-colour .bk-btn")}  # fmt: skip
    labels = page.locator(f"{BAR} .kabal-control-label").evaluate_all(
        "els => els.map(e => { const r = e.getBoundingClientRect(); return [(((e.shadowRoot || e).querySelector('span') || {}).textContent || '').trim(), Math.round(r.top), Math.round(r.height)]; })"
    )
    page.locator(BAR).first.screenshot(path=str(ARTIFACTS / "rate_controls_bar.png"))
    assert chips == CHIPS, chips
    assert geo["chip"] and geo["cycles"] and len(set(geo["chip"]) | set(geo["cycles"]) | set(geo["colour"])) == 1, geo
    names = [n for n, _t, _h in labels]
    assert names[:3] == ["Cycles", "Direction", "Units"] and "Current" in names and "Colour by" in names, labels
    first_row = [t for n, t, _h in labels if n in ("Cycles", "Direction", "Units")]
    assert max(first_row) - min(first_row) <= 1, labels  # one baseline in the first row

    # Capacity & CE: every step labelled, every cycle drawn
    _wait_figure(page, CAPACITY, "gd.layout && gd.layout.annotations && gd.layout.annotations.length")
    cap_all = _capacity_info(page)
    page.locator(CAPACITY).first.screenshot(path=str(ARTIFACTS / "rate_capacity_all_steps.png"))
    assert len(cap_all["labels"]) == 5 and cap_all["cycles"] == list(range(1, 32)), cap_all
    assert all("…" not in n for n in cap_all["legend"]), cap_all  # the full display name (wrapped), not cut

    # bug a: Cycles = Last thins the profile only; Capacity & CE keeps every cycle and every step label
    page.locator(f"{BAR} .kabal-cycles-mode .bk-btn", has_text="Last").first.click()
    visual_wait.idle(page)
    cap_last = _capacity_info(page)
    page.locator(CAPACITY).first.screenshot(path=str(ARTIFACTS / "rate_capacity_all_steps_last.png"))
    assert cap_last["labels"] == cap_all["labels"] and cap_last["cycles"] == list(range(1, 32)), cap_last
    profile_cycles = page.locator(f"{PROFILE} .js-plotly-plot").first.evaluate(
        "gd => [...new Set(gd.data.filter(t => t.customdata && t.customdata.length).map(t => +t.customdata[0][1]))].sort((a, b) => a - b)"
    )
    assert profile_cycles == [7, 13, 19, 25, 31], profile_cycles
    page.locator(f"{BAR} .kabal-cycles-mode .bk-btn", has_text="All").first.click()
    visual_wait.idle(page)

    # profile coloured by current: distinct colours, post-rate grey and dashed
    page.locator(".kabal-current-bar-colour .bk-btn", has_text="Current").first.click()
    visual_wait.idle(page)
    _wait_figure(page, PROFILE, "gd.data && gd.data.filter(t => t.showlegend).length === 5")
    profile = page.locator(f"{PROFILE} .js-plotly-plot").first.evaluate(
        "gd => gd.data.filter(t => t.showlegend).map(t => [t.name, t.line.color, t.line.dash || 'solid'])"
    )
    page.mouse.move(1590, 990)
    page.wait_for_timeout(300)
    page.locator(PROFILE).first.screenshot(path=str(ARTIFACTS / "rate_profile_by_current.png"))
    assert [n for n, _c, _d in profile] == CHIPS[1:], profile
    assert len({c for _n, c, _d in profile}) == 5 and profile[-1][1:] == ["#8a8f98", "dash"], profile

    page.locator(RATE).first.scroll_into_view_if_needed()
    _wait_figure(page, RATE, "gd.layout && gd.layout.xaxis && gd.layout.xaxis.ticktext")
    page.wait_for_timeout(300)
    summary = page.locator(f"{RATE} .js-plotly-plot").first.evaluate("gd => ({ticks: gd.layout.xaxis.ticktext})")
    page.locator(".kabal-exp-grid-row-rate").first.screenshot(path=str(ARTIFACTS / "rate_summary_row.png"))
    (ARTIFACTS / "rate_12b_values.txt").write_text(
        "\n".join(repr(x) for x in (chips, geo, labels, cap_all, cap_last, profile_cycles, profile, summary)), encoding="utf-8"
    )
    assert summary["ticks"] == ["C/290", "C/150", "C/58", "C/29", "C/14"], summary


def test_visual_current_section_in_the_analyze_view(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _open_experiment(page, server)
    page.locator(f"{PROFILE} .kabal-expand-btn button").first.click()
    visual_wait.idle(page)
    section = ".kabal-sec-current:visible"
    page.locator(section).first.wait_for(state="visible", timeout=20000)
    page.locator(f"{section} .kabal-xrd-section-toggle button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    chips = [c.strip().removeprefix("✓ ").strip() for c in page.locator(f"{section} .kabal-current-chips .bk-btn").all_inner_texts()]
    cycles = [c.strip().removeprefix("✓ ").strip() for c in page.locator(".kabal-sec-cycles:visible .kabal-cycles-mode .bk-btn").all_inner_texts()]
    page.mouse.move(1590, 990)
    page.wait_for_timeout(300)
    page.locator(".kabal-cycling-controls:visible").first.screenshot(path=str(ARTIFACTS / "rate_current_analyze.png"))
    assert chips == CHIPS, chips
    assert cycles == ["All", "First", "Last", "One", "Pick..."], cycles
