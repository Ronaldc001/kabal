"""The "✎ Edit legend" toggle next to the legend of every plot (the user's answer of 2026-11-19).

Normal mode: the legend keeps Plotly's standard clicks (a click toggles a curve, a double click isolates it). "✎ Edit legend" switches
that one plot into edit mode: the legend box can be dragged and a name clicked to edit it (``StyledPlotly.legend_edit``; the drag and the
names are stored in the plot's look and so in its PlotSpec); "✓ Done" leaves it and the standard clicks come back.

One bridge for the whole app (placed once in the template). Each :class:`~kabal.ui.app_style.StyledPlotly` carries the class
``kabal-sp-<n>``; the bridge's script puts a small button just under each visible legend and, on a click, sends ``"<n>:<nonce>"`` in
``toggle``; Python flips that pane's mode and returns the plots in edit mode in ``editing`` (the button's label and colour follow).
"""

from __future__ import annotations

import json
import logging
from typing import Any, ClassVar

import panel as pn
import param

from kabal.ui import app_style

logger = logging.getLogger(__name__)

EDIT_LABEL = "✎ Edit legend"
DONE_LABEL = "✓ Done"
EDIT_TIP = "Edit the legend: drag the box, click a name to rename it (clicks on entries stop hiding curves until you press Done)"
DONE_TIP = "Leave legend editing: a click on an entry hides / shows its curve again, a double click isolates it"


def _js(text: str) -> str:
    return json.dumps(text)


_RENDER = """
            const EDIT = __EDIT__, DONE = __DONE__, EDIT_TIP = __EDIT_TIP__, DONE_TIP = __DONE_TIP__;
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
            const paneOf = (el) => {  // up through parents and shadow hosts to the element carrying kabal-sp-<n>
                let n = el;
                while (n) {
                    if (n.classList) {
                        for (const c of n.classList) { const m = /^kabal-sp-(\\d+)$/.exec(c); if (m) return parseInt(m[1], 10); }
                    }
                    n = n.parentNode || n.host;
                }
                return null;
            };
            const style = (btn, on) => {
                btn.textContent = on ? DONE : EDIT;
                btn.title = on ? DONE_TIP : EDIT_TIP;
                btn.setAttribute('aria-pressed', on ? 'true' : 'false');
                btn.style.background = on ? '#1f3a5f' : 'rgba(255,255,255,0.92)';
                btn.style.color = on ? '#ffffff' : '#1f3a5f';
                btn.style.borderColor = on ? '#1f3a5f' : '#c9ccd1';
            };
            const place = () => {
                const gds = deep(document, (n) => n.classList && n.classList.contains('js-plotly-plot'), []);
                for (const gd of gds) {
                    let btn = gd.querySelector(':scope > .kabal-legend-mode');
                    const order = paneOf(gd);
                    const legend = gd.querySelector('.legend');
                    const box = legend ? legend.querySelector('.bg') : null;
                    const b = box ? box.getBoundingClientRect() : null;
                    const show = order !== null && b && b.width > 0 && b.height > 0;
                    if (!show) { if (btn) btn.style.display = 'none'; continue; }
                    if (!btn) {
                        btn = document.createElement('button');
                        btn.className = 'kabal-legend-mode';
                        btn.type = 'button';
                        btn.style.cssText = 'position:absolute; z-index:6; height:20px; padding:0 7px; margin:0; border:1px solid #c9ccd1; '
                            + 'border-radius:10px; font-size:11px; line-height:18px; white-space:nowrap; cursor:pointer; box-shadow:none; '
                            + 'font-family:inherit;';
                        btn.addEventListener('mousedown', (ev) => { ev.stopPropagation(); });
                        btn.addEventListener('click', (ev) => {
                            ev.stopPropagation();
                            data.toggle = btn.dataset.order + ':' + Date.now();
                        });
                        if (getComputedStyle(gd).position === 'static') gd.style.position = 'relative';
                        gd.appendChild(btn);
                    }
                    btn.dataset.order = String(order);
                    style(btn, (data.editing || []).indexOf(order) >= 0);
                    const g = gd.getBoundingClientRect();
                    const w = btn.offsetWidth || 90, h = 20;
                    // 2026-11-21: never over an axis title, tick labels, an annotation or the mode bar (the "✓ Done" button sat on the
                    // x-axis title of a plot whose legend is under it): the first free spot around the legend, else the plot's top right
                    const obstacles = [];
                    for (const el of gd.querySelectorAll('.g-xtitle, .g-ytitle, .xtick text, .ytick text, .annotation, .modebar, .gtitle')) {
                        const r = el.getBoundingClientRect();
                        if (r.width > 0 && r.height > 0) obstacles.push(r);
                    }
                    const free = (x, y) => x >= g.left + 2 && x + w <= g.right - 2 && y >= g.top + 2 && y + h <= g.bottom - 2
                        && obstacles.every((r) => x + w + 2 <= r.left || x - 2 >= r.right || y + h + 2 <= r.top || y - 2 >= r.bottom);
                    const spots = [
                        [b.right - w, b.bottom + 4], [b.right - w, b.top - h - 4], [b.right + 6, b.top], [b.left - w - 6, b.top],
                        [b.left, b.bottom + 4], [b.left, b.top - h - 4], [g.right - w - 4, g.top + 4], [g.left + 4, g.top + 4],
                    ];
                    let spot = spots.find(([sx, sy]) => free(sx, sy));
                    if (!spot) {
                        spot = [b.right - w, b.bottom + 4];
                        if (spot[1] + h + 2 > g.bottom) spot[1] = b.top - h - 4;
                    }
                    const x = Math.max(g.left + 2, Math.min(spot[0], g.right - w - 2));
                    btn.style.left = Math.round(x - g.left) + 'px';
                    btn.style.top = Math.round(spot[1] - g.top) + 'px';
                    btn.style.display = 'block';
                }
            };
            if (state.timer) clearInterval(state.timer);
            place();
            state.timer = setInterval(place, 400);
            state.place = place;
"""
for _token, _text in (("__EDIT_TIP__", EDIT_TIP), ("__DONE_TIP__", DONE_TIP), ("__EDIT__", EDIT_LABEL), ("__DONE__", DONE_LABEL)):
    _RENDER = _RENDER.replace(_token, _js(_text))


class LegendModeBridge(pn.reactive.ReactiveHTML):
    """Places the toggle under every visible legend and hands its clicks to the pane (see the module docstring)."""

    toggle = param.String(default="", doc="'<pane order>:<nonce>' written by the browser on a click")
    editing = param.List(default=[], doc="style_order of the panes in edit mode (the buttons show Done)")

    _template = """<div id="kabal-legend-mode-bridge" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "render": _RENDER,
        "editing": "if (state.place) state.place();",
        "remove": "if (state.timer) { clearInterval(state.timer); state.timer = null; }",
    }

    def __init__(self, **params: Any) -> None:
        super().__init__(margin=0, width=0, height=0, **params)
        #: 1123f: told whether any plot is in edit mode (Clean plots is suspended while a legend is edited)
        self.on_editing: Any = None

    @param.depends("toggle", watch=True)
    def _on_toggle(self) -> None:
        raw = (self.toggle or "").split(":", 1)[0]
        if not raw:
            return
        try:
            order = int(raw)
        except ValueError:
            logger.error("Legend mode: a toggle for an unknown plot (%r)", self.toggle)
            return
        pane = app_style.pane_by_order(order)
        if pane is None:
            logger.warning("Legend mode: the plot %s is gone", order)
            return
        try:
            pane.toggle_legend_edit()
        except Exception:
            logger.exception("Could not switch the legend edit mode")
        self.sync()

    def sync(self) -> None:
        """Send the panes in edit mode to the browser."""
        self.editing = sorted(p.style_order for p in app_style.panes_in_legend_edit())
        if self.on_editing is not None:
            try:
                self.on_editing(bool(self.editing))
            except Exception:  # a display preference never breaks the edit mode; logged
                logger.exception("Could not suspend Clean plots for the legend edit")
