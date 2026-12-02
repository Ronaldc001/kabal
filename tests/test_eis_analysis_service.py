"""Phase 9b.1: EIS analysis service (KK on read, exclusion, DRT cache, same lambda)."""

from __future__ import annotations

import statistics
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis import engine
from kabal.core.model import DatasetMetadata, EISSpectrum
from kabal.storage import eis_analysis
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.eis_analysis import DRTOptions, EISAnalysisService, KKOptions

F = np.logspace(-1, 5, 41)


def _points(tau: float, r: float, outlier_at: int | None = None) -> pd.DataFrame:
    w = 2 * np.pi * F
    z = 10.0 + r / (1 + 1j * w * tau)
    z_re = z.real.copy()
    if outlier_at is not None:
        z_re[outlier_at] *= 1.3
    return pd.DataFrame(
        {
            "point_index": range(len(F)),
            "freq_Hz": F,
            "z_re_Ohm": z_re,
            "minus_z_im_Ohm": -z.imag,
            "z_we_ce_re": z_re,
            "minus_z_we_ce_im": -z.imag,
        }
    )


@pytest.fixture()
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "svc.batdb")
    catalog = CatalogManager(db)
    catalog.create_dataset(DatasetMetadata(dataset_id="ds", name="PEIS", technique="peis", instrument="biologic"))
    for i, (tau, r, out) in enumerate([(0.002, 40.0, 12), (0.01, 60.0, None)]):
        spec = EISSpectrum(
            spectrum_id=f"ds_{i}", dataset_id="ds", spectrum_index=i, cycle=1, time_s=float(i),
            e_dc_V=3.0, i_dc_A=0.0, point_count=len(F), freq_min_Hz=float(F.min()), freq_max_Hz=float(F.max()),
        )  # fmt: skip
        catalog.save_eis_spectrum(spec, _points(tau, r, out))
    yield EISAnalysisService(catalog), catalog
    db.close()


def test_arrays_come_from_get_eis_points(project) -> None:
    svc, catalog = project
    f, z_re, z_im = svc.arrays("ds_0")
    ref = engine.spectrum_arrays(catalog.get_eis_points("ds_0"))
    for a, b in zip((f, z_re, z_im), ref, strict=True):
        np.testing.assert_array_equal(a, b)
        assert a.dtype == np.float64


def test_kk_flags_and_exclusion_for_plots(project) -> None:
    svc, _ = project
    opts = KKOptions(threshold_pct=1.0, c0_mode="off")
    flags = svc.flagged("ds_0", opts)
    assert flags[12] and 0 < flags.sum() < len(F)
    assert not svc.flagged("ds_1", opts).any()
    assert svc.kk("ds_0", opts) is svc.kk("ds_0", opts)  # memoised on read

    df, mask, _ = svc.points_for_plot("ds_0", opts)
    assert len(df) == len(F) and mask is not None and mask.sum() == flags.sum()
    # 2026-12-02: excluded points stay in the plot data, marked (hollow); "any" marks every flagged point
    any_opts = KKOptions(threshold_pct=1.0, c0_mode="off", exclude_flagged=True, exclude_mode="any")
    df_ex, mask_ex, _ = svc.points_for_plot("ds_0", any_opts)
    assert len(df_ex) == len(F) and np.array_equal(mask_ex, flags)
    # "ends" marks only the flagged runs at the two frequency ends: never the interior outlier at point 12
    _, mask_ends, _ = svc.points_for_plot("ds_0", KKOptions(threshold_pct=1.0, c0_mode="off", exclude_flagged=True))
    assert not mask_ends[12] and mask_ends.sum() <= flags.sum() and not (mask_ends & ~flags).any()


def test_exclusion_changes_drt_input(project) -> None:
    svc, _ = project
    keep = KKOptions(c0_mode="off")
    excl = KKOptions(c0_mode="off", exclude_flagged=True, exclude_mode="any")
    a, b = svc.drt_input("ds_0", keep), svc.drt_input("ds_0", excl)
    assert a.excluded_count == 0 and b.excluded_count > 0
    assert len(b.f) == a.n_total - b.excluded_count and a.digest != b.digest
    assert svc.drt_input("ds_1", excl).excluded_count == 0


def test_drt_cache_hit_and_cache_only_read(project, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, catalog = project
    kk = KKOptions(c0_mode="off")
    opts = DRTOptions(lambda_mode="manual", lam=1e-3)
    assert svc.drt(["ds_1"], kk, opts, compute=False) == {}  # nothing cached yet

    calls = []
    real = engine.run_drt
    monkeypatch.setattr(eis_analysis.engine, "run_drt", lambda *a, **k: calls.append(1) or real(*a, **k))
    first = svc.drt(["ds_1"], kk, opts)["ds_1"]
    assert len(calls) == 1 and first.result.lambda_criterion == "manual"
    again = svc.drt(["ds_1"], kk, opts)["ds_1"]
    assert len(calls) == 1  # cache hit, no recompute
    np.testing.assert_allclose(again.result.gamma, first.result.gamma, rtol=1e-5, atol=1e-6)
    assert set(svc.drt(["ds_1"], kk, opts, compute=False)) == {"ds_1"}
    assert catalog.con.execute("SELECT count(*) FROM drt_results").fetchone()[0] == 1

    # different lambda -> different key -> recompute
    svc.drt(["ds_1"], kk, DRTOptions(lambda_mode="manual", lam=1e-2))
    assert len(calls) == 2


def test_exclusion_gives_new_drt_key_and_provenance(project) -> None:
    svc, catalog = project
    opts = DRTOptions(lambda_mode="manual", lam=1e-3)
    a = svc.drt(["ds_0"], KKOptions(c0_mode="off"), opts)["ds_0"]
    b = svc.drt(["ds_0"], KKOptions(c0_mode="off", exclude_flagged=True, threshold_pct=1.0, exclude_mode="any"), opts)["ds_0"]
    assert a.excluded_count == 0 and a.kk_threshold_pct is None
    assert b.excluded_count > 0 and b.kk_threshold_pct == 1.0
    assert b.result.n_points == b.n_total - b.excluded_count
    assert catalog.con.execute("SELECT count(*) FROM drt_results").fetchone()[0] == 2
    rows = catalog.con.execute("SELECT excluded_count FROM drt_results ORDER BY excluded_count").fetchall()
    assert rows[0][0] == 0 and rows[1][0] == b.excluded_count


def test_same_lambda_is_median_of_optima(project) -> None:
    svc, _ = project
    kk = KKOptions(c0_mode="off")
    own = svc.drt(["ds_0", "ds_1"], kk, DRTOptions(same_lambda=False, n_lambdas=7))
    lams = [e.result.lam for e in own.values()]
    common = svc.drt(["ds_0", "ds_1"], kk, DRTOptions(same_lambda=True, n_lambdas=7))
    expected = statistics.median(lams)
    for entry in common.values():
        assert entry.result.lam == pytest.approx(expected)
        assert entry.result.lambda_criterion == "manual"
        assert entry.search is not None and len(entry.search.criterion_values) == 7
    # a single spectrum keeps its own optimum even with same_lambda on
    single = svc.drt(["ds_1"], kk, DRTOptions(same_lambda=True, n_lambdas=7))["ds_1"]
    assert single.result.lam == pytest.approx(own["ds_1"].result.lam)


def test_validation_errors(project) -> None:
    svc, _ = project
    with pytest.raises(ValueError):
        svc.drt(["ds_0"], KKOptions(), DRTOptions(lambda_mode="manual", lam=None))
    with pytest.raises(ValueError):
        svc.drt(["ds_0"], KKOptions(), DRTOptions(lambda_mode="bogus"))
