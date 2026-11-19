"""Axis ticks in the Style panel (2026-11-19): per plot and per axis (X and Y) the tick step, the first tick, minor ticks and the number
format.

What is set here is part of the plot's **look** (``app_style.PlotLook.ticks``, ``core.ticks``): kept per view and plot kind for the session
and stored in the PlotSpec (``axis_ticks``) when the plot is starred, so a ☆ panel keeps it; on the Dashboard it is stored in the panel's
PlotSpec at once. It is applied after the build by the restyle (``app_style.apply_axis_ticks``), so it also reaches every export and
nothing is recomputed. Only what differs from automatic is stored. The main x / y axis of the plot is the one that is set (a second y
axis keeps its own); a log axis takes the step in decades.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core import ticks as tk

logger = logging.getLogger(__name__)

MODE_AUTO, MODE_EVERY = "Auto", "Every"
MINOR_TEMPLATE, MINOR_ON, MINOR_OFF = "As template", "On", "Off"
MINOR_CHOICES: dict[str, bool | None] = {MINOR_TEMPLATE: None, MINOR_ON: True, MINOR_OFF: False}
FORMAT_CHOICES: dict[str, str] = {label: key for key, label in tk.FORMAT_LABELS.items()}
AXIS_TITLES = {"x": "X axis", "y": "Y axis"}


class _AxisWidgets:
    """The five widgets of one axis."""

    def __init__(self, axis: str, on_change: Callable[[str], None]) -> None:
        self.axis = axis
        css = f"kabal-ticks-{axis}"
        self.mode = pn.widgets.RadioButtonGroup(
            options=[MODE_AUTO, MODE_EVERY], value=MODE_AUTO, button_style="outline", sizing_mode="stretch_width", margin=(0, 4, 4, 0),
            css_classes=[f"{css}-mode"],
        )  # fmt: skip
        num = {"value": None, "sizing_mode": "stretch_width", "margin": (0, 4, 4, 0)}
        self.every = pn.widgets.FloatInput(name="Every", placeholder="step", step=0.1, css_classes=[f"{css}-every"], **num)
        self.start = pn.widgets.FloatInput(name="Start at", placeholder="auto", step=0.1, css_classes=[f"{css}-start"], **num)
        self.minor = pn.widgets.Select(
            name="Minor ticks", options=list(MINOR_CHOICES), value=MINOR_TEMPLATE, sizing_mode="stretch_width", margin=(0, 4, 4, 0),
            css_classes=[f"{css}-minor"],
        )  # fmt: skip
        self.fmt = pn.widgets.Select(
            name="Number format", options=list(FORMAT_CHOICES), value=tk.FORMAT_LABELS["auto"], sizing_mode="stretch_width",
            margin=(0, 4, 4, 0), css_classes=[f"{css}-format"],
        )  # fmt: skip
        self.every.description = "The distance between two labelled ticks, in the axis units (decades on a log axis)"
        self.start.description = "Where the ticks start (empty = at zero); needs a step"
        for w in (self.mode, self.every, self.start, self.minor, self.fmt):
            w.param.watch(lambda _e, a=axis: on_change(a), "value")
        self.panel = pn.Column(
            pn.pane.HTML(f"<div style='font-size:12px; font-weight:600; color:#334155;'>{AXIS_TITLES[axis]}</div>", margin=(4, 0, 2, 0)),
            self.mode, self.every, self.start, self.minor, self.fmt, margin=0, sizing_mode="stretch_width",
            css_classes=[f"kabal-ticks-axis-{axis}"],
        )  # fmt: skip

    def show(self, t: dict[str, Any], keep_mode: bool = False) -> None:
        """Put the stored settings of this axis in the widgets. ``keep_mode``: an axis set to Every without a step yet stays on Every."""
        every = t.get("every")
        if every or not keep_mode:
            self.mode.value = MODE_EVERY if every else MODE_AUTO
        if self.mode.value == MODE_EVERY or not keep_mode:
            self.every.value = every
            self.start.value = t.get("start")
        self.minor.value = next((k for k, v in MINOR_CHOICES.items() if v == t.get("minor")), MINOR_TEMPLATE)
        self.fmt.value = tk.FORMAT_LABELS[t.get("format", "auto")]

    def read(self) -> dict[str, Any]:
        """The settings the widgets hold (cleaned: only what differs from automatic)."""
        every = self.every.value if self.mode.value == MODE_EVERY else None
        return tk.clean_axis_ticks({
            "every": every, "start": self.start.value if every else None, "minor": MINOR_CHOICES[self.minor.value],
            "format": FORMAT_CHOICES[self.fmt.value],
        })  # fmt: skip


class TickControls:
    """The "Axis ticks" section of the Style panel.

    ``read()`` returns the ticks stored for the selected plot (``{axis: settings}``) and ``write(ticks)`` stores them for it; both are
    given by the panel (a view's plot or a dashboard panel). ``set_plots`` fills the plot list (``{label: key}``)."""

    def __init__(self, read: Callable[[str], dict[str, dict[str, Any]]], write: Callable[[str, dict[str, dict[str, Any]]], None]) -> None:
        self._read, self._write = read, write
        self._syncing = False
        self.plot_select = pn.widgets.Select(name="", options={}, sizing_mode="stretch_width", margin=(2, 0, 4, 0), css_classes=["kabal-ticks-plot"])
        self.plot_select.param.watch(lambda _e: None if self._syncing else self.sync(), "value")
        self.x = _AxisWidgets("x", self._changed)
        self.y = _AxisWidgets("y", self._changed)
        self.summary = pn.pane.HTML("", margin=(0, 0, 2, 0), sizing_mode="stretch_width", css_classes=["kabal-ticks-summary"])
        self.reset_btn = pn.widgets.Button(name="Reset ticks of this plot", sizing_mode="stretch_width", margin=(4, 0, 0, 0), css_classes=["kabal-ticks-reset"])
        self.reset_btn.on_click(lambda _e: self._store({}))
        self.note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-ticks-note"])
        self.box = pn.Column(
            pn.pane.HTML("<div style='font-size:12px; font-weight:600; color:#334155;'>Plot</div>", margin=(4, 0, 0, 0)), self.plot_select,
            pn.GridBox(self.x.panel, self.y.panel, ncols=2, margin=0, sizing_mode="stretch_width"),
            self.summary, self.reset_btn, self.note,
            visible=False, margin=0, sizing_mode="stretch_width", css_classes=["kabal-style-ticks"],
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------------------ state

    @property
    def key(self) -> str | None:
        return self.plot_select.value or None

    def set_plots(self, options: dict[str, str]) -> None:
        """The plots of the current view (``{label: key}``); the selection is kept when that plot is still there."""
        self._syncing = True
        try:
            keep = self.plot_select.value
            self.plot_select.options = options
            self.plot_select.value = keep if keep in options.values() else (next(iter(options.values())) if options else None)
        finally:
            self._syncing = False
        self.sync()

    def ticks(self) -> dict[str, dict[str, Any]]:
        key = self.key
        return tk.clean_ticks(self._read(key)) if key else {}

    def sync(self, keep_mode: bool = False) -> None:
        """Show the stored ticks of the selected plot in the widgets (``keep_mode``: the Auto / Every choice stays as the user set it)."""
        ticks = self.ticks()
        self._syncing = True
        try:
            for w in (self.x, self.y):
                w.show(ticks.get(w.axis, {}), keep_mode)
        finally:
            self._syncing = False
        has_plot = self.key is not None
        for w in (self.x, self.y):
            for widget in (w.mode, w.minor, w.fmt):
                widget.disabled = not has_plot
            w.every.disabled = w.start.disabled = not has_plot or w.mode.value != MODE_EVERY
        self.reset_btn.disabled = not ticks
        self.summary.object = f"<div style='font-size:12px; color:#64748b;'>{html.escape(tk.ticks_text(ticks))}</div>" if has_plot else ""
        self.note.object = (
            "" if has_plot else "<div style='font-size:12px; color:#5b5e64;'>No plot is shown in this view.</div>"
        )

    # ------------------------------------------------------------------------------------------------------ actions

    def _store(self, ticks: dict[str, dict[str, Any]], keep_mode: bool = False) -> None:
        key = self.key
        if key is None:
            return
        clean = tk.clean_ticks(ticks)
        self._write(key, clean)
        logger.info("Axis ticks of %s: %s", key, tk.ticks_text(clean))
        self.sync(keep_mode)

    def _changed(self, axis: str) -> None:
        if self._syncing:
            return
        w = self.x if axis == "x" else self.y
        self._store({**self.ticks(), axis: w.read()}, keep_mode=True)
        if w.mode.value == MODE_EVERY and not (w.every.value and w.every.value > 0):
            # "Every" with no step yet: the radio stays on Every and waits for the number (nothing of the step is stored)
            self.note.object = "<div style='font-size:12px; color:#64748b;'>Type a step (a number above 0).</div>"
