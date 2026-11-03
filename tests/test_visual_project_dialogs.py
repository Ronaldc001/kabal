"""Visual: New Project, Save Copy and Import run their native dialog on the same worker-thread path as Open Project: the button says
"Creating…" / "Saving…" / "Choosing files…" and is disabled while the dialog is open, the server keeps answering, and choosing the
same item twice in a row reaches the dialog both times. The native dialogs are stubs that wait for the test (never a real dialog)."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_open_project import _project, _StubDialog
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]


@pytest.fixture()
def stubs() -> Generator[dict[str, _StubDialog], None, None]:
    s = {"new": _StubDialog(), "copy": _StubDialog(), "files": _StubDialog()}
    with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
        "kabal.ui.app.ask_new_project_file", side_effect=s["new"]
    ), patch("kabal.ui.app.ask_save_project_copy", side_effect=s["copy"]), patch(
        "kabal.ui.app.ask_import_files", side_effect=lambda: s["files"]() or []
    ):
        yield s


@pytest.fixture()
def server(tmp_path: Path, stubs: dict[str, _StubDialog]) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path / "alpha.batdb", "Alpha"))
    try:
        yield url
    finally:
        for st in stubs.values():
            st.answer(None)
        _stop(srv)


def _button(page: Page, *texts: str):
    loc = page.locator(".bk-btn", has_text=texts[0])
    for t in texts[1:]:
        loc = loc.or_(page.locator(".bk-btn", has_text=t))
    return loc.first


def _wait_text(page: Page, texts: tuple[str, ...], want: str) -> str:
    for _ in range(30):
        t = _button(page, *texts).inner_text()
        if want in t:
            return t
        page.wait_for_timeout(100)
    return _button(page, *texts).inner_text()


def _menu_item(page: Page, item: str) -> None:
    page.locator(".bk-btn", has_text="Project ▾").first.click()
    page.get_by_text(item, exact=True).first.click()


@pytest.mark.parametrize(("item", "key", "label"), [("New Project", "new", "Creating…"), ("Save Copy...", "copy", "Saving…")])
def test_visual_project_dialogs_show_feedback_and_repeat(page: Page, server: str, stubs: dict, item: str, key: str, label: str) -> None:
    _open_app(page, server, (1280, 720))
    texts = ("Project ▾", label)
    for attempt in range(2):  # the same menu item twice in a row: both reach the dialog
        _menu_item(page, item)
        assert stubs[key].opened.wait(10), f"{item} attempt {attempt}: the dialog was not asked for"
        assert label in _wait_text(page, texts, label)
        assert _button(page, *texts).is_disabled()
        # the server keeps answering while the dialog is open: a Library search (filtered on the server) still takes effect
        if attempt == 0:
            search = page.get_by_placeholder("Batch, cell, notebook ID…").first
            search.fill("zzz-no-match")
            search.press("Enter")
            for _ in range(30):
                if not page.locator(".kabal-exp-row:has-text('ALP1')").first.is_visible():
                    break
                page.wait_for_timeout(100)
            assert not page.locator(".kabal-exp-row:has-text('ALP1')").first.is_visible(), "the server did not answer the search"
            search.fill("")
            search.press("Enter")
        stubs[key].answer(None)  # cancel
        page.wait_for_timeout(400)
        visual_wait.idle(page)
        assert "Project ▾" in _wait_text(page, texts, "Project ▾") and not _button(page, *texts).is_disabled()
    assert stubs[key].calls == 2


def test_visual_import_files_shows_feedback_on_the_import_button_and_repeats(page: Page, server: str, stubs: dict) -> None:
    _open_app(page, server, (1280, 720))
    ARTIFACTS.mkdir(exist_ok=True)
    texts = ("Import data", "Choosing files…")
    for attempt in range(2):
        _button(page, "Import data").click()
        page.locator(".bk-btn", has_text="Import Files...").first.click()
        assert stubs["files"].opened.wait(10), f"attempt {attempt}: the dialog was not asked for"
        assert "Choosing files…" in _wait_text(page, texts, "Choosing files…")
        assert _button(page, *texts).is_disabled()
        if attempt == 0:
            page.screenshot(path=str(ARTIFACTS / "import_choosing_files.png"))
        stubs["files"].answer(None)
        page.wait_for_timeout(400)
        visual_wait.idle(page)
        assert "Import data" in _wait_text(page, texts, "Import data") and not _button(page, *texts).is_disabled()
    assert stubs["files"].calls == 2
