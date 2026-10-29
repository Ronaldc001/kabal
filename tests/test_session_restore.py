"""Unit tests for UI session persistence and state restoration.

Per requirements:
- Session restore: persist in user's app data dir:
  last project path, selected experiment(s), mode (Experiment/Compare), and view settings
  (cycles, direction, units). On page load, restore them if the project file still exists.
- Never auto-reload while an import is running.
- Tests: save state -> new session -> state restored; missing project file -> clean start,
  no error.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.storage.session import (
    clear_session_state,
    load_session_state,
    save_session_state,
)
from kabal.ui.app import KabalApp

DATA_DIR = Path(__file__).parent / "data"


@pytest.fixture
def test_session_file(tmp_path: Path):
    """Override session file path to point to a temporary test file."""
    sess_file = tmp_path / "test_session_state.json"
    old_env = os.environ.get("KABAL_SESSION_FILE")
    os.environ["KABAL_SESSION_FILE"] = str(sess_file)
    yield sess_file
    if old_env is not None:
        os.environ["KABAL_SESSION_FILE"] = old_env
    else:
        os.environ.pop("KABAL_SESSION_FILE", None)


def test_session_state_file_io(test_session_file: Path):
    """Verify save, load, and clear of session state JSON file."""
    assert load_session_state(test_session_file) == {}

    data = {
        "last_project_path": "C:/fake/path.batdb",
        "active_experiment_id": "EXP-001",
        "compared_experiment_ids": ["EXP-001", "EXP-002"],
        "mode": "compare",
        "view_settings": {
            "cycle_mode": "Pick...",
            "pick_cycle_spec": "1, 2, 5",
            "direction_mode": "Charge",
            "capacity_mode": "specific",
        },
    }
    assert save_session_state(data, test_session_file) is True
    loaded = load_session_state(test_session_file)
    assert loaded == data

    clear_session_state(test_session_file)
    assert load_session_state(test_session_file) == {}


def test_session_restore_on_new_session(tmp_path: Path, test_session_file: Path):
    """Verify that a newly launched session restores the previous session state."""
    # 1. Create a real database with test data
    db_path = tmp_path / "restore_test.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    service.import_files(
        [
            DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt",
        ]
    )
    catalog = CatalogManager(db)
    exps = catalog.list_experiments()
    assert len(exps) >= 1
    exp_id = exps[0]["experiment_id"]
    db.close()

    # 2. Launch initial app session, configure settings, and verify they are saved
    app1 = KabalApp(initial_db_path=db_path)
    app1.sidebar.set_active_experiment(exp_id)
    app1._on_item_inspected(exp_id, "experiment")
    app1.sidebar.toggle_comparison(exp_id, True)

    # Change view settings
    app1.experiment_view._direction_mode_btn.value = "Charge"
    app1.experiment_view._unit_mode_btn.value = "mAh/g"
    app1.experiment_view._cycle_mode_btn.value = "Pick..."
    app1.experiment_view._pick_input.value = "1, 2"

    # Switch mode to Compare
    app1.mode_switch.value = "Compare"

    # Check that session file was persisted
    saved = load_session_state(test_session_file)
    assert saved.get("last_project_path") == str(db_path)
    assert saved.get("active_experiment_id") == exp_id
    assert exp_id in saved.get("compared_experiment_ids", [])
    assert saved.get("mode") == "compare"
    assert saved.get("view_settings", {}).get("direction_mode") == "Charge"
    assert saved.get("view_settings", {}).get("capacity_mode") == "specific"

    if app1.db:
        app1.db.close()

    # 3. Launch a new session without passing initial_db_path
    app2 = KabalApp(initial_db_path=None)

    # Assert state is fully restored
    assert app2.db is not None
    assert app2.active_project_path == db_path
    assert app2.sidebar.active_experiment_id == exp_id
    assert exp_id in app2.sidebar.compared_experiment_ids
    assert app2.mode_switch.value == "Compare"
    assert app2.experiment_view.direction_mode == "Charge"
    assert app2.experiment_view.capacity_mode == "specific"
    assert app2.experiment_view.cycle_mode == "Pick..."
    assert app2.experiment_view.pick_cycle_spec == "1, 2"

    if app2.db:
        app2.db.close()


def test_missing_project_file_clean_start(tmp_path: Path, test_session_file: Path):
    """Verify that if the persisted project path no longer exists, the app starts cleanly with empty placeholder."""
    non_existent_db = tmp_path / "deleted_project.batdb"
    save_session_state(
        {
            "last_project_path": str(non_existent_db),
            "active_experiment_id": "EXP-NONE",
            "compared_experiment_ids": ["EXP-NONE"],
            "mode": "experiment",
        },
        test_session_file,
    )

    app = KabalApp(initial_db_path=None)
    assert app.db is None
    assert app.active_project_path is None
    assert app.experiment_view._placeholder_pane.visible is True
    assert "Select an experiment in the Library" in str(app.experiment_view._placeholder_pane.object)
