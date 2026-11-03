"""Editor drawers float over the content: opening and closing "Edit Experiment Info" or a Library bulk editor never changes the size
or place of any plot (no relayout).

Every plot's bounding box is read from the DOM before opening, while open and after closing; all three must be identical. Edit
Experiment Info is modal (dimmed backdrop); the Library bulk drawer is not (round 6): the selection stays editable while it is open. The drawer
itself is measured (fixed position, ~420 px, at most 90 vw, its own scroll, a shadow). Screenshots of the Experiment view with the
drawer open and closed at 1280 × 720 go to ``test-artifacts/drawer_experiment_{closed,open}_1280.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import test_visual_xrd_ux as ux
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

pytestmark = [pytest.mark.visual]

EXP_SHEET = ".kabal-drawer-sheet-edit-experiment"
LIB_SHEET = ".kabal-drawer-sheet-library-action"


def _project(tmp_path: Path) -> Path:
    """The UX project; AAA1's batch and cell ID are read from the file name and not confirmed (amber), so the form shows its
    ✓ Confirm buttons and "Confirm all suggestions"."""
    path = ux._ux_project(tmp_path)
    db = ProjectDatabase.open(path)
    try:
        CatalogManager(db).update_experiment(
            "EXP-0001", batch_source="filename", batch_confirmed=False, cell_id_source="filename", cell_id_confirmed=False
        )
    finally:
        db.close()
    return path


@pytest.fixture()
def drawer_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _plot_boxes(page: Page) -> list[tuple[float, float, float, float]]:
    """(x, y, w, h) of every displayed Plotly plot, rounded to 0.5 px."""
    boxes = page.locator(".js-plotly-plot").evaluate_all(
        """els => els.map(e => e.getBoundingClientRect()).filter(r => r.width > 0 && r.height > 0)
                    .map(r => [r.x, r.y, r.width, r.height])"""
    )
    return [tuple(round(v * 2) / 2 for v in b) for b in boxes]


def _settle(page: Page) -> None:
    visual_wait.idle(page, start_timeout_ms=400)
    page.wait_for_timeout(600)  # a relayout (ResizeObserver → Plotly.relayout) would have happened by now


def _sheet(page: Page, css: str) -> dict:
    return page.locator(css).first.evaluate(
        """e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
            return {x: r.x, y: r.y, w: r.width, h: r.height, position: s.position, overflowY: s.overflowY, shadow: s.boxShadow,
                    vw: window.innerWidth, vh: window.innerHeight}; }"""
    )


def _open_edit(page: Page) -> None:
    page.locator("button:has-text('Edit experiment info')").first.click()
    page.locator(EXP_SHEET).first.wait_for(state="visible", timeout=5000)


def _closed(page: Page, css: str) -> bool:
    loc = page.locator(css)
    return loc.count() == 0 or not loc.first.is_visible()


def _wait_closed(page: Page, css: str) -> None:
    for _ in range(30):
        if _closed(page, css):
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"{css} is still open")


def test_visual_edit_experiment_drawer_overlays_without_resizing_any_plot(page: Page, drawer_server: str) -> None:
    _open_app(page, drawer_server, (1280, 720))
    ARTIFACTS.mkdir(exist_ok=True)
    ux._open_row(page, "AAA1")
    _wait_count(page, ".kabal-plot-card .js-plotly-plot", 4)
    _settle(page)
    page.screenshot(path=str(ARTIFACTS / "drawer_experiment_closed_1280.png"))
    before = _plot_boxes(page)
    assert len(before) >= 4, before

    # ✕
    _open_edit(page)
    _settle(page)
    during = _plot_boxes(page)
    sheet = _sheet(page, EXP_SHEET)
    page.screenshot(path=str(ARTIFACTS / "drawer_experiment_open_1280.png"))
    assert during == before, (before, during)
    assert sheet["position"] == "absolute" and abs(sheet["w"] - 420) <= 1, sheet  # inside the fixed full-window layer
    assert abs(sheet["x"] + sheet["w"] - sheet["vw"]) <= 1 and sheet["y"] == 0 and abs(sheet["h"] - sheet["vh"]) <= 1, sheet
    assert sheet["overflowY"] == "auto" and sheet["shadow"] != "none", sheet
    layer = page.locator(".kabal-drawer-edit-experiment").first.evaluate("e => getComputedStyle(e).position")
    assert layer == "fixed", layer
    assert "Edit Experiment Info" in _deep_text(page, EXP_SHEET)
    # the form (round 5 polish): one "Confirm all" at the top, small outline ✓ Confirm buttons, headings, help under each field
    confirm_all = page.locator(f"{EXP_SHEET} .kabal-confirm-all button").first
    assert confirm_all.is_visible() and "Confirm all suggestions" in confirm_all.inner_text()
    form = page.locator(f"{EXP_SHEET} .kabal-section-header").first.evaluate(
        "e => { const s = getComputedStyle(e); return {size: s.fontSize, weight: s.fontWeight, color: s.color, border: s.borderBottomWidth}; }"
    )
    assert form == {"size": "15px", "weight": "700", "color": "rgb(31, 58, 95)", "border": "1px"}, form
    help_text = page.locator(f"{EXP_SHEET} .kabal-field-subtext").first.evaluate(
        "e => ({size: getComputedStyle(e).fontSize, color: getComputedStyle(e).color})"
    )
    assert help_text == {"size": "12px", "color": "rgb(91, 94, 100)"}, help_text
    confirm = page.locator(f"{EXP_SHEET} button:text-is('✓ Confirm')").first
    cb = confirm.evaluate("e => ({h: e.getBoundingClientRect().height, bg: getComputedStyle(e).backgroundColor})")
    assert cb["h"] <= 28.5 and cb["bg"] == "rgb(255, 255, 255)", cb
    scrolled = page.locator(EXP_SHEET).first.evaluate("e => { e.scrollTop = 420; return e.scrollTop; }")
    assert scrolled == 420, scrolled  # the drawer scrolls the whole form (no inner scroll box)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "drawer_experiment_open_scrolled_1280.png"))
    assert _plot_boxes(page) == before  # scrolling the drawer moves nothing under it
    page.locator(f"{EXP_SHEET} .kabal-drawer-close button").first.click()
    _wait_closed(page, EXP_SHEET)
    _settle(page)
    assert _plot_boxes(page) == before

    # Esc
    _open_edit(page)
    _settle(page)
    assert _plot_boxes(page) == before
    page.keyboard.press("Escape")
    _wait_closed(page, EXP_SHEET)
    _settle(page)
    assert _plot_boxes(page) == before

    # a click on the dimmed backdrop (left of the sheet)
    _open_edit(page)
    _settle(page)
    page.mouse.click(200, 400)
    _wait_closed(page, EXP_SHEET)
    _settle(page)
    assert _plot_boxes(page) == before


def _subtitle(page: Page) -> str:
    return " ".join(_deep_text(page, f"{LIB_SHEET} .kabal-drawer-subtitle").split())


def _wait_subtitle(page: Page, want: str) -> str:
    for _ in range(40):
        got = _subtitle(page)
        if want in got:
            return got
        page.wait_for_timeout(100)
    return _subtitle(page)


def test_visual_library_bulk_editor_is_a_non_modal_drawer_over_compare(page: Page, drawer_server: str) -> None:
    """Review round 6: the Library drawer has no backdrop; the Library stays usable while it is open and its header ("Applies to N
    selected") follows the ticks live. Opening it changes no plot and does not push the list."""
    _open_app(page, drawer_server, (1280, 720))
    page.locator(".kabal-mode-switcher button:has-text('Compare')").first.click()
    page.wait_for_selector(".kabal-compare-plot-buttons", state="attached", timeout=10000)
    visual_wait.idle(page)
    ux._tick(page, "AAA1")
    ux._tick(page, "CCC1")
    _wait_count(page, ".kabal-compare-main-container .js-plotly-plot", 1)
    _settle(page)
    before = _plot_boxes(page)
    lib_before = page.locator(".kabal-data-panel").first.bounding_box()
    assert before, "no plot in Compare"
    page.locator(".kabal-lib-actions-menu button").first.click()
    page.get_by_text("Assign batch…", exact=True).first.click()
    page.locator(LIB_SHEET).first.wait_for(state="visible", timeout=5000)
    _settle(page)
    assert _plot_boxes(page) == before
    assert page.locator(".kabal-data-panel").first.bounding_box() == lib_before  # the list is not pushed down either
    assert "Assign batch" in _deep_text(page, LIB_SHEET)
    assert "Applies to 2 selected" in _wait_subtitle(page, "Applies to 2 selected")
    # no backdrop: the layer is only the drawer's strip, nothing dims or covers the Library
    layer = page.locator(".kabal-drawer-library-action").first.evaluate(
        "e => { const r = e.getBoundingClientRect(); return {x: r.x, w: r.width, bg: getComputedStyle(e).backgroundColor}; }"
    )
    assert abs(layer["w"] - 420) <= 1 and abs(layer["x"] - (1280 - 420)) <= 1 and layer["bg"] in ("rgba(0, 0, 0, 0)", "transparent"), layer
    page.screenshot(path=str(ARTIFACTS / "drawer_library_batch_1280.png"))
    # the selection stays editable while the drawer is open, and the header follows it
    ux._tick(page, "BBB1")
    assert "Applies to 3 selected" in _wait_subtitle(page, "Applies to 3 selected"), _subtitle(page)
    assert page.locator(LIB_SHEET).first.is_visible()
    page.screenshot(path=str(ARTIFACTS / "drawer_library_batch_3_selected_1280.png"))
    page.locator(".kabal-exp-row:not(.kabal-xrd-row)").filter(has_text="BBB1").first.locator(".kabal-exp-checkbox input").first.uncheck()
    visual_wait.idle(page)
    assert "Applies to 2 selected" in _wait_subtitle(page, "Applies to 2 selected"), _subtitle(page)
    page.mouse.click(600, 400)  # a click on the page beside the drawer does not close it (non-modal)
    page.wait_for_timeout(400)
    assert page.locator(LIB_SHEET).first.is_visible()
    page.keyboard.press("Escape")
    _wait_closed(page, LIB_SHEET)
    _settle(page)
    assert _plot_boxes(page) == before


def test_visual_drawer_is_at_most_90_vw_on_a_narrow_window(page: Page, drawer_server: str) -> None:
    _open_app(page, drawer_server, (420, 720))
    ux._open_row(page, "AAA1")
    _open_edit(page)
    _settle(page)
    sheet = _sheet(page, EXP_SHEET)
    assert sheet["w"] <= 0.9 * sheet["vw"] + 1, sheet
    no_overflow = page.locator(EXP_SHEET).first.evaluate("e => e.scrollWidth <= e.clientWidth + 2")
    assert no_overflow
