"""Phase 14e in the running app, on the user's real depth profile 163 (``tests/data/xps/``, git-ignored; skipped when absent): the
"Depth profile" view of the card at 1280 px (``test-artifacts/xps_profile_1280_*.png``). Claims come from the DOM and the Plotly
figures read in the browser."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core.xps.formats_phi import parse_phi_file
from kabal.core.xps.profile import MONATOMIC_AR_NOTE
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from tests import visual_wait
from tests.test_visual_xps import _open_xps_row, _until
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
FILE_163 = DATA / "Ronal_01_163_17_B21_05V_Dch_02_1.pro"
pytestmark = [pytest.mark.visual, pytest.mark.skipif(not FILE_163.exists(), reason="user XPS files not present")]
SIZE = (1280, 2400)


@pytest.fixture()
def profile_server(tmp_path: Path) -> Generator[str, None, None]:
    path = tmp_path / "xps_profile.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    aid = store.add_acquisition(parse_phi_file(FILE_163), FILE_163.read_bytes(), batch="B21", state="discharged", group=False).acq_id
    key = next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")
    store.detect_fit(aid, key)  # the template: Detect peaks on cycle 0 (as step ③ would)
    db.close()
    srv, url = _serve(path)
    try:
        yield url
    finally:
        _stop(srv)


def _shot(page: Page, name: str) -> None:
    page.mouse.move(SIZE[0] - 5, SIZE[1] - 5)
    page.locator(".kabal-xps-card").first.screenshot(path=str(ARTIFACTS / name))


def test_visual_depth_profile_view(page: Page, profile_server: str) -> None:
    _open_xps_row(page, profile_server, "B21_05V_Dch_02", (1280, 720))
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    visual_wait.idle(page)
    assert "cycle 0 of 4 (the template)" in _deep_text(page, ".kabal-xps-region-row")
    assert "Sputtered" in _deep_text(page, ".kabal-xps-header-chips")
    page.locator(".kabal-xps-region .bk-btn").filter(has_text="S 2p").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-xps-view .bk-btn").filter(has_text="Depth profile").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-xps-profile", state="visible", timeout=15000)
    _until(page, lambda: page.locator(".kabal-xps-profile .js-plotly-plot").count() >= 2, tries=100)
    header = _deep_text(page, ".kabal-xps-profile-header")
    assert "Ar+ '2kV2x2_1myA'" in header and MONATOMIC_AR_NOTE in header and "unverified" in header
    cycles = _plot_info(page, ".kabal-xps-profile-cycles")
    assert cycles["names"] == [f"Sputter cycle {i} · {t} s (unverified)" for i, t in enumerate((90, 180, 270, 360))]
    trend = _plot_info(page, ".kabal-xps-profile-trend")
    assert trend["names"] == ["C 1s", "O 1s", "S 2p", "Cl 2p", "P 2p"]
    assert "Cycle" in _deep_text(page, ".kabal-xps-profile-table") and "unverified" in _deep_text(page, ".kabal-xps-profile-table")
    assert not page.locator(".kabal-xps-steps").first.is_visible()  # the guided steps are hidden in this view
    _shot(page, "xps_profile_1280_view.png")
    page.locator(".kabal-xps-profile-fit .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: "cycles fitted" in _deep_text(page, ".kabal-xps-profile-fit-status"), tries=150)
    assert "✓ 4 cycles fitted" in _deep_text(page, ".kabal-xps-profile-fit-status")
    _until(page, lambda: page.locator(".kabal-xps-profile-shares .js-plotly-plot").count() == 1, tries=100)
    shares = _plot_info(page, ".kabal-xps-profile-shares")
    assert shares["names"] == ["S 2p #1", "S 2p #2", "S 2p #3"]  # no chemical-state names yet: one series per component
    assert "χ²/dof" in _deep_text(page, ".kabal-xps-profile-table")
    _shot(page, "xps_profile_1280_fitted.png")
