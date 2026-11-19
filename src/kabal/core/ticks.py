"""Axis ticks of a plot (Phase 8d review round, 2026-11-19): automatic tick counts and the manual tick settings of a plot.

Pure logic (no Plotly, Panel or DuckDB). Two parts:

* **Automatic ticks**: how many ticks an axis of a given pixel length can hold without overlapping labels
  (:func:`target_count`), the "nice" step for it (:func:`nice_step`) and whether the axis only takes whole numbers (cycle axes,
  :func:`is_integer_axis`). :func:`auto_axis_ticks` combines them into the Plotly settings of one axis.
* **Manual ticks** stored in a plot's PlotSpec (``axis_ticks``), per axis: ``{"x": {...}, "y": {...}}`` with the optional fields
  ``every`` (a fixed step; absent = automatic), ``start`` (the first tick; needs ``every``), ``minor`` (``True`` / ``False``;
  absent = the template's) and ``format`` (one of :data:`FORMATS`; absent = the template's, ``auto`` by default). Only what differs
  from automatic is stored (:func:`clean_ticks`), so an untouched plot serialises exactly as before.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

AXES = ("x", "y")
#: number formats of the tick labels -> the d3 format Plotly takes ("" = Plotly's own choice)
FORMATS: dict[str, str] = {"auto": "", "0": ".0f", "0.0": ".1f", "0.00": ".2f", "sci": ".2~e"}
FORMAT_LABELS: dict[str, str] = {"auto": "Auto", "0": "0", "0.0": "0.0", "0.00": "0.00", "sci": "Scientific"}
#: the steps (times a power of ten) an automatic axis picks from
NICE_STEPS = (1.0, 2.0, 2.5, 5.0, 10.0)
MIN_TICKS, MAX_TICKS = 2, 12
#: a label's width is about this many font sizes per character (Plotly's default sans-serif digits are ~0.6 em wide)
CHAR_EM = 0.6
GAP_EM = 1.6  # the space kept between two labels, in font sizes
#: the axis titles that mean "a cycle number": such an axis only takes whole numbers
_CYCLE_TITLE = re.compile(r"^\s*cycle(\s+(number|index|no\.?))?\s*(\(.*\))?\s*$", re.IGNORECASE)


def is_integer_axis(title: str | None) -> bool:
    """True when an axis title names a count (``Cycle``, ``Cycle number``): only whole numbers are labelled on it."""
    text = re.sub(r"<[^>]+>", "", title or "")
    return bool(_CYCLE_TITLE.match(text))


def target_count(length_px: float, font_px: float, *, horizontal: bool, label_chars: int = 6) -> int:
    """How many tick labels fit on an axis ``length_px`` long without touching (``font_px`` = label size).

    A horizontal axis needs a label width plus a gap per tick (``label_chars`` characters, e.g. ``-0.25``); a vertical axis only a line
    height plus a gap. The result is kept between :data:`MIN_TICKS` and :data:`MAX_TICKS`."""
    font = max(6.0, float(font_px))
    per_tick = font * (CHAR_EM * max(1, label_chars) + GAP_EM) if horizontal else font * (1.0 + GAP_EM)
    n = int(max(0.0, float(length_px)) // per_tick)
    return max(MIN_TICKS, min(MAX_TICKS, n))


def nice_step(span: float, n: int, *, integer: bool = False) -> float:
    """The smallest "nice" step (1, 2, 2.5, 5 times a power of ten) that puts at most ``n`` ticks over ``span``; with ``integer`` the
    step is a whole number of at least 1 (2.5 is skipped below 10)."""
    if not (span > 0 and math.isfinite(span)) or n < 1:
        return 1.0
    raw = span / n
    power = math.floor(math.log10(raw))
    for p in (power, power + 1):
        for m in NICE_STEPS:
            step = m * 10.0**p
            if integer and (step < 1.0 or step != round(step)):
                continue
            if step >= raw * (1 - 1e-9):
                return step
    return max(1.0, 10.0 ** (power + 1))


#: the tick count assumed for the whole-number decision when the axis length is not known
UNKNOWN_LENGTH_TICKS = 8


def auto_axis_ticks(
    lo: float | None,
    hi: float | None,
    length_px: float | None,
    font_px: float,
    *,
    horizontal: bool,
    integer: bool = False,
    label_chars: int = 6,
) -> dict[str, Any]:
    """The Plotly tick settings of one automatic axis.

    With a known ``length_px``: ``{"nticks": n}`` (Plotly then picks the nice step). For a whole-number axis: ``tickformat="d"`` and,
    when the data span holds fewer than ``n`` whole numbers, ``tickmode="linear", dtick=1`` so no half cycle is labelled. An axis of
    unknown length that is not a whole-number axis gets nothing (``{}``: Plotly's own choice)."""
    known = length_px is not None
    if not known and not integer:
        return {}
    n = target_count(length_px, font_px, horizontal=horizontal, label_chars=label_chars) if known else UNKNOWN_LENGTH_TICKS  # type: ignore[arg-type]
    out: dict[str, Any] = {"nticks": n} if known else {}
    if integer:
        out["tickformat"] = "d"
        if lo is not None and hi is not None and hi - lo < n:
            out.update(tickmode="linear", dtick=1)
    return out


# ------------------------------------------------------------------------------------------------------------ manual ticks


def _number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def clean_axis_ticks(raw: Any) -> dict[str, Any]:
    """One axis's tick settings read from JSON -> only the valid, non-default fields (``every`` > 0, ``start`` only with ``every``,
    ``minor`` bool, ``format`` in :data:`FORMATS` and not ``auto``)."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, Any] = {}
    every = _number(raw.get("every"))
    if every is not None and every > 0:
        out["every"] = every
        start = _number(raw.get("start"))
        if start is not None:
            out["start"] = start
    if isinstance(raw.get("minor"), bool):
        out["minor"] = raw["minor"]
    fmt = raw.get("format")
    if isinstance(fmt, str) and fmt in FORMATS and fmt != "auto":
        out["format"] = fmt
    return out


def clean_ticks(raw: Any) -> dict[str, dict[str, Any]]:
    """A plot's tick settings read from JSON -> ``{"x": {...}, "y": {...}}`` with only the axes that set something."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for axis in AXES:
        one = clean_axis_ticks(raw.get(axis))
        if one:
            out[axis] = one
    return out


def ticks_text(ticks: Mapping[str, Mapping[str, Any]]) -> str:
    """``X every 0.5 from 0 · Y minor off`` (a one-line summary); ``Automatic`` when nothing is set."""
    parts: list[str] = []
    for axis in AXES:
        t = ticks.get(axis)
        if not t:
            continue
        bits: list[str] = []
        if "every" in t:
            bits.append(f"every {t['every']:g}" + (f" from {t['start']:g}" if "start" in t else ""))
        if "minor" in t:
            bits.append("minor " + ("on" if t["minor"] else "off"))
        if "format" in t:
            bits.append(FORMAT_LABELS[t["format"]])
        parts.append(f"{axis.upper()} " + ", ".join(bits))
    return " · ".join(parts) if parts else "Automatic"


def plotly_tick_settings(t: Mapping[str, Any], *, template_minor: bool | None = None, template_format: str = "auto") -> dict[str, Any]:
    """The Plotly axis settings of one axis's manual ticks ``t`` (:func:`clean_axis_ticks`), over the template's defaults.

    ``every`` -> ``tickmode="linear"``, ``dtick`` and (with ``start``) ``tick0``; ``format`` -> ``tickformat`` (and the exponent style
    for scientific); ``minor`` -> ``minor.ticks`` is decided by the caller (it needs the axis's tick direction), so only the flag is
    returned under ``"minor"``."""
    out: dict[str, Any] = {}
    if t.get("every"):
        out.update(tickmode="linear", dtick=float(t["every"]))
        if "start" in t:
            out["tick0"] = float(t["start"])
    fmt = t.get("format")
    if not fmt or fmt == "auto":
        fmt = template_format or "auto"  # the plot's own "auto" means the template's format
    if fmt != "auto":
        out["tickformat"] = FORMATS[fmt]
        if fmt == "sci":
            out["exponentformat"] = "e"
    minor = t.get("minor", template_minor)
    if minor is not None:
        out["minor"] = bool(minor)
    return out


def merge(base: Mapping[str, Mapping[str, Any]], axis: str, **fields: Any) -> dict[str, dict[str, Any]]:
    """``base`` with ``fields`` set on ``axis`` (a field set to ``None`` is removed); the result is cleaned."""
    out: dict[str, dict[str, Any]] = {k: dict(v) for k, v in base.items()}
    one = out.setdefault(axis, {})
    for key, value in fields.items():
        if value is None:
            one.pop(key, None)
        else:
            one[key] = value
    return clean_ticks(out)
