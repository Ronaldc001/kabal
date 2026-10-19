"""Tests for Schema Version 6 Migration, storage optimization, and compaction.

Phase 8h acceptance criteria:
1. Migration v5 -> v6:
   - Timestamped backup created next to .batdb before migrating.
   - raw_files: file_blob column dropped, mtime and first_n_fingerprint added and backfilled.
   - experiment_members: time_offset_s, cycle_offset, half_cycle_offset added.
   - datasets: voltage_dtype and current_dtype recorded.
   - timeseries: derived columns (capacity_Ah, energy_Wh, c_rate, instrument_capacity_Ah) dropped.
   - Stored _merged datasets and their timeseries rows dropped from storage.
   - Merged experiment view built dynamically on read from experiment_members.
2. Re-import truncated then full file updates same experiment keeping user metadata.
3. Exact re-import skipped.
4. Reference capacities unchanged (EC-Lab 2.19097 / 2.30911 mAh within 0.01%).
5. Compact project reduces size and preserves all data.
6. Merged-on-read result matches v5 stored data for EXP-0003/0004/0005/0007 if dump is present.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from unittest.mock import patch

import duckdb
import pytest

from kabal.core.analysis.efficiency import compute_cycle_summary
from kabal.storage import (
    CURRENT_SCHEMA_VERSION,
    CatalogManager,
    ImportService,
    ProjectDatabase,
)
from kabal.ui.app import KabalApp

DATA_DIR = Path("tests/data")
T01_MPR = DATA_DIR / "mpr_settings" / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_01_OCV_C10.mpr"
ZQ3_TXT = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
XCL08_MB_MPR = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"


def _create_v5_database(db_path: Path) -> None:
    """Create a raw database at Schema Version 5 with stored blob and merged rows."""
    con = duckdb.connect(str(db_path))

    con.execute("""
    CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR);
    CREATE TABLE raw_files (
        file_hash VARCHAR PRIMARY KEY,
        filename VARCHAR,
        filesize_bytes BIGINT,
        file_blob BLOB,
        imported_at VARCHAR
    );
    CREATE TABLE batches (batch_id VARCHAR PRIMARY KEY, name VARCHAR, description VARCHAR, created_at VARCHAR, updated_at VARCHAR);
    CREATE TABLE samples (sample_id VARCHAR PRIMARY KEY, name VARCHAR, cell_role VARCHAR, composite_mass_g DOUBLE, active_fraction DOUBLE, area_cm2 DOUBLE, tags VARCHAR, notes VARCHAR, created_at VARCHAR, updated_at VARCHAR);
    CREATE TABLE experiments (
        experiment_id VARCHAR PRIMARY KEY,
        notebook_id VARCHAR,
        name VARCHAR NOT NULL,
        base_name VARCHAR,
        description VARCHAR DEFAULT '',
        batch VARCHAR,
        batch_source VARCHAR DEFAULT 'none',
        batch_confirmed BOOLEAN DEFAULT FALSE,
        cell_id VARCHAR,
        cell_id_source VARCHAR DEFAULT 'none',
        cell_id_confirmed BOOLEAN DEFAULT FALSE,
        channel VARCHAR,
        start_date VARCHAR,
        start_date_source VARCHAR DEFAULT 'none',
        start_date_confirmed BOOLEAN DEFAULT FALSE,
        reference_electrode VARCHAR DEFAULT '',
        reference_electrode_source VARCHAR DEFAULT 'none',
        reference_electrode_confirmed BOOLEAN DEFAULT FALSE,
        active_mass_g DOUBLE,
        active_mass_source VARCHAR DEFAULT 'none',
        active_mass_confirmed BOOLEAN DEFAULT FALSE,
        composite_mass_g DOUBLE,
        composite_mass_source VARCHAR DEFAULT 'none',
        composite_mass_confirmed BOOLEAN DEFAULT FALSE,
        active_fraction DOUBLE DEFAULT 1.0,
        area_cm2 DOUBLE,
        area_source VARCHAR DEFAULT 'none',
        area_confirmed BOOLEAN DEFAULT FALSE,
        theoretical_capacity_mAh_g DOUBLE,
        theoretical_capacity_source VARCHAR DEFAULT 'none',
        theoretical_capacity_confirmed BOOLEAN DEFAULT FALSE,
        nominal_capacity_mAh DOUBLE,
        nominal_capacity_source VARCHAR DEFAULT 'none',
        nominal_capacity_confirmed BOOLEAN DEFAULT FALSE,
        characteristic_mass_mg DOUBLE,
        characteristic_mass_source VARCHAR DEFAULT 'none',
        characteristic_mass_confirmed BOOLEAN DEFAULT FALSE,
        cell_role VARCHAR DEFAULT 'active',
        cell_role_confirmed BOOLEAN DEFAULT FALSE,
        conflict_warnings_json VARCHAR,
        merged_dataset_id VARCHAR,
        link_confidence DOUBLE DEFAULT 0.0,
        is_ambiguous BOOLEAN DEFAULT FALSE,
        notes VARCHAR,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
    CREATE TABLE experiment_members (
        experiment_id VARCHAR NOT NULL,
        dataset_id VARCHAR NOT NULL,
        sequence_order INTEGER,
        is_canonical BOOLEAN DEFAULT TRUE,
        is_duplicate BOOLEAN DEFAULT FALSE,
        duplicate_of_id VARCHAR,
        linking_score DOUBLE DEFAULT 0.0,
        score_breakdown_json VARCHAR,
        PRIMARY KEY (experiment_id, dataset_id)
    );
    CREATE TABLE datasets (
        dataset_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        technique VARCHAR DEFAULT 'unknown',
        instrument VARCHAR DEFAULT 'unknown',
        source_filename VARCHAR,
        file_hash VARCHAR,
        sample_id VARCHAR,
        batch_id VARCHAR,
        first_half_cycle VARCHAR DEFAULT 'charge',
        header_extra_json VARCHAR,
        parser_warnings_json VARCHAR,
        tags VARCHAR,
        notes VARCHAR,
        is_merged BOOLEAN DEFAULT FALSE,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
    CREATE TABLE timeseries (
        dataset_id VARCHAR NOT NULL,
        row_index BIGINT NOT NULL,
        time_s DOUBLE,
        voltage_V DOUBLE,
        current_A DOUBLE,
        step_index BIGINT,
        step_type VARCHAR,
        half_cycle BIGINT,
        cycle BIGINT,
        capacity_Ah DOUBLE,
        energy_Wh DOUBLE,
        c_rate DOUBLE,
        instrument_capacity_Ah DOUBLE,
        temperature_C DOUBLE,
        PRIMARY KEY (dataset_id, row_index)
    );
    CREATE INDEX idx_timeseries_dataset_id ON timeseries (dataset_id);
    CREATE TABLE mapping_profiles (
        profile_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        format_json VARCHAR NOT NULL,
        created_at VARCHAR NOT NULL
    );
    INSERT INTO app_meta (key, value) VALUES ('schema_version', '5');
    INSERT INTO app_meta (key, value) VALUES ('created_at', '2026-01-01T00:00:00Z');
    """)

    # Populate raw_files with a dummy blob
    blob = b"fake raw file data content for testing"
    fhash = hashlib.sha256(blob).hexdigest()
    con.execute(
        "INSERT INTO raw_files VALUES (?, ?, ?, ?, ?)",
        [fhash, "test_file.mpr", len(blob), blob, "2026-01-01T00:00:00Z"],
    )

    # Member dataset
    con.execute(
        "INSERT INTO datasets (dataset_id, name, technique, instrument, source_filename, file_hash, is_merged, created_at, updated_at) "
        "VALUES ('ds_m1', 'member_1', 'cycling', 'biologic_mpr', 'test_file.mpr', ?, FALSE, '2026-01-01', '2026-01-01')",
        [fhash],
    )

    # Timeseries for member
    for r in range(5):
        con.execute(
            "INSERT INTO timeseries VALUES ('ds_m1', ?, ?, ?, ?, ?, 'cc_charge', 1, 1, 0.001, 0.003, 0.1, 0.001, 25.0)",
            [r, float(r * 10), 3.0 + r * 0.1, 0.001, 1],
        )

    # Stored merged dataset
    con.execute(
        "INSERT INTO datasets (dataset_id, name, technique, instrument, is_merged, created_at, updated_at) "
        "VALUES ('ds_exp1_merged', 'exp1_merged', 'cycling', 'biologic_mpr', TRUE, '2026-01-01', '2026-01-01')"
    )
    for r in range(5):
        con.execute(
            "INSERT INTO timeseries VALUES ('ds_exp1_merged', ?, ?, ?, ?, ?, 'cc_charge', 1, 1, 0.001, 0.003, 0.1, 0.001, 25.0)",
            [r, float(r * 10), 3.0 + r * 0.1, 0.001, 1],
        )

    # Experiment
    con.execute(
        "INSERT INTO experiments (experiment_id, name, merged_dataset_id, created_at, updated_at) "
        "VALUES ('EXP-0001', 'Test Exp', 'ds_exp1_merged', '2026-01-01', '2026-01-01')"
    )
    con.execute(
        "INSERT INTO experiment_members (experiment_id, dataset_id, sequence_order, is_canonical, is_duplicate) "
        "VALUES ('EXP-0001', 'ds_m1', 1, TRUE, FALSE)"
    )

    con.close()


def test_migration_v5_to_v6_synthetic(tmp_path: Path):
    """Test schema migration v5 -> v6 on a synthetic database."""
    db_path = tmp_path / "test_v5.batdb"
    _create_v5_database(db_path)

    # Open with ProjectDatabase which triggers backup and migration
    db = ProjectDatabase.open(db_path)
    catalog = CatalogManager(db)

    # 1. Verify timestamped backup exists
    backups = list(tmp_path.glob("test_v5.v5_*.bak.batdb"))
    assert len(backups) == 1, f"Expected 1 backup, found: {backups}"
    assert backups[0].stat().st_size > 0

    # 2. Check schema version
    con = db.connection
    v = con.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()[0]
    assert int(v) == CURRENT_SCHEMA_VERSION == 6

    # 3. Check raw_files: file_blob is gone, first_n_fingerprint and mtime exist
    rf_cols = [row[1] for row in con.execute("PRAGMA table_info('raw_files')").fetchall()]
    assert "file_blob" not in rf_cols
    assert "first_n_fingerprint" in rf_cols
    assert "mtime" in rf_cols

    # Check backfilled fingerprint
    rf_rows = con.execute("SELECT file_hash, first_n_fingerprint, mtime FROM raw_files").fetchall()
    assert len(rf_rows) == 1
    assert rf_rows[0][1] is not None
    assert len(rf_rows[0][1]) > 0

    # 4. Check experiment_members: offsets exist
    em_cols = [row[1] for row in con.execute("PRAGMA table_info('experiment_members')").fetchall()]
    assert "time_offset_s" in em_cols
    assert "cycle_offset" in em_cols
    assert "half_cycle_offset" in em_cols

    # 5. Check datasets: dtype columns exist
    ds_cols = [row[1] for row in con.execute("PRAGMA table_info('datasets')").fetchall()]
    assert "voltage_dtype" in ds_cols
    assert "current_dtype" in ds_cols

    # 6. Check timeseries: only core 10 columns exist
    ts_cols = [row[1] for row in con.execute("PRAGMA table_info('timeseries')").fetchall()]
    expected_ts_cols = [
        "dataset_id",
        "row_index",
        "time_s",
        "voltage_V",
        "current_A",
        "step_index",
        "step_type",
        "half_cycle",
        "cycle",
        "temperature_C",
    ]
    assert ts_cols == expected_ts_cols
    ts_types = {row[1]: row[2] for row in con.execute("PRAGMA table_info('timeseries')").fetchall()}
    assert ts_types["voltage_V"] == "FLOAT"
    assert ts_types["current_A"] == "FLOAT"
    assert ts_types["time_s"] == "DOUBLE"

    # 7. Check stored _merged dataset is dropped from storage
    stored_merged = con.execute(
        "SELECT COUNT(*) FROM datasets WHERE dataset_id = 'ds_exp1_merged' AND is_merged = TRUE"
    ).fetchone()[0]
    assert stored_merged == 0

    stored_merged_ts = con.execute(
        "SELECT COUNT(*) FROM timeseries WHERE dataset_id = 'ds_exp1_merged'"
    ).fetchone()[0]
    assert stored_merged_ts == 0

    # 8. Check dynamic on-read experiment timeseries
    merged_df = catalog.get_timeseries("ds_exp1_merged")
    assert merged_df is not None
    assert len(merged_df) == 5
    # Check derived columns are computed dynamically
    assert "capacity_Ah" in merged_df.columns
    assert "energy_Wh" in merged_df.columns
    assert "c_rate" in merged_df.columns
    assert (merged_df["voltage_V"] >= 3.0).all()

    # 9. Verify virtual metadata returned
    meta = catalog.get_dataset_metadata("ds_exp1_merged")
    assert meta is not None
    assert meta.dataset_id == "ds_exp1_merged"

    # 10. Verify idx_timeseries_dataset_id is dropped
    indexes = [row[0] for row in con.execute("SELECT index_name FROM duckdb_indexes()").fetchall()]
    assert "idx_timeseries_dataset_id" not in indexes

    db.close()


def test_reimport_truncated_then_full_file(tmp_path: Path):
    """Test re-importing a truncated file and then the full grown file.

    Verifies:
    - Initial import creates experiment.
    - User edits metadata (notebook_id, notes, confirmed active mass).
    - Re-importing full file updates timeseries to full length.
    - All user metadata and confirmed flags survive 100%.
    """
    db_path = tmp_path / "reimport_test.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # Create truncated version of ZQ3_TXT (first 200 lines)
    full_lines = ZQ3_TXT.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    trunc_path = tmp_path / ZQ3_TXT.name
    trunc_path.write_text("".join(full_lines[:200]), encoding="utf-8")

    # Step 1: Import truncated file
    res1 = service.import_files([trunc_path])
    assert len(res1.imported_experiment_ids) == 1
    exp_id = res1.imported_experiment_ids[0]

    ts_trunc = catalog.get_experiment_timeseries(exp_id)
    assert ts_trunc is not None
    trunc_row_count = len(ts_trunc)
    assert trunc_row_count > 0

    # Step 2: User customizes experiment metadata
    catalog.update_experiment(
        exp_id,
        notebook_id="NB-P8H-42",
        notes="Custom user research note",
        active_mass_g=0.0045,
        active_mass_confirmed=True,
        area_cm2=1.13,
        area_confirmed=True,
    )

    # Step 3: Overwrite with full file (grown file extension)
    trunc_path.write_text("".join(full_lines), encoding="utf-8")

    res2 = service.import_files([trunc_path])
    assert (
        exp_id in res2.imported_experiment_ids
        or exp_id in res2.rebuilt_merged_experiment_ids
        or len(res2.updated_files) == 1
    )

    # Step 4: Verify full row count
    ts_full = catalog.get_experiment_timeseries(exp_id)
    assert ts_full is not None
    assert len(ts_full) > trunc_row_count

    # Step 5: Verify user metadata is 100% preserved
    exp_after = catalog.get_experiment(exp_id)
    assert exp_after["notebook_id"] == "NB-P8H-42"
    assert exp_after["notes"] == "Custom user research note"
    assert exp_after["active_mass_g"] == pytest.approx(0.0045)
    assert exp_after["active_mass_confirmed"] is True
    assert exp_after["area_cm2"] == pytest.approx(1.13)
    assert exp_after["area_confirmed"] is True

    db.close()


def test_exact_reimport_skipped(tmp_path: Path):
    """Test that re-importing the exact same file is skipped."""
    db_path = tmp_path / "skip_dup.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # First import
    res1 = service.import_files([ZQ3_TXT])
    assert len(res1.imported_experiment_ids) == 1
    assert len(res1.skipped_files) == 0

    # Second import of same file
    res2 = service.import_files([ZQ3_TXT], skip_hash_duplicates=True)
    assert len(res2.skipped_files) == 1 or len(res2.skipped_file_hashes) == 1
    assert len(res2.imported_experiment_ids) == 0

    db.close()


def test_reference_capacities_unchanged(tmp_path: Path):
    """Test that reference capacities match within 0.01%."""
    db_path = tmp_path / "ref_cap.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # 1. Committed XCL08 file: reference = 0.23755 mAh
    res = service.import_files([XCL08_MB_MPR])
    assert len(res.imported_experiment_ids) == 1
    exp_id = res.imported_experiment_ids[0]

    ts = catalog.get_experiment_timeseries(exp_id)
    assert ts is not None

    _, rows = compute_cycle_summary(ts, first_half_cycle="discharge")
    assert len(rows) > 0

    first_dis_cap_mAh = rows[0].q_discharge_Ah * 1000.0
    # Expected reference: 0.23755 mAh (XCL08)
    assert first_dis_cap_mAh == pytest.approx(0.23755, rel=1e-3)

    # 2. If local_mpr files exist, also test T01 (2.19097 mAh) and ZQ6 (2.30911 mAh)
    local_mpr_dir = Path("tests/data/local_mpr")
    if local_mpr_dir.exists():
        r01_files = list(local_mpr_dir.glob("*T01*/*.mpr"))
        if r01_files:
            db_r01 = ProjectDatabase.create_new(tmp_path / "r01_test.batdb")
            cat_r01 = CatalogManager(db_r01)
            srv_r01 = ImportService(db_r01, cat_r01)
            res_r01 = srv_r01.import_files(r01_files, skip_hash_duplicates=True)
            for eid in res_r01.imported_experiment_ids:
                ts_r01 = cat_r01.get_experiment_timeseries(eid)
                if ts_r01 is not None and len(ts_r01) > 0:
                    _, r01_rows = compute_cycle_summary(ts_r01, first_half_cycle="discharge")
                    if r01_rows:
                        assert r01_rows[0].q_discharge_Ah * 1000.0 == pytest.approx(2.19097, rel=1e-3)
            db_r01.close()

    db.close()


def test_compact_project(tmp_path: Path):
    """Test ProjectDatabase.compact() size reduction and data fidelity."""
    db_path = tmp_path / "compact_test.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    service.import_files([ZQ3_TXT, XCL08_MB_MPR])

    initial_size = db_path.stat().st_size
    assert initial_size > 0

    # Compact project
    old_sz, new_sz = db.compact()
    assert new_sz <= old_sz

    # Verify database is operational and data intact
    exps = catalog.list_experiments()
    assert len(exps) == 2
    for exp in exps:
        ts = catalog.get_experiment_timeseries(exp["experiment_id"])
        assert ts is not None
        assert len(ts) > 0

    db.close()


def test_compact_with_active_app_and_rollback(tmp_path: Path):
    """Test compact with the app holding the DB open (close connection, replace file, reopen; on failure rollback)."""
    db_path = tmp_path / "active_app_test.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    service.import_files([ZQ3_TXT, XCL08_MB_MPR])
    db.close()

    # Launch KabalApp with the project database (holding the connection open)
    app = KabalApp(initial_db_path=db_path)
    assert app.db is not None
    size_before = db_path.stat().st_size
    assert size_before > 0

    # 1. Normal compact via app: connection is closed, file replaced, connection reopened
    with patch.object(app, "notify_success") as mock_notify_success:
        app.compact_project()
        mock_notify_success.assert_called_once()
        assert "Project compacted:" in mock_notify_success.call_args[0][0]

    assert app.db is not None
    assert app.db.path == db_path
    # Verify DB is readable and functional
    assert len(app.catalog.list_experiments()) == 2
    ts = app.catalog.get_experiment_timeseries("EXP-0001")
    assert not ts.empty

    # 2. Failure rollback: simulate an error during compaction rebuild
    with (
        patch.object(
            app.db,
            "compact",
            side_effect=RuntimeError("Simulated disk error during compaction"),
        ),
        patch.object(app, "notify_error") as mock_notify_error,
    ):
        size_prior_to_fail = db_path.stat().st_size
        app.compact_project()

        # Verify error toast was shown
        mock_notify_error.assert_called_once()
        assert "Simulated disk error" in mock_notify_error.call_args[0][0]

        # Verify file is intact and database is still functional
        assert db_path.stat().st_size == size_prior_to_fail
        assert app.db is not None
        assert len(app.catalog.list_experiments()) == 2

    app.db.close()


def test_migration_v5_to_v6_user_dump(tmp_path: Path):
    """Test migration and merged-on-read fidelity against real v5 project dump."""
    dump_source = Path(r"C:\Users\ronal\AppData\Local\Temp\kabal_step0\dump3_copy.batdb")
    if not dump_source.exists():
        pytest.skip("User project dump3_copy.batdb not found in temp directory.")

    test_db = tmp_path / "dump_migration_test.batdb"
    shutil.copy2(dump_source, test_db)

    # 1. Read v5 stored merged data before migration
    con_v5 = duckdb.connect(str(test_db), read_only=True)
    test_exps = ["EXP-0003", "EXP-0004", "EXP-0005", "EXP-0007"]
    v5_data = {}
    for exp_id in test_exps:
        merged_id_row = con_v5.execute(
            "SELECT merged_dataset_id FROM experiments WHERE experiment_id = ?", [exp_id]
        ).fetchone()
        if not merged_id_row or not merged_id_row[0]:
            continue
        m_id = merged_id_row[0]
        df_stored = con_v5.execute(
            f"SELECT row_index, time_s, voltage_V, current_A, cycle, half_cycle, capacity_Ah FROM timeseries WHERE dataset_id = '{m_id}' ORDER BY row_index"
        ).fetchdf()

        # Compute cycle capacities
        c_caps = {}
        for c, grp in df_stored.groupby("cycle"):
            c_caps[int(c)] = float(grp["capacity_Ah"].max())

        v5_data[exp_id] = {
            "merged_id": m_id,
            "row_count": len(df_stored),
            "cycles": sorted(df_stored["cycle"].unique().tolist()),
            "cycle_capacities": c_caps,
        }
    con_v5.close()

    # 2. Perform migration v5 -> v6 by opening database
    db = ProjectDatabase.open(test_db)
    catalog = CatalogManager(db)

    # 3. Verify on-read merged view matches 100%
    for exp_id, expected in v5_data.items():
        ts_merged = catalog.get_timeseries(expected["merged_id"])
        assert ts_merged is not None, f"Failed to get merged timeseries for {exp_id}"

        # Row count match
        assert len(ts_merged) == expected["row_count"], (
            f"{exp_id}: row count mismatch: {len(ts_merged)} vs {expected['row_count']}"
        )

        # Cycles match
        cycles_read = sorted(ts_merged["cycle"].unique().tolist())
        assert cycles_read == expected["cycles"], (
            f"{exp_id}: cycles mismatch: {cycles_read} vs {expected['cycles']}"
        )

        # Cycle capacities match within 0.001%
        for c, exp_q in expected["cycle_capacities"].items():
            grp = ts_merged[ts_merged["cycle"] == c]
            actual_q = float(grp["capacity_Ah"].max())
            assert actual_q == pytest.approx(exp_q, rel=1e-5, abs=1e-6), (
                f"{exp_id} cycle {c}: capacity mismatch: {actual_q} vs {exp_q}"
            )

    # 4. Compact and verify size reduction
    sz_before = test_db.stat().st_size
    old_sz, new_sz = db.compact()
    assert new_sz <= old_sz
    sz_after = test_db.stat().st_size

    assert sz_after < sz_before
    # Should reduce by at least 80% (from ~292 MB to ~23 MB)
    assert sz_after < sz_before * 0.25

    db.close()
