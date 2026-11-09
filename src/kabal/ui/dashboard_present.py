"""Full-screen panel view and Present mode of the Dashboard (Phase 10 overnight round A4).

``PresentBridge`` is the small client-side piece: the *Present* button (its click requests browser full screen itself, which a
browser only allows from a user gesture), the keyboard capture (Esc, ← and →) while a full-screen view is open, and the
notification that the browser left full screen (the user pressed Esc there). ``PanelOverlay`` is the full-screen view of one
panel with ‹ / › to move between the panels, shared by *Expand* (one panel, Esc closes) and *Present* (browser full screen, one
panel per screen).
"""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any, ClassVar

import panel as pn
import param

from kabal.ui.app_style import StyledPlotly


class PresentBridge(pn.reactive.ReactiveHTML):
    """The *Present* button and the key / full-screen events of the overlay (``key_event`` is ``"<key>:<n>"``)."""

    active = param.Boolean(default=False)  # a full-screen panel view is open: capture Esc / ← / →
    fullscreen = param.Boolean(
        default=False
    )  # Python's wish: browser full screen on / off (turning it off is done here)
    key_event = param.String(default="")
    present_clicks = param.Integer(default=0)
    fullscreen_exits = param.Integer(default=0)  # the browser left full screen
    disabled = param.Boolean(default=False)

    _template = """
    <button id="present" class="kabal-dash-present-btn" onclick="${script('go')}" disabled="${disabled}"
        title="Show the panels one per screen (← / → to move, Esc to exit)"
        style="font: inherit; font-size: 14px; padding: 5px 12px; border: 1px solid #cbd5e1; border-radius: 4px; background: #ffffff; color: #1c1d1f; cursor: pointer;">▶ Present</button>
    """

    _scripts: ClassVar[dict[str, str]] = {
        "go": """
            try {
                const el = document.documentElement;
                if (el.requestFullscreen) { el.requestFullscreen().catch(() => {}); }
            } catch (e) {}
            data.present_clicks = data.present_clicks + 1;
        """,
        "fullscreen": """
            if (!data.fullscreen && document.fullscreenElement && document.exitFullscreen) { document.exitFullscreen(); }
        """,
        "render": """
            if (!state.installed) {
                state.installed = true;
                window.addEventListener('keydown', function (e) {
                    if (!data.active) { return; }
                    if (e.key === 'Escape' || e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
                        e.preventDefault();
                        e.stopPropagation();
                        state.seq = (state.seq || 0) + 1;
                        data.key_event = e.key + ':' + state.seq;
                    }
                }, true);
                document.addEventListener('fullscreenchange', function () {
                    if (!document.fullscreenElement) { data.fullscreen_exits = data.fullscreen_exits + 1; }
                });
            }
        """,
    }


_OVERLAY_STYLES = {
    "position": "fixed", "top": "0", "left": "0", "width": "100vw", "height": "100vh", "z-index": "10000",
    "background": "#ffffff", "box-sizing": "border-box", "padding": "14px 20px", "margin": "0", "overflow": "hidden",
    "flex-direction": "column", "gap": "8px",
}  # fmt: skip

_WRAPPER_CSS = """
:host { position: relative !important; box-sizing: border-box !important; }
:host > * { position: absolute !important; top: 0 !important; left: 0 !important; width: 100% !important; height: 100% !important; margin: 0 !important; }
:host .js-plotly-plot, :host .plot-container { width: 100% !important; height: 100% !important; overflow: visible !important; }
"""


class PanelOverlay:
    """Full-screen view of one dashboard panel with ‹ / › between panels and ✕ to close."""

    def __init__(self, bridge: PresentBridge, on_close: Callable[[], None], on_step: Callable[[int], None]) -> None:
        self._bridge = bridge
        self.title = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-dash-overlay-title"])
        self.counter = pn.pane.HTML("", margin=(6, 8, 0, 8), css_classes=["kabal-dash-overlay-counter"])
        self.prev_btn = pn.widgets.Button(
            name="‹", width=40, margin=0, button_type="default", css_classes=["kabal-dash-overlay-prev"]
        )
        self.next_btn = pn.widgets.Button(
            name="›", width=40, margin=0, button_type="default", css_classes=["kabal-dash-overlay-next"]
        )
        self.close_btn = pn.widgets.Button(
            name="✕ Close", width=90, margin=0, button_type="default", css_classes=["kabal-dash-overlay-close"]
        )
        self.prev_btn.on_click(lambda _e: on_step(-1))
        self.next_btn.on_click(lambda _e: on_step(1))
        self.close_btn.on_click(lambda _e: on_close())
        self.header = pn.Row(
            self.title, self.prev_btn, self.counter, self.next_btn, self.close_btn,
            sizing_mode="stretch_width", margin=0, styles={"align-items": "center", "gap": "6px", "flex": "0 0 auto"},
        )  # fmt: skip
        self.plot = StyledPlotly(
            sizing_mode="stretch_both", visible=False, margin=0,
            styles={"width": "100%", "height": "100%"}, config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )  # fmt: skip
        self.message = pn.pane.HTML(
            "", visible=False, margin=0, sizing_mode="stretch_both", css_classes=["kabal-dash-overlay-message"]
        )
        self.footer = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-dash-overlay-footer"])
        self.wrapper = pn.Column(
            self.plot, self.message, css_classes=["kabal-dash-overlay-plot"], stylesheets=[_WRAPPER_CSS],
            styles={
                "aspect-ratio": "4 / 3", "width": "min(calc(100vw - 40px), calc((100vh - 120px) * 4 / 3))",
                "height": "min(calc(100vh - 120px), calc((100vw - 40px) * 3 / 4))", "margin": "0 auto", "flex": "0 0 auto",
            },
            margin=0,
        )  # fmt: skip
        self.layout = pn.Column(
            self.header, self.wrapper, self.footer, visible=False, css_classes=["kabal-dash-overlay"],
            styles={**_OVERLAY_STYLES, "display": "none"}, margin=0,
        )  # fmt: skip

    def show(
        self, title: str, subtitle: str, figure: Any | None, message: str | None, position: int, total: int, footer: str
    ) -> None:
        """Display one panel (its figure, or a message when it cannot be drawn) as panel ``position`` of ``total`` (1-based)."""
        self.title.object = (
            f"<div style='font-size:16px; font-weight:600; color:#1c1d1f; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;' "
            f"title='{html.escape(title, quote=True)}'>{html.escape(title)}"
            f"<span style='font-size:12px; font-weight:400; color:#5b5e64; margin-left:10px;'>{html.escape(subtitle)}</span></div>"
        )
        self.counter.object = (
            f"<span class='kabal-dash-overlay-count' style='font-size:13px; color:#475569;'>{position} / {total}</span>"
        )
        self.prev_btn.disabled = total <= 1
        self.next_btn.disabled = total <= 1
        if figure is not None:
            figure.update_layout(autosize=True)
            self.plot.object = figure
            self.plot.visible, self.message.visible = True, False
        else:
            self.message.object = (
                "<div style='display:flex; align-items:center; justify-content:center; height:100%; background:#f8fafc; "
                f"border:1px dashed #cbd5e1; border-radius:6px; color:#475569; font-size:15px;'>{html.escape(message or 'Nothing to show.')}</div>"
            )
            self.plot.visible, self.message.visible = False, True
        self.footer.object = footer
        self.layout.styles = {
            **_OVERLAY_STYLES,
            "display": "flex",
        }  # an explicit display wins over Panel hiding the layout
        self.layout.visible = True
        self._bridge.active = True

    def hide(self) -> None:
        self.layout.visible = False
        self.layout.styles = {**_OVERLAY_STYLES, "display": "none"}
        self.plot.object = None
        self._bridge.active = False
