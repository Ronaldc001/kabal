"""The "Semi-quantification" card under the XRD Compare plot (2026-11-20): from "Identify peaks", how the diffracted signal of each scan
is shared among the identified phases (``core.xrd.semiquant``). **Never wt%**: the card always shows :data:`core.xrd.semiquant.LABEL`.

* **Phase signal share**: per scan, each phase's summed area of matched, unambiguous peaks ÷ the total matched area (stacked bars, or
  against the reaction path / the potential, ±1σ).
* **Relative to internal standard**: the same areas ÷ the area of the phase chosen as "Internal standard" in the Identify peaks controls
  (grouped bars, or against the reaction path / the potential, ±1σ).
"""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import panel as pn
import plotly.graph_objects as go

from kabal.core.typeset import typeset
from kabal.core.xrd.semiquant import LABEL, ScanSignals
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.section_card import NO_SHRINK, section_card

logger = logging.getLogger(__name__)

MODE_LABELS = {"Phase signal share": "share", "Relative to internal standard": "standard"}
X_LABELS = {"Bars per scan": "bars", "vs reaction path": "path", "vs potential": "potential"}
PLOT_HEIGHT = 340


@dataclass(frozen=True)
class SqColumn:
    """One scan of the series, in the reaction-path order: its id, its label ("D 0.50 V"), its potential (None without one), its
    signals (None when it was not identified)."""

    scan_id: str
    label: str
    potential: float | None
    signals: ScanSignals | None


def series_values(
    columns: list[SqColumn], mode: str, standard: str | None
) -> tuple[list[tuple[str, str]], dict[str, list[tuple[float, float | None] | None]]]:
    """``([(phase key, name)], {key: [(value, 1σ) or None per column]})``. Share in %, the standard ratio as is; the phases in the order
    they first appear (known first, as ranked). In ``standard`` mode the standard itself is left out (it is 1 by definition)."""
    phases: list[tuple[str, str]] = []
    for col in columns:
        for p in col.signals.phases if col.signals else []:
            if all(p.key != k for k, _n in phases):
                phases.append((p.key, p.name))
    if mode == "standard":
        phases = [(k, n) for k, n in phases if k != standard]
    values: dict[str, list[tuple[float, float | None] | None]] = {}
    for key, _name in phases:
        row: list[tuple[float, float | None] | None] = []
        for col in columns:
            got = None
            if col.signals is not None:
                if mode == "share":
                    s = col.signals.share(key)
                    got = (100.0 * s[0], None if s[1] is None else 100.0 * s[1]) if s else None
                elif standard:
                    got = col.signals.relative(key, standard)
            row.append(got)
        values[key] = row
    return phases, values


def build_semiquant_figure(
    columns: list[SqColumn], mode: str, x_mode: str, styles: dict[str, tuple[str, str]], standard_name: str | None, standard: str | None,
    potential_title: str = "Potential (V)",
) -> tuple[go.Figure, list[str]]:  # fmt: skip
    """The semi-quantification plot and its notes (scans left out, nothing to show)."""
    notes: list[str] = []
    fig = go.Figure()
    phases, values = series_values(columns, mode, standard)
    unit = "Phase signal share (%)" if mode == "share" else f"Area ÷ area of {standard_name or 'the internal standard'}"
    xs: list[Any]
    keep = list(range(len(columns)))
    if x_mode == "potential":
        keep = [i for i, c in enumerate(columns) if c.potential is not None]
        dropped = [columns[i].label for i in range(len(columns)) if i not in keep]
        if dropped:
            notes.append("No potential, left out of “vs potential”: " + ", ".join(dropped))
        xs = [columns[i].potential for i in keep]
    elif x_mode == "path":
        xs = list(range(len(keep)))
    else:
        xs = [columns[i].label for i in keep]
    for key, name in phases:
        color = styles.get(key, ("#475569", "circle"))[0]
        vals = [values[key][i] for i in keep]
        y = [v[0] if v else None for v in vals]
        err = [v[1] if (v and v[1] is not None) else 0.0 for v in vals]
        hover = [
            f"{html.escape(name)}<br>{columns[i].label}: " + ("—" if v is None else f"{v[0]:.3g}" + (f" ± {v[1]:.2g}" if v[1] is not None else ""))
            + (" %" if mode == "share" and v is not None else "")
            for i, v in zip(keep, vals, strict=True)
        ]  # fmt: skip
        common = {"name": typeset(name), "hovertext": hover, "hoverinfo": "text", "meta": {"kabal_semiquant": key}, "showlegend": True}
        if x_mode == "bars":
            fig.add_trace(go.Bar(x=xs, y=y, marker_color=color, error_y=None if mode == "share" else {"type": "data", "array": err, "visible": True},
                                 **common))  # fmt: skip
        else:
            fig.add_trace(go.Scatter(x=xs, y=y, mode="lines+markers" if x_mode == "path" else "markers", line={"color": color},
                                     marker={"color": color, "size": 8, "symbol": styles.get(key, ("", "circle"))[1]},
                                     error_y={"type": "data", "array": err, "visible": True}, connectgaps=False, **common))  # fmt: skip
    if not phases:
        notes.append("No phase other than the internal standard reaches the score threshold in the scans shown." if mode == "standard"
                     else "No phase reaches the score threshold in the scans shown (or none was identified).")  # fmt: skip
    layout: dict[str, Any] = {
        "height": PLOT_HEIGHT, "margin": {"l": 70, "r": 20, "t": 46, "b": 60}, "template": "simple_white",
        "title": {"text": "Semi-quantitative: trends only; not wt%", "font": {"size": 13, "color": "#92400e"}, "x": 0.0, "xanchor": "left"},
        "yaxis": {"title": {"text": unit}, "rangemode": "tozero"}, "legend": {"orientation": "h", "y": -0.25},
        "barmode": "stack" if mode == "share" else "group",
    }  # fmt: skip
    if x_mode == "path":
        layout["xaxis"] = {"title": {"text": "Reaction path"}, "tickmode": "array", "tickvals": xs, "ticktext": [columns[i].label for i in keep]}
    elif x_mode == "potential":
        layout["xaxis"] = {"title": {"text": potential_title}}
    else:
        layout["xaxis"] = {"title": {"text": "Scan (reaction path order)"}, "type": "category"}
    fig.update_layout(**layout)
    return fig, notes


def table_html(columns: list[SqColumn], mode: str, standard: str | None, standard_name: str | None) -> str:
    """Scans (rows) × phases: the value ±1σ; the peaks used and left out in each cell's tooltip."""
    phases, values = series_values(columns, mode, standard)
    if not phases:
        return ""
    unit = " %" if mode == "share" else ""
    head = "".join(f"<th style='text-align:right;padding:2px 6px;border-bottom:1px solid #cbd5e1;'>{typeset(html.escape(n))}</th>"
                   for _k, n in phases)  # fmt: skip
    rows = []
    for i, col in enumerate(columns):
        cells = []
        for key, _n in phases:
            v = values[key][i]
            p = col.signals.get(key) if col.signals else None
            tip = ""
            if p is not None:
                tip = (f"{len(p.peaks)} peak(s) summed: " + ", ".join(f"{t:.2f}°" for t in p.peaks)
                       + (f"; {p.left_out} matched peak(s) left out (ambiguous or no area)" if p.left_out else ""))  # fmt: skip
            text = "—" if v is None else (f"{v[0]:.3g}" + (f" ± {v[1]:.2g}" if v[1] is not None and math.isfinite(v[1]) else "") + unit)
            cells.append(f"<td style='text-align:right;padding:2px 6px;' title='{html.escape(tip, quote=True)}'>{text}</td>")
        rows.append(f"<tr><td style='padding:2px 6px;'>{html.escape(col.label)}</td>{''.join(cells)}</tr>")
    what = "Phase signal share (±1σ)" if mode == "share" else f"Area ÷ area of {html.escape(standard_name or '')} (±1σ)"
    return (f"<table class='kabal-xrd-sq-table' style='border-collapse:collapse;font-size:12px;margin-top:4px;'><thead><tr>"
            f"<th style='text-align:left;padding:2px 6px;border-bottom:1px solid #cbd5e1;'>{what}</th>"
            + head + "</tr></thead><tbody>" + "".join(rows) + "</tbody></table>")  # fmt: skip


class SemiQuantCard:
    """The collapsible "Semi-quantification" card: its controls, the not-wt% label, warnings, the plot and the table. ``on_change`` is
    called when its controls change (the host shows the last results again; nothing is recomputed)."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        self._on_change = on_change
        self._silent = False
        self.mode = pn.widgets.RadioButtonGroup(
            name="Show", options=MODE_LABELS, value="share", button_type="default", stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
            css_classes=["kabal-xrd-sq-mode"], margin=0, width=420,
        )  # fmt: skip
        self.x = pn.widgets.Select(name="", options=X_LABELS, value="bars", css_classes=["kabal-xrd-sq-x"], margin=0, width=180)
        self.label = pn.pane.HTML(
            f"<div class='kabal-xrd-sq-label-text' style='font-size:12px;font-weight:600;color:#92400e;background:#fef3c7;border-radius:4px;"
            f"padding:4px 8px;'>{html.escape(LABEL)}</div>", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-sq-label"],
        )  # fmt: skip
        self.how = pn.pane.HTML(
            "<div style='font-size:11.5px;color:#475569;'>Per scan: the integrated areas (above a local straight baseline, on the "
            "baseline-corrected counts) of the peaks matched to each phase at or above the score threshold, unambiguous peaks only (a peak "
            "shared by several phases is left out of all of them); 1σ from the counts.</div>", margin=0, sizing_mode="stretch_width",
        )  # fmt: skip
        self.warn = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-sq-warn"])
        self.plot_box = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-sq-plot"], styles=dict(NO_SHRINK))
        self.table = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-sq-table-pane"])
        self.card = section_card(
            "Semi-quantification", pn.Row(self.mode, self.x, margin=0, styles={"gap": "12px", "flex-wrap": "wrap"}), self.label, self.how,
            self.warn, self.plot_box, self.table, css="kabal-xrd-cmp-sq", open=True,
            summary=lambda: f"{next(k for k, v in MODE_LABELS.items() if v == self.mode.value)} · not wt%",
        )  # fmt: skip
        for wd in (self.mode, self.x):
            wd.param.watch(lambda _e: None if self._silent else self._on_change(), "value")

    def settings(self) -> dict[str, Any]:
        return {"semiquant": self.mode.value, "semiquant_x": self.x.value}

    def apply(self, d: dict[str, Any] | None) -> None:
        d = d or {}
        self._silent = True
        try:
            self.mode.value = d.get("semiquant") if d.get("semiquant") in MODE_LABELS.values() else "share"
            self.x.value = d.get("semiquant_x") if d.get("semiquant_x") in X_LABELS.values() else "bars"
        finally:
            self._silent = False

    def show(self, columns: list[SqColumn], styles: dict[str, tuple[str, str]], standard: str | None, standard_name: str | None,
             warnings: list[str], potential_title: str = "Potential (V)") -> list[str]:  # fmt: skip
        """Draw the card for the scans in reaction-path order; returns the notes shown."""
        msgs = list(warnings)
        mode = self.mode.value
        if mode == "standard" and not standard:
            msgs.append("Choose the internal standard (Identify peaks, in the side panel) to divide by its area.")
        elif mode == "standard":
            lacking = [c.label for c in columns if c.signals is not None and not ((c.signals.get(standard) or _Zero).area > 0)]
            if lacking:
                msgs.append(f"{standard_name}: no unambiguous matched peak in " + ", ".join(lacking) + " (no ratio there).")
        try:
            fig, notes = build_semiquant_figure(columns, mode, self.x.value, styles, standard_name, standard, potential_title)
        except Exception:  # never break the comparison for this card; logged and said
            logger.exception("Semi-quantification figure failed")
            fig, notes = go.Figure(), ["The semi-quantification could not be drawn (see the log)."]
        for c in columns:
            for n in c.signals.notes if c.signals else []:
                notes.append(f"{c.label}: {n}")
        msgs.extend(notes)
        self.warn.object = "".join(
            f"<div class='kabal-xrd-sq-warn-msg' style='font-size:12px;color:#92400e;'>{html.escape(m)}</div>" for m in msgs[:10]
        )
        # a new pane each time: a Plotly pane keeps the size it was first drawn with
        self.plot_box.objects = [pn.pane.Plotly(fig, sizing_mode="stretch_width", height=PLOT_HEIGHT, margin=0,
                                                config={"displaylogo": False, "responsive": True, "displayModeBar": False},
                                                css_classes=["kabal-xrd-sq-figure"])]  # fmt: skip  (no modebar: it covered the title)
        self.table.object = table_html(columns, mode, standard, standard_name)
        return msgs


class _Zero:
    area = 0.0


__all__ = ["MODE_LABELS", "X_LABELS", "SemiQuantCard", "SqColumn", "build_semiquant_figure", "series_values", "table_html"]
