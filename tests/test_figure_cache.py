"""Phase 9d.1 step 5: built figures are reused only for identical data, metadata and view options."""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache
from kabal.ui.experiment_view import ExperimentView
from tests.evolution_fixtures import create_evolution_experiment


@pytest.fixture()
def view(tmp_path: Path):
    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "fc.batdb")
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-FC", "Cell FC")
    v = ExperimentView(catalog=catalog)
    v.set_active_experiment("EXP-FC")
    yield v, catalog
    db.close()
    figure_cache.clear()


def _json(v: ExperimentView) -> list[str]:
    return [p.object.to_json() for p in (v._profiles_pane, v._dqdv_pane, v._efficiency_pane, v._retention_pane)]


def test_second_render_is_served_from_the_cache_and_identical(view) -> None:
    v, _ = view
    first_objects = [p.object for p in (v._profiles_pane, v._dqdv_pane, v._efficiency_pane, v._retention_pane)]
    first = _json(v)
    hits = figure_cache.FIGURES.hits
    v._rerender_active_plots()
    assert figure_cache.FIGURES.hits - hits == 3  # profile, dqdv, efficiency + retention (one entry)
    assert _json(v) == first
    assert [p.object for p in (v._profiles_pane, v._dqdv_pane, v._efficiency_pane, v._retention_pane)] == first_objects


def test_view_options_are_part_of_the_key(view) -> None:
    v, _ = view
    base = _json(v)
    v._direction_mode_btn.value = "Charge"
    charge = _json(v)
    assert charge != base
    v._direction_mode_btn.value = "Both"
    assert _json(v) == base  # back to the first state: the first entries again
    v._cycle_mode_btn.value = "Pick..."
    v._pick_input.value = "1"
    assert _json(v)[0] != base[0]
    v._pick_input.value = ""
    v._cycle_mode_btn.value = "All"
    v.show_dqdv_peaks = True
    v._rerender_active_plots()
    assert v._dqdv_pane.object.to_json() != base[1]  # a plot option changes the dQ/dV figure only
    assert v._profiles_pane.object.to_json() == base[0]


def test_metadata_edit_invalidates(view) -> None:
    v, catalog = view
    before = v._profiles_pane.object.to_json()
    misses = figure_cache.FIGURES.misses
    catalog.update_experiment("EXP-FC", name="Renamed cell")  # any edit: the metadata SHA changes
    v.refresh()
    assert figure_cache.FIGURES.misses > misses
    assert "Renamed cell" in v._profiles_pane.object.to_json() or v._profiles_pane.object.to_json() != before


def test_changed_data_invalidates(view) -> None:
    v, catalog = view
    before = v._efficiency_pane.object.to_json()
    ds = catalog.get_experiment_members("EXP-FC")[0]["dataset_id"]
    catalog.con.execute("UPDATE timeseries SET current_A = current_A * 2 WHERE dataset_id = ?", [ds])
    catalog.clear_timeseries_cache()
    v.refresh()
    assert v._efficiency_pane.object.to_json() != before


def test_a_failed_build_is_not_cached() -> None:
    figure_cache.clear()
    calls = []

    def boom():
        calls.append(1)
        raise ValueError("needs mass")

    for _ in range(2):
        with pytest.raises(ValueError):
            figure_cache.cached("x", ("k",), boom)
    assert len(calls) == 2 and len(figure_cache.FIGURES) == 0
    assert figure_cache.cached("x", ("k",), lambda: None) is None and len(figure_cache.FIGURES) == 0


# ------------------------------------------------------------------------------------------------ Compare view


@pytest.fixture()
def cmp_view(tmp_path: Path):
    from kabal.ui.compare_view import CompareView

    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "fcc.batdb")
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.15, r_scale=1.3)
    v = CompareView(catalog=catalog)
    yield v, catalog
    db.close()
    figure_cache.clear()


def _bundle_stats() -> tuple[int, int]:
    keys = [k for k in figure_cache.FIGURES._data if k[0] == "compare-bundle"]
    return len(keys), figure_cache.FIGURES.hits


def test_compare_tick_prepares_only_the_added_experiment(cmp_view) -> None:
    v, _ = cmp_view
    v.set_selected_experiments(["EXP-A"])
    n1, _ = _bundle_stats()
    assert n1 == 1
    hits = figure_cache.FIGURES.hits
    v.set_selected_experiments(["EXP-A", "EXP-B"])
    n2, hits2 = _bundle_stats()
    assert n2 == 2  # one new bundle (B); A's came from the cache
    assert hits2 > hits
    two = [p.object.to_json() for p in (v._dash_profile_pane, v._dash_dqdv_pane, v._dash_efficiency_pane, v._dash_retention_pane)]
    # removing B and adding it back gives the same figures from the cache (Dashboard figures of that selection)
    v.set_selected_experiments(["EXP-A"])
    hits3 = figure_cache.FIGURES.hits
    v.set_selected_experiments(["EXP-A", "EXP-B"])
    assert figure_cache.FIGURES.hits > hits3
    assert [p.object.to_json() for p in (v._dash_profile_pane, v._dash_dqdv_pane, v._dash_efficiency_pane, v._dash_retention_pane)] == two


def test_compare_options_and_metadata_change_the_key(cmp_view) -> None:
    v, catalog = cmp_view
    v.set_selected_experiments(["EXP-A", "EXP-B"])
    base = v._dash_profile_pane.object.to_json()
    v._direction_mode_btn.value = "Charge"
    assert v._dash_profile_pane.object.to_json() != base
    v._direction_mode_btn.value = "Discharge"
    catalog.update_experiment("EXP-B", name="Cell B renamed")
    misses = figure_cache.FIGURES.misses
    v.refresh()
    assert figure_cache.FIGURES.misses > misses


def test_cached_figures_are_copies_so_a_pane_relayout_cannot_change_the_stored_one() -> None:
    """Regression (9d.1): a Plotly pane writes browser relayout data into the figure it shows; that must never reach the cache."""
    import plotly.graph_objects as go

    figure_cache.clear()
    built = go.Figure(go.Scatter(x=[0, 1], y=[0, 1]))
    first = figure_cache.cached("copy-test", ("k",), lambda: built)
    first.update_layout(xaxis_range=[0.2, 0.4], height=999)  # what the pane does when the browser reports a zoom / resize
    second = figure_cache.cached("copy-test", ("k",), lambda: pytest.fail("must be served from the cache"))
    assert second is not first
    assert second.layout.height is None and second.layout.xaxis.range is None
    pair = figure_cache.cached("copy-pair", ("k",), lambda: (go.Figure(), [1, 2]))
    again = figure_cache.cached("copy-pair", ("k",), lambda: pytest.fail("cached"))
    assert pair[0] is not again[0] and again[1] == [1, 2]
    figure_cache.clear()
