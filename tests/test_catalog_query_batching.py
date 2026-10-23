"""Phase 9d.1 step 7: spectra of one dataset share one dataset query; points are read once per service."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pandas as pd

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.eis_analysis import EISAnalysisService, KKOptions
from kabal.ui.eis_labels import absolute_spectrum_start_times, experiment_eis_labels
from tests.evolution_fixtures import create_evolution_experiment


def test_one_dataset_query_for_all_spectra_of_a_dataset_and_identical_times(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "q.batdb")
    try:
        catalog = CatalogManager(db)
        specs = create_evolution_experiment(catalog, "EXP-Q", "Cell Q")
        exp = catalog.get_experiment("EXP-Q")
        calls: list[str] = []
        real = catalog.get_dataset

        def counting(dataset_id: str):
            calls.append(dataset_id)
            return real(dataset_id)

        with patch.object(catalog, "get_dataset", counting):
            times = absolute_spectrum_start_times(catalog, exp, specs, exp["members"])
            labels = experiment_eis_labels(catalog, exp, specs)
        assert len({s.dataset_id for s in specs}) == 1 and calls.count(specs[0].dataset_id) <= 2  # was one per spectrum
        assert set(times) == {s.spectrum_id for s in specs} and len(labels) == len(specs)
    finally:
        db.close()


def test_points_are_read_once_per_service_and_invalidated(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "q2.batdb")
    try:
        catalog = CatalogManager(db)
        specs = create_evolution_experiment(catalog, "EXP-Q2", "Cell Q2")
        sid = specs[1].spectrum_id
        svc = EISAnalysisService(catalog)
        reads: list[str] = []
        real = catalog.get_eis_points

        def counting(spectrum_id: str):
            reads.append(spectrum_id)
            return real(spectrum_id)

        with patch.object(catalog, "get_eis_points", counting):
            a = svc.points(sid)
            svc.arrays(sid)
            svc.points_for_plot(sid, KKOptions())
            assert reads == [sid]
            a.iloc[0, 0] = -1  # a caller's copy never reaches the cache
            pd.testing.assert_frame_equal(svc.points(sid), real(sid))
            svc.invalidate(sid)
            svc.points(sid)
            assert reads == [sid, sid]
    finally:
        db.close()
