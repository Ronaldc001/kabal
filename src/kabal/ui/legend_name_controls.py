"""Legend names in a plot's options: one text field per curve (dataset / series) of the plot shown, with a ↺ reset per row.

An empty field means "use the current display name" (the placeholder shows it). What is typed is part of the plot's **look**
(``app_style.PlotLook.legends``): kept per view and plot kind for the session (like the curve colours) and stored in the PlotSpec when the
plot is starred, so a ☆ panel keeps it. The names are applied after the build by the restyle (``app_style.apply_legend_names``), so they
reach the legend, the hover and every export that goes through the restyle, and nothing is recomputed.

The curves are the ones the Style panel lists (``app_style.curve_entries`` of the figure as built, never the restyled copy); a plot coloured
by cycle has one ``Cycle n`` curve per cycle, which are not listed (a legend name is for a dataset or a series, not a cycle).
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable

import panel as pn
import plotly.graph_objects as go

from kabal.core import plot_look as pl
from kabal.ui import app_style
from kabal.ui.app_style import StyledPlotly
from kabal.ui.section_card import section_card

logger = logging.getLogger(__name__)

#: the most rows listed (a plot with more series shows the first ones and says so)
MAX_ROWS = 40


class LegendNameControls:
    """The collapsible "Legend names" section of one plot's options. ``pane()`` is the pane that shows the plot (its view group and plot
    kind name where the names are kept, the same key its restyle reads)."""

    def __init__(self, pane: Callable[[], StyledPlotly | None]) -> None:
        self._pane = pane
        self._syncing = False
        self._signature: tuple[tuple[str, str], ...] | None = None
        self.rows: dict[str, dict[str, pn.widgets.Widget]] = {}  #: ``{curve key: {"input", "reset"}}``
        self.body = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-legend-names-body"])
        self.note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-legend-names-note"])
        self.reset_all = pn.widgets.Button(name="Reset all", margin=(4, 0, 0, 0), css_classes=["kabal-legend-names-reset-all"])
        self.reset_all.description = "Back to the display names for every curve of this plot"
        self.reset_all.on_click(lambda _e: self._store({}))
        self.box = section_card(
            "Legend names", self.body, self.reset_all, self.note, css="kabal-sec-legend-names",
            summary=lambda: self.summary(),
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

    def legends(self) -> dict[str, str]:
        """The names typed for the plot shown (a copy)."""
        t = self._target()
        return dict(app_style.view_look(*t).legends) if t else {}

    def summary(self) -> str:
        n = len(self.legends())
        return f"{n} renamed" if n else "Display names"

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
        """Follow the plot shown: its curves (rows are rebuilt only when they change, so typing is never interrupted) and stored names."""
        t = self._target()
        entries = self.entries() if t is not None else []
        self.box.visible = bool(entries)
        stored = self.legends()
        signature = tuple((e.key, e.label) for e in entries[:MAX_ROWS])
        self._syncing = True
        try:
            if signature != self._signature:
                self._signature = signature
                self._rebuild(entries[:MAX_ROWS], stored)
            else:
                for key, row in self.rows.items():
                    text = stored.get(key, "")
                    if row["input"].value != text:
                        row["input"].value = text
                    row["reset"].disabled = not text
        finally:
            self._syncing = False
        self.reset_all.disabled = not stored
        more = len(entries) - MAX_ROWS
        self.note.object = (
            f"<div style='font-size:12px; color:#64748b;'>{html.escape(f'{more} more curves are not listed.')}</div>" if more > 0 else ""
        )

    def _rebuild(self, entries: list[app_style.CurveEntry], stored: dict[str, str]) -> None:
        self.rows = {}
        children: list[pn.viewable.Viewable] = []
        for e in entries:
            label = e.label if not e.group_label else f"{e.group_label} · {e.label}"
            inp = pn.widgets.TextInput(
                name=label, value=stored.get(e.key, ""), placeholder=label, sizing_mode="stretch_width", margin=(0, 4, 4, 0),
                css_classes=["kabal-legend-name-input"],
            )  # fmt: skip
            inp.description = "Empty = the current display name"
            reset = pn.widgets.Button(
                name="↺", width=34, margin=(18, 0, 4, 0), disabled=e.key not in stored, css_classes=["kabal-legend-name-reset"],
            )  # fmt: skip
            reset.description = "Back to the display name"
            inp.param.watch(lambda ev, k=e.key: self._typed(k, ev.new), "value")
            reset.on_click(lambda _ev, k=e.key: self._reset_one(k))
            self.rows[e.key] = {"input": inp, "reset": reset}
            children.append(pn.Row(inp, reset, margin=0, sizing_mode="stretch_width"))
        self.body.objects = children

    # ------------------------------------------------------------------------------------------------------ actions

    def _store(self, legends: dict[str, str]) -> None:
        t = self._target()
        if t is None:
            return
        clean = pl.clean_legend_names(legends)
        app_style.set_view_legends(t[0], t[1], clean)
        logger.info("Legend names of %s/%s: %d", t[0], t[1], len(clean))
        self.sync()

    def _typed(self, key: str, text: str | None) -> None:
        if self._syncing:
            return
        legends = self.legends()
        value = " ".join(str(text or "").split())
        if value:
            legends[key] = value
        else:
            legends.pop(key, None)
        self._store(legends)

    def _reset_one(self, key: str) -> None:
        legends = self.legends()
        legends.pop(key, None)
        self._store(legends)
