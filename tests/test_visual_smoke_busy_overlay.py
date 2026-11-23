"""Visual smoke tests, busy indicator and overlays: controls bar, busy sequences, expanded views, modals, side sheets, view switching, scrolling.

Split from ``test_visual_smoke.py`` (2026-11-15); fixtures and helpers live in
``tests/visual_smoke_common.py``."""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from kabal.ui.busy import get_busy_controller, run_busy
from tests import visual_wait
from tests.visual_smoke_common import (  # noqa: F401  (fixtures are used by name / autouse)
    FIRST_PAGE_TIMEOUT_MS,
    configure_page_timeouts,
    enforce_test_timeout,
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


def test_visual_smoke_controls_bar_and_busy_indicator(page: Page, app_server: str) -> None:
    """Verify controls bar never scrolls away (2-row flex layout) and busy overlay exists in DOM."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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

    # 5. Trigger a slow task and assert while busy. First let the Compare switch finish its own queued work: run_busy
    # queues behind it, so in a long full-file run the task could start later than the 5 s below.
    visual_wait.idle(page)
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
        ctrl_btn = page.locator(".kabal-compare-controls-card button:visible").first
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
    # review 2026-11-14: the overlay stays (render guard) until the plots have drawn
    page.wait_for_selector("body:not(.kabal-rendering)", timeout=25000)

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


def test_visual_smoke_busy_sequence_select_units_compare(page: Page, app_server: str) -> None:
    """Verify busy overlay lifecycle, non-blocking completion, and plot data updates across:
    sequence: select A -> units mAh/g -> select B -> select A -> add B to Compare -> remove B.
    After EACH step assert:
    - overlay shown then hidden
    - busy flag False
    - plot data changed to expected experiment / unit / comparison state.
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
        page.wait_for_selector(
            "body:not(.kabal-rendering)", timeout=25000
        )  # the render guard holds it until the plots drew

        # Assert the busy flag ends False. Since 2026-11-19 (b700a56) a Compare load runs as a busy task WITHOUT the overlay after the
        # overlay of the tick is gone, so the flag is polled (bounded) instead of read the moment the overlay hides.
        deadline = time.monotonic() + 25.0
        while busy.is_busy and time.monotonic() < deadline:
            page.wait_for_timeout(100)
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
        # Round 2: the plots are NOT blocked without active mass: they are drawn in mAh and a hint offers to add the mass
        expect(page.locator(".kabal-exp-main-container .js-plotly-plot").first).to_be_visible()
        expect(page.locator(".kabal-missing-mass-hint").first).to_contain_text("Add active mass to show mAh/g")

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
        visual_wait.open_experiments(page)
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


def test_visual_smoke_expand_fullscreen_aspect_ratio_and_controls(page: Page, app_server: str) -> None:
    """Test (d): Expand = full screen: largest 4:3 area fitting viewport, side panel controls, Esc returns."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    page.locator(".kabal-exp-row:has-text('XCL08') button").first.click()
    page.wait_for_selector(".kabal-exp-summary-card", timeout=10000)
    page.wait_for_selector(".kabal-plot-card", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # 1. Click Expand button on first plot card
    expand_btn = page.locator(".kabal-plot-card button:has-text('Analyze')").first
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
    assert close_box["x"] + close_box["width"] <= panel_box["x"] + panel_box["width"] + 2, (
        "Close button extends outside side panel"
    )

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
    assert rel_diff <= 0.02, (
        f"Aspect ratio {ratio:.4f} not within ±2% of 4:3 ({target_ratio:.4f}), rel_diff={rel_diff:.4f}"
    )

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


def test_visual_smoke_view_switching_and_plot_resizing(page: Page, app_server: str) -> None:
    """Verify sequence:
    Experiment -> Compare -> Experiment -> Compare -> dQ/dV -> Profile
    After EACH step:
    - Every visible plot's bounding box fills >= 90% of its card body width
    - Axis titles are fully visible
    - Only one view is in the DOM
    - Controls strip is visible
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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

    def verify_step(expected_mode: str, expected_layout: str = "One plot") -> None:
        page.wait_for_timeout(500)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # 1. Exactly one view in DOM and controls strip visible
        if expected_mode == "Experiment":
            assert page.locator(".kabal-exp-main-container").count() == 1, "Expected kabal-exp-main-container in DOM"
            assert page.locator(".kabal-compare-main-container").count() == 0, (
                "kabal-compare-main-container should not be in DOM"
            )
            controls = page.locator(".kabal-exp-controls-bar")
            expect(controls).to_be_visible()
        else:
            assert page.locator(".kabal-compare-main-container").count() == 1, (
                "Expected kabal-compare-main-container in DOM"
            )
            assert page.locator(".kabal-exp-main-container").count() == 0, (
                "kabal-exp-main-container should not be in DOM"
            )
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
            assert chk["fillRatio"] >= 0.90, (
                f"Plot fill ratio {chk['fillRatio']:.3f} < 0.90 (svgW={chk['svgW']}, cardBodyW={chk['cardBodyW']}) in {expected_mode} ({expected_layout})"
            )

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

    # Step 2: Compare
    page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare")

    # Step 3: Experiment
    page.locator(".kabal-mode-switcher button:has-text('Experiment'), button:has-text('Experiment')").first.click()
    page.wait_for_selector(".kabal-exp-main-container", timeout=10000)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Experiment")

    # Step 4: Compare
    page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare")

    # Step 5: dQ/dV
    visual_wait.compare_plot(page, "dQ/dV")
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare")

    # Step 6: Profile
    visual_wait.compare_plot(page, "Profile")
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    verify_step("Compare")


def test_visual_smoke_plots_region_scroll_and_no_clipping(page: Page, app_server: str) -> None:
    """Verify plots region scroll, summary card height, and no clipping across viewports (1903x960, 1280x720)."""
    viewports = [(1903, 960), (1280, 720)]
    visual_wait.install(page)

    for width, height in viewports:
        page.set_viewport_size({"width": width, "height": height})
        page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
                f"Experiment plot {i} aspect ratio {plot_ratio:.3f} deviates by {diff * 100:.1f}% from 4:3 at {width}x{height}"
            )

        # Wheel over plot center increases scrollTop and keeps axis ranges
        first_plot = page.locator(".kabal-plot-card .js-plotly-plot").first
        expect(first_plot).to_be_visible()
        first_plot.hover()
        init_ranges = first_plot.evaluate(
            "gd => ({ x: gd._fullLayout.xaxis.range.slice(), y: gd._fullLayout.yaxis.range.slice() })"
        )
        plots_region = page.locator(".kabal-plots-region").first
        init_scroll = plots_region.evaluate("el => el.scrollTop")
        page.mouse.wheel(0, 300)
        page.wait_for_timeout(300)
        new_scroll = plots_region.evaluate("el => el.scrollTop")
        assert new_scroll > init_scroll, (
            f"Wheel over plot center did not increase scrollTop: init={init_scroll}, new={new_scroll} at {width}x{height}"
        )
        new_ranges = first_plot.evaluate(
            "gd => ({ x: gd._fullLayout.xaxis.range.slice(), y: gd._fullLayout.yaxis.range.slice() })"
        )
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
        # 2. Compare View (One plot)
        # -------------------------------------------------------------
        page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first.click()
        page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

        cb = page.locator(".kabal-exp-row input[type='checkbox']").first
        if not cb.is_checked():
            cb.check()
            page.wait_for_timeout(300)
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        # Controls strip is visible
        compare_controls = page.locator(".kabal-compare-controls-card").first
        expect(compare_controls).to_be_visible(timeout=5000)

        # -------------------------------------------------------------
        # 3. Compare View: the settled One plot
        # -------------------------------------------------------------
        page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
        visual_wait.idle(page)  # busy start, busy end, plots quiet: the ticks below are read from the settled plot

        # Controls strip is visible
        expect(compare_controls).to_be_visible(timeout=5000)

        # the old export bar below the plot card is gone (review 2026-11-10): nothing below the card to check
        assert page.locator(".kabal-one-plot-export-bar").count() == 0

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
            covered_info = page.evaluate(
                """([cx, cy]) => {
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
            }""",
                [cx, cy],
            )
            if covered_info["covered"]:  # keep what the browser showed: the evidence for a failing check
                Path("test-artifacts").mkdir(exist_ok=True)
                page.screenshot(path="test-artifacts/compare_tick_covered_failure.png")
            assert not covered_info["covered"], (
                f"Tick {i} at ({cx}, {cy}) is covered by {covered_info['tag']}.{covered_info['cls']} at {width}x{height}"
            )

        # Scroll check if content exceeds viewport
        comp_plots_region = page.locator(".kabal-plots-region").first
        can_scroll_one = comp_plots_region.evaluate("el => el.scrollHeight > el.clientHeight")
        if can_scroll_one:
            comp_plots_region.hover()
            page.mouse.wheel(0, 1000)
            page.wait_for_timeout(300)
            c_scroll_one = comp_plots_region.evaluate("el => el.scrollTop")
            assert c_scroll_one > 0, f"Expected scrollTop > 0 in Compare One plot ({width}x{height})"

        clip_issues_one = page.evaluate(clipping_check_js)
        assert len(clip_issues_one) == 0, f"Plot SVGs clipped in Compare One plot ({width}x{height}): {clip_issues_one}"


def test_visual_smoke_experiment_mode_expand_and_restore(page: Page, app_server: str) -> None:
    """Verify clicking Expand switches to fullscreen overlay and Close restores normal view."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
    expand_btn = page.locator(".kabal-plot-card button:has-text('Analyze')").first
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


def test_visual_smoke_cycle_table_modal_shows_visible_rows(page: Page, app_server: str) -> None:
    """Verify 'View cycle table' button opens modal with visible Tabulator rows."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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


def test_visual_smoke_edit_side_sheet_no_horizontal_overflow(page: Page, app_server: str) -> None:
    """Verify that clicking 'Edit experiment info' opens the overlay drawer (~420 px wide) with no horizontal overflow."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
    assert 400 <= box["width"] <= 440, f"Expected the drawer about 420 px wide, got {box['width']}"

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

    close_btn = side_sheet.locator(".kabal-drawer-close button").first  # ✕ in the drawer header
    expect(close_btn).to_be_visible(timeout=10000)
    close_btn.click()
    page.wait_for_timeout(300)
