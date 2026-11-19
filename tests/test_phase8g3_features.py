"""Unit tests for Phase 8g.3 features:
a) Axis autorange with Plotly uirevision (cycle 0 starts ~1.6V -> cycle 7 starts ~2.36V).
b) Warnings out of plot cards:
   - Header AMBER unconfirmed values with single-click Confirm button.
   - SAME-SIZE placeholder for missing mass ("Needs active mass" + "Add mass").
   - Compare mode summary line ("2 experiments use unconfirmed mass") outside cards.
   - Plot cards never contain banners.
c) Warning label uses render-time experiment label (tested in test_requirements.py and here).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.dqdv import (
    DQDVPeak,
    DQDVTraceData,
    compute_dqdv_half_cycle,
)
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
from kabal.ui.compare_view import CompareView
from kabal.ui.experiment_view import ExperimentView
from kabal.ui.plot_style import build_dqdv_figure


def _make_autorange_synthetic_df() -> pd.DataFrame:
    """Generate cycling dataframe with cycle 0 starting at ~1.6 V and cycle 7 starting at ~2.36 V."""
    rows = []
    t = 0.0

    # Cycle 0: starting at 1.60 V (max voltage 1.60 V)
    for step in range(10):
        t += 1.0
        rows.append(
            {
                TIME_COL: t,
                VOLTAGE_COL: 1.60 - 0.01 * step,
                CURRENT_COL: -0.001,
                CAPACITY_COL: 0.0001 * step,
                CYCLE_COL: 0,
                HALF_CYCLE_COL: 1,
            }
        )

    # Cycles 1 to 6
    for c in range(1, 7):
        for step in range(5):
            t += 1.0
            rows.append(
                {
                    TIME_COL: t,
                    VOLTAGE_COL: 1.8 + 0.05 * step,
                    CURRENT_COL: -0.001,
                    CAPACITY_COL: 0.0001 * step,
                    CYCLE_COL: c,
                    HALF_CYCLE_COL: c + 1,
                }
            )

    # Cycle 7: starts at 2.36 V (max voltage 2.36 V)
    for step in range(10):
        t += 1.0
        rows.append(
            {
                TIME_COL: t,
                VOLTAGE_COL: 2.36 - 0.02 * step,
                CURRENT_COL: -0.001,
                CAPACITY_COL: 0.0002 * step,
                CYCLE_COL: 7,
                HALF_CYCLE_COL: 8,
            }
        )

    return pd.DataFrame(rows)


def test_axis_autorange_cycle0_to_cycle7_and_uirevision_keying(tmp_path: Path):
    """Test (a): Axis autorange whenever experiment, cycles, direction or units change.

    Test specification:
    cycle 0 (starts ~1.6 V) -> cycle 7 (starts ~2.36 V): y-axis max must update.
    Preserve a manual zoom only while the data selection is unchanged (Plotly uirevision).
    """
    db_path = tmp_path / "test_autorange.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    exp_id = "EXP-AUTORANGE-01"
    catalog.create_experiment(
        experiment_id=exp_id,
        name="Autorange Cell",
        active_mass_g=0.002,
        active_mass_confirmed=True,
    )
    df = _make_autorange_synthetic_df()
    meta = DatasetMetadata(source_filename="synthetic_autorange.mpt", technique="cycling")
    ds_id = catalog.create_dataset(meta)
    catalog.store_timeseries(ds_id, df)
    catalog.update_experiment(exp_id, merged_dataset_id=ds_id)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)

    # 1. Select Cycle 0 (starts at 1.60 V)
    view.cycle_mode = "One"
    view.current_single_cycle = 0
    view._rerender_active_plots()

    fig_c0 = view._profiles_pane.object
    assert fig_c0 is not None
    uirev_c0 = fig_c0.layout.uirevision
    assert uirev_c0 is not None
    assert f"{exp_id}|One:0:|Both|nominal" in uirev_c0

    # Max y in trace for cycle 0 should be 1.60 V
    valid_ys_c0 = [y for trace in fig_c0.data if trace.y is not None for y in trace.y if y is not None]
    c0_max_v = max(valid_ys_c0)
    assert pytest.approx(c0_max_v, abs=0.01) == 1.60

    # 2. Switch to Cycle 7 (starts at 2.36 V)
    view.current_single_cycle = 7
    view._rerender_active_plots()

    fig_c7 = view._profiles_pane.object
    assert fig_c7 is not None
    uirev_c7 = fig_c7.layout.uirevision
    assert uirev_c7 is not None
    assert f"{exp_id}|One:7:|Both|nominal" in uirev_c7

    # uirevision changed, signaling Plotly to autorange new limits
    assert uirev_c0 != uirev_c7

    # Max y in trace for cycle 7 should be 2.36 V
    valid_ys_c7 = [y for trace in fig_c7.data if trace.y is not None for y in trace.y if y is not None]
    c7_max_v = max(valid_ys_c7)
    assert pytest.approx(c7_max_v, abs=0.01) == 2.36
    assert c7_max_v > c0_max_v

    # 3. Switching direction changes uirevision
    view.direction_mode = "Discharge"
    view._rerender_active_plots()
    fig_dir = view._profiles_pane.object
    assert fig_dir.layout.uirevision != uirev_c7
    assert "Discharge" in fig_dir.layout.uirevision

    # 4. Switching units changes uirevision
    view.capacity_mode = "specific"
    view._rerender_active_plots()
    fig_unit = view._profiles_pane.object
    assert fig_unit.layout.uirevision != fig_dir.layout.uirevision
    assert "specific" in fig_unit.layout.uirevision

    # 5. When selection is unchanged, uirevision is identical (preserving zoom)
    view._rerender_active_plots()
    fig_same = view._profiles_pane.object
    assert fig_same.layout.uirevision == fig_unit.layout.uirevision

    db.close()


def test_warnings_out_of_plot_cards_and_missing_mass_placeholder(tmp_path: Path):
    """Test (b): Plot cards never contain banners; missing mass shows SAME-SIZE placeholder."""
    db_path = tmp_path / "test_cards_no_banners.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    exp_id = "EXP-NO-MASS"
    catalog.create_experiment(
        experiment_id=exp_id,
        name="No Mass Cell",
        active_mass_g=None,
    )
    df = _make_autorange_synthetic_df()
    meta = DatasetMetadata(source_filename="synthetic_no_mass.mpt", technique="cycling")
    ds_id = catalog.create_dataset(meta)
    catalog.store_timeseries(ds_id, df)
    catalog.update_experiment(exp_id, merged_dataset_id=ds_id)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)

    # 1. Assert plot cards NEVER contain banners
    for card in view._grid_flex:
        card_types = [type(child).__name__ for child in card]
        assert "RequirementsBanner" not in card_types
        # Verify no banner class in any child
        for child in card:
            classes = getattr(child, "css_classes", []) or []
            assert not any("banner" in c.lower() for c in classes)

    # 2. In nominal mode (mAh), plots are visible, placeholders hidden
    assert view.capacity_mode == "nominal"
    assert view._profiles_pane.visible is True
    assert view._profiles_missing_mass.visible is False

    # 3. Switch to specific mode (mAh/g) with missing mass: the plots are NOT blocked, they show the absolute capacity (mAh / mAh/V)
    # and a small muted hint with a link-style button offers to add the mass
    view.capacity_mode = "specific"
    view._rerender_active_plots()

    for pane, hint in (
        (view._profiles_pane, view._profiles_missing_mass),
        (view._dqdv_pane, view._dqdv_missing_mass),
        (view._efficiency_pane, view._efficiency_missing_mass),
    ):
        assert hint.visible is True and pane.visible is True
    assert "mAh" in str(view._profiles_pane.object.layout.xaxis.title.text) and "mAh/g" not in str(
        view._profiles_pane.object.layout.xaxis.title.text
    )
    assert "mAh/V" in str(view._dqdv_pane.object.layout.yaxis.title.text) or "mAh/V" in str(
        view._dqdv_pane.object.layout.xaxis.title.text
    )
    ph = view._profiles_missing_mass
    assert "kabal-missing-mass-placeholder" in ph.css_classes
    ph_text = "".join(str(getattr(child, "object", "")) for child in ph)
    assert "Add active mass to show mAh/g" in ph_text and "Needs active mass" not in ph_text

    add_mass_btn = next(
        (child for child in ph if "kabal-add-mass-btn" in (getattr(child, "css_classes", []) or [])), None
    )
    assert add_mass_btn is not None
    assert add_mass_btn.name == "Add mass"
    assert "Active:" in view._card_active_lines["profiles"].object and "mAh" in view._card_active_lines["profiles"].object

    # Clicking Add mass triggers callback with focus="mass"
    called_focus = []
    view.on_edit_experiment_requested = lambda focus: called_focus.append(focus)
    add_mass_btn.clicks += 1
    assert called_focus == ["mass"]

    db.close()


def test_unconfirmed_values_in_header_and_single_click_confirm(tmp_path: Path):
    """Test (b): Unconfirmed values only in experiment header (AMBER), with small Confirm button.

    One click confirms all file-read values of that experiment (then shown normal).
    """
    db_path = tmp_path / "test_confirm.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    exp_id = "EXP-UNCONFIRMED"
    catalog.create_experiment(
        experiment_id=exp_id,
        name="Unconfirmed Cell",
        active_mass_g=0.0035,
        active_mass_confirmed=False,
        area_cm2=1.54,
        area_confirmed=False,
        theoretical_capacity_mAh_g=167.0,
        theoretical_capacity_confirmed=False,
        nominal_capacity_mAh=0.58,
        nominal_capacity_confirmed=False,
    )
    df = _make_autorange_synthetic_df()
    meta = DatasetMetadata(source_filename="synthetic_confirm.mpt", technique="cycling")
    ds_id = catalog.create_dataset(meta)
    catalog.store_timeseries(ds_id, df)
    catalog.update_experiment(exp_id, merged_dataset_id=ds_id)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)

    # 1. Unconfirmed values shown with AMBER badge in header
    summary_html = "".join(str(getattr(p, "object", "")) for p in view._summary_card_pane)
    assert "kabal-badge-amber" in summary_html
    assert "3.500 mg" in summary_html
    assert "1.540 cm²" in summary_html

    # Confirm button present
    confirm_btn = None
    for p in view._summary_card_pane:
        if hasattr(p, "__iter__"):
            for child in p:
                if "kabal-confirm-btn" in (getattr(child, "css_classes", []) or []):
                    confirm_btn = child
                    break
    assert confirm_btn is not None
    assert confirm_btn.name == "Confirm"

    # 2. One click confirms all file-read values
    confirm_btn.clicks += 1

    # Check database
    exp_after = catalog.get_experiment(exp_id)
    assert exp_after["active_mass_confirmed"] is True
    assert exp_after["area_confirmed"] is True
    assert exp_after["theoretical_capacity_confirmed"] is True
    assert exp_after["nominal_capacity_confirmed"] is True

    # 3. Header re-renders normal (no amber badge, confirm button removed)
    summary_after = "".join(str(getattr(p, "object", "")) for p in view._summary_card_pane)
    assert "kabal-badge-amber" not in summary_after

    has_confirm = any(
        "kabal-confirm-btn" in (getattr(child, "css_classes", []) or [])
        for p in view._summary_card_pane
        if hasattr(p, "__iter__")
        for child in p
    )
    assert has_confirm is False

    db.close()


def test_compare_mode_unconfirmed_mass_summary_line(tmp_path: Path):
    """Test (b): Compare mode has one summary line above all plots ('2 experiments use unconfirmed mass')."""
    db_path = tmp_path / "test_compare_summary.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    # Exp 1 with unconfirmed mass
    exp1 = "EXP-1"
    catalog.create_experiment(
        experiment_id=exp1,
        name="Cell Alpha",
        batch="B01",
        cell_id="C01",
        active_mass_g=0.002,
        active_mass_confirmed=False,
    )
    df1 = _make_autorange_synthetic_df()
    ds1 = catalog.create_dataset(DatasetMetadata(source_filename="a.mpt", technique="cycling"))
    catalog.store_timeseries(ds1, df1)
    catalog.update_experiment(exp1, merged_dataset_id=ds1)

    # Exp 2 with unconfirmed mass
    exp2 = "EXP-2"
    catalog.create_experiment(
        experiment_id=exp2,
        name="Cell Beta",
        batch="B01",
        cell_id="C02",
        active_mass_g=0.003,
        active_mass_confirmed=False,
    )
    df2 = _make_autorange_synthetic_df()
    ds2 = catalog.create_dataset(DatasetMetadata(source_filename="b.mpt", technique="cycling"))
    catalog.store_timeseries(ds2, df2)
    catalog.update_experiment(exp2, merged_dataset_id=ds2)

    # Exp 3 with confirmed mass
    exp3 = "EXP-3"
    catalog.create_experiment(
        experiment_id=exp3,
        name="Cell Gamma",
        batch="B01",
        cell_id="C03",
        active_mass_g=0.004,
        active_mass_confirmed=True,
    )
    df3 = _make_autorange_synthetic_df()
    ds3 = catalog.create_dataset(DatasetMetadata(source_filename="c.mpt", technique="cycling"))
    catalog.store_timeseries(ds3, df3)
    catalog.update_experiment(exp3, merged_dataset_id=ds3)

    view = CompareView(catalog=catalog)

    # Compare 1 and 2 (both unconfirmed)
    view.set_selected_experiments([exp1, exp2])
    assert view._unconfirmed_mass_summary.visible is True
    summary_obj = str(view._unconfirmed_mass_summary.object)
    assert "2 experiments use unconfirmed mass" in summary_obj
    assert "B01 · C01" in summary_obj  # names given at creation count as read from the file, not display names (2026-11-19)
    assert "B01 · C02" in summary_obj

    # Compare 2 and 3 (only 1 unconfirmed)
    view.set_selected_experiments([exp2, exp3])
    assert view._unconfirmed_mass_summary.visible is True
    summary_obj2 = str(view._unconfirmed_mass_summary.object)
    assert "1 experiment uses unconfirmed mass" in summary_obj2
    assert "B01 · C02" in summary_obj2
    assert "B01 · C03" not in summary_obj2

    # Compare only confirmed (exp 3)
    view.set_selected_experiments([exp3])
    assert view._unconfirmed_mass_summary.visible is False

    db.close()


def test_dqdv_peaks_off_by_default():
    """Verify dQ/dV peaks are OFF by default across plot and UI components."""
    # 1. Figure builder default has show_peaks=False -> no markers drawn
    dummy_traces = [
        DQDVTraceData(
            experiment_id="EXP-1",
            display_name="Cell 1",
            cycle=1,
            half_cycle=1,
            direction="charge",
            voltage_V=np.linspace(3.0, 4.2, 50),
            dq_dv=np.ones(50),
            dq_dv_raw=np.ones(50),
            unit_str="mAh/V",
            mode="nominal",
            delta_V=0.001,
            smoothing_window_mV=10.0,
            effective_window_points=11,
            peaks=[DQDVPeak(voltage_V=3.5, height=2.0, prominence=1.0, index=20)],
        )
    ]
    fig = build_dqdv_figure(dummy_traces, is_single_exp=True)
    peak_markers = [
        t
        for t in fig.data
        if getattr(t, "mode", None) == "markers" and getattr(t, "marker", None) and t.marker.symbol == "diamond"
    ]
    assert len(peak_markers) == 0, "Peak markers must be OFF by default on dQ/dV plot"

    # Core analysis function supports find_peaks_enabled=False
    v = np.linspace(3.0, 4.2, 50)
    q = np.linspace(0.0, 1.0, 50)
    res = compute_dqdv_half_cycle(v, q, direction="charge", find_peaks_enabled=False)
    assert res is not None
    _v_grid, _smooth, _raw, _pts, peaks = res
    assert peaks == [], "Peaks should not be computed when find_peaks_enabled is False"

    # 2. CompareView default
    comp_view = CompareView()
    assert comp_view.show_dqdv_peaks is False
    assert comp_view.dqdv_max_peaks == 3

    # 3. ExperimentView default
    exp_view = ExperimentView()
    assert exp_view.show_dqdv_peaks is False
    assert exp_view.dqdv_max_peaks == 3


def test_dqdv_max_peaks_filtering_keeps_most_prominent():
    """Verify max_peaks_per_trace filters to top most prominent peaks and sorts by voltage."""
    # Synthetic voltage grid and capacity curve with multiple distinct steps
    v = np.linspace(3.0, 4.2, 300)
    # Add multiple sigmoidal steps creating 5 distinct dQ/dV peaks of varying prominences
    centers = [3.2, 3.4, 3.6, 3.8, 4.0]
    heights = [1.0, 5.0, 2.0, 4.0, 3.0]  # center 3.4 is highest, then 3.8, 4.0, 3.6, 3.2
    q = np.zeros_like(v)
    for c, h in zip(centers, heights, strict=False):
        q += h * (1 / (1 + np.exp(-40 * (v - c))))

    # Compute with find_peaks_enabled=True, max_peaks_per_trace=3
    res = compute_dqdv_half_cycle(
        v, q, direction="charge", find_peaks_enabled=True, peak_prominence=0.01, max_peaks_per_trace=3
    )
    assert res is not None
    _v_grid, _smooth, _raw, _pts, peaks = res
    assert len(peaks) == 3, f"Expected 3 peaks, got {len(peaks)}"

    # The top 3 heights were at 3.4, 3.8, 4.0
    peak_voltages = [round(p.voltage_V, 1) for p in peaks]
    assert peak_voltages == [3.4, 3.8, 4.0], f"Expected peaks at [3.4, 3.8, 4.0], got {peak_voltages}"
    # Verify sorted by voltage ascending
    assert peaks[0].voltage_V < peaks[1].voltage_V < peaks[2].voltage_V


def test_dqdv_single_cycle_vs_multi_cycle_hint_and_markers():
    """Verify peak markers are rendered only for single cycle, and multi-cycle shows hint annotation."""
    v_grid = np.linspace(3.0, 4.0, 50)
    dq_smooth = np.sin(np.linspace(0, np.pi, 50))
    p1 = DQDVPeak(voltage_V=3.5, height=1.0, prominence=0.5, index=25)

    trace_c1 = DQDVTraceData(
        experiment_id="EXP-1",
        display_name="Cell 1",
        cycle=1,
        half_cycle=1,
        direction="charge",
        voltage_V=v_grid,
        dq_dv=dq_smooth,
        dq_dv_raw=dq_smooth,
        unit_str="mAh/V",
        mode="nominal",
        delta_V=0.002,
        smoothing_window_mV=10.0,
        effective_window_points=5,
        peaks=[p1],
    )
    trace_c2 = DQDVTraceData(
        experiment_id="EXP-1",
        display_name="Cell 1",
        cycle=2,
        half_cycle=2,
        direction="charge",
        voltage_V=v_grid,
        dq_dv=dq_smooth,
        dq_dv_raw=dq_smooth,
        unit_str="mAh/V",
        mode="nominal",
        delta_V=0.002,
        smoothing_window_mV=10.0,
        effective_window_points=5,
        peaks=[p1],
    )

    # 1. Single cycle, peaks enabled -> markers present, NO hint
    fig_single = build_dqdv_figure([trace_c1], is_single_exp=True, show_peaks=True)
    peak_marker_traces = [
        t
        for t in fig_single.data
        if getattr(t, "mode", None) == "markers" and getattr(t.marker, "symbol", None) == "diamond"
    ]
    assert len(peak_marker_traces) == 1, "Peak markers trace should exist for single cycle"
    assert list(peak_marker_traces[0].x) == [3.5]
    hints_single = [a for a in fig_single.layout.annotations if "Select one cycle" in getattr(a, "text", "")]
    assert len(hints_single) == 0, "No hint annotation when single cycle is displayed"

    # 2. Multi cycle, peaks enabled -> NO peak markers, hint present
    fig_multi = build_dqdv_figure([trace_c1, trace_c2], is_single_exp=True, show_peaks=True)
    peak_marker_traces_multi = [
        t
        for t in fig_multi.data
        if getattr(t, "mode", None) == "markers" and getattr(t.marker, "symbol", None) == "diamond"
    ]
    assert len(peak_marker_traces_multi) == 0, "No peak markers trace when multiple cycles are displayed"
    hints_multi = [a for a in fig_multi.layout.annotations if "Select one cycle" in getattr(a, "text", "")]
    assert len(hints_multi) == 1, "Hint annotation should be present when multiple cycles are displayed"
    assert "Select one cycle to show peaks" in hints_multi[0].text

    # 3. Single cycle, peaks disabled -> NO markers, NO hint
    fig_off = build_dqdv_figure([trace_c1], is_single_exp=True, show_peaks=False)
    peak_marker_traces_off = [
        t
        for t in fig_off.data
        if getattr(t, "mode", None) == "markers" and getattr(t.marker, "symbol", None) == "diamond"
    ]
    assert len(peak_marker_traces_off) == 0
    hints_off = [a for a in fig_off.layout.annotations if "Select one cycle" in getattr(a, "text", "")]
    assert len(hints_off) == 0


def test_experiment_view_peak_controls_and_table_and_expand_bridge(tmp_path: Path):
    """Verify ExperimentView peak controls, table updating, and ExpandBridge."""
    db_path = tmp_path / "test_peaks_exp.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    exp_id = "EXP-PEAKS-01"
    catalog.create_experiment(
        experiment_id=exp_id,
        name="Peak Cell",
        active_mass_g=0.002,
        active_mass_confirmed=True,
    )
    df = _make_autorange_synthetic_df()
    ds_id = catalog.create_dataset(DatasetMetadata(source_filename="synth_peaks.mpt", technique="cycling"))
    catalog.store_timeseries(ds_id, df)
    catalog.update_experiment(exp_id, merged_dataset_id=ds_id)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)

    # 1. Defaults
    assert view.show_dqdv_peaks is False
    assert view.dqdv_max_peaks == 3
    assert view._card_dqdv_peaks_toggle.value is False

    # 2. Expand dQ/dV
    view._expand_plot("dqdv", "dQ/dV")
    assert view.expanded_plot_key == "dqdv"
    assert view._expand_bridge.active is True
    assert view._exp_peaks_box.visible is True

    # 3. Enable peaks in expanded controls
    view._exp_show_peaks_toggle.value = True
    assert view.show_dqdv_peaks is True
    assert view._card_dqdv_peaks_toggle.value is True
    assert view._exp_prom_slider.visible is True
    assert view._exp_max_peaks_slider.visible is True
    assert view._exp_peaks_card.visible is True

    # Multi-cycle by default ("All"): table shows hint
    table_text = "".join(str(getattr(child, "object", "")) for child in view._exp_peaks_table_pane)
    assert "Select one cycle to show peaks" in table_text

    # Switch to single cycle (One)
    view.cycle_mode = "One"
    view.current_single_cycle = 1
    view._rerender_active_plots()

    # Peak table should now contain cycle 1 peaks or message
    table_children = list(view._exp_peaks_table_pane)
    assert len(table_children) > 0

    # 4. Collapse via ExpandBridge close_trigger
    view._expand_bridge.close_trigger += 1
    assert view.expanded_plot_key is None
    assert view._expand_bridge.active is False
    assert view._expanded_container.visible is False
    assert view._grid_flex.visible is True

    db.close()
