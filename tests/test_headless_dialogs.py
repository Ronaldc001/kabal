"""Tests for headless / Codespaces mode dialog fallbacks and button logging.

Verifies:
1. New Project: modal prompt in projects/ folder inside workspace.
2. Open Project: lists projects/ files and provides PC upload FileInput.
3. Save Copy: creates copy in projects/ and offers via Download .batdb.
4. Show Log: displays log lines in modal viewer with Download Log button.
5. All file actions log INFO lines (no silent no-ops).
"""

from __future__ import annotations

import logging
from pathlib import Path

import panel as pn
import pytest

from kabal.logging import setup_logging
from kabal.storage.database import ProjectDatabase
from kabal.ui.app import KabalApp


@pytest.fixture(autouse=True)
def configure_test_logging(tmp_path: Path):
    """Ensure logging writes to a dedicated test directory."""
    log_dir = tmp_path / "test_logs"
    setup_logging(log_dir=log_dir)
    return log_dir


def test_headless_new_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """Verify New Project in headless mode opens modal, creates .batdb in projects/, and initializes project."""
    projects_dir = tmp_path / "workspace_projects"
    monkeypatch.setenv("KABAL_PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: False)

    app = KabalApp(initial_db_path=None)
    assert app.db is None

    with caplog.at_level(logging.INFO):
        app.create_new_project()

    assert "New Project clicked (headless mode)" in caplog.text
    assert app._action_modal.visible is True

    # Retrieve name input and create button
    name_input = next(w for w in app._action_modal.select() if isinstance(w, pn.widgets.TextInput))
    create_btn = next(w for w in app._action_modal.select() if getattr(w, "name", "") == "Create Project")

    name_input.value = "test_battery_proj"
    create_btn.clicks += 1

    expected_file = projects_dir / "test_battery_proj.batdb"
    assert expected_file.is_file()
    assert app.db is not None
    assert app.active_project_path == expected_file.resolve()
    assert app._action_modal.visible is False

    app.db.close()


def test_headless_open_project_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Verify Open Project in headless mode displays existing .batdb files in projects/ and opens selection."""
    projects_dir = tmp_path / "workspace_projects"
    projects_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KABAL_PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: False)

    existing_db = projects_dir / "existing_exp.batdb"
    db = ProjectDatabase.create_new(existing_db)
    db.close()

    app = KabalApp(initial_db_path=None)

    with caplog.at_level(logging.INFO):
        app.open_project()

    assert "Open Project clicked (headless mode)" in caplog.text
    assert app._action_modal.visible is True

    project_select = next(w for w in app._action_modal.select() if isinstance(w, pn.widgets.Select))
    open_btn = next(w for w in app._action_modal.select() if getattr(w, "name", "") == "Open Project")

    # Check option is listed and select it
    assert any("existing_exp.batdb" in opt for opt in project_select.options)
    project_select.value = existing_db
    open_btn.clicks += 1

    assert app.db is not None
    assert app.active_project_path == existing_db.resolve()
    assert app._action_modal.visible is False

    app.db.close()


def test_headless_open_project_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """Verify Open Project in headless mode allows uploading a .batdb file from user PC."""
    projects_dir = tmp_path / "workspace_projects"
    monkeypatch.setenv("KABAL_PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: False)

    outside_dir = tmp_path / "outside_workspace"
    outside_dir.mkdir(parents=True, exist_ok=True)
    source_db_path = outside_dir / "uploaded_from_pc.batdb"
    source_db = ProjectDatabase.create_new(source_db_path)
    source_db.close()

    app = KabalApp(initial_db_path=None)

    with caplog.at_level(logging.INFO):
        app.open_project()

    file_input = next(w for w in app._action_modal.select() if isinstance(w, pn.widgets.FileInput))
    upload_btn = next(w for w in app._action_modal.select() if getattr(w, "name", "") == "Upload & Open")

    assert upload_btn.disabled is True

    file_input.filename = "uploaded_from_pc.batdb"
    file_input.value = source_db_path.read_bytes()

    assert upload_btn.disabled is False
    upload_btn.clicks += 1

    target_path = projects_dir / "uploaded_from_pc.batdb"
    assert target_path.is_file()
    assert app.db is not None
    assert app.active_project_path == target_path.resolve()
    assert app._action_modal.visible is False

    app.db.close()


def test_headless_save_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """Verify Save Copy in headless mode creates copy in projects/ and updates Download .batdb."""
    projects_dir = tmp_path / "workspace_projects"
    monkeypatch.setenv("KABAL_PROJECTS_DIR", str(projects_dir))
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: False)

    init_db = tmp_path / "origin.batdb"
    app = KabalApp(initial_db_path=init_db)

    with caplog.at_level(logging.INFO):
        app.save_project_copy()

    assert "Save Copy clicked (headless mode)" in caplog.text
    assert app._action_modal.visible is True

    name_input = next(w for w in app._action_modal.select() if isinstance(w, pn.widgets.TextInput))
    save_btn = next(w for w in app._action_modal.select() if getattr(w, "name", "") == "Save Copy")

    name_input.value = "custom_backup"
    save_btn.clicks += 1

    expected_copy = projects_dir / "custom_backup.batdb"
    assert expected_copy.is_file()

    # Assert header download button points to this copy
    assert app._download_btn.file == str(expected_copy.resolve())
    assert app._download_btn.filename == "custom_backup.batdb"
    assert app._download_btn.visible is True

    # Assert modal offered a direct download
    download_widgets = [w for w in app._action_modal.select() if isinstance(w, pn.widgets.FileDownload)]
    assert len(download_widgets) >= 1
    assert download_widgets[0].filename == "custom_backup.batdb"

    app.db.close()


def test_headless_show_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """Verify Show Log in headless mode displays last 500 lines in modal viewer with download button."""
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: False)

    log_dir = tmp_path / "test_logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "kabal.log"
    log_lines = [f"Log entry line {i}\n" for i in range(1, 60)]
    log_file.write_text("".join(log_lines), encoding="utf-8")

    app = KabalApp(initial_db_path=None)

    with caplog.at_level(logging.INFO):
        app.show_log()

    assert "Show Log clicked (headless mode)" in caplog.text
    assert app._action_modal.visible is True

    html_panes = [w for w in app._action_modal.select() if isinstance(w, pn.pane.HTML)]
    assert len(html_panes) == 1
    assert "Log entry line 1" in html_panes[0].object
    assert "Log entry line 59" in html_panes[0].object

    download_btn = next(w for w in app._action_modal.select() if isinstance(w, pn.widgets.FileDownload))
    assert download_btn.filename == "kabal.log"
    assert download_btn.visible is True

    close_btn = next(w for w in app._action_modal.select() if getattr(w, "name", "") == "Close")
    close_btn.clicks += 1
    assert app._action_modal.visible is False


def test_show_log_native_failure_fallback(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """Verify that when native file explorer fails (e.g. missing xdg-open), app falls back to headless log modal."""
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: True)
    monkeypatch.setattr("kabal.ui.app.open_log_folder", lambda: False)

    app = KabalApp(initial_db_path=None)

    with caplog.at_level(logging.INFO):
        app.show_log()

    assert "Show Log clicked (native mode)" in caplog.text
    assert "Could not launch native file explorer for logs; falling back to modal viewer" in caplog.text
    assert app._action_modal.visible is True


def test_headless_import_logging(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture):
    """Verify Import Files and Import Folder log INFO lines in headless mode."""
    monkeypatch.setattr("kabal.ui.app.can_use_native_dialogs", lambda: False)

    app = KabalApp(initial_db_path=None)

    with caplog.at_level(logging.INFO):
        app._trigger_import_files()
    assert "Import Files clicked (headless mode)" in caplog.text

    with caplog.at_level(logging.INFO):
        app._trigger_import_folder()
    assert "Import Folder clicked (headless mode)" in caplog.text
