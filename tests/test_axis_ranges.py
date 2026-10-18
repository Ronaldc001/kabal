"""Tests ensuring fixed and autoscaled axis ranges never clip finite data points.

Per PRD and Phase 8g specifications:
1. CE y2: lower bound = min(80, floor(min_CE) - 2), upper = max(102, ceil(max_CE) + 1).
   First cycle CE = 62 % -> point inside y2 range.
2. Retention y: lower bound = min(0, min_ret - 5), upper bound includes values above 105 %.
   Retention = 112 % -> point inside y range.
3. dQ/dV y: contains all plotted finite values including single large spikes plus padding.
4. Profile x/y: contains all plotted finite values including negative voltages and capacities plus padding.
"""

import numpy as np

from kabal.core.analysis.dqdv import DQDVTraceData
from kabal.core.analysis.efficiency import CRateBlock, CycleSummaryRow
from kabal.core.analysis.profiles import ProfileTraceData
from kabal.ui.plot_style import (
    build_dqdv_figure,
    build_efficiency_figure,
    build_profile_figure,
)


def test_ce_first_cycle_low_point_inside_y2_range():
    """Verify CE first cycle at 62 % is strictly inside y2 range [<= 60, >= 102]."""
    rows = [
        CycleSummaryRow(
            cycle=1,
            c_rate_label="C/20",
            c_rate_numeric=0.05,
            q_charge_Ah=0.001,
            q_discharge_Ah=0.00062,
            q_charge_disp=1.0,
            q_discharge_disp=0.62,
            e_charge_Wh=0.0038,
            e_discharge_Wh=0.0022,
            e_charge_disp=3.8,
            e_discharge_disp=2.2,
            coulombic_efficiency_pct=62.0,  # low first cycle CE
            energy_efficiency_pct=58.0,
            retention_pct=100.0,
            is_complete=True,
            status="complete",
        ),
        CycleSummaryRow(
            cycle=2,
            c_rate_label="C/20",
            c_rate_numeric=0.05,
            q_charge_Ah=0.001,
            q_discharge_Ah=0.00099,
            q_charge_disp=1.0,
            q_discharge_disp=0.99,
            e_charge_Wh=0.0038,
            e_discharge_Wh=0.0037,
            e_charge_disp=3.8,
            e_discharge_disp=3.7,
            coulombic_efficiency_pct=99.0,
            energy_efficiency_pct=97.0,
            retention_pct=99.0,
            is_complete=True,
            status="complete",
        ),
    ]
    block = CRateBlock(start_cycle=1, end_cycle=2, c_rate_label="C/20", c_rate_numeric=0.05)
    datasets = [("EXP-01", "Cell 1", rows, [block])]

    fig = build_efficiency_figure(
        datasets_summary=datasets,
        view_type="capacity_ce",
        show_ce=True,
        ce_autoscale=False,  # default fixed / auto-bounded CE mode
    )

    y2_range = fig.layout.yaxis2.range
    assert y2_range is not None, "Missing yaxis2 range"
    assert y2_range[0] <= 60.0, f"Expected lower bound <= 60.0, got {y2_range[0]}"
    assert y2_range[1] >= 102.0, f"Expected upper bound >= 102.0, got {y2_range[1]}"

    # Assert 62.0 % is strictly inside the axis range
    assert y2_range[0] <= 62.0 <= y22_val if (y22_val := y2_range[1]) else True
    assert y2_range[0] < 62.0 < y2_range[1], f"Point 62.0 % must be strictly inside {y2_range}"

    # Verify no below-range clamped marker trace exists
    clamped_traces = [
        t for t in fig.data
        if getattr(t, "marker", None) and getattr(t.marker, "symbol", "") == "triangle-down"
    ]
    assert len(clamped_traces) == 0, "Point at 62 % must not be clamped"


def test_retention_above_105_pct_inside_y_range():
    """Verify retention above 105 % (e.g. 112 %) is strictly inside retention y-axis range."""
    rows = [
        CycleSummaryRow(
            cycle=1,
            c_rate_label="C/20",
            c_rate_numeric=0.05,
            q_charge_Ah=0.001,
            q_discharge_Ah=0.001,
            q_charge_disp=1.0,
            q_discharge_disp=1.0,
            e_charge_Wh=0.0038,
            e_discharge_Wh=0.0035,
            e_charge_disp=3.8,
            e_discharge_disp=3.5,
            coulombic_efficiency_pct=98.0,
            energy_efficiency_pct=92.0,
            retention_pct=100.0,
            is_complete=True,
            status="complete",
        ),
        CycleSummaryRow(
            cycle=2,
            c_rate_label="C/20",
            c_rate_numeric=0.05,
            q_charge_Ah=0.00115,
            q_discharge_Ah=0.00112,
            q_charge_disp=1.15,
            q_discharge_disp=1.12,
            e_charge_Wh=0.0042,
            e_discharge_Wh=0.0039,
            e_charge_disp=4.2,
            e_discharge_disp=3.9,
            coulombic_efficiency_pct=97.4,
            energy_efficiency_pct=93.0,
            retention_pct=112.0,  # > 105 % activation retention
            is_complete=True,
            status="complete",
        ),
    ]
    block = CRateBlock(start_cycle=1, end_cycle=2, c_rate_label="C/20", c_rate_numeric=0.05)
    datasets = [("EXP-01", "Cell 1", rows, [block])]

    fig = build_efficiency_figure(
        datasets_summary=datasets,
        view_type="retention",
    )

    y_range = fig.layout.yaxis.range
    assert y_range is not None, "Missing yaxis range"
    # Lower bound = min(0, min_ret - 5)
    assert y_range[0] <= 0.0, f"Retention lower bound must be <= 0.0, got {y_range[0]}"
    # Upper bound must contain 112 % with padding
    assert y_range[1] >= 112.0, f"Expected upper bound >= 112.0, got {y_range[1]}"
    assert y_range[0] < 112.0 < y_range[1], f"Point 112.0 % must be strictly inside {y_range}"


def test_retention_negative_lower_bound():
    """Verify retention lower bound is min(0, min_ret - 5) when min_ret is negative."""
    rows = [
        CycleSummaryRow(
            cycle=1,
            c_rate_label="C/20",
            c_rate_numeric=0.05,
            q_charge_Ah=0.001,
            q_discharge_Ah=0.001,
            q_charge_disp=1.0,
            q_discharge_disp=1.0,
            e_charge_Wh=0.0038,
            e_discharge_Wh=0.0035,
            e_charge_disp=3.8,
            e_discharge_disp=3.5,
            coulombic_efficiency_pct=98.0,
            energy_efficiency_pct=92.0,
            retention_pct=-4.0,  # negative retention anomaly
            is_complete=True,
            status="complete",
        ),
    ]
    block = CRateBlock(start_cycle=1, end_cycle=1, c_rate_label="C/20", c_rate_numeric=0.05)
    datasets = [("EXP-01", "Cell 1", rows, [block])]

    fig = build_efficiency_figure(
        datasets_summary=datasets,
        view_type="retention",
    )

    y_range = fig.layout.yaxis.range
    # min(0, -4 - 5) = -9.0
    assert y_range[0] <= -9.0, f"Expected lower bound <= -9.0, got {y_range[0]}"
    assert y_range[0] < -4.0 < y_range[1]


def test_dqdv_with_single_large_spike_inside_y_range():
    """Verify dQ/dV with a single large spike (e.g. 185.0) is strictly inside y-range."""
    v_arr = np.linspace(2.5, 4.2, 50)
    dq_arr = np.ones(50) * 2.0
    dq_arr[25] = 185.0  # Large sharp spike

    trace = DQDVTraceData(
        experiment_id="EXP-01",
        display_name="Cell 1",
        cycle=1,
        half_cycle=1,
        direction="discharge",
        voltage_V=v_arr,
        dq_dv=dq_arr,
        dq_dv_raw=dq_arr,
        unit_str="mAh/V",
        mode="nominal",
        delta_V=0.005,
        smoothing_window_mV=15.0,
        effective_window_points=5,
    )

    fig = build_dqdv_figure(
        traces=[trace],
        is_single_exp=True,
    )

    y_range = fig.layout.yaxis.range
    assert y_range is not None, "Missing dQ/dV yaxis range"
    assert y_range[0] < 185.0 < y_range[1], f"Spike at 185.0 must be strictly inside {y_range}"
    # Range includes 5 % span headroom above 185
    assert y_range[1] > 185.0, f"Upper bound {y_range[1]} must exceed spike 185.0"


def test_profile_ranges_contain_all_points_with_padding():
    """Verify profile x and y ranges contain min..max of all plotted finite values plus padding."""
    v_arr = np.array([-0.15, 2.0, 3.5, 4.25])
    q_arr = np.array([0.0, 0.5, 1.2, 2.4])

    trace = ProfileTraceData(
        experiment_id="EXP-01",
        display_name="Cell 1",
        cycle=1,
        half_cycle=1,
        direction="discharge",
        voltage_V=v_arr,
        capacity_display=q_arr,
        raw_max_capacity=2.4,
        raw_point_count=4,
        mode="nominal",
    )

    fig = build_profile_figure(
        traces=[trace],
        is_single_exp=True,
    )

    x_range = fig.layout.xaxis.range
    y_range = fig.layout.yaxis.range
    assert x_range[0] <= 0.0
    assert x_range[1] >= 2.4
    assert x_range[1] > 2.4, "Capacity upper bound must have padding"
    assert y_range[0] < -0.15
    assert y_range[1] > 4.25, "Voltage bounds must contain negative voltage and max voltage"
