"""Regression: "Open project" sometimes did nothing at all (no dialog, no error).

Causes found (see docs/run_report_review_round4.md): the Project ▾ menu was watched on ``clicked`` with the default
``onlychanged=True``, so choosing "Open Project" again after an earlier "Open Project" fired nothing; and a click while a busy task
ran was dropped without a log. The dialog subprocess now always destroys its root, is placed in front, and never stacks."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from unittest.mock import patch

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import LOCKED_MESSAGE, ProjectDatabase, locked_message
from kabal.ui import dialogs, figure_cache
from kabal.ui.app import KabalApp
from kabal.ui.busy import BusyController, get_busy_controller, set_busy_controller


@pytest.fixture(autouse=True)
def _sync_busy(tmp_path: Path):
    old = get_busy_controller()
    set_busy_controller(BusyController(force_async=False))
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    figure_cache.clear()
    yield
    set_busy_controller(old)
    os.environ.pop("KABAL_SESSION_FILE", None)


def _project(path: Path, exp_name: str) -> Path:
    db = ProjectDatabase.create_new(path)
    CatalogManager(db).create_experiment(experiment_id="EXP-0001", name=exp_name, batch="B01", cell_id="ZQ1")
    db.close()
    return path


@pytest.fixture()
def two_projects(tmp_path: Path) -> tuple[Path, Path]:
    return _project(tmp_path / "alpha.batdb", "Alpha cell"), _project(tmp_path / "beta.batdb", "Beta cell")


def _app(path: Path) -> KabalApp:
    app = KabalApp(initial_db_path=path)
    app.busy = get_busy_controller()
    return app


class _Told:
    def __init__(self, app: KabalApp) -> None:
        self.calls: list[tuple[str, str]] = []
        for level in ("info", "warning", "error", "success"):
            setattr(app, f"notify_{level}", lambda msg, lv=level: self.calls.append((lv, msg)))

    def levels(self, level: str) -> list[str]:
        return [m for lv, m in self.calls if lv == level]


def _click(app: KabalApp, item: str) -> None:
    """What a click on a menu item does in the browser: MenuButton sets ``clicked`` to the item name (same value when repeated)."""
    app._project_menu.clicked = item


def test_open_project_ten_times_in_a_row_opens_the_dialog_every_time(two_projects: tuple[Path, Path]) -> None:
    alpha, _beta = two_projects
    app = _app(alpha)
    try:
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
            "kabal.ui.app.ask_open_project_file", return_value=None
        ) as ask:
            for _ in range(10):  # open and cancel ten times: the same menu item every time
                _click(app, "Open Project")
                assert app._project_menu.name == "Project ▾" and not app._project_menu.disabled
        assert ask.call_count == 10
    finally:
        app.db.close()


def test_the_dialog_subprocess_is_refused_while_one_is_open_and_released_after() -> None:
    release, started = threading.Event(), threading.Event()

    def slow_run(*_a, **_k):
        started.set()
        release.wait(5)

        class P:
            returncode, stdout, stderr = 0, '{"status": "ok", "result": ""}', ""

        return P()

    with patch("subprocess.run", side_effect=slow_run):
        t = threading.Thread(target=lambda: dialogs._run_tkinter_dialog_subprocess("open_file", {}))
        t.start()
        assert started.wait(5) and dialogs.dialog_is_open()
        with pytest.raises(dialogs.DialogBusyError):
            dialogs._run_tkinter_dialog_subprocess("open_file", {})
        release.set()
        t.join(5)
    assert not dialogs.dialog_is_open()
    with patch("subprocess.run") as run:  # released: the next dialog runs, ten times in a row
        run.return_value.returncode, run.return_value.stdout, run.return_value.stderr = 0, '{"status": "ok", "result": ""}', ""
        for _ in range(10):
            assert dialogs._run_tkinter_dialog_subprocess("open_file", {}) is None
        assert run.call_count == 10
        payload = run.call_args.kwargs["input"]
        assert '"owner"' in payload  # the window that had the focus is handed to the dialog (its owner on Windows)


def test_the_dialog_script_destroys_its_root_in_finally_and_comes_to_front() -> None:
    compile(dialogs.DIALOG_RUNNER_SCRIPT, "<dialog>", "exec")
    script = dialogs.DIALOG_RUNNER_SCRIPT
    assert "finally:" in script and "root.destroy()" in script.split("finally:")[-1]
    assert '"-topmost", True' in script and 'kwargs["parent"] = root' in script and "SetForegroundWindow" in script


def test_a_failing_dialog_or_callback_shows_a_message(two_projects: tuple[Path, Path]) -> None:
    alpha, _beta = two_projects
    app = _app(alpha)
    told = _Told(app)
    try:
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
            "kabal.ui.app.ask_open_project_file", side_effect=RuntimeError("tk exploded")
        ):
            _click(app, "Open Project")
        assert any("tk exploded" in m for m in told.levels("error")), told.calls
        assert app._project_menu.name == "Project ▾" and not app._project_menu.disabled
        with patch.object(app, "save_project_copy", side_effect=ValueError("boom")):
            _click(app, "Save Copy...")
        assert any("boom" in m for m in told.levels("error")), told.calls
    finally:
        app.db.close()


def test_a_click_while_busy_says_why_instead_of_doing_nothing(two_projects: tuple[Path, Path]) -> None:
    alpha, _beta = two_projects
    app = _app(alpha)
    told = _Told(app)
    try:
        with app.busy._lock:
            app.busy._is_busy, app.busy._current_label = True, "Fitting plot…"
        with patch("kabal.ui.app.ask_open_project_file") as ask:
            _click(app, "Open Project")
        assert ask.call_count == 0
        assert any("busy" in m and "Fitting plot" in m for m in told.levels("info")), told.calls
    finally:
        with app.busy._lock:
            app.busy._is_busy, app.busy._current_label = False, ""
        app.db.close()


def test_switching_between_two_projects_ten_times(two_projects: tuple[Path, Path]) -> None:
    alpha, beta = two_projects
    app = _app(alpha)
    told = _Told(app)
    try:
        for i in range(10):
            target, name = (beta, "Beta cell") if i % 2 == 0 else (alpha, "Alpha cell")
            with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
                "kabal.ui.app.ask_open_project_file", return_value=target
            ):
                _click(app, "Open Project")
            assert app.active_project_path == target.resolve()
            assert [e["name"] for e in app.catalog.search_experiments()] == [name]
        assert not told.levels("error"), told.calls
        # every previous project was closed cleanly: no .wal left behind, the file can be opened by another connection
        for p in (alpha, beta):
            if p.resolve() != app.active_project_path:
                assert not p.with_name(p.name + ".wal").exists()
                ProjectDatabase.open(p).close()
    finally:
        app.db.close()


def test_a_project_that_cannot_be_opened_keeps_the_previous_one(two_projects: tuple[Path, Path], tmp_path: Path) -> None:
    alpha, _beta = two_projects
    bad = tmp_path / "broken.batdb"
    bad.write_bytes(b"not a duckdb file")
    app = _app(alpha)
    told = _Told(app)
    try:
        app.open_project(bad)
        assert told.levels("error")
        assert app.db is not None and app.active_project_path == alpha.resolve()
        assert [e["name"] for e in app.catalog.search_experiments()] == ["Alpha cell"]
    finally:
        app.db.close()


def test_the_lock_message_names_the_process() -> None:
    duck = (
        'IO Error: Cannot open file "C:\\p\\XRD.batdb": The process cannot access the file because it is being used by another process.'
        "\n\nFile is already open in \nC:\\Python\\python.exe (PID 23092)"
    )
    assert locked_message(RuntimeError(duck)) == (
        "This project is open in another process (PID 23092, python.exe). "
        "Close it there (another Kabal window, or a sync program) and try again."
    )
    assert locked_message(RuntimeError("database is locked")) == LOCKED_MESSAGE
    assert locked_message(RuntimeError("syntax error")) is None


# --------------------------------------------------------------------------- round 6: New Project, Save Copy and Import on the same path


def test_new_project_and_save_copy_open_their_dialog_every_time_and_show_the_waiting_label(
    two_projects: tuple[Path, Path],
) -> None:
    alpha, _beta = two_projects
    app = _app(alpha)
    seen: list[tuple[str, bool]] = []

    def ask_none():
        seen.append((app._project_menu.name, app._project_menu.disabled))  # what the button shows while the dialog is open

    try:
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
            "kabal.ui.app.ask_new_project_file", side_effect=ask_none
        ) as ask_new, patch("kabal.ui.app.ask_save_project_copy", side_effect=ask_none) as ask_copy:
            for _ in range(10):  # cancel ten times: the same menu item every time
                _click(app, "New Project")
            for _ in range(10):
                _click(app, "Save Copy...")
        assert ask_new.call_count == 10 and ask_copy.call_count == 10
        assert seen[:10] == [("Creating…", True)] * 10 and seen[10:] == [("Saving…", True)] * 10
        assert app._project_menu.name == "Project ▾" and not app._project_menu.disabled
    finally:
        app.db.close()


def test_new_project_and_save_copy_complete_after_the_dialog(two_projects: tuple[Path, Path], tmp_path: Path) -> None:
    alpha, _beta = two_projects
    app = _app(alpha)
    try:
        copy = tmp_path / "copy.batdb"
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
            "kabal.ui.app.ask_save_project_copy", return_value=copy
        ):
            _click(app, "Save Copy...")
        assert copy.is_file()
        new = tmp_path / "fresh.batdb"
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
            "kabal.ui.app.ask_new_project_file", return_value=new
        ):
            _click(app, "New Project")
        assert app.active_project_path == new.resolve() and new.is_file()
    finally:
        app.db.close()


def test_import_files_and_folder_open_their_dialog_every_time_with_the_label_on_the_import_button(
    two_projects: tuple[Path, Path], tmp_path: Path
) -> None:
    alpha, _beta = two_projects
    app = _app(alpha)
    told = _Told(app)
    labels: list[tuple[str, bool]] = []
    opened: list[list[Path]] = []
    app.open_import_dialog_for_files = lambda files: opened.append(list(files))
    f = tmp_path / "a.mpt"
    f.write_text("x")

    def ask_files():
        labels.append((app._import_btn.name, app._import_btn.disabled))
        return []

    def ask_folder():
        labels.append((app._import_btn.name, app._import_btn.disabled))

    try:
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
            "kabal.ui.app.ask_import_files", side_effect=ask_files
        ) as af, patch("kabal.ui.app.ask_import_folder", side_effect=ask_folder) as ad:
            for _ in range(5):  # Import data → Import Files… (cancelled), five times in a row
                app._import_btn.clicks += 1
                app._trigger_import_files()
            for _ in range(5):
                app._import_btn.clicks += 1
                app._trigger_import_folder()
        assert af.call_count == 5 and ad.call_count == 5
        assert labels == [("Choosing files…", True)] * 5 + [("Choosing folder…", True)] * 5
        assert app._import_btn.name == "Import data" and not app._import_btn.disabled
        assert told.levels("warning").count("No files selected.") == 5  # never silent
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch(
            "kabal.ui.app.ask_import_files", return_value=[f]
        ):
            app._trigger_import_files()
        assert opened == [[f]]
    finally:
        app.db.close()


def test_import_while_busy_says_why_instead_of_doing_nothing(two_projects: tuple[Path, Path]) -> None:
    alpha, _beta = two_projects
    app = _app(alpha)
    told = _Told(app)
    try:
        with app.busy._lock:
            app.busy._is_busy, app.busy._current_label = True, "Fitting plot…"
        with patch("kabal.ui.app.can_use_native_dialogs", return_value=True), patch("kabal.ui.app.ask_import_files") as af:
            app._import_btn.clicks += 1
            app._trigger_import_files()
            _click(app, "New Project")
        assert af.call_count == 0
        assert len([m for m in told.levels("info") if "busy" in m and "Fitting plot" in m]) == 3, told.calls
    finally:
        with app.busy._lock:
            app.busy._is_busy, app.busy._current_label = False, ""
        app.db.close()
