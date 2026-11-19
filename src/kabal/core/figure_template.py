"""Figure style templates (Phase 8d, step F1): the model, validation, JSON round-trip, unit conversions and the five built-in presets.

A template describes everything that is "look" in a figure: the colour palette, fonts, sizes, line widths, frame, ticks, grid,
legend and the export size. Lengths are in **points** (typography, line widths, tick lengths) and **centimetres** (the figure size),
the units of print; ``pt_to_px`` / ``cm_to_px`` convert at 96 CSS px per inch (the unit Plotly draws in). Templates are stored in the
project (``storage/figure_templates.py``); the built-ins live here and are read-only.

Validation never fails silently: ``from_dict`` replaces a missing or invalid value by the default of that field (the values of the
``Kabal (screen)`` preset) and returns one warning per replacement, so the UI can show them (GEMINI.md rule 9).

Pure module: no Panel, no DuckDB, no Plotly.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import MISSING, dataclass, field, fields, replace
from typing import Any

from kabal.core import ticks as _ticks

TEMPLATE_VERSION = 1
PACK_KEY = "kabal_figure_templates"
PACK_VERSION = 1

#: id of the template used when the project has no default of its own (the app default, the look of PRD 11.5)
DEFAULT_TEMPLATE_ID = "builtin:kabal-screen"

OKABE_ITO = ("#0072B2", "#D55E00", "#009E73", "#E69F00", "#56B4E9", "#CC79A7", "#F0E442", "#000000")
ORIGIN_CLASSIC = ("#000000", "#FF0000", "#0000FF", "#008000", "#FF00FF", "#808000", "#00FFFF", "#800080")

#: named palettes offered by the editor (name -> colours)
NAMED_PALETTES: dict[str, tuple[str, ...]] = {"Okabe-Ito": OKABE_ITO, "Origin classic": ORIGIN_CLASSIC}

SEQUENTIAL_CHOICES = ("viridis", "cividis", "plasma", "magma", "inferno")
FRAME_MODES = ("box", "left_bottom")
TICK_DIRECTIONS = ("in", "out")
_tick_formats = _ticks.FORMATS
DASH_CHOICES = ("dash", "solid", "dot", "dashdot")
#: how the data curves are drawn: as the builder drew them, or forced to lines / markers / both (Phase 8d review)
CURVE_MODES = ("as_built", "lines", "markers", "lines+markers")
#: marker symbols offered by the editors (Plotly symbol names); "as_built" keeps the builder's
MARKER_SYMBOLS = ("circle", "square", "triangle-up", "diamond", "triangle-down", "cross", "x", "star")
LEGEND_POSITIONS = (
    "auto", "inside_top_right", "inside_top_left", "inside_bottom_right", "inside_bottom_left", "outside_right", "below",
)  # fmt: skip
ASPECT_CHOICES = ("4:3", "3:2", "1:1", "16:9")
DPI_CHOICES = (300, 600)

#: width of a PowerPoint 16:9 slide (13.333 in) in cm; to be confirmed by the user in PowerPoint (Design > Slide Size)
SLIDE_WIDTH_CM = 33.87

#: named figure sizes offered by the editor: (label, width in cm, aspect). "Custom" is any other width.
SIZE_CHOICES: tuple[tuple[str, float, str], ...] = (
    ("Single column", 8.5, "4:3"),
    ("Double column", 17.5, "4:3"),
    ("Full slide", SLIDE_WIDTH_CM, "16:9"),
    ("Half slide", round(SLIDE_WIDTH_CM / 2, 2), "4:3"),
)

ORIGIN_BUILTIN = "builtin"
ORIGIN_PROJECT = "project"

NAME_MAX_LEN = 80


class TemplateError(ValueError):
    """A template request that cannot be honoured (message for the user)."""


# ---------------------------------------------------------------------------------------------------------- units


def pt_to_px(pt: float) -> float:
    """Points -> CSS pixels at 96 per inch."""
    return pt * 96.0 / 72.0


def cm_to_px(cm: float) -> float:
    """Centimetres -> CSS pixels at 96 per inch."""
    return cm / 2.54 * 96.0


def aspect_ratio(aspect: str) -> float:
    """Width / height of an ``"a:b"`` aspect (4:3 -> 1.333...). An invalid text gives 4:3."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*", str(aspect))
    if not m or float(m.group(2)) <= 0 or float(m.group(1)) <= 0:
        return 4.0 / 3.0
    return float(m.group(1)) / float(m.group(2))


def height_cm(width_cm: float, aspect: str) -> float:
    """Figure height for a width and an aspect."""
    return width_cm / aspect_ratio(aspect)


#: what the plots' camera button saves (Plotly's toImageButtonOptions.format)
CAMERA_FORMATS = ("png", "svg")
#: the camera button's scale is capped (a 600 dpi template would ask the browser for an ~8000 px canvas)
CAMERA_MAX_SCALE = 8.0


def camera_options(template: FigureTemplate, filename: str = "kabal_plot") -> dict[str, Any]:
    """Plotly ``toImageButtonOptions`` of the camera button: the template's figure size (CSS px at 96 per inch) and a scale that
    gives its dpi (``export_pixels / width``; 8.5 cm at 600 dpi = 2008 px over 321 px = 6.25), in the template's camera format.
    SVG is vector: no scale."""
    w = max(1, round(cm_to_px(template.figure.width_cm)))
    h = max(1, round(w / aspect_ratio(template.figure.aspect)))
    fmt = template.export.camera_format if template.export.camera_format in CAMERA_FORMATS else "png"
    scale = 1.0 if fmt == "svg" else min(CAMERA_MAX_SCALE, max(1.0, export_pixels(template.figure.width_cm, template.export.dpi) / w))
    return {"format": fmt, "width": w, "height": h, "scale": round(scale, 3), "filename": filename}


def export_pixels(cm: float, dpi: int) -> int:
    """Pixel size of ``cm`` at ``dpi`` (8.5 cm at 600 dpi = 2008 px)."""
    return round(cm / 2.54 * dpi)


#: a raster export above this many megapixels is slow, large and rarely needed: the editor suggests 300 dpi
PNG_WARN_MEGAPIXELS = 20.0
PNG_SUGGESTED_DPI = 300


def export_megapixels(width_cm: float, height_cm_: float, dpi: int) -> float:
    """Pixels of a ``width_cm`` x ``height_cm_`` figure at ``dpi``, in millions."""
    return export_pixels(width_cm, dpi) * export_pixels(height_cm_, dpi) / 1e6


# ---------------------------------------------------------------------------------------------------------- colours

_HEX_RE = re.compile(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})")
_RGB_RE = re.compile(r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", re.IGNORECASE)


def parse_color(text: str) -> str | None:
    """``#RGB``, ``#RRGGBB``, ``RRGGBB`` or ``rgb(r, g, b)`` -> ``#RRGGBB`` (upper case), else None."""
    s = str(text).strip()
    m = _RGB_RE.fullmatch(s)
    if m:
        r, g, b = (int(x) for x in m.groups())
        if max(r, g, b) > 255:
            return None
        return f"#{r:02X}{g:02X}{b:02X}"
    m = _HEX_RE.fullmatch(s)
    if not m:
        return None
    h = m.group(1).upper()
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h


def parse_color_list(text: str) -> tuple[list[str], list[str]]:
    """A pasted list of colours (``#0072B2, #D55E00 ...``, also ``0072B2`` and ``rgb()``) -> (colours, rejected tokens)."""
    protected: list[str] = []

    def _keep(m: re.Match[str]) -> str:
        protected.append(m.group(0))
        return f"\x00{len(protected) - 1}\x00"

    tmp = _RGB_RE.sub(_keep, str(text))
    good: list[str] = []
    bad: list[str] = []
    for tok in re.split(r"[\s,;]+", tmp):
        if not tok:
            continue
        if tok.startswith("\x00"):
            tok = protected[int(tok.strip("\x00"))]
        c = parse_color(tok)
        (good if c else bad).append(c or tok)
    return good, bad


# ---------------------------------------------------------------------------------------------------------- model


def _f(default: Any, **meta: Any) -> Any:
    """A dataclass field with its validation rule (``kind``, bounds, choices) kept in the field metadata."""
    return field(default=default, metadata=meta)


@dataclass(frozen=True)
class Palette:
    """Series colours: categorical (one per experiment / series) and sequential (one per cycle / scan)."""

    categorical: tuple[str, ...] = _f(OKABE_ITO, kind="colors", max_n=16)
    sequential: str = _f("viridis", kind="choice", choices=SEQUENTIAL_CHOICES)
    seq_lo: float = _f(0.0, kind="float", min=0.0, max=1.0)
    seq_hi: float = _f(0.9, kind="float", min=0.0, max=1.0)
    seq_reverse: bool = _f(False, kind="bool")


@dataclass(frozen=True)
class FontSpec:
    """Font family and the fallback list written after it (CSS-like)."""

    family: str = _f("Arial", kind="text", max_len=80)
    fallback: str = _f("Helvetica, sans-serif", kind="text", max_len=120)


@dataclass(frozen=True)
class Sizes:
    """Text sizes in points (real sizes at the figure's physical width)."""

    axis_title: float = _f(12.0, kind="float", min=4.0, max=72.0)
    tick: float = _f(10.0, kind="float", min=4.0, max=72.0)
    legend: float = _f(9.0, kind="float", min=4.0, max=72.0)
    panel_label: float = _f(12.0, kind="float", min=4.0, max=72.0)
    annotation: float = _f(9.0, kind="float", min=4.0, max=72.0)
    title: float = _f(12.0, kind="float", min=4.0, max=72.0)


@dataclass(frozen=True)
class Lines:
    """Data lines and markers (points)."""

    width_pt: float = _f(1.5, kind="float", min=0.25, max=12.0)
    marker_size_pt: float = _f(6.0, kind="float", min=1.0, max=30.0)
    marker_edge_pt: float = _f(0.75, kind="float", min=0.0, max=6.0)
    dash_discharge: str = _f("dash", kind="choice", choices=DASH_CHOICES)
    # added in the Phase 8d review (2026-11-10): a template stored before has none of them and reads them silently as the defaults
    dash_charge: str = _f("solid", kind="choice", choices=DASH_CHOICES, optional=True)
    curve_mode: str = _f("as_built", kind="choice", choices=CURVE_MODES, optional=True)
    marker_symbol: str = _f("as_built", kind="choice", choices=("as_built", *MARKER_SYMBOLS), optional=True)


@dataclass(frozen=True)
class Frame:
    """The axes frame: a full box (mirrored axes) or left and bottom axes only."""

    mode: str = _f("box", kind="choice", choices=FRAME_MODES)
    line_pt: float = _f(1.0, kind="float", min=0.25, max=6.0)


@dataclass(frozen=True)
class Ticks:
    """Tick marks (points)."""

    direction: str = _f("in", kind="choice", choices=TICK_DIRECTIONS)
    major_len_pt: float = _f(4.0, kind="float", min=0.0, max=20.0)
    minor: bool = _f(True, kind="bool")
    minor_len_pt: float = _f(2.0, kind="float", min=0.0, max=20.0)
    line_pt: float = _f(1.0, kind="float", min=0.25, max=6.0)
    #: the number format of the tick labels of every axis (``core.ticks.FORMATS``; a plot's own setting wins), 2026-11-19
    number_format: str = _f("auto", kind="choice", choices=tuple(_tick_formats))


@dataclass(frozen=True)
class Grid:
    """Grid lines (off by default)."""

    show: bool = _f(False, kind="bool")
    colour: str = _f("#D9D9D9", kind="color")
    line_pt: float = _f(0.5, kind="float", min=0.1, max=4.0)


@dataclass(frozen=True)
class Legend:
    """Legend placement and frame."""

    position: str = _f("auto", kind="choice", choices=LEGEND_POSITIONS)
    frame: bool = _f(False, kind="bool")


@dataclass(frozen=True)
class FigureSpec:
    """The figure: background and the export size (width in cm, aspect)."""

    background: str = _f("#FFFFFF", kind="color")
    width_cm: float = _f(8.5, kind="float", min=2.0, max=100.0)
    aspect: str = _f("4:3", kind="choice", choices=ASPECT_CHOICES)


@dataclass(frozen=True)
class ExportSpec:
    """Raster export resolution."""

    dpi: int = _f(600, kind="choice", choices=DPI_CHOICES)
    #: the format of the plots' camera button (Plotly's "Download plot"): it saves at the template's size and dpi (2026-11-19)
    camera_format: str = _f("png", kind="choice", choices=CAMERA_FORMATS)


@dataclass(frozen=True)
class FigureTemplate:
    """One figure style template. Immutable: edit with :func:`dataclasses.replace` on the group, then on the template."""

    id: str
    name: str
    origin: str = ORIGIN_PROJECT
    based_on: str = ""
    palette: Palette = field(default_factory=Palette)
    font: FontSpec = field(default_factory=FontSpec)
    sizes: Sizes = field(default_factory=Sizes)
    lines: Lines = field(default_factory=Lines)
    frame: Frame = field(default_factory=Frame)
    ticks: Ticks = field(default_factory=Ticks)
    grid: Grid = field(default_factory=Grid)
    legend: Legend = field(default_factory=Legend)
    figure: FigureSpec = field(default_factory=FigureSpec)
    export: ExportSpec = field(default_factory=ExportSpec)

    @property
    def is_builtin(self) -> bool:
        return self.origin == ORIGIN_BUILTIN

    @property
    def font_stack(self) -> str:
        """The CSS font-family value: the family quoted when it has a space, then the fallback list."""
        fam = self.font.family.strip()
        if " " in fam and not fam.startswith(("'", '"')):
            fam = f'"{fam}"'
        parts = [p for p in (fam, self.font.fallback.strip()) if p]
        return ", ".join(parts)

    @property
    def size_label(self) -> str:
        """The named size matching the figure width and aspect, else ``"Custom"``."""
        for label, w, a in SIZE_CHOICES:
            if abs(self.figure.width_cm - w) < 0.005 and self.figure.aspect == a:
                return label
        return "Custom"

    def to_dict(self) -> dict[str, Any]:
        """The JSON-ready dict (``template_version`` first)."""
        d: dict[str, Any] = {
            "template_version": TEMPLATE_VERSION, "id": self.id, "name": self.name, "origin": self.origin, "based_on": self.based_on,
        }  # fmt: skip
        for group in _GROUPS:
            d[group] = _group_to_dict(getattr(self, group))
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=False, indent=2)

    def content_hash(self) -> str:
        """Hash of everything that changes how a figure looks (not the id, name, origin): the key of a figure cache."""
        d = self.to_dict()
        for k in ("id", "name", "origin", "based_on"):
            d.pop(k, None)
        return hashlib.sha1(json.dumps(d, sort_keys=True).encode("utf-8")).hexdigest()[:16]


_GROUPS = ("palette", "font", "sizes", "lines", "frame", "ticks", "grid", "legend", "figure", "export")
_GROUP_CLASSES: dict[str, Any] = {
    "palette": Palette, "font": FontSpec, "sizes": Sizes, "lines": Lines, "frame": Frame, "ticks": Ticks, "grid": Grid,
    "legend": Legend, "figure": FigureSpec, "export": ExportSpec,
}  # fmt: skip


def _group_to_dict(group: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields(group):
        v = getattr(group, f.name)
        out[f.name] = list(v) if isinstance(v, tuple) else v
    return out


def new_template_id() -> str:
    """A fresh project template id."""
    return f"tpl-{secrets.token_hex(4)}"


# ---------------------------------------------------------------------------------------------------------- validation


def _coerce(value: Any, meta: Mapping[str, Any], default: Any) -> tuple[Any, str | None]:
    """(value, problem). ``problem`` is None when ``value`` is valid, else the reason it was replaced by ``default``."""
    kind = meta.get("kind")
    if kind == "float":
        try:
            x = float(value)
        except (TypeError, ValueError):
            return default, f"{value!r} is not a number"
        if not math.isfinite(x):
            return default, f"{value!r} is not a finite number"
        if x < meta["min"] or x > meta["max"]:
            return default, f"{x:g} is outside {meta['min']:g}–{meta['max']:g}"
        return x, None
    if kind == "bool":
        if isinstance(value, bool):
            return value, None
        return default, f"{value!r} is not true/false"
    if kind == "choice":
        choices = meta["choices"]
        if isinstance(default, int) and not isinstance(default, bool):
            try:
                value = int(value)
            except (TypeError, ValueError):
                return default, f"{value!r} is not one of {list(choices)}"
        if value in choices:
            return value, None
        return default, f"{value!r} is not one of {list(choices)}"
    if kind == "color":
        c = parse_color(value) if isinstance(value, str) else None
        return (c, None) if c else (default, f"{value!r} is not a colour")
    if kind == "colors":
        if not isinstance(value, (list, tuple)) or not value:
            return default, "needs a non-empty list of colours"
        cols = [parse_color(v) if isinstance(v, str) else None for v in value]
        if any(c is None for c in cols):
            return default, "contains a value that is not a colour"
        if len(cols) > meta["max_n"]:
            return default, f"has more than {meta['max_n']} colours"
        return tuple(cols), None
    if kind == "text":
        if not isinstance(value, str) or not value.strip():
            return default, "needs a non-empty text"
        if len(value) > meta["max_len"]:
            return default, f"is longer than {meta['max_len']} characters"
        return value.strip(), None
    return value, None


def check_value(group: str, name: str, value: Any) -> tuple[Any, str | None]:
    """Validate one setting typed in the editor -> (normalised value, problem). ``problem`` is None when the value is accepted
    (a colour comes back as ``#RRGGBB``, a colour list as a tuple); otherwise it says why the value is refused."""
    cls = _GROUP_CLASSES.get(group)
    spec = {f.name: f for f in fields(cls)}.get(name) if cls is not None else None
    if spec is None:
        return value, f"{group}.{name} is not a template setting"
    value, problem = _coerce(value, spec.metadata, None)
    return value, problem


def _build_group(cls: Any, data: Any, path: str, warnings: list[str]) -> Any:
    kwargs: dict[str, Any] = {}
    if data is not None and not isinstance(data, Mapping):
        warnings.append(f"{path}: expected a group of settings, got {type(data).__name__}; defaults used")
        data = {}
    data = data or {}
    known = {f.name for f in fields(cls)}
    for key in data:
        if key not in known:
            warnings.append(f"{path}.{key}: unknown setting ignored")
    for f in fields(cls):
        default = f.default if f.default is not MISSING else f.default_factory()  # type: ignore[misc]
        if f.name not in data:
            if not f.metadata.get("optional"):  # a setting added later: a template written before simply does not have it
                warnings.append(f"{path}.{f.name}: missing; default {default!r} used")
            kwargs[f.name] = default
            continue
        value, problem = _coerce(data[f.name], f.metadata, default)
        if problem:
            warnings.append(f"{path}.{f.name}: {problem}; default {default!r} used")
        kwargs[f.name] = value
    obj = cls(**kwargs)
    if cls is Palette and obj.seq_lo >= obj.seq_hi:
        warnings.append(f"{path}: the sequential range must have start < end; default 0.0–0.9 used")
        obj = replace(obj, seq_lo=0.0, seq_hi=0.9)
    return obj


def from_dict(data: Any, *, fallback_id: str | None = None) -> tuple[FigureTemplate, list[str]]:
    """Validate a template dict -> (template, warnings). Raises :class:`TemplateError` only when ``data`` is not a template at all."""
    if not isinstance(data, Mapping):
        raise TemplateError("A template must be a JSON object.")
    warnings: list[str] = []
    version = data.get("template_version")
    if not isinstance(version, int):
        warnings.append("template_version missing; read as version 1")
    elif version > TEMPLATE_VERSION:
        raise TemplateError(f"This template was written by a newer Kabal (template_version {version}); update Kabal to read it.")
    name = str(data.get("name") or "").strip()
    if not name:
        name = "Untitled template"
        warnings.append("name missing; 'Untitled template' used")
    tid = str(data.get("id") or "").strip() or fallback_id or new_template_id()
    known = {"template_version", "id", "name", "origin", "based_on", *_GROUPS}
    for key in data:
        if key not in known:
            warnings.append(f"{key}: unknown key ignored")
    groups = {g: _build_group(_GROUP_CLASSES[g], data.get(g, {}) if g in data else {}, g, warnings) for g in _GROUPS}
    origin = ORIGIN_BUILTIN if data.get("origin") == ORIGIN_BUILTIN and str(tid).startswith("builtin:") else ORIGIN_PROJECT
    return FigureTemplate(id=tid, name=name[:NAME_MAX_LEN], origin=origin, based_on=str(data.get("based_on") or ""), **groups), warnings


def from_json(text: str) -> tuple[FigureTemplate, list[str]]:
    """Parse and validate one template JSON text."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise TemplateError(f"The text is not valid JSON ({exc}).") from exc
    return from_dict(data)


def pack_to_json(templates: Iterable[FigureTemplate]) -> str:
    """One file holding several templates (the export format): ``{"kabal_figure_templates": 1, "templates": [...]}``."""
    return json.dumps(
        {PACK_KEY: PACK_VERSION, "templates": [t.to_dict() for t in templates]}, ensure_ascii=False, indent=2
    )


def pack_from_json(text: str) -> tuple[list[FigureTemplate], list[str]]:
    """Read a pack, or a single template file, -> (templates, warnings). Raises :class:`TemplateError` for an unreadable file."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise TemplateError(f"The file is not valid JSON ({exc}).") from exc
    if isinstance(data, Mapping) and PACK_KEY in data:
        if int(data[PACK_KEY]) > PACK_VERSION:
            raise TemplateError("This file was written by a newer Kabal; update Kabal to read it.")
        items = data.get("templates")
        if not isinstance(items, list) or not items:
            raise TemplateError("The file holds no templates.")
    elif isinstance(data, Mapping) and "template_version" in data:
        items = [data]
    else:
        raise TemplateError("This file is not a Kabal figure template (no 'kabal_figure_templates' or 'template_version' key).")
    out: list[FigureTemplate] = []
    warnings: list[str] = []
    for i, item in enumerate(items, start=1):
        tpl, w = from_dict(item)
        out.append(tpl)
        warnings.extend(f"template {i} ({tpl.name}): {x}" for x in w)
    return out, warnings


# ---------------------------------------------------------------------------------------------------------- built-ins


def _builtin(slug: str, name: str, **groups: Any) -> FigureTemplate:
    return FigureTemplate(id=f"builtin:{slug}", name=name, origin=ORIGIN_BUILTIN, **groups)


#: The look the app's plots have on screen today (``plot_style.SCREEN_*``: lines 2 px, axis titles 16 px, tick labels 14 px, legend 13 px, ticks 8 px long
#: and 1.2 px wide, frame 1 px, inward ticks, no minor ticks), written in points (px x 0.75). It is the **baseline** of the live restyle
#: (``ui/app_style.py``): a template changes the app's plots by the ratio of its values to these, so this one changes nothing.
_KABAL_SCREEN = _builtin(
    "kabal-screen", "Kabal (screen)",
    sizes=Sizes(axis_title=12.0, tick=10.5, legend=9.75, panel_label=12.0, annotation=9.0, title=12.0),
    lines=Lines(width_pt=1.5, marker_size_pt=6.0, marker_edge_pt=0.75),
    frame=Frame(line_pt=0.75),
    ticks=Ticks(direction="in", major_len_pt=6.0, minor=False, minor_len_pt=2.0, line_pt=0.9),
)  # fmt: skip

_SINGLE_COLUMN = _builtin(
    "single-column", "Single column (8.5 cm)",
    sizes=Sizes(axis_title=8.0, tick=7.0, legend=7.0, panel_label=9.0, annotation=7.0, title=8.0),
    lines=Lines(width_pt=1.0, marker_size_pt=4.0, marker_edge_pt=0.5),
    frame=Frame(line_pt=0.75),
    ticks=Ticks(major_len_pt=3.0, minor_len_pt=1.5, line_pt=0.75),
    grid=Grid(line_pt=0.4),
    figure=FigureSpec(width_cm=8.5, aspect="4:3"),
)  # fmt: skip

_DOUBLE_COLUMN = _builtin(
    "double-column", "Double column (17.5 cm)",
    sizes=Sizes(axis_title=9.0, tick=8.0, legend=8.0, panel_label=10.0, annotation=8.0, title=9.0),
    lines=Lines(width_pt=1.25, marker_size_pt=5.0, marker_edge_pt=0.5),
    frame=Frame(line_pt=0.75),
    ticks=Ticks(major_len_pt=3.5, minor_len_pt=1.75, line_pt=0.75),
    grid=Grid(line_pt=0.4),
    figure=FigureSpec(width_cm=17.5, aspect="4:3"),
)  # fmt: skip

_SLIDE = _builtin(
    "slide-16x9", "Slide 16:9",
    sizes=Sizes(axis_title=18.0, tick=16.0, legend=14.0, panel_label=20.0, annotation=14.0, title=20.0),
    lines=Lines(width_pt=3.0, marker_size_pt=9.0, marker_edge_pt=1.0),
    frame=Frame(line_pt=1.5),
    ticks=Ticks(major_len_pt=6.0, minor_len_pt=3.0, line_pt=1.5),
    grid=Grid(line_pt=0.75),
    figure=FigureSpec(width_cm=SLIDE_WIDTH_CM, aspect="16:9"),
    export=ExportSpec(dpi=300),
)  # fmt: skip

_ORIGIN_LIKE = _builtin(
    "origin-like", "Origin-like",
    palette=Palette(categorical=ORIGIN_CLASSIC),
    lines=Lines(width_pt=1.8, marker_size_pt=6.0),
    ticks=Ticks(direction="in", minor=True),
    figure=FigureSpec(width_cm=8.5, aspect="4:3"),
)  # fmt: skip

#: the five read-only presets, in list order
BUILTIN_TEMPLATES: tuple[FigureTemplate, ...] = (_KABAL_SCREEN, _SINGLE_COLUMN, _DOUBLE_COLUMN, _SLIDE, _ORIGIN_LIKE)

#: the template whose values are what the app's plots look like today (see ``_KABAL_SCREEN``)
SCREEN_BASELINE: FigureTemplate = _KABAL_SCREEN


def builtin_by_id(template_id: str) -> FigureTemplate | None:
    """A built-in template by id, or None."""
    for t in BUILTIN_TEMPLATES:
        if t.id == template_id:
            return t
    return None


def unique_name(wanted: str, taken: Iterable[str]) -> str:
    """``wanted`` or ``wanted (2)``, ``wanted (3)``... so that it differs (ignoring case) from every name in ``taken``."""
    wanted = (wanted or "").strip() or "New template"
    names = {t.casefold() for t in taken}
    if wanted.casefold() not in names:
        return wanted[:NAME_MAX_LEN]
    base = re.sub(r"\s*\(\d+\)$", "", wanted)
    n = 2
    while f"{base} ({n})".casefold() in names:
        n += 1
    return f"{base} ({n})"[:NAME_MAX_LEN]
