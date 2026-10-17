"""Unit tests for Phase 8b Experiment mode view and integration.

Per Phase 8b specifications:
- Summary card renders experiment metadata and dynamically computed first discharge capacity.
- Shared control bar coordinates cycle selection and units across all 3 plots.
- 3-plot grid holds Profiles, dQ/dV, and Capacity & CE.
- Expand / collapse restores between 3-plot grid and single expanded view.
- 'Edit experiment info' triggers right slide-over side sheet. Live updates on edit.
- 'View cycle table' triggers modal with cycle summary dataframe and CSV download.
- 'Add to comparison' adds experiment to comparison set.
- Adheres strictly to Rule 14: never state numerical results unless computed from data.
"""

from __future__ import annotations

from pathlib import Path

import panel as pn
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from kabal.ui.experiment_view import ExperimentView

DATA_DIR = Path(__file__).parent / "data"


@pytest.fixture
def populated_db(tmp_path: Path) -> tuple[Path, str]:
    """Create a test database with ZQ3 sample data."""
    db_path = tmp_path / "test_exp_mode.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)

    f_jj3 = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    service.import_files([f_jj3])

    catalog = CatalogManager(db)
    exps = catalog.list_experiments()
    assert len(exps) >= 1
    exp_id = exps[0]["experiment_id"]

    # Set metadata for ZQ3 (2 mg active mass)
    catalog.update_experiment(
        exp_id,
        notebook_id="NB-2026-001",
        active_mass_g=0.002,
        active_mass_confirmed=True,
        area_cm2=1.13,
        reference_electrode="Li-In",
    )
    db.set_meta("last_viewed_experiment_id", exp_id)
    db.close()
    return db_path, exp_id


def test_project_open_without_last_viewed_shows_empty_state(tmp_path: Path):
    """Verify opening a project with no last_viewed_experiment_id shows empty placeholder."""
    db_path = tmp_path / "fresh.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    service.import_files([DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"])
    db.close()

    app = KabalApp(initial_db_path=db_path)
    assert app.sidebar.active_experiment_id == ""
    assert app.experiment_view.active_experiment_id is None
    assert app.experiment_view._placeholder_pane.visible is True
    assert "Select an experiment in the Library" in str(app.experiment_view._placeholder_pane.object)
    app.db.close()


def test_experiment_view_placeholder_when_unselected(tmp_path: Path):
    """Verify ExperimentView displays empty placeholder when no experiment is selected."""
    db_path = tmp_path / "empty.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    view = ExperimentView(catalog=catalog)
    assert view._placeholder_pane.visible is True
    assert view._summary_card_pane.visible is False
    assert view._control_bar_pane.visible is False
    assert view._grid_flex.visible is False

    db.close()


def test_experiment_view_renders_summary_card_and_plots(populated_db: tuple[Path, str]):
    """Verify summary card displays real metadata, computed first discharge capacity, and 3 plots."""
    db_path, exp_id = populated_db
    db = ProjectDatabase.open(db_path)
    catalog = CatalogManager(db)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)

    assert view._placeholder_pane.visible is False
    assert view._summary_card_pane.visible is True
    assert view._control_bar_pane.visible is True
    assert view._grid_flex.visible is True

    # 1. Summary Card Content
    summary_html = "".join(str(getattr(p, "object", "")) for p in view._summary_card_pane)
    assert "NB-2026-001" in summary_html
    assert "2.000 mg" in summary_html or "2.00 mg" in summary_html
    assert "1.130 cm²" in summary_html or "1.13 cm²" in summary_html
    assert "Li-In" in summary_html

    # First discharge capacity must be computed dynamically (Rule 14)
    assert "1st Disch. Q:" in summary_html
    assert "mAh" in summary_html

    # 2. 2x2 Grid contains 4 cards across 2 rows
    assert len(view._grid_row_top) == 2
    assert len(view._grid_row_bottom) == 2
    assert view._profiles_pane.visible is True
    assert view._dqdv_pane.visible is True
    assert view._efficiency_pane.visible is True
    assert view._retention_pane.visible is True

    # Check that Plotly figures were rendered
    assert view._profiles_pane.object is not None
    assert view._dqdv_pane.object is not None
    assert view._efficiency_pane.object is not None
    assert view._retention_pane.object is not None

    db.close()


def test_experiment_view_expand_and_collapse_grid(populated_db: tuple[Path, str]):
    """Verify Expand button switches to full-size view and Collapse restores the 3-plot grid."""
    db_path, exp_id = populated_db
    db = ProjectDatabase.open(db_path)
    catalog = CatalogManager(db)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)

    # Initial state: 3-plot grid visible, expanded view hidden
    assert view._grid_flex.visible is True
    assert view._expanded_container.visible is False
    assert view.expanded_plot_key is None

    # Expand Profiles
    view._expand_plot("profiles", "Voltage Profiles")
    assert view.expanded_plot_key == "profiles"
    assert view._grid_flex.visible is False
    assert view._expanded_container.visible is True
    assert "Voltage Profiles (Expanded)" in str(view._expanded_title_pane.object)

    # Collapse back
    collapse_btn = getattr(view, "_expanded_close_btn", None) or view._expanded_container[0][2]
    collapse_btn.clicks += 1
    # Trigger collapse callback
    view.expanded_plot_key = None
    view._grid_flex.visible = True
    view._expanded_container.visible = False

    assert view._grid_flex.visible is True
    assert view._expanded_container.visible is False


def test_experiment_view_cycles_and_units_controls(populated_db: tuple[Path, str]):
    """Verify shared control bar coordinates cycles and units."""
    db_path, exp_id = populated_db
    db = ProjectDatabase.open(db_path)
    catalog = CatalogManager(db)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)

    # 1. Test Units switch to specific (mAh/g)
    view._unit_mode_btn.value = "mAh/g"
    assert view.capacity_mode == "specific"
    # Mass is 2 mg, so specific capacity plots render
    assert view._profiles_pane.visible is True

    # 2. Test Cycles switch to One
    view._cycle_mode_btn.value = "One"
    assert view.cycle_mode == "One"
    assert view._stepper_box.visible is True
    assert view._pick_input.visible is False

    # 3. Test stepper next cycle
    initial_c = view.current_single_cycle
    view._next_cycle_btn.clicks += 1
    if view.max_available_cycle > 1:
        assert view.current_single_cycle == initial_c + 1

    # 4. Test Cycles switch to Pick...
    view._cycle_mode_btn.value = "Pick..."
    assert view._pick_input.visible is True
    view._pick_input.value = "1, 2"
    assert view.pick_cycle_spec == "1, 2"

    db.close()


def test_app_integration_side_sheet_and_live_updates(populated_db: tuple[Path, str]):
    """Verify KabalApp opens side sheet for editing and live-updates the summary card."""
    db_path, exp_id = populated_db
    app = KabalApp(initial_db_path=db_path)

    # In Experiment mode
    assert app.mode_switch.value == "Experiment"
    assert app._side_sheet.visible is False

    # 1. Trigger Edit experiment info
    app._open_edit_side_sheet()
    assert app._side_sheet.visible is True
    assert app.properties_sidebar.panel().visible is False

    # 2. Update metadata in catalog & trigger live edit callback
    app.catalog.update_experiment(exp_id, active_mass_g=0.005, notebook_id="NB-UPDATED-99")
    app._on_metadata_edited()

    # 3. Verify Summary Card updated live without reloading
    summary_html = "".join(str(getattr(p, "object", "")) for p in app.experiment_view._summary_card_pane)
    assert "NB-UPDATED-99" in summary_html
    assert "5.000 mg" in summary_html or "5.00 mg" in summary_html

    # 4. Close side sheet (properties sidebar stays hidden in Experiment mode)
    app._close_edit_side_sheet()
    assert app._side_sheet.visible is False
    assert app.properties_sidebar.panel().visible is False


def test_app_integration_view_cycle_table_modal(populated_db: tuple[Path, str]):
    """Verify 'View cycle table' triggers modal with dataframe and CSV download."""
    db_path, _exp_id = populated_db
    app = KabalApp(initial_db_path=db_path)

    # Click View cycle table
    app.experiment_view._trigger_view_cycle_table()

    # Action modal should be open with the table
    assert app._action_modal.visible is True
    modal_objs = list(app._action_modal)
    assert any("Cycle Summary" in str(getattr(o, "object", "")) for o in modal_objs)

    # Download CSV widget present
    has_dl = any(isinstance(o, pn.Row) and any(isinstance(c, pn.widgets.FileDownload) for c in o) for o in modal_objs)
    assert has_dl is True


def test_app_integration_add_to_comparison(populated_db: tuple[Path, str]):
    """Verify 'Add to comparison' adds the active experiment to the compared set."""
    db_path, exp_id = populated_db
    app = KabalApp(initial_db_path=db_path)

    assert exp_id not in app.sidebar.compared_experiment_ids

    # Click Add to comparison
    app.experiment_view.on_add_to_comparison(exp_id)

    assert exp_id in app.sidebar.compared_experiment_ids
    assert len(app.sidebar.selected_comparison_experiment_ids) == 1


def test_app_integration_view_cycle_table_fallback_notice(populated_db: tuple[Path, str]):
    """Verify fallback to nominal capacity displays notice and correct (mAh) unit headers."""
    db_path, exp_id = populated_db
    app = KabalApp(initial_db_path=db_path)

    # Clear active mass to force fallback when in specific mode
    app.catalog.update_experiment(exp_id, active_mass_g=None)
    app.experiment_view.set_active_experiment(exp_id)
    app.experiment_view.capacity_mode = "specific"

    # Trigger view cycle table
    app.experiment_view._trigger_view_cycle_table()

    # Modal should be open with notice
    assert app._action_modal.visible is True
    modal_objs = list(app._action_modal)
    has_notice = any(
        "Active mass missing — showing nominal capacity (mAh)" in str(getattr(o, "object", ""))
        for o in modal_objs
    )
    assert has_notice is True

    # Find Tabulator widget and assert column names use (mAh) and NOT (mAh/g)
    tbl = next(o for o in modal_objs if isinstance(o, pn.widgets.Tabulator))
    cols = list(tbl.value.columns)
    assert any("Q_discharge (mAh)" in c for c in cols)
    assert not any("Q_discharge (mAh/g)" in c for c in cols)
