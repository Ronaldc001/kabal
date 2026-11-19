"""The *Current* section of the cycling controls (Phase 12b, ``docs/phase_12_rate_capability_design.md`` §16–17).

Shown only when the experiment (or, in Compare, one of the selected experiments) has two or more rate steps:

* multi-select chips ``[All] [2 µA · C/150] [5 µA · C/58] … [post-rate · 1 µA · C/290]``: the programmed current (EC-Lab ``.mps``) and the
  C-rate to 2 significant figures; the tooltip has the measured current and the exact C-rate. In Compare: the union of the steps of the
  selected cells, matched by C-rate (default, when every cell has 1C) or by current (*Match by*);
* *Colour by* ``Cycle / Current`` (profile and dQ/dV of one experiment).

Which cycles of each step are drawn is the Cycles control (All | First | Last | One | Pick…), applied within each selected step.

Style (``docs/ui_style.md``, "Segmented control, multi-select variant"): the chips look like the segments of Cycles / Direction / Units
(selected = filled navy with ✓, unselected = outline, same height) and wrap by chip. The view owns the state (plain attributes):
``rate_selected_keys`` (``core.analysis.rate.step_key``; empty = all), ``rate_color_by``, ``rate_match_by``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Protocol

import panel as pn

from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

ALL = "__all__"
#: display string -> spec enumeration
COLOR_BY_VIEW = {"Cycle": "cycle", "Current": "current"}
MATCH_BY_VIEW = {"C-rate": "c_rate", "Current": "current"}
#: one height for every control of the bar (the segmented groups render 31 px buttons)
CONTROL_HEIGHT_PX = 31

#: the multi-select variant of the segmented control: one Toggle per chip with the segment colours of TOGGLE_BUTTON_GROUP_CSS
CHIP_CSS = """
:host .bk-btn {
    background-color: #ffffff !important; color: #475569 !important; border: 1px solid #d1d5db !important; border-radius: 6px !important;
    font-weight: 500 !important; font-size: 0.85rem !important; box-shadow: none !important; white-space: nowrap; height: 100%;
    padding: 0 10px !important;
}
:host(:not(.kabal-chip-on)) .bk-btn:hover { background-color: #f1f5f9 !important; color: #1e293b !important; }
:host(.kabal-chip-on) .bk-btn { background-color: #1f3a5f !important; border-color: #1f3a5f !important; color: #ffffff !important; font-weight: 600 !important; }
:host(.kabal-chip-on) .bk-btn::before { content: "✓ " !important; margin-right: 3px !important; font-weight: 700 !important; color: #ffffff !important; }
"""

LABEL_HTML = "<span style='font-size: 14px; font-weight: 600; color: #1c1d1f; white-space: nowrap; line-height: 31px;'>{}</span>"


class RateHost(Protocol):
    rate_selected_keys: list[str]
    rate_color_by: str
    rate_match_by: str


def _view_of(table: dict[str, str], value: str) -> str:
    return next((k for k, v in table.items() if v == value), next(iter(table)))


def group_label(text: str) -> pn.pane.HTML:
    """The label left of a control group, on the control's line (14 px, 600, 31 px line box)."""
    return pn.pane.HTML(LABEL_HTML.format(text), margin=0, align="center", css_classes=["kabal-control-label"])


class ChipGroup:
    """Multi-select chips ``[All] [label] …``: ``options`` (label -> key) and ``value`` (selected keys, ``[ALL]`` = every step) like a
    ``CheckButtonGroup``, drawn as separate Buttons in a wrapping ``FlexBox`` (a segmented group cannot wrap in a 300 px side panel; a
    Button, unlike a Toggle, carries a tooltip). A selected chip has the CSS class ``kabal-chip-on``.
    ``on_value(new, old)`` is called after a user click."""

    def __init__(self, css: str, on_value: Callable[[list[str], list[str]], None]) -> None:
        self._on_value = on_value
        self._quiet = False
        self._options: dict[str, str] = {"All": ALL}
        self._tips: dict[str, str] = {}
        self._value: list[str] = [ALL]
        self._toggles: dict[str, pn.widgets.Button] = {}
        self.box = pn.FlexBox(flex_wrap="wrap", gap="4px", margin=0, css_classes=[css], styles={"width": "100%", "align-items": "center"})
        self._build()

    @staticmethod
    def _width(label: str) -> int:
        return int(34 + 7.3 * len(label))  # the ✓ of a selected chip included

    def _build(self) -> None:
        self._toggles = {}
        widgets = []
        for label, key in self._options.items():
            t = pn.widgets.Button(
                name=label, button_type="default", margin=0, width=self._width(label), height=CONTROL_HEIGHT_PX, stylesheets=[CHIP_CSS],
                css_classes=self._classes(key in self._value), description=self._tips.get(key) or None,
            )  # fmt: skip
            t.on_click(lambda _e, k=key: self._clicked(k, k not in self._value))
            self._toggles[key] = t
            widgets.append(t)
        self.box.objects = widgets

    @staticmethod
    def _classes(on: bool) -> list[str]:
        return ["kabal-current-chip", "kabal-chip-on"] if on else ["kabal-current-chip"]

    def is_on(self, key: str) -> bool:
        """True when the chip of ``key`` is shown selected."""
        t = self._toggles.get(key)
        return bool(t is not None and "kabal-chip-on" in t.css_classes)

    def click(self, label: str) -> None:
        """Click the chip ``label`` (tests)."""
        key = self._options[label]
        self._clicked(key, key not in self._value)

    def _clicked(self, key: str, on: bool) -> None:
        if self._quiet:
            return
        old = list(self._value)
        new = [k for k in self._options.values() if (k == key and on) or (k != key and k in old)]
        self._on_value(new, old)

    @property
    def options(self) -> dict[str, str]:
        return dict(self._options)

    def set_options(self, options: dict[str, str], tips: dict[str, str] | None = None) -> None:
        self._options = dict(options)
        self._tips = dict(tips or {})
        self._value = [k for k in self._value if k in self._options.values()] or [ALL]
        self._build()

    @property
    def tooltips(self) -> dict[str, str]:
        return dict(self._tips)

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
        for k, t in self._toggles.items():
            classes = self._classes(k in self._value)
            if t.css_classes != classes:
                t.css_classes = classes


class CurrentControls:
    """Widgets of the Current section. ``compact`` lays them out in one wrapping row (the Experiment view's control bar); otherwise a
    column for the side panel. ``show_match`` adds *Match by* (Compare). ``on_change`` is called after a user edit set the host state."""

    def __init__(
        self, host: RateHost, on_change: Callable[[], None], *, compact: bool = False, css: str = "kabal-current", show_match: bool = False
    ) -> None:
        self.host = host
        self._on_change = on_change
        self._syncing = False
        self.options: list[tuple[str, str, str]] = []
        self.color_allowed = True
        self.chips = ChipGroup(f"{css}-chips", self._on_chips)
        self.color_by = pn.widgets.RadioButtonGroup(
            name="Colour by", options=list(COLOR_BY_VIEW), value=_view_of(COLOR_BY_VIEW, host.rate_color_by), button_type="default",
            css_classes=[f"{css}-colour"], margin=0, width=170, stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip
        self.match_by = pn.widgets.RadioButtonGroup(
            name="Match by", options=list(MATCH_BY_VIEW), value=_view_of(MATCH_BY_VIEW, host.rate_match_by), button_type="default",
            css_classes=[f"{css}-match"], margin=0, width=170, stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
            description="How the steps of different cells are matched: by C-rate (needs 1C for every cell) or by current",
        )  # fmt: skip
        self.match_note = pn.pane.HTML("", margin=0, visible=False, css_classes=[f"{css}-match-note"])
        row = {"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"}
        self.color_row = pn.Row(group_label("Colour by"), self.color_by, styles=row, margin=0)
        self.match_row = pn.Row(group_label("Match by"), self.match_by, styles=row, margin=0, visible=show_match)
        if compact:
            self.box = pn.Row(
                group_label("Current"), self.chips.box, self.color_row, self.match_row,
                styles={"align-items": "center", "gap": "8px 16px", "flex-wrap": "wrap", "width": "100%", "flex": "1 0 100%"}, margin=0,
                css_classes=[f"{css}-bar"], visible=False, sizing_mode="stretch_width",
            )  # fmt: skip
            self.chips.box.styles = {**self.chips.box.styles, "width": "auto", "flex": "1 1 auto"}
        else:
            self.box = pn.Column(
                self.chips.box, self.match_row, self.match_note, self.color_row, styles={"gap": "8px"}, margin=0,
                sizing_mode="stretch_width", css_classes=[f"{css}-box"],
            )  # fmt: skip
        self.color_by.param.watch(self._on_color, "value")
        self.match_by.param.watch(self._on_match, "value")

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

    def _on_match(self, event: Any) -> None:
        if self._syncing:
            return
        self.host.rate_match_by = MATCH_BY_VIEW[event.new]
        self.host.rate_selected_keys = []  # keys of the other basis do not match: start again from All
        self.chips.show([ALL])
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

    def set_options(self, options: Sequence[tuple[str, ...]], *, basis: str | None = None) -> None:
        """The chips of the steps found ((label, key, tooltip)). Selected keys that no longer exist are dropped from the host state.
        ``basis``: the matching actually used (Compare), noted when it differs from the one asked for."""
        self.options = [(o[0], o[1], o[2] if len(o) > 2 else "") for o in options]
        keys = {k for _l, k, _t in self.options}
        kept = [k for k in self.host.rate_selected_keys if k in keys]
        if kept != list(self.host.rate_selected_keys):
            self.host.rate_selected_keys = kept
        new_options = {"All": ALL, **{lbl: k for lbl, k, _t in self.options}}
        tips = {k: t for _l, k, t in self.options if t}
        if new_options != self.chips.options or tips != self.chips.tooltips:
            self.chips.set_options(new_options, tips)
        self.chips.show(kept or [ALL])
        fallback = basis is not None and basis != self.host.rate_match_by
        self.match_note.visible = fallback
        if fallback:
            self.match_note.object = (
                "<div style='font-size:12px; color:#854d0e;'>Matched by current: 1C is unknown for at least one cell.</div>"
            )
        if isinstance(self.box, pn.Row):
            self.box.visible = self.available

    def sync_from_host(self) -> None:
        h = self.host
        self.chips.show(list(h.rate_selected_keys) or [ALL])
        self._set(self.color_by, _view_of(COLOR_BY_VIEW, h.rate_color_by))
        self._set(self.match_by, _view_of(MATCH_BY_VIEW, h.rate_match_by))

    def show_color(self, show: bool) -> None:
        """Colour by applies to profile / dQ/dV of one experiment only."""
        self.color_row.visible = bool(show and self.color_allowed)

    def summary(self) -> str:
        """One line for the collapsed section card."""
        h = self.host
        labels = {k: lbl for lbl, k, _t in self.options}
        return "All currents" if not h.rate_selected_keys else ", ".join(labels.get(k, k) for k in h.rate_selected_keys)


def view_state_defaults(target: Any) -> None:
    """Give a view the Current state attributes (no restriction, colour by cycle, match by C-rate when possible)."""
    target.rate_selected_keys = []
    target.rate_color_by = "cycle"
    target.rate_match_by = "c_rate"
    # the potential window of the cycling plots (2026-11-19, ui/potential_window_controls.py): none = every point
    target.potential_window_low = None
    target.potential_window_high = None
    target.potential_window_scale = "reference"
