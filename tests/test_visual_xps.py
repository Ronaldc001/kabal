"""The XPS card of a sample entry in the running app (Phase 14a; redesign of 2026-11-16). Claims come from the DOM and the Plotly figure
read in the browser; screenshots are saved as ``test-artifacts/xps_card_*.png`` (``after_1280`` = the redesigned card at 1280 px)."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page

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
    store.add_acquisition(parse_phi_bytes(data, "a.spe"), data, batch="B25", state="pristine", composition="V2S3")
    # a second file of the same sample (survey + C 1s at another pass energy, like 120 next to 151): one entry, two C 1s copies
    two_files = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    store.add_acquisition(parse_phi_bytes(two_files, "a2.spe"), two_files, batch="B25")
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


def _continue_as_measured(page: Page) -> None:
    """Step ① of the guided workflow (D): keep the axis as measured, which opens ② Background."""
    page.locator(".kabal-xps-cal-skip .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "done" in (_step(page, "① Calibrate").get_attribute("class") or ""))


def _chips(page: Page, selector: str) -> list[str]:
    return [t.strip() for t in page.locator(f"{selector} .bk-btn").all_inner_texts()]


def _step(page: Page, value: str) -> Locator:
    """One item of the variant-C stepper (in the shadow root of ``ui/xps_stepper.Stepper``), by its step value."""
    return page.locator(f".kabal-xps-steps .kx-step[data-step='{value}']").first


def _step_titles(page: Page) -> list[str]:
    return [t.strip() for t in page.locator(".kabal-xps-steps .kx-step .t").all_inner_texts()]


def _until(page: Page, check, tries: int = 60) -> None:
    for _ in range(tries):  # the update arrives over the websocket
        if check():
            return
        page.wait_for_timeout(100)


@pytest.mark.parametrize("size", [(1903, 960), (1280, 720)])
def test_visual_xps_card_calibration(page: Page, xps_server: str, size: tuple[int, int]) -> None:
    _open_xps_row(page, xps_server, "B25_prist_01", size)
    if size[0] == 1280:  # a taller window so the whole card is on screen for its screenshot (the width is the one asked for)
        page.set_viewport_size({"width": 1280, "height": 1150})
        visual_wait.idle(page)
    page.mouse.move(size[0] - 5, size[1] - 5)  # no tooltip of the Library row over the card
    card = page.locator(".kabal-xps-card").first
    box = card.bounding_box()
    assert box is not None and box["width"] > 400 and box["x"] + box["width"] <= size[0] + 1
    # header chips, region chips (one per line, survey first), the guided steps with a help sentence
    chips = _deep_text(page, ".kabal-xps-header-chips")
    assert all(t in chips for t in ("Surface-only", "B25", "V2S3", "Pristine", "XPS-0001 · 2 files"))
    assert _chips(page, ".kabal-xps-region") == ["Survey", "C 1s", "S 2p"]
    _until(page, lambda: len(_step_titles(page)) == 4)
    assert _step_titles(page) == ["Calibrate", "Background", "Fit", "Quantify"]
    assert "corrects charging" in _deep_text(page, ".kabal-xps-step-help")
    assert "in 2 files" in _deep_text(page, ".kabal-xps-region-row")  # the copy in use can be chosen in the "This region" row
    assert "SAMPLE" in _deep_text(page, ".kabal-xps-sample-row").upper() and "as measured" in _deep_text(page, ".kabal-xps-sample-scope")
    info = _plot_info(page, ".kabal-xps-card")
    assert info["traces"] == 1 and info["xr"] is not None and info["xr"][0] > info["xr"][1]  # binding energy high -> low
    assert info["xr"] == pytest.approx([296.0, 276.0], abs=0.01) and "as measured" not in (info["xtitle"] or "").lower()
    assert "No calibration" in _deep_text(page, ".kabal-xps-cal-line")
    # the card fits its content: no empty box under the status line
    line_box = page.locator(".kabal-xps-cal-line").first.bounding_box()
    box = card.bounding_box()
    assert line_box is not None and box is not None and (box["y"] + box["height"]) - (line_box["y"] + line_box["height"]) <= 24
    if size[0] == 1280:  # first: an element screenshot scrolls the card into view, which moves every viewport y measured below
        card.screenshot(path=str(ARTIFACTS / "xps_card_after_1280.png"))

    def _plot_y_in_card() -> float | None:
        """The plot's top relative to the card's (independent of how far the page is scrolled)."""
        plot_box, card_box = page.locator(".kabal-xps-card .js-plotly-plot").first.bounding_box(), card.bounding_box()
        return None if plot_box is None or card_box is None else plot_box["y"] - card_box["y"]

    plot_before = _plot_y_in_card()
    # the calibration chip opens a small popover over the plot (the plot does not move)
    page.locator(".kabal-xps-cal-chip button").first.click()
    page.wait_for_selector(".kabal-xps-cal-popover", state="visible", timeout=10000)
    pop = page.locator(".kabal-xps-cal-popover").first.bounding_box()
    plot_open = _plot_y_in_card()
    assert pop is not None and plot_before is not None and plot_open is not None
    # it floats over what is under the Sample / This region box (2026-11-21, third round: the "Acquisition details" row comes first)
    under = page.locator(".kabal-xps-details-btn").first.bounding_box()
    assert under is not None and plot_open == pytest.approx(plot_before, abs=1) and pop["y"] + pop["height"] > under["y"]
    done = page.locator(".kabal-xps-cal-done").first.bounding_box()
    assert done is not None and done["y"] + done["height"] <= pop["y"] + pop["height"]  # the box holds its fields (no overflow)
    page.locator(".kabal-xps-ref select").first.select_option(label="C 1s (adventitious carbon)")
    visual_wait.idle(page)
    shifted = None
    for _ in range(50):
        shifted = _plot_info(page, ".kabal-xps-card")
        if shifted["xr"] and abs(shifted["xr"][0] - 298.8) < 0.05:
            break
        page.wait_for_timeout(100)
    assert shifted is not None and shifted["xr"] == pytest.approx([298.8, 278.8], abs=0.02)
    assert page.locator(".kabal-xps-ref-value input").first.input_value() == "284.8"
    _until(page, lambda: "284.8 eV" in _deep_text(page, ".kabal-xps-cal-chip"))
    assert "Calibration: C 1s → 284.8 eV" in _deep_text(page, ".kabal-xps-cal-chip")
    cal = _deep_text(page, ".kabal-xps-cal-line")
    assert "ΔE = +2.80 eV" in cal and "every region of the sample (2 files)" in cal
    if size[0] == 1280:
        card.screenshot(path=str(ARTIFACTS / "xps_card_after_1280_popover.png"))
    page.locator(".kabal-xps-cal-done button").first.click()
    page.wait_for_selector(".kabal-xps-cal-popover", state="hidden", timeout=10000)
    # an internal peak: narrow regions only, the value box empty with its placeholder (never NaN)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    visual_wait.idle(page)
    sw, iw = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
    assert sw <= iw  # no horizontal page scroll
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"xps_card_after_{size[0]}_page.png"))


def test_visual_xps_edit_info_drawer_check_sign_and_flip(page: Page, xps_server: str) -> None:
    _open_xps_row(page, xps_server, "B25_013V_Dch_01", (1280, 720))
    chips = _deep_text(page, ".kabal-xps-header-chips")
    assert "check sign" in chips and "0.13 V" in chips
    page.locator(".kabal-xps-edit button").first.click()
    page.wait_for_selector(".kabal-drawer-edit-xps", state="visible", timeout=10000)
    note = _deep_text(page, ".kabal-xps-sample-note")
    assert "check sign" in note and "from name, unconfirmed" in note
    page.mouse.move(5, 700)
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xps_card_after_1280_drawer.png"))
    page.locator(".kabal-xps-flip button").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "check sign" not in _deep_text(page, ".kabal-xps-sample-note"))
    assert "check sign" not in _deep_text(page, ".kabal-xps-sample-note")
    assert float(page.locator(".kabal-xps-pot input").first.input_value()) == pytest.approx(-0.13)
    _until(page, lambda: "−0.13 V" in _deep_text(page, ".kabal-xps-header-chips"))
    chips = _deep_text(page, ".kabal-xps-header-chips")
    assert "−0.13 V" in chips and "check sign" not in chips


def test_visual_xps_switching_entries_updates_the_region_lists(page: Page, xps_server: str) -> None:
    """User's bug report: the region and calibration lists must follow the opened sample in the browser."""
    _open_xps_row(page, xps_server, "B25_two_regions", (1903, 960))
    assert _chips(page, ".kabal-xps-region") == ["Survey", "C 1s"]
    page.locator(".kabal-xps-row").filter(has_text="B25_prist_01").first.locator("button").first.click()
    visual_wait.idle(page)
    _until(page, lambda: len(_chips(page, ".kabal-xps-region")) == 3)
    assert _chips(page, ".kabal-xps-region") == ["Survey", "C 1s", "S 2p"]
    page.locator(".kabal-xps-cal-chip button").first.click()
    page.wait_for_selector(".kabal-xps-cal-popover", state="visible", timeout=10000)
    page.locator(".kabal-xps-ref select").first.select_option(label="Internal peak")
    visual_wait.idle(page)

    def ref_options() -> list[str]:
        loc = page.locator(".kabal-xps-ref-region select")
        return list(loc.first.evaluate("s => [...s.options].map(o => o.text)")) if loc.count() else []

    _until(page, lambda: len(ref_options()) == 3)
    # narrow regions only, never the survey; C 1s is in two files, so both copies are offered
    assert ref_options() == ["C 1s · file XPS-0001 · PE 27 eV", "C 1s · file XPS-0002 · PE 27 eV", "S 2p"]
    value = page.locator(".kabal-xps-ref-value input").first
    assert value.input_value() == "" and value.get_attribute("placeholder") == "BE of the peak, eV"
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xps_card_after_switch.png"))
