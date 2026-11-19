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

import html
import logging
import math
from collections.abc import Sequence
from typing import Any

import numpy as np
import plotly.graph_objects as go
from bokeh.models import ColorBar, LinearAxis, LinearColorMapper, Plot
from bokeh.palettes import viridis
from plotly.subplots import make_subplots

from kabal.core.analysis.dqdv import DQDVTraceData
from kabal.core.analysis.efficiency import CRateBlock, CycleSummaryRow
from kabal.core.analysis.eis import (
    detect_semicircle_apexes,
    find_nearest_freq_indices,
    format_measured_freq,
    format_nominal_freq,
    parse_frequency_markers,
)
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
EXPORT_AXIS_FONT_PX = 16.0  # 12 pt at 96 DPI
EXPORT_TICK_FONT_PX = 13.33  # 10 pt at 96 DPI
EXPORT_LEGEND_FONT_PX = 12.0  # 9 pt
EXPORT_TITLE_FONT_PX = 16.0  # 12 pt
EXPORT_TICK_LEN = 5
EXPORT_TICK_WIDTH = 1.0

SCREEN_LINE_WIDTH = 2.0
#: Top margin (px) of the Capacity & CE / Retention figures when rate-step labels (up to two lines) are written above the plot (Phase 12a)
RATE_LABEL_MARGIN_PX = 36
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
    [i / (len(VIRIDIS_TRUNCATED) - 1), col] for i, col in enumerate(VIRIDIS_TRUNCATED)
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


#: "Colour by: Current" (review answer 16.3-3): distinct colours in a fixed order (by increasing current), post-rate grey and dashed
RATE_STEP_PALETTE: list[str] = ["#0072B2", "#009E73", "#E69F00", "#D55E00", "#CC79A7", "#56B4E9", "#000000", "#8C564B", "#F0A3C7"]
POST_RATE_COLOR = "#8a8f98"


def rate_step_colors(steps: Sequence[Any]) -> dict[int, str]:
    """One distinct colour per step, keyed by step index: the rate / recovery / formation steps in order of increasing current (ties in
    step order) take ``RATE_STEP_PALETTE`` in order; post-rate steps are grey (``POST_RATE_COLOR``)."""
    ordered = sorted((st for st in steps if st.role != "post_rate"), key=lambda st: (float(st.nominal_A), st.index))
    out = {st.index: RATE_STEP_PALETTE[k % len(RATE_STEP_PALETTE)] for k, st in enumerate(ordered)}
    out.update({st.index: POST_RATE_COLOR for st in steps if st.role == "post_rate"})
    return out


def cycle_colors_by_step(steps: Sequence[Any]) -> dict[int, tuple[str, str, bool]]:
    """``{cycle: (legend label of its step, colour, post-rate)}`` for profile / dQ/dV coloured by current."""
    from kabal.core.analysis.rate import step_display_label

    colors = rate_step_colors(steps)
    return {c: (step_display_label(st), colors[st.index], st.role == "post_rate") for st in steps for c in st.cycles}


def step_dash(entry: tuple[Any, ...] | None, direction: str) -> str:
    """Line dash of a trace coloured by current: charge solid / discharge dashed; a post-rate step dashed / dotted."""
    post = bool(entry and len(entry) > 2 and entry[2])
    if direction == "charge":
        return "dash" if post else "solid"
    return "dot" if post else "dash"


def _add_step_legend(fig: go.Figure, traces: Sequence[Any], step_colors: dict[int, tuple[Any, ...]], width: float) -> None:
    """One legend line per rate step that has a plotted trace (order of the cycles); a post-rate line is dashed."""
    seen: list[tuple[Any, ...]] = []
    for t in sorted(traces, key=lambda tr: tr.cycle):
        entry = step_colors.get(t.cycle)
        if entry and len(getattr(t, "voltage_V", [])) > 0 and entry not in seen:
            seen.append(entry)
    for entry in seen:
        label, color = entry[0], entry[1]
        fig.add_trace(
            go.Scatter(
                x=[None], y=[None], mode="lines", line={"color": color, "width": width, "dash": "dash" if len(entry) > 2 and entry[2] else "solid"},
                name=label, legendgroup=f"__step_{label}", showlegend=True, hoverinfo="none",
            )
        )  # fmt: skip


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
        has_top_mirror = any(isinstance(a, LinearAxis) and getattr(a, "name", "") == "mirror_top" for a in fig.above)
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
            isinstance(a, LinearAxis) and getattr(a, "name", "") == "mirror_right" for a in fig.right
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


def _densify(u: np.ndarray, v: np.ndarray, step: float = 0.01) -> tuple[np.ndarray, np.ndarray]:
    """Points along the polyline through (u, v) in normalised coordinates, at most ``step`` apart (both ends included)."""
    seg = np.hypot(np.diff(u), np.diff(v))
    n = np.maximum(1, np.ceil(seg / step).astype(int))
    us = [u[:1]]
    vs = [v[:1]]
    for i in range(len(seg)):
        t = np.arange(1, n[i] + 1) / n[i]
        us.append(u[i] + (u[i + 1] - u[i]) * t)
        vs.append(v[i] + (v[i + 1] - v[i]) * t)
    return np.concatenate(us), np.concatenate(vs)


def choose_legend_placement(
    traces_pts: list[tuple[Sequence[float] | np.ndarray, Sequence[float] | np.ndarray]],
    x_range: tuple[float, float] | list[float],
    y_range: tuple[float, float] | list[float],
    n_entries: int,
    longest_label_len: int,
    font_size_px: float = 11.0,
    plot_width_px: float = 600.0,
    plot_height_px: float = 450.0,
    requested_position: str = "auto",
    inside_only: bool = False,
    traces_pts_y2: list[tuple[Sequence[float] | np.ndarray, Sequence[float] | np.ndarray]] | None = None,
    y2_range: tuple[float, float] | list[float] | None = None,
    margin_lr_px: float = 95.0,
    margin_tb_px: float = 70.0,
    interpolate_segments: bool = False,
) -> dict[str, Any]:
    """Estimate legend box size and pick the best non-overlapping placement.

    ``traces_pts`` are normalised with ``x_range`` / ``y_range``; ``traces_pts_y2`` (traces on a secondary y axis) with
    ``x_range`` / ``y2_range``: every trace is tested in the coordinates of its own axis, then all are tested together
    against the four corners. ``margin_lr_px`` / ``margin_tb_px`` are the layout margins (left + right, top + bottom) that
    shrink the plot area the legend box is a fraction of. ``interpolate_segments`` also tests the straight segments between
    consecutive points (a line can cross a corner without any data point inside it).

    Supported placements:
    - 'auto' (default): Picks the first free inside corner with 0 data points
      (preference: top-right, then top-left, then bottom-right, then bottom-left).
      If no inside corner is free, places the legend 'outside-top' horizontal
      (with ``inside_only=True``: in the inside corner that covers the fewest data points).
    - 'top-right', 'top-left', 'bottom-right', 'bottom-left'
    - 'outside-top', 'outside-right'
    - 'hidden'

    Returns:
        dict with keys:
            'placement': str,
            'showlegend': bool,
            'legend': dict[str, Any] (Plotly layout legend config),
            'top_margin': int | None,
            'right_margin': int | None,
            'box_frac': tuple[float, float],  # (w_frac, h_frac)
    """
    row_h = font_size_px * 1.5 + 4.0
    box_h_px = max(1, n_entries) * row_h + 16.0
    box_w_px = 36.0 + max(4, longest_label_len) * (font_size_px * 0.65) + 20.0

    # Effective subplot dimensions inside layout margins (Plotly paper coordinate reference)
    subplot_w = max(100.0, plot_width_px - margin_lr_px)
    subplot_h = max(100.0, plot_height_px - margin_tb_px)

    # Convert to axis fractions with buffer for marker radii and padding
    w_frac = min(0.65, max(0.12, (box_w_px + 12.0) / subplot_w))
    h_frac = min(0.65, max(0.08, (box_h_px + 12.0) / subplot_h))

    if n_entries == 0:
        return {
            "placement": "hidden",
            "position": "hidden",
            "showlegend": False,
            "legend": {},
            "top_margin": None,
            "right_margin": None,
            "box_frac": (w_frac, h_frac),
        }

    pos_map = {
        "top-right": {"orientation": "v", "x": 0.99, "y": 0.99, "xanchor": "right", "yanchor": "top"},
        "top-left": {"orientation": "v", "x": 0.01, "y": 0.99, "xanchor": "left", "yanchor": "top"},
        "bottom-right": {"orientation": "v", "x": 0.99, "y": 0.01, "xanchor": "right", "yanchor": "bottom"},
        "bottom-left": {"orientation": "v", "x": 0.01, "y": 0.01, "xanchor": "left", "yanchor": "bottom"},
        "outside-top": {"orientation": "h", "x": 0.5, "y": 1.02, "xanchor": "center", "yanchor": "bottom"},
        "outside-right": {"orientation": "v", "x": 1.02, "y": 1.0, "xanchor": "left", "yanchor": "top"},
    }

    req_lower = requested_position.lower().strip()
    if req_lower == "hidden":
        return {
            "placement": "hidden",
            "position": "hidden",
            "showlegend": False,
            "legend": {},
            "top_margin": None,
            "right_margin": None,
            "box_frac": (w_frac, h_frac),
        }

    if req_lower in pos_map:
        selected = req_lower
    else:
        # Auto placement: count data points in 4 inside corners using normalized coordinates
        x0, x1 = min(x_range[0], x_range[1]), max(x_range[0], x_range[1])
        y0, y1 = min(y_range[0], y_range[1]), max(y_range[0], y_range[1])
        x_span = max(1e-9, x1 - x0)
        y_span = max(1e-9, y1 - y0)

        us_list: list[np.ndarray] = []
        vs_list: list[np.ndarray] = []
        axes = [(traces_pts, y0, y_span, False)]
        if traces_pts_y2 and y2_range is not None:
            y2_0, y2_1 = min(y2_range[0], y2_range[1]), max(y2_range[0], y2_range[1])
            axes.append(
                (traces_pts_y2, y2_0, max(1e-9, y2_1 - y2_0), True)
            )  # out-of-range points are drawn at the axis edge
        for pts, ax_y0, ax_span, clip in axes:
            for x_arr, y_arr in pts:
                if len(x_arr) > 0 and len(y_arr) > 0:
                    u_t = (np.asarray(x_arr, dtype=float) - x0) / x_span
                    v_t = (np.asarray(y_arr, dtype=float) - ax_y0) / ax_span
                    if clip:
                        v_t = np.clip(v_t, 0.0, 1.0)
                    ok = np.isfinite(u_t) & np.isfinite(v_t)
                    if interpolate_segments and int(np.count_nonzero(ok)) > 1:
                        u_t, v_t = _densify(u_t[ok], v_t[ok])
                    us_list.append(u_t)
                    vs_list.append(v_t)

        if not us_list:
            selected = "top-right"
        else:
            u_all = np.concatenate(us_list)
            v_all = np.concatenate(vs_list)
            valid = np.isfinite(u_all) & np.isfinite(v_all)
            if not np.any(valid):
                selected = "top-right"
            else:
                u = u_all[valid]
                v = v_all[valid]

                corners = [
                    ("top-right", (u >= 1.0 - w_frac - 0.02) & (u <= 1.0) & (v >= 1.0 - h_frac - 0.02) & (v <= 1.0)),
                    ("top-left", (u >= 0.0) & (u <= w_frac + 0.02) & (v >= 1.0 - h_frac - 0.02) & (v <= 1.0)),
                    ("bottom-right", (u >= 1.0 - w_frac - 0.02) & (u <= 1.0) & (v >= 0.0) & (v <= h_frac + 0.02)),
                    ("bottom-left", (u >= 0.0) & (u <= w_frac + 0.02) & (v >= 0.0) & (v <= h_frac + 0.02)),
                ]

                selected = None
                for c_name, c_mask in corners:
                    if int(np.count_nonzero(c_mask)) == 0:
                        selected = c_name
                        break

                if selected is None:
                    if inside_only:
                        counts = [int(np.count_nonzero(m)) for _, m in corners]
                        selected = corners[int(np.argmin(counts))][0]
                    else:
                        selected = "outside-top"

    top_margin = 48 if selected == "outside-top" else None
    right_margin = 120 if selected == "outside-right" else None
    legend_cfg = {
        **pos_map[selected],
        "bgcolor": "rgba(255, 255, 255, 0.85)",
        "bordercolor": "#e3e1dc",
        "borderwidth": 1,
        "font": {"family": PLOT_FONT_FAMILY, "size": font_size_px, "color": "#000000"},
    }
    return {
        "placement": selected,
        "position": selected,
        "showlegend": True,
        "legend": legend_cfg,
        "top_margin": top_margin,
        "right_margin": right_margin,
        "box_frac": (w_frac, h_frac),
    }


def format_plot_legend_name(full_name: str, max_len: int = 32) -> str:
    """A legend name: the experiment's display name in full (review e). Up to ``max_len`` characters on one line; longer names wrap onto
    a second line at the last separator (`` · ``, ``_``, ``-``, space) before ``max_len``; only a name longer than two lines is cut
    (``…``). The hover of every trace carries the full name."""
    if len(full_name) <= max_len:
        return full_name
    head = full_name[:max_len]
    cut = max((head.rfind(sep) + len(sep) for sep in (" · ", "_", "-", " ") if head.rfind(sep) > max_len // 3), default=max_len)
    first, rest = full_name[:cut].rstrip(), full_name[cut:].lstrip()
    if len(rest) > max_len:
        rest = rest[: max_len - 1] + "…"
    return f"{html.escape(first)}<br>{html.escape(rest)}"


def _apply_potential_scale(
    traces: list[Any], reference_electrode: str | None, experiment_references: dict[str, str] | None = None
) -> tuple[list[Any], str, str]:
    """Put the voltages of profile / dQ/dV traces on the potential scale in force (``kabal.ui.potential_scale``).

    ``experiment_references`` maps each experiment to its reference electrode; without it every trace is taken to be against
    ``reference_electrode`` (the one reference the compared experiments share). Against Li+/Li every experiment is converted with its
    **own** offset; when the reference of any experiment is unknown nothing is converted and a note says so (the axis stays against
    the reference). Returns ``(traces, label of the scale the voltages are on, note)``; the label is what the axis title names."""
    from dataclasses import replace

    from kabal.core import reference_electrode as rel
    from kabal.ui import potential_scale as pscale

    trace_ids = {getattr(t, "experiment_id", "") for t in traces}
    common = rel.canonical(reference_electrode)
    if experiment_references:
        every = {e: rel.canonical(r) for e, r in experiment_references.items()}
        refs = {e: r for e, r in every.items() if e in trace_ids} or every  # no trace yet: the compared experiments name the scale
    else:
        refs = {e: common for e in (trace_ids or {""})}
    own_label = rel.common_label(list(refs.values()))
    if pscale.get_scale() != rel.SCALE_LI:
        return traces, own_label, ""
    if any(rel.offset_vs_li(r) is None for r in refs.values()):
        names = sorted({r or "none stated" for r in refs.values() if rel.offset_vs_li(r) is None})
        note = f"Shown vs reference: the offset to Li+/Li is unknown for {', '.join(names)}."
        return traces, own_label, (note if traces else "")
    if not traces:
        return traces, rel.LI_SCALE, ""  # nothing to draw yet, but the axis already names the scale
    out = []
    for t in traces:
        off = float(rel.offset_vs_li(refs.get(getattr(t, "experiment_id", ""), common)) or 0.0)
        if off == 0.0:
            out.append(t)
            continue
        peaks = getattr(t, "peaks", None)
        extra = {"peaks": [replace(p, voltage_V=p.voltage_V + off) for p in peaks]} if peaks else {}
        out.append(replace(t, voltage_V=np.asarray(t.voltage_V, dtype=float) + off, **extra))
    return out, rel.LI_SCALE, ""


def _scale_note_annotation(note: str) -> dict[str, Any]:
    """A small note above the plot area (shown when the Li+/Li scale was asked for but could not be applied)."""
    return {
        "text": note, "showarrow": False, "xref": "paper", "yref": "paper", "x": 0.0, "y": 1.0, "xanchor": "left",
        "yanchor": "bottom", "font": {"family": PLOT_FONT_FAMILY, "size": 11, "color": "#9a3412"},
    }  # fmt: skip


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
    legend_position: str = "auto",
    experiment_references: dict[str, str] | None = None,
    step_colors: dict[int, tuple[str, str]] | None = None,
) -> go.Figure:
    """Build a publication-standard Plotly figure for charge/discharge profiles.

    ``step_colors`` (Phase 12b, one experiment): ``{cycle: (step label, colour)}`` colours each cycle by its rate step with one legend
    line per step instead of the cycle colour bar.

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
        x_title = (
            f"Specific Capacity (mAh/g [ref: {reference_label}])" if reference_label else "Specific Capacity (mAh/g)"
        )
    elif mode == "areal":
        x_title = "Areal Capacity (mAh/cm²)"
    else:
        x_title = "Capacity (mAh)"

    traces, scale_label, scale_note = _apply_potential_scale(traces, reference_electrode, experiment_references)
    y_title = f"Voltage (V vs {scale_label})" if scale_label else "Voltage (V)"

    unit_str = "mAh" if mode == "nominal" else ("mAh/g" if mode == "specific" else "mAh/cm²")

    # Autoscale calculation including negative voltages and capacities
    if traces and any(len(t.voltage_V) > 0 for t in traces):
        valid_traces = [t for t in traces if len(t.voltage_V) > 0]
        finite_vs = [float(v) for t in valid_traces for v in t.voltage_V if np.isfinite(v)]
        if finite_vs:
            min_v = min(finite_vs)
            max_v = max(finite_vs)
            v_span = max(0.1, max_v - min_v)
            y_range = [min_v - 0.05 * v_span, max_v + 0.05 * v_span]
        else:
            y_range = [-1.0, 5.0]

        finite_qs = [float(q) for t in valid_traces for q in t.capacity_display if np.isfinite(q)]
        if finite_qs:
            min_q = min(finite_qs)
            max_q = max(finite_qs)
            q_span = max(1e-4, max_q - min(0.0, min_q))
            x_lower = min_q - 0.03 * q_span if min_q < 0.0 else 0.0
            x_upper = max(0.0001, max_q + 0.05 * q_span)
            x_range = [x_lower, x_upper]
        else:
            x_range = [0.0, 1.0]
    else:
        y_range = [-1.0, 5.0]
        x_range = [0.0, 1.0]

    # Select trace class: for export ALWAYS go.Scatter (vector); on screen go.Scatter unless use_webgl
    scatter_cls = go.Scatter if (is_export or not use_webgl) else go.Scattergl

    # Populate traces
    annotations: list[dict[str, Any]] = [_scale_note_annotation(scale_note)] if scale_note else []

    # 1. Add line-style key entries (neutral slate color) at the top of the combined legend
    if not is_single_exp:
        has_charge = any(t.direction == "charge" for t in traces if len(t.voltage_V) > 0)
        has_discharge = any(t.direction == "discharge" for t in traces if len(t.voltage_V) > 0)
        if has_charge:
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="lines",
                    line={"color": "#475569", "width": 2, "dash": "solid"},
                    name="Charge",
                    legendgroup="__style_charge",
                    showlegend=True,
                    hoverinfo="none",
                )
            )
        if has_discharge:
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="lines",
                    line={"color": "#475569", "width": 2, "dash": "dash"},
                    name="Discharge",
                    legendgroup="__style_discharge",
                    showlegend=True,
                    hoverinfo="none",
                )
            )

    if is_single_exp:
        # Single experiment: Viridis by cycle with ColorBar
        cycles = [t.cycle for t in traces] if traces else [1]
        min_c = min(cycles) if cycles else 1
        max_c = max(cycles) if cycles else 1

        for t in traces:
            color = step_colors[t.cycle][1] if step_colors and t.cycle in step_colors else get_cycle_color(t.cycle, min_c, max_c)
            dash_style = step_dash(step_colors.get(t.cycle) if step_colors else None, t.direction)
            custom_data = (
                np.column_stack(
                    [
                        np.full(len(t.voltage_V), t.display_name),
                        np.full(len(t.voltage_V), t.cycle),
                        np.full(len(t.voltage_V), t.direction),
                        np.full(len(t.voltage_V), unit_str),
                    ]
                )
                if len(t.voltage_V) > 0
                else None
            )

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

        if step_colors:  # coloured by rate step: a legend line per step, no cycle colour bar
            _add_step_legend(fig, traces, step_colors, 2.5)
            max_c = min_c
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

    else:
        # Multiple experiments: Okabe-Ito palette per experiment, legendgroup
        seen_exp_legend: set[str] = set()

        # If comparison_info provided, use its sequence to preserve stable colors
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
            exp_idx = exp_order.index(t.experiment_id) if t.experiment_id in exp_order else 0
            color = get_dataset_color(exp_idx)
            dash_style = "solid" if t.direction == "charge" else "dash"
            if len(t.voltage_V) > 0:
                seen_exp_legend.add(t.experiment_id)

            exp_display = exp_name_map.get(t.experiment_id) or t.display_name

            custom_data = (
                np.column_stack(
                    [
                        np.full(len(t.voltage_V), exp_display),
                        np.full(len(t.voltage_V), t.cycle),
                        np.full(len(t.voltage_V), t.direction),
                        np.full(len(t.voltage_V), unit_str),
                    ]
                )
                if len(t.voltage_V) > 0
                else None
            )

            fig.add_trace(
                scatter_cls(
                    x=t.capacity_display,
                    y=t.voltage_V,
                    mode="lines",
                    line={"color": color, "width": line_w, "dash": dash_style},
                    name=format_plot_legend_name(exp_display),
                    legendgroup=t.experiment_id,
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

        # 2. Add experiment entries into the combined legend (One plot mode only; Dashboard uses colored chips)
        if not is_dashboard:
            target_exps = exp_order if exp_order else list(seen_exp_legend)
            for idx, eid in enumerate(target_exps):
                color = get_dataset_color(idx)
                dname = exp_name_map.get(eid) or eid
                if eid in seen_exp_legend:
                    fig.add_trace(
                        go.Scatter(
                            x=[None],
                            y=[None],
                            mode="lines",
                            line={"color": color, "width": 2.5, "dash": "solid"},
                            name=format_plot_legend_name(dname),
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )
                else:
                    missing_name = (
                        f"{dname} (no cycle {cycle_label})" if cycle_label else f"{dname} (no matching cycles)"
                    )
                    fig.add_trace(
                        go.Scatter(
                            x=[None],
                            y=[None],
                            mode="lines",
                            line={"color": color, "width": 2.5, "dash": "solid"},
                            name=format_plot_legend_name(missing_name),
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )

    # Auto legend placement calculation
    legend_traces = [tr for tr in fig.data if getattr(tr, "showlegend", False)]
    n_entries = len(legend_traces)
    longest_label = max((len(str(getattr(tr, "name", ""))) for tr in legend_traces), default=0)
    traces_pts = [(t.capacity_display, t.voltage_V) for t in traces if len(t.voltage_V) > 0]

    placement = choose_legend_placement(
        traces_pts=traces_pts,
        x_range=x_range,
        y_range=y_range,
        n_entries=n_entries,
        longest_label_len=longest_label,
        font_size_px=legend_font_px,
        plot_width_px=plot_w if is_export else (450.0 if is_dashboard else 650.0),
        plot_height_px=plot_h if is_export else (340.0 if is_dashboard else 450.0),
        requested_position=legend_position,
    )

    # Layout styling with Clean Laboratory publication standard
    has_colorbar = is_single_exp and (max_c > min_c)
    right_margin = 75 if has_colorbar else 25
    if placement.get("right_margin"):
        right_margin = max(right_margin, placement["right_margin"])
    top_margin = 32 if has_colorbar else 15
    if placement.get("top_margin"):
        top_margin = max(top_margin, placement["top_margin"])

    layout_kwargs: dict[str, Any] = {
        "template": "simple_white",
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "font": {"family": PLOT_FONT_FAMILY, "color": "#000000"},
        "title": {
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        }
        if title
        else None,
        "margin": {"l": 65, "r": right_margin, "t": top_margin, "b": 55},
        "annotations": annotations,
        "showlegend": placement["showlegend"],
        "legend": placement["legend"] if placement["showlegend"] else None,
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
    legend_position: str = "auto",
    experiment_references: dict[str, str] | None = None,
    step_colors: dict[int, tuple[str, str]] | None = None,
) -> go.Figure:
    """Build a publication-standard Plotly figure for differential capacity (dQ/dV).

    ``step_colors``: as in :func:`build_profile_figure` (Phase 12b, colour by rate step).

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
    traces, scale_label, scale_note = _apply_potential_scale(traces, reference_electrode, experiment_references)
    x_title = f"Voltage (V vs {scale_label})" if scale_label else "Voltage (V)"
    if mode == "specific":
        y_title = f"dQ/dV (mAh·g⁻¹·V⁻¹ [ref: {reference_label}])" if reference_label else "dQ/dV (mAh·g⁻¹·V⁻¹)"
    elif mode == "areal":
        y_title = "dQ/dV (mAh·cm⁻²·V⁻¹)"
    else:
        y_title = "dQ/dV (mAh/V)"

    unit_str = "mAh/V" if mode == "nominal" else ("mAh·g⁻¹·V⁻¹" if mode == "specific" else "mAh·cm⁻²·V⁻¹")

    # Autoscale calculation including negative voltages and spikes
    if traces and any(len(t.voltage_V) > 0 for t in traces):
        valid_traces = [t for t in traces if len(t.voltage_V) > 0]
        finite_vs = [float(v) for t in valid_traces for v in t.voltage_V if np.isfinite(v)]
        if finite_vs:
            min_v = min(finite_vs)
            max_v = max(finite_vs)
            v_span = max(0.05, max_v - min_v)
            x_range = [min_v - 0.05 * v_span, max_v + 0.05 * v_span]
        else:
            x_range = [-1.0, 4.0]

        # Y-range considering smoothed (and raw if overlay is active)
        finite_ys: list[float] = []
        for t in valid_traces:
            finite_ys.extend(float(y) for y in t.dq_dv if np.isfinite(y))
            if show_raw_overlay and len(t.dq_dv_raw) > 0:
                finite_ys.extend(float(y) for y in t.dq_dv_raw if np.isfinite(y))

        if finite_ys:
            min_y = min(finite_ys)
            max_y = max(finite_ys)
            y_span = max(0.01, max_y - min_y)
            y_range = [min_y - 0.05 * y_span, max_y + 0.05 * y_span]
        else:
            y_range = [-1.0, 10.0]
    else:
        x_range = [-1.0, 4.0]
        y_range = [-1.0, 10.0]

    # Select trace class: for export ALWAYS go.Scatter (vector); on screen go.Scatter unless use_webgl
    scatter_cls = go.Scatter if (is_export or not use_webgl) else go.Scattergl

    annotations: list[dict[str, Any]] = [_scale_note_annotation(scale_note)] if scale_note else []

    # 1. Add line-style key entries (neutral slate color) at the top of the combined legend
    if not is_single_exp:
        has_charge = any(t.direction == "charge" for t in traces if len(t.voltage_V) > 0)
        has_discharge = any(t.direction == "discharge" for t in traces if len(t.voltage_V) > 0)
        if has_charge:
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="lines",
                    line={"color": "#475569", "width": 2, "dash": "solid"},
                    name="Charge",
                    legendgroup="__style_charge",
                    showlegend=True,
                    hoverinfo="none",
                )
            )
        if has_discharge:
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="lines",
                    line={"color": "#475569", "width": 2, "dash": "dash"},
                    name="Discharge",
                    legendgroup="__style_discharge",
                    showlegend=True,
                    hoverinfo="none",
                )
            )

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
            color = step_colors[t.cycle][1] if step_colors and t.cycle in step_colors else get_cycle_color(t.cycle, min_c, max_c)
            dash_style = step_dash(step_colors.get(t.cycle) if step_colors else None, t.direction)
            custom_data = np.column_stack(
                [
                    np.full(len(t.voltage_V), t.display_name),
                    np.full(len(t.voltage_V), t.cycle),
                    np.full(len(t.voltage_V), t.direction),
                    np.full(len(t.voltage_V), unit_str),
                ]
            )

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
                        customdata=np.column_stack(
                            [
                                np.full(len(p_v), t.cycle),
                                np.full(len(p_v), t.direction),
                                np.full(len(p_v), unit_str),
                            ]
                        ),
                        hovertemplate=(
                            "<b>Peak (Cycle %{customdata[0]} · %{customdata[1]})</b><br>"
                            "Voltage: %{x:.4f} V<br>"
                            "dQ/dV: %{y:.4f} %{customdata[2]}<extra></extra>"
                        ),
                    )
                )

        if step_colors:  # coloured by rate step: a legend line per step, no cycle colour bar
            _add_step_legend(fig, traces, step_colors, 2.5)
            max_c = min_c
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
            if len(t.voltage_V) > 0:
                seen_exp_legend.add(t.experiment_id)

            exp_display = exp_name_map.get(t.experiment_id) or t.display_name
            custom_data = np.column_stack(
                [
                    np.full(len(t.voltage_V), exp_display),
                    np.full(len(t.voltage_V), t.cycle),
                    np.full(len(t.voltage_V), t.direction),
                    np.full(len(t.voltage_V), unit_str),
                ]
            )

            fig.add_trace(
                scatter_cls(
                    x=t.voltage_V,
                    y=t.dq_dv,
                    mode="lines",
                    line={"color": color, "width": line_w, "dash": dash_style},
                    name=format_plot_legend_name(exp_display),
                    legendgroup=t.experiment_id,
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
                        legendgroup=t.experiment_id,
                        showlegend=False,
                        customdata=np.column_stack(
                            [
                                np.full(len(p_v), exp_display),
                                np.full(len(p_v), t.cycle),
                                np.full(len(p_v), t.direction),
                                np.full(len(p_v), unit_str),
                            ]
                        ),
                        hovertemplate=(
                            "<b>Peak: %{customdata[0]} (Cycle %{customdata[1]} · %{customdata[2]})</b><br>"
                            "Voltage: %{x:.4f} V<br>"
                            "dQ/dV: %{y:.4f} %{customdata[3]}<extra></extra>"
                        ),
                    )
                )

        # 2. Add experiment entries into the combined legend (One plot mode only; Dashboard uses colored chips)
        if not is_dashboard:
            target_exps = exp_order if exp_order else list(seen_exp_legend)
            for idx, eid in enumerate(target_exps):
                color = get_dataset_color(idx)
                dname = exp_name_map.get(eid) or eid
                if eid in seen_exp_legend:
                    fig.add_trace(
                        go.Scatter(
                            x=[None],
                            y=[None],
                            mode="lines",
                            line={"color": color, "width": 2.5, "dash": "solid"},
                            name=format_plot_legend_name(dname),
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )
                else:
                    missing_name = (
                        f"{dname} (no cycle {cycle_label})" if cycle_label else f"{dname} (no matching cycles)"
                    )
                    fig.add_trace(
                        go.Scatter(
                            x=[None],
                            y=[None],
                            mode="lines",
                            line={"color": color, "width": 2.5, "dash": "solid"},
                            name=format_plot_legend_name(missing_name),
                            legendgroup=eid,
                            showlegend=True,
                            hoverinfo="none",
                        )
                    )

    # Auto legend placement calculation
    legend_traces = [tr for tr in fig.data if getattr(tr, "showlegend", False)]
    n_entries = len(legend_traces)
    longest_label = max((len(str(getattr(tr, "name", ""))) for tr in legend_traces), default=0)
    traces_pts = [(t.voltage_V, t.dq_dv) for t in traces if len(t.voltage_V) > 0]

    placement = choose_legend_placement(
        traces_pts=traces_pts,
        x_range=x_range,
        y_range=y_range,
        n_entries=n_entries,
        longest_label_len=longest_label,
        font_size_px=legend_font_px,
        plot_width_px=plot_w if is_export else (450.0 if is_dashboard else 650.0),
        plot_height_px=plot_h if is_export else (340.0 if is_dashboard else 450.0),
        requested_position=legend_position,
    )

    # Layout styling with Clean Laboratory publication standard
    has_colorbar = is_single_exp and (max_c > min_c)
    right_margin = 75 if has_colorbar else 25
    if placement.get("right_margin"):
        right_margin = max(right_margin, placement["right_margin"])
    top_margin = 32 if has_colorbar else 15
    if placement.get("top_margin"):
        top_margin = max(top_margin, placement["top_margin"])

    layout_kwargs: dict[str, Any] = {
        "template": "simple_white",
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "font": {"family": PLOT_FONT_FAMILY, "color": "#000000"},
        "title": {
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        }
        if title
        else None,
        "margin": {"l": 65, "r": right_margin, "t": top_margin, "b": 55},
        "annotations": annotations,
        "showlegend": placement["showlegend"],
        "legend": placement["legend"] if placement["showlegend"] else None,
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
    legend_position: str = "auto",
    earlier_rows: dict[str, list[CycleSummaryRow]] | None = None,
) -> go.Figure:
    """Build a publication-standard Plotly figure for Efficiency and Cycle Summary.

    ``earlier_rows`` (experiment id → rows, ``ui.cycle_numbering.earlier_rows``): the cycles hidden by "Treat cycle N as cycle 1",
    drawn as grey ✕ at their shown numbers (zero and below), only in these two plots.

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

    earlier = {k: v for k, v in (earlier_rows or {}).items() if v}
    all_cycles.extend(r.cycle for rows_ in earlier.values() for r in rows_)
    min_cyc = min(all_cycles) if all_cycles else 1
    max_cyc = max(all_cycles) if all_cycles else 1
    # Phase 12b: cycles of a step with no usable capacity are drawn as measured, with hollow markers
    hollow_cycles: set[int] = {
        c for _e, _n, _r, blocks in datasets_summary for b in blocks if getattr(b, "no_capacity", False)
        for c in range(b.start_cycle, b.end_cycle + 1)
    }  # fmt: skip

    def _symbols(xs: Sequence[int], base: str) -> Any:
        if not hollow_cycles:
            return base
        return [f"{base}-open" if (x in hollow_cycles and not base.endswith("-open")) else base for x in xs]

    def _marker(xs: Sequence[int], base: str, color: str) -> dict[str, Any]:
        """The marker of a capacity / retention trace: unchanged unless a no-capacity step makes some points hollow."""
        if not hollow_cycles:
            return {"symbol": base, "size": 7, "color": color}
        return {"symbol": _symbols(xs, base), "size": 7, "color": color, "line": {"width": 1.5, "color": color}}
    x_range = [(min_cyc - 0.5) if earlier else max(0.5, min_cyc - 0.5), max_cyc + 0.5] if all_cycles else [0.5, 10.5]

    def _earlier_traces(kind: str, direction: str) -> list[tuple[list[int], list[float]]]:
        """Grey ✕ for the cycles hidden by the renumbering (one trace per experiment and quantity); the points are returned for the
        legend placement. ``kind``: ``retention`` or ``capacity``."""
        pts: list[tuple[list[int], list[float]]] = []
        for eid, name, _rows, _blocks in datasets_summary:
            hidden = earlier.get(eid) or []
            quantities = [("Retention", [(r.cycle, r.retention_pct) for r in hidden], "%")] if kind == "retention" else []
            if kind == "capacity":
                if direction in ("Discharge", "Both"):
                    quantities.append(("Discharge", [(r.cycle, r.q_discharge_disp) for r in hidden if r.q_discharge_Ah > 1e-9], unit_str))
                if direction in ("Charge", "Both"):
                    quantities.append(("Charge", [(r.cycle, r.q_charge_disp) for r in hidden if r.q_charge_Ah > 1e-9], unit_str))
            for label, xy, unit in quantities:
                xy = [(x, y) for x, y in xy if y is not None and math.isfinite(y)]
                if not xy:
                    continue
                xs, ys = [x for x, _ in xy], [float(y) for _, y in xy]
                pts.append((xs, ys))
                fig.add_trace(
                    go.Scatter(
                        x=xs, y=ys, mode="markers", name="Earlier cycles", legendgroup=f"exp_{eid}", showlegend=False,
                        marker={"symbol": "x", "size": 8, "color": "#94a3b8", "line": {"width": 1.5, "color": "#94a3b8"}},
                        hovertemplate=(
                            f"<b>{html.escape(name)} (before cycle 1, hidden elsewhere)</b><br>Cycle %{{x}} ({label})<br>"
                            f"%{{y:.4g}} {unit}<extra></extra>"
                        ),
                    )
                )
        if pts:  # one neutral legend entry for the style
            fig.add_trace(
                go.Scatter(
                    x=[None], y=[None], mode="markers", name="Earlier cycles", legendgroup="__style_earlier", showlegend=True,
                    marker={"symbol": "x", "size": 8, "color": "#94a3b8", "line": {"width": 1.5, "color": "#94a3b8"}}, hoverinfo="none",
                )
            )
        return pts

    rate_labels_drawn = False
    # 1. Rate capability (Phase 12a): one block per detected rate step, a dotted separator between steps and the step's rate written
    # above it, as in a standard rate-capability figure; the recovery step is named, a formation step is greyed (both are suggestions).
    if show_rate_bands and datasets_summary:
        primary_blocks = datasets_summary[0][3]
        if len(primary_blocks) >= 2:
            rate_labels_drawn = True
            for idx, b in enumerate(primary_blocks):
                x0 = b.start_cycle - 0.5
                x1 = b.end_cycle + 0.5
                if idx > 0:
                    fig.add_vline(x=x0, line_width=1, line_dash="dot", line_color="#64748b", layer="below")
                role = getattr(b, "role", "rate")
                label = html.escape(b.c_rate_label)
                # only the rate / current value is written above the plot (one line, so it is never clipped); the role is in the hover
                # and in the Rate steps table
                from kabal.core.analysis.rate import ROLE_TEXT

                role_text = ROLE_TEXT.get(role, "")
                hover = f"{label} · {role_text}" if role_text else label
                if getattr(b, "no_capacity", False) or getattr(b, "low_capacity", False):
                    from kabal.core.analysis.rate import LOW_CAPACITY_NOTE, NO_CAPACITY_NOTE

                    note = NO_CAPACITY_NOTE if getattr(b, "no_capacity", False) else LOW_CAPACITY_NOTE
                    fig.add_annotation(
                        x=(x0 + x1) / 2.0, y=0.02, yref="paper", yanchor="bottom",
                        text="<i>" + html.escape(note).replace(" (", "<br>(") + "</i>", showarrow=False,
                        font={"family": PLOT_FONT_FAMILY, "size": 9, "color": "#64748b"}, align="center", name=f"rate-step-{idx + 1}-note",
                    )  # fmt: skip
                fig.add_annotation(
                    x=(x0 + x1) / 2.0,
                    y=1.0,
                    yref="paper",
                    yanchor="bottom",
                    text=label,
                    hovertext=hover,
                    showarrow=False,
                    font={
                        "family": PLOT_FONT_FAMILY,
                        "size": 10,
                        "color": "#94a3b8" if role == "formation" else "#334155",
                    },
                    align="center",
                    name=f"rate-step-{idx + 1}",
                )

    # 2. Add Traces
    if view_type == "retention":
        y_title = "Retention (%)"

        fig.add_hline(
            y=100.0,
            line_dash="dash",
            line_color="#94a3b8",
            line_width=1.2,
        )

        # 1. Add style entries at top of legend
        fig.add_trace(
            go.Scatter(
                x=[None],
                y=[None],
                mode="markers",
                marker={"symbol": "circle", "size": 7, "color": "#475569"},
                name="Retention",
                legendgroup="__style_retention",
                showlegend=True,
                hoverinfo="none",
            )
        )
        has_any_incomplete = any(any(not r.is_complete for r in rows) for _, _, rows, _ in datasets_summary)
        if show_incomplete_cycles and has_any_incomplete:
            fig.add_trace(
                go.Scatter(
                    x=[None],
                    y=[None],
                    mode="markers",
                    name="Incomplete",
                    marker={"symbol": "x", "size": 8, "color": "#94a3b8", "line": {"width": 1.5, "color": "#94a3b8"}},
                    legendgroup="__style_incomplete",
                    showlegend=True,
                    hoverinfo="none",
                )
            )

        all_ret_pts: list[tuple[Sequence[float], Sequence[float]]] = []
        for exp_idx, (exp_id, exp_name, rows, _blocks) in enumerate(datasets_summary):
            col = get_dataset_color(exp_idx)
            complete_rows = [r for r in rows if r.is_complete]
            incomplete_rows = [r for r in rows if not r.is_complete]

            valid_rows = [r for r in complete_rows if r.retention_pct is not None and not math.isnan(r.retention_pct)]
            if valid_rows:
                xs = [r.cycle for r in valid_rows]
                ys = [r.retention_pct for r in valid_rows]
                all_ret_pts.append((xs, ys))

                fig.add_trace(
                    go.Scatter(
                        x=xs,
                        y=ys,
                        mode="lines+markers",
                        name=format_plot_legend_name(exp_name),
                        marker=_marker(xs, "circle", col),
                        line={"color": col, "width": line_w},
                        legendgroup=f"exp_{exp_id}",
                        showlegend=True,
                        hovertemplate=(f"<b>{exp_name}</b><br>Cycle %{{x}}<br>Retention: %{{y:.2f}} %<extra></extra>"),
                    )
                )

            if show_incomplete_cycles and incomplete_rows:
                inc_ret = [
                    r for r in incomplete_rows if r.retention_pct is not None and not math.isnan(r.retention_pct)
                ]
                if inc_ret:
                    xs_inc = [r.cycle for r in inc_ret]
                    ys_inc = [r.retention_pct for r in inc_ret]
                    all_ret_pts.append((xs_inc, ys_inc))
                    fig.add_trace(
                        go.Scatter(
                            x=xs_inc,
                            y=ys_inc,
                            mode="markers",
                            name="Incomplete cycle",
                            marker={
                                "symbol": "x",
                                "size": 8,
                                "color": "#94a3b8",
                                "line": {"width": 1.5, "color": "#94a3b8"},
                            },
                            legendgroup=f"exp_{exp_id}",
                            showlegend=False,
                            hovertemplate=(
                                f"<b>{exp_name} (Incomplete)</b><br>"
                                "Cycle %{x}<br>"
                                "Retention: %{y:.2f} %<extra></extra>"
                            ),
                        )
                    )

        all_ret_pts.extend(_earlier_traces("retention", ""))
        all_ret_ys = [float(y) for _, ys in all_ret_pts for y in ys if math.isfinite(y)]
        if all_ret_ys:
            min_r = min(all_ret_ys)
            max_r = max(all_ret_ys)
            span_r = max(max_r - min_r, 5.0)
            ret_lower = min(0.0, min_r - 5.0)
            ret_upper = max(105.0, max_r + 5.0, max_r + 0.05 * span_r)
            ret_y_range = [ret_lower, ret_upper]
        else:
            ret_y_range = [0.0, 110.0]

        legend_traces = [tr for tr in fig.data if getattr(tr, "showlegend", False)]
        n_entries = len(legend_traces)
        longest_label = max((len(str(getattr(tr, "name", ""))) for tr in legend_traces), default=0)

        placement = choose_legend_placement(
            traces_pts=all_ret_pts,
            x_range=x_range,
            y_range=ret_y_range,
            n_entries=n_entries,
            longest_label_len=longest_label,
            font_size_px=legend_font_px,
            plot_width_px=plot_w if is_export else (450.0 if is_dashboard else 650.0),
            plot_height_px=plot_h if is_export else (340.0 if is_dashboard else 450.0),
            requested_position=legend_position,
        )

        top_margin = RATE_LABEL_MARGIN_PX if rate_labels_drawn else 15
        if placement.get("top_margin"):
            top_margin = max(top_margin, placement["top_margin"])
        right_margin = 25
        if placement.get("right_margin"):
            right_margin = max(right_margin, placement["right_margin"])

        ret_layout_kwargs: dict[str, Any] = {
            "margin": {"l": 75, "r": right_margin, "t": top_margin, "b": 55},
            "plot_bgcolor": "#ffffff",
            "paper_bgcolor": "#ffffff",
            "annotations": annotations,
            "showlegend": placement["showlegend"],
            "legend": placement["legend"] if placement["showlegend"] else None,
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
            range=ret_y_range,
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
    y2_title = "CE (%)"
    cap_dir_clean = capacity_direction.strip().capitalize()

    # Pre-calculate capacity y-axis range with headroom padding
    all_caps: list[float] = []
    for _eid, _name, rows, _blocks in datasets_summary:
        target_rows = rows if show_incomplete_cycles else [r for r in rows if r.is_complete]
        if cap_dir_clean in ("Discharge", "Both"):
            all_caps.extend(
                r.q_discharge_disp
                for r in target_rows
                if r.q_discharge_Ah > 1e-9 and r.q_discharge_disp is not None and not math.isnan(r.q_discharge_disp)
            )
        if cap_dir_clean in ("Charge", "Both"):
            all_caps.extend(
                r.q_charge_disp
                for r in target_rows
                if r.q_charge_Ah > 1e-9 and r.q_charge_disp is not None and not math.isnan(r.q_charge_disp)
            )

    for rows_ in earlier.values():
        if cap_dir_clean in ("Discharge", "Both"):
            all_caps.extend(r.q_discharge_disp for r in rows_ if r.q_discharge_Ah > 1e-9)
        if cap_dir_clean in ("Charge", "Both"):
            all_caps.extend(r.q_charge_disp for r in rows_ if r.q_charge_Ah > 1e-9)
    finite_caps = [float(c) for c in all_caps if math.isfinite(c)]
    if finite_caps:
        min_c = min(finite_caps)
        max_c = max(finite_caps)
        span_c = max(max_c - min_c, abs(max_c) * 0.1, 1e-3)
        cap_lower = min_c - 0.05 * span_c if min_c < 0.0 else max(0.0, min_c - 0.05 * span_c)
        cap_upper = max(cap_lower + 1e-4, max_c + 0.08 * span_c)
        cap_y_range = [cap_lower, cap_upper]
    else:
        cap_y_range = [0.0, 1.0]

    y2_range: list[float]
    all_ce_vals = [
        float(r.coulombic_efficiency_pct)
        for _, _, rows, _ in datasets_summary
        for r in (rows if show_incomplete_cycles else [row for row in rows if row.is_complete])
        if r.coulombic_efficiency_pct is not None and math.isfinite(r.coulombic_efficiency_pct)
    ]
    if all_ce_vals:
        min_ce = min(all_ce_vals)
        max_ce = max(all_ce_vals)
        if show_ce and ce_autoscale:
            span_ce = max(max_ce - min_ce, 1.0)
            y2_range = [min_ce - 0.05 * span_ce, max_ce + 0.05 * span_ce]
        else:
            base_lower = float(ce_range[0])
            base_upper = float(ce_range[1])
            lower = min(base_lower, float(math.floor(min_ce) - 2))
            upper = max(base_upper, float(math.ceil(max_ce) + 1))
            y2_range = [lower, upper]
    else:
        y2_range = [float(ce_range[0]), float(ce_range[1])]

    # 1. Add line-style key entries (neutral slate color) at the top of the combined legend
    if cap_dir_clean in ("Discharge", "Both"):
        fig.add_trace(
            go.Scatter(
                x=[None],
                y=[None],
                mode="markers",
                marker={"symbol": "circle", "size": 7, "color": "#475569"},
                name="Discharge",
                legendgroup="__style_discharge",
                showlegend=True,
                hoverinfo="none",
            )
        )
    if cap_dir_clean in ("Charge", "Both"):
        fig.add_trace(
            go.Scatter(
                x=[None],
                y=[None],
                mode="markers",
                marker={
                    "symbol": "circle-open",
                    "size": 7,
                    "color": "#475569",
                    "line": {"width": 1.5, "color": "#475569"},
                },
                name="Charge",
                legendgroup="__style_charge",
                showlegend=True,
                hoverinfo="none",
            )
        )
    if show_ce:
        fig.add_trace(
            go.Scatter(
                x=[None],
                y=[None],
                yaxis="y2",
                mode="markers",
                marker={"symbol": "diamond", "size": 7, "color": "#475569"},
                name="CE",
                legendgroup="__style_ce",
                showlegend=True,
                hoverinfo="none",
            )
        )
    has_any_incomplete = any(any(not r.is_complete for r in rows) for _, _, rows, _ in datasets_summary)
    if show_incomplete_cycles and has_any_incomplete:
        fig.add_trace(
            go.Scatter(
                x=[None],
                y=[None],
                mode="markers",
                name="Incomplete",
                marker={"symbol": "x", "size": 8, "color": "#94a3b8", "line": {"width": 1.5, "color": "#94a3b8"}},
                legendgroup="__style_incomplete",
                showlegend=True,
                hoverinfo="none",
            )
        )

    total_out_of_range_ce = 0
    all_cap_pts: list[tuple[Sequence[float], Sequence[float]]] = []
    all_ce_pts: list[
        tuple[Sequence[float], Sequence[float]]
    ] = []  # on the secondary axis: tested in its own coordinates

    for exp_idx, (exp_id, exp_name, rows, _blocks) in enumerate(datasets_summary):
        col = get_dataset_color(exp_idx)
        first_trace_of_exp = True
        complete_rows = [r for r in rows if r.is_complete]
        incomplete_rows = [r for r in rows if not r.is_complete]

        # Discharge trace (filled circle)
        if cap_dir_clean in ("Discharge", "Both"):
            # a no-capacity step is plotted as measured (its near-zero capacities are kept)
            dis_rows = [r for r in complete_rows if r.q_discharge_Ah > 1e-9 or (r.cycle in hollow_cycles and r.q_discharge_Ah >= 0)]
            if dis_rows:
                show_leg = first_trace_of_exp
                if show_leg:
                    first_trace_of_exp = False
                xs_dis = [r.cycle for r in dis_rows]
                ys_dis = [r.q_discharge_disp for r in dis_rows]
                all_cap_pts.append((xs_dis, ys_dis))
                fig.add_trace(
                    go.Scatter(
                        x=xs_dis,
                        y=ys_dis,
                        mode="lines+markers",
                        name=format_plot_legend_name(exp_name),
                        marker=_marker(xs_dis, "circle", col),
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
            ch_rows = [r for r in complete_rows if r.q_charge_Ah > 1e-9 or (r.cycle in hollow_cycles and r.q_charge_Ah >= 0)]
            if ch_rows:
                show_leg = first_trace_of_exp
                if show_leg:
                    first_trace_of_exp = False
                xs_ch = [r.cycle for r in ch_rows]
                ys_ch = [r.q_charge_disp for r in ch_rows]
                all_cap_pts.append((xs_ch, ys_ch))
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
            ce_rows = [
                r
                for r in complete_rows
                if r.coulombic_efficiency_pct is not None and not math.isnan(r.coulombic_efficiency_pct)
            ]
            if ce_rows:
                ce_col = col
                ce_min = y2_range[0] if not ce_autoscale else None
                ce_max = y2_range[1] if not ce_autoscale else None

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
                        below_hover.append(f"<b>{exp_name}</b><br>Cycle {cyc}<br>CE: {val:.2f} %<extra></extra>")
                        line_x.append(cyc)
                        line_y.append(None)
                        total_out_of_range_ce += 1
                    elif ce_max is not None and val > ce_max:
                        above_x.append(cyc)
                        above_y_clamped.append(ce_max)
                        above_hover.append(f"<b>{exp_name}</b><br>Cycle {cyc}<br>CE: {val:.2f} %<extra></extra>")
                        line_x.append(cyc)
                        line_y.append(None)
                        total_out_of_range_ce += 1
                    else:
                        in_range_x.append(cyc)
                        in_range_y.append(val)
                        line_x.append(cyc)
                        line_y.append(val)

                all_ce_pts.append(([r.cycle for r in ce_rows], [r.coulombic_efficiency_pct for r in ce_rows]))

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
                    show_leg = first_trace_of_exp
                    if show_leg:
                        first_trace_of_exp = False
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
                            hovertemplate=(f"<b>{exp_name}</b><br>Cycle %{{x}}<br>CE: %{{y:.2f}} %<extra></extra>"),
                        )
                    )

                # Clamped below-range points (▼ marker at lower axis edge)
                if below_x:
                    show_leg = first_trace_of_exp
                    if show_leg:
                        first_trace_of_exp = False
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

                # Clamped above-range points (▲ marker at upper axis edge)
                if above_x:
                    show_leg = first_trace_of_exp
                    if show_leg:
                        first_trace_of_exp = False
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

        # Incomplete cycles (when show_incomplete_cycles is True)
        if show_incomplete_cycles and incomplete_rows:
            inc_cap_rows: list[tuple[int, float, str]] = []
            if cap_dir_clean in ("Discharge", "Both"):
                inc_cap_rows.extend(
                    [(r.cycle, r.q_discharge_disp, "Discharge") for r in incomplete_rows if r.q_discharge_Ah > 1e-9]
                )
            if cap_dir_clean in ("Charge", "Both"):
                inc_cap_rows.extend(
                    [(r.cycle, r.q_charge_disp, "Charge") for r in incomplete_rows if r.q_charge_Ah > 1e-9]
                )
            if inc_cap_rows:
                inc_x = [pt[0] for pt in inc_cap_rows]
                inc_y = [pt[1] for pt in inc_cap_rows]
                all_cap_pts.append((inc_x, inc_y))
                fig.add_trace(
                    go.Scatter(
                        x=inc_x,
                        y=inc_y,
                        mode="markers",
                        name="Incomplete cycle",
                        marker={
                            "symbol": "x",
                            "size": 8,
                            "color": "#94a3b8",
                            "line": {"width": 1.5, "color": "#94a3b8"},
                        },
                        legendgroup=f"exp_{exp_id}",
                        showlegend=False,
                        hovertemplate=(
                            f"<b>{exp_name} (Incomplete)</b><br>"
                            "Cycle %{x}<br>"
                            f"Capacity: %{{y:.4f}} {unit_str}<extra></extra>"
                        ),
                    )
                )

    all_cap_pts.extend(_earlier_traces("capacity", cap_dir_clean))
    legend_traces = [tr for tr in fig.data if getattr(tr, "showlegend", False)]
    n_entries = len(legend_traces)
    longest_label = max((len(str(getattr(tr, "name", ""))) for tr in legend_traces), default=0)

    # Layout margins of this figure (l 75 + r 85 with the CE axis, t 15 + b 55) and the card measured in the smoke app (389 x 297 px)
    placement = choose_legend_placement(
        traces_pts=all_cap_pts,
        x_range=x_range,
        y_range=cap_y_range,
        n_entries=n_entries,
        longest_label_len=longest_label,
        font_size_px=legend_font_px,
        plot_width_px=plot_w if is_export else (390.0 if is_dashboard else 650.0),
        plot_height_px=plot_h if is_export else (300.0 if is_dashboard else 450.0),
        requested_position=legend_position,
        traces_pts_y2=all_ce_pts if show_ce else None,
        y2_range=y2_range,
        margin_lr_px=75.0 + (85.0 if show_ce else 25.0),
        margin_tb_px=70.0,
        interpolate_segments=True,
    )

    right_margin = 85 if show_ce else 25
    if placement.get("right_margin"):
        right_margin = max(right_margin, placement["right_margin"])
    top_margin = RATE_LABEL_MARGIN_PX if rate_labels_drawn else 15
    if placement.get("top_margin"):
        top_margin = max(top_margin, placement["top_margin"])

    layout_config: dict[str, Any] = {
        "margin": {"l": 75, "r": right_margin, "t": top_margin, "b": 55},
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "annotations": annotations,
        "showlegend": placement["showlegend"],
        "legend": placement["legend"] if placement["showlegend"] else None,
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


# =============================================================================
# EIS Impedance Spectroscopy Plots (Phase 9a: Nyquist & Bode)
# =============================================================================


# Alias for backward compatibility
format_freq_label = format_measured_freq


def build_rate_summary_figure(
    summaries: Sequence[tuple[str, str, Sequence[Any]]],
    mode: str = "nominal",
    direction: str = "discharge",
    show_grid: bool = False,
    show_retention: bool = True,
    uirevision: Any = None,
    is_dashboard: bool = False,
    retention_mode: str = "first_step",
) -> go.Figure:
    """Capacity vs rate (Phase 12b): one point per rate step, mean ± sample sd of its capacity (error bar; none for n = 1), log x.

    ``summaries``: ``(experiment id, name, [RateSummaryRow])`` (``core.analysis.rate.rate_summary``). The x axis is the C-rate when every
    step shown has one (1C known), else the current; tick labels are the steps' own labels (``C/145``, ``2 µA``). Rate steps are joined
    in order of increasing current; the **recovery** step is a separate open diamond and the **post-rate** steps open squares, never
    joined to the line and never used for retention. Retention is drawn on the right axis (Phase 12e ``retention_mode``): vs the first
    rate step (dotted line through the rate steps), or within each step, last / first included cycle (open triangles, not joined).
    A step with no usable capacity keeps its point, hollow, with the note ``NO_CAPACITY_NOTE``.
    """
    from kabal.core.analysis.rate import (
        LOW_CAPACITY_NOTE,
        NO_CAPACITY_NOTE,
        ROLE_POST_RATE,
        ROLE_RATE,
        ROLE_RECOVERY,
        format_c_rate,
        format_current,
        step_display_label,
        step_tooltip,
    )
    from kabal.core.formatting import format_sig_figs

    fig = go.Figure()
    within_step = retention_mode == "step_first_cycle"
    ret_text = "Retention within the step (last / first cycle)" if within_step else "Retention vs first rate step"
    all_rows = [r for _e, _n, rows in summaries for r in rows]
    use_c_rate = bool(all_rows) and all(r.step.c_rate for r in all_rows)

    def x_of(r: Any) -> float:
        return float(r.step.c_rate) if use_c_rate else float(r.step.nominal_A)

    def tick_of(r: Any) -> str:
        return format_c_rate(r.step.c_rate) if use_c_rate else format_current(r.step.nominal_A)

    unit = {"nominal": "mAh", "specific": "mAh·g⁻¹", "areal": "mAh·cm⁻²"}.get(mode, "mAh")
    y_title = f"{'Charge' if direction == 'charge' else 'Discharge'} capacity ({unit})"
    annotations: list[dict[str, Any]] = []
    ticks: dict[float, str] = {}
    has_retention = False
    style_entries = [("Rate step (mean ± sd)", "circle", True)]

    for exp_idx, (exp_id, exp_name, rows) in enumerate(summaries):
        col = get_dataset_color(exp_idx)
        rate_rows = sorted([r for r in rows if r.step.role == ROLE_RATE and r.mean is not None], key=x_of)
        for r in rows:
            if r.mean is not None:
                ticks.setdefault(x_of(r), tick_of(r))

        def _hover(r: Any, exp_name: str = exp_name) -> str:
            sd = f" ± {format_sig_figs(r.sd, 3)}" if r.sd is not None else ""
            ret = f"<br>{ret_text}: {r.retention_pct:.1f} %" if r.retention_pct is not None else ""
            if getattr(r, "excluded", None):
                ret += f"<br>excluded cycles: {', '.join(str(c) for c in r.excluded)}"
            note = f"<br><i>{NO_CAPACITY_NOTE}</i>" if r.step.no_capacity else (f"<br><i>{LOW_CAPACITY_NOTE}</i>" if r.step.low_capacity else "")
            return (
                f"<b>{html.escape(exp_name)}</b><br>{html.escape(step_display_label(r.step))}<br>{html.escape(step_tooltip(r.step))}<br>"
                f"cycles {r.step.start_cycle}–{r.step.end_cycle} (n = {r.n})<br>"
                f"{format_sig_figs(r.mean, 4)}{sd} {unit}{ret}{note}<extra></extra>"
            )

        if rate_rows:
            fig.add_trace(
                go.Scatter(
                    x=[x_of(r) for r in rate_rows], y=[r.mean for r in rate_rows],
                    error_y={"type": "data", "array": [r.sd or 0.0 for r in rate_rows], "visible": True, "color": col, "thickness": 1.2, "width": 4},
                    mode="lines+markers", name=format_plot_legend_name(exp_name),
                    marker={"symbol": ["circle-open" if r.step.no_capacity else "circle" for r in rate_rows], "size": 9, "color": col,
                            "line": {"width": 1.5, "color": col}},
                    line={"color": col, "width": SCREEN_LINE_WIDTH}, legendgroup=f"exp_{exp_id}", showlegend=len(summaries) > 1 and not is_dashboard,
                    hovertemplate=[_hover(r) for r in rate_rows],
                )
            )  # fmt: skip
        for role, symbol, name in ((ROLE_RECOVERY, "diamond-open", "Recovery"), (ROLE_POST_RATE, "square-open", "Post-rate (not in retention)")):
            pts = [r for r in rows if r.step.role == role and r.mean is not None]
            if not pts:
                continue
            if (name, symbol, False) not in style_entries:
                style_entries.append((name, symbol, False))
            fig.add_trace(
                go.Scatter(
                    x=[x_of(r) for r in pts], y=[r.mean for r in pts],
                    error_y={"type": "data", "array": [r.sd or 0.0 for r in pts], "visible": True, "color": col, "thickness": 1.0, "width": 4},
                    mode="markers", name=name, marker={"symbol": symbol, "size": 11, "color": col, "line": {"width": 2, "color": col}},
                    legendgroup=f"exp_{exp_id}", showlegend=False, hovertemplate=[_hover(r) for r in pts],
                )
            )  # fmt: skip
        top_x = max((x_of(r) for r in rows if r.mean is not None), default=None)
        for r in rows:
            if r.step.no_capacity and r.mean is not None:
                at_right = top_x is not None and x_of(r) >= top_x  # the right-most point: the note goes to its left, inside the plot
                annotations.append({
                    "x": math.log10(x_of(r)), "y": r.mean, "xref": "x", "yref": "y", "text": "<i>" + NO_CAPACITY_NOTE.replace(" (", "<br>(") + "</i>",
                    "showarrow": True, "arrowhead": 0, "arrowwidth": 1, "arrowcolor": "#94a3b8", "ax": -24 if at_right else 0, "ay": -46,
                    "xanchor": "right" if at_right else "center", "align": "right" if at_right else "center",
                    "font": {"family": PLOT_FONT_FAMILY, "size": 10, "color": "#64748b"}, "name": f"no-capacity-{r.step.index}",
                })  # fmt: skip
        if show_retention:
            if within_step:
                ret_rows = sorted([r for r in rows if r.retention_pct is not None and r.mean is not None], key=x_of)
            else:
                ret_rows = [r for r in rate_rows if r.retention_pct is not None]
            if ret_rows:
                has_retention = True
                fig.add_trace(
                    go.Scatter(
                        x=[x_of(r) for r in ret_rows], y=[r.retention_pct for r in ret_rows], yaxis="y2",
                        mode="markers" if within_step else "lines+markers",
                        name="Retention", marker={"symbol": "triangle-up-open", "size": 8, "color": col, "line": {"width": 1.2, "color": col}},
                        line={"color": col, "width": 1.2, "dash": "dot"}, legendgroup=f"exp_{exp_id}", showlegend=False,
                        hovertemplate=[f"<b>{html.escape(exp_name)}</b><br>{html.escape(tick_of(r))}: {r.retention_pct:.1f} %<extra></extra>" for r in ret_rows],
                    )
                )  # fmt: skip

    if has_retention:
        style_entries.append((f"{ret_text} (right axis)", "triangle-up-open", False))
    for name, symbol, _filled in style_entries:
        fig.add_trace(
            go.Scatter(
                x=[None], y=[None], mode="markers", name=name, marker={"symbol": symbol, "size": 9, "color": "#475569", "line": {"width": 1.5, "color": "#475569"}},
                legendgroup=f"__style_{name}", showlegend=True, hoverinfo="none",
            )
        )  # fmt: skip

    xs = sorted(ticks)
    axis_font = {"family": PLOT_FONT_FAMILY, "size": SCREEN_AXIS_FONT_PX, "color": "#000000"}
    tick_font = {"family": PLOT_FONT_FAMILY, "size": SCREEN_TICK_FONT_PX, "color": "#000000"}
    common = {
        "mirror": True, "ticks": "inside", "ticklen": SCREEN_TICK_LEN, "tickwidth": SCREEN_TICK_WIDTH, "showline": True,
        "linecolor": "#000000", "tickcolor": "#000000", "tickfont": tick_font, "showgrid": show_grid,
        "gridcolor": "#cbd5e1" if show_grid else None, "griddash": "dash",
    }  # fmt: skip
    if xs:
        lo, hi = math.log10(xs[0]), math.log10(xs[-1])
        pad = max(0.15, 0.08 * (hi - lo))
        x_range = [lo - pad, hi + pad]
    else:
        x_range = [-1.0, 1.0]
    fig.update_layout(
        template="simple_white", plot_bgcolor="#ffffff", paper_bgcolor="#ffffff", font={"family": PLOT_FONT_FAMILY, "color": "#000000"},
        margin={"l": 75, "r": 75 if has_retention else 25, "t": 15, "b": 105}, autosize=True, annotations=annotations,
        showlegend=True,
        # below the plot: inside, it hid retention points near 100 % (Phase 12e, within-step retention)
        legend={"orientation": "h", "x": 0.0, "y": -0.2, "xanchor": "left", "yanchor": "top", "font": {"size": SCREEN_LEGEND_FONT_PX}},
        uirevision=uirevision,
    )  # fmt: skip
    fig.update_xaxes(
        type="log", title={"text": "C-rate" if use_c_rate else "Current", "font": axis_font}, range=x_range,
        tickvals=xs, ticktext=[ticks[x] for x in xs], **common,
    )  # fmt: skip
    fig.update_yaxes(title={"text": y_title, "font": axis_font}, rangemode="tozero", **common)
    if has_retention:
        fig.update_layout(
            yaxis2={
                "title": {"text": "Retention (%)", "font": axis_font}, "overlaying": "y", "side": "right", "rangemode": "tozero",
                "ticks": "inside", "ticklen": SCREEN_TICK_LEN, "tickfont": tick_font, "showgrid": False, "showline": True, "linecolor": "#000000",
            }
        )  # fmt: skip
    return fig


def _eis_marker(color: str, flag_mask: Any = None, size: int = 4) -> dict[str, Any]:
    """Marker style for EIS traces; points flagged by Lin-KK (``flag_mask`` True) are hollow."""
    if flag_mask is None or not np.any(flag_mask):
        return {"size": size, "color": color}
    symbols = ["circle-open" if flagged else "circle" for flagged in np.asarray(flag_mask, dtype=bool)]
    return {"size": size + 1, "color": color, "symbol": symbols, "line": {"width": 1.2, "color": color}}


def build_nyquist_figure(
    spectra_data: list[dict[str, Any]],
    area_cm2: float | None = None,
    area_confirmed: bool = False,
    normalize_area: bool = False,
    frequency_marker_mode: str = "None",  # "None", "Every decade", "Semicircle tops", "Custom"
    custom_frequency_markers: str = "1 MHz, 100 kHz, 1 kHz, 1 Hz, 0.1 Hz",
    frequency_label_on: str = "First spectrum only",  # "First spectrum only", "All shown spectra"
    max_z_re: float | None = None,
    equal_axes: bool = True,
    exclude_negative_z_re: bool = False,
    frequency_markers: str | None = None,
    show_markers: bool = True,
    show_grid: bool = False,
    is_export: bool = False,
    physical_width_cm: float = 8.5,
    title: str | None = None,
    uirevision: Any = None,
    is_dashboard: bool = False,
    legend_position: str = "auto",
    inner_px: tuple[float, float] | None = None,
) -> go.Figure:
    """Build a publication-standard Plotly figure for Nyquist impedance plots.

    ``inner_px`` is the measured pixel size (width, height) of the plot area inside the axes; when given, both
    axis ranges are computed from it, so 1:1 (equal Ohm per pixel) holds exactly, also for a Max Z' zoom.

    Per Phase 9a specifications & feedback round 2 & 3:
    1. Plot fills the card's plot area (square 1:1 wrapper).
       Strict 1:1 aspect ratio via Python-computed ranges:
       - Cover all data + 3% pad on limiting axis, extend other axis so Ω/px is equal (1:1).
       - Never clip data. Both axes start at 0 (or small negative pad only if data < 0).
       - When Equal axes toggle is OFF: each axis fits its own data (starts at 0).
       - When Exclude points with Z' < 0 is ON: auto ranges ignore points with Z' < 0.
    2. Optional max_z_re zooms high-frequency region with y following 1:1.
    3. Legend: one entry per spectrum, using 8g.4 auto legend placement (choose_legend_placement).
    4. Frequency markers:
       - Default: None (frequency always available in hover).
       - Modes: None, Every decade, Semicircle tops, Custom.
       - At most 6 labels per spectrum; font size equal to tick labels.
       - Outward normal offset from curve (away from other traces/baseline).
       - Drop higher frequency label on overlap; never pile in high-frequency cluster.
    """
    fig = go.Figure()

    # Dimension calculation
    if is_export:
        plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
        plot_h = plot_w
    else:
        plot_h = 500 if not is_dashboard else 340
        plot_w = plot_h
        if inner_px is not None and inner_px[0] > 50 and inner_px[1] > 50:
            # figure size consistent with the measured plot area (margins: l 65, r 25, t 25 (+15 with a title), b 55)
            plot_w = round(inner_px[0] + 65 + 25)
            plot_h = round(inner_px[1] + (40 if title else 25) + 55)

    # Typography & lines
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

    scale_factor = float(area_cm2) if (normalize_area and area_cm2 and area_confirmed) else 1.0
    is_any_normalized = (scale_factor != 1.0) or any(
        (normalize_area and bool(s.get("area_cm2")) and bool(s.get("area_confirmed"))) for s in spectra_data
    )
    unit_str = "Ω·cm²" if is_any_normalized else "Ω"
    x_title = f"Z′ ({unit_str})"
    y_title = f"−Z″ ({unit_str})"

    # Resolve frequency marker mode
    if not show_markers:
        eff_marker_mode = "None"
    elif frequency_markers is not None:
        if frequency_markers.strip().lower() in ("every decade", "every_decade", "decades"):
            eff_marker_mode = "Every decade"
        elif frequency_markers.strip().lower() in ("none", "off", "false", ""):
            eff_marker_mode = "None"
        else:
            eff_marker_mode = "Custom"
            custom_frequency_markers = frequency_markers
    elif frequency_marker_mode.strip().lower() in ("none", "off", "false"):
        eff_marker_mode = "None"
    else:
        eff_marker_mode = frequency_marker_mode

    n_specs = len(spectra_data)
    colors = get_cycle_palette(n_specs) if n_specs > 1 else [OKABE_ITO_PALETTE[0]]

    all_x: list[float] = []
    all_y: list[float] = []
    traces_pts: list[tuple[np.ndarray, np.ndarray]] = []
    processed_spectra = []

    for s_idx, s_item in enumerate(spectra_data):
        df_pts = s_item.get("points_df")
        if df_pts is None or df_pts.empty:
            continue

        label = s_item.get("label") or f"Spectrum {s_idx + 1}"
        color = s_item.get("color") or colors[s_idx % len(colors)]

        if "area_cm2" in s_item:
            item_area = s_item.get("area_cm2")
            item_conf = bool(s_item.get("area_confirmed", False))
            curr_scale = float(item_area) if (normalize_area and item_area and item_conf) else 1.0
        else:
            curr_scale = scale_factor

        x_vals = (df_pts["z_re_Ohm"] * curr_scale).to_numpy(dtype=float)
        y_vals = (df_pts["minus_z_im_Ohm"] * curr_scale).to_numpy(dtype=float)
        freq_vals = df_pts["freq_Hz"].to_numpy(dtype=float)

        z_mod_col = "z_mod_Ohm" if "z_mod_Ohm" in df_pts.columns else None
        if z_mod_col:
            mod_vals = (df_pts[z_mod_col] * curr_scale).to_numpy(dtype=float)
        else:
            mod_vals = np.sqrt(x_vals**2 + y_vals**2)

        phase_col = "phase_deg" if "phase_deg" in df_pts.columns else None
        if phase_col:
            phase_vals = df_pts[phase_col].to_numpy(dtype=float)
        else:
            phase_vals = np.degrees(np.arctan2(y_vals, x_vals))

        all_x.extend(x_vals)
        all_y.extend(y_vals)
        traces_pts.append((x_vals, y_vals))

        freq_str_list = [format_measured_freq(f) for f in freq_vals]
        custom_data = list(zip(mod_vals, phase_vals, freq_str_list, strict=False))

        step_str = str(s_item.get("step_str", "")).strip()
        disp_idx = s_item.get("spectrum_index")
        time_s_val = s_item.get("time_s")
        parts = []
        if step_str:
            parts.append(f"Step {step_str}")
        if disp_idx is not None:
            parts.append(f"#{disp_idx}")
        if time_s_val is not None:
            parts.append(f"{float(time_s_val) / 3600.0:.2f} h")
        meta_line = f"{' · '.join(parts)}<br>" if parts else ""

        hovertemp = (
            f"<b>{label}</b><br>"
            + meta_line
            + "f: %{customdata[2]}<br>"
            + f"Z′: %{{x:.3f}} {unit_str}<br>"
            + f"−Z″: %{{y:.3f}} {unit_str}<br>"
            + f"|Z|: %{{customdata[0]:.3f}} {unit_str}<br>"
            + "Phase: %{customdata[1]:.2f}°<extra></extra>"
        )

        fig.add_trace(
            go.Scatter(
                x=x_vals,
                y=y_vals,
                mode="lines+markers",
                name=label,
                line={"color": color, "width": line_w},
                marker=_eis_marker(color, s_item.get("flag_mask")),
                customdata=custom_data,
                hovertemplate=hovertemp,
                showlegend=True,
            )
        )

        processed_spectra.append(
            {
                "s_idx": s_idx,
                "label": label,
                "color": color,
                "x_vals": x_vals,
                "y_vals": y_vals,
                "freq_vals": freq_vals,
                "custom_data": custom_data,
                "hovertemp": hovertemp,
            }
        )

    # Filter points for range calculation based on exclude_negative_z_re
    valid_pts = [(x, y) for x, y in zip(all_x, all_y, strict=False) if (not exclude_negative_z_re or x >= 0)]
    if not valid_pts:
        valid_pts = list(zip(all_x, all_y, strict=False))

    # Compute explicit axis ranges ensuring no data clipping and 1:1 scale
    if valid_pts:
        v_x = [p[0] for p in valid_pts]
        v_y = [p[1] for p in valid_pts]
        raw_x_min, raw_x_max = float(min(v_x)), float(max(v_x))
        raw_y_min, raw_y_max = float(min(v_y)), float(max(v_y))

        # Nyquist starts at Z'=0 and -Z''=0 by default (small negative pad only if data goes below 0)
        if raw_x_min < 0:
            x_pad_neg = max(0.5, abs(raw_x_min) * 0.05)
            x_start = raw_x_min - x_pad_neg
        else:
            x_start = 0.0

        margin_t_est = 25 if not title else 40
        margin_r_est = 25
        w_inner = max(100.0, float(plot_w) - 65.0 - float(margin_r_est))
        h_inner = max(100.0, float(plot_h) - float(margin_t_est) - 55.0)

        if max_z_re is not None and max_z_re > 0:
            x_target_max = float(max_z_re)
            zoom_y = [y for x, y in valid_pts if x <= max_z_re * 1.05]
            if zoom_y:
                zoom_y_min, zoom_y_max = float(min(zoom_y)), float(max(zoom_y))
            else:
                zoom_y_min, zoom_y_max = raw_y_min, raw_y_max

            if zoom_y_min < 0:
                y_pad_neg = max(0.5, abs(zoom_y_min) * 0.05)
                y_start = zoom_y_min - y_pad_neg
            else:
                y_start = 0.0

            x_range = [x_start, x_target_max]
            if equal_axes:
                # zoom: x ends exactly at Max Z'; y spans the same Ohm per pixel from its start (data above is cut)
                y_range = [y_start, y_start + (x_target_max - x_start) / w_inner * h_inner]
            else:
                y_pad_pos = max(1.0, (zoom_y_max - y_start) * 0.03)
                y_range = [y_start, zoom_y_max + y_pad_pos]
        else:
            x_target_max = raw_x_max
            if raw_y_min < 0:
                y_pad_neg = max(0.5, abs(raw_y_min) * 0.05)
                y_start = raw_y_min - y_pad_neg
            else:
                y_start = 0.0

            # Required spans to cover data + 3% pad on max
            x_pad_pos = max(1.0, (x_target_max - x_start) * 0.03)
            y_pad_pos = max(1.0, (raw_y_max - y_start) * 0.03)
            x_span_req = max(1e-6, (x_target_max - x_start) + x_pad_pos)
            y_span_req = max(1e-6, (raw_y_max - y_start) + y_pad_pos)

            if equal_axes:
                # Equal units per pixel on both axes (1:1)
                scale_x = x_span_req / w_inner
                scale_y = y_span_req / h_inner
                scale = max(scale_x, scale_y)
                eff_x_span = scale * w_inner
                eff_y_span = scale * h_inner
                x_range = [x_start, x_start + eff_x_span]
                y_range = [y_start, y_start + eff_y_span]
            else:
                # Independent axis fitting: each axis fits its own data + 3% pad starting at 0
                x_range = [x_start, x_start + x_span_req]
                y_range = [y_start, y_start + y_span_req]
    else:
        x_range = [0.0, 100.0]
        y_range = [0.0, 100.0]

    annotations: list[dict[str, Any]] = []

    # Frequency labels generation
    if eff_marker_mode != "None" and processed_spectra:
        if frequency_label_on.strip().lower() in ("first spectrum only", "first", "first_only"):
            spectra_to_label = [processed_spectra[0]]
        else:
            spectra_to_label = processed_spectra

        x_span = max(1e-9, x_range[1] - x_range[0])
        y_span = max(1e-9, y_range[1] - y_range[0])

        all_candidates: list[dict[str, Any]] = []

        for spec_idx, spec in enumerate(spectra_to_label):
            x_v = spec["x_vals"]
            y_v = spec["y_vals"]
            f_v = spec["freq_vals"]
            c_data = spec["custom_data"]
            h_temp = spec["hovertemp"]
            c_color = spec["color"]
            m_pts = len(x_v)
            if m_pts == 0:
                continue

            raw_items: list[tuple[int, float, str]] = []
            if eff_marker_mode == "Semicircle tops":
                apexes = detect_semicircle_apexes(f_v, y_v)
                for pt_idx, meas_f in apexes:
                    raw_items.append((pt_idx, float(meas_f), format_measured_freq(meas_f)))
            else:  # "Every decade" or "Custom"
                if eff_marker_mode == "Every decade":
                    target_freqs = parse_frequency_markers(
                        "every decade", f_min=float(np.min(f_v)), f_max=float(np.max(f_v))
                    )
                else:
                    target_freqs = parse_frequency_markers(
                        custom_frequency_markers, f_min=float(np.min(f_v)), f_max=float(np.max(f_v))
                    )
                pts = find_nearest_freq_indices(f_v, target_freqs)
                for pt_idx, meas_f, nom_f in pts:
                    raw_items.append((pt_idx, float(meas_f), format_nominal_freq(nom_f)))

            for pt_idx, freq_hz, text_str in raw_items:
                if not text_str or pt_idx >= m_pts:
                    continue
                px = float(x_v[pt_idx])
                py = float(y_v[pt_idx])
                if px < x_range[0] or px > x_range[1] or py < y_range[0] or py > y_range[1]:
                    continue

                if m_pts >= 3:
                    if 0 < pt_idx < m_pts - 1:
                        tx = float(x_v[pt_idx + 1] - x_v[pt_idx - 1])
                        ty = float(y_v[pt_idx + 1] - y_v[pt_idx - 1])
                    elif pt_idx == 0:
                        tx = float(x_v[1] - x_v[0])
                        ty = float(y_v[1] - y_v[0])
                    else:
                        tx = float(x_v[m_pts - 1] - x_v[m_pts - 2])
                        ty = float(y_v[m_pts - 1] - y_v[m_pts - 2])
                else:
                    tx, ty = 1.0, 0.0

                tu = tx / x_span
                tv = ty / y_span
                nu, nv = -tv, tu
                if nv < 0:
                    nu, nv = -nu, -nv
                mag = math.hypot(nu, nv)
                if mag > 1e-6:
                    nu /= mag
                    nv /= mag
                else:
                    nu, nv = 0.0, 1.0

                offset_d = 14.0
                xshift = round(offset_d * nu)
                yshift = max(6, round(offset_d * nv))

                xanchor = "left" if nu > 0.35 else ("right" if nu < -0.35 else "center")
                yanchor = "bottom" if nv > 0.35 else "middle"

                # Estimated bounding box on screen
                pt_screen_x = ((px - x_range[0]) / x_span) * plot_w + xshift
                pt_screen_y = plot_h - (((py - y_range[0]) / y_span) * plot_h) - yshift

                text_w = max(30.0, len(text_str) * 8.5 + 4.0)
                text_h = max(16.0, tick_font_px * 1.5)

                if xanchor == "left":
                    b_left = pt_screen_x
                    b_right = pt_screen_x + text_w
                elif xanchor == "right":
                    b_left = pt_screen_x - text_w
                    b_right = pt_screen_x
                else:
                    b_left = pt_screen_x - text_w / 2.0
                    b_right = pt_screen_x + text_w / 2.0

                if yanchor == "bottom":
                    b_top = pt_screen_y - text_h
                    b_bottom = pt_screen_y
                elif yanchor == "top":
                    b_top = pt_screen_y
                    b_bottom = pt_screen_y + text_h
                else:
                    b_top = pt_screen_y - text_h / 2.0
                    b_bottom = pt_screen_y + text_h / 2.0

                all_candidates.append(
                    {
                        "spec_idx": spec_idx,
                        "pt_idx": pt_idx,
                        "freq": freq_hz,
                        "text": text_str,
                        "px": px,
                        "py": py,
                        "xshift": xshift,
                        "yshift": yshift,
                        "xanchor": xanchor,
                        "yanchor": yanchor,
                        "b_left": b_left,
                        "b_right": b_right,
                        "b_top": b_top,
                        "b_bottom": b_bottom,
                        "c_color": c_color,
                        "c_data": c_data,
                        "h_temp": h_temp,
                    }
                )

        # Overlap collision avoidance across all shown spectra:
        # Processing in ascending frequency order ensures lower frequency is accepted first,
        # and higher frequency candidate is dropped on collision.
        all_candidates.sort(key=lambda c: c["freq"])
        global_surviving: list[dict[str, Any]] = []
        spec_counts: dict[int, int] = {}

        for cand in all_candidates:
            s_i = cand["spec_idx"]
            if spec_counts.get(s_i, 0) >= 6:
                continue

            collision = False
            for acc in global_surviving:
                # Collision if rectangles intersect (with 2px margin)
                margin = 2.0
                overlap = not (
                    cand["b_right"] < acc["b_left"] - margin
                    or cand["b_left"] > acc["b_right"] + margin
                    or cand["b_bottom"] < acc["b_top"] - margin
                    or cand["b_top"] > acc["b_bottom"] + margin
                )
                if overlap:
                    collision = True
                    break

            if not collision:
                global_surviving.append(cand)
                spec_counts[s_i] = spec_counts.get(s_i, 0) + 1

        for item in global_surviving:
            pt_idx = item["pt_idx"]
            px = item["px"]
            py = item["py"]
            c_color = item["c_color"]
            c_data = item["c_data"]
            h_temp = item["h_temp"]

            # Small dot in curve's color
            fig.add_trace(
                go.Scatter(
                    x=[px],
                    y=[py],
                    mode="markers",
                    name="Frequency Marker",
                    marker={"size": 5, "color": c_color, "symbol": "circle"},
                    customdata=[c_data[pt_idx]],
                    hovertemplate=h_temp,
                    showlegend=False,
                )
            )

            annotations.append(
                {
                    "x": px,
                    "y": py,
                    "xref": "x",
                    "yref": "y",
                    "text": item["text"],
                    "showarrow": False,
                    "xanchor": item["xanchor"],
                    "yanchor": item["yanchor"],
                    "xshift": item["xshift"],
                    "yshift": item["yshift"],
                    "font": {
                        "family": PLOT_FONT_FAMILY,
                        "size": tick_font_px,
                        "color": c_color,
                    },
                    "bgcolor": "rgba(0, 0, 0, 0)",
                    "bordercolor": "rgba(0, 0, 0, 0)",
                    "borderwidth": 0,
                }
            )

    # 8g.4 Auto Legend Placement
    n_entries = len(traces_pts)
    longest_label_len = max((len(s.get("label", "")) for s in spectra_data), default=10)
    legend_info = choose_legend_placement(
        traces_pts=traces_pts,
        x_range=x_range,
        y_range=y_range,
        n_entries=n_entries,
        longest_label_len=longest_label_len,
        font_size_px=legend_font_px,
        plot_width_px=plot_w,
        plot_height_px=plot_h,
        requested_position=legend_position,
        inside_only=True,
    )

    margin_t = 25 if not title else 40
    margin_r = 25
    if legend_info["top_margin"]:
        margin_t = max(margin_t, legend_info["top_margin"])
    if legend_info["right_margin"]:
        margin_r = max(margin_r, legend_info["right_margin"])

    layout_config: dict[str, Any] = {
        "template": "simple_white",
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "font": {"family": PLOT_FONT_FAMILY, "color": "#000000"},
        "title": {
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        }
        if title
        else None,
        "margin": {"l": 65, "r": margin_r, "t": margin_t, "b": 55},
        "annotations": annotations,
        "showlegend": (n_entries >= 1),
        "legend": legend_info["legend"],
    }
    if is_export:
        layout_config.update({"width": plot_w, "height": plot_h, "autosize": False})
    else:
        layout_config.update({"autosize": True})

    if uirevision is not None:
        layout_config["uirevision"] = uirevision

    fig.update_layout(**layout_config)

    # X-Axis with Clean Laboratory mirrored styling
    x_axis_kwargs: dict[str, Any] = {
        "title": {"text": x_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        "range": x_range,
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
    }
    if equal_axes:
        x_axis_kwargs.update({"constrain": "range", "constraintoward": "left"})
    fig.update_xaxes(**x_axis_kwargs)

    # Y-Axis with strict 1:1 scale anchor when equal_axes=True
    y_axis_kwargs: dict[str, Any] = {
        "title": {"text": y_title, "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
        "range": y_range,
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
    }
    if equal_axes:
        y_axis_kwargs.update(
            {
                "scaleanchor": "x",
                "scaleratio": 1,
                "constrain": "range",
                "constraintoward": "bottom",
            }
        )
    fig.update_yaxes(**y_axis_kwargs)

    from kabal.logging import log_plotly_figure_metrics

    log_plotly_figure_metrics(fig, "Nyquist Plot")
    return fig


def build_bode_figure(
    spectra_data: list[dict[str, Any]],
    area_cm2: float | None = None,
    area_confirmed: bool = False,
    normalize_area: bool = False,
    show_grid: bool = False,
    is_export: bool = False,
    physical_width_cm: float = 8.5,
    title: str | None = None,
    uirevision: Any = None,
    is_dashboard: bool = False,
) -> go.Figure:
    """Build a publication-standard Plotly figure for Bode impedance plots.

    Per Phase 9a Requirements:
    1. Two linked subplots sharing log10(f) x-axis:
       - Row 1 (top): |Z| (log scale) vs Frequency
       - Row 2 (bottom): Phase (degrees) vs Frequency
    2. Units: Ω (default) or Ω·cm² (Z × area, only when area_confirmed=True).
    3. Mirrored axes, inward ticks, Clean Laboratory publication design.
    """
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.08,
    )

    # Dimension calculation
    if is_export:
        plot_w = max(280, round((physical_width_cm / 2.54) * 96.0))
        plot_h = max(260, round(plot_w * 1.2))
    else:
        plot_h = 520 if not is_dashboard else 360
        plot_w = round(plot_h * 1.1)

    # Typography & lines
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

    scale_factor = float(area_cm2) if (normalize_area and area_cm2 and area_confirmed) else 1.0
    is_any_normalized = (scale_factor != 1.0) or any(
        (normalize_area and bool(s.get("area_cm2")) and bool(s.get("area_confirmed"))) for s in spectra_data
    )
    unit_str = "Ω·cm²" if is_any_normalized else "Ω"

    n_specs = len(spectra_data)
    colors = get_cycle_palette(n_specs) if n_specs > 1 else [OKABE_ITO_PALETTE[0]]

    for s_idx, s_item in enumerate(spectra_data):
        df_pts = s_item.get("points_df")
        if df_pts is None or df_pts.empty:
            continue

        label = s_item.get("label") or f"Spectrum {s_idx + 1}"
        color = s_item.get("color") or colors[s_idx % len(colors)]

        if "area_cm2" in s_item:
            item_area = s_item.get("area_cm2")
            item_conf = bool(s_item.get("area_confirmed", False))
            curr_scale = float(item_area) if (normalize_area and item_area and item_conf) else 1.0
        else:
            curr_scale = scale_factor

        freq_vals = df_pts["freq_Hz"].to_numpy(dtype=float)
        mod_vals = (df_pts["z_mod_Ohm"] * curr_scale).to_numpy(dtype=float)
        phase_vals = df_pts["phase_deg"].to_numpy(dtype=float)
        freq_str_list = [format_freq_label(f) for f in freq_vals]

        custom_data = list(zip(mod_vals, phase_vals, freq_str_list, strict=False))

        # Top subplot: |Z| vs frequency
        hover_top = f"<b>{label}</b><br>" + "f: %{customdata[2]}<br>" + f"|Z|: %{{y:.3f}} {unit_str}<extra></extra>"
        fig.add_trace(
            go.Scatter(
                x=freq_vals,
                y=mod_vals,
                mode="lines+markers",
                name=label,
                legendgroup=label,
                line={"color": color, "width": line_w},
                marker=_eis_marker(color, s_item.get("flag_mask")),
                customdata=custom_data,
                hovertemplate=hover_top,
                showlegend=(n_specs > 1 or bool(s_item.get("show_legend", False))),
            ),
            row=1,
            col=1,
        )

        # Bottom subplot: Phase vs frequency
        hover_bot = f"<b>{label}</b><br>" + "f: %{customdata[2]}<br>" + "Phase: %{y:.2f}°<extra></extra>"
        fig.add_trace(
            go.Scatter(
                x=freq_vals,
                y=phase_vals,
                mode="lines+markers",
                name=label,
                legendgroup=label,
                line={"color": color, "width": line_w},
                marker=_eis_marker(color, s_item.get("flag_mask")),
                customdata=custom_data,
                hovertemplate=hover_bot,
                showlegend=False,
            ),
            row=2,
            col=1,
        )

    layout_config: dict[str, Any] = {
        "template": "simple_white",
        "plot_bgcolor": "#ffffff",
        "paper_bgcolor": "#ffffff",
        "font": {"family": PLOT_FONT_FAMILY, "color": "#000000"},
        "title": {
            "text": title or "",
            "font": {"family": PLOT_FONT_FAMILY, "size": title_font_px, "color": "#000000"},
        }
        if title
        else None,
        "margin": {"l": 65, "r": 25, "t": 25 if not title else 40, "b": 55},
        "showlegend": n_specs > 1,
        "legend": {"font": {"family": PLOT_FONT_FAMILY, "size": legend_font_px, "color": "#000000"}},
    }
    if is_export:
        layout_config.update({"width": plot_w, "height": plot_h, "autosize": False})
    else:
        layout_config.update({"autosize": True})

    if uirevision is not None:
        layout_config["uirevision"] = uirevision

    fig.update_layout(**layout_config)

    # Subplot 1 (Top: |Z|): Log scale Y, Log scale X
    fig.update_yaxes(
        title={
            "text": f"|Z| ({unit_str})",
            "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"},
        },
        type="log",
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
        row=1,
        col=1,
    )
    fig.update_xaxes(
        type="log",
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
        row=1,
        col=1,
    )

    # Subplot 2 (Bottom: Phase): Linear Y, Log scale X
    fig.update_yaxes(
        title={"text": "Phase (°)", "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"}},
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
        row=2,
        col=1,
    )
    fig.update_xaxes(
        title={
            "text": "Frequency (Hz)",
            "font": {"family": PLOT_FONT_FAMILY, "size": axis_font_px, "color": "#000000"},
        },
        type="log",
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
        row=2,
        col=1,
    )

    from kabal.logging import log_plotly_figure_metrics

    log_plotly_figure_metrics(fig, "Bode Plot")
    return fig
