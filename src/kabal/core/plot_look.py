"""How one plot looks, apart from what it plots (Phase 8d review round): a cycle gradient and fixed axis ranges.

Pure logic (no Plotly, Panel or DuckDB). Both are stored in a plot's PlotSpec next to its manual curve colours
(:mod:`kabal.core.curve_colors`) and are left out of the "already in a dashboard" key, like those colours.

* A **gradient** colours the curves of a plot coloured by cycle: ``{"map": "plasma"}`` (a preset colour map) or
  ``{"start": "#RRGGBB", "end": "#RRGGBB"}``. The cycles shown are spread evenly along it (first cycle at the start, last at the end).
* **Axis ranges**: ``{"x": [lo, hi], "y": [lo, hi]}``; either end may be ``None`` (that end stays automatic); an axis with both ends
  ``None`` is left out.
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
