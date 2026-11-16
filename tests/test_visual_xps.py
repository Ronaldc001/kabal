"""Phase 14a: the XPS card of a sample entry in the running app. Claims come from the DOM and the Plotly figure read in the browser;
screenshots are saved as ``test-artifacts/xps_card_14a_<width>.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _plot_info,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)
from tests.xps_fixtures import c1s_survey_spectrum

pytestmark = [pytest.mark.visual]


def _spectrum(position: str) -> bytes:
    return c1s_survey_spectrum(282.0, s2p_centre=159.5).replace(
        b"DefectPosName: B25_035V_Dch_01", f"DefectPosName: {position}".encode()
    )


def _project(tmp_path: Path) -> Path:
    path = tmp_path / "xps.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell", batch="B25", cell_id="ZQ6")
    store = XpsStore(cat)
    data = _spectrum("B25_prist_01")
    store.add_acquisition(parse_phi_bytes(data, "a.spe"), data, batch="B25", state="pristine")
    data = _spectrum("B25_013V_Dch_01")
    tokens = {"potential": {"value": 0.13, "confirmed": False}, "state": {"value": "discharged", "confirmed": False}}
    store.add_acquisition(
        parse_phi_bytes(data, "b.spe"), data, batch="B25", state="discharged", potential_V=0.13, potential_from_filename=True,
        filename_tokens=tokens,
    )  # fmt: skip
    two = c1s_survey_spectrum(282.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_two_regions")
    store.add_acquisition(parse_phi_bytes(two, "c.spe"), two, batch="B25")  # survey + C 1s only, like files 120 and 172
    db.close()
    return path


@pytest.fixture()
def xps_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _open_xps_row(page: Page, url: str, name: str, size: tuple[int, int]) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-xps-row").filter(has_text=name).first.locator("button").first.click()
    visual_wait.idle(page)
    _wait_count(page, ".kabal-xps-card .js-plotly-plot", 1)
    visual_wait.idle(page)


@pytest.mark.parametrize("size", [(1903, 960), (1280, 720)])
def test_visual_xps_card_calibration(page: Page, xps_server: str, size: tuple[int, int]) -> None:
    _open_xps_row(page, xps_server, "B25_prist_01", size)
    card = page.locator(".kabal-xps-card").first
    box = card.bounding_box()
    assert box is not None and box["width"] > 400 and box["x"] + box["width"] <= size[0] + 1
    info = _plot_info(page, ".kabal-xps-card")
    assert info["traces"] == 1 and info["xr"] is not None and info["xr"][0] > info["xr"][1]  # binding energy high -> low
    assert info["xr"] == pytest.approx([296.0, 276.0], abs=0.01) and "as measured" not in (info["xtitle"] or "").lower()
    assert "No calibration" in _deep_text(page, ".kabal-xps-cal-line")
    page.locator(".kabal-xps-ref select").first.select_option(label="C 1s (adventitious carbon)")
    visual_wait.idle(page)
    _wait_count(page, ".kabal-xps-card .js-plotly-plot", 1)
    shifted = None
    for _ in range(50):  # the redraw arrives over the websocket
        shifted = _plot_info(page, ".kabal-xps-card")
        if shifted["xr"] and abs(shifted["xr"][0] - 298.8) < 0.05:
            break
        page.wait_for_timeout(100)
    assert shifted is not None and shifted["xr"] == pytest.approx([298.8, 278.8], abs=0.02)
    cal = _deep_text(page, ".kabal-xps-cal-line")
    assert "ΔE = +2.80 eV" in cal and "applies to every region" in cal
    sw, iw = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
    assert sw <= iw  # no horizontal page scroll
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"xps_card_14a_{size[0]}.png"))


def test_visual_xps_check_sign_and_flip(page: Page, xps_server: str) -> None:
    _open_xps_row(page, xps_server, "B25_013V_Dch_01", (1903, 960))
    note = _deep_text(page, ".kabal-xps-sample-note")
    assert "check sign" in note and "from name, unconfirmed" in note
    page.locator(".kabal-xps-flip button").first.click()
    visual_wait.idle(page)
    for _ in range(50):
        if "check sign" not in _deep_text(page, ".kabal-xps-sample-note"):
            break
        page.wait_for_timeout(100)
    assert "check sign" not in _deep_text(page, ".kabal-xps-sample-note")
    value = page.locator(".kabal-xps-pot input").first.input_value()
    assert float(value) == pytest.approx(-0.13)
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xps_card_14a_flip.png"))


def _options(page: Page, selector: str) -> list[str]:
    return list(page.locator(f"{selector} select").first.evaluate("s => [...s.options].map(o => o.text)"))


def test_visual_xps_switching_entries_updates_the_region_lists(page: Page, xps_server: str) -> None:
    """User's bug report: the region and calibration lists must follow the opened acquisition in the browser."""
    _open_xps_row(page, xps_server, "B25_two_regions", (1903, 960))
    assert _options(page, ".kabal-xps-region") == ["Survey", "C 1s"]
    page.locator(".kabal-xps-row").filter(has_text="B25_prist_01").first.locator("button").first.click()
    visual_wait.idle(page)
    for _ in range(50):  # the new options arrive over the websocket
        if len(_options(page, ".kabal-xps-region")) == 3:
            break
        page.wait_for_timeout(100)
    assert _options(page, ".kabal-xps-region") == ["Survey", "C 1s", "S 2p"]
    assert "3 regions: Survey, C 1s, S 2p" in _deep_text(page, ".kabal-xps-regions-line")
    page.locator(".kabal-xps-ref select").first.select_option(label="Internal peak")
    visual_wait.idle(page)
    for _ in range(50):
        if page.locator(".kabal-xps-ref-region select").count() and len(_options(page, ".kabal-xps-ref-region")) == 2:
            break
        page.wait_for_timeout(100)
    assert _options(page, ".kabal-xps-ref-region") == ["C 1s", "S 2p"]  # narrow regions only, never the survey
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xps_card_14a_switch.png"))
