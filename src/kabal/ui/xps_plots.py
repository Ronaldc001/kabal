"""Plotly figures of XPS regions (Phase 14a). Binding energy runs from high to low (the XPS convention), intensity in counts per second."""

from __future__ import annotations

import math

import numpy as np
import plotly.graph_objects as go

from kabal.ui.plot_style import apply_plotly_publication_theme, get_dataset_color

X_TITLE_CAL = "Binding energy (eV)"
X_TITLE_RAW = "Binding energy, as measured (eV)"
Y_TITLE = "Intensity (counts/s)"
#: the background line (Phase 14b): dashed, a warm grey-orange apart from the data's blue
BACKGROUND_COLOR = "#c2410c"


def build_region_figure(
    be: np.ndarray,
    y: np.ndarray,
    label: str,
    shift_eV: float = 0.0,
    calibrated: bool = True,
    marker_eV: float | None = None,
    calibration_note: str | None = None,
    background: np.ndarray | None = None,
    background_label: str = "Background",
    subtract: bool = False,
    peak_labels: list[tuple[float, str, str]] | None = None,
    hover_info: list[str] | None = None,
) -> go.Figure:
    """One region. ``background`` (on the stored axis order, NaN outside its range; Phase 14b) is drawn as a dashed line, or, with
    ``subtract``, the data minus the background is drawn instead (inside the range only). ``shift_eV`` is added to the stored axis when ``calibrated``; ``marker_eV`` (on the axis shown) marks the
    reference peak used for the calibration; ``calibration_note`` (e.g. the preset used, with its source) is written in the figure
    so an exported figure carries it."""
    x = np.asarray(be, dtype=float) + (float(shift_eV) if calibrated else 0.0)
    yy = np.asarray(y, dtype=float)
    bg = np.asarray(background, dtype=float) if background is not None else None
    if bg is not None and subtract:
        yy = yy - bg  # NaN outside the background's range: not drawn
    fig = go.Figure()
    hover = "%{x:.2f} eV<br>%{y:.0f} c/s" + ("<br>%{customdata}" if hover_info is not None else "") + "<extra>" + label + "</extra>"
    fig.add_trace(
        go.Scatter(
            x=x, y=yy, mode="lines", name=label + (" − background" if bg is not None and subtract else ""),
            line={"color": get_dataset_color(0), "width": 1.5}, hovertemplate=hover, customdata=hover_info,
        )
    )  # fmt: skip
    if bg is not None and not subtract and np.isfinite(bg).any():
        fig.add_trace(
            go.Scatter(
                x=x, y=bg, mode="lines", name=background_label, line={"color": BACKGROUND_COLOR, "width": 1.3, "dash": "dash"},
                hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s<extra>" + background_label + "</extra>",
            )
        )  # fmt: skip
    if marker_eV is not None:
        fig.add_vline(x=marker_eV, line={"color": "#64748b", "width": 1, "dash": "dot"})
    if peak_labels:  # survey identification (review of 2026-11-16, E): (energy on the axis shown, text, hover)
        order = np.argsort(x)
        xs, ys = x[order], yy[order]
        lx, ly, lt, lh = [], [], [], []
        for e_lab, text, hover in peak_labels:
            i = int(np.argmin(np.abs(xs - e_lab)))
            lo_i, hi_i = max(0, i - 3), min(xs.size, i + 4)
            lx.append(e_lab)
            ly.append(float(np.nanmax(ys[lo_i:hi_i])))
            lt.append(text)
            lh.append(hover)
        fig.add_trace(
            go.Scatter(
                x=lx, y=ly, mode="markers+text", text=lt, textposition="top center", name="Peak labels",
                marker={"symbol": "triangle-down", "size": 7, "color": "#1f3a5f"}, textfont={"size": 11, "color": "#1f3a5f"},
                customdata=lh, hovertemplate="%{customdata}<extra></extra>", cliponaxis=False,
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig)
    top = 50 if calibration_note else 30  # the note sits on its own line under the title
    fig.update_layout(showlegend=False, margin={"l": 70, "r": 20, "t": top, "b": 50}, title={"text": label, "font": {"size": 13}, "x": 0.02, "y": 0.98, "yanchor": "top"})
    if calibration_note:
        fig.add_annotation(
            text="Calibration: " + calibration_note, xref="paper", yref="paper", x=1, y=1.0, xanchor="right", yanchor="bottom",
            showarrow=False, font={"size": 10, "color": "#475569"}, align="right",
        )  # fmt: skip
    lo, hi = float(np.min(x)), float(np.max(x))
    fig.update_xaxes(title_text=X_TITLE_CAL if calibrated else X_TITLE_RAW, range=[hi, lo])  # high binding energy on the left
    fig.update_yaxes(title_text=Y_TITLE, rangemode="normal" if (bg is not None and subtract) else "tozero")
    return fig


ENVELOPE_COLOR = "#1f2937"
RESIDUAL_COLOR = "#64748b"
#: the expected-noise band of the residual strip (±2σ of the counting noise): a pale blue-grey fill, no outline
NOISE_BAND_FILL = "rgba(100, 116, 139, 0.16)"
NOISE_BAND_K = 2.0
NOISE_BAND_NAME = "Expected noise ±2σ"
#: component fills: the dataset palette, light (the envelope and data stay dark)
FILL_ALPHA = 0.28


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def build_fit_figure(
    e: np.ndarray,
    y: np.ndarray,
    components: list[tuple[str, np.ndarray]],
    envelope: np.ndarray | None,
    label: str,
    shift_eV: float = 0.0,
    calibrated: bool = True,
    note: str | None = None,
    stale: bool = False,
    hover_info: list[str] | None = None,
    sigma: np.ndarray | None = None,
    component_info: list[str] | None = None,
    component_colors: list[str | None] | None = None,
    component_keys: list[str] | None = None,
) -> go.Figure:
    """Step ③ Fit: the background-subtracted data (points), each component (filled), the envelope (sum) and, under it, the residuals
    (data − envelope) on the same energy axis. ``e`` = as-measured binding energies of the fit range; ``components`` = ``(name, curve
    on e)``. ``stale``: the curves are the current start / edited values, not a fit result (the title says so).

    ``sigma`` (one value per point of ``e``): the expected counting noise of each point (``core.xps.fit.poisson_sigma``, the σ of the
    weighted fit). The residual strip then shows ±2σ as a shaded band behind the residual: a residual outside it, or a pattern inside
    it, is structure the model does not describe.

    ``component_info`` (one text per component, round 1122c follow-up): its links, added to its hover ("centre → PS4 3- +1.30 eV").

    ``component_colors`` / ``component_keys`` (round 1122g): a component's colour (its chemical state's project colour; ``None`` = the
    palette by position) and its curve key (``state:<name>``, carried in ``meta.kabal_key`` so the Style panel's colour of that curve is
    the state's colour)."""
    from plotly.subplots import make_subplots

    x = np.asarray(e, dtype=float) + (float(shift_eV) if calibrated else 0.0)
    yy = np.asarray(y, dtype=float)
    has_fit = envelope is not None and len(components) > 0
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.76, 0.24], vertical_spacing=0.04) if has_fit else go.Figure()
    kw = {"row": 1, "col": 1} if has_fit else {}
    fig.add_trace(
        go.Scatter(
            x=x, y=yy, mode="markers", name="Data − background", marker={"color": "#334155", "size": 3.5}, customdata=hover_info,
            hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s" + ("<br>%{customdata}" if hover_info is not None else "")
            + "<extra>data − background</extra>",
        ),
        **kw,
    )  # fmt: skip
    for i, (name, curve) in enumerate(components):
        own = component_colors[i] if component_colors is not None and i < len(component_colors) else None
        color = own or get_dataset_color(i + 1)
        key = component_keys[i] if component_keys is not None and i < len(component_keys) else ""
        info = component_info[i] if component_info is not None and i < len(component_info) else ""
        fig.add_trace(
            go.Scatter(
                x=x, y=np.asarray(curve, dtype=float), mode="lines", name=name, fill="tozeroy", fillcolor=_rgba(color, FILL_ALPHA),
                line={"color": color, "width": 1.2}, meta={"kabal_key": key} if key else None,
                hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s" + (f"<br>{info}" if info else "") + "<extra>" + name + "</extra>",
            ),
            **kw,
        )  # fmt: skip
    if has_fit:
        env = np.asarray(envelope, dtype=float)
        fig.add_trace(
            go.Scatter(
                x=x, y=env, mode="lines", name="Envelope", line={"color": ENVELOPE_COLOR, "width": 1.8, "dash": "dash" if stale else "solid"},
                hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s<extra>envelope</extra>",
            ),
            row=1, col=1,
        )  # fmt: skip
        if sigma is not None and np.size(sigma) == x.size:
            band = NOISE_BAND_K * np.asarray(sigma, dtype=float)
            fig.add_trace(
                go.Scatter(
                    x=x, y=band, mode="lines", line={"width": 0, "color": NOISE_BAND_FILL}, showlegend=False, hoverinfo="skip",
                    name=NOISE_BAND_NAME + " (upper)",
                ),
                row=2, col=1,
            )  # fmt: skip
            fig.add_trace(
                go.Scatter(
                    x=x, y=-band, mode="lines", line={"width": 0, "color": NOISE_BAND_FILL}, fill="tonexty", fillcolor=NOISE_BAND_FILL,
                    name=NOISE_BAND_NAME, customdata=band, hovertemplate="%{x:.2f} eV<br>±%{customdata:.0f} c/s<extra>expected noise ±2σ</extra>",
                ),
                row=2, col=1,
            )  # fmt: skip
        fig.add_trace(
            go.Scatter(
                x=x, y=yy - env, mode="lines", name="Residual", line={"color": RESIDUAL_COLOR, "width": 1.0},
                hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s<extra>residual</extra>",
            ),
            row=2, col=1,
        )  # fmt: skip
        fig.add_hline(y=0.0, line={"color": "#94a3b8", "width": 1, "dash": "dot"}, row=2, col=1)
    apply_plotly_publication_theme(fig)
    title = label + (" · not fitted since the last change" if (has_fit and stale) else "")
    top = 50 if (note or (has_fit and stale)) else 30
    if has_fit and stale:  # titles are not drawn (2026-11-21): the stale state is said above the plot, where the title was
        fig.add_annotation(
            text="Not fitted since the last change", xref="paper", yref="paper", x=0, y=1.0, xanchor="left", yanchor="bottom",
            showarrow=False, font={"size": 11, "color": "#b45309"},
        )  # fmt: skip
    fig.update_layout(
        showlegend=True, legend={"orientation": "h", "x": 0, "y": -0.2, "yanchor": "top", "font": {"size": 11}},
        margin={"l": 70, "r": 20, "t": top, "b": 115}, title={"text": title, "font": {"size": 13}, "x": 0.02, "y": 0.98, "yanchor": "top"},
    )  # fmt: skip
    if note:
        fig.add_annotation(
            text="Calibration: " + note, xref="paper", yref="paper", x=1, y=1.0, xanchor="right", yanchor="bottom", showarrow=False,
            font={"size": 10, "color": "#475569"}, align="right",
        )  # fmt: skip
    lo, hi = (float(np.min(x)), float(np.max(x))) if x.size else (0.0, 1.0)
    x_title = X_TITLE_CAL if calibrated else X_TITLE_RAW
    if has_fit:
        fig.update_xaxes(range=[hi, lo], row=1, col=1)
        fig.update_xaxes(title_text=x_title, range=[hi, lo], row=2, col=1)
        fig.update_yaxes(title_text=Y_TITLE, row=1, col=1)
        fig.update_yaxes(title_text="Residual", row=2, col=1)
    else:
        fig.update_xaxes(title_text=x_title, range=[hi, lo])
        fig.update_yaxes(title_text=Y_TITLE)
    return fig


def build_profile_region_figure(
    be: np.ndarray,
    cycles_y: np.ndarray,
    label: str,
    source_text: str | None,
    note: str | None,
    times_s: list[float] | None = None,
    shift_eV: float | list[float] = 0.0,
    calibrated: bool = True,
) -> go.Figure:
    """One region of a depth profile: one curve per sputter cycle (legend ``Sputter cycle 0 · 90 s (unverified)``), the ion source as the
    header gives it in the title, and ``note`` (the monatomic Ar⁺ caution) written in the figure under the plot. ``shift_eV``: one
    shift for every cycle, or one per cycle (the calibration of each cycle, Phase 14e); ignored when not ``calibrated``."""
    from kabal.core.xps.profile import SPUTTER_CYCLE_TITLE, cycle_tick_labels

    y = np.atleast_2d(np.asarray(cycles_y, dtype=float))
    shifts = list(shift_eV) if isinstance(shift_eV, list | tuple) else [float(shift_eV)] * y.shape[0]
    if not calibrated:
        shifts = [0.0] * y.shape[0]
    base = np.asarray(be, dtype=float)
    ticks = cycle_tick_labels(y.shape[0], times_s)
    fig = go.Figure()
    lo, hi = math.inf, -math.inf
    for i, (row, tick) in enumerate(zip(y, ticks, strict=True)):
        x = base + float(shifts[i] if i < len(shifts) else 0.0)
        lo, hi = min(lo, float(np.min(x))), max(hi, float(np.max(x)))
        fig.add_trace(
            go.Scatter(
                x=x, y=row, mode="lines", name=f"{SPUTTER_CYCLE_TITLE} {tick}", line={"color": get_dataset_color(i), "width": 1.5},
                hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s<extra>" + f"{SPUTTER_CYCLE_TITLE} {tick}" + "</extra>",
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig)
    title = label + (f" · sputtered with {source_text}" if source_text else "")
    _profile_layout(fig, title, note)
    fig.update_xaxes(title_text=X_TITLE_CAL if calibrated else X_TITLE_RAW, range=[hi, lo])
    fig.update_yaxes(title_text=Y_TITLE, rangemode="tozero")
    return fig


def _profile_layout(fig: go.Figure, title: str, note: str | None) -> None:
    """Title, legend under the plot and the monatomic Ar⁺ note written in the figure (so an exported figure keeps it)."""
    fig.update_layout(
        title={"text": title, "font": {"size": 13}, "x": 0.02}, margin={"l": 70, "r": 20, "t": 34, "b": 120 if note else 90},
        legend={"orientation": "h", "x": 0, "y": -0.2, "yanchor": "top", "font": {"size": 11}},
    )  # fmt: skip
    if note:
        fig.add_annotation(
            text=note, xref="paper", yref="paper", x=0, y=1.0, xanchor="left", yanchor="bottom", showarrow=False,
            font={"size": 10.5, "color": "#92400e"}, align="left",
        )  # fmt: skip
        fig.update_layout(margin={"t": 52})


def _cycle_axis(fig: go.Figure, tick_labels: list[str]) -> None:
    """The "Sputter cycle" axis: one tick per cycle, labelled ``0 · 90 s (unverified)`` when a time was decoded."""
    from kabal.core.xps.profile import SPUTTER_CYCLE_TITLE

    n = len(tick_labels)
    fig.update_xaxes(
        title_text=SPUTTER_CYCLE_TITLE, tickmode="array", tickvals=list(range(n)), ticktext=tick_labels, range=[-0.3, n - 0.7],
    )  # fmt: skip


def build_profile_trend_figure(
    tick_labels: list[str],
    series: list[tuple[str, list[float | None]]],
    y_title: str,
    title: str,
    note: str | None = None,
) -> go.Figure:
    """One line per element line over the sputter cycles (areas, areas ÷ cycle 0, or atomic %); a missing value is a gap."""
    fig = go.Figure()
    for i, (name, values) in enumerate(series):
        y = [np.nan if v is None else float(v) for v in values]
        fig.add_trace(
            go.Scatter(
                x=list(range(len(y))), y=y, mode="lines+markers", name=name, customdata=tick_labels,
                line={"color": get_dataset_color(i), "width": 1.8}, marker={"size": 7},
                hovertemplate="cycle %{customdata}<br>%{y:.4g}<extra>" + name + "</extra>",
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig)
    _profile_layout(fig, title, note)
    _cycle_axis(fig, tick_labels)
    fig.update_yaxes(title_text=y_title, rangemode="tozero")
    return fig


def build_profile_shares_figure(
    tick_labels: list[str],
    states: list[str],
    cycles: list[dict[str, tuple[float, float | None]] | None],
    title: str,
    note: str | None = None,
) -> go.Figure:
    """The chemical-state shares of one region over the sputter cycles, in % with ±1σ error bars (a cycle without a fit is a gap)."""
    fig = go.Figure()
    x = list(range(len(cycles)))
    for i, state in enumerate(states):
        y, err = [], []
        for row in cycles:
            v = (row or {}).get(state)
            y.append(np.nan if v is None else 100.0 * v[0])
            err.append(np.nan if (v is None or v[1] is None) else 100.0 * v[1])
        fig.add_trace(
            go.Scatter(
                x=x, y=y, mode="lines+markers", name=state, customdata=tick_labels, line={"color": get_dataset_color(i), "width": 1.8},
                marker={"size": 7}, error_y={"type": "data", "array": err, "visible": True, "thickness": 1.2, "width": 4},
                hovertemplate="cycle %{customdata}<br>%{y:.1f} %<extra>" + state + "</extra>",
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig)
    _profile_layout(fig, title, note)
    _cycle_axis(fig, tick_labels)
    fig.update_yaxes(title_text="Share of the region (%)", range=[0, 105])
    return fig


__all__ = [
    "X_TITLE_CAL",
    "X_TITLE_RAW",
    "Y_TITLE",
    "build_fit_figure",
    "build_profile_region_figure",
    "build_profile_shares_figure",
    "build_profile_trend_figure",
    "build_region_figure",
]
