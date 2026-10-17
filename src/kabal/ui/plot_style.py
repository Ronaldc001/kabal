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
import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import plotly.graph_objects as go
from bokeh.models import ColorBar, LinearAxis, LinearColorMapper, Plot
from bokeh.palettes import viridis

from kabal.core.analysis.dqdv import DQDVTraceData
from kabal.core.analysis.efficiency import CRateBlock, CycleSummaryRow
from kabal.core.analysis.profiles import ProfileTraceData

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
DEFAULT_LINE_WIDTH = 2.0
AXIS_LINE_WIDTH = 1.0
MAJOR_TICK_IN = 5
MINOR_TICK_IN = 3

# Screen vs publication export styling (Phase 8e)
EXPORT_LINE_WIDTH = 1.5
EXPORT_AXIS_FONT_PX = 16.0   # 12 pt at 96 DPI
EXPORT_TICK_FONT_PX = 13.33  # 10 pt at 96 DPI
EXPORT_LEGEND_FONT_PX = 12.0 # 9 pt
EXPORT_TITLE_FONT_PX = 16.0  # 12 pt
EXPORT_TICK_LEN = 5
EXPORT_TICK_WIDTH = 1.0

SCREEN_LINE_WIDTH = 2.0
SCREEN_AXIS_FONT_PX = 16.0
SCREEN_TICK_FONT_PX = 14.0
SCREEN_LEGEND_FONT_PX = 13.0
SCREEN_TITLE_FONT_PX = 16.0
SCREEN_TICK_LEN = 8
SCREEN_TICK_WIDTH = 1.2

# Step dash styles (charge solid, discharge dashed)
CHARGE_LINE_DASH: str = "solid"
DISCHARGE_LINE_DASH: str | list[int] = [5, 4]


# Truncated viridis palette at ~0.9 (230 of 256 colors) per Phase 5 adjustment 3
# Prevents high-cycle traces from rendering as pale yellow on white background
VIRIDIS_TRUNCATED: list[str] = list(viridis(256)[:230])
PLOTLY_VIRIDIS_TRUNCATED: list[list[float | str]] = [
    [i / (len(VIRIDIS_TRUNCATED) - 1), col]
    for i, col in enumerate(VIRIDIS_TRUNCATED)
]


def get_dataset_color(index: int) -> str:
    """Return an Okabe-Ito color for a dataset index."""
    return OKABE_ITO_PALETTE[index % len(OKABE_ITO_PALETTE)]


def get_cycle_palette(n_cycles: int) -> list[str]:
    """Sample a list of n hex colors from the truncated viridis colormap."""
    if n_cycles <= 1:
        return [VIRIDIS_TRUNCATED[len(VIRIDIS_TRUNCATED) // 2]]
    if n_cycles <= len(VIRIDIS_TRUNCATED):
        step = (len(VIRIDIS_TRUNCATED) - 1) / (n_cycles - 1)
        return [VIRIDIS_TRUNCATED[round(i * step)] for i in range(n_cycles)]
    return list(VIRIDIS_TRUNCATED)


def get_cycle_color(cycle: int, min_cycle: int = 1, max_cycle: int = 100) -> str:
    """Sample a single color for a cycle from truncated viridis colormap."""
    if max_cycle <= min_cycle:
        return VIRIDIS_TRUNCATED[len(VIRIDIS_TRUNCATED) // 2]
    fraction = max(0.0, min(1.0, (cycle - min_cycle) / (max_cycle - min_cycle)))
    idx = round(fraction * (len(VIRIDIS_TRUNCATED) - 1))
    return VIRIDIS_TRUNCATED[idx]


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


def _format_half_cycle_style_key(traces: Sequence[Any]) -> str | None:
    """Format style key string showing only half-cycles actually present in traces."""
    has_charge = any(getattr(t, "direction", "") == "charge" for t in traces)
    has_discharge = any(getattr(t, "direction", "") == "discharge" for t in traces)
    if has_charge and has_discharge:
        return "<b>—</b> Charge &nbsp;&nbsp; <b>- -</b> Discharge"
    if has_charge:
        return "<b>—</b> Charge"
    if has_discharge:
        return "<b>- -</b> Discharge"
    return None


def format_plot_legend_name(full_name: str, max_len: int = 32) -> str:
    """Format plot legend name with ellipsis if exceeding max length."""
    if len(full_name) <= max_len:
        return full_name
    return full_name[: max_len - 1] + "…"


def build_profile_figure(
    traces: list[ProfileTraceData],
    is_single_exp: bool = True,
    mode: str = "nominal",
    show_grid: bool = False,
    use_webgl: bool = False,
    physical_width_cm: float = 8.5,
    aspect_ratio: float = 1.33,
    is_export: bool = False,
    reference_label: str | None = None,
    reference_electrode: str | None = None,
    title: str | None = None,
    comparison_info: list[dict[str, Any]] | None = None,
    cycle_label: str | None = None,
    uirevision: Any = None,
    is_dashboard: bool = False,
) -> go.Figure:
    """Build a publication-standard Plotly figure for charge/discharge profiles.

    Per Phase 8e Requirements:
    1. Color integrity: single experiment = Viridis colormap by cycle; comparison = Okabe-Ito palette.
    2. Physical size: width_px = round(width_cm / 2.54 * 96), height_px = round(width_px / aspect_ratio).
    3. Line dash: charge solid, discharge dashed.
    4. Traces: 100% vector go.Scatter on export (no embedded raster <image>).
    5. Style key: shows only the half-cycles actually plotted.
    6. Screen vs export styling: ~2px lines, ~14px axis fonts, ~12px ticks on screen.
    """
    fig = go.Figure()

    # Dimension calculation
    if is_export:
        plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
        plot_h = max(200, round(plot_w / max(0.5, aspect_ratio)))
    else:
        # On-screen WYSIWYG matching publication figure shape
        plot_h = 520
        plot_w = max(280, round(plot_h * aspect_ratio))

    # Typography & lines (Screen vs publication export)
    if is_export:
        line_w = EXPORT_LINE_WIDTH
        title_font_px = EXPORT_TITLE_FONT_PX
        axis_font_px = EXPORT_AXIS_FONT_PX
        tick_font_px = EXPORT_TICK_FONT_PX
        legend_font_px = EXPORT_LEGEND_FONT_PX
        tick_len = EXPORT_TICK_LEN
        tick_w = EXPORT_TICK_WIDTH
    else:
        line_w = SCREEN_LINE_WIDTH
        title_font_px = SCREEN_TITLE_FONT_PX
        axis_font_px = SCREEN_AXIS_FONT_PX
        tick_font_px = SCREEN_TICK_FONT_PX
        legend_font_px = SCREEN_LEGEND_FONT_PX
        tick_len = SCREEN_TICK_LEN
        tick_w = SCREEN_TICK_WIDTH

    # Axis titles
    if mode == "specific":
        x_title = f"Specific Capacity (mAh/g [ref: {reference_label}])" if reference_label else "Specific Capacity (mAh/g)"
    elif mode == "areal":
        x_title = "Areal Capacity (mAh/cm²)"
    else:
        x_title = "Capacity (mAh)"

    if reference_electrode and reference_electrode.strip():
        y_title = f"Voltage (V vs {reference_electrode.strip()})"
    else:
        y_title = "Voltage (V)"

    unit_str = "mAh" if mode == "nominal" else ("mAh/g" if mode == "specific" else "mAh/cm²")

    # Autoscale calculation including negative voltages
    if traces and any(len(t.voltage_V) > 0 for t in traces):
        valid_traces = [t for t in traces if len(t.voltage_V) > 0]
        min_v = float(min(np.min(t.voltage_V) for t in valid_traces))
        max_v = float(max(np.max(t.voltage_V) for t in valid_traces))
        v_span = max(0.1, max_v - min_v)
        y_range = [min_v - 0.05 * v_span, max_v + 0.05 * v_span]

        max_q = float(max(np.max(t.capacity_display) for t in valid_traces))
        x_range = [0.0, max(0.0001, max_q * 1.05)]
    else:
        y_range = [-1.0, 5.0]
        x_range = [0.0, 1.0]

    # Select trace class: for export ALWAYS go.Scatter (vector); on screen go.Scatter unless use_webgl
    scatter_cls = go.Scatter if (is_export or not use_webgl) else go.Scattergl

    # Populate traces
    annotations: list[dict[str, Any]] = []

    if is_single_exp:
        # Single experiment: Viridis by cycle with ColorBar
        cycles = [t.cycle for t in traces] if traces else [1]
        min_c = min(cycles) if cycles else 1
        max_c = max(cycles) if cycles else 1

        for t in traces:
            color = get_cycle_color(t.cycle, min_c, max_c)
            dash_style = "solid" if t.direction == "charge" else "dash"
            custom_data = np.column_stack([
                np.full(len(t.voltage_V), t.display_name),
                np.full(len(t.voltage_V), t.cycle),
                np.full(len(t.voltage_V), t.direction),
                np.full(len(t.voltage_V), unit_str),
            ]) if len(t.voltage_V) > 0 else None

            fig.add_trace(
                scatter_cls(
                    x=t.capacity_display,
                    y=t.voltage_V,
                    mode="lines",
                    line={"color": color, "width": line_w, "dash": dash_style},
                    showlegend=False,
                    customdata=custom_data,
                    hovertemplate=(
                        "<b>%{customdata[0]}</b><br>"
                        "Cycle %{customdata[1]} · %{customdata[2]}<br>"
                        "Capacity: %{x:.4f} %{customdata[3]}<br>"
                        "Voltage: %{y:.4f} V<extra></extra>"
                    ),
                )
            )

        # Add continuous ColorBar for cycle progression (if more than 1 cycle)
        if max_c > min_c:
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="markers",
                    marker={
                        "colorscale": PLOTLY_VIRIDIS_TRUNCATED,
                        "cmin": min_c,
                        "cmax": max_c,
                        "colorbar": {
                            "title": {
                                "text": "Cycle",
                                "side": "top",
                                "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px},
                            },
                            "tickfont": {"family": PLOT_FONT_FAMILY, "size": tick_font_px},
                            "thickness": 14,
                            "len": 0.80,
                            "y": 0.46,
                            "yanchor": "middle",
                            "outlinewidth": 1,
                            "outlinecolor": "#000000",
                            "xpad": 8,
                            "ypad": 12,
                        },
                        "showscale": True,
                    },
                    showlegend=False,
                    hoverinfo="none",
                )
            )

        # Style key for single experiment placed inside plot area at top-left
        single_key = _format_half_cycle_style_key(traces)
        if single_key:
            annotations.append(
                {
                    "text": single_key,
                    "showarrow": False,
                    "xref": "paper",
                    "yref": "paper",
                    "x": 0.01,
                    "y": 0.99,
                    "xanchor": "left",
                    "yanchor": "top",
                    "bgcolor": "rgba(255, 255, 255, 0.8)",
                    "bordercolor": "#e3e1dc",
                    "borderwidth": 1,
                    "borderpad": 4,
                    "font": {"family": PLOT_FONT_FAMILY, "size": 12, "color": "#475569"},
                }
            )

    else:
        # Multiple experiments: Okabe-Ito palette per experiment, legendgroup
        seen_exp_legend: set[str] = set()

        # If comparison_info provided, use its sequence to preserve stable colors
        if comparison_info:
            exp_order = [str(info.get("experiment_id", "")) for info in comparison_info]
            exp_name_map = {str(info.get("experiment_id", "")): str(info.get("display_name", "")) for info in comparison_info if info.get("display_name")}
        else:
            exp_order = list(dict.fromkeys(t.experiment_id for t in traces))
            exp_name_map = {}

        for t in traces:
            exp_idx = exp_order.index(t.experiment_id) if t.experiment_id in exp_order else 0
            color = get_dataset_color(exp_idx)
            dash_style = "solid" if t.direction == "charge" else "dash"
            show_leg = t.experiment_id not in seen_exp_legend
            if show_leg:
                seen_exp_legend.add(t.experiment_id)

            exp_display = exp_name_map.get(t.experiment_id) or t.display_name

            custom_data = np.column_stack([
                np.full(len(t.voltage_V), exp_display),
                np.full(len(t.voltage_V), t.cycle),
                np.full(len(t.voltage_V), t.direction),
                np.full(len(t.voltage_V), unit_str),
            ]) if len(t.voltage_V) > 0 else None

            if is_dashboard:
                show_leg = False

            fig.add_trace(
                scatter_cls(
                    x=t.capacity_display,
                    y=t.voltage_V,
                    mode="lines",
                    line={"color": color, "width": line_w, "dash": dash_style},
                    name=format_plot_legend_name(exp_display),
                    legendgroup=t.experiment_id,
                    showlegend=show_leg,
                    customdata=custom_data,
                    hovertemplate=(
                        "<b>%{customdata[0]}</b><br>"
                        "Cycle %{customdata[1]} · %{customdata[2]}<br>"
                        "Capacity: %{x:.4f} %{customdata[3]}<br>"
                        "Voltage: %{y:.4f} V<extra></extra>"
                    ),
                )
            )

        # For comparison experiments that lack traces for this cycle/filter, show '(no cycle N)' in legend
        if comparison_info and not is_dashboard:
            for idx, info in enumerate(comparison_info):
                eid = str(info.get("experiment_id", ""))
                dname = info.get("display_name") or eid
                if eid not in seen_exp_legend:
                    color = get_dataset_color(idx)
                    missing_name = f"{dname} (no cycle {cycle_label})" if cycle_label else f"{dname} (no matching cycles)"
                    fig.add_trace(
                        go.Scatter(
                            x=[None],
                            y=[None],
                            mode="lines",
                            line={"color": color, "width": line_w, "dash": "solid"},
                            name=format_plot_legend_name(missing_name),
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )

        # Style key merged into legend title (or thin annotation in dashboard mode)
        multi_key = _format_half_cycle_style_key(traces)
        if is_dashboard and multi_key:
            annotations.append({
                "x": 0.02,
                "y": 0.98,
                "xref": "paper",
                "yref": "paper",
                "xanchor": "left",
                "yanchor": "top",
                "text": multi_key,
                "font": {"family": PLOT_FONT_FAMILY, "size": 11, "color": "#475569"},
                "showarrow": False,
                "bgcolor": "rgba(255, 255, 255, 0.8)",
                "bordercolor": "#e3e1dc",
                "borderwidth": 1,
                "borderpad": 3,
            })

    # Layout styling with Clean Laboratory publication standard
    has_colorbar = is_single_exp and (max_c > min_c)
    right_margin = 75 if has_colorbar else 25
    top_margin = 32 if has_colorbar else 15
    layout_kwargs: dict[str, Any] = {
        "template": "simple_white",
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "font": {"family": PLOT_FONT_FAMILY, "color": "#000000"},
        "title": {
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        } if title else None,
        "margin": {"l": 65, "r": right_margin, "t": top_margin, "b": 55},
        "annotations": annotations,
        "showlegend": (not is_single_exp and not is_dashboard),
        "legend": {
            "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#000000"},
            "title": {
                "text": multi_key,
                "side": "left",
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#475569"},
            } if (not is_single_exp and not is_dashboard and multi_key) else None,
            "bgcolor": "rgba(255, 255, 255, 0.8)",
            "bordercolor": "#e3e1dc",
            "borderwidth": 1,
            "orientation": "h",
            "x": 0.01,
            "y": 0.99,
            "xanchor": "left",
            "yanchor": "top",
        },
    }
    if is_export:
        plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
        plot_h = max(200, round(plot_w / max(0.5, aspect_ratio)))
        layout_kwargs.update({"width": plot_w, "height": plot_h, "autosize": False})
    else:
        layout_kwargs.update({"autosize": True})

    if uirevision is not None:
        layout_kwargs["uirevision"] = uirevision

    fig.update_layout(**layout_kwargs)

    # Full box mirrored axes with inward ticks
    fig.update_xaxes(
        title={"text": x_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        range=x_range,
        automargin=True,
        mirror=True,
        ticks="inside",
        ticklen=tick_len,
        tickwidth=tick_w,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
    )

    fig.update_yaxes(
        title={"text": y_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        range=y_range,
        automargin=True,
        mirror=True,
        ticks="inside",
        ticklen=tick_len,
        tickwidth=tick_w,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
    )

    from kabal.logging import log_plotly_figure_metrics
    log_plotly_figure_metrics(fig, f"Voltage profile ({'single' if is_single_exp else 'multi'})")

    return fig


def build_dqdv_figure(
    traces: list[DQDVTraceData],
    is_single_exp: bool = True,
    mode: str = "nominal",
    show_grid: bool = False,
    show_raw_overlay: bool = False,
    show_peaks: bool = False,
    discharge_negative: bool = True,
    use_webgl: bool = False,
    physical_width_cm: float = 8.5,
    aspect_ratio: float = 1.33,
    is_export: bool = False,
    reference_label: str | None = None,
    reference_electrode: str | None = None,
    title: str | None = None,
    comparison_info: list[dict[str, Any]] | None = None,
    cycle_label: str | None = None,
    uirevision: Any = None,
    is_dashboard: bool = False,
) -> go.Figure:
    """Build a publication-standard Plotly figure for differential capacity (dQ/dV).

    Per Phase 6 Requirements:
    1. Axes: x = Voltage (V), including negative voltages (e.g. -0.6 to 2.4 V vs Li-In); never clipped at 0.
       y = dQ/dV in current mode units (nominal mAh/V, specific mAh·g⁻¹·V⁻¹, areal mAh·cm⁻²·V⁻¹).
    2. Honesty about smoothing: raw (unsmoothed) dQ/dV overlaid in light grey behind smoothed curve.
    3. Traces: 100% vector go.Scatter on export (no embedded raster <image>).
    4. Single experiment: Viridis colormap by cycle with colorbar.
    5. Multiple experiments: Okabe-Ito colorblind palette per experiment.
    6. Peak detection: diamond markers on detected peaks when enabled.
    7. WYSIWYG shape: on-screen adopts chosen aspect_ratio preset matching publication style.
    """
    fig = go.Figure()

    # Dimension calculation
    if is_export:
        plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
        plot_h = max(200, round(plot_w / max(0.5, aspect_ratio)))
    else:
        plot_h = 520
        plot_w = max(280, round(plot_h * aspect_ratio))

    # Typography & lines (Screen vs publication export)
    if is_export:
        line_w = EXPORT_LINE_WIDTH
        title_font_px = EXPORT_TITLE_FONT_PX
        axis_font_px = EXPORT_AXIS_FONT_PX
        tick_font_px = EXPORT_TICK_FONT_PX
        legend_font_px = EXPORT_LEGEND_FONT_PX
        tick_len = EXPORT_TICK_LEN
        tick_w = EXPORT_TICK_WIDTH
    else:
        line_w = SCREEN_LINE_WIDTH
        title_font_px = SCREEN_TITLE_FONT_PX
        axis_font_px = SCREEN_AXIS_FONT_PX
        tick_font_px = SCREEN_TICK_FONT_PX
        legend_font_px = SCREEN_LEGEND_FONT_PX
        tick_len = SCREEN_TICK_LEN
        tick_w = SCREEN_TICK_WIDTH

    # Axis titles
    if reference_electrode and reference_electrode.strip():
        x_title = f"Voltage (V vs {reference_electrode.strip()})"
    else:
        x_title = "Voltage (V)"
    if mode == "specific":
        y_title = f"dQ/dV (mAh·g⁻¹·V⁻¹ [ref: {reference_label}])" if reference_label else "dQ/dV (mAh·g⁻¹·V⁻¹)"
    elif mode == "areal":
        y_title = "dQ/dV (mAh·cm⁻²·V⁻¹)"
    else:
        y_title = "dQ/dV (mAh/V)"

    unit_str = "mAh/V" if mode == "nominal" else ("mAh·g⁻¹·V⁻¹" if mode == "specific" else "mAh·cm⁻²·V⁻¹")

    # Autoscale calculation including negative voltages
    if traces and any(len(t.voltage_V) > 0 for t in traces):
        valid_traces = [t for t in traces if len(t.voltage_V) > 0]
        min_v = float(min(np.min(t.voltage_V) for t in valid_traces))
        max_v = float(max(np.max(t.voltage_V) for t in valid_traces))
        v_span = max(0.05, max_v - min_v)
        x_range = [min_v - 0.05 * v_span, max_v + 0.05 * v_span]

        # Y-range considering smoothed (and raw if overlay is active)
        all_y_min = []
        all_y_max = []
        for t in valid_traces:
            all_y_min.append(float(np.min(t.dq_dv)))
            all_y_max.append(float(np.max(t.dq_dv)))
            if show_raw_overlay and len(t.dq_dv_raw) > 0:
                all_y_min.append(float(np.min(t.dq_dv_raw)))
                all_y_max.append(float(np.max(t.dq_dv_raw)))

        min_y = min(all_y_min)
        max_y = max(all_y_max)
        y_span = max(0.01, max_y - min_y)
        y_range = [min_y - 0.05 * y_span, max_y + 0.05 * y_span]
    else:
        x_range = [-1.0, 4.0]
        y_range = [-1.0, 10.0]

    # Select trace class: for export ALWAYS go.Scatter (vector); on screen go.Scatter unless use_webgl
    scatter_cls = go.Scatter if (is_export or not use_webgl) else go.Scattergl

    annotations: list[dict[str, Any]] = []

    unique_cycles = {t.cycle for t in traces} if traces else set()
    is_single_cycle = is_single_exp and (len(unique_cycles) == 1)

    if show_peaks and not is_single_cycle and traces:
        annotations.append(
            {
                "text": "Select one cycle to show peaks",
                "showarrow": False,
                "xref": "paper",
                "yref": "paper",
                "x": 0.01,
                "y": 0.05,
                "xanchor": "left",
                "yanchor": "bottom",
                "bgcolor": "rgba(255, 255, 255, 0.85)",
                "bordercolor": "#cbd5e1",
                "borderwidth": 1,
                "borderpad": 4,
                "font": {"family": PLOT_FONT_FAMILY, "size": 11, "color": "#64748b"},
            }
        )

    # 1. Raw unsmoothed overlay (if requested)
    if show_raw_overlay:
        for t in traces:
            if len(t.voltage_V) == 0 or len(t.dq_dv_raw) == 0:
                continue
            fig.add_trace(
                scatter_cls(
                    x=t.voltage_V,
                    y=t.dq_dv_raw,
                    mode="lines",
                    line={"color": "#cbd5e1", "width": 1.0, "dash": "solid"},
                    showlegend=False,
                    hoverinfo="skip",
                )
            )

    # 2. Smoothed curves
    if is_single_exp:
        cycles = [t.cycle for t in traces] if traces else [1]
        min_c = min(cycles) if cycles else 1
        max_c = max(cycles) if cycles else 1

        for t in traces:
            if len(t.voltage_V) == 0:
                continue
            color = get_cycle_color(t.cycle, min_c, max_c)
            dash_style = "solid" if t.direction == "charge" else "dash"
            custom_data = np.column_stack([
                np.full(len(t.voltage_V), t.display_name),
                np.full(len(t.voltage_V), t.cycle),
                np.full(len(t.voltage_V), t.direction),
                np.full(len(t.voltage_V), unit_str),
            ])

            fig.add_trace(
                scatter_cls(
                    x=t.voltage_V,
                    y=t.dq_dv,
                    mode="lines",
                    line={"color": color, "width": line_w, "dash": dash_style},
                    showlegend=False,
                    customdata=custom_data,
                    hovertemplate=(
                        "<b>%{customdata[0]}</b><br>"
                        "Cycle %{customdata[1]} · %{customdata[2]}<br>"
                        "Voltage: %{x:.4f} V<br>"
                        "dQ/dV: %{y:.4f} %{customdata[3]}<extra></extra>"
                    ),
                )
            )

            # Peak markers (only when single cycle shown)
            if show_peaks and is_single_cycle and t.peaks:
                p_v = [p.voltage_V for p in t.peaks]
                p_y = [p.height for p in t.peaks]
                fig.add_trace(
                    go.Scatter(
                        x=p_v,
                        y=p_y,
                        mode="markers",
                        marker={
                            "symbol": "diamond",
                            "size": 8,
                            "color": color,
                            "line": {"color": "#0f172a", "width": 1},
                        },
                        showlegend=False,
                        customdata=np.column_stack([
                            np.full(len(p_v), t.cycle),
                            np.full(len(p_v), t.direction),
                            np.full(len(p_v), unit_str),
                        ]),
                        hovertemplate=(
                            "<b>Peak (Cycle %{customdata[0]} · %{customdata[1]})</b><br>"
                            "Voltage: %{x:.4f} V<br>"
                            "dQ/dV: %{y:.4f} %{customdata[2]}<extra></extra>"
                        ),
                    )
                )

        # Continuous ColorBar for single experiment
        if max_c > min_c:
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="markers",
                    marker={
                        "colorscale": PLOTLY_VIRIDIS_TRUNCATED,
                        "cmin": min_c,
                        "cmax": max_c,
                        "colorbar": {
                            "title": {
                                "text": "Cycle",
                                "side": "top",
                                "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px},
                            },
                            "tickfont": {"family": PLOT_FONT_FAMILY, "size": tick_font_px},
                            "thickness": 14,
                            "len": 0.80,
                            "y": 0.46,
                            "yanchor": "middle",
                            "outlinewidth": 1,
                            "outlinecolor": "#000000",
                            "xpad": 8,
                            "ypad": 12,
                        },
                        "showscale": True,
                    },
                    showlegend=False,
                    hoverinfo="none",
                )
            )

        # Style key for single experiment placed inside plot area at top-left
        single_key = _format_half_cycle_style_key(traces)
        if single_key:
            annotations.append(
                {
                    "text": single_key,
                    "showarrow": False,
                    "xref": "paper",
                    "yref": "paper",
                    "x": 0.01,
                    "y": 0.99,
                    "xanchor": "left",
                    "yanchor": "top",
                    "bgcolor": "rgba(255, 255, 255, 0.8)",
                    "bordercolor": "#e3e1dc",
                    "borderwidth": 1,
                    "borderpad": 4,
                    "font": {"family": PLOT_FONT_FAMILY, "size": 12, "color": "#475569"},
                }
            )

    else:
        # Multiple experiments: Okabe-Ito palette per experiment, legendgroup
        seen_exp_legend: set[str] = set()

        if comparison_info:
            exp_order = [str(info.get("experiment_id", "")) for info in comparison_info]
            exp_name_map = {
                str(info.get("experiment_id", "")): str(info.get("display_name", ""))
                for info in comparison_info
                if info.get("display_name")
            }
        else:
            exp_order = list(dict.fromkeys(t.experiment_id for t in traces))
            exp_name_map = {}

        for t in traces:
            if len(t.voltage_V) == 0:
                continue
            exp_idx = exp_order.index(t.experiment_id) if t.experiment_id in exp_order else 0
            color = get_dataset_color(exp_idx)
            dash_style = "solid" if t.direction == "charge" else "dash"
            show_leg = t.experiment_id not in seen_exp_legend
            if show_leg:
                seen_exp_legend.add(t.experiment_id)

            exp_display = exp_name_map.get(t.experiment_id) or t.display_name
            custom_data = np.column_stack([
                np.full(len(t.voltage_V), exp_display),
                np.full(len(t.voltage_V), t.cycle),
                np.full(len(t.voltage_V), t.direction),
                np.full(len(t.voltage_V), unit_str),
            ])

            if is_dashboard:
                show_leg = False

            fig.add_trace(
                scatter_cls(
                    x=t.voltage_V,
                    y=t.dq_dv,
                    mode="lines",
                    line={"color": color, "width": line_w, "dash": dash_style},
                    name=format_plot_legend_name(exp_display),
                    legendgroup=t.experiment_id,
                    showlegend=show_leg,
                    customdata=custom_data,
                    hovertemplate=(
                        "<b>%{customdata[0]}</b><br>"
                        "Cycle %{customdata[1]} · %{customdata[2]}<br>"
                        "Voltage: %{x:.4f} V<br>"
                        "dQ/dV: %{y:.4f} %{customdata[3]}<extra></extra>"
                    ),
                )
            )

            # Peak markers (only when single cycle shown)
            if show_peaks and is_single_cycle and t.peaks:
                p_v = [p.voltage_V for p in t.peaks]
                p_y = [p.height for p in t.peaks]
                fig.add_trace(
                    go.Scatter(
                        x=p_v,
                        y=p_y,
                        mode="markers",
                        marker={
                            "symbol": "diamond",
                            "size": 8,
                            "color": color,
                            "line": {"color": "#0f172a", "width": 1},
                        },
                        legendgroup=t.experiment_id,
                        showlegend=False,
                        customdata=np.column_stack([
                            np.full(len(p_v), exp_display),
                            np.full(len(p_v), t.cycle),
                            np.full(len(p_v), t.direction),
                            np.full(len(p_v), unit_str),
                        ]),
                        hovertemplate=(
                            "<b>Peak: %{customdata[0]} (Cycle %{customdata[1]} · %{customdata[2]})</b><br>"
                            "Voltage: %{x:.4f} V<br>"
                            "dQ/dV: %{y:.4f} %{customdata[3]}<extra></extra>"
                        ),
                    )
                )

        if comparison_info and not is_dashboard:
            for idx, info in enumerate(comparison_info):
                eid = str(info.get("experiment_id", ""))
                dname = info.get("display_name") or eid
                if eid not in seen_exp_legend:
                    color = get_dataset_color(idx)
                    missing_name = f"{dname} (no cycle {cycle_label})" if cycle_label else f"{dname} (no matching cycles)"
                    fig.add_trace(
                        go.Scatter(
                            x=[None],
                            y=[None],
                            mode="lines",
                            line={"color": color, "width": line_w, "dash": "solid"},
                            name=format_plot_legend_name(missing_name),
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )

        # Style key merged into legend title (or thin annotation in dashboard mode)
        multi_key = _format_half_cycle_style_key(traces)
        if is_dashboard and multi_key:
            annotations.append({
                "x": 0.02,
                "y": 0.98,
                "xref": "paper",
                "yref": "paper",
                "xanchor": "left",
                "yanchor": "top",
                "text": multi_key,
                "font": {"family": PLOT_FONT_FAMILY, "size": 11, "color": "#475569"},
                "showarrow": False,
                "bgcolor": "rgba(255, 255, 255, 0.8)",
                "bordercolor": "#e3e1dc",
                "borderwidth": 1,
                "borderpad": 3,
            })

    # Layout styling with Clean Laboratory publication standard
    has_colorbar = is_single_exp and (max_c > min_c)
    right_margin = 75 if has_colorbar else 25
    top_margin = 32 if has_colorbar else 15
    layout_kwargs: dict[str, Any] = {
        "template": "simple_white",
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "font": {"family": PLOT_FONT_FAMILY, "color": "#000000"},
        "title": {
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        } if title else None,
        "margin": {"l": 65, "r": right_margin, "t": top_margin, "b": 55},
        "annotations": annotations,
        "showlegend": (not is_single_exp and not is_dashboard),
        "legend": {
            "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#000000"},
            "title": {
                "text": multi_key,
                "side": "left",
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#475569"},
            } if (not is_single_exp and not is_dashboard and multi_key) else None,
            "bgcolor": "rgba(255, 255, 255, 0.8)",
            "bordercolor": "#e3e1dc",
            "borderwidth": 1,
            "orientation": "h",
            "x": 0.01,
            "y": 0.99,
            "xanchor": "left",
            "yanchor": "top",
        },
    }
    if is_export:
        plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
        plot_h = max(200, round(plot_w / max(0.5, aspect_ratio)))
        layout_kwargs.update({"width": plot_w, "height": plot_h, "autosize": False})
    else:
        layout_kwargs.update({"autosize": True})

    if uirevision is not None:
        layout_kwargs["uirevision"] = uirevision

    fig.update_layout(**layout_kwargs)

    # Full box mirrored axes with inward ticks
    fig.update_xaxes(
        title={"text": x_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        range=x_range,
        automargin=True,
        mirror=True,
        ticks="inside",
        ticklen=tick_len,
        tickwidth=tick_w,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
    )

    fig.update_yaxes(
        title={"text": y_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        range=y_range,
        automargin=True,
        mirror=True,
        ticks="inside",
        ticklen=tick_len,
        tickwidth=tick_w,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
    )

    from kabal.logging import log_plotly_figure_metrics
    log_plotly_figure_metrics(fig, f"dQ/dV ({'single' if is_single_exp else 'multi'})")

    return fig


def build_efficiency_figure(
    datasets_summary: list[tuple[str, str, list[CycleSummaryRow], list[CRateBlock]]],
    view_type: str = "capacity_ce",  # "capacity_ce" or "retention"
    mode: str = "nominal",  # "nominal", "specific", "areal"
    capacity_direction: str = "Discharge",  # "Discharge", "Charge", "Both"
    show_ce: bool = True,
    show_incomplete_cycles: bool = False,
    show_grid: bool = False,
    show_rate_bands: bool = True,
    ce_autoscale: bool = False,
    ce_range: tuple[float, float] = (80.0, 102.0),
    reference_cycle: int = 1,
    retention_basis: str = "discharge",
    reference_label: str | None = None,
    physical_width_cm: float = 8.5,
    aspect_ratio: float = 1.33,
    is_export: bool = False,
    uirevision: Any = None,
    is_dashboard: bool = False,
) -> go.Figure:
    """Build a publication-standard Plotly figure for Efficiency and Cycle Summary.

    Per PRD Section 9.3 and Phase 7 Specifications:
    1. View A (Capacity & CE vs cycle):
       - Left axis: Capacity (nominal mAh, specific mAh·g⁻¹, areal mAh·cm⁻²).
       - Selectable direction: Discharge / Charge / Both (default: Discharge).
       - Discharge = filled markers, charge = open markers.
       - Charge and discharge of the same experiment/cycle share the SAME color. Never red/green.
       - Right axis: Coulombic efficiency (%) with diamond markers (toggleable, default ON).
       - CE axis default fixed to 80-102% (includes 100%) with optional autoscale.
       - Incomplete cycles hidden by default; when enabled, drawn in grey with 'x' marker.
       - One legend entry per experiment with style key (● Discharge  ○ Charge  ◆ CE).
    2. View B (Retention vs cycle):
       - Y-axis: Capacity retention (%) relative to chosen reference cycle.
       - Reference line at 100%. Labeled with reference cycle and basis.
    3. Rate capability: Shaded bands when C-rate changes between blocks of cycles.
    4. 100% vector SVG output and publication typography at 600 DPI scale.
    """
    fig = go.Figure()
    annotations: list[dict[str, Any]] = []

    # Dimension calculation
    if is_export:
        plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
        plot_h = max(200, round(plot_w / max(0.5, aspect_ratio)))
    else:
        plot_h = 520
        plot_w = max(280, round(plot_h * aspect_ratio))

    # Typography & lines (Screen vs publication export)
    if is_export:
        line_w = EXPORT_LINE_WIDTH
        axis_font_px = EXPORT_AXIS_FONT_PX
        tick_font_px = EXPORT_TICK_FONT_PX
        legend_font_px = EXPORT_LEGEND_FONT_PX
        tick_len = EXPORT_TICK_LEN
        tick_w = EXPORT_TICK_WIDTH
    else:
        line_w = SCREEN_LINE_WIDTH
        axis_font_px = SCREEN_AXIS_FONT_PX
        tick_font_px = SCREEN_TICK_FONT_PX
        legend_font_px = SCREEN_LEGEND_FONT_PX
        tick_len = SCREEN_TICK_LEN
        tick_w = SCREEN_TICK_WIDTH

    # Axis titles
    unit_str = "mAh"
    if mode == "specific":
        unit_str = f"mAh·g⁻¹ [ref: {reference_label}]" if reference_label else "mAh·g⁻¹"
    elif mode == "areal":
        unit_str = "mAh·cm⁻²"

    all_cycles: list[int] = []
    for _eid, _name, rows, _blocks in datasets_summary:
        if show_incomplete_cycles:
            all_cycles.extend(r.cycle for r in rows)
        else:
            all_cycles.extend(r.cycle for r in rows if r.is_complete)

    min_cyc = min(all_cycles) if all_cycles else 1
    max_cyc = max(all_cycles) if all_cycles else 1
    x_range = [max(0.5, min_cyc - 0.5), max_cyc + 0.5] if all_cycles else [0.5, 10.5]

    # 1. Rate capability shaded bands
    if show_rate_bands and datasets_summary:
        primary_blocks = datasets_summary[0][3]
        if len(primary_blocks) >= 2:
            for idx, b in enumerate(primary_blocks):
                x0 = b.start_cycle - 0.5
                x1 = b.end_cycle + 0.5
                if idx % 2 == 1:
                    fig.add_vrect(
                        x0=x0,
                        x1=x1,
                        fillcolor="#f8fafc",
                        opacity=0.7,
                        layer="below",
                        line_width=1,
                        line_dash="dot",
                        line_color="#e2e8f0",
                    )
                fig.add_annotation(
                    x=(x0 + x1) / 2.0,
                    y=1.02,
                    yref="paper",
                    text=f"<b>{b.c_rate_label}</b>",
                    showarrow=False,
                    font={"family": PLOT_FONT_FAMILY, "size": 10, "color": "#475569"},
                    align="center",
                )

    # 2. Add Traces
    if view_type == "retention":
        y_title = f"Capacity Retention (%) [Ref: Cycle {reference_cycle}, {retention_basis}]"

        fig.add_hline(
            y=100.0,
            line_dash="dash",
            line_color="#94a3b8",
            line_width=1.2,
        )

        style_key_text = "● Retention   ✕ Incomplete" if show_incomplete_cycles else "● Retention"
        seen_incomplete_legend = False

        for exp_idx, (exp_id, exp_name, rows, _blocks) in enumerate(datasets_summary):
            col = get_dataset_color(exp_idx)
            complete_rows = [r for r in rows if r.is_complete]
            incomplete_rows = [r for r in rows if not r.is_complete]

            valid_rows = [r for r in complete_rows if r.retention_pct is not None and not math.isnan(r.retention_pct)]
            if valid_rows:
                xs = [r.cycle for r in valid_rows]
                ys = [r.retention_pct for r in valid_rows]

                fig.add_trace(
                    go.Scatter(
                        x=xs,
                        y=ys,
                        mode="lines+markers",
                        name=format_plot_legend_name(exp_name),
                        marker={"symbol": "circle", "size": 7, "color": col},
                        line={"color": col, "width": line_w},
                        legendgroup=f"exp_{exp_id}",
                        showlegend=(not is_dashboard),
                        hovertemplate=(
                            f"<b>{exp_name}</b><br>"
                            "Cycle %{x}<br>"
                            "Retention: %{y:.2f} %<extra></extra>"
                        ),
                    )
                )

            if show_incomplete_cycles and incomplete_rows:
                inc_ret = [r for r in incomplete_rows if r.retention_pct is not None and not math.isnan(r.retention_pct)]
                if inc_ret:
                    show_inc_leg = (not seen_incomplete_legend) and (not is_dashboard)
                    seen_incomplete_legend = True
                    fig.add_trace(
                        go.Scatter(
                            x=[r.cycle for r in inc_ret],
                            y=[r.retention_pct for r in inc_ret],
                            mode="markers",
                            name="Incomplete cycle",
                            marker={"symbol": "x", "size": 8, "color": "#94a3b8", "line": {"width": 1.5, "color": "#94a3b8"}},
                            legendgroup="incomplete_cycles",
                            showlegend=show_inc_leg,
                            hovertemplate=(
                                f"<b>{exp_name} (Incomplete)</b><br>"
                                "Cycle %{x}<br>"
                                "Retention: %{y:.2f} %<extra></extra>"
                            ),
                        )
                    )

        ret_annotations = list(annotations)
        if is_dashboard and style_key_text:
            ret_annotations.append({
                "x": 0.02,
                "y": 0.98,
                "xref": "paper",
                "yref": "paper",
                "xanchor": "left",
                "yanchor": "top",
                "text": style_key_text,
                "font": {"family": PLOT_FONT_FAMILY, "size": 11, "color": "#475569"},
                "showarrow": False,
                "bgcolor": "rgba(255, 255, 255, 0.8)",
                "bordercolor": "#e3e1dc",
                "borderwidth": 1,
                "borderpad": 3,
            })

        ret_layout_kwargs: dict[str, Any] = {
            "margin": {"l": 75, "r": 25, "t": 15, "b": 55},
            "plot_bgcolor": "#ffffff",
            "paper_bgcolor": "#ffffff",
            "annotations": ret_annotations,
            "showlegend": not is_dashboard,
            "legend": {
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#000000"},
                "title": {
                    "text": style_key_text,
                    "side": "left",
                    "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#475569"},
                } if style_key_text else None,
                "bgcolor": "rgba(255, 255, 255, 0.8)",
                "bordercolor": "#e3e1dc",
                "borderwidth": 1,
                "orientation": "h",
                "x": 0.01,
                "y": 0.99,
                "xanchor": "left",
                "yanchor": "top",
            } if not is_dashboard else None,
        }
        if is_export:
            plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
            plot_h = max(200, round(plot_w / max(0.5, aspect_ratio)))
            ret_layout_kwargs.update({"width": plot_w, "height": plot_h, "autosize": False})
        else:
            ret_layout_kwargs.update({"autosize": True})

        fig.update_layout(**ret_layout_kwargs)
        fig.update_xaxes(
            title={"text": "Cycle", "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
            range=x_range,
            automargin=True,
            dtick=1 if (max_cyc - min_cyc) <= 25 else None,
            mirror=True,
            ticks="inside",
            ticklen=tick_len,
            tickwidth=tick_w,
            showline=True,
            linecolor="#000000",
            tickcolor="#000000",
            tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
            showgrid=show_grid,
            gridcolor="#cbd5e1" if show_grid else None,
            griddash="dash",
        )
        fig.update_yaxes(
            title={"text": y_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
            automargin=True,
            mirror=True,
            ticks="inside",
            ticklen=tick_len,
            tickwidth=tick_w,
            showline=True,
            linecolor="#000000",
            tickcolor="#000000",
            tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
            showgrid=show_grid,
            gridcolor="#cbd5e1" if show_grid else None,
            griddash="dash",
        )
        return fig

    # 3. Capacity & CE View (Dual-Axis)
    y_title = f"Capacity ({unit_str})"
    y2_title = "Coulombic Efficiency (%)"
    cap_dir_clean = capacity_direction.strip().capitalize()

    style_key_parts: list[str] = []
    if cap_dir_clean in ("Discharge", "Both"):
        style_key_parts.append("● Discharge")
    if cap_dir_clean in ("Charge", "Both"):
        style_key_parts.append("○ Charge")
    if show_ce:
        style_key_parts.append("◆ CE")
    if show_incomplete_cycles:
        style_key_parts.append("✕ Incomplete")
    style_key_text = "   ".join(style_key_parts)

    total_out_of_range_ce = 0

    seen_incomplete_legend = False

    for exp_idx, (exp_id, exp_name, rows, _blocks) in enumerate(datasets_summary):
        col = get_dataset_color(exp_idx)
        first_trace_of_exp = True

        complete_rows = [r for r in rows if r.is_complete]
        incomplete_rows = [r for r in rows if not r.is_complete]

        # Discharge trace (filled circle)
        if cap_dir_clean in ("Discharge", "Both"):
            dis_rows = [r for r in complete_rows if r.q_discharge_Ah > 1e-9]
            if dis_rows:
                show_leg = first_trace_of_exp and not is_dashboard
                first_trace_of_exp = False
                xs_dis = [r.cycle for r in dis_rows]
                ys_dis = [r.q_discharge_disp for r in dis_rows]
                fig.add_trace(
                    go.Scatter(
                        x=xs_dis,
                        y=ys_dis,
                        mode="lines+markers",
                        name=format_plot_legend_name(exp_name),
                        marker={"symbol": "circle", "size": 7, "color": col},
                        line={"color": col, "width": line_w},
                        legendgroup=f"exp_{exp_id}",
                        showlegend=show_leg,
                        hovertemplate=(
                            f"<b>{exp_name}</b><br>"
                            "Cycle %{x} (Discharge)<br>"
                            f"Capacity: %{{y:.4f}} {unit_str}<extra></extra>"
                        ),
                    )
                )

        # Charge trace (open circle, same color)
        if cap_dir_clean in ("Charge", "Both"):
            ch_rows = [r for r in complete_rows if r.q_charge_Ah > 1e-9]
            if ch_rows:
                show_leg = first_trace_of_exp and not is_dashboard
                first_trace_of_exp = False
                xs_ch = [r.cycle for r in ch_rows]
                ys_ch = [r.q_charge_disp for r in ch_rows]
                fig.add_trace(
                    go.Scatter(
                        x=xs_ch,
                        y=ys_ch,
                        mode="lines+markers",
                        name=format_plot_legend_name(exp_name),
                        marker={"symbol": "circle-open", "size": 7, "color": col, "line": {"width": 1.5, "color": col}},
                        line={"color": col, "width": line_w, "dash": "dash"},
                        legendgroup=f"exp_{exp_id}",
                        showlegend=show_leg,
                        hovertemplate=(
                            f"<b>{exp_name}</b><br>"
                            "Cycle %{x} (Charge)<br>"
                            f"Capacity: %{{y:.4f}} {unit_str}<extra></extra>"
                        ),
                    )
                )

        # CE trace (diamonds on right axis y2 with clamping for out-of-range points)
        if show_ce:
            ce_rows = [r for r in complete_rows if r.coulombic_efficiency_pct is not None and not math.isnan(r.coulombic_efficiency_pct)]
            if ce_rows:
                show_leg = first_trace_of_exp and not is_dashboard
                first_trace_of_exp = False
                ce_col = col

                ce_min = ce_range[0] if not ce_autoscale else None
                ce_max = ce_range[1] if not ce_autoscale else None

                in_range_x: list[int] = []
                in_range_y: list[float] = []
                below_x: list[int] = []
                below_y_clamped: list[float] = []
                below_hover: list[str] = []
                above_x: list[int] = []
                above_y_clamped: list[float] = []
                above_hover: list[str] = []

                line_x: list[int] = []
                line_y: list[float | None] = []

                for r in ce_rows:
                    cyc = r.cycle
                    val = r.coulombic_efficiency_pct
                    if ce_min is not None and val < ce_min:
                        below_x.append(cyc)
                        below_y_clamped.append(ce_min)
                        below_hover.append(
                            f"<b>{exp_name}</b><br>Cycle {cyc}<br>CE: {val:.2f} %<extra></extra>"
                        )
                        line_x.append(cyc)
                        line_y.append(None)
                        total_out_of_range_ce += 1
                    elif ce_max is not None and val > ce_max:
                        above_x.append(cyc)
                        above_y_clamped.append(ce_max)
                        above_hover.append(
                            f"<b>{exp_name}</b><br>Cycle {cyc}<br>CE: {val:.2f} %<extra></extra>"
                        )
                        line_x.append(cyc)
                        line_y.append(None)
                        total_out_of_range_ce += 1
                    else:
                        in_range_x.append(cyc)
                        in_range_y.append(val)
                        line_x.append(cyc)
                        line_y.append(val)

                # Connecting line only connects consecutive in-range points without leaving the plot
                if len(datasets_summary) == 1 and any(v is not None for v in line_y):
                    fig.add_trace(
                        go.Scatter(
                            x=line_x,
                            y=line_y,
                            yaxis="y2",
                            mode="lines",
                            name=exp_name,
                            line={"color": ce_col, "width": 1.2, "dash": "dot"},
                            legendgroup=f"exp_{exp_id}",
                            showlegend=False,
                            hoverinfo="skip",
                        )
                    )

                # In-range diamonds
                if in_range_x:
                    fig.add_trace(
                        go.Scatter(
                            x=in_range_x,
                            y=in_range_y,
                            yaxis="y2",
                            mode="markers",
                            name=format_plot_legend_name(exp_name),
                            marker={"symbol": "diamond", "size": 7, "color": ce_col},
                            legendgroup=f"exp_{exp_id}",
                            showlegend=show_leg,
                            hovertemplate=(
                                f"<b>{exp_name}</b><br>"
                                "Cycle %{x}<br>"
                                "CE: %{y:.2f} %<extra></extra>"
                            ),
                        )
                    )
                    show_leg = False

                # Clamped below-range points (▼ marker at lower axis edge)
                if below_x:
                    fig.add_trace(
                        go.Scatter(
                            x=below_x,
                            y=below_y_clamped,
                            yaxis="y2",
                            mode="markers",
                            name=format_plot_legend_name(exp_name),
                            marker={"symbol": "triangle-down", "size": 8, "color": ce_col},
                            cliponaxis=False,
                            legendgroup=f"exp_{exp_id}",
                            showlegend=show_leg,
                            hoverinfo="text",
                            hovertext=below_hover,
                        )
                    )
                    show_leg = False

                # Clamped above-range points (▲ marker at upper axis edge)
                if above_x:
                    fig.add_trace(
                        go.Scatter(
                            x=above_x,
                            y=above_y_clamped,
                            yaxis="y2",
                            mode="markers",
                            name=format_plot_legend_name(exp_name),
                            marker={"symbol": "triangle-up", "size": 8, "color": ce_col},
                            cliponaxis=False,
                            legendgroup=f"exp_{exp_id}",
                            showlegend=show_leg,
                            hoverinfo="text",
                            hovertext=above_hover,
                        )
                    )
                    show_leg = False

        # Incomplete cycles (when show_incomplete_cycles is True)
        if show_incomplete_cycles and incomplete_rows:
            inc_cap_rows: list[tuple[int, float, str]] = []
            if cap_dir_clean in ("Discharge", "Both"):
                inc_cap_rows.extend([(r.cycle, r.q_discharge_disp, "Discharge") for r in incomplete_rows if r.q_discharge_Ah > 1e-9])
            if cap_dir_clean in ("Charge", "Both"):
                inc_cap_rows.extend([(r.cycle, r.q_charge_disp, "Charge") for r in incomplete_rows if r.q_charge_Ah > 1e-9])
            if inc_cap_rows:
                inc_x = [pt[0] for pt in inc_cap_rows]
                inc_y = [pt[1] for pt in inc_cap_rows]
                show_inc_leg = (not seen_incomplete_legend) and (not is_dashboard)
                seen_incomplete_legend = True
                fig.add_trace(
                    go.Scatter(
                        x=inc_x,
                        y=inc_y,
                        mode="markers",
                        name="Incomplete cycle",
                        marker={"symbol": "x", "size": 8, "color": "#94a3b8", "line": {"width": 1.5, "color": "#94a3b8"}},
                        legendgroup="incomplete_cycles",
                        showlegend=show_inc_leg,
                        hovertemplate=(
                            f"<b>{exp_name} (Incomplete)</b><br>"
                            "Cycle %{x}<br>"
                            f"Capacity: %{{y:.4f}} {unit_str}<extra></extra>"
                        ),
                    )
                )

    # Calculate capacity y-axis range with headroom padding to prevent points touching borders
    all_caps: list[float] = []
    for _eid, _name, rows, _blocks in datasets_summary:
        target_rows = rows if show_incomplete_cycles else [r for r in rows if r.is_complete]
        if cap_dir_clean in ("Discharge", "Both"):
            all_caps.extend(
                r.q_discharge_disp
                for r in target_rows
                if r.q_discharge_Ah > 1e-9
                and r.q_discharge_disp is not None
                and not math.isnan(r.q_discharge_disp)
            )
        if cap_dir_clean in ("Charge", "Both"):
            all_caps.extend(
                r.q_charge_disp
                for r in target_rows
                if r.q_charge_Ah > 1e-9
                and r.q_charge_disp is not None
                and not math.isnan(r.q_charge_disp)
            )

    if all_caps:
        min_c = min(all_caps)
        max_c = max(all_caps)
        span_c = max(max_c - min_c, max_c * 0.1, 1e-3)
        cap_y_range = [max(0.0, min_c - 0.05 * span_c), max_c + 0.08 * span_c]
    else:
        cap_y_range = None

    # Layout with mirrored spines and secondary y-axis if show_ce
    right_margin = 85 if show_ce else 25

    ce_annotations = list(annotations)
    if is_dashboard and style_key_text:
        ce_annotations.append({
            "x": 0.02,
            "y": 0.98,
            "xref": "paper",
            "yref": "paper",
            "xanchor": "left",
            "yanchor": "top",
            "text": style_key_text,
            "font": {"family": PLOT_FONT_FAMILY, "size": 11, "color": "#475569"},
            "showarrow": False,
            "bgcolor": "rgba(255, 255, 255, 0.8)",
            "bordercolor": "#e3e1dc",
            "borderwidth": 1,
            "borderpad": 3,
        })

    layout_config: dict[str, Any] = {
        "margin": {"l": 75, "r": right_margin, "t": 15, "b": 55},
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "annotations": ce_annotations,
        "showlegend": not is_dashboard,
        "legend": {
            "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#000000"},
            "title": {
                "text": style_key_text,
                "side": "left",
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#475569"},
            } if style_key_text else None,
            "bgcolor": "rgba(255, 255, 255, 0.8)",
            "bordercolor": "#e3e1dc",
            "borderwidth": 1,
            "orientation": "h",
            "x": 0.01,
            "y": 0.99,
            "xanchor": "left",
            "yanchor": "top",
        } if not is_dashboard else None,
        "xaxis": {
            "title": {"text": "Cycle", "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
            "range": x_range,
            "automargin": True,
            "dtick": 1 if (max_cyc - min_cyc) <= 25 else None,
            "mirror": True,
            "ticks": "inside",
            "ticklen": tick_len,
            "tickwidth": tick_w,
            "showline": True,
            "linecolor": "#000000",
            "tickcolor": "#000000",
            "tickfont": {"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
            "showgrid": show_grid,
            "gridcolor": "#cbd5e1" if show_grid else None,
            "griddash": "dash",
        },
        "yaxis": {
            "title": {"text": y_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
            "range": cap_y_range,
            "automargin": True,
            "mirror": True,
            "ticks": "inside",
            "ticklen": tick_len,
            "tickwidth": tick_w,
            "showline": True,
            "linecolor": "#000000",
            "tickcolor": "#000000",
            "tickfont": {"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
            "showgrid": show_grid,
            "gridcolor": "#cbd5e1" if show_grid else None,
            "griddash": "dash",
        },
    }

    if show_ce:
        y2_range = None if ce_autoscale else [ce_range[0], ce_range[1]]
        layout_config["yaxis2"] = {
            "title": {"text": y2_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
            "range": y2_range,
            "overlaying": "y",
            "side": "right",
            "automargin": True,
            "ticks": "inside",
            "ticklen": tick_len,
            "tickwidth": tick_w,
            "showline": True,
            "linecolor": "#000000",
            "tickcolor": "#000000",
            "tickfont": {"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
            "showgrid": False,
        }
    if is_export:
        layout_config.update({"width": plot_w, "height": plot_h, "autosize": False})
    else:
        layout_config.update({"autosize": True})

    if uirevision is not None:
        layout_config["uirevision"] = uirevision

    fig.update_layout(**layout_config)

    if show_ce and not ce_autoscale and total_out_of_range_ce > 0:
        note_str = (
            "1 point outside CE range"
            if total_out_of_range_ce == 1
            else f"{total_out_of_range_ce} points outside CE range"
        )
        fig.add_annotation(
            xref="paper",
            yref="paper",
            x=0.98,
            y=0.03,
            text=f"*{note_str}*",
            showarrow=False,
            font={"family": PLOT_FONT_FAMILY, "size": 10, "color": "#71717a"},
            xanchor="right",
            yanchor="bottom",
        )

    from kabal.logging import log_plotly_figure_metrics
    log_plotly_figure_metrics(fig, f"Efficiency/Retention ({view_type})")

    return fig



