"""The collapsible section card shared by every expanded side panel (XRD, cycling, EIS, DRT, Compare)."""

from __future__ import annotations

import html
import os
from collections.abc import Callable
from typing import Any

import panel as pn

#: 2026-11-20: ``flex-shrink: 0`` and ``max-height: none``: the side panel is a scrolling flex column, and Panel gives every Column
#: ``max-height: 100%``; a section taller than that was capped and drew the rest of its body over the next section (the Identify peaks
#: results over "Add a CIF…" in "vs state of charge"). Every section now takes the height of its content and the panel scrolls.
NO_SHRINK = {"flex-shrink": "0", "max-height": "none"}
SECTION_STYLES = {
    "background": "#f8fafc", "border": "1px solid #e3e8ef", "border-left": "3px solid transparent", "border-radius": "8px",
    "padding": "8px 12px", "gap": "8px", "min-width": "0", "box-sizing": "border-box", **NO_SHRINK,
}  # fmt: skip

#: open / closed state of each section for the session (keyed by the section's css class, else its title)
_SECTION_OPEN: dict[str, bool] = {}

#: Test-only: tests of other features open every card (they use controls that are folded by default) by setting this environment
#: variable to ``1``. Nothing in the app sets it; unset (the default) the cards keep their own defaults and the remembered state.
FORCE_OPEN_ENV = "KABAL_TEST_CARDS_OPEN"


def _force_open() -> bool:
    return os.environ.get(FORCE_OPEN_ENV) == "1"


SECTION_TOGGLE_CSS = """
:host { width: 100% !important; margin: 0 !important; }
.bk-btn { background: transparent !important; border: none !important; box-shadow: none !important; padding: 4px 0 !important;
  text-align: left !important; justify-content: flex-start !important; font-size: 12px !important; font-weight: 700 !important;
  letter-spacing: 0.04em !important; text-transform: uppercase !important; color: #475569 !important; min-height: 28px !important;
  white-space: normal !important; height: auto !important; line-height: 16px !important; overflow-wrap: anywhere; }
.bk-btn:hover { color: #1f3a5f !important; }
"""


def _describe(w: Any) -> str | None:
    """``label: value`` of a plain input widget (for the one-line summary of a collapsed section), None when it has nothing to say."""
    if (
        not w.visible
        or not hasattr(w, "value")
        or isinstance(w, (pn.widgets.Button, pn.widgets.FileInput, pn.widgets.TextAreaInput))
    ):
        return None
    label = (getattr(w, "name", "") or "").strip()
    v = w.value
    if isinstance(w, pn.widgets.Checkbox):
        return f"{label} ✓" if v else None
    opts = getattr(w, "options", None)
    if isinstance(opts, dict) and any(val == v for val in opts.values()):
        v = next(k for k, val in opts.items() if val == v)
    elif v is None or v == "" or v == []:
        return None
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    if isinstance(v, float):
        v = f"{v:g}"
    return f"{label}: {v}" if label else str(v)


class SectionCard(pn.Column):
    """A collapsible group of controls: a ▸ / ▾ title, a one-line summary of the current values while collapsed, and an accent border
    while open. The open / closed state is remembered per section for the session. ``append`` / ``extend`` add to the body."""

    def __init__(self, title: str, *objects: Any, css: str | None = None, note: str | None = None, open: bool = False,
                 collapsible: bool = True, summary: Callable[[], str] | None = None, classes: list[str] | None = None) -> None:  # fmt: skip
        self._key = css or title
        self._title = title
        self._collapsible = collapsible
        self._summary_fn = summary
        self._open = True if (_force_open() or not collapsible) else _SECTION_OPEN.get(self._key, open)
        self.head = pn.widgets.Button(name="", stylesheets=[SECTION_TOGGLE_CSS], sizing_mode="stretch_width", margin=0, button_type="light",
                                      css_classes=["kabal-xrd-section-title", "kabal-xrd-section-toggle"], disabled=not collapsible)  # fmt: skip
        self.summary_pane = pn.pane.HTML("", margin=(0, 0, 0, 16), sizing_mode="stretch_width", css_classes=["kabal-xrd-section-summary"],
                                         styles={"font-size": "12px", "color": "#64748b", "line-height": "16px"})  # fmt: skip
        kids: list[Any] = []
        if note:
            kids.append(
                pn.pane.HTML(
                    f"<div style='font-size:12px; color:#64748b;'>{note}</div>", margin=0, sizing_mode="stretch_width"
                )
            )
        kids.extend(objects)
        self.body = pn.Column(
            *kids,
            margin=0,
            sizing_mode="stretch_width",
            styles={"gap": "8px", "min-width": "0", **NO_SHRINK},
            css_classes=["kabal-xrd-section-body"],
        )
        super().__init__(self.head, self.summary_pane, self.body, margin=(0, 0, 8, 0), sizing_mode="stretch_width", styles=dict(SECTION_STYLES),
                         css_classes=["kabal-xrd-section", *([css] if css else []), *(classes or [])])  # fmt: skip
        self.head.on_click(lambda _e: self.toggle())
        for w in self.body.select(pn.widgets.Widget):
            if "value" in w.param:
                w.param.watch(lambda _e: self.refresh_summary(), "value")
        self._sync()

    @property
    def title(self) -> str:
        return self._title

    @property
    def is_open(self) -> bool:
        return self._open

    def toggle(self, open: bool | None = None) -> None:
        self._open = (not self._open) if open is None else bool(open)
        _SECTION_OPEN[self._key] = self._open
        self._sync()

    def set_title(self, title: str) -> None:
        self._title = title
        self._sync()

    def refresh_summary(self) -> None:
        if self._open:
            return
        if self._summary_fn is not None:
            text = self._summary_fn()
        else:
            text = " · ".join(d for d in (_describe(w) for w in self.body.select(pn.widgets.Widget)) if d)
        if len(text) > 120:
            text = text[:117] + "…"
        self.summary_pane.object = html.escape(text)
        self.summary_pane.visible = bool(text)

    def _sync(self) -> None:
        arrow = "▾" if self._open else "▸"
        self.head.name = f"{arrow}  {self._title}" if self._collapsible else self._title
        self.body.visible = self._open
        self.styles = {
            **(self.styles or {}),
            **SECTION_STYLES,
            "border-left": f"3px solid {'#1f3a5f' if self._open and self._collapsible else 'transparent'}",
        }
        self.summary_pane.visible = False
        self.refresh_summary()

    def append(self, obj: Any) -> None:  # type: ignore[override]
        self.body.append(obj)

    def extend(self, objs: Any) -> None:  # type: ignore[override]
        self.body.extend(objs)


def section_card(title: str, *objects: Any, css: str | None = None, note: str | None = None, open: bool = False, collapsible: bool = True,
                 summary: Callable[[], str] | None = None, classes: list[str] | None = None) -> SectionCard:  # fmt: skip
    """A titled, collapsible group of controls (see :class:`SectionCard`). ``open`` is the default state; ``collapsible=False`` keeps a
    plain titled card (for sections that hold a plot)."""
    return SectionCard(
        title, *objects, css=css, note=note, open=open, collapsible=collapsible, summary=summary, classes=classes
    )


def set_section_title(card: SectionCard, title: str) -> None:
    """Change the title of a :func:`section_card` (for example to show a count)."""
    card.set_title(title)
