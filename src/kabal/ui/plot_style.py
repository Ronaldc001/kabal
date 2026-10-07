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

import numpy as np
import plotly.graph_objects as go
from bokeh.models import ColorBar, LinearAxis, LinearColorMapper, Plot
from bokeh.palettes import viridis

from kabal.core.analysis.dqdv import DQDVTraceData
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
DEFAULT_LINE_WIDTH = 1.5
AXIS_LINE_WIDTH = 1.0
MAJOR_TICK_IN = 5
MINOR_TICK_IN = 3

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
    title: str | None = None,
    comparison_info: list[dict[str, Any]] | None = None,
    cycle_label: str | None = None,
) -> go.Figure:
    """Build a publication-standard Plotly figure for charge/discharge profiles.

    Per Phase 5 Requirements & Adjustments:
    1. Font sizes fixed in points at chosen physical size:
       12 pt (title / axis label) = 12 * 96/72 = 16 px.
       10 pt (tick label) = 10 * 96/72 = 13.33 px.
       9 pt (legend / colorbar) = 9 * 96/72 = 12 px.
    2. Physical size: width_px = round(width_cm / 2.54 * 96), height_px = round(width_px / aspect_ratio).
    3. Traces: go.Scatter by default. go.Scattergl only if use_webgl and not is_export.
       For export: ALWAYS go.Scatter (ensuring true vector SVG with <path> and no <image>).
    4. Y-axis autoscale: includes negative voltages without clipping (e.g. -0.6 to 3.7 V).
    5. Single experiment: truncated viridis colorbar with charge=solid, discharge=dashed.
    6. Multiple experiments: Okabe-Ito palette, one legend item per experiment (legendgroup),
       and header style key annotation ('— Charge   - - Discharge').
    7. Hover tooltip: display name, cycle, charge/discharge, capacity, and voltage.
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

    # Typography (fixed physical pt converted to CSS px at 96 DPI)
    title_font_px = 16.0  # 12 pt
    axis_font_px = 16.0   # 12 pt
    tick_font_px = 13.33  # 10 pt
    legend_font_px = 12.0 # 9 pt

    # Axis titles
    if mode == "specific":
        x_title = f"Specific Capacity (mAh/g [ref: {reference_label}])" if reference_label else "Specific Capacity (mAh/g)"
    elif mode == "areal":
        x_title = "Areal Capacity (mAh/cm²)"
    else:
        x_title = "Capacity (mAh)"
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
                    line={"color": color, "width": DEFAULT_LINE_WIDTH, "dash": dash_style},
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
                            "title": {"text": "Cycle", "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px}},
                            "tickfont": {"family": PLOT_FONT_FAMILY, "size": tick_font_px},
                            "thickness": 14,
                            "len": 0.85,
                            "outlinewidth": 1,
                            "outlinecolor": "#000000",
                        },
                        "showscale": True,
                    },
                    showlegend=False,
                    hoverinfo="none",
                )
            )

        # Style key for single experiment as well
        annotations.append(
            {
                "text": "<b>—</b> Charge &nbsp;&nbsp; <b>- -</b> Discharge",
                "showarrow": False,
                "xref": "paper",
                "yref": "paper",
                "x": 0.98,
                "y": 1.04,
                "xanchor": "right",
                "yanchor": "bottom",
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#334155"},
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

            fig.add_trace(
                scatter_cls(
                    x=t.capacity_display,
                    y=t.voltage_V,
                    mode="lines",
                    line={"color": color, "width": DEFAULT_LINE_WIDTH, "dash": dash_style},
                    name=exp_display,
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
        if comparison_info:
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
                            line={"color": color, "width": DEFAULT_LINE_WIDTH, "dash": "solid"},
                            name=missing_name,
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )

        # Style key annotation positioned on the top-left to avoid Plotly modebar (top-right)
        annotations.append(
            {
                "text": "<b>—</b> Charge &nbsp;&nbsp; <b>- -</b> Discharge",
                "showarrow": False,
                "xref": "paper",
                "yref": "paper",
                "x": 0.02,
                "y": 1.04,
                "xanchor": "left",
                "yanchor": "bottom",
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#334155"},
            }
        )

    # Layout styling with Clean Laboratory publication standard
    fig.update_layout(
        template="simple_white",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        font={"family": PLOT_FONT_FAMILY, "color": "#000000"},
        title={
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        } if title else None,
        width=plot_w,
        height=plot_h,
        autosize=False,
        margin={"l": 65, "r": 70, "t": 45, "b": 55},
        annotations=annotations,
        legend={
            "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#000000"},
            "bgcolor": "#ffffff",
            "bordercolor": "#e2e8f0",
            "borderwidth": 1,
            "x": 1.02,
            "y": 1.0,
            "xanchor": "left",
            "yanchor": "top",
        },
    )

    # Full box mirrored axes with inward ticks
    fig.update_xaxes(
        title={"text": x_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        range=x_range,
        mirror=True,
        ticks="inside",
        ticklen=5,
        tickwidth=1,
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
        mirror=True,
        ticks="inside",
        ticklen=5,
        tickwidth=1,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
    )

    return fig


def build_dqdv_figure(
    traces: list[DQDVTraceData],
    is_single_exp: bool = True,
    mode: str = "nominal",
    show_grid: bool = False,
    show_raw_overlay: bool = False,
    show_peaks: bool = True,
    discharge_negative: bool = True,
    use_webgl: bool = False,
    physical_width_cm: float = 8.5,
    aspect_ratio: float = 1.33,
    is_export: bool = False,
    reference_label: str | None = None,
    title: str | None = None,
    comparison_info: list[dict[str, Any]] | None = None,
    cycle_label: str | None = None,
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

    # Typography (fixed physical pt converted to CSS px at 96 DPI)
    title_font_px = 16.0  # 12 pt
    axis_font_px = 16.0   # 12 pt
    tick_font_px = 13.33  # 10 pt
    legend_font_px = 12.0 # 9 pt

    # Axis titles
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
                    line={"color": color, "width": DEFAULT_LINE_WIDTH, "dash": dash_style},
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

            # Peak markers
            if show_peaks and t.peaks:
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
                            "title": {"text": "Cycle", "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px}},
                            "tickfont": {"family": PLOT_FONT_FAMILY, "size": tick_font_px},
                            "thickness": 14,
                            "len": 0.85,
                            "outlinewidth": 1,
                            "outlinecolor": "#000000",
                        },
                        "showscale": True,
                    },
                    showlegend=False,
                    hoverinfo="none",
                )
            )

        # Style key annotation
        annotations.append(
            {
                "text": "<b>—</b> Charge &nbsp;&nbsp; <b>- -</b> Discharge",
                "showarrow": False,
                "xref": "paper",
                "yref": "paper",
                "x": 0.98,
                "y": 1.04,
                "xanchor": "right",
                "yanchor": "bottom",
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#334155"},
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

            fig.add_trace(
                scatter_cls(
                    x=t.voltage_V,
                    y=t.dq_dv,
                    mode="lines",
                    line={"color": color, "width": DEFAULT_LINE_WIDTH, "dash": dash_style},
                    name=exp_display,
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

            # Peak markers
            if show_peaks and t.peaks:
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

        if comparison_info:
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
                            line={"color": color, "width": DEFAULT_LINE_WIDTH, "dash": "solid"},
                            name=missing_name,
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )

        annotations.append(
            {
                "text": "<b>—</b> Charge &nbsp;&nbsp; <b>- -</b> Discharge",
                "showarrow": False,
                "xref": "paper",
                "yref": "paper",
                "x": 0.02,
                "y": 1.04,
                "xanchor": "left",
                "yanchor": "bottom",
                "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#334155"},
            }
        )

    # Layout styling with Clean Laboratory publication standard
    fig.update_layout(
        template="simple_white",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        font={"family": PLOT_FONT_FAMILY, "color": "#000000"},
        title={
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        } if title else None,
        width=plot_w,
        height=plot_h,
        autosize=False,
        margin={"l": 65, "r": 70, "t": 45, "b": 55},
        annotations=annotations,
        legend={
            "font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#000000"},
            "bgcolor": "#ffffff",
            "bordercolor": "#e2e8f0",
            "borderwidth": 1,
            "x": 1.02,
            "y": 1.0,
            "xanchor": "left",
            "yanchor": "top",
        },
    )

    # Full box mirrored axes with inward ticks
    fig.update_xaxes(
        title={"text": x_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        range=x_range,
        mirror=True,
        ticks="inside",
        ticklen=5,
        tickwidth=1,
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
        mirror=True,
        ticks="inside",
        ticklen=5,
        tickwidth=1,
        showline=True,
        linecolor="#000000",
        tickcolor="#000000",
        tickfont={"family": PLOT_FONT_FAMILY, "size": tick_font_px, "color": "#000000"},
        showgrid=show_grid,
        gridcolor="#cbd5e1" if show_grid else None,
        griddash="dash",
    )

    return fig


