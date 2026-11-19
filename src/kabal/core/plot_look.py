"""How one plot looks, apart from what it plots (Phase 8d review rounds): a cycle gradient, fixed axis ranges and line styles.

Pure logic (no Plotly, Panel or DuckDB). Both are stored in a plot's PlotSpec next to its manual curve colours
(:mod:`kabal.core.curve_colors`) and are left out of the "already in a dashboard" key, like those colours.

* A **gradient** colours the curves of a plot coloured by cycle: ``{"map": "plasma"}`` (a preset colour map) or
  ``{"start": "#RRGGBB", "end": "#RRGGBB"}``. The cycles shown are spread evenly along it (first cycle at the start, last at the end).
* **Axis ranges**: ``{"x": [lo, hi], "y": [lo, hi]}``; either end may be ``None`` (that end stays automatic); an axis with both ends
  ``None`` is left out.
* **Line styles**: ``{curve key: {"mode", "dash", "dash_discharge", "symbol", "width_pt", "marker_pt"}}`` (every field optional); the key ``"*"`` is the
  whole plot and a group key (an experiment) covers its curves; the most specific style wins per field (:func:`resolve_line_style`).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from kabal.core import figure_template as ft

#: the preset colour maps of the gradient control (names of Plotly's sequential scales, lower case)
GRADIENT_MAPS: tuple[str, ...] = ("viridis", "plasma", "cividis", "inferno", "magma", "turbo")
#: the part of a preset map that is used: the light yellow end of viridis-like maps is hard to see on white (as the app's own viridis)
MAP_LO, MAP_HI = 0.0, 0.9
AXES = ("x", "y")


def clean_gradient(raw: Any) -> dict[str, str]:
    """A gradient read from JSON -> ``{"map": name}`` or ``{"start": c, "end": c}`` (normalised), else ``{}`` (no gradient)."""
    if not isinstance(raw, Mapping):
        return {}
    name = raw.get("map")
    if isinstance(name, str) and name.lower() in GRADIENT_MAPS:
        return {"map": name.lower()}
    start = ft.parse_color(str(raw.get("start"))) if isinstance(raw.get("start"), str) else None
    end = ft.parse_color(str(raw.get("end"))) if isinstance(raw.get("end"), str) else None
    if start and end:
        return {"start": start, "end": end}
    return {}


def _bound(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def clean_ranges(raw: Any) -> dict[str, list[float | None]]:
    """Axis ranges read from JSON -> ``{"x": [lo, hi], "y": [lo, hi]}`` with only the axes that set an end. A pair given the wrong way
    round is swapped; equal ends are dropped (no visible range)."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, list[float | None]] = {}
    for axis in AXES:
        pair = raw.get(axis)
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        lo, hi = _bound(pair[0]), _bound(pair[1])
        if lo is not None and hi is not None:
            if lo == hi:
                continue
            if lo > hi:
                lo, hi = hi, lo
        if lo is None and hi is None:
            continue
        out[axis] = [lo, hi]
    return out


def _rgb(colour: str) -> tuple[int, int, int]:
    c = ft.parse_color(colour) or "#000000"
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def mix(a: str, b: str, t: float) -> str:
    """The colour at ``t`` (0..1) on the straight line from ``a`` to ``b`` in RGB."""
    t = min(1.0, max(0.0, float(t)))
    ra, ga, ba = _rgb(a)
    rb, gb, bb = _rgb(b)
    return "#{:02X}{:02X}{:02X}".format(*(round(x + (y - x) * t) for x, y in ((ra, rb), (ga, gb), (ba, bb))))


def spread(n: int) -> list[float]:
    """``n`` positions spread evenly over 0..1 (one curve: 0, i.e. the start colour)."""
    if n <= 1:
        return [0.0] * max(0, n)
    return [i / (n - 1) for i in range(n)]


def shades(base: str, n: int, light: float = 0.62, dark: float = 0.38) -> list[str]:
    """``n`` shades of one hue from light (first) to dark (last): ``base`` mixed with white, then with black.

    One shade is ``base`` itself. Used by Compare's "experiment × current" colours (lowest current lightest)."""
    if n <= 1:
        return [ft.parse_color(base) or "#000000"] * max(0, n)
    out: list[str] = []
    for t in spread(n):
        if t < 0.5:
            out.append(mix("#FFFFFF", base, 1.0 - light + light * (t / 0.5)))
        else:
            out.append(mix(base, "#000000", dark * ((t - 0.5) / 0.5)))
    return out


# ---------------------------------------------------------------------------------------------------------- line and marker styles

#: the key of a line style that applies to every curve of the plot (a curve's or a group's own style wins over it)
ALL_CURVES = "*"
#: a style field (review of 2026-11-14): ``False`` draws every cycle of a Compare series in the series' base colour (no gradient)
SHADE_CYCLES = "shade_cycles"
LINE_MODES: tuple[str, ...] = ("lines", "markers", "lines+markers")
LINE_DASHES: tuple[str, ...] = ft.DASH_CHOICES
MARKER_SYMBOLS: tuple[str, ...] = ft.MARKER_SYMBOLS
#: bounds of the sizes (points), as the template's
WIDTH_PT = (0.25, 12.0)
MARKER_PT = (1.0, 30.0)
STYLE_FIELDS = ("mode", "dash", "dash_discharge", "symbol", "width_pt", "marker_pt")
MAX_STYLES = 200


def _choice(value: Any, choices: Sequence[str]) -> str | None:
    return value if isinstance(value, str) and value in choices else None


def _size(value: Any, bounds: tuple[float, float]) -> float | None:
    v = _bound(value)
    return round(min(bounds[1], max(bounds[0], v)), 3) if v is not None and v > 0 else None


def clean_line_style(raw: Any) -> dict[str, Any]:
    """One curve's line style read from JSON -> only its valid fields (``mode dash dash_discharge symbol width_pt marker_pt``; ``dash``
    is the line of a curve or of its charge half, ``dash_discharge`` that of its discharge half); ``{}`` when none."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    for name, value in (
        ("mode", _choice(raw.get("mode"), LINE_MODES)), ("dash", _choice(raw.get("dash"), LINE_DASHES)),
        ("dash_discharge", _choice(raw.get("dash_discharge"), LINE_DASHES)),
        ("symbol", _choice(raw.get("symbol"), MARKER_SYMBOLS)), ("width_pt", _size(raw.get("width_pt"), WIDTH_PT)),
        ("marker_pt", _size(raw.get("marker_pt"), MARKER_PT)),
    ):  # fmt: skip
        if value is not None:
            out[name] = value
    if isinstance(raw.get(SHADE_CYCLES), bool):  # Compare: the cycles of a series as a light -> dark gradient (True, the default) or not
        out[SHADE_CYCLES] = raw[SHADE_CYCLES]
    return out


def clean_line_styles(raw: Any) -> dict[str, dict[str, Any]]:
    """A plot's line styles read from JSON: ``{curve key or "*": style}`` (see :func:`clean_line_style`); empty styles are dropped."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        style = clean_line_style(value)
        if isinstance(key, str) and key and style:
            out[key] = style
        if len(out) >= MAX_STYLES:
            break
    return out


#: longest legend name kept (characters) and the most names one plot stores
MAX_LEGEND_NAME = 200
MAX_LEGEND_NAMES = 200


#: a legend name may span this many lines (2026-11-19: multi-line names; a line break is "\n", drawn as <br>)
MAX_LEGEND_LINES = 4


def clean_legend_name(value: Any) -> str:
    """One legend name: spaces collapsed within each line, empty lines dropped, at most :data:`MAX_LEGEND_LINES` lines (``\n``); a
    ``<br>`` (a name edited in the plot's own legend) counts as a line break."""
    if not isinstance(value, str):
        return ""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    for br in ("<br>", "<br/>", "<br />", "<BR>"):
        text = text.replace(br, "\n")
    lines = [" ".join(line.split()) for line in text.split("\n")]
    return "\n".join(line for line in lines if line)[:MAX_LEGEND_NAME].strip()


def clean_legend_names(raw: Any) -> dict[str, str]:
    """A plot's legend names read from JSON: ``{curve key: text}``. Keys and texts are stripped (:func:`clean_legend_name`; line breaks
    are kept); an empty text means "use the display name" and is dropped, so only the names the user typed remain."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        text = clean_legend_name(value)
        if isinstance(key, str) and key and text:
            out[key] = text
        if len(out) >= MAX_LEGEND_NAMES:
            break
    return out


#: the legend box of a plot (2026-11-19): where it was dragged, its layout and the entries hidden from it
LEGEND_ORIENTATIONS = ("v", "h")
LEGEND_ANCHORS_X = ("auto", "left", "center", "right")
LEGEND_ANCHORS_Y = ("auto", "top", "middle", "bottom")
MAX_HIDDEN_ENTRIES = 400


def clean_legend_layout(raw: Any) -> dict[str, Any]:
    """A plot's legend layout read from JSON: ``{"x", "y"}`` (paper coordinates, both or neither, -2..3), ``{"xanchor", "yanchor"}``
    (the anchors the position is relative to), ``"orientation"`` (``v`` / ``h``) and ``"hidden"`` (curve keys left out of the legend,
    the curves stay drawn). Only valid parts are kept; an empty dict = the legend as built."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    x, y = raw.get("x"), raw.get("y")
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) and -2.0 <= float(v) <= 3.0 for v in (x, y)):
        out["x"], out["y"] = round(float(x), 4), round(float(y), 4)  # type: ignore[arg-type]
        if raw.get("xanchor") in LEGEND_ANCHORS_X:
            out["xanchor"] = raw["xanchor"]
        if raw.get("yanchor") in LEGEND_ANCHORS_Y:
            out["yanchor"] = raw["yanchor"]
    if raw.get("orientation") in LEGEND_ORIENTATIONS:
        out["orientation"] = raw["orientation"]
    hidden = raw.get("hidden")
    if isinstance(hidden, (list, tuple)):
        keys = sorted({str(k) for k in hidden if isinstance(k, str) and k})[:MAX_HIDDEN_ENTRIES]
        if keys:
            out["hidden"] = keys
    return out


def resolve_line_style(styles: Mapping[str, Mapping[str, Any]], key: str, group: str = "") -> dict[str, Any]:
    """The style a curve is drawn with: the whole plot's (``*``), then its group's, then its own (the most specific wins per field)."""
    out: dict[str, Any] = {}
    for k in (ALL_CURVES, group, key):
        if k and k in styles:
            out.update(styles[k])
    return out


def line_style_text(style: Mapping[str, Any]) -> str:
    """``Markers · square · 6 pt`` (a style's summary line); ``As built`` when empty."""
    parts: list[str] = []
    if style.get("mode"):
        parts.append({"lines": "Line", "markers": "Markers", "lines+markers": "Line + markers"}[style["mode"]])
    if style.get("dash"):
        parts.append(style["dash"])
    if style.get("dash_discharge"):
        parts.append(f"discharge {style['dash_discharge']}")
    if style.get("width_pt"):
        parts.append(f"line {style['width_pt']:g} pt")
    if style.get("symbol"):
        parts.append(style["symbol"])
    if style.get("marker_pt"):
        parts.append(f"marker {style['marker_pt']:g} pt")
    if style.get(SHADE_CYCLES) is False:
        parts.append("cycles not shaded")
    return " · ".join(parts) if parts else "As built"


def format_bound(value: float | None) -> str:
    """A range end as typed in the controls (empty = automatic)."""
    if value is None:
        return ""
    return f"{value:.6g}"


def ranges_text(ranges: Mapping[str, Sequence[float | None]]) -> str:
    """``X 0 – 150 · Y auto – 4.2`` (the summary line of the controls); ``Automatic`` when nothing is set."""
    parts = []
    for axis in AXES:
        pair = ranges.get(axis)
        if pair:
            lo, hi = pair
            parts.append(f"{axis.upper()} {format_bound(lo) or 'auto'} – {format_bound(hi) or 'auto'}")
    return " · ".join(parts) if parts else "Automatic"
