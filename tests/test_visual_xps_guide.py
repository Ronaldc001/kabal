"""Review of 2026-11-16 (D, E) in the running app, on the user's real file 149 (``tests/data/xps/``, git-ignored; skipped when absent):
the guided workflow at 1280 px, one screenshot per step (``test-artifacts/xps_guide_1280_step1.png`` … ``step4``) and the labelled
survey (``xps_guide_1280_survey.png``). Claims come from the DOM and the Plotly figure."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.formats_phi import parse_phi_file
from kabal.core.xps.states import StateName
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _chips, _open_xps_row, _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _plot_info,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

DATA = Path(__file__).parent / "data" / "xps"
FILE_149 = DATA / "Ronal_01_149_12_B25_prist_01.spe"
pytestmark = [pytest.mark.visual, pytest.mark.skipif(not FILE_149.exists(), reason="user XPS files not present")]
SIZE = (1280, 2000)


@pytest.fixture()
def guide_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_guide.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    store.add_acquisition(parse_phi_file(FILE_149), FILE_149.read_bytes(), batch="B25", state="pristine")
    store.save_state_names([StateName(n) for n in ("PS4^3-", "Li2S", "polysulfide", "Ti–S", "Ti–O")])  # the user's examples
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _shot(page: Page, name: str) -> None:
    page.mouse.move(SIZE[0] - 5, SIZE[1] - 5)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / name))


def _calibrate_c1s(page: Page) -> None:
    page.locator(".kabal-xps-cal-primary .bk-btn").first.click()  # not calibrated: opens the calibration popover
    visual_wait.idle(page)
    page.locator(".kabal-xps-ref select").first.select_option(label="C 1s (adventitious carbon)")
    visual_wait.idle(page)
    _until(page, lambda: "✓ Calibrated with C 1s" in _deep_text(page, ".kabal-xps-step-status"), tries=100)
    page.locator(".kabal-xps-cal-done .bk-btn").first.click()
    visual_wait.idle(page)


def test_visual_guide_steps_1_and_2_and_the_survey(page: Page, guide_server: str) -> None:
    _open_xps_row(page, guide_server, "B25_prist_01", (1280, 720))
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    visual_wait.idle(page)
    assert "0 of 4 steps done" in _deep_text(page, ".kabal-xps-progress-bar")
    assert "Not calibrated yet" in _deep_text(page, ".kabal-xps-step-status")
    # the survey with its labels (E)
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="Survey").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Peak labels" in _plot_info(page, ".kabal-xps-card")["names"], tries=100)
    assert "Peak labels" in _plot_info(page, ".kabal-xps-card")["names"]
    assert "XrayDB" in _deep_text(page, ".kabal-xps-survey-note")
    _shot(page, "xps_guide_1280_survey.png")
    # step ①: calibrate with C 1s; the status says every region moves
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click()
    visual_wait.idle(page)
    _calibrate_c1s(page)
    status = _deep_text(page, ".kabal-xps-step-status")
    assert "moves every region of this sample" in status and "✓ ① Calibrate" in _chips(page, ".kabal-xps-steps")
    _shot(page, "xps_guide_1280_step1.png")
    # step ②
    page.locator(".kabal-xps-cal-primary .bk-btn").first.click()  # now "Next: ② Background →"
    visual_wait.idle(page)
    _until(page, lambda: "✓ Shirley background ready" in _deep_text(page, ".kabal-xps-step-status"), tries=100)
    assert "2 of 4 steps done" in _deep_text(page, ".kabal-xps-progress-bar")
    _shot(page, "xps_guide_1280_step2.png")


def test_visual_guide_steps_3_and_4(page: Page, guide_server: str) -> None:
    _open_xps_row(page, guide_server, "B25_prist_01", (1280, 720))
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    visual_wait.idle(page)
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click()
    visual_wait.idle(page)
    _calibrate_c1s(page)
    page.locator(".kabal-xps-steps .bk-btn").filter(has_text="Quantify").first.click()  # locked: stays, says why
    visual_wait.idle(page)
    page.locator(".kabal-xps-steps .bk-btn").filter(has_text="Fit").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-detect .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "✓ Fitted" in _deep_text(page, ".kabal-xps-step-status"), tries=150)
    status = _deep_text(page, ".kabal-xps-step-status")
    assert "✓ Fitted 3 doublets" in status and "χ²/dof" in status
    assert "Advanced: keep values fixed" in _deep_text(page, ".kabal-xps-fit-advanced")
    _shot(page, "xps_guide_1280_step3.png")
    page.locator(".kabal-xps-fit-state select").first.select_option("Li2S")
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-next .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Li2S" in _deep_text(page, ".kabal-xps-quant-region"), tries=100)
    assert "Give each component a chemical-state name" in _deep_text(page, ".kabal-xps-step-status")
    assert "3 of 4 steps done" in _deep_text(page, ".kabal-xps-progress-bar")
    _shot(page, "xps_guide_1280_step4.png")
