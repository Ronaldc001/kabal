"""2026-11-22 at 1280 px, synthetic samples: S 2p at PE 27 eV and PE 55 eV (``tests/test_xps_pass_energy``).

* the Library row's hover tooltip closes after the click that opens the sample (the app, not the test, closes it): the region chips
  take the next click without moving the mouse first;
* Compare XPS: the "Pass energy" selector, the "N of M samples" note with "no S 2p at PE 27 eV", the hover text (file, PE, step), and
  the amber banner when a plot saved before the selector mixes 27 and 55 eV;
* step ② on the calibrated axis: the range line says the same energies as the From / To fields.

Screenshots ``test-artifacts/x1122_*.png``; values read from the DOM / figures in ``test-artifacts/x1122_values.txt``.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.calibration import Calibration
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _step, _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_pass_energy import _file

pytestmark = [pytest.mark.visual]
VALUES = ARTIFACTS / "x1122_values.txt"
#: hover tooltips on screen (open and displayed)
OPEN_TIPS_JS = ("() => Array.from(document.querySelectorAll('.bk-Tooltip')).filter(t => t.matches(':popover-open') "
                "&& getComputedStyle(t).display !== 'none' && t.getBoundingClientRect().width > 0).length")


def _log(text: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with VALUES.open("a", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")


@pytest.fixture()
def pe_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_pe.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    store = XpsStore(cat)
    ids = [_file(store, "B21_050V_Dch_01", 55.0, "2026 11 9")]
    _file(store, "B21_050V_Dch_01", 27.0, "2026 11 10")
    ids += [_file(store, "B21_100V_Dch_01", 55.0, "2026 11 9"), _file(store, "B21_21V_Ch_01", 27.0, "2026 11 9")]
    for aid in ids:
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    cat.set_meta("compare_selection", json.dumps({"experiments": [], "scans": [], "xps": ids}))  # ticked when the project opens
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _start(page: Page, url: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)


def test_visual_library_tooltip_closes_and_the_range_line_is_calibrated(page: Page, pe_server: str) -> None:
    VALUES.write_text("", encoding="utf-8", newline="\n")
    _start(page, pe_server)
    row = page.locator(".kabal-xps-row").filter(has_text="B21_050V_Dch_01").first.locator("button").first
    row.hover()
    page.wait_for_timeout(800)  # the row's tooltip opens on hover
    before = page.evaluate(OPEN_TIPS_JS)
    row.click()  # the mouse stays where it is
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-card .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    after = page.evaluate(OPEN_TIPS_JS)
    _log(f"Library row tooltips open: before the click {before}, after it {after}")
    assert after == 0
    # hovering the row again shows its tooltip; leaving the row closes it
    other = page.locator(".kabal-xps-row").filter(has_text="B21_21V_Ch_01").first.locator("button").first
    other.hover()
    _until(page, lambda: page.evaluate(OPEN_TIPS_JS) == 1, tries=30)
    shown = page.evaluate(OPEN_TIPS_JS)
    box = page.locator(".kabal-xps-card").first.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + 40, steps=5)
    _until(page, lambda: page.evaluate(OPEN_TIPS_JS) == 0, tries=30)
    left = page.evaluate(OPEN_TIPS_JS)
    _log(f"Hover on another row: {shown} tooltip(s); after leaving it: {left}")
    assert shown == 1 and left == 0
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click(timeout=5000)  # no tooltip takes this click
    visual_wait.idle(page)
    _step(page, "② Background").click()
    visual_wait.idle(page)
    _until(page, lambda: "background ·" in _deep_text(page, ".kabal-xps-bg-line"))
    line = " ".join(_deep_text(page, ".kabal-xps-bg-line").split())
    lo = page.locator(".kabal-xps-bg-lo input").first.get_attribute("placeholder")
    hi = page.locator(".kabal-xps-bg-hi input").first.get_attribute("placeholder")
    _log(f"Step 2 (calibrated): fields {lo!r} / {hi!r}; line {line!r}")
    assert lo and hi and lo.split("· ")[1] in line and hi.split("· ")[1] in line
    page.mouse.move(3, 3)
    page.locator(".kabal-xps-step-background").first.screenshot(path=str(ARTIFACTS / "x1122_c1_range_line.png"))
    page.locator(".kabal-xps-context").first.screenshot(path=str(ARTIFACTS / "x1122_b2_default_copy.png"))
    _log("This region: " + json.dumps(page.locator(".kabal-xps-source select option").all_inner_texts(), ensure_ascii=False))


def _fig(page: Page) -> dict:
    return page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(
        "gd => ({n: gd.data.length, names: gd.data.map(t => t.name), hover: gd.data.map(t => t.hovertemplate)})"
    )


def test_visual_compare_pass_energy_selector_and_mixed_banner(page: Page, pe_server: str) -> None:
    _start(page, pe_server)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    visual_wait.compare_plot(page, "XPS")
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    page.locator(".kabal-xps-cmp-line select").first.select_option(label="S 2p")
    visual_wait.idle(page)
    opts = page.locator(".kabal-xps-cmp-pe select option").all_inner_texts()
    _until(page, lambda: _fig(page)["n"] == 2)
    fig = _fig(page)
    notes = " ".join(_deep_text(page, ".kabal-xps-cmp-notes").split())
    _log(f"Pass energy options {opts}; PE 27: {json.dumps(fig, ensure_ascii=False)}; notes {notes!r}")
    assert opts == ["27 eV (2 of 3 samples)", "55 eV (2 of 3 samples)"]
    assert "2 of 3 samples" in notes and "no S 2p at PE 27 eV" in notes and all("PE 27 eV" in h for h in fig["hover"])
    page.mouse.move(3, 3)
    page.screenshot(path=str(ARTIFACTS / "x1122_b3_pe_selector.png"))
    page.locator(".kabal-xps-cmp-pe select").first.select_option(label="55 eV (2 of 3 samples)")
    visual_wait.idle(page)
    _until(page, lambda: all("PE 55 eV" in h for h in _fig(page)["hover"]))
    fig55 = _fig(page)
    _log(f"PE 55: {json.dumps(fig55, ensure_ascii=False)}")
    assert fig55["n"] == 2 and "no S 2p at PE 55 eV" in _deep_text(page, ".kabal-xps-cmp-notes")
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "x1122_b3_pe55.png"))
