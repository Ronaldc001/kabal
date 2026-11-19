"""The legend of a plot, edited in its options: one multi-line name field per curve with "Show in legend" and ↺, the layout of the box
(vertical / horizontal) and its position (2026-11-19: also dragged on the plot itself).

An empty field means "use the current display name" (the placeholder shows it); Enter starts a new line (a multi-line name is drawn as
several legend lines). What is set is part of the plot's **look** (``app_style.PlotLook.legends`` and ``legend_layout``): kept per
view and plot kind for the session (like the curve colours) and stored in the PlotSpec when the plot is starred, so a ☆ panel keeps it.
It is applied after the build by the restyle (``app_style.apply_legend_names`` / ``apply_legend_layout``), so it reaches the legend, the
hover and every export, and nothing is recomputed. The same look is written when the legend box is dragged on the plot or a legend name is
clicked and edited there (``StyledPlotly``): this section follows it.

The curves are the ones the Style panel lists (``app_style.curve_entries`` of the figure as built, never the restyled copy); a plot coloured
by cycle has one ``Cycle n`` curve per cycle, which are not listed (a legend name is for a dataset or a series, not a cycle). Notes (the
currents, the potential window, matched steps) are never legend entries: they are lines under the plot.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn
import plotly.graph_objects as go

from kabal.core import plot_look as pl
from kabal.ui import app_style
from kabal.ui.app_style import StyledPlotly
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.section_card import section_card

logger = logging.getLogger(__name__)

#: the most rows listed (a plot with more series shows the first ones and says so)
MAX_ROWS = 40
LAYOUTS = {"Vertical": "v", "Horizontal": "h"}
TIP = "Drag the legend box on the plot to move it; click a name in the legend to edit it there. Enter = a new line in a name."


class LegendNameControls:
    """The collapsible "Legend" section of one plot's options (also in Compare's ✎ series editor). ``pane()`` is the pane that shows the
    plot (its view group and plot kind name where the look is kept, the same key its restyle reads)."""

    def __init__(self, pane: Callable[[], StyledPlotly | None], css: str = "kabal-sec-legend-names") -> None:
        self._pane = pane
        self._syncing = False
        self._signature: tuple[tuple[str, str], ...] | None = None
        self.rows: dict[str, dict[str, pn.widgets.Widget]] = {}  #: ``{curve key: {"input", "show", "reset"}}``
        self.help = pn.pane.HTML(
            f"<div style='font-size:12px; color:#64748b; line-height:1.4;'>{html.escape(TIP)}</div>", margin=(0, 0, 6, 0),
            sizing_mode="stretch_width", css_classes=["kabal-legend-help"],
        )  # fmt: skip
        self.layout = pn.widgets.RadioButtonGroup(
            name="Legend layout", options=list(LAYOUTS), value="Vertical", button_type="default", margin=(0, 0, 4, 0),
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-legend-layout"],
        )  # fmt: skip
        self.reset_position = pn.widgets.Button(name="Reset position", margin=(0, 0, 4, 8), css_classes=["kabal-legend-reset-position"])
        self.reset_position.description = "Back to where the plot puts its legend"
        self.layout.param.watch(lambda e: self._set_layout(LAYOUTS.get(str(e.new), "v")), "value")
        self.reset_position.on_click(lambda _e: self._reset_position())
        self.body = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-legend-names-body"])
        self.note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-legend-names-note"])
        self.reset_all = pn.widgets.Button(name="Reset all", margin=(4, 0, 0, 0), css_classes=["kabal-legend-names-reset-all"])
        self.reset_all.description = "Back to the display names, every entry shown, the legend where the plot puts it"
        self.reset_all.on_click(lambda _e: self._reset_all())
        self.box = section_card(
            "Legend names", self.help, pn.Row(self.layout, self.reset_position, margin=0, styles={"align-items": "center"}),
            self.body, self.reset_all, self.note, css=css, summary=lambda: self.summary(),
        )  # fmt: skip
        app_style.add_figure_listener(self._pane_drawn)
        self.sync()

    # ------------------------------------------------------------------------------------------------------ state

    def _target(self) -> tuple[str, str] | None:
        pane = self._pane()
        if pane is None or pane.style_group not in app_style.VIEW_GROUPS:
            return None
        kind = pane.effective_kind
        return (pane.style_group, kind) if kind else None

    def _look(self) -> app_style.PlotLook:
        t = self._target()
        return app_style.view_look(*t) if t else app_style.PlotLook()

    def legends(self) -> dict[str, str]:
        """The names typed for the plot shown (a copy)."""
        return dict(self._look().legends)

    def legend_layout(self) -> dict[str, Any]:
        """The legend box of the plot shown (a copy)."""
        return dict(self._look().legend_layout)

    def summary(self) -> str:
        n = len(self.legends())
        lay = self.legend_layout()
        bits = [f"{n} renamed" if n else "Display names"]
        if lay.get("hidden"):
            bits.append(f"{len(lay['hidden'])} hidden")
        if lay.get("orientation") == "h":
            bits.append("horizontal")
        if "x" in lay:
            bits.append("moved")
        return " · ".join(bits)

    def entries(self) -> list[app_style.CurveEntry]:
        """The curves the plot shown lists: its datasets / series as built (a cycle is not one)."""
        pane = self._pane()
        fig = pane.object if pane is not None else None
        if fig is None:
            return []
        try:
            if not isinstance(fig, go.Figure):
                fig = go.Figure(fig)
            return [e for e in app_style.curve_entries(fig) if not e.key.startswith("Cycle ")]
        except Exception:
            logger.exception("The curves of the plot could not be listed for the legend names")
            return []

    def _pane_drawn(self, pane: StyledPlotly) -> None:
        if pane is self._pane():
            self.sync()

    def sync(self) -> None:
        """Follow the plot shown: its curves (rows are rebuilt only when they change, so typing is never interrupted) and stored look."""
        t = self._target()
        entries = self.entries() if t is not None else []
        pane = self._pane()
        has_legend = bool(entries) or bool(pane is not None and pane.object is not None and t is not None)
        self.box.visible = has_legend
        stored = self.legends()
        lay = self.legend_layout()
        hidden = set(lay.get("hidden") or ())
        signature = tuple((e.key, e.label) for e in entries[:MAX_ROWS])
        self._syncing = True
        try:
            if signature != self._signature:
                self._signature = signature
                self._rebuild(entries[:MAX_ROWS], stored, hidden)
            else:
                for key, row in self.rows.items():
                    text = stored.get(key, "")
                    if row["input"].value != text:
                        row["input"].value = text
                    if row["show"].value != (key not in hidden):
                        row["show"].value = key not in hidden
                    row["reset"].disabled = not text
            want = "Horizontal" if lay.get("orientation") == "h" else "Vertical"
            if self.layout.value != want:
                self.layout.value = want
        finally:
            self._syncing = False
        self.reset_position.disabled = "x" not in lay
        self.reset_all.disabled = not (stored or lay)
        more = len(entries) - MAX_ROWS
        self.note.object = (
            f"<div style='font-size:12px; color:#64748b;'>{html.escape(f'{more} more curves are not listed.')}</div>" if more > 0 else ""
        )

    def _rebuild(self, entries: list[app_style.CurveEntry], stored: dict[str, str], hidden: set[str]) -> None:
        self.rows = {}
        children: list[pn.viewable.Viewable] = []
        for e in entries:
            label = e.label if not e.group_label else f"{e.group_label} · {e.label}"
            inp = pn.widgets.TextAreaInput(
                name=label, value=stored.get(e.key, ""), placeholder=label, sizing_mode="stretch_width", margin=(0, 4, 2, 0), rows=1,
                auto_grow=True, max_rows=pl.MAX_LEGEND_LINES, css_classes=["kabal-legend-name-input"],
            )  # fmt: skip
            inp.description = "Empty = the current display name; Enter = a new line"
            show = pn.widgets.Checkbox(name="Show in legend", value=e.key not in hidden, margin=(0, 8, 4, 0), css_classes=["kabal-legend-show"])
            reset = pn.widgets.Button(
                name="↺", width=34, margin=(18, 0, 2, 0), disabled=e.key not in stored, css_classes=["kabal-legend-name-reset"],
            )  # fmt: skip
            reset.description = "Back to the display name"
            inp.param.watch(lambda ev, k=e.key: self._typed(k, ev.new), "value")
            show.param.watch(lambda ev, k=e.key: self._shown(k, bool(ev.new)), "value")
            reset.on_click(lambda _ev, k=e.key: self._reset_one(k))
            self.rows[e.key] = {"input": inp, "show": show, "reset": reset}
            children.append(pn.Column(pn.Row(inp, reset, margin=0, sizing_mode="stretch_width"), show, margin=0, sizing_mode="stretch_width"))
        self.body.objects = children

    # ------------------------------------------------------------------------------------------------------ actions

    def _write(self, **changes: Any) -> None:
        t = self._target()
        if t is None:
            return
        app_style.set_view_look(t[0], t[1], self._look().replace(**changes))
        logger.info("Legend of %s/%s changed: %s", t[0], t[1], ", ".join(changes))
        self.sync()

    def _store(self, legends: dict[str, str]) -> None:
        self._write(legends=pl.clean_legend_names(legends))

    def _typed(self, key: str, text: str | None) -> None:
        if self._syncing:
            return
        legends = self.legends()
        value = pl.clean_legend_name(str(text or ""))
        if value:
            legends[key] = value
        else:
            legends.pop(key, None)
        self._store(legends)

    def _shown(self, key: str, show: bool) -> None:
        if self._syncing:
            return
        lay = self.legend_layout()
        hidden = set(lay.get("hidden") or ())
        (hidden.discard if show else hidden.add)(key)
        lay["hidden"] = sorted(hidden)
        self._write(legend_layout=lay)

    def _set_layout(self, orientation: str) -> None:
        if self._syncing:
            return
        lay = self.legend_layout()
        if orientation == "v":
            lay.pop("orientation", None)  # vertical is how the plots are built
        else:
            lay["orientation"] = orientation
        self._write(legend_layout=lay)

    def _reset_position(self) -> None:
        lay = {k: v for k, v in self.legend_layout().items() if k not in ("x", "y", "xanchor", "yanchor")}
        self._write(legend_layout=lay)

    def _reset_one(self, key: str) -> None:
        legends = self.legends()
        legends.pop(key, None)
        self._store(legends)

    def _reset_all(self) -> None:
        self._write(legends={}, legend_layout={})
