# ruff: noqa: B023  (the closures run inside the loop iteration that defines them)
"""Phase 9d.1 benchmark: the numbers of the before / after table (opt-in, real data, plain wall clock, server side).

Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_bench_9d1.py -s``. Prints ``[bench]`` lines: the median of 3 runs
for opening each experiment (cold = empty caches of the catalog, warm = the same click again) and of 2 runs for the
Compare flow (switch, tick ZQ6, tick T02, tick XCL08, One plot, back to Dashboard).
"""

from __future__ import annotations

import os
import statistics
import time
from collections.abc import Generator
from typing import Any

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests.golden_9d1 import DATA_DIR, FOLDERS, LOCAL_MPR_DIR

pytestmark = [
    pytest.mark.timeout(400),  # opt-in measurement: longer than the 60 s of regular tests
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="performance study: set KABAL_PERF=1"),
    pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present"),
]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Generator[dict[str, Any], None, None]:
    root = tmp_path_factory.mktemp("bench")
    os.environ["KABAL_SESSION_FILE"] = str(root / "session.json")
    db_file = root / "bench.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    ids: dict[str, str] = {}
    for name, folder in FOLDERS.items():
        files = (
            sorted(f for f in DATA_DIR.glob("*XCL08*") if f.is_file())
            if name == "XCL08"
            else [f for f in (LOCAL_MPR_DIR / folder).rglob("*.*") if f.is_file()]
        )
        res = service.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
        ids[name] = res.imported_experiment_ids[0]
    db.close()
    yield {"db": db_file, "ids": ids}
    os.environ.pop("KABAL_SESSION_FILE", None)


def _clear_derived_caches() -> None:
    """Cold means cold: the process-wide caches of Phase 9d.1 (figures, cycle summaries) start empty, as in a new session."""
    try:
        from kabal.core.analysis.efficiency import _SUMMARY_MEMO
        from kabal.ui import figure_cache

        _SUMMARY_MEMO.clear()
        figure_cache.clear()
    except ImportError:  # steps before 3 / 5 do not have them yet
        pass


def _timed(fn: Any) -> float:
    t = time.perf_counter()
    fn()
    return time.perf_counter() - t


@pytest.mark.parametrize("name", list(FOLDERS))
def test_bench_open(project: dict[str, Any], name: str, capsys: Any) -> None:
    eid = project["ids"][name]
    cold, warm = [], []
    for _ in range(3):
        app = KabalApp(initial_db_path=project["db"])
        try:

            def click() -> None:
                app.sidebar.set_active_experiment(eid)
                app._on_item_inspected(eid, "experiment")

            app.catalog.clear_timeseries_cache()
            _clear_derived_caches()
            cold.append(_timed(click))
            warm.append(_timed(click))
        finally:
            if app.db:
                app.db.close()
    with capsys.disabled():
        print(
            f"\n[bench] open {name}: cold {statistics.median(cold):.2f} s (runs {', '.join(f'{c:.2f}' for c in cold)}), warm {statistics.median(warm):.2f} s (runs {', '.join(f'{c:.2f}' for c in warm)})"
        )


def test_bench_compare(project: dict[str, Any], capsys: Any) -> None:
    ids = project["ids"]
    runs: dict[str, list[float]] = {}
    for _ in range(2):
        app = KabalApp(initial_db_path=project["db"])
        try:
            app.sidebar.set_active_experiment(ids["ZQ6"])
            app._on_item_inspected(ids["ZQ6"], "experiment")
            app.catalog.clear_timeseries_cache()
            _clear_derived_caches()
            steps = [
                ("switch to Compare", lambda: setattr(app.mode_switch, "value", "Compare")),
                ("tick ZQ6", lambda: setattr(app.sidebar._checkbox_map[ids["ZQ6"]], "value", True)),
                ("tick T02", lambda: setattr(app.sidebar._checkbox_map[ids["T02"]], "value", True)),
                ("tick XCL08", lambda: setattr(app.sidebar._checkbox_map[ids["XCL08"]], "value", True)),
                ("plot type dQ/dV", lambda: setattr(app.compare_view._one_plot_selector, "value", "dQ/dV")),
                ("plot type Profile", lambda: setattr(app.compare_view._one_plot_selector, "value", "Profile")),
            ]
            for label, fn in steps:
                runs.setdefault(label, []).append(_timed(fn))
        finally:
            if app.db:
                app.db.close()
    with capsys.disabled():
        print(
            "\n"
            + "\n".join(
                f"[bench] compare {k}: {statistics.median(v):.2f} s (runs {', '.join(f'{x:.2f}' for x in v)})"
                for k, v in runs.items()
            )
        )
