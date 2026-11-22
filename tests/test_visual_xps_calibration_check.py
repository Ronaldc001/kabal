"""2026-11-22 at 1280 px: the XPS "Calibration check" in Compare, on synthetic samples (``tests/test_xps_calibration_check``): three
alike, one with a wide C 1s, one at PE 55 eV, one calibrated on Cl 2p with a preset (one amber flag each).

Screenshot ``test-artifacts/x1122b_calibration_check.png``; the table's text in ``test-artifacts/x1122b_values.txt``.
"""

from __future__ import annotations

import json
from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.calibration import Calibration
from kabal.core.xps.presets import make_preset
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)
from tests.test_xps_calibration_check import add_sample

pytestmark = [pytest.mark.visual]
VALUES = ARTIFACTS / "x1122b_values.txt"


@pytest.fixture()
def check_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_calcheck.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    store = XpsStore(cat)
    ids = [add_sample(store, f"B21_0{i}V_Dch_01") for i in range(1, 4)]
    ids += [add_sample(store, "B21_wide_Dch_01", c1s_fwhm=1.8), add_sample(store, "B21_pe55_Dch_01", pe=55.0)]
    for aid in ids:
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    other = add_sample(store, "B21_cl_Dch_01")
    key = next(r.key for r in store.sample_regions(other) if r.line == "Cl 2p")
    store.set_calibration(other, make_preset("Cl 2p3/2 (LPSCl)", "Cl 2p", 198.6, "own measurement").calibration(key))
    cat.set_meta("compare_selection", json.dumps({"experiments": [], "scans": [], "xps": [*ids, other]}))
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def test_visual_compare_calibration_check(page: Page, check_server: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 1000})
    page.goto(check_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-xps-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    visual_wait.compare_plot(page, "XPS")
    page.wait_for_selector(".kabal-xps-compare-box", state="visible", timeout=15000)
    btn = page.locator(".kabal-xps-cmp-calcheck-btn button").first
    btn.scroll_into_view_if_needed()
    btn.click()
    visual_wait.idle(page)
    _until(page, lambda: "Spread of the calibrated" in _deep_text(page, ".kabal-xps-cmp-calcheck"))
    text = " ".join(_deep_text(page, ".kabal-xps-cmp-calcheck").split())
    ARTIFACTS.mkdir(exist_ok=True)
    VALUES.write_text(text + "\n", encoding="utf-8", newline="\n")
    assert "FWHM 50 % above the median" in text and "pass energy 55 eV, the majority is at 27 eV" in text
    assert "method / reference differs from the majority (C 1s)" in text and "median FWHM: 1.20 eV" in text
    page.mouse.move(3, 3)
    box = page.locator(".kabal-xps-cmp-calcheck-box").first
    box.scroll_into_view_if_needed()
    box.screenshot(path=str(ARTIFACTS / "x1122b_calibration_check.png"))
