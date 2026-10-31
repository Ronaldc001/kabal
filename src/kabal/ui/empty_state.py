"""Empty states: ONE centered column (icon, title, text, optional button), vertically centered in its area (docs/ui_style.md).

Icons are monochrome line icons in the Lucide style (24 px grid, 2 px round strokes, no fill) drawn at 32 px in the muted text colour; no emoji.
``empty_state_html`` returns the markup; a button, if any, is a separate widget that the caller puts under it in the same centered column
(``empty_state_column``).
"""

from __future__ import annotations

import html
from typing import Any

import panel as pn

MUTED = "#5b5e64"
TITLE = "#1c1d1f"

#: Lucide-style paths (viewBox 0 0 24 24): name -> inner SVG
ICONS = {
    "mouse-pointer": '<path d="M3 3l7.07 16.97 2.51-7.39 7.39-2.51L3 3z"/><path d="M13 13l6 6"/>',
    "bar-chart": '<line x1="12" y1="20" x2="12" y2="10"/><line x1="18" y1="20" x2="18" y2="4"/><line x1="6" y1="20" x2="6" y2="16"/>',
    "scale": '<path d="M12 3v18"/><path d="M5 21h14"/><path d="M3 7h18"/><path d="M3 7l3 8a3 3 0 0 0 6 0L9 7"/><path d="M12 7l3 8a3 3 0 0 0 6 0l-3-8"/>',
    "folder": '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2z"/>',
}


def icon_svg(name: str, size: int = 32, color: str = MUTED) -> str:
    """A Lucide-style line icon as inline SVG (``size`` px, stroke ``color``)."""
    return (
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{size}' height='{size}' viewBox='0 0 24 24' fill='none' stroke='{color}' "
        f"stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>{ICONS[name]}</svg>"
    )


def empty_state_html(icon: str, title: str, text: str = "", height: str = "100%") -> str:
    """Icon, title and text in one centered column that fills ``height`` and centers its content vertically."""
    body = f"<div style='font-size:14px; color:{MUTED}; max-width:320px;'>{html.escape(text)}</div>" if text else ""
    return (
        f"<div class='kabal-empty-state' style='display:flex; flex-direction:column; align-items:center; justify-content:center; "
        f"text-align:center; gap:8px; height:{height}; min-height:{height}; box-sizing:border-box; padding:16px;'>"
        f"{icon_svg(icon)}<div style='font-size:16px; font-weight:600; color:{TITLE};'>{html.escape(title)}</div>{body}</div>"
    )


def empty_state_column(icon: str, title: str, text: str = "", button: Any | None = None, **kwargs: Any) -> pn.Column:
    """The empty state with an optional button under the text, all in one centered column of the area."""
    objs: list[Any] = [pn.pane.HTML(empty_state_html(icon, title, text, height="auto"), margin=0)]
    if button is not None:
        objs.append(button)
    return pn.Column(
        *objs, sizing_mode="stretch_both", margin=0, css_classes=["kabal-empty-state-box"],
        styles={"align-items": "center", "justify-content": "center", "gap": "8px", "height": "100%", **kwargs.pop("styles", {})}, **kwargs,
    )  # fmt: skip
