"""'Clean plots' mode (round 1123f): every plot without its editing chrome, for screenshots and presentations.

ON hides, on every Plotly plot of the page: the "✎ Edit legend" / "✓ Done" button (``legend_mode``), the Plotly mode bar and Plotly's
placeholder texts ("Click to enter X axis title" and the like, class ``js-placeholder``). Nothing is removed from the layout: the hidden
elements are absolutely placed or are text in reserved space, so every plot keeps its size.

The switch is in the Project ▾ menu and in the top bar (``toggle``), with the keyboard shortcut Ctrl+Shift+L. The choice is a user
preference remembered with the session (``session_key``). While a plot is in "✎ Edit legend" mode, Clean plots is suspended (the edit
needs its chrome) and comes back when editing ends.

The plots live inside Bokeh shadow roots, so a page-level stylesheet does not reach them: the bridge's script puts one small stylesheet
into each root that holds a plot and marks each plot with the class ``kabal-clean`` while the mode is in effect.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any, ClassVar

import panel as pn
import param

logger = logging.getLogger(__name__)

#: the session-state key of the preference
SESSION_KEY = "clean_plots"
SHORTCUT = "Ctrl+Shift+L"
#: the Project ▾ menu items (the current state is ticked)
MENU_ON = "✓ Clean plots (Ctrl+Shift+L)"
MENU_OFF = "Clean plots (Ctrl+Shift+L)"
#: what is hidden on a plot marked ``kabal-clean`` (the classes the tests check too)
HIDDEN_SELECTORS = (".modebar-container", ".modebar", ".kabal-legend-mode", ".js-placeholder")
CLEAN_CSS = (
    ", ".join(f".js-plotly-plot.kabal-clean {sel}" for sel in HIDDEN_SELECTORS) + " { display: none !important; }"
)

_RENDER = """
            const CSS = __CSS__;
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
            const apply = () => {
                const on = !!data.active;
                for (const gd of deep(document, (n) => n.classList && n.classList.contains('js-plotly-plot'), [])) {
                    const root = gd.getRootNode();
                    const holder = (root && root !== document && root.appendChild) ? root : document.head;
                    if (!holder.querySelector || !holder.querySelector('style.kabal-clean-style')) {
                        const st = document.createElement('style');
                        st.className = 'kabal-clean-style';
                        st.textContent = CSS;
                        holder.appendChild(st);
                    }
                    gd.classList.toggle('kabal-clean', on);
                }
            };
            if (!state.keys) {
                state.keys = (ev) => {
                    if (ev.ctrlKey && ev.shiftKey && !ev.altKey && (ev.key === 'L' || ev.key === 'l')) {
                        ev.preventDefault();
                        data.shortcut = 'key:' + Date.now();
                    }
                };
                document.addEventListener('keydown', state.keys, true);
            }
            if (state.timer) clearInterval(state.timer);
            apply();
            state.timer = setInterval(apply, 400);
            state.apply = apply;
"""
_RENDER = _RENDER.replace("__CSS__", json.dumps(CLEAN_CSS))


class CleanPlotsBridge(pn.reactive.ReactiveHTML):
    """Marks every plot clean while ``active`` and reports Ctrl+Shift+L in ``shortcut`` (see the module docstring)."""

    active = param.Boolean(default=False, doc="Clean plots in effect (the preference, unless a legend is being edited)")
    shortcut = param.String(default="", doc="'key:<nonce>' written by the browser on Ctrl+Shift+L")

    _template = """<div id="kabal-clean-plots-bridge" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "render": _RENDER,
        "active": "if (state.apply) state.apply();",
        "remove": (
            "if (state.timer) { clearInterval(state.timer); state.timer = null; }"
            "if (state.keys) { document.removeEventListener('keydown', state.keys, true); state.keys = null; }"
        ),
    }

    def __init__(self, **params: Any) -> None:
        super().__init__(margin=0, width=0, height=0, **params)


class CleanPlots:
    """The preference, its top-bar toggle and the bridge. ``on_change(on)`` is called when the user changes the preference (the app
    saves the session and refreshes its menu)."""

    def __init__(
        self, on: bool = False, on_change: Callable[[bool], None] | None = None, end_editing: Callable[[], None] | None = None
    ) -> None:
        self._on = bool(on)
        self._editing = False
        self._on_change = on_change
        #: 1123h: called when Clean plots is turned on while a legend is being edited (the edit ends: "✓ Done" never shows with it on)
        self.end_editing = end_editing
        self._silent = False
        self.bridge = CleanPlotsBridge()
        self.toggle = pn.widgets.Toggle(
            name="Clean plots", value=self._on, button_type="light", width=104, margin=0, css_classes=["kabal-clean-toggle"],
        )  # fmt: skip
        self.toggle.param.watch(lambda e: self._from_toggle(bool(e.new)), "value")
        self.bridge.param.watch(lambda _e: self.set(not self.active), "shortcut")
        self._sync()

    @property
    def on(self) -> bool:
        """The user's preference (remembered)."""
        return self._on

    @property
    def active(self) -> bool:
        """In effect now: the preference, unless a legend is being edited. The toggle and the menu show THIS (round 1123h: while a legend
        is edited Clean plots reads OFF, so its "✓ Done" is never shown with Clean plots ON)."""
        return self._on and not self._editing

    def menu_item(self) -> str:
        return MENU_ON if self.active else MENU_OFF

    def set(self, on: bool) -> None:
        """Turn Clean plots on / off (menu, toggle, shortcut). Turning it on while a legend is being edited ends that edit first."""
        on = bool(on)
        if on and self._editing and self.end_editing is not None:
            try:
                self.end_editing()
            except Exception:  # never stuck in edit mode because of a display preference; logged
                logger.exception("Could not leave the legend edit for Clean plots")
            self._editing = False
        changed = on != self._on
        self._on = on
        self._sync()
        if changed and self._on_change is not None:
            try:
                self._on_change(on)
            except Exception:  # saving a preference never breaks the page; logged
                logger.exception("Could not save the Clean plots preference")

    def set_editing(self, editing: bool) -> None:
        """A legend entered / left "✎ Edit legend" mode: Clean plots is off while it is edited (the preference is kept and comes back)."""
        self._editing = bool(editing)
        self._sync()

    def _from_toggle(self, value: bool) -> None:
        if not self._silent:
            self.set(value)

    def _sync(self) -> None:
        self.bridge.active = self.active
        if self.toggle.value != self.active:
            self._silent = True
            try:
                self.toggle.value = self.active
            finally:
                self._silent = False


def is_menu_item(action: str) -> bool:
    return action in (MENU_ON, MENU_OFF)


__all__ = [
    "CLEAN_CSS",
    "HIDDEN_SELECTORS",
    "MENU_OFF",
    "MENU_ON",
    "SESSION_KEY",
    "SHORTCUT",
    "CleanPlots",
    "CleanPlotsBridge",
    "is_menu_item",
]
