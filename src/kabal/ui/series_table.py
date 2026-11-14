"""The one curve / series table of the Style panel and of Compare's "Series…" editor (review of 2026-11-15).

A compact single-column table (``docs/ui_style.md``, "Series table"):

* one short muted help line at the top;
* per experiment a **header row**: a collapse caret, a 20 px base-colour swatch when the experiment has its own colour (Compare:
  the colour its currents are shades of), then the display name over the rest of the width (ellipsis; the full name in the tooltip);
* then **one row per series** (experiment × current; a curve of its own in other plots): label, 20 px colour swatch, Line and Marker
  dropdowns, in fixed columns so every row lines up;
* at the bottom "Shade cycles" (one setting for the whole plot, shown when a series has more than one cycle) and "Reset this plot".

The table only shows a :class:`TableModel` and reports what the user changed through callbacks; the owner (``StylePanel`` or
``SeriesEditor``) writes the plot's look. Labels are plain text (``app_style.plain_text``): markup is never shown.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import panel as pn
import plotly.graph_objects as go

from kabal.core import figure_template as ft
from kabal.core import plot_look as pl
from kabal.ui import app_style

AS_BUILT = "As built"
#: Line choices -> the dash of both halves of a half-cycle curve (charge and discharge), or of a capacity / retention curve
LINE_CHOICES: dict[str, str | None] = {AS_BUILT: None, "Solid": "solid", "Dash": "dash", "Dot": "dot", "Dash-dot": "dashdot"}
#: Marker choices -> the style fields (``None`` = keep the builder's markers)
MARKER_CHOICES: dict[str, dict[str, Any] | None] = {
    AS_BUILT: None,
    "None": {"mode": "lines"},
    "Circle": {"mode": "lines+markers", "symbol": "circle"},
    "Square": {"mode": "lines+markers", "symbol": "square"},
    "Diamond": {"mode": "lines+markers", "symbol": "diamond"},
    "Triangle": {"mode": "lines+markers", "symbol": "triangle-up"},
    "Cross": {"mode": "lines+markers", "symbol": "cross"},
    "X": {"mode": "lines+markers", "symbol": "x"},
    "Star": {"mode": "lines+markers", "symbol": "star"},
}
#: the style fields a row sets (any other field of the curve's style, e.g. a width from "Lines & markers", is kept)
ROW_FIELDS = ("dash", "dash_discharge", "mode", "symbol")
#: the width of the fixed columns (px): colour swatch, Line, Marker; the label takes the rest
SWATCH_PX, SELECT_PX, CARET_PX = 20, 68, 16
#: the most rows built (a plot with more curves lists the first ones)
MAX_ROWS = 60

HELP_TEXT = "Colour, line and marker of each series."
HELP_SHADE = ""  # one line in the 320 px Style panel; "Shade cycles" says the rest

#: the 20 px swatch: Panel's ColorPicker reduced to a square
SWATCH_CSS = f"""
:host {{ width: {SWATCH_PX}px !important; min-width: {SWATCH_PX}px !important; }}
.bk-input-group {{ width: {SWATCH_PX}px !important; }}
.bk-input-group > label, label.bk-input-label {{ display: none !important; }}
input[type="color"] {{ width: {SWATCH_PX}px !important; height: {SWATCH_PX}px !important; min-height: {SWATCH_PX}px !important;
    padding: 0 !important; border: 1px solid #8a8f98 !important; border-radius: 4px !important; background: none !important;
    cursor: pointer !important; display: block !important; }}
input[type="color"]::-webkit-color-swatch-wrapper {{ padding: 0 !important; }}
input[type="color"]::-webkit-color-swatch {{ border: none !important; border-radius: 3px !important; }}
input[type="color"]:focus-visible {{ outline: 2px solid #1f3a5f !important; outline-offset: 1px !important; }}
"""
#: the S-size (28 px) dropdown of a row
SELECT_CSS = f"""
:host {{ width: {SELECT_PX}px !important; min-width: {SELECT_PX}px !important; }}
.bk-input-group > label, label.bk-input-label {{ display: none !important; }}
select.bk-input {{ height: 28px !important; min-height: 28px !important; font-size: 12px !important; padding: 0 14px 0 5px !important;
    border: 1px solid #c9ccd1 !important; border-radius: 6px !important; background-color: #ffffff !important; }}
"""
CARET_CSS = f"""
:host {{ width: {CARET_PX}px !important; min-width: {CARET_PX}px !important; }}
.bk-btn {{ width: {CARET_PX}px !important; height: 28px !important; min-height: 28px !important; padding: 0 !important; font-size: 16px !important;
    border: none !important; background: transparent !important; color: #5b5e64 !important; box-shadow: none !important; }}
.bk-btn:hover {{ color: #1f3a5f !important; }}
.bk-btn:focus-visible {{ outline: 2px solid #1f3a5f !important; outline-offset: 0 !important; }}
"""
#: "Reset this plot": an outline text button, size M
RESET_CSS = """
.bk-btn { height: 32px !important; font-size: 14px !important; border: 1px solid #8a8f98 !important; border-radius: 6px !important;
          background: #ffffff !important; color: #1c1d1f !important; box-shadow: none !important; padding: 0 12px !important; }
.bk-btn:hover:not(:disabled) { background: #f6f5f2 !important; }
.bk-btn:disabled { color: #8a8f98 !important; }
"""
SHADE_CSS = ":host { font-size: 14px; } input { width: 16px; height: 16px; accent-color: #1f3a5f; }"
#: a row picked from the legend is outlined in the accent colour
ROW_CSS = ":host(.kabal-series-focus) { outline: 2px solid #1f3a5f; outline-offset: 1px; border-radius: 6px; }"
ROW_STYLES = {"align-items": "center", "gap": "8px", "min-height": "32px"}


@dataclass
class TableRow:
    """One series (or curve) of the table."""

    key: str  #: the key of its colour and line style (``app_style.trace_key``)
    label: str  #: plain text
    colour: str  #: ``#rrggbb`` as shown (the series' base colour, never a cycle's shade)
    style: Mapping[str, Any] = field(default_factory=dict)  #: its own line style (``core.plot_look`` fields)
    tooltip: str = ""
    edited: bool = False  #: its colour was set by hand


@dataclass
class TableGroup:
    """An experiment and its series; ``key`` ``""`` = curves of their own (no header row)."""

    key: str
    label: str
    rows: list[TableRow]
    colour: str | None = None  #: the experiment's base colour (its header swatch); None = no swatch
    tooltip: str = ""


@dataclass
class TableModel:
    groups: list[TableGroup]
    shade_visible: bool = False
    shade_on: bool = True
    can_reset: bool = False
    n_curves: int = 0  #: the curves of the plot (more than the rows when the list is cut at MAX_ROWS)


def hex_colour(colour: Any) -> str:
    """``#rrggbb`` for a colour picker (``rgb(...)`` and short forms are converted; anything unreadable is black)."""
    parsed = ft.parse_color(colour) if isinstance(colour, str) else None
    return (parsed or "#000000").lower()


def line_choice(style: Mapping[str, Any]) -> str:
    dash = style.get("dash")
    return next((k for k, v in LINE_CHOICES.items() if v and v == dash), AS_BUILT)


def marker_choice(style: Mapping[str, Any]) -> str:
    if style.get("symbol"):
        return next((k for k, v in MARKER_CHOICES.items() if v and v.get("symbol") == style["symbol"]), AS_BUILT)
    if style.get("mode") == "lines":
        return "None"
    return AS_BUILT


def row_style(line: str, marker: str) -> dict[str, Any]:
    """The style fields a row's Line and Marker choices ask for."""
    out: dict[str, Any] = {}
    dash = LINE_CHOICES.get(line)
    if dash:
        out.update(dash=dash, dash_discharge=dash)
    m = MARKER_CHOICES.get(marker)
    if m:
        out.update(m)
    return out


def merged_style(old: Mapping[str, Any] | None, line: str, marker: str) -> dict[str, Any]:
    """``old`` (a curve's style) with the row's fields replaced by the Line / Marker choices; its other fields (widths) kept."""
    out = {k: v for k, v in (old or {}).items() if k not in ROW_FIELDS}
    out.update(row_style(line, marker))
    return out


def cycle_counts(fig: go.Figure | None) -> dict[str, int]:
    """``{series key: number of cycles}`` of a cycle-shaded Compare figure (``meta.kabal_cycle``)."""
    out: dict[str, int] = {}
    for t in (fig.data if fig is not None else ()):
        meta = t.meta if isinstance(t.meta, dict) else {}
        cyc, key = meta.get("kabal_cycle"), meta.get("kabal_key")
        if key and isinstance(cyc, (list, tuple)) and len(cyc) == 2:
            out[key] = max(out.get(key, 0), int(cyc[1]))
    return out


def shade_on(styles: Mapping[str, Any]) -> bool:
    """Is "Shade cycles" on for the whole plot (the default)?"""
    whole = styles.get(pl.ALL_CURVES) or {}
    return whole.get(pl.SHADE_CYCLES) is not False


def with_shade(styles: Mapping[str, Any], on: bool) -> dict[str, dict[str, Any]]:
    """``styles`` with "Shade cycles" set for the whole plot (on = the field is dropped, as built)."""
    out = {k: dict(v) for k, v in styles.items()}
    whole = out.get(pl.ALL_CURVES, {})
    if on:
        whole.pop(pl.SHADE_CYCLES, None)
    else:
        whole[pl.SHADE_CYCLES] = False
    if whole:
        out[pl.ALL_CURVES] = whole
    else:
        out.pop(pl.ALL_CURVES, None)
    return out


def build_model(
    fig: go.Figure | None, look: app_style.PlotLook, entries: Sequence[app_style.CurveEntry], style: app_style.AppStyle | None = None
) -> TableModel:
    """The table of ``fig``'s curves ``entries`` (``app_style.curve_entries``) with the plot's ``look``.

    Colours are the series' base colours as shown (``app_style.series_base_colors``). An ungrouped entry whose key is an
    experiment's group key (the builder's legend entry of that experiment) is not listed again: the header swatch is that colour."""
    if fig is None:
        return TableModel([])
    colours = app_style.series_base_colors(fig, style, look)
    overrides = dict(look.colors)
    group_keys = {e.group for e in entries if e.group}
    groups: list[TableGroup] = []
    by_key: dict[str, TableGroup] = {}
    n_rows = 0
    for e in entries:
        if not e.group and e.key in group_keys:
            continue  # the experiment's own colour: its header swatch
        if n_rows >= MAX_ROWS:
            break
        gkey = e.group or ""
        group = by_key.get(gkey) if gkey else (groups[-1] if groups and not groups[-1].key else None)
        if group is None:
            name = e.group_label or e.group
            group = TableGroup(gkey, name, [], tooltip=name)
            groups.append(group)
            if gkey:
                by_key[gkey] = group
        label = e.label if not (e.group and e.label == e.group_label) else "all cycles"
        tip = (f"{e.group_label} → {e.label}" if e.group else e.label) + (" · colour set by hand" if e.key in overrides else "")
        group.rows.append(TableRow(
            e.key, label, hex_colour(overrides.get(e.key) or colours.get(e.key)), dict(look.styles.get(e.key) or {}), tip, e.key in overrides,
        ))  # fmt: skip
        n_rows += 1
    for g in groups:
        if g.key and any(r.key != g.key for r in g.rows):  # the experiment has a colour of its own (its currents are shades of it)
            g.colour = hex_colour(overrides.get(g.key) or colours.get(g.key))
    counts = cycle_counts(fig)
    return TableModel(
        groups, shade_visible=any(n > 1 for n in counts.values()), shade_on=shade_on(look.styles),
        can_reset=bool(look.colors or look.styles or look.gradient), n_curves=len(entries),
    )  # fmt: skip


class SeriesTable:
    """The table widget (module docstring). Callbacks: ``on_colour(key, '#rrggbb')``, ``on_style(key, line, marker)``,
    ``on_shade(bool)``, ``on_reset()``."""

    def __init__(
        self,
        on_colour: Callable[[str, str], None],
        on_style: Callable[[str, str, str], None],
        on_shade: Callable[[bool], None],
        on_reset: Callable[[], None],
        css_prefix: str = "kabal-series",
    ) -> None:
        self._on_colour = on_colour
        self._on_style = on_style
        self._on_shade = on_shade
        self._on_reset = on_reset
        self.prefix = css_prefix
        self._quiet = False
        self.collapsed: set[str] = set()
        self.model = TableModel([])
        self.rows: dict[str, dict[str, Any]] = {}  # key -> {"panel", "colour", "line", "marker", "label"}
        self.swatches: dict[str, pn.widgets.ColorPicker] = {}  # group key -> its header swatch
        self.help = pn.pane.HTML("", margin=(0, 0, 8, 0), sizing_mode="stretch_width", css_classes=[f"{css_prefix}-help"])
        self._set_help(False)
        self.body = pn.Column(sizing_mode="stretch_width", margin=0, css_classes=[f"{css_prefix}-rows"])
        self.shade = pn.widgets.Checkbox(
            name="Shade cycles", value=True, margin=(8, 0, 0, 0), css_classes=[f"{css_prefix}-shade"], stylesheets=[SHADE_CSS]
        )
        self.shade.param.watch(lambda e: None if self._quiet else self._on_shade(bool(e.new)), "value")
        self.reset = pn.widgets.Button(
            name="Reset this plot", button_type="light", height=32, margin=(8, 0, 0, 0), css_classes=[f"{css_prefix}-reset-all"],
            stylesheets=[RESET_CSS],
        )  # fmt: skip
        self.reset.description = "Back to the plot's own colours, lines and markers"
        self.reset.on_click(lambda _e: self._on_reset())
        self.note = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", visible=False)
        self.panel = pn.Column(
            self.help, self.body, self.note, self.shade, self.reset, sizing_mode="stretch_width", margin=0, css_classes=[f"{css_prefix}-table"]
        )

    # ---------------------------------------------------------------------------------------------------------------- building

    def _set_help(self, shade: bool) -> None:
        text = HELP_TEXT + (HELP_SHADE if shade else "")
        self.help.object = f"<div style='font-size:12px; color:#5b5e64; line-height:16px;'>{html.escape(text)}</div>"

    def set_model(self, model: TableModel) -> None:
        """Show ``model`` (rebuilds the rows)."""
        self.model = model
        self.rows, self.swatches = {}, {}
        objects: list[Any] = []
        for g in model.groups:
            if g.key:
                objects.append(self._header(g))
            rows = [self._row(r, indent=bool(g.key)) for r in g.rows]
            if g.key:
                objects.append(pn.Column(
                    *rows, margin=0, sizing_mode="stretch_width", visible=g.key not in self.collapsed, css_classes=[f"{self.prefix}-group-rows"],
                ))  # fmt: skip
            else:
                objects.extend(rows)
        self.body.objects = objects
        self._quiet = True
        try:
            self.shade.value = model.shade_on
        finally:
            self._quiet = False
        self.shade.visible = model.shade_visible
        self._set_help(model.shade_visible)
        self.reset.visible = bool(model.groups)
        self.reset.disabled = not model.can_reset
        n_rows = sum(len(g.rows) for g in model.groups)
        cut = model.n_curves > n_rows >= MAX_ROWS
        self.note.object = (
            f"<div style='font-size:12px; color:#5b5e64;'>Only the first {n_rows} of {model.n_curves} curves are listed.</div>" if cut else ""
        )
        self.note.visible = cut

    def _header(self, g: TableGroup) -> pn.Row:
        open_ = g.key not in self.collapsed
        caret = pn.widgets.Button(name="▾" if open_ else "▸", margin=0, stylesheets=[CARET_CSS], css_classes=[f"{self.prefix}-caret"])
        caret.description = "Hide the series of this experiment" if open_ else "Show the series of this experiment"
        caret.on_click(lambda _e, k=g.key: self.toggle(k))
        name = pn.pane.HTML(
            f"<div class='{self.prefix}-group' title='{html.escape(g.tooltip, quote=True)}' style='font-size:14px; font-weight:700; "
            f"color:#1f3a5f; line-height:28px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;'>{html.escape(g.label)}</div>",
            margin=0, styles={"flex": "1 1 auto", "min-width": "0"},
        )  # fmt: skip
        # caret, base swatch, name: the name keeps the whole width of the row (a 320 px panel would cut it to a few letters)
        parts: list[Any] = [caret]
        if g.colour:
            sw = self._swatch(g.key, g.colour, f"Colour of {g.label} (its series are shades of it)")
            self.swatches[g.key] = sw
            parts.append(sw)
        parts.append(name)
        return pn.Row(
            *parts, sizing_mode="stretch_width", margin=(8, 0, 0, 0), css_classes=[f"{self.prefix}-header"],
            styles={**ROW_STYLES, "border-bottom": "1px solid #e3e1dc"},
        )  # fmt: skip

    def _swatch(self, key: str, colour: str, tooltip: str) -> pn.widgets.ColorPicker:
        sw = pn.widgets.ColorPicker(
            name=tooltip, value=colour, width=SWATCH_PX, height=SWATCH_PX, margin=0, stylesheets=[SWATCH_CSS],
            css_classes=[f"{self.prefix}-colour"],
        )  # fmt: skip
        sw.description = tooltip
        sw.curve_key = key  # type: ignore[attr-defined]
        sw.param.watch(lambda e, k=key: None if self._quiet else self._on_colour(k, str(e.new)), "value")
        return sw

    def _row(self, r: TableRow, indent: bool) -> pn.Row:
        label = pn.pane.HTML(
            f"<div title='{html.escape(r.tooltip or r.label, quote=True)}' style='font-size:13px; color:#1c1d1f; line-height:28px; "
            f"white-space:nowrap; overflow:hidden; text-overflow:ellipsis;'>{html.escape(r.label)}</div>",
            margin=0, styles={"flex": "1 1 auto", "min-width": "0"}, css_classes=[f"{self.prefix}-label"],
        )  # fmt: skip
        colour = self._swatch(r.key, r.colour, f"Colour of {r.tooltip or r.label}")
        line = pn.widgets.Select(
            name=f"Line of {r.label}", options=list(LINE_CHOICES), value=line_choice(r.style), width=SELECT_PX, margin=0,
            stylesheets=[SELECT_CSS], css_classes=[f"{self.prefix}-line"],
        )  # fmt: skip
        marker = pn.widgets.Select(
            name=f"Marker of {r.label}", options=list(MARKER_CHOICES), value=marker_choice(r.style), width=SELECT_PX, margin=0,
            stylesheets=[SELECT_CSS], css_classes=[f"{self.prefix}-marker"],
        )  # fmt: skip
        line.description, marker.description = "Line style", "Marker"

        def styled(_e: Any, k: str = r.key) -> None:
            if not self._quiet:
                self._on_style(k, line.value, marker.value)

        line.param.watch(styled, "value")
        marker.param.watch(styled, "value")
        row = pn.Row(
            label, colour, line, marker, sizing_mode="stretch_width", margin=(0, 0, 0, CARET_PX + 8 if indent else 0),
            styles=ROW_STYLES, css_classes=[f"{self.prefix}-row"], stylesheets=[ROW_CSS],
        )  # fmt: skip
        row.series_key = r.key  # type: ignore[attr-defined]
        self.rows[r.key] = {"panel": row, "colour": colour, "line": line, "marker": marker, "label": label}
        return row

    # ---------------------------------------------------------------------------------------------------------------- actions

    def toggle(self, group_key: str) -> None:
        """Collapse / expand the series of one experiment (kept across rebuilds)."""
        if group_key in self.collapsed:
            self.collapsed.discard(group_key)
        else:
            self.collapsed.add(group_key)
        self.set_model(self.model)

    def show_row(self, key: str, colour: str, style: Mapping[str, Any]) -> None:
        """Show ``colour`` / ``style`` on a row without calling back."""
        row = self.rows.get(key)
        if row is None:
            return
        self._quiet = True
        try:
            row["colour"].value = hex_colour(colour)
            row["line"].value = line_choice(style)
            row["marker"].value = marker_choice(style)
        finally:
            self._quiet = False

    def focus(self, key: str | None, group_of: Callable[[str], str]) -> None:
        """Outline the rows of ``key`` (a series key, or an experiment's group key: all its series)."""
        for k, row in self.rows.items():
            on = bool(key) and (k == key or group_of(k) == key)
            panel = row["panel"]
            classes = [c for c in panel.css_classes if c != "kabal-series-focus"]
            panel.css_classes = classes + (["kabal-series-focus"] if on else [])
