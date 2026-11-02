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

#: Every analysis card of the Experiment view (voltage profile, dQ/dV, capacity, retention, EIS, XRD) has this height (px): a header row, a plot
#: area that takes the rest, and a footer with the muted "Active: ..." line.
CARD_HEIGHT_PX = 470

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

#: A link-style button for a small action inside a line of text ("Add mass"): accent text, underlined, no box.
#: Toolbar controls share ONE height (``BUTTON_HEIGHT["M"]`` = 32 px): the field stylesheet (dropdowns, inputs; it also hides the widget's own label, the
#: group label names it), the button stylesheet (buttons, downloads) and the checkbox stylesheet (box and text centered on the same line).
TOOLBAR_FIELD_CSS = f"""
:host {{ height: {BUTTON_HEIGHT["M"]}px !important; }}
.bk-input-group {{ height: {BUTTON_HEIGHT["M"]}px !important; display: flex !important; align-items: center !important; margin: 0 !important; }}
.bk-input-group > label, label.bk-input-label {{ display: none !important; }}
.bk-input, select.bk-input {{ height: {BUTTON_HEIGHT["M"]}px !important; box-sizing: border-box !important; margin: 0 !important; font-size: 14px !important; }}
"""
TOOLBAR_BUTTON_CSS = f"""
:host {{ height: {BUTTON_HEIGHT["M"]}px !important; }}
.bk-btn {{ height: {BUTTON_HEIGHT["M"]}px !important; box-sizing: border-box !important; display: inline-flex !important; align-items: center !important;
    justify-content: center !important; padding-top: 0 !important; padding-bottom: 0 !important; margin: 0 !important; font-size: 14px !important; }}
"""
#: an icon-only button (⬇ export next to the ☆): the glyph at 18 px (icons are never smaller than 16 px); the tooltip names the action
ICON_BUTTON_CSS = """
.bk-btn { font-size: 18px !important; padding: 0 !important; line-height: 1 !important; }
"""
def css_tooltip(text: str) -> str:
    """A hover tooltip drawn by CSS, for widgets whose ``description`` Panel does not render (``FileDownload``): the text appears under
    the widget while the pointer is on it. ``text`` must not contain double quotes."""
    return (
        ':host { position: relative; overflow: visible !important; }\n'
        f':host(:hover)::after {{ content: "{text}"; position: absolute; top: calc(100% + 6px); right: 0; z-index: 1000; pointer-events: none;'
        " background: #1c1d1f; color: #ffffff; font-size: 12px; line-height: 16px; padding: 4px 8px; border-radius: 4px; white-space: nowrap; }\n"
    )


#: a small, muted dropdown inside a 12 px status line ("Version: [Active processing ▾] · ..."); the label is hidden (text in front names it)
STATUS_SELECT_CSS = """
:host { height: 24px !important; }
.bk-input-group { height: 24px !important; display: flex !important; align-items: center !important; margin: 0 !important; }
.bk-input-group > label, label.bk-input-label { display: none !important; }
select.bk-input { height: 24px !important; min-height: 24px !important; font-size: 12px !important; color: #5b5e64 !important;
  padding: 0 22px 0 6px !important; margin: 0 !important; border-color: #d6d3cc !important; background-color: #ffffff !important; }
"""
TOOLBAR_CHECK_CSS = f"""
:host {{ height: {BUTTON_HEIGHT["M"]}px !important; display: flex !important; align-items: center !important; gap: 6px !important; }}
input[type=checkbox] {{ margin: 0 !important; }}
.bk-label {{ font-size: 14px !important; line-height: 1 !important; margin: 0 !important; }}
"""

LINK_BUTTON_CSS = f"""
.bk-btn {{ background: transparent !important; border: none !important; box-shadow: none !important; color: {ACCENT} !important;
    text-decoration: underline !important; font-size: 12px !important; padding: 0 2px !important; min-height: 20px !important; font-weight: 500 !important; }}
.bk-btn:hover {{ color: #142840 !important; }}
"""

#: The analysis cards are size containers (``container-name: kabal-card``): below this card width the header buttons show their icon only (☆ / ★, ⤢)
#: with the text in the tooltip, so title, chip, star and Analyze fit on one line.
CARD_CONTAINER = "kabal-card"
COMPACT_CARD_MAX_PX = 600
_COMPACT_ICON = f"""
@container {CARD_CONTAINER} (max-width: {COMPACT_CARD_MAX_PX}px) {{
  .bk-btn {{ font-size: 0 !important; width: {BUTTON_HEIGHT["M"]}px !important; min-width: {BUTTON_HEIGHT["M"]}px !important; padding: 0 !important;
             text-align: center !important; overflow: hidden !important; }}
  .bk-btn::first-letter {{ font-size: 18px !important; }}
}}
"""

#: "⤢ Analyze": the button that opens a card's analysis (expanded) view; icon only in a narrow card.
ANALYZE_CSS = f"""
:host {{ display: inline-block; }}
.bk-btn {{
    height: {BUTTON_HEIGHT["M"]}px !important; padding: 0 8px !important; font-size: 14px !important; font-weight: 500 !important; color: {ACCENT} !important;
    background: transparent !important; border: none !important; box-shadow: none !important; display: block !important; white-space: nowrap !important;
    line-height: {BUTTON_HEIGHT["M"]}px !important; cursor: pointer !important;
}}
.bk-btn::first-letter {{ font-size: 16px; }}
.bk-btn:hover {{ background: #f1f5f9 !important; }}
""" + _COMPACT_ICON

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
""" + _COMPACT_ICON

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
    "ANALYZE_CSS",
    "BUTTON_BORDER",
    "BUTTON_HEIGHT",
    "CARD_HEIGHT_PX",
    "GOLD",
    "GOLD_FILL",
    "GRID",
    "ICON_MIN",
    "LINK_BUTTON_CSS",
    "SEGMENTED_CSS",
    "STAR_CSS",
    "STAR_IN_CSS",
    "STAR_LABEL_ADD",
    "STAR_LABEL_IN",
    "TAB_BAR_CSS",
    "TOOLBAR_BUTTON_CSS",
    "TOOLBAR_CHECK_CSS",
    "TOOLBAR_FIELD_CSS",
]
