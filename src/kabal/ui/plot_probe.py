"""Client-side probe that reports the real pixel size of a Plotly plot area back to Python (Phase 9c).

The Nyquist plot needs both axis ranges computed from the real plot-area size so that 1:1 (equal Ohm per pixel) holds
exactly, also for a Max Z' zoom. The probe polls the plot found inside the wrapper element of the given CSS class and,
when the inner size (``gd._fullLayout._size``) changed, sets ``size = [width, height]``.
"""

from __future__ import annotations

from typing import ClassVar

import panel as pn
import param


class PlotSizeProbe(pn.reactive.ReactiveHTML):
    """Zero-size element: ``size`` is the inner plot-area size (px) of the plot inside ``.{wrapper_class}``."""

    wrapper_class = param.String(default="")
    size = param.List(default=[0, 0], doc="[width, height] of the plot area inside the axes, in pixels")

    _template = '<div id="probe" style="display:none; width:0; height:0;"></div>'

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            const deep = (root, sel) => {
                const out = [];
                const walk = (r) => {
                    r.querySelectorAll(sel).forEach((e) => out.push(e));
                    r.querySelectorAll('*').forEach((e) => { if (e.shadowRoot) walk(e.shadowRoot); });
                };
                walk(root);
                return out;
            };
            const measure = () => {
                const wrap = deep(document, '.' + data.wrapper_class).find((w) => w.getBoundingClientRect().width > 0);
                if (!wrap) return;
                const gd = deep(wrap.shadowRoot || wrap, '.js-plotly-plot').find((g) => g._fullLayout && g.getBoundingClientRect().width > 0);
                if (!gd || !gd._fullLayout || !gd._fullLayout._size) return;
                const w = Math.round(gd._fullLayout._size.w);
                const h = Math.round(gd._fullLayout._size.h);
                const cur = data.size || [0, 0];
                if (Math.abs(w - cur[0]) > 2 || Math.abs(h - cur[1]) > 2) data.size = [w, h];
            };
            state.timer = setInterval(measure, 400);
        """,
        "remove": """
            if (state.timer) { clearInterval(state.timer); state.timer = null; }
        """,
    }


#: The probe sits inside plot wrappers whose CSS makes every child fill the wrapper: it must never catch the pointer.
PROBE_STYLES = {"pointer-events": "none", "visibility": "hidden"}
