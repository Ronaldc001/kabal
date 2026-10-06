"""Publication-standard plot styling for Kabal.

Per PRD Section 11.5 ("Clean laboratory" visual design system):
- On screen AND on export: figures look like publication figures.
- White background (#ffffff), black axes with a full box (mirrored axes).
- Inward ticks with minor ticks, no gridlines by default (toggle available).
- Fonts: Arial / Helvetica; axis labels 12 pt, ticks 10 pt, legend 9 pt.
- Line width ~1.5 pt.
- Single dataset, multiple cycles: sequential colormap (viridis) by cycle number with colorbar.
  Charge and discharge of the same cycle share the SAME color (literature convention);
  optional dashed line for discharge. Never use red/green to distinguish charge/discharge.
- Multiple datasets: Okabe-Ito colorblind-safe palette.
- Export standard: SVG and PNG at 600 DPI, always white background.
"""

from __future__ import annotations

import logging
from typing import Any

from bokeh.models import ColorBar, LinearAxis, LinearColorMapper, Plot
from bokeh.palettes import viridis

logger = logging.getLogger(__name__)

# Okabe-Ito colorblind-safe palette (8 colors)
OKABE_ITO_PALETTE: list[str] = [
    "#0072B2",  # Blue
    "#D55E00",  # Vermillion
    "#009E73",  # Bluish green
    "#E69F00",  # Orange
    "#56B4E9",  # Sky blue
    "#CC79A7",  # Reddish purple
    "#F0E442",  # Yellow
    "#000000",  # Black
]

# Typography & sizing
PLOT_FONT_FAMILY = "Arial, Helvetica, sans-serif"
AXIS_LABEL_FONT_SIZE = "12pt"
TICK_LABEL_FONT_SIZE = "10pt"
LEGEND_FONT_SIZE = "9pt"
TITLE_FONT_SIZE = "12pt"

# Line and spine styling
DEFAULT_LINE_WIDTH = 1.5
AXIS_LINE_WIDTH = 1.0
MAJOR_TICK_IN = 5
MINOR_TICK_IN = 3

# Step dash styles (charge solid, discharge dashed)
CHARGE_LINE_DASH: str = "solid"
DISCHARGE_LINE_DASH: str | list[int] = [5, 4]


def get_dataset_color(index: int) -> str:
    """Return an Okabe-Ito color for a dataset index."""
    return OKABE_ITO_PALETTE[index % len(OKABE_ITO_PALETTE)]


def get_cycle_palette(n_cycles: int) -> list[str]:
    """Sample a list of n hex colors from the viridis colormap."""
    if n_cycles <= 1:
        return [viridis(256)[128]]
    if n_cycles <= 256:
        raw = viridis(256)
        step = (len(raw) - 1) / (n_cycles - 1)
        return [raw[round(i * step)] for i in range(n_cycles)]
    return list(viridis(256))


def get_cycle_color(cycle: int, min_cycle: int = 1, max_cycle: int = 100) -> str:
    """Sample a single color for a cycle from viridis colormap."""
    if max_cycle <= min_cycle:
        return viridis(256)[128]
    fraction = max(0.0, min(1.0, (cycle - min_cycle) / (max_cycle - min_cycle)))
    idx = round(fraction * 255)
    return viridis(256)[idx]


def create_cycle_colorbar(
    min_cycle: int = 1,
    max_cycle: int = 100,
    title: str = "Cycle",
) -> ColorBar:
    """Create a publication-standard Bokeh colorbar for cycle numbers."""
    color_mapper = LinearColorMapper(palette=viridis(256), low=min_cycle, high=max_cycle)
    color_bar = ColorBar(
        color_mapper=color_mapper,
        title=title,
        title_text_font=PLOT_FONT_FAMILY,
        title_text_font_size=LEGEND_FONT_SIZE,
        title_text_font_style="normal",
        major_label_text_font=PLOT_FONT_FAMILY,
        major_label_text_font_size=TICK_LABEL_FONT_SIZE,
        major_tick_in=4,
        major_tick_out=0,
        minor_tick_in=2,
        minor_tick_out=0,
        major_tick_line_color="#000000",
        minor_tick_line_color="#000000",
        background_fill_color="#ffffff",
        border_line_color="#000000",
        width=15,
        location=(0, 0),
    )
    return color_bar


def apply_publication_theme(
    fig: Plot,
    show_grid: bool = False,
    mirrored_axes: bool = True,
    title: str | None = None,
) -> Plot:
    """Apply the 'Clean laboratory' publication standard style to a Bokeh figure.

    - Pure white background (#ffffff)
    - Full box (mirrored top and right spines)
    - Inward ticks with minor ticks, no ticks pointing outside
    - Helvetica/Arial typography (12pt axis labels, 10pt ticks, 9pt legend)
    - Gridlines off by default (clean toggleable)
    - Line widths ~1.5pt
    """
    # 1. Canvas & plot area background
    fig.background_fill_color = "#ffffff"
    fig.border_fill_color = "#ffffff"
    fig.outline_line_color = "#000000"
    fig.outline_line_width = AXIS_LINE_WIDTH

    if title:
        fig.title.text = title
        fig.title.text_font = PLOT_FONT_FAMILY
        fig.title.text_font_size = TITLE_FONT_SIZE
        fig.title.text_font_style = "normal"
        fig.title.text_color = "#000000"

    # 2. X and Y axes styling
    for ax in [fig.xaxis, fig.yaxis]:
        ax.major_tick_in = MAJOR_TICK_IN
        ax.major_tick_out = 0
        ax.minor_tick_in = MINOR_TICK_IN
        ax.minor_tick_out = 0
        ax.axis_line_color = "#000000"
        ax.axis_line_width = AXIS_LINE_WIDTH
        ax.major_tick_line_color = "#000000"
        ax.minor_tick_line_color = "#000000"
        ax.axis_label_text_font = PLOT_FONT_FAMILY
        ax.axis_label_text_font_size = AXIS_LABEL_FONT_SIZE
        ax.axis_label_text_font_style = "normal"
        ax.axis_label_text_color = "#000000"
        ax.major_label_text_font = PLOT_FONT_FAMILY
        ax.major_label_text_font_size = TICK_LABEL_FONT_SIZE
        ax.major_label_text_font_style = "normal"
        ax.major_label_text_color = "#000000"

    # 3. Mirrored axes (full box enclosing the plot area)
    if mirrored_axes:
        # Check if already added to avoid duplicate axes on re-runs
        has_top_mirror = any(
            isinstance(a, LinearAxis) and getattr(a, "name", "") == "mirror_top"
            for a in fig.above
        )
        if not has_top_mirror:
            top_axis = LinearAxis(
                name="mirror_top",
                major_tick_in=MAJOR_TICK_IN,
                major_tick_out=0,
                minor_tick_in=MINOR_TICK_IN,
                minor_tick_out=0,
                axis_line_color="#000000",
                axis_line_width=AXIS_LINE_WIDTH,
                major_tick_line_color="#000000",
                minor_tick_line_color="#000000",
                axis_label_text_font=PLOT_FONT_FAMILY,
                major_label_text_font=PLOT_FONT_FAMILY,
                major_label_text_font_size="0pt",
                axis_label_text_font_size="0pt",
            )
            fig.add_layout(top_axis, "above")

        has_right_mirror = any(
            isinstance(a, LinearAxis) and getattr(a, "name", "") == "mirror_right"
            for a in fig.right
        )
        if not has_right_mirror:
            right_axis = LinearAxis(
                name="mirror_right",
                major_tick_in=MAJOR_TICK_IN,
                major_tick_out=0,
                minor_tick_in=MINOR_TICK_IN,
                minor_tick_out=0,
                axis_line_color="#000000",
                axis_line_width=AXIS_LINE_WIDTH,
                major_tick_line_color="#000000",
                minor_tick_line_color="#000000",
                axis_label_text_font=PLOT_FONT_FAMILY,
                major_label_text_font=PLOT_FONT_FAMILY,
                major_label_text_font_size="0pt",
                axis_label_text_font_size="0pt",
            )
            fig.add_layout(right_axis, "right")

    # 4. Gridlines
    fig.xgrid.visible = show_grid
    fig.ygrid.visible = show_grid
    if show_grid:
        fig.xgrid.grid_line_color = "#cbd5e1"
        fig.ygrid.grid_line_color = "#cbd5e1"
        fig.xgrid.grid_line_dash = [3, 3]
        fig.ygrid.grid_line_dash = [3, 3]
        fig.xgrid.grid_line_alpha = 0.5
        fig.ygrid.grid_line_alpha = 0.5

    # 5. Legends
    if fig.legend:
        for leg in fig.legend:
            leg.background_fill_color = "#ffffff"
            leg.border_line_color = "#e2e8f0"
            leg.label_text_font = PLOT_FONT_FAMILY
            leg.label_text_font_size = LEGEND_FONT_SIZE
            leg.label_text_color = "#000000"

    # 6. Toolbar & tools
    fig.toolbar.logo = None
    fig.toolbar.autohide = True

    return fig


def apply_plotly_publication_theme(fig: Any, show_grid: bool = False) -> Any:
    """Apply publication styling to a Plotly figure if Plotly is used."""
    fig.update_layout(
        template="simple_white",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        font={"family": PLOT_FONT_FAMILY, "size": 12, "color": "#000000"},
        legend={
            "font": {"size": 9, "color": "#000000"},
            "bgcolor": "#ffffff",
            "bordercolor": "#e2e8f0",
            "borderwidth": 1,
        },
        margin={"l": 60, "r": 40, "t": 40, "b": 50},
    )
    fig.update_xaxes(
        mirror=True,
        ticks="inside",
        ticklen=5,
        tickwidth=1,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
        title_font={"size": 12},
        tickfont={"size": 10},
    )
    fig.update_yaxes(
        mirror=True,
        ticks="inside",
        ticklen=5,
        tickwidth=1,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
        title_font={"size": 12},
        tickfont={"size": 10},
    )
    return fig
