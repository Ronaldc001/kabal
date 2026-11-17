"""Phase 10e: the Compare selection survives imports, view switches and an app restart; deleted entries leave it silently."""

from __future__ import annotations

import json
from pathlib import Path

from kabal.ui.app import COMPARE_SELECTION_META_KEY, KabalApp
from tests.test_compare_selection import _setup_app_with_experiments
from tests.test_ui import _create_synthetic_mpt


def _ticked(app: KabalApp) -> dict[str, bool]:
    return {eid: chk.value for eid, chk in app.sidebar._checkbox_map.items()}


def test_selection_survives_experiment_and_dashboard_and_back(tmp_path: Path) -> None:
    app, exp1, exp2 = _setup_app_with_experiments(tmp_path)
    try:
        app.mode_switch.value = "Compare"
        app.sidebar.toggle_comparison(exp1, True)
        app.sidebar.toggle_comparison(exp2, True)
        assert app.compare_view.selected_experiment_ids == [exp1, exp2]

        app.mode_switch.value = "Experiment"
        assert app.sidebar.compared_experiment_ids == [exp1, exp2]
        assert all(not chk.visible for chk in app.sidebar._checkbox_map.values())  # kept, but not on screen
        assert app.sidebar.action_bar.panel.visible is False  # the hidden ticks are not acted on

        app.mode_switch.value = "Dashboard"
        assert app.sidebar.compared_experiment_ids == [exp1, exp2]

        app.mode_switch.value = "Compare"
        assert app.sidebar.compared_experiment_ids == [exp1, exp2]
        assert _ticked(app) == {exp1: True, exp2: True}
        assert all(chk.visible for chk in app.sidebar._checkbox_map.values())
        assert app.compare_view.selected_experiment_ids == [exp1, exp2]
        assert app.sidebar.action_bar.panel.visible is True
    finally:
        app.db.close()


def test_selection_survives_an_import(tmp_path: Path) -> None:
    app, exp1, _exp2 = _setup_app_with_experiments(tmp_path)
    try:
        app.mode_switch.value = "Compare"
        app.sidebar.toggle_comparison(exp1, True)
        f = _create_synthetic_mpt(tmp_path / "new_cell_C07.mpt", n_points=20, channel=7)
        res = app.import_service.import_files([f])
        app._on_import_finished(res)
        assert app.sidebar.compared_experiment_ids == [exp1]
        assert _ticked(app)[exp1] is True
        assert app.compare_view.selected_experiment_ids == [exp1]
    finally:
        app.db.close()


def test_selection_survives_a_restart(tmp_path: Path) -> None:
    app, exp1, exp2 = _setup_app_with_experiments(tmp_path)
    db_path = app.active_project_path
    app.mode_switch.value = "Compare"
    app.sidebar.toggle_comparison(exp2, True)
    app.sidebar.toggle_comparison(exp1, True)
    app.mode_switch.value = "Experiment"  # the restart happens away from Compare
    stored = json.loads(app.catalog.get_meta(COMPARE_SELECTION_META_KEY))
    assert stored == {"experiments": [exp2, exp1], "scans": [], "xps": []}
    app.db.close()

    app2 = KabalApp(initial_db_path=db_path)
    try:
        assert app2.sidebar.compared_experiment_ids == [exp2, exp1]  # same order
        app2.mode_switch.value = "Compare"
        assert app2.compare_view.selected_experiment_ids == [exp2, exp1]
        assert _ticked(app2) == {exp1: True, exp2: True}
    finally:
        app2.db.close()


def test_a_deleted_experiment_leaves_the_selection_silently(tmp_path: Path) -> None:
    app, exp1, exp2 = _setup_app_with_experiments(tmp_path)
    db_path = app.active_project_path
    app.mode_switch.value = "Compare"
    app.sidebar.toggle_comparison(exp1, True)
    app.sidebar.toggle_comparison(exp2, True)
    app.catalog.delete_experiment(exp1, confirm=True)
    app.sidebar.rebuild_tree()
    app._on_dataset_selection_changed(app.sidebar.selected_dataset_ids)
    assert app.sidebar.compared_experiment_ids == [exp2]
    assert app.compare_view.selected_experiment_ids == [exp2]
    app.db.close()

    app2 = KabalApp(initial_db_path=db_path)
    try:
        assert app2.sidebar.compared_experiment_ids == [exp2]
    finally:
        app2.db.close()


def test_a_stored_selection_naming_a_missing_experiment_is_dropped_on_open(tmp_path: Path) -> None:
    app, exp1, _exp2 = _setup_app_with_experiments(tmp_path)
    db_path = app.active_project_path
    app.catalog.set_meta(COMPARE_SELECTION_META_KEY, json.dumps({"experiments": ["GONE", exp1], "scans": ["NOPE"]}))
    app.db.close()
    app2 = KabalApp(initial_db_path=db_path)
    try:
        assert app2.sidebar.compared_experiment_ids == [exp1]
        assert app2.sidebar.compared_scan_ids == []
    finally:
        app2.db.close()


def test_restored_session_in_experiment_mode_keeps_the_selection(tmp_path: Path) -> None:
    """A project with no stored selection yet (before 10e) takes the last session's; Experiment mode no longer clears it."""
    app, _exp1, exp2 = _setup_app_with_experiments(tmp_path)
    try:
        app._compare_selection_from_project = False
        app._restore_session_state({"mode": "experiment", "compared_experiment_ids": [exp2, "GONE"]})
        assert app.mode_switch.value == "Experiment"
        assert app.sidebar.compared_experiment_ids == [exp2]
        assert app.sidebar.checkboxes_visible is False
    finally:
        app.db.close()
