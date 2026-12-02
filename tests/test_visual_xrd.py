"""Phase 11b visual tests: XRD as a technique of the experiment, in a real browser.

Library tags and the Technique dropdown, the XRD card and its workspace in the Experiment view, sample-only entries, Compare (cascade with
sticks, ex-situ XRD at selected states of charge, heatmap) and dashboard panels. Every claim is read from the DOM / the Plotly figure;
screenshots go to ``test-artifacts/`` (xrd_*.png).
"""

from __future__ import annotations

import _thread
import contextlib
import hashlib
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
from playwright.sync_api import Page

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
from tests.visual_wait import interrupt_limit as _interrupt_limit
from tests.xrd_fixtures import LOCAL_XRD, synthetic_pattern

# 180 s per test instead of the ini's 60 s (2026-12-02, only for this file and three other visual files): the file's total time
# matches the run of 2026-11-23; its tests only tip over 60 s on a loaded machine. The last-resort interrupt timer follows this
# marker (visual_wait.interrupt_limit).
pytestmark = [pytest.mark.visual, pytest.mark.timeout(180)]

ARTIFACTS = Path("test-artifacts")
CU = Wavelength.from_radiation("Cu", "file")
SIZES = [(1903, 960), (1280, 720)]
POTS = [2.4, 2.8, 3.2, 3.6]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout(request: pytest.FixtureRequest) -> Generator[None, None, None]:
    timer = threading.Timer(_interrupt_limit(request), lambda: _thread.interrupt_main())  # after pytest-timeout (2026-12-01)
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
    deadline = time.monotonic() + 20.0  # wait until it accepts connections: a fixed 1 s is not enough on a loaded machine
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.5)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.1)
    return server, f"http://127.0.0.1:{port}"


def _stop(server: Any) -> None:
    with contextlib.suppress(Exception):
        server.stop()
        if hasattr(server, "join"):
            server.join(timeout=3.0)


def _scan(name: str, pos: float, seed: int, wl: Wavelength | None = CU) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0), (56.1, 0.18, 0.5, 150.0)],
        (100.0, -0.5, 0.0),
        20.0,
        60.0,
        0.02,
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(name=name, two_theta=x, intensity=counts, wavelength=wl if wl is not None else Wavelength(), format="ascii",
                      source_filename=f"{name}.xy", file_hash=f"vh{seed}")  # fmt: skip


def _project(tmp_path: Path, name: str, with_dashboard: bool = False) -> Path:
    db_file = tmp_path / name
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    for ds, exp in (("cyc1", "EXP-0001"), ("cyc2", "EXP-0002")):
        cat.con.execute(
            "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
            "VALUES (?, ?, 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')", [ds, ds],
        )  # fmt: skip
        cat.create_experiment(
            experiment_id=exp,
            name=f"Cell {exp[-1]}",
            batch="B21" if exp.endswith("1") else "B22",
            cell_id="ZQ6" if exp.endswith("1") else "XCL08",
        )
        cat.link_dataset_to_experiment(exp, ds, sequence_order=1)
        t = np.arange(0, 7201, 60.0)
        cat.store_timeseries(ds, pd.DataFrame({"time_s": t, "voltage_V": 2.0 + 2.0 * t / 7200.0, "current_A": 1e-3, "capacity_Ah": 1e-3 * t / 3600.0,
                                               "step_index": 1, "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}))  # fmt: skip
    svc = XrdService(cat)
    svc.store.add_scan(_scan("precursor", 28.40, 1), batch="B21", scan_type="reference")  # sample-only
    svc.store.add_scan(
        _scan("no wavelength", 28.50, 3, wl=Wavelength()), scan_type="ex-situ"
    )  # sample-only, no wavelength
    ids = []
    for i, (e, pos) in enumerate(zip(POTS, (28.40, 28.50, 28.60, 28.70), strict=True)):
        ids.append(
            svc.store.add_scan(
                _scan(f"state{i + 1}", pos, 10 + i),
                batch="B21",
                sample_name="ZQ6",
                scan_type="ex-situ",
                experiment_id="EXP-0001",
                potential_V=e,
            ).scan_id
        )
    text = "d,I\n3.1356,100\n1.9201,55\n"
    ref = svc.store.add_reference(
        "Si list", "peaklist", text, "si.csv", hashlib.sha256(text.encode()).hexdigest()
    ).ref_id
    if with_dashboard:
        store = DashboardStore(cat)
        d = store.create_dashboard("XRD board")
        prof = {"profile": {"experiment_id": "EXP-0001", "cycle": 1, "direction": "charge"}}
        store.add_panel(
            d.dashboard_id,
            xr.make_spec(
                svc, "xrd_soc", ids, ProcessingParams(normalise="max", baseline="snip"), {"references": [ref]}, prof
            ),
            w=2,
            h=2,
        )
        store.add_panel(
            d.dashboard_id,
            xr.make_spec(
                svc,
                "xrd_heatmap",
                ids,
                ProcessingParams(),
                {},
                {"heatmap": {"normalise": "area", "ref_two_theta": None, "range": None}},
            ),
            w=1,
            h=1,
        )
        store.add_panel(
            d.dashboard_id,
            xr.make_spec(svc, "xrd_cascade", ids, ProcessingParams(normalise="max"), {"references": [ref]}),
            w=1,
            h=1,
        )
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
def server_dashboard(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, "board.batdb", with_dashboard=True))
    try:
        yield url
    finally:
        _stop(srv)


def _open_app(page: Page, url: str, size: tuple[int, int] = (1903, 960)) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    # the first page of a fresh server builds the whole app: on a loaded machine (other test runs) it took > 10 s (2026-11-06)
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-exp-row", timeout=30000)
    visual_wait.idle(page, start_timeout_ms=1000)
    visual_wait.assert_viewport(page, *size)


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
            """el => { let t = ''; const walk = (n) => { if (n.nodeName === 'STYLE') return; if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }"""
        )
    )


def _plot_info(page: Page, container: str, index: int = 0) -> dict[str, Any]:
    return dict(
        page.locator(f"{container} .js-plotly-plot")
        .nth(index)
        .evaluate(
            """gd => ({traces: gd.data.length, xr: gd.layout.xaxis && gd.layout.xaxis.range ? gd.layout.xaxis.range.slice() : null,
                      xtitle: gd.layout.xaxis && gd.layout.xaxis.title ? gd.layout.xaxis.title.text : null,
                      types: gd.data.map(d => d.type), names: gd.data.map(d => d.name),
                      annotations: (gd.layout.annotations || []).map(a => a.text),
                      w: gd.getBoundingClientRect().width, h: gd.getBoundingClientRect().height})"""
        )
    )


def _no_page_scroll(page: Page) -> None:
    sw, iw = page.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
    assert sw <= iw + 1, f"horizontal page scroll: {sw} > {iw}"


def _no_clipped_workspace(page: Page) -> None:
    """The workspace hides horizontal overflow, so content wider than its box would be cut off silently: it must not exist."""
    sw, cw = page.locator(".kabal-xrd-ws-main").first.evaluate("el => [el.scrollWidth, el.clientWidth]")
    assert sw <= cw + 1, f"XRD workspace content is {sw}px wide in a {cw}px box (clipped)"
    sw2, cw2 = page.locator(".kabal-xrd-ws-side").first.evaluate("el => [el.scrollWidth, el.clientWidth]")
    assert sw2 <= cw2 + 1, f"XRD side panel content is {sw2}px wide in a {cw2}px box (clipped)"


def _open_experiment(page: Page) -> None:
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text="ZQ6").first.locator("button").first.click()
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    visual_wait.idle(page)


def _tab(page: Page, name: str) -> None:
    page.locator(".kabal-xrd-tabs").get_by_text(name, exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)


@pytest.mark.parametrize("size", SIZES, ids=["1903", "1280"])
def test_visual_library_tags_technique_dropdown_card_and_workspace(
    page: Page, server: str, size: tuple[int, int]
) -> None:
    _open_app(page, server, size)
    labels = [t.replace("✓", "").strip() for t in page.locator(".kabal-mode-switcher button").all_inner_texts()]
    assert labels == ["Experiment", "Compare", "Dashboard"], labels  # no XRD mode
    # Library: technique tags on the entries, and the Technique dropdown on the row of Group by
    assert page.locator(".kabal-technique-tags").count() >= 2
    lib = _deep_text(page, ".kabal-data-panel")
    assert "GCPL" in lib and "XRD" in lib, lib
    gb = page.locator(".kabal-group-by-select").first.bounding_box()
    tq = page.locator(".kabal-technique-select").first.bounding_box()
    assert gb is not None and tq is not None and abs(gb["y"] - tq["y"]) < 30 and tq["x"] > gb["x"]
    # sample-only entries are rows of their own; the scans linked to the experiment are not
    assert page.locator(".kabal-xrd-row").count() == 2
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / f"xrd_library_tags_{size[0]}.png"))
    # the experiment shows an XRD card (cascade of its four scans) ...
    _open_experiment(page)
    info = _plot_info(page, ".kabal-xrd-card")
    assert info["traces"] == 4 and info["w"] > 300 and info["h"] > 200
    assert "X-ray diffraction" in _deep_text(page, ".kabal-xrd-card")
    page.screenshot(path=str(ARTIFACTS / f"xrd_card_{size[0]}.png"), full_page=True)
    # ... and Expand opens the workspace with the four tabs, the 10° navigator and the axes
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    _wait_count(page, ".kabal-xrd-ws-main .js-plotly-plot", 1)
    visual_wait.idle(page)
    text = _deep_text(page, ".kabal-xrd-ws-main")
    assert all(t in text for t in ("Pattern", "Processing", "Peaks", "Phases")) and "Window" in text  # the full range is in the Window label's tooltip
    # B1: the scan selector is at the top of the workspace (the experiment has four scans) and above the tabs
    box = page.locator(".kabal-xrd-ws-scan-box").first.bounding_box()
    tabs = page.locator(".kabal-xrd-tabs").first.bounding_box()
    assert (
        box is not None
        and tabs is not None
        and box["y"] < tabs["y"]
        and page.locator(".kabal-xrd-ws-scan select option").count() == 4
    )
    # B2: the active processing is always summarised, and Pattern has the Raw | Processed | Both toggle
    assert "Version:" in text and "Active processing" in text and "· no baseline · Kα2 off" in text
    assert [t.strip() for t in page.locator(".kabal-xrd-pattern-view button").all_inner_texts()] == [
        "Raw",
        "Processed",
        "Both",
    ]
    assert _plot_info(page, ".kabal-xrd-ws-main")["xtitle"] == "2θ (°)"
    page.locator(".kabal-xrd-win-next button").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    assert _plot_info(page, ".kabal-xrd-ws-main")["xr"] == [20.0, 30.0]
    page.locator(".kabal-xrd-win-full button").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    page.locator(".kabal-xrd-axis select").first.select_option(label="d (Å)")
    visual_wait.idle(page, start_timeout_ms=500)
    assert _plot_info(page, ".kabal-xrd-ws-main")["xtitle"] == "d (Å)"
    assert "Window width (Å)" in _deep_text(page, ".kabal-xrd-win-nav")  # A4: the width follows the unit of the x axis
    page.locator(".kabal-xrd-axis select").first.select_option(label="Q (Å⁻¹)")
    visual_wait.idle(page, start_timeout_ms=500)
    assert "Window width (Å⁻¹)" in _deep_text(page, ".kabal-xrd-win-nav")
    page.locator(".kabal-xrd-axis select").first.select_option(label="2θ")
    visual_wait.idle(page, start_timeout_ms=500)
    assert "Window width (°2θ)" in _deep_text(page, ".kabal-xrd-win-nav")
    visual_wait.idle(page, start_timeout_ms=500)
    _no_clipped_workspace(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_workspace_pattern_{size[0]}.png"), full_page=True)
    _tab(page, "Processing")
    _wait_count(page, ".kabal-xrd-sec-comparison .js-plotly-plot", 1)
    assert (
        _plot_info(page, ".kabal-xrd-sec-comparison")["traces"] == 1
    )  # one baseline section: no baseline chosen yet, the pattern only
    page.locator(".kabal-xrd-bl-compare input").first.check()  # "Compare methods" overlays the three methods
    visual_wait.idle(page, start_timeout_ms=500)
    assert _plot_info(page, ".kabal-xrd-sec-comparison")["traces"] == 1 + 3 + 3
    text = _deep_text(page, ".kabal-xrd-ws-main")
    assert all(
        t.lower() in text.lower()
        for t in (
            "Instrument & background",
            "Baseline",
            "Smoothing",
            "Normalisation",
            "Baseline preview",
            "Save processed pattern",
        )
    ), text
    assert (
        "use polynomial" not in text.lower() and "use snip" not in text.lower()
    )  # C1: the duplicated "Use …" block is gone
    assert page.locator(".kabal-xrd-section").count() >= 5
    _no_clipped_workspace(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_workspace_processing_{size[0]}.png"), full_page=True)
    _tab(page, "Peaks")
    _wait_count(page, ".kabal-xrd-peak-table", 1)
    assert "FWHM" in _deep_text(page, ".kabal-xrd-peaks-table")
    text = _deep_text(page, ".kabal-xrd-ws-main")
    assert (
        "Counting test k" in text
        and "Crystallite size" in text.title().replace("(Scherrer)", "")
        or "rystallite size" in text
    )
    assert [t.strip() for t in page.locator(".kabal-xrd-peaks-data button").all_inner_texts()] == [
        "Processed",
        "Raw",
    ]  # B3
    assert page.locator(".kabal-xrd-scherrer-k input").first.input_value() == "0.9"  # A2: K defaults to 0.9
    assert "Size" not in _deep_text(
        page, ".kabal-xrd-peaks-table"
    )  # ... and no size without an instrumental FWHM above 0
    _no_clipped_workspace(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_workspace_peaks_{size[0]}.png"), full_page=True)
    _tab(page, "Phases")
    assert "Candidates are ranked" in _deep_text(page, ".kabal-xrd-ws-main")
    assert (
        "Reference phases (1)" in _deep_text(page, ".kabal-xrd-sec-refs")
        or "REFERENCE PHASES (1)" in _deep_text(page, ".kabal-xrd-sec-refs").upper()
    )
    assert page.locator(".kabal-xrd-ref-search input").count() == 1
    assert "290px" in page.locator(".kabal-xrd-ref-list").first.evaluate(
        "el => getComputedStyle(el).maxHeight"
    )  # about ten rows, then it scrolls
    assert [t.strip() for t in page.locator(".kabal-xrd-phases-data button").all_inner_texts()] == ["Processed", "Raw"]
    _no_clipped_workspace(page)
    page.screenshot(path=str(ARTIFACTS / f"xrd_workspace_phases_{size[0]}.png"), full_page=True)
    _no_page_scroll(page)
    page.locator(".kabal-expanded-close-btn button").first.click()
    page.wait_for_selector(".kabal-xrd-card", timeout=10000)


def test_visual_sample_only_entry_and_technique_filter(page: Page, server: str) -> None:
    _open_app(page, server)
    # technique filter: choose XRD in the multi-select dropdown -> the experiment (it has XRD) and the two sample-only entries stay
    page.locator(".kabal-technique-select").first.click()
    choices = page.locator(".kabal-technique-select .choices__item--choice").all_text_contents()
    assert [c.strip() for c in choices] == ["GCPL/MB", "XRD"], choices  # E3: only the techniques this project has
    page.locator(".kabal-technique-select .choices__item--choice", has_text="XRD").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    assert (
        page.locator(".kabal-exp-row:not(.kabal-xrd-row)").count() == 1 and page.locator(".kabal-xrd-row").count() == 2
    )
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    visual_wait.idle(page)
    # sample-only entry without wavelength: card + warning in the workspace; "Set Cu" enables d and Q
    page.locator(".kabal-xrd-row").filter(has_text="no wavelength").first.locator("button").first.click()
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    deadline = time.monotonic() + 10.0
    while "Sample-only entry" not in _deep_text(page, ".kabal-plots-region") and time.monotonic() < deadline:
        page.wait_for_timeout(200)
    assert "Sample-only entry" in _deep_text(page, ".kabal-plots-region")
    assert "no wavelength" in _deep_text(page, ".kabal-xrd-card")
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    visual_wait.idle(page)
    assert "No X-ray wavelength" in _deep_text(page, ".kabal-xrd-ws-main")
    assert page.locator(".kabal-xrd-axis select option").all_inner_texts() == ["2θ"]
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xrd_sample_no_wavelength.png"), full_page=True)
    page.locator(".kabal-xrd-set-cu button").first.click()
    visual_wait.idle(page)
    page.wait_for_function(
        "() => !document.body.innerText.includes('No X-ray wavelength for this scan')", timeout=10000
    )
    assert page.locator(".kabal-xrd-axis select option").all_inner_texts() == ["2θ", "d (Å)", "Q (Å⁻¹)"]


def test_visual_compare_cascade_sticks_state_of_charge_and_heatmap(page: Page, server: str) -> None:
    _open_app(page, server)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    page.locator(".kabal-exp-checkbox input").first.check()
    visual_wait.idle(page)
    visual_wait.compare_plot(page, "XRD vs state of charge")
    page.wait_for_selector(".kabal-xrd-compare-controls", timeout=10000)
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    visual_wait.idle(page)
    # the default order is Reaction path since 2026-11-19 (a126a9f); this test checks the shared voltage axis, i.e. order = Potential
    page.locator(".kabal-xrd-scan-order select").first.select_option(label="Potential")
    visual_wait.idle(page)
    # the picker is never restricted: every experiment keeps its check box
    rows = page.locator(".kabal-exp-row:not(.kabal-xrd-row)").count()
    visible_checks = page.locator(".kabal-exp-row:not(.kabal-xrd-row) .kabal-exp-checkbox input:visible").count()
    assert rows >= 2 and visible_checks == rows, (visible_checks, rows)
    info = _plot_info(page, ".kabal-compare-main-container")
    assert "scan potentials" in info["names"]
    ys = page.locator(".kabal-compare-main-container .js-plotly-plot").first.evaluate(
        "gd => gd.data.find(d => d.name === 'scan potentials').y"
    )
    assert [round(v, 3) for v in ys] == POTS  # marker E = scan E
    assert "Ex-situ XRD" in _deep_text(page, ".kabal-xrd-compare-controls") or "voltage profile" in _deep_text(
        page, ".kabal-xrd-compare-controls"
    )
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xrd_soc.png"), full_page=True)
    _no_page_scroll(page)
    visual_wait.compare_plot(page, "XRD cascade")
    visual_wait.idle(page)
    # since 2026-11-20 the cascade names its scans in the y ticks (default "Potential labels", no names on the right): show the
    # sample names as ticks and check the order (potential order, first scan at the bottom)
    page.locator(".kabal-xrd-y-labels select").first.select_option(label="Sample name")
    visual_wait.idle(page)
    labels = page.locator(".kabal-compare-main-container .js-plotly-plot").first.evaluate(
        "gd => ((gd._fullLayout.yaxis || {}).ticktext || []).map(t => String(t).replace(/<[^>]*>/g, ''))"
    )
    assert [t for t in labels if t.startswith("state")] == ["state1", "state2", "state3", "state4"], labels
    page.screenshot(path=str(ARTIFACTS / "xrd_cascade.png"), full_page=True)
    visual_wait.compare_plot(page, "XRD heatmap vs potential")
    visual_wait.idle(page)
    info = _plot_info(page, ".kabal-compare-main-container")
    assert info["types"][0] == "heatmap" and any("Intensities are relative" in a for a in info["annotations"])
    assert "relative" in _deep_text(page, ".kabal-xrd-compare-controls")
    page.screenshot(path=str(ARTIFACTS / "xrd_heatmap.png"), full_page=True)
    _no_page_scroll(page)


def test_visual_xrd_panels_in_the_dashboard(page: Page, server_dashboard: str) -> None:
    _open_app(page, server_dashboard)
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    _wait_count(page, ".kabal-dash-panel .js-plotly-plot", 3, timeout_s=40.0)
    visual_wait.idle(page)
    kinds = page.locator(".kabal-dash-panel").evaluate_all("els => els.map(e => e.className)")
    assert sum("kabal-dash-kind-xrd" in k for k in kinds) == 3
    # D2: every XRD panel has an ⓘ that shows how it was computed
    assert page.locator(".kabal-dash-info button:visible").count() == 3
    page.locator(".kabal-dash-info button").first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    recipe = _deep_text(page, ".kabal-dash-recipe")
    assert (
        "XRD processing engine" in recipe and "file parser" in recipe and "Baseline:" in recipe and "Kabal " in recipe
    ), recipe
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xrd_dashboard.png"), full_page=True)
    _no_page_scroll(page)


@pytest.mark.skipif(
    not (LOCAL_XRD / "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw").is_file(),
    reason="local XRD files not present",
)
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
        page.locator(".kabal-xrd-row").filter(has_text="pristine").first.locator("button").first.click()
        _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
        visual_wait.idle(page)
        page.locator(".kabal-xrd-expand button").first.click()
        page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
        ARTIFACTS.mkdir(exist_ok=True)
        try:
            _wait_count(page, ".kabal-xrd-ws-main .js-plotly-plot", 1)
        except AssertionError:
            page.screenshot(path=str(ARTIFACTS / "xrd_real_expand_failed.png"))
            raise
        visual_wait.idle(page)
        info = _plot_info(page, ".kabal-xrd-ws-main")
        assert info["traces"] == 1 and info["xtitle"] == "2θ (°)"
        n_points = page.locator(".kabal-xrd-ws-main .js-plotly-plot").first.evaluate("gd => gd.data[0].x.length")
        assert n_points == 4000  # the 4000 points of the file are all drawn (no decimation below 6000 points)
        ARTIFACTS.mkdir(exist_ok=True)
        page.screenshot(path=str(ARTIFACTS / "xrd_real_pristine.png"), full_page=True)
    finally:
        _stop(srv)


def test_visual_compare_without_baseline_tools_per_scan_data_difference_tracking_and_badge(
    page: Page, server: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kabal.ui import debounce

    _open_app(page, server)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    # A5: the sample-only entries have a check box in the Library
    sample_checks = page.locator(".kabal-xrd-row .kabal-xrd-checkbox input:visible")
    assert sample_checks.count() == 2
    page.locator(".kabal-exp-row:not(.kabal-xrd-row) .kabal-exp-checkbox input").first.check()
    visual_wait.idle(page)
    page.locator(".kabal-xrd-row").filter(has_text="precursor").locator(".kabal-xrd-checkbox input").first.check()
    visual_wait.idle(page)
    visual_wait.compare_plot(page, "XRD cascade")
    page.wait_for_selector(".kabal-xrd-compare-controls", timeout=10000)
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    visual_wait.idle(page)
    controls = _deep_text(page, ".kabal-xrd-compare-controls")
    assert not any(w in controls for w in ("Baseline", "Savitzky", "Rachinger", "Smooth", "Kα2")), (
        controls
    )  # C1: no processing tools in Compare
    rows = page.locator(".kabal-xrd-cmp-pattern-row")
    assert rows.count() == 2  # B3: one row for the experiment (its four scans) + one for the ticked sample-only entry
    assert [t.strip() for t in rows.first.locator("select option").all_inner_texts()] == [
        "Active processing",
        "Raw (as measured)",
    ]
    assert page.locator(".kabal-xrd-cmp-scans").count() == 0  # the separate Scans picker is gone
    assert _plot_info(page, ".kabal-compare-main-container")["traces"] == 5
    # round 1128 (9a9ed83) renamed "Axis & window" to "Axis ranges" when the window moved to the view toolbar on the plot
    for title in ("VIEW", "PATTERNS", "AXIS RANGES", "DISPLAY"):
        assert title in _deep_text(page, ".kabal-xrd-compare-controls").upper()  # D1: titled sections
    ARTIFACTS.mkdir(exist_ok=True)
    page.screenshot(path=str(ARTIFACTS / "xrd_compare_per_scan_data.png"), full_page=True)
    rows.first.locator("select").select_option(label="Raw (as measured)")
    visual_wait.idle(page, start_timeout_ms=500)
    # C2: difference against a reference scan, and reflection tracking against the potential
    visual_wait.compare_plot(page, "XRD difference")
    visual_wait.idle(page)
    info = _plot_info(page, ".kabal-compare-main-container")
    assert info["traces"] == 12 and sum("−" in n for n in info["names"]) == 4, info[
        "names"
    ]  # per scan: reference, scan, difference
    page.screenshot(path=str(ARTIFACTS / "xrd_difference.png"), full_page=True)
    visual_wait.compare_plot(page, "XRD phase evolution")
    visual_wait.idle(page)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-refs")
    page.locator(".kabal-xrd-cmp-ref-checks input").first.check()  # B5: tick a phase of the library
    visual_wait.idle(page)
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    info = _plot_info(page, ".kabal-compare-main-container")
    assert info["xtitle"] == "Potential (V)" and info["traces"] == 9 and info["names"][0].startswith("Si list"), (
        info
    )  # + 8 legend keys
    assert "Si list" in _deep_text(page, ".kabal-xrd-cmp-ref-legend")  # colour + name of the ticked phase
    page.screenshot(path=str(ARTIFACTS / "xrd_phase_evolution.png"), full_page=True)
    # D2: a typed number waits ~400 ms for the last change; the small badge near the plot says so (not the full-screen overlay)
    visual_wait.compare_plot(page, "XRD cascade")
    visual_wait.idle(page)
    monkeypatch.setattr(debounce, "DELAY_S", 1.2)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-display")
    field = page.locator(".kabal-xrd-offset input").first
    field.fill("0.7")
    field.press("Tab")
    deadline = time.monotonic() + 5.0
    seen = False
    while time.monotonic() < deadline and not seen:
        seen = page.locator(".kabal-updating:visible").count() > 0
        page.wait_for_timeout(50)
    assert seen, "the updating badge never appeared"
    assert page.locator(".kabal-busy-overlay:visible").count() == 0  # the full-screen overlay is not used for this
    page.screenshot(path=str(ARTIFACTS / "xrd_compare_updating.png"), full_page=True)
    page.wait_for_function(
        "() => document.querySelectorAll('.kabal-updating').length === 0 || Array.from(document.querySelectorAll('.kabal-updating')).every(e => e.offsetParent === null)",
        timeout=10000,
    )
    _no_page_scroll(page)
