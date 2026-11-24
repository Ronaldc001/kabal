"""Small widgets of step ③ Fit (round 1122g redesign; ``docs/ui_style.md`` "Step ③ Fit").

* :class:`StatePicker`: "Chemical states to seed" as chips grouped by line, with a small popover (All / None, one checklist per line).
* :class:`LinesEditor`: "Lines in this region" as chips (the region's own line fixed, the others removable), "Add line ▾" from the
  levels of the shipped table inside the window, and "Automatic".
* :class:`UndoToast`: a floating "Removed … · Undo" note that hides itself after 5 s.
* :func:`fit_verdict`: the one-line traffic light of the Fit quality card.
* The button styles of the step: one primary (Fit), outline secondaries, quiet text buttons, the 28 px trash icon.
"""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from typing import Any

import panel as pn
import param

logger = logging.getLogger(__name__)

ACCENT = "#1f3a5f"
MUTED = "#5b5e64"
#: the one primary action of the step (size L, 40 px; the same look as the other steps' primary buttons)
PRIMARY_CSS = f"""
.bk-btn {{ height: 40px !important; min-height: 40px !important; font-size: 15px !important; font-weight: 700 !important;
  padding: 0 22px !important; border-radius: 8px !important; background: {ACCENT} !important; border: 1px solid {ACCENT} !important;
  color: #ffffff !important; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.12) !important; }}
.bk-btn:hover:not(:disabled) {{ background: #2a4a75 !important; border-color: #2a4a75 !important; }}
.bk-btn:focus-visible {{ outline: 2px solid {ACCENT} !important; outline-offset: 2px !important; }}
.bk-btn:disabled {{ opacity: 0.45 !important; }}
"""
#: a secondary action: outline, 32 px (size M)
OUTLINE_CSS = f"""
.bk-btn {{ height: 32px !important; min-height: 32px !important; padding: 0 12px !important; font-size: 13px !important;
  font-weight: 600 !important; background: #ffffff !important; color: {ACCENT} !important; border: 1px solid #8a8f98 !important;
  border-radius: 6px !important; box-shadow: none !important; white-space: nowrap !important; }}
.bk-btn:hover:not(:disabled) {{ background: #f1f5f9 !important; }}
.bk-btn.bk-active {{ background: {ACCENT} !important; border-color: {ACCENT} !important; color: #ffffff !important; }}
.bk-btn:focus-visible {{ outline: 2px solid {ACCENT} !important; outline-offset: 2px !important; }}
"""
#: a quiet text button (project settings, view toggles): no frame at rest, a tint on hover
QUIET_CSS = f"""
.bk-btn {{ height: 32px !important; min-height: 32px !important; padding: 0 8px !important; font-size: 13px !important;
  font-weight: 500 !important; background: transparent !important; color: {ACCENT} !important; border: 1px solid transparent !important;
  border-radius: 6px !important; box-shadow: none !important; white-space: nowrap !important; }}
.bk-btn:hover:not(:disabled) {{ background: #f1f5f9 !important; border-color: #e3e1dc !important; }}
.bk-btn:focus-visible {{ outline: 2px solid {ACCENT} !important; outline-offset: 2px !important; }}
.bk-btn .bk-TablerIcon, .bk-btn svg {{ width: 18px; height: 18px; }}
"""
#: the ⋯ menu button and its list
MENU_CSS = QUIET_CSS + """
.bk-btn { font-size: 18px !important; font-weight: 700 !important; padding: 0 10px !important; letter-spacing: 1px; }
.bk-menu { min-width: 220px; }
"""
#: the trash icon of the details header (28 px, size S): red on hover only
ICON_BUTTON_CSS = """
.bk-btn { height: 28px !important; min-height: 28px !important; width: 28px !important; padding: 0 !important; background: transparent !important;
  border: 1px solid transparent !important; border-radius: 6px !important; color: #5b5e64 !important; box-shadow: none !important; }
.bk-btn:hover { color: #b91c1c !important; background: #fef2f2 !important; border-color: #fecaca !important; }
.bk-btn:focus-visible { outline: 2px solid #1f3a5f !important; outline-offset: 2px !important; }
.bk-btn svg { width: 16px; height: 16px; }
"""
#: a destructive confirm: red text and outline (docs/ui_style.md: "Destructive = red text, confirmed in a second step")
DANGER_CSS = """
.bk-btn { height: 32px !important; padding: 0 12px !important; font-size: 13px !important; font-weight: 600 !important; background: #ffffff !important;
  color: #b91c1c !important; border: 1px solid #b91c1c !important; border-radius: 6px !important; box-shadow: none !important; }
.bk-btn:hover { background: #fef2f2 !important; }
"""
#: a chip (multi-select variant of the segmented control, docs/ui_style.md): 28 px here, inside a card
CHIP_CSS = f"""
.bk-btn {{ height: 28px !important; min-height: 28px !important; padding: 0 10px !important; font-size: 12.5px !important; font-weight: 600 !important;
  background: #edf1f6 !important; color: {ACCENT} !important; border: 1px solid #d5dde8 !important; border-radius: 14px !important;
  box-shadow: none !important; white-space: nowrap !important; }}
.bk-btn:hover:not(:disabled) {{ background: #dfe6ee !important; }}
.bk-btn:disabled {{ opacity: 1 !important; cursor: default !important; }}
"""
#: Lucide "trash-2" (24 px grid, 2 px round strokes, no fill)
TRASH_SVG = (
    "<svg xmlns='http://www.w3.org/2000/svg' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2' "
    "stroke-linecap='round' stroke-linejoin='round'><path d='M3 6h18'/><path d='M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6'/>"
    "<path d='M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2'/><line x1='10' x2='10' y1='11' y2='17'/><line x1='14' x2='14' y1='11' y2='17'/></svg>"
)
#: the trash cell of a table row (the Tabulator ``buttons`` column)
TRASH_CELL = (
    "<span class='kabal-xps-fit-row-trash' title='Remove this component (Undo for 5 s)' style='display:inline-flex; color:#5b5e64; "
    f"cursor:pointer;'>{TRASH_SVG}</span>"
)
#: the label of a group of controls: 12 px / 600 uppercase muted (the Sample / This region box uses the same)
GROUP_LABEL = (
    "<span style='display:inline-block; font-size:12px; font-weight:600; letter-spacing:0.04em; text-transform:uppercase; color:#5b5e64; "
    "line-height:28px; white-space:nowrap;'>{}</span>"
)
#: a line name heading a group of chips (12 px / 600 muted, its own case: "O 1s", never "O 1S")
LINE_LABEL = (
    "<span style='display:inline-block; font-size:12px; font-weight:600; color:#5b5e64; line-height:28px; white-space:nowrap;'>{}</span>"
)
#: a section title inside step ③ (14 px / 700, accent)
SECTION_TITLE = "<div style='font-size:14px; font-weight:700; color:#1f3a5f; margin:0;'>{}</div>"
#: a card of step ③ (1 px hairline, radius 8, padding 12 × 16)
CARD = {
    "border": "1px solid #e3e1dc", "border-radius": "8px", "padding": "12px 16px", "background": "#ffffff", "box-sizing": "border-box",
    "max-width": "100%",
}  # fmt: skip
POPOVER = {
    "background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "8px", "padding": "12px 16px",
    "box-shadow": "0 8px 24px rgba(15, 23, 42, 0.12)", "max-height": "none", "box-sizing": "border-box", "max-width": "100%",
}  # fmt: skip
#: help text never runs wider than a comfortable line
HELP_MAX = "max-width:72ch;"
UNDO_SECONDS = 5


def _sep_split(label: str, sep: str) -> tuple[str, str]:
    if sep in label:
        a, b = label.split(sep, 1)
        return a, b
    return "", label


class StatePicker(param.Parameterized):
    """Which library states "Seed from chemical states" uses (round 1122g): the chosen states as chips grouped by line, a "Choose ▾"
    toggle opening a popover with All / None and one checklist per line. ``options`` = ``{label: value}`` (a label ``"V 2p · V5+"``
    names its line; a plain label belongs to ``own_line``); ``value`` = the chosen values. Round 1124: ``group_of`` = ``{value: group}``
    (an element or a phase the library entry belongs to); inside a line the states are listed by group, each group with its own
    "All" / "None" so one group can be ticked alone."""

    options = param.Dict(default={})
    value = param.List(default=[])
    group_of = param.Dict(default={})

    def __init__(self, css: str, sep: str = " · ", **params: Any) -> None:
        super().__init__(**params)
        self._sep = sep
        self._busy = False
        self.own_line = ""
        self.chips = pn.FlexBox(margin=0, flex_wrap="wrap", align_items="center", css_classes=[f"{css}-chips"],
                                gap="4px", styles={"min-height": "28px"})  # fmt: skip
        self.toggle = pn.widgets.Toggle(name="Choose ▾", value=False, margin=0, stylesheets=[QUIET_CSS], css_classes=[f"{css}-toggle"])
        self.all_btn = pn.widgets.Button(name="All", margin=(0, 8, 0, 0), stylesheets=[OUTLINE_CSS], css_classes=[f"{css}-all"])
        self.none_btn = pn.widgets.Button(name="None", margin=(0, 8, 0, 0), stylesheets=[OUTLINE_CSS], css_classes=[f"{css}-none"])
        self.done_btn = pn.widgets.Button(name="Done", margin=0, stylesheets=[OUTLINE_CSS], css_classes=[f"{css}-done"])
        self.groups = pn.Column(margin=(8, 0, 0, 0), sizing_mode="stretch_width")
        self._checks: list[pn.widgets.CheckBoxGroup] = []
        self.popover = pn.Column(
            pn.Row(self.all_btn, self.none_btn, pn.layout.HSpacer(), self.done_btn, margin=0, sizing_mode="stretch_width"),
            self.groups, visible=False, margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=[f"{css}-popover"], styles=POPOVER,
        )  # fmt: skip
        self.panel = pn.Column(pn.Row(self.chips, self.toggle, margin=0, sizing_mode="stretch_width",
                                      styles={"align-items": "center", "gap": "8px", "flex-wrap": "wrap"}),
                               self.popover, margin=0, sizing_mode="stretch_width", css_classes=[css])  # fmt: skip
        self.toggle.param.watch(lambda e: setattr(self.popover, "visible", bool(e.new)), "value")
        self.done_btn.on_click(lambda _e: setattr(self.toggle, "value", False))
        self.all_btn.on_click(lambda _e: setattr(self, "value", list(self.options.values())))
        self.none_btn.on_click(lambda _e: setattr(self, "value", []))
        self.param.watch(lambda _e: self._rebuild(), "options")  # set group_of first
        self.param.watch(lambda _e: self._sync(), "value")

    def grouped(self) -> list[tuple[str, list[tuple[str, str]]]]:
        """``[(line, [(state label, value), …]), …]`` in the order of ``options``."""
        out: dict[str, list[tuple[str, str]]] = {}
        for label, value in self.options.items():
            line, name = _sep_split(label, self._sep)
            out.setdefault(line or self.own_line, []).append((name, value))
        return list(out.items())

    def _rebuild(self) -> None:
        self._checks = []
        objs: list[Any] = []
        several = len(self.grouped()) > 1
        for line, items in self.grouped():
            if several or line:
                objs.append(pn.pane.HTML(LINE_LABEL.format(html.escape(line or "This line")), margin=0))
            by_group: dict[str, list[tuple[str, str]]] = {}
            for n, v in items:
                by_group.setdefault(self.group_of.get(v, ""), []).append((n, v))
            named = len([g for g in by_group if g]) > 0
            for grp, sub in by_group.items():
                box = pn.widgets.CheckBoxGroup(options={n: v for n, v in sub}, value=[v for _n, v in sub if v in self.value],
                                               inline=True, margin=(2, 0, 8, 0))  # fmt: skip
                box.param.watch(lambda _e: self._from_checks(), "value")
                self._checks.append(box)
                if named:
                    objs.append(self._group_head(grp or "No group", [v for _n, v in sub]))
                objs.append(box)
        self.groups.objects = objs
        self._draw_chips()

    def _group_head(self, title: str, values: list[str]) -> pn.Row:
        """A group's name with its own All / None (only those states change)."""
        sm = {"margin": (0, 4, 0, 0), "stylesheets": [QUIET_CSS]}
        all_b = pn.widgets.Button(name="All", css_classes=["kabal-xps-fit-group-all"], **sm)
        none_b = pn.widgets.Button(name="None", css_classes=["kabal-xps-fit-group-none"], **sm)
        all_b.on_click(lambda _e: setattr(self, "value", [v for v in self.options.values() if v in self.value or v in values]))
        none_b.on_click(lambda _e: setattr(self, "value", [v for v in self.value if v not in values]))
        return pn.Row(pn.pane.HTML(LINE_LABEL.format("· " + html.escape(title)), margin=(0, 8, 0, 8)), all_b, none_b, margin=0,
                      css_classes=["kabal-xps-fit-group-head"], styles={"align-items": "center"})  # fmt: skip

    def _from_checks(self) -> None:
        if self._busy:
            return
        chosen = {v for b in self._checks for v in b.value}
        self.value = [v for v in self.options.values() if v in chosen]

    def _sync(self) -> None:
        self._busy = True
        try:
            for b in self._checks:
                b.value = [v for v in b.options.values() if v in self.value]
        finally:
            self._busy = False
        self._draw_chips()

    def _remove(self, value: str) -> None:
        self.value = [v for v in self.value if v != value]

    def _draw_chips(self) -> None:
        objs: list[Any] = []
        groups = self.grouped()
        for line, items in groups:
            chosen = [(n, v) for n, v in items if v in self.value]
            if not chosen:
                continue
            if len(groups) > 1:
                objs.append(pn.pane.HTML(LINE_LABEL.format(html.escape(line)), margin=(0, 2, 0, 4)))
            for n, v in chosen:
                b = pn.widgets.Button(name=f"{n}  ✕", margin=0, stylesheets=[CHIP_CSS], css_classes=["kabal-xps-fit-chip"],
                                      description=f"Leave {n} ({line}) out of the seed")  # fmt: skip
                b.on_click(lambda _e, v=v: self._remove(v))
                objs.append(b)
        if not objs:
            objs.append(pn.pane.HTML(f"<span style='font-size:12.5px; color:{MUTED};'>None chosen: Seed uses no state.</span>", margin=0))
        self.chips.objects = objs


class LinesEditor:
    """"Lines in this region" (round 1122g): chips for the lines (the region's own line fixed; the others removable with ✕), an "Add
    line ▾" list of the shipped table's levels inside the window, and "Automatic" (shown when the list was changed by hand).
    ``on_change(lines or None)`` stores a new list (``None`` = automatic)."""

    ADD = "+ Add line"

    def __init__(self, css: str, on_change: Callable[[list[str] | None], None]) -> None:
        self._on_change = on_change
        self._busy = False
        self.lines: list[str] = []
        self.own = ""
        self.chips = pn.FlexBox(margin=0, flex_wrap="wrap", align_items="center", css_classes=[f"{css}-chips"], gap="4px")
        self.add = pn.widgets.Select(name="Add line", options=[self.ADD], value=self.ADD, width=150, margin=0,
                                     css_classes=[f"{css}-add"], stylesheets=[".bk-input { height: 28px !important; }",
                                                                               ".bk-input-group > label { display: none !important; }"])  # fmt: skip
        self.auto = pn.widgets.Button(name="Automatic", margin=0, visible=False, stylesheets=[QUIET_CSS], css_classes=[f"{css}-auto"],
                                      description="Back to the lines found automatically in this window")  # fmt: skip
        self.note = pn.pane.HTML("", margin=0, css_classes=[f"{css}-note"])
        self.panel = pn.FlexBox(
            pn.pane.HTML(GROUP_LABEL.format("Lines in this region"), margin=(0, 4, 0, 0)), self.chips, self.add, self.auto, self.note,
            margin=0, flex_wrap="wrap", align_items="center", sizing_mode="stretch_width", css_classes=[css], gap="8px",
        )  # fmt: skip
        self.add.param.watch(lambda e: self._added(e.new), "value")
        self.auto.on_click(lambda _e: self._on_change(None))

    def set(self, lines: list[str], own: str, typed: bool, choices: list[str]) -> None:
        self.lines, self.own = list(lines), own
        objs: list[Any] = []
        for ln in lines:
            fixed = ln == own
            b = pn.widgets.Button(name=ln if fixed else f"{ln}  ✕", margin=0, disabled=fixed, stylesheets=[CHIP_CSS],
                                  css_classes=["kabal-xps-fit-line-chip"],
                                  description="The region's own line" if fixed else f"Remove {ln} from this region's lines")  # fmt: skip
            if not fixed:
                b.on_click(lambda _e, ln=ln: self._removed(ln))
            objs.append(b)
        self.chips.objects = objs
        self._busy = True
        try:
            self.add.options = [self.ADD, *choices]
            self.add.value = self.ADD
            self.add.disabled = not choices
        finally:
            self._busy = False
        self.auto.visible = typed
        self.note.object = (f"<span style='font-size:12px; color:{MUTED}; {HELP_MAX}' title='Automatic: the region's line and the lines "
                            "of your chemical-state library or of this sample's other regions that lie in this window'>"
                            + ("set by hand" if typed else "automatic") + "</span>")  # fmt: skip

    def _added(self, value: str) -> None:
        if self._busy or value == self.ADD:
            return
        self._on_change([*self.lines, value])

    def _removed(self, line: str) -> None:
        self._on_change([ln for ln in self.lines if ln != line])


class UndoToast:
    """A floating note at the bottom of the window: "Removed “OH”. [Undo]" for :data:`UNDO_SECONDS` s (round 1122g)."""

    def __init__(self, css: str) -> None:
        self._undo: Callable[[], None] | None = None
        self._token = 0
        self.text = pn.pane.HTML("", margin=0, css_classes=[f"{css}-text"])
        self.undo_btn = pn.widgets.Button(name="Undo", margin=0, css_classes=[f"{css}-undo"], stylesheets=[(
            ".bk-btn { height: 28px !important; padding: 0 12px !important; font-weight: 700 !important; color: #ffffff !important; "
            "background: transparent !important; border: 1px solid rgba(255,255,255,0.6) !important; border-radius: 6px !important; }"
            ".bk-btn:hover { background: rgba(255,255,255,0.12) !important; }")])  # fmt: skip
        self.panel = pn.Row(
            self.text, self.undo_btn, visible=False, margin=0, css_classes=[css],
            styles={"position": "fixed", "bottom": "24px", "left": "50%", "transform": "translateX(-50%)", "z-index": "1000",
                    "background": "#1f2937", "color": "#ffffff", "border-radius": "8px", "padding": "8px 12px", "gap": "16px",
                    "align-items": "center", "box-shadow": "0 8px 24px rgba(15, 23, 42, 0.25)"},
        )  # fmt: skip
        self.undo_btn.on_click(lambda _e: self._do_undo())

    def show(self, message: str, on_undo: Callable[[], None]) -> None:
        self._undo = on_undo
        self._token += 1
        token = self._token
        self.text.object = f"<span style='font-size:13px; color:#ffffff;'>{html.escape(message)}</span>"
        self.panel.visible = True
        doc = pn.state.curdoc
        try:
            if doc is not None and getattr(doc, "session_context", None) is not None:
                doc.add_timeout_callback(lambda: self._expire(token), UNDO_SECONDS * 1000)
        except Exception:  # the note then stays until the next action; never worth breaking the removal
            logger.exception("XPS: the undo note could not be timed")

    def _expire(self, token: int) -> None:
        if token == self._token:
            self.hide()

    def hide(self) -> None:
        self.panel.visible = False
        self._undo = None

    def _do_undo(self) -> None:
        fn, self._undo = self._undo, None
        self.panel.visible = False
        if fn is not None:
            fn()


#: the traffic light: level → (dot colour, word)
VERDICTS = {"good": ("#15803d", "good"), "check": ("#b45309", "check residual"), "poor": ("#b91c1c", "poor"),
            "stale": ("#b45309", "not fitted since the last change"), "none": ("#8a8f98", "no fit yet")}  # fmt: skip
VERDICT_RULE = (
    "Poor: R² below 0.90 or the fit failed. Check residual: R² ≥ 0.90 but the residual shows structure (Abbe below 0.5), χ²/dof above "
    "2 in a weighted fit, or a warning (a value at its bound, components too close). Good: none of these."
)


def _finite(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def fit_verdict(result: dict[str, Any] | None, stale: bool, n_components: int, warnings: list[str]) -> tuple[str, str]:
    """``(level, one line)`` for the Fit quality card's header, e.g. ``("good", "R² 0.9994 · χ²/dof 1.08 · Abbe 0.93")``; the levels
    and their rule are :data:`VERDICTS` / :data:`VERDICT_RULE`."""
    if not n_components:
        return "none", "press Fit, Detect peaks or Seed to start"
    if result is None or stale:
        return "stale", "press Fit"
    m = result.get("metrics") or {}
    r2, abbe, chi = _finite(m.get("r2")), _finite(m.get("abbe")), _finite(m.get("chi2_red"))
    bits = [f"R² {r2:.4f}" if r2 is not None else "R² —"]
    if m.get("weighted") and chi is not None:
        bits.append(f"χ²/dof {chi:.2f}")
    if abbe is not None:
        bits.append(f"Abbe {abbe:.2f}")
    if warnings:
        bits.append(f"{len(warnings)} warning{'s' if len(warnings) != 1 else ''}")
    if r2 is None or r2 < 0.9:
        return "poor", " · ".join(bits)
    if (abbe is not None and abbe < 0.5) or (m.get("weighted") and chi is not None and chi > 2.0) or warnings:
        return "check", " · ".join(bits)
    return "good", " · ".join(bits)


def verdict_header(level: str, line: str) -> str:
    colour, word = VERDICTS.get(level, VERDICTS["none"])
    return (
        f"<div class='kabal-xps-fit-verdict' data-level='{level}' title='{html.escape(VERDICT_RULE, quote=True)}' "
        "style='display:flex; align-items:center; gap:8px; font-size:13.5px; color:#1f2937; flex-wrap:wrap;'>"
        f"<span style='font-weight:700; color:{ACCENT};'>Fit quality</span>"
        f"<span style='display:inline-block; width:10px; height:10px; border-radius:50%; background:{colour};'></span>"
        f"<span style='font-weight:700; color:{colour};'>{html.escape(word)}</span>"
        f"<span style='color:{MUTED};'>{html.escape(line)}</span></div>"
    )


__all__ = [
    "CARD", "OUTLINE_CSS", "PRIMARY_CSS", "QUIET_CSS", "TRASH_CELL", "TRASH_SVG", "VERDICT_RULE", "LinesEditor", "StatePicker",
    "UndoToast", "fit_verdict", "verdict_header",
]  # fmt: skip
