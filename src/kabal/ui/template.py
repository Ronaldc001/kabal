"""Kabal UI Template module.

Implements KabalTemplate subclassing BasicTemplate with custom Jinja2 template
and CSS for the Clean Laboratory design system.
"""

from __future__ import annotations

import pathlib
from typing import Any, ClassVar

from panel.template.base import BasicTemplate


class KabalTemplate(BasicTemplate):
    """Clean Laboratory Panel Template for Kabal."""

    _template: ClassVar[pathlib.Path] = pathlib.Path(__file__).parent / "kabal.html"
    _css: ClassVar[list[pathlib.Path]] = [pathlib.Path(__file__).parent / "kabal.css"]

    def __init__(self, **params: Any) -> None:
        if "header_background" not in params:
            params["header_background"] = "#ffffff"
        if "header_color" not in params:
            params["header_color"] = "#1c1d1f"
        super().__init__(**params)
