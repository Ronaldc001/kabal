"""Client-side probe that reports the real pixel size of a Plotly plot area back to Python (Phase 9c).

The Nyquist plot needs both axis ranges computed from the real plot-area size so that 1:1 (equal Ohm per pixel) holds
exactly, also for a Max Z' zoom. The probe watches the plot found inside the wrapper element of the given CSS class (event-driven: Plotly's
``plotly_afterplot``, a ResizeObserver and a MutationObserver) and, when the inner size (``gd._fullLayout._size``)
changed, sets ``size = [width, height]``.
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
            // Event-driven, no polling: the size is read when Plotly finished drawing (plotly_afterplot, which the
            // app-wide ResizeObserver path triggers through Plotly.Plots.resize), when the wrapper is resized
            // (ResizeObserver) and when a plot is added to it (MutationObserver); it is sent only when it changed.
            const measure = () => {
                const wrap = state.wrap;
                if (!wrap) return;
                const gd = deep(wrap.shadowRoot || wrap, '.js-plotly-plot').find((g) => g._fullLayout && g.getBoundingClientRect().width > 0);
                if (!gd || !gd._fullLayout || !gd._fullLayout._size) return;
                if (!gd._kabalProbeHooked && gd.on) {
                    gd._kabalProbeHooked = true;
                    gd.on('plotly_afterplot', measure);
                }
                const w = Math.round(gd._fullLayout._size.w);
                const h = Math.round(gd._fullLayout._size.h);
                const cur = data.size || [0, 0];
                if (Math.abs(w - cur[0]) > 2 || Math.abs(h - cur[1]) > 2) data.size = [w, h];
            };
            const attach = (wrap) => {
                state.wrap = wrap;
                state.ro = new ResizeObserver(measure);
                state.ro.observe(wrap);
                state.mo = new MutationObserver(measure);
                state.mo.observe(wrap, { childList: true, subtree: true });
                measure();
            };
            // The wrapper is an ancestor of this element; Panel may attach it a moment after render, so look for it
            // on animation frames until found (bounded, then the window resize event is the last resort).
            const findWrapper = () => {
                let n = probe;
                while (n) {
                    if (n.classList && n.classList.contains(data.wrapper_class)) return n;
                    n = n.parentNode || n.host;
                }
                return deep(document, '.' + data.wrapper_class)[0] || null;
            };
            let tries = 0;
            const locate = () => {
                const wrap = findWrapper();
                if (wrap) { attach(wrap); return; }
                if (++tries < 120) state.raf = requestAnimationFrame(locate);
            };
            locate();
        """,
        "remove": """
            if (state.raf) cancelAnimationFrame(state.raf);
            if (state.ro) state.ro.disconnect();
            if (state.mo) state.mo.disconnect();
        """,
    }


def quantised(size: object, step: int = 20) -> list[int]:
    """``size`` ([w, h] px) rounded to multiples of ``step``, so a plot that is resized pixel by pixel redraws only when its automatic
    tick count could change."""
    try:
        w, h = (round(float(v) / step) * step for v in list(size)[:2])  # type: ignore[call-overload]
    except (TypeError, ValueError):
        return [0, 0]
    return [max(0, w), max(0, h)]


#: The probe sits inside plot wrappers whose CSS makes every child fill the wrapper: it must never catch the pointer.
PROBE_STYLES = {"pointer-events": "none", "visibility": "hidden"}


def size_probe_for(pane: object, wrapper_class: str) -> PlotSizeProbe:
    """A probe for the plot of ``pane`` (an ``app_style.StyledPlotly``) inside the wrapper ``.{wrapper_class}``: the measured plot area
    becomes the pane's ``size_hint`` (quantised), so its automatic tick count follows the real size (2026-11-19: the Experiment cards,
    Analyze and Compare, like a Dashboard panel). Put the probe inside that wrapper."""
    probe = PlotSizeProbe(wrapper_class=wrapper_class, margin=0, width=0, height=0, styles=PROBE_STYLES)

    def _measured(event: object) -> None:
        hint = quantised(getattr(event, "new", None))
        if min(hint) < 40:  # measured while hidden or collapsed: keep the last real size
            return
        if hint != list(getattr(pane, "size_hint", []) or []):
            pane.size_hint = hint  # type: ignore[attr-defined]

    probe.param.watch(_measured, "size")
    return probe
