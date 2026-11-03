"""Kabal UI Template module.

Implements KabalTemplate subclassing BasicTemplate with custom Jinja2 template
and CSS for the Clean Laboratory design system.
"""

from __future__ import annotations

import hashlib
import pathlib
from typing import Any, ClassVar

from panel.template.base import BasicTemplate

KABAL_CSS = pathlib.Path(__file__).parent / "kabal.css"


def stylesheet_version(path: pathlib.Path = KABAL_CSS) -> str:
    """A short hash of the stylesheet's content, used as ``?v=`` in its URL."""
    return hashlib.sha256(path.read_bytes()).hexdigest()[:12]


class KabalTemplate(BasicTemplate):
    """Clean Laboratory Panel Template for Kabal."""

    _template: ClassVar[pathlib.Path] = pathlib.Path(__file__).parent / "kabal.html"
    _css: ClassVar[list[pathlib.Path]] = [KABAL_CSS]

    def __init__(self, **params: Any) -> None:
        if "header_background" not in params:
            params["header_background"] = "#ffffff"
        if "header_color" not in params:
            params["header_color"] = "#1c1d1f"
        super().__init__(**params)

    def resolve_resources(self, *args: Any, **kwargs: Any) -> Any:
        """Panel serves ``kabal.css`` without ``Cache-Control`` or a version in its URL, so a browser could keep using a copy cached
        from an older Kabal for hours (heuristic freshness) under a newer page (review round 6). The content hash in the URL makes
        every edited stylesheet a new URL."""
        resources = super().resolve_resources(*args, **kwargs)
        css = resources["css"]
        key = f"base_{KABAL_CSS.name}"
        if key in css and "?" not in css[key]:
            css[key] = f"{css[key]}?v={stylesheet_version()}"
        return resources
