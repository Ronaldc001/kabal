"""Visual regression: ticking "Smooth (Savitzky–Golay)" in the browser changes the plotted trace and the "Active:" line.

Runs on the real STOE scan in ``tests/data/local_xrd`` (skipped when absent). Values are read from the DOM (the Plotly graph div and
the active line); screenshots go to ``test-artifacts/``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import numpy as np
import pytest
from playwright.sync_api import Page

from kabal.core.xrd.formats import parse_xrd_file
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _serve,
    _stop,
    _wait_count,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_ux import _open_row
from tests.xrd_fixtures import LOCAL_XRD

pytestmark = [pytest.mark.visual]

REAL = LOCAL_XRD / "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw"
_PLOT = ".kabal-xrd-ws-main .js-plotly-plot"


@pytest.fixture()
def real_server(tmp_path: Path) -> Generator[str, None, None]:
    if not REAL.is_file():
        pytest.skip("local XRD sample not available")
    db_file = tmp_path / "real.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="RRR real xrd", batch="B21", cell_id="RRR1")
    XrdStore(cat).add_scan(parse_xrd_file(REAL), batch="B21", scan_type="ex-situ", experiment_id="EXP-0001")
    db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


def _y(page: Page) -> np.ndarray:
    return np.asarray(page.locator(_PLOT).first.evaluate("gd => Array.from(gd.data[0].y)"), dtype=float)


def _active(page: Page) -> str:
    text = _deep_text(page, ".kabal-xrd-ws-main .kabal-xrd-active-processing")
    assert "Active" in text, text  # the line is always there
    return " ".join(text.split())


def _wait_y_change(page: Page, before: np.ndarray, timeout_ms: int = 8000) -> np.ndarray:
    for _ in range(timeout_ms // 200):
        y = _y(page)
        if y.shape != before.shape or not np.allclose(y, before):
            return y
        page.wait_for_timeout(200)
    return _y(page)


def _roughness(y: np.ndarray) -> float:
    return float(np.std(np.diff(y)))


def test_visual_smoothing_changes_the_trace_and_the_active_line(page: Page, real_server: str) -> None:
    _open_app(page, real_server)
    ARTIFACTS.mkdir(exist_ok=True)
    _open_row(page, "RRR1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    _wait_count(page, _PLOT, 1)
    visual_wait.idle(page)
    raw = _y(page)
    assert "smoothing" not in _active(page)
    tabs = page.locator(".kabal-xrd-tabs")
    tabs.get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    visual_wait.open_section(page, "kabal-xrd-sec-smooth")
    page.locator(".kabal-xrd-sec-smooth input[type=checkbox]").first.check()
    visual_wait.idle(page, start_timeout_ms=800)
    assert "smoothing 11/3" in _active(page), _active(page)
    tabs.get_by_text("Pattern", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    on = _wait_y_change(page, raw)
    assert on.shape == raw.shape and not np.allclose(on, raw), "the plotted trace did not change"
    assert _roughness(on) < _roughness(raw)
    # a wider window changes it again
    tabs.get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    win = page.locator(".kabal-xrd-sec-smooth input").nth(1)
    win.fill("21")
    win.press("Enter")
    page.wait_for_timeout(700)
    visual_wait.idle(page, start_timeout_ms=800)
    assert "smoothing 21/3" in _active(page), _active(page)
    tabs.get_by_text("Pattern", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    wider = _wait_y_change(page, on)
    assert not np.allclose(wider, on)
    assert _roughness(wider) < _roughness(on)
    # an even window is corrected (not rejected): the field in the browser shows the value really used
    tabs.get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    win = page.locator(".kabal-xrd-sec-smooth input").nth(1)
    win.fill("12")
    win.press("Enter")
    page.wait_for_timeout(700)
    visual_wait.idle(page, start_timeout_ms=800)
    assert "smoothing 13/3" in _active(page), _active(page)
    for _ in range(20):
        if win.input_value() == "13":
            break
        page.wait_for_timeout(100)
    assert win.input_value() == "13", win.input_value()
    assert "window 12 → 13" in _deep_text(page, ".kabal-xrd-smooth-hint")
    names = page.locator(".kabal-xrd-proc-controls ~ * .js-plotly-plot, .kabal-xrd-sec-comparison .js-plotly-plot").first.evaluate(
        "gd => gd.data.map(d => d.name)"
    )
    assert "smoothed (13/3)" in names, names
