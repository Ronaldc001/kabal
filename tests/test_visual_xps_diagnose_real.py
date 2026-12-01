"""Round 1124 night, local only: "Diagnose residual" on a real spectrum with a W-shaped residual (the C 1s of
``tests/data/xps/Ronal_01_155_3_B21_prist_01.spe`` after Detect peaks; the file is the user's, gitignored: the test is skipped without
it). The project is a fresh one in ``tmp_path`` with no chemical-state library, so only the shape / width / centre / background fixes
can be proposed. Screenshots: ``test-artifacts/xps_diag_real_*.png``; values read in the browser: ``xps_diag_real_values.txt``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_visual_xps import _until
from tests.test_visual_xps_1122c import _to_fit
from tests.test_visual_xps_diagnose import DEEP_TEXT_JS
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

REAL = Path(__file__).parent / "data" / "xps" / "Ronal_01_155_3_B21_prist_01.spe"


@pytest.fixture()
def real_server(tmp_path: Path) -> Generator[tuple[str, str], None, None]:
    if not REAL.is_file():
        pytest.skip("the user's real spectrum is not here (gitignored)")
    from kabal.core.xps.formats_phi import parse_phi_bytes
    from kabal.storage.xps import XpsStore

    path = tmp_path / "xps_diag_real.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    data = REAL.read_bytes()
    acq = store.add_acquisition(parse_phi_bytes(data, REAL.name), data, batch="B21")
    aid = acq.entry_id or acq.acq_id
    key = next(r.key for r in store.sample_regions(aid) if r.line.startswith("C 1s"))
    store.set_sample_setting(aid, "calibration_skipped", True)  # step ① settled: the axis as measured
    store.detect_fit(aid, key)
    name = store.require_entry(aid).name
    db.close()
    srv, url = _serve(path)
    try:
        yield url, name
    finally:
        _stop(srv)


def _shot(page: Page, css: str, name: str) -> None:
    page.mouse.move(1275, 5)
    page.locator(css).first.screenshot(path=str(ARTIFACTS / f"xps_diag_real_{name}.png"))


def test_visual_diagnose_real_w_shaped_c1s(page: Page, real_server: tuple[str, str]) -> None:
    url, name = real_server
    ARTIFACTS.mkdir(exist_ok=True)
    _to_fit(page, url, name, "C 1s")
    _until(page, lambda: "C 1s #1" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    _shot(page, ".kabal-xps-card", "before")
    page.locator(".kabal-xps-fit-diagnose .bk-btn").first.click()
    visual_wait.idle(page)
    _until(page, lambda: page.locator(".kabal-xps-diag-box").first.is_visible() and "Now" in _deep_text(page, ".kabal-xps-diag-box"),
           tries=300)  # fmt: skip
    features = _deep_text(page, ".kabal-xps-diag-features")
    n = page.locator(".kabal-xps-diag-option").count()
    options = [" ".join(page.locator(".kabal-xps-diag-option").nth(i).evaluate(DEEP_TEXT_JS).split()) for i in range(n)]
    left_out = _deep_text(page, ".kabal-xps-diag-left-out")
    _shot(page, ".kabal-xps-diag-box", "list")
    _shot(page, ".kabal-xps-card", "card_with_list")
    (ARTIFACTS / "xps_diag_real_values.txt").write_text(
        f"sample: {name} ({REAL.name}), C 1s after Detect peaks\nfeatures: {features}\noptions:\n"
        + "\n".join(f"  {o}" for o in options) + f"\nleft out: {left_out}\n", encoding="utf-8", newline="\n",
    )  # fmt: skip
    assert "W / M shape" in features, features
