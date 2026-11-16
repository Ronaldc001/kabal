"""Phase 14c in the running app, on the user's real files (``tests/data/xps/``, git-ignored; skipped when absent): the Fit step of
the XPS card at 1280 px. "Detect peaks" is clicked in the browser on 149 S 2p and 149 Ti 2p; claims come from the Plotly figure and
the DOM; screenshots ``test-artifacts/xps_fit_1280_s2p.png`` and ``xps_fit_1280_ti2p.png`` (and ``_doublets`` for the table popover).
14d: a chemical-state name is given in the details panel and step ④ Quantify is shown (``xps_quant_1280_ti2p.png``); no sensitivity
factor is entered (the app assumes none), so the card says atomic % waits for them."""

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
from tests.test_visual_xps import _continue_as_measured, _open_xps_row, _until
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


@pytest.fixture()
def real_xps_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_real.batdb"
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


def _fit_region(page: Page, line: str) -> dict:
    page.locator(".kabal-xps-region .bk-btn").filter(has_text=line).first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-fit-detect .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Envelope" in _plot_info(page, ".kabal-xps-card")["names"], tries=100)
    return _plot_info(page, ".kabal-xps-card")


def test_visual_xps_fit_step_on_real_s2p_and_ti2p(page: Page, real_xps_server: str) -> None:
    _open_xps_row(page, real_xps_server, "B25_prist_01", (1280, 720))
    page.set_viewport_size({"width": 1280, "height": 2100})
    visual_wait.idle(page)
    _continue_as_measured(page)
    page.locator(".kabal-xps-steps .bk-btn").filter(has_text="Fit").first.click()
    visual_wait.idle(page)
    assert "Coming in step" not in _deep_text(page, ".kabal-xps-step-help")
    page.locator(".kabal-xps-info .bk-btn").first.click()  # the longer explanations sit behind ⓘ (D)
    visual_wait.idle(page)
    _until(page, lambda: "Detect peaks: finds the peaks" in _deep_text(page, ".kabal-xps-fit-help"))
    assert "Detect peaks: finds the peaks" in _deep_text(page, ".kabal-xps-fit-help")
    page.locator(".kabal-xps-info .bk-btn").first.click()
    visual_wait.idle(page)

    info = _fit_region(page, "S 2p")
    assert info["names"][0] == "Data − background" and info["names"][-2:] == ["Envelope", "Residual"]
    n_s = len(info["names"]) - 3
    assert n_s == 3 and all("(2p3/2 + 2p1/2)" in n for n in info["names"][1:-2])  # 3 sulfur doublets (golden test)
    metrics = _deep_text(page, ".kabal-xps-fit-metrics")
    assert "R² 0.999" in metrics and "Abbe" in metrics and "weighted for counting noise" in metrics
    table = _deep_text(page, ".kabal-xps-fit-table")
    assert all(f"S 2p #{k}" in table for k in (1, 2, 3)) and "Δ 1.18 eV · 2:1" in table  # every row drawn
    page.mouse.move(1275, 2095)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / "xps_fit_1280_s2p.png"))

    info = _fit_region(page, "Ti 2p")
    assert len(info["names"]) - 3 == 2  # two Ti 2p doublets (golden test)
    assert "Ti 2p #1" in _deep_text(page, ".kabal-xps-fit-table") and "FWHM ×" in _deep_text(page, ".kabal-xps-fit-table")
    models = _deep_text(page, ".kabal-xps-fit-models-box")
    assert "1 doublet · BIC" in models and "2 doublets · BIC" in models and "ΔBIC" in models  # the user's 1-or-2 question
    assert "not calibrated" in _deep_text(page, ".kabal-xps-fit-metrics")  # this test sample has no calibration
    page.mouse.move(1275, 2095)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / "xps_fit_1280_ti2p.png"))

    page.locator(".kabal-xps-fit-doublets .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Ti 2p" in _deep_text(page, ".kabal-xps-doublet-popover"))
    pop = _deep_text(page, ".kabal-xps-doublet-popover")
    assert all(t in pop for t in ("S 2p", "P 2p", "Cl 2p", "V 2p", "Ti 2p", "separate")) and "NaN" not in pop
    page.locator(".kabal-xps-doublet-popover").first.screenshot(path=str(ARTIFACTS / "xps_fit_1280_doublets.png"))


def test_visual_xps_quantify_step_on_real_ti2p(page: Page, real_xps_server: str) -> None:
    """14d, in its own test (the fit test above runs close to the 60-s limit)."""
    _open_xps_row(page, real_xps_server, "B25_prist_01", (1280, 720))
    page.set_viewport_size({"width": 1280, "height": 2100})
    visual_wait.idle(page)
    _continue_as_measured(page)
    page.locator(".kabal-xps-steps .bk-btn").filter(has_text="Fit").first.click()
    visual_wait.idle(page)
    _fit_region(page, "Ti 2p")
    # name the selected component (Ti 2p #1) in its details, then step ④
    page.locator(".kabal-xps-fit-state select").first.select_option("Ti–S")
    visual_wait.idle(page)
    _until(page, lambda: "Ti–S" in _deep_text(page, ".kabal-xps-fit-table"))
    page.locator(".kabal-xps-steps .bk-btn").filter(has_text="Quantify").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "Ti–S" in _deep_text(page, ".kabal-xps-quant-region"))
    region = _deep_text(page, ".kabal-xps-quant-region")
    assert "Ti 2p #2 (no name)" in region and "Share (%)" in region
    sample = _deep_text(page, ".kabal-xps-quant-sample")
    assert all(line in sample for line in ("S 2p", "Ti 2p", "C 1s", "Li 1s")) and "Survey" not in sample
    assert "No atomic %: no sensitivity factor entered yet" in _deep_text(page, ".kabal-xps-quant-sample-note")
    assert "Ti–S" in _deep_text(page, ".kabal-xps-quant-species")
    page.mouse.move(1275, 2095)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / "xps_quant_1280_ti2p.png"))
