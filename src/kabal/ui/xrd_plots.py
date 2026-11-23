"""Plotly figures for XRD (Phase 11): pattern, baseline comparison, cascade, operando map and peak tracking.

Pure functions (no Panel): they take prepared arrays and return a ``go.Figure``, so the single-scan view, the Compare tab and
the dashboard renderer draw exactly the same thing. Display only: patterns are windowed and min/max-decimated here; the
numbers behind any calculation come from the full data (``storage.xrd_service``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from html import escape as html_escape
from itertools import pairwise
from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from kabal.core.reference_electrode import axis_title
from kabal.core.xrd.display import DEFAULT_MAX_POINTS, decimate, window_mask
from kabal.core.xrd.geometry import AXIS_LABELS, axis_values
from kabal.core.xrd.model import Wavelength
from kabal.core.xrd.operando import TrackResult
from kabal.core.xrd.peaks import PeakFit, pseudo_voigt
from kabal.core.xrd.phases import MatchResult, StickPattern
from kabal.ui.plot_style import apply_plotly_publication_theme, get_dataset_color

#: Overlay colours of reference phases (sticks), distinct from the Okabe-Ito scan colours.
REFERENCE_COLORS = ["#b91c1c", "#1d4ed8", "#15803d", "#a21caf", "#b45309", "#0e7490"]
UIREVISION = "xrd"
#: amber text: a value read from a file and not confirmed, or a missing state (the app's amber, ui_style.md)
AMBER_TEXT = "#b45309"


@dataclass
class Trace:
    """One pattern to draw: 2θ and intensity (already processed) plus the wavelength of the scan (None = unknown)."""

    label: str
    two_theta: np.ndarray
    y: np.ndarray
    wavelength: Wavelength | None = None
    color: str | None = None
    #: the colour of the label beside the trace when it is not the trace's colour (amber: a reaction-path label without a state)
    label_color: str | None = None
    #: "Identify peaks" symbols on this pattern (2026-11-19)
    marks: list[PeakMark] = field(default_factory=list)


@dataclass
class PeakMark:
    """An identified peak: one symbol per phase on it (several = ambiguous: side by side, hollow); no phase = "?"."""

    two_theta: float
    phases: list[tuple[str, str, str, bool]]  # (phase name, colour, symbol, hollow)
    hover: str
    ambiguous: bool = False
    #: the reference ids of ``phases`` (round 1123d)
    keys: list[str] = field(default_factory=list)


#: the horizontal step (degrees 2θ) between the symbols of an ambiguous peak (round 1123d)
AMBIGUOUS_DX_DEG = 0.25
#: the legend name of the "?" marks
UNIDENTIFIED_NAME = "? unidentified"


def draw_peak_marks(
    fig: go.Figure, tr: Trace, axis: str, window: Any, to_plot: Any, gap: float, row: int | None = None, col: int | None = None,
    legend: bool = False, y_max: float | None = None,
) -> None:  # fmt: skip
    """Draw ``tr.marks`` above their peaks: ``to_plot(y)`` maps the trace's intensity to the plotted y (offset / scale of the figure),
    ``gap`` above the apex. Round 1123d: the symbols of an ambiguous peak sit side by side (``AMBIGUOUS_DX_DEG`` apart, centred on the
    peak) at one height.

    Round 1123f: one Plotly trace per phase AND fill (filled / hollow = ambiguous), each with ONE symbol, so the legend draws exactly the
    plotted marker (a per-point symbol list made the legend show the first point's symbol, often the hollow one); ``legend`` makes the
    phases eligible for the legend and :func:`pick_identify_legend` lists each phase (and "?") once per figure, by its filled marker
    when it has one. ``y_max``: no marker above it (a peak cut at the frame's top edge has its marker at the edge)."""
    if not tr.marks:
        return
    tt = np.asarray(tr.two_theta, dtype=float)
    yy = np.asarray(tr.y, dtype=float)
    by_phase: dict[tuple[str, str, str, bool], dict[str, list[Any]]] = {}

    def at(y: float) -> float:
        # 1123h: a peak cut by the frame (×k) has its marker ON the frame's top edge (drawn with cliponaxis off), never lost
        if y_max is not None and (not math.isfinite(y) or y > y_max):
            return float(y_max)
        return y

    unknown: dict[str, list[Any]] = {"x": [], "y": [], "hover": []}
    for mk in tr.marks:
        if window is not None and not (min(window) <= mk.two_theta <= max(window)):
            continue
        lo, hi = mk.two_theta - 0.08, mk.two_theta + 0.08
        sel = (tt >= lo) & (tt <= hi)
        vals = yy[sel][np.isfinite(yy[sel])] if sel.any() else np.array([])
        top = float(vals.max()) if vals.size else float(np.interp(mk.two_theta, tt[np.isfinite(yy)], yy[np.isfinite(yy)]))
        base = float(to_plot(top))
        x = float(_x(np.array([mk.two_theta]), axis, tr.wavelength)[0])
        if not mk.phases:
            unknown["x"].append(x)
            unknown["y"].append(at(base + gap))
            unknown["hover"].append(mk.hover)
            continue
        n = len(mk.phases)
        for j, (name, color, symbol, hollow) in enumerate(mk.phases):
            slot = by_phase.setdefault((name, color, symbol, bool(hollow)), {"x": [], "y": [], "hover": []})
            off = (j - (n - 1) / 2.0) * AMBIGUOUS_DX_DEG if n > 1 else 0.0  # side by side, centred on the peak
            slot["x"].append(float(_x(np.array([mk.two_theta + off]), axis, tr.wavelength)[0]) if off else x)
            slot["y"].append(at(base + gap))
            slot["hover"].append(mk.hover)
    kw = {"row": row, "col": col} if row is not None else {}
    for (name, color, symbol, hollow), s in sorted(by_phase.items(), key=lambda kv: kv[0][3]):  # the filled trace of a phase first
        # 1123h: hollow = weak (tracked): its own legend entry "<phase> (weak)", drawn only when a weak marker is drawn
        shown = weak_name(name) if hollow else name
        fig.add_trace(go.Scatter(
            x=s["x"], y=s["y"], mode="markers", name=shown, showlegend=False, legendgroup=f"identify-{shown}", cliponaxis=False,
            marker={"symbol": f"{symbol}-open" if hollow else symbol, "size": MARK_SIZE, "color": color,
                    "line": {"color": color, "width": MARK_EDGE}},
            hovertext=s["hover"], hovertemplate="%{hovertext}<extra>" + html_escape(shown) + "</extra>",
            meta={"kabal_identify": name, "kabal_key": phase_key(shown), "kabal_hollow": bool(hollow), "kabal_legend": bool(legend)},
        ), **kw)  # fmt: skip
    if unknown["x"]:
        fig.add_trace(go.Scatter(
            x=unknown["x"], y=unknown["y"], mode="text", text=["?"] * len(unknown["x"]), name=UNIDENTIFIED_NAME,
            showlegend=False, legendgroup="identify-?",
            textfont={"size": 13, "color": "#6b7280"}, hovertext=unknown["hover"], hovertemplate="%{hovertext}<extra>no phase</extra>",
            meta={"kabal_identify": "?", "kabal_legend": bool(legend)},
        ), **kw)  # fmt: skip
    pick_identify_legend(fig)


def weak_name(name: str) -> str:
    """The legend entry of a phase's weak (tracked, hollow) markers: "V2S3 Precursor (weak)"."""
    return f"{name} (weak)"


#: the identification markers (round 1123f: one size and outline for the plot and its legend)
MARK_SIZE = 9
MARK_EDGE = 1.6


def pick_identify_legend(fig: go.Figure) -> None:
    """In place (round 1123f): one legend entry per phase symbol (and "?"), on a trace that draws exactly that symbol: the phase's
    filled marker when it has one, else its hollow (ambiguous) one. Only traces drawn with ``legend`` are eligible."""
    chosen: dict[str, Any] = {}
    for t in fig.data:
        meta = t.meta if isinstance(t.meta, dict) else {}
        if "kabal_identify" not in meta or not meta.get("kabal_legend"):
            continue
        group = str(t.legendgroup or "")
        best = chosen.get(group)
        if best is None or (best.meta.get("kabal_hollow") and not meta.get("kabal_hollow")):
            chosen[group] = t
    for t in fig.data:
        meta = t.meta if isinstance(t.meta, dict) else {}
        if "kabal_identify" in meta:
            t.showlegend = chosen.get(str(t.legendgroup or "")) is t


#: round 1123f: the phase legend's default place: one row ABOVE the plot frame, left-aligned (never over the data, no width taken from
#: the plot); "✎ Edit legend" can still drag it (the dragged place is stored in the plot's look and wins)
IDENTIFY_LEGEND = {"orientation": "h", "x": 0.0, "xanchor": "left", "y": 1.01, "yanchor": "bottom"}


def has_identify_legend(fig: go.Figure) -> bool:
    return any(isinstance(t.meta, dict) and "kabal_identify" in t.meta and t.showlegend for t in fig.data)


def show_identify_legend(fig: go.Figure) -> go.Figure:
    """Round 1123d: a figure with identification symbols gets a legend, one entry per phase symbol (and "? unidentified" when shown),
    in a row above the plot frame (1123f: every XRD figure, the overlay too). Nothing changes without symbols."""
    pick_identify_legend(fig)
    if has_identify_legend(fig):
        top = max(int(fig.layout.margin.t or 30), 56)
        fig.update_layout(showlegend=True, margin={"t": top}, legend={**IDENTIFY_LEGEND, "font": {"size": 11}})
    return fig  # 1123h: no explanatory text in the legend (the "(weak)" entries say it)


def message_figure(text: str) -> go.Figure:
    """An empty figure carrying one centred sentence (used instead of raising inside a view)."""
    fig = go.Figure()
    fig.add_annotation(
        text=text, xref="paper", yref="paper", x=0.5, y=0.5, showarrow=False, font={"size": 14, "color": "#475569"}
    )
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    fig.update_layout(plot_bgcolor="#ffffff", paper_bgcolor="#ffffff", margin={"l": 20, "r": 20, "t": 20, "b": 20})
    return fig


def _x(tt: np.ndarray, axis: str, wl: Wavelength | None) -> np.ndarray:
    return axis_values(tt, axis, wl)


def axis_range(
    window: tuple[float, float] | list[float] | None, axis: str, wl: Wavelength | None
) -> list[float] | None:
    """The x range (in ``axis`` units, in plotting order) of a 2θ window; ``None`` for the full range.

    For d the range runs from the larger to the smaller d, so the pattern keeps the 2θ order (low angle on the left).
    """
    if window is None:
        return None
    lo, hi = float(window[0]), float(window[1])
    if axis == "2theta":
        return [lo, hi]
    edges = _x(np.array([max(lo, 1e-6), max(hi, 1e-6)]), axis, wl)
    return [float(edges[0]), float(edges[1])]


def _legend(fig: go.Figure, position: str, n_traces: int) -> None:
    if position == "hidden" or n_traces == 0:
        fig.update_layout(showlegend=False)
        return
    placements = {
        "auto": {"x": 0.99, "y": 0.99, "xanchor": "right", "yanchor": "top"},
        "top-right": {"x": 0.99, "y": 0.99, "xanchor": "right", "yanchor": "top"},
        "top-left": {"x": 0.01, "y": 0.99, "xanchor": "left", "yanchor": "top"},
        "bottom-right": {"x": 0.99, "y": 0.01, "xanchor": "right", "yanchor": "bottom"},
        "bottom-left": {"x": 0.01, "y": 0.01, "xanchor": "left", "yanchor": "bottom"},
        "outside-top": {"x": 0.0, "y": 1.02, "xanchor": "left", "yanchor": "bottom", "orientation": "h"},
        "outside-right": {"x": 1.02, "y": 1.0, "xanchor": "left", "yanchor": "top"},
    }
    fig.update_layout(showlegend=True, legend=placements.get(position, placements["auto"]))
    if position == "outside-right":
        fig.update_layout(margin={"r": 170})
    if position == "outside-top":
        fig.update_layout(margin={"t": 70})


def _visible_slice(
    tt: np.ndarray, y: np.ndarray, window: list[float] | tuple[float, float] | None
) -> tuple[np.ndarray, np.ndarray]:
    """The points inside the window plus one window width on each side (so a ◀ ▶ step or a small pan still has data)."""
    if window is None:
        return tt, y
    pad = max(float(window[1]) - float(window[0]), 0.1)
    m = window_mask(tt, window, pad)
    return tt[m], y[m]


def _y_range(values: list[np.ndarray], log_y: bool) -> list[float] | None:
    vals = [v[np.isfinite(v)] for v in values if v.size]
    vals = [v for v in vals if v.size]
    if not vals:
        return None
    lo = min(float(v.min()) for v in vals)
    hi = max(float(v.max()) for v in vals)
    if log_y:
        pos = [v[v > 0] for v in vals]
        pos = [v for v in pos if v.size]
        if not pos:
            return None
        lo_p = min(float(v.min()) for v in pos)
        return [math.log10(lo_p) - 0.05, math.log10(hi) + 0.08]
    span = max(hi - lo, abs(hi) * 1e-6, 1e-12)
    return [min(lo, 0.0) if lo > -0.2 * span else lo - 0.05 * span, hi + 0.06 * span]


def _y_title(normalised: bool) -> str:
    return "Intensity (a.u.)" if normalised else "Intensity (counts)"


def build_pattern_figure(
    traces: list[Trace],
    axis: str = "2theta",
    window: tuple[float, float] | list[float] | None = None,
    log_y: bool = False,
    show_grid: bool = False,
    peaks: list[tuple[float, float]] | None = None,
    fits: list[PeakFit] | None = None,
    sticks: list[tuple[StickPattern, str]] | None = None,
    legend_position: str = "auto",
    normalised: bool = False,
    max_points: int = DEFAULT_MAX_POINTS,
    wavelength: Wavelength | None = None,
    bands: list[tuple[str, np.ndarray, np.ndarray, Any, str]] | None = None,
    ref_display: Any = None,
) -> go.Figure:
    """Overlay of patterns on one axis (one shared baseline); optional peak markers, fitted curves and reference lanes below.

    ``peaks`` are ``(2θ, height)`` pairs of the first trace; ``fits`` draw each fitted window (sum of pseudo-Voigts plus the
    local linear background); ``sticks`` are ``(StickPattern, colour)`` pairs and ``bands`` ``(name, 2θ, intensity 0-1, wavelength,
    colour)`` measured references drawn as their pattern: each gets its own lane in a strip UNDER the patterns (as in the cascade),
    in the phase colour and named at the right edge of its lane.
    """
    disp = _disp(ref_display)  # 1123i: stick heights / scale / panel / guide lines
    wl0 = wavelength if wavelength is not None else (traces[0].wavelength if traces else None)
    lanes = len(sticks or []) + len(bands or [])
    rows = 2 if lanes else 1
    strip = min((0.1 + 0.06 * lanes) * _disp(ref_display).panel_factor, 0.5)  # 1123i: Panel height
    fig = make_subplots(
        rows=rows, cols=1, shared_xaxes=True, vertical_spacing=0.03, row_heights=[1.0 - strip, strip] if lanes else [1.0]
    )
    y_all: list[np.ndarray] = []
    rng = axis_range(window, axis, wl0)
    for i, tr in enumerate(traces):
        tt, y = _visible_slice(np.asarray(tr.two_theta), np.asarray(tr.y), window)
        x = _x(tt, axis, tr.wavelength)
        xd, yd = decimate(x, y, max_points)
        fig.add_trace(
            go.Scatter(
                x=xd, y=yd, mode="lines", name=tr.label, line={"color": tr.color or get_dataset_color(i), "width": 1.4},
                hovertemplate="%{x:.4f}<br>%{y:.4g}<extra>" + tr.label + "</extra>",
            ),
            row=1, col=1,
        )  # fmt: skip
        vis = window_mask(tt, window) if window is not None else np.ones(tt.shape, dtype=bool)
        y_all.append(y[vis])
    if any(tr.marks for tr in traces):  # "Identify peaks" (2026-11-19): symbols above the peaks, listed in the legend per phase
        span = max((float(np.ptp(v)) for v in y_all if v.size), default=1.0) or 1.0
        for tr in traces:
            # above the peak's 2θ label ("28.400", drawn just over the apex when peaks are marked), not on it
            draw_peak_marks(fig, tr, axis, window, lambda val: val, (0.1 if peaks else 0.05) * span, row=1, col=1, legend=True)
    if peaks and traces:
        px = _x(np.array([p[0] for p in peaks]), axis, traces[0].wavelength)
        py = np.array([p[1] for p in peaks])
        if window is not None:
            m = window_mask(np.array([p[0] for p in peaks]), window)
            px, py, plist = px[m], py[m], [p for p, k in zip(peaks, m, strict=True) if k]
        else:
            plist = list(peaks)
        text = [f"{p[0]:.3f}" for p in plist] if len(plist) <= 14 else None
        fig.add_trace(
            go.Scatter(
                x=px, y=py, mode="markers+text" if text else "markers", name="peaks", text=text, textposition="top center",
                textfont={"size": 10}, marker={"symbol": "triangle-down", "size": 8, "color": "#111827"},
                hovertemplate="2θ %{customdata:.4f}<br>%{y:.4g}<extra>peak</extra>", customdata=[p[0] for p in plist],
            ),
            row=1, col=1,
        )  # fmt: skip
    for f in fits or []:
        if not math.isfinite(f.position) or not f.converged:
            continue
        lo, hi = f.window
        xs = np.linspace(lo, hi, 400)
        ys = (
            pseudo_voigt(xs, f.position, f.fwhm, f.eta, f.area)
            + f.background[0]
            + f.background[1] * (xs - 0.5 * (lo + hi))
        )
        fig.add_trace(
            go.Scatter(x=_x(xs, axis, wl0), y=ys, mode="lines", name="fit", showlegend=False, line={"color": "#dc2626", "width": 1.3, "dash": "dash"},
                       hoverinfo="skip"),
            row=1, col=1,
        )  # fmt: skip
    if lanes:
        # one lane per reference, the first one right under the patterns; lane k spans [base, base + 100] of a 0 - 120·lanes axis
        lane_h = 120.0
        for k, (st, color) in enumerate(sticks or []):
            base = (lanes - 1 - k) * lane_h
            fig.add_trace(stick_trace(st, color, axis, base, 100.0, disp), row=2, col=1)
            ref_label(fig, st.name, color, base + 100.0, "x2", "y2")
        for j, (name, btt, by, bwl, color, *more) in enumerate(bands or []):
            base = (lanes - 1 - len(sticks or []) - j) * lane_h
            fig.add_trace(profile_trace(name, btt, by, bwl, color, axis, window, base, 100.0, disp, _band_file(more), max_points), row=2, col=1)
            ref_label(fig, name, color, base + 100.0, "x2", "y2")
        add_guide_lines(fig, sticks, axis, disp, "x", "paper")
        fig.update_yaxes(range=[0, lanes * lane_h], showticklabels=False, ticks="", title_text="ref.", row=2, col=1)
    apply_plotly_publication_theme(fig, show_grid)
    yr = _y_range(y_all, log_y)
    if yr is not None and not log_y and any(tr.marks for tr in traces):  # room for the stacked identification symbols
        stacked = max((len(mk.phases) or 1 for tr in traces for mk in tr.marks), default=1)
        yr = [yr[0], yr[1] + (yr[1] - yr[0]) * (0.1 if peaks else 0.05) * (stacked + 0.6)]
    fig.update_yaxes(title_text=_y_title(normalised), type="log" if log_y else "linear", row=1, col=1)
    if yr is not None:
        fig.update_yaxes(range=yr, row=1, col=1)
    xlab = AXIS_LABELS[axis]
    fig.update_xaxes(title_text=xlab, row=rows, col=1)
    if rng is not None:
        fig.update_xaxes(range=rng)
    elif axis == "d":
        fig.update_xaxes(autorange="reversed")
    fig.update_layout(uirevision=f"{UIREVISION}-{axis}-{rng}", margin={"l": 70, "r": 30, "t": 30, "b": 55})
    _legend(fig, legend_position, len(traces))
    if legend_position == "auto" and any(tr.marks for tr in traces):  # 1123f: a phase legend never sits over the data
        show_identify_legend(fig)
    return fig


def build_baseline_figure(
    two_theta: np.ndarray,
    y: np.ndarray,
    baselines: dict[str, tuple[np.ndarray, np.ndarray]],
    axis: str = "2theta",
    window: tuple[float, float] | list[float] | None = None,
    wavelength: Wavelength | None = None,
    show_grid: bool = False,
    legend_position: str = "auto",
    max_points: int = DEFAULT_MAX_POINTS,
    clip_to_baselines: bool = False,
    smoothed: tuple[np.ndarray, str] | None = None,
) -> go.Figure:
    """Comparison view: the pattern with several baselines overlaid (top) and the residual of each below.

    ``clip_to_baselines`` cuts the top panel just above the baselines (and the background level of the pattern) so that their
    differences are visible; the peaks run off the top. ``smoothed`` = (smoothed pattern on the same 2θ grid, legend label) is drawn
    over the pattern in the accent colour.
    """
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.04, row_heights=[0.66, 0.34])
    rng = axis_range(window, axis, wavelength)
    tt, yy = _visible_slice(two_theta, y, window)
    x = _x(tt, axis, wavelength)
    xd, yd = decimate(x, yy, max_points)
    fig.add_trace(
        go.Scatter(x=xd, y=yd, mode="lines", name="pattern", line={"color": "#111827", "width": 1.3}), row=1, col=1
    )
    top: list[np.ndarray] = [yy[window_mask(tt, window)] if window is not None else yy]
    bottom: list[np.ndarray] = []
    if smoothed is not None:
        _, ys = _visible_slice(two_theta, smoothed[0], window)
        sd = decimate(x, ys, max_points)
        fig.add_trace(
            go.Scatter(x=sd[0], y=sd[1], mode="lines", name=smoothed[1], line={"color": "#1f3a5f", "width": 1.6}),
            row=1, col=1,
        )  # fmt: skip
    for i, (label, (base, resid)) in enumerate(baselines.items()):
        color = get_dataset_color(i + 1)
        _, b = _visible_slice(two_theta, base, window)
        _, r = _visible_slice(two_theta, resid, window)
        bd = decimate(x, b, max_points)
        rd = decimate(x, r, max_points)
        fig.add_trace(
            go.Scatter(x=bd[0], y=bd[1], mode="lines", name=label, line={"color": color, "width": 1.8}), row=1, col=1
        )
        fig.add_trace(
            go.Scatter(
                x=rd[0], y=rd[1], mode="lines", name=label, showlegend=False, line={"color": color, "width": 1.1}
            ),
            row=2,
            col=1,
        )
        vis = window_mask(tt, window) if window is not None else np.ones(tt.shape, dtype=bool)
        top.append(b[vis])
        bottom.append(r[vis])
    apply_plotly_publication_theme(fig, show_grid)
    fig.add_hline(y=0, line={"color": "#94a3b8", "width": 1, "dash": "dot"}, row=2, col=1)
    yr = _y_range(top, False)
    if clip_to_baselines and len(top) > 1:
        base_vals = np.concatenate(top[1:])  # the visible values of every baseline (top[0] is the pattern)
        lo = min(float(np.percentile(top[0], 5)), float(base_vals.min()))
        hi = max(float(np.percentile(top[0], 90)), float(base_vals.max()))
        span = max(hi - lo, 1e-9)
        yr = [lo - 0.15 * span, hi + 0.35 * span]
    if yr is not None:
        fig.update_yaxes(range=yr, row=1, col=1)
    yr2 = _y_range(bottom, False) if bottom else None
    if yr2 is not None:
        fig.update_yaxes(range=[min(yr2[0], -abs(yr2[1]) * 0.1), yr2[1]], row=2, col=1)
    fig.update_yaxes(title_text="Intensity (counts)", row=1, col=1)
    fig.update_yaxes(title_text="residual", row=2, col=1)
    fig.update_xaxes(title_text=AXIS_LABELS[axis], row=2, col=1)
    if rng is not None:
        fig.update_xaxes(range=rng)
    elif axis == "d":
        fig.update_xaxes(autorange="reversed")
    fig.update_layout(uirevision=f"{UIREVISION}-bl-{axis}-{rng}", margin={"l": 70, "r": 30, "t": 30, "b": 55})
    _legend(fig, legend_position, len(baselines) + 1)
    return fig


#: the name of the "×k" corner note of a stacked figure whose y axis has labels only (round 1123c)
SCALE_NOTE = "kabal-yscale-note"


def scale_suffix(y_scale: float) -> str:
    """`` ×5``: what the y-axis title gets for a vertical scale other than ×1 when "Show vertical scale factor" is on (round 1123i);
    empty for ×1."""
    from kabal.core.xrd.stack_scale import scale_tag

    tag = scale_tag(y_scale)
    return f" {tag}" if tag else ""


def add_scale_note(fig: go.Figure, y_scale: float, yaxis: str = "yaxis") -> None:
    """In place: "×k" appended to the y-axis title ("Reaction path ×5", "Intensity (a.u.) + offset ×5", or "×5" alone when the axis
    has no title). Round 1123i: only when the user asks for it ("Show vertical scale factor", off by default): a production figure
    carries no scale note. Never an annotation. Nothing for ×1."""
    suffix = scale_suffix(y_scale)
    if not suffix:
        return
    axis = fig.layout[yaxis]
    title = str(axis.title.text or "") if axis.title is not None else ""
    axis.title.text = f"{title}{suffix}" if title else suffix.strip()


def auto_offset(traces: list[Trace], window: tuple[float, float] | list[float] | None) -> float:
    """Default cascade spacing: 0.6 x the median visible height (99.5th percentile - minimum) of the traces."""
    heights = []
    for tr in traces:
        m = (
            window_mask(np.asarray(tr.two_theta), window)
            if window is not None
            else np.ones(np.asarray(tr.two_theta).shape, dtype=bool)
        )
        v = np.asarray(tr.y)[m]
        if v.size:
            heights.append(float(np.percentile(v, 99.5) - v.min()))
    return 0.6 * float(np.median(heights)) if heights else 1.0


def build_cascade_figure(
    traces: list[Trace],
    axis: str = "2theta",
    window: tuple[float, float] | list[float] | None = None,
    offset: float | None = None,
    show_grid: bool = False,
    normalised: bool = False,
    max_points: int = DEFAULT_MAX_POINTS,
    sticks: list[tuple[StickPattern, str]] | None = None,
    y_title: str | None = None,
    zero_lines: bool = False,
    bands: list[tuple[str, np.ndarray, np.ndarray, Any, str]] | None = None,
    y_ticks: list[tuple[str, bool]] | None = None,
    side_labels: bool = True,
    y_scale: float = 1.0,
    clip_next: bool = False,
    show_scale: bool = False,
    ref_display: Any = None,
) -> go.Figure:
    """Scans stacked with a vertical ``offset`` per scan (first scan at the bottom); labels sit outside the plot area on the right.

    ``y_scale`` (round 1123c, ``core.xrd.stack_scale``): one factor for every trace, about each trace's baseline, after the
    normalisation and before the offsets (the spacing stays); ``clip_next`` cuts each trace at the next trace's baseline. With k ≠ 1
    the intensity title says "×k"; with label ticks a small "×k" note sits in the top-right corner. The axis always leaves room under
    the lowest point of the bottom trace (it never sits on the axis).

    ``y_title`` replaces the default intensity title (a difference plot says "Difference"); ``zero_lines`` draws a dotted zero level
    under each trace.

    ``y_ticks`` (2026-11-20) = one ``(text, amber)`` per trace: the y axis then has no numeric scale, only one tick per trace at its
    offset baseline with that text (amber when flagged); ``y_title`` is then the axis title as given (empty = none).
    ``side_labels = False`` leaves out the names on the right (they would repeat the ticks).

    ``sticks`` = ``(StickPattern, colour)`` pairs of reference phases (from a CIF or a peak list): each phase gets its own band of
    vertical lines BELOW the patterns, as in papers, in the phase colour with the phase name outside the plot area.
    ``bands`` = ``(name, 2θ, intensity 0-1, wavelength, colour)``: a measured reference drawn as its (scaled) pattern in such a band.
    """
    disp = _disp(ref_display)  # 1123i: stick heights / scale / panel / guide lines
    from kabal.core.xrd import stack_scale as ss

    fig = go.Figure()
    k_scale = ss.clean_scale(y_scale)
    step = offset if offset is not None and offset > 0 else auto_offset(traces, window)  # from the unscaled traces: the spacing stays
    wl0 = traces[0].wavelength if traces else None
    rng = axis_range(window, axis, wl0)
    tops: list[float] = []
    base_levels: list[float] = []
    lows: list[float] = []
    # 1123f: the frame is the one of ×1 (the factor never grows it): its top is fixed first and every trace is cut at it
    prepared = []
    for i, tr in enumerate(traces):
        tt, y = _visible_slice(np.asarray(tr.two_theta), np.asarray(tr.y), window)
        vis = window_mask(tt, window) if window is not None else np.ones(tt.shape, dtype=bool)
        v = y[vis] if vis.any() else y
        base = float(np.percentile(v, 5)) if v.size else 0.0
        prepared.append((tt, y, vis, v, base))
        tops.append((float(v.max()) if v.size else base) + i * step + (0.3 * step if tr.marks else 0.0))
    frame_top = (max(tops) + 0.1 * step) if tops else None
    for i, (tr, (tt, y, vis, v, base)) in enumerate(zip(traces, prepared, strict=True)):
        shift = i * step
        x = _x(tt, axis, tr.wavelength)
        ceiling = base + shift + step if (clip_next and i < len(traces) - 1) else None
        if frame_top is not None:
            ceiling = frame_top if ceiling is None else min(ceiling, frame_top)
        drawn = ss.stacked(y, base, k_scale, shift, ceiling)
        xd, yd = decimate(x, drawn, max_points)
        color = tr.color or get_dataset_color(i)
        if zero_lines:
            fig.add_hline(y=shift, line={"color": "#cbd5e1", "width": 1, "dash": "dot"})
        # 2026-11-20: the hover carries the full tick text (the tick itself may be cut with "…")
        extra = f"{html_escape(y_ticks[i][0])} · {tr.label}" if y_ticks is not None and i < len(y_ticks) else tr.label
        fig.add_trace(go.Scatter(x=xd, y=yd, mode="lines", name=tr.label, showlegend=False, line={"color": color, "width": 1.3},
                                 hovertemplate="%{x:.4f}<br>%{customdata:.4g}<extra>" + extra + "</extra>", customdata=decimate(x, y, max_points)[1]))  # fmt: skip
        dv = drawn[vis] if vis.any() else drawn
        base_levels.append(base + shift)
        lows.append(float(dv.min()) if dv.size else base + shift)
        mark_top = frame_top  # 1123h: a cut peak's marker sits ON the frame's top edge
        draw_peak_marks(fig, tr, axis, window, lambda val, s=shift, b=base, c=ceiling: min(b + k_scale * (val - b) + s, c if c is not None else np.inf),
                        0.08 * step, legend=True, y_max=mark_top)  # fmt: skip
        if side_labels:
            fig.add_annotation(
                xref="paper", yref="y", x=1.005, y=base + shift + 0.15 * step, text=_short(tr.label), showarrow=False,
                xanchor="left", yanchor="middle", font={"size": 11, "color": tr.label_color or color}, name="kabal-cascade-label",
            )  # fmt: skip
    apply_plotly_publication_theme(fig, show_grid)
    # 1123c: room under the LOWEST drawn point (not only under the bottom baseline): the bottom trace and its tick stay off the axis
    floor = (min(min(lows), min(base_levels) - 0.15 * step) - 0.12 * step) if base_levels else 0.0
    if sticks:
        band = 0.5 * step * disp.panel_factor
        for k, (st, color) in enumerate(sticks):
            base = floor - (k + 1) * band * 1.2
            _add_stick_band(fig, st, color, axis, base, band * 0.9, window=None, disp=disp)
            ref_label(fig, st.name, color, base + band * 0.9)
        add_guide_lines(fig, sticks, axis, disp)
        floor = floor - len(sticks) * band * 1.2 - 0.1 * band
    if bands:
        band = 0.5 * step * disp.panel_factor
        for k, (name, btt, by, bwl, color, *more) in enumerate(bands):
            base = floor - (k + 1) * band * 1.2 + 0.1 * band
            fig.add_trace(profile_trace(name, btt, by, bwl, color, axis, window, base, band * 0.9, disp, _band_file(more), max_points))
            ref_label(fig, name, color, base + band * 0.9)
        floor = floor - len(bands) * band * 1.2 - 0.1 * band
    if frame_top is not None:
        fig.update_yaxes(range=[floor, frame_top])
    left = 70
    if y_ticks is not None and len(y_ticks) == len(base_levels):
        ticktext = [tick_label(t, amber) for t, amber in y_ticks]
        fig.update_yaxes(title_text=y_title or "", tickmode="array", tickvals=base_levels, ticktext=ticktext, showticklabels=True,
                         ticks="outside", zeroline=False)  # fmt: skip
        left = tick_margin([t for t, _a in y_ticks], bool(y_title))
        if show_scale:  # 1123i: the factor only when asked for, appended to the axis title
            add_scale_note(fig, k_scale)
    else:
        fig.update_yaxes(title_text=(y_title or _y_title(normalised)) + " + offset", showticklabels=normalised)
        if show_scale:
            add_scale_note(fig, k_scale)
    fig.update_xaxes(title_text=AXIS_LABELS[axis])
    if rng is not None:
        fig.update_xaxes(range=rng)
    elif axis == "d":
        fig.update_xaxes(autorange="reversed")
    fig.update_layout(
        uirevision=f"{UIREVISION}-cas-{axis}-{rng}-k{k_scale:g}{'c' if clip_next else ''}", showlegend=False,
        margin={"l": left, "r": 190 if side_labels else 40, "t": 30, "b": 55},  # 1123e: the lane names are inside the frame
    )  # fmt: skip
    return show_identify_legend(fig)  # 1123d: one legend entry per phase symbol


@dataclass
class DiffPanel:
    """One scan of a difference figure: the scan and the reference on the scan's (possibly shifted) 2θ, and their difference."""

    label: str
    two_theta: np.ndarray
    scan_y: np.ndarray
    ref_y: np.ndarray
    diff: np.ndarray
    wavelength: Wavelength | None
    color: str
    #: 2θ shift applied to the scan to align it to the reference (``None`` = no alignment asked)
    shift: float | None = None


def build_difference_figure(
    panels: list[DiffPanel],
    ref_name: str,
    axis: str = "2theta",
    window: tuple[float, float] | list[float] | None = None,
    show_grid: bool = False,
    y_title: str = "Intensity",
    max_points: int = DEFAULT_MAX_POINTS,
) -> go.Figure:
    """Per scan a stacked pair: the scan and the reference overlaid on top, their difference below with a zero line.

    All overlays share one vertical range and all differences share another (symmetric about zero), so the scans can be compared;
    the horizontal axis is shared. Labels (with the 2θ shift when the scan was aligned) sit outside the plot area on the right."""
    n = len(panels)
    rows = 2 * n
    fig = make_subplots(
        rows=rows,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=min(0.03, 0.5 / max(rows, 2)),
        row_heights=[0.62, 0.38] * n,
    )
    wl0 = panels[0].wavelength if panels else None
    rng = axis_range(window, axis, wl0)
    top_vals: list[np.ndarray] = []
    diff_vals: list[np.ndarray] = []
    for i, pn_ in enumerate(panels):
        tt = np.asarray(pn_.two_theta, dtype=float)
        vis = window_mask(tt, window) if window is not None else np.ones(tt.shape, dtype=bool)
        x = _x(tt, axis, pn_.wavelength)
        r_top, r_bot = 2 * i + 1, 2 * i + 2
        xd, yd = decimate(x, pn_.ref_y, max_points)
        fig.add_trace(go.Scatter(x=xd, y=yd, mode="lines", name=ref_name, showlegend=False, line={"color": "#94a3b8", "width": 1.2},
                                 hovertemplate="%{x:.4f}<br>%{y:.4g}<extra>" + ref_name + "</extra>"), row=r_top, col=1)  # fmt: skip
        xd, yd = decimate(x, pn_.scan_y, max_points)
        fig.add_trace(go.Scatter(x=xd, y=yd, mode="lines", name=pn_.label, showlegend=False, line={"color": pn_.color, "width": 1.3},
                                 hovertemplate="%{x:.4f}<br>%{y:.4g}<extra>" + pn_.label + "</extra>"), row=r_top, col=1)  # fmt: skip
        xd, yd = decimate(x, pn_.diff, max_points)
        fig.add_trace(go.Scatter(x=xd, y=yd, mode="lines", name=f"{pn_.label} − {ref_name}", showlegend=False, line={"color": pn_.color, "width": 1.3},
                                 hovertemplate="%{x:.4f}<br>%{y:.4g}<extra>" + f"{pn_.label} − {ref_name}" + "</extra>"), row=r_bot, col=1)  # fmt: skip
        fig.add_hline(y=0.0, line={"color": "#64748b", "width": 1, "dash": "dot"}, row=r_bot, col=1)
        for v, bucket in ((pn_.scan_y, top_vals), (pn_.ref_y, top_vals), (pn_.diff, diff_vals)):
            vv = np.asarray(v, dtype=float)[vis]
            vv = vv[np.isfinite(vv)]
            if vv.size:
                bucket.append(vv)
        shift = f"<br>aligned, Δ2θ = {pn_.shift:+.3f}°" if pn_.shift is not None else ""
        fig.add_annotation(xref="x domain", yref="y domain", x=1.01, y=0.5, text=f"{_short(pn_.label, 24)}<br>− {_short(ref_name, 20)}{shift}",
                           showarrow=False, xanchor="left", yanchor="middle", font={"size": 12, "color": pn_.color}, row=r_bot, col=1)  # fmt: skip
    apply_plotly_publication_theme(fig, show_grid)
    if top_vals:
        allv = np.concatenate(top_vals)
        lo, hi = float(allv.min()), float(allv.max())
        pad = 0.05 * ((hi - lo) or 1.0)
        for i in range(n):
            fig.update_yaxes(range=[lo - pad, hi + pad], row=2 * i + 1, col=1)
    if diff_vals:
        m = 1.1 * float(np.max(np.abs(np.concatenate(diff_vals)))) or 1.0
        for i in range(n):
            fig.update_yaxes(range=[-m, m], row=2 * i + 2, col=1)
    for i in range(n):
        fig.update_yaxes(title_text=y_title if i == 0 else None, row=2 * i + 1, col=1)
        fig.update_yaxes(title_text="Difference" if i == 0 else None, row=2 * i + 2, col=1)
    fig.update_xaxes(title_text=AXIS_LABELS[axis], row=rows, col=1)
    if rng is not None:
        fig.update_xaxes(range=rng)
    elif axis == "d":
        fig.update_xaxes(autorange="reversed")
    fig.update_layout(uirevision=f"{UIREVISION}-diff-{axis}-{rng}", showlegend=False, margin={"l": 70, "r": 190, "t": 30, "b": 55},
                      height=max(420, 190 * n + 90))  # fmt: skip
    return fig


def _stick_x(st: StickPattern, axis: str) -> np.ndarray:
    return {"2theta": st.two_theta, "d": st.d, "Q": 2.0 * np.pi / st.d}[axis]


def _disp(ref_display: Any) -> Any:
    from kabal.core.xrd.stick_display import RefDisplay, ref_display_of

    if isinstance(ref_display, RefDisplay):
        return ref_display
    return ref_display_of(ref_display if isinstance(ref_display, dict) else None)


_X_HOVER = {"2theta": ("2θ", "°", 3), "Q": ("Q", " Å⁻¹", 4), "d": ("d", " Å", 4)}


def stick_trace(st: StickPattern, color: str, axis: str, base: float, height: float, disp: Any = None) -> go.Scatter:
    """The sticks of one reference phase from ``base`` up to ``base + height × h`` (``core.xrd.stick_display.stick_heights``: scale,
    × factor, minimum, clipped to the row). Round 1123i: a compact hover per stick: the phase name, hkl (when known), its position on
    the axis (and d), the relative intensity and the file name."""
    from kabal.core.xrd.stick_display import stick_heights

    disp = _disp(disp)
    xs_ref = _stick_x(st, axis)
    inten = np.asarray(st.intensity, dtype=float)
    rel = 100.0 * inten / float(inten.max()) if inten.size and inten.max() > 0 else np.zeros(inten.shape)
    hts = stick_heights(inten, disp)
    sym, unit, nd = _X_HOVER.get(axis, ("2θ", "°", 3))
    file = f"<br>{html_escape(st.file)}" if getattr(st, "file", "") else ""
    xx: list[float | None] = []
    yy: list[float | None] = []
    texts: list[str] = []
    for j, (xv, h) in enumerate(zip(xs_ref, hts, strict=True)):
        hkl = st.hkl[j] if j < len(st.hkl) and st.hkl[j] else ""
        d = f" · d {float(st.d[j]):.4f} Å" if axis != "d" and j < len(st.d) else ""
        text = (f"<b>{html_escape(st.name)}</b>" + (f"<br>({html_escape(hkl)})" if hkl else "") + f"<br>{sym} {float(xv):.{nd}f}{unit}{d}"
                f"<br>I {rel[j]:.0f} %{file}")  # fmt: skip
        xx += [float(xv), float(xv), None]
        yy += [base, base + height * float(h), None]
        texts += [text, text, text]
    return go.Scatter(x=xx, y=yy, mode="lines", name=st.name, showlegend=False, line={"color": color, "width": 2}, hovertext=texts,
                      hovertemplate="%{hovertext}<extra></extra>", meta={"kabal_key": phase_key(st.name), "kabal_ref": True})  # fmt: skip


def profile_trace(name: str, btt: Any, by: Any, wl: Any, color: str, axis: str, window: Any, base: float, height: float, disp: Any = None,
                  file: str = "", max_points: int = DEFAULT_MAX_POINTS) -> go.Scatter:  # fmt: skip
    """A measured reference drawn as its (0–1) profile in its row (round 1123i: the height factor and scale of the sticks, no
    minimum); a compact hover: the name, the position, the relative intensity, the file name."""
    from kabal.core.xrd.stick_display import profile_heights

    btt_v, by_v = _visible_slice(np.asarray(btt), np.asarray(by), window)
    h = profile_heights(np.asarray(by_v, dtype=float), _disp(disp))
    xd, yd = decimate(_x(btt_v, axis, wl), base + height * h, max_points)
    _xd, rel = decimate(_x(btt_v, axis, wl), 100.0 * np.clip(np.asarray(by_v, dtype=float), 0.0, 1.0), max_points)
    sym, unit, nd = _X_HOVER.get(axis, ("2θ", "°", 3))
    tail = f"<br>{html_escape(file)}" if file else ""
    return go.Scatter(x=xd, y=yd, mode="lines", name=name, showlegend=False, line={"color": color, "width": 1.3}, customdata=rel,
                      hovertemplate=f"<b>{html_escape(name)}</b><br>{sym} %{{x:.{nd}f}}{unit}<br>I %{{customdata:.0f}} %{tail}<extra></extra>",
                      meta={"kabal_key": phase_key(name), "kabal_ref": True})  # fmt: skip


def add_guide_lines(fig: go.Figure, sticks: Any, axis: str, disp: Any, xref: str = "x", yref: str = "y domain") -> None:
    """Round 1123i: for each phase whose guide lines are on (``disp.guides``, by reference id), a thin dashed vertical line in its
    colour at each reflection of at least ``disp.guide_pct`` % of its strongest one, through the whole figure, under the traces."""
    from kabal.core.xrd.stick_display import guide_mask

    disp = _disp(disp)
    if not disp.guides:
        return
    for st, color in sticks or []:
        if not getattr(st, "key", "") or st.key not in disp.guides:
            continue
        xs = _stick_x(st, axis)
        for xv in np.asarray(xs, dtype=float)[guide_mask(st.intensity, disp.guide_pct)]:
            fig.add_shape(type="line", xref=xref, yref=yref, x0=float(xv), x1=float(xv), y0=0.0, y1=1.0, layer="below",
                          line={"color": color, "width": 0.8, "dash": "dash"}, name=f"kabal-guide|{st.key}")  # fmt: skip


def _band_file(more: tuple) -> str:
    return str(more[0]) if more else ""


def _add_stick_band(
    fig: go.Figure,
    st: StickPattern,
    color: str,
    axis: str,
    base: float,
    height: float,
    window: Any,
    col: int | None = None,
    disp: Any = None,
) -> None:
    """The sticks of a reference phase in the band ``[base, base + height]`` (:func:`stick_trace`)."""
    kw = {"row": 1, "col": col} if col is not None else {}
    fig.add_trace(stick_trace(st, color, axis, base, height, disp), **kw)


def _short(label: str, n: int = 26) -> str:
    return label if len(label) <= n else label[: n - 1] + "…"


#: round 1123e: the reference-lane names sit INSIDE the plot frame (no right margin is kept for them), left-aligned just above their
#: row of sticks, at about 0.8 × the tick labels' size (10 px in the publication theme), on a translucent white so the sticks show
REF_LABEL = "kabal-phase-label"
REF_LABEL_SIZE = 8
#: round 1123j: the name sits inside the frame with a small left padding (px) so it never touches the axis or the y tick labels
REF_LABEL_X = 0.0
REF_LABEL_PAD_PX = 6


def phase_key(name: str) -> str:
    """The curve key of a reference phase (its sticks, its lane name and its identification symbols): "Edit legend" renames them all."""
    return f"phase:{name}"


def ref_label(fig: go.Figure, name: str, color: str, y: float, xaxis: str = "x", yaxis: str = "y") -> None:
    """The name of a reference lane inside the frame of ``xaxis`` / ``yaxis``: left-aligned, its bottom at ``y`` (the top of the row of
    sticks). The annotation's ``name`` carries the phase key so a legend name typed in "Edit legend" reaches it."""
    fig.add_annotation(
        xref=f"{xaxis} domain", yref=yaxis, x=REF_LABEL_X, y=y, text=_short(name), showarrow=False, xanchor="left", yanchor="bottom",
        font={"size": REF_LABEL_SIZE, "color": color}, bgcolor="rgba(255,255,255,0.7)", borderpad=2, xshift=REF_LABEL_PAD_PX,
        name=f"{REF_LABEL}|{phase_key(name)}",
    )  # fmt: skip


def stick_hover(st: StickPattern) -> str:
    """The hover of a reference's sticks: 2θ, hkl when known, its source (CIF / measured, file, lattice); the phase name as the title."""
    info = f"<br>{html_escape(st.info)}" if getattr(st, "info", "") else ""
    return "%{x:.4f}" + info + "<extra>" + html_escape(st.name) + "</extra>"


def tick_label(text: str, amber: bool = False) -> str:
    """A y tick of the ordered XRD figures (2026-11-20): cut to ``LABEL_MAX_CHARS`` with "…", typeset (V2S3 -> V₂S₃), amber when
    flagged. The span that colours it would stop the app's typesetting, so it is typeset here."""
    from kabal.core.typeset import typeset
    from kabal.core.xrd.path import LABEL_MAX_CHARS, fit_label

    shown = typeset(html_escape(fit_label(text, LABEL_MAX_CHARS)))
    return f"<span style='color:{AMBER_TEXT}'>{shown}</span>" if amber else shown


def tick_margin(texts: list[str], titled: bool = True) -> int:
    """Left margin (px) for ticks of these (full) texts once cut to ``LABEL_MAX_CHARS``: about 7 px per character at the tick font."""
    from kabal.core.xrd.path import LABEL_MAX_CHARS

    longest = max((min(len(t), LABEL_MAX_CHARS) for t in texts), default=0)
    return int(max(70, 7 * longest + (40 if titled else 20)))


def _transform(z: np.ndarray, scale: str, floor: float | None = None) -> tuple[np.ndarray, str]:
    """``linear`` / ``sqrt`` / ``log``. ``floor`` (log only): the noise level, below which every value shows the same colour (else the
    smallest positive value, which stretches the noise over half the colours)."""
    zz = np.clip(z, 0.0, None)
    if scale == "sqrt":
        return np.sqrt(zz), "√ intensity"
    if scale == "log":
        pos = zz[zz > 0]
        low = float(floor) if (floor is not None and floor > 0) else (float(pos.min()) if pos.size else 1.0)
        return np.log10(np.maximum(zz, low)), "log10 intensity"
    return zz, "intensity"


#: the difference heatmap: blue = shrinks, white = unchanged, red = grows (centred at 0)
DIVERGING = [[0.0, "#2166ac"], [0.25, "#67a9cf"], [0.5, "#f7f7f7"], [0.75, "#ef8a62"], [1.0, "#b2182b"]]
#: the two colour maps of the two-scale heatmap (2026-11-19): Viridis below the split, a light-pink to dark-red ramp above it, so the
#: step at the split is visible and the strong peaks keep a gradient of their own
VIRIDIS_STOPS = ["#440154", "#482878", "#3e4989", "#31688e", "#26828e", "#1f9e89", "#35b779", "#6ece58", "#b5de2b", "#fde725"]
HIGH_STOPS = ["#fcbba1", "#fc9272", "#fb6a4a", "#ef3b2c", "#cb181d", "#99000d", "#67000d"]
#: the colour bar of the heatmap (its annotations are placed against these). With two scales the bar moves right so the split's
#: label sits in the gap between the plot and the bar, never over the plot (review of 2026-11-20).
_CBAR_X, _CBAR_X_SPLIT, _CBAR_LEN = 1.02, 1.12, 0.9


def _mark_colour_bar(fig: go.Figure, crange: Any, saturate_pct: float, split_pct: float) -> None:
    """Marks on the colour bar: "≥ x %" at its top when saturated, and a "— y %" tick at the split of the two-scale map."""
    bottom = 0.5 - _CBAR_LEN / 2.0
    frac = crange.split_fraction
    bar_x = _CBAR_X_SPLIT if frac is not None else _CBAR_X
    if frac is not None:
        fig.update_traces(colorbar={"x": bar_x}, selector={"type": "heatmap"})
        margin = fig.layout.margin
        fig.update_layout(margin={"r": max(int(margin.r or 0), 140)})
    if crange.saturated:
        fig.add_annotation(
            xref="paper", yref="paper", x=bar_x, y=bottom + _CBAR_LEN, xanchor="left", yanchor="bottom", showarrow=False,
            text=f"≥ {saturate_pct:g} %", font={"size": 10, "color": "#1f2937"}, name="kabal-hm-saturation",
            hovertext=f"Saturated: every value at or above {saturate_pct:g} % of the maximum takes the top colour",
        )  # fmt: skip
    if frac is not None:
        y = bottom + _CBAR_LEN * frac
        fig.add_shape(type="line", xref="paper", yref="paper", x0=bar_x - 0.006, x1=bar_x + 0.03, y0=y, y1=y,
                      line={"color": "#111827", "width": 2}, name="kabal-hm-split")  # fmt: skip
        fig.add_annotation(
            xref="paper", yref="paper", x=bar_x - 0.008, y=y, xanchor="right", yanchor="middle", showarrow=False,
            text=f"{split_pct:g} %", font={"size": 10, "color": "#111827"}, bgcolor="rgba(255,255,255,0.85)", name="kabal-hm-split-label",
            hovertext=f"Two colour scales: below {split_pct:g} % of the maximum Viridis, above it the red scale",
        )  # fmt: skip


def build_operando_figure(
    grid: np.ndarray,
    matrix: np.ndarray,
    y_values: list[float],
    y_title: str,
    window: tuple[float, float] | list[float] | None = None,
    color_scale: str = "sqrt",
    voltage: tuple[np.ndarray, np.ndarray] | None = None,
    scan_potentials: list[tuple[float, float, bool]] | None = None,
    show_grid: bool = False,
    potential_label: str = "",
) -> go.Figure:
    """Heatmap (2θ x time or scan index) beside the voltage profile; both share the vertical (time / index) axis.

    ``voltage`` = (values V, y positions) of the cycling profile; ``scan_potentials`` = ``(V, y, flagged)`` per scan
    (open marker = interpolated from the cycling data). Without ``voltage`` / potentials the right panel is not drawn.
    """
    has_right = voltage is not None or bool(scan_potentials)
    if has_right:
        fig = make_subplots(rows=1, cols=2, shared_yaxes=True, column_widths=[0.74, 0.26], horizontal_spacing=0.03)
    else:
        fig = make_subplots(rows=1, cols=1)
    z, ztitle = _transform(matrix, color_scale)
    m = window_mask(grid, window) if window is not None else np.ones(grid.shape, dtype=bool)
    fig.add_trace(
        go.Heatmap(
            x=grid[m], y=y_values, z=z[:, m], colorscale="Viridis", colorbar={"title": {"text": ztitle, "side": "right"}, "len": 0.9,
                                                                                "x": 1.02, "thickness": 12},
            hovertemplate="2θ %{x:.3f}<br>" + y_title + " %{y:.3g}<br>%{z:.3g}<extra></extra>",
        ),
        row=1, col=1,
    )  # fmt: skip
    if voltage is not None:
        fig.add_trace(go.Scatter(x=voltage[0], y=voltage[1], mode="lines", name="cell voltage", line={"color": "#1f3a5f", "width": 1.6},
                                 showlegend=False), row=1, col=2)  # fmt: skip
    if scan_potentials:
        vs = [p[0] for p in scan_potentials]
        ys = [p[1] for p in scan_potentials]
        fl = [p[2] for p in scan_potentials]
        fig.add_trace(
            go.Scatter(
                x=vs, y=ys, mode="markers", name="scan potential", showlegend=False,
                marker={"size": 8, "color": ["#ffffff" if f else "#dc2626" for f in fl], "line": {"color": "#dc2626", "width": 1.5}},
                hovertemplate="%{x:.3f} V<br>" + y_title + " %{y:.3g}<extra>scan</extra>",
            ),
            row=1, col=2,
        )  # fmt: skip
    apply_plotly_publication_theme(fig, show_grid)
    fig.update_xaxes(title_text=AXIS_LABELS["2theta"], row=1, col=1)
    if has_right:
        fig.update_xaxes(title_text=axis_title("Voltage (V)", potential_label), row=1, col=2)
    fig.update_yaxes(title_text=y_title, row=1, col=1, range=data_y_range(y_values))
    fig.update_layout(uirevision=f"{UIREVISION}-op", margin={"l": 70, "r": 110, "t": 30, "b": 55})
    return fig


def build_peak_track_figure(
    track: TrackResult,
    x_values: list[float],
    x_title: str,
    show_grid: bool = False,
    has_wavelength: bool = True,
    x_ticks: list[str] | None = None,
) -> go.Figure:
    """Position, d, FWHM and area of a tracked reflection against potential / time / scan index / reaction path (gaps where it was not found)."""
    rows = [("Position 2θ (°)", track.position, track.position_err), ("d (Å)", track.d, None), ("FWHM (°)", track.fwhm, track.fwhm_err),
            ("Area (counts·°)", track.area, track.area_err)]  # fmt: skip
    fig = make_subplots(rows=4, cols=1, shared_xaxes=True, vertical_spacing=0.05)
    xs = np.asarray(x_values, dtype=float)
    for k, (title, vals, err) in enumerate(rows, start=1):
        if title.startswith("d ") and not has_wavelength:
            continue
        good = np.flatnonzero(np.isfinite(vals) & np.isfinite(xs))
        good = good[
            np.argsort(xs[good], kind="stable")
        ]  # joined in the order of the horizontal axis (potential), not of the scans
        fig.add_trace(
            go.Scatter(
                x=xs[good], y=vals[good], mode="lines+markers", name=title, showlegend=False, line={"color": get_dataset_color(0), "width": 1.4},
                marker={"size": 7}, error_y={"type": "data", "array": err[good], "visible": True, "thickness": 1} if err is not None else None,
                connectgaps=False,
                hovertemplate="%{x:.4g}<br>%{y:.5g}<extra>" + title + "</extra>",
            ),
            row=k, col=1,
        )  # fmt: skip
        fig.update_yaxes(title_text=title, row=k, col=1)
    apply_plotly_publication_theme(fig, show_grid)
    fig.update_xaxes(title_text=x_title, row=4, col=1)
    if x_ticks is not None:
        fig.update_xaxes(tickmode="array", tickvals=[float(v) for v in xs], ticktext=list(x_ticks))
    fig.update_layout(uirevision=f"{UIREVISION}-tr", margin={"l": 80, "r": 30, "t": 40, "b": 55})  # 1123h: the missing fits are a note
    return fig


@dataclass
class PhaseLine:
    """One line of a phase-evolution figure: a phase, its colour, the reflection it follows and the (normalised) areas per scan."""

    name: str
    color: str
    reflection: str
    values: list[float]
    #: 1σ of each value on the same scale (0 for a phase that was not detected)
    errors: list[float] = field(default_factory=list)
    #: ``detected`` / ``not_detected`` / ``overlapped`` / ``out_of_range`` / ``no_data`` per scan (see ``core.xrd.evolution``)
    status: list[str] = field(default_factory=list)
    overlapped_with: list[str] = field(default_factory=list)
    #: the fitted area and its 1σ in counts · degrees (what the tooltip shows next to the relative value)
    abs_values: list[float] = field(default_factory=list)
    abs_errors: list[float] = field(default_factory=list)
    #: why a scan has no area (shown in the tooltip of an ``out_of_range`` / ``no_data`` point)
    detail: list[str] = field(default_factory=list)


_LEG_SYMBOL = {"charge": "triangle-up", "discharge": "triangle-down", "pristine": "square", "": "circle"}
_LEG_NAME = {"charge": "charged", "discharge": "discharged", "pristine": "pristine", "": "state unknown"}
#: marker colour of a point with no area (out of range / no data)
_NO_AREA_GREY = "#94a3b8"
WEAK_OPACITY = 0.4


def missing_fit_note(track: TrackResult) -> str:
    """"2 of 7 scans without a usable fit of this reflection" (a note under the plot, never drawn in it; round 1123h); empty if none."""
    n_miss = sum(1 for s in track.status if s != "ok")
    return f"{n_miss} of {len(track.status)} scans without a usable fit of this reflection" if n_miss else ""


def _nonnegative_ticks(top: float) -> list[float]:
    """Round tick values from 0 up to ``top`` (the axis also extends below 0 for the strip of points that have no area)."""
    raw = max(top, 1e-12) / 5.0
    mag = 10.0 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1.0, 2.0, 2.5, 5.0, 10.0) if m * mag >= raw)
    return [float(v) for v in np.arange(0.0, top + 0.01 * step, step)]


def _connected(legs: list[str], stat: list[str], i: int, j: int, join_path: bool = False) -> bool:
    """Two scans that follow each other are joined by a line only when both have an area and lie on the same charge/discharge branch.

    On the reaction path (``join_path``) consecutive steps are joined ACROSS branches (pristine -> discharge -> charge); a scan of unknown
    state is not part of the path and is never joined."""
    if stat[i] != "detected" or stat[j] != "detected":
        return False
    if join_path:
        return bool(legs[i]) and bool(legs[j])
    return legs[i] in ("charge", "discharge") and legs[i] == legs[j]


def build_phase_evolution_figure(
    x_values: list[float],
    x_title: str,
    lines: list[PhaseLine],
    y_title: str,
    show_grid: bool = False,
    legs: list[str] | None = None,
    x_ticks: list[str] | None = None,
    join_path: bool = False,
) -> go.Figure:
    """Amount of each phase (fitted area of its reflection) per scan, one line per phase, points in the ORDER OF MEASUREMENT (the order
    of ``x_values``; they are not sorted by x).

    Every phase has a marker for every scan:

    * filled marker (▲ charge, ▼ discharge, ● state unknown) = a detection, with the fit's 1σ as an error bar that never goes below 0;
      a *weak fit* (uncertainty ≥ area) is semi-transparent;
    * hollow marker at 0 = not detected;
    * ✖ in the strip below 0 = overlapped with another phase (no area assigned);
    * grey dash in the strip below that = the reflection is outside the scan's 2θ range (or the scan has no wavelength).

    Lines join consecutive scans only when both are detections on the same branch (``legs``: ``charge`` / ``discharge``); a scan whose
    state is unknown (``""``) is drawn as a marker only. ``None`` gaps keep the line from running through 0, strips or other branches."""
    xs = np.asarray(x_values, dtype=float)
    n = xs.size
    legs = list(legs) if legs and len(legs) == n else [""] * n
    seq = [i for i in range(n) if np.isfinite(xs[i])]
    top = 0.0
    for ln in lines:
        vals = np.asarray(ln.values, dtype=float)
        errs = np.asarray(ln.errors if len(ln.errors) == n else [0.0] * n, dtype=float)
        stat = ln.status if len(ln.status) == n else ["detected"] * n
        for i in range(n):
            if stat[i] == "detected" and np.isfinite(vals[i]):
                top = max(top, float(vals[i] + errs[i]))
    top = top if top > 0 else 1.0
    y_ov, y_oor = -0.06 * top, -0.12 * top
    any_ov = any_oor = False
    fig = go.Figure()
    for ln in lines:
        vals = np.asarray(ln.values, dtype=float)
        errs = np.asarray(ln.errors if len(ln.errors) == n else [0.0] * n, dtype=float)
        avals = ln.abs_values if len(ln.abs_values) == n else [float("nan")] * n
        aerrs = ln.abs_errors if len(ln.abs_errors) == n else [float("nan")] * n
        stat = ln.status if len(ln.status) == n else ["detected"] * n
        with_ = ln.overlapped_with if len(ln.overlapped_with) == n else [""] * n
        detail = ln.detail if len(ln.detail) == n else [""] * n
        label = f"{ln.name} · {ln.reflection}" if ln.reflection else ln.name
        px: list[float | None] = []
        py: list[float | None] = []
        sym: list[str] = []
        opa: list[float] = []
        txt: list[str] = []
        up: list[float] = []
        down: list[float] = []
        for k, i in enumerate(seq):
            if stat[i] != "detected" or not np.isfinite(vals[i]):
                continue
            weak = bool(errs[i] >= vals[i])
            text = f"{label}<br>{_LEG_NAME[legs[i]]}<br>relative area {vals[i]:.4g} ± {errs[i]:.2g}"
            if np.isfinite(avals[i]):
                text += f"<br>fitted area {avals[i]:.4g} ± {aerrs[i]:.2g} counts · °"
            if weak:
                text += "<br>weak fit: uncertainty ≥ value"
            px.append(float(xs[i]))
            py.append(float(vals[i]))
            sym.append(_LEG_SYMBOL[legs[i]])
            opa.append(WEAK_OPACITY if weak else 1.0)
            txt.append(text)
            up.append(float(errs[i]))
            down.append(float(min(errs[i], vals[i])))  # an error bar never reaches below 0
            nxt = seq[k + 1] if k + 1 < len(seq) else None
            if nxt is None or not _connected(legs, stat, i, nxt, join_path):
                px.append(None)  # break the line
                py.append(None)
                sym.append("circle")
                opa.append(0.0)
                txt.append("")
                up.append(0.0)
                down.append(0.0)
        fig.add_trace(
            go.Scatter(
                x=px,
                y=py,
                mode="lines+markers",
                name=label,
                connectgaps=False,
                line={"color": ln.color, "width": 1.6},
                marker={"size": 9, "color": ln.color, "symbol": sym, "opacity": opa, "line": {"color": ln.color, "width": 1.5}},
                error_y={"type": "data", "symmetric": False, "array": up, "arrayminus": down, "visible": True, "thickness": 1, "width": 3},
                text=txt,
                hovertemplate="%{x:.4g} · %{text}<extra></extra>",
            )
        )  # fmt: skip
        nd = [i for i in seq if stat[i] == "not_detected"]
        if nd:
            fig.add_trace(
                go.Scatter(
                    x=[float(xs[i]) for i in nd], y=[0.0] * len(nd), mode="markers", showlegend=False, name=label + " (not detected)",
                    marker={"size": 9, "color": ln.color, "symbol": [_LEG_SYMBOL[legs[i]] + "-open" for i in nd], "line": {"color": ln.color, "width": 1.5}},
                    text=[f"{label}<br>{_LEG_NAME[legs[i]]}<br>not detected (area 0)" for i in nd], hovertemplate="%{x:.4g} · %{text}<extra></extra>",
                )
            )  # fmt: skip
        ov = [i for i in seq if stat[i] == "overlapped"]
        if ov:
            any_ov = True
            fig.add_trace(
                go.Scatter(
                    x=[float(xs[i]) for i in ov], y=[y_ov] * len(ov), mode="markers", showlegend=False, name=label + " (overlapped)",
                    marker={"size": 10, "color": ln.color, "symbol": "x"},
                    text=[f"{label}<br>{_LEG_NAME[legs[i]]}<br>overlapped with {with_[i]}: no area assigned" for i in ov],
                    hovertemplate="%{x:.4g} · %{text}<extra></extra>",
                )
            )  # fmt: skip
        oor = [i for i in seq if stat[i] in ("out_of_range", "no_data")]
        if oor:
            any_oor = True
            fig.add_trace(
                go.Scatter(
                    x=[float(xs[i]) for i in oor], y=[y_oor] * len(oor), mode="markers", showlegend=False, name=label + " (out of range)",
                    marker={"size": 10, "color": _NO_AREA_GREY, "symbol": "line-ew", "line": {"color": _NO_AREA_GREY, "width": 2}},
                    text=[f"{label}<br>{_LEG_NAME[legs[i]]}<br>{detail[i] or 'no data for this scan'}" for i in oor],
                    hovertemplate="%{x:.4g} · %{text}<extra></extra>",
                )
            )  # fmt: skip
    keys = [
        ("charge", "triangle-up", 1.0, {}),
        ("discharge", "triangle-down", 1.0, {}),
        ("pristine", "square", 1.0, {}),
        ("state unknown", "circle", 1.0, {}),
        ("weak fit (uncertainty ≥ value)", "circle", WEAK_OPACITY, {}),
        ("not detected (hollow, at 0)", "circle-open", 1.0, {}),
        ("overlapped (no area)", "x", 1.0, {}),
        ("out of range / no data", "line-ew", 1.0, {"line": {"color": _NO_AREA_GREY, "width": 2}}),
    ]
    for text, symbol, opacity, extra in keys:
        fig.add_trace(
            go.Scatter(
                x=[None], y=[None], mode="markers", name=text, hoverinfo="skip",
                marker={"size": 9, "color": _NO_AREA_GREY if symbol == "line-ew" else "#64748b", "symbol": symbol, "opacity": opacity, **extra},
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig, show_grid)
    y_lo = -0.18 * top if any_oor else (-0.11 * top if any_ov else -0.06 * top)
    y_hi = 1.08 * top
    if any_ov or any_oor:  # the strip below 0 holds the points that have no area
        fig.add_shape(
            type="rect",
            xref="paper",
            x0=0,
            x1=1,
            yref="y",
            y0=y_lo,
            y1=0,
            fillcolor="rgba(148,163,184,0.12)",
            line={"width": 0},
            layer="below",
        )
    fig.add_hline(y=0, line={"color": "#94a3b8", "width": 1})
    fig.update_xaxes(title_text=x_title)
    if x_ticks is not None:  # the reaction path: one tick per step, labelled P / D -0.13 / C 1.60
        fig.update_xaxes(tickmode="array", tickvals=[float(v) for v in xs], ticktext=list(x_ticks), range=[-0.5, max(n - 0.5, 0.5)])
    fig.update_yaxes(title_text=y_title, range=[y_lo, y_hi], tickvals=_nonnegative_ticks(y_hi), zeroline=False)
    fig.update_layout(
        uirevision=f"{UIREVISION}-evol",
        showlegend=True,
        legend={"orientation": "h", "y": -0.25, "x": 0.0},
        margin={"l": 80, "r": 30, "t": 30, "b": 150},
    )
    return fig


def match_table_rows(results: list[MatchResult]) -> list[dict[str, Any]]:
    """Rows for the candidate table of the Phases tab."""
    return [
        {
            "Phase": r.name, "Score": f"{r.score * 100:.0f} %", "Matched": f"{r.n_matched} / {r.n_strong}",
            "Observed peaks explained": f"{r.explained_fraction * 100:.0f} %", "Result": r.label,
        }
        for r in results
    ]  # fmt: skip


# ------------------------------------------------------------------------------------- ex-situ XRD at states of charge


@dataclass
class ProfileCurve:
    """A voltage profile (one half-cycle): capacity (x) and voltage (y), with the x title (e.g. ``Capacity (mAh)``)."""

    capacity: np.ndarray
    voltage: np.ndarray
    x_title: str
    label: str
    #: the potential scale the voltage is on (``"Li-In"``, ``"Li+/Li"``; blank when no reference is stated)
    scale_label: str = ""


def marker_on_profile(curve: ProfileCurve, e_volt: float) -> tuple[float, float, bool]:
    """``(capacity, voltage, inside)`` of the profile point closest to the potential ``e_volt``; ``inside`` = the potential lies in the
    voltage range of the curve (otherwise the marker sits at the nearest end and the caller says so)."""
    v = np.asarray(curve.voltage, dtype=float)
    q = np.asarray(curve.capacity, dtype=float)
    i = int(np.argmin(np.abs(v - e_volt)))
    return float(q[i]), float(e_volt), bool(v.min() - 1e-9 <= e_volt <= v.max() + 1e-9)


def soc_pattern_height(potentials: list[float], v_span: float) -> float:
    """Height (in volts) of one pattern in the shared-voltage figure: most of the smallest gap between neighbouring potentials."""
    pots = sorted(potentials)
    gaps = [b - a for a, b in pairwise(pots) if b - a > 1e-6]
    span = max(v_span, 1e-3)
    h = 0.85 * min(gaps) if gaps else 0.2 * span
    return float(min(max(h, 0.04 * span), 0.35 * span))


def build_soc_figure(
    scans: list[tuple[Trace, float]],
    profile: ProfileCurve | None,
    axis: str = "2theta",
    window: tuple[float, float] | list[float] | None = None,
    sticks: list[tuple[StickPattern, str]] | None = None,
    show_grid: bool = False,
    max_points: int = DEFAULT_MAX_POINTS,
    bands: list[tuple[str, np.ndarray, np.ndarray, Any, str]] | None = None,
    potential_label: str = "",
    ref_display: Any = None,
) -> go.Figure:
    """Ex-situ XRD at selected states of charge: a voltage profile (left) and the patterns (right) on ONE shared voltage axis.

    ``bands`` = ``(name, 2θ, intensity 0-1, wavelength, colour)``: a measured reference drawn as its scaled pattern in a band below
    the sticks (as in the cascade).

    Every pattern's baseline sits at its scan's potential ``E`` (``scans`` = ``(Trace, E)`` sorted here by E) and the profile carries
    a marker at the same ``E``, so a marker and its pattern are on one horizontal line. Patterns are scaled to a common height
    (in volts) so they do not run into their neighbours; labels sit outside the plot area on the right. The scale is the SAME for every
    pattern (the tallest visible pattern is that height): the relative intensities set by the chosen normalisation are kept.
    """
    disp = _disp(ref_display)  # 1123i: stick heights / scale / panel / guide lines
    ordered = sorted(scans, key=lambda t: t[1])
    pots = [e for _tr, e in ordered]
    has_profile = profile is not None
    fig = make_subplots(
        rows=1,
        cols=2 if has_profile else 1,
        shared_yaxes=True,
        column_widths=[0.3, 0.7] if has_profile else [1.0],
        horizontal_spacing=0.025,
    )
    pcol = 2 if has_profile else 1
    v_lo = min(pots + ([float(np.min(profile.voltage))] if profile is not None else [])) if pots else 0.0
    v_hi = max(pots + ([float(np.max(profile.voltage))] if profile is not None else [])) if pots else 1.0
    h = soc_pattern_height(pots, v_hi - v_lo)
    wl0 = ordered[0][0].wavelength if ordered else None
    rng = axis_range(window, axis, wl0)
    if profile is not None:
        fig.add_trace(go.Scatter(x=profile.capacity, y=profile.voltage, mode="lines", name=profile.label, showlegend=False,
                                 line={"color": "#1f3a5f", "width": 1.6}, hovertemplate="%{x:.4g}<br>%{y:.4f} V<extra>" + profile.label + "</extra>"),
                      row=1, col=1)  # fmt: skip
    mx, my, mtext, mcolor, minside = [], [], [], [], []
    # ONE scale for every pattern (the tallest visible one is ``h`` volts high), so the relative intensities set by the chosen
    # normalisation survive; each pattern only gets its own floor (its baseline sits at its potential)
    levels: list[tuple[np.ndarray, np.ndarray, float]] = []
    spans: list[float] = []
    for tr, _e in ordered:
        tt, y = _visible_slice(np.asarray(tr.two_theta), np.asarray(tr.y), window)
        vis = window_mask(tt, window) if window is not None else np.ones(tt.shape, dtype=bool)
        top = float(np.percentile(y[vis], 99.5)) if vis.any() else float(np.max(y))
        floor_level = float(np.percentile(y[vis], 5)) if vis.any() else 0.0
        levels.append((tt, y, floor_level))
        spans.append(top - floor_level)
    tallest = max((s for s in spans if s > 0), default=0.0)
    scale = h / tallest if tallest > 0 else 1.0
    for i, ((tr, e), (tt, y, floor_level)) in enumerate(zip(ordered, levels, strict=True)):
        color = tr.color or get_dataset_color(i)
        x = _x(tt, axis, tr.wavelength)
        yv = e + (y - floor_level) * scale
        xd, yd = decimate(x, yv, max_points)
        fig.add_trace(
            go.Scatter(x=xd, y=yd, mode="lines", name=tr.label, showlegend=False, line={"color": color, "width": 1.3},
                       hovertemplate="%{x:.4f}<extra>" + tr.label + f" · E = {e:.3f} V</extra>"),
            row=1, col=pcol,
        )  # fmt: skip
        fig.add_annotation(xref="paper", yref="y2" if has_profile else "y", x=1.005, y=e + 0.2 * h, text=f"{i + 1} · {_short(tr.label, 20)} · {e:.2f} V",
                           showarrow=False, xanchor="left", yanchor="middle", font={"size": 11, "color": color})  # fmt: skip
        draw_peak_marks(fig, tr, axis, window, lambda val, e=e, f=floor_level: e + (val - f) * scale, 0.1 * h, row=1, col=pcol, legend=True)
        if profile is not None:
            q, v, inside = marker_on_profile(profile, e)
            mx.append(q)
            my.append(v)
            mtext.append(str(i + 1))
            mcolor.append(color)
            minside.append(inside)
    if profile is not None and mx:
        fig.add_trace(
            go.Scatter(
                x=mx, y=my, mode="markers+text", name="scan potentials", showlegend=False, text=mtext, textposition="middle right",
                marker={"size": 10, "color": mcolor, "line": {"color": "#111827", "width": 1.2}, "symbol": ["circle" if k else "x" for k in minside]},
                hovertemplate="scan %{text}<br>%{y:.3f} V<extra>potential of the scan</extra>",
            ),
            row=1, col=1,
        )  # fmt: skip
    floor = v_lo - 0.08 * (v_hi - v_lo + h)
    if sticks:
        band = 0.6 * h * disp.panel_factor
        for k, (st, color) in enumerate(sticks):
            base = v_lo - 0.12 * (v_hi - v_lo + h) - (k + 1) * band * 1.2
            _add_stick_band(fig, st, color, axis, base, band * 0.9, window=None, col=pcol, disp=disp)
            ref_label(fig, st.name, color, base + band * 0.9, "x2" if has_profile else "x", "y2" if has_profile else "y")
        floor = v_lo - 0.12 * (v_hi - v_lo + h) - (len(sticks) + 0.3) * band * 1.2
        add_guide_lines(fig, sticks, axis, disp, "x2" if has_profile else "x", ("y2" if has_profile else "y") + " domain")
    if bands:
        band = 0.6 * h * disp.panel_factor
        top = floor if sticks else v_lo - 0.12 * (v_hi - v_lo + h) + 0.3 * band * 1.2
        yref = "y2" if has_profile else "y"
        for k, (name, btt, by, bwl, color, *more) in enumerate(bands):
            base = top - (k + 1) * band * 1.2
            fig.add_trace(profile_trace(name, btt, by, bwl, color, axis, window, base, band * 0.9, disp, _band_file(more), max_points),
                          row=1, col=pcol)  # fmt: skip
            ref_label(fig, name, color, base + band * 0.9, "x2" if has_profile else "x", yref)
        floor = top - (len(bands) + 0.3) * band * 1.2
    apply_plotly_publication_theme(fig, show_grid)
    fig.update_yaxes(range=[floor, v_hi + 1.15 * h], title_text=axis_title("Potential (V)", potential_label), col=1)
    if has_profile:
        fig.update_xaxes(title_text=profile.x_title, col=1)
    fig.update_xaxes(title_text=AXIS_LABELS[axis], col=pcol)
    if rng is not None:
        fig.update_xaxes(range=rng, col=pcol)
    elif axis == "d":
        fig.update_xaxes(autorange="reversed", col=pcol)
    fig.update_layout(
        uirevision=f"{UIREVISION}-soc-{axis}-{rng}", showlegend=False, margin={"l": 70, "r": 200, "t": 30, "b": 55}
    )
    return show_identify_legend(fig)  # 1123d: one legend entry per phase symbol


@dataclass
class OrderedPattern:
    """One pattern of the state-of-charge figure in path / acquisition order: its trace, potential (None = none), label, amber flag."""

    trace: Trace
    potential: float | None
    label: str
    amber: bool = False
    #: the y tick when it differs from ``label`` (2026-11-20: "D 0.50 V" or the scan name; ``label`` stays the profile marker's text)
    tick: str | None = None


def build_soc_ordered_figure(
    items: list[OrderedPattern],
    profile: ProfileCurve | None,
    axis: str = "2theta",
    window: tuple[float, float] | list[float] | None = None,
    sticks: list[tuple[StickPattern, str]] | None = None,
    show_grid: bool = False,
    bands: list[tuple[str, np.ndarray, np.ndarray, Any, str]] | None = None,
    potential_label: str = "",
    order_title: str = "Reaction path",
    max_points: int = DEFAULT_MAX_POINTS,
    side_labels: bool = True,
    y_scale: float = 1.0,
    clip_next: bool = False,
    show_scale: bool = False,
    ref_display: Any = None,
) -> go.Figure:
    """Ex-situ XRD at states of charge in reaction-path or acquisition order (2026-11-19).

    ``y_scale`` / ``clip_next`` (round 1123c): as in :func:`build_cascade_figure` (one factor about each pattern's baseline, the rows
    stay one apart; a "×k" note in the corner, the ticks being labels); the axis leaves room under the lowest drawn point.

    The patterns are stacked in the given order (first at the bottom; the caller reverses the list to read from the top), one row
    each, with the item's ``tick`` (else its order label) as the y tick (amber when the scan's state is missing). One potential can
    occur twice on a path (D 0.50 and C 0.50), so the patterns cannot share the voltage axis: the voltage profile (left) keeps its own,
    with a marker per scan named by the order label. ``side_labels = False``: no scan names on the right (the ticks are the names)."""
    disp = _disp(ref_display)  # 1123i: stick heights / scale / panel / guide lines
    has_profile = profile is not None
    from kabal.core.xrd import stack_scale as ss
    from kabal.core.xrd.path import LABEL_MAX_CHARS

    k_scale = ss.clean_scale(y_scale)
    # room for the ticks (cut to LABEL_MAX_CHARS) between the panels / on the left
    longest = max((min(len(it.tick or it.label or ""), LABEL_MAX_CHARS) for it in items), default=0)
    fig = make_subplots(rows=1, cols=2 if has_profile else 1, column_widths=[0.3, 0.7] if has_profile else [1.0],
                        horizontal_spacing=min(0.25, max(0.09, 0.0065 * longest + 0.03)))  # fmt: skip
    pcol = 2 if has_profile else 1
    traces = [it.trace for it in items]
    wl0 = traces[0].wavelength if traces else None
    rng = axis_range(window, axis, wl0)
    # one scale for every pattern: the tallest visible pattern fills 85 % of a row
    rows: list[tuple[np.ndarray, np.ndarray, float]] = []
    spans: list[float] = []
    for tr in traces:
        tt, y = _visible_slice(np.asarray(tr.two_theta), np.asarray(tr.y), window)
        vis = window_mask(tt, window) if window is not None else np.ones(tt.shape, dtype=bool)
        v = y[vis] if vis.any() else y
        floor_level = float(np.percentile(v, 5)) if v.size else 0.0
        rows.append((tt, y, floor_level))
        spans.append((float(np.percentile(v, 99.5)) if v.size else 0.0) - floor_level)
    tallest = max((s for s in spans if s > 0), default=1.0)
    scale = 0.85 / tallest
    # 1123f: the frame of ×1: its top is fixed before the factor, and every pattern is cut at it
    ones = [k + float(np.max((y - f) * scale)) for k, (_tt, y, f) in enumerate(rows) if np.asarray(y).size]
    frame_top = max(len(items) - 0.05, (max(ones) + 0.05) if ones else 0.0)
    ticktext: list[str] = []
    lows: list[float] = []
    highs: list[float] = []
    for k, (it, (tt, y, floor_level)) in enumerate(zip(items, rows, strict=True)):
        color = it.trace.color or get_dataset_color(k)
        ceiling = k + 1.0 if (clip_next and k < len(items) - 1) else None
        ceiling = frame_top if ceiling is None else min(ceiling, frame_top)  # 1123f: nothing above the frame of ×1
        drawn = ss.stacked((y - floor_level) * scale, 0.0, k_scale, float(k), ceiling)
        if drawn.size:
            lows.append(float(drawn.min()))
            highs.append(float(drawn.max()))
        xd, yd = decimate(_x(tt, axis, it.trace.wavelength), drawn, max_points)
        pot = f" · E = {it.potential:.3f} V" if it.potential is not None else " · no potential"
        full = it.tick or it.label or str(k + 1)
        head = f"{html_escape(full)} · " if it.tick else ""  # the full tick text (the tick may be cut with "…")
        fig.add_trace(go.Scatter(x=xd, y=yd, mode="lines", name=it.trace.label, showlegend=False, line={"color": color, "width": 1.3},
                                 hovertemplate="%{x:.4f}<extra>" + head + it.trace.label + pot + "</extra>"), row=1, col=pcol)  # fmt: skip
        ticktext.append(tick_label(full, it.amber))
        if side_labels:
            fig.add_annotation(xref="paper", yref="y2" if has_profile else "y", x=1.005, y=k + 0.2, text=_short(it.trace.label, 28),
                               showarrow=False, xanchor="left", yanchor="middle",
                               font={"size": 11, "color": AMBER_TEXT if it.amber else color}, name="kabal-soc-label")  # fmt: skip
        draw_peak_marks(fig, it.trace, axis, window, lambda val, k=k, f=floor_level, c=ceiling: min(k + k_scale * (val - f) * scale, c),
                        0.09, row=1, col=pcol, legend=True, y_max=frame_top)  # fmt: skip
    floor = min(-0.3, (min(lows) - 0.12) if lows else -0.3)  # 1123c: the bottom pattern never sits on the axis
    yref = "y2" if has_profile else "y"
    row_h, stick_h = 0.55 * disp.panel_factor, 0.45 * disp.panel_factor  # 1123i: Panel height
    for k, (st, color) in enumerate(sticks or []):
        base = floor - (k + 1) * row_h
        _add_stick_band(fig, st, color, axis, base, stick_h, window=None, col=pcol, disp=disp)
        ref_label(fig, st.name, color, base + stick_h, "x2" if has_profile else "x", yref)
    floor -= len(sticks or []) * row_h
    add_guide_lines(fig, sticks, axis, disp, "x2" if has_profile else "x", f"{yref} domain")
    for k, (name, btt, by, bwl, color, *more) in enumerate(bands or []):
        base = floor - (k + 1) * row_h
        fig.add_trace(profile_trace(name, btt, by, bwl, color, axis, window, base, stick_h, disp, _band_file(more), max_points),
                      row=1, col=pcol)  # fmt: skip
        ref_label(fig, name, color, base + stick_h, "x2" if has_profile else "x", yref)
    floor -= len(bands or []) * row_h
    if profile is not None:
        fig.add_trace(go.Scatter(x=profile.capacity, y=profile.voltage, mode="lines", name=profile.label, showlegend=False,
                                 line={"color": "#1f3a5f", "width": 1.6}, hovertemplate="%{x:.4g}<br>%{y:.4f} V<extra>" + profile.label + "</extra>"),
                      row=1, col=1)  # fmt: skip
        mx, my, mtext, mcolor, msym = [], [], [], [], []
        for k, it in enumerate(items):
            if it.potential is None:
                continue
            q, v, inside = marker_on_profile(profile, it.potential)
            mx.append(q)
            my.append(v)
            mtext.append(it.label or str(k + 1))
            mcolor.append(it.trace.color or get_dataset_color(k))
            msym.append("circle" if inside else "x")
        if mx:
            fig.add_trace(go.Scatter(x=mx, y=my, mode="markers+text", name="scan potentials", showlegend=False, text=mtext,
                                     textposition="middle right", textfont={"size": 10},
                                     marker={"size": 9, "color": mcolor, "line": {"color": "#111827", "width": 1.2}, "symbol": msym},
                                     hovertemplate="%{text}<br>%{y:.3f} V<extra>potential of the scan</extra>"), row=1, col=1)  # fmt: skip
        fig.update_xaxes(title_text=profile.x_title, row=1, col=1)
        fig.update_yaxes(title_text=axis_title("Voltage (V)", potential_label), row=1, col=1)
    apply_plotly_publication_theme(fig, show_grid)
    fig.update_yaxes(tickmode="array", tickvals=list(range(len(items))), ticktext=ticktext, range=[floor - 0.1, frame_top],
                     title_text=order_title, row=1, col=pcol)  # fmt: skip
    if show_scale:  # 1123i: the factor only when asked for
        add_scale_note(fig, k_scale, "yaxis2" if has_profile else "yaxis")
    fig.update_xaxes(title_text=AXIS_LABELS[axis], row=1, col=pcol)
    if rng is not None:
        fig.update_xaxes(range=rng, row=1, col=pcol)
    elif axis == "d":
        fig.update_xaxes(autorange="reversed", row=1, col=pcol)
    left = 70 if has_profile else int(min(260, max(70, 7 * longest + 40)))
    right = 200 if side_labels else 40  # 1123e: the lane names are inside the frame
    fig.update_layout(uirevision=f"{UIREVISION}-soc-ord-{axis}-{rng}-k{k_scale:g}{'c' if clip_next else ''}", showlegend=False, margin={"l": left, "r": right, "t": 30, "b": 55})
    return show_identify_legend(fig)  # 1123d: one legend entry per phase symbol


def data_y_range(
    values: list[float] | np.ndarray, pad_fraction: float = 0.06, min_pad: float = 0.05
) -> list[float] | None:
    """The y range that follows the DATA: min..max of ``values`` plus a small pad (never the cycling window of the experiment)."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return None
    lo, hi = float(v.min()), float(v.max())
    pad = max(pad_fraction * (hi - lo), min_pad)
    return [lo - pad, hi + pad]


def build_potential_heatmap_figure(
    grid: np.ndarray,
    matrix: np.ndarray,
    potentials: list[float],
    window: tuple[float, float] | list[float] | None = None,
    color_scale: str = "sqrt",
    note: str = "",
    show_grid: bool = False,
    flagged: list[bool] | None = None,
    potential_label: str = "",
    clip_pct: float = 99.0,
    mode: str = "intensity",
    fit_range: tuple[float, float] | list[float] | None = None,
    noise: float | None = None,
    reference_label: str = "",
    column_norm: bool = False,
    noise_k: float = 3.0,
    axis: str = "2theta",
    saturate_pct: float = 100.0,
    colour_mode: str = "single",
    split_pct: float = 20.0,
    row_labels: list[str] | None = None,
    row_amber: list[bool] | None = None,
    y_title: str | None = None,
) -> go.Figure:
    """Heatmap of normalised patterns (rows) against the potential of each scan (vertical axis, rows sorted by potential).

    2026-11-19: ``saturate_pct`` < 100 puts the top of the colour scale at that percentage of the maximum relative intensity shown
    (brighter values take the top colour; the bar is marked "≥ x %"). ``colour_mode = "two_scale"``: ``split_pct`` % of the maximum
    splits the colour bar into two maps (Viridis below, a red ramp above), each with its own gradient; the split is marked on the bar.
    Neither applies to the difference mode.

    ``axis`` (2026-11-18): ``2theta`` (``grid`` in degrees), ``Q`` (``grid`` in Å⁻¹) or ``d`` (``grid`` is Q; the columns are drawn at
    d = 2π / Q, in increasing d). d is not linear in Q: the columns widen towards large d, and the hover says so. ``window`` and
    ``fit_range`` are in the units of ``axis``.

    ``note`` (what the rows were normalised to) is always drawn above the plot: the intensities are relative. ``flagged`` marks the
    scans whose potential was interpolated from the cycling data (open markers at the left edge).

    Colour limits (2026-11-17): the ``100 − clip_pct`` / ``clip_pct`` percentiles of the values in the 2θ range shown (``fit_range``,
    the zoom; else ``window``), so weak peaks keep their contrast. ``mode = "difference"``: ``matrix`` holds each row minus the
    reference scan; a diverging map centred at 0 (red grows, blue shrinks), always linear.

    ``noise`` is the noise level σ of the rows. On the √ and log scales every value below ``noise_k · σ`` is a gap drawn black, so
    the noise is not amplified. ``column_norm``: every 2θ column is divided by its own maximum over the scans (0–1, linear), and a
    column whose maximum is below ``noise_k · σ`` is black.
    """
    from kabal.core.xrd.heatmap import colour_limits, colour_range, column_normalise, noise_gate, two_scale_colorscale

    diff = mode == "difference"
    if axis == "d":  # the columns are uniform in Q: draw them at d = 2π / Q, increasing
        grid = (2.0 * np.pi / np.asarray(grid, dtype=float))[::-1]
        matrix = np.asarray(matrix, dtype=float)[:, ::-1]
    order = np.argsort(np.asarray(potentials, dtype=float), kind="stable")
    pots = np.asarray(potentials, dtype=float)[order]
    raw = np.nan_to_num(np.asarray(matrix, dtype=float)[order])
    gated = False
    fixed01 = False
    if diff:
        z, ztitle = raw, "Δ relative intensity" + (f" (vs {reference_label})" if reference_label else "")
    elif column_norm:
        z, _masked = column_normalise(raw, noise, noise_k)
        ztitle, fixed01, gated = "intensity ÷ column maximum", True, True
    else:
        if color_scale in ("sqrt", "log") and noise:
            raw, gated = noise_gate(raw, noise, noise_k), True
        z, ztitle = _transform(raw, color_scale)
        ztitle = ztitle.replace("intensity", "relative intensity")
    m = window_mask(grid, window) if window is not None else np.ones(grid.shape, dtype=bool)
    vis = window_mask(grid, fit_range) & m if fit_range is not None else m
    lim = (0.0, 1.0) if fixed01 else colour_limits(z[:, vis] if vis.any() else z[:, m], clip_pct, symmetric=diff)
    crange = None
    colorscale: Any = DIVERGING if diff else "Viridis"
    if not diff and lim is not None:  # 2026-11-19: manual saturation and the two-scale colour bar
        src = (column_normalise(raw, noise, noise_k)[0] if column_norm else raw)
        shown = src[:, vis] if vis.any() else src[:, m]
        top = float(np.nanmax(shown)) if np.isfinite(shown).any() else float("nan")
        scale_used = "linear" if column_norm else color_scale
        crange = colour_range(lim, top, scale_used, saturate_pct, colour_mode, split_pct)
        if crange is not None:
            lim = (crange.zmin, crange.zmax)
            if crange.split_fraction is not None:
                colorscale = two_scale_colorscale(crange.split_fraction, VIRIDIS_STOPS, HIGH_STOPS)
    hm: dict = {
        "x": grid[m], "y": pots, "z": z[:, m], "colorscale": colorscale, "zsmooth": False,
        "colorbar": {"title": {"text": ztitle, "side": "right"}, "len": 0.9, "x": 1.02, "thickness": 12},
        "hovertemplate": {
            "2theta": "2θ %{x:.3f}°<br>%{y:.3f} V<br>%{z:.3g}<extra></extra>",
            "Q": "Q %{x:.4f} Å⁻¹<br>%{y:.3f} V<br>%{z:.3g}<extra></extra>",
            "d": "d %{x:.4f} Å (d is non-linear: the columns are uniform in Q)<br>%{y:.3f} V<br>%{z:.3g}<extra></extra>",
        }.get(axis, "%{x}<br>%{y:.3f} V<br>%{z:.3g}<extra></extra>"),
    }  # fmt: skip
    if lim is not None:
        hm.update(zmin=lim[0], zmax=lim[1])
    if diff:
        hm["zmid"] = 0.0
    fig = go.Figure(go.Heatmap(**hm))
    fig.add_trace(go.Scatter(x=[float(grid[m][0])] * len(pots) if m.any() else [], y=pots, mode="markers", showlegend=False, name="scan potentials",
                             marker={"size": 7, "color": ["#ffffff" if (flagged and flagged[int(i)]) else "#dc2626" for i in order],
                                     "line": {"color": "#dc2626", "width": 1.4}, "symbol": "triangle-right"},
                             hovertemplate="%{y:.3f} V<extra>scan</extra>"))  # fmt: skip
    apply_plotly_publication_theme(fig, show_grid)
    fig.update_xaxes(title_text=AXIS_LABELS.get(axis, AXIS_LABELS["2theta"]))
    if row_labels:  # 2026-11-19: rows in path / acquisition order at 0, 1, 2 ... (``potentials`` are those positions), labelled ticks
        labels_sorted = [row_labels[int(i)] for i in order]
        amber_sorted = [bool(row_amber[int(i)]) if row_amber else False for i in order]
        ticktext = [tick_label(t, a) for t, a in zip(labels_sorted, amber_sorted, strict=True)]  # cut with "…", typeset
        fig.update_yaxes(title_text=y_title or "Scan", tickmode="array", tickvals=list(pots), ticktext=ticktext,
                         range=[float(min(pots)) - 0.5, float(max(pots)) + 0.5])  # fmt: skip
        # the row markers at the left edge carry the full label on hover
        fig.update_traces(hovertext=[html_escape(t) for t in labels_sorted], hovertemplate="%{hovertext}<extra>scan</extra>",
                          selector={"name": "scan potentials"})  # fmt: skip
        fig.update_traces(hovertemplate=hm["hovertemplate"].replace("%{y:.3f} V", "row %{y:.0f}"), selector={"type": "heatmap"})
    else:
        fig.update_yaxes(title_text=axis_title("Potential (V)", potential_label), range=data_y_range(pots))
    if note:
        fig.add_annotation(
            xref="paper",
            yref="paper",
            x=0.0,
            y=1.07,
            text=note,
            showarrow=False,
            xanchor="left",
            font={"size": 11, "color": "#9a3412"},
        )
    fig.update_layout(uirevision=f"{UIREVISION}-hm", margin={"l": tick_margin(row_labels) + 10 if row_labels else 70, "r": 110, "t": 50, "b": 55})
    if crange is not None:
        _mark_colour_bar(fig, crange, saturate_pct, split_pct)
    if gated:
        fig.update_layout(plot_bgcolor="#000000")  # the gated values are gaps: black
    return fig


def build_window_track_figure(
    xs: list[float],
    x_title: str,
    series: list[tuple[str, list[Any]]],
    area_title: str,
    show_grid: bool = False,
    x_ticks: list[str] | None = None,
    axis: str = "2theta",
) -> go.Figure:
    """Peak-window tracking (2026-11-17): three stacked panels sharing the horizontal axis: the baseline-corrected area, the centre and
    the FWHM of every named window, with ±1σ error bars. ``series`` = ``[(window name, [WindowMetrics per x])]``; a missing value
    (no fit, no potential) is a gap. ``axis`` (2026-11-18) names the unit of the centre and the FWHM, already converted by the caller."""
    from plotly.subplots import make_subplots

    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.05, row_heights=[0.4, 0.3, 0.3])

    def val(v: float | None) -> float:
        return float(v) if v is not None and np.isfinite(v) else np.nan

    for i, (name, mets) in enumerate(series):
        color = get_dataset_color(i)
        for row, getter, err in (
            (1, lambda m: m.area, lambda m: m.area_err),
            (2, lambda m: m.centre, lambda m: m.centre_err),
            (3, lambda m: m.fwhm, lambda m: m.fwhm_err),
        ):
            ys = [val(getter(m)) for m in mets]
            es = [val(err(m)) if err(m) is not None else 0.0 for m in mets]
            fig.add_trace(
                go.Scatter(
                    x=xs, y=ys, mode="lines+markers", name=name, legendgroup=name, showlegend=row == 1,
                    line={"color": color, "width": 1.6}, marker={"size": 7, "color": color},
                    error_y={"type": "data", "array": es, "visible": True, "thickness": 1.2, "width": 4},
                    hovertemplate="%{x}<br>%{y:.4g}<extra>" + name + "</extra>",
                ),
                row=row, col=1,
            )  # fmt: skip
    apply_plotly_publication_theme(fig, show_grid)
    fig.update_yaxes(title_text=area_title, row=1, col=1, rangemode="tozero")
    unit = {"2theta": "° 2θ", "Q": "Å⁻¹ (Q)", "d": "Å (d)"}.get(axis, "° 2θ")
    fig.update_yaxes(title_text=f"Centre ({unit})", row=2, col=1)
    fig.update_yaxes(title_text=f"FWHM ({unit})", row=3, col=1, rangemode="tozero")
    fig.update_xaxes(title_text=x_title, row=3, col=1)
    if x_ticks is not None:
        fig.update_xaxes(tickmode="array", tickvals=list(range(len(x_ticks))), ticktext=x_ticks, row=3, col=1)
    fig.update_layout(
        legend={"orientation": "h", "x": 0, "y": 1.02, "yanchor": "bottom", "font": {"size": 11}},
        margin={"l": 80, "r": 20, "t": 50, "b": 60}, uirevision=f"{UIREVISION}-wtrack",
    )  # fmt: skip
    return fig
