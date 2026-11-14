"""Compare's series editor (review of 2026-11-14): one row per series, never per cycle.

A **series** is one experiment × current of a Compare cycling plot (an experiment that ran a single current is ONE series, whatever
its number of cycles); ``compare_colors.recolour`` gives every curve its series key (``meta.kabal_key``). The cycles of a series are
drawn as a light -> dark gradient of the series' base colour (``compare_colors.shade_cycles``), so the editor sets the base colour,
the line style and the marker of the series, never of a cycle. "Shade cycles" (on by default) turns the gradient off for the whole
plot: every cycle in its series' base colour (``curve_styles["*"]["shade_cycles"] = False``).

The editor is a non-modal drawer opened from "Series…" in Plot Options or by the ✎ icon next to the legend title
(:class:`LegendEditIcon`); the legend itself keeps Plotly's behaviour (click toggles, double click isolates).
Rows are grouped by experiment under its display name. What it sets is the plot's look (``app_style.view_look("compare", kind)``:
``curve_colors`` and ``curve_styles``), which travels into the panel's PlotSpec when the plot is starred.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any, ClassVar

import panel as pn
import param
import plotly.graph_objects as go

from kabal.core import plot_look as pl
from kabal.ui import app_style
from kabal.ui.drawer import Drawer

logger = logging.getLogger(__name__)

#: the plot kinds the editor works for
SERIES_KINDS = ("profile", "dqdv", "capacity_ce", "retention")

AS_BUILT = "As built"
#: Line choices -> the dash of both halves of a half-cycle curve (charge and discharge), or of a capacity / retention curve
LINE_CHOICES = {AS_BUILT: None, "Solid": "solid", "Dash": "dash", "Dot": "dot", "Dash-dot": "dashdot"}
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

#: "Series…" in Plot Options: an outline text button (size M) like the other text buttons
SERIES_BTN_CSS = """
.bk-btn { height: 32px !important; font-size: 14px !important; font-weight: 500 !important; border: 1px solid #8a8f98 !important;
          border-radius: 6px !important; background: #ffffff !important; color: #1c1d1f !important; box-shadow: none !important; }
.bk-btn:hover { background: #f6f5f2 !important; }
.bk-btn:focus-visible { outline: 2px solid #1f3a5f !important; outline-offset: 1px !important; }
"""

ROW_SELECT_CSS = """
:host { min-width: 0 !important; }
.bk-input-group > label, label.bk-input-label { display: none !important; }
select.bk-input { height: 28px !important; min-height: 28px !important; font-size: 13px !important; padding: 0 20px 0 6px !important;
    border: 1px solid #c9ccd1 !important; border-radius: 6px !important; background-color: #ffffff !important; }
"""
ROW_COLOR_CSS = """
.bk-input-group > label, label.bk-input-label { display: none !important; }
input[type="color"] { width: 36px !important; height: 28px !important; padding: 2px !important; border: 1px solid #c9ccd1 !important;
    border-radius: 6px !important; background: #ffffff !important; cursor: pointer !important; }
"""
RESET_CSS = """
.bk-btn { height: 28px !important; min-height: 28px !important; padding: 0 6px !important; font-size: 15px !important; border: 1px solid transparent !important;
          background: transparent !important; color: #5b5e64 !important; box-shadow: none !important; border-radius: 6px !important; }
.bk-btn:hover:not(:disabled) { background: #f1f0ed !important; color: #1c1d1f !important; }
.bk-btn:disabled { color: #c9ccd1 !important; }
"""
#: a row picked from the legend is outlined in the accent colour
ROW_CSS = """
:host(.kabal-series-focus) { outline: 2px solid #1f3a5f; outline-offset: 2px; border-radius: 6px; }
"""


class SeriesRow:
    """One series: its label, a base-colour picker, a line and a marker dropdown and a reset button."""

    def __init__(self, entry: app_style.CurveEntry, colour: str, style: dict[str, Any], on_change: Callable[..., None]) -> None:
        self.key = entry.key
        self.entry = entry
        self._on_change = on_change
        self._quiet = False
        self.colour = pn.widgets.ColorPicker(
            name=f"Colour of {entry.group_label or ''} {entry.label}".strip(), value=colour, width=44, height=28, margin=0,
            stylesheets=[ROW_COLOR_CSS], css_classes=["kabal-series-colour"],
        )  # fmt: skip
        self.line = pn.widgets.Select(
            name="Line", options=list(LINE_CHOICES), value=_line_choice(style), width=96, margin=0, stylesheets=[ROW_SELECT_CSS],
            css_classes=["kabal-series-line"],
        )  # fmt: skip
        self.marker = pn.widgets.Select(
            name="Marker", options=list(MARKER_CHOICES), value=_marker_choice(style), width=96, margin=0, stylesheets=[ROW_SELECT_CSS],
            css_classes=["kabal-series-marker"],
        )  # fmt: skip
        self.reset = pn.widgets.Button(
            name="↺", description="Back to the plot's own colour and style", width=30, height=28, margin=0, button_type="light",
            stylesheets=[RESET_CSS], css_classes=["kabal-series-reset"],
        )  # fmt: skip
        label = entry.label if entry.label != entry.group_label else "all cycles"
        self.label = pn.pane.HTML(
            f"<div title='{html.escape(entry.key)}' style='font-size:13px; color:#1c1d1f; line-height:28px; white-space:nowrap; "
            f"overflow:hidden; text-overflow:ellipsis;'>{html.escape(label)}</div>",
            margin=0, styles={"flex": "1 1 auto", "min-width": "0"},
        )  # fmt: skip
        self.panel = pn.Row(
            self.label, self.colour, self.line, self.marker, self.reset, sizing_mode="stretch_width", margin=0,
            styles={"align-items": "center", "gap": "8px", "padding": "4px 0"}, css_classes=["kabal-series-row"], stylesheets=[ROW_CSS],
        )  # fmt: skip
        self.panel.series_key = entry.key  # type: ignore[attr-defined]
        for w in (self.colour, self.line, self.marker):
            w.param.watch(lambda _e: self._changed(), "value")
        self.reset.on_click(lambda _e: self._on_change_reset())

    def _changed(self) -> None:
        if not self._quiet:
            self._on_change(self)

    def _on_change_reset(self) -> None:
        self._on_change(self, reset=True)

    def set_quiet(self, colour: str, style: dict[str, Any]) -> None:
        """Show ``colour`` / ``style`` without calling back."""
        self._quiet = True
        try:
            self.colour.value = colour
            self.line.value = _line_choice(style)
            self.marker.value = _marker_choice(style)
        finally:
            self._quiet = False

    def style(self) -> dict[str, Any]:
        """The line style this row asks for (``core.plot_look`` fields)."""
        out: dict[str, Any] = {}
        dash = LINE_CHOICES.get(self.line.value)
        if dash:
            out.update(dash=dash, dash_discharge=dash)
        marker = MARKER_CHOICES.get(self.marker.value)
        if marker:
            out.update(marker)
        return out


def _line_choice(style: dict[str, Any]) -> str:
    dash = style.get("dash")
    return next((k for k, v in LINE_CHOICES.items() if v and v == dash), AS_BUILT)


def _marker_choice(style: dict[str, Any]) -> str:
    if style.get("symbol"):
        return next((k for k, v in MARKER_CHOICES.items() if v and v.get("symbol") == style["symbol"]), AS_BUILT)
    if style.get("mode") == "lines":
        return "None"
    return AS_BUILT


def series_entries(fig: go.Figure | None) -> list[app_style.CurveEntry]:
    """The series of a Compare cycling figure (one per ``meta.kabal_key``, never per cycle), grouped by experiment in drawing order."""
    if fig is None:
        return []
    keyed = {t.meta.get("kabal_key") for t in fig.data if isinstance(t.meta, dict) and t.meta.get("kabal_key")}
    return [e for e in app_style.curve_entries(fig) if e.key in keyed]


def series_colours(fig: go.Figure | None) -> dict[str, str]:
    """``{series key: base colour}`` as built (a cycle-shaded series gives its series colour, not a cycle's shade)."""
    out: dict[str, str] = {}
    for t in (fig.data if fig is not None else ()):
        meta = t.meta if isinstance(t.meta, dict) else {}
        key = meta.get("kabal_key")
        if not key or key in out:
            continue
        colour = meta.get("kabal_series")
        if not isinstance(colour, str):
            line = getattr(t, "line", None)
            colour = line.color if line is not None and isinstance(line.color, str) else None
        if not colour:
            marker = getattr(t, "marker", None)
            colour = marker.color if marker is not None and isinstance(marker.color, str) else None
        if colour:
            out[key] = colour
    return out


class SeriesEditor:
    """The drawer. ``get_figure`` gives the figure the plot shows (as built), ``get_kind`` its PlotSpec kind."""

    def __init__(self, get_figure: Callable[[], go.Figure | None], get_kind: Callable[[], str], group: str = "compare") -> None:
        self._get_figure = get_figure
        self._get_kind = get_kind
        self.group = group
        self.rows: dict[str, SeriesRow] = {}
        self._kind = ""
        self.empty = pn.pane.HTML(
            "<div style='font-size:13px; color:#5b5e64;'>This plot has no series to style. Choose Profile, dQ/dV, Capacity & CE or "
            "Retention with at least one experiment.</div>", margin=0, visible=False,
        )  # fmt: skip
        self.note = pn.pane.HTML(
            "<div style='font-size:12px; color:#5b5e64; line-height:16px;'>One row per series (experiment × current). With Shade cycles, "
            "the cycles of a series go from light to dark in its colour.</div>", margin=(0, 0, 8, 0), sizing_mode="stretch_width",
        )  # fmt: skip
        self.shade = pn.widgets.Checkbox(
            name="Shade cycles", value=True, margin=(0, 0, 4, 0), css_classes=["kabal-series-shade"],
            stylesheets=[":host { font-size: 14px; } input { width: 16px; height: 16px; accent-color: #1f3a5f; }"],
        )  # fmt: skip
        self._shade_quiet = False
        self.shade.param.watch(lambda _e: self._shade_changed(), "value")
        self.rows_box = pn.Column(sizing_mode="stretch_width", margin=0, css_classes=["kabal-series-rows"])
        self.reset_all = pn.widgets.Button(
            name="Reset all", button_type="light", height=32, margin=(12, 0, 0, 0), css_classes=["kabal-series-reset-all"],
            stylesheets=["""
.bk-btn { height: 32px !important; font-size: 14px !important; border: 1px solid #8a8f98 !important; border-radius: 6px !important;
          background: #ffffff !important; color: #1c1d1f !important; box-shadow: none !important; padding: 0 12px !important; }
.bk-btn:hover { background: #f6f5f2 !important; }
"""],
        )  # fmt: skip
        self.reset_all.on_click(lambda _e: self._reset_all())
        body = pn.Column(self.note, self.shade, self.empty, self.rows_box, self.reset_all, sizing_mode="stretch_width", margin=0)
        self.drawer = Drawer("Series", body, key="series", modal=False)

    @property
    def layer(self) -> pn.Column:
        return self.drawer.layer

    def open(self, focus_key: str | None = None) -> None:
        """Rebuild the rows from the plot shown and open the drawer; ``focus_key`` outlines that series' rows."""
        self.refresh()
        self.focus(focus_key)
        self.drawer.open()

    def refresh(self) -> None:
        """The rows follow the plot shown (its series, their colours and styles)."""
        fig = self._get_figure()
        kind = self._get_kind()
        self._kind = kind
        entries = series_entries(fig) if kind in SERIES_KINDS else []
        look = app_style.view_look(self.group, kind)
        built = series_colours(fig)
        self.rows = {}
        objects: list[Any] = []
        last_group = None
        for e in entries:
            group = e.group or e.key
            if group != last_group:
                last_group = group
                objects.append(pn.pane.HTML(
                    f"<div class='kabal-series-group' style='font-size:14px; font-weight:700; color:#1f3a5f; border-bottom:1px solid #e3e1dc; "
                    f"padding:0 0 4px 0; margin:12px 0 4px 0;'>{html.escape(e.group_label or e.label)}</div>",
                    margin=0, sizing_mode="stretch_width",
                ))  # fmt: skip
            colour = look.colors.get(e.key) or look.colors.get(e.group) or built.get(e.key) or "#000000"
            row = SeriesRow(e, _hex(colour), dict(look.styles.get(e.key) or {}), self._row_changed)
            self.rows[e.key] = row
            objects.append(row.panel)
        self.rows_box.objects = objects
        self.empty.visible = not entries
        multi = any(n > 1 for n in cycle_counts(fig).values()) if entries else False
        self.shade.visible = multi  # a plot whose series have one cycle each has nothing to shade
        self._shade_quiet = True
        try:
            self.shade.value = shade_on(look.styles)
        finally:
            self._shade_quiet = False
        self.reset_all.visible = bool(entries)
        names = {"profile": "Voltage profile", "dqdv": "dQ/dV", "capacity_ce": "Capacity & CE", "retention": "Retention"}
        n = len(entries)
        self.drawer.set_subtitle(f"{names.get(kind, kind)} · {n} series" if entries else "")

    def focus(self, key: str | None) -> None:
        """Outline the rows of ``key`` (a series key, or an experiment's legend group: all its series)."""
        for k, row in self.rows.items():
            on = bool(key) and (k == key or row.entry.group == key)
            classes = [c for c in row.panel.css_classes if c != "kabal-series-focus"]
            row.panel.css_classes = classes + (["kabal-series-focus"] if on else [])

    def _row_changed(self, row: SeriesRow, reset: bool = False) -> None:
        kind = self._kind
        look = app_style.view_look(self.group, kind)
        colors = dict(look.colors)
        styles = {k: dict(v) for k, v in look.styles.items()}
        if reset:
            colors.pop(row.key, None)
            styles.pop(row.key, None)
            built = series_colours(self._get_figure()).get(row.key, "#000000")
            row.set_quiet(_hex(built), {})
        else:
            colors[row.key] = row.colour.value
            style = row.style()
            if style:
                styles[row.key] = style
            else:
                styles.pop(row.key, None)
        try:
            app_style.set_view_look(self.group, kind, look.replace(colors=colors, styles=styles))
        except Exception:
            logger.exception("Could not apply the series style")
            raise

    def _shade_changed(self) -> None:
        if self._shade_quiet:
            return
        kind = self._kind
        look = app_style.view_look(self.group, kind)
        app_style.set_view_look(self.group, kind, look.replace(styles=with_shade(look.styles, self.shade.value)))

    def _reset_all(self) -> None:
        kind = self._kind
        look = app_style.view_look(self.group, kind)
        keys = set(self.rows)
        colors = {k: v for k, v in look.colors.items() if k not in keys}
        styles = with_shade({k: v for k, v in look.styles.items() if k not in keys}, True)
        app_style.set_view_look(self.group, kind, look.replace(colors=colors, styles=styles))
        self.refresh()


def cycle_counts(fig: go.Figure | None) -> dict[str, int]:
    """``{series key: number of cycles}`` of a cycle-shaded Compare figure (``meta.kabal_cycle``)."""
    out: dict[str, int] = {}
    for t in (fig.data if fig is not None else ()):
        meta = t.meta if isinstance(t.meta, dict) else {}
        cyc, key = meta.get("kabal_cycle"), meta.get("kabal_key")
        if key and isinstance(cyc, (list, tuple)) and len(cyc) == 2:
            out[key] = max(out.get(key, 0), int(cyc[1]))
    return out


def shade_on(styles: Any) -> bool:
    """Is "Shade cycles" on for the whole plot (the default)?"""
    whole = styles.get(pl.ALL_CURVES) or {}
    return whole.get(pl.SHADE_CYCLES) is not False


def with_shade(styles: Any, on: bool) -> dict[str, dict[str, Any]]:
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


def _hex(colour: str) -> str:
    """``#rrggbb`` for the colour picker (``rgb(...)`` and short forms are converted; anything unreadable is black)."""
    from kabal.core import figure_template as ft

    parsed = ft.parse_color(colour) if isinstance(colour, str) else None
    return (parsed or "#000000").lower()




class LegendEditIcon(pn.reactive.ReactiveHTML):
    """While ``active``, a small ✎ button next to the legend title of the Plotly plot inside the element with class ``target`` (just
    outside the legend's top-left corner when the legend has no title); a click on it adds one to ``clicks``. The legend itself keeps
    Plotly's standard behaviour (a click toggles a series, a double click isolates it)."""

    target = param.String(default="kabal-one-plot")
    active = param.Boolean(default=False)
    clicks = param.Integer(default=0)

    _template = """<div id="kabal-legend-edit-bridge" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            const deep = (root, pred, out) => {
                const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT);
                let n = walker.currentNode;
                while (n) {
                    if (n.nodeType === 1 && pred(n)) out.push(n);
                    if (n.shadowRoot) deep(n.shadowRoot, pred, out);
                    n = walker.nextNode();
                }
                return out;
            };
            const inside = (el) => {  // up through parents and shadow hosts: is the plot in the element with class data.target?
                let n = el;
                while (n) {
                    if (n.classList && n.classList.contains(data.target)) return true;
                    n = n.parentNode || n.host;
                }
                return false;
            };
            const place = () => {
                const gds = deep(document, (n) => n.classList && n.classList.contains('js-plotly-plot'), []);
                for (const gd of gds) {
                    let btn = gd.querySelector(':scope > .kabal-legend-edit');
                    const legend = gd.querySelector('.legend');
                    const box = legend ? legend.querySelector('.bg') : null;
                    const show = data.active && inside(gd) && box && box.getBoundingClientRect().width > 0;
                    if (!show) { if (btn) btn.style.display = 'none'; continue; }
                    if (!btn) {
                        btn = document.createElement('button');
                        btn.className = 'kabal-legend-edit';
                        btn.type = 'button';
                        btn.textContent = '\u270E';
                        btn.title = 'Edit series (colour, line, marker)';
                        btn.setAttribute('aria-label', 'Edit series');
                        btn.style.cssText = 'position:absolute; z-index:5; width:22px; height:22px; padding:0; margin:0; border:1px solid #c9ccd1; '
                            + 'border-radius:6px; background:#ffffff; color:#1f3a5f; font-size:13px; line-height:20px; text-align:center; '
                            + 'cursor:pointer; box-shadow:none;';
                        btn.addEventListener('mouseenter', () => { btn.style.background = '#f1f0ed'; });
                        btn.addEventListener('mouseleave', () => { btn.style.background = '#ffffff'; });
                        btn.addEventListener('click', (ev) => { ev.stopPropagation(); data.clicks = data.clicks + 1; });
                        if (getComputedStyle(gd).position === 'static') gd.style.position = 'relative';
                        gd.appendChild(btn);
                    }
                    const g = gd.getBoundingClientRect();
                    const title = legend.querySelector('.legendtitletext');
                    const t = title ? title.getBoundingClientRect() : null;
                    const b = box.getBoundingClientRect();
                    let x, y;
                    if (t && t.width > 0) { x = t.right + 6; y = t.top + t.height / 2 - 11; }
                    else { x = b.left - 26; y = b.top + 2; }  // no title: just outside the legend's top-left corner, clear of its entries
                    btn.style.left = Math.round(x - g.left) + 'px';
                    btn.style.top = Math.round(y - g.top) + 'px';
                    btn.style.display = 'block';
                }
            };
            if (state.timer) clearInterval(state.timer);
            place();
            state.timer = setInterval(place, 400);
        """,
        "active": "",
        "remove": "if (state.timer) { clearInterval(state.timer); state.timer = null; }",
    }
