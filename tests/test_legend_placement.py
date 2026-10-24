"""Unit tests for automatic and manual legend placement in figures.

Tests:
1. Corner selection function with synthetic data:
   - Data in top-right -> picks top-left
   - Data in top-right and top-left -> picks bottom-right
   - Data everywhere in all 4 corners -> picks outside-top
   - Explicit requested positions
2. Verification that figures have exactly one combined legend, no floating style key annotations.
3. Dashboard mode figures only include style items in the legend.
"""

from __future__ import annotations

import numpy as np

from kabal.core.analysis.efficiency import CRateBlock, CycleSummaryRow
from kabal.ui.plot_style import (
    DQDVTraceData,
    ProfileTraceData,
    build_dqdv_figure,
    build_efficiency_figure,
    build_profile_figure,
    choose_legend_placement,
)


def test_legend_placement_empty_corners():
    """Verify corner selection preference order when all corners are free."""
    # No data points in any corner -> top-right chosen by preference
    traces_pts = [([0.5], [0.5])]  # Point right in the middle
    placement = choose_legend_placement(
        traces_pts=traces_pts,
        x_range=[0.0, 1.0],
        y_range=[0.0, 1.0],
        n_entries=2,
        longest_label_len=10,
        font_size_px=11.0,
        plot_width_px=600.0,
        plot_height_px=450.0,
        requested_position="auto",
    )
    assert placement["position"] == "top-right"
    assert placement["showlegend"] is True
    assert placement["legend"]["xanchor"] == "right"
    assert placement["legend"]["yanchor"] == "top"


def test_legend_placement_data_in_top_right():
    """Verify that when data occupies the top-right corner, top-left is chosen."""
    # Data points packed in top-right corner: x in [0.8, 1.0], y in [0.8, 1.0]
    xs = np.linspace(0.8, 0.99, 10)
    ys = np.linspace(0.8, 0.99, 10)
    placement = choose_legend_placement(
        traces_pts=[(xs, ys)],
        x_range=[0.0, 1.0],
        y_range=[0.0, 1.0],
        n_entries=3,
        longest_label_len=15,
        font_size_px=11.0,
        plot_width_px=600.0,
        plot_height_px=450.0,
        requested_position="auto",
    )
    assert placement["position"] == "top-left"
    assert placement["legend"]["xanchor"] == "left"
    assert placement["legend"]["yanchor"] == "top"


def test_legend_placement_data_in_top_right_and_top_left():
    """Verify that when top-right and top-left are occupied, bottom-right is chosen."""
    xs1 = np.linspace(0.8, 0.99, 10)
    ys1 = np.linspace(0.8, 0.99, 10)
    xs2 = np.linspace(0.01, 0.2, 10)
    ys2 = np.linspace(0.8, 0.99, 10)
    placement = choose_legend_placement(
        traces_pts=[(xs1, ys1), (xs2, ys2)],
        x_range=[0.0, 1.0],
        y_range=[0.0, 1.0],
        n_entries=3,
        longest_label_len=15,
        font_size_px=11.0,
        plot_width_px=600.0,
        plot_height_px=450.0,
        requested_position="auto",
    )
    assert placement["position"] == "bottom-right"
    assert placement["legend"]["xanchor"] == "right"
    assert placement["legend"]["yanchor"] == "bottom"


def test_legend_placement_data_everywhere():
    """Verify fallback to outside-top horizontal legend when all 4 corners are occupied."""
    # Scatter points in all 4 corners
    xs = [0.05, 0.95, 0.05, 0.95]
    ys = [0.95, 0.95, 0.05, 0.05]
    placement = choose_legend_placement(
        traces_pts=[(xs, ys)],
        x_range=[0.0, 1.0],
        y_range=[0.0, 1.0],
        n_entries=3,
        longest_label_len=15,
        font_size_px=11.0,
        plot_width_px=600.0,
        plot_height_px=450.0,
        requested_position="auto",
    )
    assert placement["position"] == "outside-top"
    assert placement["legend"]["orientation"] == "h"
    assert placement["legend"]["yanchor"] == "bottom"
    assert placement.get("top_margin", 0) >= 45


def test_legend_placement_manual_positions():
    """Verify manual position overrides work as expected."""
    for pos in ["top-right", "top-left", "bottom-right", "bottom-left", "outside-top", "outside-right", "hidden"]:
        placement = choose_legend_placement(
            traces_pts=[],
            x_range=[0.0, 1.0],
            y_range=[0.0, 1.0],
            n_entries=2,
            longest_label_len=8,
            font_size_px=11.0,
            plot_width_px=600.0,
            plot_height_px=450.0,
            requested_position=pos,
        )
        assert placement["position"] == pos
        if pos == "hidden":
            assert placement["showlegend"] is False
        else:
            assert placement["showlegend"] is True


def test_figures_have_one_combined_legend_and_no_floating_key_annotations():
    """Assert all figure builders produce exactly 1 combined legend and no floating key annotations."""
    # 1. Profile figure
    p_trace = ProfileTraceData(
        experiment_id="EXP-01",
        display_name="Cell 1",
        cycle=1,
        half_cycle=1,
        direction="discharge",
        voltage_V=np.array([4.2, 3.8, 3.0]),
        capacity_display=np.array([0.0, 0.1, 0.2]),
        raw_max_capacity=0.2,
        raw_point_count=3,
        mode="nominal",
    )
    fig_p = build_profile_figure(
        traces=[p_trace],
        is_single_exp=False,
        comparison_info=[{"experiment_id": "EXP-01", "display_name": "Cell 1", "has_traces": True}],
        is_dashboard=False,
    )
    # Check that annotations do NOT contain style keys
    for ann in fig_p.layout.annotations or []:
        text = ann.get("text", "")
        assert "Discharge" not in text
        assert "Charge" not in text

    # Legend traces contains style key AND experiment name
    leg_names_p = [t.name for t in fig_p.data if getattr(t, "showlegend", False)]
    assert "Discharge" in leg_names_p
    assert "Cell 1" in leg_names_p

    # 2. dQ/dV figure
    dq_trace = DQDVTraceData(
        experiment_id="EXP-01",
        display_name="Cell 1",
        cycle=1,
        half_cycle=1,
        direction="discharge",
        voltage_V=np.array([3.0, 3.5, 4.0]),
        dq_dv=np.array([0.1, 0.5, 0.2]),
        dq_dv_raw=np.array([0.1, 0.5, 0.2]),
        unit_str="mAh/V",
        mode="nominal",
        delta_V=0.005,
        smoothing_window_mV=15.0,
        effective_window_points=5,
        peaks=[],
    )
    fig_dq = build_dqdv_figure(
        traces=[dq_trace],
        is_single_exp=False,
        comparison_info=[{"experiment_id": "EXP-01", "display_name": "Cell 1", "has_traces": True}],
        is_dashboard=False,
    )
    for ann in fig_dq.layout.annotations or []:
        text = ann.get("text", "")
        assert "Discharge" not in text
        assert "Charge" not in text

    leg_names_dq = [t.name for t in fig_dq.data if getattr(t, "showlegend", False)]
    assert "Discharge" in leg_names_dq
    assert "Cell 1" in leg_names_dq

    # 3. Efficiency figure (Capacity & CE)
    row = CycleSummaryRow(
        cycle=1,
        c_rate_label="C/20",
        c_rate_numeric=0.05,
        q_charge_Ah=0.0002,
        q_discharge_Ah=0.0002,
        q_charge_disp=0.2,
        q_discharge_disp=0.2,
        e_charge_Wh=0.0007,
        e_discharge_Wh=0.0007,
        e_charge_disp=0.7,
        e_discharge_disp=0.7,
        coulombic_efficiency_pct=99.0,
        energy_efficiency_pct=90.0,
        retention_pct=100.0,
        is_complete=True,
        status="complete",
    )
    block = CRateBlock(start_cycle=1, end_cycle=1, c_rate_label="C/20", c_rate_numeric=0.05)
    fig_eff = build_efficiency_figure(
        datasets_summary=[("EXP-01", "Cell 1", [row], [block])],
        view_type="capacity_ce",
        is_dashboard=False,
    )
    for ann in fig_eff.layout.annotations or []:
        text = ann.get("text", "")
        assert "Discharge" not in text
        assert "CE" not in text

    leg_names_eff = [t.name for t in fig_eff.data if getattr(t, "showlegend", False)]
    assert "Discharge" in leg_names_eff
    assert "CE" in leg_names_eff
    assert "Cell 1" in leg_names_eff


def test_dashboard_mode_legend_only_contains_style_items():
    """Assert dashboard small plots only contain style key items in legend, not experiment names."""
    p_trace = ProfileTraceData(
        experiment_id="EXP-01",
        display_name="Cell 1",
        cycle=1,
        half_cycle=1,
        direction="discharge",
        voltage_V=np.array([4.2, 3.8, 3.0]),
        capacity_display=np.array([0.0, 0.1, 0.2]),
        raw_max_capacity=0.2,
        raw_point_count=3,
        mode="nominal",
    )
    fig_p = build_profile_figure(
        traces=[p_trace],
        is_single_exp=False,
        comparison_info=[{"experiment_id": "EXP-01", "display_name": "Cell 1", "has_traces": True}],
        is_dashboard=True,
    )
    leg_names = [t.name for t in fig_p.data if getattr(t, "showlegend", False)]
    assert "Discharge" in leg_names
    assert "Cell 1" not in leg_names


def _auto(**kwargs):
    base = {
        "x_range": [0.0, 10.0],
        "y_range": [0.0, 100.0],
        "n_entries": 2,
        "longest_label_len": 10,
        "font_size_px": 11.0,
        "plot_width_px": 600.0,
        "plot_height_px": 450.0,
        "requested_position": "auto",
    }
    base.update(kwargs)
    return choose_legend_placement(**base)


def test_legend_placement_secondary_axis_trace_occupies_corner():
    """Dual axis: the primary trace sits mid-plot, only the y2 trace (own range 90-110) is in the top-right corner."""
    primary = [([4.0, 5.0, 6.0], [50.0, 50.0, 50.0])]
    ce_top_right = [([9.0, 9.5, 10.0], [109.0, 109.5, 110.0])]  # normalised on y2: v ~ 0.95-1.0, u ~ 0.9-1.0
    assert _auto(traces_pts=primary)["position"] == "top-right"  # without the y2 trace the corner is free
    placement = _auto(traces_pts=primary, traces_pts_y2=ce_top_right, y2_range=[90.0, 110.0])
    assert placement["position"] == "top-left"
    # Mapping those y2 values with the PRIMARY range would put them far above the plot (v >> 1) and miss the corner.
    wrong = _auto(traces_pts=primary + ce_top_right)
    assert wrong["position"] == "top-right"


def test_legend_placement_secondary_axis_points_outside_range_are_drawn_at_the_edge():
    """CE markers above the y2 range are clamped to the axis edge, so they still occupy the top corner."""
    placement = _auto(
        traces_pts=[([4.0, 5.0], [50.0, 50.0])],
        traces_pts_y2=[([9.5, 10.0], [150.0, 160.0])],
        y2_range=[90.0, 110.0],
    )
    assert placement["position"] == "top-left"


def test_legend_placement_segment_crossing_a_corner_without_a_point_inside():
    """Two points outside the top-right box whose connecting segment crosses it (u 0.5 -> 0.9, v 0.95 -> 0.70)."""
    sparse = [([5.0, 9.0], [95.0, 70.0])]
    assert _auto(traces_pts=sparse)["position"] == "top-right"  # points only: the corner looks free
    assert _auto(traces_pts=sparse, interpolate_segments=True)["position"] == "top-left"


def test_legend_placement_margins_make_the_box_a_larger_fraction():
    """Wide layout margins shrink the plot area: the same legend takes a larger fraction of it."""
    narrow = _auto(traces_pts=[([5.0], [50.0])], margin_lr_px=95.0)
    wide = _auto(traces_pts=[([5.0], [50.0])], margin_lr_px=260.0)
    assert wide["box_frac"][0] > narrow["box_frac"][0]
