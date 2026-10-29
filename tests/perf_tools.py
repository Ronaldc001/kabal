"""Measurement helpers for the Phase 9d performance study (no optimisation, numbers only).

``profile_call`` runs a callable under cProfile and returns the wall time and a table of the costliest functions;
``breakdown`` groups the profile into the stages asked for (DB query, merge-on-read, derived columns, series
preparation, figure building, Plotly validation); ``figure_facts`` reports each figure's serialised size and points.
"""

from __future__ import annotations

import cProfile
import io
import json
import pstats
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Profiled:
    wall_s: float
    stats: pstats.Stats
    rows: list[tuple[str, int, float, float]] = field(default_factory=list)  # (function, calls, tottime, cumtime)


def profile_call(fn: Callable[[], Any]) -> Profiled:
    pr = cProfile.Profile()
    t0 = time.perf_counter()
    pr.enable()
    try:
        fn()
    finally:
        pr.disable()
    wall = time.perf_counter() - t0
    stats = pstats.Stats(pr, stream=io.StringIO())
    rows = []
    for (path, line, name), (_cc, nc, tt, ct, _callers) in stats.stats.items():  # type: ignore[attr-defined]
        short = path.replace("\\", "/")
        short = short.split("site-packages/")[-1].split("/src/")[-1]
        rows.append((f"{short}:{line}({name})", nc, tt, ct))
    return Profiled(wall, stats, rows)


def cum(p: Profiled, pattern: str) -> tuple[float, int]:
    """Largest cumulative time (s) and the call count of the functions whose label matches ``pattern`` (regex)."""
    rx = re.compile(pattern)
    hits = [r for r in p.rows if rx.search(r[0])]
    if not hits:
        return 0.0, 0
    best = max(hits, key=lambda r: r[3])
    return best[3], best[1]


def tot(p: Profiled, pattern: str) -> tuple[float, int]:
    """Sum of own time (s) and calls of the functions matching ``pattern``."""
    rx = re.compile(pattern)
    hits = [r for r in p.rows if rx.search(r[0])]
    return sum(r[2] for r in hits), sum(r[1] for r in hits)


#: stage -> (kind, regex): ``cum`` = cumulative time of the matching function, ``tot`` = summed own time
STAGES: dict[str, tuple[str, str]] = {
    "catalog.get_timeseries (total)": ("cum", r"storage/catalog\.py:\d+\(get_timeseries\)"),
    "catalog.get_experiment_timeseries (merge on read, total)": (
        "cum",
        r"storage/catalog\.py:\d+\(get_experiment_timeseries\)",
    ),
    "  segment_timeseries (re-segmentation on merge)": ("cum", r"\(segment_timeseries\)"),
    "  integrate_half_cycle_quantities (derived Q, E)": ("cum", r"\(integrate_half_cycle_quantities\)"),
    "  compute_c_rates (derived C-rate)": ("cum", r"\(compute_c_rates\)"),
    "prepare_profile_series": ("cum", r"\(prepare_profile_series\)"),
    "prepare_dqdv_series (incl. smoothing / peaks)": ("cum", r"\(prepare_dqdv_series\)"),
    "compute_cycle_summary": ("cum", r"\(compute_cycle_summary\)"),
    "build_profile_figure": ("cum", r"\(build_profile_figure\)"),
    "build_dqdv_figure": ("cum", r"\(build_dqdv_figure\)"),
    "build_efficiency_figure": ("cum", r"\(build_efficiency_figure\)"),
    "build_nyquist_figure": ("cum", r"\(build_nyquist_figure\)"),
    "build_bode_figure": ("cum", r"\(build_bode_figure\)"),
    "build_drt / evolution figures": (
        "cum",
        r"\((build_drt_figure|build_cascade_figure|build_heatmap_figure|build_tracking_figure)\)",
    ),
    "Lin-KK on read (points_for_plot)": ("cum", r"\(points_for_plot\)"),
    "experiment_eis_labels": ("cum", r"\(experiment_eis_labels\)"),
    "plotly property validation (go.Figure/Scatter __init__/_validate)": ("tot", r"plotly/(basedatatypes|validators)"),
    "plotly graph_objs constructors (Scatter etc.)": ("tot", r"plotly/graph_objs/"),
    "copy.deepcopy": ("tot", r"copy\.py:\d+\((deepcopy|_deepcopy_\w+|_reconstruct)\)"),
    "pandas (own time)": ("tot", r"pandas/"),
    "numpy/scipy (own time)": ("tot", r"(numpy|scipy)/"),
}


def breakdown(p: Profiled) -> list[tuple[str, float, int]]:
    out = []
    for label, (kind, rx) in STAGES.items():
        t, n = (cum if kind == "cum" else tot)(p, rx)
        if n:
            out.append((label, t, n))
    return out


def top(p: Profiled, n: int = 10, key: int = 2, only_kabal: bool = False) -> list[tuple[str, int, float, float]]:
    rows = [r for r in p.rows if (not only_kabal or "kabal/" in r[0])]
    return sorted(rows, key=lambda r: r[key], reverse=True)[:n]


def figure_facts(fig: Any) -> dict[str, Any]:
    """Serialised size (KB), the time to serialise it (ms), trace count and points per trace of a Plotly figure."""
    if fig is None:
        return {}
    t0 = time.perf_counter()
    d = fig.to_plotly_json()
    t_dict = time.perf_counter() - t0
    from plotly.utils import PlotlyJSONEncoder

    t0 = time.perf_counter()
    text = json.dumps(d, cls=PlotlyJSONEncoder)
    t_json = time.perf_counter() - t0
    pts = []
    for tr in fig.data:
        for attr in ("x", "z"):
            v = getattr(tr, attr, None)
            if v is not None:
                try:
                    pts.append(len(v) * (len(v[0]) if attr == "z" and len(v) and hasattr(v[0], "__len__") else 1))
                except TypeError:
                    pts.append(0)
                break
    return {
        "kb": len(text) / 1024.0,
        "to_plotly_json_ms": t_dict * 1e3,
        "json_dumps_ms": t_json * 1e3,
        "traces": len(fig.data),
        "points": int(sum(pts)),
        "max_points_per_trace": max(pts, default=0),
    }


def fmt_table(title: str, rows: list[tuple], header: tuple[str, ...]) -> str:
    widths = [max(len(str(c)) for c in col) for col in zip(header, *rows, strict=False)]
    line = "  ".join(h.ljust(w) for h, w in zip(header, widths, strict=True))
    body = ["  ".join(str(c).ljust(w) for c, w in zip(r, widths, strict=True)) for r in rows]
    return "\n".join([f"[perf] {title}", f"[perf]   {line}", *[f"[perf]   {b}" for b in body]])


class TimedResult:
    """Wraps a DuckDB result: times the fetch calls (``df``, ``fetchall``, ``fetchone``)."""

    def __init__(self, res: Any, sink: dict[str, list[float]], key: str) -> None:
        self._res, self._sink, self._key = res, sink, key

    def _timed(self, name: str, *a: Any, **k: Any) -> Any:
        t0 = time.perf_counter()
        out = getattr(self._res, name)(*a, **k)
        self._sink.setdefault(self._key + " [fetch]", []).append(time.perf_counter() - t0)
        return out

    def df(self, *a: Any, **k: Any) -> Any:
        return self._timed("df", *a, **k)

    def fetchall(self, *a: Any, **k: Any) -> Any:
        return self._timed("fetchall", *a, **k)

    def fetchone(self, *a: Any, **k: Any) -> Any:
        return self._timed("fetchone", *a, **k)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._res, name)


class TimedCon:
    """Proxy of the DuckDB connection of a catalog: records the time of every ``execute`` and of its fetch."""

    def __init__(self, con: Any, sink: dict[str, list[float]]) -> None:
        self._con, self._sink = con, sink

    def execute(self, sql: str, *a: Any, **k: Any) -> Any:
        key = " ".join(sql.split())[:70]
        t0 = time.perf_counter()
        res = self._con.execute(sql, *a, **k)
        self._sink.setdefault(key + " [execute]", []).append(time.perf_counter() - t0)
        return TimedResult(res, self._sink, key)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._con, name)


class Spans:
    """Outermost wall-clock time of chosen functions plus every DB query (installed on a ``CatalogManager`` class)."""

    def __init__(self) -> None:
        self.spans: dict[str, list[float]] = {}
        self.db: dict[str, list[float]] = {}
        self._undo: list[Callable[[], None]] = []
        self._depth: dict[str, int] = {}

    def wrap(self, owner: Any, name: str, label: str | None = None) -> None:
        orig = getattr(owner, name)
        key = label or name

        def timed(*a: Any, **k: Any) -> Any:
            d = self._depth.get(key, 0)
            self._depth[key] = d + 1
            t0 = time.perf_counter()
            try:
                return orig(*a, **k)
            finally:
                self._depth[key] = d
                if d == 0:  # outermost call only (functions that call each other are not counted twice)
                    self.spans.setdefault(key, []).append(time.perf_counter() - t0)

        setattr(owner, name, timed)
        self._undo.append(lambda: setattr(owner, name, orig))

    def time_db(self, catalog_cls: Any) -> None:
        orig = catalog_cls.con
        sink = self.db

        def con(self: Any) -> Any:
            return TimedCon(orig.fget(self), sink)

        catalog_cls.con = property(con)
        self._undo.append(lambda: setattr(catalog_cls, "con", orig))

    def restore(self) -> None:
        for u in reversed(self._undo):
            u()
        self._undo.clear()

    def clear(self) -> None:
        self.spans.clear()
        self.db.clear()

    def span_rows(self) -> list[tuple[str, str, int]]:
        rows = sorted(((k, sum(v), len(v)) for k, v in self.spans.items()), key=lambda r: -r[1])
        return [(k, f"{t * 1e3:9.1f}", n) for k, t, n in rows]

    def db_rows(self, n: int = 8) -> list[tuple[str, str, int]]:
        rows = sorted(((k, sum(v), len(v)) for k, v in self.db.items()), key=lambda r: -r[1])[:n]
        return [(k, f"{t * 1e3:9.1f}", c) for k, t, c in rows]

    def db_total_ms(self) -> float:
        return sum(sum(v) for v in self.db.values()) * 1e3


def callers_of(p: Profiled, pattern: str, n: int = 6) -> list[tuple[str, int, float]]:
    """Direct callers of the functions matching ``pattern``: (caller label, calls, cumulative seconds attributed to them)."""
    rx = re.compile(pattern)
    agg: dict[str, list[float]] = {}
    for (path, line, name), (_cc, _nc, _tt, _ct, callers) in p.stats.stats.items():  # type: ignore[attr-defined]
        label = f"{path.replace(chr(92), '/').split('site-packages/')[-1].split('/src/')[-1]}:{line}({name})"
        if not rx.search(label):
            continue
        for (cp, cl, cn), (_c1, nc, _tt2, ct) in callers.items():
            cl_label = f"{cp.replace(chr(92), '/').split('site-packages/')[-1].split('/src/')[-1]}:{cl}({cn})"
            a = agg.setdefault(cl_label, [0, 0.0])
            a[0] += nc
            a[1] += ct
    rows = sorted(((k, int(v[0]), v[1]) for k, v in agg.items()), key=lambda r: -r[2])[:n]
    return rows


def callees_of(p: Profiled, pattern: str, n: int = 12) -> list[tuple[str, int, float]]:
    """Direct callees of the function matching ``pattern``: (callee label, calls, cumulative seconds spent in them from there)."""
    rx = re.compile(pattern)
    out: dict[str, list[float]] = {}
    for (path, line, name), (_cc, _nc, _tt, _ct, callers) in p.stats.stats.items():  # type: ignore[attr-defined]
        label = f"{path.replace(chr(92), '/').split('site-packages/')[-1].split('/src/')[-1]}:{line}({name})"
        for (cp, cl, cn), (_c1, nc, _tt2, ct) in callers.items():
            caller_label = f"{cp.replace(chr(92), '/').split('site-packages/')[-1].split('/src/')[-1]}:{cl}({cn})"
            if rx.search(caller_label):
                a = out.setdefault(label, [0, 0.0])
                a[0] += nc
                a[1] += ct
    return sorted(((k, int(v[0]), v[1]) for k, v in out.items()), key=lambda r: -r[2])[:n]
