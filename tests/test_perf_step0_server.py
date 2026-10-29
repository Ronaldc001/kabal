"""Phase 9d, Step 0: server-side performance profile of the real flows (measurement only; opt-in).

Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_step0_server.py -s``. It needs ``tests/data/local_mpr`` (the
user's real ZQ6 = 1-3M, T02 = 1-8M and XCL08 = 1-1M data) and prints, per flow, the wall time, the breakdown into
stages (DB query, merge on read, derived columns, series preparation, figure building, Plotly validation), the top
costs and the facts of every figure (serialised KB, traces, points). Nothing is asserted about speed.
"""

from __future__ import annotations

import os
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import panel as pn
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.catalog import CatalogManager as _CatalogClass
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests.perf_tools import (
    Spans,
    breakdown,
    callees_of,
    callers_of,
    figure_facts,
    fmt_table,
    profile_call,
    top,
)

LOCAL_MPR_DIR = Path(__file__).parent / "data" / "local_mpr"
DATA_DIR = Path(__file__).parent / "data"
#: ZQ6 and T02 are folders of local_mpr; XCL08 is the set of files named XCL08 in tests/data
FOLDERS = {"ZQ6": "1-3M V2S3 Li2S", "T02": "1-8M V2S3 Li2S", "XCL08": ""}

pytestmark = [
    pytest.mark.timeout(
        300
    ),  # opt-in measurement study (not part of the normal suite): longer than the 60 s of regular tests
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="performance study: set KABAL_PERF=1"),
    pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present"),
]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Generator[dict[str, Any], None, None]:
    """One project with the three real experiments (imported once); ``ids`` maps ZQ6 / T02 / XCL08 to experiment ids."""
    root = tmp_path_factory.mktemp("perf")
    os.environ["KABAL_SESSION_FILE"] = str(root / "session.json")  # never touch the real session file
    db_file = root / "perf.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    ids: dict[str, str] = {}
    sizes: dict[str, dict[str, int]] = {}
    for name, folder in FOLDERS.items():
        if name == "XCL08":
            files = sorted(f for f in DATA_DIR.glob("*XCL08*") if f.is_file())
            if not files:
                pytest.skip("XCL08 files not present")
        else:
            path = LOCAL_MPR_DIR / folder
            if not path.exists():
                pytest.skip(f"{folder} not present")
            files = [f for f in path.rglob("*.*") if f.is_file()]
        res = service.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
        if len(res.imported_experiment_ids) != 1:
            raise AssertionError(f"{name}: expected one experiment, got {res.imported_experiment_ids}")
        eid = res.imported_experiment_ids[0]
        ids[name] = eid
        n_ts = db.connection.execute(
            "SELECT count(*) FROM timeseries t JOIN experiment_members m ON m.dataset_id = t.dataset_id WHERE m.experiment_id = ?",
            [eid],
        ).fetchone()[0]
        sizes[name] = {"timeseries_rows": int(n_ts), "eis_spectra": len(catalog.get_experiment_eis_spectra(eid))}
    db.close()
    yield {"db": db_file, "ids": ids, "sizes": sizes}
    os.environ.pop("KABAL_SESSION_FILE", None)


def _out(capsys: Any, *texts: str) -> None:
    with capsys.disabled():
        print("\n" + "\n\n".join(texts))


def _stage_table(title: str, p: Any) -> str:
    rows = [(label, f"{t * 1e3:9.1f}", n) for label, t, n in breakdown(p)]
    return fmt_table(
        f"{title}: stages (cumulative or own time as marked in the label; overlapping, not additive)",
        rows,
        ("stage", "ms", "calls"),
    )


def _top_table(title: str, p: Any, n: int = 10) -> str:
    cum_rows = [
        (f"{c * 1e3:9.1f}", f"{t * 1e3:9.1f}", k, name[:96]) for name, k, t, c in top(p, n, key=3, only_kabal=True)
    ]
    own_rows = [(f"{t * 1e3:9.1f}", f"{c * 1e3:9.1f}", k, name[:96]) for name, k, t, c in top(p, n, key=2)]
    return "\n".join(
        [
            fmt_table(
                f"{title}: top {n} kabal functions by cumulative time",
                cum_rows,
                ("cum ms", "own ms", "calls", "function"),
            ),
            fmt_table(
                f"{title}: top {n} functions by own time (anywhere)",
                own_rows,
                ("own ms", "cum ms", "calls", "function"),
            ),
        ]
    )


def _callers_text(title: str, p: Any) -> str:
    out = []
    for what, rx in (("copy.deepcopy", r"copy\.py:\d+\(deepcopy\)"), ("compute_cycle_summary", r"\(compute_cycle_summary\)"),
                     ("compute_active_current_mask", r"\(compute_active_current_mask\)"), ("log_plotly_figure_metrics", r"\(log_plotly_figure_metrics\)"),
                     ("go.Figure/Scatter constructors", r"plotly/basedatatypes\.py:\d+\(__init__\)"),
                     ("catalog.get_experiment_members", r"catalog\.py:\d+\(get_experiment_members\)"), ("catalog.get_experiment", r"catalog\.py:\d+\(get_experiment\)"),
                     ("catalog.get_dataset", r"catalog\.py:\d+\(get_dataset\)"), ("catalog.get_eis_points", r"catalog\.py:\d+\(get_eis_points\)")):  # fmt: skip
        rows = [(f"{c * 1e3:9.1f}", n, k[:100]) for k, n, c in callers_of(p, rx, 6)]
        if rows:
            out.append(
                fmt_table(
                    f"{title}: who calls {what} (cumulative ms attributed to each caller)",
                    rows,
                    ("cum ms", "calls", "caller"),
                )
            )
    return "\n".join(out)


def _callees_text(title: str, p: Any) -> str:
    out = []
    for what, rx in (("catalog/sidebar click handler (_open)", r"catalog_sidebar\.py:\d+\(_open\)"), ("App._on_item_inspected", r"\(_on_item_inspected\)"),
                     ("ExperimentView.set_active_experiment", r"\(set_active_experiment\)")):  # fmt: skip
        rows = [(f"{c * 1e3:9.1f}", n, k[:96]) for k, n, c in callees_of(p, rx, 9)]
        if rows:
            out.append(
                fmt_table(
                    f"{title}: what {what} spends its time in (cumulative ms)", rows, ("cum ms", "calls", "callee")
                )
            )
    return "\n".join(out)


def _figure_table(title: str, panes: dict[str, Any]) -> str:
    rows = []
    for name, pane in panes.items():
        f = figure_facts(getattr(pane, "object", None))
        if f:
            rows.append(
                (
                    name,
                    f"{f['kb']:9.0f}",
                    f["traces"],
                    f["points"],
                    f["max_points_per_trace"],
                    f"{f['to_plotly_json_ms']:.0f}",
                    f"{f['json_dumps_ms']:.0f}",
                )
            )
    return fmt_table(
        f"{title}: figures as sent to the browser",
        rows,
        ("figure", "KB", "traces", "points", "max pts/trace", "to_plotly_json ms", "json.dumps ms"),
    )


def _experiment_panes(view: Any) -> dict[str, Any]:
    return {"profiles": view._profiles_pane, "dqdv": view._dqdv_pane, "efficiency": view._efficiency_pane,
            "retention": view._retention_pane, "eis (nyquist)": view._eis_pane}  # fmt: skip


def _compare_panes(view: Any) -> dict[str, Any]:
    return {"one plot": view._one_plot_pane}


CATALOG_SPANS = ("get_timeseries", "get_experiment_timeseries", "get_experiment_eis_spectra", "get_eis_points", "get_experiment",
                 "get_experiment_members", "get_dataset")  # fmt: skip


def _spans() -> Spans:
    sp = Spans()
    sp.time_db(_CatalogClass)
    for name in CATALOG_SPANS:
        sp.wrap(_CatalogClass, name, f"catalog.{name}")
    from kabal.storage.database import ProjectDatabase as _Db
    from kabal.ui.app import KabalApp as _App
    from kabal.ui.dqdv_view import DQDVView
    from kabal.ui.efficiency_view import EfficiencyView
    from kabal.ui.experiment_view import ExperimentView
    from kabal.ui.profiles_view import ProfilesView
    from kabal.ui.properties_sidebar import PropertiesSidebar

    for owner, names in (
        (_App, ("_on_item_inspected", "_update_data_tab", "_save_current_session")),
        (_Db, ("set_meta",)),
        (ExperimentView, ("set_active_experiment",)),
        (PropertiesSidebar, ("set_active_experiment",)),
        (ProfilesView, ("set_comparison_experiments",)),
        (DQDVView, ("set_comparison_experiments",)),
        (EfficiencyView, ("set_comparison_experiments",)),
    ):
        for n in names:
            sp.wrap(owner, n, f"{owner.__name__}.{n}")
    return sp


def _span_text(title: str, sp: Spans, wall: float) -> str:
    return "\n".join(
        [
            f"[perf] --- {title}: wall {wall:.2f} s without profiler; time inside DuckDB {sp.db_total_ms():.0f} ms",
            fmt_table("catalog calls (outermost, ms)", sp.span_rows(), ("function", "ms", "calls")),
            fmt_table(
                "DuckDB statements (ms; execute and fetch/convert separately)",
                sp.db_rows(8),
                ("statement", "ms", "calls"),
            ),
        ]
    )


@pytest.mark.parametrize("name", list(FOLDERS))
def test_open_one_experiment(project: dict[str, Any], name: str, capsys: Any) -> None:
    """Click on an experiment in the library: cold (empty caches) and warm (clicked again), plain and under cProfile."""
    eid = project["ids"][name]
    t0 = time.perf_counter()
    app = KabalApp(initial_db_path=project["db"])
    t_app = time.perf_counter() - t0
    sp = _spans()
    try:

        def click() -> None:
            app.sidebar.set_active_experiment(eid)
            app._on_item_inspected(eid, "experiment")

        def timed() -> float:
            t = time.perf_counter()
            click()
            return time.perf_counter() - t

        app.catalog._timeseries_cache.clear()  # the app may have loaded this experiment at start-up: make it really cold
        sp.clear()
        cold_wall = timed()
        cold_text = _span_text(f"{name} cold click", sp, cold_wall)
        facts = _figure_table("after open", _experiment_panes(app.experiment_view))
        sp.clear()
        warm_wall = timed()
        warm_text = _span_text(f"{name} warm click (caches filled)", sp, warm_wall)
        app.catalog._timeseries_cache.clear()
        prof = profile_call(click)
        _out(
            capsys,
            f"[perf] === open {name} ({eid}); {project['sizes'][name]}; building KabalApp took {t_app:.2f} s (not part of the click)",
            cold_text, warm_text, facts,
            f"[perf] --- cProfile of a cold click: wall {prof.wall_s:.2f} s (the profiler inflates Python-heavy code; read the proportions)",
            _stage_table(f"{name} cold", prof),
            _top_table(f"{name} cold", prof),
            _callers_text(f"{name} cold", prof),
            _callees_text(f"{name} cold", prof),
        )  # fmt: skip
    finally:
        sp.restore()
        if app.db:
            app.db.close()


def test_compare_flow(project: dict[str, Any], capsys: Any) -> None:
    """Open ZQ6, switch to Compare, tick ZQ6, T02, XCL08, One plot, Dashboard: plain with spans, then each step under cProfile."""
    ids = project["ids"]

    def flow(app: Any, runner: Any) -> list[tuple[str, Any]]:
        out: list[tuple[str, Any]] = []
        out.append(("switch to Compare", runner(lambda: setattr(app.mode_switch, "value", "Compare"))))
        for name in ("ZQ6", "T02", "XCL08"):
            chk = app.sidebar._checkbox_map[ids[name]]
            out.append((f"tick {name}", runner(lambda c=chk: setattr(c, "value", True))))
        out.append(("plot type: dQ/dV", runner(lambda: setattr(app.compare_view._one_plot_selector, "value", "dQ/dV"))))
        out.append(
            ("plot type: Profile", runner(lambda: setattr(app.compare_view._one_plot_selector, "value", "Profile")))
        )
        return out

    app = KabalApp(initial_db_path=project["db"])
    sp = _spans()
    texts = [f"[perf] === Compare flow; {project['sizes']}"]
    try:
        app.sidebar.set_active_experiment(ids["ZQ6"])
        app._on_item_inspected(ids["ZQ6"], "experiment")
        app.catalog._timeseries_cache.clear()

        def plain(fn: Any) -> tuple[float, str]:
            sp.clear()
            t = time.perf_counter()
            fn()
            wall = time.perf_counter() - t
            return wall, _span_text("", sp, wall)

        for label, (wall, text) in flow(app, plain):
            texts.append(f"[perf] ### {label}" + text.replace("[perf] --- :", "[perf] ---"))
        texts.append(
            _figure_table(
                "figures after the flow (Dashboard rebuilt for 3 experiments)", _compare_panes(app.compare_view)
            )
        )
    finally:
        sp.restore()
        if app.db:
            app.db.close()
    _out(capsys, *texts)

    app = KabalApp(initial_db_path=project["db"])
    try:
        app.sidebar.set_active_experiment(ids["ZQ6"])
        app._on_item_inspected(ids["ZQ6"], "experiment")
        app.catalog._timeseries_cache.clear()
        texts = ["[perf] === Compare flow under cProfile (fresh app; the profiler inflates Python-heavy code)"]
        for label, p in flow(app, profile_call):
            texts += [
                f"[perf] ### {label}: wall {p.wall_s:.2f} s under cProfile",
                _stage_table(label, p),
                _top_table(label, p, 8),
                _callers_text(label, p),
            ]
        _out(capsys, *texts)
    finally:
        if app.db:
            app.db.close()


@pytest.mark.parametrize("name", ["ZQ6", "XCL08"])
def test_open_with_bokeh_document_attached(project: dict[str, Any], name: str, capsys: Any) -> None:
    """Same click with the view's models attached to a Bokeh document: adds Panel's model sync (serialisation) of every
    changed widget and figure, which a live session pays and the plain headless click does not (no websocket here)."""
    from bokeh.document import Document

    eid = project["ids"][name]
    app = KabalApp(initial_db_path=project["db"])
    sp = _spans()
    plotly_cls = pn.pane.Plotly
    orig = plotly_cls._update_model
    sync: list[float] = []

    def timed_update(self: Any, *a: Any, **k: Any) -> Any:
        t = time.perf_counter()
        try:
            return orig(self, *a, **k)
        finally:
            sync.append(time.perf_counter() - t)

    try:
        doc = Document()
        app.experiment_view.panel().get_root(doc)
        plotly_cls._update_model = timed_update
        app.catalog._timeseries_cache.clear()

        def click() -> None:
            app.sidebar.set_active_experiment(eid)
            app._on_item_inspected(eid, "experiment")

        t0 = time.perf_counter()
        click()
        wall = time.perf_counter() - t0
        rows = [("Plotly pane model syncs (_update_model)", f"{sum(sync) * 1e3:9.1f}", len(sync))]
        _out(
            capsys,
            _span_text(f"{name} cold click with models attached to a Bokeh document", sp, wall),
            fmt_table("Panel model sync", rows, ("what", "ms", "calls")),
        )
    finally:
        plotly_cls._update_model = orig
        sp.restore()
        if app.db:
            app.db.close()
