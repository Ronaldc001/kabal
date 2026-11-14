"""Visual (Phase 8d review of 2026-11-10) at 1280 px: the Style panel over the Analyze (expanded) view, the "Edit templates…" overlay,
Compare's curve colours grouped by experiment then by current, and the line / marker editor.

Saved in ``test-artifacts/``:

* ``review2_style_analyze.png``: the expanded voltage profile with the Style panel open over it.
* ``review2_edit_templates.png``: the template editor overlay opened from the Style panel.
* ``review2_grouped_colours.png``: Compare, voltage profile coloured "Exp. × current", Style panel listing the curves by experiment, then current.
* ``review2_line_editor.png``: the Lines & markers editor with the Compare profile drawn as line + square markers.
* ``review2_values.txt``: what was read from the DOM and the figures.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.ui import app_style
from kabal.ui.app_style import AppStyle
from tests import visual_wait
from tests.test_visual_export_f3 import _first_plot, _open_experiment, _project, open_plot_options
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

SIZE = (1280, 800)
VALUES = ARTIFACTS / "review2_values.txt"


def _log(line: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with VALUES.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_looks()
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)
        app_style.set_active_style(AppStyle(), refresh=False)
        app_style.clear_view_looks()


def _open_style(page: Page) -> None:
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)
    visual_wait.idle(page)


def _on_top(page: Page, selector: str) -> bool:
    """True when the element at the centre of ``selector``'s box is inside it (nothing covers it)."""
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector
    cls = selector.lstrip(".").split(" ")[0]
    return bool(page.evaluate(
        """([x, y, cls]) => { let el = document.elementFromPoint(x, y);
               while (el && el.shadowRoot && el.shadowRoot.elementFromPoint(x, y) && el.shadowRoot.elementFromPoint(x, y) !== el) {
                   el = el.shadowRoot.elementFromPoint(x, y); }
               for (let n = el; n; n = n.parentNode || n.host) { if (n.classList && n.classList.contains(cls)) return true; }
               return false; }""",
        [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, cls],
    ))  # fmt: skip


def _compare_exp_x_current(page: Page, url: str) -> None:
    _open_app(page, url, SIZE)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    visual_wait.idle(page)
    for i in (0, 1):
        page.locator(".kabal-exp-row input[type='checkbox']").nth(i).check()
        visual_wait.idle(page)
    page.wait_for_selector(".kabal-one-plot .js-plotly-plot", timeout=20000)
    open_plot_options(page)
    page.locator(".kabal-compare-color-by .bk-btn", has_text="Exp. × current").first.click()
    for _ in range(80):
        if len(_first_plot(page, ".kabal-one-plot")["groups"]) == 2:
            break
        page.wait_for_timeout(150)
    visual_wait.idle(page)


def test_visual_style_panel_over_the_analyze_view_and_the_template_overlay(page: Page, server: str) -> None:
    _open_experiment(page, server)
    page.locator(".kabal-expand-btn .bk-btn").first.click()
    page.locator(".kabal-fullscreen-overlay .js-plotly-plot").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    assert _on_top(page, ".kabal-style-tab-btn"), "the STYLE tab is covered by the expanded view"
    _open_style(page)
    page.locator(".kabal-style-curves-btn .bk-btn").first.click()
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "review2_style_analyze.png"))
    sheet = page.locator(".kabal-drawer-sheet-style").first.bounding_box()
    assert sheet is not None and sheet["x"] + sheet["width"] <= SIZE[0] + 1 and sheet["width"] >= 300
    assert _on_top(page, ".kabal-drawer-sheet-style"), "the Style panel is covered by the expanded view"
    assert page.locator(".kabal-fullscreen-overlay .js-plotly-plot").first.is_visible()  # the Analyze view stays under it
    text = " ".join(_deep_text(page, ".kabal-drawer-sheet-style").split())
    _log(f"style over analyze: sheet {sheet}; text {text[:260]}")
    assert "Plots of Experiment" in text and "Lines & markers" in text

    page.locator(".kabal-style-edit-templates .bk-btn").first.click()
    page.locator(".kabal-drawer-sheet-templates").first.wait_for(state="visible", timeout=10000)
    page.wait_for_selector(".kabal-figures-sample .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    page.screenshot(path=str(ARTIFACTS / "review2_edit_templates.png"))
    overlay = page.locator(".kabal-drawer-sheet-templates").first.bounding_box()
    labels = [t.strip() for t in page.locator(".kabal-figures-list option").all_text_contents()]
    _log(f"templates overlay: box {overlay}; list {labels}")
    assert overlay is not None and overlay["width"] >= 0.85 * SIZE[0] and len(labels) >= 5
    assert not page.locator(".kabal-drawer-sheet-style").first.is_visible()  # one drawer at a time
    page.keyboard.press("Escape")
    page.locator(".kabal-drawer-sheet-templates").first.wait_for(state="hidden", timeout=10000)
    page.locator(".kabal-drawer-sheet-style").first.wait_for(state="visible", timeout=10000)  # back to the Style panel
    assert page.locator(".kabal-fullscreen-overlay .js-plotly-plot").first.is_visible()  # ... over the same Analyze view
    modes = [x.strip() for x in page.locator(".kabal-mode-switcher button").all_text_contents()]
    assert modes == ["Experiment", "Compare", "Dashboard"], modes


def test_visual_grouped_curve_colours_and_the_line_editor(page: Page, server: str) -> None:
    _compare_exp_x_current(page, server)
    _open_style(page)
    page.locator(".kabal-style-curves-btn .bk-btn").first.click()
    visual_wait.idle(page)
    plot_select = page.locator(".kabal-style-curves select").first
    plot_select.wait_for(state="visible", timeout=10000)
    plot_select.select_option(label="Voltage profile")  # the curve list of the Compare profile (the first listed plot may differ)
    visual_wait.idle(page)
    group_sel = ".kabal-drawer-sheet-style .kabal-series-group"  # review 2026-11-15: the one series table
    page.locator(group_sel).first.wait_for(state="attached", timeout=15000)
    page.locator(group_sel).first.scroll_into_view_if_needed()
    page.mouse.move(SIZE[0] - 400, SIZE[1] - 5)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "review2_grouped_colours.png"))
    heads = [" ".join(t.split()) for t in page.locator(group_sel).all_text_contents()]
    pickers = [" ".join(t.split()) for t in page.locator(".kabal-drawer-sheet-style .kabal-series-row .kabal-series-label").all_text_contents()]
    legend = _first_plot(page, ".kabal-one-plot")["groups"]
    _log(f"grouped colours: heads {heads}; current pickers {pickers}; legend groups {legend}")
    assert heads == ["B21 · ZQ6", "B22 · XCL08"], heads
    assert len(pickers) == 6 and not any("EXP-" in p for p in pickers + heads), pickers
    assert legend == ["B21 · ZQ6", "B22 · XCL08"], legend

    page.locator(".kabal-style-lines").first.scroll_into_view_if_needed()
    page.locator(".kabal-style-line-mode select").first.select_option(label="Line + markers")
    visual_wait.idle(page)
    page.locator(".kabal-style-line-symbol select").first.select_option(label="Square")
    for _ in range(60):
        info = page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(
            "gd => gd.data.filter(t => t.x && t.x.length > 1).map(t => [t.mode, t.marker && t.marker.symbol])"
        )
        if info and all(m == "lines+markers" and s == "square" for m, s in info):
            break
        page.wait_for_timeout(150)
    visual_wait.idle(page)
    page.locator(".kabal-style-lines").first.scroll_into_view_if_needed()
    page.mouse.move(SIZE[0] - 400, SIZE[1] - 5)
    page.wait_for_timeout(400)
    page.screenshot(path=str(ARTIFACTS / "review2_line_editor.png"))
    summary = " ".join(_deep_text(page, ".kabal-style-line-summary").split())
    _log(f"line editor: {len(info)} curves drawn as {sorted(set(map(tuple, info)))}; summary {summary}")
    assert info and all(m == "lines+markers" and s == "square" for m, s in info)
    assert "Line + markers" in summary and "square" in summary
