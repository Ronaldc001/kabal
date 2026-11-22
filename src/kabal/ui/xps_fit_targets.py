"""The target picker of step ③'s Templates card and of "Apply this fit model" (round 1122e).

**Choose samples…** is an in-card checklist of every sample of the project that has the region at the right pass energy
(``XpsStore.fit_targets``), pre-ticked from the Library ticks the first time it is filled for a source, with **Select all** /
**Select none**. Samples without the region at that pass energy are listed greyed, each with its reason. The checklist never
writes back to the Library ticks: the picker works whether or not the Library can be edited from the view.
"""

from __future__ import annotations

import html
from typing import Any

import panel as pn

GREY = "#9ca3af"
HELP_ICON = (
    "<span class='kabal-help-q' title='{tip}' style='display:inline-flex; align-items:center; justify-content:center; width:16px; "
    "height:16px; border-radius:50%; border:1px solid #94a3b8; color:#475569; font-size:11px; font-weight:700; cursor:help; "
    "margin-left:6px; vertical-align:middle;'>?</span>"
)
#: help text wraps to the card's width (round 1122e: nothing may run past the panel's right edge at 1280 px)
WRAP = "overflow-wrap:anywhere; word-break:normal; white-space:normal; max-width:100%;"
SHORT = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0; " + WRAP + "'>{text}{icon}</div>"


def short_help(text: str, more: str = "") -> str:
    """One or two lines of help, with the rest behind a "?" tooltip."""
    icon = HELP_ICON.format(tip=html.escape(more, quote=True)) if more else ""
    return SHORT.format(text=html.escape(text), icon=icon)


def analysis_cell(r: dict[str, Any]) -> str:
    """The Preview's analysis column: the active analysis a sample's fit goes into, marked when it is the ★ primary one."""
    name = str(r.get("analysis") or "—").removesuffix(" ★")
    if r.get("primary"):
        return (f"<span class='kabal-xps-target-primary' style='color:#92400e;'>→ “{html.escape(name)}” ★ primary "
                "(the primary analysis is changed)</span>")  # fmt: skip
    return f"<span style='color:#5b5e64;'>→ “{html.escape(name)}”</span>"


class SampleChecklist:
    """The checklist: eligible samples as ticks, the others greyed with their reason, Select all / none."""

    def __init__(self, css: str) -> None:
        self._source: Any = None
        self.checks = pn.widgets.CheckBoxGroup(options={}, value=[], inline=False, margin=(4, 0, 0, 0), css_classes=[f"{css}-checks"])
        self.all_btn = pn.widgets.Button(name="Select all", button_type="light", margin=(4, 8, 0, 0), css_classes=[f"{css}-all"])
        self.none_btn = pn.widgets.Button(name="Select none", button_type="light", margin=(4, 0, 0, 0), css_classes=[f"{css}-none"])
        self.greyed = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-greyed"])
        self.panel = pn.Column(
            pn.Row(self.all_btn, self.none_btn, margin=0, styles={"flex-wrap": "wrap"}), self.checks, self.greyed,
            margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-list"],
            styles={"border": "1px solid #e2e8f0", "border-radius": "6px", "padding": "6px 8px", "box-sizing": "border-box"},
        )  # fmt: skip
        self.all_btn.on_click(lambda _e: setattr(self.checks, "value", list(self.checks.options.values())))
        self.none_btn.on_click(lambda _e: setattr(self.checks, "value", []))

    @property
    def value(self) -> list[str]:
        return list(self.checks.value)

    def set_rows(self, rows: list[dict[str, Any]], preticked: list[str], source: Any) -> None:
        """Fill from ``XpsStore.fit_targets`` rows. For a new ``source`` (another template, region or sample) the ticks start from
        ``preticked`` (the Library ticks); for the same source the user's ticks are kept."""
        ok = [r for r in rows if r["ok"]]
        names: dict[str, str] = {}
        for r in ok:  # two samples of the same name stay apart in the list
            label = r["name"] if r["name"] not in names else f"{r['name']} ({r['entry_id'][:6]})"
            names[label] = r["entry_id"]
        keep = set(self.checks.value) if source == self._source else set(preticked)
        self._source = source
        self.checks.options = names
        self.checks.value = [i for i in names.values() if i in keep]
        bad = [r for r in rows if not r["ok"]]
        self.greyed.object = (
            "".join(
                f"<div class='kabal-xps-target-greyed' style='font-size:12px; color:{GREY}; {WRAP}'>☐ {html.escape(r['name'])} — "
                f"{html.escape(r['reason'])}</div>"
                for r in bad
            )
            if bad else ""
        )  # fmt: skip
        if not ok and source is not None:
            self.greyed.object = ("<div style='font-size:12px; color:#92400e;'>No sample has this region at this pass energy.</div>"
                                  + self.greyed.object)  # fmt: skip


__all__ = ["SampleChecklist", "analysis_cell", "short_help"]
