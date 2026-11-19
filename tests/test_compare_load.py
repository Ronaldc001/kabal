"""Loading the Compare selection (2026-11-19, ``ui/compare_load.py``): one recompute per selection change (also for the select-all box),
"select none" instant, a running load cancelled by a new selection change, and "Load N experiments?" above the threshold.
Synthetic experiments only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.compare_load import DEFAULT_THRESHOLD, META_KEY
from kabal.ui.tick_all_box import NONE

N = 20


def _df() -> pd.DataFrame:
    rows = []
    t = 0.0
    for c in (1, 2):
        for step in range(6):
            t += 10.0
            rows.append({TIME_COL: t, VOLTAGE_COL: 3.5 - 0.1 * step, CURRENT_COL: -0.001, CAPACITY_COL: 0.001 * step / 5.0,
                         CYCLE_COL: c, HALF_CYCLE_COL: c})  # fmt: skip
    return pd.DataFrame(rows)


@pytest.fixture
def app(tmp_path: Path) -> Any:
    from kabal.ui.app import KabalApp

    db_path = tmp_path / "load.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    for i in range(N):
        eid = f"EXP-{i:02d}"
        catalog.create_experiment(experiment_id=eid, name=f"B01 · C{i:02d}", batch="B01", cell_id=f"C{i:02d}", active_mass_g=0.002)
        ds = catalog.create_dataset(DatasetMetadata(source_filename=f"c{i:02d}.mpt", technique="cycling"))
        catalog.store_timeseries(ds, _df())
        catalog.update_experiment(eid, merged_dataset_id=ds)
    db.close()
    kabal = KabalApp(initial_db_path=db_path)
    kabal.mode_switch.value = "Compare"
    return kabal


def test_select_all_of_20_rows_is_one_recompute_and_select_none_computes_nothing(app: Any) -> None:
    view = app.compare_view
    app.catalog.set_meta(META_KEY, "50")  # no question for 20
    loads = view._loader.loads
    calls: list[str] = []
    real = view._get_timeseries
    view._get_timeseries = lambda eid: (calls.append(eid), real(eid))[1]
    app.sidebar._tick_all_clicked(None, NONE)
    assert len(view.selected_experiment_ids) == N
    assert view._loader.loads == loads + 1  # ONE recompute for the 20 ticks
    assert view._one_plot_pane.object is not None
    first = len(calls)
    assert first >= N
    # select none: instant, nothing computed, the plot cleared
    from kabal.ui.tick_all_box import ALL

    app.sidebar._tick_all_clicked(None, ALL)
    assert view.selected_experiment_ids == [] and view._loader.loads == loads + 1 and len(calls) == first
    assert view._one_plot_pane.object is None


def test_a_selection_change_cancels_the_running_load_at_once(app: Any) -> None:
    view = app.compare_view
    app.catalog.set_meta(META_KEY, "50")
    seen: list[str] = []
    real = view._get_timeseries

    def slow(eid: str) -> Any:
        seen.append(eid)
        if len(seen) == 5:  # a Library tick arrives while the 5th experiment is read: the tick aborts the load first
            app.sidebar._abort_compare_load()
        return real(eid)

    view._get_timeseries = slow
    app.sidebar._tick_all_clicked(None, NONE)
    assert view._loader.cancelled == 1
    assert len(seen) == 5  # stopped before the 6th experiment, nothing else read
    assert not view.is_loading
    # unticking one row afterwards: exactly one new load of the 19 left
    view._get_timeseries = real
    loads = view._loader.loads
    app.sidebar._checkbox_map["EXP-00"].value = False
    assert len(view.selected_experiment_ids) == N - 1 and view._loader.loads == loads + 1


def test_above_the_threshold_compare_asks_first_and_the_threshold_is_stored(app: Any) -> None:
    view = app.compare_view
    loader = view._loader
    assert loader.threshold() == DEFAULT_THRESHOLD
    loads = loader.loads
    app.sidebar._tick_all_clicked(None, NONE)
    assert loader.asking and loader.ask_box.visible and "Load 20 experiments?" in loader.ask_text.object
    assert loader.loads == loads and view._one_plot_pane.object is None  # nothing computed until Load
    view.refresh()  # any redraw waits for the answer too
    assert loader.loads == loads and view._one_plot_pane.object is None
    loader.confirm()
    assert not loader.asking and loader.loads == loads + 1 and view._one_plot_pane.object is not None
    # fewer experiments afterwards: no question
    app.sidebar._checkbox_map["EXP-00"].value = False
    assert not loader.asking and loader.loads == loads + 2
    # the threshold is editable and kept in the project
    loader.threshold_input.value = 25
    assert app.catalog.get_meta(META_KEY) == "25" and loader.threshold() == 25
