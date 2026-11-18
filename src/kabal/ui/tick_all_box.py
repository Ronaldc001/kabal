"""The Library's select-all box (user's request of 2026-11-18): a tri-state check box, empty / ticked / dash (some of the rows).

Panel's Checkbox has no "partly ticked" state, so this is a small button drawn like a check box. Clicking it asks for "select all" when
it is empty or partial, and for "select none" when it is ticked; the owner decides which rows that means and calls :meth:`set_state`.
"""

from __future__ import annotations

from collections.abc import Callable

import panel as pn

NONE, PART, ALL = "none", "part", "all"

TICK_ALL_CSS = """
:host { margin: 0; }
:host button.bk-btn, :host .bk-btn {
    width: 20px !important; height: 20px !important; min-width: 20px !important; padding: 0 !important; margin: 0 !important;
    border: 1.5px solid #94a3b8 !important; border-radius: 4px !important; background: #ffffff !important; color: #ffffff !important;
    font-size: 14px !important; font-weight: 700 !important; line-height: 1 !important; box-shadow: none !important;
    display: flex !important; align-items: center !important; justify-content: center !important; cursor: pointer !important;
}
:host(.kabal-tri-all) .bk-btn, :host(.kabal-tri-part) .bk-btn { background: #2563eb !important; border-color: #2563eb !important; }
:host(.kabal-tri-none) .bk-btn:hover { border-color: #2563eb !important; }
"""

_GLYPH = {NONE: "", PART: "–", ALL: "✓"}
_TIP = {
    NONE: "Select all the rows shown",
    PART: "Some rows are selected: click to select all the rows shown",
    ALL: "Select none",
}


class TickAllBox:
    """A tri-state box: ``button`` is the widget to put in a layout; ``on_click(state)`` gets the state it had when clicked."""

    def __init__(self, on_click: Callable[[str], None], css_class: str, margin: tuple[int, int, int, int] = (0, 8, 0, 0)) -> None:
        self.state = NONE
        self._css = css_class
        self._on_click = on_click
        self.button = pn.widgets.Button(
            name="", width=20, height=20, margin=margin, stylesheets=[TICK_ALL_CSS], button_type="light",
            css_classes=["kabal-tri", css_class, f"kabal-tri-{NONE}"], description=_TIP[NONE], visible=False,
        )  # fmt: skip
        self.button.on_click(lambda _e: self._on_click(self.state))

    @property
    def visible(self) -> bool:
        return bool(self.button.visible)

    @visible.setter
    def visible(self, value: bool) -> None:
        self.button.visible = bool(value)

    def set_state(self, state: str) -> None:
        if state not in (NONE, PART, ALL):
            raise ValueError(f"Unknown state '{state}'")
        self.state = state
        self.button.name = _GLYPH[state]
        self.button.description = _TIP[state]
        self.button.css_classes = ["kabal-tri", self._css, f"kabal-tri-{state}"]


def state_of(ticked: int, total: int) -> str:
    """``none`` for no rows or none ticked, ``all`` when every row is ticked, else ``part``."""
    if total <= 0 or ticked <= 0:
        return NONE
    return ALL if ticked >= total else PART


__all__ = ["ALL", "NONE", "PART", "TICK_ALL_CSS", "TickAllBox", "state_of"]
