"""Shared UI style tokens and stylesheets (docs/ui_style.md): the segmented control, the tab bar, the button sizes and the dashboard star.

Colours come from ``kabal.css`` (``--kabal-accent`` ...); the literal values below are the same ones, repeated because a stylesheet given to a
Panel widget lives in that widget's shadow root and cannot read the page's variables.
"""

from __future__ import annotations

ACCENT = "#1f3a5f"
BORDER = "#c9ccd1"
TEXT = "#1c1d1f"
MUTED = "#5b5e64"
#: The border of a button: 3.25 : 1 on white (the pale hairline #c9ccd1 is only 1.61 : 1, too weak to show where a button ends).
BUTTON_BORDER = "#8a8f98"

#: The spacing grid: every margin, gap and padding is a multiple of 8 px (4 px only inside a control).
GRID = 8

#: Button heights (px): S in toolbars and rows, M the default, L for the main action of a dialog.
BUTTON_HEIGHT = {"S": 28, "M": 32, "L": 40}

#: Icons are never smaller than this (px).
ICON_MIN = 16

#: Gold means ONE thing in the app: "this plot is in a dashboard". #a67c00 on white is 3.8 : 1, on the #fff8e1 fill 3.6 : 1 (WCAG 1.4.11, 3 : 1 for
#: graphics); the text itself stays in the accent colour on the pale fill (more than 10 : 1).
GOLD = "#a67c00"
GOLD_FILL = "#fff8e1"

STAR_LABEL_ADD = "☆ Add to dashboard"
STAR_LABEL_IN = "★ In dashboard"

#: ONE segmented control: a row of buttons with a shared border and a clearly FILLED active segment (accent fill, white bold text).
SEGMENTED_CSS = f"""
.bk-btn-group {{ display: inline-flex !important; border-radius: 6px !important; overflow: hidden !important; }}
.bk-btn-group .bk-btn, .bk-btn-group button {{
    background-color: #ffffff !important; color: #475569 !important; border: 1px solid #c9ccd1 !important; border-radius: 0 !important;
    font-weight: 500 !important; font-size: 14px !important; min-height: {BUTTON_HEIGHT["M"]}px !important; padding: 4px 12px !important;
    box-shadow: none !important;
}}
.bk-btn-group .bk-btn:hover:not(.bk-active), .bk-btn-group button:hover:not(.bk-active) {{ background-color: #f1f5f9 !important; color: #1e293b !important; }}
.bk-btn-group .bk-btn.bk-active, .bk-btn-group button.bk-active {{
    background-color: {ACCENT} !important; border-color: {ACCENT} !important; color: #ffffff !important; font-weight: 600 !important;
}}
"""

#: The tab bar: bold labels, an accent underline under the active tab, a hairline that separates the bar from the content.
TAB_BAR_CSS = f"""
.bk-btn-group {{
    display: flex !important; width: 100% !important; gap: 0 !important; border-radius: 0 !important; overflow: visible !important;
    border-bottom: 1px solid {BORDER} !important; background: transparent !important; padding: 0 !important;
}}
.bk-btn-group .bk-btn, .bk-btn-group button {{
    background: transparent !important; border: none !important; border-bottom: 3px solid transparent !important; border-radius: 0 !important;
    color: {MUTED} !important; font-size: 15px !important; font-weight: 600 !important; padding: 8px 20px 7px 20px !important;
    margin-bottom: -1px !important; box-shadow: none !important; min-height: 40px !important;
}}
.bk-btn-group .bk-btn:hover:not(.bk-active), .bk-btn-group button:hover:not(.bk-active) {{ color: {TEXT} !important; background: #f6f5f2 !important; }}
.bk-btn-group .bk-btn.bk-active, .bk-btn-group button.bk-active {{
    color: {ACCENT} !important; border-bottom: 3px solid {ACCENT} !important; background: transparent !important; font-weight: 700 !important;
}}
"""

_STAR_BASE = f"""
:host {{ display: inline-block; }}
.bk-btn {{
    height: {BUTTON_HEIGHT["M"]}px !important; padding: 0 12px !important; font-size: 14px !important; font-weight: 500 !important;
    color: {ACCENT} !important; background: #ffffff !important; border: 1px solid {BUTTON_BORDER} !important; border-radius: 6px !important;
    box-shadow: none !important; display: block !important; line-height: {BUTTON_HEIGHT["M"] - 2}px !important; white-space: nowrap !important;
}}
.bk-btn::first-letter {{ font-size: 18px; line-height: 1; }}
.bk-btn:hover:not(:disabled) {{ background: #f1f5f9 !important; }}
.bk-btn:disabled {{ opacity: 0.55 !important; }}
"""

#: "☆ Add to dashboard": the normal (not yet in a dashboard) state of the star.
STAR_CSS = _STAR_BASE

#: "★ In dashboard": gold icon and border, pale gold fill; gold is used nowhere else.
STAR_IN_CSS = (
    _STAR_BASE
    + f"""
.bk-btn {{ border-color: {GOLD} !important; background: {GOLD_FILL} !important; }}
.bk-btn:hover:not(:disabled) {{ background: #fff3c4 !important; }}
.bk-btn::first-letter {{ color: {GOLD}; font-size: 18px; }}
"""
)

__all__ = [
    "ACCENT",
    "BUTTON_BORDER",
    "BUTTON_HEIGHT",
    "GOLD",
    "GOLD_FILL",
    "GRID",
    "ICON_MIN",
    "SEGMENTED_CSS",
    "STAR_CSS",
    "STAR_IN_CSS",
    "STAR_LABEL_ADD",
    "STAR_LABEL_IN",
    "TAB_BAR_CSS",
]
