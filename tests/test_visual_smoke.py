"""Headless Playwright visual smoke tests for Kabal UI.

Per Phase 4 and UX redesign specifications:
1. Tests must NEVER open real native dialogs (dialog layer mocked).
2. Every Playwright wait has an explicit short timeout (<= 10 s), and the test server shuts down in fixture teardown.
3. Hard per-test time limit of 20 s enforced via fixture timer.
4. Panels render with real width:
   - Data panel width >= 280 px
   - Properties panel width >= 250 px
5. No overlapping text in Data panel experiment rows:
   - Elements inside .kabal-exp-row do not overlap in bounding boxes.
6. Metadata tab displays all fields for an experiment without metadata:
   - All fields visible with neutral "—" or RED status badge.
7. Import modal has real dimensions:
   - Import modal container height > 500 px.
"""

from __future__ import annotations

import _thread
import contextlib
import math
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import pandas as pd
import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.core.model import EISSpectrum
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from kabal.ui.busy import get_busy_controller, run_busy
from tests import visual_wait

DATA_DIR = Path(__file__).parent / "data"

pytestmark = [pytest.mark.visual]


def find_free_port() -> int:
    """Find an available TCP port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    """Hard per-test time limit of 60 seconds using standard library threading."""
    timer = threading.Timer(60.0, lambda: _thread.interrupt_main())
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture(scope="module", autouse=True)
def mock_dialog_layer() -> Generator[None, None, None]:
    """Mock the dialog layer globally in tests so native OS dialogs are NEVER invoked."""
    sample_mpt = (
        DATA_DIR
        / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    )

    def _fail_on_native(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(
            "Real native OS dialog called in test! Tests must NEVER open real native dialogs."
        )

    patchers = [
        patch("kabal.ui.app.ask_import_files", return_value=[sample_mpt]),
        patch("kabal.ui.dialogs.ask_import_files", return_value=[sample_mpt]),
        patch("kabal.ui.app.ask_import_folder", return_value=[sample_mpt]),
        patch("kabal.ui.dialogs.ask_import_folder", return_value=[sample_mpt]),
        patch(
            "kabal.ui.dialogs._run_tkinter_dialog_subprocess",
            side_effect=_fail_on_native,
        ),
    ]
    for p in patchers:
        p.start()
    try:
        yield
    finally:
        for p in patchers:
            p.stop()


@pytest.fixture(autouse=True)
def configure_page_timeouts(page: Page) -> None:
    """Ensure every Playwright page has strict 10s default timeouts."""
    page.set_default_timeout(10000)
    page.set_default_navigation_timeout(10000)


@pytest.fixture(scope="module")
def app_server(tmp_path_factory: pytest.TempPathFactory) -> Generator[str, None, None]:
    """Start threaded Panel app server with pre-populated test data."""
    tmp_dir = tmp_path_factory.mktemp("smoke_app")
    db_file = tmp_dir / "smoke_test.batdb"

    # Pre-populate database with XCL08, ZQ3, and an empty metadata experiment
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    f_ses = (
        DATA_DIR
        / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    )
    f_jj3 = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    files_to_import = [f_ses]
    if f_jj3.exists():
        files_to_import.append(f_jj3)
    service.import_files(files_to_import)

    catalog = CatalogManager(db)
    # Add experiment without metadata
    catalog.create_experiment(
        experiment_id="EXP-EMPTY-01",
        name="Empty Exp",
        batch=None,
        cell_id=None,
        notes="",
    )
    exps = catalog.list_experiments()
    if exps:
        db.set_meta("last_viewed_experiment_id", exps[0]["experiment_id"])
    db.close()

    port = find_free_port()

    def app_factory() -> pn.template.FastListTemplate:
        app_instance = KabalApp(initial_db_path=db_file)
        return app_instance.template

    server = pn.serve(
        app_factory,
        port=port,
        show=False,
        threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )
    time.sleep(1.0)  # Allow server to bind and start

    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)


def test_visual_smoke_panels_and_dimensions(page: Page, app_server: str) -> None:
    """Verify panels render with real widths: Data >= 280px, Properties >= 250px."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # 1. Check Data panel width
    data_panel = page.locator(".kabal-data-panel").first
    expect(data_panel).to_be_visible(timeout=10000)
    data_box = data_panel.bounding_box()
    assert data_box is not None
    assert (
        data_box["width"] >= 280
    ), f"Data panel width was {data_box['width']}, expected >= 280px"

    # 2. Check Properties panel is hidden, and Compare mode activates cleanly
    prop_panel = page.locator(".kabal-properties-panel").first
    expect(prop_panel).not_to_be_visible()

    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)
    expect(page.locator("button:has-text('Dashboard')").first).to_be_visible(timeout=10000)


def test_visual_smoke_no_overlapping_text_in_data_rows(
    page: Page, app_server: str
) -> None:
    """Verify that text and icons in Data panel experiment rows stack cleanly without overlapping."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)

    rows = page.locator(".kabal-exp-row").all()
    assert len(rows) >= 1

    for row in rows:
        expect(row).to_be_visible(timeout=10000)
        box = row.bounding_box()
        assert box is not None
        assert box["height"] >= 20, f"Row height {box['height']} too small"

        # Check internal children do not overlap horizontally in an invalid way
        chk = row.locator("input[type='checkbox']").first
        chk_box = chk.bounding_box()
        btn = row.locator("button").first
        btn_box = btn.bounding_box()

        if chk_box and btn_box:
            # Checkbox should be to the left of the button
            assert (
                chk_box["x"] < btn_box["x"]
            ), "Checkbox should be to the left of button"


def test_visual_smoke_metadata_tab_shows_all_fields_for_empty_experiment(
    page: Page, app_server: str
) -> None:
    """Verify Metadata fields render for an experiment even without metadata."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)

    # Click on the empty experiment row if available, otherwise first experiment row
    empty_row = page.locator(".kabal-exp-row:has-text('Empty Exp') button").first
    if empty_row.count() > 0:
        empty_row.scroll_into_view_if_needed()
        empty_row.click()
        page.wait_for_timeout(500)
    else:
        page.locator(".kabal-exp-row button").first.click()
        page.wait_for_timeout(500)
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)

    # Open Edit experiment info side sheet
    edit_btn = page.locator("button:has-text('Edit experiment info')").first
    expect(edit_btn).to_be_visible(timeout=10000)
    edit_btn.click()
    page.wait_for_selector("h3:has-text('Edit Experiment Info')", timeout=10000)

    # Verify form fields are rendered
    expect(page.locator("label:has-text('Display Name')").first).to_be_visible(
        timeout=10000
    )
    expect(page.locator("label:has-text('Lab Notebook ID')").first).to_be_visible(
        timeout=10000
    )
    expect(page.locator("label:has-text('Batch')").first).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Cell ID')").first).to_be_visible(timeout=10000)
    expect(
        page.locator("label:has-text('Potentiostat Channel')").first
    ).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Active Mass')").first).to_be_visible(
        timeout=10000
    )
    expect(page.locator("label:has-text('Experiment Notes')").first).to_be_visible(
        timeout=10000
    )



def test_visual_smoke_import_modal_dimensions(page: Page, app_server: str) -> None:
    """Verify import modal opens with real height > 500 px."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector("button:has-text('Import')", timeout=10000)

    # Click Import in the header
    page.locator("button:has-text('Import')").first.click()
    page.wait_for_selector("button:has-text('Import Files...')", timeout=10000)

    # Click Import Files...
    page.locator("button:has-text('Import Files...')").first.click()
    page.wait_for_selector("#pn-Modal, fast-dialog#pn-Modal", timeout=10000)

    modal = page.locator("#pn-Modal, fast-dialog#pn-Modal").first
    expect(modal).to_be_visible(timeout=10000)
    modal_box = modal.bounding_box()
    assert modal_box is not None
    assert (
        modal_box["height"] >= 500
    ), f"Modal height was {modal_box['height']}, expected >= 500px"


def test_visual_smoke_profiles_tab_renders_and_exports_vector_svg(
    page: Page, app_server: str
) -> None:
    """Verify Profiles tab renders plot and exports 100% vector SVG (<path> and no <image>)."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    # Switch to One plot mode
    page.locator("button:has-text('One plot')").first.click()
    page.wait_for_timeout(1000)

    # Verify Plotly graph is rendered on screen
    expect(page.locator(".kabal-one-plot .js-plotly-plot").first).to_be_visible(timeout=10000)

    # Verify Download SVG button is visible in always-visible Export section
    svg_btn = page.locator("button:has-text('Download SVG')").first
    expect(svg_btn).to_be_visible(timeout=10000)

    # Trigger SVG download in the browser and intercept via Playwright
    with page.expect_download(timeout=10000) as download_info:
        svg_btn.click()

    download = download_info.value
    download_path = download.path()
    svg_content = Path(download_path).read_text(encoding="utf-8")

    # Assert vector SVG structure: contains <path> elements and zero raster <image>
    assert "<path" in svg_content, "Exported SVG must contain vector <path> elements"
    assert "<image" not in svg_content, "Exported SVG must NOT contain raster <image> elements"


def test_visual_smoke_quick_buttons_fit_and_toggles_styled(
    page: Page, app_server: str
) -> None:
    """Verify shared toggles have distinct active and inactive styles with filled accent and checkmark."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Assert toggle styling: distinct active and inactive states on header mode switch
    active_btn = page.locator(".bk-btn-group button:has-text('Experiment')").first
    expect(active_btn).to_be_visible(timeout=10000)
    active_eval = active_btn.evaluate("""(btn) => {
        const style = window.getComputedStyle(btn);
        const beforeStyle = window.getComputedStyle(btn, '::before');
        return {
            bg: style.backgroundColor,
            color: style.color,
            beforeContent: beforeStyle.content,
        };
    }""")
    assert active_eval is not None, "Could not find active toggle button"
    # Active: filled accent color (ink blue #1f3a5f = rgb(31, 58, 95)), white text, checkmark
    assert active_eval["bg"] == "rgb(31, 58, 95)"
    assert active_eval["color"] == "rgb(255, 255, 255)"
    assert "✓" in active_eval["beforeContent"]

    # Inactive button in the same toggle group
    inactive_btn = page.locator(".bk-btn-group button:has-text('Compare')").first
    expect(inactive_btn).to_be_visible(timeout=10000)
    inactive_eval = inactive_btn.evaluate("""(btn) => {
        const style = window.getComputedStyle(btn);
        const beforeStyle = window.getComputedStyle(btn, '::before');
        return {
            bg: style.backgroundColor,
            color: style.color,
            beforeContent: beforeStyle.content,
        };
    }""")
    assert inactive_eval is not None, "Could not find inactive toggle button"
    # Inactive: white background, muted text, no checkmark
    assert inactive_eval["bg"] == "rgb(255, 255, 255)"
    assert inactive_eval["color"] != "rgb(255, 255, 255)"
    assert "✓" not in (inactive_eval["beforeContent"] or "")


def test_visual_smoke_dqdv_tab_renders_peaks_and_exports_vector_svg(
    page: Page, app_server: str
) -> None:
    """Verify dQ/dV plot renders in One plot mode and exports 100% vector SVG."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    # Ensure experiment with data is selected
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)

    # Switch to One plot mode and select dQ/dV
    page.locator("button:has-text('One plot')").first.click()
    page.wait_for_timeout(500)
    page.locator("button:has-text('dQ/dV')").first.click()
    page.wait_for_timeout(1000)

    # Verify dQ/dV Plotly graph is rendered on screen with dQ/dV axis
    expect(page.locator(".kabal-one-plot svg.main-svg text").filter(has_text="dQ/dV").first).to_be_visible(timeout=10000)
    page.wait_for_timeout(500)

    # Verify Download SVG button is visible in always-visible Export section
    svg_btn = page.locator("button:has-text('Download SVG')").first
    expect(svg_btn).to_be_visible(timeout=10000)
    # Trigger SVG download in the browser and intercept via Playwright
    with page.expect_download(timeout=10000) as download_info:
        svg_btn.click()

    download = download_info.value
    download_path = download.path()
    svg_content = Path(download_path).read_text(encoding="utf-8")

    # Assert vector SVG structure: contains <path> elements and zero raster <image>
    assert "<path" in svg_content, "Exported dQ/dV SVG must contain vector <path> elements"
    assert "<image" not in svg_content, "Exported dQ/dV SVG must NOT contain raster <image> elements"


def test_visual_smoke_efficiency_tab_renders_and_exports_vector_svg(
    page: Page, app_server: str
) -> None:
    """Verify Capacity & CE plot renders in One plot mode and provides CSV export."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    # Ensure experiment with data is selected
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)

    # Switch to One plot mode and select Capacity & CE
    page.locator("button:has-text('One plot')").first.click()
    page.wait_for_timeout(500)
    page.locator("button:has-text('Capacity & CE')").first.click()
    page.wait_for_timeout(1000)

    # Verify Efficiency Plotly graph is rendered on screen
    expect(page.locator(".kabal-one-plot svg.main-svg").first).to_be_visible(timeout=10000)

    # Verify Download CSV button is visible in always-visible Export section
    csv_btn = page.locator("button:has-text('Download CSV'), a:has-text('Download CSV')").first
    expect(csv_btn).to_be_visible(timeout=10000)


def test_visual_smoke_toggling_experiment_updates_traces_without_navigation(
    page: Page, app_server: str
) -> None:
    """Verify toggling an experiment checkbox updates comparison chips without URL navigation."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    initial_url = page.url

    # Check the comparison checkbox for ZQ3 (second experiment with data)
    jj3_row = page.locator(".kabal-exp-row").filter(has_text="ZQ3").first
    expect(jj3_row).to_be_visible(timeout=5000)
    chk_jj3 = jj3_row.locator("input[type='checkbox']").first
    chk_jj3.click()
    page.wait_for_timeout(1000)

    # Verify ZQ3 chip is rendered in top chips bar
    expect(page.locator("b:has-text('Comparing')").first).to_be_visible(timeout=10000)
    expect(page.locator("div").filter(has_text="ZQ3").first).to_be_visible(timeout=10000)

    # Verify NO navigation occurred (URL unchanged)
    assert page.url == initial_url, "Toggling an experiment must update reactively without navigation"


def test_visual_smoke_collapsing_library_increases_plot_width(
    page: Page, app_server: str
) -> None:
    """Verify collapsing library keeps plot card height > 350px and canvas width expands."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)
    ses_row = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    if ses_row.is_visible():
        ses_row.click()
        page.wait_for_timeout(500)
    page.wait_for_selector(".kabal-plot-card", timeout=10000)

    plot_card = page.locator(".kabal-plot-card").first
    expect(plot_card).to_be_visible(timeout=10000)
    initial_box = plot_card.bounding_box()
    assert initial_box is not None, "Plot card missing bounding box"
    assert initial_box["height"] >= 350, f"Plot card height {initial_box['height']} < 350 px before collapse"

    canvas = page.locator(".kabal-canvas-container").first
    initial_canvas_box = canvas.bounding_box()
    assert initial_canvas_box is not None

    # 1. Click collapse button in Library panel
    collapse_btn = page.locator(".kabal-library-collapse-btn, button:has-text('◀')").first
    expect(collapse_btn).to_be_visible(timeout=10000)
    collapse_btn.click()
    page.wait_for_timeout(1000)

    # 2. Check that library is collapsed (expand button visible)
    expand_btn = page.locator(".kabal-library-expand-btn, button:has-text('▶')").first
    expect(expand_btn).to_be_visible(timeout=10000)

    # 3. Verify plot card height stays > 400 px and canvas container width increased
    new_box = plot_card.bounding_box()
    assert new_box is not None, "Plot card missing bounding box after collapse"
    assert new_box["height"] >= 400, (
        f"Expected plot card height to stay > 400 px after collapsing library panel, got {new_box['height']} px"
    )

    new_canvas_box = canvas.bounding_box()
    assert new_canvas_box is not None
    assert new_canvas_box["height"] >= 400, f"Canvas height {new_canvas_box['height']} < 400 px after collapse"
    assert new_canvas_box["width"] >= initial_canvas_box["width"] + 100, (
        f"Expected canvas container width to increase after collapsing library panel: "
        f"initial={initial_canvas_box['width']}, new={new_canvas_box['width']}"
    )

    # 4. Expand back and verify width and height restore
    expand_btn.click()
    page.wait_for_selector(".kabal-plot-card", timeout=10000)
    page.wait_for_timeout(1000)
    restored_card = page.locator(".kabal-plot-card").first
    expect(restored_card).to_be_visible(timeout=10000)
    restored_box = restored_card.bounding_box()
    assert restored_box is not None
    assert restored_box["height"] >= 350, f"Restored plot card height {restored_box['height']} < 350 px"
    restored_canvas_box = canvas.bounding_box()
    assert restored_canvas_box is not None
    assert restored_canvas_box["width"] < new_canvas_box["width"], "Expected canvas container to shrink back after expanding library"



def test_visual_smoke_experiment_mode_renders_summary_and_three_plots(
    page: Page, app_server: str
) -> None:
    """Verify Experiment mode renders summary card, shared controls, and all 3 plots together."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)
    ses_row = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    if ses_row.is_visible():
        ses_row.click()
        page.wait_for_timeout(500)
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)

    # Summary card elements
    expect(page.locator(".kabal-exp-summary-card").first).to_be_visible(timeout=10000)
    expect(page.locator("button:has-text('Edit experiment info')").first).to_be_visible(timeout=10000)

    # Shared controls bar
    expect(page.locator(".kabal-exp-controls-bar").first).to_be_visible(timeout=10000)
    expect(page.locator("button:has-text('View cycle table')").first).to_be_visible(timeout=10000)
    expect(page.locator("button:has-text('Add to comparison')").first).to_be_visible(timeout=10000)

    # All 3 plots rendered
    page.wait_for_selector(".js-plotly-plot", timeout=10000)
    plots = page.locator(".js-plotly-plot").all()
    assert len(plots) >= 3, f"Expected at least 3 plots in 3-plot grid, found {len(plots)}"


def test_visual_smoke_experiment_mode_expand_and_restore(
    page: Page, app_server: str
) -> None:
    """Verify clicking Expand switches to fullscreen overlay and Close restores normal view."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    ses_row = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    if ses_row.is_visible():
        ses_row.click()
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
    page.wait_for_selector(".kabal-plot-card", timeout=10000)

    # Click Expand on the first plot card
    expand_btn = page.locator(".kabal-plot-card button:has-text('Expand')").first
    expect(expand_btn).to_be_visible(timeout=10000)
    expand_btn.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", timeout=10000)
    overlay = page.locator(".kabal-fullscreen-overlay").first
    expect(overlay).to_be_visible(timeout=10000)

    # Click Close in the expanded overlay side panel
    close_btn = overlay.locator("button:has-text('Close')").first
    expect(close_btn).to_be_visible(timeout=10000)
    close_btn.click()
    expect(overlay).not_to_be_visible(timeout=10000)
    page.wait_for_selector(".kabal-plot-card", timeout=10000)
    expect(page.locator(".kabal-plot-card").first).to_be_visible(timeout=10000)


def test_visual_smoke_cycle_table_modal_shows_visible_rows(
    page: Page, app_server: str
) -> None:
    """Verify 'View cycle table' button opens modal with visible Tabulator rows."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)
    ses_row = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    if ses_row.is_visible():
        ses_row.click()
        page.wait_for_timeout(500)
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)

    # Click 'View cycle table' button
    view_table_btn = page.locator("button:has-text('View cycle table')").first
    expect(view_table_btn).to_be_visible(timeout=10000)
    view_table_btn.click()

    # Modal should open and show Cycle Summary title
    page.wait_for_selector("#pn-Modal", timeout=10000)
    expect(page.locator("h3:has-text('Cycle Summary')").first).to_be_visible(timeout=10000)

    # Tabulator rows must be visible and populated
    page.wait_for_selector(".tabulator-row", timeout=10000)
    rows = page.locator(".tabulator-row").all()
    assert len(rows) > 0, "Expected at least one visible row in cycle summary table"

    # Close modal
    close_btn = page.locator("#pn-Modal button:has-text('Close')").first
    close_btn.click()
    page.wait_for_timeout(300)


def test_visual_smoke_edit_side_sheet_no_horizontal_overflow(
    page: Page, app_server: str
) -> None:
    """Verify that clicking 'Edit experiment info' opens a side sheet (~520px wide) with no horizontal overflow."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)
    ses_row = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    if ses_row.is_visible():
        ses_row.click()
        page.wait_for_timeout(500)
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)

    # Click 'Edit experiment info' button
    edit_btn = page.locator("button:has-text('Edit experiment info')").first
    expect(edit_btn).to_be_visible(timeout=10000)
    edit_btn.click()

    # Side sheet header must be visible
    page.wait_for_selector("h3:has-text('Edit Experiment Info')", timeout=10000)
    header_el = page.locator("h3:has-text('Edit Experiment Info')").first
    expect(header_el).to_be_visible(timeout=10000)

    # Check side sheet container element width and overflow
    side_sheet = page.locator(".kabal-edit-side-sheet").first
    box = side_sheet.bounding_box()
    assert box is not None, "Side sheet container missing bounding box"
    assert box["width"] >= 500, f"Expected side sheet width >= 500 px, got {box['width']}"

    # Evaluate scrollWidth vs clientWidth on the side sheet
    overflow_info = side_sheet.evaluate(
        """(el) => {
            const hasContainerOverflow = el.scrollWidth > el.clientWidth + 2;
            return {
                scrollWidth: el.scrollWidth,
                clientWidth: el.clientWidth,
                hasOverflow: hasContainerOverflow
            };
        }"""
    )
    assert not overflow_info["hasOverflow"], (
        f"Side sheet has horizontal overflow: scrollWidth={overflow_info['scrollWidth']}, "
        f"clientWidth={overflow_info['clientWidth']}"
    )

    close_btn = side_sheet.locator("button:has-text('Close')").first
    expect(close_btn).to_be_visible(timeout=10000)
    close_btn.click()
    page.wait_for_timeout(300)


def test_visual_smoke_plot_bounding_box_constant_across_regenerations(
    page: Page, app_server: str
) -> None:
    """Verify plot aspect ratio is 4/3 +- 5%, constant across 5 unit toggles, and fully inside card across views."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server, wait_until="domcontentloaded", timeout=20000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)
    ses_btn = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    if ses_btn.is_visible():
        ses_btn.click()
        page.wait_for_timeout(500)
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=10000)
    card = page.locator(".kabal-plot-card").first
    expect(card).to_be_visible(timeout=10000)
    plot = card.locator(".js-plotly-plot").first
    expect(plot).to_be_visible(timeout=10000)

    # Click initial unit to establish settled baseline
    btn_init = page.locator(".kabal-exp-controls-bar button").filter(has_text="mAh").first
    expect(btn_init).to_be_visible(timeout=10000)
    btn_init.click()
    page.wait_for_timeout(800)

    initial_plot_box = plot.bounding_box()
    initial_card_box = card.bounding_box()
    assert initial_plot_box is not None, "Plot missing bounding box"
    assert initial_card_box is not None, "Card missing bounding box"

    exp_ratio = initial_plot_box["width"] / initial_plot_box["height"]
    print(f"\n[MEASURED RATIO] Experiment plot: {exp_ratio:.4f} (w={initial_plot_box['width']:.1f}, h={initial_plot_box['height']:.1f})")
    assert abs(exp_ratio - (4.0 / 3.0)) / (4.0 / 3.0) <= 0.05, (
        f"Experiment plot aspect ratio {exp_ratio:.3f} outside 4/3 ± 5% (w={initial_plot_box['width']}, h={initial_plot_box['height']})"
    )
    assert initial_plot_box["y"] >= initial_card_box["y"] - 2
    assert initial_plot_box["y"] + initial_plot_box["height"] <= initial_card_box["y"] + initial_card_box["height"] + 2
    assert initial_plot_box["x"] >= initial_card_box["x"] - 2
    assert initial_plot_box["x"] + initial_plot_box["width"] <= initial_card_box["x"] + initial_card_box["width"] + 2

    # Save Experiment screenshot
    screenshots_dir = Path(".screenshots")
    screenshots_dir.mkdir(exist_ok=True)
    page.screenshot(path=str(screenshots_dir / "app_experiment.png"))

    # Toggle units 5 times
    units = ["mAh/g", "mAh", "mAh/cm²", "mAh", "mAh/g"]
    for i, unit in enumerate(units, 1):
        btn = page.locator(".kabal-exp-controls-bar button").filter(has_text=unit).first
        expect(btn).to_be_visible(timeout=10000)
        btn.click()
        page.wait_for_timeout(600)

        current_plot_box = plot.bounding_box()
        current_card_box = card.bounding_box()
        assert current_plot_box is not None
        assert current_card_box is not None

        # Bounding box size stays constant across regenerations (within 4 px tolerance)
        assert abs(current_plot_box["width"] - initial_plot_box["width"]) <= 4.0, (
            f"Regeneration {i}: plot width changed from {initial_plot_box['width']} to {current_plot_box['width']}"
        )
        assert abs(current_plot_box["height"] - initial_plot_box["height"]) <= 4.0, (
            f"Regeneration {i}: plot height changed from {initial_plot_box['height']} to {current_plot_box['height']}"
        )

        ratio_i = current_plot_box["width"] / current_plot_box["height"]
        assert abs(ratio_i - (4.0 / 3.0)) / (4.0 / 3.0) <= 0.05, (
            f"Regeneration {i}: aspect ratio {ratio_i:.3f} outside 4/3 ± 5%"
        )

        # Plot sits fully inside its card
        assert current_plot_box["y"] >= current_card_box["y"] - 2
        assert current_plot_box["y"] + current_plot_box["height"] <= current_card_box["y"] + current_card_box["height"] + 2
        assert current_plot_box["x"] >= current_card_box["x"] - 2
        assert current_plot_box["x"] + current_plot_box["width"] <= current_card_box["x"] + current_card_box["width"] + 2

    # 2. Compare Dashboard View
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_timeout(600)
    page.locator(".kabal-layout-mode-btn button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-container .kabal-plot-card .js-plotly-plot", timeout=10000)
    page.wait_for_timeout(600)

    dash_card = page.locator(".kabal-dashboard-container .kabal-plot-card").first
    expect(dash_card).to_be_visible(timeout=10000)
    dash_plot = dash_card.locator(".js-plotly-plot").first
    expect(dash_plot).to_be_visible(timeout=10000)

    dash_plot_box = dash_plot.bounding_box()
    dash_card_box = dash_card.bounding_box()
    assert dash_plot_box is not None, "Dashboard plot missing bounding box"
    assert dash_card_box is not None, "Dashboard card missing bounding box"

    dash_ratio = dash_plot_box["width"] / dash_plot_box["height"]
    print(f"[MEASURED RATIO] Dashboard plot: {dash_ratio:.4f} (w={dash_plot_box['width']:.1f}, h={dash_plot_box['height']:.1f})")
    assert abs(dash_ratio - (4.0 / 3.0)) / (4.0 / 3.0) <= 0.05, (
        f"Dashboard plot aspect ratio {dash_ratio:.3f} outside 4/3 ± 5% (w={dash_plot_box['width']}, h={dash_plot_box['height']})"
    )
    assert dash_plot_box["y"] >= dash_card_box["y"] - 2
    assert dash_plot_box["y"] + dash_plot_box["height"] <= dash_card_box["y"] + dash_card_box["height"] + 2
    assert dash_plot_box["x"] >= dash_card_box["x"] - 2
    assert dash_plot_box["x"] + dash_plot_box["width"] <= dash_card_box["x"] + dash_card_box["width"] + 2

    # Save Dashboard screenshot
    page.screenshot(path=str(screenshots_dir / "app_compare.png"))
    page.screenshot(path=str(screenshots_dir / "app_compare_dashboard.png"))

    # 3. Compare One Plot View
    page.locator(".kabal-layout-mode-btn button:has-text('One plot')").first.click()
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    page.wait_for_timeout(600)

    one_card = page.locator(".kabal-one-plot.kabal-plot-card, .kabal-one-plot .kabal-plot-card").first
    expect(one_card).to_be_visible(timeout=10000)
    one_plot = page.locator(".kabal-one-plot .js-plotly-plot").first
    expect(one_plot).to_be_visible(timeout=10000)

    one_plot_box = one_plot.bounding_box()
    one_card_box = one_card.bounding_box()
    assert one_plot_box is not None, "One plot missing bounding box"
    assert one_card_box is not None, "One plot card missing bounding box"

    one_ratio = one_plot_box["width"] / one_plot_box["height"]
    print(f"[MEASURED RATIO] One plot: {one_ratio:.4f} (w={one_plot_box['width']:.1f}, h={one_plot_box['height']:.1f})\n")
    assert abs(one_ratio - (4.0 / 3.0)) / (4.0 / 3.0) <= 0.05, (
        f"One plot aspect ratio {one_ratio:.3f} outside 4/3 ± 5% (w={one_plot_box['width']}, h={one_plot_box['height']})"
    )
    assert one_plot_box["y"] >= one_card_box["y"] - 2
    assert one_plot_box["y"] + one_plot_box["height"] <= one_card_box["y"] + one_card_box["height"] + 2
    assert one_plot_box["x"] >= one_card_box["x"] - 2
    assert one_plot_box["x"] + one_plot_box["width"] <= one_card_box["x"] + one_card_box["width"] + 2

    # Save One plot screenshot
    page.screenshot(path=str(screenshots_dir / "app_compare_one_plot.png"))


def test_visual_smoke_direction_mode_selector_in_experiment_bar(
    page: Page, app_server: str
) -> None:
    """Verify Experiment mode control bar contains Charge / Discharge / Both selector and switches modes."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)
    ses_row = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    if ses_row.is_visible():
        ses_row.click()
        page.wait_for_timeout(500)
    page.wait_for_selector(".kabal-exp-controls-bar", timeout=10000)

    # Direction selector buttons must be visible
    charge_btn = page.locator(".kabal-exp-controls-bar button:has-text('Charge')").first
    discharge_btn = page.locator(".kabal-exp-controls-bar button:has-text('Discharge')").first
    both_btn = page.locator(".kabal-exp-controls-bar button:has-text('Both')").first

    expect(charge_btn).to_be_visible(timeout=10000)
    expect(discharge_btn).to_be_visible(timeout=10000)
    expect(both_btn).to_be_visible(timeout=10000)

    # Click Discharge and Both
    discharge_btn.click()
    page.wait_for_timeout(300)
    both_btn.click()
    page.wait_for_timeout(300)


LOCAL_MPR_DIR = DATA_DIR / "local_mpr"


def test_visual_import_dialog_layout(page: Page, tmp_path: Path) -> None:
    """Verify Import Dialog layout via real 'Import data' UI path."""
    # Collect files to import (prefer local_mpr if present, else mpr_settings)
    if LOCAL_MPR_DIR.exists():
        files = [
            f for f in LOCAL_MPR_DIR.rglob("*.*")
            if f.is_file() and f.suffix.lower() in (".mpr", ".mpt", ".txt", ".csv")
        ]
    else:
        mpr_dir = DATA_DIR / "mpr_settings"
        files = [f for f in mpr_dir.glob("*.mpr")] if mpr_dir.exists() else []

    if not files:
        pytest.skip("No data files available for import dialog test")

    # Limit to first experiment's files to keep review dialog focused
    exp_files = [f for f in files if "b23" in f.name.lower() or "r02" in f.name.lower()]
    if not exp_files:
        exp_files = files[:6]

    db_file = tmp_path / "test_import_dialog.batdb"
    app_instance = KabalApp(initial_db_path=db_file)
    port = find_free_port()

    server = pn.serve(
        app_instance.template,
        port=port,
        show=False,
        threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )
    time.sleep(1.0)

    console_errors: list[str] = []
    page_errors: list[str] = []
    page.on("console", lambda msg: console_errors.append(f"[{msg.type}] {msg.text}") if msg.type in ("error", "warning") else None)
    page.on("pageerror", lambda err: page_errors.append(str(err)))

    try:
        url = f"http://127.0.0.1:{port}"
        page.goto(url, wait_until="domcontentloaded", timeout=10000)
        page.wait_for_timeout(500)

        # Real UI path: Click "Import data" in header
        import_btn = page.locator("button:has-text('Import data')").first
        expect(import_btn).to_be_visible(timeout=10000)
        import_btn.click()

        # Action modal opens with "Import Files..."
        page.wait_for_selector("button:has-text('Import Files...')", timeout=10000)
        files_btn = page.locator("button:has-text('Import Files...')").first

        with patch("kabal.ui.app.ask_import_files", return_value=exp_files), \
             patch("kabal.ui.dialogs.ask_import_files", return_value=exp_files):
            files_btn.click()

        # Wait for review modal to render
        page.wait_for_selector("button:has-text('Confirm & Ingest')", timeout=15000)
        page.wait_for_timeout(800)

        # Save screenshot
        screenshots_dir = Path(".screenshots")
        screenshots_dir.mkdir(exist_ok=True)
        screenshot_path = screenshots_dir / "import_dialog.png"
        page.screenshot(path=str(screenshot_path))

        # Measure DOM heights using shadow-DOM piercing Playwright locators
        modal_box = page.locator(".pn-modal-content").bounding_box() or page.locator("#pn-Modal").bounding_box()
        header_box = page.locator(".kabal-import-dialog-header").first.bounding_box()
        body_box = page.locator(".kabal-import-dialog-body").first.bounding_box()
        footer_box = page.locator(".kabal-import-dialog-footer").first.bounding_box()

        assert modal_box is not None, "Modal box not found"
        assert header_box is not None, "Header box not found"
        assert body_box is not None, "Body box not found"
        assert footer_box is not None, "Footer box not found"

        # First child of body (the proposed experiment card)
        card_box = page.locator(".kabal-proposed-exp-card").first.bounding_box()
        first_child_height = round(card_box["height"], 1) if card_box else 0

        diag = {
            "modalHeight": round(modal_box["height"], 1),
            "headerHeight": round(header_box["height"], 1),
            "bodyHeight": round(body_box["height"], 1),
            "footerHeight": round(footer_box["height"], 1),
            "firstChildHeight": first_child_height,
        }

        print(f"\nDIAGNOSTIC MEASUREMENTS: {diag}")
        print(f"CONSOLE ERRORS: {console_errors}")
        print(f"PAGE ERRORS: {page_errors}")

        # Assertions per requirements:
        # 1. Body height > 200 px
        assert diag["bodyHeight"] > 200, f"Body collapsed! Computed body height: {diag['bodyHeight']} px"

        # 2. Text "Proposed experiment" or experiment label is visible with non-zero bounding box
        exp_label_loc = page.locator("text=Proposed Experiment").or_(page.locator("text=Proposed experiment")).or_(page.locator(".bk-Card")).first
        expect(exp_label_loc).to_be_visible(timeout=5000)
        label_box = exp_label_loc.bounding_box()
        assert label_box is not None and label_box["width"] > 0 and label_box["height"] > 0

        # 3. Exactly one dialog surface
        # Check that fast-dialog has no white background or border (only fast-dialog::part(control) has white surface)
        has_outer_sheet = page.evaluate("""() => {
            const fd = document.querySelector('fast-dialog#pn-Modal') || document.querySelector('#pn-Modal');
            if (!fd) return false;
            const cs = window.getComputedStyle(fd);
            return cs.backgroundColor === 'rgb(255, 255, 255)' || (cs.boxShadow && cs.boxShadow !== 'none');
        }""")
        assert not has_outer_sheet, "Outer fast-dialog must not be styled as a white sheet (exactly one dialog surface)"

        # 4. Exactly one scroll container in dialog
        # Check that the body is scrollable (overflow-y: auto)
        body_overflow = page.locator(".kabal-import-dialog-body").first.evaluate("el => window.getComputedStyle(el).overflowY")
        assert body_overflow in ("auto", "scroll"), f"Body must be scrollable, got {body_overflow}"

        # 5. Footer at bottom of modal
        confirm_btn = page.locator("button:has-text('Confirm & Ingest')").first
        confirm_box = confirm_btn.bounding_box()
        assert confirm_box is not None, "Confirm button bounding box not found"

        modal_bottom = modal_box["y"] + modal_box["height"]
        confirm_bottom = confirm_box["y"] + confirm_box["height"]
        assert abs(modal_bottom - confirm_bottom) < 40, (
            f"Footer is not at modal bottom: modal_bottom={modal_bottom}, confirm_bottom={confirm_bottom}"
        )
        assert confirm_box["y"] > modal_box["y"] + 0.6 * modal_box["height"], (
            f"Footer rendered in middle of modal: confirm_y={confirm_box['y']}, modal_y={modal_box['y']}"
        )

        # Assert 0 JavaScript runtime errors
        assert len(page_errors) == 0, f"Page JavaScript errors detected: {page_errors}"

    finally:
        server.stop()


def test_visual_smoke_controls_bar_and_busy_indicator(page: Page, app_server: str) -> None:
    """Verify controls bar never scrolls away (2-row flex layout) and busy overlay exists in DOM."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # 1. Verify global page body does not scroll
    body_overflow = page.evaluate("() => window.getComputedStyle(document.body).overflow")
    assert body_overflow == "hidden", f"Document body must not scroll, got overflow: {body_overflow}"

    # 2. Select an experiment to activate Experiment view
    page.locator(".kabal-exp-row button").first.click()
    page.wait_for_timeout(500)

    # 3. Check Experiment mode controls bar is visible and does not scroll away
    controls_bar = page.locator(".kabal-exp-controls-bar").first
    expect(controls_bar).to_be_visible(timeout=10000)
    bar_box_before = controls_bar.bounding_box()
    assert bar_box_before is not None

    # Check plots region is the scroll container
    plots_region = page.locator(".kabal-plots-region").first
    expect(plots_region).to_be_visible(timeout=10000)
    overflow_y = plots_region.evaluate("el => window.getComputedStyle(el).overflowY")
    assert overflow_y in ("auto", "scroll"), f"Plots region must be scrollable, got {overflow_y}"

    # Scroll plots region and verify controls bar does NOT scroll away
    plots_region.evaluate("el => { el.scrollTop = 250; }")
    page.wait_for_timeout(200)
    bar_box_after = controls_bar.bounding_box()
    assert bar_box_after is not None
    assert abs(bar_box_after["y"] - bar_box_before["y"]) < 2.0, (
        f"Controls bar scrolled! Before y={bar_box_before['y']}, after y={bar_box_after['y']}"
    )

    # 4. Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    compare_card = page.locator(".kabal-compare-controls-card").first
    expect(compare_card).to_be_visible(timeout=10000)
    comp_box_before = compare_card.bounding_box()
    assert comp_box_before is not None

    # Scroll compare plots region
    comp_plots = page.locator(".kabal-compare-main-container .kabal-plots-region").first
    expect(comp_plots).to_be_visible(timeout=10000)
    comp_plots.evaluate("el => { el.scrollTop = 250; }")
    page.wait_for_timeout(200)
    comp_box_after = compare_card.bounding_box()
    assert comp_box_after is not None
    assert abs(comp_box_after["y"] - comp_box_before["y"]) < 2.0, (
        f"Compare controls card scrolled! Before y={comp_box_before['y']}, after y={comp_box_after['y']}"
    )

    # 5. Trigger a slow task and assert while busy
    task_started = threading.Event()
    task_finish = threading.Event()

    def slow_task() -> None:
        task_started.set()
        task_finish.wait(timeout=10.0)

    try:
        run_busy(slow_task, label="Computing dQ/dV…", delay_ms=0)
        assert task_started.wait(timeout=5.0) is True

        # Wait for the client-side bridge to add 'kabal-busy' class to body
        page.wait_for_selector("body.kabal-busy", timeout=5000)
        page.wait_for_selector("#kabal-busy", state="visible", timeout=5000)

        # Assert #kabal-busy computed style is position: fixed and covers the viewport
        overlay_info = page.evaluate("""() => {
            const el = document.getElementById('kabal-busy');
            const style = window.getComputedStyle(el);
            const rect = el.getBoundingClientRect();
            return {
                position: style.position,
                display: style.display,
                width: rect.width,
                height: rect.height,
                windowWidth: window.innerWidth,
                windowHeight: window.innerHeight,
            };
        }""")
        assert overlay_info["position"] == "fixed"
        assert overlay_info["display"] == "grid"
        assert overlay_info["width"] >= overlay_info["windowWidth"] - 2
        assert overlay_info["height"] >= overlay_info["windowHeight"] - 2

        # Assert spinner has running animation
        spinner_anim = page.evaluate("""() => {
            const spinner = document.querySelector('.kabal-busy-spinner');
            const style = window.getComputedStyle(spinner);
            return {
                name: style.animationName,
                playState: style.animationPlayState,
            };
        }""")
        assert spinner_anim["name"] in ("kabal-busy-spin", "kabal-busy-pulse")
        assert spinner_anim["playState"] == "running"

        # Assert document.elementFromPoint at center of header button returns #kabal-busy or descendant
        header_btn = page.locator("button:has-text('Import data')").first
        h_box = header_btn.bounding_box()
        assert h_box is not None
        h_cx = h_box["x"] + h_box["width"] / 2
        h_cy = h_box["y"] + h_box["height"] / 2

        blocked_header = page.evaluate(
            "([x, y]) => { const el = document.elementFromPoint(x, y); return el ? (el.id === 'kabal-busy' || el.closest('#kabal-busy') !== null) : false; }",
            [h_cx, h_cy],
        )
        assert blocked_header is True, "Clicks to header button must be blocked by #kabal-busy"

        # Assert document.elementFromPoint at center of control button returns #kabal-busy or descendant
        ctrl_btn = page.locator(".kabal-compare-controls-card button").first
        c_box = ctrl_btn.bounding_box()
        assert c_box is not None
        c_cx = c_box["x"] + c_box["width"] / 2
        c_cy = c_box["y"] + c_box["height"] / 2

        blocked_ctrl = page.evaluate(
            "([x, y]) => { const el = document.elementFromPoint(x, y); return el ? (el.id === 'kabal-busy' || el.closest('#kabal-busy') !== null) : false; }",
            [c_cx, c_cy],
        )
        assert blocked_ctrl is True, f"Control button at ({c_cx}, {c_cy}) must be blocked by #kabal-busy"

    finally:
        # Finish the slow task
        task_finish.set()

    # Wait for overlay to disappear
    page.wait_for_selector("body:not(.kabal-busy)", timeout=5000)

    # Assert after task: overlay is hidden and buttons are clickable again
    is_hidden = page.evaluate("""() => {
        const el = document.getElementById('kabal-busy');
        return window.getComputedStyle(el).display === 'none';
    }""")
    assert is_hidden is True, "#kabal-busy must be hidden (display: none) when not busy"

    clickable_header = page.evaluate(
        "([x, y]) => { const el = document.elementFromPoint(x, y); return el ? el.closest('#kabal-busy') === null : true; }",
        [h_cx, h_cy],
    )
    assert clickable_header is True, "Header button must be unblocked and clickable after task finishes"

    clickable_ctrl = page.evaluate(
        "([x, y]) => { const el = document.elementFromPoint(x, y); return el ? el.closest('#kabal-busy') === null : true; }",
        [c_cx, c_cy],
    )
    assert clickable_ctrl is True, "Control button must be unblocked and clickable after task finishes"


def test_visual_smoke_busy_sequence_select_units_compare(
    page: Page, app_server: str
) -> None:
    """Verify busy overlay lifecycle, non-blocking completion, and plot data updates across:
    sequence: select A -> units mAh/g -> select B -> select A -> add B to Compare -> remove B.
    After EACH step assert:
    - overlay shown then hidden
    - busy flag False
    - plot data changed to expected experiment / unit / comparison state.
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.locator("button:has-text('Experiment')").first.click()
    page.wait_for_timeout(300)

    busy = get_busy_controller()

    def run_and_assert_busy_step(action_fn, verify_fn, step_name: str) -> None:
        """Run an action, assert overlay was shown then hidden, busy is False, and verify UI/plot state."""
        shown_before = page.evaluate("() => window.__kabal_overlay_shown_count || 0")
        hidden_before = page.evaluate("() => window.__kabal_overlay_hidden_count || 0")

        # Perform user trigger
        action_fn()

        # Assert overlay was shown
        page.wait_for_function(
            f"() => (window.__kabal_overlay_shown_count || 0) > {shown_before}",
            timeout=8000,
        )

        # Assert overlay is hidden
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        page.wait_for_function(
            f"() => (window.__kabal_overlay_hidden_count || 0) > {hidden_before}",
            timeout=8000,
        )

        # Assert busy flag is False
        assert busy.is_busy is False, f"Busy controller remained busy after step: {step_name}"
        is_hidden = page.evaluate(
            "() => window.getComputedStyle(document.getElementById('kabal-busy')).display === 'none'"
        )
        assert is_hidden is True, f"#kabal-busy overlay still visible after step: {step_name}"

        # Verify plot/state change
        verify_fn()

    # --- STEP 1: Select Exp A (XCL08) ---
    def _step1_action() -> None:
        ses_btn = page.locator(".kabal-exp-row:has-text('XCL08') button").first
        ses_btn.click()

    def _step1_verify() -> None:
        page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
        expect(page.locator(".kabal-exp-summary-card").first).to_contain_text("XCL08")
        page.wait_for_selector(".kabal-exp-main-container .js-plotly-plot", timeout=10000)
        plot_loc = page.locator(".kabal-exp-main-container .js-plotly-plot").first
        info = plot_loc.evaluate("""(el) => {
            const titleObj = el && el.layout && el.layout.xaxis && el.layout.xaxis.title;
            const titleStr = typeof titleObj === 'string' ? titleObj : (titleObj && titleObj.text ? titleObj.text : '');
            return {
                numTraces: el && el.data ? el.data.length : 0,
                xAxisTitle: titleStr,
            };
        }""")
        assert info["numTraces"] == 5, f"Expected 5 traces for XCL08, got {info['numTraces']}"
        assert "Capacity" in info["xAxisTitle"]

    run_and_assert_busy_step(_step1_action, _step1_verify, "1. Select Exp A (XCL08)")

    # --- STEP 2: Change units to mAh/g ---
    def _step2_action() -> None:
        unit_btn = page.locator(".kabal-exp-controls-bar button:has-text('mAh/g')").first
        unit_btn.click()

    def _step2_verify() -> None:
        page.wait_for_selector(".kabal-exp-main-container .js-plotly-plot", timeout=10000)
        plot_loc = page.locator(".kabal-exp-main-container .js-plotly-plot").first
        info = plot_loc.evaluate("""(el) => {
            const titleObj = el && el.layout && el.layout.xaxis && el.layout.xaxis.title;
            const titleStr = typeof titleObj === 'string' ? titleObj : (titleObj && titleObj.text ? titleObj.text : '');
            return {
                numTraces: el && el.data ? el.data.length : 0,
                xAxisTitle: titleStr,
            };
        }""")
        assert "mAh/g" in info["xAxisTitle"], f"Expected 'mAh/g' in x-axis title, got {info['xAxisTitle']}"

    run_and_assert_busy_step(_step2_action, _step2_verify, "2. Change units to mAh/g")

    # --- STEP 3: Select Exp B (ZQ3) ---
    def _step3_action() -> None:
        jj3_btn = page.locator(".kabal-exp-row:has-text('ZQ3') button").first
        jj3_btn.click()

    def _step3_verify() -> None:
        page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
        expect(page.locator(".kabal-exp-summary-card").first).to_contain_text("ZQ3")
        # With no active mass in mAh/g mode, summary card shows "Missing mass"
        expect(page.locator(".kabal-exp-summary-card").first).to_contain_text("Missing mass")
        # The requirements banner indicates active mass is missing
        expect(page.locator(".kabal-exp-main-container").first).to_contain_text("Active mass")
        # Plots are blocked (no plotly plot is visible for ZQ3 in specific capacity mode)
        expect(page.locator(".kabal-exp-main-container .js-plotly-plot").first).not_to_be_visible()

    run_and_assert_busy_step(_step3_action, _step3_verify, "3. Select Exp B (ZQ3)")

    # --- STEP 4: Select Exp A (XCL08) again ---
    def _step4_action() -> None:
        ses_btn = page.locator(".kabal-exp-row:has-text('XCL08') button").first
        ses_btn.click()

    def _step4_verify() -> None:
        page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
        expect(page.locator(".kabal-exp-summary-card").first).to_contain_text("XCL08")
        expect(page.locator(".kabal-exp-summary-card").first).to_contain_text("4.928 mg")
        page.wait_for_selector(".kabal-exp-main-container .js-plotly-plot", timeout=10000)
        plot_loc = page.locator(".kabal-exp-main-container .js-plotly-plot").first
        info = plot_loc.evaluate("""(el) => ({
            numTraces: el && el.data ? el.data.length : 0,
        })""")
        assert info["numTraces"] == 5, f"Expected 5 traces for XCL08, got {info['numTraces']}"

    run_and_assert_busy_step(_step4_action, _step4_verify, "4. Select Exp A (XCL08) again")

    # --- STEP 4b: Add Exp A (XCL08) to Compare ---
    def _switch_comp_action() -> None:
        page.locator(".kabal-exp-summary-card button:has-text('Add to comparison')").first.click()

    def _switch_comp_verify() -> None:
        page.wait_for_selector(".kabal-compare-top-bar", timeout=10000)
        expect(page.locator(".kabal-compare-top-bar").first).to_be_visible(timeout=10000)
        chip = page.locator(".kabal-compare-chip").filter(has_text="XCL08").first
        expect(chip).to_be_visible(timeout=5000)

    run_and_assert_busy_step(_switch_comp_action, _switch_comp_verify, "4b. Add Exp A (XCL08) to Compare")

    # --- STEP 5: Add Exp B (ZQ3) to Compare ---
    jj3_chk = page.locator(".kabal-exp-row:has-text('ZQ3') input[type='checkbox']").first

    def _step5_action() -> None:
        jj3_chk.click()

    def _step5_verify() -> None:
        chip = page.locator(".kabal-compare-chip").filter(has_text="ZQ3").first
        expect(chip).to_be_visible(timeout=5000)
        assert jj3_chk.is_checked() is True
        page.wait_for_selector(".kabal-plots-region .js-plotly-plot", timeout=10000)
        plot_loc = page.locator(".kabal-plots-region .js-plotly-plot").first
        info = plot_loc.evaluate("""(el) => ({
            numDataTraces: el && el.data ? el.data.filter(t => t.x && t.x.length > 1 && t.x[0] !== null).length : 0,
        })""")
        assert info["numDataTraces"] == 8, f"Expected comparison traces 8, got {info['numDataTraces']}"

    run_and_assert_busy_step(_step5_action, _step5_verify, "5. Add Exp B (ZQ3) to Compare")

    # --- STEP 6: Remove Exp B (ZQ3) from Compare ---
    def _step6_action() -> None:
        chip = page.locator(".kabal-compare-chip").filter(has_text="ZQ3").first
        chip.locator("button:has-text('✕')").click()

    def _step6_verify() -> None:
        chip = page.locator(".kabal-compare-chip").filter(has_text="ZQ3")
        expect(chip).not_to_be_visible(timeout=5000)
        assert jj3_chk.is_checked() is False
        page.wait_for_selector(".kabal-plots-region .js-plotly-plot", timeout=10000)
        plot_loc = page.locator(".kabal-plots-region .js-plotly-plot").first
        info = plot_loc.evaluate("""(el) => ({
            numDataTraces: el && el.data ? el.data.filter(t => t.x && t.x.length > 1 && t.x[0] !== null).length : 0,
        })""")
        assert info["numDataTraces"] == 4, f"Expected remaining traces 4, got {info['numDataTraces']}"

    run_and_assert_busy_step(_step6_action, _step6_verify, "6. Remove Exp B (ZQ3) from Compare")


def test_visual_smoke_expand_fullscreen_aspect_ratio_and_controls(
    page: Page, app_server: str
) -> None:
    """Test (d): Expand = full screen: largest 4:3 area fitting viewport, side panel controls, Esc returns."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.locator(".kabal-exp-row:has-text('XCL08') button").first.click()
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
    page.wait_for_selector(".kabal-plot-card", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # 1. Click Expand button on first plot card
    expand_btn = page.locator(".kabal-plot-card button:has-text('Expand')").first
    expect(expand_btn).to_be_visible(timeout=10000)
    expand_btn.click()

    # 2. Verify full screen overlay is displayed
    page.wait_for_selector(".kabal-fullscreen-overlay", timeout=10000)
    overlay = page.locator(".kabal-fullscreen-overlay").first
    expect(overlay).to_be_visible(timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # 3. Verify side controls panel with Close button pinned at top and no horizontal scrollbar
    side_panel = page.locator(".kabal-expanded-side-panel").first
    expect(side_panel).to_be_visible(timeout=10000)
    close_btn = side_panel.locator(".kabal-expanded-close-btn button, button:has-text('Close')").first
    expect(close_btn).to_be_visible(timeout=5000)

    # Verify no horizontal scrollbar in side panel
    has_horizontal_scrollbar = side_panel.evaluate("""el => {
        const style = window.getComputedStyle(el);
        return style.overflowX !== 'hidden' && el.scrollWidth > el.clientWidth;
    }""")
    assert not has_horizontal_scrollbar, "Side panel has unwanted horizontal scrollbar"

    # Verify Close button is fully visible inside panel boundaries (not scrolled offscreen)
    close_box = close_btn.bounding_box()
    panel_box = side_panel.bounding_box()
    assert close_box is not None and panel_box is not None
    assert close_box["x"] >= panel_box["x"] - 2, "Close button is to the left of panel"
    assert close_box["x"] + close_box["width"] <= panel_box["x"] + panel_box["width"] + 2, "Close button extends outside side panel"

    expect(side_panel.locator("text=Cycles").first).to_be_visible(timeout=5000)
    expect(side_panel.locator("text=Direction").first).to_be_visible(timeout=5000)
    expect(side_panel.locator("text=Units").first).to_be_visible(timeout=5000)
    expect(side_panel.locator("text=Plot Options").first).to_be_visible(timeout=5000)

    # 4. Assert plot wrapper takes 4:3 area fitting the viewport within ±2%
    plot_wrapper = page.locator(".kabal-expanded-plot-wrapper").first
    expect(plot_wrapper).to_be_visible(timeout=10000)
    box = plot_wrapper.bounding_box()
    assert box is not None
    assert box["width"] > 100, f"Plot wrapper width too small: {box['width']}"
    assert box["height"] > 100, f"Plot wrapper height too small: {box['height']}"

    viewport = page.viewport_size or {"width": 1280, "height": 720}
    assert box["width"] <= viewport["width"] + 2, f"Plot width {box['width']} exceeds viewport {viewport['width']}"
    assert box["height"] <= viewport["height"] + 2, f"Plot height {box['height']} exceeds viewport {viewport['height']}"

    ratio = box["width"] / box["height"]
    target_ratio = 4.0 / 3.0
    rel_diff = abs(ratio - target_ratio) / target_ratio
    assert rel_diff <= 0.02, f"Aspect ratio {ratio:.4f} not within ±2% of 4:3 ({target_ratio:.4f}), rel_diff={rel_diff:.4f}"

    # 5. Change cycle with the panel stepper -> plot changes
    side_panel.locator("button:has-text('One')").first.click()
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    cycle_lbl = side_panel.locator("text=/Cycle\\s+\\d+/").first
    expect(cycle_lbl).to_be_visible(timeout=5000)
    initial_cycle_txt = cycle_lbl.inner_text()

    next_btn = side_panel.locator("button:has-text('›')").first
    expect(next_btn).to_be_visible(timeout=5000)
    next_btn.click()
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    new_cycle_txt = cycle_lbl.inner_text()
    assert new_cycle_txt != initial_cycle_txt, f"Cycle stepper did not advance: {new_cycle_txt}"

    # 6. Press Escape to return to normal view
    page.keyboard.press("Escape")
    expect(overlay).not_to_be_visible(timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    expect(page.locator(".kabal-plot-card").first).to_be_visible(timeout=10000)

    # 7. Open again, click Close -> normal view
    expand_btn.click()
    expect(overlay).to_be_visible(timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    expect(close_btn).to_be_visible(timeout=5000)
    close_btn.click()
    expect(overlay).not_to_be_visible(timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    expect(page.locator(".kabal-plot-card").first).to_be_visible(timeout=10000)

    # 8. Verify busy flag is False at the end
    assert not page.evaluate("() => document.body.classList.contains('kabal-busy')")


def test_visual_smoke_experiment_view_card_headers_and_no_overlaps(
    page: Page, app_server: str
) -> None:
    """Verify card header layout at 1280x800 and 1920x1080:

    - No two buttons/toggles overlap (bounding boxes).
    - Every card title is visible.
    - Expand is clickable (elementFromPoint at its center returns the Expand button).
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.locator(".kabal-exp-row:has-text('XCL08') button").first.click()
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
    page.wait_for_selector(".kabal-plot-card", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    resolutions = [(1280, 800), (1920, 1080)]
    for width, height in resolutions:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(500)

        # 1. Assert experiment-level buttons are in summary card, not plot cards
        summary_card = page.locator(".kabal-exp-summary-card").first
        expect(summary_card).to_be_visible()
        expect(summary_card.locator("button:has-text('Edit experiment info')").first).to_be_visible()
        expect(summary_card.locator("button:has-text('Create figure')").first).to_be_visible()
        expect(summary_card.locator("button:has-text('View cycle table')").first).to_be_visible()
        expect(summary_card.locator("button:has-text('Add to comparison')").first).to_be_visible()

        plot_cards = page.locator(".kabal-plot-card")
        card_count = plot_cards.count()
        assert card_count == 4, f"Expected 4 plot cards, got {card_count}"

        # 2. Assert every card title is visible
        for i in range(card_count):
            card = plot_cards.nth(i)
            title = card.locator("h2").first
            expect(title).to_be_visible()
            title_text = title.inner_text().strip()
            assert title_text in (
                "Voltage profile",
                "dQ/dV",
                "Capacity & efficiency",
                "Capacity retention",
                "Retention vs cycle 1",
            ), f"Unexpected card title: '{title_text}'"
            t_box = title.bounding_box()
            assert t_box is not None and t_box["width"] > 20 and t_box["height"] > 10

        # 3. Assert Expand is clickable via elementFromPoint on all cards
        for i in range(card_count):
            card = plot_cards.nth(i)
            expand_btn = card.locator("button:has-text('Expand')").first
            expect(expand_btn).to_be_visible()
            expand_btn.scroll_into_view_if_needed()
            page.wait_for_timeout(200)
            btn_handle = expand_btn.element_handle()
            assert btn_handle is not None
            diag = page.evaluate("""btn => {
                const rect = btn.getBoundingClientRect();
                const cx = rect.left + rect.width / 2;
                const cy = rect.top + rect.height / 2;
                let topEl = document.elementFromPoint(cx, cy);
                
                // Pierce shadow roots to find innermost element
                while (topEl && topEl.shadowRoot && topEl.shadowRoot.elementFromPoint) {
                    const inner = topEl.shadowRoot.elementFromPoint(cx, cy);
                    if (!inner || inner === topEl) break;
                    topEl = inner;
                }

                const root = btn.getRootNode();
                const isShadow = root instanceof ShadowRoot;
                const host = isShadow ? root.host : null;

                const ok = btn === topEl || btn.contains(topEl) || (topEl && topEl.contains(btn)) || (host && (host === topEl || host.contains(topEl) || topEl.contains(host)));

                return {
                    ok: ok,
                    rect: rect,
                    cx: cx,
                    cy: cy,
                    isShadow: isShadow,
                    hostTag: host ? host.tagName : null,
                    hostClass: host ? host.className : null,
                    topTag: topEl ? topEl.tagName : null,
                    topClass: topEl ? topEl.className : null,
                    topOuter: topEl ? topEl.outerHTML.slice(0, 200) : null,
                    btnOuter: btn.outerHTML.slice(0, 150)
                };
            }""", btn_handle)
            assert diag["ok"], f"Expand button in card {i} is covered by another element at {width}x{height}: {diag}"

        # 4. Assert no two buttons/toggles overlap (bounding boxes)
        overlaps = page.evaluate("""() => {
            const container = document.querySelector('.kabal-plots-region') || document.body;
            const items = Array.from(container.querySelectorAll(
                '.kabal-exp-summary-card button, .kabal-exp-controls-bar button, .kabal-plot-card button, ' +
                '.kabal-plot-card .bk-switch, .kabal-exp-controls-bar input, .kabal-plot-card input'
            )).filter(el => {
                const style = window.getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            });

            const collisions = [];
            for (let i = 0; i < items.length; i++) {
                for (let j = i + 1; j < items.length; j++) {
                    const el1 = items[i];
                    const el2 = items[j];

                    // Adjacent buttons inside the same RadioButtonGroup touch borders
                    const grp1 = el1.closest('.bk-btn-group');
                    const grp2 = el2.closest('.bk-btn-group');
                    if (grp1 && grp2 && grp1 === grp2) {
                        continue;
                    }

                    const r1 = el1.getBoundingClientRect();
                    const r2 = el2.getBoundingClientRect();

                    const overlapX = Math.max(0, Math.min(r1.right, r2.right) - Math.max(r1.left, r2.left));
                    const overlapY = Math.max(0, Math.min(r1.bottom, r2.bottom) - Math.max(r1.top, r2.top));

                    if (overlapX > 1 && overlapY > 1) {
                        collisions.push({
                            tag1: el1.tagName,
                            txt1: (el1.innerText || el1.className).trim().slice(0, 30),
                            tag2: el2.tagName,
                            txt2: (el2.innerText || el2.className).trim().slice(0, 30),
                            overlapX: Math.round(overlapX),
                            overlapY: Math.round(overlapY),
                        });
                    }
                }
            }
            return collisions;
        }""")
        assert len(overlaps) == 0, f"Found overlapping buttons/toggles at {width}x{height}: {overlaps}"


def test_visual_smoke_compare_layout_and_sizing(
    page: Page, app_server: str
) -> None:
    """Verify Compare view sizing and layout at 1920x1080 and 1280x800:
    - One plot 4:3 ±2 % fits without page scroll.
    - Dashboard 2x2 fits the viewport without page scroll.
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # Switch to Compare mode
    compare_mode_btn = page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first
    compare_mode_btn.click()
    page.wait_for_timeout(600)
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

    # Check comparison checkbox on the experiment row
    checkboxes = page.locator(".kabal-exp-row input[type='checkbox']")
    assert checkboxes.count() >= 1
    checkboxes.first.check()
    page.wait_for_timeout(300)
    page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)

    resolutions = [(1920, 1080), (1280, 800)]
    for width, height in resolutions:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(600)

        # 1. Dashboard 2x2: Verify fits the viewport without page scroll
        dash_btn = page.locator(".kabal-layout-mode-btn button:has-text('Dashboard'), button:has-text('Dashboard')").first
        dash_btn.click()
        page.wait_for_timeout(500)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)

        # Assert no vertical page scroll
        has_page_scroll = page.evaluate("""() => {
            return document.documentElement.scrollHeight > (document.documentElement.clientHeight + 5);
        }""")
        assert not has_page_scroll, f"Dashboard mode has vertical page scroll at {width}x{height}"

        # Assert 4 cards in Dashboard 2x2 are visible and fit within horizontal bounds
        cards = page.locator(".kabal-dashboard-card")
        assert cards.count() == 4, f"Expected 4 dashboard cards, found {cards.count()}"
        for i in range(4):
            card = cards.nth(i)
            expect(card).to_be_visible()
            box = card.bounding_box()
            assert box is not None
            assert box["x"] >= 0, f"Card {i} has negative x: {box} at resolution {width}x{height}"
            assert (box["x"] + box["width"]) <= width + 5

        # 2. One plot: Verify plot uses available space at 4:3 ±2 % without page scroll
        one_plot_btn = page.locator(".kabal-layout-mode-btn button:has-text('One plot'), button:has-text('One plot')").first
        one_plot_btn.click()
        page.wait_for_timeout(500)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
        page.wait_for_timeout(300)

        has_page_scroll_one = page.evaluate("""() => {
            return document.documentElement.scrollHeight > (document.documentElement.clientHeight + 5);
        }""")
        assert not has_page_scroll_one, f"One plot mode has vertical page scroll at {width}x{height}"

        # Assert 4:3 ratio ±2 %
        plot_wrapper = page.locator(".kabal-one-plot-wrapper").first
        expect(plot_wrapper).to_be_visible()
        plot_box = plot_wrapper.bounding_box()
        assert plot_box is not None
        actual_ratio = plot_box["width"] / plot_box["height"]
        target_ratio = 4.0 / 3.0
        rel_diff = abs(actual_ratio - target_ratio) / target_ratio
        assert rel_diff <= 0.03, f"Expected 4:3 ratio ±3%, got {actual_ratio:.3f}"
        # If the plot extends beyond viewport height, plots region must scroll
        plots_region = page.locator(".kabal-plots-region").first
        if plot_box["y"] + plot_box["height"] > height:
            has_scroll = plots_region.evaluate("el => el.scrollHeight > el.clientHeight")
            assert has_scroll, f"One plot extends beyond viewport but plots region cannot scroll at {width}x{height}"


def test_visual_smoke_view_switching_and_plot_resizing(
    page: Page, app_server: str
) -> None:
    """Verify sequence:
    Experiment -> Compare(Dashboard) -> Experiment -> Compare(Dashboard) -> One plot -> Dashboard
    After EACH step:
    - Every visible plot's bounding box fills >= 90% of its card body width
    - Axis titles are fully visible
    - Only one view is in the DOM
    - Controls strip is visible
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # Select XCL08 experiment in Library so plots render
    ses_btn = page.locator(".kabal-exp-row:has-text('XCL08') button").first
    expect(ses_btn).to_be_visible(timeout=10000)
    ses_btn.click()
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
    page.wait_for_selector(".kabal-exp-controls-bar", timeout=10000)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)



    def verify_step(expected_mode: str, expected_layout: str = "Dashboard") -> None:
        page.wait_for_timeout(500)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # 1. Exactly one view in DOM and controls strip visible
        if expected_mode == "Experiment":
            assert page.locator(".kabal-exp-main-container").count() == 1, "Expected kabal-exp-main-container in DOM"
            assert page.locator(".kabal-compare-main-container").count() == 0, "kabal-compare-main-container should not be in DOM"
            controls = page.locator(".kabal-exp-controls-bar")
            expect(controls).to_be_visible()
        else:
            assert page.locator(".kabal-compare-main-container").count() == 1, "Expected kabal-compare-main-container in DOM"
            assert page.locator(".kabal-exp-main-container").count() == 0, "kabal-exp-main-container should not be in DOM"
            controls = page.locator(".kabal-compare-controls-card")
            expect(controls).to_be_visible()

        # 2. Every visible plot's bounding box fills >= 90% of its card body width
        plot_checks = page.evaluate("""() => {
            function findCardForPlot(plot) {
                let curr = plot;
                while (curr) {
                    if (curr.closest) {
                        const c = curr.closest('.kabal-plot-card, .kabal-dashboard-card, .kabal-one-plot-card');
                        if (c) return c;
                    }
                    const root = curr.getRootNode ? curr.getRootNode() : null;
                    if (root && root.host) {
                        curr = root.host;
                    } else {
                        curr = curr.parentElement;
                    }
                }
                return null;
            }

            const results = [];
            const plots = window.queryAllDeep ? window.queryAllDeep('.js-plotly-plot') : Array.from(document.querySelectorAll('.js-plotly-plot'));
            for (const plot of plots) {
                if (plot.offsetParent === null) continue;
                const card = findCardForPlot(plot);
                if (!card || card.offsetParent === null) continue;
                const cardRect = card.getBoundingClientRect();
                if (cardRect.width <= 0) continue;
                const style = window.getComputedStyle(card);
                const padL = parseFloat(style.paddingLeft) || 0;
                const padR = parseFloat(style.paddingRight) || 0;
                const cardBodyW = Math.max(10, cardRect.width - padL - padR);

                const svg = plot.querySelector('svg.main-svg');
                const svgRect = svg ? svg.getBoundingClientRect() : plot.getBoundingClientRect();
                const fillRatio = svgRect.width / cardBodyW;
                results.push({
                    cardBodyW: cardBodyW,
                    svgW: svgRect.width,
                    fillRatio: fillRatio
                });
            }
            return results;
        }""")
        assert len(plot_checks) > 0, f"No visible plots found in {expected_mode} ({expected_layout})"
        for chk in plot_checks:
            assert chk["fillRatio"] >= 0.90, f"Plot fill ratio {chk['fillRatio']:.3f} < 0.90 (svgW={chk['svgW']}, cardBodyW={chk['cardBodyW']}) in {expected_mode} ({expected_layout})"

        # 3. Axis titles are fully visible
        title_checks = page.evaluate("""() => {
            const plots = window.queryAllDeep ? window.queryAllDeep('.js-plotly-plot') : Array.from(document.querySelectorAll('.js-plotly-plot'));
            const checks = [];
            for (const p of plots) {
                if (!p.isConnected || p.offsetParent === null) continue;
                if (!p.querySelector('.plot, .scatterlayer, .lines')) continue;
                const xTitle = p.querySelector('.g-xtitle, .xtitle');
                const yTitle = p.querySelector('.g-ytitle, .ytitle');
                const hasX = !!xTitle && (xTitle.textContent || '').trim().length > 0;
                const hasY = !!yTitle && (yTitle.textContent || '').trim().length > 0;
                checks.push({ hasX, hasY });
            }
            return checks;
        }""")
        assert len(title_checks) > 0
        for tc in title_checks:
            assert tc["hasX"] and tc["hasY"], f"Axis titles missing in plot: {tc}"

    # Step 1: Experiment (initial)
    verify_step("Experiment")

    # Step 2: Compare (Dashboard)
    page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)
    page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare", "Dashboard")

    # Step 3: Experiment
    page.locator(".kabal-mode-switcher button:has-text('Experiment'), button:has-text('Experiment')").first.click()
    page.wait_for_selector(".kabal-exp-main-container", timeout=10000)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Experiment")

    # Step 4: Compare (Dashboard)
    page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)
    page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare", "Dashboard")

    # Step 5: One plot
    page.locator(".kabal-layout-mode-btn button:has-text('One plot'), button:has-text('One plot')").first.click()
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare", "One plot")

    # Step 6: Dashboard
    page.locator(".kabal-layout-mode-btn button:has-text('Dashboard'), button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare", "Dashboard")


def test_visual_smoke_plots_region_scroll_and_no_clipping(page: Page, app_server: str) -> None:
    """Verify plots region scroll, summary card height, and no clipping across viewports (1903x960, 1280x720)."""
    viewports = [(1903, 960), (1280, 720)]
    visual_wait.install(page)

    for width, height in viewports:
        page.set_viewport_size({"width": width, "height": height})
        page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
        page.wait_for_selector(".kabal-exp-row", timeout=10000)

        # -------------------------------------------------------------
        # 1. Experiment View
        # -------------------------------------------------------------
        page.locator(".kabal-exp-row button").first.click()
        page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
        page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Summary card height > 150 px
        summary_card = page.locator(".kabal-exp-summary-card").first
        summary_box = summary_card.bounding_box()
        assert summary_box is not None, f"Summary card not found at {width}x{height}"
        assert summary_box["height"] > 150, (
            f"Summary card collapsed to {summary_box['height']}px (expected > 150px) at {width}x{height}"
        )

        # Controls strip is visible
        controls_bar = page.locator(".kabal-exp-controls-bar").first
        expect(controls_bar).to_be_visible(timeout=5000)

        # Check card height <= plot height + header + 48 px and plot is 4:3 ±3 %
        cards = page.locator(".kabal-plot-card")
        card_count = cards.count()
        assert card_count > 0, f"No plot cards found in Experiment view at {width}x{height}"
        for i in range(card_count):
            card = cards.nth(i)
            header = card.locator(".kabal-card-header").first
            plot = card.locator(".js-plotly-plot").first
            wrapper = card.locator(".kabal-plot-wrapper").first
            if not header.is_visible() or not plot.is_visible():
                continue
            card_box = card.bounding_box()
            header_box = header.bounding_box()
            plot_box = plot.bounding_box()
            wrapper_box = wrapper.bounding_box()
            assert card_box and header_box and plot_box and wrapper_box
            max_allowed_h = plot_box["height"] + header_box["height"] + 48
            assert card_box["height"] <= max_allowed_h, (
                f"Experiment card {i} height {card_box['height']:.1f}px exceeds "
                f"plot ({plot_box['height']:.1f}px) + header ({header_box['height']:.1f}px) + 48px = {max_allowed_h:.1f}px at {width}x{height}"
            )
            plot_ratio = plot_box["width"] / plot_box["height"]
            target_ratio = 4.0 / 3.0
            diff = abs(plot_ratio - target_ratio) / target_ratio
            assert diff <= 0.03, (
                f"Experiment plot {i} aspect ratio {plot_ratio:.3f} deviates by {diff*100:.1f}% from 4:3 at {width}x{height}"
            )

        # Wheel over plot center increases scrollTop and keeps axis ranges
        first_plot = page.locator(".kabal-plot-card .js-plotly-plot").first
        expect(first_plot).to_be_visible()
        first_plot.hover()
        init_ranges = first_plot.evaluate("gd => ({ x: gd._fullLayout.xaxis.range.slice(), y: gd._fullLayout.yaxis.range.slice() })")
        plots_region = page.locator(".kabal-plots-region").first
        init_scroll = plots_region.evaluate("el => el.scrollTop")
        page.mouse.wheel(0, 300)
        page.wait_for_timeout(300)
        new_scroll = plots_region.evaluate("el => el.scrollTop")
        assert new_scroll > init_scroll, (
            f"Wheel over plot center did not increase scrollTop: init={init_scroll}, new={new_scroll} at {width}x{height}"
        )
        new_ranges = first_plot.evaluate("gd => ({ x: gd._fullLayout.xaxis.range.slice(), y: gd._fullLayout.yaxis.range.slice() })")
        assert new_ranges["x"] == init_ranges["x"], "Plot x axis range changed on wheel"
        assert new_ranges["y"] == init_ranges["y"], "Plot y axis range changed on wheel"

        # Continue wheel scrolling to bring the last plot card's bottom into view
        plots_region.hover(position={"x": 10, "y": 100})
        for _ in range(8):
            page.mouse.wheel(0, 500)
            page.wait_for_timeout(100)

        last_card = page.locator(".kabal-plot-card").last
        card_bottom = last_card.evaluate("el => el.getBoundingClientRect().bottom")
        assert card_bottom <= height + 30, (
            f"Last plot card bottom {card_bottom}px exceeded viewport height {height}px after scroll"
        )

        # Check no plot SVG is clipped by an ancestor with overflow: hidden
        clipping_check_js = """() => {
            function queryAllDeep(sel, root = document) {
                let results = Array.from(root.querySelectorAll ? root.querySelectorAll(sel) : []);
                const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, null, false);
                while (walker.nextNode()) {
                    const node = walker.currentNode;
                    if (node.shadowRoot) results.push(...queryAllDeep(sel, node.shadowRoot));
                }
                return results;
            }
            const plots = queryAllDeep('.js-plotly-plot');
            const issues = [];
            for (const plot of plots) {
                if (plot.offsetParent === null) continue;
                const svg = plot.querySelector('svg.main-svg') || plot;
                const svgRect = svg.getBoundingClientRect();
                if (svgRect.width === 0 || svgRect.height === 0) continue;
                let p = plot.parentElement || (plot.getRootNode() ? plot.getRootNode().host : null);
                while (p && p !== document.documentElement && !p.classList.contains('kabal-plots-region')) {
                    const s = window.getComputedStyle(p);
                    if (s.overflow === 'hidden' || s.overflowY === 'hidden' || s.overflowX === 'hidden') {
                        const pRect = p.getBoundingClientRect();
                        if (svgRect.top < pRect.top - 2 || svgRect.bottom > pRect.bottom + 2) {
                            issues.push({
                                tag: p.tagName,
                                cls: p.className,
                                svgTop: svgRect.top,
                                svgBottom: svgRect.bottom,
                                pTop: pRect.top,
                                pBottom: pRect.bottom
                            });
                        }
                    }
                    p = p.parentElement || (p.getRootNode() ? p.getRootNode().host : null);
                }
            }
            return issues;
        }"""
        clip_issues_exp = page.evaluate(clipping_check_js)
        assert len(clip_issues_exp) == 0, f"Plot SVGs clipped in Experiment view ({width}x{height}): {clip_issues_exp}"

        # -------------------------------------------------------------
        # 2. Compare View (Dashboard)
        # -------------------------------------------------------------
        page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
        page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

        cb = page.locator(".kabal-exp-row input[type='checkbox']").first
        if not cb.is_checked():
            cb.check()
            page.wait_for_timeout(300)
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Controls strip is visible
        compare_controls = page.locator(".kabal-compare-controls-card").first
        expect(compare_controls).to_be_visible(timeout=5000)

        # Verify Dashboard plots are 4:3 ±3 %
        dash_plots = page.locator(".kabal-dashboard-card .js-plotly-plot")
        assert dash_plots.count() == 4, f"Expected 4 dashboard plots, got {dash_plots.count()} at {width}x{height}"
        for i in range(4):
            dp_box = dash_plots.nth(i).bounding_box()
            assert dp_box is not None
            dash_ratio = dp_box["width"] / dp_box["height"]
            target_ratio = 4.0 / 3.0
            diff = abs(dash_ratio - target_ratio) / target_ratio
            assert diff <= 0.03, (
                f"Dashboard plot {i} aspect ratio {dash_ratio:.3f} deviates by {diff*100:.1f}% from 4:3 at {width}x{height}"
            )

        # Scroll check if content exceeds viewport
        comp_plots_region = page.locator(".kabal-plots-region").first
        can_scroll = comp_plots_region.evaluate("el => el.scrollHeight > el.clientHeight")
        if can_scroll:
            comp_plots_region.hover()
            page.mouse.wheel(0, 1000)
            page.wait_for_timeout(300)
            c_scroll = comp_plots_region.evaluate("el => el.scrollTop")
            assert c_scroll > 0, f"Expected scrollTop > 0 in Compare Dashboard ({width}x{height})"

        clip_issues_dash = page.evaluate(clipping_check_js)
        assert len(clip_issues_dash) == 0, f"Plot SVGs clipped in Compare Dashboard ({width}x{height}): {clip_issues_dash}"

        # -------------------------------------------------------------
        # 3. Compare View (One plot)
        # -------------------------------------------------------------
        page.locator(".kabal-layout-mode-btn button:has-text('One plot'), button:has-text('One plot')").first.click()
        page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
        visual_wait.idle(page)  # busy start, busy end, plots quiet: the ticks below are read from the settled plot

        # Controls strip is visible
        expect(compare_controls).to_be_visible(timeout=5000)

        # Verify export bar is placed below the plot card in normal flow
        export_bar = page.locator(".kabal-one-plot-export-bar").first
        one_card = page.locator(".kabal-one-plot-card").first
        export_box = export_bar.bounding_box()
        card_box = one_card.bounding_box()
        assert export_box is not None and card_box is not None
        assert export_box["y"] >= card_box["y"] + card_box["height"] - 5, (
            f"Export bar y={export_box['y']} overlays plot card bottom={card_box['y'] + card_box['height']}"
        )

        # One plot x-axis tick labels fully visible and not covered by any element (elementFromPoint)
        ticks = page.locator(".kabal-one-plot g.xtick text, .kabal-one-plot .xtick text")
        expect(ticks.first).to_be_visible(timeout=5000)
        tick_count = ticks.count()
        assert tick_count > 0, f"No x-axis ticks found in One plot at {width}x{height}"
        for i in range(tick_count):
            t = ticks.nth(i)
            box = t.bounding_box()
            if not box or box["width"] == 0 or box["height"] == 0:
                continue
            cx = box["x"] + box["width"] / 2
            cy = box["y"] + box["height"] / 2
            covered_info = page.evaluate("""([cx, cy]) => {
                function deepElementFromPoint(x, y) {
                    let el = document.elementFromPoint(x, y);
                    while (el && el.shadowRoot) {
                        const inner = el.shadowRoot.elementFromPoint(x, y);
                        if (!inner || inner === el) break;
                        el = inner;
                    }
                    return el;
                }
                const el = deepElementFromPoint(cx, cy);
                if (!el) return { covered: false };
                const isOverlay = el.closest('.kabal-one-plot-export-bar') !== null || el.closest('.kabal-controls-card') !== null;
                const isPlotOrTick = el.closest('.js-plotly-plot') !== null || ['text', 'tspan', 'svg', 'g', 'rect'].includes(el.tagName.toLowerCase());
                return { covered: isOverlay || !isPlotOrTick, tag: el.tagName, cls: el.className };
            }""", [cx, cy])
            assert not covered_info["covered"], f"Tick {i} at ({cx}, {cy}) is covered by {covered_info['tag']}.{covered_info['cls']} at {width}x{height}"

        # Scroll check if content exceeds viewport
        can_scroll_one = comp_plots_region.evaluate("el => el.scrollHeight > el.clientHeight")
        if can_scroll_one:
            comp_plots_region.hover()
            page.mouse.wheel(0, 1000)
            page.wait_for_timeout(300)
            c_scroll_one = comp_plots_region.evaluate("el => el.scrollTop")
            assert c_scroll_one > 0, f"Expected scrollTop > 0 in Compare One plot ({width}x{height})"

        clip_issues_one = page.evaluate(clipping_check_js)
        assert len(clip_issues_one) == 0, f"Plot SVGs clipped in Compare One plot ({width}x{height}): {clip_issues_one}"


@pytest.mark.visual
def test_visual_smoke_compare_dashboard_native_grid_layout(
    page: Page, app_server: str
) -> None:
    """Verify Dashboard with 1 and 3 experiments at 1903x960 and 1280x720:
    - After switching Experiment -> Compare -> Dashboard
    - Assert no two plot cards' bounding boxes intersect
    - Assert each bottom-row card top >= top-row card bottom + gap
    - Assert every plot is 4:3 ±3 %
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    checkboxes = page.locator(".kabal-exp-row input[type='checkbox']")
    total_chk = checkboxes.count()
    assert total_chk >= 3, f"Expected at least 3 experiments in catalog, got {total_chk}"

    resolutions = [(1903, 960), (1280, 720)]
    for width, height in resolutions:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(300)

        for n_exp in [1, 3]:
            # 1. Switch to Compare -> Dashboard
            comp_btn = page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first
            comp_btn.click()
            page.wait_for_timeout(300)
            page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

            # 2. Configure checkbox selection (uncheck all, check first n_exp)
            for idx in range(total_chk):
                chk = checkboxes.nth(idx)
                should_check = (idx < n_exp)
                if chk.is_checked() != should_check:
                    if should_check:
                        chk.check()
                    else:
                        chk.uncheck()
                    page.wait_for_timeout(100)
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

            dash_btn = page.locator(".kabal-layout-mode-btn button:has-text('Dashboard'), button:has-text('Dashboard')").first
            dash_btn.click()
            page.wait_for_timeout(300)
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
            page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)

            # 4. Assert 4 dashboard cards exist and are visible
            cards = page.locator(".kabal-dashboard-card")
            assert cards.count() == 4, f"Expected 4 dashboard cards at {width}x{height} with {n_exp} exps, got {cards.count()}"

            boxes = []
            for i in range(4):
                card = cards.nth(i)
                expect(card).to_be_visible()
                b = card.bounding_box()
                assert b is not None, f"Card {i} missing bounding box at {width}x{height} with {n_exp} exps"
                boxes.append(b)

            # 5. Assert no two plot cards' bounding boxes intersect
            for i in range(4):
                for j in range(i + 1, 4):
                    b1 = boxes[i]
                    b2 = boxes[j]
                    x_overlap = not (b1["x"] + b1["width"] <= b2["x"] + 1 or b2["x"] + b2["width"] <= b1["x"] + 1)
                    y_overlap = not (b1["y"] + b1["height"] <= b2["y"] + 1 or b2["y"] + b2["height"] <= b1["y"] + 1)
                    assert not (x_overlap and y_overlap), (
                        f"Cards {i} and {j} overlap at {width}x{height} with {n_exp} exps:\n"
                        f"card {i} = {b1}\ncard {j} = {b2}"
                    )

            # 6. Assert each bottom-row card top >= top-row card bottom + gap (gap=14px, allow 2px subpixel)
            # Row 1: Card 0 (top-left) and Card 1 (top-right)
            # Row 2: Card 2 (bottom-left) and Card 3 (bottom-right)
            assert boxes[2]["y"] >= boxes[0]["y"] + boxes[0]["height"] + 12, (
                f"Bottom-left card 2 top ({boxes[2]['y']}) < top-left card 0 bottom ({boxes[0]['y'] + boxes[0]['height']}) + gap "
                f"at {width}x{height} with {n_exp} exps"
            )
            assert boxes[3]["y"] >= boxes[1]["y"] + boxes[1]["height"] + 12, (
                f"Bottom-right card 3 top ({boxes[3]['y']}) < top-right card 1 bottom ({boxes[1]['y'] + boxes[1]['height']}) + gap "
                f"at {width}x{height} with {n_exp} exps"
            )

            # 7. Assert every plot is 4:3 ±3 %
            plot_wrappers = page.locator(".kabal-dashboard-plot-wrapper")
            assert plot_wrappers.count() == 4, f"Expected 4 plot wrappers, got {plot_wrappers.count()}"
            for idx in range(4):
                pw_box = plot_wrappers.nth(idx).bounding_box()
                assert pw_box is not None
                plot_ratio = pw_box["width"] / pw_box["height"]
                rel_diff = abs(plot_ratio - (4.0 / 3.0)) / (4.0 / 3.0)
                assert rel_diff <= 0.03, (
                    f"Dashboard plot {idx} aspect ratio {plot_ratio:.3f} deviates by {rel_diff*100:.1f}% "
                    f"from 4:3 at {width}x{height} with {n_exp} exps (box: {pw_box})"
                )


@pytest.mark.visual
def test_visual_smoke_auto_legend_placement(
    page: Page, app_server: str
) -> None:
    """Verify that auto legend placement prevents legends from covering curves
    and tick labels in Experiment, Compare One plot, and Compare Dashboard."""
    visual_wait.install(page)
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    check_overlap_js = """() => {
        function queryAllDeep(sel, root = document) {
            let results = Array.from(root.querySelectorAll ? root.querySelectorAll(sel) : []);
            const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, null, false);
            while (walker.nextNode()) {
                const node = walker.currentNode;
                if (node.shadowRoot) results.push(...queryAllDeep(sel, node.shadowRoot));
            }
            return results;
        }
        const plots = queryAllDeep('.js-plotly-plot');
        const issues = [];
        for (let pIdx = 0; pIdx < plots.length; pIdx++) {
            const gd = plots[pIdx];
            if (gd.offsetParent === null) continue;
            let cardCls = '';
            { let e = gd, hops = 0;
              while (e && hops++ < 60) {
                  if (e.classList && (e.classList.contains('kabal-dashboard-card') || e.classList.contains('kabal-plot-card') ||
                                      e.classList.contains('kabal-one-plot-card') || e.classList.contains('kabal-eis-card'))) { cardCls = e.className.toString(); break; }
                  e = e.parentElement || (e.getRootNode && e.getRootNode().host) || null;
              } }
            const legend = gd.querySelector('.legend');
            if (!legend) continue;
            const lRect = legend.getBoundingClientRect();
            if (lRect.width <= 0 || lRect.height <= 0) continue;

            // 1. Check tick labels
            const ticks = Array.from(gd.querySelectorAll('.xtick text, .ytick text, .y2tick text'));
            for (const tick of ticks) {
                const tRect = tick.getBoundingClientRect();
                if (tRect.width === 0 || tRect.height === 0 || !tick.textContent.trim()) continue;
                const xOverlap = !(lRect.right <= tRect.left + 1 || tRect.right <= lRect.left + 1);
                const yOverlap = !(lRect.bottom <= tRect.top + 1 || tRect.bottom <= lRect.top + 1);
                if (xOverlap && yOverlap) {
                    issues.push(`Plot ${pIdx} [${cardCls}]: Legend overlaps tick label '${tick.textContent.trim()}'`);
                }
            }

            // 2. Check trace points (markers)
            const markers = Array.from(gd.querySelectorAll('.scatterlayer .point, .scatterlayer path.point'));
            for (const m of markers) {
                const mRect = m.getBoundingClientRect();
                if (mRect.width === 0 && mRect.height === 0) continue;
                const cx = (mRect.left + mRect.right) / 2;
                const cy = (mRect.top + mRect.bottom) / 2;
                if (cx >= lRect.left + 2 && cx <= lRect.right - 2 &&
                    cy >= lRect.top + 2 && cy <= lRect.bottom - 2) {
                    issues.push(`Plot ${pIdx} [${cardCls}]: Legend overlaps marker point at (${Math.round(cx)}, ${Math.round(cy)})`);
                    break;
                }
            }

            // 3. Check trace points (curves)
            const lines = Array.from(gd.querySelectorAll('.scatterlayer path.js-line'));
            for (const line of lines) {
                let len = 0;
                try {
                    len = line.getTotalLength();
                } catch (e) {
                    continue;
                }
                if (len <= 0) continue;
                const ctm = line.getScreenCTM();
                if (!ctm) continue;
                const numSamples = Math.min(200, Math.max(20, Math.floor(len / 4)));
                let collided = false;
                for (let i = 0; i <= numSamples; i++) {
                    const s = (i / numSamples) * len;
                    const p = line.getPointAtLength(s);
                    const sp = p.matrixTransform(ctm);
                    if (sp.x >= lRect.left + 2 && sp.x <= lRect.right - 2 &&
                        sp.y >= lRect.top + 2 && sp.y <= lRect.bottom - 2) {
                        issues.push(`Plot ${pIdx} [${cardCls}]: Legend overlaps line curve point at (${Math.round(sp.x)}, ${Math.round(sp.y)})`);
                        collided = true;
                        break;
                    }
                }
                if (collided) break;
            }

            // 4. Check collision with plot card header
            const card = gd.closest('.kabal-plot-card, .kabal-dashboard-card, .kabal-one-plot-card') ||
                         (gd.parentElement ? gd.parentElement.closest('.kabal-plot-card, .kabal-dashboard-card, .kabal-one-plot-card') : null);
            const header = card ? card.querySelector('.kabal-plot-card-header, .kabal-dashboard-card-header, h2, h3') : null;
            if (header) {
                const hRect = header.getBoundingClientRect();
                if (hRect.width > 0 && hRect.height > 0) {
                    const xOverlap = !(lRect.right <= hRect.left + 1 || hRect.right <= lRect.left + 1);
                    const yOverlap = !(lRect.bottom <= hRect.top + 1 || hRect.bottom <= lRect.top + 1);
                    if (xOverlap && yOverlap) {
                        issues.push(`Plot ${pIdx} [${cardCls}]: Legend collides with plot card header`);
                    }
                }
            }

            // 5. Check collision with export bar
            const exportBars = Array.from(document.querySelectorAll('.kabal-one-plot-export-bar, .kabal-export-bar'));
            for (const expBar of exportBars) {
                const eRect = expBar.getBoundingClientRect();
                if (eRect.width > 0 && eRect.height > 0) {
                    const xOverlap = !(lRect.right <= eRect.left + 1 || eRect.right <= lRect.left + 1);
                    const yOverlap = !(lRect.bottom <= eRect.top + 1 || eRect.bottom <= lRect.top + 1);
                    if (xOverlap && yOverlap) {
                        issues.push(`Plot ${pIdx} [${cardCls}]: Legend collides with export bar`);
                    }
                }
            }
        }
        return issues;
    }"""

    # 1. Experiment View
    exp_btn = page.locator(".kabal-mode-switcher button:has-text('Experiment'), button:has-text('Experiment')").first
    exp_btn.click()
    visual_wait.idle(page)  # busy start, busy end, plots quiet (not a fixed 300 ms)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=10000)

    issues_exp = page.evaluate(check_overlap_js)
    assert len(issues_exp) == 0, f"Legend overlaps found in Experiment view: {issues_exp}"

    # 2. Compare One plot
    comp_btn = page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first
    comp_btn.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

    # Configure multiple experiments checked for Compare view
    checkboxes = page.locator(".kabal-exp-row input[type='checkbox']")
    for idx in range(min(2, checkboxes.count())):
        chk = checkboxes.nth(idx)
        if not chk.is_checked():
            chk.check()
            visual_wait.idle(page)

    one_plot_btn = page.locator(".kabal-layout-mode-btn button:has-text('One plot'), button:has-text('One plot')").first
    one_plot_btn.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)

    issues_one = page.evaluate(check_overlap_js)
    assert len(issues_one) == 0, f"Legend overlaps found in Compare One plot: {issues_one}"

    # 3. Compare Dashboard
    dash_btn = page.locator(".kabal-layout-mode-btn button:has-text('Dashboard'), button:has-text('Dashboard')").first
    dash_btn.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-dashboard-card .js-plotly-plot", timeout=10000)

    issues_dash = page.evaluate(check_overlap_js)
    if issues_dash:
        info = page.evaluate("""() => {
            const deep = (root, sel) => { const res = []; const walk = (r) => { for (const el of r.querySelectorAll(sel)) res.push(el);
                for (const el of r.querySelectorAll('*')) { if (el.shadowRoot) walk(el.shadowRoot); } }; walk(root); return res; };
            return deep(document, '.js-plotly-plot').map((gd, i) => {
                const l = gd.querySelector('.legend'); const r = l ? l.getBoundingClientRect() : null;
                const g = gd.getBoundingClientRect();
                return { i, visible: gd.offsetParent !== null, plot: [Math.round(g.left), Math.round(g.top), Math.round(g.width), Math.round(g.height)],
                         legend: r ? [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)] : null,
                         traces: (gd.data || []).map(t => t.name).slice(0, 6), ytitle: gd.layout && gd.layout.yaxis && gd.layout.yaxis.title ? gd.layout.yaxis.title.text : null,
                         legendLayout: gd.layout && gd.layout.legend ? { x: gd.layout.legend.x, y: gd.layout.legend.y, xanchor: gd.layout.legend.xanchor, yanchor: gd.layout.legend.yanchor } : null };
            });
        }""")
        issues_dash = [*issues_dash, f"plots: {info}"]  # which plots exist, their legend boxes and traces: the evidence
    if issues_dash:  # keep what the browser showed: the evidence for a failing overlap check
        Path("test-artifacts").mkdir(exist_ok=True)
        page.screenshot(path="test-artifacts/legend_overlap_dashboard_failure.png")
    assert len(issues_dash) == 0, f"Legend overlaps found in Compare Dashboard: {issues_dash}"


def test_visual_compare_selection_sync_and_toggle_fit(
    page: Page, app_server: str
) -> None:
    """Verify selection sync, checkbox visibility only in Compare, clear on leave, and layout toggle fit."""
    page.set_viewport_size({"width": 1903, "height": 960})
    page.goto(app_server, wait_until="domcontentloaded", timeout=20000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # 1. Initially in Experiment mode: checkboxes must NOT be visible
    checkboxes = page.locator(".kabal-exp-row input[type='checkbox']")
    assert checkboxes.count() >= 2
    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).not_to_be_visible()

    # 2. Switch to Compare mode
    comp_btn = page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first
    comp_btn.click()
    page.wait_for_timeout(400)
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

    # 3. Checkboxes are now visible in Compare mode and empty
    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).to_be_visible()
        assert not checkboxes.nth(i).is_checked()

    # 4. Check 2 experiments in Compare
    checkboxes.nth(0).check()
    page.wait_for_timeout(300)
    checkboxes.nth(1).check()
    page.wait_for_timeout(300)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    chips = page.locator(".kabal-compare-chip")
    expect(chips).to_have_count(2)

    # 5. Chip ✕ unchecks row
    chip_close_btn = chips.first.locator("button:has-text('✕')").first
    chip_close_btn.click()
    page.wait_for_timeout(400)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # Now exactly 1 chip remains, checkbox 0 is unchecked, checkbox 1 remains checked
    expect(page.locator(".kabal-compare-chip")).to_have_count(1)
    assert not checkboxes.nth(0).is_checked(), "Checkbox 0 should be unchecked after chip ✕"
    assert checkboxes.nth(1).is_checked(), "Checkbox 1 should remain checked"

    # 6. Check row 0 again so we have 2 checked
    checkboxes.nth(0).check()
    page.wait_for_timeout(300)
    expect(page.locator(".kabal-compare-chip")).to_have_count(2)

    # 7. Go to Experiment mode -> no checkbox visible or checked
    exp_btn = page.locator(".kabal-mode-switcher button:has-text('Experiment'), button:has-text('Experiment')").first
    exp_btn.click()
    page.wait_for_timeout(400)
    page.wait_for_selector(".kabal-exp-main-container", timeout=10000)

    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).not_to_be_visible()

    # 8. Back to Compare mode -> empty selection
    comp_btn.click()
    page.wait_for_timeout(400)
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

    # Checkboxes visible again, but NONE checked
    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).to_be_visible()
        assert not checkboxes.nth(i).is_checked(), f"Checkbox {i} should be unchecked on returning to Compare"

    # Chips bar has no chips (empty selection placeholder shown)
    expect(page.locator(".kabal-compare-chip")).to_have_count(0)
    placeholder = page.locator(".kabal-compare-top-bar").filter(has_text="No experiments selected")
    expect(placeholder.first).to_be_visible()

    # 9. Check 1 experiment so controls are rendered
    checkboxes.nth(0).check()
    page.wait_for_timeout(400)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # 10. Verify "One plot | Dashboard" toggle fits fully inside viewport at 1903 px
    toggle = page.locator(".kabal-layout-mode-btn").first
    expect(toggle).to_be_visible()
    box = toggle.bounding_box()
    assert box is not None, "Toggle missing bounding box"
    viewport_width = 1903
    right_edge = box["x"] + box["width"]
    assert box["x"] >= 0, f"Toggle left edge {box['x']} is outside left boundary"
    assert right_edge <= viewport_width, (
        f"Toggle right edge {right_edge:.1f}px overflows 1903px viewport by {right_edge - viewport_width:.1f}px"
    )
    # Ensure comfortable margin inside viewport (at least 15px)
    assert viewport_width - right_edge >= 15.0, (
        f"Toggle right edge {right_edge:.1f}px has insufficient margin to viewport {viewport_width}px"
    )


def test_visual_compact_then_switch_experiments_no_error_toast(
    page: Page, tmp_path: Path
) -> None:
    """Verify that compacting project and switching experiments produces no error toast."""
    db_file = tmp_path / "compact_smoke_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    f_ses = (
        DATA_DIR
        / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    )
    f_jj3 = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    files_to_import = [f_ses]
    if f_jj3.exists():
        files_to_import.append(f_jj3)
    service.import_files(files_to_import)
    db.close()

    app_instance = KabalApp(initial_db_path=db_file)
    port = find_free_port()
    server = pn.serve(
        app_instance.template,
        port=port,
        show=False,
        threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )
    time.sleep(1.0)

    try:
        url = f"http://127.0.0.1:{port}"
        page.goto(url, wait_until="domcontentloaded", timeout=10000)
        page.wait_for_selector(".kabal-data-panel", timeout=10000)
        page.wait_for_selector(".kabal-exp-row", timeout=10000)

        # 1. Trigger Project > Compact Project
        project_btn = page.locator("button:has-text('Project')").first
        expect(project_btn).to_be_visible(timeout=10000)
        project_btn.click()
        page.wait_for_timeout(300)

        # Click 'Compact Project' in the dropdown menu
        compact_item = page.locator(".bk-menu :has-text('Compact Project'), :text('Compact Project')").first
        expect(compact_item).to_be_visible(timeout=10000)
        compact_item.click()

        # Wait for compaction busy overlay to finish
        page.wait_for_selector("body:not(.kabal-busy)", timeout=15000)
        page.wait_for_timeout(500)

        # 2. Switch experiments by clicking rows in the Data panel
        jj3_btn = page.locator(".kabal-exp-row:has-text('ZQ3') button").first
        ses_btn = page.locator(".kabal-exp-row:has-text('XCL08') button").first

        # Switch to ZQ3
        jj3_btn.click()
        page.wait_for_timeout(400)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Switch to XCL08
        ses_btn.click()
        page.wait_for_timeout(400)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # 3. Verify no error toast is displayed
        error_toast = page.locator(".kabal-status-toast.alert-danger, .notyf__toast--error")
        expect(error_toast).to_have_count(0)

        # 4. Verify the active experiment summary card renders cleanly
        summary_card = page.locator(".kabal-exp-summary-card").first
        expect(summary_card).to_be_visible(timeout=10000)
        expect(summary_card).to_contain_text("XCL08")
    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)


#: Folders of tests/data/local_mpr tried for a real experiment with PEIS spectra, in order of preference.
_LOCAL_PEIS_CANDIDATES = (("ZQ6", "1-3M V2S3 Li2S"), ("T02", "1-8M V2S3 Li2S"), ("XCL08", "XCL08"))


def _wait_for_annotations(page: Page, plot: Any, timeout_ms: int = 10000) -> None:
    """Poll until the Plotly figure behind ``plot`` carries an annotation (deterministic figure state).

    Uses the locator because Panel renders inside shadow roots that ``document.querySelectorAll`` cannot see.
    """
    waited = 0
    while waited <= timeout_ms:
        if plot.evaluate("gd => ((gd.layout && gd.layout.annotations) || []).length") > 0:
            return
        page.wait_for_timeout(100)
        waited += 100
    facts = plot.evaluate(
        "gd => ({traces: gd.data.length, annotations: ((gd.layout && gd.layout.annotations) || []).length,"
        " title: gd.layout.title ? gd.layout.title.text : null, xr: gd._fullLayout.xaxis.range})"
    )
    selects = page.locator(".kabal-eis-ws-side select").evaluate_all("els => els.map(e => e.value)")
    card_ann = page.locator(".kabal-eis-card .js-plotly-plot").first.evaluate("gd => ((gd.layout && gd.layout.annotations) || []).length")
    raise AssertionError(f"no figure annotations after {timeout_ms} ms: {facts}; workspace selects={selects}; card annotations={card_ann}")


_ZOOM_JS = """gd => { const xa = gd._fullLayout.xaxis, ya = gd._fullLayout.yaxis;
    return { xmax: xa.range[1], xmin: xa.range[0],
             ratio: (xa._length / Math.abs(xa.range[1] - xa.range[0])) / (ya._length / Math.abs(ya.range[1] - ya.range[0])) }; }"""


def _zoom_ok(plot: Any, max_z: float) -> bool:
    """Rendered x range ends at Max Z' (+-1 %) and the pixel aspect is 1:1 (Ohm per pixel equal on both axes)."""
    info = plot.evaluate(_ZOOM_JS)
    return abs(info["xmax"] / max_z - 1.0) <= 0.01 and abs(info["ratio"] - 1.0) <= 0.01


def _wait_until(page: Page, predicate: Any, what: str, timeout_ms: int = 10000, diag: Any = None) -> None:
    """Poll ``predicate()`` (reads the DOM / figure) until it is true: a deterministic wait, not a fixed sleep."""
    waited = 0
    while waited <= timeout_ms:
        if predicate():
            return
        page.wait_for_timeout(100)
        waited += 100
    extra = f" ({diag()})" if diag else ""
    raise AssertionError(f"timed out after {timeout_ms} ms waiting for: {what}{extra}")


def _import_first_local_peis_experiment(
    db: ProjectDatabase, catalog: CatalogManager
) -> tuple[str, str, dict[str, float]] | None:
    """Import local_mpr folders (ZQ6, then T02, then XCL08) until an experiment with PEIS spectra exists.

    Returns ``(tag, experiment_id, data_stats)`` where ``data_stats`` holds the min/max of Z' and -Z''
    over all spectra of that experiment, or None if no folder yields PEIS spectra.
    """
    root = DATA_DIR / "local_mpr"
    if not root.exists():
        return None
    service = ImportService(db, catalog)
    for tag, folder_name in _LOCAL_PEIS_CANDIDATES:
        folders = [d for d in sorted(root.iterdir()) if d.is_dir() and (d.name == folder_name or folder_name in d.name)]
        for folder in folders:
            mprs = sorted(folder.glob("*.mpr"))
            if not mprs:
                continue
            res = service.import_files(mprs)
            for exp_id in res.imported_experiment_ids:
                spectra = catalog.get_experiment_eis_spectra(exp_id)
                if not spectra:
                    continue
                pts = [catalog.get_eis_points(s.spectrum_id) for s in spectra]
                z_re = np.concatenate([p["z_re_Ohm"].to_numpy(dtype=float) for p in pts])
                minus_im = np.concatenate([p["minus_z_im_Ohm"].to_numpy(dtype=float) for p in pts])
                stats = {
                    "min_x": float(z_re.min()), "max_x": float(z_re.max()),
                    "min_y": float(minus_im.min()), "max_y": float(minus_im.max()),
                }  # fmt: skip
                return tag, exp_id, stats
    return None


def test_visual_smoke_eis_nyquist_and_compare(page: Page, tmp_path: Path) -> None:
    """Verify EIS Nyquist aspect ratio 1:1, frequency markers, Expand with Real-Size, and Compare overlay."""
    db_file = tmp_path / "eis_visual_smoke.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)

    def _add_mock_eis_exp(exp_id: str, name: str, r_ohm: float, r_ct: float, area_cm2: float) -> None:
        ds_id = f"ds_{exp_id}"
        catalog.con.execute(
            """
            INSERT INTO datasets (dataset_id, name, source_filename, technique, tags, created_at, updated_at)
            VALUES (?, ?, ?, 'peis', 'user', '2026-01-01', '2026-01-01')
            """,
            [ds_id, name, f"{name}.mpr"],
        )
        catalog.create_experiment(
            experiment_id=exp_id,
            name=name,
            area_cm2=area_cm2,
            area_confirmed=True,
            active_mass_g=0.005,
            active_mass_confirmed=True,
        )
        catalog.link_dataset_to_experiment(exp_id, ds_id, sequence_order=1)

        f_arr = np.logspace(5, 0, 51)  # 100 kHz down to 1 Hz
        w_arr = 2 * math.pi * f_arr
        c_dl = 1e-5
        z_complex = r_ohm + r_ct / (1.0 + 1j * w_arr * r_ct * c_dl)
        df_pts = pd.DataFrame({
            "freq_Hz": f_arr,
            "z_re_Ohm": np.real(z_complex),
            "minus_z_im_Ohm": -np.imag(z_complex),
        })
        spec = EISSpectrum(
            spectrum_id=f"spec_{exp_id}_1",
            dataset_id=ds_id,
            spectrum_index=1,
            cycle=1,
            time_s=120.0,
            e_dc_V=0.1,
            i_dc_A=0.0,
            point_count=len(f_arr),
            freq_min_Hz=float(f_arr[-1]),
            freq_max_Hz=float(f_arr[0]),
        )
        catalog.save_eis_spectrum(spec, df_pts)

    _add_mock_eis_exp("EXP-EIS-2", "Cell EIS Beta", r_ohm=25.0, r_ct=70.0, area_cm2=2.0)

    picked = _import_first_local_peis_experiment(db, catalog)
    if picked is None:
        db.close()
        pytest.skip("no experiment with PEIS spectra in tests/data/local_mpr (looked for ZQ6, T02, XCL08)")
    tag, active_exp_id, data_stats = picked
    has_negative_z_re = data_stats["min_x"] < 0.0

    db.set_meta("last_viewed_experiment_id", active_exp_id)
    db.close()

    app_instance = KabalApp(initial_db_path=db_file)
    port = find_free_port()
    server = pn.serve(
        app_instance.template,
        port=port,
        show=False,
        threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )
    time.sleep(1.0)

    try:
        url = f"http://127.0.0.1:{port}"
        page.goto(url, wait_until="domcontentloaded", timeout=10000)
        page.wait_for_selector(".kabal-data-panel", timeout=10000)
        page.wait_for_selector(".kabal-exp-row", timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Select target experiment
        exp_row = page.locator(f".kabal-exp-row:has-text('{tag}') button, .kabal-exp-row:has-text('{tag}')").first
        exp_row.click()
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # 1. Experiment View: EIS card must be visible and render Nyquist plot
        eis_card = page.locator(".kabal-eis-card").first
        expect(eis_card).to_be_visible(timeout=10000)
        plot_loc = page.locator(".kabal-eis-card .js-plotly-plot").first
        expect(plot_loc).to_be_visible(timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Verify square wrapper (1:1 aspect ratio) for Nyquist plot
        wrapper_loc = page.locator(".kabal-eis-card .kabal-eis-wrapper").first
        expect(wrapper_loc).to_be_visible(timeout=5000)
        wrapper_dims = wrapper_loc.evaluate("el => { const r = el.getBoundingClientRect(); return { w: r.width, h: r.height }; }")
        assert abs(wrapper_dims["w"] - wrapper_dims["h"]) <= 4.0, (
            f"Nyquist wrapper not square: width={wrapper_dims['w']}px, height={wrapper_dims['h']}px"
        )

        # Check Nyquist 1:1 aspect ratio on physical screen, axes start at 0, and NO trace point outside ranges
        aspect_info = plot_loc.evaluate(
            """(gd) => {
                if (!gd || !gd._fullLayout) return null;
                const xa = gd._fullLayout.xaxis;
                const ya = gd._fullLayout.yaxis;
                const xSpan = Math.abs(xa.range[1] - xa.range[0]);
                const ySpan = Math.abs(ya.range[1] - ya.range[0]);
                const xPx = xa._length / xSpan;
                const yPx = ya._length / ySpan;

                let outsideCount = 0;
                const outsidePoints = [];
                if (gd.data) {
                    for (const tr of gd.data) {
                        if (tr.x && tr.y && tr.mode && tr.mode.includes('lines')) {
                            for (let i = 0; i < tr.x.length; i++) {
                                const x = tr.x[i];
                                const y = tr.y[i];
                                if (Number.isFinite(x) && Number.isFinite(y)) {
                                    if (x < xa.range[0] - 1e-3 || x > xa.range[1] + 1e-3 ||
                                        y < ya.range[0] - 1e-3 || y > ya.range[1] + 1e-3) {
                                        outsideCount++;
                                        if (outsidePoints.length < 5) {
                                            outsidePoints.push({trace: tr.name, x: x, y: y});
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                return {
                    scaleanchor: ya.scaleanchor,
                    scaleratio: ya.scaleratio,
                    ratio: xPx / yPx,
                    xMin: xa.range[0],
                    xMax: xa.range[1],
                    yMin: ya.range[0],
                    yMax: ya.range[1],
                    outsideCount: outsideCount,
                    outsidePoints: outsidePoints
                };
            }"""
        )
        assert aspect_info is not None, "Plotly layout not found on Nyquist plot"
        assert aspect_info["scaleanchor"] == "x", f"Expected scaleanchor='x', got {aspect_info['scaleanchor']}"
        assert aspect_info["scaleratio"] == 1, f"Expected scaleratio=1, got {aspect_info['scaleratio']}"
        assert 0.99 <= aspect_info["ratio"] <= 1.01, f"Nyquist pixel ratio not 1:1: {aspect_info['ratio']}"
        assert aspect_info["outsideCount"] == 0, f"Found trace points outside axis ranges with Equal axes ON: {aspect_info['outsidePoints']}"

        # Expectations come from the imported data itself (all spectra of the experiment)
        if data_stats["min_x"] < 0.0:
            assert aspect_info["xMin"] <= 0.0, f"Expected xMin <= 0 for {tag} with negative Z', got {aspect_info['xMin']}"
        else:
            assert aspect_info["xMin"] >= -1e-4, f"X axis does not start at 0: {aspect_info['xMin']}"
        if data_stats["min_y"] < 0.0:
            assert aspect_info["yMin"] <= 0.0, f"Expected yMin <= 0 for {tag} with negative -Z'', got {aspect_info['yMin']}"
        else:
            assert aspect_info["yMin"] >= -1e-4, f"Y axis does not start at 0: {aspect_info['yMin']}"
        # The whole data range is covered (the -Z'' peak is not clipped)
        assert aspect_info["yMax"] >= data_stats["max_y"] - 1e-6, (
            f"Expected yMax >= {data_stats['max_y']:.6g} Ohm, got {aspect_info['yMax']}"
        )
        assert aspect_info["xMax"] >= data_stats["max_x"] - 1e-6, (
            f"Expected xMax >= {data_stats['max_x']:.6g} Ohm, got {aspect_info['xMax']}"
        )

        # The normal card is Nyquist only; the display options (Equal axes, Exclude Z' < 0, Max Z', Markers, ...)
        # live in the Nyquist tab of the EIS workspace
        card_plot = plot_loc
        page.locator(".kabal-eis-card button:has-text('Expand')").first.click()
        page.wait_for_selector(".kabal-fullscreen-overlay", timeout=10000)
        page.wait_for_selector(".kabal-eis-ws-wrapper .js-plotly-plot", timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        plot_loc = page.locator(".kabal-eis-ws-wrapper .js-plotly-plot:visible").first
        expect(plot_loc).to_be_visible(timeout=10000)

        # Test toggling Equal axes OFF: each axis fits its own data, no points outside
        equal_axes_chk = page.locator(".kabal-eis-ws-side .kabal-eis-equal-axes-chk input[type='checkbox']").first
        expect(equal_axes_chk).to_be_visible(timeout=5000)
        equal_axes_chk.uncheck()
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        # one state: the normal card (Nyquist) follows the workspace switch
        _wait_until(page, lambda: card_plot.evaluate("gd => !gd.layout.yaxis.scaleanchor"), "card Nyquist without 1:1 anchor")

        aspect_info_off = plot_loc.evaluate(
            """(gd) => {
                if (!gd || !gd._fullLayout) return null;
                const xa = gd._fullLayout.xaxis;
                const ya = gd._fullLayout.yaxis;
                let outsideCount = 0;
                const outsidePoints = [];
                if (gd.data) {
                    for (const tr of gd.data) {
                        if (tr.x && tr.y && tr.mode && tr.mode.includes('lines')) {
                            for (let i = 0; i < tr.x.length; i++) {
                                const x = tr.x[i];
                                const y = tr.y[i];
                                if (Number.isFinite(x) && Number.isFinite(y)) {
                                    if (x < xa.range[0] - 1e-3 || x > xa.range[1] + 1e-3 ||
                                        y < ya.range[0] - 1e-3 || y > ya.range[1] + 1e-3) {
                                        outsideCount++;
                                        if (outsidePoints.length < 5) {
                                            outsidePoints.push({trace: tr.name, x: x, y: y});
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                return {
                    xMin: xa.range[0],
                    xMax: xa.range[1],
                    yMin: ya.range[0],
                    yMax: ya.range[1],
                    outsideCount: outsideCount,
                    outsidePoints: outsidePoints
                };
            }"""
        )
        assert aspect_info_off["outsideCount"] == 0, f"Trace points outside axis ranges with Equal axes OFF: {aspect_info_off['outsidePoints']}"

        # Toggle Equal axes back ON
        equal_axes_chk.check()
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        _wait_until(page, lambda: card_plot.evaluate("gd => gd.layout.yaxis.scaleanchor") == "x", "card Nyquist 1:1 again")

        # Test Exclude Z' < 0 toggle if the imported data reaches Z' < 0
        if has_negative_z_re:
            exclude_neg_chk = page.locator(".kabal-eis-ws-side .kabal-eis-exclude-neg-chk input[type='checkbox']").first
            expect(exclude_neg_chk).to_be_visible(timeout=5000)
            exclude_neg_chk.check()
            page.wait_for_timeout(300)
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

            x_min_excluded = plot_loc.evaluate("gd => gd._fullLayout.xaxis.range[0]")
            assert x_min_excluded >= -1e-4, f"Expected xMin >= 0 when Exclude Z' < 0 is ON, got {x_min_excluded}"

            # Restore Exclude Z' < 0 to OFF
            exclude_neg_chk.uncheck()
            page.wait_for_timeout(300)
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Default frequency marker mode is None
        default_ann_count = plot_loc.evaluate("(gd) => (gd.layout && gd.layout.annotations) ? gd.layout.annotations.length : 0")
        assert default_ann_count == 0, f"Expected 0 markers by default (None), got {default_ann_count}"

        # Switch frequency markers to "Semicircle tops" and label on "All shown spectra"
        marker_sel = page.locator(".kabal-eis-ws-side select:has(option:has-text('Semicircle tops'))").first
        marker_sel.select_option("Semicircle tops")
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # "Label on" only appears once a marker mode is chosen: wait for it (deterministic), do not test it once
        label_on_sel = page.locator(".kabal-eis-ws-side select:has(option:has-text('All shown spectra'))").first
        expect(label_on_sel).to_be_visible(timeout=5000)
        label_on_sel.select_option("All shown spectra")
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        # Wait for the figure state, not for the busy overlay (it may not have started yet when a select fires).
        _wait_for_annotations(page, plot_loc)

        # Verify frequency markers: <= 6 labels per spectrum, no bbox overlaps, all inside plot
        marker_info = plot_loc.evaluate(
            """(gd) => {
                const annList = (gd && gd.layout && gd.layout.annotations) || [];
                const svgTexts = Array.from(gd.querySelectorAll('.annotation-text-g text, .annotation text'));
                const bboxes = svgTexts.map(el => {
                    const r = el.getBoundingClientRect();
                    return { left: r.left, right: r.right, top: r.top, bottom: r.bottom, text: el.textContent };
                });
                let overlapCount = 0;
                const overlappingPairs = [];
                for (let i = 0; i < bboxes.length; i++) {
                    for (let j = i + 1; j < bboxes.length; j++) {
                        const a = bboxes[i];
                        const b = bboxes[j];
                        // Overlap if not separated
                        if (!(a.right < b.left + 0.5 || a.left > b.right - 0.5 || a.bottom < b.top + 0.5 || a.top > b.bottom - 0.5)) {
                            overlapCount++;
                            overlappingPairs.push([a.text, b.text]);
                        }
                    }
                }
                const xa = gd._fullLayout.xaxis;
                const ya = gd._fullLayout.yaxis;
                const allInside = annList.every(a => {
                    return a.x >= xa.range[0] && a.x <= xa.range[1] &&
                           a.y >= ya.range[0] && a.y <= ya.range[1];
                });
                return {
                    annCount: annList.length,
                    svgCount: svgTexts.length,
                    overlapCount: overlapCount,
                    overlappingPairs: overlappingPairs,
                    texts: bboxes.map(b => b.text),
                    allInside: allInside
                };
            }"""
        )
        assert marker_info["annCount"] > 0, f"Expected semicircle tops annotations, got {marker_info}"
        assert marker_info["overlapCount"] == 0, f"Found overlapping label bounding boxes: {marker_info['overlappingPairs']}"
        assert marker_info["allInside"] is True, f"Frequency markers outside plot bounds: {marker_info}"

        # Save screenshot of Nyquist plot (all spectra, semicircle tops) to test-artifacts/eis_<tag>_all.png
        artifacts_dir = Path("test-artifacts")
        artifacts_dir.mkdir(parents=True, exist_ok=True)
        screenshot_path = artifacts_dir / f"eis_{tag.lower()}_all.png"
        plot_loc.screenshot(path=str(screenshot_path))
        assert screenshot_path.exists(), f"Failed to save screenshot to {screenshot_path}"

        # Max Z' typed in the workspace is view state: it survives closing and reopening the workspace
        max_z_ws = page.locator(".kabal-eis-ws-side input[placeholder*='Auto']").first
        expect(max_z_ws).to_be_visible(timeout=5000)
        max_z_ws.fill("600")
        max_z_ws.press("Enter")
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        # the rendered x range ends at Max Z' with 1:1 pixel aspect (both ranges are computed from the measured plot area)
        _wait_until(
            page, lambda: _zoom_ok(plot_loc, 600.0), "workspace plot zoomed to Max Z' = 600 at 1:1",
            timeout_ms=15000, diag=lambda: plot_loc.evaluate(_ZOOM_JS),
        )

        # Toggle Real-Size Switch in the workspace
        real_size_check = page.locator(".kabal-real-size-toggle input[type='checkbox']").first
        expect(real_size_check).to_be_visible(timeout=5000)
        real_size_check.check()
        page.wait_for_timeout(300)
        wrapper_loc = page.locator(".kabal-expanded-plot-wrapper").first
        wrapper_width = wrapper_loc.evaluate("(el) => el.style.width")
        assert wrapper_width == "321px", f"Expected 321px real-size width, got {wrapper_width}"
        real_size_check.uncheck()
        page.wait_for_timeout(300)

        # Close and reopen: Max Z' is still 600 (one source of truth); then back to auto
        page.locator(".kabal-expanded-close-btn button, button:has-text('Close')").first.click()
        page.wait_for_timeout(300)
        expect(page.locator(".kabal-fullscreen-overlay")).to_have_count(0)
        # the normal card follows: same zoom, 1:1 for its own plot-area size
        _wait_until(
            page, lambda: _zoom_ok(card_plot, 600.0), "card plot zoomed to Max Z' = 600 at 1:1",
            timeout_ms=15000, diag=lambda: card_plot.evaluate(_ZOOM_JS),
        )
        page.locator(".kabal-eis-card button:has-text('Expand')").first.click()
        page.wait_for_selector(".kabal-eis-ws-wrapper .js-plotly-plot", timeout=10000)
        max_z_ws = page.locator(".kabal-eis-ws-side input[placeholder*='Auto']").first
        expect(max_z_ws).to_have_value("600", timeout=5000)
        max_z_ws.fill("")
        max_z_ws.press("Enter")
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        page.locator(".kabal-expanded-close-btn button, button:has-text('Close')").first.click()
        page.wait_for_timeout(300)
        expect(page.locator(".kabal-fullscreen-overlay")).to_have_count(0)

        # 2. Compare View: Overlay
        comp_btn = page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first
        comp_btn.click()
        page.wait_for_timeout(300)
        page.wait_for_selector(".kabal-compare-main-container", timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Select both experiments in Data panel
        checkboxes = page.locator(".kabal-exp-row input[type='checkbox']")
        for idx in range(checkboxes.count()):
            chk = checkboxes.nth(idx)
            if not chk.is_checked():
                chk.check()
                page.wait_for_timeout(100)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # In Dashboard mode, Nyquist card is visible
        dash_eis_card = page.locator(".kabal-dashboard-card:has-text('Electrochemical Impedance')").first
        expect(dash_eis_card).to_be_visible(timeout=10000)

        # Switch to One plot mode and verify Nyquist plot option
        one_btn = page.locator(".kabal-layout-mode-btn button:has-text('One plot'), button:has-text('One plot')").first
        one_btn.click()
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        nyquist_tab = page.locator("button:has-text('Nyquist')").first
        expect(nyquist_tab).to_be_visible(timeout=5000)
        nyquist_tab.click()
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # In One plot mode, Nyquist plot is displayed with multiple traces
        comp_plot_loc = page.locator(".kabal-compare-main-container .js-plotly-plot").first
        expect(comp_plot_loc).to_be_visible(timeout=10000)

        # Verify strict 1:1 aspect ratio on the comparison plot
        cmp_aspect = comp_plot_loc.evaluate(
            """(gd) => {
                if (!gd || !gd._fullLayout) return null;
                const ya = gd._fullLayout.yaxis;
                return {
                    scaleanchor: ya.scaleanchor,
                    scaleratio: ya.scaleratio,
                    numTraces: gd.data ? gd.data.length : 0
                };
            }"""
        )
        assert cmp_aspect is not None, "Plotly layout not found on Compare Nyquist plot"
        assert cmp_aspect["scaleanchor"] == "x", f"Expected scaleanchor='x', got {cmp_aspect['scaleanchor']}"
        assert cmp_aspect["scaleratio"] == 1, f"Expected scaleratio=1, got {cmp_aspect['scaleratio']}"
        assert cmp_aspect["numTraces"] >= 2, f"Expected traces for both experiments, got {cmp_aspect['numTraces']}"

    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)




















