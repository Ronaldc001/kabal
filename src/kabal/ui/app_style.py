"""The look of the app's own plots: the active style template applied live (Phase 8d, F2).

The builders in ``plot_style`` keep producing figures in today's look. This module changes that look **after** the build, as a pure function of
the built figure and the active style (so nothing in a builder or in the figure cache depends on it, and a style change never needs a rebuild):

* **Sizes** (fonts, line widths, tick lengths and widths) are multiplied by the ratio of the template's value to the baseline's
  (:data:`~kabal.core.figure_template.SCREEN_BASELINE`, which is what the plots look like today). The baseline therefore changes nothing,
  and a figure keeps the relative sizes its builder chose (a thin guide line stays thinner than a data line).
* **Colours**: when the template's palette differs from the baseline's, every colour a builder took from the Okabe-Ito list or from truncated
  viridis is swapped for the template's categorical / sequential colour at the same position.
* **Per-experiment colours** (optional) and **per-curve overrides** (a dict stored in the panel's PlotSpec) are applied last.
* Font family, frame mode (box / open), tick direction, minor ticks and grid follow the template where it differs from the baseline.

:class:`StyledPlotly` is the Plotly pane every plot of the app uses: it restyles a *copy* of its figure when Panel turns it into JSON, so the
figure objects held by views, the cache and the export code stay as built. With the default template and nothing set, no copy is made.
"""

from __future__ import annotations

import logging
import weakref
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

import panel as pn
import param
import plotly.graph_objects as go

from kabal.core import curve_colors as cc
from kabal.core import figure_template as ft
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
    if changed and refresh:
        refresh_panes()


# Manual colours of the plots of the Experiment and Compare views, kept for the session: ``{(group, kind): {curve key: colour}}``.
# They travel with the plot into a dashboard when it is starred (spec_capture), where they live in the panel's PlotSpec.
_view_colors: dict[tuple[str, str], dict[str, str]] = {}


def view_curve_colors(group: str, kind: str) -> dict[str, str]:
    """The manual colours of the plot ``kind`` of the view ``group`` ("experiment" / "compare"); a copy."""
    return dict(_view_colors.get((group, kind), {}))


#: the view groups whose panes read their manual colours from the session store above (a dashboard pane keeps its own, from its PlotSpec)
VIEW_GROUPS = ("experiment", "compare")


def set_view_curve_colors(group: str, kind: str, colors: Mapping[str, str]) -> None:
    """Remember the manual colours of a view's plot and redraw the live panes that show it."""
    clean = cc.clean_overrides(colors)
    if clean:
        _view_colors[(group, kind)] = clean
    else:
        _view_colors.pop((group, kind), None)
    _redraw(lambda p: (p.style_group, p.effective_kind) == (group, kind))


def clear_view_curve_colors() -> None:
    """Forget every view's manual colours (a project was closed or opened)."""
    keys = set(_view_colors)
    _view_colors.clear()
    _redraw(lambda p: (p.style_group, p.effective_kind) in keys)


def live_panes(group: str) -> list[StyledPlotly]:
    """The panes of a view group that hold a figure, in creation order (the Style panel's "Curve colours" lists them)."""
    return sorted((p for p in _panes if p.style_group == group and p.object is not None), key=lambda p: p.style_order)


#: called with a pane each time it is given a new figure (the Style panel keeps its curve-colour list in step with the plots shown)
_figure_listeners: list[Callable[[StyledPlotly], None]] = []


def add_figure_listener(fn: Callable[[StyledPlotly], None]) -> None:
    _figure_listeners.append(fn)


def remove_figure_listener(fn: Callable[[StyledPlotly], None]) -> None:
    if fn in _figure_listeners:
        _figure_listeners.remove(fn)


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


def trace_key(trace: Any) -> str:
    """The key of the curve a trace draws, or ``""``: its legend group, else its name, else (a cycle-coloured profile or dQ/dV curve,
    which has neither) ``Cycle <n>`` read from the hover data, so a charge and a discharge half of one cycle share a key and a colour."""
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
        for path in _trace_color_paths(trace):
            obj: Any = trace
            for part in path[:-1]:
                obj = getattr(obj, part)
            old = getattr(obj, path[-1])
            new = _recolour_value(old, mapping)
            if new != old:
                setattr(obj, path[-1], new)
        key = trace_key(trace)
        target: str | None = None
        if exp_ids and key:
            eid = cc.experiment_of_group(key, exp_ids)
            if eid is not None:
                target = palette[style.experiment_colors[eid] % len(palette)]
        if key and key in overrides:
            target = overrides[key]
        if target:
            for path in _trace_color_paths(trace):
                if path != ("textfont", "color"):
                    _set_color(trace, path, target)
        if abs(r["line"] - 1.0) > 1e-9 and trace.line is not None and getattr(trace.line, "width", None) is not None:
            trace.line.width = _scaled(trace.line.width, r["line"])
        m = getattr(trace, "marker", None)
        if abs(r["marker"] - 1.0) > 1e-9 and m is not None and isinstance(getattr(m, "size", None), (int, float)):
            m.size = _scaled(m.size, r["marker"])


def restyle(fig: go.Figure, style: AppStyle, overrides: Mapping[str, str] | None = None) -> go.Figure:
    """Restyle ``fig`` **in place** with ``style`` (see the module docstring) and return it. Call it on a copy."""
    overrides = overrides or {}
    if style.is_identity(overrides):
        return fig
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
    return fig


def styled_copy(fig: go.Figure, style: AppStyle | None = None, overrides: Mapping[str, str] | None = None) -> go.Figure:
    """A restyled copy of ``fig`` (``fig`` itself when the style changes nothing)."""
    style = style or _active
    if style.is_identity(overrides):
        return fig
    return restyle(fresh_copy(fig), style, overrides)


# ---------------------------------------------------------------------------------------------------------- the pane


class StyledPlotly(pn.pane.Plotly):
    """The Plotly pane of the app: shows a restyled copy of its figure (see the module docstring)."""

    curve_colors = param.Dict(default={}, doc="{curve key: '#RRGGBB'} manual colours of a dashboard plot (stored in its PlotSpec)")
    style_group = param.String(default="", doc="the view this plot belongs to: experiment, compare or dashboard ('' = not listed in the Style panel)")
    style_kind = param.String(default="", doc="the PlotSpec kind of the plot (a dashboard pane: its panel id); the key of its manual colours")
    style_label = param.String(default="", doc="how the Style panel names this plot")

    # Python-side only: Panel would otherwise sync these params to the Bokeh PlotlyPlot model, which has no such properties
    # (``AttributeError: PlotlyPlot.curve_colors property descriptor does not exist`` the moment the pane is rendered).
    _rename: ClassVar[dict[str, str | None]] = {**pn.pane.Plotly._rename, "curve_colors": None, "style_group": None, "style_kind": None, "style_label": None}

    _counter = 0

    def __init__(self, object: Any = None, kind_fn: Callable[[], str] | None = None, **params: Any) -> None:
        super().__init__(object, **params)
        StyledPlotly._counter += 1
        self.style_order = StyledPlotly._counter
        #: a pane whose plot kind changes (an expanded view, Compare's One plot) names its current kind through this callable
        self.kind_fn = kind_fn
        _panes.add(self)

    @property
    def effective_kind(self) -> str:
        if self.kind_fn is not None:
            try:
                return str(self.kind_fn() or "")
            except Exception:
                logger.exception("The kind of a plot could not be read")
                return ""
        return self.style_kind

    def overrides(self) -> dict[str, str]:
        """The manual colours this pane draws with: the view's session store (Experiment / Compare) or its own (a dashboard panel)."""
        if self.style_group in VIEW_GROUPS:
            kind = self.effective_kind
            return view_curve_colors(self.style_group, kind) if kind else {}
        return dict(self.curve_colors)

    @param.depends("object", watch=True)
    def _figure_changed(self) -> None:
        if not self.style_group or self.object is None:
            return
        for fn in _figure_listeners:
            try:
                fn(self)
            except Exception:
                logger.exception("A Style panel could not follow a new plot")

    @param.depends("curve_colors", watch=True)
    def _curve_colors_changed(self) -> None:
        if self.object is not None:
            self.param.trigger("object")

    def _to_figure(self, obj: Any) -> Any:
        fig = super()._to_figure(obj)
        try:
            return styled_copy(fig, _active, self.overrides())
        except Exception:
            logger.exception("Restyling a plot failed; showing it as built")
            return fig
