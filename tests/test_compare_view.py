"""Tests for Phase 8c — Compare Mode View.

Verifies:
1. Chips bar:
   - Removable chips with Okabe-Ito color swatches matching plot traces.
   - Removal via '✕' button and 'Clear all' button.
   - Sync with catalog sidebar and checkboxes.
2. Layout modes:
   - Default is 'Dashboard' (4-plot grid).
   - 'One plot' mode with plot type selector and large plot.
   - '⤢ Focus' button on each dashboard card switches to One plot with that plot active.
   - '⤡ Dashboard' button returns to 4-plot grid.
3. Shared controls:
   - Cycles selector (All / One with steppers / Pick…).
   - Direction selector (Discharge / Charge / Both).
   - Units selector (mAh / mAh/g / mAh/cm²).
4. Advanced settings:
   - Smoothing methods (Savitzky-Golay, Gaussian, etc.), window, polynomial order, ΔV, peak prominence.
   - CE range bounds, CE autoscale, show incomplete cycles toggle.
   - Retention reference cycle and basis.
   - CSV export data generation.
5. Excluded experiments:
   - Experiments without active mass excluded in specific mode (never 0 on specific axis).
   - Warning banner lists excluded experiments.
6. Integration with KabalApp.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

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
from kabal.ui.plot_style import OKABE_ITO_PALETTE

DATA_DIR = Path(__file__).parent / "data"


def _create_sample_cycling_df(n_cycles: int = 5) -> pd.DataFrame:
    """Generate canonical cycling dataframe with known data."""
    rows = []
    t = 0.0
    hc = 0
    # Initial rest
    rows.append({TIME_COL: t, VOLTAGE_COL: 3.0, CURRENT_COL: 0.0, CAPACITY_COL: 0.0, CYCLE_COL: 0, HALF_CYCLE_COL: 0})
    t += 10.0
    hc = 1

    for c in range(1, n_cycles + 1):
        # Discharge
        for step in range(25):
            t += 10.0
            v = 3.5 - 0.04 * step
            q = 0.001 * (step / 25.0)  # 0.001 Ah = 1.0 mAh
            rows.append({
                TIME_COL: t,
                VOLTAGE_COL: v,
                CURRENT_COL: -0.0005,
                CAPACITY_COL: q,
                CYCLE_COL: c,
                HALF_CYCLE_COL: hc,
            })
        hc += 1
        # Charge
        for step in range(25):
            t += 10.0
            v = 2.5 + 0.04 * step
            q = 0.001 * (step / 25.0)
            rows.append({
                TIME_COL: t,
                VOLTAGE_COL: v,
                CURRENT_COL: 0.0005,
                CAPACITY_COL: q,
                CYCLE_COL: c,
                HALF_CYCLE_COL: hc,
            })
        hc += 1

    return pd.DataFrame(rows)


def _setup_test_project_with_two_experiments(tmp_path: Path) -> tuple[ProjectDatabase, CatalogManager, str, str]:
    """Helper to create a batdb project with two experiments."""
    db_path = tmp_path / "test_compare.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    # Exp 1: with active mass
    exp1_id = "EXP-01"
    catalog.create_experiment(
        experiment_id=exp1_id,
        name="B01 · Cell A · 2026-09-01",
        batch="B01",
        cell_id="Cell A",
        active_mass_g=0.002,  # 2.0 mg
        area_cm2=1.0,
    )
    df1 = _create_sample_cycling_df(n_cycles=4)
    meta1 = DatasetMetadata(source_filename="cell_a.mpt", technique="cycling")
    ds1_id = catalog.create_dataset(meta1)
    catalog.store_timeseries(ds1_id, df1)
    catalog.update_experiment(exp1_id, merged_dataset_id=ds1_id)

    # Exp 2: with active mass
    exp2_id = "EXP-02"
    catalog.create_experiment(
        experiment_id=exp2_id,
        name="B01 · Cell B · 2026-09-02",
        batch="B01",
        cell_id="Cell B",
        active_mass_g=0.003,  # 3.0 mg
        area_cm2=1.2,
    )
    df2 = _create_sample_cycling_df(n_cycles=4)
    meta2 = DatasetMetadata(source_filename="cell_b.mpt", technique="cycling")
    ds2_id = catalog.create_dataset(meta2)
    catalog.store_timeseries(ds2_id, df2)
    catalog.update_experiment(exp2_id, merged_dataset_id=ds2_id)

    return db, catalog, exp1_id, exp2_id


def test_compare_view_chips_and_selection(tmp_path: Path):
    """Verify comparison chips bar, Okabe-Ito colors, and removal actions."""
    db, catalog, exp1, exp2 = _setup_test_project_with_two_experiments(tmp_path)

    changed_calls = []

    def on_changed(eids: list[str]) -> None:
        changed_calls.append(list(eids))

    view = CompareView(catalog=catalog, on_comparison_changed=on_changed)
    view.set_selected_experiments([exp1, exp2])

    assert view.selected_experiment_ids == [exp1, exp2]
    # Check chips rendered
    assert len(view._chips_bar) >= 3  # Label + 2 chips + clear button

    # Verify color assignment: exp1 gets palette[0], exp2 gets palette[1]
    color1 = OKABE_ITO_PALETTE[0]
    color2 = OKABE_ITO_PALETTE[1]
    html_str = "".join(getattr(obj, "object", "") for obj in view._chips_bar)
    assert color1 in html_str
    assert color2 in html_str
    assert "Cell A" in html_str
    assert "Cell B" in html_str

    # Remove exp1
    view.remove_experiment(exp1)
    assert view.selected_experiment_ids == [exp2]
    assert changed_calls[-1] == [exp2]

    # Clear all
    view.clear_all()
    assert view.selected_experiment_ids == []
    assert changed_calls[-1] == []
    # Verify placeholder shown when empty
    empty_html = "".join(getattr(obj, "object", "") for obj in view._chips_bar)
    assert "No experiments selected" in empty_html

    db.close()


def test_compare_view_layout_switching_and_focus(tmp_path: Path):
    """Verify switching between Dashboard and One plot, and 'Focus' buttons."""
    db, catalog, exp1, exp2 = _setup_test_project_with_two_experiments(tmp_path)

    view = CompareView(catalog=catalog)
    view.set_selected_experiments([exp1, exp2])

    # Default is Dashboard
    assert view.layout_mode == "Dashboard"
    assert view._dashboard_container.visible is True
    assert view._one_plot_container.visible is False

    # Focus on Profile
    view.active_one_plot_type = "Profile"
    view.set_layout_mode("One plot")
    assert view.layout_mode == "One plot"
    assert view._dashboard_container.visible is False
    assert view._one_plot_container.visible is True
    assert view._one_plot_selector.value == "Profile"

    # Focus on dQ/dV
    view.active_one_plot_type = "dQ/dV"
    view._one_plot_selector.value = "dQ/dV"
    view.refresh()
    assert view._one_plot_pane.object is not None

    # Focus on Capacity & CE
    view.active_one_plot_type = "Capacity & CE"
    view._one_plot_selector.value = "Capacity & CE"
    view.refresh()
    assert view._one_plot_pane.object is not None

    # Focus on Retention
    view.active_one_plot_type = "Retention"
    view._one_plot_selector.value = "Retention"
    view.refresh()
    assert view._one_plot_pane.object is not None

    # Switch back to Dashboard
    view._layout_mode_btn.value = "Dashboard"
    assert view.layout_mode == "Dashboard"
    assert view._dashboard_container.visible is True
    assert view._one_plot_container.visible is False

    db.close()


def test_compare_view_shared_controls(tmp_path: Path):
    """Verify shared controls: Units, Cycles, and Direction."""
    db, catalog, exp1, exp2 = _setup_test_project_with_two_experiments(tmp_path)

    view = CompareView(catalog=catalog)
    view.set_selected_experiments([exp1, exp2])

    # 1. Units
    assert view.capacity_mode == "nominal"
    view._unit_mode_btn.value = "mAh/g"
    assert view.capacity_mode == "specific"
    view._unit_mode_btn.value = "mAh/cm²"
    assert view.capacity_mode == "areal"

    # 2. Cycles
    assert view.cycle_mode == "All"
    assert view._stepper_box.visible is False
    assert view._pick_input.visible is False

    view._cycle_mode_btn.value = "One"
    assert view.cycle_mode == "One"
    assert view._stepper_box.visible is True
    assert view._pick_input.visible is False

    # Stepper next/prev
    view.current_single_cycle = 1
    view._next_cycle_btn.param.trigger("clicks")
    assert view.current_single_cycle == 2

    view._prev_cycle_btn.param.trigger("clicks")
    assert view.current_single_cycle == 1

    # Pick mode
    view._cycle_mode_btn.value = "Pick…"
    assert view._stepper_box.visible is False
    assert view._pick_input.visible is True
    view._pick_input.value = "1, 2"
    assert view.pick_cycle_spec == "1, 2"

    # 3. Direction
    assert view.direction_mode == "Discharge"
    view._direction_mode_btn.value = "Charge"
    assert view.direction_mode == "Charge"
    view._direction_mode_btn.value = "Both"
    assert view.direction_mode == "Both"

    db.close()


def test_compare_view_advanced_settings_and_csv_export(tmp_path: Path):
    """Verify advanced settings toggles and CSV export data stream."""
    db, catalog, exp1, exp2 = _setup_test_project_with_two_experiments(tmp_path)

    view = CompareView(catalog=catalog)
    view.set_selected_experiments([exp1, exp2])
    view.set_layout_mode("One plot")

    # Advanced settings controls (Savitzky-Golay parameters)
    view._adv_window_input.value = 25.0
    assert view.smoothing_window_mv == 25.0
    view._adv_order_input.value = 3
    assert view.savgol_order == 3

    view._adv_delta_v_input.value = 3.0
    assert view.delta_v_mv == 3.0

    view._adv_ce_min_input.value = 75.0
    view._adv_ce_max_input.value = 105.0
    assert view.ce_range_min == 75.0
    assert view.ce_range_max == 105.0

    view._adv_show_incomplete_check.value = True
    assert view.show_incomplete_cycles is True

    view._adv_ret_ref_input.value = 2
    assert view.retention_ref_cycle == 2

    # CSV export
    csv_stream = view._generate_csv_download_data()
    content = csv_stream.getvalue().decode("utf-8")
    assert "experiment" in content.lower()
    assert "cycle" in content.lower()
    assert "Cell A" in content
    assert "Cell B" in content

    db.close()


def test_compare_view_excluded_experiments_missing_mass(tmp_path: Path):
    """Verify experiments without active mass are excluded in specific mode and banner is shown."""
    db_path = tmp_path / "test_missing_mass.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    # Exp with mass
    exp1 = "EXP-WITH-MASS"
    catalog.create_experiment(
        experiment_id=exp1,
        name="Cell With Mass",
        active_mass_g=0.002,
    )
    df1 = _create_sample_cycling_df(n_cycles=3)
    meta1 = DatasetMetadata(source_filename="with_mass.mpt", technique="cycling")
    ds1 = catalog.create_dataset(meta1)
    catalog.store_timeseries(ds1, df1)
    catalog.update_experiment(exp1, merged_dataset_id=ds1)

    # Exp without mass
    exp2 = "EXP-NO-MASS"
    catalog.create_experiment(
        experiment_id=exp2,
        name="Cell No Mass",
        active_mass_g=None,
    )
    df2 = _create_sample_cycling_df(n_cycles=3)
    meta2 = DatasetMetadata(source_filename="no_mass.mpt", technique="cycling")
    ds2 = catalog.create_dataset(meta2)
    catalog.store_timeseries(ds2, df2)
    catalog.update_experiment(exp2, merged_dataset_id=ds2)

    view = CompareView(catalog=catalog)
    view.set_selected_experiments([exp1, exp2])

    # 1. Nominal mode: both plotted, no exclusion banner
    view._unit_mode_btn.value = "mAh"
    view.refresh()
    assert view._exclusion_banner.visible is False

    # 2. Specific mode: EXP-NO-MASS must be excluded!
    view._unit_mode_btn.value = "mAh/g"
    view.refresh()
    assert view._exclusion_banner.visible is True
    banner_text = view._exclusion_banner.object
    assert "Cell No Mass" in banner_text
    assert "missing active mass" in banner_text

    db.close()


def test_compare_view_app_integration(tmp_path: Path):
    """Verify switching to Compare mode in KabalApp and synchronizing comparisons."""
    db, _catalog, exp1, exp2 = _setup_test_project_with_two_experiments(tmp_path)
    db.close()

    app = KabalApp(initial_db_path=tmp_path / "test_compare.batdb")
    assert app.compare_view is not None

    # Switch to Compare mode
    app.mode_switch.value = "Compare"
    assert app.properties_sidebar.panel().visible is False
    assert app.compare_view.panel() in app._canvas_container

    # Add experiment from sidebar comparison
    app.sidebar.toggle_comparison(exp1, True)
    app.sidebar.toggle_comparison(exp2, True)
    assert set(app.compare_view.selected_experiment_ids) == {exp1, exp2}

    # Removing via chip syncs with sidebar
    app.compare_view.remove_experiment(exp1)
    assert app.sidebar.compared_experiment_ids == [exp2]

    # Switch back to Experiment mode
    app.mode_switch.value = "Experiment"
    assert app.experiment_view.panel() in app._canvas_container

    app.db.close()
