"""UI, styling, properties sidebar synchronization, and table tests for dQ/dV view.

Per PRD Section 9.2 and Phase 6 Specifications:
1. Requirements banner: BLOCKED without mass/area, READY when present.
2. Figure styling: Vector go.Scatter traces, mirrored full-box axes, raw overlay, peak markers.
3. Properties sidebar controls: grid step ΔV, smoothing window in mV, Savitzky-Golay order,
   raw overlay toggle, discharge sign convention, IR jump trim, peak prominence.
4. Peak tracking table: Experiment, Cycle, Direction, Voltage (V), Peak Height.
5. Voltage resolution estimation hint and fine-grid staircase warning.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.analysis.dqdv import DQDVPeak, DQDVTraceData
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.dqdv_view import DQDVView
from kabal.ui.plot_style import build_dqdv_figure
from kabal.ui.properties_sidebar import PropertiesSidebar

DATA_DIR = Path(__file__).parent / "data"


def _make_dummy_dqdv_traces(exp_id: str = "EXP-0001", n_cycles: int = 2) -> list[DQDVTraceData]:
    traces = []
    v_grid = np.linspace(2.5, 4.2, 50)
    for c in range(1, n_cycles + 1):
        # Charge trace
        dq_chg = 1.0 + 5.0 * np.exp(-((v_grid - 3.4) ** 2) / 0.02)
        traces.append(
            DQDVTraceData(
                experiment_id=exp_id,
                display_name=f"Cell {exp_id}",
                cycle=c,
                half_cycle=2 * c,
                direction="charge",
                voltage_V=v_grid,
                dq_dv=dq_chg,
                dq_dv_raw=dq_chg + np.random.default_rng(c).normal(0, 0.05, len(v_grid)),
                unit_str="mAh/V",
                mode="nominal",
                delta_V=0.001,
                smoothing_window_mV=10.0,
                effective_window_points=11,
                peaks=[DQDVPeak(voltage_V=3.4, height=6.0, prominence=4.0, index=25)],
            )
        )
        # Discharge trace (negative)
        dq_dis = -(1.0 + 4.5 * np.exp(-((v_grid - 3.3) ** 2) / 0.02))
        traces.append(
            DQDVTraceData(
                experiment_id=exp_id,
                display_name=f"Cell {exp_id}",
                cycle=c,
                half_cycle=2 * c - 1,
                direction="discharge",
                voltage_V=v_grid,
                dq_dv=dq_dis,
                dq_dv_raw=dq_dis + np.random.default_rng(c + 10).normal(0, 0.05, len(v_grid)),
                unit_str="mAh/V",
                mode="nominal",
                delta_V=0.001,
                smoothing_window_mV=10.0,
                effective_window_points=11,
                peaks=[DQDVPeak(voltage_V=3.3, height=-5.5, prominence=3.5, index=20)],
            )
        )
    return traces


def test_build_dqdv_figure_vector_and_markers():
    """Verify dQ/dV figure uses go.Scatter (vector), raw overlay traces, and peak diamond markers for single cycle."""
    traces = _make_dummy_dqdv_traces("EXP-0001", n_cycles=1)
    fig = build_dqdv_figure(
        traces,
        is_single_exp=True,
        show_raw_overlay=True,
        show_peaks=True,
        discharge_negative=True,
    )

    # 1. All traces are go.Scatter (strictly vector)
    assert all(t.type == "scatter" for t in fig.data)

    # 2. Raw overlay traces are present with light grey styling (#cbd5e1)
    raw_traces = [t for t in fig.data if getattr(t, "line", None) and t.line.color == "#cbd5e1"]
    assert len(raw_traces) == len(traces)

    # 3. Peak diamond markers are present
    peak_traces = [
        t
        for t in fig.data
        if getattr(t, "mode", None) == "markers" and getattr(t, "marker", None) and t.marker.symbol == "diamond"
    ]
    assert len(peak_traces) == len(traces)

    # 4. Y-axis label reflects nominal mode
    assert "dQ/dV (mAh/V)" in fig.layout.yaxis.title.text

    # 5. Full mirrored box axes per publication style
    assert fig.layout.xaxis.mirror is True
    assert fig.layout.yaxis.mirror is True


def test_properties_sidebar_dqdv_controls_synchronization():
    """Verify properties sidebar dQ/dV widgets sync with DQDVView correctly."""
    sidebar = PropertiesSidebar(catalog=None)
    view = DQDVView(catalog=None)
    sidebar.set_dqdv_view(view)
    sidebar.set_active_tab("dQ/dV")

    # 1. Grid step delta_V
    sidebar._dqdv_delta_v_input.value = 2.0  # 2.0 mV
    assert view.delta_V_V == pytest.approx(0.002)

    # 2. Smoothing window in mV and effective window display
    sidebar._dqdv_window_input.value = 14.0  # 14 mV / 2 mV = 7 points
    assert view.smoothing_window_mV == pytest.approx(14.0)
    assert "7 points" in sidebar._dqdv_effective_window_pane.object

    # 3. Savitzky-Golay order
    sidebar._dqdv_order_input.value = 2
    assert view.savgol_order == 2

    # 4. Raw overlay check
    sidebar._dqdv_raw_overlay_check.value = True
    assert view.show_raw_overlay is True

    # 5. Discharge sign select
    sidebar._dqdv_discharge_sign_select.value = "Absolute values"
    assert view.discharge_negative is False

    # 6. Peak tracking check & prominence
    sidebar._dqdv_track_peaks_check.value = True
    assert view.show_peaks is True
    sidebar._dqdv_peak_prominence_input.value = 0.5
    assert view.peak_prominence == pytest.approx(0.5)

    # 7. IR trim check
    sidebar._dqdv_trim_ir_check.value = False
    assert view.trim_ir is False


def test_dqdv_resolution_hint_and_warning():
    """Verify voltage resolution suggestion and warning when delta V is too fine."""
    sidebar = PropertiesSidebar(catalog=None)
    view = DQDVView(catalog=None)
    sidebar.set_dqdv_view(view)
    sidebar.set_active_tab("dQ/dV")

    # Simulate detected resolution: 5.0 mV (0.005 V)
    sidebar.update_dqdv_resolution_hint(0.005)
    assert "5.00 mV" in sidebar._dqdv_resolution_hint_pane.object
    assert "suggested" in sidebar._dqdv_resolution_hint_pane.object

    # Choose fine grid step: 0.5 mV (< 0.2 * 5.0 = 1.0 mV) -> triggers warning
    sidebar._dqdv_delta_v_input.value = 0.5
    assert "staircase artifacts" in sidebar._dqdv_resolution_hint_pane.object


def test_dqdv_view_with_imported_data_nominal_specific_areal(tmp_path: Path):
    """Integration test: Import sample data, verify requirements, and test nominal/specific/areal modes."""
    db_file = tmp_path / "dqdv_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    ses_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    service.import_files([ses_file])

    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp_id = exps[0]["experiment_id"]

    view = DQDVView(catalog=catalog)
    view.set_comparison_experiments([exp_id])

    # 1. Nominal mode displays without requiring mass or area
    view.set_controls(capacity_mode="nominal")
    assert view.banner.current_check.status in ("READY", "WARNING", "INFO")
    assert view._plot_pane.visible is True
    assert view._plot_pane.object is not None

    # Peak table should be populated
    assert view._peaks_card.visible is True
    assert len(view._peaks_table_pane) > 0

    # 2. Clear mass and area from the experiment
    catalog.update_experiment(
        exp_id,
        active_mass_g=None,
        active_mass_confirmed=False,
        area_cm2=None,
        area_confirmed=False,
    )

    # Specific mode is BLOCKED
    view.set_controls(capacity_mode="specific")
    assert view.banner.current_check.status == "BLOCKED"
    assert "Active mass not found" in view.banner.current_check.message
    assert view._plot_pane.visible is False
    assert view._peaks_card.visible is False

    # Areal mode is BLOCKED
    view.set_controls(capacity_mode="areal")
    assert view.banner.current_check.status == "BLOCKED"
    assert "Electrode area unknown" in view.banner.current_check.message
    assert view._plot_pane.visible is False

    # 3. Set mass and area on the experiment
    catalog.update_experiment(
        exp_id,
        active_mass_g=0.00576,
        active_mass_confirmed=True,
        area_cm2=0.785,
        area_confirmed=True,
    )

    # Specific mode is now READY and renders with specific units
    view.set_controls(capacity_mode="specific")
    assert view.banner.current_check.status == "READY"
    assert view._plot_pane.visible is True
    fig_spec = view._plot_pane.object
    assert "dQ/dV (mAh·g⁻¹·V⁻¹)" in fig_spec.layout.yaxis.title.text

    # Areal mode is now READY and renders with areal units
    view.set_controls(capacity_mode="areal")
    assert view.banner.current_check.status == "READY"
    assert view._plot_pane.visible is True
    fig_areal = view._plot_pane.object
    assert "dQ/dV (mAh·cm⁻²·V⁻¹)" in fig_areal.layout.yaxis.title.text

    db.close()


def test_dqdv_cycle_tool_filtering(tmp_path: Path):
    """Verify cycle tool selects single cycles and custom cycle ranges in DQDVView."""
    db_file = tmp_path / "dqdv_cycle_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    jj3_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    service.import_files([jj3_file])

    exps = catalog.list_experiments()
    exp_id = exps[0]["experiment_id"]

    view = DQDVView(catalog=catalog)
    view.set_comparison_experiments([exp_id])

    # Select single cycle 2
    view.set_controls(cycle_spec="2")
    fig = view._plot_pane.object
    line_traces = [
        t
        for t in fig.data
        if getattr(t, "mode", None) == "lines" and getattr(t, "customdata", None) is not None and len(t.customdata) > 0
    ]
    plotted_cycles = {int(t.customdata[0][1]) for t in line_traces}
    assert plotted_cycles == {2}

    # Only charge steps
    view.set_controls(cycle_spec="all", step_types=("charge",))
    fig_chg = view._plot_pane.object
    line_traces_chg = [
        t
        for t in fig_chg.data
        if getattr(t, "mode", None) == "lines" and getattr(t, "customdata", None) is not None and len(t.customdata) > 0
    ]
    plotted_dirs = {t.customdata[0][2] for t in line_traces_chg}
    assert plotted_dirs == {"charge"}

    db.close()
