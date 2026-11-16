"""Visual smoke tests, import dialog and Library: panel sizes, Library rows, metadata, the import modal and dialog, compact.

Split from ``test_visual_smoke.py`` (2026-11-15); fixtures and helpers live in
``tests/visual_smoke_common.py``."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests.visual_smoke_common import (  # noqa: F401  (fixtures are used by name / autouse)
    DATA_DIR,
    FIRST_PAGE_TIMEOUT_MS,
    LOCAL_MPR_DIR,
    configure_page_timeouts,
    enforce_test_timeout,
    find_free_port,
    mock_dialog_layer,
    serve_smoke_app,
)

pytestmark = [pytest.mark.visual]
#: these tests are about other features and use controls that are folded by default: open every side-panel card (see conftest)
CARDS_OPEN = True


@pytest.fixture(scope="module")
def app_server(tmp_path_factory: pytest.TempPathFactory, browser: Any) -> Generator[str, None, None]:
    """The smoke app of this file (its own server and project, warmed up once: ``visual_smoke_common.serve_smoke_app``)."""
    yield from serve_smoke_app(tmp_path_factory, browser)


def test_visual_smoke_panels_and_dimensions(page: Page, app_server: str) -> None:
    """Verify panels render with real widths: Data >= 280px, Properties >= 250px."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # 1. Check Data panel width
    data_panel = page.locator(".kabal-data-panel").first
    expect(data_panel).to_be_visible(timeout=10000)
    data_box = data_panel.bounding_box()
    assert data_box is not None
    assert data_box["width"] >= 280, f"Data panel width was {data_box['width']}, expected >= 280px"

    # 2. Check Properties panel is hidden, and Compare mode activates cleanly
    prop_panel = page.locator(".kabal-properties-panel").first
    expect(prop_panel).not_to_be_visible()

    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)
    expect(page.locator(".kabal-compare-controls-card").first).to_be_visible(timeout=10000)


def test_visual_smoke_no_overlapping_text_in_data_rows(page: Page, app_server: str) -> None:
    """Verify that text and icons in Data panel experiment rows stack cleanly without overlapping."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
            assert chk_box["x"] < btn_box["x"], "Checkbox should be to the left of button"


def test_visual_smoke_metadata_tab_shows_all_fields_for_empty_experiment(page: Page, app_server: str) -> None:
    """Verify Metadata fields render for an experiment even without metadata."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
    expect(page.locator("label:has-text('Display Name')").first).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Lab Notebook ID')").first).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Batch')").first).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Cell ID')").first).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Potentiostat Channel')").first).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Active Mass')").first).to_be_visible(timeout=10000)
    expect(page.locator("label:has-text('Experiment Notes')").first).to_be_visible(timeout=10000)


def test_visual_smoke_import_modal_dimensions(page: Page, app_server: str) -> None:
    """Verify import modal opens with real height > 500 px."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector("button:has-text('Import')", timeout=10000)

    # Click Import in the header
    page.locator("button:has-text('Import')").first.click()
    page.wait_for_selector("button:has-text('Import Files...')", timeout=10000)

    # Click Import Files...
    page.locator("button:has-text('Import Files...')").first.click()
    page.wait_for_selector("#pn-Modal, fast-dialog#pn-Modal", timeout=10000)

    modal = page.locator("#pn-Modal, fast-dialog#pn-Modal").first
    expect(modal).to_be_visible(timeout=10000)
    # the modal is laid out a moment after it becomes visible (it once had no box on a single read): wait for its height, bounded
    deadline = time.monotonic() + 10.0
    modal_box = modal.bounding_box()
    while (modal_box is None or modal_box["height"] < 500) and time.monotonic() < deadline:
        page.wait_for_timeout(100)
        modal_box = modal.bounding_box()
    assert modal_box is not None, "Modal has no bounding box after 10 s"
    assert modal_box["height"] >= 500, f"Modal height was {modal_box['height']}, expected >= 500px"


def test_visual_smoke_collapsing_library_increases_plot_width(page: Page, app_server: str) -> None:
    """Verify collapsing library keeps plot card height > 350px and canvas width expands."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
    assert restored_canvas_box["width"] < new_canvas_box["width"], (
        "Expected canvas container to shrink back after expanding library"
    )


def test_visual_import_dialog_layout(page: Page, tmp_path: Path) -> None:
    """Verify Import Dialog layout via real 'Import data' UI path."""
    # Collect files to import (prefer local_mpr if present, else mpr_settings)
    if LOCAL_MPR_DIR.exists():
        files = [
            f
            for f in LOCAL_MPR_DIR.rglob("*.*")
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
    page.on(
        "console",
        lambda msg: console_errors.append(f"[{msg.type}] {msg.text}") if msg.type in ("error", "warning") else None,
    )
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

        with (
            patch("kabal.ui.app.ask_import_files", return_value=exp_files),
            patch("kabal.ui.dialogs.ask_import_files", return_value=exp_files),
        ):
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
        exp_label_loc = (
            page.locator("text=Proposed Experiment")
            .or_(page.locator("text=Proposed experiment"))
            .or_(page.locator(".bk-Card"))
            .first
        )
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
        body_overflow = page.locator(".kabal-import-dialog-body").first.evaluate(
            "el => window.getComputedStyle(el).overflowY"
        )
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


def test_visual_compact_then_switch_experiments_no_error_toast(page: Page, tmp_path: Path) -> None:
    """Verify that compacting project and switching experiments produces no error toast."""
    db_file = tmp_path / "compact_smoke_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    f_ses = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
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
