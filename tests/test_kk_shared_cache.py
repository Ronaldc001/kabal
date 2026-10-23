"""Phase 9d.1 step 6: Lin-KK is fitted once per (exact spectrum data, parameters), across services."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import numpy as np

from kabal.core.analysis import engine
from kabal.storage import eis_analysis
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.eis_analysis import _KK_SHARED, EISAnalysisService, KKOptions
from tests.evolution_fixtures import create_evolution_experiment


def test_two_services_fit_equal_data_once_and_parameters_are_part_of_the_key(tmp_path: Path) -> None:
    _KK_SHARED.clear()
    db = ProjectDatabase.create_new(tmp_path / "kk.batdb")
    try:
        catalog = CatalogManager(db)
        specs = create_evolution_experiment(catalog, "EXP-KK", "Cell KK")
        sid = specs[1].spectrum_id
        calls: list[int] = []
        real = engine.run_kk

        def counting(*a, **k):
            calls.append(1)
            return real(*a, **k)

        with patch.object(eis_analysis.engine, "run_kk", counting):
            first = EISAnalysisService(catalog).kk(sid, KKOptions())
            second = EISAnalysisService(catalog).kk(sid, KKOptions())  # another service (e.g. the Compare view's)
            assert len(calls) == 1 and second is first
            other = EISAnalysisService(catalog).kk(sid, KKOptions(fit_type="real"))  # other fit parameters: its own fit
            assert len(calls) == 2 and other is not first
            n_after_other = len(calls)
            third = EISAnalysisService(catalog).kk(specs[2].spectrum_id, KKOptions())  # another spectrum: its own fit
            assert len(calls) == n_after_other + 1 and third is not first
        np.testing.assert_array_equal(first.res_re_pct, real(*EISAnalysisService(catalog).arrays(sid)).res_re_pct)
    finally:
        db.close()


def test_changed_data_gets_a_new_fit(tmp_path: Path) -> None:
    _KK_SHARED.clear()
    db = ProjectDatabase.create_new(tmp_path / "kk2.batdb")
    try:
        catalog = CatalogManager(db)
        specs = create_evolution_experiment(catalog, "EXP-KK2", "Cell KK2")
        sid = specs[1].spectrum_id
        svc = EISAnalysisService(catalog)
        a = svc.kk(sid, KKOptions())
        catalog.con.execute("UPDATE eis_points SET z_re_Ohm = z_re_Ohm * 1.01 WHERE spectrum_id = ?", [sid])
        svc.invalidate(sid)
        b = EISAnalysisService(catalog).kk(sid, KKOptions())
        assert b is not a and not np.array_equal(a.res_re_pct, b.res_re_pct)
    finally:
        db.close()
