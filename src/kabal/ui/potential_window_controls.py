"""``Potential window [ from ] – [ to ] V vs …`` in the Plot Options of the cycling plots (2026-11-19).

Shared by the Analyze view of the Experiment view and by Compare (``ui/expanded_panel.CyclingControls``); a Dashboard panel is edited
in one of them and keeps the window in its PlotSpec (``analysis.potential_window``). Empty = every point. The window is typed in the
potential scale in force (vs reference / vs Li+/Li) and stored with that scale, so it keeps its meaning when the scale changes later.

The host keeps the state: ``potential_window_low`` / ``potential_window_high`` (volts or None) and ``potential_window_scale``; it
may offer ``window_scale_now(kind)`` (the scale the plot of ``kind`` is drawn on) and ``window_scale_label(scale)`` (the name the
notes use: ``Li-In``, ``Li+/Li``).
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.analysis.potential_window import CE_WINDOW_NOTE

logger = logging.getLogger(__name__)

TIP = (
    "Only what happens while the potential is inside this window counts: each half-cycle's capacity is the charge passed inside it "
    "(so CE, retention and the rate summary use those capacities), and profiles and dQ/dV use only the points inside it. "
    "Empty = all. In the potential scale of the plot (vs reference or vs Li+/Li)."
)
_MUTED = "font-size:12px; color:#5b5e64; line-height:1.4;"
_AMBER = "font-size:12px; color:#b45309; line-height:1.4;"


def window_scale_now(host: Any, kind: str) -> str:
    """The potential scale the host draws the plot of ``kind`` on (the project default when it does not say)."""
    fn = getattr(host, "window_scale_now", None)
    if callable(fn):
        try:
            return str(fn(kind))
        except Exception:  # a scale that cannot be read never blocks the field; logged
            logger.exception("Could not read the potential scale of the %s plot", kind)
    from kabal.ui import potential_scale as pscale

    return pscale.get_scale()


def window_scale_label(host: Any, scale: str) -> str:
    """``Li+/Li`` or the reference electrode the host plots against (``reference`` when unknown or mixed)."""
    fn = getattr(host, "window_scale_label", None)
    if callable(fn):
        try:
            return str(fn(scale))
        except Exception:  # the label is decoration; logged
            logger.exception("Could not name the potential scale %s", scale)
    from kabal.core.reference_electrode import LI_SCALE, SCALE_LI

    return LI_SCALE if scale == SCALE_LI else "reference"


class PotentialWindowControls:
    """The two fields, the scale they are in, and the notes under them."""

    def __init__(self, host: Any, on_change: Callable[[], None]) -> None:
        self.host = host
        self._on_change = on_change
        self._syncing = False
        self.kind = "profile"
        self.title = pn.pane.HTML(
            f"<div style='font-size:13px; color:#1c1d1f;' title='{html.escape(TIP)}'>Potential window</div>", margin=(6, 0, 2, 0),
        )  # fmt: skip
        common = {"value": None, "step": 0.05, "width": 82, "margin": 0, "format": "0.00"}
        self.low = pn.widgets.FloatInput(placeholder="from", css_classes=["kabal-window-from"], **common)
        self.high = pn.widgets.FloatInput(placeholder="to", css_classes=["kabal-window-to"], **common)
        self.unit = pn.pane.HTML("", margin=(6, 0, 0, 0), css_classes=["kabal-window-unit"])
        self.note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-window-note"])
        dash = pn.pane.HTML("<span style='color:#5b5e64;'>–</span>", margin=(6, 2, 0, 2))
        self.box = pn.Column(
            self.title,
            pn.Row(self.low, dash, self.high, self.unit, margin=0, styles={"align-items": "center", "gap": "4px", "flex-wrap": "nowrap"}),
            self.note,
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-potential-window"],
        )  # fmt: skip
        self.low.param.watch(self._edited, "value")
        self.high.param.watch(self._edited, "value")

    # ---- widgets -> host

    def _edited(self, _e: Any) -> None:
        if self._syncing or (callable(getattr(self.host, "controls_locked", None)) and self.host.controls_locked()):
            return
        low, high = self.low.value, self.high.value
        if low is not None and high is not None and float(low) >= float(high):
            self._show_note(f"The window is empty: {float(low):.2f} V is not below {float(high):.2f} V. Not applied.", warn=True)
            logger.warning("Potential window not applied: from %s V is not below to %s V", low, high)
            return
        h = self.host
        h.potential_window_low = None if low is None else float(low)
        h.potential_window_high = None if high is None else float(high)
        h.potential_window_scale = window_scale_now(h, self.kind)  # the scale in force when the window is typed is stored with it
        self.sync()
        self._on_change()

    # ---- host -> widgets

    def set_kind(self, kind: str) -> None:
        self.kind = kind
        self.sync()

    def sync(self) -> None:
        """Show the host's window, its scale and the notes (without reporting a change)."""
        h = self.host
        low = getattr(h, "potential_window_low", None)
        high = getattr(h, "potential_window_high", None)
        active = low is not None or high is not None
        scale = getattr(h, "potential_window_scale", None) if active else None
        scale = scale or window_scale_now(h, self.kind)
        was, self._syncing = self._syncing, True
        try:
            if self.low.value != low:
                self.low.value = low
            if self.high.value != high:
                self.high.value = high
        finally:
            self._syncing = was
        self.unit.object = f"<span style='font-size:13px; color:#1c1d1f; white-space:nowrap;'>V vs {html.escape(window_scale_label(h, scale))}</span>"
        if not active:
            self._show_note("Empty = all points.", warn=False)
            return
        lines = ["Points outside the window are ignored in every capacity, CE, retention, profile and dQ/dV."]
        if self.kind == "capacity_ce":
            lines.append(CE_WINDOW_NOTE)
        self._show_note(" ".join(lines), warn=False)

    def _show_note(self, text: str, *, warn: bool) -> None:
        self.note.object = f"<div style='{_AMBER if warn else _MUTED}'>{html.escape(text)}</div>"

    def summary(self) -> str:
        h = self.host
        low = getattr(h, "potential_window_low", None)
        high = getattr(h, "potential_window_high", None)
        if low is None and high is None:
            return ""
        from kabal.core.analysis.potential_window import PotentialWindow

        return "Window " + PotentialWindow(low, high).text(window_scale_label(h, getattr(h, "potential_window_scale", "reference")))


__all__ = ["TIP", "PotentialWindowControls", "window_scale_label", "window_scale_now"]
