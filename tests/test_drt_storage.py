"""Phase 9b.1 item 2: schema v8 (drt_results), migration v7 -> v8, cache round trip, Compact."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis import engine
from kabal.core.model import DatasetMetadata, EISSpectrum
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION

F = np.logspace(-1, 5, 61)


def _rc_points() -> pd.DataFrame:
    w = 2 * np.pi * F
    z = 12.0 + 40.0 / (1 + 1j * w * 0.002)
    return pd.DataFrame(
        {
            "point_index": range(len(F)),
            "freq_Hz": F,
            "z_re_Ohm": z.real,
            "minus_z_im_Ohm": -z.imag,
            "z_we_ce_re": z.real,
            "minus_z_we_ce_im": -z.imag,
        }
    )


def _make_project(tmp_path: Path) -> tuple[ProjectDatabase, CatalogManager, str]:
    db = ProjectDatabase.create_new(tmp_path / "drt.batdb")
    catalog = CatalogManager(db)
    catalog.create_dataset(DatasetMetadata(dataset_id="ds1", name="PEIS", technique="peis", instrument="biologic"))
    catalog.create_experiment(name="Cell", experiment_id="EXP-0001")
    catalog.link_dataset_to_experiment("EXP-0001", "ds1", sequence_order=1)
    spec = EISSpectrum(
        spectrum_id="ds1_0", dataset_id="ds1", spectrum_index=0, cycle=1, time_s=0.0,
        e_dc_V=3.0, i_dc_A=0.0, point_count=len(F), freq_min_Hz=float(F.min()), freq_max_Hz=float(F.max()),
    )  # fmt: skip
    catalog.save_eis_spectrum(spec, _rc_points())
    return db, catalog, "ds1_0"


def _run(catalog: CatalogManager, spectrum_id: str):
    f, z_re, z_im = engine.spectrum_arrays(catalog.get_eis_points(spectrum_id))
    return engine.run_drt(f, z_re, z_im, c0_mode="off", lambda_mode="manual", lam=1e-3)


def test_new_database_has_drt_results_with_primary_key(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "new.batdb")
    con = db.connection
    assert (
        int(con.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0])
        == CURRENT_SCHEMA_VERSION
    )
    cols = {r[0]: r[1] for r in con.execute("DESCRIBE drt_results").fetchall()}
    assert cols["tau_s"] == "FLOAT[]" and cols["gamma_Ohm"] == "FLOAT[]"
    for name in (
        "lambda_used", "lambda_criterion", "criterion_lambdas", "criterion_values", "r_inf_Ohm", "l0_H",
        "c0_F", "c0_mode", "c0_decision", "kk_threshold_pct", "excluded_count", "engine", "engine_version",
    ):  # fmt: skip
        assert name in cols
    pks = {
        r[0]: sorted(r[2])
        for r in con.execute(
            "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
        ).fetchall()
        if r[1] == "PRIMARY KEY"
    }
    assert pks["drt_results"] == ["method", "param_hash", "spectrum_id"]
    db.close()


def test_migration_v7_to_v8_backs_up_and_adds_table(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    db = ProjectDatabase.create_new(path)
    db.close()
    con = duckdb.connect(str(path))
    con.execute("DROP TABLE drt_results")
    con.execute("UPDATE app_meta SET value='7' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()

    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message
        backups = list(tmp_path.glob("old.v7_*.bak.batdb"))
        assert len(backups) == 1 and backups[0].stat().st_size > 0
        tables = {r[0] for r in db.connection.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        assert "drt_results" in tables
        assert (
            int(db.connection.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0])
            == CURRENT_SCHEMA_VERSION
        )
    finally:
        db.close()


def test_cache_roundtrip_and_miss(tmp_path: Path) -> None:
    db, catalog, sid = _make_project(tmp_path)
    try:
        res = _run(catalog, sid)
        h = engine.param_hash({"lam": 1e-3})
        assert catalog.get_drt_result(sid, "tr_rbf", h) is None
        catalog.save_drt_result(sid, h, res, params_json='{"lam":0.001}', kk_threshold_pct=1.0, excluded_count=3)
        got = catalog.get_drt_result(sid, "tr_rbf", h)
        assert got is not None
        np.testing.assert_allclose(got.tau, res.tau, rtol=1e-6)
        np.testing.assert_allclose(got.gamma, res.gamma, rtol=1e-5, atol=1e-6)
        np.testing.assert_allclose(got.gamma_div10, res.gamma_div10, rtol=1e-5, atol=1e-6)
        assert got.lam == pytest.approx(1e-3) and got.lambda_criterion == "manual"
        assert got.r_inf == pytest.approx(res.r_inf) and got.c0 is None and not got.c0_used
        assert got.engine == "native" and got.engine_version
        assert [p.label for p in got.peaks()] == [p.label for p in res.peaks()]
        prov = catalog.get_drt_provenance(sid, "tr_rbf", h)
        assert prov and prov["kk_threshold_pct"] == 1.0 and prov["excluded_count"] == 3
        # replace on same key keeps one row
        catalog.save_drt_result(sid, h, res, params_json="{}", kk_threshold_pct=2.0, excluded_count=0)
        assert db.connection.execute("SELECT count(*) FROM drt_results").fetchone()[0] == 1
        assert catalog.get_drt_result(sid, "tr_rbf", "other-hash") is None
    finally:
        db.close()


def test_criterion_curve_is_stored(tmp_path: Path) -> None:
    db, catalog, sid = _make_project(tmp_path)
    try:
        f, z_re, z_im = engine.spectrum_arrays(catalog.get_eis_points(sid))
        res = engine.run_drt(f, z_re, z_im, c0_mode="off", lambda_mode="gcv", sensitivity=False)
        catalog.save_drt_result(sid, "h", res, params_json="{}", kk_threshold_pct=None, excluded_count=0)
        got = catalog.get_drt_result(sid, "tr_rbf", "h")
        assert got is not None and len(got.lambda_grid) == 49 == len(got.criterion_values)
        np.testing.assert_allclose(got.lambda_grid, res.lambda_grid)
        assert got.lambda_found == res.lambda_found and got.criterion_direction == "min"
        assert got.gamma_div10 is None
    finally:
        db.close()


def test_compact_keeps_drt_results_and_constraints(tmp_path: Path) -> None:
    db, catalog, sid = _make_project(tmp_path)
    try:
        res = _run(catalog, sid)
        catalog.save_drt_result(sid, "h", res, params_json="{}", kk_threshold_pct=0.5, excluded_count=1)
        db.compact()
        pks = {
            r[0]: sorted(r[2])
            for r in db.connection.execute(
                "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
            ).fetchall()
            if r[1] == "PRIMARY KEY"
        }
        assert pks["drt_results"] == ["method", "param_hash", "spectrum_id"]
        got = catalog.get_drt_result(sid, "tr_rbf", "h")
        assert got is not None
        np.testing.assert_allclose(got.gamma, res.gamma, rtol=1e-5, atol=1e-6)
        assert catalog.get_drt_provenance(sid, "tr_rbf", "h")["excluded_count"] == 1
    finally:
        db.close()


def test_deleting_dataset_removes_cached_drt(tmp_path: Path) -> None:
    db, catalog, sid = _make_project(tmp_path)
    try:
        catalog.save_drt_result(sid, "h", _run(catalog, sid), params_json="{}", kk_threshold_pct=None, excluded_count=0)
        assert db.connection.execute("SELECT count(*) FROM drt_results").fetchone()[0] == 1
        catalog.delete_dataset("ds1", confirm=True)
        assert db.connection.execute("SELECT count(*) FROM drt_results").fetchone()[0] == 0
    finally:
        db.close()


def test_kk_threshold_preference_roundtrip(tmp_path: Path) -> None:
    db, catalog, _ = _make_project(tmp_path)
    try:
        assert catalog.get_kk_threshold_pct() == engine.DEFAULT_KK_THRESHOLD_PCT
        catalog.set_kk_threshold_pct(2.5)
        assert catalog.get_kk_threshold_pct() == 2.5
        with pytest.raises(ValueError):
            catalog.set_kk_threshold_pct(0.0)
        catalog.set_meta("eis_kk_threshold_pct", "garbage")
        assert catalog.get_kk_threshold_pct() == engine.DEFAULT_KK_THRESHOLD_PCT
    finally:
        db.close()
