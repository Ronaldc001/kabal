"""Phase 11e visual tests (XRD UX round 2): Compare plot buttons in one column, the XRD-only summary card.
Claims are read from the DOM; screenshots go to ``test-artifacts/`` (xrd_ux2_*.png)."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

from itertools import pairwise

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    _open_app,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_ux import _open_row, _tick, ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]


def test_visual_compare_plot_buttons_are_one_column_without_overlap(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "AAA1")
    _tick(page, "BBB1")
    visual_wait.open_plot_card(page)  # the plot card starts folded
    boxes = [b.bounding_box() for b in page.locator(".kabal-compare-plot-buttons button").all()]
    assert len(boxes) == 8 and all(b is not None for b in boxes)
    xs = {round(b["x"]) for b in boxes if b}
    widths = {round(b["width"]) for b in boxes if b}
    assert len(xs) == 1 and len(widths) == 1, (xs, widths)  # one column, one width
    ys = [b["y"] for b in boxes if b]
    assert ys == sorted(ys) and all(b2["y"] >= b1["y"] + b1["height"] - 1 for b1, b2 in pairwise(boxes) if b1 and b2)
    shape = page.locator(".kabal-compare-plot-card .kabal-panel-heading", has_text="Shape").first.bounding_box()
    assert shape is not None and shape["y"] >= ys[-1] + boxes[-1]["height"] - 1, (
        shape,
        boxes[-1],
    )  # the "Shape" label is below the last button
    page.screenshot(path=str(ARTIFACTS / "xrd_ux2_compare_buttons.png"), full_page=True)


def test_visual_xrd_only_summary_card_shows_sample_info(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    _open_row(page, "BBB1")
    page.wait_for_selector(".kabal-xrd-summary-grid", timeout=10000)
    text = page.locator(".kabal-xrd-summary-grid").first.inner_text()
    for needle in ("Batch", "B22", "XRD scans", "3", "Radiation", "Cu"):
        assert needle in text, text
    assert "Missing mass" not in page.locator("body").inner_text()
    page.screenshot(path=str(ARTIFACTS / "xrd_ux2_summary_xrd_only.png"), full_page=True)
    _open_row(page, "AAA1")
    visual_wait.idle(page)
    assert (
        page.locator(".kabal-xrd-summary-grid").count() == 0
        or not page.locator(".kabal-xrd-summary-grid").first.is_visible()
    )


def _head_text(page: Page, css: str) -> str:
    return page.locator(f".{css} .kabal-xrd-section-toggle button").first.inner_text().strip()


def _body_visible(page: Page, css: str) -> bool:
    return page.locator(f".{css} .kabal-xrd-section-body").first.is_visible()


def _open_workspace(page: Page) -> None:
    from tests.test_visual_xrd import _wait_count

    _open_row(page, "BBB1")
    _wait_count(page, ".kabal-xrd-card .js-plotly-plot", 1)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    _wait_count(page, ".kabal-xrd-ws-main .js-plotly-plot", 1)
    visual_wait.idle(page)


@pytest.mark.parametrize("size", [(1903, 960), (1280, 720)])
def test_visual_collapsible_cards_summary_default_open_alignment_and_memory(
    page: Page, ux_server: str, size: tuple[int, int]
) -> None:
    _open_app(page, ux_server, size)  # sets the viewport and asserts it (it used to be reset to 1903 x 960 here)
    ARTIFACTS.mkdir(exist_ok=True)
    _open_workspace(page)
    tabs = page.locator(".kabal-xrd-tabs")
    tabs.get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    # one section open by default (the baseline), the others collapsed with a one-line summary
    assert _head_text(page, "kabal-xrd-sec-baseline").startswith("▾")
    for css in ("kabal-xrd-sec-instrument", "kabal-xrd-sec-smooth", "kabal-xrd-sec-norm", "kabal-xrd-sec-save"):
        assert _head_text(page, css).startswith("▸"), css
        assert not _body_visible(page, css), css
    summary = _deep_text(page, ".kabal-xrd-sec-norm .kabal-xrd-section-summary")
    assert "Normalise to: None" in summary, summary
    page.screenshot(path=str(ARTIFACTS / f"xrd_ux2_cards_processing_{size[0]}.png"), full_page=True)
    # opening shows the controls, closing shows the summary again with the current value
    visual_wait.open_section(page, "kabal-xrd-sec-smooth")
    assert _body_visible(page, "kabal-xrd-sec-smooth")
    page.locator(".kabal-xrd-sec-smooth input[type=checkbox]").first.check()
    visual_wait.idle(page, start_timeout_ms=500)
    # row alignment: the two number inputs (window, order) have their tops within 2 px, labels above the inputs
    inputs = [
        b.bounding_box()
        for b in page.locator(".kabal-xrd-sec-smooth input[type=number], .kabal-xrd-sec-smooth input[type=text]").all()
        if b.is_visible()
    ]
    assert len(inputs) >= 2
    tops = [i["y"] for i in inputs if i]
    assert max(tops) - min(tops) <= 2, tops
    labels = [b.bounding_box() for b in page.locator(".kabal-xrd-sec-smooth label").all() if b.is_visible()]
    assert labels and all(lb and lb["y"] + lb["height"] <= tops[0] + 2 for lb in labels[-2:]), (labels, tops)
    page.screenshot(path=str(ARTIFACTS / f"xrd_ux2_cards_smooth_open_{size[0]}.png"), full_page=True)
    page.locator(".kabal-xrd-sec-smooth .kabal-xrd-section-toggle button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    assert "window 11" in _deep_text(page, ".kabal-xrd-sec-smooth .kabal-xrd-section-summary")
    # the open / closed state is remembered while moving between tabs
    visual_wait.open_section(page, "kabal-xrd-sec-norm")
    tabs.get_by_text("Peaks", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    assert _head_text(page, "kabal-xrd-sec-detect").startswith("▾") and _head_text(
        page, "kabal-xrd-sec-fit"
    ).startswith("▸")
    page.screenshot(path=str(ARTIFACTS / f"xrd_ux2_cards_peaks_{size[0]}.png"), full_page=True)
    tabs.get_by_text("Processing", exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=500)
    assert _body_visible(page, "kabal-xrd-sec-norm") and not _body_visible(page, "kabal-xrd-sec-smooth")


@pytest.fixture(autouse=True)
def _fresh_section_state() -> None:
    """The open / closed state of the sections lives for the session: every test starts from the defaults."""
    from kabal.ui import xrd_widgets

    xrd_widgets._SECTION_OPEN.clear()


def test_visual_compare_mixed_cycling_and_xrd_selection_is_checkable_in_any_order(page: Page, ux_server: str) -> None:
    """Regression: once an XRD plot was shown, the Library hid the check boxes of experiments without XRD."""
    _open_app(page, ux_server)
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "BBB1")  # XRD only: Compare switches to the XRD plot
    _tick(page, "AAA1")  # GCPL + EIS, ticked while the XRD plot is shown
    _tick(page, "CCC1")  # GCPL only
    rows = page.locator(".kabal-exp-row:not(.kabal-xrd-row)")
    for name in ("AAA1", "BBB1", "CCC1"):
        box = rows.filter(has_text=name).first.locator(".kabal-exp-checkbox input").first
        assert box.is_visible() and box.is_checked(), name
    visual_wait.open_plot_card(page)
    labels = [b.inner_text().strip() for b in page.locator(".kabal-compare-plot-buttons button").all()]
    assert "XRD" in labels and "Profile" in labels and "Nyquist" in labels, labels
    page.screenshot(path=str(ARTIFACTS / "xrd_ux2_mixed_selection.png"), full_page=True)


def open_action(page: Page, label: str) -> None:
    """Choose an item of the Library action bar's Actions ▾ menu."""
    page.locator(".kabal-lib-actions-menu button").first.click()
    page.get_by_text(label, exact=True).first.click()
    visual_wait.idle(page, start_timeout_ms=300)


def test_visual_library_action_bar_appears_with_checked_items_and_opens_its_editors(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server, (1280, 720))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    bar = page.locator(".kabal-lib-actionbar")
    assert bar.count() == 0 or not bar.first.is_visible()  # nothing checked: no bar
    _tick(page, "AAA1")
    _tick(page, "BBB1")
    bar = page.locator(".kabal-lib-actionbar").first
    bar.wait_for(state="visible", timeout=5000)
    assert "2 selected" in _deep_text(page, ".kabal-lib-actionbar-count")
    assert bar.bounding_box()["height"] <= 42, bar.bounding_box()  # one row while closed
    assert [b.inner_text().strip() for b in bar.locator("button").all() if b.is_visible()] == ["Actions ▾"]
    box = bar.bounding_box()
    lib = page.locator(".kabal-data-panel").first.bounding_box()
    assert box and lib and box["x"] >= lib["x"] and box["x"] + box["width"] <= lib["x"] + lib["width"] + 1, (box, lib)
    open_action(page, "Set state…")
    visual_wait.idle(page, start_timeout_ms=300)
    drawer = page.locator(".kabal-drawer-sheet-library-action").first  # the editors open in the overlay drawer
    drawer.wait_for(state="visible", timeout=5000)
    states = [b.inner_text().strip() for b in drawer.locator(".kabal-lib-state-group button").all()]
    assert states == ["▲ Charged", "▼ Discharged", "■ Pristine", "? Unknown"], states
    page.screenshot(path=str(ARTIFACTS / "xrd_ux2_library_action_bar_state.png"), full_page=True)
    page.keyboard.press("Escape")
    drawer.wait_for(state="hidden", timeout=5000)
    open_action(page, "Set reference electrode…")
    visual_wait.idle(page, start_timeout_ms=300)
    page.screenshot(path=str(ARTIFACTS / "xrd_ux2_library_action_bar_reference.png"), full_page=True)
    page.keyboard.press("Escape")
    drawer.wait_for(state="hidden", timeout=5000)
    _untick_all = page.locator(".kabal-exp-row:not(.kabal-xrd-row) .kabal-exp-checkbox input")
    for cb in _untick_all.all():
        if cb.is_checked():
            cb.uncheck()
            visual_wait.idle(page)
    page.wait_for_timeout(300)
    assert not page.locator(".kabal-lib-actionbar").first.is_visible()


def _open_xrd_workspace(page: Page, row: str = "BBB1") -> None:
    """Open the experiment, then ⤢ Analyze: the scan's state and cycle are chips of its metadata line in the workspace."""
    _open_row(page, row)
    page.wait_for_selector(".kabal-xrd-card .js-plotly-plot", timeout=10000)
    page.locator(".kabal-xrd-expand button").first.click()
    page.wait_for_selector(".kabal-xrd-workspace", timeout=10000)
    page.wait_for_selector(".kabal-xrd-state-chip button", timeout=10000)
    visual_wait.idle(page)


def _chip(page: Page, css: str):
    return page.locator(f".kabal-xrd-ws-main .{css} button").first


def _bg(loc) -> str:
    return str(loc.evaluate("e => getComputedStyle(e).backgroundColor"))


AMBER_BG = "rgb(254, 243, 199)"


def test_visual_state_and_cycle_are_chips_of_the_metadata_line(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server, (1280, 720))
    ARTIFACTS.mkdir(exist_ok=True)
    _open_xrd_workspace(page)  # three scans, no state given in their names
    assert "state and cycle" not in _deep_text(page, ".kabal-xrd-workspace")  # the panel is gone
    assert page.locator(".kabal-xrd-ws-state-box, .kabal-xrd-scan-list").count() == 0
    state, cycle = _chip(page, "kabal-xrd-state-chip"), _chip(page, "kabal-xrd-cycle-chip")
    assert "Unknown" in state.inner_text() and "C1" in cycle.inner_text()
    assert _bg(state) == AMBER_BG, _bg(state)  # unknown = amber
    # the chips sit on the same line as the other chips, after them
    last_chip = page.locator(".kabal-xrd-ws-main .kabal-xrd-chip").last.bounding_box()
    sb, cb = state.bounding_box(), cycle.bounding_box()
    assert last_chip and sb and cb
    assert abs((sb["y"] + sb["height"] / 2) - (last_chip["y"] + last_chip["height"] / 2)) <= 4, (sb, last_chip)
    assert last_chip["x"] < sb["x"] < cb["x"], (last_chip, sb, cb)
    assert sb["height"] <= 24, sb  # chip-sized, not a 32 px control
    page.screenshot(path=str(ARTIFACTS / "xrd_state_chips_before.png"), clip={"x": 0, "y": 0, "width": 1280, "height": 260})
    state.click()
    # the chip menu's item, not the <option> of the State field in Scan properties (2026-11-20, same label)
    page.get_by_text("Discharged", exact=True).locator("visible=true").first.click()
    visual_wait.idle(page)
    state = _chip(page, "kabal-xrd-state-chip")
    assert "Discharged" in state.inner_text() and _bg(state) != AMBER_BG, _bg(state)
    cycle.click()
    page.get_by_text("C3", exact=True).first.click()
    visual_wait.idle(page)
    assert "C3" in _chip(page, "kabal-xrd-cycle-chip").inner_text()
    page.screenshot(path=str(ARTIFACTS / "xrd_state_chips_after.png"), clip={"x": 0, "y": 0, "width": 1280, "height": 260})
    page.locator(".kabal-xrd-workspace button:has-text('Close')").first.click()
    visual_wait.idle(page)
    _open_row(page, "AAA1")
    _open_xrd_workspace(page)
    assert "Discharged" in _chip(page, "kabal-xrd-state-chip").inner_text()  # stored: survives leaving the experiment
    assert "C3" in _chip(page, "kabal-xrd-cycle-chip").inner_text()


def _pressed_plot_buttons(page: Page) -> list[str]:
    visual_wait.open_plot_card(page)
    return [
        b.inner_text().replace("✓", "").strip()
        for b in page.locator(".kabal-compare-plot-buttons button").all()
        if "bk-active" in (b.get_attribute("class") or "") or b.get_attribute("aria-pressed") == "true"
    ]


def test_visual_highlighted_plot_button_matches_the_active_plot_when_the_options_grow(page: Page, ux_server: str) -> None:
    """Regression: BBB1 (XRD only) first gives the one XRD button; adding cycling experiments then added the other buttons in front of it and
    the browser kept highlighting the first one (Profile) while the plot was an XRD cascade."""
    _open_app(page, ux_server, (1280, 720))
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    _tick(page, "BBB1")
    assert _pressed_plot_buttons(page) == ["XRD"]
    _tick(page, "AAA1")
    assert _pressed_plot_buttons(page) == ["XRD"], _pressed_plot_buttons(page)
    _tick(page, "CCC1")
    assert _pressed_plot_buttons(page) == ["XRD"], _pressed_plot_buttons(page)
    visual_wait.compare_plot(page, "Profile")  # choosing another plot moves the highlight with it
    visual_wait.idle(page)
    assert _pressed_plot_buttons(page) == ["Profile"], _pressed_plot_buttons(page)


def test_visual_experiment_cascade_uses_the_card_width(page: Page, ux_server: str) -> None:
    _open_app(page, ux_server, (1280, 720))
    ARTIFACTS.mkdir(exist_ok=True)
    _open_row(page, "BBB1")
    page.wait_for_selector(".kabal-xrd-card .js-plotly-plot", timeout=10000)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    info = page.locator(".kabal-xrd-card .js-plotly-plot").first.evaluate(
        "g => ({w: g.offsetWidth, plot: g._fullLayout._size.w, r: g._fullLayout.margin.r, l: g._fullLayout.margin.l})"
    )
    assert info["plot"] / info["w"] >= 0.75, info  # the axes take at least 3/4 of the card width (it was 36 %)
