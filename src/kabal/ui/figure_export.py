"""Raster export of a styled figure (kaleido), tagged with its dpi so PowerPoint places it at the template's real size."""

from __future__ import annotations

from pathlib import Path

import plotly.graph_objects as go

from kabal.core import figure_template as ft
from kabal.core.figure_template import FigureTemplate
from kabal.core.png_dpi import set_png_dpi
from kabal.ui.figure_style import apply_template, figure_size_px


def png_bytes(fig: go.Figure, tpl: FigureTemplate) -> bytes:
    """Render an already styled figure (``apply_template(fig, tpl, 1.0)``) to PNG at the template's dpi, with the ``pHYs`` tag.

    The pixel width is ``export_pixels(width_cm, dpi)``; the figure itself is laid out at 96 dpi and scaled up.
    """
    w, h = figure_size_px(tpl, 1.0)
    scale = ft.export_pixels(tpl.figure.width_cm, tpl.export.dpi) / w
    raw = fig.to_image(format="png", width=w, height=h, scale=scale)
    return set_png_dpi(raw, tpl.export.dpi)


def export_png(fig: go.Figure, tpl: FigureTemplate, path: Path) -> Path:
    """Style ``fig`` with ``tpl`` and write ``path`` (PNG, dpi-tagged). Returns ``path``."""
    path = Path(path)
    path.write_bytes(png_bytes(apply_template(fig, tpl, 1.0), tpl))
    return path
