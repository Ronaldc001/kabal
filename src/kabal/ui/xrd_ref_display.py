"""The reference-panel controls (round 1123i), shared by Compare and the XRD workspace's Phases tab: "Stick height ×", "Stick scale"
Linear | √ | Log, "Minimum stick height" (% of the row), "Panel height" Small | Medium | Large, and the guide lines (per phase, off by
default, above X % of the phase's strongest reflection). The values travel in the PlotSpec display (``core.xrd.stick_display``)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xrd.stick_display import DEFAULT_GUIDE_PCT, DEFAULT_MIN_PCT, PANEL_HEIGHT_LABELS, STICK_SCALE_LABELS
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS


class RefDisplayControls:
    """Widgets of the reference panel; ``on_change`` redraws. ``box`` goes into the host's Reference phases section."""

    def __init__(self, on_change: Callable[[], None], css: str = "kabal-xrd-refdisp") -> None:
        self._on_change = on_change
        self._silent = False
        w = {"margin": 0, "sizing_mode": "stretch_width"}
        self.height = pn.widgets.FloatInput(
            name="Stick height ×", value=1.0, start=1.0, end=10.0, step=0.5, css_classes=[f"{css}-height"],
            description="Every stick × this factor, clipped to its row (weak reflections become readable).", **w,
        )  # fmt: skip
        self.scale = pn.widgets.RadioButtonGroup(
            name="Stick scale", options=dict(STICK_SCALE_LABELS), value="linear", button_type="default", stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
            css_classes=[f"{css}-scale"], **w,
        )  # fmt: skip
        self.min_height = pn.widgets.FloatInput(
            name="Minimum stick height (% of row)", value=DEFAULT_MIN_PCT, start=0.0, end=100.0, step=5.0, css_classes=[f"{css}-min"],
            description="No reflection is drawn shorter than this.", **w,
        )  # fmt: skip
        self.panel = pn.widgets.RadioButtonGroup(
            name="Panel height", options=dict(PANEL_HEIGHT_LABELS), value="medium", button_type="default", stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
            css_classes=[f"{css}-panel"], **w,
        )  # fmt: skip
        self.guides = pn.widgets.MultiChoice(
            name="Guide lines", options={}, value=[], css_classes=[f"{css}-guides"],
            description="A thin dashed line in the phase colour at each of its reflections, through the whole plot, under the traces.", **w,
        )  # fmt: skip
        self.guide_pct = pn.widgets.FloatInput(
            name="Guide lines above (% of the strongest)", value=DEFAULT_GUIDE_PCT, start=0.0, end=100.0, step=1.0,
            css_classes=[f"{css}-guide-pct"], **w,
        )  # fmt: skip
        head = lambda text: pn.pane.HTML(f"<div style='font-size:12px;font-weight:600;color:#475569;'>{text}</div>", margin=0)
        self.box = pn.Column(
            head("Stick scale"), self.scale, self.height, self.min_height, head("Panel height"), self.panel, self.guides, self.guide_pct,
            margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=[css], styles={"gap": "4px"},
        )  # fmt: skip
        for wd in (self.height, self.scale, self.min_height, self.panel, self.guides, self.guide_pct):
            wd.param.watch(self._changed, "value")

    def _changed(self, _event: Any) -> None:
        if not self._silent:
            self._on_change()

    def set_phases(self, options: dict[str, str]) -> None:
        """The checked references (label -> id): the choices of "Guide lines" (a phase no longer checked loses its guide lines)."""
        self._silent = True
        try:
            self.guides.options = dict(options)
            self.guides.value = [v for v in self.guides.value if v in options.values()]
        finally:
            self._silent = False

    def settings(self) -> dict[str, Any]:
        """The PlotSpec display fields."""
        return {
            "stick_height": float(self.height.value or 1.0), "stick_scale": self.scale.value or "linear",
            "stick_min": float(self.min_height.value if self.min_height.value is not None else DEFAULT_MIN_PCT),
            "panel_height": self.panel.value or "medium", "guides": list(self.guides.value),
            "guide_pct": float(self.guide_pct.value if self.guide_pct.value is not None else DEFAULT_GUIDE_PCT),
        }  # fmt: skip

    def apply(self, d: dict[str, Any] | None) -> None:
        """Show a panel's settings (no redraw; a panel saved before 1123i: the defaults)."""
        from kabal.core.xrd.stick_display import ref_display_of

        disp = ref_display_of(d)
        self._silent = True
        try:
            self.height.value, self.scale.value, self.min_height.value = disp.height, disp.scale, disp.min_pct
            self.panel.value, self.guide_pct.value = disp.panel, disp.guide_pct
            opts = dict(self.guides.options) if isinstance(self.guides.options, dict) else {}
            extra = {g: g for g in disp.guides if g not in opts.values()}  # kept until the phases are set again
            self.guides.options = {**opts, **extra}
            self.guides.value = list(disp.guides)
        finally:
            self._silent = False


__all__ = ["RefDisplayControls"]
