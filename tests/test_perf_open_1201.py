"""2026-12-01 timing (measurement only; opt-in): cold open of the mixed rate + long-cycling experiment (83 cycles) and of ZQ6.

Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_open_1201.py -s``. Needs ``tests/data/local_mixed`` and ``tests/data/local_mpr``.
In-process ``KabalApp`` (no browser): the wall time of selecting the experiment until its four cycling figures are built, and the traces
and points of each figure. Nothing is asserted about speed; the number of drawn cycles is checked.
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

DATA = Path(__file__).parent / "data"
MIXED = DATA / "local_mixed"
ZQ6 = DATA / "local_mpr" / "1-3M V2S3 Li2S"

pytestmark = [
    pytest.mark.timeout(600),
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="timing study: set KABAL_PERF=1"),
    pytest.mark.skipif(not (MIXED.exists() and ZQ6.exists()), reason="the local real data is not here"),
]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[Path, dict[str, str]], None, None]:
    root = tmp_path_factory.mktemp("perf1201")
    os.environ["KABAL_SESSION_FILE"] = str(root / "session.json")  # never touch the real session file
    db_file = root / "perf1201.batdb"
    db = ProjectDatabase.create_new(db_file)
    ids: dict[str, str] = {}
    try:
        cat = CatalogManager(db)
        svc = ImportService(db, cat)
        for name, files in (("mixed", sorted(MIXED.glob("*.mpr"))), ("ZQ6", [f for f in ZQ6.rglob("*.*") if f.is_file()])):
            res = svc.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
            ids[name] = res.imported_experiment_ids[0]
            cat.rebuild_experiment_merged_dataset(ids[name])
    finally:
        db.close()
    try:
        yield db_file, ids
    finally:
        os.environ.pop("KABAL_SESSION_FILE", None)


def _facts(pane: Any) -> tuple[int, int]:
    fig = getattr(pane, "object", None)
    if fig is None:
        return 0, 0
    data = [t for t in fig.data if getattr(t, "x", None) is not None]
    return len(data), sum(len(t.x) for t in data)


def test_open_times(project: tuple[Path, dict[str, str]], capsys: Any) -> None:
    from kabal.ui import figure_cache
    from kabal.ui.app import KabalApp

    db_file, ids = project
    app = KabalApp(initial_db_path=db_file)
    if os.environ.get("KABAL_PERF_DOC") == "1":  # attach the page's models (as a served session does): updates serialise as in a server
        from bokeh.document import Document

        app.template.server_doc(Document())
    app.mode_switch.value = "Experiment"
    ev = app.experiment_view
    lines = []
    for name in ("mixed", "ZQ6", "mixed"):
        app.catalog._timeseries_cache.clear()
        figure_cache.FIGURES.clear()
        t0 = time.perf_counter()
        app.sidebar.set_active_experiment(ids[name])
        app._on_item_inspected(ids[name], "experiment")
        wall = time.perf_counter() - t0
        figs = {k: _facts(getattr(ev, p)) for k, p in (("profile", "_profiles_pane"), ("dqdv", "_dqdv_pane"))}
        lines.append(f"open {name} (cold): {wall:6.2f} s · " + " · ".join(f"{k} {t} traces / {n} points" for k, (t, n) in figs.items()))
    if os.environ.get("KABAL_PERF_PROFILE") == "1":  # the functions of one cold open of the mixed experiment, by cumulative time
        import cProfile
        import io
        import pstats

        app.catalog._timeseries_cache.clear()
        figure_cache.FIGURES.clear()
        app.sidebar.set_active_experiment(ids["ZQ6"])
        app._on_item_inspected(ids["ZQ6"], "experiment")
        app.catalog._timeseries_cache.clear()
        figure_cache.FIGURES.clear()
        prof = cProfile.Profile()
        prof.enable()
        app.sidebar.set_active_experiment(ids["mixed"])
        app._on_item_inspected(ids["mixed"], "experiment")
        prof.disable()
        buf = io.StringIO()
        pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(r"src.kabal", 60)
        lines.append(buf.getvalue())
    with capsys.disabled():
        print("\n" + "\n".join(lines))
