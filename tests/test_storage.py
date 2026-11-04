"""Comprehensive tests for Phase 3 — Storage and Catalog (.batdb).

Acceptance criteria per PRD Section 8, Section 14, and Phase 3 specifications:
1. DuckDB project file (.batdb):
   - Single portable file: create_new, open, save_copy_as.
   - Full roundtrip fidelity: import files -> close -> reopen -> 100% identical.
   - Confirmation states: batch_confirmed, cell_id_confirmed, mass_confirmed restored exactly.
2. Sequential experiment IDs:
   - EXP-0001, EXP-0002, ... assigned at storage time.
3. Import pipeline & Deduplication:
   - Duplicate representations flagged with 0 timeseries rows stored.
   - Hash duplicates skipped when requested.
   - Merged cycling dataset stored as derived cache and rebuilt automatically.
4. Catalog CRUD:
   - Samples, batches, experiments, datasets, members.
   - Deletion requires confirm=True flag.
5. Lab Notebook ID:
   - Free text reference, leads display name, warns on duplicate, searchable, preserved on reprocess.
6. Reprocess user edit preservation:
   - Only file/none source fields refreshed; user confirmed/entered fields survive 100%.
   - Confirmed mass and renamed experiment survive reprocess.
7. File safety:
   - Clean close leaves no .wal.
   - Leftover .wal recovered with required warning.
   - Lock collision raises ProjectLockedError with required message.
8. Migration mechanism:
   - Migration runner and DatabaseVersionError on newer schema.
9. Performance requirement:
   - Ingestion of 1,000,000 rows completes in under 15 seconds.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.model import (
    C_RATE_COL,
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    ENERGY_COL,
    HALF_CYCLE_COL,
    STEP_INDEX_COL,
    STEP_TYPE_COL,
    TEMPERATURE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.parsers import parse_file
from kabal.storage import (
    CURRENT_SCHEMA_VERSION,
    CatalogManager,
    DatabaseVersionError,
    ImportService,
    ProjectDatabase,
    migrate_database,
    register_migration,
)

DATA_DIR = Path(__file__).parent / "data"


# =========================================================================
# 1. Full Lifecycle & 100% Fidelity (Create -> Import -> Close -> Reopen)
# =========================================================================


def test_project_full_lifecycle_and_fidelity(tmp_path: Path):
    """Test creating a project, importing sample files, closing, and reopening.

    Asserts that all datasets, metadata, timeseries, experiments, members,
    confirmation states, and capacities are restored with 100% fidelity.
    """
    db_file = tmp_path / "lifecycle_test.batdb"
    wal_file = tmp_path / "lifecycle_test.batdb.wal"

    # Step 1: Create project and import files
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    files_to_import = [
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__04_PEIS_C04.mpt",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpr",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt",
        DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt",
    ]

    import_res = service.import_files(files_to_import)
    assert len(import_res.imported_experiment_ids) == 2
    assert "EXP-0001" in import_res.imported_experiment_ids
    assert "EXP-0002" in import_res.imported_experiment_ids

    # User confirms batch and cell_id on EXP-0001
    catalog.update_experiment(
        "EXP-0001",
        batch_confirmed=True,
        cell_id_confirmed=True,
        notebook_id="NB-XCL08-2026",
    )

    # User confirms active mass on EXP-0001
    canonical_mpr = next(
        d for d in catalog.list_datasets() if "03_MB" in d["source_filename"] and d["source_filename"].endswith(".mpr")
    )
    catalog.update_experiment(
        "EXP-0001",
        active_mass_confirmed=True,
        active_mass_g=0.00576,
        active_mass_source="user",
    )

    # Record snapshot before closing
    pre_experiments = catalog.list_experiments()
    pre_datasets = catalog.list_datasets()
    pre_ts = catalog.get_timeseries(canonical_mpr["dataset_id"])

    # Step 2: Clean close
    db.close()
    assert not wal_file.exists(), "Leftover .wal file found after clean close!"

    # Step 3: Reopen project and verify 100% fidelity
    reopened_db = ProjectDatabase.open(db_file)
    assert not reopened_db.wal_recovered
    reopened_catalog = CatalogManager(reopened_db)

    post_experiments = reopened_catalog.list_experiments()
    assert len(post_experiments) == len(pre_experiments)
    assert len(reopened_catalog.list_datasets()) == len(pre_datasets)

    exp1 = reopened_catalog.get_experiment("EXP-0001")

    assert exp1 is not None
    assert exp1["batch_confirmed"] is True
    assert exp1["cell_id_confirmed"] is True
    assert exp1["notebook_id"] == "NB-XCL08-2026"
    assert exp1["merged_dataset_id"] is not None

    # Check merged cycling dataset in reopened DB
    merged_ts = reopened_catalog.get_timeseries(exp1["merged_dataset_id"])
    assert not merged_ts.empty
    assert CAPACITY_COL in merged_ts.columns
    assert merged_ts[CAPACITY_COL].max() > 0

    # Check confirmed mass restored exactly on experiment and metadata
    assert exp1["active_mass_confirmed"] is True
    assert exp1["active_mass_source"] == "user"
    assert exp1["active_mass_g"] == pytest.approx(0.00576)

    reopened_meta = reopened_catalog.get_dataset_metadata(canonical_mpr["dataset_id"])
    assert reopened_meta.active_mass_g == pytest.approx(0.00576)
    assert reopened_meta.mass_confirmed is True

    # Check timeseries identical point-by-point
    post_ts = reopened_catalog.get_timeseries(canonical_mpr["dataset_id"])
    pd.testing.assert_frame_equal(pre_ts, post_ts)

    reopened_db.close()


# =========================================================================
# 2. Portability & Save Copy As
# =========================================================================


def test_project_portability(tmp_path: Path):
    """Test copying .batdb to another folder and reopening it."""
    orig_dir = tmp_path / "orig"
    orig_dir.mkdir()
    db_file = orig_dir / "portable.batdb"

    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    sid = catalog.create_sample("Portability Sample", notes="test notes")
    catalog.create_experiment(experiment_id="EXP-0001", name="Portability Test")
    db.close()

    # Move file to another directory
    dest_dir = tmp_path / "dest"
    dest_dir.mkdir()
    moved_file = dest_dir / "portable_moved.batdb"
    db_file.rename(moved_file)

    # Reopen from new path
    reopened_db = ProjectDatabase.open(moved_file)
    reopened_catalog = CatalogManager(reopened_db)
    sample = reopened_catalog.get_sample(sid)
    assert sample is not None
    assert sample["name"] == "Portability Sample"
    assert sample["notes"] == "test notes"

    exp = reopened_catalog.get_experiment("EXP-0001")
    assert exp is not None
    assert exp["name"] == "Portability Test"
    reopened_db.close()


def test_save_copy_as(tmp_path: Path):
    """Test save_copy_as while the source project is actively open."""
    orig_file = tmp_path / "master.batdb"
    copy_file = tmp_path / "backup.batdb"

    db = ProjectDatabase.create_new(orig_file)
    catalog = CatalogManager(db)
    catalog.create_sample("Master Sample")
    catalog.create_experiment(name="Master Experiment")

    # Save copy while master is open
    copy_db = db.save_copy_as(copy_file)
    copy_catalog = CatalogManager(copy_db)

    copy_samples = copy_catalog.list_samples()
    assert len(copy_samples) == 1
    assert copy_samples[0]["name"] == "Master Sample"

    # Master database remains open and functional
    catalog.create_sample("Another Sample in Master")
    assert len(catalog.list_samples()) == 2
    assert len(copy_catalog.list_samples()) == 1

    copy_db.close()
    db.close()


# =========================================================================
# 3. Duplicate Representations & Storage Size Optimization
# =========================================================================


def test_duplicate_representations_zero_timeseries_storage(tmp_path: Path):
    """Assert duplicate representations store metadata and raw blob but 0 timeseries rows."""
    db_file = tmp_path / "dedup.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)

    # Import twin files: 03_MB as .mpt, .mpr, and .txt
    files = [
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt",
    ]
    res = service.import_files(files)
    assert res.total_imported == 3

    catalog = CatalogManager(db)

    members = catalog.get_experiment_members("EXP-0001")
    assert len(members) == 3

    canonical = next(m for m in members if m["is_canonical"])
    duplicates = [m for m in members if m["is_duplicate"]]

    assert len(duplicates) == 2
    for dup in duplicates:
        assert dup["duplicate_of_id"] == canonical["dataset_id"]

        # Verify ZERO timeseries rows in DuckDB for duplicate representation
        ts_count = db.connection.execute(
            "SELECT count(*) FROM timeseries WHERE dataset_id = ?", [dup["dataset_id"]]
        ).fetchone()[0]
        assert ts_count == 0, f"Duplicate dataset {dup['dataset_id']} should have 0 timeseries rows!"

        # But metadata entity exists
        ds = catalog.get_dataset(dup["dataset_id"])
        assert ds is not None
        assert ds["file_hash"] != ""

        # And raw file blob is safely stored in raw_files
        raw_row = db.connection.execute(
            "SELECT filesize_bytes FROM raw_files WHERE file_hash = ?", [ds["file_hash"]]
        ).fetchone()
        assert raw_row is not None
        assert raw_row[0] > 0

    # Canonical member has full timeseries rows
    canonical_ts_count = db.connection.execute(
        "SELECT count(*) FROM timeseries WHERE dataset_id = ?", [canonical["dataset_id"]]
    ).fetchone()[0]
    assert canonical_ts_count > 0

    db.close()


def test_hash_duplicate_skip(tmp_path: Path):
    """Test that importing the exact same file twice skips on second import when skip_hash_duplicates=True."""
    db_file = tmp_path / "hash_dup.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)

    file_path = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    res1 = service.import_files([file_path])
    assert len(res1.imported_dataset_ids) == 1
    assert len(res1.skipped_file_hashes) == 0

    # Second import: should be skipped
    res2 = service.import_files([file_path], skip_hash_duplicates=True)
    assert len(res2.imported_dataset_ids) == 0
    assert len(res2.skipped_file_hashes) == 1

    db.close()


# =========================================================================
# 4. Catalog CRUD & Deletion Confirmation Flag
# =========================================================================


def test_catalog_crud_and_delete_confirmation(tmp_path: Path):
    """Verify CRUD on samples, batches, experiments, datasets, and enforcement of confirm=True."""
    db_file = tmp_path / "crud.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)

    # Samples CRUD
    s_id = catalog.create_sample("Active CAM", cell_role="active", composite_mass_g=0.010)
    sample = catalog.get_sample(s_id)
    assert sample["cell_role"] == "active"
    catalog.update_sample(s_id, notes="Updated notes")
    assert catalog.get_sample(s_id)["notes"] == "Updated notes"

    # Enforce confirm=True on sample deletion
    with pytest.raises(ValueError, match="confirm=True"):
        catalog.delete_sample(s_id, confirm=False)
    assert catalog.delete_sample(s_id, confirm=True) is True
    assert catalog.get_sample(s_id) is None

    # Batches CRUD
    b_id = catalog.create_batch("B25", description="Batch 10")
    batch = catalog.get_batch(b_id)
    assert batch["name"] == "B25"
    with pytest.raises(ValueError, match="confirm=True"):
        catalog.delete_batch(b_id, confirm=False)
    assert catalog.delete_batch(b_id, confirm=True) is True
    assert catalog.get_batch(b_id) is None

    # Experiments CRUD
    e_id = catalog.create_experiment(batch="B24", cell_id="XCL08")
    assert e_id == "EXP-0001"
    exp = catalog.get_experiment(e_id)
    assert "B24 · XCL08" in exp["name"]
    with pytest.raises(ValueError, match="confirm=True"):
        catalog.delete_experiment(e_id, confirm=False)
    assert catalog.delete_experiment(e_id, confirm=True) is True
    assert catalog.get_experiment(e_id) is None

    # Datasets CRUD
    meta = DatasetMetadata(name="Test DS", technique="cycling", instrument="biologic")
    d_id = catalog.create_dataset(meta)
    assert catalog.get_dataset(d_id) is not None
    with pytest.raises(ValueError, match="confirm=True"):
        catalog.delete_dataset(d_id, confirm=False)
    assert catalog.delete_dataset(d_id, confirm=True) is True
    assert catalog.get_dataset(d_id) is None

    db.close()


# =========================================================================
# 5. Lab Notebook ID & Duplicate Warning
# =========================================================================


def test_notebook_id_features_and_warning(tmp_path: Path):
    """Test notebook_id: leads display name, warns on duplicate, searchable."""
    db_file = tmp_path / "notebook.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)

    # 1. Leads display name
    exp1_id = catalog.create_experiment(
        notebook_id="NB-P42",
        batch="B24",
        cell_id="XCL08",
    )
    exp1 = catalog.get_experiment(exp1_id)
    assert exp1["name"].startswith("NB-P42 · B24 · XCL08")

    # 2. Duplicate notebook_id warning check
    warn = catalog.check_notebook_id_duplicate("NB-P42")
    assert warn is not None
    assert "already used by experiment" in warn

    # 3. Create second experiment with same notebook_id (warns, does not block)
    exp2_id = catalog.create_experiment(
        notebook_id="NB-P42",
        batch="B25",
        cell_id="ZQ3",
    )
    assert exp2_id == "EXP-0002"

    # 4. Search by notebook_id
    res = catalog.search_experiments(notebook_id="NB-P42")
    assert len(res) == 2
    search_q = catalog.search_experiments(query="NB-P42")
    assert len(search_q) == 2

    db.close()


# =========================================================================
# 6. Reprocess User Edit Preservation
# =========================================================================


def test_reprocess_preserves_user_edits(tmp_path: Path):
    """Assert reprocess preserves user-entered/confirmed fields and user-renamed experiment.

    PRD Section 8.3 & Acceptance requirement:
    'confirm a mass and rename an experiment, reprocess, assert both survive.'
    """
    db_file = tmp_path / "reprocess.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    catalog = CatalogManager(db)

    maccor_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    service.import_files([maccor_file])

    exp = catalog.get_experiment("EXP-0001")
    assert exp is not None
    ds_id = exp["members"][0]["dataset_id"]

    # Step 1: User edits and confirms active mass on the experiment
    user_mass = 0.00245
    catalog.update_experiment(
        "EXP-0001",
        active_mass_confirmed=True,
        active_mass_source="user",
        active_mass_g=user_mass,
    )

    # Step 2: User renames the experiment and assigns notebook_id
    custom_exp_name = "My High Priority TiS2 Cycling"
    catalog.update_experiment(
        "EXP-0001",
        name=custom_exp_name,
        notebook_id="NB-PAGE-99",
        cell_id_confirmed=True,
    )

    # Step 3: Trigger reprocess from file (Phase 8h: blobs removed)
    _updated_ds, _ = catalog.reprocess_dataset(ds_id, new_file_path=maccor_file, preserve_user_edits=True)

    # Step 4: Assert user edits survive 100%
    exp_after = catalog.get_experiment("EXP-0001")
    assert exp_after["active_mass_g"] == pytest.approx(user_mass)
    assert exp_after["active_mass_confirmed"] is True
    assert exp_after["active_mass_source"] == "user"
    assert exp_after["name"] == custom_exp_name
    assert exp_after["notebook_id"] == "NB-PAGE-99"
    assert exp_after["cell_id_confirmed"] is True

    meta_after = catalog.get_dataset_metadata(ds_id)
    assert meta_after.active_mass_g == pytest.approx(user_mass)
    assert meta_after.mass_confirmed is True

    # Assert timeseries was properly repopulated

    ts = catalog.get_timeseries(ds_id)
    assert not ts.empty
    assert len(ts) > 100

    db.close()


# =========================================================================
# 7. File Safety: Clean Close, Leftover WAL Recovery, and Lock Handling
# =========================================================================


def test_duckdb_clean_close_no_wal(tmp_path: Path):
    """Assert database CHECKPOINT on close guarantees no .wal file is left behind."""
    db_file = tmp_path / "clean_close.batdb"
    wal_file = tmp_path / "clean_close.batdb.wal"

    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    catalog.create_sample("Sample for WAL Test")
    db.close()

    assert db_file.exists()
    assert not wal_file.exists()


def test_duckdb_leftover_wal_recovery(tmp_path: Path):
    """Test recovery of leftover .wal file on open with warning message."""
    db_file = tmp_path / "crash_sim.batdb"
    wal_file = tmp_path / "crash_sim.batdb.wal"

    # Step 1: Run uncheckpointed writes in a separate process that terminates abruptly
    code = f"""
import duckdb, os
c = duckdb.connect(r'{db_file}')
from kabal.storage.schema import init_database_schema
init_database_schema(c)
c.execute("INSERT INTO app_meta (key, value) VALUES ('schema_version', '1')")
c.execute("INSERT INTO batches (batch_id, name, created_at, updated_at) VALUES ('B99', 'Crash Batch', 'now', 'now')")
os._exit(0)
"""
    subprocess.run([sys.executable, "-c", code], check=True)

    assert wal_file.exists()
    assert wal_file.stat().st_size > 0

    # Step 2: Open with ProjectDatabase -> should recover and warn
    db = ProjectDatabase.open(db_file)
    assert db.wal_recovered is True
    assert db.recovery_message == "Recovered leftover write-ahead log (.wal). Project was saved cleanly."

    catalog = CatalogManager(db)
    recovered_batch = catalog.get_batch("B99")
    assert recovered_batch is not None
    assert recovered_batch["name"] == "Crash Batch"

    # Close and verify .wal was cleanly committed and removed
    db.close()
    assert not wal_file.exists()


def test_duckdb_locked_by_another_process(tmp_path: Path):
    """Test opening a database that is locked by another process raises ProjectLockedError with required message."""
    db_file = tmp_path / "locked_sim.batdb"
    db = ProjectDatabase.create_new(db_file)

    # In a subprocess, try opening the already-open database
    test_script = f"""
import sys
from kabal.storage import ProjectDatabase, ProjectLockedError
try:
    ProjectDatabase.open(r'{db_file}')
    sys.exit(0)
except ProjectLockedError as e:
    print("CAUGHT_LOCKED:", str(e))
    sys.exit(42)
except Exception as e:
    print("OTHER_ERROR:", e)
    sys.exit(1)
"""
    proc = subprocess.run([sys.executable, "-c", test_script], capture_output=True, text=True, check=False)
    db.close()

    assert proc.returncode == 42
    # DuckDB names the holder: the message gives its PID (this test process)
    assert f"This project is open in another process (PID {os.getpid()}" in proc.stdout, proc.stdout


# =========================================================================
# 8. Schema Migration Mechanism
# =========================================================================


def test_schema_migration_mechanism(tmp_path: Path):
    """Test schema version verification and forward migration dispatch."""
    db_file = tmp_path / "migration.batdb"
    db = ProjectDatabase.create_new(db_file)

    # Force schema_version to older version (e.g. 0) in app_meta
    db.set_meta("schema_version", "0")

    # Register mock migration for v0 -> v1
    v0_migrated = False

    @register_migration(0)
    def migrate_0_to_1(con):
        nonlocal v0_migrated
        v0_migrated = True

    # Run migration
    new_v = migrate_database(db.connection)
    assert v0_migrated is True
    assert new_v == CURRENT_SCHEMA_VERSION
    assert db.get_meta("schema_version") == str(CURRENT_SCHEMA_VERSION)

    # Test future version exception
    db.set_meta("schema_version", "999")
    with pytest.raises(DatabaseVersionError, match="is newer than application schema version"):
        migrate_database(db.connection)

    db.close()


# =========================================================================
# 9. Non-Functional Requirement: 1,000,000 Rows Cycling Ingestion < 15 s
# =========================================================================


def test_million_row_ingestion_performance(tmp_path: Path):
    """Assert storing a 1,000,000-row cycling dataset takes well under 15 seconds."""
    db_file = tmp_path / "perf.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)

    n_rows = 1_000_000
    df = pd.DataFrame(
        {
            TIME_COL: np.linspace(0, 100000, n_rows, dtype=np.float64),
            VOLTAGE_COL: np.sin(np.linspace(0, 50, n_rows, dtype=np.float64)) + 3.5,
            CURRENT_COL: np.full(n_rows, 0.05, dtype=np.float64),
            STEP_INDEX_COL: np.zeros(n_rows, dtype=np.int64),
            STEP_TYPE_COL: ["cc_charge"] * n_rows,
            HALF_CYCLE_COL: np.ones(n_rows, dtype=np.int64),
            CYCLE_COL: np.ones(n_rows, dtype=np.int64),
            CAPACITY_COL: np.linspace(0, 0.005, n_rows, dtype=np.float64),
            ENERGY_COL: np.linspace(0, 0.018, n_rows, dtype=np.float64),
            C_RATE_COL: np.full(n_rows, 0.1, dtype=np.float64),
            TEMPERATURE_COL: np.full(n_rows, 25.0, dtype=np.float64),
        }
    )

    meta = DatasetMetadata(
        name="1M Performance Dataset",
        technique="cycling",
        instrument="biologic",
    )
    ds_id = catalog.create_dataset(meta)

    t0 = time.perf_counter()
    catalog.store_timeseries(ds_id, df)
    db.checkpoint()
    elapsed = time.perf_counter() - t0

    print(f"\n1,000,000 rows stored in {elapsed:.3f} s")
    assert elapsed < 15.0, f"Ingestion took {elapsed:.2f} s, which exceeds 15.0 s limit!"

    # Verify rows stored
    row_count = db.connection.execute("SELECT count(*) FROM timeseries WHERE dataset_id = ?", [ds_id]).fetchone()[0]
    assert row_count == n_rows

    db.close()


# =========================================================================
# 10. Phase 8e.1: Cross-Import Duplicate Detection & Sequence Step Gaps
# =========================================================================


def test_cross_import_value_duplicate_detection(tmp_path: Path):
    """Test importing a .txt file and then matching .mpr in two separate import calls.

    Per Phase 8e.1:
    - Call 1 imports .txt file, creates 1 experiment and 1 dataset.
    - Call 2 imports matching .mpr file of the same measurement step.
    - Value duplicate check recognizes it against existing dataset in project.
    - Assert one experiment and no duplicated datasets in database.
    - Assert match details are captured with has_more_metadata=True (e.g. start date).
    - Assert use_file_as_source updates the source file and adds start_date to experiment.
    """
    txt_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"
    mpr_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    assert txt_file.is_file(), f"Expected real test file not found: {txt_file}"
    assert mpr_file.is_file(), f"Expected real test file not found: {mpr_file}"

    db_path = tmp_path / "cross_import_dup.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # 1. First import call: .txt file
    res1 = service.import_files([txt_file])
    assert len(res1.imported_experiment_ids) == 1
    exp_id = res1.imported_experiment_ids[0]
    assert len(catalog.list_experiments()) == 1
    assert len(catalog.list_datasets()) == 1

    exp_before = catalog.get_experiment(exp_id)
    assert exp_before is not None
    # Text file has no start date in header (since Phase 12a the date written in the file name is an amber suggestion)
    assert exp_before.get("start_date") is None or exp_before.get("start_date_source") in ("none", "filename")

    # 2. Second import call in separate session: .mpr file of same measurement
    res2 = service.import_files([mpr_file])

    # Assert no new experiment created and no duplicated dataset created
    assert len(res2.imported_experiment_ids) == 0
    assert len(catalog.list_experiments()) == 1
    assert len(catalog.list_datasets()) == 1

    # Assert duplicate was detected by values against existing project dataset
    assert len(res2.duplicate_matches) == 1
    match = res2.duplicate_matches[0]
    assert match["matched_experiment_id"] == exp_id
    assert match["matched_source_filename"] == txt_file.name
    assert match["new_filename"] == mpr_file.name
    assert match["has_more_metadata"] is True
    assert "start date" in match["extra_metadata_description"]

    # Warning toast message names matched experiment and file
    assert any(txt_file.name in w and (exp_before.get("name") or exp_id) in w for w in res2.warnings)

    # 3. Use higher-fidelity .mpr file as source
    service.use_file_as_source(match)

    # Verify dataset raw file and timeseries updated
    ds_meta = catalog.get_dataset_metadata(match["matched_dataset_id"])
    assert ds_meta is not None
    assert ds_meta.source_filename == mpr_file.name

    # Verify experiment start_date was populated from .mpr metadata
    exp_after = catalog.get_experiment(exp_id)
    assert exp_after is not None
    assert exp_after.get("start_date") == "2026-09-22"
    assert exp_after.get("start_date_source") == "file"

    # Database still has exactly 1 experiment and 1 dataset
    assert len(catalog.list_experiments()) == 1
    assert len(catalog.list_datasets()) == 1

    db.close()


def test_import_sequence_with_step_number_gap(tmp_path: Path):
    """Test importing a sequence with a gap in step numbers links into one experiment with no warning.

    Per Phase 8e.1 & GEMINI.md Rule 17:
    - Step 01 (OCV) and Step 03 (MB cycling) are imported together (Step 02 PEIS omitted).
    - Assert all files link into one experiment.
    - Assert no warning is raised regarding missing steps or step numbering gaps.
    """
    ocv_file = (
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr"
    )
    mb_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    assert ocv_file.is_file(), f"Expected real test file not found: {ocv_file}"
    assert mb_file.is_file(), f"Expected real test file not found: {mb_file}"

    db_path = tmp_path / "step_gap.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    res = service.import_files([ocv_file, mb_file])

    # Assert both files link into one experiment
    assert len(res.imported_experiment_ids) == 1
    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp_id = exps[0]["experiment_id"]

    members = catalog.get_experiment_members(exp_id)
    assert len(members) == 2

    # Assert no warning is raised about missing steps or gaps in numbering
    for warn in res.warnings:
        warn_lower = warn.lower()
        assert "missing step" not in warn_lower, f"Unexpected missing step warning: {warn}"
        assert "step gap" not in warn_lower, f"Unexpected step gap warning: {warn}"
        assert "gap in step" not in warn_lower, f"Unexpected gap in step warning: {warn}"

    db.close()


def test_cross_import_duplicate_detection_renamed_file(tmp_path: Path):
    """Verify that same data imported under a completely different filename is detected as a duplicate.

    Per Phase 8e.1:
    - Pre-filter relies solely on physical cues (technique class, start datetime, duration, point count).
    - Renamed file with zero filename cues (no channel, cell_id, sequence index) must still be detected.
    - Value comparison remains the final authority.
    """
    src_txt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"
    src_mpr = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    assert src_txt.is_file(), f"Missing test file: {src_txt}"
    assert src_mpr.is_file(), f"Missing test file: {src_mpr}"

    # 1. Create project and import first file under custom name
    db_path = tmp_path / "renamed_dup.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    f1 = tmp_path / "custom_measurement_session_a.txt"
    f1.write_bytes(src_txt.read_bytes())
    res1 = service.import_files([f1])
    assert len(res1.imported_experiment_ids) == 1
    exp_id = res1.imported_experiment_ids[0]

    # 2. Duplicate file with completely different name and no naming cues
    f2 = tmp_path / "arbitrary_exported_run_without_cues.txt"
    f2.write_bytes(src_txt.read_bytes())
    df2, meta2, _ = parse_file(f2)

    dup_match_txt = service._find_existing_value_duplicate(df2, meta2, f2)
    assert dup_match_txt is not None
    assert dup_match_txt["matched_experiment_id"] == exp_id
    assert dup_match_txt["matched_source_filename"] == "custom_measurement_session_a.txt"

    # 3. Twin .mpr file with completely different name
    f3 = tmp_path / "raw_potentiostat_backup_no_cues.mpr"
    f3.write_bytes(src_mpr.read_bytes())
    df3, meta3, _ = parse_file(f3)

    dup_match_mpr = service._find_existing_value_duplicate(df3, meta3, f3)
    assert dup_match_mpr is not None
    assert dup_match_mpr["matched_experiment_id"] == exp_id
    assert dup_match_mpr["has_more_metadata"] is True

    db.close()
