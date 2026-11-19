"""Compare's series editor (review of 2026-11-14, one table with the Style panel since 2026-11-15): one row per series, never per cycle.

A **series** is one experiment × current of a Compare cycling plot (an experiment that ran a single current is ONE series, whatever
its number of cycles); ``compare_colors.recolour`` gives every curve its series key (``meta.kabal_key``). The cycles of a series are
drawn as a light -> dark gradient of the series' base colour (``compare_colors.shade_cycles``), so the editor sets the base colour,
the line style and the marker of the series, never of a cycle. "Shade cycles" (on by default) turns the gradient off for the whole
plot: every cycle in its series' base colour (``curve_styles["*"]["shade_cycles"] = False``).

The editor is a non-modal drawer opened from "Series…" in Plot Options or by the ✎ icon next to the legend title
(:class:`LegendEditIcon`); on the plot a click on a legend entry edits its name and a drag moves the box (2026-11-19; the click no longer toggles the curve). Its body is the
:class:`~kabal.ui.series_table.SeriesTable` the Style panel's curve list uses too. What it sets is the plot's look
(``app_style.view_look("compare", kind)``: ``curve_colors`` and ``curve_styles``), which travels into the panel's PlotSpec when the
plot is starred.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, ClassVar

import panel as pn
import param
import plotly.graph_objects as go

from kabal.ui import app_style
from kabal.ui import series_table as st
from kabal.ui.drawer import Drawer
from kabal.ui.series_table import cycle_counts, shade_on, with_shade  # noqa: F401 - re-exported (tests, older callers)

logger = logging.getLogger(__name__)

#: the plot kinds the editor works for
SERIES_KINDS = ("profile", "dqdv", "capacity_ce", "retention")
AS_BUILT = st.AS_BUILT
LINE_CHOICES = st.LINE_CHOICES
MARKER_CHOICES = st.MARKER_CHOICES

#: "Series…" in Plot Options: an outline text button (size M) like the other text buttons
SERIES_BTN_CSS = """
.bk-btn { height: 32px !important; font-size: 14px !important; font-weight: 500 !important; border: 1px solid #8a8f98 !important;
          border-radius: 6px !important; background: #ffffff !important; color: #1c1d1f !important; box-shadow: none !important; }
.bk-btn:hover { background: #f6f5f2 !important; }
.bk-btn:focus-visible { outline: 2px solid #1f3a5f !important; outline-offset: 1px !important; }
"""
KIND_NAMES = {"profile": "Voltage profile", "dqdv": "dQ/dV", "capacity_ce": "Capacity & CE", "retention": "Retention"}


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

    def __init__(
        self, get_figure: Callable[[], go.Figure | None], get_kind: Callable[[], str], group: str = "compare",
        legend_pane: Callable[[], Any] | None = None,
    ) -> None:
        self._get_figure = get_figure
        self._get_kind = get_kind
        self.group = group
        self._kind = ""
        self._groups: dict[str, str] = {}  # series key -> its experiment's group key
        self.table = st.SeriesTable(self._colour_changed, self._style_changed, self._shade_changed, self._reset_all)
        self.empty = pn.pane.HTML(
            "<div style='font-size:13px; color:#5b5e64;'>This plot has no series to style. Choose Profile, dQ/dV, Capacity & CE or "
            "Retention with at least one experiment.</div>", margin=0, visible=False,
        )  # fmt: skip
        # the legend (2026-11-19): names (multi-line), entries shown / hidden, vertical / horizontal, position; the same section as
        # in Plot Options, bound to the same plot
        self.legend = None
        parts: list[Any] = [self.empty, self.table.panel]
        if legend_pane is not None:
            from kabal.ui.legend_name_controls import LegendNameControls

            self.legend = LegendNameControls(legend_pane, css="kabal-series-legend")
            parts.append(self.legend.box)
        body = pn.Column(*parts, sizing_mode="stretch_width", margin=0)
        self.drawer = Drawer("Series", body, key="series", modal=False)

    @property
    def layer(self) -> pn.Column:
        return self.drawer.layer

    @property
    def rows(self) -> dict[str, dict[str, Any]]:
        """``{series key: its row widgets}`` (``colour``, ``line``, ``marker``, ``panel``, ``label``)."""
        return self.table.rows

    @property
    def shade(self) -> pn.widgets.Checkbox:
        return self.table.shade

    @property
    def reset_all(self) -> pn.widgets.Button:
        return self.table.reset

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
        self._groups = {e.key: e.group for e in entries}
        look = app_style.view_look(self.group, kind)
        model = st.build_model(fig, look, entries) if entries else st.TableModel([])
        self.table.set_model(model)
        self.table.panel.visible = bool(entries)
        self.empty.visible = not entries
        n = len(entries)
        self.drawer.set_subtitle(f"{KIND_NAMES.get(kind, kind)} · {n} series" if entries else "")
        if self.legend is not None:
            self.legend.sync()

    def focus(self, key: str | None) -> None:
        """Outline the rows of ``key`` (a series key, or an experiment's legend group: all its series)."""
        self.table.focus(key, lambda k: self._groups.get(k, ""))

    def _write(self, **changes: Any) -> None:
        look = app_style.view_look(self.group, self._kind)
        try:
            app_style.set_view_look(self.group, self._kind, look.replace(**changes))
        except Exception:
            logger.exception("Could not apply the series style")
            raise

    def _colour_changed(self, key: str, colour: str) -> None:
        look = app_style.view_look(self.group, self._kind)
        self._write(colors={**look.colors, key: colour})
        if key in self.table.swatches:
            self.refresh()  # an experiment's colour re-shades its series: their swatches follow

    def _style_changed(self, key: str, line: str, marker: str) -> None:
        look = app_style.view_look(self.group, self._kind)
        styles = {k: dict(v) for k, v in look.styles.items()}
        style = st.merged_style(styles.get(key), line, marker)
        if style:
            styles[key] = style
        else:
            styles.pop(key, None)
        self._write(styles=styles)

    def _shade_changed(self, on: bool) -> None:
        look = app_style.view_look(self.group, self._kind)
        self._write(styles=with_shade(look.styles, on))

    def _reset_all(self) -> None:
        """Reset this plot: its colours, lines and markers back to the plot's own; Shade cycles on."""
        self._write(colors={}, styles={}, gradient={})
        self.refresh()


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
