"""Visual: Project ▾ → Open Project gives immediate feedback ("Opening…", disabled) while the dialog is open, works again when chosen
twice in a row, and switches the project. The native dialog is replaced by a stub that waits for the test (never a real dialog)."""

from __future__ import annotations

import threading
from collections.abc import Generator
from pathlib import Path
from unittest.mock import patch

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests import visual_wait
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


class _StubDialog:
    """Stands in for the native dialog: blocks until the test answers, counts the calls."""

    def __init__(self) -> None:
        self.calls = 0
        self.opened = threading.Event()
        self._answer: Path | None = None
        self._go = threading.Event()

    def __call__(self) -> Path | None:
        self.calls += 1
        self.opened.set()
        self._go.wait(20)
        self._go.clear()
        self.opened.clear()
        return self._answer

    def answer(self, path: Path | None) -> None:
        self._answer = path
        self._go.set()


def _project(path: Path, name: str) -> Path:
    db = ProjectDatabase.create_new(path)
    CatalogManager(db).create_experiment(experiment_id="EXP-0001", name=name, batch="B01", cell_id=name[:3].upper() + "1")
    db.close()
    return path


@pytest.fixture()
def projects(tmp_path: Path) -> tuple[Path, Path]:
    return _project(tmp_path / "alpha.batdb", "Alpha"), _project(tmp_path / "beta.batdb", "Beta")


@pytest.fixture()
def stub() -> Generator[_StubDialog, None, None]:
    s = _StubDialog()
    with patch("kabal.ui.app.ask_open_project_file", side_effect=s), patch("kabal.ui.app.can_use_native_dialogs", return_value=True):
        yield s


@pytest.fixture()
def server(projects: tuple[Path, Path], stub: _StubDialog) -> Generator[str, None, None]:
    srv, url = _serve(projects[0])
    try:
        yield url
    finally:
        stub.answer(None)
        _stop(srv)


def _menu(page: Page):
    return page.locator(".bk-btn", has_text="Project ▾").or_(page.locator(".bk-btn", has_text="Opening…")).first


def _choose_open(page: Page) -> None:
    page.locator(".bk-btn", has_text="Project ▾").first.click()
    page.get_by_text("Open Project", exact=True).first.click()


def test_visual_open_project_feedback_repeat_and_switch(page: Page, server: str, projects: tuple[Path, Path], stub: _StubDialog) -> None:
    _alpha, beta = projects
    ARTIFACTS.mkdir(exist_ok=True)
    _open_app(page, server)
    for attempt in range(2):  # the same item twice in a row: both clicks reach the dialog
        _choose_open(page)
        assert stub.opened.wait(10), f"attempt {attempt}: the dialog was not asked for"
        page.wait_for_timeout(300)
        btn = _menu(page)
        assert "Opening…" in btn.inner_text() and btn.is_disabled(), btn.inner_text()
        if attempt == 0:
            page.screenshot(path=str(ARTIFACTS / "open_project_opening.png"), full_page=False)
        stub.answer(None)  # cancel
        page.wait_for_timeout(500)
        visual_wait.idle(page)
        assert "Project ▾" in _menu(page).inner_text() and not _menu(page).is_disabled()
    assert stub.calls == 2
    _choose_open(page)
    assert stub.opened.wait(10)
    stub.answer(beta)
    for _ in range(50):
        if "beta.batdb" in _deep_text(page, "body"):
            break
        page.wait_for_timeout(200)
    assert "beta.batdb" in _deep_text(page, "body")
