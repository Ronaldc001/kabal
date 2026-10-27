"""Reliable show / hide for layouts whose stylesheet forces ``display`` (rows and cards of the Experiment view).

Panel's ``visible=False`` is overridden by a stylesheet that says ``display: flex !important``. ``hide_with_visible`` mirrors the
``visible`` flag into a ``kabal-hidden`` class that the object's own stylesheet turns into ``display: none !important``.
"""

from __future__ import annotations

from typing import Any

HIDDEN_CLASS = "kabal-hidden"

#: Add to the ``stylesheets`` of an object passed to ``hide_with_visible``; its ``display`` rule must use ``:host(:not(.kabal-hidden))``.
HIDDEN_CSS = ":host(.kabal-hidden) { display: none !important; }"


def hide_with_visible(obj: Any) -> Any:
    """Keep the ``kabal-hidden`` class and ``obj.visible`` in step (now and on every change); returns ``obj``."""

    def _sync(*_events: Any) -> None:
        classes = [c for c in (obj.css_classes or []) if c != HIDDEN_CLASS]
        if not obj.visible:
            classes.append(HIDDEN_CLASS)
        if classes != list(obj.css_classes or []):
            obj.css_classes = classes

    obj.param.watch(_sync, "visible")
    sheets = list(obj.stylesheets or [])
    if HIDDEN_CSS not in sheets:
        obj.stylesheets = [*sheets, HIDDEN_CSS]
    _sync()
    return obj
