"""Axis ranges in a plot's options (Phase 8d review round): X from / to, Y from / to, "Use current zoom" and "Reset".

An empty box is automatic. The ranges are part of the plot's **look** (``app_style.PlotLook``): kept per view and plot kind for the session
(like the curve colours) and stored in the PlotSpec when the plot is starred, so a ☆ panel keeps them. They are applied after the build by
the restyle (``app_style.apply_ranges``), so nothing is recomputed and an equal-axes Nyquist keeps its 1:1 scale (Plotly widens the other
axis). A log axis takes values in data units.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable

import panel as pn
import plotly.graph_objects as go

from kabal.core import plot_look as pl
from kabal.ui import app_style
from kabal.ui.app_style import StyledPlotly

logger = logging.getLogger(__name__)

_RANGE_KEY = re.compile(r"^([xy])axis\.range(?:\[(\d)\])?$")
#: the plot kinds that offer axis ranges (the request's list; others keep their own range options)
RANGE_KINDS = (
    "profile", "dqdv", "capacity_ce", "retention", "nyquist", "drt_overlay", "drt_cascade", "drt_tracking",
    "drt_heatmap", "xrd_pattern", "xrd_compare", "xrd_cascade", "xrd_diff", "xrd_processing", "xrd_peaks", "xrd_phases",
)  # fmt: skip


def _box(name: str) -> pn.widgets.TextInput:
    return pn.widgets.TextInput(name=name, placeholder="auto", width=86, margin=(0, 6, 4, 0), css_classes=["kabal-range-input"])


def parse_bound(text: str) -> tuple[float | None, bool]:
    """The value typed in a range box: (number or None for empty, ok)."""
    raw = (text or "").strip().replace(",", ".")
    if not raw:
        return None, True
    try:
        v = float(raw)
    except ValueError:
        return None, False
    return (v, True) if math.isfinite(v) else (None, False)


def zoom_ranges(pane: StyledPlotly | None) -> dict[str, list[float | None]]:
    """The ranges the browser shows now (the pane's last viewport / relayout event), in data units (a log axis is converted)."""
    if pane is None:
        return {}
    found: dict[str, list[float | None]] = {}
    for source in (getattr(pane, "relayout_data", None) or {}, getattr(pane, "viewport", None) or {}):
        for key, value in source.items():
            m = _RANGE_KEY.match(str(key))
            if not m:
                continue
            axis = m.group(1)
            pair = found.setdefault(axis, [None, None])
            if m.group(2) is None and isinstance(value, (list, tuple)) and len(value) == 2:
                pair[0], pair[1] = value[0], value[1]
            elif m.group(2) is not None:
                pair[int(m.group(2))] = value
    fig = pane.object if isinstance(pane.object, go.Figure) else (go.Figure(pane.object) if pane.object is not None else None)
    out: dict[str, list[float | None]] = {}
    for axis, (lo, hi) in found.items():
        try:
            lo_f, hi_f = float(lo), float(hi)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        layout_axis = (fig.layout.xaxis if axis == "x" else fig.layout.yaxis) if fig is not None else None
        if layout_axis is not None and layout_axis.type == "log":
            lo_f, hi_f = 10**lo_f, 10**hi_f
        out[axis] = [min(lo_f, hi_f), max(lo_f, hi_f)]
    return pl.clean_ranges(out)


class AxisRangeControls:
    """The four range boxes and the two buttons of one plot's options.

    ``pane()`` is the pane that shows the plot: its view group and plot kind name where the ranges are kept (the same key its restyle
    reads), and its last zoom is what "Use current zoom" copies."""

    def __init__(self, pane: Callable[[], StyledPlotly | None]) -> None:
        self._pane = pane
        self._syncing = False
        self.x_lo, self.x_hi, self.y_lo, self.y_hi = _box("X from"), _box("X to"), _box("Y from"), _box("Y to")
        for w in (self.x_lo, self.x_hi, self.y_lo, self.y_hi):
            w.param.watch(lambda _e: self._typed(), "value")
        self.zoom_btn = pn.widgets.Button(name="Use current zoom", margin=(0, 6, 0, 0), css_classes=["kabal-range-zoom"])
        self.zoom_btn.description = "Copy the plot's current zoom (drag a box on the plot first) into the boxes"
        self.reset_btn = pn.widgets.Button(name="Reset", margin=0, css_classes=["kabal-range-reset"])
        self.reset_btn.description = "Back to automatic ranges"
        self.zoom_btn.on_click(lambda _e: self.use_zoom())
        self.reset_btn.on_click(lambda _e: self.reset())
        self.note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-range-note"])
        self.box = pn.Column(
            pn.pane.HTML("<div style='font-size:12px; font-weight:600; color:#334155;'>Axis ranges</div>", margin=(4, 0, 2, 0)),
            pn.Row(self.x_lo, self.x_hi, margin=0), pn.Row(self.y_lo, self.y_hi, margin=0),
            pn.Row(self.zoom_btn, self.reset_btn, margin=(2, 0, 0, 0)), self.note,
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-axis-ranges"],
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

    def ranges(self) -> dict[str, list[float | None]]:
        t = self._target()
        return {k: list(v) for k, v in app_style.view_look(*t).ranges.items()} if t else {}

    def summary(self) -> str:
        return pl.ranges_text(self.ranges())

    def _pane_drawn(self, pane: StyledPlotly) -> None:
        if pane is self._pane():
            self.sync()

    def sync(self) -> None:
        """Show the stored ranges of the current plot in the boxes."""
        r = self.ranges()
        self._syncing = True
        try:
            for w, axis, end in ((self.x_lo, "x", 0), (self.x_hi, "x", 1), (self.y_lo, "y", 0), (self.y_hi, "y", 1)):
                pair = r.get(axis)
                text = pl.format_bound(pair[end]) if pair else ""
                if w.value != text:
                    w.value = text
        finally:
            self._syncing = False
        self.reset_btn.disabled = not r
        t = self._target()
        self.box.visible = t is not None and t[1] in RANGE_KINDS

    def _say(self, text: str, error: bool = False) -> None:
        colour = "#b91c1c" if error else "#64748b"
        self.note.object = f"<div style='font-size:12px; color:{colour};'>{text}</div>" if text else ""

    def _store(self, ranges: dict[str, list[float | None]]) -> None:
        t = self._target()
        if t is None:
            return
        app_style.set_view_ranges(t[0], t[1], ranges)
        self.reset_btn.disabled = not pl.clean_ranges(ranges)
        logger.info("Axis ranges of %s/%s: %s", t[0], t[1], pl.ranges_text(pl.clean_ranges(ranges)))

    # ------------------------------------------------------------------------------------------------------ actions

    def _typed(self) -> None:
        if self._syncing:
            return
        values: dict[str, list[float | None]] = {}
        for axis, lo_w, hi_w in (("x", self.x_lo, self.x_hi), ("y", self.y_lo, self.y_hi)):
            lo, ok_lo = parse_bound(lo_w.value)
            hi, ok_hi = parse_bound(hi_w.value)
            if not (ok_lo and ok_hi):
                self._say(f"'{lo_w.value if not ok_lo else hi_w.value}' is not a number.", error=True)
                return
            values[axis] = [lo, hi]
        self._say("")
        self._store(values)

    def use_zoom(self) -> None:
        """Copy the plot's current zoom into the boxes (and the plot's look)."""
        zoom = zoom_ranges(self._pane())
        if not zoom:
            self._say("Zoom the plot first (drag a box on it), then press this again.", error=True)
            return
        merged = {**self.ranges(), **zoom}
        self._store(merged)
        self.sync()
        self._say(f"Ranges set from the zoom: {pl.ranges_text(merged)}.")

    def reset(self) -> None:
        self._store({})
        self.sync()
        self._say("Automatic ranges.")
