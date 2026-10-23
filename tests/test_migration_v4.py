"""Tests for Schema Version 4 Migration and raw .mpr metadata backfill.

Per Phase 8e.2 (Item 4):
- Add characteristic_mass columns to experiments.
- When stored raw .mpr is available in raw_files, backfill empty mass/area/capacity
  (AMBER, source='file', confirmed=False).
- NEVER overwrite user-confirmed or user-edited values.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import duckdb
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION

DATA_DIR = Path("tests/data")
MPR_PATH = DATA_DIR / "mpr_settings" / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_01_OCV_C10.mpr"


def _create_v3_database(db_path: Path) -> None:
    """Create a raw database at Schema Version 3 with stored .mpr raw file."""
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
    CREATE TABLE mapping_profiles (
        profile_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        format_json VARCHAR NOT NULL,
        created_at VARCHAR NOT NULL
    );
    INSERT INTO app_meta (key, value) VALUES ('schema_version', '3');
    INSERT INTO app_meta (key, value) VALUES ('created_at', '2026-01-01T00:00:00Z');
    """)

    # Store real .mpr raw blob
    blob = MPR_PATH.read_bytes()
    fhash = hashlib.sha256(blob).hexdigest()
    con.execute(
        "INSERT INTO raw_files (file_hash, filename, filesize_bytes, file_blob, imported_at) VALUES (?, ?, ?, ?, ?)",
        [fhash, MPR_PATH.name, len(blob), blob, "2026-01-01T00:00:00Z"],
    )

    # Dataset referencing this raw file
    con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, file_hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        ["ds1", MPR_PATH.name, MPR_PATH.name, fhash, "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"],
    )

    # Experiment EXP-1: User-confirmed active mass = 0.007 g, but empty area, capacity, characteristic mass
    con.execute(
        """
        INSERT INTO experiments (
            experiment_id, name, batch, cell_id,
            active_mass_g, active_mass_source, active_mass_confirmed,
            area_cm2, area_source, area_confirmed,
            nominal_capacity_mAh, nominal_capacity_source, nominal_capacity_confirmed,
            created_at, updated_at
        ) VALUES (
            'EXP-1', 'B21 · T01', 'B21', 'T01',
            0.007000, 'user', TRUE,
            NULL, 'none', FALSE,
            NULL, 'none', FALSE,
            '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
        )
        """
    )
    con.execute("INSERT INTO experiment_members (experiment_id, dataset_id, sequence_order) VALUES ('EXP-1', 'ds1', 1)")

    # Experiment EXP-2: Empty active mass and all fields
    con.execute(
        """
        INSERT INTO experiments (
            experiment_id, name, batch, cell_id,
            active_mass_g, active_mass_source, active_mass_confirmed,
            area_cm2, area_source, area_confirmed,
            nominal_capacity_mAh, nominal_capacity_source, nominal_capacity_confirmed,
            created_at, updated_at
        ) VALUES (
            'EXP-2', 'B21 · T01 Empty', 'B21', 'T01',
            NULL, 'none', FALSE,
            NULL, 'none', FALSE,
            NULL, 'none', FALSE,
            '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
        )
        """
    )
    con.execute("INSERT INTO experiment_members (experiment_id, dataset_id, sequence_order) VALUES ('EXP-2', 'ds1', 1)")

    con.checkpoint()
    con.close()


def test_migration_v3_to_v4_backfill(tmp_path: Path):
    """Test schema v3 to v4 migration: backfills empty metadata from raw .mpr and preserves user edits."""
    if not MPR_PATH.exists():
        pytest.skip("mpr settings file not found")

    db_file = tmp_path / "project_v3.batdb"
    _create_v3_database(db_file)

    # Open database: runs migration runner up to CURRENT_SCHEMA_VERSION (4)
    db = ProjectDatabase.open(db_file)
    catalog = CatalogManager(db)

    assert db.get_meta("schema_version") == str(CURRENT_SCHEMA_VERSION)
    assert CURRENT_SCHEMA_VERSION == 9

    # EXP-1: User-confirmed active mass MUST NOT be overwritten
    exp1 = catalog.get_experiment("EXP-1")
    assert exp1 is not None
    assert exp1["active_mass_g"] == pytest.approx(0.007000)
    assert exp1["active_mass_source"] == "user"
    assert exp1["active_mass_confirmed"] is True

    # Empty fields backfilled from .mpr:
    assert exp1["characteristic_mass_g"] == pytest.approx(0.002460, rel=1e-4)
    assert exp1["characteristic_mass_source"] == "file"
    assert exp1["characteristic_mass_confirmed"] is False

    assert exp1["area_cm2"] == pytest.approx(0.785, rel=1e-4)
    assert exp1["area_source"] == "file"
    assert exp1["area_confirmed"] is False

    assert exp1["nominal_capacity_mAh"] == pytest.approx(1.849, rel=1e-4)
    assert exp1["nominal_capacity_source"] == "file"
    assert exp1["nominal_capacity_confirmed"] is False

    # EXP-2: Empty active mass is backfilled from .mpr
    exp2 = catalog.get_experiment("EXP-2")
    assert exp2 is not None
    assert exp2["active_mass_g"] == pytest.approx(0.002460, rel=1e-4)
    assert exp2["active_mass_source"] == "file"
    assert exp2["active_mass_confirmed"] is False

    assert exp2["characteristic_mass_g"] == pytest.approx(0.002460, rel=1e-4)
    assert exp2["area_cm2"] == pytest.approx(0.785, rel=1e-4)
    assert exp2["nominal_capacity_mAh"] == pytest.approx(1.849, rel=1e-4)

    db.close()


def test_migration_v4_to_v5_first_half_cycle(tmp_path: Path):
    """Test schema v4 to v5 migration: recomputes first_half_cycle and cycle assignment from timeseries."""
    db_file = tmp_path / "project_v4.batdb"
    con = duckdb.connect(str(db_file))
    from kabal.storage.schema import SCHEMA_TABLE_STATEMENTS
    for stmt in SCHEMA_TABLE_STATEMENTS:
        if "timeseries" in stmt:
            con.execute("""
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
            """)
        else:
            con.execute(stmt)

    con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('schema_version', '4')")

    # Insert a dataset with first_half_cycle='charge', but timeseries starts with discharge (-0.05 A)
    con.execute("""
        INSERT INTO datasets (dataset_id, name, technique, instrument, first_half_cycle, created_at, updated_at)
        VALUES ('test_ds_1', 'Test cycling', 'cycling', 'biologic', 'charge', '2026-01-01', '2026-01-01')
    """)
    # 3 points discharge, then 3 points charge
    timeseries_data = [
        ('test_ds_1', 0, 0.0, 3.8, -0.05, 1, 1, 0.0, 0.0, 1, 'cc_discharge'),
        ('test_ds_1', 1, 10.0, 3.5, -0.05, 1, 1, 0.0001, 0.0003, 1, 'cc_discharge'),
        ('test_ds_1', 2, 20.0, 3.0, -0.05, 1, 1, 0.0002, 0.0006, 1, 'cc_discharge'),
        ('test_ds_1', 3, 30.0, 3.2, 0.05, 2, 1, 0.0, 0.0, 2, 'cc_charge'),
        ('test_ds_1', 4, 40.0, 3.8, 0.05, 2, 1, 0.0001, 0.0003, 2, 'cc_charge'),
        ('test_ds_1', 5, 50.0, 4.2, 0.05, 2, 1, 0.0002, 0.0008, 2, 'cc_charge'),
    ]
    con.executemany("""
        INSERT INTO timeseries (dataset_id, row_index, time_s, voltage_V, current_A, half_cycle, cycle, capacity_Ah, energy_Wh, step_index, step_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, timeseries_data)
    con.checkpoint()
    con.close()

    # Open with ProjectDatabase: runs migration v4 -> v6
    db = ProjectDatabase.open(db_file)
    assert db.get_meta("schema_version") == str(CURRENT_SCHEMA_VERSION)

    row = db.connection.execute("SELECT first_half_cycle FROM datasets WHERE dataset_id = 'test_ds_1'").fetchone()
    assert row is not None
    assert row[0] == "discharge"

    # Verify cycle column in timeseries
    cyc_rows = db.connection.execute("SELECT row_index, half_cycle, cycle, step_type FROM timeseries WHERE dataset_id = 'test_ds_1' ORDER BY row_index").fetchall()
    assert len(cyc_rows) == 6
    # Discharge points (first 3) should be half_cycle 1, cycle 1
    for r in cyc_rows[:3]:
        assert r[1] == 1
        assert r[2] == 1
        assert r[3] == "cc_discharge"
    # Charge points (last 3) should be half_cycle 2, cycle 1
    for r in cyc_rows[3:]:
        assert r[1] == 2
        assert r[2] == 1
        assert r[3] == "cc_charge"

    db.close()
