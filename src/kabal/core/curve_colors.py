"""Curve colours: per-curve manual overrides and the consistent colour of an experiment (Phase 8d, F2).

Pure logic (no Plotly, Panel or DuckDB). A *curve key* names one legend entry of a plot; a plot's overrides are a ``{key: "#RRGGBB"}``
dict stored in its PlotSpec. An experiment may also keep one colour in every plot: it is stored as an **index** into the template's
categorical palette (so a palette change recolours it), assigned in the order experiments are first met.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from kabal.core import figure_template as ft

#: legend groups the builders use for style keys, not for data (never a curve of its own)
_RESERVED_PREFIX = "__"
MAX_OVERRIDES = 200


def curve_key(legendgroup: Any, name: Any) -> str:
    """The key of a trace: its legend group, else its name; ``""`` for a trace that is not a curve (style keys, unnamed helpers)."""
    lg = str(legendgroup or "")
    if lg and not lg.startswith(_RESERVED_PREFIX):
        return lg
    if lg.startswith(_RESERVED_PREFIX):
        return ""
    return str(name or "")


def clean_overrides(raw: Any) -> dict[str, str]:
    """A dict read from JSON -> only the entries with a text key and a valid colour (normalised ``#RRGGBB``); anything else is dropped."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, str] = {}
    for key, value in raw.items():
        colour = ft.parse_color(str(value)) if isinstance(value, str) else None
        if isinstance(key, str) and key and colour:
            out[key] = colour
        if len(out) >= MAX_OVERRIDES:
            break
    return out


def experiment_of_group(group: str, experiment_ids: Iterable[str]) -> str | None:
    """The experiment a legend group belongs to: the group is the id, ``exp_<id>`` or ``<id>-<something>``; else None."""
    g = group.removeprefix("exp_")
    best: str | None = None
    for eid in experiment_ids:
        if eid and (g == eid or g.startswith((eid + "-", eid + "_"))) and (best is None or len(eid) > len(best)):
            best = eid
    return best


def next_free_index(assigned: Mapping[str, int | None], palette_size: int) -> int:
    """The lowest palette index not used by any experiment in ``assigned``; when all are used, the least used one (colours repeat)."""
    size = max(1, palette_size)
    counts = [0] * size
    for idx in assigned.values():
        if idx is not None and 0 <= idx < size:
            counts[idx] += 1
    return counts.index(min(counts))


def assign_missing(ordered_ids: Iterable[str], assigned: Mapping[str, int | None], palette_size: int) -> dict[str, int]:
    """Palette indexes for the experiments of ``ordered_ids`` that have none yet (never changes an assigned one), in the given order."""
    current: dict[str, int | None] = dict(assigned)
    new: dict[str, int] = {}
    for eid in ordered_ids:
        if current.get(eid) is None:
            idx = next_free_index(current, palette_size)
            current[eid] = idx
            new[eid] = idx
    return new
