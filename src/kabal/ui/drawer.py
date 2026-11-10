"""Overlay drawer: an editor panel that slides over the content from the right without resizing anything under it.

One component for every editor that used to push the content aside (Edit Experiment Info, the Library's bulk editors). The drawer is a
separate root of the page with ``position: fixed``: opening and closing it never changes the size of a plot under it (no relayout).

* ~420 px wide (at most 90 vw on a narrow window), the full height of the window, its own vertical scroll, a shadow on its left edge.
* Modal (the default, Edit Experiment Info): a dimmed backdrop covers the rest of the page; a click on it closes the drawer, as do the ✕
  in its header and the Esc key. Non-modal (``modal=False``, the Library bulk actions): no backdrop, the page beside the drawer stays
  usable (the Library selection can change while it is open); ✕ and Esc close it.
* The header holds the title, an optional muted subtitle (``set_subtitle``, e.g. "Applies to 3 selected") and the ✕.
* At most one drawer is open: drawers of one page are linked (:func:`link`) and opening one closes the others. Nothing is shared
  between pages (each browser session builds its own drawers).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, ClassVar

import panel as pn
import param

logger = logging.getLogger(__name__)

#: the tag kabal.html looks for to mount a drawer outside the layout flow (Bokeh hands the template a root's tags, not its classes)
DRAWER_TAG = "kabal-drawer"
DRAWER_WIDTH_PX = 420
DRAWER_MAX_VW = 90

#: the full-window layer, dimmed: it is the backdrop (out of the page flow, so showing it moves nothing)
LAYER_CSS = """
:host {
  position: fixed !important; inset: 0 !important; z-index: 950 !important;
  width: auto !important; height: auto !important; margin: 0 !important;
  background: rgba(15, 23, 42, 0.32) !important; cursor: pointer;
}
"""
#: a non-modal drawer: the layer is only the sheet's strip on the right, the rest of the page gets the clicks
NONMODAL_LAYER_CSS = f"""
:host {{
  position: fixed !important; top: 0 !important; right: 0 !important; bottom: 0 !important; left: auto !important; z-index: 950 !important;
  width: {DRAWER_WIDTH_PX}px !important; max-width: {DRAWER_MAX_VW}vw !important; height: auto !important; margin: 0 !important;
  background: transparent !important;
}}
"""
SHEET_CSS = f"""
:host {{
  position: absolute !important; top: 0 !important; right: 0 !important; bottom: 0 !important; left: auto !important;
  width: {DRAWER_WIDTH_PX}px !important; max-width: {DRAWER_MAX_VW}vw !important; height: auto !important; margin: 0 !important;
  background: #ffffff; border-left: 1px solid #e3e1dc; box-shadow: -8px 0 24px rgba(15, 23, 42, 0.18);
  overflow-y: auto !important; overflow-x: hidden !important; box-sizing: border-box; padding: 16px !important;
  display: flex !important; flex-direction: column !important; flex-wrap: nowrap !important; cursor: auto;
}}
"""
HEADER_CSS = """
:host { position: sticky !important; top: -16px; z-index: 2; background: #ffffff; margin: -16px -16px 8px -16px !important;
        padding: 16px 16px 8px 16px !important; border-bottom: 1px solid #e3e1dc; box-sizing: border-box;
        width: calc(100% + 32px) !important; max-width: none !important; }
"""
CLOSE_CSS = """
.bk-btn { font-size: 18px !important; line-height: 1 !important; padding: 4px 8px !important; border: none !important;
          background: transparent !important; color: #5b5e64 !important; box-shadow: none !important; }
.bk-btn:hover { background: #f1f0ed !important; color: #1c1d1f !important; }
"""

def _with_width(css: str, width_px: int) -> str:
    """``css`` (the sheet or the non-modal layer) for a drawer ``width_px`` wide instead of :data:`DRAWER_WIDTH_PX`."""
    return css.replace(f"width: {DRAWER_WIDTH_PX}px", f"width: {int(width_px)}px")


class DrawerKeys(pn.reactive.ReactiveHTML):
    """Invisible; while ``open`` is true, Esc anywhere on the page and a click on the backdrop of the drawer ``key`` (inside its
    layer, outside its sheet) add one to ``close_request``. The Esc is consumed (not passed on), so it closes the drawer only and
    not the expanded view under it."""

    key = param.String(default="")
    open = param.Boolean(default=False)
    close_request = param.Integer(default=0)

    _template = """<div id="kabal-drawer-keys" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            if (state.k) document.removeEventListener('keydown', state.k, true);
            if (state.c) document.removeEventListener('click', state.c, true);
            state.k = (ev) => {
                if (!data.open || ev.defaultPrevented) return;
                if (ev.key === 'Escape' || ev.keyCode === 27) {
                    // the Esc closes this drawer only: the view under it (an expanded plot, a workspace) stays open
                    ev.preventDefault();
                    ev.stopPropagation();
                    data.close_request = data.close_request + 1;
                }
            };
            state.c = (ev) => {
                if (!data.open) return;
                const path = ev.composedPath ? ev.composedPath() : [];
                const has = (cls) => path.some((n) => n && n.classList && n.classList.contains(cls));
                if (has('kabal-drawer-' + data.key) && !has('kabal-drawer-sheet-' + data.key)) {
                    data.close_request = data.close_request + 1;
                }
            };
            document.addEventListener('keydown', state.k, true);
            document.addEventListener('click', state.c, true);
        """,
        "remove": """
            if (state.k) { document.removeEventListener('keydown', state.k, true); state.k = null; }
            if (state.c) { document.removeEventListener('click', state.c, true); state.c = null; }
        """,
    }


class Drawer:
    """A titled overlay drawer around ``body``. ``layer`` is what the page mounts (a root of its own, outside the main layout)."""

    def __init__(
        self,
        title: str,
        body: Any,
        key: str,
        on_close: Callable[[], None] | None = None,
        modal: bool = True,
        width_px: int = DRAWER_WIDTH_PX,
    ) -> None:
        self.key = key
        self.modal = modal
        self._on_close = on_close
        #: the other drawers of the same page (see :func:`link`)
        self.peers: list[Drawer] = []
        self.title = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-drawer-title"])
        self.set_title(title)
        self.subtitle = pn.pane.HTML("", margin=0, visible=False, sizing_mode="stretch_width", css_classes=["kabal-drawer-subtitle"])
        self.close_btn = pn.widgets.Button(
            name="✕", width=36, height=32, margin=0, css_classes=["kabal-drawer-close"], stylesheets=[CLOSE_CSS]
        )
        self.close_btn.description = "Close (Esc)"
        self.close_btn.on_click(lambda _e: self.close())
        heading = pn.Column(self.title, self.subtitle, margin=0, sizing_mode="stretch_width", styles={"min-width": "0"})
        header = pn.Row(
            heading, self.close_btn, sizing_mode="stretch_width", css_classes=["kabal-drawer-header"], stylesheets=[HEADER_CSS],
            styles={"align-items": "center", "flex-wrap": "nowrap", "flex": "0 0 auto"},
        )  # fmt: skip
        # never shrunk or capped (Panel layouts default to max-height: 100%) to the sheet height: the sheet scrolls the whole body
        self.body = pn.Column(
            body, sizing_mode="stretch_width", margin=0, css_classes=["kabal-drawer-body"], styles={"flex": "0 0 auto", "max-height": "none"}
        )
        self.sheet = pn.Column(
            header, self.body, margin=0, css_classes=["kabal-drawer-sheet", f"kabal-drawer-sheet-{key}"],
            stylesheets=[_with_width(SHEET_CSS, width_px)],
        )
        self.keys = DrawerKeys(key=key, margin=0, width=0, height=0)
        self.keys.param.watch(lambda _e: self.close(), "close_request")
        self.layer = pn.Column(
            self.sheet, self.keys,
            visible=False, margin=0, css_classes=["kabal-drawer", f"kabal-drawer-{key}", "kabal-drawer-modal" if modal else "kabal-drawer-nonmodal"],
            stylesheets=[LAYER_CSS if modal else _with_width(NONMODAL_LAYER_CSS, width_px)],
            # the page template (kabal.html) mounts a root tagged DRAWER_TAG outside <main>, in a fixed zero-size slot
            tags=[DRAWER_TAG],
        )  # fmt: skip

    def set_title(self, title: str) -> None:
        import html

        self.title.object = (
            f"<h3 style='margin:0; color:#1f3a5f; font-size:16px; font-weight:700; line-height:32px;'>{html.escape(title)}</h3>"
        )

    def set_subtitle(self, text: str) -> None:
        """The muted line under the title (hidden when empty)."""
        import html

        self.subtitle.object = f"<div style='font-size:12px; color:#5b5e64; line-height:16px;'>{html.escape(text)}</div>" if text else ""
        self.subtitle.visible = bool(text)

    @property
    def is_open(self) -> bool:
        return bool(self.layer.visible)

    @property
    def visible(self) -> bool:
        """Alias of :attr:`is_open` (the drawer replaced panels whose ``visible`` callers and tests read)."""
        return self.is_open

    def open(self) -> None:
        """Show the drawer over the page (any other open drawer closes first)."""
        for other in self.peers:
            other.close()
        logger.info("Opening drawer %s", self.key)
        self.layer.visible = True
        self.keys.open = True

    def close(self) -> None:
        """Hide the drawer; ``on_close`` runs once per closing."""
        if not self.layer.visible:
            return
        logger.info("Closing drawer %s", self.key)
        self.layer.visible = False
        self.keys.open = False
        if self._on_close is not None:
            try:
                self._on_close()
            except Exception:  # never silent: logged, the drawer is closed anyway
                logger.exception("Error after closing drawer %s", self.key)


def link(*drawers: Drawer) -> None:
    """Make ``drawers`` (of one page) mutually exclusive: opening one closes the others."""
    for d in drawers:
        d.peers = [o for o in drawers if o is not d]
