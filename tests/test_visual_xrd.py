"""Phase 11 visual tests: the XRD mode in a real browser (Library rows, scan view tabs, window navigator, compare, operando, dashboard).

Every claim is read from the DOM / the Plotly figure; screenshots go to ``test-artifacts/`` (xrd_*.png).
"""

from __future__ import annotations

import _thread
import contextlib
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.core.xrd.formats import parse_xrd_file
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.xrd_fixtures import LOCAL_XRD, synthetic_pattern

pytestmark = [pytest.mark.visual]

ARTIFACTS = Path("test-artifacts")
CU = Wavelength.from_radiation("Cu", "file")
SIZES = [(1903, 960), (1280, 720)]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    timer = threading.Timer(60.0, lambda: _thread.interrupt_main())
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture(autouse=True)
def configure_page(page: Page) -> None:
    page.set_default_timeout(10000)
    page.set_default_navigation_timeout(10000)
    visual_wait.install(page)


def _serve(db_file: Path) -> tuple[Any, str]:
    port = _free_port()
    server = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    return server, f"http://127.0.0.1:{port}"


def _stop(server: Any) -> None:
    with contextlib.suppress(Exception):
        server.stop()
        if hasattr(server, "join"):
            server.join(timeout=3.0)


def _scan(name: str, pos: float, stamp: str | None, seed: int, wl: Wavelength | None = CU) -> ParsedScan:
    x, y, _ = synthetic_pattern([(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0), (56.1, 0.18, 0.5, 150.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02)
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(name=name, two_theta=x, intensity=counts, wavelength=wl if wl is not None else Wavelength(), format="ascii",
                      source_filename=f"{name}.xy", file_hash=f"vh{seed}", acquired_at=stamp)  # fmt: skip


def _project(tmp_path: Path, name: str, with_scans: bool = True, with_dashboard: bool = False) -> Path:
    db_file = tmp_path / name
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES ('cyc1', 'c', 'c.mpr', 'cycling', ?, 'user', '2026-01-01', '2026-01-01')",
        ['{"acquisition_started_on": "09/22/2026 17:36:55.466"}'],
    )
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.link_dataset_to_experiment("EXP-0001", "cyc1", sequence_order=1)
    t = np.arange(0, 10801, 60.0)
    cat.store_timeseries("cyc1", pd.DataFrame({"time_s": t, "voltage_V": 2.0 + 0.8 * np.sin(t / 3400.0), "current_A": 1e-3, "step_index": 1,
                                               "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}))  # fmt: skip
    if with_scans:
        svc = XrdService(cat)
        svc.store.add_scan(_scan("precursor", 28.40, None, 1), batch="B21", scan_type="reference")
        svc.store.add_scan(_scan("pristine", 28.45, "2026-09-22T17:30:00", 2), batch="B21", sample_name="ZQ6", scan_type="pristine")
        svc.store.add_scan(_scan("no wavelength", 28.50, None, 3, wl=Wavelength()), scan_type="ex-situ")
        for i, pos in enumerate([28.40, 28.50, 28.60, 28.70, 28.80]):
            stamp = f"2026-09-22T{17 + (40 + i * 20) // 60}:{(40 + i * 20) % 60:02d}:00"
            svc.store.add_scan(_scan(f"op{i + 1}", pos, stamp, 10 + i), batch="OP", scan_type="operando", experiment_id="EXP-0001")
        if with_dashboard:
            ids = [s.scan_id for s in svc.store.list_scans(batch="OP")]
            store = DashboardStore(cat)
            d = store.create_dashboard("XRD board")
            store.add_panel(d.dashboard_id, xr.make_spec(svc, "xrd_pattern", ids[:1], ProcessingParams(baseline="snip"), {"axis": "d", "show_peaks": True}), w=1, h=1)
            store.add_panel(d.dashboard_id, xr.make_spec(svc, "xrd_cascade", ids, ProcessingParams(normalise="max"), {}), w=1, h=1)
            store.add_panel(d.dashboard_id, xr.make_spec(svc, "xrd_operando", ids, ProcessingParams(), {}), w=2, h=2)
            store.add_panel(d.dashboard_id, xr.make_spec(svc, "xrd_peak_track", ids, ProcessingParams(), {}, {"tracking": {"center": 28.4, "window_deg": 1.0, "gate_deg": 0.3, "max_gap": 2}}), w=2, h=2)
            store.set_last_dashboard_id(d.dashboard_id)
    db.close()
    return db_file


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, "xrd.batdb"))
    try:
        yield url
    finally:
        _stop(srv)


@pytest.fixture()
def server_empty(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, "empty.batdb", with_scans=False))
    try:
        yield url
    finally:
        _stop(srv)


@pytest.fixture()
def server_dashboard(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, "board.batdb", with_dashboard=True))
    try:
        yield url
    finally:
        _stop(srv)


def _open_app(page: Page, url: str, size: tuple[int, int] = (1903, 960)) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(url, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    visual_wait.idle(page, start_timeout_ms=1000)


def _wait_count(page: Page, selector: str, n: int, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    count = 0
    while time.monotonic() < deadline:
        count = page.locator(selector).count()
        if count >= n:
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"{selector}: {count} elements, wanted at least {n}")


def _deep_text(page: Page, selector: str) -> str:
    return str(
        page.locator(selector).first.evaluate(
            """el => { let t = ''; const walk = (n) => { if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }"""
        )
    )


def _plot_info(page: Page, container: str, index: int = 0) -> dict[str, Any]:
    return dict(
        page.locator(f"{container} .js-plotly-plot").nth(index).evaluate(
            """gd => ({traces: gd.data.length, xr: gd.layout.xaxis && gd.layout.xaxis.range ? gd.layout.xaxis.range.slice() : null,
                      xtitle: gd.layout.xaxis && gd.layout.xaxis.title ? gd.layout.xaxis.title.text : null,
                      types: gd.data.map(d => d.type), w: gd.getBoundingClientRect().width, h: gd.getBoundingClientRect().height})"""
        )
    )


def _no_page_scroll(page: Page) -> None:
    sw, iw = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
    assert sw <= iw + 1, f"horizontal page scroll: {sw} > {iw}"


def _no_clipped_content(page: Page) -> None:
    """The XRD workspace hides horizontal overflow, so content wider than its box would be cut off silently: it must not exist."""
    sw, cw = page.locator(".kabal-xrd-workspace").first.evaluate("el => [el.scrollWidth, el.clientWidth]")
    assert sw <= cw + 1, f"XRD workspace content is {sw}px wide in a {cw}px box (clipped)"


def _open_scan(page: Page, name: str) -> None:
    rows = page.locator(".kabal-xrd-row")
    _wait_count(page, ".kabal-xrd-row", 1)
    rows.filter(has_text=name).first.locator("button").first.click()
    page.wait_for_selector(".kabal-xrd-scan-view", timeout=10000)
    _wait_count(page, ".kabal-xrd-scan-view .js-plotly-plot", 1)
    visual_wait.idle(page)


def _tab(page: Page, name: str) -> None:
    page.locator(".kabal-xrd-tabs").get_by_text(name, exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)


@pytest.mark.parametrize("size", SIZES, ids=["1903", "1280"])
def test_visual_xrd_library_scan_view_tabs_and_navigator(page: Page, server: str, size: tuple[int, int]) -> None:
    _open_app(page, server, size)
    labels = [t.replace("✓", "").strip() for t in page.locator(".kabal-mode-switcher button").all_inner_texts()]
    assert labels == ["Experiment", "Compare", "Dashboard", "XRD"], labels
    # Library: the scans are listed under their batch with the XRD tag
    _wait_count(page, ".kabal-xrd-row", 8)
    assert page.locator(".kabal-xrd-tag").count() >= 8
    assert "pristine" in _deep_text(page, ".kabal-data-panel") and "Batch: B21" in _deep_text(page, ".kabal-data-panel")
    _open_scan(page, "pristine")
    ARTIFACTS.mkdir(exist_ok=True)
    assert page.locator(".kabal-mode-switcher button:has-text('XRD')").first.get_attribute("class") is not None
    assert "pristine" in _deep_text(page, ".kabal-xrd-header") and "Cu Kα1" in _deep_text(page, ".kabal-xrd-header")
    info = _plot_info(page, ".kabal-xrd-scan-view")
    assert info["traces"] == 1 and info["xtitle"] == "2θ (°)" and info["w"] > 500 and info["h"] > 300
    _no_page_scroll(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_pattern_{size[0]}.png"), full_page=True)

    # window navigator: ▶ moves by the width (10°), the plot follows, the label says so
    page.locator(".kabal-xrd-win-next button").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    assert "20.00 – 30.00" in _deep_text(page, ".kabal-xrd-win-label")
    assert _plot_info(page, ".kabal-xrd-scan-view")["xr"] == [20.0, 30.0]
    page.locator(".kabal-xrd-win-next button").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    assert _plot_info(page, ".kabal-xrd-scan-view")["xr"] == [30.0, 40.0]
    page.screenshot(path=str(ARTIFACTS / f"xrd_pattern_window_{size[0]}.png"))
    page.locator(".kabal-xrd-win-full button").first.click()
    visual_wait.idle(page, start_timeout_ms=500)

    # axes: d is reversed (large d on the left)
    page.locator(".kabal-xrd-axis select").first.select_option(label="d (Å)")
    visual_wait.idle(page, start_timeout_ms=500)
    assert _plot_info(page, ".kabal-xrd-scan-view")["xtitle"] == "d (Å)"
    page.locator(".kabal-xrd-axis select").first.select_option(label="2θ")
    visual_wait.idle(page, start_timeout_ms=500)

    # tabs
    _no_clipped_content(page)
    _tab(page, "Baseline")
    assert _plot_info(page, ".kabal-xrd-scan-view")["traces"] == 1 + 3 + 3
    _no_clipped_content(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_baseline_{size[0]}.png"), full_page=True)
    _tab(page, "Peaks")
    _wait_count(page, ".kabal-xrd-peak-table", 1)
    assert "FWHM" in _deep_text(page, ".kabal-xrd-peaks-table")
    _no_clipped_content(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_peaks_{size[0]}.png"), full_page=True)
    _tab(page, "Phases")
    assert "not an identification" in _deep_text(page, ".kabal-xrd-scan-view") or "Candidates are ranked" in _deep_text(page, ".kabal-xrd-scan-view")
    _no_clipped_content(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_phases_{size[0]}.png"), full_page=True)
    _no_page_scroll(page)


def test_visual_xrd_scan_without_wavelength_shows_the_warning_and_set_cu_fixes_it(page: Page, server: str) -> None:
    _open_app(page, server)
    _open_scan(page, "no wavelength")
    assert "No X-ray wavelength" in _deep_text(page, ".kabal-xrd-scan-view")
    assert page.locator(".kabal-xrd-axis select option").all_inner_texts() == ["2θ"]
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xrd_no_wavelength.png"), full_page=True)
    page.locator(".kabal-xrd-set-cu button").first.click()
    visual_wait.idle(page)
    page.wait_for_function("() => !document.body.innerText.includes('No X-ray wavelength for this scan')", timeout=10000)
    assert page.locator(".kabal-xrd-axis select option").all_inner_texts() == ["2θ", "d (Å)", "Q (Å⁻¹)"]


def test_visual_xrd_compare_cascade_and_operando(page: Page, server: str) -> None:
    _open_app(page, server)
    _open_scan(page, "pristine")
    page.locator(".kabal-xrd-section button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-xrd-compare-view", timeout=10000)
    page.locator(".kabal-xrd-batch select").first.select_option("OP")
    _wait_count(page, ".kabal-xrd-compare-view .js-plotly-plot", 1)
    visual_wait.idle(page)
    assert _plot_info(page, ".kabal-xrd-compare-view")["traces"] == 5
    page.locator(".kabal-xrd-cmp-mode button:has-text('Cascade')").first.click()
    visual_wait.idle(page)
    ARTIFACTS.mkdir(exist_ok=True)
    info = _plot_info(page, ".kabal-xrd-compare-view")
    assert info["traces"] == 5
    labels = page.locator(".kabal-xrd-compare-view .js-plotly-plot .annotation-text").evaluate_all("els => els.map(e => e.textContent)")
    assert sorted(labels) == ["op1", "op2", "op3", "op4", "op5"], labels
    # the labels sit outside the plot area (to the right of the axes)
    plot_right = page.locator(".kabal-xrd-compare-view .js-plotly-plot .nsewdrag").first.bounding_box()
    label_box = page.locator(".kabal-xrd-compare-view .js-plotly-plot .annotation-text").first.bounding_box()
    assert plot_right is not None and label_box is not None and label_box["x"] >= plot_right["x"] + plot_right["width"] - 2
    page.screenshot(path=str(ARTIFACTS / "xrd_cascade.png"), full_page=True)

    page.locator(".kabal-xrd-section button:has-text('Operando')").first.click()
    page.wait_for_selector(".kabal-xrd-operando-view", timeout=10000)
    page.locator(".kabal-xrd-operando-view .kabal-xrd-batch select").first.select_option("OP")
    _wait_count(page, ".kabal-xrd-operando-view .js-plotly-plot", 1)
    visual_wait.idle(page)
    info = _plot_info(page, ".kabal-xrd-operando-view")
    assert info["types"][0] == "heatmap" and "scatter" in info["types"]  # heatmap + cell voltage + scan potentials
    page.locator(".kabal-xrd-track-center input").first.fill("28.4")
    page.locator(".kabal-xrd-track-center input").first.press("Enter")
    page.locator(".kabal-xrd-track-btn button").first.click()
    _wait_count(page, ".kabal-xrd-operando-view .js-plotly-plot", 2)
    visual_wait.idle(page)
    tr = _plot_info(page, ".kabal-xrd-operando-view", 1)
    assert tr["traces"] == 4
    page.screenshot(path=str(ARTIFACTS / "xrd_operando.png"), full_page=True)
    _no_page_scroll(page)


def test_visual_xrd_panels_in_the_dashboard(page: Page, server_dashboard: str) -> None:
    _open_app(page, server_dashboard)
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    _wait_count(page, ".kabal-dash-panel .js-plotly-plot", 4, timeout_s=40.0)
    visual_wait.idle(page)
    kinds = page.locator(".kabal-dash-panel").evaluate_all("els => els.map(e => e.className)")
    assert sum("kabal-dash-kind-xrd" in k for k in kinds) == 4
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xrd_dashboard.png"), full_page=True)
    _no_page_scroll(page)


def test_visual_xrd_empty_state_offers_the_import(page: Page, server_empty: str) -> None:
    page.set_viewport_size({"width": 1903, "height": 960})
    page.goto(server_empty, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.locator(".kabal-mode-switcher button:has-text('XRD')").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    visual_wait.idle(page)
    assert "No XRD scans in this project yet" in _deep_text(page, ".kabal-xrd-workspace")
    expect(page.locator(".kabal-xrd-import-btn button").first).to_be_visible()
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xrd_empty.png"))


@pytest.mark.skipif(not (LOCAL_XRD / "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw").is_file(), reason="local XRD files not present")
def test_visual_xrd_real_stoe_files(page: Page, tmp_path: Path) -> None:
    db_file = tmp_path / "real.batdb"
    db = ProjectDatabase.create_new(db_file)
    svc = XrdService(CatalogManager(db))
    for f in sorted(LOCAL_XRD.glob("*.raw")):
        svc.store.add_scan(parse_xrd_file(f), batch="REAL", scan_type="ex-situ")
    db.close()
    srv, url = _serve(db_file)
    try:
        page.set_viewport_size({"width": 1903, "height": 960})
        page.goto(url, wait_until="domcontentloaded", timeout=10000)
        page.wait_for_selector(".kabal-xrd-row", timeout=10000)
        _open_scan(page, "pristine")
        info = _plot_info(page, ".kabal-xrd-scan-view")
        assert info["traces"] == 1 and info["xtitle"] == "2θ (°)"
        n_points = page.locator(".kabal-xrd-scan-view .js-plotly-plot").first.evaluate("gd => gd.data[0].x.length")
        assert n_points == 4000  # the 4000 points of the file are all drawn (no decimation below 6000 points)
        ARTIFACTS.mkdir(exist_ok=True)
        page.screenshot(path=str(ARTIFACTS / "xrd_real_pristine.png"), full_page=True)
    finally:
        _stop(srv)
