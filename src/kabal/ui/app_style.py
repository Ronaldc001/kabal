"""The look of the app's own plots: the active style template applied live (Phase 8d, F2).

The builders in ``plot_style`` keep producing figures in today's look. This module changes that look **after** the build, as a pure function of
the built figure and the active style (so nothing in a builder or in the figure cache depends on it, and a style change never needs a rebuild):

* **Sizes** (fonts, line widths, tick lengths and widths) are multiplied by the ratio of the template's value to the baseline's
  (:data:`~kabal.core.figure_template.SCREEN_BASELINE`, which is what the plots look like today). The baseline therefore changes nothing,
  and a figure keeps the relative sizes its builder chose (a thin guide line stays thinner than a data line).
* **Colours**: when the template's palette differs from the baseline's, every colour a builder took from the Okabe-Ito list or from truncated
  viridis is swapped for the template's categorical / sequential colour at the same position.
* **Per-experiment colours** (optional) and **per-curve overrides** (a dict stored in the panel's PlotSpec) are applied last.
* A plot's **look** (:class:`PlotLook`, stored in its PlotSpec): its curve overrides, a **cycle gradient** (the curves a builder coloured
  from the cycle palette are spread evenly along a preset map or a start -> end gradient, and the cycle colour bar follows) and fixed
  **axis ranges** (either end may stay automatic).
* Font family, frame mode (box / open), tick direction, minor ticks and grid follow the template where it differs from the baseline.

:class:`StyledPlotly` is the Plotly pane every plot of the app uses: it restyles a *copy* of its figure when Panel turns it into JSON, so the
figure objects held by views, the cache and the export code stay as built. With the default template and nothing set, no copy is made.
"""

from __future__ import annotations

import logging
import math
import re
import weakref
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

import numpy as np
import panel as pn
import param
import plotly.colors as pc
import plotly.graph_objects as go

from kabal.core import curve_colors as cc
from kabal.core import figure_template as ft
from kabal.core import plot_look as pl
from kabal.core import plot_text as ptx
from kabal.core import ticks as tk
from kabal.core import typeset as ts
from kabal.core.figure_template import FigureTemplate
from kabal.ui.figure_cache import fresh_copy
from kabal.ui.figure_style import categorical_color, sequential_color

logger = logging.getLogger(__name__)

BASELINE = ft.SCREEN_BASELINE
FONT_DELTA_MIN, FONT_DELTA_MAX = -4.0, 8.0
FONT_STEP = 0.5

_SIZE_FIELDS = ("axis_title", "tick", "legend", "annotation", "title")


@dataclass(frozen=True)
class AppStyle:
    """What the app's plots are styled with right now."""

    template: FigureTemplate = BASELINE
    font_delta_pt: float = 0.0  #: added to every text size (the Style panel's  -  /  +  buttons)
    consistent_colors: bool = False  #: each experiment keeps one colour in every plot
    experiment_colors: Mapping[str, int] = field(default_factory=dict)  #: experiment id -> index into the template's categorical palette

    @property
    def sizes(self) -> ft.Sizes:
        s = self.template.sizes
        d = self.font_delta_pt
        return ft.Sizes(**{f: max(4.0, getattr(s, f) + d) for f in _SIZE_FIELDS}, panel_label=max(4.0, s.panel_label + d))

    @property
    def uses_experiment_colors(self) -> bool:
        return self.consistent_colors and bool(self.experiment_colors)

    def is_identity(self, overrides: Mapping[str, str] | None = None) -> bool:
        """True when restyling cannot change anything: baseline template, no size change, no experiment colours, no overrides."""
        t, b = self.template, BASELINE
        return (
            not overrides
            and not self.uses_experiment_colors
            and abs(self.font_delta_pt) < 1e-9
            and (t.palette, t.font, t.sizes, t.lines, t.frame, t.ticks, t.grid) == (b.palette, b.font, b.sizes, b.lines, b.frame, b.ticks, b.grid)
        )

    def key(self, overrides: Mapping[str, str] | None = None) -> str:
        """A text that changes whenever the result of restyling could change (for caches)."""
        t = self.template
        parts = [repr(t.palette), repr(t.font), repr(t.sizes), repr(t.lines), repr(t.frame), repr(t.ticks), repr(t.grid), f"{self.font_delta_pt:g}"]
        if self.uses_experiment_colors:
            parts.append(repr(sorted(self.experiment_colors.items())))
        if overrides:
            parts.append(repr(sorted(overrides.items())))
        return "|".join(parts)


# ---------------------------------------------------------------------------------------------------------- the active style

_active = AppStyle()
_panes: weakref.WeakSet[StyledPlotly] = weakref.WeakSet()


def active_style() -> AppStyle:
    return _active


def set_active_style(style: AppStyle, *, refresh: bool = True) -> None:
    """Make ``style`` the one every plot uses; with ``refresh`` the plots on screen are redrawn at once."""
    global _active
    changed = style != _active
    _active = style
    for pane in list(_panes):  # the camera button saves at the new template's size and dpi
        pane.apply_camera_options()
    if changed and refresh:
        refresh_panes()


@dataclass(frozen=True)
class PlotLook:
    """How one plot looks apart from the template: manual curve colours, a cycle gradient and fixed axis ranges (all optional)."""

    colors: Mapping[str, str] = field(default_factory=dict)
    gradient: Mapping[str, str] = field(default_factory=dict)
    ranges: Mapping[str, Sequence[float | None]] = field(default_factory=dict)
    #: line and marker styles ``{curve key, group key or "*": style}`` (``core.plot_look.clean_line_style``)
    styles: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: the legend names the user typed ``{curve key: text}`` (``core.plot_look.clean_legend_names``); a curve without one keeps its display name
    legends: Mapping[str, str] = field(default_factory=dict)
    #: manual ticks per axis ``{"x": {"every", "start", "minor", "format"}, "y": ...}`` (``core.ticks.clean_ticks``)
    ticks: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    #: the legend box (2026-11-19, ``core.plot_look.clean_legend_layout``): dragged position, vertical / horizontal, hidden entries
    legend_layout: Mapping[str, Any] = field(default_factory=dict)
    #: the plot's texts (2026-11-21, ``core.plot_text``): show the title, axis titles, sample-axis label mode and typed sample labels
    text: Mapping[str, Any] = field(default_factory=dict)

    @staticmethod
    def of(
        colors: Any = None, gradient: Any = None, ranges: Any = None, styles: Any = None, legends: Any = None, ticks: Any = None,
        legend_layout: Any = None, text: Any = None,
    ) -> PlotLook:
        """A look from raw values (cleaned: invalid parts are dropped)."""
        return PlotLook(
            cc.clean_overrides(colors or {}), pl.clean_gradient(gradient or {}), pl.clean_ranges(ranges or {}),
            pl.clean_line_styles(styles or {}), pl.clean_legend_names(legends or {}), tk.clean_ticks(ticks or {}),
            pl.clean_legend_layout(legend_layout or {}), ptx.clean_plot_text(text or {}),
        )  # fmt: skip

    @staticmethod
    def from_fields(obj: Any) -> PlotLook:
        """The look held by a PlotSpec (or a dict with the same keys): ``curve_colors``, ``curve_gradient``, ``axis_ranges``, ``curve_styles``."""
        get = obj.get if isinstance(obj, Mapping) else (lambda name: getattr(obj, name, None))
        return PlotLook.of(
            get("curve_colors"), get("curve_gradient"), get("axis_ranges"), get("curve_styles"), get("legend_names"), get("axis_ticks"),
            get("legend_layout"), get("plot_text"),
        )

    def spec_fields(self) -> dict[str, Any]:
        """The PlotSpec fields of this look (for ``dataclasses.replace(spec, **look.spec_fields())``)."""
        return {
            "curve_colors": dict(self.colors), "curve_gradient": dict(self.gradient),
            "axis_ranges": {k: list(v) for k, v in self.ranges.items()}, "curve_styles": {k: dict(v) for k, v in self.styles.items()},
            "legend_names": dict(self.legends), "axis_ticks": {k: dict(v) for k, v in self.ticks.items()},
            "legend_layout": {k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in self.legend_layout.items()},
            "plot_text": {k: (dict(v) if isinstance(v, Mapping) else v) for k, v in self.text.items()},
        }  # fmt: skip

    def is_empty(self) -> bool:
        return not (self.colors or self.gradient or self.ranges or self.styles or self.legends or self.ticks or self.legend_layout or self.text)

    def changes_drawing(self) -> bool:
        """True when the look changes the figure beyond curve colours (a gradient, ranges, line styles, legend names, ticks or the
        legend box)."""
        return bool(self.gradient or self.ranges or self.styles or self.legends or self.ticks or self.legend_layout or self.text)

    def replace(self, **changes: Any) -> PlotLook:
        d = {
            "colors": self.colors, "gradient": self.gradient, "ranges": self.ranges, "styles": self.styles, "legends": self.legends,
            "ticks": self.ticks, "legend_layout": self.legend_layout, "text": self.text, **changes,
        }  # fmt: skip
        return PlotLook.of(d["colors"], d["gradient"], d["ranges"], d["styles"], d["legends"], d["ticks"], d["legend_layout"], d["text"])


# The looks of the plots of the Experiment and Compare views, kept for the session: ``{(group, kind): PlotLook}``. They travel with the
# plot into a dashboard when it is starred (spec_capture), where they live in the panel's PlotSpec.
_view_looks: dict[tuple[str, str], PlotLook] = {}

#: the view groups whose panes read their look from the session store above (a dashboard pane keeps its own, from its PlotSpec)
VIEW_GROUPS = ("experiment", "compare")


def view_look(group: str, kind: str) -> PlotLook:
    """The look of the plot ``kind`` of the view ``group`` ("experiment" / "compare")."""
    return _view_looks.get((group, kind), PlotLook())


def set_view_look(group: str, kind: str, look: PlotLook) -> None:
    """Remember the look of a view's plot and redraw the live panes that show it."""
    look = PlotLook.of(look.colors, look.gradient, look.ranges, look.styles, look.legends, look.ticks, look.legend_layout, look.text)
    if look.is_empty():
        _view_looks.pop((group, kind), None)
    else:
        _view_looks[(group, kind)] = look
    _redraw(lambda p: (p.style_group, p.effective_kind) == (group, kind))


def view_curve_colors(group: str, kind: str) -> dict[str, str]:
    """The manual colours of the plot ``kind`` of the view ``group``; a copy."""
    return dict(view_look(group, kind).colors)


def set_view_curve_colors(group: str, kind: str, colors: Mapping[str, str]) -> None:
    """Remember the manual colours of a view's plot (its gradient and ranges are kept) and redraw the panes that show it."""
    set_view_look(group, kind, view_look(group, kind).replace(colors=dict(colors)))


def set_view_gradient(group: str, kind: str, gradient: Mapping[str, str]) -> None:
    set_view_look(group, kind, view_look(group, kind).replace(gradient=dict(gradient)))


def set_view_legends(group: str, kind: str, legends: Mapping[str, str]) -> None:
    """Remember the legend names of a view's plot (its colours, gradient, ranges and styles are kept) and redraw the panes that show it."""
    set_view_look(group, kind, view_look(group, kind).replace(legends=dict(legends)))


def set_view_ranges(group: str, kind: str, ranges: Mapping[str, Sequence[float | None]]) -> None:
    set_view_look(group, kind, view_look(group, kind).replace(ranges=dict(ranges)))


def set_view_ticks(group: str, kind: str, ticks: Mapping[str, Mapping[str, Any]]) -> None:
    """Remember the manual ticks of a view's plot (its colours, gradient, ranges, styles and legend names are kept) and redraw it."""
    set_view_look(group, kind, view_look(group, kind).replace(ticks=dict(ticks)))


def clear_view_looks() -> None:
    """Forget every view's looks (a project was closed or opened)."""
    keys = set(_view_looks)
    _view_looks.clear()
    _redraw(lambda p: (p.style_group, p.effective_kind) in keys)


clear_view_curve_colors = clear_view_looks  # the F2 name


def pane_css_class(order: int) -> str:
    """The CSS class that names one :class:`StyledPlotly` in the browser."""
    return f"kabal-sp-{int(order)}"


def pane_by_order(order: int) -> StyledPlotly | None:
    """The live pane with this ``style_order`` (None when it is gone)."""
    for pane in list(_panes):
        if pane.style_order == order:
            return pane
    return None


def panes_in_legend_edit() -> list[StyledPlotly]:
    """The live panes in "✎ Edit legend" mode."""
    return [p for p in list(_panes) if p.legend_edit]


def live_panes(group: str) -> list[StyledPlotly]:
    """The panes of a view group that hold a figure, in creation order (the Style panel's "Curve colours" lists them)."""
    return sorted((p for p in _panes if p.style_group == group and p.object is not None), key=lambda p: p.style_order)


#: called with a pane each time it is given a new figure (the Style panel keeps its curve-colour list in step with the plots shown).
#: Held weakly: a bound method of a Style panel must not keep its whole app alive after the page (or a test) is gone; before, every
#: app built in a long run stayed alive and rebuilt its curve list on each redraw of any plot.
_figure_listeners: list[Any] = []


def _ref(fn: Callable[[StyledPlotly], None]) -> Any:
    return weakref.WeakMethod(fn) if hasattr(fn, "__self__") and hasattr(fn, "__func__") else (lambda: fn)


def add_figure_listener(fn: Callable[[StyledPlotly], None]) -> None:
    _figure_listeners.append(_ref(fn))


def remove_figure_listener(fn: Callable[[StyledPlotly], None]) -> None:
    _figure_listeners[:] = [r for r in _figure_listeners if r() is not None and r() != fn]


def _live_listeners() -> list[Callable[[StyledPlotly], None]]:
    live = [fn for r in _figure_listeners if (fn := r()) is not None]
    if len(live) != len(_figure_listeners):
        _figure_listeners[:] = [r for r in _figure_listeners if r() is not None]
    return live


def _redraw(match: Any) -> None:
    for pane in list(_panes):
        try:
            if pane.object is not None and match(pane):
                pane.param.trigger("object")
        except Exception:
            logger.exception("A plot could not be redrawn with its colours")


def refresh_panes() -> None:
    """Redraw every live Plotly pane (their figures are restyled again by :meth:`StyledPlotly._to_figure`)."""
    for pane in list(_panes):
        try:
            if pane.object is not None:
                pane.param.trigger("object")
        except Exception:
            logger.exception("A plot could not be restyled")


# ---------------------------------------------------------------------------------------------------------- the restyle


def _scale(new: float, old: float) -> float:
    return new / old if old else 1.0


def _ratios(style: AppStyle) -> dict[str, float]:
    s, b = style.sizes, BASELINE.sizes
    t = style.template
    return {
        "axis_title": _scale(s.axis_title, b.axis_title), "tick": _scale(s.tick, b.tick), "legend": _scale(s.legend, b.legend),
        "annotation": _scale(s.annotation, b.annotation), "title": _scale(s.title, b.title),
        "line": _scale(t.lines.width_pt, BASELINE.lines.width_pt), "marker": _scale(t.lines.marker_size_pt, BASELINE.lines.marker_size_pt),
        "frame": _scale(t.frame.line_pt, BASELINE.frame.line_pt), "tick_len": _scale(t.ticks.major_len_pt, BASELINE.ticks.major_len_pt),
        "tick_w": _scale(t.ticks.line_pt, BASELINE.ticks.line_pt), "minor_len": _scale(t.ticks.minor_len_pt, BASELINE.ticks.minor_len_pt),
    }  # fmt: skip


def _color_map(style: AppStyle) -> dict[str, str]:
    """Lower-case builder colour -> the template's colour; empty when the palette is the baseline's."""
    t, b = style.template, BASELINE
    if t.palette == b.palette:
        return {}
    from kabal.ui.plot_style import OKABE_ITO_PALETTE, VIRIDIS_TRUNCATED

    mapping: dict[str, str] = {}
    if (t.palette.sequential, t.palette.seq_lo, t.palette.seq_hi, t.palette.seq_reverse) != (
        b.palette.sequential, b.palette.seq_lo, b.palette.seq_hi, b.palette.seq_reverse,
    ):  # the cycle colours change only when the sequential palette itself differs
        n = len(VIRIDIS_TRUNCATED)
        for k, col in enumerate(VIRIDIS_TRUNCATED):
            mapping[col.lower()] = sequential_color(t, k / max(1, n - 1))
    if t.palette.categorical != b.palette.categorical:
        for i, col in enumerate(OKABE_ITO_PALETTE):  # after viridis: a shared hex stays a categorical colour
            mapping[col.lower()] = categorical_color(t, i)
    return mapping


def _scaled(value: Any, ratio: float) -> Any:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and abs(ratio - 1.0) > 1e-9:
        return round(float(value) * ratio, 3)
    return value


def _set_font(font: Any, family: str, ratio: float, fallback_px: float | None, family_changed: bool) -> dict[str, Any] | None:
    """The font properties to write for ``font`` (a plotly Font or None), or None when nothing changes."""
    out: dict[str, Any] = {}
    size = getattr(font, "size", None) if font is not None else None
    if size is not None:
        new = _scaled(size, ratio)
        if new != size:
            out["size"] = new
    elif fallback_px is not None and abs(ratio - 1.0) > 1e-9:
        out["size"] = round(fallback_px * ratio, 3)
    if family_changed:
        out["family"] = family
    return out or None


def _style_axis(axis: Any, style: AppStyle, r: dict[str, float], family_changed: bool) -> None:
    t, b = style.template, BASELINE
    upd: dict[str, Any] = {}
    for attr, ratio in (("ticklen", r["tick_len"]), ("tickwidth", r["tick_w"]), ("linewidth", r["frame"])):
        v = getattr(axis, attr, None)
        if v is not None and abs(ratio - 1.0) > 1e-9:
            upd[attr] = _scaled(v, ratio)
    if axis.linewidth is None and abs(r["frame"] - 1.0) > 1e-9 and axis.showline:
        upd["linewidth"] = round(1.0 * r["frame"], 3)  # plotly's default frame is 1 px
    if axis.ticks and t.ticks.direction != b.ticks.direction:
        upd["ticks"] = "inside" if t.ticks.direction == "in" else "outside"
    if axis.showline and t.frame.mode != b.frame.mode:
        upd["mirror"] = "ticks" if t.frame.mode == "box" else False
    if t.ticks.minor and not b.ticks.minor and axis.ticks:
        upd["minor"] = {"ticks": upd.get("ticks", axis.ticks), "ticklen": round(4.0 * r["minor_len"], 3), "tickwidth": round(1.0 * r["tick_w"], 3), "showgrid": False}
    if t.grid != b.grid:
        upd.update(showgrid=t.grid.show, gridcolor=t.grid.colour, gridwidth=round(ft.pt_to_px(t.grid.line_pt), 3))
    tick = _set_font(axis.tickfont, style.template.font_stack, r["tick"], None, family_changed)
    if tick:
        upd["tickfont"] = tick
    title = _set_font(axis.title.font if axis.title is not None else None, style.template.font_stack, r["axis_title"], None, family_changed)
    if title and axis.title is not None and (axis.title.text or axis.title.font.size is not None):
        upd["title_font"] = title
    if upd:
        axis.update(**upd)


def _recolour_value(value: Any, mapping: Mapping[str, str]) -> Any:
    return mapping.get(value.lower(), value) if isinstance(value, str) else value


def _trace_color_paths(trace: Any) -> list[tuple[str, ...]]:
    paths: list[tuple[str, ...]] = []
    for path in (("line", "color"), ("marker", "color"), ("marker", "line", "color"), ("fillcolor",), ("textfont", "color")):
        obj: Any = trace
        ok = True
        for part in path[:-1]:
            obj = getattr(obj, part, None)
            if obj is None:
                ok = False
                break
        if ok and hasattr(obj, path[-1]) and isinstance(getattr(obj, path[-1], None), str):
            paths.append(path)
    return paths


def _set_color(trace: Any, path: tuple[str, ...], color: str) -> None:
    obj: Any = trace
    for part in path[:-1]:
        obj = getattr(obj, part)
    setattr(obj, path[-1], color)


def _meta(trace: Any) -> dict[str, Any]:
    meta = getattr(trace, "meta", None)
    return meta if isinstance(meta, dict) else {}


def trace_key(trace: Any) -> str:
    """The key of the curve a trace draws, or ``""``: Compare's (experiment, current) key (``meta.kabal_key``, ``compare_colors``),
    else its legend group, else its name, else (a cycle-coloured profile or dQ/dV curve, which has neither) ``Cycle <n>`` read from the
    hover data, so a charge and a discharge half of one cycle share a key and a colour."""
    own = _meta(trace).get("kabal_key")
    if isinstance(own, str) and own:
        return own
    key = cc.curve_key(getattr(trace, "legendgroup", None), getattr(trace, "name", None))
    if key or str(getattr(trace, "legendgroup", None) or "").startswith("__"):
        return key
    data = getattr(trace, "customdata", None)
    try:
        if data is not None and len(data) and len(data[0]) >= 3:
            cycle = str(data[0][1]).strip()
            if cycle.lstrip("-").isdigit():
                return f"Cycle {int(cycle)}"
    except (TypeError, ValueError):
        pass
    return ""


def curve_keys(fig: go.Figure) -> list[str]:
    """The distinct curve keys of ``fig`` in drawing order (what "Curve colours" lists)."""
    seen: dict[str, None] = {}
    for trace in fig.data:
        key = trace_key(trace)
        if key and (getattr(trace, "x", None) is not None):
            seen.setdefault(key, None)
    return list(seen)


@dataclass(frozen=True)
class CurveEntry:
    """One curve of a plot as the Style panel lists it."""

    key: str  #: the key of its colour and line style (``trace_key``)
    label: str  #: what the user reads: the experiment's display name, a current, ``Cycle 3`` …; never only an id when a name exists
    group: str = ""  #: the group key (Compare: the experiment of an experiment × current curve), "" = a curve of its own
    group_label: str = ""  #: the group's display name


_BREAK_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")


def plain_text(text: Any) -> str:
    """``text`` without Plotly / HTML markup (review of 2026-11-15: a label never shows ``<br>``). A line break that
    ``plot_style.format_plot_legend_name`` put after a separator (``_``, ``-``, ``·``) is joined without a space, any other with one;
    tags are dropped and entities decoded."""
    import html as _html

    s = str(text or "")
    parts = _BREAK_RE.split(s)
    out = parts[0]
    for part in parts[1:]:
        out += ("" if out.rstrip().endswith(("_", "-", "·", "/")) or not out.strip() else " ") + part.lstrip()
    return " ".join(_html.unescape(_TAG_RE.sub("", out)).split())


def _hover_name(trace: Any) -> str:
    data = getattr(trace, "customdata", None)
    try:
        if data is not None and len(data) and len(data[0]) >= 3:
            return plain_text(data[0][0])
    except (TypeError, ValueError, IndexError):
        pass
    return ""


def _display_label(trace: Any, key: str) -> str:
    """The name of a curve as the user knows it, as plain text: its legend name (the full name of its hover data when the legend
    name was wrapped or cut), else the display name of its hover data, else its key."""
    raw = str(getattr(trace, "name", "") or "").strip()
    hover = _hover_name(trace)
    if raw and not raw.startswith("__"):
        name = plain_text(raw)
        if hover and ("<br" in raw.lower() or name.endswith("…")) and hover.startswith(name.rstrip("…").split(" ")[0]):
            return hover  # the legend wrapped or cut the name: the hover holds it in full
        return name
    if hover:
        return f"{hover} · {key}" if key.startswith("Cycle ") else hover
    return key


def curve_entries(fig: go.Figure) -> list[CurveEntry]:
    """The curves of ``fig`` in drawing order with their display names, grouped (Compare's experiment × current curves: by
    experiment, then by current). An experiment id (``EXP-0001``) is never the label when the figure names the experiment."""
    seen: dict[str, CurveEntry] = {}
    for trace in fig.data:
        key = trace_key(trace)
        x = getattr(trace, "x", None)
        if not key or x is None:
            continue
        if trace.showlegend is False and all(v is None for v in x):
            # a legend placeholder that the figure hides (2026-12-01: Separate branches hide the experiment's own entry and group
            # its branch curves under it): it draws nothing and is no curve of its own
            continue
        meta = _meta(trace)
        if meta.get("kabal_key") == key:
            entry = CurveEntry(
                key, plain_text(meta.get("kabal_label") or key), str(meta.get("kabal_group") or ""), plain_text(meta.get("kabal_group_label") or ""),
            )  # fmt: skip
        elif key.startswith("Cycle "):
            entry = CurveEntry(key, key)
        else:
            entry = CurveEntry(key, _display_label(trace, key))
        old = seen.get(key)
        if old is None or (old.label == key and entry.label != key):
            seen[key] = entry  # a later trace of the same curve may carry the name (a legend entry after the data)
    entries = list(seen.values())
    # group the experiment × current curves under their experiment, in the order the experiments first appear
    order: list[str] = []
    for e in entries:
        g = e.group or e.key
        if g not in order:
            order.append(g)
    return sorted(entries, key=lambda e: (order.index(e.group or e.key), 0 if not e.group else 1))


def series_base_colors(fig: go.Figure, style: AppStyle | None = None, look: PlotLook | None = None) -> dict[str, str]:
    """``{curve key: colour}`` as the curve list shows it: the colour of each curve with the style and look applied, but for a
    cycle-shaded Compare series its **base** colour, never the shade of its first (lightest) cycle (review of 2026-11-15: the
    currents of one experiment showed one pale colour). A group key (Compare's experiment) gets the colour its currents are shades of."""
    look = look or PlotLook()
    flat = look.replace(styles=pl_with_shade_off(look.styles))
    styled = styled_copy(fig, style or _active, None, flat)
    out = curve_colors_shown(styled)
    style = style or _active
    mapping = _color_map(style)
    exp_ids = list(style.experiment_colors) if style.uses_experiment_colors else []
    palette = style.template.palette.categorical
    colors = look.colors
    for trace in fig.data:
        meta = _meta(trace)
        group = trace_group(trace)
        if not group or group in out:
            continue
        if group in colors:
            out[group] = colors[group]
            continue
        target = None
        if exp_ids:
            eid = cc.experiment_of_group(group, exp_ids)
            if eid is not None:
                target = palette[style.experiment_colors[eid] % len(palette)]
        base = meta.get("kabal_base")
        if target is None and isinstance(base, str):
            target = mapping.get(base.lower(), base)
        if target is None:  # one series per experiment (Colour by Experiment): the experiment's colour is that series'
            target = out.get(trace_key(trace))
        parsed = ft.parse_color(target) if isinstance(target, str) else None
        if parsed:
            out[group] = parsed
    return out


def pl_with_shade_off(styles: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """``styles`` with "Shade cycles" off for the whole plot (every cycle in its series' base colour); the rest kept."""
    out = {k: dict(v) for k, v in styles.items()}
    out[pl.ALL_CURVES] = {**out.get(pl.ALL_CURVES, {}), pl.SHADE_CYCLES: False}
    return out


def curve_colors_shown(fig: go.Figure) -> dict[str, str]:
    """``{curve key: colour}`` of the first trace of each key in ``fig`` (the figure as shown, i.e. already restyled)."""
    out: dict[str, str] = {}
    for trace in fig.data:
        key = trace_key(trace)
        if not key or key in out:
            continue
        for path in (("line", "color"), ("marker", "color")):
            obj: Any = trace
            for part in path[:-1]:
                obj = getattr(obj, part, None)
            col = getattr(obj, path[-1], None) if obj is not None else None
            parsed = ft.parse_color(col) if isinstance(col, str) else None
            if parsed:
                out[key] = parsed
                break
    return out


def _style_traces(fig: go.Figure, style: AppStyle, r: dict[str, float], overrides: Mapping[str, str]) -> None:
    mapping = _color_map(style)
    exp_ids = list(style.experiment_colors) if style.uses_experiment_colors else []
    palette = style.template.palette.categorical
    for trace in fig.data:
        tmeta = _meta(trace)
        if "kabal_identify" in tmeta or tmeta.get("kabal_ref"):
            # 1123h: an XRD phase keeps its own stored colour (never the palette's); only a colour set for that phase itself changes it
            own = overrides.get(trace_key(trace))
            if own:
                for path in _trace_color_paths(trace):
                    if path != ("textfont", "color"):
                        _set_color(trace, path, own)
            continue
        for path in _trace_color_paths(trace):
            obj: Any = trace
            for part in path[:-1]:
                obj = getattr(obj, part)
            old = getattr(obj, path[-1])
            new = _recolour_value(old, mapping)
            if new != old:
                setattr(obj, path[-1], new)
        key = trace_key(trace)
        group = trace_group(trace)
        target: str | None = None
        if exp_ids and key:
            eid = cc.experiment_of_group(group or key, exp_ids)
            if eid is not None:
                target = palette[style.experiment_colors[eid] % len(palette)]
        meta = _meta(trace)
        shade = meta.get("kabal_shade")
        if group and group in overrides and not shade:
            target = overrides[group]  # a colour set for the whole experiment
        if shade and isinstance(meta.get("kabal_base"), str):  # Compare's experiment x current: a shade of the experiment's hue
            base = (overrides.get(group) if group else None) or target or mapping.get(meta["kabal_base"].lower(), meta["kabal_base"])
            if base.lower() != meta["kabal_base"].lower():
                k, n = int(shade[0]), int(shade[1])
                target = pl.shades(base, n)[k]
        if key and key in overrides:
            target = overrides[key]
        cyc = meta.get("kabal_cycle")
        if cyc and isinstance(meta.get("kabal_series"), str):  # a cycle of a Compare series: its shade of the (new) series colour
            series = target or mapping.get(meta["kabal_series"].lower(), meta["kabal_series"])
            if series.lower() != meta["kabal_series"].lower():
                k, n = int(cyc[0]), int(cyc[1])
                target = pl.shades(series, n)[k] if n > 1 else series
            else:
                target = None  # the build already shaded it
        if target:
            for path in _trace_color_paths(trace):
                if path != ("textfont", "color"):
                    _set_color(trace, path, target)
        if abs(r["line"] - 1.0) > 1e-9 and trace.line is not None and getattr(trace.line, "width", None) is not None:
            trace.line.width = _scaled(trace.line.width, r["line"])
        m = getattr(trace, "marker", None)
        if abs(r["marker"] - 1.0) > 1e-9 and m is not None and isinstance(getattr(m, "size", None), (int, float)):
            m.size = _scaled(m.size, r["marker"])


# ---------------------------------------------------------------------------------------------------------- gradient and ranges


def _viridis_index() -> dict[str, int]:
    from kabal.ui.plot_style import VIRIDIS_TRUNCATED

    return {c.lower(): i for i, c in enumerate(VIRIDIS_TRUNCATED)}


def gradient_color(gradient: Mapping[str, str], t: float) -> str:
    """The colour at ``t`` (0..1) of a gradient (``core.plot_look``)."""
    t = min(1.0, max(0.0, float(t)))
    name = gradient.get("map")
    if name:
        rgb = pc.sample_colorscale(name.capitalize(), [pl.MAP_LO + t * (pl.MAP_HI - pl.MAP_LO)])[0]
        return ft.parse_color(rgb) or "#000000"
    return pl.mix(gradient.get("start", "#000000"), gradient.get("end", "#000000"), t)


def gradient_colorscale(gradient: Mapping[str, str], n: int = 11) -> list[list[Any]]:
    """A Plotly colour scale of the gradient (for a colour bar)."""
    return [[k / (n - 1), gradient_color(gradient, k / (n - 1))] for k in range(n)]


def _first_color(trace: Any) -> str | None:
    for path in (("line", "color"), ("marker", "color")):
        obj: Any = trace
        for part in path[:-1]:
            obj = getattr(obj, part, None)
        col = getattr(obj, path[-1], None) if obj is not None else None
        if isinstance(col, str):
            return col
    return None


def cycle_colored_positions(fig: go.Figure) -> dict[int, list[Any]]:
    """``{position on the app's cycle palette: [traces]}`` of the curves a builder coloured by cycle (empty: not coloured by cycle)."""
    index = _viridis_index()
    out: dict[int, list[Any]] = {}
    for trace in fig.data:
        col = _first_color(trace)
        pos = index.get(col.lower()) if col else None
        if pos is not None and getattr(trace, "x", None) is not None:
            out.setdefault(pos, []).append(trace)
    return out


def is_cycle_colored(fig: Any) -> bool:
    """True when ``fig`` has curves coloured by cycle (the Style panel then offers the gradient control)."""
    if fig is None:
        return False
    f = fig if isinstance(fig, go.Figure) else go.Figure(fig)
    return bool(cycle_colored_positions(f))


_CYCLE_RE = re.compile(r"^Cycle (-?\d+)$")


def _is_cycle_colorbar(trace: Any, index: Mapping[str, int]) -> bool:
    marker = getattr(trace, "marker", None)
    if marker is None or not getattr(marker, "showscale", False):
        return False
    scale = marker.colorscale
    return bool(scale) and isinstance(scale[0][1], str) and scale[0][1].lower() in index


def apply_gradient(fig: go.Figure, gradient: Mapping[str, str]) -> None:
    """Recolour the cycle-coloured curves of ``fig`` (in place): the distinct cycles shown are spread evenly along ``gradient`` in the
    order of their original palette positions (= cycle order); the cycle colour bar shows the same colours, labelled with the cycles."""
    groups = cycle_colored_positions(fig)
    if not groups:
        return
    index = _viridis_index()
    positions = sorted(groups)
    colour_of = {pos: gradient_color(gradient, t) for pos, t in zip(positions, pl.spread(len(positions)), strict=True)}
    labels: dict[int, str] = {}
    for pos in positions:
        for trace in groups[pos]:
            for path in _trace_color_paths(trace):
                obj: Any = trace
                for part in path[:-1]:
                    obj = getattr(obj, part)
                old = getattr(obj, path[-1])
                if isinstance(old, str) and old.lower() in index:
                    setattr(obj, path[-1], colour_of[pos])
            m = _CYCLE_RE.match(trace_key(trace))
            if m and pos not in labels:
                labels[pos] = m.group(1)
    n = len(positions)
    for trace in fig.data:
        if not _is_cycle_colorbar(trace, index):
            continue
        lo, hi = trace.marker.cmin, trace.marker.cmax
        text = [
            labels.get(pos) or (f"{lo + (hi - lo) * pos / max(1, len(index) - 1):.0f}" if lo is not None and hi is not None else "")
            for pos in positions
        ]
        step = max(1, math.ceil(n / 8))
        ticks = list(range(0, n, step))
        if ticks[-1] != n - 1:
            ticks.append(n - 1)
        trace.marker.update(colorscale=gradient_colorscale(gradient), cmin=0, cmax=max(1, n - 1))
        trace.marker.colorbar.update(tickmode="array", tickvals=ticks, ticktext=[text[i] for i in ticks])


def apply_ranges(fig: go.Figure, ranges: Mapping[str, Sequence[float | None]]) -> None:
    """Fix the ranges of the main x / y axes of ``fig`` (in place); an end given as None stays automatic. A log axis takes the values
    in data units. The figure's ``uirevision`` changes with the ranges, so a zoom the browser keeps does not hide them."""
    for name, pair in ranges.items():
        axis = fig.layout.xaxis if name == "x" else fig.layout.yaxis
        lo, hi = (list(pair) + [None, None])[:2]
        if axis.type == "log":
            lo = math.log10(lo) if lo is not None and lo > 0 else None
            hi = math.log10(hi) if hi is not None and hi > 0 else None
        if lo is None and hi is None:
            continue
        rev = isinstance(axis.autorange, str) and "reversed" in axis.autorange
        if lo is not None and hi is not None:
            axis.update(range=[hi, lo] if rev else [lo, hi], autorange=False)
        elif lo is not None:
            axis.update(range=[None, lo] if rev else [lo, None], autorange="max reversed" if rev else "max")
        else:
            axis.update(range=[hi, None] if rev else [None, hi], autorange="min reversed" if rev else "min")
    if ranges:
        before = fig.layout.uirevision if fig.layout.uirevision is not None else ""
        fig.layout.uirevision = f"{before}|ranges:{sorted((k, tuple(v)) for k, v in ranges.items())}"


# ---------------------------------------------------------------------------------------------------------------- ticks

_NO_AUTO_TICK_TYPES = ("log", "category", "date", "multicategory")
#: Plotly's default margins, used for a figure that does not set its own (left, right, top, bottom)
_DEFAULT_MARGIN = (80.0, 80.0, 100.0, 80.0)


def _tick_axis_eligible(axis: Any) -> bool:
    """True for an axis whose ticks are left to the automatic rules: numeric, shown, and not given its own ticks by the builder."""
    return (
        axis.type not in _NO_AUTO_TICK_TYPES
        and axis.visible is not False
        and axis.showticklabels is not False
        and axis.nticks is None
        and axis.dtick is None
        and axis.tickvals is None
        and axis.tickmode in (None, "auto")
    )


def _axis_extent(fig: go.Figure, name: str, letter: str) -> tuple[float | None, float | None]:
    """The smallest and largest number the traces draw on the axis ``name`` (``xaxis2`` ...), or (None, None)."""
    ref = letter + (name[5:] or "")  # "xaxis2" -> "x2", "xaxis" -> "x"
    lo = hi = None
    for trace in fig.data:
        if (getattr(trace, f"{letter}axis", None) or letter) != ref:
            continue
        values = getattr(trace, letter, None)
        if values is None:
            continue
        try:
            arr = np.asarray(values, dtype=float)
            if arr.size == 0 or not np.isfinite(arr).any():
                continue
            a, b = float(np.nanmin(arr)), float(np.nanmax(arr))
        except (TypeError, ValueError):
            continue
        lo = a if lo is None else min(lo, a)
        hi = b if hi is None else max(hi, b)
    return lo, hi


def inner_size_of_layout(fig: go.Figure) -> tuple[float, float] | None:
    """The plot-area size (px, inside the margins) of a figure that has a fixed ``layout.width`` and ``height`` (an export), else None."""
    lay = fig.layout
    if not lay.width or not lay.height:
        return None
    m = lay.margin
    left, right, top, bottom = (v if v is not None else d for v, d in zip((m.l, m.r, m.t, m.b), _DEFAULT_MARGIN, strict=True))
    return max(1.0, float(lay.width) - left - right), max(1.0, float(lay.height) - top - bottom)


def _tick_font_px(fig: go.Figure, axis: Any) -> float:
    size = axis.tickfont.size if axis.tickfont is not None and axis.tickfont.size else None
    return float(size or fig.layout.font.size or 12)


def _auto_tick_settings(fig: go.Figure, size: Sequence[float] | None) -> list[tuple[Any, dict[str, Any]]]:
    """``[(axis, settings)]``: what the automatic rules would set on each eligible axis of ``fig`` (empty settings left out).
    ``size`` is the plot-area size in px (None = unknown: only whole-number axes are handled)."""
    size = size if size is not None and size[0] > 0 and size[1] > 0 else inner_size_of_layout(fig)
    found: list[tuple[Any, dict[str, Any]]] = []
    for letter, axes in (("x", fig.select_xaxes()), ("y", fig.select_yaxes())):
        for axis in axes:
            if not _tick_axis_eligible(axis):
                continue
            title = axis.title.text if axis.title is not None else None
            integer = tk.is_integer_axis(title)
            length = None
            if size is not None:
                dom = axis.domain if axis.domain is not None else (0.0, 1.0)
                length = float(size[0] if letter == "x" else size[1]) * max(0.0, float(dom[1]) - float(dom[0]))
            lo, hi = _axis_extent(fig, axis._plotly_name, letter) if integer else (None, None)
            settings = tk.auto_axis_ticks(lo, hi, length, _tick_font_px(fig, axis), horizontal=letter == "x", integer=integer)
            if settings:
                found.append((axis, settings))
    return found


def wants_auto_ticks(fig: go.Figure, size: Sequence[float] | None = None) -> bool:
    """True when :func:`apply_auto_ticks` would change ``fig`` (cheap enough for the "no copy needed" decision)."""
    return bool(_auto_tick_settings(fig, size))


def apply_auto_ticks(fig: go.Figure, size: Sequence[float] | None = None) -> None:
    """In place: the automatic tick rules (``core.ticks``). With the plot-area ``size`` (px; a fixed-size export figure supplies its
    own) every numeric axis gets a tick count that fits its length, so small panels are not crowded; a cycle axis only labels whole
    numbers whatever the size. An axis the builder gave its own ticks (``nticks``, ``dtick``, ``tickvals``) is left alone."""
    for axis, settings in _auto_tick_settings(fig, size):
        axis.update(**settings)


_NO_MANUAL_TICK_TYPES = ("category", "date", "multicategory")


def _set_minor(axis: Any, on: bool) -> None:
    """Minor ticks of ``axis`` on (as long as the major ones, half as long) or off."""
    if not on:
        axis.update(minor={"ticks": ""})
        return
    if axis.minor is not None and axis.minor.ticks:
        return  # already drawn (the template's, or the builder's)
    major = float(axis.ticklen) if axis.ticklen else 8.0
    width = float(axis.tickwidth) if axis.tickwidth else 1.0
    axis.update(minor={"ticks": axis.ticks or "inside", "ticklen": round(max(2.0, major * 0.5), 3), "tickwidth": width, "showgrid": False})


def apply_axis_ticks(fig: go.Figure, ticks: Mapping[str, Mapping[str, Any]], template: FigureTemplate | None = None) -> None:
    """In place: the manual ticks of a plot's look (``core.ticks``: step, first tick, minor ticks, number format of the **main** x / y
    axis) over the template's number format (every numeric axis whose builder set none). A log axis takes the step in decades."""
    default_format = template.ticks.number_format if template is not None else "auto"
    if default_format != "auto":
        for axis in list(fig.select_xaxes()) + list(fig.select_yaxes()):
            if axis.type not in (*_NO_MANUAL_TICK_TYPES, "log") and not axis.tickformat and axis.visible is not False:
                axis.update(**tk.plotly_tick_settings({}, template_format=default_format))
    for letter, axis in (("x", fig.layout.xaxis), ("y", fig.layout.yaxis)):
        t = ticks.get(letter)
        if not t or axis.type in _NO_MANUAL_TICK_TYPES:
            continue
        settings = tk.plotly_tick_settings(t, template_format=default_format)
        minor = settings.pop("minor", None)
        if axis.type == "log" and "tick0" in settings:
            start = float(settings["tick0"])
            if start > 0:
                settings["tick0"] = math.log10(start)
            else:
                del settings["tick0"]
        if settings:
            axis.update(**settings)
        if minor is not None:
            _set_minor(axis, bool(minor))


def trace_direction(trace: Any) -> str:
    """``charge`` / ``discharge`` of a half-cycle curve (read from its hover data, else from the builder's dash), ``""`` otherwise."""
    data = getattr(trace, "customdata", None)
    try:
        if data is not None and len(data) and len(data[0]) >= 3:
            word = str(data[0][2]).strip().lower()
            if word in ("charge", "discharge"):
                return word
    except (TypeError, ValueError):
        pass
    return ""


def trace_group(trace: Any) -> str:
    """The group a curve belongs to for line styles and the curve list: Compare's experiment of an experiment × current curve
    (``meta.kabal_group``), else ``""`` (the curve is its own group)."""
    meta = getattr(trace, "meta", None)
    return str(meta.get("kabal_group") or "") if isinstance(meta, dict) else ""


_BUILDER_DASH = {"charge": (None, "solid"), "discharge": ("dash",)}


def _template_lines_differ(template: FigureTemplate) -> bool:
    t, b = template.lines, BASELINE.lines
    return (t.dash_charge, t.dash_discharge, t.curve_mode, t.marker_symbol) != (b.dash_charge, b.dash_discharge, b.curve_mode, b.marker_symbol)


def apply_line_styles(fig: go.Figure, template: FigureTemplate, styles: Mapping[str, Mapping[str, Any]]) -> None:
    """Draw the curves of ``fig`` (in place) with the template's line defaults (charge / discharge dash, curve mode, marker symbol)
    and the plot's own line styles (``core.plot_look``; whole plot ``*`` < group < curve). Traces that are not curves (guides, style
    keys) are left as built; a builder's own dash that is not the plain charge / discharge one (a post-rate step) is kept unless a
    style sets it."""
    t = template.lines
    template_on = _template_lines_differ(template)
    for trace in fig.data:
        if not isinstance(trace, (go.Scatter, go.Scattergl)):
            continue
        key = trace_key(trace)
        if not key:
            continue
        meta = _meta(trace)
        if "kabal_identify" in meta or meta.get("kabal_ref"):
            # 1123f: an XRD phase's symbols and sticks keep their own symbol, fill, size and outline (the legend shows exactly the plotted
            # marker); only a style set for that phase itself changes them, never the template or the whole-plot style
            own = dict(styles.get(key) or {}) if styles else {}
            own.pop("mode", None)
            if not own:
                continue
            style = own
        else:
            style = pl.resolve_line_style(styles, key, trace_group(trace)) if styles else {}
        if not style and not template_on and not ("kabal_identify" in meta or meta.get("kabal_ref")):
            continue
        mode = style.get("mode") or (t.curve_mode if t.curve_mode != "as_built" else None)
        if mode:
            trace.mode = mode
        direction = trace_direction(trace)
        if direction == "discharge":
            dash = style.get("dash_discharge") or style.get("dash")
            if not dash and trace.line.dash in _BUILDER_DASH["discharge"] and t.dash_discharge != BASELINE.lines.dash_discharge:
                dash = t.dash_discharge
        else:
            dash = style.get("dash")
            if not dash and direction == "charge" and trace.line.dash in _BUILDER_DASH["charge"] and t.dash_charge != BASELINE.lines.dash_charge:
                dash = t.dash_charge
        if dash:
            trace.line.dash = dash
        if style.get("width_pt"):
            trace.line.width = round(ft.pt_to_px(float(style["width_pt"])), 3)
        symbol = style.get("symbol") or (t.marker_symbol if t.marker_symbol != "as_built" else None)
        per_point = isinstance(trace.marker.symbol, (list, tuple))  # a builder's per-point symbols are kept unless the curve sets one
        if symbol and "markers" in (mode or str(trace.mode or "")) and (not per_point or style.get("symbol")):
            trace.marker.symbol = symbol
        if style.get("marker_pt"):
            trace.marker.size = round(ft.pt_to_px(float(style["marker_pt"])), 3)


# ---------------------------------------------------------------------------------------------------------- typesetting


def _typeset_font_paths(fig: go.Figure) -> list[tuple[Any, str]]:
    """``(object, attribute)`` of every text of ``fig`` that is typeset: axis and colour-bar titles, trace and legend-group names,
    the figure title, annotations."""
    out: list[tuple[Any, str]] = []
    for axis in list(fig.select_xaxes()) + list(fig.select_yaxes()):
        if axis.title is not None:
            out.append((axis.title, "text"))
    if fig.layout.title is not None:
        out.append((fig.layout.title, "text"))
    for ann in fig.layout.annotations:
        out.append((ann, "text"))
    for trace in fig.data:
        out.append((trace, "name"))
        lgt = getattr(trace, "legendgrouptitle", None)
        if lgt is not None:
            out.append((lgt, "text"))
        marker = getattr(trace, "marker", None)
        cbar = getattr(marker, "colorbar", None) if marker is not None else None
        if cbar is not None and cbar.title is not None:
            out.append((cbar.title, "text"))
    return out


def _tick_text_axes(fig: go.Figure) -> list[Any]:
    """The axes of ``fig`` with tick texts of their own (``tickmode = "array"``; 2026-11-20: tick labels are typeset too)."""
    return [a for a in list(fig.select_xaxes()) + list(fig.select_yaxes()) if a.ticktext]


def needs_typesetting(fig: go.Figure) -> bool:
    """True when a text of ``fig`` would change with :func:`kabal.core.typeset.typeset` (cheap; no copy)."""
    if any(ts.needs_typesetting(getattr(obj, attr, None)) for obj, attr in _typeset_font_paths(fig)):
        return True
    return any(ts.needs_typesetting(t) for a in _tick_text_axes(fig) for t in a.ticktext)


def apply_typesetting(fig: go.Figure) -> None:
    """Typeset (in place) the texts of ``fig``: chemical formulas, unit exponents and ion charges (``core.typeset``), tick texts too."""
    for obj, attr in _typeset_font_paths(fig):
        value = getattr(obj, attr, None)
        if ts.needs_typesetting(value):
            setattr(obj, attr, ts.typeset(value))
    for axis in _tick_text_axes(fig):
        texts = list(axis.ticktext)
        if any(ts.needs_typesetting(t) for t in texts):
            axis.ticktext = [ts.typeset(t) if isinstance(t, str) else t for t in texts]


def restyle(
    fig: go.Figure, style: AppStyle, overrides: Mapping[str, str] | None = None, look: PlotLook | None = None,
    size: Sequence[float] | None = None,
) -> go.Figure:
    """Restyle ``fig`` **in place** with ``style`` and a plot's ``look`` (see the module docstring) and return it. Call it on a copy.
    ``size`` is the plot-area size in px when the caller knows it (the automatic tick count follows it)."""
    overrides = overrides or {}
    apply_plot_text(fig, look.text if look is not None else {})  # first: the typed titles and labels are typeset like the built ones
    apply_typesetting(fig)
    if look is not None:
        if look.gradient:
            apply_gradient(fig, look.gradient)
        if look.ranges:
            apply_ranges(fig, look.ranges)
        overrides = {**look.colors, **overrides}
    styles = look.styles if look is not None else {}
    legends = look.legends if look is not None else {}
    if styles:
        unshade_cycles(fig, styles)
    if not style.is_identity(overrides):
        _restyle_template(fig, style, overrides)
    apply_auto_ticks(fig, size)  # after the template: the tick font size it sets decides how many labels fit
    apply_axis_ticks(fig, look.ticks if look is not None else {}, style.template)  # the plot's own ticks win over the automatic ones
    if styles or _template_lines_differ(style.template):  # last: a width set for one curve is not scaled by the template again
        apply_line_styles(fig, style.template, styles)
    if look is not None and look.legend_layout:
        apply_legend_layout(fig, look.legend_layout)  # before the names: the hidden entries are found by their keys as built
    if legends:
        apply_legend_names(fig, legends)  # very last: every key above is read from the names as built
    return fig


#: the camera button's PNG scale (pixels per on-screen pixel; round 1123k)
CAMERA_SCALE = 4


def figure_description(fig: Any) -> str:
    """The plot's description: its title as built, as plain text ("" when it has none). Plots are drawn without it (2026-11-21); it names
    the downloaded files instead (``core.plot_text.file_stem``)."""
    try:
        layout = fig.layout if isinstance(fig, go.Figure) else go.Figure(fig).layout
        return ptx.plain(layout.title.text if layout.title is not None else "")
    except Exception:  # a description is never worth breaking a plot; logged
        logger.exception("The description of a plot could not be read")
        return ""


def has_title(fig: go.Figure) -> bool:
    return fig.layout.title is not None and bool(fig.layout.title.text)


#: the top margin a plot keeps when nothing sits above its plot area (px; the mode bar overlays the plot)
MIN_TOP_MARGIN_PX = 15


def _text_lines(text: Any) -> int:
    return str(text or "").lower().replace("<br />", "<br>").replace("<br/>", "<br>").count("<br>") + 1


def _drop_title_margin(fig: go.Figure) -> None:
    """In place: the top margin a builder reserved for the plot title it drew, given back once the title is removed (2026-11-21, second
    round: plots kept an empty band at the top). The margin shrinks by the title's height, never below what sits above the plot area:
    paper annotations at the top edge (their shift and lines) and :data:`MIN_TOP_MARGIN_PX`. A legend above the plot pushes the margin
    itself (Plotly's auto-expand); a figure that turns auto-expand off, or has an annotation placed higher in paper units, keeps its
    margin as built."""
    lay = fig.layout
    if lay.margin.autoexpand is False:
        return
    top = float(lay.margin.t) if lay.margin.t is not None else _DEFAULT_MARGIN[2]
    title = lay.title
    size = float(title.font.size or lay.font.size or 17) if title.font is not None else 17.0
    title_px = size * 1.3 * _text_lines(title.text) + 10.0
    need = float(MIN_TOP_MARGIN_PX)
    for ann in lay.annotations or ():
        if ann.yref != "paper" or ann.y is None or float(ann.y) < 1.0 - 1e-9 or ann.visible is False:
            continue
        if float(ann.y) > 1.0 + 1e-9:
            return  # placed in paper units above the plot: its height in px is not known here
        a_size = float((ann.font.size if ann.font is not None else None) or lay.font.size or 12)
        need = max(need, float(ann.yshift or 0) + a_size * 1.3 * _text_lines(ann.text) + 4.0)
    new = max(need, top - title_px)
    if new < top:
        fig.update_layout(margin={"t": round(new)})


def apply_plot_text(fig: go.Figure, text: Mapping[str, Any]) -> None:
    """In place: the plot's texts (``core.plot_text``). The title is removed unless ``show_title`` (2026-11-21: no plot titles, on screen
    or in exports); typed axis titles replace the built ones; a sample axis (``layout.meta``) gets the chosen labels."""
    if has_title(fig) and not text.get("show_title"):
        _drop_title_margin(fig)
        fig.layout.title.text = None
    if text.get("axis_titles"):
        for axis in list(fig.select_xaxes()) + list(fig.select_yaxes()):
            built = axis.title.text if axis.title is not None and axis.title.text else ""
            new = ptx.axis_title_for(text, axis.plotly_name, built)
            if new is not None:
                # 1123g / 1123i: an XRD stack's vertical scale (" ×5" after the axis title, when shown) stays with a typed title
                tag = re.search(r"\s+×[0-9.]+$", built)
                if tag and "×" not in new:
                    new = f"{new}{tag.group(0)}"
                axis.title.text = new
    meta = fig.layout.meta if isinstance(fig.layout.meta, dict) else None
    ticks = ptx.sample_ticks(meta, text) if meta else None
    if ticks is not None:
        letter, vals, texts = ticks
        axis = fig.layout.xaxis if letter == "x" else fig.layout.yaxis
        axis.update(tickmode="array", tickvals=vals, ticktext=texts)


def apply_legend_layout(fig: go.Figure, layout: Mapping[str, Any]) -> None:
    """In place: the legend box the user set (``core.plot_look.clean_legend_layout``): its dragged position (with the anchors it was
    measured against), vertical / horizontal, and the entries hidden from the legend (``showlegend`` off; the curves stay drawn)."""
    update: dict[str, Any] = {}
    if "x" in layout and "y" in layout:
        update.update(x=layout["x"], y=layout["y"])
        for anchor in ("xanchor", "yanchor"):
            if anchor in layout:
                update[anchor] = layout[anchor]
    if layout.get("orientation") in pl.LEGEND_ORIENTATIONS:
        update["orientation"] = layout["orientation"]
    if update:
        fig.update_layout(legend=update)
    hidden = set(layout.get("hidden") or ())
    if hidden:
        for trace in fig.data:
            if legend_key(trace) in hidden:
                trace.showlegend = False


def apply_legend_names(fig: go.Figure, legends: Mapping[str, str]) -> None:
    """In place: the legend name of every curve the user named (``legends`` = ``{curve key: text}``, keys as :func:`trace_key`); the
    others keep their display name. The legend group stays as built, so a curve's halves still toggle together."""
    for trace in fig.data:
        key = legend_key(trace)
        text = legends.get(key) if key else None
        if text:
            trace.name = text.replace("\n", "<br>")  # a multi-line name (2026-11-19): one legend line per line
    # 1123e: an XRD reference's lane name (inside the sticks panel) follows the name typed for its phase ("phase:<name>")
    for ann in fig.layout.annotations or ():
        tag = str(ann.name or "")
        if tag.startswith("kabal-phase-label|"):
            text = legends.get(tag.split("|", 1)[1])
            if text:
                ann.text = text.replace("\n", "<br>")


#: a relayout key of an axis title edited on the plot (``xaxis.title.text``, ``yaxis2.title.text``)
_TITLE_KEY = re.compile(r"^([xy]axis\d*)\.title\.text$")

#: the legend-name key of an explanatory legend entry (Charge / Discharge / CE markers, "Earlier cycles"): ``name:<its name as built>``
LEGEND_ENTRY_PREFIX = "name:"


def legend_key(trace: Any) -> str:
    """The key a legend name is stored under: the curve's key (:func:`trace_key`), or for an explanatory entry that draws no curve of
    its own (a ``__style`` legend group) ``name:<its name>`` (2026-11-19: every legend text can be edited on the plot)."""
    key = trace_key(trace)
    if key:
        return key
    name = getattr(trace, "name", None)
    return f"{LEGEND_ENTRY_PREFIX}{name}" if isinstance(name, str) and name else ""


def unshade_cycles(fig: go.Figure, styles: Mapping[str, Mapping[str, Any]]) -> None:
    """In place: the cycles of a Compare series whose style says ``shade_cycles: False`` (``core.plot_look``; whole plot ``*`` < group
    < series) are drawn in the series' base colour. Their ``kabal_cycle`` becomes ``[0, 1]`` so the restyle colours them as one curve."""
    for trace in fig.data:
        meta = _meta(trace)
        cyc = meta.get("kabal_cycle")
        series = meta.get("kabal_series")
        key = trace_key(trace)
        if not cyc or not isinstance(series, str) or not key:
            continue
        if pl.resolve_line_style(styles, key, trace_group(trace) or "").get(pl.SHADE_CYCLES) is not False:
            continue
        trace.meta = {**meta, "kabal_cycle": [0, 1]}
        if trace.line is not None:
            trace.line.color = series
        marker = getattr(trace, "marker", None)
        if marker is not None and isinstance(marker.color, str):
            marker.color = series


def _restyle_template(fig: go.Figure, style: AppStyle, overrides: Mapping[str, str]) -> None:
    """The template part of :func:`restyle`: sizes, fonts, frame, ticks, grid and colours."""
    r = _ratios(style)
    t = style.template
    family_changed = t.font != BASELINE.font
    stack = t.font_stack
    for axis in list(fig.select_xaxes()) + list(fig.select_yaxes()):
        _style_axis(axis, style, r, family_changed)
    if family_changed:
        fig.update_layout(font_family=stack)
    legend_font = _set_font(fig.layout.legend.font, stack, r["legend"], None, family_changed)
    if legend_font:
        fig.update_layout(legend_font=legend_font)
    if fig.layout.title is not None and fig.layout.title.text:
        title_font = _set_font(fig.layout.title.font, stack, r["title"], None, family_changed)
        if title_font:
            fig.update_layout(title_font=title_font)
    for ann in fig.layout.annotations:
        f = _set_font(ann.font, stack, r["annotation"], None, family_changed)
        if f:
            ann.update(font=f)
    _style_traces(fig, style, r, overrides)


def styled_copy(
    fig: go.Figure, style: AppStyle | None = None, overrides: Mapping[str, str] | None = None, look: PlotLook | None = None,
    size: Sequence[float] | None = None,
) -> go.Figure:
    """A restyled copy of ``fig`` (``fig`` itself when neither the style, the look nor the automatic ticks change anything)."""
    style = style or _active
    colours = {**(look.colors if look is not None else {}), **(overrides or {})}
    if (
        (look is None or not look.changes_drawing())
        and not has_title(fig)
        and style.is_identity(colours)
        and not needs_typesetting(fig)
        and not wants_auto_ticks(fig, size)
    ):
        return fig
    return restyle(fresh_copy(fig), style, overrides, look, size)


# ---------------------------------------------------------------------------------------------------------- the pane


def _legend_click_edits(layout: Mapping[str, Any]) -> dict[str, Any]:
    """In "Edit legend" mode a click on a legend entry edits its name (``edits.legendText``). With the legend draggable, Plotly treats a
    click on any entry (its text included) as a legend click and toggles the curve a moment later, so the curve vanished while its name was
    edited. In that mode only, the entries' click / double-click toggles are turned off on screen (exports are not affected)."""
    out = dict(layout)
    legend = out.get("legend")
    legend = dict(legend.to_plotly_json() if hasattr(legend, "to_plotly_json") else (legend or {}))  # a copy: the figure is not changed
    legend.update(itemclick=False, itemdoubleclick=False)
    out["legend"] = legend
    return out


def _without_zero_size(fig: Any) -> Any:
    """``fig`` without a layout height / width below Plotly's minimum (10 px). Panel writes the size it measured into the layout
    without validation; a pane measured while hidden carries 0, and the restyled copy would then fail Plotly's validation
    ("Invalid value ... for the 'height' property"). Panel sizes the figure from its element when it is drawn anyway."""
    layout = getattr(fig, "layout", None)
    if layout is None:
        return fig
    props = getattr(layout, "_props", None)
    if not isinstance(props, dict):
        return fig
    for key in ("height", "width"):
        value = props.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value < 10:
            props.pop(key, None)
    return fig


#: keys of the browser's relayout data that are only the size Panel measured (never written into the server's figure; see
#: ``StyledPlotly._clean_relayout_data``)
_MEASURED_SIZE_KEYS = ("width", "height", "autosize")


#: 2026-11-30: the points a figure may send to the browser before its long line traces are thinned for display (the figure itself, its
#: exports and every analysis keep all points). An experiment with 83 cycles sent 286 000 points (28 MB) for two plots.
DISPLAY_POINT_BUDGET = 40_000
#: a thinned trace keeps at least this many points (its first and last, and the minimum and maximum of every bucket)
DISPLAY_MIN_POINTS = 300


def _minmax_indices(y: Any, keep: int) -> Any:
    """Indices of ``y`` that keep its shape with about ``keep`` points: the first and the last, and the minimum and the maximum of
    each of ``keep // 2`` equal buckets (min-max decimation)."""
    from itertools import pairwise

    import numpy as np

    n = len(y)
    buckets = max(1, keep // 2)
    edges = np.linspace(0, n, buckets + 1).astype(int)
    idx = [0, n - 1]
    for a, b in pairwise(edges):
        if b > a:
            seg = y[a:b]
            idx.append(a + int(np.argmin(seg)))
            idx.append(a + int(np.argmax(seg)))
    return np.unique(np.asarray(idx, dtype=int))


def _thin_value(value: Any, n: int, idx: Any) -> Any:
    """``value`` restricted to ``idx`` when it is a per-point array of length ``n`` (dicts such as ``marker`` are walked)."""
    import numpy as np

    if isinstance(value, dict):
        return {k: _thin_value(v, n, idx) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)) and not isinstance(value, str) and len(value) == n:
        arr = np.asarray(value, dtype=object) if not isinstance(value, np.ndarray) else value
        picked = arr[idx]
        return picked if isinstance(value, np.ndarray) else list(picked)
    return value


def display_budget(data: list[Any], budget: int = DISPLAY_POINT_BUDGET, min_points: int = DISPLAY_MIN_POINTS) -> list[Any]:
    """The traces as sent to the browser: unchanged while their line points stay within ``budget``; above it each long line trace
    (``mode`` without markers, numeric x / y without gaps) keeps its share of the budget (at least ``min_points``) by min-max
    decimation, every per-point array thinned alike. Display only: the figure, exports and analyses keep every point."""
    import numpy as np

    def thinnable(t: Any) -> int:
        if not isinstance(t, dict) or t.get("type", "scatter") not in ("scatter", "scattergl"):
            return 0
        if "markers" in str(t.get("mode") or "lines"):
            return 0
        x, y = t.get("x"), t.get("y")
        if x is None or y is None or len(x) != len(y) or len(y) <= min_points:
            return 0
        try:
            yy = np.asarray(y, dtype=float)
            np.asarray(x, dtype=float)
        except (TypeError, ValueError):
            return 0
        return len(yy) if np.isfinite(yy).all() else 0

    sizes = [thinnable(t) for t in data]
    total = sum(sizes)
    if total <= budget:
        return data
    out = []
    for t, n in zip(data, sizes, strict=True):
        keep = max(min_points, int(n * budget / total))
        if not n or keep >= n:
            out.append(t)
            continue
        idx = _minmax_indices(np.asarray(t["y"], dtype=float), keep)
        out.append({k: (_thin_value(v, n, idx) if k not in ("type", "mode", "name") else v) for k, v in t.items()})
    return out


class StyledPlotly(pn.pane.Plotly):
    """The Plotly pane of the app: shows a restyled copy of its figure (see the module docstring)."""

    curve_colors = param.Dict(default={}, doc="{curve key: '#RRGGBB'} manual colours of a dashboard plot (stored in its PlotSpec)")
    curve_gradient = param.Dict(default={}, doc="the cycle gradient of a dashboard plot (core.plot_look; stored in its PlotSpec)")
    axis_ranges = param.Dict(default={}, doc="the fixed axis ranges of a dashboard plot (core.plot_look; stored in its PlotSpec)")
    legend_names = param.Dict(default={}, doc="the legend names of a dashboard plot (core.plot_look; stored in its PlotSpec)")
    axis_ticks = param.Dict(default={}, doc="the manual axis ticks of a dashboard plot (core.ticks; stored in its PlotSpec)")
    legend_layout = param.Dict(default={}, doc="the legend box of a dashboard plot (core.plot_look; stored in its PlotSpec)")
    plot_text = param.Dict(default={}, doc="the texts of a dashboard plot: title shown, axis titles, sample labels (core.plot_text; in its PlotSpec)")
    curve_styles = param.Dict(default={}, doc="the line and marker styles of a dashboard plot (core.plot_look; stored in its PlotSpec)")
    style_group = param.String(default="", doc="the view this plot belongs to: experiment, compare or dashboard ('' = not listed in the Style panel)")
    style_kind = param.String(default="", doc="the PlotSpec kind of the plot (a dashboard pane: its panel id); the key of its manual colours")
    style_label = param.String(default="", doc="how the Style panel names this plot")
    size_hint = param.List(default=[0, 0], doc="[width, height] px of the plot area when a probe measured it (the automatic tick count follows)")
    legend_edit = param.Boolean(default=False, doc="'✎ Edit legend' mode: the legend box can be dragged and its names edited; clicks on entries do not toggle curves")

    # Python-side only: Panel would otherwise sync these params to the Bokeh PlotlyPlot model, which has no such properties
    # (``AttributeError: PlotlyPlot.curve_colors property descriptor does not exist`` the moment the pane is rendered).
    _rename: ClassVar[dict[str, str | None]] = {
        **pn.pane.Plotly._rename, "curve_colors": None, "curve_gradient": None, "axis_ranges": None, "curve_styles": None, "legend_names": None,
        "axis_ticks": None, "legend_layout": None, "style_group": None, "style_kind": None, "style_label": None, "size_hint": None,
        "legend_edit": None, "plot_text": None,
    }  # fmt: skip

    _counter = 0

    def __init__(self, object: Any = None, kind_fn: Callable[[], str] | None = None, **params: Any) -> None:
        super().__init__(object, **params)
        StyledPlotly._counter += 1
        self.style_order = StyledPlotly._counter
        # the browser finds this pane by this class (the "✎ Edit legend" toggle, ui/legend_mode.py)
        self.css_classes = [*self.css_classes, pane_css_class(self.style_order)]
        #: a pane whose plot kind changes (an expanded view, Compare's One plot) names its current kind through this callable
        self.kind_fn = kind_fn
        #: a dashboard pane: called with the new look when the legend is dragged or a legend text is edited on the plot (the panel stores it)
        self.on_look_edited: Callable[[PlotLook], None] | None = None
        #: round 1122g: a plot whose curve colours live elsewhere (XPS chemical states: one colour per state in the project) takes a
        #: colour picked in the Style panel here; it returns True when it stored the colour itself (the look is then left unchanged)
        self.on_curve_color: Callable[[str, str], bool] | None = None
        _panes.add(self)
        self.apply_camera_options()
        self.param.watch(self._relayout_event, "relayout_data")
        self.param.watch(self._restyle_event, "restyle_data")
        self.param.watch(lambda _e: self._record_legend(), "object")
        self._record_legend()

    def _record_legend(self) -> None:
        """The legend keys and names of the figure as built (a legend text edited on the plot is matched to them, 2026-11-19)."""
        try:
            fig = self._built_figure()
            self._built_legend = [(legend_key(t), getattr(t, "name", None)) for t in fig.data] if fig is not None else []
        except Exception:  # never break a plot; logged
            logger.exception("The legend entries of a plot could not be recorded")
            self._built_legend = []
        description = figure_description(self.object) if self.object is not None else ""
        if description != getattr(self, "_description", None):
            self._description = description
            self.apply_camera_options()  # the camera button saves under the plot's description

    def apply_camera_options(self) -> None:
        """The camera button (Plotly's "Download plot") saves at the active template's size and dpi, as PNG or SVG
        (``figure_template.camera_options``; 2026-11-19: it used to save the plot at its size on screen)."""
        try:
            fallback = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.style_label or self.style_kind or "kabal_plot").strip("_") or "kabal_plot"
            name = ptx.file_stem(getattr(self, "_description", ""), fallback)  # 2026-11-21: the description names the file
            # 1123k: the camera saves the plot EXACTLY as shown on screen (width / height null = the on-screen size: layout, legend, zoom,
            # colours) as a PNG at 4x the pixels; the template-sized export is the export dialog's job (``ft.camera_options`` is unchanged)
            options = {"format": "png", "scale": CAMERA_SCALE, "width": None, "height": None, "filename": name}
            config = dict(self.config or {})
            # the legend is editable on the plot only in "✎ Edit legend" mode (2026-11-19): drag the box, click a name to edit it
            # (stored in the look); in normal mode a click toggles a curve and a double click isolates it (Plotly's standard)
            edits = {k: v for k, v in dict(config.get("edits") or {}).items() if k not in ("legendPosition", "legendText", "axisTitleText")}
            if self.legend_edit:  # 2026-11-21: a click on an axis title edits it too
                edits.update(legendPosition=True, legendText=True, axisTitleText=True)
            if config.get("toImageButtonOptions") != options or config.get("edits") != edits:
                config["toImageButtonOptions"] = options
                config["edits"] = edits
                self.config = config
        except Exception:  # never let the camera options break a plot; logged
            logger.exception("Could not set the camera button options")

    @property
    def effective_kind(self) -> str:
        if self.kind_fn is not None:
            try:
                return str(self.kind_fn() or "")
            except Exception:
                logger.exception("The kind of a plot could not be read")
                return ""
        return self.style_kind

    def look(self) -> PlotLook:
        """The look this pane draws with: the view's session store (Experiment / Compare) or its own (a dashboard panel)."""
        if self.style_group in VIEW_GROUPS:
            kind = self.effective_kind
            return view_look(self.style_group, kind) if kind else PlotLook()
        return PlotLook(
            dict(self.curve_colors), dict(self.curve_gradient), dict(self.axis_ranges), dict(self.curve_styles), dict(self.legend_names),
            dict(self.axis_ticks), dict(self.legend_layout), dict(self.plot_text),
        )  # fmt: skip

    # ---- the legend edited on the plot (2026-11-19)

    def _store_look(self, look: PlotLook) -> None:
        """A look edited on the plot: the view's session store (Experiment / Compare; the Legend names section follows), or the
        dashboard panel's own (``on_look_edited`` stores it in the panel's PlotSpec)."""
        if self.style_group in VIEW_GROUPS:
            kind = self.effective_kind
            if kind:
                set_view_look(self.style_group, kind, look)
            return
        if self.on_look_edited is not None:
            self.on_look_edited(look)
        else:
            self.set_look(look)

    def _built_figure(self) -> go.Figure | None:
        obj = self.object
        if obj is None:
            return None
        return obj if isinstance(obj, go.Figure) else go.Figure(obj)

    @param.depends("restyle_data", watch=True)
    def _update_figure_style(self) -> None:
        """Panel copies a restyle made in the browser onto the figure object. A legend text edited on the plot (a ``name``-only restyle)
        is not copied: the figure stays as built and the look renames the curve (:meth:`_restyle_event`), so Reset gives the name back
        and the edit is never undone by the figure link."""
        data = self.restyle_data
        if isinstance(data, (list, tuple)) and data and isinstance(data[0], dict) and set(data[0]) == {"name"}:
            return
        super()._update_figure_style()

    @param.depends("relayout_data", watch=True)
    def _update_figure_layout(self) -> None:
        """An axis title edited on the plot is not copied onto the figure object (it stays as built; the look holds the typed title)."""
        data = self.relayout_data
        if isinstance(data, dict) and data and all(_TITLE_KEY.match(str(k)) for k in data):
            return
        super()._update_figure_layout()

    def _axis_title_edited(self, data: Mapping[str, Any]) -> bool:
        """``{"xaxis.title.text": text}`` (a click on an axis title in "✎ Edit legend" mode): the axis's own title in the look."""
        edited = {m.group(1): v for k, v in data.items() if (m := _TITLE_KEY.match(str(k)))}
        if not edited:
            return False
        text = dict(self.look().text)
        titles = dict(text.get("axis_titles") or {})
        for axis, value in edited.items():
            clean = ptx.clean_text(value if isinstance(value, str) else "")
            if clean:
                titles[axis] = clean
            else:
                titles.pop(axis, None)
        text["axis_titles"] = titles
        self._store_look(self.look().replace(text=text))
        logger.info("Axis titles of %s edited on the plot: %s", self.style_label or self.effective_kind, sorted(edited))
        return True

    def _relayout_event(self, event: Any) -> None:
        """The legend box was dragged (``legend.x`` / ``legend.y``): its new position, with the anchors of the figure as built. An axis
        title edited on the plot (2026-11-21) is stored in the look."""
        data = event.new if isinstance(event.new, dict) else {}
        try:
            if self._axis_title_edited(data):
                return
        except Exception:  # never break the plot; logged
            logger.exception("The axis title edited on the plot could not be stored")
            return
        if "legend.x" not in data or "legend.y" not in data:
            return
        try:
            fig = self._built_figure()
            legend = fig.layout.legend if fig is not None else None
            layout = dict(self.look().legend_layout)
            layout.update(x=float(data["legend.x"]), y=float(data["legend.y"]))
            for anchor in ("xanchor", "yanchor"):
                value = data.get(f"legend.{anchor}") or (getattr(legend, anchor, None) if legend is not None else None)
                if value:
                    layout[anchor] = value
            self._store_look(self.look().replace(legend_layout=layout))
            logger.info("Legend of %s moved to (%.3f, %.3f)", self.style_label or self.effective_kind, layout["x"], layout["y"])
        except Exception:  # a legend that cannot be stored never breaks the plot; logged
            logger.exception("The dragged legend position could not be stored")

    def _restyle_event(self, event: Any) -> None:
        """A legend text was edited on the plot (``[{"name": [text]}, [trace index]]``): it becomes that curve's legend name."""
        data = event.new
        try:
            if not (isinstance(data, (list, tuple)) and len(data) >= 2 and isinstance(data[0], dict) and "name" in data[0]):
                return
            names, indices = data[0]["name"], data[1]
            names = names if isinstance(names, (list, tuple)) else [names]
            indices = indices if isinstance(indices, (list, tuple)) else [indices]
            fig = self._built_figure()
            if fig is None:
                return
            # Panel applies the browser's edit to the figure object first: the keys and names come from the figure as drawn last
            built = list(getattr(self, "_built_legend", []) or [])
            legends = dict(self.look().legends)
            for i, text in zip(indices, names, strict=False):
                if not isinstance(i, int) or not 0 <= i < len(fig.data):
                    continue
                key = built[i][0] if i < len(built) else legend_key(fig.data[i])
                if not key:
                    continue
                clean = pl.clean_legend_name(str(text or ""))
                if clean:
                    legends[key] = clean
                else:
                    legends.pop(key, None)
            self._store_look(self.look().replace(legends=legends))
        except Exception:  # never break the plot; logged
            logger.exception("The legend text edited on the plot could not be stored")

    def set_look(self, look: PlotLook) -> None:
        """A dashboard pane's own look (one redraw)."""
        f = look.spec_fields()
        if (self.curve_colors, self.curve_gradient, self.axis_ranges, self.curve_styles, self.legend_names, self.axis_ticks, self.legend_layout,
            self.plot_text) == (
            f["curve_colors"], f["curve_gradient"], f["axis_ranges"], f["curve_styles"], f["legend_names"], f["axis_ticks"], f["legend_layout"],
            f["plot_text"],
        ):  # fmt: skip
            return
        with param.parameterized.discard_events(self):
            self.param.update(**f)
        if self.object is not None:
            self.param.trigger("object")

    def overrides(self) -> dict[str, str]:
        """The manual colours this pane draws with."""
        return dict(self.look().colors)

    @param.depends("object", watch=True)
    def _figure_changed(self) -> None:
        if not self.style_group or self.object is None:
            return
        for fn in _live_listeners():
            try:
                fn(self)
            except Exception:
                logger.exception("A Style panel could not follow a new plot")

    @param.depends("curve_colors", "curve_gradient", "axis_ranges", "curve_styles", "legend_names", "axis_ticks", "legend_layout", "plot_text",
                   watch=True)
    def _curve_colors_changed(self) -> None:
        if self.object is not None:
            self.param.trigger("object")

    @param.depends("size_hint", watch=True)
    def _size_hint_changed(self) -> None:
        """A probe measured the plot area: redraw so the automatic tick count fits it (only when the tick count would change)."""
        if self.object is not None:
            self.param.trigger("object")

    def _to_figure(self, obj: Any) -> Any:
        fig = super()._to_figure(obj)
        fig = _without_zero_size(fig)
        try:
            return styled_copy(fig, _active, None, self.look(), self.size_hint)
        except Exception:
            logger.exception("Restyling a plot failed; showing it as built")
            return fig

    @staticmethod
    def _clean_relayout_data(relayout_data: dict[str, Any]) -> dict[str, Any]:
        """The browser's relayout data that Panel writes into the server's figure, without the size Panel measured (2026-11-23).

        Panel stored the measured width and height in the figure; every later redraw of that figure (a size probe, a style change)
        sent the old size back: a plot kept its old width in a box that had changed (the Library dragged wider: a 999-px figure in a
        503-px box), and with the Compare size probe the height swung between two old values for ever (630 / 675 px, one "Fitting
        plot…" task each time). The pane is sized from its element; zoom ranges and the other keys are kept."""
        cleaned = pn.pane.Plotly._clean_relayout_data(relayout_data)
        return {k: v for k, v in cleaned.items() if k not in _MEASURED_SIZE_KEYS}

    def _plotly_json_wrapper(self, fig: Any) -> dict[str, Any]:  # type: ignore[override]
        """What Panel sends to the browser. In "Edit legend" mode the legend's click toggles are off (:func:`_legend_click_edits`);
        in normal mode the legend keeps Plotly's standard clicks. The figure itself is never changed (it may be the cached figure as built)."""
        out = super()._plotly_json_wrapper(fig)
        if self.legend_edit:
            out["layout"] = _legend_click_edits(out.get("layout") or {})
        out["data"] = display_budget(out.get("data") or [])
        return out

    # ---- "✎ Edit legend" mode (2026-11-19, the user's answer a)

    @param.depends("legend_edit", watch=True)
    def _legend_edit_changed(self) -> None:
        """Entering / leaving the mode: the config's ``edits`` (drag, rename) and the legend's click toggles follow; the redraw sends both."""
        self.apply_camera_options()
        if self.object is not None:
            self.param.trigger("object")

    def toggle_legend_edit(self) -> None:
        self.legend_edit = not self.legend_edit
