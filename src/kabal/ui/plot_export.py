"""Export one plot (Phase 8d, step F3): SVG, PDF, PNG, TIFF, the clipboard picture and the source-data CSV, with the recipe embedded.

Every format starts from the same figure: the plot as the app built it, restyled with the chosen style template at its real size
(``figure_style.style_app_figure``: the template's fonts, lines, palette, frame and the chosen size preset; plus the plot's own look:
curve colours, cycle gradient, axis ranges). It is rendered by kaleido (``go.Figure.to_image``; WebGL traces are turned into SVG ones
first, so a vector export never holds a raster). The recipe (``core.figure_recipe``) is written into each file.

Sizes: the figure is laid out at 96 CSS px per inch, so ``width_cm`` gives the SVG / PDF size exactly (a PDF page of width_cm / 2.54 × 72
points); PNG / TIFF are rendered at ``export_pixels(width_cm, dpi)`` pixels and tagged with that dpi.
"""

from __future__ import annotations

import io
import json
import logging
from dataclasses import dataclass, replace
from typing import Any

import plotly.graph_objects as go

from kabal import __version__
from kabal.core import figure_recipe as fr
from kabal.core import figure_template as ft
from kabal.core import plotspec as ps
from kabal.core.figure_template import FigureTemplate
from kabal.core.png_dpi import set_png_dpi
from kabal.ui.figure_style import figure_size_px, style_app_figure

logger = logging.getLogger(__name__)

FORMATS = ("svg", "pdf", "png", "tiff")
#: the size presets of the dialog: "template" (the template's own size) or one of ``figure_template.SIZE_CHOICES``
TEMPLATE_SIZE = "Template size"
#: the clipboard picture is capped at this width (a full slide at 600 dpi would be ~8000 px; the clipboard of some apps refuses that)
CLIPBOARD_MAX_PX = 4000


@dataclass(frozen=True)
class ExportSettings:
    """What the dialog chose."""

    template: FigureTemplate
    size: str = TEMPLATE_SIZE
    dpi: int = 600
    csv_layout: str = "wide"
    csv_metadata: bool = False  # the "#" lines (what was plotted, version) are off: Origin and pandas read the table without them
    csv_origin: bool = False  # three header rows (Long Name / Units / Comments) for Origin
    csv_resolution: str = "full"  # 2026-12-01: "full" (every point of the figure) or "displayed" (as thinned for the screen)


def sized_template(settings: ExportSettings) -> FigureTemplate:
    """The template with the chosen size preset and dpi."""
    tpl = settings.template
    for label, width_cm, aspect in ft.SIZE_CHOICES:
        if label == settings.size:
            tpl = replace(tpl, figure=replace(tpl.figure, width_cm=width_cm, aspect=aspect))
            break
    dpi = settings.dpi if settings.dpi in ft.DPI_CHOICES else tpl.export.dpi
    return replace(tpl, export=replace(tpl.export, dpi=dpi))


def _svg_traces(fig: go.Figure) -> go.Figure:
    """``fig`` with every ``Scattergl`` trace replaced by the same ``Scatter`` (a vector export must not hold a raster)."""
    if not any(t.type == "scattergl" for t in fig.data):
        return fig
    data = []
    for t in fig.data:
        if t.type == "scattergl":
            d = t.to_plotly_json()
            d.pop("type", None)
            data.append(go.Scatter(d))
        else:
            data.append(t)
    return go.Figure(data=data, layout=fig.layout)


def physical_text_sizes(fig: go.Figure, tpl: FigureTemplate) -> go.Figure:
    """In place (2026-11-20): every text of an export figure at the template's size in POINTS, whatever size its builder gave it for
    the screen. The figure is laid out at 96 CSS px per inch, so ``pt_to_px(pt)`` is that physical size at any preset: axis titles,
    tick labels (axes and colour bars), legend, annotations (labels beside the curves, notes) and the plot title."""
    s = tpl.sizes

    def px(pt: float) -> float:
        return round(ft.pt_to_px(pt), 3)

    fig.update_layout(font={"size": px(s.tick)}, legend={"font": {"size": px(s.legend)}, "title": {"font": {"size": px(s.legend)}}})
    for axis in list(fig.select_xaxes()) + list(fig.select_yaxes()):
        axis.update(tickfont={"size": px(s.tick)}, title={"font": {"size": px(s.axis_title)}})
    for ann in fig.layout.annotations:
        ann.update(font={"size": px(s.annotation)})
    if fig.layout.title is not None and fig.layout.title.text:
        fig.update_layout(title={"font": {"size": px(s.title)}})
    for trace in fig.data:
        bars = []
        if trace.type in ("heatmap", "contour", "histogram2d", "histogram2dcontour") and getattr(trace, "showscale", None) is not False:
            bars.append(trace.colorbar)
        marker = getattr(trace, "marker", None)
        if marker is not None and getattr(marker, "showscale", None):
            bars.append(marker.colorbar)
        for bar in bars:
            bar.update(tickfont={"size": px(s.tick)}, title={"font": {"size": px(s.axis_title)}})
    return fig


def export_figure(fig: go.Figure, settings: ExportSettings, look: Any = None) -> go.Figure:
    """The figure every format is rendered from (a copy; ``fig`` is not changed), and the Export dialog's preview."""
    tpl = sized_template(settings)
    out = style_app_figure(fig, tpl, 1.0, look)
    physical_text_sizes(out, tpl)
    out.update_layout(uirevision=None)
    return _svg_traces(out)


def make_recipe(spec: ps.PlotSpec | None, settings: ExportSettings, title: str = "", fmt: str = "") -> dict[str, Any]:
    tpl = sized_template(settings)
    export = {"format": fmt, "width_cm": tpl.figure.width_cm, "aspect": tpl.figure.aspect, "size": settings.size}
    if fmt in ("png", "tiff", "clipboard"):
        export["dpi"] = tpl.export.dpi
    return fr.make_recipe(ps.to_dict(spec, include_title=True) if spec is not None else None, tpl.to_dict(),
                          app_version=__version__, export=export, title=title)  # fmt: skip


def _png(fig: go.Figure, tpl: FigureTemplate, max_px: int | None = None) -> tuple[bytes, int]:
    """PNG bytes of an export figure at the template's dpi (capped at ``max_px`` wide: the dpi is lowered to fit), and the dpi used."""
    w, h = figure_size_px(tpl, 1.0)
    dpi = tpl.export.dpi
    target = ft.export_pixels(tpl.figure.width_cm, dpi)
    if max_px is not None and target > max_px:
        dpi = int(dpi * max_px / target)
        target = ft.export_pixels(tpl.figure.width_cm, dpi)
    raw = fig.to_image(format="png", width=w, height=h, scale=target / w)
    return set_png_dpi(raw, dpi), dpi


def render(fig: go.Figure, fmt: str, settings: ExportSettings, *, look: Any = None, spec: ps.PlotSpec | None = None, title: str = "") -> bytes:
    """The bytes of one export (``fmt`` in :data:`FORMATS`), with the recipe embedded."""
    if fmt not in FORMATS:
        raise ValueError(f"Unknown export format: {fmt!r}")
    tpl = sized_template(settings)
    out = export_figure(fig, settings, look)
    recipe = make_recipe(spec, settings, title, fmt)
    w, h = figure_size_px(tpl, 1.0)
    if fmt == "svg":
        svg = out.to_image(format="svg", width=w, height=h).decode("utf-8")
        return fr.embed_svg(svg, recipe).encode("utf-8")
    if fmt == "pdf":
        return fr.embed_pdf(out.to_image(format="pdf", width=w, height=h), recipe)
    png, _dpi = _png(out, tpl)
    if fmt == "png":
        return fr.embed_png(png, recipe)
    return _tiff(png, tpl.export.dpi, recipe)


def _tiff(png: bytes, dpi: int, recipe: dict[str, Any]) -> bytes:
    """A TIFF (LZW) of a PNG with its dpi and the recipe in ``ImageDescription``. Uses Pillow (a declared dependency)."""
    from PIL import Image  # Pillow is a declared dependency (pyproject.toml), also brought by Bokeh

    with Image.open(io.BytesIO(png)) as im:
        rgb = im.convert("RGB")
        buf = io.BytesIO()
        # the TIFF ImageDescription tag is ASCII: the JSON is written with escaped non-ASCII characters (json reads them back unchanged)
        text = json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        rgb.save(buf, format="TIFF", compression="tiff_lzw", dpi=(dpi, dpi), description=text)
    return buf.getvalue()


def read_tiff(data: bytes) -> tuple[dict[str, Any], tuple[float, float], tuple[int, int]]:
    """(recipe, dpi, pixel size) of a TIFF written by :func:`render`."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        desc = im.tag_v2.get(270)
        dpi = im.info.get("dpi", (0.0, 0.0))
        return fr.recipe_from_text(desc), (float(dpi[0]), float(dpi[1])), im.size


def clipboard_png(fig: go.Figure, settings: ExportSettings, *, look: Any = None, spec: ps.PlotSpec | None = None, title: str = "") -> tuple[bytes, int]:
    """The PNG for "Copy as picture" (at most :data:`CLIPBOARD_MAX_PX` wide) and the dpi it was rendered at."""
    tpl = sized_template(settings)
    png, dpi = _png(export_figure(fig, settings, look), tpl, CLIPBOARD_MAX_PX)
    return fr.embed_png(png, make_recipe(spec, settings, title, "clipboard")), dpi


# ---------------------------------------------------------------------------------------------------------- source data


def _axis_title(fig: go.Figure, axis: str) -> str:
    ax = fig.layout[axis] if axis in fig.layout else None  # noqa: SIM401  (a layout is not a dict)
    text = ax.title.text if ax is not None and ax.title is not None else None
    return fr.plain(text or ("x" if axis.startswith("x") else "y"))


def _trace_name(trace: Any, index: int) -> str:
    from kabal.ui.app_style import trace_key

    name = fr.plain(getattr(trace, "name", "") or "")
    key = trace_key(trace)
    data = getattr(trace, "customdata", None)
    try:  # a profile / dQ/dV half-cycle: its cycle and direction from the hover data
        if data is not None and len(data) and len(data[0]) >= 3 and str(data[0][1]).lstrip("-").isdigit():
            label = f"{data[0][0]} · cycle {data[0][1]} · {data[0][2]}"
            return label
    except (TypeError, IndexError):
        pass
    return name or key or f"trace {index + 1}"


def source_series(fig: go.Figure) -> list[fr.Series]:
    """The curves of a figure as drawn: every trace with data (legend-only placeholders and colour-bar helpers are left out)."""
    out: list[fr.Series] = []
    names: dict[str, int] = {}
    for i, t in enumerate(fig.data):
        x, y = getattr(t, "x", None), getattr(t, "y", None)
        if x is None or y is None or len(x) == 0 or all(v is None for v in x):
            continue
        xa = "xaxis" + (t.xaxis[1:] if getattr(t, "xaxis", None) and t.xaxis != "x" else "")
        ya = "yaxis" + (t.yaxis[1:] if getattr(t, "yaxis", None) and t.yaxis != "y" else "")
        meta = t.meta if isinstance(getattr(t, "meta", None), dict) else {}
        if meta.get("kabal_helper"):  # a drawing aid (the dashed "Connect over gaps" segment): not data
            continue
        name = _trace_name(t, i)
        if name in names:  # two traces with one name (a step cut in two, peaks): keep both apart
            names[name] += 1
            name = f"{name} ({names[name]})"
        else:
            names[name] = 1
        ys, extra = list(y), {}
        flags = meta.get("kabal_nd")
        if isinstance(flags, (list, tuple)) and len(flags) == len(ys) and any(flags):  # round 1122c: "n.d." and its bound, never a 0
            bounds = list(meta.get("kabal_nd_bound") or [None] * len(ys))
            ys = [fr.ND if nd else v for nd, v in zip(flags, ys, strict=True)]
            extra["upper bound"] = [(b if b is not None else "") if nd else "" for nd, b in zip(flags, bounds, strict=False)]
        out.append(fr.Series(name, list(x), ys, _axis_title(fig, xa), _axis_title(fig, ya), extra))
    return out


#: the data resolutions of a source-data export (2026-12-01)
CSV_RESOLUTIONS = ("full", "displayed")


def displayed_copy(fig: go.Figure) -> go.Figure:
    """``fig`` with its traces thinned as the screen shows them (``app_style.display_budget``): the "As displayed" export."""
    from kabal.ui.app_style import display_budget

    data = [t.to_plotly_json() for t in fig.data]
    thinned = display_budget(data)
    if thinned is data:
        return fig
    out = go.Figure(layout=fig.layout)
    out.add_traces(thinned)
    return out


def source_csv(
    fig: go.Figure, layout: str = "wide", *, look: Any = None, spec: ps.PlotSpec | None = None, title: str = "",
    metadata: bool = False, origin: bool = False, resolution: str = "full",
) -> bytes:
    """The source-data CSV of a plot (UTF-8 with BOM so Excel reads µ and Ω): the plotted points of every curve.

    ``metadata`` adds the ``#`` lines; ``origin`` writes the Long Name / Units / Comments header rows. Both are off by default.
    ``resolution`` (2026-12-01): ``full`` = every point the figure holds (the default; the screen may show fewer), ``displayed`` = the
    points as thinned for the screen."""
    from kabal.ui.app_style import AppStyle, styled_copy

    if resolution not in CSV_RESOLUTIONS:
        raise ValueError(f"Unknown resolution {resolution!r}")
    shown = styled_copy(fig, AppStyle(), None, look)  # the look's ranges / colours do not change the data; the curve names do not change
    if resolution == "displayed":
        shown = displayed_copy(shown)
    head = [
        f"Kabal {__version__} · source data of '{title or 'plot'}'",
        "the points as plotted (after the analysis options of the plot)"
        + (", thinned as displayed" if resolution == "displayed" else ", full resolution"),
    ]
    if spec is not None:
        head.append(f"plot: {spec.kind} · experiments: {', '.join(e.id for e in spec.experiments)}")
    meta = fig.layout.meta if isinstance(fig.layout.meta, dict) else {}
    for name, k in (meta.get("file_cycle_shifts") or {}).items():  # "Treat cycle N as cycle 1": the file's cycle number stays recoverable
        head.append(f"cycle numbering{' of ' + name if name else ''}: file cycle = cycle + {k} (earlier cycles hidden)")
    text = fr.series_csv(source_series(shown), layout, head if metadata else (), origin=origin)
    return ("﻿" + text).encode("utf-8")
