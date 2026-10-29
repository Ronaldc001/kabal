"""Tests for Schema Version 2 Migration and Single Source of Truth enforcement.

Per Part A Requirements:
1. Backfill conflicts: do not coalesce silently. Prefer user-confirmed values;
   if members have conflicting values, leave experiment AMBER with conflict warning listing values.
2. Backup: before migrating from v1 to v2, create a copy next to it ('<name>.v1.bak.batdb').
   If migration fails, roll back and keep original untouched.
3. Single source of truth: after migration, drop cell metadata columns from datasets.
   Assert no code path reads mass/area/theoretical capacity from datasets table.
4. All consumers read from experiment: requirements/banners, specific/areal capacity, C-rate.
   Recompute c_rate when mass/capacities change.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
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
from kabal.core.requirements import get_field_status
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase, StorageError
from kabal.storage.schema import CURRENT_SCHEMA_VERSION, MIGRATIONS


def _create_v1_database(db_path: Path) -> None:
    """Create a raw database with Schema Version 1 (where cell metadata lived in datasets)."""
    con = duckdb.connect(str(db_path))

    con.execute("""
    CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR);
    CREATE TABLE raw_files (file_hash VARCHAR PRIMARY KEY, filename VARCHAR, filesize_bytes BIGINT, file_blob BLOB, imported_at VARCHAR);
    CREATE TABLE batches (batch_id VARCHAR PRIMARY KEY, name VARCHAR, description VARCHAR, created_at VARCHAR, updated_at VARCHAR);
    CREATE TABLE samples (sample_id VARCHAR PRIMARY KEY, name VARCHAR, cell_role VARCHAR, composite_mass_g DOUBLE, active_fraction DOUBLE, area_cm2 DOUBLE, tags VARCHAR, notes VARCHAR, created_at VARCHAR, updated_at VARCHAR);
    CREATE TABLE experiments (
        experiment_id VARCHAR PRIMARY KEY,
        notebook_id VARCHAR,
        name VARCHAR NOT NULL,
        base_name VARCHAR,
        batch VARCHAR,
        batch_source VARCHAR DEFAULT 'none',
        batch_confirmed BOOLEAN DEFAULT FALSE,
        cell_id VARCHAR,
        cell_id_source VARCHAR DEFAULT 'none',
        cell_id_confirmed BOOLEAN DEFAULT FALSE,
        channel VARCHAR,
        start_date VARCHAR,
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
        mass_type VARCHAR DEFAULT 'active',
        composite_mass_g DOUBLE,
        active_fraction DOUBLE DEFAULT 1.0,
        active_mass_g DOUBLE,
        mass_source VARCHAR DEFAULT 'none',
        mass_confirmed BOOLEAN DEFAULT FALSE,
        theoretical_capacity_mAh_g DOUBLE,
        theoretical_capacity_source VARCHAR DEFAULT 'none',
        theoretical_capacity_confirmed BOOLEAN DEFAULT FALSE,
        nominal_capacity_mAh DOUBLE,
        nominal_capacity_source VARCHAR DEFAULT 'none',
        nominal_capacity_confirmed BOOLEAN DEFAULT FALSE,
        area_cm2 DOUBLE,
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
        PRIMARY KEY (dataset_id, row_index)
    );
    INSERT INTO app_meta (key, value) VALUES ('schema_version', '1');
    INSERT INTO app_meta (key, value) VALUES ('created_at', '2026-01-01T00:00:00Z');
    """)

    # Populate Experiment 1 with 2 member datasets with conflicting active masses
    con.execute("""
    INSERT INTO experiments (experiment_id, name, batch, cell_id, created_at, updated_at)
    VALUES ('EXP-0001', 'B24 · XCL08', 'B24', 'XCL08', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

    INSERT INTO datasets (dataset_id, name, source_filename, active_mass_g, mass_source, mass_confirmed, area_cm2, created_at, updated_at)
    VALUES ('ds1', 'File 1', 'file1.mpt', 0.004928, 'file', FALSE, 0.785, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

    INSERT INTO datasets (dataset_id, name, source_filename, active_mass_g, mass_source, mass_confirmed, area_cm2, created_at, updated_at)
    VALUES ('ds2', 'File 2', 'file2.mpt', 0.005120, 'file', FALSE, 0.785, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

    INSERT INTO experiment_members (experiment_id, dataset_id) VALUES ('EXP-0001', 'ds1');
    INSERT INTO experiment_members (experiment_id, dataset_id) VALUES ('EXP-0001', 'ds2');

    -- Populate Experiment 2 with 1 dataset with user-confirmed active mass
    INSERT INTO experiments (experiment_id, name, batch, cell_id, created_at, updated_at)
    VALUES ('EXP-0002', 'B25 · ZQ3', 'B25', 'ZQ3', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

    INSERT INTO datasets (dataset_id, name, source_filename, active_mass_g, mass_source, mass_confirmed, area_cm2, theoretical_capacity_mAh_g, created_at, updated_at)
    VALUES ('ds3', 'File 3', 'file3.txt', 0.002450, 'user', TRUE, 1.15, 167.0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');

    INSERT INTO experiment_members (experiment_id, dataset_id) VALUES ('EXP-0002', 'ds3');
    """)

    con.checkpoint()
    con.close()


def test_migration_v1_to_v2_backup_and_conflict_handling(tmp_path: Path):
    """Test full migration from v1 to v2:

    1. Backup '<name>.v1.bak.batdb' is created before migration.
    2. Schema version upgraded to CURRENT_SCHEMA_VERSION (2).
    3. Conflicting values generate conflict warnings and remain AMBER.
    4. Confirmed values survive and remain NORMAL.
    5. Cell metadata columns are dropped from datasets (single source of truth).
    """
    db_file = tmp_path / "project_v1.batdb"
    _create_v1_database(db_file)

    backup_file = tmp_path / "project_v1.v1.bak.batdb"
    assert not backup_file.exists()

    # Open database: triggers automated backup and migration
    db = ProjectDatabase.open(db_file)
    catalog = CatalogManager(db)

    # 1. Assert backup file exists
    assert backup_file.exists(), "Pre-migration backup file '<name>.v1.bak.batdb' was not created!"

    # 2. Assert schema version is updated
    assert db.get_meta("schema_version") == str(CURRENT_SCHEMA_VERSION)
    assert f"Project migrated to schema v{CURRENT_SCHEMA_VERSION}" in (db.migration_message or "")

    # 3. Assert single source of truth: cell metadata columns dropped from datasets
    cursor = db.connection.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'datasets'")
    dataset_cols = {row[0] for row in cursor.fetchall()}
    assert "active_mass_g" not in dataset_cols
    assert "composite_mass_g" not in dataset_cols
    assert "area_cm2" not in dataset_cols
    assert "theoretical_capacity_mAh_g" not in dataset_cols
    assert "nominal_capacity_mAh" not in dataset_cols
    assert "mass_confirmed" not in dataset_cols

    # Querying dropped column on datasets MUST raise duckdb error (column not found)
    with pytest.raises(duckdb.Error):
        db.connection.execute("SELECT active_mass_g FROM datasets")

    # 4. Assert EXP-0001 (Conflicting members: 0.004928 vs 0.005120)
    exp1 = catalog.get_experiment("EXP-0001")
    assert exp1 is not None
    assert exp1["active_mass_confirmed"] is False
    assert exp1["active_mass_source"] == "conflict"
    assert len(exp1["conflict_warnings"]) > 0
    assert any("Active mass conflict" in w for w in exp1["conflict_warnings"])
    assert "file1.mpt" in exp1["conflict_warnings"][0]
    assert "file2.mpt" in exp1["conflict_warnings"][0]
    # Area was identical (0.785) -> no conflict
    assert exp1["area_cm2"] == pytest.approx(0.785)

    status1, desc1 = get_field_status("active_mass_g", exp1)
    assert status1 == "AMBER"
    assert "Conflict" in desc1

    # 5. Assert EXP-0002 (User confirmed: 0.002450)
    exp2 = catalog.get_experiment("EXP-0002")
    assert exp2 is not None
    assert exp2["active_mass_g"] == pytest.approx(0.002450)
    assert exp2["active_mass_confirmed"] is True
    assert exp2["active_mass_source"] == "user"
    assert exp2["area_cm2"] == pytest.approx(1.15)
    assert exp2["theoretical_capacity_mAh_g"] == pytest.approx(167.0)
    assert len(exp2["conflict_warnings"]) == 0

    status2, desc2 = get_field_status("active_mass_g", exp2)
    assert status2 == "NORMAL"
    assert "Confirmed" in desc2

    # 6. Verify get_dataset_metadata reads from experiment
    meta_ds1 = catalog.get_dataset_metadata("ds1")
    assert meta_ds1 is not None
    assert meta_ds1.active_mass_g == pytest.approx(exp1["active_mass_g"])
    assert meta_ds1.area_cm2 == pytest.approx(0.785)

    meta_ds3 = catalog.get_dataset_metadata("ds3")
    assert meta_ds3 is not None
    assert meta_ds3.active_mass_g == pytest.approx(0.002450)
    assert meta_ds3.mass_confirmed is True

    db.close()


def test_migration_failure_rollback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Test that if a migration function fails, the database is rolled back from backup."""
    db_file = tmp_path / "failing_migration.batdb"
    _create_v1_database(db_file)

    def mock_failing_migration(_con):
        raise RuntimeError("Simulated migration failure during DDL update")

    monkeypatch.setitem(MIGRATIONS, 1, mock_failing_migration)

    with pytest.raises(StorageError, match="Database migration failed"):
        ProjectDatabase.open(db_file)

    # Assert database file is intact with schema_version still 1
    con = duckdb.connect(str(db_file))
    ver = con.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()[0]
    con.close()
    assert ver == "1"


def test_c_rate_recomputed_on_experiment_mass_change(tmp_path: Path):
    """Assert c_rate in timeseries is automatically recomputed when experiment active_mass_g changes."""
    db_file = tmp_path / "c_rate_recompute.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)

    # Create experiment
    exp_id = catalog.create_experiment(batch="B25", cell_id="CELL1")

    # Create dataset with timeseries
    meta = DatasetMetadata(name="Cycling Run", technique="cycling")
    ds_id = catalog.create_dataset(meta)
    catalog.link_dataset_to_experiment(exp_id, ds_id)

    # 10 mA current, 0.002 kg active mass initially
    df = pd.DataFrame(
        {
            TIME_COL: [0.0, 10.0, 20.0],
            VOLTAGE_COL: [3.5, 3.6, 3.7],
            CURRENT_COL: [0.010, 0.010, 0.010],  # 10 mA
            HALF_CYCLE_COL: [0, 0, 0],
            CYCLE_COL: [0, 0, 0],
            CAPACITY_COL: [0.0, 0.0001, 0.0002],
        }
    )
    catalog.store_timeseries(ds_id, df)

    # Set theoretical capacity: 100 mAh/g and mass: 0.001 g (1 mg) -> capacity basis = 0.1 mAh = 0.0001 Ah
    # c_rate = 0.010 A / 0.0001 Ah = 100 C
    catalog.update_experiment(
        exp_id,
        active_mass_g=0.001,
        theoretical_capacity_mAh_g=100.0,
    )

    ts1 = catalog.get_timeseries(ds_id)
    assert ts1["c_rate"].iloc[0] == pytest.approx(100.0)

    # Change active mass to 0.002 g (2 mg) -> capacity basis = 0.2 mAh = 0.0002 Ah
    # c_rate should recompute to 0.010 A / 0.0002 Ah = 50 C
    catalog.update_experiment(exp_id, active_mass_g=0.002)

    ts2 = catalog.get_timeseries(ds_id)
    assert ts2["c_rate"].iloc[0] == pytest.approx(50.0)

    db.close()


def test_single_source_of_truth_merged_dataset_and_no_cell_meta_on_datasets(tmp_path: Path):
    """Assert merged datasets resolve cell metadata from experiments and datasets table has no cell metadata."""
    db_file = tmp_path / "single_source_truth.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)

    # 1. Verify schema: datasets table does NOT have cell metadata columns
    cols = {
        row[0]
        for row in db.connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'datasets'"
        ).fetchall()
    }
    forbidden = [
        "active_mass_g",
        "composite_mass_g",
        "active_fraction",
        "area_cm2",
        "theoretical_capacity_mAh_g",
        "cell_role",
        "mass_confirmed",
        "mass_source",
    ]
    for col in forbidden:
        assert col not in cols, f"Forbidden column '{col}' exists in datasets table!"

    # Querying any forbidden column directly on datasets must fail
    for col in forbidden:
        with pytest.raises(duckdb.Error):
            db.connection.execute(f"SELECT {col} FROM datasets")

    # 2. Create experiment with cell metadata
    exp_id = catalog.create_experiment(
        batch="B24",
        cell_id="XCL08",
        active_mass_g=0.00576,
        active_mass_source="user",
        active_mass_confirmed=True,
        composite_mass_g=0.00576,
        area_cm2=0.785,
        area_confirmed=True,
        theoretical_capacity_mAh_g=167.0,
        cell_role="active",
    )

    # 3. Create a merged dataset (referenced via e.merged_dataset_id, not in experiment_members)
    merged_meta = DatasetMetadata(name="Merged Cycling Dataset", technique="cycling")
    merged_ds_id = catalog.create_dataset(merged_meta, is_merged=True)
    catalog.update_experiment(exp_id, merged_dataset_id=merged_ds_id)

    # Assert get_dataset does not contain cell-level columns
    raw_ds = catalog.get_dataset(merged_ds_id)
    assert raw_ds is not None
    for col in forbidden:
        assert col not in raw_ds, f"Forbidden column '{col}' found in catalog.get_dataset dict!"

    # Assert get_dataset_metadata successfully resolves cell metadata from the experiment
    meta = catalog.get_dataset_metadata(merged_ds_id)
    assert meta is not None
    assert meta.active_mass_g == pytest.approx(0.00576)
    assert meta.mass_confirmed is True
    assert meta.area_cm2 == pytest.approx(0.785)
    assert meta.theoretical_capacity_mAh_g == pytest.approx(167.0)
    assert meta.cell_role == "active"

    db.close()
