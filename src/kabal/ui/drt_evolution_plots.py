"""Plotly figures of the DRT evolution views (Phase 9b.2): Cascade, Heatmap and Peak tracking.

Same "Clean laboratory" styling as the other DRT plots. tau = 1/(2 pi f_c) everywhere. A *group* is one
experiment (the Experiment view has one, Compare has one per compared experiment). Design:
``docs/phase_9b2_design.md``.
"""

from __future__ import annotations

import math
from itertools import pairwise
from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from kabal.core.analysis.drt_display import (
    CurveLimits,
    cascade_offset,
    clipped_note,
    heatmap_color_limit,
    log10_window,
    robust_peak_gamma,
    scale_z,
)
from kabal.core.analysis.drt_tracking import (
    DIRECTIONS,
    FADE_ROBUST_SHARE,
    EvoGroup,
    GroupTracks,
    SeriesSpectrum,
    Track,
    TrackName,
    display_name,
    heatmap_grid,
)
from kabal.ui.eis_analysis_plots import _axis, _fc_ticks, _title
from kabal.ui.plot_style import (
    OKABE_ITO_PALETTE,
    PLOT_FONT_FAMILY,
    SCREEN_AXIS_FONT_PX,
    SCREEN_LINE_WIDTH,
    SCREEN_TICK_FONT_PX,
)

_LOG_2PI = math.log10(2.0 * math.pi)
KIND_COLORS = {
    "discharge": OKABE_ITO_PALETTE[0],
    "charge": OKABE_ITO_PALETTE[1],
    "before": "#6b7280",
    "other": "#6b7280",
}
X_MODES = ("Cycle", "E_dc", "Time")
HEATMAP_NOTE = "Each column is one measured spectrum; nothing is interpolated between spectra."
ORDINAL_NOTE = " Column spacing is by order, not by value."
FADED_OPACITY = 0.3


def message_figure(text: str) -> go.Figure:
    """Empty figure with one centred message (a view that cannot be drawn says why)."""
    fig = go.Figure()
    fig.update_layout(
        template="simple_white", xaxis={"visible": False}, yaxis={"visible": False},
        paper_bgcolor="#ffffff", plot_bgcolor="#ffffff", margin={"l": 20, "r": 20, "t": 20, "b": 20},
        annotations=[{"text": text, "showarrow": False, "font": {"family": PLOT_FONT_FAMILY, "size": 15, "color": "#5b5e64"}}],
    )  # fmt: skip
    return fig


def _blend(hex_color: str, white: float) -> str:
    """Mix a colour with white (``white`` 0 = the colour, 1 = white)."""
    c = hex_color.lstrip("#")
    r, g, b = (int(c[i : i + 2], 16) for i in (0, 2, 4))
    mix = lambda v: round(v + (255 - v) * white)
    return f"#{mix(r):02x}{mix(g):02x}{mix(b):02x}"


def x_value(s: SeriesSpectrum, mode: str) -> float | None:
    """Value of a spectrum on the x axis of the evolution views (cycle, E_dc in V, time in hours)."""
    if mode == "E_dc":
        return s.e_dc_V
    if mode == "Time":
        return s.time_s / 3600.0
    return float(s.cycle)


def x_title(mode: str) -> str:
    return {"Cycle": "Cycle", "E_dc": "E<sub>dc</sub> (V)", "Time": "Time (h)"}.get(mode, "Cycle")


def _layout(fig: go.Figure, uirevision: Any, margin: dict[str, int] | None = None) -> None:
    fig.update_layout(
        template="simple_white", plot_bgcolor="#ffffff", paper_bgcolor="#ffffff",
        font={"family": PLOT_FONT_FAMILY, "color": "#000000"}, autosize=True,
        margin=margin or {"l": 65, "r": 25, "t": 40, "b": 55},
    )  # fmt: skip
    if uirevision is not None:
        fig.update_layout(uirevision=uirevision)


def _axis_fixed(show_grid: bool, **extra: Any) -> dict[str, Any]:
    """Axis style with explicit margins: Cascade and Heatmap fix their margins, so no automargin."""
    return _axis(show_grid, **{"automargin": False, **extra})


def _x_title_annotation(fig: go.Figure, subplot: int, text: str) -> None:
    """x-axis title as an annotation under the plot domain of subplot number ``subplot`` (1-based).

    Plotly placed the title of a bottom axis from a stale size when the plot card was resized after the first draw
    (it ended up in the middle of the plot); an annotation anchored to the paper bottom cannot go stale.
    """
    ref = f"x{subplot if subplot > 1 else ''} domain"
    fig.add_annotation(
        text=text, x=0.5, y=0, xref=ref, yref="paper", xanchor="center", yanchor="top", yshift=-34, showarrow=False,
        font={"family": PLOT_FONT_FAMILY, "size": SCREEN_AXIS_FONT_PX, "color": "#000000"},
    )  # fmt: skip


def _nice(x: float) -> float:
    """Round ``x`` down to 1, 2 or 5 times a power of ten."""
    if x <= 0:
        return 1.0
    e = math.floor(math.log10(x))
    for m in (5.0, 2.0, 1.0):
        if m * 10.0**e <= x:
            return m * 10.0**e
    return 10.0**e


# ---------------------------------------------------------------------------------------------------- cascade


def _limits(s: SeriesSpectrum) -> CurveLimits:
    return CurveLimits(s.f_min_hz, s.f_max_hz)


def cascade_step(
    groups: list[EvoGroup],
    offset: float | None,
    normalize: bool = False,
    tau_min: float | None = None,
    tau_max: float | None = None,
) -> float:
    """Vertical offset between curves: the user's value, else 0.6 x the largest curve maximum.

    The automatic value ignores the near-measurement-limit ends of the curves (a spike there would inflate it) and
    is 0.6 when every curve is normalised to its own maximum.
    """
    if offset is not None and offset > 0:
        return float(offset)
    curves = [(s.tau, s.gamma, _limits(s)) for g in groups for s in g.spectra if s.gamma is not None]
    return cascade_offset(curves, normalize, tau_min, tau_max)


def build_cascade_figure(
    groups: list[EvoGroup],
    offset: float | None = None,
    show_peaks: bool = True,
    show_grid: bool = False,
    uirevision: Any = None,
    normalize: bool = False,
    tau_min: float | None = None,
    tau_max: float | None = None,
    plot_width_px: float | None = None,
) -> go.Figure:
    """Stacked DRT curves, earliest at the bottom, one panel per group.

    Curve labels stand right of the plot area in the colour of their curve (never over a curve). ``normalize`` divides
    each curve by its own maximum (near-limit ends left out); ``tau_min`` / ``tau_max`` crop the shown tau range.
    """
    groups = [g for g in groups if any(s.tau is not None for s in g.spectra)]
    if not groups:
        return message_figure("Compute the DRT to draw the cascade.")
    n_cols = len(groups)
    step = cascade_step(groups, offset, normalize, tau_min, tau_max)

    # the labels stand right of each panel: room for the longest one (~6.5 px per character), in the gap between panels
    # and in the right margin. ``plot_width_px`` is the measured width of the plot domain (all panels and gaps);
    # without a measurement the figure is assumed to be about 800 px wide
    # several panels: the label is the cycling position only (the E_dc suffix stays in the hover), so the gaps stay narrow
    def _short(label: str) -> str:
        return label.split(" · ")[0] if n_cols > 1 else label

    label_px = int(6.5 * max((len(_short(s.label)) for g in groups for s in g.spectra), default=10)) + 14
    r_margin = max(150, label_px + 20)
    avail = max(150.0, plot_width_px) if plot_width_px else max(300.0, 800.0 - 25 - r_margin)
    spacing = min(0.34, (label_px + 14) / avail) if n_cols > 1 else 0.0
    fig = make_subplots(rows=1, cols=n_cols, shared_yaxes=False, horizontal_spacing=spacing,
                        subplot_titles=[g.name for g in groups] if n_cols > 1 else None)  # fmt: skip
    all_tau = [float(v) for g in groups for s in g.spectra if s.tau is not None for v in (np.min(s.tau), np.max(s.tau))]
    lo, hi = log10_window(all_tau, tau_min, tau_max)
    pad = 0.02 * max(hi - lo, 1e-9)
    x_range = [lo - pad, hi + pad]
    y_top = 1.0
    for c, g in enumerate(groups, start=1):
        spectra = sorted((s for s in g.spectra if s.tau is not None), key=lambda s: s.time_s)
        n = len(spectra)
        for k, s in enumerate(spectra):
            base = k * step
            tau = np.asarray(s.tau, dtype=float)
            gam_raw = np.asarray(s.gamma, dtype=float)
            robust = robust_peak_gamma(tau, gam_raw, s.f_min_hz, s.f_max_hz, tau_min, tau_max)
            gam = gam_raw / robust if normalize and robust > 0 else gam_raw
            robust_top = 1.0 if normalize else robust
            hue = g.color or KIND_COLORS.get(s.kind, KIND_COLORS["other"])
            color = hue if s.kind == "before" else _blend(hue, 0.55 * (1.0 - (k / (n - 1) if n > 1 else 1.0)))
            if s.kind == "before":
                color = KIND_COLORS["before"]
            y_top = max(y_top, base + robust_top)  # a spike at a measurement limit does not set the axis
            fig.add_trace(
                go.Scatter(x=[tau.min(), tau.max()], y=[base, base], mode="lines", hoverinfo="skip", showlegend=False,
                           line={"color": "#d1d5db", "width": 0.8, "dash": "dot"}),
                row=1, col=c,
            )  # fmt: skip
            fc_txt = [f"{1.0 / (2.0 * math.pi * t):.3g}" for t in tau]
            fig.add_trace(
                go.Scatter(
                    x=tau, y=gam + base, mode="lines", name=s.label, showlegend=False,
                    line={"color": color, "width": SCREEN_LINE_WIDTH, "dash": "dash" if (g.color and s.kind == "charge") else "solid"},
                    customdata=np.column_stack([gam_raw, fc_txt]),
                    hovertemplate=(f"<b>{s.label}</b><br>τ: %{{x:.3g}} s<br>f<sub>c</sub>: %{{customdata[1]}} Hz"
                                   "<br>γ: %{customdata[0]:.3g} Ω<extra></extra>"),
                ),
                row=1, col=c,
            )  # fmt: skip
            if show_peaks:
                for p in s.peaks:
                    if not p.robust:
                        continue
                    y_p = float(np.interp(math.log10(p.tau_s), np.log10(tau), gam)) + base
                    fig.add_trace(
                        go.Scatter(x=[p.tau_s], y=[y_p], mode="markers", showlegend=False,
                                   marker={"size": 7, "color": color, "symbol": "diamond-open" if p.near_limit else "diamond"},
                                   hovertemplate=f"<b>{s.label}</b><br>τ = {p.tau_s:.3g} s<br>R = {p.r_peak_Ohm:.3g} Ω<extra></extra>"),
                        row=1, col=c,
                    )  # fmt: skip
            # label right of the plot area (outside the data), same colour as its curve, at the curve's baseline
            fig.add_annotation(
                x=1.0, xref=f"x{c if c > 1 else ''} domain", xanchor="left", xshift=8,
                y=base, yref=f"y{c if c > 1 else ''}", yanchor="bottom", yshift=1,
                text=_short(s.label), showarrow=False, align="left",
                font={"family": PLOT_FONT_FAMILY, "size": SCREEN_TICK_FONT_PX, "color": color},
            )  # fmt: skip
    y_top = y_top * 1.08
    bar = _nice(0.5 * step)
    bar_text = "0.5" if normalize else f"{bar:g} Ω"
    if normalize:
        bar = 0.5 * step
    for c in range(1, n_cols + 1):
        xs = 10 ** (x_range[0] + 0.03 * (x_range[1] - x_range[0]))
        fig.add_trace(
            go.Scatter(x=[xs, xs], y=[0, bar], mode="lines+text", showlegend=False, hoverinfo="skip",
                       line={"color": "#000000", "width": 2}, text=["", bar_text], textposition="middle right",
                       textfont={"family": PLOT_FONT_FAMILY, "size": SCREEN_TICK_FONT_PX}),
            row=1, col=c,
        )  # fmt: skip
    # no auto-expanding margins: in the two-panel layout Plotly pushed the bottom margin to ~300 px and squeezed the plots
    _layout(fig, uirevision, {"l": 25, "r": r_margin, "t": 90 if n_cols == 1 else 120, "b": 55, "autoexpand": False})
    fig.update_layout(
        meta={
            "offset": step,
            "normalized": normalize,
            "tau_window": [tau_min, tau_max],
            "label_px": label_px,
            "plot_width_px": avail,
            "measured_width": bool(plot_width_px),
            "spacing": spacing,
        }
    )
    for a in fig.layout.annotations:
        if n_cols > 1 and a.text in {g.name for g in groups}:
            a.yshift = 56  # the panel title sits above the f_c axis (ticks + title)
    fc_ticks = _fc_ticks(x_range)
    if n_cols > 1:
        fc_ticks = fc_ticks[
            ::2
        ]  # narrow panels: every other tick, horizontal labels (rotated ones collided with the panel title)
    for c in range(1, n_cols + 1):
        fig.update_xaxes(**_axis_fixed(show_grid, type="log", range=x_range, mirror=False), row=1, col=c)
        _x_title_annotation(fig, c, "τ (s)")
        fig.update_yaxes(**_axis_fixed(False, range=[-0.04 * y_top, y_top], showticklabels=False, ticks="",
                                 title=_title("γ / γ<sub>max</sub>, offset by spectrum" if normalize else "γ (Ω), offset by spectrum") if c == 1 else None), row=1, col=c)  # fmt: skip
        ref = f"x{c if c > 1 else ''}"
        # an axis without a trace is dropped by Plotly: attach an invisible one to the f_c axis
        fig.add_trace(
            go.Scatter(x=[10 ** x_range[0], 10 ** x_range[1]], y=[None, None], xaxis=f"x{n_cols + c}", yaxis=f"y{c if c > 1 else ''}",
                       showlegend=False, hoverinfo="skip", mode="markers")
        )  # fmt: skip
        fig.update_layout({
            f"xaxis{n_cols + c}": {
                **_axis_fixed(False, type="log", range=x_range, mirror=False, title={**_title("f<sub>c</sub> (Hz)"), "standoff": 6}),
                "automargin": False, "anchor": f"y{c if c > 1 else ''}",
                "overlaying": ref, "matches": ref, "side": "top", "showgrid": False, "tickmode": "array", "tickangle": 0,
                "tickvals": [t for t, _ in fc_ticks], "ticktext": [lbl for _, lbl in fc_ticks],
            }
        })  # fmt: skip
    fig.update_layout(showlegend=False)
    return fig


# ---------------------------------------------------------------------------------------------------- heatmap


def heatmap_x(
    spectra: list[SeriesSpectrum], mode: str, true_spacing: bool
) -> tuple[list[SeriesSpectrum], list[float], list[str]]:
    """Order, x positions and tick labels of the columns of one panel.

    Ordinal (default): positions 0, 1, 2... in cycle order; the tick labels show the selected quantity.
    ``true_spacing``: positions are the real values of the quantity (spectra without a value are dropped).
    """
    ordered = sorted(spectra, key=lambda s: (s.cycle, s.time_s))
    if true_spacing:
        ordered = [s for s in ordered if x_value(s, mode) is not None]
        ordered.sort(key=lambda s: x_value(s, mode))
        xs = [float(x_value(s, mode)) for s in ordered]  # type: ignore[arg-type]
        return ordered, xs, [f"{v:.3g}" for v in xs]
    texts = []
    for s in ordered:
        v = x_value(s, mode)
        texts.append("n/a" if v is None else (f"{int(v)}" if mode == "Cycle" else f"{v:.3g}"))
        if s.kind == "before":
            texts[-1] = "Before"
    return ordered, [float(i) for i in range(len(ordered))], texts


def x_values_not_unique(spectra: list[SeriesSpectrum], mode: str) -> bool:
    """True when two columns of a panel would sit at the same x (e.g. identical E_dc): true spacing cannot draw them."""
    xs = [x_value(s, mode) for s in spectra]
    xs = [round(float(v), 9) for v in xs if v is not None]
    return len(set(xs)) < len(xs)


def build_heatmap_figure(
    groups: list[EvoGroup],
    x_mode: str = "Cycle",
    true_spacing: bool = False,
    color_scale: str = "sqrt",
    normalize: bool = False,
    tau_min: float | None = None,
    tau_max: float | None = None,
    show_peaks: bool = False,
    include_before: bool = True,
    show_grid: bool = False,
    uirevision: Any = None,
    collect: list[dict[str, Any]] | None = None,
    plot_width_px: float | None = None,
) -> go.Figure:
    """gamma(log10 tau) per spectrum column; discharge over charge, one column of panels per group.

    Colour = gamma (Ohm) on ONE scale for all panels (and all experiments). Its upper end is the robust limit: the
    99th percentile of gamma outside the near-measurement-limit bands; larger values saturate and the figure says so
    (``▲ clipped above X Ω``). ``normalize`` divides each spectrum by its own robust maximum. Columns are drawn as
    rectangles, nothing is interpolated between spectra; a spectrum's cells outside its own tau range are blank.
    """
    panels: list[tuple[int, str, list[SeriesSpectrum]]] = []
    curves: list[tuple[np.ndarray, np.ndarray]] = []
    for c, g in enumerate(groups, start=1):
        before = [s for s in g.spectra if s.kind == "before" and s.tau is not None] if include_before else []
        for d in DIRECTIONS:
            sel = before + [s for s in g.spectra if s.kind == d and s.tau is not None]
            panels.append((c, d, sel))
    if not any(p[2] for p in panels):
        return message_figure("Compute the DRT to draw the heatmap.")
    for _c, _d, sel in panels:
        for s in sel:
            curves.append((s.tau, s.gamma))  # type: ignore[arg-type]
    grid, _ = heatmap_grid(curves)
    lo, hi = log10_window(10.0**grid, tau_min, tau_max)
    every = [s for _c, _d, sel in panels for s in sel]
    limit = heatmap_color_limit([(x.tau, x.gamma, _limits(x)) for x in every], normalize, tau_min, tau_max)  # type: ignore[arg-type]
    unit = "" if normalize else "Ω"
    clipped_total = 0
    n_cols = len(groups)
    specs = [[{"secondary_y": True} for _ in range(n_cols)] for _ in range(2)]
    # room for the f_c labels of one panel next to the tau labels of the next (~95 px); measured plot width if known
    avail = max(150.0, plot_width_px) if plot_width_px else 800.0 - 65 - 150
    spacing = min(0.3, 95.0 / avail) if n_cols > 1 else 0.0
    titles = [f"{(g.name + ' · ') if n_cols > 1 else ''}{d}" for d in DIRECTIONS for g in groups]
    fig = make_subplots(rows=2, cols=n_cols, specs=specs, subplot_titles=titles, shared_yaxes=False,
                        vertical_spacing=0.14, horizontal_spacing=spacing)  # fmt: skip

    first = True
    fallback: list[str] = []  # panels drawn by order because their x values are not unique
    for c, d, sel in panels:
        row = DIRECTIONS.index(d) + 1
        panel_true = true_spacing and not x_values_not_unique(sel, x_mode)
        if true_spacing and not panel_true:
            fallback.append(f"{d}")
        ordered, xs, texts = heatmap_x(sel, x_mode, panel_true)
        if not ordered:
            continue
        cols = []
        for sp in ordered:
            g_arr = np.asarray(sp.gamma, dtype=float)
            if normalize:
                peak = robust_peak_gamma(sp.tau, g_arr, sp.f_min_hz, sp.f_max_hz, tau_min, tau_max)  # type: ignore[arg-type]
                g_arr = g_arr / peak if peak > 0 else g_arr
            cols.append((sp.tau, g_arr))
        _, z = heatmap_grid(cols, grid=grid)  # type: ignore[misc]
        scaled = scale_z(z, limit, color_scale)
        if (
            collect is not None
        ):  # the data behind the panel (raw gamma in Ohm, whatever the display scaling) for the CSV export
            raw = heatmap_grid([(sp.tau, sp.gamma) for sp in ordered], grid=grid)[1] if normalize else z  # type: ignore[misc]
            collect.append({"group": groups[c - 1], "direction": d, "spectra": ordered, "grid": grid, "z": raw})
        clipped_total += scaled.clipped_cells
        labels = np.array([[s.label for s in ordered]] * len(grid), dtype=object)
        colorbar: dict[str, Any] = {
            "title": {"text": "γ / γ<sub>max</sub>" if normalize else "γ (Ω)", "side": "right", "font": {"family": PLOT_FONT_FAMILY, "size": 12}},
            "thickness": 12, "len": 0.9, "xref": "container", "x": 1.0, "xanchor": "right",
            "tickmode": "array", "tickvals": scaled.tickvals, "ticktext": scaled.ticktext,
        }  # fmt: skip
        fig.add_trace(
            go.Heatmap(
                x=xs, y=grid, z=scaled.z, zmin=scaled.zmin, zmax=scaled.zmax, colorscale="Viridis", xgap=1, zsmooth=False,
                hoverongaps=False, customdata=labels,
                hovertemplate="<b>%{customdata}</b><br>log10 τ = %{y:.2f}<br>" + ("γ/γmax = %{text}" if normalize else "γ = %{text} Ω") + "<extra></extra>",
                text=np.char.mod("%.3g", z),
                showscale=first, colorbar=colorbar,
            ),
            row=row, col=c,
        )  # fmt: skip
        first = False
        if show_peaks:
            px, py = [], []
            for x, s in zip(xs, ordered, strict=True):
                for p in s.peaks:
                    if p.robust:
                        px.append(x)
                        py.append(math.log10(p.tau_s))
            if px:
                fig.add_trace(
                    go.Scatter(x=px, y=py, mode="markers", showlegend=False, hoverinfo="skip",
                               marker={"size": 5, "color": "#ffffff", "line": {"width": 1, "color": "#000000"}}),
                    row=row, col=c,
                )  # fmt: skip
        x_axis: dict[str, Any] = {"tickmode": "array", "tickvals": xs, "ticktext": texts}
        if not panel_true:
            x_axis["range"] = [min(xs) - 0.6, max(xs) + 0.6]
        fig.update_xaxes(**_axis_fixed(False, mirror=False, **x_axis), row=row, col=c)
        if row == 2:
            _x_title_annotation(fig, (row - 1) * n_cols + c, x_title(x_mode))
        # f_c axis on the right (secondary y): same range, f_c = 1/(2 pi tau)
        fc_lo, fc_hi = -hi - _LOG_2PI, -lo - _LOG_2PI
        ticks = [k for k in range(math.ceil(fc_lo), math.floor(fc_hi) + 1)]
        fig.add_trace(
            go.Scatter(x=[xs[0]], y=[hi], mode="markers", marker={"opacity": 0}, showlegend=False, hoverinfo="skip"),
            row=row, col=c, secondary_y=True,
        )  # fmt: skip
        fig.update_yaxes(
            **_axis_fixed(False, range=[fc_hi, fc_lo], tickmode="array", tickvals=ticks,
                    ticktext=[f"1e{k}" if abs(k) > 2 else f"{10.0**k:g}" for k in ticks], mirror=False,
                    title=_title("f<sub>c</sub> (Hz)") if c == n_cols else None),
            row=row, col=c, secondary_y=True,
        )  # fmt: skip
        fig.update_yaxes(
            **_axis_fixed(False, range=[lo, hi], title=_title("log<sub>10</sub> τ (s)") if c == 1 else None, mirror=False),
            row=row, col=c, secondary_y=False,
        )  # fmt: skip
    _layout(fig, uirevision, {"l": 65, "r": 150, "t": 40, "b": 55, "autoexpand": False})
    fig.update_annotations(font={"family": PLOT_FONT_FAMILY, "size": 13, "color": "#000000"})
    note = clipped_note(limit, unit) if clipped_total else ""
    if note:  # right-aligned to the figure edge (the right margin is fixed), above the colour bar
        fig.add_annotation(
            text=note, x=1.0, xref="paper", xanchor="right", xshift=148, y=1.0, yref="paper", yanchor="bottom", yshift=6,
            showarrow=False, font={"family": PLOT_FONT_FAMILY, "size": 12, "color": "#5b5e64"},
        )  # fmt: skip
    fig.update_layout(meta={"ordinal_fallback": fallback, "color_limit": limit, "clipped_cells": clipped_total,
                            "color_scale": color_scale, "normalized": normalize, "clip_note": note,
                            "tau_window": [tau_min, tau_max]})  # fmt: skip
    return fig


# ---------------------------------------------------------------------------------------------------- tracking


def _track_keys(gts: list[GroupTracks]) -> dict[str, int]:
    """Stable colour index per legend key (a stored name is one key across directions and experiments)."""
    keys: list[tuple[float, str]] = []
    seen: set[str] = set()
    for gt in gts:
        for d, (_series, tracks, assigned) in gt.by_direction.items():
            for t in tracks:
                key = display_name(t, assigned) if t.track_id in assigned else f"T{t.track_id} ({d})"
                if key not in seen:
                    seen.add(key)
                    keys.append((t.median_log10_tau, key))
    keys.sort()
    return {k: i for i, (_t, k) in enumerate(keys)}


def _legend_key(track: Track, assigned: dict[int, TrackName], direction: str) -> str:
    return display_name(track, assigned) if track.track_id in assigned else f"T{track.track_id} ({direction})"


def _segments(track: Track, xs: dict[int, float], ys: dict[int, float]) -> tuple[tuple[list, list], tuple[list, list]]:
    """Solid (adjacent spectra) and dashed (bridged gap) line segments of a track, ``None``-separated."""
    sx: list[float | None] = []
    sy: list[float | None] = []
    dx: list[float | None] = []
    dy: list[float | None] = []
    pos = [p for p in track.positions if p in xs]
    for a, b in pairwise(pos):
        tx, ty = (sx, sy) if b == a + 1 else (dx, dy)
        tx.extend([xs[a], xs[b], None])
        ty.extend([ys[a], ys[b], None])
    return (sx, sy), (dx, dy)


def build_tracking_figure(
    gts: list[GroupTracks],
    y_mode: str = "τ",
    x_mode: str = "Cycle",
    fade_share: float = FADE_ROBUST_SHARE,
    show_grid: bool = False,
    uirevision: Any = None,
) -> go.Figure:
    """tau (or f_c) and R_peak against cycle per track; discharge | charge columns, two rows per experiment."""
    if not gts or not any(tracks for gt in gts for (_s, tracks, _a) in gt.by_direction.values()):
        return message_figure("Peak tracking needs computed DRT of at least two spectra of one direction.")
    n_g = len(gts)
    titles = []
    for gt in gts:
        for _row in ("τ", "R"):
            for d in DIRECTIONS:
                titles.append(f"{(gt.group.name + ' · ') if n_g > 1 else ''}{d.capitalize()}" if _row == "τ" else "")
    fig = make_subplots(rows=2 * n_g, cols=2, subplot_titles=titles, shared_xaxes=False, vertical_spacing=0.12 / n_g,
                        horizontal_spacing=0.1)  # fmt: skip
    colour_idx = _track_keys(gts)
    legend_seen: set[str] = set()
    symbols = ["circle", "square", "triangle-up", "cross"]
    for gi, gt in enumerate(gts):
        for ci, d in enumerate(DIRECTIONS, start=1):
            series, tracks, assigned = gt.by_direction.get(d, ([], [], {}))
            xs = {i: x_value(s, x_mode) for i, s in enumerate(series)}
            xs = {i: v for i, v in xs.items() if v is not None}
            for t in tracks:
                key = _legend_key(t, assigned, d)
                idx = colour_idx.get(key, 0)
                color = OKABE_ITO_PALETTE[idx % len(OKABE_ITO_PALETTE)]
                symbol = symbols[(idx // len(OKABE_ITO_PALETTE)) % len(symbols)]
                faded = t.faded(fade_share)
                opacity = FADED_OPACITY if faded else 1.0
                show_name = key + (" (faded)" if faded else "")
                for sub, row_kind in ((0, "τ"), (1, "R")):
                    row = 2 * gi + 1 + sub
                    ys = {}
                    for pos, p in t.members.items():
                        if pos not in xs:
                            continue
                        ys[pos] = (p.tau_s if y_mode == "τ" else p.f_c_Hz) if row_kind == "τ" else p.r_peak_Ohm
                    pos_list = [p for p in t.positions if p in xs]
                    (sx, sy), (dx, dy) = _segments(t, xs, ys)
                    group = f"{gi}-{d}-{t.track_id}"
                    first = row_kind == "τ" and key not in legend_seen
                    if row_kind == "τ":
                        legend_seen.add(key)
                    if sx:
                        fig.add_trace(go.Scatter(x=sx, y=sy, mode="lines", legendgroup=group, showlegend=False, hoverinfo="skip",
                                                 opacity=opacity, line={"color": color, "width": SCREEN_LINE_WIDTH}), row=row, col=ci)  # fmt: skip
                    if dx:
                        fig.add_trace(go.Scatter(x=dx, y=dy, mode="lines", legendgroup=group, showlegend=False, hoverinfo="skip",
                                                 opacity=opacity, line={"color": color, "width": SCREEN_LINE_WIDTH, "dash": "dash"}), row=row, col=ci)  # fmt: skip
                    peaks = [t.members[p] for p in pos_list]
                    labels = [series[p].label for p in pos_list]
                    hover = [
                        f"<b>{show_name}</b><br>{lab}<br>τ = {pk.tau_s:.3g} s<br>f<sub>c</sub> = {pk.f_c_Hz:.3g} Hz<br>R = {pk.r_peak_Ohm:.3g} Ω"
                        + ("<br><i>robust</i>" if pk.robust else "<br><i>not robust</i>")
                        + ("<br><i>near measurement limit</i>" if pk.near_limit else "")
                        for pk, lab in zip(peaks, labels, strict=True)
                    ]
                    fig.add_trace(
                        go.Scatter(
                            x=[xs[p] for p in pos_list], y=[ys[p] for p in pos_list],
                            mode="markers+text", name=show_name, legendgroup=group, showlegend=first, opacity=opacity,
                            text=["!" if pk.near_limit else "" for pk in peaks], textposition="top center",
                            textfont={"family": PLOT_FONT_FAMILY, "size": SCREEN_TICK_FONT_PX + 2, "color": color},
                            marker={"size": 8, "color": [color if pk.robust else "#ffffff" for pk in peaks], "symbol": symbol,
                                    "line": {"width": 1.6, "color": color}},
                            hovertext=hover, hovertemplate="%{hovertext}<extra></extra>",
                        ),
                        row=row, col=ci,
                    )  # fmt: skip
    for gi in range(n_g):
        for ci in (1, 2):
            fig.update_xaxes(**_axis(show_grid, mirror=False, title=None), row=2 * gi + 1, col=ci)
            fig.update_xaxes(**_axis(show_grid, mirror=False, title=_title(x_title(x_mode))), row=2 * gi + 2, col=ci)
            fig.update_yaxes(**_axis(show_grid, type="log", mirror=False,
                                     title=_title("τ (s)" if y_mode == "τ" else "f<sub>c</sub> (Hz)") if ci == 1 else None),
                             row=2 * gi + 1, col=ci)  # fmt: skip
            fig.update_yaxes(**_axis(show_grid, mirror=False, rangemode="tozero",
                                     title=_title("R<sub>peak</sub> (Ω)") if ci == 1 else None), row=2 * gi + 2, col=ci)  # fmt: skip
    _layout(fig, uirevision, {"l": 65, "r": 25, "t": 40, "b": 95})
    fig.update_layout(legend={"orientation": "h", "x": 0.0, "xanchor": "left", "y": -0.12, "yanchor": "top",
                              "font": {"family": PLOT_FONT_FAMILY, "size": 12}})  # fmt: skip
    fig.update_annotations(font={"family": PLOT_FONT_FAMILY, "size": 13, "color": "#000000"})
    return fig


def build_tracking_by_name_figure(
    gts: list[GroupTracks],
    y_mode: str = "τ",
    x_mode: str = "Cycle",
    show_grid: bool = False,
    uirevision: Any = None,
) -> tuple[go.Figure, int]:
    """Compare: one panel per track *name*, one line per experiment (its colour); unnamed tracks are not matched.

    Returns ``(figure, number of unnamed tracks left out)``. Discharge is drawn solid with circles, charge dashed
    with squares. Names match case-insensitively after trimming.
    """
    by_name: dict[str, dict[str, list[tuple[str, SeriesSpectrum, Track]]]] = {}
    shown_name: dict[str, str] = {}
    unnamed = 0
    for gt in gts:
        for d, (series, tracks, assigned) in gt.by_direction.items():
            for t in tracks:
                if t.track_id in assigned:
                    nm = assigned[t.track_id].name.strip()
                    key = nm.casefold()
                    shown_name.setdefault(key, nm)
                    by_name.setdefault(key, {}).setdefault(gt.group.experiment_id, []).append((d, series, t))  # type: ignore[arg-type]
                else:
                    unnamed += 1
    if not by_name:
        return message_figure(
            f"No named tracks to match. Name tracks in the Experiment view ({unnamed} unnamed)."
        ) if unnamed else message_figure(
            "No tracks to match: compute the DRT of at least two spectra of one direction."
        ), unnamed
    names = sorted(
        by_name, key=lambda k: np.mean([t.median_log10_tau for lst in by_name[k].values() for _d, _s, t in lst])
    )
    n_cols = min(len(names), 3)
    n_rows = math.ceil(len(names) / n_cols)
    fig = make_subplots(rows=2 * n_rows, cols=n_cols, vertical_spacing=0.1 / n_rows, horizontal_spacing=0.08)
    exp_color = {
        gt.group.experiment_id: gt.group.color or OKABE_ITO_PALETTE[i % len(OKABE_ITO_PALETTE)]
        for i, gt in enumerate(gts)
    }
    exp_name = {gt.group.experiment_id: gt.group.name for gt in gts}
    legend_seen: set[tuple[str, str]] = set()
    for ni, key in enumerate(names):
        r0, c = divmod(ni, n_cols)
        for eid, lst in by_name[key].items():
            for d, series, t in lst:
                xs = {i: x_value(s, x_mode) for i, s in enumerate(series)}
                xs = {i: v for i, v in xs.items() if v is not None}
                pos = [p for p in t.positions if p in xs]
                for sub, kind in ((0, "τ"), (1, "R")):
                    ys = {
                        p: (
                            (t.members[p].tau_s if y_mode == "τ" else t.members[p].f_c_Hz)
                            if kind == "τ"
                            else t.members[p].r_peak_Ohm
                        )
                        for p in pos
                    }
                    (sx, sy), (dx, dy) = _segments(t, xs, ys)
                    color = exp_color[eid]
                    row = 2 * r0 + 1 + sub
                    lg = (eid, d)
                    show = kind == "τ" and lg not in legend_seen
                    if kind == "τ":
                        legend_seen.add(lg)
                    dash = "dash" if d == "charge" else "solid"
                    for tx, ty, dsh in ((sx, sy, dash), (dx, dy, "dot")):
                        if tx:
                            fig.add_trace(go.Scatter(x=tx, y=ty, mode="lines", legendgroup=f"{eid}-{d}", showlegend=False, hoverinfo="skip",
                                                     opacity=FADED_OPACITY if t.faded() else 1.0,
                                                     line={"color": color, "width": SCREEN_LINE_WIDTH, "dash": dsh}), row=row, col=c + 1)  # fmt: skip
                    fig.add_trace(
                        go.Scatter(
                            x=[xs[p] for p in pos], y=[ys[p] for p in pos], mode="markers", legendgroup=f"{eid}-{d}",
                            name=f"{exp_name[eid]} · {d}", showlegend=show, opacity=FADED_OPACITY if t.faded() else 1.0,
                            marker={"size": 8, "symbol": "square" if d == "charge" else "circle",
                                    "color": [color if t.members[p].robust else "#ffffff" for p in pos], "line": {"width": 1.6, "color": color}},
                            hovertext=[f"<b>{shown_name[key]}</b> · {exp_name[eid]} · {series[p].label}<br>τ = {t.members[p].tau_s:.3g} s<br>R = {t.members[p].r_peak_Ohm:.3g} Ω" for p in pos],
                            hovertemplate="%{hovertext}<extra></extra>",
                        ),
                        row=row, col=c + 1,
                    )  # fmt: skip
    for ni, key in enumerate(names):
        r0, c = divmod(ni, n_cols)
        row_t, row_r = 2 * r0 + 1, 2 * r0 + 2
        fig.update_xaxes(**_axis(show_grid, mirror=False), row=row_t, col=c + 1)
        fig.update_xaxes(**_axis(show_grid, mirror=False, title=_title(x_title(x_mode))), row=row_r, col=c + 1)
        fig.update_yaxes(**_axis(show_grid, type="log", mirror=False, title=_title("τ (s)" if y_mode == "τ" else "f<sub>c</sub> (Hz)") if c == 0 else None), row=row_t, col=c + 1)  # fmt: skip
        fig.update_yaxes(**_axis(show_grid, mirror=False, rangemode="tozero", title=_title("R<sub>peak</sub> (Ω)") if c == 0 else None), row=row_r, col=c + 1)  # fmt: skip
        suffix = (row_t - 1) * n_cols + c + 1  # subplot number of the tau panel
        ref = f"{suffix if suffix > 1 else ''}"
        fig.add_annotation(text=f"<b>{shown_name[key]}</b>", x=0.5, y=1.0, xref=f"x{ref} domain", yref=f"y{ref} domain",
                           xanchor="center", yanchor="bottom", showarrow=False,
                           font={"family": PLOT_FONT_FAMILY, "size": 13, "color": "#000000"})  # fmt: skip
    _layout(fig, uirevision, {"l": 65, "r": 25, "t": 40, "b": 95})
    fig.update_layout(legend={"orientation": "h", "x": 0.0, "xanchor": "left", "y": -0.12, "yanchor": "top",
                              "font": {"family": PLOT_FONT_FAMILY, "size": 12}})  # fmt: skip
    return fig, unnamed
