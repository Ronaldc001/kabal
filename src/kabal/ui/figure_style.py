"""Apply a figure style template to a Plotly figure (Phase 8d, step F1).

``apply_template(fig, template, scale)`` is the one place that turns a :class:`~kabal.core.figure_template.FigureTemplate` into Plotly
layout and trace settings: fonts, text sizes, frame, ticks, grid, legend, series colours, line widths, markers and the physical size of
the figure. A builder returns the traces (data, hover, structure); this function does the look. ``scale`` multiplies every length
(1.0 = the real size at 96 CSS px per inch; a smaller value draws the same figure smaller for a preview that fits the screen).

Traces opt in to the styling through ``trace.meta``:

* ``{"series": i}``  categorical colour number ``i`` (cycled over the palette);
* ``{"seq": t}``     sequential colour at position ``t`` in 0–1 (a cycle or scan index mapped on the palette's range);
* ``{"role": "discharge"}`` the series colour with the template's discharge dash;
* ``{"role": "ticks"}``     reflection ticks: black, thin, never recoloured;
* a trace without ``meta`` takes the next categorical colour in drawing order.

Plotly SVG traces only (``go.Scatter``); WebGL traces cannot be exported as vector graphics.
"""

from __future__ import annotations

from typing import Any

import plotly.colors as pc
import plotly.graph_objects as go

from kabal.core import figure_template as ft
from kabal.core.figure_template import FigureTemplate

_LEGEND_POSITIONS: dict[str, dict[str, Any]] = {
    "auto": {"x": 0.98, "y": 0.98, "xanchor": "right", "yanchor": "top"},
    "inside_top_right": {"x": 0.98, "y": 0.98, "xanchor": "right", "yanchor": "top"},
    "inside_top_left": {"x": 0.02, "y": 0.98, "xanchor": "left", "yanchor": "top"},
    "inside_bottom_right": {"x": 0.98, "y": 0.02, "xanchor": "right", "yanchor": "bottom"},
    "inside_bottom_left": {"x": 0.02, "y": 0.02, "xanchor": "left", "yanchor": "bottom"},
    "outside_right": {"x": 1.02, "y": 1.0, "xanchor": "left", "yanchor": "top"},
    "below": {"x": 0.5, "y": -0.28, "xanchor": "center", "yanchor": "top", "orientation": "h"},
}


def figure_size_px(template: FigureTemplate, scale: float = 1.0) -> tuple[int, int]:
    """(width, height) in CSS px of the figure the template describes at ``scale``."""
    w = ft.cm_to_px(template.figure.width_cm) * scale
    h = w / ft.aspect_ratio(template.figure.aspect)
    return max(1, round(w)), max(1, round(h))


def sequential_color(template: FigureTemplate, t: float) -> str:
    """The sequential palette colour at position ``t`` in 0–1 (``#RRGGBB``), honouring the truncation and the reverse flag."""
    p = template.palette
    t = min(1.0, max(0.0, float(t)))
    if p.seq_reverse:
        t = 1.0 - t
    pos = p.seq_lo + t * (p.seq_hi - p.seq_lo)
    rgb = pc.sample_colorscale(p.sequential.capitalize(), [pos])[0]
    return ft.parse_color(rgb) or "#000000"


def categorical_color(template: FigureTemplate, index: int) -> str:
    """Categorical palette colour ``index`` (cycled)."""
    cols = template.palette.categorical
    return cols[index % len(cols)]


def _style_axes(fig: go.Figure, tpl: FigureTemplate, px: Any) -> None:
    box = tpl.frame.mode == "box"
    tdir = "inside" if tpl.ticks.direction == "in" else "outside"
    common: dict[str, Any] = {
        "showline": True, "linecolor": "#000000", "linewidth": px(tpl.frame.line_pt), "mirror": "ticks" if box else False,
        "ticks": tdir, "ticklen": px(tpl.ticks.major_len_pt), "tickwidth": px(tpl.ticks.line_pt), "tickcolor": "#000000",
        "minor": {
            "ticks": tdir if tpl.ticks.minor else "", "ticklen": px(tpl.ticks.minor_len_pt),
            "tickwidth": px(tpl.ticks.line_pt), "tickcolor": "#000000", "showgrid": False,
        },
        "showgrid": tpl.grid.show, "gridcolor": tpl.grid.colour, "gridwidth": px(tpl.grid.line_pt), "zeroline": False,
        "tickfont": {"family": tpl.font_stack, "size": px(tpl.sizes.tick), "color": "#000000"},
        "title_font": {"family": tpl.font_stack, "size": px(tpl.sizes.axis_title), "color": "#000000"},
        "automargin": True,
    }  # fmt: skip
    fig.update_xaxes(**common)
    fig.update_yaxes(**common)


def _as_built(trace: Any) -> bool:
    """XRD phase symbols, reference sticks and lanes keep their own symbol, colour, size and outline (round 1123f: the legend and the
    export draw exactly the plotted marker; a template never recolours a phase)."""
    meta = trace.meta if isinstance(trace.meta, dict) else {}
    return "kabal_identify" in meta or bool(meta.get("kabal_ref"))


def _style_legend(fig: go.Figure, tpl: FigureTemplate, px: Any) -> None:
    legend: dict[str, Any] = {
        "font": {"family": tpl.font_stack, "size": px(tpl.sizes.legend), "color": "#000000"},
        "bgcolor": "rgba(255,255,255,0.85)" if tpl.legend.frame else "rgba(255,255,255,0)",
        "bordercolor": "#000000", "borderwidth": px(0.5) if tpl.legend.frame else 0,
        "itemsizing": "trace", "tracegroupgap": 0, "orientation": "v",
        **_LEGEND_POSITIONS[tpl.legend.position],
    }  # fmt: skip
    if any(_as_built(t) and t.showlegend for t in fig.data):  # 1123f: a phase legend keeps its place above the frame (or where dragged)
        for k in ("x", "y", "xanchor", "yanchor", "orientation"):
            legend.pop(k, None)
    fig.update_layout(legend=legend)


def _trace_color(tpl: FigureTemplate, meta: dict[str, Any], counter: list[int]) -> str:
    if "seq" in meta:
        return sequential_color(tpl, float(meta["seq"]))
    if "series" in meta:
        return categorical_color(tpl, int(meta["series"]))
    color = categorical_color(tpl, counter[0])
    counter[0] += 1
    return color


def _style_traces(fig: go.Figure, tpl: FigureTemplate, px: Any) -> None:
    counter = [0]
    for trace in fig.data:
        meta = trace.meta if isinstance(trace.meta, dict) else {}
        role = meta.get("role", "")
        mode = str(getattr(trace, "mode", "") or "")
        if _as_built(trace):
            continue  # 1123f: phase symbols and reference sticks as built
        if role == "ticks":
            trace.update(
                marker={"color": "#000000", "size": px(tpl.lines.marker_size_pt), "line": {"color": "#000000", "width": px(tpl.lines.width_pt * 0.7)}}
            )  # fmt: skip
            continue
        color = _trace_color(tpl, meta, counter)
        if tpl.lines.curve_mode != "as_built" and mode:  # the template draws every curve as lines, markers or both
            mode = tpl.lines.curve_mode
            trace.mode = mode
        if "lines" in mode:
            line: dict[str, Any] = {"color": color, "width": px(tpl.lines.width_pt)}
            if role == "discharge":
                line["dash"] = tpl.lines.dash_discharge
            elif role == "charge":
                line["dash"] = tpl.lines.dash_charge
            trace.update(line=line)
        if "markers" in mode:
            marker: dict[str, Any] = {"color": color, "size": px(tpl.lines.marker_size_pt), "line": {"color": color, "width": px(tpl.lines.marker_edge_pt)}}
            if tpl.lines.marker_symbol != "as_built":
                marker["symbol"] = tpl.lines.marker_symbol
            trace.update(marker=marker)


def apply_template(fig: go.Figure, template: FigureTemplate, scale: float = 1.0) -> go.Figure:
    """Style ``fig`` in place with ``template`` at ``scale`` and return it."""

    def px(pt: float) -> float:
        return round(ft.pt_to_px(pt) * scale, 3)

    w, h = figure_size_px(template, scale)
    margin = round(px(6))
    fig.update_layout(
        template="simple_white", autosize=False, width=w, height=h,
        paper_bgcolor=template.figure.background, plot_bgcolor=template.figure.background,
        font={"family": template.font_stack, "size": px(template.sizes.tick), "color": "#000000"},
        margin={"l": margin, "r": margin, "t": margin, "b": margin},
        showlegend=fig.layout.showlegend if fig.layout.showlegend is not None else None,
    )  # fmt: skip
    _style_axes(fig, template, px)
    _style_legend(fig, template, px)
    _style_traces(fig, template, px)
    is_lane = lambda a: str(a.name or "").startswith("kabal-phase-label")
    fig.update_annotations(font={"family": template.font_stack, "size": px(template.sizes.annotation), "color": "#000000"},
                           selector=lambda a: not is_lane(a))  # fmt: skip
    # 1123f: the reference lanes keep their phase colour, at 0.8 × the tick-label size
    fig.update_annotations(font={"family": template.font_stack, "size": round(0.8 * px(template.sizes.tick), 2)}, selector=is_lane)
    if fig.layout.title.text:  # 2026-11-21: no plot titles (they overlapped the plot in exports)
        fig.layout.title.text = None
    return fig


# ---------------------------------------------------------------------------------------------------------- the app's own figures


def scale_template(template: FigureTemplate, scale: float) -> FigureTemplate:
    """``template`` with every length (text sizes, line and marker sizes, frame, ticks, grid) multiplied by ``scale`` (a preview that
    draws a real-size figure smaller keeps its proportions)."""
    from dataclasses import replace

    if abs(scale - 1.0) < 1e-9:
        return template
    s, ln, fr, tk, gr = template.sizes, template.lines, template.frame, template.ticks, template.grid
    return replace(
        template,
        sizes=replace(s, **{f: round(getattr(s, f) * scale, 3) for f in ("axis_title", "tick", "legend", "panel_label", "annotation", "title")}),
        lines=replace(ln, width_pt=round(ln.width_pt * scale, 3), marker_size_pt=round(ln.marker_size_pt * scale, 3),
                      marker_edge_pt=round(ln.marker_edge_pt * scale, 3)),
        frame=replace(fr, line_pt=round(fr.line_pt * scale, 3)),
        ticks=replace(tk, major_len_pt=round(tk.major_len_pt * scale, 3), minor_len_pt=round(tk.minor_len_pt * scale, 3),
                      line_pt=round(tk.line_pt * scale, 3)),
        grid=replace(gr, line_pt=round(gr.line_pt * scale, 3)),
    )  # fmt: skip


def style_app_figure(fig: go.Figure, template: FigureTemplate, scale: float = 1.0, look: Any = None) -> go.Figure:
    """A copy of an app figure (built by ``plot_style``) at the template's physical size and look, for a preview or an export.

    The app's restyle (``app_style.restyle``) keeps what the builder decided (cycle colours, dashes, legend entries, colour bars) and only
    changes sizes, fonts, palette, frame and ticks as the template says, plus the plot's ``look`` (``app_style.PlotLook``: curve
    colours, cycle gradient, axis ranges). The figure is then given the template's width and aspect (``scale`` 1 = real size)."""
    from kabal.ui.app_style import AppStyle, restyle
    from kabal.ui.figure_cache import fresh_copy

    tpl = scale_template(template, scale)
    w, h = figure_size_px(template, scale)
    pad = max(2, round(ft.pt_to_px(6.0) * scale))
    # the plot area is the figure minus its padding and the axis labels (taken as about a fifth of each side): the automatic tick count fits it
    out = restyle(fresh_copy(fig), AppStyle(template=tpl), None, look, size=(max(1, 0.78 * w - 2 * pad), max(1, 0.78 * h - 2 * pad)))
    out.update_layout(
        autosize=False, width=w, height=h, margin={"l": pad, "r": pad, "t": pad, "b": pad},
        paper_bgcolor=template.figure.background, plot_bgcolor=template.figure.background,
    )  # fmt: skip
    out.update_xaxes(automargin=True)
    out.update_yaxes(automargin=True)
    return out


_COLOUR_PATHS = (("line", "color"), ("marker", "color"), ("marker", "line", "color"), ("fillcolor",), ("textfont", "color"))


def _map_value(value: Any, fn: Any) -> Any:
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, (list, tuple)) and value and all(isinstance(v, str) for v in value):
        return [fn(v) for v in value]
    return value


def map_figure_colours(fig: go.Figure, fn: Any) -> go.Figure:
    """Apply ``fn`` (colour text -> colour text) to every trace colour, colour scale and the backgrounds of ``fig`` (in place)."""
    for trace in fig.data:
        for path in _COLOUR_PATHS:
            obj: Any = trace
            for part in path[:-1]:
                obj = getattr(obj, part, None)
                if obj is None:
                    break
            if obj is None or not hasattr(obj, path[-1]):
                continue
            value = getattr(obj, path[-1], None)
            new = _map_value(value, fn)
            if new is not value:
                setattr(obj, path[-1], new)
        marker = getattr(trace, "marker", None)
        scale = getattr(marker, "colorscale", None) if marker is not None else None
        if scale and isinstance(scale, tuple) and all(isinstance(s, tuple) and len(s) == 2 for s in scale):
            marker.colorscale = [[pos, fn(col)] for pos, col in scale]
        cs = getattr(trace, "colorscale", None)
        if cs and isinstance(cs, tuple) and all(isinstance(s, tuple) and len(s) == 2 for s in cs):
            trace.colorscale = [[pos, fn(col)] for pos, col in cs]
    for attr in ("paper_bgcolor", "plot_bgcolor"):
        v = getattr(fig.layout, attr, None)
        if isinstance(v, str):
            setattr(fig.layout, attr, fn(v))
    return fig


def simulate_colour_vision(fig: go.Figure, mode: str) -> go.Figure:
    """``fig`` (in place) as seen with a colour-vision deficiency (``core.color_vision.MODES``); ``none`` changes nothing."""
    from kabal.core import color_vision as cv

    if mode == "none":
        return fig
    return map_figure_colours(fig, lambda c: cv.simulate(c, mode) if ft.parse_color(c) else c)
