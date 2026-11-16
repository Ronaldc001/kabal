"""Plotly figures of XPS regions (Phase 14a). Binding energy runs from high to low (the XPS convention), intensity in counts per second."""

from __future__ import annotations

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
    fig.add_trace(
        go.Scatter(
            x=x, y=yy, mode="lines", name=label + (" − background" if bg is not None and subtract else ""),
            line={"color": get_dataset_color(0), "width": 1.5}, hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s<extra>" + label + "</extra>",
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


def build_profile_region_figure(
    be: np.ndarray,
    cycles_y: np.ndarray,
    label: str,
    source_text: str | None,
    note: str | None,
    times_s: list[float] | None = None,
    shift_eV: float = 0.0,
) -> go.Figure:
    """One region of a depth profile: one curve per sputter cycle (legend ``Sputter cycle 0 · 90 s (unverified)``), the ion source as the
    header gives it in the title, and ``note`` (the monatomic Ar⁺ caution) written in the figure under the plot."""
    from kabal.core.xps.profile import SPUTTER_CYCLE_TITLE, cycle_tick_labels

    y = np.atleast_2d(np.asarray(cycles_y, dtype=float))
    x = np.asarray(be, dtype=float) + float(shift_eV)
    ticks = cycle_tick_labels(y.shape[0], times_s)
    fig = go.Figure()
    for i, (row, tick) in enumerate(zip(y, ticks, strict=True)):
        fig.add_trace(
            go.Scatter(
                x=x, y=row, mode="lines", name=f"{SPUTTER_CYCLE_TITLE} {tick}", line={"color": get_dataset_color(i), "width": 1.5},
                hovertemplate="%{x:.2f} eV<br>%{y:.0f} c/s<extra>" + f"{SPUTTER_CYCLE_TITLE} {tick}" + "</extra>",
            )
        )  # fmt: skip
    apply_plotly_publication_theme(fig)
    title = label + (f" · sputtered with {source_text}" if source_text else "")
    fig.update_layout(title={"text": title, "font": {"size": 13}, "x": 0.02}, margin={"l": 70, "r": 20, "t": 30, "b": 90 if note else 50})
    if note:
        fig.add_annotation(
            text=note, xref="paper", yref="paper", x=0, y=-0.22, xanchor="left", yanchor="top", showarrow=False,
            font={"size": 11, "color": "#92400e"}, align="left",
        )  # fmt: skip
    lo, hi = float(np.min(x)), float(np.max(x))
    fig.update_xaxes(title_text=X_TITLE_CAL, range=[hi, lo])
    fig.update_yaxes(title_text=Y_TITLE, rangemode="tozero")
    return fig


__all__ = ["X_TITLE_CAL", "X_TITLE_RAW", "Y_TITLE", "build_profile_region_figure", "build_region_figure"]
