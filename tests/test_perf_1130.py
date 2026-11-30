"""2026-11-30 performance study (measurement only; opt-in): view switches, adding to Compare, opening the mixed experiment.

Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_1130.py -s``. Needs the local real data (``tests/data/local_mpr`` ZQ6 and T02,
``tests/data/local_mixed``, ``tests/data/local_xrd``, ``tests/data/xps``). Each flow runs in-process on one ``KabalApp`` (no browser;
``run_busy`` is synchronous here, so busy waits are measured by ``test_perf_1130_browser.py``) under cProfile and prints the wall time
split into stages: data load (catalog / DuckDB / merge on read), analysis (series, summaries, rate steps), figure build (figure builders,
Plotly constructors), serialisation (each figure's KB, traces, points and ``to_plotly_json`` time) and widget creation (Panel / param).
Nothing is asserted about speed.
"""

from __future__ import annotations

import os
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from tests.perf_tools import figure_facts, fmt_table, profile_call, tot

DATA = Path(__file__).parent / "data"
MPR = DATA / "local_mpr"
MIXED = DATA / "local_mixed"
XRD = DATA / "local_xrd"
XPS = DATA / "xps"
XRD_FILES = ("PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw", "PSD7013_V2S3_reactivo.raw")
XPS_FILES = ("Ronal_01_149_12_B25_prist_01.spe", "Ronal_01_120_14_B25_035V_Dch_01.spe")

pytestmark = [
    pytest.mark.timeout(600),  # opt-in measurement study, longer than the 60 s of regular tests
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="performance study: set KABAL_PERF=1"),
    pytest.mark.skipif(
        not (MPR.exists() and MIXED.exists() and XRD.exists() and XPS.exists()), reason="the local real data is not here"
    ),
]


def build_project(root: Path) -> tuple[Path, dict[str, str]]:
    """One project: ZQ6 and T02 (cycling + EIS), the mixed rate + long-cycling experiment, two XRD scans and two XPS samples (no
    experiment). Returns the project file and ``{name: id}``."""
    from kabal.core.xps.formats_phi import parse_phi_file
    from kabal.core.xrd.formats import parse_xrd_file
    from kabal.storage.xps import XpsStore
    from kabal.storage.xrd_service import XrdService

    db_file = root / "perf1130.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    svc = ImportService(db, cat)
    ids: dict[str, str] = {}
    for name, files in (
        ("ZQ6", [f for f in (MPR / "1-3M V2S3 Li2S").rglob("*.*") if f.is_file()]),
        ("T02", [f for f in (MPR / "1-8M V2S3 Li2S").rglob("*.*") if f.is_file()]),
        ("mixed", sorted(MIXED.glob("*.mpr"))),
    ):
        res = svc.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
        assert len(res.imported_experiment_ids) == 1, (name, res.imported_experiment_ids)
        ids[name] = res.imported_experiment_ids[0]
        cat.rebuild_experiment_merged_dataset(ids[name])
    xrd = XrdService(cat)
    for k, f in enumerate(XRD_FILES):
        ids[f"xrd{k}"] = xrd.store.add_scan(parse_xrd_file(XRD / f), name=f"scan {k}", batch="B21", scan_type="pristine").scan_id
    store = XpsStore(cat)
    for k, f in enumerate(XPS_FILES):
        ids[f"xps{k}"] = store.add_acquisition(parse_phi_file(XPS / f), (XPS / f).read_bytes(), name=f"xps {k}", batch="B25").acq_id
    db.close()
    return db_file, ids


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[Path, dict[str, str]], None, None]:
    root = tmp_path_factory.mktemp("perf1130")
    os.environ["KABAL_SESSION_FILE"] = str(root / "session.json")  # never touch the real session file
    try:
        yield build_project(root)
    finally:
        os.environ.pop("KABAL_SESSION_FILE", None)


#: stage -> regex of functions whose OWN time is summed (non-overlapping by construction)
OWN_STAGES: dict[str, str] = {
    "data load (catalog, DuckDB, merge / segmentation on read)": r"(storage/|duckdb|core/segmentation\.py|core/linking\.py)",
    "analysis (core.analysis, cycle summaries, rate steps)": r"(core/analysis/|core/cycle_check|core/xrd/|core/xps/)",
    "figure build (kabal plot builders + plotly objects)": r"(plot_style\.py|cycling_render\.py|xrd_plots\.py|xrd_render\.py|xps_.*render|xps_plots|plotly/)",
    "widget creation / layout (panel, param, bokeh)": r"(panel/|param/|bokeh/)",
    "pandas / numpy (own time, any caller)": r"(pandas/|numpy/|scipy/)",
}


def _stages(p: Any) -> list[tuple[str, str, int]]:
    rows = []
    for label, rx in OWN_STAGES.items():
        t, n = tot(p, rx)
        rows.append((label, f"{t * 1e3:9.0f}", n))
    rows.append(("(wall, under cProfile)", f"{p.wall_s * 1e3:9.0f}", 1))
    return rows


def _figures(panes: dict[str, Any]) -> list[tuple[Any, ...]]:
    rows = []
    for name, pane in panes.items():
        f = figure_facts(getattr(pane, "object", None))
        if f:
            per = f["points"] / max(f["traces"], 1)
            rows.append((name, f"{f['kb']:8.0f}", f["traces"], f["points"], f"{per:8.0f}", f["max_points_per_trace"], f"{f['to_plotly_json_ms']:.0f}"))
    return rows


def _panes(app: Any) -> dict[str, Any]:
    ev, cv = app.experiment_view, app.compare_view
    return {
        "exp profiles": ev._profiles_pane, "exp dqdv": ev._dqdv_pane, "exp efficiency": ev._efficiency_pane,
        "exp retention": ev._retention_pane, "compare one plot": cv._one_plot_pane,
    }  # fmt: skip


def run_flows(db_file: Path, ids: dict[str, str]) -> list[tuple[str, float, Any, list[tuple[Any, ...]]]]:
    """Each flow: (label, plain wall s, profile, figure rows). The plain wall is a second run without cProfile where it is repeatable."""
    from kabal.ui.app import KabalApp

    app = KabalApp(initial_db_path=db_file)
    out: list[tuple[str, float, Any, list[tuple[Any, ...]]]] = []

    def flow(label: str, fn: Any, reset: Any = None) -> None:
        if reset is not None:
            reset()
        t0 = time.perf_counter()
        fn()
        wall = time.perf_counter() - t0
        if reset is not None:
            reset()
            prof = profile_call(fn)
        else:
            prof = None
        out.append((label, wall, prof, _figures(_panes(app))))

    def open_exp(name: str) -> Any:
        def go() -> None:
            app.sidebar.set_active_experiment(ids[name])
            app._on_item_inspected(ids[name], "experiment")

        return go

    def cold() -> None:
        app.catalog._timeseries_cache.clear()
        from kabal.ui import figure_cache

        figure_cache.FIGURES.clear()

    app.mode_switch.value = "Experiment"
    flow("open mixed experiment (cold)", open_exp("mixed"), cold)
    flow("open ZQ6 (cold)", open_exp("ZQ6"), cold)
    app.sidebar.set_comparison([ids["ZQ6"]])
    flow("Experiment -> Compare (ZQ6 ticked)", lambda: setattr(app.mode_switch, "value", "Compare"), lambda: setattr(app.mode_switch, "value", "Experiment"))
    flow("Compare -> Experiment", lambda: setattr(app.mode_switch, "value", "Experiment"), lambda: setattr(app.mode_switch, "value", "Compare"))
    app.mode_switch.value = "Compare"

    def tick_exp(on: bool) -> None:
        app.sidebar.toggle_comparison(ids["T02"], on)

    flow("Compare: add T02 (cycling)", lambda: tick_exp(True), lambda: tick_exp(False))
    tick_exp(False)

    from kabal.ui.compare_view import XRD_BUTTON
    from kabal.ui.xps_compare import XPS_BUTTON

    app.sidebar.toggle_scan_comparison(ids["xrd1"], True)  # one scan shown before: the flow adds a second one
    app.compare_view._plot_buttons.value = XRD_BUTTON

    def tick_scan(on: bool) -> None:
        app.sidebar.toggle_scan_comparison(ids["xrd0"], on)

    flow("Compare: add XRD scan", lambda: tick_scan(True), lambda: tick_scan(False))
    tick_scan(False)

    app.sidebar.toggle_xps_comparison(ids["xps1"], True)
    app.compare_view._plot_buttons.value = XPS_BUTTON

    def tick_xps(on: bool) -> None:
        app.sidebar.toggle_xps_comparison(ids["xps0"], on)

    flow("Compare: add XPS sample", lambda: tick_xps(True), lambda: tick_xps(False))
    return out


def report(flows: list[tuple[str, float, Any, list[tuple[Any, ...]]]]) -> str:
    texts = [fmt_table("wall time per flow (s, without profiler)", [(lab, f"{w:7.2f}") for lab, w, _p, _f in flows], ("flow", "s"))]
    for lab, _w, prof, figs in flows:
        if prof is not None:
            texts.append(fmt_table(f"{lab}: own time per stage (ms)", _stages(prof), ("stage", "ms", "calls")))
        if figs:
            texts.append(
                fmt_table(
                    f"{lab}: figures after the flow", figs, ("figure", "KB", "traces", "points", "pts/trace", "max pts/trace", "to_json ms")
                )
            )
    return "\n".join(texts)


def test_perf_flows(project: tuple[Path, dict[str, str]], capsys: Any) -> None:
    db_file, ids = project
    flows = run_flows(db_file, ids)
    with capsys.disabled():
        print("\n" + report(flows))
