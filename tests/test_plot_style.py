"""Tests for publication-standard plot styling module (ui/plot_style.py).

Per PRD Section 11.5 ("Clean laboratory" visual design system):
- Pure white background, full box (mirrored axes), inward ticks, minor ticks enabled.
- Fonts: Arial / Helvetica; 12pt axis labels, 10pt ticks, 9pt legend.
- Viridis palette for cycles, colorbar, Okabe-Ito palette for datasets.
- Charge/discharge share the same cycle color, discharge dashed. Never red/green.
"""

from __future__ import annotations

import bokeh.plotting as bkp
from bokeh.models import ColorBar, LinearAxis

from kabal.ui.plot_style import (
    CHARGE_LINE_DASH,
    DISCHARGE_LINE_DASH,
    OKABE_ITO_PALETTE,
    PLOT_FONT_FAMILY,
    apply_publication_theme,
    create_cycle_colorbar,
    get_cycle_color,
    get_cycle_palette,
    get_dataset_color,
)


def test_okabe_ito_palette():
    """Verify Okabe-Ito colorblind-safe palette contains 8 distinct colors."""
    assert len(OKABE_ITO_PALETTE) == 8
    assert len(set(OKABE_ITO_PALETTE)) == 8
    # Standard Okabe-Ito colors: Blue, Vermillion, Bluish green, Orange, Sky blue, Reddish purple, Yellow, Black
    assert "#0072B2" in OKABE_ITO_PALETTE  # Blue
    assert "#D55E00" in OKABE_ITO_PALETTE  # Vermillion
    assert "#009E73" in OKABE_ITO_PALETTE  # Bluish green
    assert "#E69F00" in OKABE_ITO_PALETTE  # Orange
    assert "#000000" in OKABE_ITO_PALETTE  # Black

    # Dataset color cycling
    c0 = get_dataset_color(0)
    c8 = get_dataset_color(8)
    assert c0 == c8
    assert c0 == OKABE_ITO_PALETTE[0]


def test_cycle_viridis_palette():
    """Verify sequential viridis palette sampling for cycles."""
    pal = get_cycle_palette(10)
    assert len(pal) == 10
    # All are valid hex colors
    for c in pal:
        assert c.startswith("#")
        assert len(c) == 7

    # Single cycle edge case
    pal_1 = get_cycle_palette(1)
    assert len(pal_1) == 1

    # Cycle color interpolation
    c_start = get_cycle_color(1, min_cycle=1, max_cycle=50)
    c_end = get_cycle_color(50, min_cycle=1, max_cycle=50)
    assert c_start != c_end


def test_cycle_colorbar():
    """Verify publication standard colorbar for cycles."""
    cb = create_cycle_colorbar(min_cycle=1, max_cycle=50, title="Cycle Number")
    assert isinstance(cb, ColorBar)
    assert cb.title == "Cycle Number"
    assert cb.background_fill_color == "#ffffff"
    assert cb.major_tick_in > 0
    assert cb.major_tick_out == 0


def test_apply_publication_theme_full_box_and_inward_ticks():
    """Verify white background, mirrored axes (full box), inward ticks, and typography."""
    fig = bkp.figure(title="Voltage vs Capacity")
    fig.line([0, 1, 2], [2.5, 3.2, 4.2])

    styled_fig = apply_publication_theme(fig, show_grid=False, mirrored_axes=True)

    # 1. White background & border
    assert styled_fig.background_fill_color == "#ffffff"
    assert styled_fig.border_fill_color == "#ffffff"
    assert styled_fig.outline_line_color == "#000000"
    assert styled_fig.outline_line_width == 1.0

    # 2. Inward ticks on bottom and left
    for ax in [styled_fig.below[0], styled_fig.left[0]]:
        assert ax.major_tick_in == 5
        assert ax.major_tick_out == 0
        assert ax.minor_tick_in == 3
        assert ax.minor_tick_out == 0
        assert ax.axis_line_color == "#000000"
        assert ax.major_tick_line_color == "#000000"
        assert ax.axis_label_text_font == PLOT_FONT_FAMILY
        assert ax.axis_label_text_font_size == "12pt"
        assert ax.major_label_text_font == PLOT_FONT_FAMILY
        assert ax.major_label_text_font_size == "10pt"

    # 3. Mirrored axes (full box) on top (above) and right
    top_mirrors = [a for a in styled_fig.above if isinstance(a, LinearAxis) and a.name == "mirror_top"]
    right_mirrors = [a for a in styled_fig.right if isinstance(a, LinearAxis) and a.name == "mirror_right"]
    assert len(top_mirrors) == 1
    assert len(right_mirrors) == 1
    assert top_mirrors[0].major_tick_in == 5
    assert top_mirrors[0].major_tick_out == 0
    assert top_mirrors[0].major_label_text_font_size == "0pt"
    assert right_mirrors[0].major_tick_in == 5
    assert right_mirrors[0].major_tick_out == 0
    assert right_mirrors[0].major_label_text_font_size == "0pt"

    # 4. Gridlines off by default
    assert styled_fig.xgrid.visible is False
    assert styled_fig.ygrid.visible is False


def test_gridline_toggle():
    """Verify gridlines are off by default and toggleable."""
    fig = bkp.figure()
    apply_publication_theme(fig, show_grid=True)
    assert fig.xgrid.visible is True
    assert fig.ygrid.visible is True
    assert fig.xgrid.grid_line_color == "#cbd5e1"


def test_charge_discharge_dash_convention():
    """Verify charge is solid, discharge is dashed, and neither relies on red/green."""
    assert CHARGE_LINE_DASH == "solid"
    assert DISCHARGE_LINE_DASH == [5, 4]


def test_build_efficiency_figure_ce_range_never_clips():
    """Verify CE values never get clipped by fixed CE range: bounds expand with padding."""
    from kabal.core.analysis.efficiency import CycleSummaryRow
    from kabal.ui.plot_style import build_efficiency_figure

    # Cycle 1: 72.5% (below 80%), Cycle 2: 98.2% (in range), Cycle 3: 104.0% (above 102%)
    row1 = CycleSummaryRow(
        cycle=1,
        c_rate_label="0.1C",
        c_rate_numeric=0.1,
        q_charge_Ah=0.001,
        q_discharge_Ah=0.000725,
        q_charge_disp=1.0,
        q_discharge_disp=0.725,
        e_charge_Wh=0.003,
        e_discharge_Wh=0.002,
        e_charge_disp=3.0,
        e_discharge_disp=2.0,
        coulombic_efficiency_pct=72.5,
        energy_efficiency_pct=66.7,
        retention_pct=100.0,
        is_complete=True,
        status="complete",
    )
    row2 = CycleSummaryRow(
        cycle=2,
        c_rate_label="0.1C",
        c_rate_numeric=0.1,
        q_charge_Ah=0.001,
        q_discharge_Ah=0.000982,
        q_charge_disp=1.0,
        q_discharge_disp=0.982,
        e_charge_Wh=0.003,
        e_discharge_Wh=0.0029,
        e_charge_disp=3.0,
        e_discharge_disp=2.9,
        coulombic_efficiency_pct=98.2,
        energy_efficiency_pct=96.7,
        retention_pct=100.0,
        is_complete=True,
        status="complete",
    )
    row3 = CycleSummaryRow(
        cycle=3,
        c_rate_label="0.1C",
        c_rate_numeric=0.1,
        q_charge_Ah=0.001,
        q_discharge_Ah=0.00104,
        q_charge_disp=1.0,
        q_discharge_disp=1.04,
        e_charge_Wh=0.003,
        e_discharge_Wh=0.0031,
        e_charge_disp=3.0,
        e_discharge_disp=3.1,
        coulombic_efficiency_pct=104.0,
        energy_efficiency_pct=103.3,
        retention_pct=100.0,
        is_complete=True,
        status="complete",
    )

    data = [("EXP-001", "Cell A", [row1, row2, row3], [])]
    fig = build_efficiency_figure(
        data,
        show_ce=True,
        ce_autoscale=False,
        ce_range=(80.0, 102.0),
    )

    # Range must expand to contain all points without clipping:
    # lower bound = min(80, floor(72.5) - 2) = 70.0
    # upper bound = max(102, ceil(104.0) + 1) = 105.0
    y2_range = fig.layout.yaxis2.range
    assert y2_range is not None
    assert y2_range[0] <= 70.0, f"Expected lower bound <= 70.0, got {y2_range[0]}"
    assert y2_range[1] >= 105.0, f"Expected upper bound >= 105.0, got {y2_range[1]}"

    # All points are inside range and plotted as diamonds
    ce_traces = [t for t in fig.data if t.yaxis == "y2"]
    symbols = []
    y_vals = []
    for t in ce_traces:
        if t.marker and t.marker.symbol:
            symbols.append(t.marker.symbol)
            y_vals.extend(t.y)

    assert "diamond" in symbols
    assert 72.5 in y_vals
    assert 98.2 in y_vals
    assert 104.0 in y_vals
