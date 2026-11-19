"""Compare's colour modes for the cycling plots (Phase 8d review round): by experiment, by current, experiment × current.

The builders draw a comparison coloured **by experiment** (one Okabe-Ito colour per cell). The two other modes recolour that figure after
the build, from each cell's rate steps (``core.analysis.rate``):

* **by current** — one colour per current (matched across the cells by C-rate or by current, like the Current chips), in order of
  increasing current (``plot_style.RATE_STEP_PALETTE``);
* **experiment × current** — each cell keeps its hue and its currents get shades of it, from light (lowest current) to dark (highest).

In both, a post-rate step stays dashed (charge dashed / discharge dotted, as in the Experiment view), and the legend is grouped by
experiment (a group title per cell, an entry per current). Profile and dQ/dV curves are one trace per half-cycle, so each trace takes
the colour of its cycle's step; a Capacity / Retention trace runs over many cycles, so it is cut into one trace per run of cycles of
the same step. A shaded trace carries ``meta = {"kabal_shade": [k, n], "kabal_base": colour}``, so the restyle (``app_style``) can
shade an experiment's consistent colour instead of the builder's.

Every recoloured curve is one **(experiment, current)** curve of its own (review 2026-11-10): its ``meta`` also holds ``kabal_key``
(``<legend group>@<current>``, the key of its manual colour and line style), ``kabal_group`` (the experiment's legend group),
``kabal_label`` (the current) and ``kabal_group_label`` (the experiment's display name), so the Style panel lists the curves grouped by
experiment, then by current, under the names the user knows. The legend entries share the legend group of the experiment's curves.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import plotly.graph_objects as go

from kabal.core import plot_look as pl
from kabal.core.analysis.rate import DEFAULT_TOLERANCE, ROLE_POST_RATE, RateStep, step_label
from kabal.ui.plot_style import RATE_STEP_PALETTE, get_dataset_color

#: the PlotSpec ``display.color_by`` values of Compare, and their labels in the view
MODES = ("experiment", "current", "experiment_current")
MODE_LABELS = {"experiment": "Experiment", "current": "Current", "experiment_current": "Exp. × current"}
CYCLING_KINDS = ("profile", "dqdv", "capacity_ce", "retention")
_GREY = "#94a3b8"  # incomplete cycles: never recoloured
_UNKNOWN = "current unknown"
#: the label of the one series of an experiment that ran a single current (or none detected)
ALL_CYCLES = "all cycles"


@dataclass(frozen=True)
class CurrentClass:
    """One current of the comparison (the same current in several cells, matched within the tolerance)."""

    index: int  #: 0 = lowest current
    value: float  #: the matched value (A, or a C-rate)
    label: str


def _value(step: RateStep, basis: str) -> float | None:
    v = step.c_rate if basis == "c_rate" else step.nominal_A
    return float(v) if v and math.isfinite(v) and v > 0 else None


def current_classes(rate_steps: Mapping[str, Sequence[RateStep]], basis: str = "current") -> dict[tuple[str, int], tuple[CurrentClass, bool]]:
    """``{(experiment id, cycle): (its current class, post-rate)}`` for every cycle of every step; the classes are numbered from the
    lowest current. ``basis`` ``c_rate`` matches by C-rate when every step has one (else by current)."""
    steps = [(eid, st) for eid, sts in rate_steps.items() for st in sts]
    if basis == "c_rate" and any(_value(st, "c_rate") is None for _eid, st in steps):
        basis = "current"
    values = sorted({v for _eid, st in steps if (v := _value(st, basis)) is not None})
    clusters: list[list[float]] = []
    for v in values:
        if clusters and math.log(v / clusters[-1][0]) <= math.log(1.0 + DEFAULT_TOLERANCE):
            clusters[-1].append(v)
        else:
            clusters.append([v])
    out: dict[tuple[str, int], tuple[CurrentClass, bool]] = {}
    labels: dict[int, str] = {}
    for eid, st in steps:
        v = _value(st, basis)
        if v is None:
            continue
        k = next(i for i, c in enumerate(clusters) if c[0] <= v <= c[-1])
        labels.setdefault(k, st.label or step_label(st))  # the label in the chosen current format (cycling_render.relabel_steps)
        cls = CurrentClass(k, clusters[k][0], labels[k])
        for cycle in st.cycles:
            out[(eid, cycle)] = (cls, st.role == ROLE_POST_RATE)
    return out


def _experiment_of(trace: Any, order: Sequence[str]) -> str | None:
    group = str(getattr(trace, "legendgroup", "") or "")
    if group.startswith("__"):
        return None
    eid = group.removeprefix("exp_")
    return eid if eid in order else None


def _is_placeholder(trace: Any) -> bool:
    x = getattr(trace, "x", None)
    return x is None or len(x) == 0 or all(v is None for v in x)


def _cycle_of_profile_trace(trace: Any) -> int | None:
    data = getattr(trace, "customdata", None)
    try:
        return int(str(data[0][1]))
    except (TypeError, ValueError, IndexError):
        return None


def _dash(direction: str, post: bool) -> str:
    if direction == "charge":
        return "dash" if post else "solid"
    return "dot" if post else "dash"


def _filter(trace: Any, idx: list[int]) -> Any:
    """A copy of ``trace`` with only the points ``idx`` (every per-point array is cut the same way)."""
    n = len(trace.x)
    new = go.Scatter(trace)
    for path in (("x",), ("y",), ("hovertext",), ("text",), ("customdata",), ("marker", "symbol"), ("marker", "size"), ("marker", "color"),
                 ("marker", "opacity"), ("marker", "line", "color"), ("marker", "line", "width")):  # fmt: skip
        obj: Any = new
        for part in path[:-1]:
            obj = getattr(obj, part, None)
            if obj is None:
                break
        if obj is None:
            continue
        value = getattr(obj, path[-1], None)
        if isinstance(value, (list, tuple, np.ndarray)) and len(value) == n:
            setattr(obj, path[-1], [value[i] for i in idx])
    return new


class _Painter:
    def __init__(self, mode: str, order: Sequence[str], classes: Mapping[tuple[str, int], tuple[CurrentClass, bool]]) -> None:
        self.mode = mode
        self.order = list(order)
        self.classes = classes
        per_exp: dict[str, set[int]] = {}
        for (eid, _c), (cls, _post) in classes.items():
            per_exp.setdefault(eid, set()).add(cls.index)
        self.per_exp = {eid: sorted(v) for eid, v in per_exp.items()}

    def base(self, eid: str) -> str:
        return get_dataset_color(self.order.index(eid))

    def colour(self, eid: str, cls: CurrentClass | None) -> tuple[str, dict[str, Any]]:
        """The colour of a cell's current, and the shade part of its ``meta`` (empty when not shaded)."""
        if cls is None:
            return (self.base(eid) if self.mode == "experiment_current" else "#8a8f98"), {}
        if self.mode == "current":
            return RATE_STEP_PALETTE[cls.index % len(RATE_STEP_PALETTE)], {}
        own = self.per_exp.get(eid, [cls.index])
        k, n = own.index(cls.index), len(own)
        base = self.base(eid)
        return pl.shades(base, n)[k], {"kabal_shade": [k, n], "kabal_base": base}


def curve_meta(group: str, group_label: str, label: str, shade: dict[str, Any]) -> dict[str, Any]:
    """The ``meta`` of one (experiment, current) curve: its key, group and names (module docstring) plus its shade."""
    return {**shade, "kabal_key": f"{group}@{label}", "kabal_group": group, "kabal_label": label, "kabal_group_label": group_label}


def _paint(trace: Any, colour: str, meta: dict[str, Any] | None, dash: str | None) -> None:
    if trace.line is not None:
        trace.line.color = colour
        if dash is not None:
            trace.line.dash = dash
    m = trace.marker
    if m is not None:
        if isinstance(m.color, str):
            m.color = colour
        if m.line is not None and isinstance(m.line.color, str):
            m.line.color = colour
    trace.meta = meta


def recolour(
    fig: go.Figure,
    kind: str,
    mode: str,
    rate_steps: Mapping[str, Sequence[RateStep]],
    *,
    order: Sequence[str],
    names: Mapping[str, str],
    basis: str = "current",
    connect: bool = False,
) -> go.Figure:
    """``fig`` (a Compare figure coloured by experiment) recoloured by ``mode``; a new figure.

    A Capacity / Retention line is cut into one trace per run of cycles of the same current step (a gap at every step); ``connect`` keeps
    it in one piece across the steps (the experiment is then ONE series), in ``experiment`` mode only: the other modes colour each step.

    In ``experiment`` mode (review of 2026-11-14) the colours, dashes and legend stay the builder's, but every curve still becomes one
    **series** (its experiment, or experiment × current when the experiment ran several currents), so the series editor can style it.
    In every mode the cycles of a profile / dQ/dV series take a light -> dark gradient of the series colour (:func:`shade_cycles`)."""
    if mode not in MODES or kind not in CYCLING_KINDS or not order:
        return fig
    keep_look = mode == "experiment"
    classes = current_classes(rate_steps, basis)
    painter = _Painter(mode, order, classes)
    by_points = kind in ("capacity_ce", "retention")
    had_legend = any(t.showlegend and not str(t.legendgroup or "").startswith("__") for t in fig.data)
    data: list[Any] = []
    seen: dict[str, dict[tuple[int | None, bool], tuple[str, dict | None]]] = {}  # eid -> (class, post-rate) -> (colour, meta)
    group_of: dict[str, str] = {}  # eid -> the legend group of its curves (``A`` or ``exp_A``, as the builder named it)
    label_of = {cls.index: cls.label for cls, _post in classes.values()}

    def meta_of(eid: str, cls: CurrentClass | None, post: bool, shade: dict[str, Any]) -> dict[str, Any]:
        if keep_look and len(painter.per_exp.get(eid, [])) <= 1:
            # one current (or none detected): the experiment is ONE series, keyed by its legend group (its colour key since F2)
            only = label_of.get(cls.index) if cls is not None else None
            meta = curve_meta(group_of[eid], names.get(eid) or eid, only or ALL_CYCLES, shade)
            meta["kabal_key"] = group_of[eid]
            return meta
        label = (label_of.get(cls.index, _UNKNOWN) if cls is not None else _UNKNOWN) + (" · post-rate" if post else "")
        return curve_meta(group_of[eid], names.get(eid) or eid, label, shade)

    def colour_of(eid: str, cls: CurrentClass | None, trace: Any) -> tuple[str, dict[str, Any]]:
        if keep_look:  # the builder's own colour of this trace (a CE trace keeps its own)
            own = trace.line.color if trace.line is not None and isinstance(trace.line.color, str) else None
            if own is None and trace.marker is not None and isinstance(trace.marker.color, str):
                own = trace.marker.color
            return own or painter.base(eid), {}
        return painter.colour(eid, cls)

    for trace in fig.data:
        eid = _experiment_of(trace, order)
        if eid is None:
            data.append(trace)
            continue
        if _is_placeholder(trace):
            if keep_look:
                data.append(trace)  # the builder's legend entry of the cell stays
            continue  # the builder's legend entry of the cell: replaced below
        colour_now = trace.line.color if trace.line is not None else None
        if colour_now == _GREY or (trace.marker is not None and trace.marker.color == _GREY):
            data.append(trace)
            continue
        if not keep_look:
            trace.showlegend = False
        group_of.setdefault(eid, str(trace.legendgroup))
        if not by_points:
            cycle = _cycle_of_profile_trace(trace)
            entry = classes.get((eid, cycle)) if cycle is not None else None
            cls, post = entry if entry else (None, False)
            direction = "charge" if trace.line is not None and trace.line.dash in (None, "solid") else "discharge"
            colour, shade = colour_of(eid, cls, trace)
            meta = meta_of(eid, cls, post, shade)
            _paint(trace, colour, meta, _dash(direction, post) if post and not keep_look else None)
            seen.setdefault(eid, {}).setdefault((cls.index if cls else None, post), (colour, meta))
            data.append(trace)
            continue
        xs = list(trace.x)
        runs: list[tuple[CurrentClass | None, bool, list[int]]] = []
        for i, x in enumerate(xs):
            try:
                entry = classes.get((eid, int(x)))
            except (TypeError, ValueError):
                entry = None
            cls, post = entry if entry else (None, False)
            if runs and runs[-1][0] == cls and runs[-1][1] == post:
                runs[-1][2].append(i)
            else:
                runs.append((cls, post, [i]))
        base_dash = trace.line.dash if trace.line is not None else None
        if connect and keep_look and len(runs) > 1:  # one piece across the steps: ONE series of the experiment
            runs = [(None, False, list(range(len(xs))))]
            colour, shade = colour_of(eid, None, trace)
            meta = curve_meta(group_of[eid], names.get(eid) or eid, ALL_CYCLES, shade)
            meta["kabal_key"] = group_of[eid]
            _paint(trace, colour, meta, None)
            seen.setdefault(eid, {}).setdefault((None, False), (colour, meta))
            data.append(trace)
            continue
        for n_run, (cls, post, idx) in enumerate(runs):
            part = _filter(trace, idx) if len(runs) > 1 else trace
            colour, shade = colour_of(eid, cls, trace)
            meta = meta_of(eid, cls, post, shade)
            direction = "charge" if base_dash == "dash" else "discharge"
            dash = ("dot" if direction == "charge" else "dash") if post and not keep_look else None
            _paint(part, colour, meta, dash)
            if keep_look and n_run > 0:
                part.showlegend = False  # a cut trace keeps one legend entry
            seen.setdefault(eid, {}).setdefault((cls.index if cls else None, post), (colour, meta))
            data.append(part)
    if had_legend and not keep_look:
        data.extend(_legend(kind, order, names, seen, classes, group_of))
    out = go.Figure(data=data, layout=fig.layout)
    if not by_points:
        shade_cycles(out)
    if had_legend and not keep_look:
        out.update_layout(legend_tracegroupgap=6, legend_groupclick="togglegroup")
    return out


def _legend(
    kind: str,
    order: Sequence[str],
    names: Mapping[str, str],
    seen: Mapping[str, Mapping[tuple[int | None, bool], tuple[str, dict | None]]],
    classes: Mapping[tuple[str, int], tuple[CurrentClass, bool]],
    group_of: Mapping[str, str] | None = None,
) -> list[Any]:
    """The legend grouped by experiment: a title per cell, an entry per current it shows (lowest first). An entry is in the legend
    group of the cell's curves (``group_of``), so a click on it shows / hides them, and carries their key (Style panel)."""
    label_of = {cls.index: cls.label for cls, _post in classes.values()}
    entries: list[Any] = []
    for eid in order:
        shown = seen.get(eid)
        if not shown:
            continue
        first = True
        for idx, post in sorted(shown, key=lambda k: (k[0] is None, k[0] if k[0] is not None else 0, k[1])):
            colour, meta = shown[(idx, post)]
            label = label_of.get(idx, _UNKNOWN) if idx is not None else _UNKNOWN
            entries.append(go.Scatter(
                x=[None], y=[None], mode="lines+markers" if kind in ("capacity_ce", "retention") else "lines",
                line={"color": colour, "width": 2.5, "dash": "dash" if post else "solid"}, marker={"color": colour, "size": 6},
                name=label + (" · post-rate" if post else ""), legendgroup=(group_of or {}).get(eid, eid), showlegend=True, hoverinfo="none",
                meta=meta,
                legendgrouptitle_text=(names.get(eid) or eid) if first else None,
            ))  # fmt: skip
            first = False
    return entries


def shade_cycles(fig: go.Figure) -> None:
    """The cycles of each series (one ``kabal_key``) of a profile / dQ/dV figure, in place: a light -> dark gradient of the series
    colour, first cycle lightest (``plot_look.shades``). A series of one cycle keeps its colour. Each trace's ``meta`` gets
    ``kabal_cycle`` ``[k, n]`` and ``kabal_series`` (the series colour), so the restyle can shade a colour the user picks instead."""
    cycles: dict[str, list[int]] = {}
    for trace in fig.data:
        meta = trace.meta if isinstance(trace.meta, dict) else {}
        key = meta.get("kabal_key")
        cycle = _cycle_of_profile_trace(trace)
        if key and cycle is not None and not _is_placeholder(trace):
            cycles.setdefault(key, [])
            if cycle not in cycles[key]:
                cycles[key].append(cycle)
    for found in cycles.values():
        found.sort()
    for trace in fig.data:
        meta = trace.meta if isinstance(trace.meta, dict) else {}
        key = meta.get("kabal_key")
        cycle = _cycle_of_profile_trace(trace)
        if not key or cycle is None or key not in cycles or _is_placeholder(trace) or trace.line is None:
            continue
        series = trace.line.color if isinstance(trace.line.color, str) else None
        if not series:
            continue
        k, n = cycles[key].index(cycle), len(cycles[key])
        colour = pl.shades(series, n)[k] if n > 1 else series
        trace.meta = {**meta, "kabal_cycle": [k, n], "kabal_series": series}
        trace.line.color = colour
        if trace.marker is not None and isinstance(trace.marker.color, str):
            trace.marker.color = colour
