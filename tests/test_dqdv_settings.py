"""Phase 10 step 10.5b: the dQ/dV settings (ΔV, smoothing window, polynomial order): one constant, one value per project."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from kabal.core import plotspec as ps
from kabal.core.analysis import dqdv
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase


def _project(tmp_path: Path, name: str = "p.batdb") -> tuple[ProjectDatabase, CatalogManager]:
    db = ProjectDatabase.create_new(tmp_path / name)
    return db, CatalogManager(db)


# ------------------------------------------------------------------------------------------------------------ one constant


def test_one_constant_is_the_default_and_the_range_everywhere() -> None:
    assert dqdv.DEFAULT_DELTA_V_MV == 1.0 and dqdv.DELTA_V_RANGE_MV == (
        0.5,
        10.0,
    )  # PRD 9.2: default 1 mV, adjustable 0.5-10 mV
    for fn in (dqdv.compute_dqdv_half_cycle, dqdv.prepare_dqdv_series):
        defaults = {n: p.default for n, p in inspect.signature(fn).parameters.items()}
        assert defaults["delta_V_V"] == pytest.approx(dqdv.DEFAULT_DELTA_V_MV * 1e-3)
        assert (
            defaults["smoothing_window_mV"] == dqdv.DEFAULT_SMOOTHING_WINDOW_MV
            and defaults["savgol_order"] == dqdv.DEFAULT_SAVGOL_ORDER
        )
    fields = ps.ANALYSIS_FIELDS["dqdv"]
    assert fields["delta_v_mV"].default == dqdv.DEFAULT_DELTA_V_MV
    assert (fields["delta_v_mV"].lo, fields["delta_v_mV"].hi) == dqdv.DELTA_V_RANGE_MV
    assert (fields["savgol_order"].lo, fields["savgol_order"].hi) == dqdv.SAVGOL_ORDER_RANGE
    assert ps.default_analysis("dqdv")["delta_v_mV"] == dqdv.DEFAULT_DELTA_V_MV


@pytest.mark.parametrize("bad", [0.0, 0.4, 10.5, -1.0])
def test_the_spec_rejects_a_step_outside_the_range(bad: float) -> None:
    spec = ps.default_spec("dqdv", [ps.ExperimentRef("EXP-1", "A")])
    raw = ps.to_dict(spec)
    raw["analysis"]["delta_v_mV"] = bad
    result = ps.parse(raw)
    assert "analysis.delta_v_mV" in ps.bad_paths(result)


@pytest.mark.parametrize("good", [0.5, 1.0, 2.0, 10.0])
def test_the_spec_accepts_a_step_inside_the_range(good: float) -> None:
    spec = ps.default_spec("dqdv", [ps.ExperimentRef("EXP-1", "A")])
    raw = ps.to_dict(spec)
    raw["analysis"]["delta_v_mV"] = good
    result = ps.parse(raw)
    assert result.spec is not None and "analysis.delta_v_mV" not in ps.bad_paths(result)
    assert result.spec.analysis["delta_v_mV"] == good


# ------------------------------------------------------------------------------------------------------------ project setting


def test_the_setting_defaults_roundtrips_survives_reopen_and_compact(tmp_path: Path) -> None:
    db, catalog = _project(tmp_path)
    try:
        assert catalog.get_dqdv_settings() == (1.0, 10.0, 3)
        catalog.set_dqdv_settings(2.5, 15.0, 2)
        assert catalog.get_dqdv_settings() == (2.5, 15.0, 2)
    finally:
        db.close()
    db = ProjectDatabase.open(tmp_path / "p.batdb")
    try:
        catalog = CatalogManager(db)
        assert catalog.get_dqdv_settings() == (2.5, 15.0, 2)  # survives close / reopen
        db.compact()
        assert CatalogManager(db).get_dqdv_settings() == (2.5, 15.0, 2)  # and Compact
    finally:
        db.close()
    db = ProjectDatabase.open(tmp_path / "p.batdb")
    try:
        assert CatalogManager(db).get_dqdv_settings() == (2.5, 15.0, 2)
    finally:
        db.close()


def test_the_setting_is_per_project(tmp_path: Path) -> None:
    db1, c1 = _project(tmp_path, "one.batdb")
    db2, c2 = _project(tmp_path, "two.batdb")
    try:
        c1.set_dqdv_settings(4.0, 20.0, 4)
        assert c2.get_dqdv_settings() == (1.0, 10.0, 3)
    finally:
        db1.close()
        db2.close()


@pytest.mark.parametrize(
    ("delta", "window", "order"),
    [(0.4, 10.0, 3), (10.1, 10.0, 3), (1.0, 0.0, 3), (1.0, -5.0, 3), (1.0, 10.0, 0), (1.0, 10.0, 10)],
)
def test_the_setting_is_validated_and_a_refused_value_changes_nothing(
    tmp_path: Path, delta: float, window: float, order: int
) -> None:
    db, catalog = _project(tmp_path)
    try:
        catalog.set_dqdv_settings(2.0, 12.0, 2)
        with pytest.raises(ValueError):
            catalog.set_dqdv_settings(delta, window, order)
        assert catalog.get_dqdv_settings() == (2.0, 12.0, 2)
    finally:
        db.close()


def test_stored_garbage_falls_back_to_the_defaults(tmp_path: Path) -> None:
    db, catalog = _project(tmp_path)
    try:
        catalog.set_meta("dqdv_delta_v_mV", "garbage")
        catalog.set_meta("dqdv_smoothing_window_mV", "-3")
        catalog.set_meta("dqdv_savgol_order", "99")
        assert catalog.get_dqdv_settings() == (1.0, 10.0, 3)
        catalog.set_meta("dqdv_delta_v_mV", "50")
        assert catalog.get_dqdv_settings()[0] == 1.0
    finally:
        db.close()


# ------------------------------------------------------------------------------------------------------------ cache key


def test_the_experiment_dqdv_figure_and_its_cache_key_follow_step_window_and_order(tmp_path: Path) -> None:
    from kabal.ui import figure_cache
    from kabal.ui.experiment_view import ExperimentView
    from tests.evolution_fixtures import create_evolution_experiment

    figure_cache.clear()
    db, catalog = _project(tmp_path)
    try:
        create_evolution_experiment(catalog, "EXP-A", "Cell A")
        view = ExperimentView(catalog=catalog)
        view.set_active_experiment("EXP-A")

        def curve() -> tuple[int, str]:
            fig = view._dqdv_pane.object
            assert fig is not None and len(fig.data) > 0
            trace = max(fig.data, key=lambda t: len(t.x) if t.x is not None else 0)
            return len(trace.x), str(list(trace.y[:50]))

        n1, y1 = curve()
        view.delta_v_mv = 2.0
        view.refresh()
        n2, _ = curve()
        assert n2 < n1  # a coarser grid: fewer points (a stale figure from the cache would keep n1)
        view.delta_v_mv = 1.0
        view.smoothing_window_mv = 30.0
        view.refresh()
        _, y3 = curve()
        assert y3 != y1  # a wider window changes the smoothed values
        view.smoothing_window_mv = 10.0
        view.savgol_order = 2
        view.refresh()
        _, y4 = curve()
        assert y4 != y1 and y4 != y3
        view.savgol_order = 3
        hits = figure_cache.FIGURES.hits
        view.refresh()
        assert (
            curve() == (n1, y1) and figure_cache.FIGURES.hits > hits
        )  # back to the first values: the first figure, from the cache
    finally:
        db.close()
        figure_cache.clear()
