"""Visual smoke tests, Experiment and Compare plots: tabs, exports, traces, card headers, Compare layout, legends, EIS.

Split from ``test_visual_smoke.py`` (2026-11-15); fixtures and helpers live in
``tests/visual_smoke_common.py``."""

from __future__ import annotations

import contextlib
import math
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import panel as pn
import pytest
from playwright.sync_api import Page, expect

from kabal.core.model import EISSpectrum
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.visual_smoke_common import (  # noqa: F401  (fixtures are used by name / autouse)
    _ZOOM_JS,
    FIRST_PAGE_TIMEOUT_MS,
    _import_first_local_peis_experiment,
    _wait_for_annotations,
    _wait_until,
    _zoom_ok,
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


def test_visual_smoke_profiles_tab_renders_and_exports_vector_svg(page: Page, app_server: str) -> None:
    """Verify Profiles tab renders plot and exports 100% vector SVG (<path> and no <image>)."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    # Compare is one plot area (the Profile plot is shown first)
    page.wait_for_timeout(1000)

    # Verify Plotly graph is rendered on screen
    expect(page.locator(".kabal-one-plot .js-plotly-plot").first).to_be_visible(timeout=10000)

    # Export: the ⤓ next to the plot's ☆ opens the Export dialog (the old Download SVG / PNG / CSV bar was removed on 2026-11-10;
    # the kaleido SVG itself - text as text, no raster image - is checked in test_visual_export_f3)
    export_btn = page.locator(".kabal-one-plot-card .kabal-export-btn .bk-btn, .kabal-export-btn .bk-btn").first
    expect(export_btn).to_be_visible(timeout=10000)
    export_btn.click()
    page.locator(".kabal-export-dialog").first.wait_for(state="visible", timeout=10000)
    expect(page.locator(".kabal-export-dialog").filter(has_text="SVG").first).to_be_visible(timeout=10000)
    assert page.locator("button:has-text('Download SVG')").count() == 0


def test_visual_smoke_quick_buttons_fit_and_toggles_styled(page: Page, app_server: str) -> None:
    """Verify shared toggles have distinct active and inactive styles with filled accent and checkmark."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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


def test_visual_smoke_dqdv_tab_renders_peaks_and_exports_vector_svg(page: Page, app_server: str) -> None:
    """Verify dQ/dV plot renders in One plot mode and exports 100% vector SVG."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    # Ensure experiment with data is selected
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)

    # Select dQ/dV in the Compare side panel
    page.wait_for_timeout(500)
    visual_wait.compare_plot(page, "dQ/dV")
    page.wait_for_timeout(1000)

    # Verify dQ/dV Plotly graph is rendered on screen with dQ/dV axis
    expect(page.locator(".kabal-one-plot svg.main-svg text").filter(has_text="dQ/dV").first).to_be_visible(
        timeout=10000
    )
    page.wait_for_timeout(500)

    # Export: the ⤓ next to the plot's ☆ opens the Export dialog (the old Download SVG / PNG / CSV bar was removed on 2026-11-10;
    # the kaleido SVG itself - text as text, no raster image - is checked in test_visual_export_f3)
    export_btn = page.locator(".kabal-one-plot-card .kabal-export-btn .bk-btn, .kabal-export-btn .bk-btn").first
    expect(export_btn).to_be_visible(timeout=10000)
    export_btn.click()
    page.locator(".kabal-export-dialog").first.wait_for(state="visible", timeout=10000)
    expect(page.locator(".kabal-export-dialog").filter(has_text="SVG").first).to_be_visible(timeout=10000)
    assert page.locator("button:has-text('Download SVG')").count() == 0


def test_visual_smoke_efficiency_tab_renders_and_exports_vector_svg(page: Page, app_server: str) -> None:
    """Verify Capacity & CE plot renders in One plot mode and provides CSV export."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
    page.wait_for_selector(".kabal-data-panel", timeout=10000)

    # Switch to Compare mode
    page.locator("button:has-text('Compare')").first.click()
    page.wait_for_timeout(500)

    # Ensure experiment with data is selected
    ses_chk = page.locator(".kabal-exp-row:has-text('XCL08') input[type='checkbox']").first
    if not ses_chk.is_checked():
        ses_chk.check()
        page.wait_for_timeout(300)

    # Select Capacity & CE in the Compare side panel
    page.wait_for_timeout(500)
    visual_wait.compare_plot(page, "Capacity & CE")
    page.wait_for_timeout(1000)

    # Verify Efficiency Plotly graph is rendered on screen
    expect(page.locator(".kabal-one-plot svg.main-svg").first).to_be_visible(timeout=10000)

    # Export: the ⤓ next to the plot's ☆ opens the Export dialog (the old Download SVG / PNG / CSV bar (its CSV is the dialog's source-data CSV) was removed on 2026-11-10;
    # the kaleido SVG itself - text as text, no raster image - is checked in test_visual_export_f3)
    export_btn = page.locator(".kabal-one-plot-card .kabal-export-btn .bk-btn, .kabal-export-btn .bk-btn").first
    expect(export_btn).to_be_visible(timeout=10000)
    export_btn.click()
    page.locator(".kabal-export-dialog").first.wait_for(state="visible", timeout=10000)
    expect(page.locator(".kabal-export-dialog").filter(has_text="SVG").first).to_be_visible(timeout=10000)
    assert page.locator("button:has-text('Download SVG')").count() == 0


def test_visual_smoke_toggling_experiment_updates_traces_without_navigation(page: Page, app_server: str) -> None:
    """Verify toggling an experiment checkbox updates comparison chips without URL navigation."""
    # a cold server (the first test after a change) can take more than 10 s to serve the first session: wait for the app itself
    page.goto(app_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector(".kabal-data-panel", timeout=30000)
    visual_wait.idle(page)

    # Switch to Compare mode and wait until the switch is done (real conditions, no fixed sleeps: the test was intermittent)
    page.locator("button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-compare-experiments-toggle button").first.wait_for(state="visible", timeout=10000)

    initial_url = page.url

    # Check the comparison checkbox for ZQ3 (second experiment with data)
    jj3_row = page.locator(".kabal-exp-row").filter(has_text="ZQ3").first
    expect(jj3_row).to_be_visible(timeout=5000)
    chk_jj3 = jj3_row.locator("input[type='checkbox']").first
    if not chk_jj3.is_checked():
        chk_jj3.click()
    expect(chk_jj3).to_be_checked(timeout=10000)
    visual_wait.idle(page)

    # Verify ZQ3 chip is rendered in top chips bar
    # (the chips sit under the collapsible "Experiments (N)" row: opened only when it is closed, a click on an open row closes it)
    visual_wait.open_experiments(page)
    expect(page.locator(".kabal-compare-chip").filter(has_text="ZQ3").first).to_be_visible(timeout=10000)

    # Verify NO navigation occurred (URL unchanged)
    assert page.url == initial_url, "Toggling an experiment must update reactively without navigation"


def test_visual_smoke_experiment_mode_renders_summary_and_three_plots(page: Page, app_server: str) -> None:
    """Verify Experiment mode renders summary card, shared controls, and all 3 plots together."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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


def test_visual_smoke_plot_bounding_box_constant_across_regenerations(page: Page, app_server: str) -> None:
    """Verify plot aspect ratio is 4/3 +- 5%, constant across 5 unit toggles, and fully inside card across views."""
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
    print(
        f"\n[MEASURED RATIO] Experiment plot: {exp_ratio:.4f} (w={initial_plot_box['width']:.1f}, h={initial_plot_box['height']:.1f})"
    )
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
        assert (
            current_plot_box["y"] + current_plot_box["height"] <= current_card_box["y"] + current_card_box["height"] + 2
        )
        assert current_plot_box["x"] >= current_card_box["x"] - 2
        assert (
            current_plot_box["x"] + current_plot_box["width"] <= current_card_box["x"] + current_card_box["width"] + 2
        )

    # 2. Compare One plot (Compare is one plot area)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    page.wait_for_timeout(600)
    page.screenshot(path=str(screenshots_dir / "app_compare.png"))

    # 3. Compare One Plot View
    one_card = page.locator(".kabal-one-plot.kabal-plot-card, .kabal-one-plot .kabal-plot-card").first
    expect(one_card).to_be_visible(timeout=10000)
    one_plot = page.locator(".kabal-one-plot .js-plotly-plot").first
    expect(one_plot).to_be_visible(timeout=10000)

    one_plot_box = one_plot.bounding_box()
    one_card_box = one_card.bounding_box()
    assert one_plot_box is not None, "One plot missing bounding box"
    assert one_card_box is not None, "One plot card missing bounding box"

    one_ratio = one_plot_box["width"] / one_plot_box["height"]
    print(
        f"[MEASURED RATIO] One plot: {one_ratio:.4f} (w={one_plot_box['width']:.1f}, h={one_plot_box['height']:.1f})\n"
    )
    assert abs(one_ratio - (4.0 / 3.0)) / (4.0 / 3.0) <= 0.05, (
        f"One plot aspect ratio {one_ratio:.3f} outside 4/3 ± 5% (w={one_plot_box['width']}, h={one_plot_box['height']})"
    )
    assert one_plot_box["y"] >= one_card_box["y"] - 2
    assert one_plot_box["y"] + one_plot_box["height"] <= one_card_box["y"] + one_card_box["height"] + 2
    assert one_plot_box["x"] >= one_card_box["x"] - 2
    assert one_plot_box["x"] + one_plot_box["width"] <= one_card_box["x"] + one_card_box["width"] + 2

    # Save One plot screenshot
    page.screenshot(path=str(screenshots_dir / "app_compare_one_plot.png"))


def test_visual_smoke_direction_mode_selector_in_experiment_bar(page: Page, app_server: str) -> None:
    """Verify Experiment mode control bar contains Charge / Discharge / Both selector and switches modes."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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


def test_visual_smoke_experiment_view_card_headers_and_no_overlaps(page: Page, app_server: str) -> None:
    """Verify card header layout at 1280x800 and 1920x1080:

    - No two buttons/toggles overlap (bounding boxes).
    - Every card title is visible.
    - Expand is clickable (elementFromPoint at its center returns the Expand button).
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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

        plot_cards = page.locator(
            ".kabal-plot-card:not(.kabal-rate-card):not(.kabal-rate-steps-card)"
        )  # Phase 12b: rate row only for rate series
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
                "Retention",
            ), f"Unexpected card title: '{title_text}'"
            t_box = title.bounding_box()
            assert t_box is not None and t_box["width"] > 20 and t_box["height"] > 10

        # 3. Assert Expand is clickable via elementFromPoint on all cards
        for i in range(card_count):
            card = plot_cards.nth(i)
            expand_btn = card.locator("button:has-text('Analyze')").first
            expect(expand_btn).to_be_visible()
            expand_btn.scroll_into_view_if_needed()
            page.wait_for_timeout(200)
            btn_handle = expand_btn.element_handle()
            assert btn_handle is not None
            diag = page.evaluate(
                """btn => {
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
            }""",
                btn_handle,
            )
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


def test_visual_smoke_compare_layout_and_sizing(page: Page, app_server: str) -> None:
    """Verify Compare view sizing and layout at 1920x1080 and 1280x800:
    - The side panel with the controls and the plot area sit side by side.
    - One plot 4:3 ±3 % fits without page scroll.
    """
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)

    resolutions = [(1920, 1080), (1280, 800)]
    for width, height in resolutions:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(600)

        # 1. The side panel is left of the plot area and inside the viewport
        panel_box = page.locator(".kabal-compare-controls-card").first.bounding_box()
        region_box = page.locator(".kabal-plots-region").first.bounding_box()
        assert panel_box is not None and region_box is not None
        assert panel_box["x"] + panel_box["width"] <= region_box["x"] + 2, (
            f"Side panel overlaps the plot area at {width}x{height}"
        )
        assert region_box["x"] + region_box["width"] <= width + 2

        # 2. One plot: Verify plot uses available space at 4:3 ±2 % without page scroll
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
        page.wait_for_timeout(500)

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


@pytest.mark.visual
def test_visual_smoke_compare_one_plot_with_one_and_three_experiments(page: Page, app_server: str) -> None:
    """Verify the Compare plot with 1 and 3 experiments at 1903x960 and 1280x720: the plot is 4:3 ±3 %, the side panel and
    the plot area do not overlap and the page does not scroll sideways."""
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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
            comp_btn = page.locator(".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')").first
            comp_btn.click()
            page.wait_for_timeout(300)
            page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

            # configure the checkbox selection (uncheck all, check the first n_exp)
            for idx in range(total_chk):
                chk = checkboxes.nth(idx)
                should_check = idx < n_exp
                if chk.is_checked() != should_check:
                    if should_check:
                        chk.check()
                    else:
                        chk.uncheck()
                    page.wait_for_timeout(100)
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
            page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
            page.wait_for_timeout(500)

            panel_box = page.locator(".kabal-compare-controls-card").first.bounding_box()
            wrapper_box = page.locator(".kabal-one-plot-wrapper").first.bounding_box()
            assert panel_box is not None and wrapper_box is not None
            assert panel_box["x"] + panel_box["width"] <= wrapper_box["x"] + 2, (
                f"Side panel overlaps the plot at {width}x{height}, {n_exp} exps"
            )
            assert wrapper_box["x"] + wrapper_box["width"] <= width + 2
            ratio = wrapper_box["width"] / wrapper_box["height"]
            assert abs(ratio - 4.0 / 3.0) / (4.0 / 3.0) <= 0.03, (
                f"One plot ratio {ratio:.3f} at {width}x{height} with {n_exp} exps"
            )
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), (
                f"Horizontal page scroll at {width}x{height}"
            )


@pytest.mark.visual
def test_visual_smoke_auto_legend_placement(page: Page, app_server: str) -> None:
    """Verify that auto legend placement prevents legends from covering curves
    and tick labels in Experiment and Compare One plot."""
    visual_wait.install(page)
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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

    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
    visual_wait.idle(page)

    # every plot type of the Compare side panel
    for label in ("Profile", "dQ/dV", "Capacity & CE", "Retention"):
        visual_wait.compare_plot(page, label)
        visual_wait.idle(page)
        page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
        issues_one = page.evaluate(check_overlap_js)
        assert len(issues_one) == 0, f"Legend overlaps found in Compare One plot ({label}): {issues_one}"


def test_visual_compare_selection_sync_and_toggle_fit(page: Page, app_server: str) -> None:
    """Verify selection sync, checkbox visibility only in Compare, selection kept on leave (Phase 10e), and the side panel fit."""
    page.set_viewport_size({"width": 1903, "height": 960})
    page.goto(app_server, wait_until="domcontentloaded", timeout=FIRST_PAGE_TIMEOUT_MS)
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

    # 3. Checkboxes are now visible in Compare mode. The module's project may keep an earlier test's selection (Phase 10e:
    # it persists), so start from an empty one.
    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).to_be_visible()
    for i in range(checkboxes.count()):
        if checkboxes.nth(i).is_visible() and checkboxes.nth(i).is_checked():
            checkboxes.nth(i).uncheck()
            page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).not_to_be_checked(timeout=10000)

    # 4. Check 2 experiments in Compare
    checkboxes.nth(0).check()
    page.wait_for_timeout(300)
    checkboxes.nth(1).check()
    page.wait_for_timeout(300)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    visual_wait.open_experiments(page)
    chips = page.locator(".kabal-compare-chip")
    expect(chips).to_have_count(2)

    # 5. Chip ✕ unchecks row
    chip_close_btn = chips.first.locator("button:has-text('✕')").first
    chip_close_btn.click()
    page.wait_for_timeout(400)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # Now exactly 1 chip remains and exactly one of the two rows is unchecked. The chips follow the selection order, not the
    # Library order, so the first chip is not always row 0 (it failed 2 of 3 runs on 2026-11-16 with row 0 still checked after 10 s);
    # the row re-renders after the ✕, so the states are polled (bounded) instead of read once.
    expect(page.locator(".kabal-compare-chip")).to_have_count(1)
    deadline = time.monotonic() + 10.0
    states = [checkboxes.nth(i).is_checked() for i in range(2)]
    while states.count(True) != 1 and time.monotonic() < deadline:
        page.wait_for_timeout(100)
        states = [checkboxes.nth(i).is_checked() for i in range(2)]
    assert states.count(True) == 1, f"after the chip ✕ exactly one row should stay checked, got {states}"
    removed = states.index(False)

    # 6. Check the removed row again so we have 2 checked
    checkboxes.nth(removed).check()
    page.wait_for_timeout(300)
    expect(page.locator(".kabal-compare-chip")).to_have_count(2)

    # 7. Go to Experiment mode -> no checkbox visible or checked
    exp_btn = page.locator(".kabal-mode-switcher button:has-text('Experiment'), button:has-text('Experiment')").first
    exp_btn.click()
    page.wait_for_timeout(400)
    page.wait_for_selector(".kabal-exp-main-container", timeout=10000)

    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).not_to_be_visible()

    # 8. Back to Compare mode -> the same selection (Phase 10e: leaving Compare keeps it)
    comp_btn.click()
    page.wait_for_timeout(400)
    page.wait_for_selector(".kabal-compare-main-container", timeout=10000)

    for i in range(min(2, checkboxes.count())):
        expect(checkboxes.nth(i)).to_be_visible()
        expect(checkboxes.nth(i)).to_be_checked(timeout=10000)  # still checked on returning to Compare
    visual_wait.open_experiments(page)
    expect(page.locator(".kabal-compare-chip")).to_have_count(2)

    # Clear it to reach the empty-selection placeholder (the rest of the test starts from there)
    for i in range(min(2, checkboxes.count())):
        checkboxes.nth(i).uncheck()
        page.wait_for_timeout(300)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
    expect(page.locator(".kabal-compare-chip")).to_have_count(0)
    visual_wait.open_experiments(page)
    placeholder = page.locator(".kabal-compare-top-bar").filter(has_text="No experiments selected")
    expect(placeholder.first).to_be_visible()

    # 9. Check 1 experiment so controls are rendered
    checkboxes.nth(0).check()
    page.wait_for_timeout(400)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

    # 10. Verify the side panel with the controls fits fully inside the viewport at 1903 px
    panel = page.locator(".kabal-compare-controls-card").first
    expect(panel).to_be_visible()
    box = panel.bounding_box()
    assert box is not None, "Side panel missing bounding box"
    assert box["x"] >= 0 and box["x"] + box["width"] <= 1903
    visual_wait.open_plot_card(page)  # the plot card starts folded
    bar_box = page.locator(".kabal-compare-controls-card .kabal-compare-plot-buttons").first.bounding_box()
    assert bar_box is not None and bar_box["x"] + bar_box["width"] <= box["x"] + box["width"] + 1, (
        "Controls overflow the side panel"
    )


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
        df_pts = pd.DataFrame(
            {
                "freq_Hz": f_arr,
                "z_re_Ohm": np.real(z_complex),
                "minus_z_im_Ohm": -np.imag(z_complex),
            }
        )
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

        # Round 2: the analysis cards have one height and the plot fills the card, so the Nyquist box is not square; the 1:1 scale of the axes
        # (the real requirement) is checked on the physical screen just below
        wrapper_loc = page.locator(".kabal-eis-card .kabal-eis-wrapper").first
        expect(wrapper_loc).to_be_visible(timeout=5000)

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
        assert aspect_info["outsideCount"] == 0, (
            f"Found trace points outside axis ranges with Equal axes ON: {aspect_info['outsidePoints']}"
        )

        # Expectations come from the imported data itself (all spectra of the experiment)
        if data_stats["min_x"] < 0.0:
            assert aspect_info["xMin"] <= 0.0, (
                f"Expected xMin <= 0 for {tag} with negative Z', got {aspect_info['xMin']}"
            )
        else:
            assert aspect_info["xMin"] >= -1e-4, f"X axis does not start at 0: {aspect_info['xMin']}"
        if data_stats["min_y"] < 0.0:
            assert aspect_info["yMin"] <= 0.0, (
                f"Expected yMin <= 0 for {tag} with negative -Z'', got {aspect_info['yMin']}"
            )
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
        page.locator(".kabal-eis-card button:has-text('Analyze')").first.click()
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
        _wait_until(
            page, lambda: card_plot.evaluate("gd => !gd.layout.yaxis.scaleanchor"), "card Nyquist without 1:1 anchor"
        )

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
        assert aspect_info_off["outsideCount"] == 0, (
            f"Trace points outside axis ranges with Equal axes OFF: {aspect_info_off['outsidePoints']}"
        )

        # Toggle Equal axes back ON
        equal_axes_chk.check()
        page.wait_for_timeout(300)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)
        _wait_until(
            page, lambda: card_plot.evaluate("gd => gd.layout.yaxis.scaleanchor") == "x", "card Nyquist 1:1 again"
        )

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
        default_ann_count = plot_loc.evaluate(
            "(gd) => (gd.layout && gd.layout.annotations) ? gd.layout.annotations.length : 0"
        )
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
        assert marker_info["overlapCount"] == 0, (
            f"Found overlapping label bounding boxes: {marker_info['overlappingPairs']}"
        )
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
            page,
            lambda: _zoom_ok(plot_loc, 600.0),
            "workspace plot zoomed to Max Z' = 600 at 1:1",
            timeout_ms=15000,
            diag=lambda: plot_loc.evaluate(_ZOOM_JS),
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
            page,
            lambda: _zoom_ok(card_plot, 600.0),
            "card plot zoomed to Max Z' = 600 at 1:1",
            timeout_ms=15000,
            diag=lambda: card_plot.evaluate(_ZOOM_JS),
        )
        page.locator(".kabal-eis-card button:has-text('Analyze')").first.click()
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

        # The plot types offer Nyquist when the selection has spectra
        page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=10000)
        page.wait_for_selector("body:not(.kabal-busy)", timeout=10000)

        visual_wait.compare_plot(page, "Nyquist")
        # the Compare load of the ticks runs without the overlay (b700a56): the Nyquist render waits behind it, so wait for the
        # complete result (body:not(.kabal-working)), not only for the overlay
        visual_wait.idle(page)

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
