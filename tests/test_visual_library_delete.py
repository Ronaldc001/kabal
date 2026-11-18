"""Phase 10f / 10g (redesigned in the review of 2026-11-14) in the running app at 1280 px: the Library header (LIBRARY … [Select] [◀]),
the row trash icon shown only on hover / focus, the typed-"yes" dialog as a small card, and selection mode with its floating bar.
Claims come from the DOM; screenshots go to ``test-artifacts/10f_*.png`` / ``10g_*.png`` (git-ignored)."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

SIZE = (1280, 720)


def _project(tmp_path: Path) -> Path:
    path = tmp_path / "delete.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    for i in range(1, 5):
        cat.create_experiment(experiment_id=f"EXP-{i:04d}", name=f"Cell {i}", batch="B24", cell_id=f"JJ{i}")
    db.close()
    return path


@pytest.fixture()
def delete_server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path))
    try:
        yield url
    finally:
        _stop(srv)


def _rows(page: Page) -> int:
    return page.locator(".kabal-lib-expanded .kabal-exp-row").count()


def _box(page: Page, selector: str) -> dict:
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector
    return box


def _opacity(page: Page, selector: str) -> float:
    return float(page.locator(selector).first.evaluate("e => getComputedStyle(e).opacity"))


def test_visual_library_header_trash_dialog_and_selection(page: Page, delete_server: str) -> None:
    _open_app(page, delete_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    assert _rows(page) == 4

    # the header: one line, two 32 x 32 icon buttons on the same centre line, no red button
    sel = _box(page, ".kabal-library-select-btn button")
    col = _box(page, ".kabal-library-collapse-btn button")
    assert round(sel["width"]) == round(col["width"]) == 32 and round(sel["height"]) == round(col["height"]) == 32, (sel, col)
    assert abs((sel["y"] + sel["height"] / 2) - (col["y"] + col["height"] / 2)) < 1.0
    assert col["x"] > sel["x"]
    assert page.locator(".kabal-delete-mode-toggle").count() == 0
    # the fields under it: Group by and Technique inside the Library, same height boxes
    lib = _box(page, ".kabal-lib-expanded")
    tech = _box(page, ".kabal-technique-select")
    assert tech["x"] + tech["width"] <= lib["x"] + lib["width"] + 0.5, (tech, lib)
    gb_h = page.locator(".kabal-group-by-select select").first.bounding_box()["height"]
    search_h = page.locator(".kabal-search-input input").first.bounding_box()["height"]
    assert round(gb_h) == 32 and round(search_h) == 32, (gb_h, search_h)
    page.mouse.move(700, 400)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "10g_library_header.png"), clip={"x": 0, "y": 0, "width": 420, "height": 420})

    # the row trash: hidden at rest, shown on row hover, with its tooltip on its own hover
    assert page.locator(".kabal-delete-exp-btn svg").count() == 4
    assert _opacity(page, ".kabal-delete-exp-btn") == 0.0
    page.locator(".kabal-lib-expanded .kabal-exp-row").first.hover()
    page.wait_for_timeout(400)
    assert _opacity(page, ".kabal-delete-exp-btn") == 1.0
    trash = page.locator(".kabal-delete-exp-btn button")
    trash.first.hover()
    page.wait_for_timeout(1000)
    hover = trash.first.evaluate("e => getComputedStyle(e).color")
    assert hover == "rgb(220, 38, 38)", hover
    tooltip = page.get_by_text("Delete experiment", exact=True)
    assert tooltip.count() >= 1 and tooltip.first.is_visible()
    page.screenshot(path=str(ARTIFACTS / "10f_trash_hover.png"), clip={"x": 0, "y": 0, "width": 520, "height": 520})
    # keyboard: focusing the trash shows it
    page.mouse.move(900, 600)
    page.wait_for_timeout(300)
    trash.nth(1).focus()
    page.wait_for_timeout(300)
    assert float(page.locator(".kabal-delete-exp-btn").nth(1).evaluate("e => getComputedStyle(e).opacity")) == 1.0

    # the dialog: a small card, Delete disabled until "yes"
    trash.first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    dialog = page.locator(".kabal-delete-dialog").first
    dialog.wait_for(state="visible", timeout=5000)
    card = page.locator(".pn-modal-content").first.bounding_box()
    assert card and card["width"] <= 522, card
    go = page.locator(".kabal-delete-go button").first
    assert go.is_disabled()
    for words in ("1 experiment", "B24 · ZQ1", "cannot be undone", "the original raw files on disk are NOT deleted"):
        assert dialog.get_by_text(words).first.is_visible(), words
    box = page.locator(".kabal-delete-confirm input").first
    box.press_sequentially("ye", delay=40)
    page.wait_for_timeout(300)
    assert go.is_disabled()
    box.press_sequentially("s", delay=40)
    expect(go).to_be_enabled(timeout=5000)
    page.screenshot(path=str(ARTIFACTS / "10f_delete_modal.png"))
    go.click()
    visual_wait.idle(page, start_timeout_ms=300)
    expect(page.locator(".kabal-lib-expanded .kabal-exp-row")).to_have_count(3, timeout=10000)

    # selection mode: Select -> ticks, the floating bar at the bottom of the Library; Compare ticks and trash buttons gone
    page.locator(".kabal-library-select-btn button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    bar = page.locator(".kabal-selection-bar").first
    bar.wait_for(state="visible", timeout=5000)
    ticks = page.locator(".kabal-select-checkbox input")
    assert ticks.count() == 3 and ticks.first.is_visible()
    assert page.locator(".kabal-exp-checkbox input:visible").count() == 0
    assert page.locator(".kabal-delete-exp-btn").count() == 0
    expect(bar).to_contain_text("0 selected")
    assert page.locator(".kabal-selection-delete button").first.is_disabled()
    ticks.nth(0).check()
    ticks.nth(2).check()
    visual_wait.idle(page, start_timeout_ms=300)
    expect(bar).to_contain_text("2 selected")
    delete = page.locator(".kabal-selection-delete button").first
    expect(delete).to_be_enabled()
    lib = _box(page, ".kabal-lib-expanded")
    b = bar.bounding_box()
    assert b and b["x"] >= lib["x"] and b["x"] + b["width"] <= lib["x"] + lib["width"] + 0.5, (b, lib)
    assert lib["y"] + lib["height"] - (b["y"] + b["height"]) < 24, (b, lib)  # at the bottom of the Library
    assert delete.evaluate("e => getComputedStyle(e).color") == "rgb(185, 28, 28)"  # red only on Delete
    assert page.locator(".kabal-selection-cancel button").first.evaluate("e => getComputedStyle(e).color") != "rgb(185, 28, 28)"
    sel_btn = page.locator(".kabal-library-select-btn").first
    assert "kabal-on" in (sel_btn.get_attribute("class") or "")
    page.mouse.move(900, 600)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "10g_selection_bar.png"), clip={"x": 0, "y": 0, "width": 640, "height": 720})

    delete.click()
    visual_wait.idle(page, start_timeout_ms=300)
    page.locator(".kabal-delete-dialog").first.wait_for(state="visible", timeout=5000)
    assert page.locator(".kabal-delete-dialog").first.get_by_text("2 experiments").first.is_visible()
    page.screenshot(path=str(ARTIFACTS / "10g_delete_selected_modal.png"))
    page.locator(".kabal-delete-cancel button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    assert _rows(page) == 3  # Cancel deleted nothing
    expect(bar).to_be_visible()

    # Esc leaves selection mode; the trash buttons come back
    page.mouse.click(700, 400)
    page.keyboard.press("Escape")
    visual_wait.idle(page, start_timeout_ms=300)
    bar.wait_for(state="hidden", timeout=5000)
    assert page.locator(".kabal-delete-exp-btn").count() == 3

    # and Cancel does too
    page.locator(".kabal-library-select-btn button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    page.locator(".kabal-selection-bar").first.wait_for(state="visible", timeout=5000)
    page.locator(".kabal-selection-cancel button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    page.locator(".kabal-selection-bar").first.wait_for(state="hidden", timeout=5000)


def test_visual_library_select_all_box(page: Page, delete_server: str) -> None:
    """2026-11-18: the tri-state select-all box in the Library header and the batch group header (selection mode here)."""
    _open_app(page, delete_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    assert _rows(page) == 4
    lib_box = page.locator(".kabal-tick-all-library")
    group_box = page.locator(".kabal-tick-all-group")
    assert not lib_box.first.is_visible() and not group_box.first.is_visible()  # Experiment mode, outside selection mode

    page.locator(".kabal-library-select-btn button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    bar = page.locator(".kabal-selection-bar").first
    bar.wait_for(state="visible", timeout=5000)
    lib_box.first.wait_for(state="visible", timeout=5000)
    assert group_box.first.is_visible()
    assert "kabal-tri-none" in (lib_box.first.get_attribute("class") or "")
    b = _box(page, ".kabal-tick-all-library button")
    assert round(b["width"]) == round(b["height"]) == 20, b

    lib_box.locator("button").first.click()  # empty -> select all
    visual_wait.idle(page, start_timeout_ms=300)
    expect(bar).to_contain_text("4 selected")
    assert "kabal-tri-all" in (lib_box.first.get_attribute("class") or "")
    assert "kabal-tri-all" in (group_box.first.get_attribute("class") or "")
    assert lib_box.locator("button").first.inner_text().strip() == "✓"
    assert page.locator(".kabal-select-checkbox input:checked").count() == 4

    page.locator(".kabal-select-checkbox input").nth(1).uncheck()  # one row off -> the dash
    visual_wait.idle(page, start_timeout_ms=300)
    expect(bar).to_contain_text("3 selected")
    assert "kabal-tri-part" in (lib_box.first.get_attribute("class") or "")
    assert lib_box.locator("button").first.inner_text().strip() == "–"
    page.mouse.move(900, 600)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "select_all_partial.png"), clip={"x": 0, "y": 0, "width": 520, "height": 520})

    group_box.locator("button").first.click()  # partial -> all (the group holds every row here)
    visual_wait.idle(page, start_timeout_ms=300)
    expect(bar).to_contain_text("4 selected")
    group_box.locator("button").first.click()  # all -> none
    visual_wait.idle(page, start_timeout_ms=300)
    expect(bar).to_contain_text("0 selected")
    assert "kabal-tri-none" in (lib_box.first.get_attribute("class") or "")
    assert _rows(page) == 4  # nothing was deleted
