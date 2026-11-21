"""Titles & labels in the Style panel (2026-11-21): per plot, **Show plot title** (off by default: plots carry no title, the description
names the downloaded file), **X title** / **Y title**, and for a plot with a sample axis (bars or points per sample) the **Labels** selector
(State + potential | Potential only | Display name | Full name) with a collapsible **Sample labels** section (one field per sample).

What is set here is part of the plot's look (``app_style.PlotLook.text``, ``core.plot_text``): kept per view and plot kind for the session
and stored in the PlotSpec (``plot_text``) when the plot is starred; on the Dashboard in the panel's PlotSpec at once. It is applied by
the restyle (``app_style.apply_plot_text``), so it reaches every export. An axis title can also be clicked and edited on the plot in
"✎ Edit legend" mode.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn
import plotly.graph_objects as go

from kabal.core import plot_text as ptx

logger = logging.getLogger(__name__)

LABEL = "<div style='font-size:12px; font-weight:600; color:#334155;'>{}</div>"
NOTE = "<div style='font-size:12px; color:#5b5e64;'>{}</div>"
MAX_SAMPLE_FIELDS = 60


def built_axis_title(fig: go.Figure | None, letter: str) -> str:
    """The title of the main ``x`` / ``y`` axis as built (the placeholder of the field)."""
    if fig is None:
        return ""
    axis = fig.layout.xaxis if letter == "x" else fig.layout.yaxis
    return ptx.plain(axis.title.text if axis is not None and axis.title is not None else "")


class PlotTextControls:
    """The "Titles & labels" section. ``read(key)`` gives the stored texts of a plot, ``write(key, text)`` stores them, ``figure(key)``
    gives its figure as built (placeholders and the sample list); ``set_plots`` fills the plot list (``{label: key}``)."""

    def __init__(
        self,
        read: Callable[[str], dict[str, Any]],
        write: Callable[[str, dict[str, Any]], None],
        figure: Callable[[str], go.Figure | None],
    ) -> None:
        self._read, self._write, self._figure = read, write, figure
        self._syncing = False
        w = {"sizing_mode": "stretch_width", "margin": (0, 0, 4, 0)}
        self.plot_select = pn.widgets.Select(name="", options={}, css_classes=["kabal-text-plot"], **w)
        self.plot_select.param.watch(lambda _e: None if self._syncing else self.sync(), "value")
        self.show_title = pn.widgets.Checkbox(name="Show plot title", value=False, margin=(4, 0, 4, 0), css_classes=["kabal-text-show-title"])
        self.x_title = pn.widgets.TextInput(name="X title", placeholder="as built", css_classes=["kabal-text-x-title"], **w)
        self.y_title = pn.widgets.TextInput(name="Y title", placeholder="as built", css_classes=["kabal-text-y-title"], **w)
        self.label_mode = pn.widgets.Select(
            name="Sample labels", options=ptx.LABEL_MODE_LABELS, value=ptx.DEFAULT_LABEL_MODE, css_classes=["kabal-text-label-mode"], **w
        )
        self.labels_btn = pn.widgets.Button(name="▸ Edit each sample's label", sizing_mode="stretch_width", margin=(2, 0, 4, 0),
                                            css_classes=["kabal-text-labels-btn"])  # fmt: skip
        self.labels_btn.on_click(lambda _e: self._toggle_labels())
        self.labels_box = pn.Column(margin=0, sizing_mode="stretch_width", visible=False, css_classes=["kabal-text-labels"])
        self._label_inputs: dict[str, pn.widgets.TextInput] = {}
        for wd in (self.show_title, self.x_title, self.y_title, self.label_mode):
            wd.param.watch(lambda _e: None if self._syncing else self._changed(), "value")
        self.reset_btn = pn.widgets.Button(name="Reset titles & labels of this plot", sizing_mode="stretch_width", margin=(4, 0, 0, 0),
                                           css_classes=["kabal-text-reset"])  # fmt: skip
        self.reset_btn.on_click(lambda _e: self._store({}))
        self.note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-text-note"])
        self.sample_part = pn.Column(self.label_mode, self.labels_btn, self.labels_box, margin=0, sizing_mode="stretch_width", visible=False)
        self.box = pn.Column(
            pn.pane.HTML(LABEL.format("Plot"), margin=(4, 0, 0, 0)), self.plot_select, self.show_title, self.x_title, self.y_title,
            self.sample_part, self.reset_btn, self.note,
            visible=False, margin=0, sizing_mode="stretch_width", css_classes=["kabal-style-text"],
        )  # fmt: skip

    @property
    def key(self) -> str | None:
        return self.plot_select.value or None

    def set_plots(self, options: dict[str, str]) -> None:
        self._syncing = True
        try:
            keep = self.plot_select.value
            self.plot_select.options = options
            self.plot_select.value = keep if keep in options.values() else (next(iter(options.values())) if options else None)
        finally:
            self._syncing = False
        if self.box.visible:
            self.sync()

    def _fig(self) -> go.Figure | None:
        key = self.key
        if key is None:
            return None
        try:
            return self._figure(key)
        except Exception:  # a plot that cannot be read shows empty fields; logged
            logger.exception("Titles & labels: the plot %s could not be read", key)
            return None

    def sync(self) -> None:
        """Show the stored texts of the selected plot."""
        key = self.key
        text = self._read(key) if key else {}
        fig = self._fig()
        titles = text.get("axis_titles") or {}
        meta = fig.layout.meta if fig is not None and isinstance(fig.layout.meta, dict) else {}
        fixed = ptx.fixed_mode(meta)
        rows = ptx.sample_rows(meta, fixed or text.get("label_mode") or ptx.DEFAULT_LABEL_MODE)
        self._syncing = True
        try:
            self.show_title.value = bool(text.get("show_title"))
            self.x_title.placeholder = built_axis_title(fig, "x") or "none"
            self.y_title.placeholder = built_axis_title(fig, "y") or "none"
            self.x_title.value = titles.get("x") or titles.get("xaxis") or ""
            self.y_title.value = titles.get("y") or titles.get("yaxis") or ""
            self.label_mode.value = text.get("label_mode") or ptx.DEFAULT_LABEL_MODE
        finally:
            self._syncing = False
        self.sample_part.visible = bool(rows)
        self.label_mode.visible = fixed is None  # the plot's own control chooses the mode (XRD cascade / heatmap)
        self._build_label_rows(rows, text.get("sample_labels") or {})
        for wd in (self.show_title, self.x_title, self.y_title, self.label_mode, self.reset_btn):
            wd.disabled = key is None
        self.reset_btn.disabled = key is None or not text
        desc = ptx.plain(fig.layout.title.text) if fig is not None and fig.layout.title is not None else ""
        self.note.object = NOTE.format(
            (f"File name of an export: <b>{html.escape(ptx.file_stem(desc))}</b>. " if desc else "")
            + "In “✎ Edit legend” mode a click on an axis title edits it on the plot."
        )

    def _build_label_rows(self, rows: list[tuple[str, str]], typed: dict[str, str]) -> None:
        self._label_inputs = {}
        widgets = []
        for key, label in rows[:MAX_SAMPLE_FIELDS]:
            inp = pn.widgets.TextInput(name="", value=typed.get(key, ""), placeholder=ptx.plain(label), sizing_mode="stretch_width",
                                       margin=(0, 0, 2, 0), css_classes=["kabal-text-sample-label"])  # fmt: skip
            inp.param.watch(lambda _e: None if self._syncing else self._changed(), "value")
            self._label_inputs[key] = inp
            widgets.append(inp)
        if len(rows) > MAX_SAMPLE_FIELDS:
            widgets.append(pn.pane.HTML(NOTE.format(f"The first {MAX_SAMPLE_FIELDS} of {len(rows)} samples are listed."), margin=0))
        self.labels_box.objects = widgets
        self.labels_btn.name = ("▾ " if self.labels_box.visible else "▸ ") + f"Edit each sample's label ({len(rows)})"

    def _toggle_labels(self) -> None:
        self.labels_box.visible = not self.labels_box.visible
        self.labels_btn.name = ("▾ " if self.labels_box.visible else "▸ ") + self.labels_btn.name[2:]

    def read_widgets(self) -> dict[str, Any]:
        """The texts the widgets hold (cleaned); axis titles typed in the fields apply to every axis of that letter with a title."""
        key = self.key
        stored = self._read(key) if key else {}
        titles = {k: v for k, v in (stored.get("axis_titles") or {}).items() if k not in ("x", "y", "xaxis", "yaxis")}
        if self.x_title.value.strip():
            titles["x"] = self.x_title.value
        if self.y_title.value.strip():
            titles["y"] = self.y_title.value
        labels = {k: w.value for k, w in self._label_inputs.items() if w.value.strip()}
        return ptx.clean_plot_text({
            "show_title": bool(self.show_title.value), "axis_titles": titles, "label_mode": self.label_mode.value, "sample_labels": labels,
        })  # fmt: skip

    def _changed(self) -> None:
        self._store(self.read_widgets(), resync=False)
        fig = self._fig()
        meta = fig.layout.meta if fig is not None and isinstance(fig.layout.meta, dict) else {}
        rows = dict(ptx.sample_rows(meta, ptx.fixed_mode(meta) or self.label_mode.value))
        for key, inp in self._label_inputs.items():  # the placeholders follow the chosen label mode
            inp.placeholder = ptx.plain(rows.get(key, inp.placeholder))

    def _store(self, text: dict[str, Any], resync: bool = True) -> None:
        key = self.key
        if key is None:
            return
        try:
            self._write(key, text)
        except Exception:  # shown in the note, never silent
            logger.exception("Titles & labels of %s could not be stored", key)
            self.note.object = NOTE.format("The titles and labels could not be stored (see the log).")
            return
        self.reset_btn.disabled = not text
        if resync:
            self.sync()


__all__ = ["PlotTextControls", "built_axis_title"]
