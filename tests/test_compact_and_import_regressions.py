"""Regression tests for Phase 8h fixes:
BUG 1 (Compact): Table constraints dropped by CTAS and repaired on open.
BUG 2 (Import): TransactionContext Error on CHECKPOINT with concurrent workers and per-file rollback.
"""

from __future__ import annotations

import concurrent.futures
from pathlib import Path
from unittest.mock import patch

import duckdb

from kabal.core.model import DatasetMetadata
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import CANONICAL_PRIMARY_KEYS, ProjectDatabase
from kabal.storage.service import ImportService

DATA_DIR = Path("tests/data")
ZQ3_TXT = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
XCL08_MB_MPR = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
MPR_SETTINGS_DIR = DATA_DIR / "mpr_settings"
LOCAL_MPR_DIR = DATA_DIR / "local_mpr"


def test_constraints_after_compact_equal_fresh_v6_project(tmp_path: Path):
    """Verify that constraints after compact() equal a fresh v6 project."""
    # 1. Fresh v6 project
    fresh_path = tmp_path / "fresh_v6.batdb"
    db_fresh = ProjectDatabase.create_new(fresh_path)
    con_fresh = db_fresh.connection
    fresh_constraints = con_fresh.execute(
        "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
    ).fetchall()
    db_fresh.close()

    # 2. Compacted project with real data
    compact_path = tmp_path / "compacted_v6.batdb"
    db_compact = ProjectDatabase.create_new(compact_path)
    service = ImportService(db_compact)
    service.import_files([ZQ3_TXT, XCL08_MB_MPR])

    # Perform compact
    _old_sz, new_sz = db_compact.compact()
    assert new_sz > 0

    con_compact = db_compact.connection
    compact_constraints = con_compact.execute(
        "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
    ).fetchall()
    db_compact.close()

    # Compare constraints table-by-table for all canonical tables
    fresh_pks = {
        (r[0], r[1], tuple(sorted(r[2])))
        for r in fresh_constraints
        if r[1] == "PRIMARY KEY"
    }
    compact_pks = {
        (r[0], r[1], tuple(sorted(r[2])))
        for r in compact_constraints
        if r[1] == "PRIMARY KEY"
    }

    assert compact_pks == fresh_pks, f"Primary key mismatch:\nCompact: {compact_pks}\nFresh: {fresh_pks}"

    for tbl, expected_cols in CANONICAL_PRIMARY_KEYS.items():
        assert (tbl, "PRIMARY KEY", tuple(sorted(expected_cols))) in compact_pks


def test_every_insert_on_conflict_path_works_after_compact(tmp_path: Path):
    """Verify that all INSERT ... ON CONFLICT (INSERT OR REPLACE) paths succeed after compact()."""
    db_path = tmp_path / "on_conflict_test.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    service.import_files([ZQ3_TXT, XCL08_MB_MPR])
    db.compact()

    catalog = CatalogManager(db)

    # Path 1: app_meta via set_meta
    db.set_meta("custom_key", "custom_val")
    assert db.get_meta("custom_key") == "custom_val"

    # Path 2: app_meta next_experiment_seq via get_next_experiment_id
    next_eid = catalog.get_next_experiment_id()
    assert next_eid.startswith("EXP-")

    # Path 3: experiments and experiment_members
    exps = catalog.list_experiments()
    assert len(exps) >= 1
    eid = exps[0]["experiment_id"]

    # Path 4: datasets via create_dataset
    meta = DatasetMetadata(
        dataset_id="test_ds_conflict",
        name="test_name",
        source_filename="test.mpr",
    )
    catalog.create_dataset(meta)

    # Path 5: experiment_members via link_dataset_to_experiment
    catalog.link_dataset_to_experiment(eid, "test_ds_conflict", sequence_order=42)
    members = catalog.get_experiment_members(eid)
    assert any(m["dataset_id"] == "test_ds_conflict" for m in members)

    # Path 6: datasets via update_dataset_metadata
    catalog.update_dataset_metadata("test_ds_conflict", notes="updated notes")
    ds = catalog.get_dataset("test_ds_conflict")
    assert ds is not None
    assert ds["notes"] == "updated notes"

    # Path 7: raw_files via direct INSERT OR REPLACE
    db.connection.execute(
        """
        INSERT OR REPLACE INTO raw_files (
            file_hash, filename, filesize_bytes, mtime, first_n_fingerprint, imported_at
        ) VALUES ('fakehash123', 'fake.mpr', 100, 12345.0, 'fp', '2026-01-01T00:00:00Z')
        """
    )
    rf = db.connection.execute("SELECT filename FROM raw_files WHERE file_hash = 'fakehash123'").fetchone()
    assert rf is not None and rf[0] == "fake.mpr"

    db.close()


def test_repair_old_compacted_fixture_and_duplicates_handling(tmp_path: Path):
    """Verify constraint repair on open: backs up, rebuilds, and toasts; skips if duplicates exist."""
    # Part A: Clean database stripped of constraints (simulating old buggy compact)
    db_path = tmp_path / "stripped_project.batdb"
    db_init = ProjectDatabase.create_new(db_path)
    catalog_init = CatalogManager(db_init)
    catalog_init.create_experiment(experiment_id="EXP-0001", name="Exp 1")
    db_init.close()

    # Strip constraints via CTAS (reproducing old buggy compact behavior)
    con = duckdb.connect(str(db_path))
    tables = [r[0] for r in con.execute("SHOW TABLES").fetchall()]
    for tbl in tables:
        con.execute(f"CREATE TABLE {tbl}_old AS SELECT * FROM {tbl};")
        con.execute(f"DROP TABLE {tbl};")
        con.execute(f"ALTER TABLE {tbl}_old RENAME TO {tbl};")
    con.execute("CHECKPOINT;")
    con.close()

    # Verify constraints are initially 0
    con_check = duckdb.connect(str(db_path), read_only=True)
    c_count = len(con_check.execute("SELECT * FROM duckdb_constraints()").fetchall())
    assert c_count == 0
    con_check.close()

    # Open with ProjectDatabase -> auto-repair triggered
    db = ProjectDatabase.open(db_path)
    assert db.repair_message is not None
    assert "Project repaired: constraints restored" in db.repair_message

    # Verify backup exists
    backups = list(tmp_path.glob("stripped_project.repair_*.bak.batdb"))
    assert len(backups) == 1
    assert backups[0].stat().st_size > 0

    # Verify constraints are restored
    c_restored = db.connection.execute(
        "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
    ).fetchall()
    restored_pks = {
        (r[0], r[1], tuple(sorted(r[2])))
        for r in c_restored
        if r[1] == "PRIMARY KEY"
    }
    for tbl, expected_cols in CANONICAL_PRIMARY_KEYS.items():
        assert (tbl, "PRIMARY KEY", tuple(sorted(expected_cols))) in restored_pks
    db.close()

    # Part B: Database with duplicate keys -> repair MUST be skipped
    dup_path = tmp_path / "duplicate_project.batdb"
    db_dup_init = ProjectDatabase.create_new(dup_path)
    db_dup_init.close()

    con_dup = duckdb.connect(str(dup_path))
    tables_dup = [r[0] for r in con_dup.execute("SHOW TABLES").fetchall()]
    for tbl in tables_dup:
        con_dup.execute(f"CREATE TABLE {tbl}_old AS SELECT * FROM {tbl};")
        con_dup.execute(f"DROP TABLE {tbl};")
        con_dup.execute(f"ALTER TABLE {tbl}_old RENAME TO {tbl};")
    # Insert duplicate experiments with same ID
    con_dup.execute("INSERT INTO experiments (experiment_id, name) VALUES ('EXP-0001', 'Exp 1');")
    con_dup.execute("INSERT INTO experiments (experiment_id, name) VALUES ('EXP-0001', 'Exp 1 Duplicate');")
    con_dup.execute("CHECKPOINT;")
    con_dup.close()

    db_dup = ProjectDatabase.open(dup_path)
    assert db_dup.repair_warning is not None
    assert "duplicate keys found" in db_dup.repair_warning
    # Assert NO backup created
    dup_backups = list(tmp_path.glob("duplicate_project.repair_*.bak.batdb"))
    assert len(dup_backups) == 0
    db_dup.close()


def test_forced_failure_leaves_no_partial_data(tmp_path: Path):
    """Verify that if one file fails during import, its transaction is rolled back completely with zero partial rows."""
    db_path = tmp_path / "rollback_test.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # 1. Normal import of ZQ3 succeeds
    res1 = service.import_files([ZQ3_TXT])
    assert len(res1.imported_files) == 1
    assert len(res1.failed_files) == 0

    # 2. Import of XCL08 fails deliberately during store_timeseries
    with patch.object(catalog, "store_timeseries", side_effect=RuntimeError("Simulated disk full during timeseries write")):
        res2 = service.import_files([XCL08_MB_MPR])
        assert len(res2.failed_files) == 1
        assert res2.failed_files[0][0] == XCL08_MB_MPR.name
        assert "Simulated disk full" in res2.failed_files[0][1]

    # Verify NO partial data exists for XCL08 in DuckDB
    ds_rows = db.connection.execute(
        "SELECT COUNT(*) FROM datasets WHERE source_filename LIKE '%XCL08%'"
    ).fetchone()[0]
    assert ds_rows == 0, "Partial dataset row remained after rollback!"

    rf_rows = db.connection.execute(
        "SELECT COUNT(*) FROM raw_files WHERE filename LIKE '%XCL08%'"
    ).fetchone()[0]
    assert rf_rows == 0, "Partial raw_files row remained after rollback!"

    # 3. Re-importing XCL08 without error now succeeds cleanly
    res3 = service.import_files([XCL08_MB_MPR])
    assert len(res3.imported_files) == 1
    assert len(res3.failed_files) == 0
    assert len(catalog.list_experiments()) == 2
    db.close()


def test_batch_import_concurrent_workers_zero_failures(tmp_path: Path):
    """Batch import of all files in tests/data/mpr_settings (and local_mpr if present) with concurrent workers, 0 failures, run 3 times."""
    target_files: list[Path] = []
    supported_exts = {".mpr", ".mpt", ".txt", ".csv"}
    if MPR_SETTINGS_DIR.exists():
        target_files.extend([f for f in MPR_SETTINGS_DIR.rglob("*.*") if f.is_file() and f.suffix.lower() in supported_exts])
    if LOCAL_MPR_DIR.exists():
        target_files.extend([f for f in LOCAL_MPR_DIR.rglob("*.*") if f.is_file() and f.suffix.lower() in supported_exts])

    assert target_files, "No files found to test batch concurrent import!"

    # Run 3 consecutive times on fresh databases
    for iteration in range(3):
        iter_db_path = tmp_path / f"concurrent_import_iter_{iteration}.batdb"
        db = ProjectDatabase.create_new(iter_db_path)
        service = ImportService(db)

        # Use ThreadPoolExecutor with 4 concurrent workers
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            # Each worker imports files
            futures = [
                executor.submit(service.import_files, [f], skip_hash_duplicates=True, skip_format_duplicates=True)
                for f in target_files
            ]
            results = [f.result() for f in concurrent.futures.as_completed(futures)]

        # Verify zero failures across all workers
        all_failed = [fail for r in results for fail in r.failed_files]
        assert len(all_failed) == 0, f"Iteration {iteration}: {len(all_failed)} file(s) failed during concurrent import: {all_failed}"

        # Verify DB is readable and functional
        exps = db.connection.execute("SELECT COUNT(*) FROM experiments").fetchone()[0]
        assert exps >= 1, f"Iteration {iteration}: No experiments imported!"
        db.close()
