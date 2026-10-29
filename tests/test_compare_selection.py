"""Tests for Phase 8g.5 — Compare selection cleanup.

Verifies:
1. "+ Add" button removed from Compare "Comparing:" strip.
2. Single source of truth for compare selection:
   - chip ✕ unchecks Library checkbox and vice versa.
   - Active experiment inspected in editor/library does NOT leak into CompareView chips if unchecked.
3. Library checkboxes visible only in Compare mode.
   - Leaving Compare to Experiment clears compare selection in state and visually.
   - Returning to Compare leaves selection empty (no auto-fill).
4. "Add to comparison" from Experiment switches to Compare with exactly that experiment checked.
5. "One plot | Dashboard" toggle fitting inside container width.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import panel as pn

from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.app import KabalApp
from kabal.ui.compare_view import CompareView


def _create_sample_df() -> pd.DataFrame:
    rows = []
    t = 0.0
    for c in range(1, 3):
        for step in range(5):
            t += 10.0
            rows.append(
                {
                    TIME_COL: t,
                    VOLTAGE_COL: 3.5 - 0.1 * step,
                    CURRENT_COL: -0.001,
                    CAPACITY_COL: 0.001 * (step / 5.0),
                    CYCLE_COL: c,
                    HALF_CYCLE_COL: (c - 1) * 2 + 1,
                }
            )
    return pd.DataFrame(rows)


def _setup_app_with_experiments(tmp_path: Path) -> tuple[KabalApp, str, str]:
    db_path = tmp_path / "test_selection.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    exp1_id = "EXP-01"
    catalog.create_experiment(
        experiment_id=exp1_id,
        name="B23 · T01",
        batch="B23",
        cell_id="T01",
        active_mass_g=0.002,
    )
    df1 = _create_sample_df()
    meta1 = DatasetMetadata(source_filename="r01.mpt", technique="cycling")
    ds1_id = catalog.create_dataset(meta1)
    catalog.store_timeseries(ds1_id, df1)
    catalog.update_experiment(exp1_id, merged_dataset_id=ds1_id)

    exp2_id = "EXP-02"
    catalog.create_experiment(
        experiment_id=exp2_id,
        name="B23 · T02",
        batch="B23",
        cell_id="T02",
        active_mass_g=0.002,
    )
    df2 = _create_sample_df()
    meta2 = DatasetMetadata(source_filename="r02.mpt", technique="cycling")
    ds2_id = catalog.create_dataset(meta2)
    catalog.store_timeseries(ds2_id, df2)
    catalog.update_experiment(exp2_id, merged_dataset_id=ds2_id)

    app = KabalApp(initial_db_path=db_path)
    return app, exp1_id, exp2_id


def test_no_add_button_in_compare_chips_strip(tmp_path: Path):
    """Verify '+ Add' button is removed from Comparing strip whether empty or populated."""
    db_path = tmp_path / "test_no_add.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    view = CompareView(catalog=catalog)

    # Empty state: placeholder only, no + Add button
    empty_buttons = [obj for obj in view._chips_bar if isinstance(obj, pn.widgets.Button)]
    assert len(empty_buttons) == 0, f"Expected 0 buttons when empty, got: {empty_buttons}"

    # Populated state
    exp_id = "EXP-01"
    catalog.create_experiment(experiment_id=exp_id, name="Cell 1", batch="B1", cell_id="C1")
    view.set_selected_experiments([exp_id])

    # No button with name "+ Add"
    all_buttons = [obj for obj in view._chips_bar.select() if isinstance(obj, pn.widgets.Button)]
    add_buttons = [btn for btn in all_buttons if "+ Add" in str(getattr(btn, "name", ""))]
    assert len(add_buttons) == 0, f"Found unexpected '+ Add' button: {add_buttons}"
    db.close()


def test_checkboxes_visible_only_in_compare_and_cleared_on_leave(tmp_path: Path):
    """Verify checkboxes are visible only in Compare and leaving to Experiment clears selection."""
    app, exp1, exp2 = _setup_app_with_experiments(tmp_path)

    # 1. Startup in Experiment mode: checkboxes must be hidden
    assert app.mode_switch.value == "Experiment"
    assert app.sidebar.checkboxes_visible is False
    assert len(app.sidebar._checkbox_map) >= 2
    for chk in app.sidebar._checkbox_map.values():
        assert chk.visible is False
        assert chk.value is False

    # 2. Switch to Compare mode: checkboxes become visible, selection initially empty
    app.mode_switch.value = "Compare"
    assert app.sidebar.checkboxes_visible is True
    for chk in app.sidebar._checkbox_map.values():
        assert chk.visible is True
        assert chk.value is False
    assert app.sidebar.compared_experiment_ids == []
    assert app.compare_view.selected_experiment_ids == []

    # 3. Check 2 experiments
    app.sidebar.toggle_comparison(exp1, True)
    app.sidebar.toggle_comparison(exp2, True)
    assert app.sidebar.compared_experiment_ids == [exp1, exp2]
    assert app.compare_view.selected_experiment_ids == [exp1, exp2]
    assert app.sidebar._checkbox_map[exp1].value is True
    assert app.sidebar._checkbox_map[exp2].value is True

    # 4. Leaving Compare (switch to Experiment):
    # clears compare selection in state AND visually (no checked boxes, no chips)
    app.mode_switch.value = "Experiment"
    assert app.sidebar.checkboxes_visible is False
    for chk in app.sidebar._checkbox_map.values():
        assert chk.visible is False
        assert chk.value is False
    assert app.sidebar.compared_experiment_ids == []
    assert app.compare_view.selected_experiment_ids == []

    # 5. Return to Compare: empty selection, no auto-fill
    app.mode_switch.value = "Compare"
    assert app.sidebar.checkboxes_visible is True
    for chk in app.sidebar._checkbox_map.values():
        assert chk.visible is True
        assert chk.value is False
    assert app.sidebar.compared_experiment_ids == []
    assert app.compare_view.selected_experiment_ids == []

    app.db.close()


def test_single_source_of_truth_chip_x_unchecks_checkbox(tmp_path: Path):
    """Verify chip ✕ unchecks library checkbox and vice versa."""
    app, exp1, exp2 = _setup_app_with_experiments(tmp_path)

    app.mode_switch.value = "Compare"
    app.sidebar.toggle_comparison(exp1, True)
    app.sidebar.toggle_comparison(exp2, True)

    assert app.sidebar.compared_experiment_ids == [exp1, exp2]
    assert app.sidebar._checkbox_map[exp1].value is True
    assert app.sidebar._checkbox_map[exp2].value is True
    assert app.compare_view.selected_experiment_ids == [exp1, exp2]

    # Remove exp1 via chip removal action
    app.compare_view.remove_experiment(exp1)

    assert app.compare_view.selected_experiment_ids == [exp2]
    assert app.sidebar.compared_experiment_ids == [exp2]
    assert app.sidebar._checkbox_map[exp1].value is False
    assert app.sidebar._checkbox_map[exp2].value is True

    # Uncheck exp2 via library checkbox
    app.sidebar.toggle_comparison(exp2, False)

    assert app.sidebar.compared_experiment_ids == []
    assert app.sidebar._checkbox_map[exp2].value is False
    assert app.compare_view.selected_experiment_ids == []

    app.db.close()


def test_active_experiment_does_not_leak_into_compare_chips(tmp_path: Path):
    """Verify bug fix: inspected active experiment does not show as chip if unchecked."""
    app, _exp1, exp2 = _setup_app_with_experiments(tmp_path)

    # In Experiment view, exp2 (B23 · T02) is clicked/inspected
    app.sidebar.set_active_experiment(exp2)
    app._on_item_inspected(exp2, "experiment")
    assert app.sidebar.active_experiment_id == exp2
    assert app.editor.selected_id == exp2

    # Switch to Compare mode
    app.mode_switch.value = "Compare"

    # Selection must remain empty — exp2 must NOT appear as chip since checkbox is unchecked
    assert app.sidebar.compared_experiment_ids == []
    assert app.compare_view.selected_experiment_ids == []
    assert app.sidebar._checkbox_map[exp2].value is False

    app.db.close()


def test_add_to_comparison_from_experiment_switches_mode_with_exact_selection(tmp_path: Path):
    """Verify 'Add to comparison' switches to Compare with exactly that experiment checked."""
    app, exp1, exp2 = _setup_app_with_experiments(tmp_path)

    # In Experiment view, exp1 is inspected
    app.sidebar.set_active_experiment(exp1)
    app._on_item_inspected(exp1, "experiment")

    # Trigger Add to comparison
    app.experiment_view.on_add_to_comparison(exp1)

    # Mode must be switched to Compare
    assert app.mode_switch.value == "Compare"
    assert app.sidebar.checkboxes_visible is True

    # Exactly exp1 is checked
    assert app.sidebar.compared_experiment_ids == [exp1]
    assert app.sidebar._checkbox_map[exp1].value is True
    assert app.sidebar._checkbox_map[exp2].value is False
    assert app.compare_view.selected_experiment_ids == [exp1]

    app.db.close()


def test_compare_controls_card_is_a_fixed_width_side_panel(tmp_path: Path):
    """The controls card is the side panel of the Compare view: 300 px wide, it does not shrink (the layout toggle it once had to fit is gone)."""
    db_path = tmp_path / "test_fit.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    view = CompareView(catalog=catalog)

    card_styles = view._controls_card.styles or {}
    assert card_styles.get("width") == "300px" and card_styles.get("flex") == "0 0 300px", card_styles
    db.close()
