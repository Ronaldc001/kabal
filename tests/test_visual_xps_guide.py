"""The guided workflow as variant C (2026-11-17) in the running app, on the user's real file 149 (``tests/data/xps/``, git-ignored;
skipped when absent): one screenshot per step at 1280 px (``test-artifacts/xps_guide_1280_step1_start.png``, ``…_step1.png`` …
``step4``), the calibration popover under the Sample chip (``…_step1_popover.png``) and the labelled survey
(``xps_guide_1280_survey.png``). Claims come from the DOM, bounding boxes and the Plotly figure."""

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
from kabal.ui.xps_section import STEPS
from tests import visual_wait
from tests.test_visual_xps import _open_xps_row, _step, _step_titles, _until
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


def _state(page: Page, value: str) -> str:
    """``done`` / ``todo`` / ``locked`` (+ ``now``) of one stepper item, from its class."""
    return _step(page, value).get_attribute("class") or ""


def _calibrate_c1s(page: Page, shot: str | None = None) -> None:
    page.locator(".kabal-xps-cal-primary .bk-btn").first.click()  # not calibrated: opens the calibration popover
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-cal-popover", state="visible", timeout=10000)
    page.locator(".kabal-xps-ref select").first.select_option(label="C 1s (adventitious carbon)")
    visual_wait.idle(page)
    _until(page, lambda: "✓ Calibrated with C 1s" in _deep_text(page, ".kabal-xps-step-status"), tries=100)
    # the popover floats under the chip of the Sample row, over the content below (out of the page flow)
    chip = page.locator(".kabal-xps-cal-chip").first.bounding_box()
    pop = page.locator(".kabal-xps-cal-popover").first.bounding_box()
    assert chip is not None and pop is not None and pop["y"] >= chip["y"] + chip["height"] - 1 and abs(pop["x"] - chip["x"]) <= 2
    if shot:
        _shot(page, shot)
    page.locator(".kabal-xps-cal-done .bk-btn").first.click()
    visual_wait.idle(page)


def test_visual_guide_steps_1_and_2_and_the_survey(page: Page, guide_server: str) -> None:
    _open_xps_row(page, guide_server, "B25_prist_01", (1280, 720))
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    visual_wait.idle(page)
    _until(page, lambda: len(_step_titles(page)) == 4)
    assert _step_titles(page) == ["Calibrate", "Background", "Fit", "Quantify"]
    assert "now" in _state(page, "① Calibrate") and "locked" in _state(page, "② Background")
    assert "opens after Calibrate" in _deep_text(page, ".kabal-xps-steps")
    assert "Not calibrated yet" in _deep_text(page, ".kabal-xps-step-status")
    # the four circles are one size and sit on one centre line; the box's two rows start their controls at one x
    dots = [page.locator(f".kabal-xps-steps .kx-step[data-step='{v}'] .dot").first.bounding_box() for v in STEPS]
    assert all(d is not None and abs(d["width"] - 28) < 0.6 and abs(d["height"] - 28) < 0.6 for d in dots)
    assert max(d["y"] for d in dots) - min(d["y"] for d in dots) < 0.6
    chip = page.locator(".kabal-xps-cal-chip").first.bounding_box()
    src = page.locator(".kabal-xps-source-text").first.bounding_box()
    assert chip is not None and src is not None and abs(chip["x"] - src["x"]) <= 1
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
    _shot(page, "xps_guide_1280_step1_start.png")
    _calibrate_c1s(page, "xps_guide_1280_step1_popover.png")
    status = _deep_text(page, ".kabal-xps-step-status")
    assert "moves every region of this sample" in status and "done" in _state(page, "① Calibrate")
    assert "moves all 8 regions by" in _deep_text(page, ".kabal-xps-sample-scope")
    assert "shift +" in _deep_text(page, ".kabal-xps-steps")
    _shot(page, "xps_guide_1280_step1.png")
    # step ②
    page.locator(".kabal-xps-cal-primary .bk-btn").first.click()  # now "Next: ② Background →"
    visual_wait.idle(page)
    _until(page, lambda: "✓ Shirley background ready" in _deep_text(page, ".kabal-xps-step-status"), tries=100)
    assert "now" in _state(page, "② Background") and "done" in _state(page, "② Background")
    assert "Shirley" in _deep_text(page, ".kabal-xps-steps") and "locked" in _state(page, "④ Quantify")
    _shot(page, "xps_guide_1280_step2.png")


def test_visual_guide_steps_3_and_4(page: Page, guide_server: str) -> None:
    _open_xps_row(page, guide_server, "B25_prist_01", (1280, 720))
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    visual_wait.idle(page)
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click()
    visual_wait.idle(page)
    _calibrate_c1s(page)
    _step(page, "④ Quantify").click(force=True)  # locked (aria-disabled): stays, says why
    visual_wait.idle(page)
    assert "now" not in _state(page, "④ Quantify")
    _step(page, "③ Fit").click()
    visual_wait.idle(page)
    _until(page, lambda: "now" in _state(page, "③ Fit"))
    page.locator(".kabal-xps-fit-detect .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "✓ Fitted" in _deep_text(page, ".kabal-xps-step-status"), tries=150)
    status = _deep_text(page, ".kabal-xps-step-status")
    assert "✓ Fitted 3 doublets" in status and "χ²/dof" in status
    page.locator(".kabal-xps-fit-advanced-toggle").first.click()  # round 1124: collapsed until asked for
    visual_wait.idle(page)
    grid = _deep_text(page, ".kabal-xps-fit-advanced")  # round 1122g: the constraints grid of the details card
    assert all(t in grid.upper() for t in ("CENTRE", "FWHM", "AREA", "DOUBLET")), grid
    assert "Fit quality" in _deep_text(page, ".kabal-xps-fit-quality")
    assert "3 doublets · χ²/dof" in _deep_text(page, ".kabal-xps-steps")
    assert "Expected noise ±2σ" in _plot_info(page, ".kabal-xps-card")["names"]
    assert "A good fit: residual inside the band" in _deep_text(page, ".kabal-xps-residual-help")
    _shot(page, "xps_guide_1280_step3.png")
    page.locator(".kabal-xps-fit-state select").first.select_option("Li2S")
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-next .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Li2S" in _deep_text(page, ".kabal-xps-quant-region"), tries=100)
    assert "Give each component a chemical-state name" in _deep_text(page, ".kabal-xps-step-status")
    assert "done" in _state(page, "③ Fit") and "now" in _state(page, "④ Quantify")
    assert "without a name" in _deep_text(page, ".kabal-xps-steps")
    _shot(page, "xps_guide_1280_step4.png")
