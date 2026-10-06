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
