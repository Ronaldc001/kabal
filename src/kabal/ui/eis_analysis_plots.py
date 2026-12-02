"""Plotly figures for the Lin-KK residual view, the DRT and the lambda-criterion curve (Phase 9b.1).

Same "Clean laboratory" styling as the other plots (``plot_style``). Conventions (design doc 1.1):
tau = 1/(2 pi f_c); the DRT's top axis shows f_c = 1/(2 pi tau) in Hz.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from kabal.core.analysis.drt import GCV_TOLERANCE, DRTPeak, DRTResult
from kabal.core.analysis.eis import format_measured_freq
from kabal.ui.plot_style import (
    OKABE_ITO_PALETTE,
    PLOT_FONT_FAMILY,
    SCREEN_AXIS_FONT_PX,
    SCREEN_LEGEND_FONT_PX,
    SCREEN_LINE_WIDTH,
    SCREEN_TICK_FONT_PX,
    SCREEN_TICK_LEN,
    SCREEN_TICK_WIDTH,
    choose_legend_placement,
    get_cycle_palette,
)

_LOG_2PI = math.log10(2.0 * math.pi)
CRITERION_LABELS = {
    "gcv": "GCV",
    "gcvtol": "GCV + tol",
    "mgcv": "mGCV",
    "rgcv": "rGCV",
    "lcurve": "L-curve",
    "manual": "Manual",
}


def _axis(show_grid: bool, **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "mirror": True,
        "ticks": "inside",
        "ticklen": SCREEN_TICK_LEN,
        "tickwidth": SCREEN_TICK_WIDTH,
        "showline": True,
        "linecolor": "#000000",
        "tickcolor": "#000000",
        "tickfont": {"family": PLOT_FONT_FAMILY, "size": SCREEN_TICK_FONT_PX, "color": "#000000"},
        "showgrid": show_grid,
        "gridcolor": "#cbd5e1" if show_grid else None,
        "griddash": "dash",
        "automargin": True,
    }
    base.update(extra)
    return base


def _title(text: str) -> dict[str, Any]:
    return {"text": text, "font": {"family": PLOT_FONT_FAMILY, "size": SCREEN_AXIS_FONT_PX, "color": "#000000"}}


def _colors(items: list[dict[str, Any]]) -> list[str]:
    palette = get_cycle_palette(len(items)) if len(items) > 1 else [OKABE_ITO_PALETTE[0]]
    return [it.get("color") or palette[i % len(palette)] for i, it in enumerate(items)]


def _layout(fig: go.Figure, legend_info: dict[str, Any], n_entries: int, uirevision: Any, title: str | None) -> None:
    margin_t = max(25 if not title else 40, legend_info.get("top_margin") or 0)
    margin_r = max(25, legend_info.get("right_margin") or 0)
    fig.update_layout(
        template="simple_white",
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        font={"family": PLOT_FONT_FAMILY, "color": "#000000"},
        title={"text": title, "font": {"family": PLOT_FONT_FAMILY, "size": 16, "color": "#000000"}} if title else None,
        margin={"l": 65, "r": margin_r, "t": margin_t, "b": 55},
        showlegend=n_entries > 1,
        legend=legend_info.get("legend") or {},
        autosize=True,
    )
    if uirevision is not None:
        fig.update_layout(uirevision=uirevision)


# ---------------------------------------------------------------------------
# Lin-KK residuals
# ---------------------------------------------------------------------------


def build_kk_figure(
    items: list[dict[str, Any]],
    threshold_pct: float,
    show_grid: bool = False,
    uirevision: Any = None,
    legend_position: str = "auto",
) -> go.Figure:
    """Re and Im Lin-KK residuals (%) against frequency (log), with +-threshold lines.

    Each item: ``label``, ``freq``, ``res_re``, ``res_im`` (percent) and optional ``color``.
    Points outside the threshold in either component are drawn hollow; with an ``excluded`` mask (the "Exclude KK-flagged
    points" option is on) the points excluded from the DRT input are the hollow ones instead.
    """
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08)
    colors = _colors(items)
    traces_pts: list[tuple[np.ndarray, np.ndarray]] = []
    y_lim = float(threshold_pct) * 1.25
    for it, color in zip(items, colors, strict=False):
        f = np.asarray(it["freq"], dtype=float)
        re_, im_ = np.asarray(it["res_re"], dtype=float), np.asarray(it["res_im"], dtype=float)
        flagged = (np.abs(re_) > threshold_pct) | (np.abs(im_) > threshold_pct)
        excluded = it.get("excluded")
        hollow = flagged if excluded is None else np.asarray(excluded, dtype=bool)
        symbols = ["circle-open" if b else "circle" for b in hollow]
        excl_txt = "" if excluded is None else "<br>Excluded from DRT: %{customdata[2]}"
        order = np.argsort(f)
        f_txt = [format_measured_freq(v) for v in f]
        y_lim = max(y_lim, 1.08 * float(np.max(np.abs(np.concatenate([re_, im_])))))
        for row, vals, name in ((1, re_, "Re"), (2, im_, "Im")):
            fig.add_trace(
                go.Scatter(
                    x=f[order],
                    y=vals[order],
                    mode="lines+markers",
                    name=it["label"],
                    legendgroup=it["label"],
                    line={"color": color, "width": 1.2},
                    marker={
                        "size": 5,
                        "color": color,
                        "symbol": [symbols[i] for i in order],
                        "line": {"width": 1.2, "color": color},
                    },
                    customdata=[(f_txt[i], "yes" if flagged[i] else "no", "yes" if hollow[i] else "no") for i in order],
                    hovertemplate=(
                        f"<b>{it['label']}</b><br>f: %{{customdata[0]}}<br>{name} residual: %{{y:.3f}} %"
                        "<br>KK-flagged: %{customdata[1]}" + excl_txt + "<extra></extra>"
                    ),
                    showlegend=(row == 1),
                ),
                row=row,
                col=1,
            )
        traces_pts.append((np.log10(f), re_))
    for row in (1, 2):
        for sign in (1.0, -1.0):
            fig.add_hline(y=sign * threshold_pct, line={"color": "#6b7280", "width": 1, "dash": "dash"}, row=row, col=1)
        fig.add_hline(y=0.0, line={"color": "#9ca3af", "width": 0.8}, row=row, col=1)
    f_all = np.concatenate([np.asarray(it["freq"], dtype=float) for it in items]) if items else np.array([1.0, 10.0])
    x_lo, x_hi = float(np.log10(f_all.min())), float(np.log10(f_all.max()))
    legend_info = choose_legend_placement(
        traces_pts=traces_pts,
        x_range=[x_lo, x_hi],
        y_range=[-y_lim, y_lim],
        n_entries=len(items),
        longest_label_len=max((len(it["label"]) for it in items), default=10),
        font_size_px=SCREEN_LEGEND_FONT_PX,
        plot_width_px=560.0,
        plot_height_px=500.0,
        requested_position=legend_position,
    )
    _layout(fig, legend_info, len(items), uirevision, None)
    fig.update_yaxes(**_axis(show_grid, range=[-y_lim, y_lim], title=_title("Re residual (%)")), row=1, col=1)
    fig.update_yaxes(**_axis(show_grid, range=[-y_lim, y_lim], title=_title("Im residual (%)")), row=2, col=1)
    fig.update_xaxes(**_axis(show_grid, type="log"), row=1, col=1)
    fig.update_xaxes(**_axis(show_grid, type="log", title=_title("Frequency (Hz)")), row=2, col=1)
    return fig


# ---------------------------------------------------------------------------
# DRT
# ---------------------------------------------------------------------------


def _short_hz(f: float) -> str:
    """Compact frequency tick label: 1M, 100k, 10, 100m."""
    if f >= 1e6:
        return f"{f / 1e6:g}M"
    if f >= 1e3:
        return f"{f / 1e3:g}k"
    if f >= 1.0:
        return f"{f:g}"
    return f"{f * 1e3:g}m"


def _fc_ticks(x_range_log_tau: list[float]) -> list[tuple[float, str]]:
    """``(tau, label)`` of the f_c ticks of the top axis (tau = 1/(2 pi f_c)), 1-2-5 per decade when it fits."""
    fc_lo = 10 ** (-x_range_log_tau[1] - _LOG_2PI)
    fc_hi = 10 ** (-x_range_log_tau[0] - _LOG_2PI)
    n_decades = math.log10(fc_hi / fc_lo)
    mantissas = (1.0, 2.0, 5.0) if n_decades <= 5 else (1.0,)
    ticks = []
    for k in range(math.floor(math.log10(fc_lo)), math.ceil(math.log10(fc_hi)) + 1):
        for m in mantissas:
            f = m * 10.0**k
            if fc_lo <= f <= fc_hi:
                ticks.append((1.0 / (2.0 * math.pi * f), _short_hz(f)))
    return sorted(ticks)


#: lambda/10 and lambda*10 sensitivity curves: (item key, legend name, dash). Drawn in neutral grey.
SENSITIVITY_CURVES = (
    ("gamma_div10", "λ/10 (less smoothing)", "dash"),
    ("gamma_x10", "λ×10 (more smoothing)", "dot"),
)
SENSITIVITY_COLOR = "#6b7280"
SENSITIVITY_TOOLTIP = "Where all three curves agree the peak is robust; where they diverge, do not interpret."


def peak_hover(peak: DRTPeak, lambda_not_found: bool = False) -> str:
    """Hover text of one peak (tau, f_c, R, near-limit flag, λ-criterion warning)."""
    flag = "<br><i>near measurement limit</i>" if peak.near_limit else ""
    if peak.robust is False:
        flag += "<br><i>unstable (not reproduced at λ/10 and λ×10)</i>"
    if lambda_not_found:
        flag += "<br><i>⚠ λ criterion found no interior optimum — peak position unreliable</i>"
    return (
        f"<b>{peak.label}</b><br>τ = {peak.tau_s:.3g} s<br>f<sub>c</sub> = {format_measured_freq(peak.f_c_Hz)}"
        f"<br>R = {peak.r_peak_Ohm:.3g} Ω{flag}"
    )


def build_drt_figure(
    items: list[dict[str, Any]],
    show_sensitivity: bool = True,
    show_peaks: bool = True,
    show_grid: bool = False,
    uirevision: Any = None,
    legend_position: str = "auto",
    title: str | None = None,
) -> go.Figure:
    """gamma(tau) in Ohm against tau (s, log) with a top axis of f_c (Hz).

    Each item: ``label``, ``tau``, ``gamma``, optional ``gamma_div10`` / ``gamma_x10`` (lambda/10 and
    lambda*10 sensitivity, drawn thin and dashed), ``peaks`` (list of ``DRTPeak``) and ``color``.
    """
    fig = go.Figure()
    colors = _colors(items)
    traces_pts: list[tuple[np.ndarray, np.ndarray]] = []
    y_max = 0.0
    t_lo, t_hi = math.inf, -math.inf
    single = len(items) == 1
    sens_in_legend: set[str] = set()
    for it, color in zip(items, colors, strict=False):
        tau = np.asarray(it["tau"], dtype=float)
        gam = np.asarray(it["gamma"], dtype=float)
        t_lo, t_hi = min(t_lo, float(tau.min())), max(t_hi, float(tau.max()))
        y_max = max(y_max, float(gam.max()))
        fc_txt = [format_measured_freq(1.0 / (2.0 * math.pi * t)) for t in tau]
        fig.add_trace(
            go.Scatter(
                x=tau,
                y=gam,
                mode="lines",
                name=it["label"],
                legendgroup=it["label"],
                line={"color": color, "width": SCREEN_LINE_WIDTH},
                customdata=fc_txt,
                hovertemplate=(
                    f"<b>{it['label']}</b><br>τ: %{{x:.3g}} s<br>f<sub>c</sub>: %{{customdata}}"
                    "<br>γ: %{y:.3g} Ω<extra></extra>"
                ),
            )
        )
        traces_pts.append((np.log10(tau), gam))
        if show_sensitivity and single:  # with several spectra the curves clutter the plot and blow up the y range
            for key, name, dash in SENSITIVITY_CURVES:
                if it.get(key) is not None:
                    g2 = np.asarray(it[key], dtype=float)
                    y_max = max(y_max, float(g2.max()))
                    fig.add_trace(
                        go.Scatter(
                            x=tau, y=g2, mode="lines", name=name, legendgroup=f"sens-{key}",
                            line={"color": SENSITIVITY_COLOR, "width": 1.2, "dash": dash}, opacity=0.85,
                            showlegend=key not in sens_in_legend, hoverinfo="skip",
                        )
                    )  # fmt: skip
                    sens_in_legend.add(key)
        if show_peaks:
            for p in it.get("peaks") or []:
                y_p = float(np.interp(math.log10(p.tau_s), np.log10(tau), gam))
                unstable = p.robust is False
                fig.add_trace(
                    go.Scatter(
                        x=[p.tau_s], y=[y_p], mode="markers+text" if single and not unstable else "markers",
                        text=[p.label] if single and not unstable else None, textposition="top center",
                        textfont={"family": PLOT_FONT_FAMILY, "size": SCREEN_TICK_FONT_PX, "color": color},
                        opacity=0.35 if unstable else 1.0,
                        marker={"size": 9, "color": color, "symbol": "diamond-open" if p.near_limit else "diamond",
                                "line": {"width": 1.6, "color": color}},
                        legendgroup=it["label"], showlegend=False,
                        hovertemplate=peak_hover(p, bool(it.get("lambda_not_found"))) + "<extra></extra>",
                    )
                )  # fmt: skip
    if not items:
        t_lo, t_hi = 1e-6, 1.0
    lo, hi = math.log10(t_lo), math.log10(t_hi)
    pad = 0.02 * max(hi - lo, 1e-9)
    x_range = [lo - pad, hi + pad]
    # Top axis: the SAME coordinate as the bottom axis (tau) with f_c tick labels, so zooming stays in sync.
    fc_ticks = _fc_ticks(x_range)
    fig.add_trace(
        go.Scatter(
            x=[10 ** x_range[0], 10 ** x_range[1]], y=[None, None],
            xaxis="x2", yaxis="y", showlegend=False, hoverinfo="skip", mode="markers",
        )
    )  # fmt: skip
    y_top = 1.12 * y_max if y_max > 0 else 1.0
    n_legend = len(items) + len(sens_in_legend)
    legend_info = choose_legend_placement(
        traces_pts=traces_pts,
        x_range=x_range,
        y_range=[0.0, y_top],
        n_entries=n_legend,
        longest_label_len=max(
            [len(it["label"]) for it in items] + [len(n) for _, n, _ in SENSITIVITY_CURVES if n_legend > len(items)],
            default=10,
        ),
        font_size_px=SCREEN_LEGEND_FONT_PX,
        plot_width_px=560.0,
        plot_height_px=500.0,
        requested_position=legend_position,
    )
    _layout(fig, legend_info, n_legend, uirevision, title)
    margin_b = 55
    if str(legend_info.get("placement", "")).startswith("outside") and n_legend > 1:
        # The top edge is taken by the f_c axis: put an outside legend under the plot instead.
        legend = {
            k: v
            for k, v in (legend_info.get("legend") or {}).items()
            if k not in ("x", "y", "xanchor", "yanchor", "orientation")
        }
        legend.update(
            {"orientation": "v", "x": 0.0, "xanchor": "left", "y": 0.0, "yanchor": "bottom", "yref": "container"}
        )
        fig.update_layout(legend=legend)
        margin_b = 55 + 20 * n_legend + 12
        legend_info = {**legend_info, "top_margin": None, "right_margin": None}
    fig.update_layout(
        margin={
            "l": 65,
            "r": max(25, legend_info.get("right_margin") or 0),
            "t": max(90, legend_info.get("top_margin") or 0),
            "b": margin_b,
        }
    )
    fig.update_xaxes(
        **_axis(show_grid, type="log", range=x_range, title=_title("τ (s),  τ = 1/(2π f<sub>c</sub>)"), mirror=False)
    )
    fig.update_layout(
        xaxis2={
            **_axis(False, type="log", range=x_range, mirror=False, title={**_title("f<sub>c</sub> (Hz)"), "standoff": 6}),
            "overlaying": "x",
            "matches": "x",
            "side": "top",
            "showgrid": False,
            "tickmode": "array",
            "tickvals": [t for t, _ in fc_ticks],
            "ticktext": [lbl for _, lbl in fc_ticks],
        }
    )  # fmt: skip
    fig.update_yaxes(**_axis(show_grid, range=[0.0, y_top], title=_title("γ (Ω)")))
    return fig


# ---------------------------------------------------------------------------
# Lambda criterion curve
# ---------------------------------------------------------------------------


def lambda_readout(result: DRTResult) -> str:
    """Short text of the lambda in use (boundary optima are reported as NOT FOUND)."""
    crit = CRITERION_LABELS.get(result.lambda_criterion, result.lambda_criterion)
    if result.lambda_criterion != "manual" and not result.lambda_found:
        return f"{crit}: NOT FOUND (boundary)"
    return f"λ = {result.lam:.2g} ({crit})"


NOT_FOUND_NOTE = "λ criterion found no interior optimum — using boundary value; consider Manual λ"


def lambda_in_use_text(result: DRTResult, search: DRTResult | None = None) -> str:
    """The λ in use, as one text shared by the side panel and the criterion plot title.

    With a common λ (``result`` recomputed as manual at the median of the optima) the spectrum's own
    optimum (``search``) is named too, so the two readings can never disagree.
    """
    if (
        search is not None
        and search is not result
        and result.lambda_criterion == "manual"
        and search.lambda_criterion != "manual"
    ):
        return f"λ = {result.lam:.2g} (common λ, median of the optima) · own optimum: {lambda_readout(search)}"
    return lambda_readout(result)


def build_criterion_figure(
    search: DRTResult,
    chosen_lambda: float,
    label: str,
    show_grid: bool = False,
    uirevision: Any = None,
    result: DRTResult | None = None,
) -> go.Figure:
    """Criterion against lambda (log).

    Two markers: the minimum (L-curve: maximum) of the plotted values, i.e. this spectrum's own optimum,
    and the lambda in use. They coincide unless a common lambda (median of optima) is in use.
    """
    fig = go.Figure()
    lam = np.asarray(search.lambda_grid, dtype=float)
    val = np.asarray(search.criterion_values, dtype=float)
    finite = np.isfinite(val)
    crit = CRITERION_LABELS.get(search.lambda_criterion, search.lambda_criterion)
    is_curv = search.criterion_direction == "max"
    fig.add_trace(
        go.Scatter(
            x=lam[finite], y=val[finite], mode="lines+markers", name=crit,
            line={"color": OKABE_ITO_PALETTE[0], "width": SCREEN_LINE_WIDTH}, marker={"size": 5},
            hovertemplate="λ: %{x:.2g}<br>" + ("curvature" if is_curv else crit) + ": %{y:.4g}<extra></extra>",
        )
    )  # fmt: skip
    differs = False
    if finite.any():
        vals_f, lam_f = val[finite], lam[finite]
        k = int(np.argmax(vals_f) if is_curv else np.argmin(vals_f))
        own_lam, own_val = float(lam_f[k]), float(vals_f[k])
        differs = abs(math.log10(chosen_lambda) - math.log10(own_lam)) > 1e-9
        is_tol = search.lambda_criterion == "gcvtol"
        if differs:
            fig.add_trace(
                go.Scatter(
                    x=[own_lam], y=[own_val], mode="markers", name="GCV minimum" if is_tol else "own optimum",
                    marker={"size": 11, "symbol": "circle-open", "line": {"width": 2, "color": "#009E73"}, "color": "#009E73"},
                    hovertemplate=(f"GCV minimum: λ = {own_lam:.2g}" if is_tol else f"optimum of this spectrum: λ = {own_lam:.2g}")
                    + "<extra></extra>",
                )
            )  # fmt: skip
        if is_tol:
            fig.add_hline(
                y=own_val * (1.0 + GCV_TOLERANCE), line={"color": "#6b7280", "width": 1, "dash": "dash"},
                annotation_text=f"min + {GCV_TOLERANCE * 100:g} %", annotation_position="top left",
                annotation_font={"size": 10, "color": "#6b7280"},
            )  # fmt: skip
        y_at = float(np.interp(math.log10(chosen_lambda), np.log10(lam_f), vals_f))
        fig.add_trace(
            go.Scatter(
                x=[chosen_lambda], y=[y_at], mode="markers", name="λ in use",
                marker={"size": 12, "symbol": "diamond", "color": OKABE_ITO_PALETTE[1]},
                hovertemplate=f"λ in use: {chosen_lambda:.2g}<extra></extra>",
            )
        )  # fmt: skip
    if result is not None:
        note = lambda_in_use_text(result, search)
    else:
        note = lambda_readout(search)
        if differs and search.lambda_criterion != "gcvtol":
            note += f" · in use: {chosen_lambda:.2g} (common)"
    fig.update_layout(
        template="simple_white", plot_bgcolor="#ffffff", paper_bgcolor="#ffffff",
        font={"family": PLOT_FONT_FAMILY, "color": "#000000"}, autosize=True,
        margin={"l": 65, "r": 20, "t": 40, "b": 55}, showlegend=False,
        title={"text": f"{label}: {note}", "font": {"family": PLOT_FONT_FAMILY, "size": 13, "color": "#000000"}},
    )  # fmt: skip
    if uirevision is not None:
        fig.update_layout(uirevision=uirevision)
    fig.update_xaxes(**_axis(show_grid, type="log", title=_title("λ")))
    fig.update_yaxes(
        **_axis(show_grid, type="linear" if is_curv else "log", title=_title("L-curve curvature" if is_curv else crit)),
        nticks=5,
        exponentformat="power",
    )
    return fig
