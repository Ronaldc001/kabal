"""Catches a click on the plot button that is ALREADY selected.

A ``RadioButtonGroup`` reports nothing when the selected button is clicked again (its value does not change), but the Compare
"Plot" card must fold after that click too. This invisible element listens (capture phase, through shadow roots) for clicks on a
button of the group that carries the ``bk-active`` class and counts them in ``same_click``.
"""

from __future__ import annotations

from typing import ClassVar

import panel as pn
import param


class PlotClickBridge(pn.reactive.ReactiveHTML):
    """Invisible; ``same_click`` increases each time the selected button of the element with class ``target`` is clicked again."""

    target = param.String(default="kabal-compare-plot-buttons")
    same_click = param.Integer(default=0)

    _template = """<div id="kabal-plot-click-bridge" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            if (state.h) document.removeEventListener('click', state.h, true);
            state.h = (ev) => {
                const path = ev.composedPath ? ev.composedPath() : [];
                const btn = path.find((n) => n && n.tagName === 'BUTTON');
                if (!btn || !btn.classList.contains('bk-active')) return;
                if (!path.some((n) => n && n.classList && n.classList.contains(data.target))) return;
                data.same_click = data.same_click + 1;
            };
            document.addEventListener('click', state.h, true);
        """,
        "remove": "if (state.h) { document.removeEventListener('click', state.h, true); state.h = null; }",
    }
