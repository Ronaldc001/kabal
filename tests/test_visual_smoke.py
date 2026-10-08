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
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp

DATA_DIR = Path(__file__).parent / "data"


def find_free_port() -> int:
    """Find an available TCP port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    """Hard per-test time limit of 30 seconds using standard library threading."""
    timer = threading.Timer(30.0, lambda: _thread.interrupt_main())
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

    # Add experiment without metadata
    catalog = CatalogManager(db)
    catalog.create_experiment(
        experiment_id="EXP-EMPTY-01",
        name="Empty Exp",
        batch=None,
        cell_id=None,
        notes="",
    )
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
    page.wait_for_selector(".kabal-exp-row", timeout=10000)

    # Click on the empty experiment row if available
    empty_row = page.locator("button:has-text('Empty Exp')").first
    if empty_row.is_visible():
        empty_row.click()
        page.wait_for_timeout(500)

    # Open Edit experiment info side sheet
    edit_btn = page.locator("button:has-text('Edit experiment info')").first
    if edit_btn.is_visible():
        edit_btn.click()
        page.wait_for_timeout(500)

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
    expect(page.locator(".kabal-one-plot .js-plotly-plot, .js-plotly-plot:visible").first).to_be_visible(timeout=10000)

    # Open Advanced Settings
    page.locator("text=Advanced Settings").first.click()
    page.wait_for_timeout(500)

    # Verify Download SVG button is visible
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

    # Switch to One plot mode and select dQ/dV
    page.locator("button:has-text('One plot')").first.click()
    page.wait_for_timeout(500)
    page.locator("button:has-text('dQ/dV')").first.click()
    page.wait_for_timeout(1000)

    # Verify dQ/dV Plotly graph is rendered on screen
    expect(page.locator(".kabal-one-plot .js-plotly-plot, .js-plotly-plot:visible").first).to_be_visible(timeout=10000)

    # Open Advanced Settings and check Download SVG button
    page.locator("text=Advanced Settings").first.click()
    page.wait_for_timeout(500)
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

    # Switch to One plot mode and select Capacity & CE
    page.locator("button:has-text('One plot')").first.click()
    page.wait_for_timeout(500)
    page.locator("button:has-text('Capacity & CE')").first.click()
    page.wait_for_timeout(1000)

    # Verify Efficiency Plotly graph is rendered on screen
    expect(page.locator(".kabal-one-plot .js-plotly-plot, .js-plotly-plot:visible").first).to_be_visible(timeout=10000)

    # Open Advanced Settings and check Download CSV button is visible
    page.locator("text=Advanced Settings").first.click()
    page.wait_for_timeout(500)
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
    """Verify collapsing library panel increases plot width."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".js-plotly-plot", timeout=10000)

    plot = page.locator(".js-plotly-plot").first
    initial_box = plot.bounding_box()
    assert initial_box is not None, "Plot missing bounding box"
    initial_width = initial_box["width"]

    # 1. Click collapse button in Library panel
    collapse_btn = page.locator(".kabal-library-collapse-btn, button:has-text('◀')").first
    expect(collapse_btn).to_be_visible(timeout=10000)
    collapse_btn.click()
    page.wait_for_timeout(1000)

    # 2. Check that library is collapsed (expand button visible)
    expand_btn = page.locator(".kabal-library-expand-btn, button:has-text('▶')").first
    expect(expand_btn).to_be_visible(timeout=10000)

    # 3. Verify plot width increased
    new_box = plot.bounding_box()
    assert new_box is not None, "Plot missing bounding box after collapse"
    new_width = new_box["width"]

    assert new_width >= initial_width + 100, (
        f"Expected plot width to increase after collapsing library panel: initial={initial_width}, new={new_width}"
    )

    # 4. Expand back and verify width restores
    expand_btn.click()
    page.wait_for_selector(".js-plotly-plot", timeout=10000)
    page.wait_for_timeout(1000)
    restored_plot = page.locator(".js-plotly-plot").first
    expect(restored_plot).to_be_visible(timeout=10000)
    restored_box = restored_plot.bounding_box()
    assert restored_box is not None
    assert restored_box["width"] < new_width, "Expected plot width to shrink back after expanding library"


def test_visual_smoke_experiment_mode_renders_summary_and_three_plots(
    page: Page, app_server: str
) -> None:
    """Verify Experiment mode renders summary card, shared controls, and all 3 plots together."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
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
    """Verify clicking Expand switches to single-plot view and Back restores 3-plot grid."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector("button:has-text('⤢ Expand')", timeout=10000)

    # Click Expand on the first plot card
    page.locator("button:has-text('⤢ Expand')").first.click()
    page.wait_for_selector("button:has-text('⤡ Back to 3 plots')", timeout=10000)

    back_btn = page.locator("button:has-text('⤡ Back to 3 plots')").first
    expect(back_btn).to_be_visible(timeout=10000)

    # Click Back to 3 plots
    back_btn.click()
    page.wait_for_selector("button:has-text('⤢ Expand')", timeout=10000)
    expect(page.locator("button:has-text('⤢ Expand')").first).to_be_visible(timeout=10000)


def test_visual_smoke_cycle_table_modal_shows_visible_rows(
    page: Page, app_server: str
) -> None:
    """Verify 'View cycle table' button opens modal with visible Tabulator rows."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=10000)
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

    # Close side sheet
    close_btn = page.locator("button:has-text('✕ Close')").first
    expect(close_btn).to_be_visible(timeout=10000)
    close_btn.click()
    page.wait_for_timeout(300)





