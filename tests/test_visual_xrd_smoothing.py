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
    text = " ".join(_deep_text(page, ".kabal-xrd-ws-main .kabal-xrd-active-processing").split())
    assert text.startswith("· "), text  # the recipe after "Version: [▾]" in the status line is always there
    return text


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


_CMP_PLOT = ".kabal-xrd-proc-controls ~ * .js-plotly-plot, .kabal-xrd-sec-comparison .js-plotly-plot"


def _smoothed_trace(page: Page, w: int, timeout_ms: int = 8000) -> np.ndarray | None:
    """The y of the "smoothed (w/3)" trace of the Processing preview, once it is drawn (None if it never is)."""
    js = f"gd => {{ const t = gd.data.find(d => d.name === 'smoothed ({w}/3)'); return t ? Array.from(t.y) : null; }}"
    for _ in range(timeout_ms // 200):
        y = page.locator(_CMP_PLOT).first.evaluate(js)
        if y is not None:
            return np.asarray(y, dtype=float)
        page.wait_for_timeout(200)
    return None


def test_visual_window_arrows_step_through_odd_values_and_change_the_trace(page: Page, real_server: str) -> None:
    """The window spinner's ▲ goes 11 → 13 → … → 21 (step 2, odd only) and every step redraws the smoothed trace."""
    _open_app(page, real_server)
    _open_row(page, "RRR1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    _wait_count(page, _PLOT, 1)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-tabs").get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    visual_wait.open_section(page, "kabal-xrd-sec-smooth")
    page.locator(".kabal-xrd-sec-smooth input[type=checkbox]").first.check()
    visual_wait.idle(page, start_timeout_ms=800)
    prev = _smoothed_trace(page, 11)
    assert prev is not None, "no smoothed (11/3) trace"
    win = page.locator(".kabal-xrd-sec-smooth input").nth(1)
    up = page.locator(".kabal-xrd-sec-smooth .bk-spin-btn-up").first
    seen = []
    for w in range(13, 23, 2):
        up.click()
        for _ in range(20):  # the field shows the next odd value at once
            if win.input_value() == str(w):
                break
            page.wait_for_timeout(100)
        assert win.input_value() == str(w), f"after ▲ the field shows {win.input_value()}, expected {w}"
        y = _smoothed_trace(page, w)
        assert y is not None, f"window {w}: no smoothed ({w}/3) trace"
        assert y.shape == prev.shape and not np.allclose(y, prev), f"window {w}: the trace did not change"
        seen.append(w)
        prev = y
    assert seen == [13, 15, 17, 19, 21]
    assert "smoothing 21/3" in _active(page), _active(page)


@pytest.mark.parametrize("size", [(1280, 720), (1903, 960)], ids=["1280", "1903"])
def test_visual_xrd_card_screenshots_before_and_after_smoothing(page: Page, real_server: str, size: tuple[int, int]) -> None:
    """Screenshots for review: ``test-artifacts/xrd_card_<width>_before.png`` / ``_after.png`` (first 10° window of the real scan, smoothing
    11/3). The roughness (std of successive differences of the plotted y) is printed and must drop."""
    _open_app(page, real_server, size)
    ARTIFACTS.mkdir(exist_ok=True)
    _open_row(page, "RRR1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    _wait_count(page, _PLOT, 1)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-win-next button").first.click()  # the first 10° of the pattern
    visual_wait.idle(page, start_timeout_ms=500)
    page.wait_for_timeout(500)
    before = _y(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_card_{size[0]}_before.png"))
    tabs = page.locator(".kabal-xrd-tabs")
    tabs.get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    visual_wait.open_section(page, "kabal-xrd-sec-smooth")
    page.locator(".kabal-xrd-sec-smooth input[type=checkbox]").first.check()
    visual_wait.idle(page, start_timeout_ms=800)
    tabs.get_by_text("Pattern", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    after = _wait_y_change(page, before)
    page.wait_for_timeout(500)
    page.screenshot(path=str(ARTIFACTS / f"xrd_card_{size[0]}_after.png"))
    print(f"ROUGHNESS {size[0]}: before {_roughness(before):.2f}, after {_roughness(after):.2f}, points {before.size}")
    assert "smoothing 11/3" in _active(page)
    assert _roughness(after) < _roughness(before)
