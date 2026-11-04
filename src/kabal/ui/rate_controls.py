"""The *Current* section of the cycling controls (Phase 12b, ``docs/phase_12_rate_capability_design.md`` section 16).

Shown only when the experiment (or, in Compare, one of the selected experiments) has two or more rate steps:

* multi-select chips ``[All] [2 µA · C/145] [5 µA · C/58] … [post-rate · 1 µA · C/289]`` (Compare: the union of the steps of the selected
  experiments, matched by role and current ±5 %, so the same rate can be compared across cells);
* *Colour by* ``Cycle / Current`` (profile and dQ/dV of one experiment);
* *Cycles per step* ``All / First / Last / Pick…`` (Pick: positions inside each step, e.g. ``1, 3`` or ``last``).

It narrows voltage profiles, dQ/dV, capacity, retention and CE like Direction does. The view owns the state (plain attributes, spec
enumerations): ``rate_selected_keys`` (``core.analysis.rate.step_key``; empty = all), ``rate_cycles_per_step``, ``rate_pick``,
``rate_color_by``; this class only shows and edits it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

import panel as pn

ALL = "__all__"
#: display string -> spec enumeration
CYCLES_PER_STEP_VIEW = {"All": "all", "First": "first", "Last": "last", "Pick…": "pick"}
COLOR_BY_VIEW = {"Cycle": "cycle", "Current": "current"}

_LABEL = "<span style='font-size: 13px; font-weight: 600; color: #1c1d1f; white-space: nowrap;'>{}</span>"
#: one chip = one Toggle (a pill); the chips sit in a wrapping FlexBox, so they size and wrap correctly in a 300 px side panel too
CHIP_CSS = """
:host .bk-btn { border-radius: 999px !important; font-size: 12.5px; padding: 3px 10px; white-space: nowrap; }
:host .bk-btn.bk-active { background: #1c1d1f; color: #ffffff; border-color: #1c1d1f; }
"""


class ChipGroup:
    """Multi-select chips ``[All] [label] …``: ``options`` (label -> key) and ``value`` (selected keys, ``[ALL]`` = every step) like a
    ``CheckButtonGroup``, drawn as separate Toggle pills in a wrapping ``FlexBox``. ``on_value(new, old)`` is called after a user click."""

    def __init__(self, css: str, on_value: Callable[[list[str], list[str]], None]) -> None:
        self._on_value = on_value
        self._quiet = False
        self._options: dict[str, str] = {"All": ALL}
        self._value: list[str] = [ALL]
        self._toggles: dict[str, pn.widgets.Toggle] = {}
        self.box = pn.FlexBox(flex_wrap="wrap", gap="4px", margin=0, css_classes=[css], styles={"width": "100%"})
        self._build()

    @staticmethod
    def _width(label: str) -> int:
        return int(26 + 7.4 * len(label))

    def _build(self) -> None:
        self._toggles = {}
        widgets = []
        for label, key in self._options.items():
            t = pn.widgets.Toggle(
                name=label, value=key in self._value, button_type="default", margin=0, width=self._width(label), height=30,
                stylesheets=[CHIP_CSS], css_classes=["kabal-current-chip"],
            )  # fmt: skip
            t.param.watch(lambda e, k=key: self._clicked(k, bool(e.new)), "value")
            self._toggles[key] = t
            widgets.append(t)
        self.box.objects = widgets

    def _clicked(self, key: str, on: bool) -> None:
        if self._quiet:
            return
        old = list(self._value)
        new = [k for k in self._options.values() if (k == key and on) or (k != key and k in old)]
        self._on_value(new, old)

    @property
    def options(self) -> dict[str, str]:
        return dict(self._options)

    @options.setter
    def options(self, value: dict[str, str]) -> None:
        self._options = dict(value)
        self._value = [k for k in self._value if k in self._options.values()] or [ALL]
        self._build()

    @property
    def value(self) -> list[str]:
        return list(self._value)

    @value.setter
    def value(self, keys: list[str]) -> None:
        """Set the selection like a user would (``on_value`` is called), the way a test or a loaded spec does it."""
        old = list(self._value)
        self.show(keys)
        if list(keys) != old:
            self._on_value(list(keys), old)

    def show(self, keys: list[str]) -> None:
        """Show ``keys`` as selected without reporting it."""
        self._value = [k for k in self._options.values() if k in keys] or [ALL]
        before, self._quiet = self._quiet, True
        try:
            for k, t in self._toggles.items():
                if t.value != (k in self._value):
                    t.value = k in self._value
        finally:
            self._quiet = before


class RateHost(Protocol):
    rate_selected_keys: list[str]
    rate_cycles_per_step: str
    rate_pick: str
    rate_color_by: str


def _view_of(table: dict[str, str], value: str) -> str:
    return next((k for k, v in table.items() if v == value), next(iter(table)))


class CurrentControls:
    """Widgets of the Current section. ``compact`` lays them out in one wrapping row (the Experiment view's control bar); otherwise a
    column for the side panel. ``on_change`` is called after the host state was updated by a user edit."""

    def __init__(self, host: RateHost, on_change: Callable[[], None], *, compact: bool = False, css: str = "kabal-current") -> None:
        self.host = host
        self._on_change = on_change
        self._syncing = False
        self.options: list[tuple[str, str]] = []
        self.color_allowed = True
        self.chips = ChipGroup(f"{css}-chips", self._on_chips)
        self.color_by = pn.widgets.RadioButtonGroup(
            name="Colour by", options=list(COLOR_BY_VIEW), value=_view_of(COLOR_BY_VIEW, host.rate_color_by), button_type="default",
            css_classes=[f"{css}-colour"], margin=0,
        )  # fmt: skip
        self.cycles_per_step = pn.widgets.RadioButtonGroup(
            name="Cycles per step", options=list(CYCLES_PER_STEP_VIEW), value=_view_of(CYCLES_PER_STEP_VIEW, host.rate_cycles_per_step),
            button_type="default", css_classes=[f"{css}-cycles"], margin=0,
        )  # fmt: skip
        self.pick_input = pn.widgets.TextInput(
            placeholder="positions, e.g. 1, 3 or last", value=host.rate_pick, visible=host.rate_cycles_per_step == "pick",
            width=170, margin=0, css_classes=[f"{css}-pick"],
        )  # fmt: skip
        row = {"align-items": "center", "gap": "8px", "flex-wrap": "wrap"}
        self.color_row = pn.Row(pn.pane.HTML(_LABEL.format("Colour by"), margin=0), self.color_by, styles=row, margin=0)
        self.cycles_row = pn.Row(
            pn.pane.HTML(_LABEL.format("Cycles per step"), margin=0), self.cycles_per_step, self.pick_input, styles=row, margin=0
        )
        if compact:
            self.box = pn.Row(
                pn.pane.HTML(
                    "<span style='font-size: 14px; font-weight: 600; color: #1c1d1f; white-space: nowrap;'>Current</span>",
                    margin=(6, 4, 0, 0),
                ),
                self.chips.box, self.color_row, self.cycles_row,
                styles={"align-items": "center", "gap": "8px 14px", "flex-wrap": "wrap", "width": "100%", "flex": "1 0 100%"}, margin=0,
                css_classes=[f"{css}-bar"], visible=False, sizing_mode="stretch_width",
            )  # fmt: skip
        else:
            self.box = pn.Column(
                self.chips.box, self.color_row, self.cycles_row, styles={"gap": "8px"}, margin=0, sizing_mode="stretch_width",
                css_classes=[f"{css}-box"],
            )  # fmt: skip
        self.color_by.param.watch(self._on_color, "value")
        self.cycles_per_step.param.watch(self._on_cycles, "value")
        self.pick_input.param.watch(self._on_pick, "value")

    # ---- user edits -> host

    def _on_chips(self, new: list[str], old: list[str]) -> None:
        if self._syncing:
            return
        if ALL in new and ALL not in old:
            value = [ALL]  # "All" clicked: every step
        elif ALL in new and len(new) > 1:
            value = [k for k in new if k != ALL]  # a step clicked while All was on
        elif not new:
            value = [ALL]
        else:
            value = new
        self.chips.show(value)
        self.host.rate_selected_keys = [] if value == [ALL] else [k for k in value if k != ALL]
        self._on_change()

    def _on_color(self, event: Any) -> None:
        if self._syncing:
            return
        self.host.rate_color_by = COLOR_BY_VIEW[event.new]
        self._on_change()

    def _on_cycles(self, event: Any) -> None:
        if self._syncing:
            return
        self.host.rate_cycles_per_step = CYCLES_PER_STEP_VIEW[event.new]
        self.pick_input.visible = self.host.rate_cycles_per_step == "pick"
        self._on_change()

    def _on_pick(self, event: Any) -> None:
        if self._syncing:
            return
        self.host.rate_pick = str(event.new or "").strip()
        self._on_change()

    # ---- host -> widgets

    def _set(self, widget: Any, value: Any) -> None:
        before, self._syncing = self._syncing, True
        try:
            if widget.value != value:
                widget.value = value
        finally:
            self._syncing = before

    @property
    def available(self) -> bool:
        """True when there is something to choose (two or more steps)."""
        return len(self.options) >= 2

    def set_options(self, options: list[tuple[str, str]]) -> None:
        """The chips of the steps found ((label, key) pairs). Selected keys that no longer exist are dropped from the host state."""
        self.options = list(options)
        keys = {k for _l, k in self.options}
        kept = [k for k in self.host.rate_selected_keys if k in keys]
        if kept != list(self.host.rate_selected_keys):
            self.host.rate_selected_keys = kept
        new_options = {"All": ALL, **dict(self.options)}
        if new_options != self.chips.options:
            self.chips.options = new_options
        self.chips.show(kept or [ALL])
        if hasattr(self.box, "visible") and isinstance(self.box, pn.Row):
            self.box.visible = self.available

    def sync_from_host(self) -> None:
        h = self.host
        self.chips.show(list(h.rate_selected_keys) or [ALL])
        self._set(self.color_by, _view_of(COLOR_BY_VIEW, h.rate_color_by))
        self._set(self.cycles_per_step, _view_of(CYCLES_PER_STEP_VIEW, h.rate_cycles_per_step))
        self._set(self.pick_input, h.rate_pick)
        self.pick_input.visible = h.rate_cycles_per_step == "pick"

    def show_color(self, show: bool) -> None:
        """Colour by applies to profile / dQ/dV of one experiment only."""
        self.color_row.visible = bool(show and self.color_allowed)

    def summary(self) -> str:
        """One line for the collapsed section card."""
        h = self.host
        labels = {k: lbl for lbl, k in self.options}
        steps = "All currents" if not h.rate_selected_keys else ", ".join(labels.get(k, k) for k in h.rate_selected_keys)
        per = {"all": "", "first": " · first cycle", "last": " · last cycle", "pick": f" · cycles {h.rate_pick or '…'}"}[h.rate_cycles_per_step]
        return f"{steps}{per}"


def view_state_defaults(target: Any) -> None:
    """Give a view the Current state attributes (no restriction, colour by cycle)."""
    target.rate_selected_keys = []
    target.rate_cycles_per_step = "all"
    target.rate_pick = ""
    target.rate_color_by = "cycle"
