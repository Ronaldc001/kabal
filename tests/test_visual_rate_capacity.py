"""Visual (Phase 12a): the Capacity & efficiency card of the user's real rate-capability cell (``tests/data/rate_bcd/``, git-ignored).

The five BCD files and the final PEIS are imported into one experiment; the card must show the rate steps detected from the current:
a dotted separator between consecutive steps and one label per step above the plot, the last step named *post-rate* (12b). The figure layout
is read from the browser (annotations and shapes of the Plotly figure) and the card is saved as
``test-artifacts/rate_capacity_card.png``. Skipped when the real files are absent."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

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

CARD = ".kabal-plot-card:has-text('Capacity & efficiency')"


@pytest.fixture
def server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = tmp_path / "rate.batdb"
    db = ProjectDatabase.create_new(db_file)
    try:
        res = ImportService(db).import_files(sorted(p for p in DATA.iterdir() if p.is_file()), skip_format_duplicates=True)
        assert not res.failed_files, res.failed_files
        assert len(res.imported_experiment_ids) == 1
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_capacity_card_shows_the_rate_steps(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _open_app(page, server, (1600, 960))
    page.locator(".kabal-exp-row").first.locator("button").first.click()
    visual_wait.idle(page)
    plot = page.locator(f"{CARD} .js-plotly-plot").first
    plot.wait_for(state="visible", timeout=20000)
    for _ in range(50):  # the figure arrives after the card
        if plot.evaluate("gd => !!(gd.layout && gd.layout.annotations && gd.layout.annotations.length)"):
            break
        page.wait_for_timeout(100)
    visual_wait.idle(page)
    info = plot.evaluate(
        r"""gd => ({
            labels: (gd.layout.annotations || []).filter(a => /^rate-step-\d+$/.test(a.name || '')).map(a => a.text),
            notes: (gd.layout.annotations || []).filter(a => /^rate-step-\d+-note$/.test(a.name || '')).map(a => a.name),
            separators: (gd.layout.shapes || []).filter(s => s.type === 'line' && s.line && s.line.dash === 'dot').map(s => s.x0),
            top: gd._fullLayout.margin.t,
        })"""
    )
    page.screenshot(path=str(ARTIFACTS / "rate_capacity_page_hover.png"))  # the mouse still on the Library row that was clicked
    page.mouse.move(1590, 950)  # away from the Library row: its hover tooltip must not cover the card in the saved image
    page.wait_for_timeout(400)
    page.locator(CARD).first.screenshot(path=str(ARTIFACTS / "rate_capacity_card.png"))
    page.screenshot(path=str(ARTIFACTS / "rate_capacity_page.png"))
    head = page.locator(f"{CARD} .kabal-plot-card-header").first
    header = {
        "text": head.inner_text(),
        "header_box": head.bounding_box(),
        "card_box": page.locator(CARD).first.bounding_box(),
        "scroll_vs_client": head.evaluate("el => [el.scrollWidth, el.clientWidth]"),
    }
    (ARTIFACTS / "rate_capacity_card.txt").write_text(repr(info) + "\n" + repr(header), encoding="utf-8")
    # Phase 12b: 1 µA after 2 … 20 µA does not return to the first current: post-rate (no recovery); 20 µA has no usable capacity
    assert info["labels"] == ["2 µA", "5 µA", "10 µA", "20 µA", "1 µA<br><i>post-rate</i>"], info
    assert info["notes"] == ["rate-step-4-note"], info
    # separators between steps 1|2 ... 4|5: at the half-cycle before the first cycle of each next step
    assert len(info["separators"]) == 4, info
    assert info["separators"] == sorted(info["separators"]), info
    assert info["top"] >= 30, info  # room for the labels above the plot
