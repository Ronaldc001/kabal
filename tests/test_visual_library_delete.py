"""Phase 10f / 10g in the running app at 1280 px: the row trash icon (grey, red on hover, tooltip), the typed-"yes" delete dialog
and Delete mode. Claims come from the DOM; screenshots go to ``test-artifacts/10f_*.png`` / ``10g_*.png`` (git-ignored)."""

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


def _colour(page: Page, selector: str) -> str:
    return page.locator(selector).first.evaluate("e => getComputedStyle(e).color")


def _rows(page: Page) -> int:
    return page.locator(".kabal-lib-expanded .kabal-exp-row").count()


def test_visual_trash_icon_dialog_and_delete_mode(page: Page, delete_server: str) -> None:
    _open_app(page, delete_server, SIZE)
    ARTIFACTS.mkdir(exist_ok=True)
    assert _rows(page) == 4
    trash = page.locator(".kabal-delete-exp-btn button")
    assert trash.count() == 4
    assert page.locator(".kabal-delete-exp-btn svg").count() == 4  # the inline trash-2 icon is drawn

    # grey at rest, red under the mouse
    page.mouse.move(5, 5)
    page.wait_for_timeout(200)
    rest = _colour(page, ".kabal-delete-exp-btn button")
    trash.first.hover()
    page.wait_for_timeout(1000)
    hover = _colour(page, ".kabal-delete-exp-btn button")
    assert rest == "rgb(138, 141, 147)", rest
    assert hover == "rgb(220, 38, 38)", hover
    tooltip = page.get_by_text("Delete experiment", exact=True)
    page.screenshot(path=str(ARTIFACTS / "10f_trash_hover.png"), clip={"x": 0, "y": 0, "width": 520, "height": 520})
    assert tooltip.count() >= 1 and tooltip.first.is_visible()

    # the dialog: Delete disabled until "yes"
    trash.first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    dialog = page.locator(".kabal-delete-dialog").first
    dialog.wait_for(state="visible", timeout=5000)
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
    assert _rows(page) == 3

    # Delete mode: red ticks, a red bar, the Compare ticks are not shown
    page.locator(".kabal-delete-mode-toggle button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    bar = page.locator(".kabal-delete-bar").first
    bar.wait_for(state="visible", timeout=5000)
    ticks = page.locator(".kabal-delete-checkbox input")
    assert ticks.count() == 3 and ticks.first.is_visible()
    assert page.locator(".kabal-exp-checkbox input:visible").count() == 0
    assert page.locator(".kabal-delete-exp-btn button:visible").count() == 0
    ticks.nth(0).check()
    ticks.nth(2).check()
    visual_wait.idle(page, start_timeout_ms=300)
    selected = page.locator(".kabal-delete-selected-btn button").first
    expect(selected).to_have_text("Delete selected (2)", timeout=5000)
    expect(selected).to_be_enabled()
    lib = page.locator(".kabal-lib-expanded").first.bounding_box()
    btn = selected.bounding_box()
    assert lib and btn and btn["x"] >= lib["x"] and btn["x"] + btn["width"] <= lib["x"] + lib["width"] + 0.5, (btn, lib)
    toggle_bg = page.locator(".kabal-delete-mode-toggle button").first.evaluate("e => getComputedStyle(e).backgroundColor")
    assert toggle_bg == "rgb(220, 38, 38)", toggle_bg
    page.screenshot(path=str(ARTIFACTS / "10g_delete_mode.png"), clip={"x": 0, "y": 0, "width": 640, "height": 520})

    page.locator(".kabal-delete-selected-btn button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    page.locator(".kabal-delete-dialog").first.wait_for(state="visible", timeout=5000)
    assert page.locator(".kabal-delete-dialog").first.get_by_text("2 experiments").first.is_visible()
    page.screenshot(path=str(ARTIFACTS / "10g_delete_selected_modal.png"))
    page.locator(".kabal-delete-cancel button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    assert _rows(page) == 3  # Cancel deleted nothing

    page.locator(".kabal-delete-mode-toggle button").first.click()
    visual_wait.idle(page, start_timeout_ms=300)
    bar.wait_for(state="hidden", timeout=5000)
    assert page.locator(".kabal-delete-exp-btn button:visible").count() == 3
