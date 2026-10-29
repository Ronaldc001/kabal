"""Unit tests for Phase 9a Item 1: EIS storage, schema v7 migration, catalog methods, and compaction."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from kabal.core.model import (
    MINUS_Z_IM_COL,
    PHASE_COL,
    Z_IM_COL,
    Z_MOD_COL,
    Z_RE_COL,
    DatasetMetadata,
    EISSpectrum,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION


def test_schema_v7_initialization(tmp_path: Path):
    """Test that a new database is initialized at schema v7 with EIS tables and constraints."""
    db_path = tmp_path / "new_v7.batdb"
    db = ProjectDatabase.create_new(db_path)
    con = db.connection

    # Verify version
    ver = con.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()[0]
    assert int(ver) == CURRENT_SCHEMA_VERSION

    # Verify tables exist
    tables = [r[0] for r in con.execute("SELECT table_name FROM duckdb_tables()").fetchall()]
    assert "eis_spectra" in tables
    assert "eis_points" in tables

    # Verify constraints
    constraints = con.execute(
        "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
    ).fetchall()
    pk_map = {r[0]: (r[1], sorted(r[2])) for r in constraints if r[1] == "PRIMARY KEY"}
    assert pk_map.get("eis_spectra") == ("PRIMARY KEY", ["spectrum_id"])
    assert pk_map.get("eis_points") == ("PRIMARY KEY", ["point_index", "spectrum_id"])

    # Verify secondary index on eis_spectra(dataset_id)
    indexes = [r[0] for r in con.execute("SELECT index_name FROM duckdb_indexes()").fetchall()]
    assert "idx_eis_spectra_dataset_id" in indexes
    # eis_points should NOT have an ART index
    assert "idx_eis_points_spectrum_id" not in indexes

    db.close()


def test_schema_v6_to_v7_migration(tmp_path: Path):
    """Test automatic migration from schema v6 to v7 with timestamped backup."""
    db_path = tmp_path / "v6_project.batdb"

    # Create synthetic v6 database
    con = duckdb.connect(str(db_path))
    con.execute("""
        CREATE TABLE app_meta (key VARCHAR PRIMARY KEY, value VARCHAR);
        CREATE TABLE raw_files (
            file_hash VARCHAR PRIMARY KEY,
            filename VARCHAR NOT NULL,
            filesize_bytes BIGINT NOT NULL,
            mtime DOUBLE DEFAULT 0.0,
            first_n_fingerprint VARCHAR,
            imported_at VARCHAR NOT NULL
        );
        CREATE TABLE batches (batch_id VARCHAR PRIMARY KEY, name VARCHAR, description VARCHAR, created_at VARCHAR, updated_at VARCHAR);
        CREATE TABLE samples (sample_id VARCHAR PRIMARY KEY, name VARCHAR, cell_role VARCHAR, composite_mass_g DOUBLE, active_fraction DOUBLE, area_cm2 DOUBLE, tags VARCHAR, notes VARCHAR, created_at VARCHAR, updated_at VARCHAR);
        CREATE TABLE experiments (experiment_id VARCHAR PRIMARY KEY, notebook_id VARCHAR, name VARCHAR NOT NULL, base_name VARCHAR, batch VARCHAR, batch_source VARCHAR DEFAULT 'none', batch_confirmed BOOLEAN DEFAULT FALSE, cell_id VARCHAR, cell_id_source VARCHAR DEFAULT 'none', cell_id_confirmed BOOLEAN DEFAULT FALSE, description VARCHAR DEFAULT '', channel VARCHAR, start_date VARCHAR, start_date_source VARCHAR DEFAULT 'none', start_date_confirmed BOOLEAN DEFAULT FALSE, merged_dataset_id VARCHAR, link_confidence DOUBLE DEFAULT 0.0, is_ambiguous BOOLEAN DEFAULT FALSE, notes VARCHAR, active_mass_g DOUBLE, active_mass_source VARCHAR DEFAULT 'none', active_mass_confirmed BOOLEAN DEFAULT FALSE, characteristic_mass_g DOUBLE, characteristic_mass_source VARCHAR DEFAULT 'none', characteristic_mass_confirmed BOOLEAN DEFAULT FALSE, composite_mass_g DOUBLE, composite_mass_source VARCHAR DEFAULT 'none', composite_mass_confirmed BOOLEAN DEFAULT FALSE, active_fraction DOUBLE DEFAULT 1.0, area_cm2 DOUBLE, area_source VARCHAR DEFAULT 'none', area_confirmed BOOLEAN DEFAULT FALSE, theoretical_capacity_mAh_g DOUBLE, theoretical_capacity_source VARCHAR DEFAULT 'none', theoretical_capacity_confirmed BOOLEAN DEFAULT FALSE, nominal_capacity_mAh DOUBLE, nominal_capacity_source VARCHAR DEFAULT 'none', nominal_capacity_confirmed BOOLEAN DEFAULT FALSE, cell_role VARCHAR DEFAULT 'active', cell_role_confirmed BOOLEAN DEFAULT FALSE, reference_electrode VARCHAR DEFAULT '', reference_electrode_source VARCHAR DEFAULT 'none', reference_electrode_confirmed BOOLEAN DEFAULT FALSE, conflict_warnings_json VARCHAR, created_at VARCHAR NOT NULL, updated_at VARCHAR NOT NULL);
        CREATE TABLE experiment_members (experiment_id VARCHAR NOT NULL, dataset_id VARCHAR NOT NULL, sequence_order INTEGER, is_canonical BOOLEAN DEFAULT TRUE, is_duplicate BOOLEAN DEFAULT FALSE, duplicate_of_id VARCHAR, linking_score DOUBLE DEFAULT 0.0, score_breakdown_json VARCHAR, time_offset_s DOUBLE DEFAULT 0.0, cycle_offset INTEGER DEFAULT 0, half_cycle_offset INTEGER DEFAULT 0, step_index_offset INTEGER DEFAULT 0, PRIMARY KEY (experiment_id, dataset_id));
        CREATE TABLE datasets (dataset_id VARCHAR PRIMARY KEY, name VARCHAR NOT NULL, technique VARCHAR DEFAULT 'unknown', instrument VARCHAR DEFAULT 'unknown', source_filename VARCHAR, file_hash VARCHAR, sample_id VARCHAR, batch_id VARCHAR, first_half_cycle VARCHAR DEFAULT 'charge', voltage_dtype VARCHAR DEFAULT 'float32', current_dtype VARCHAR DEFAULT 'float32', header_extra_json VARCHAR, parser_warnings_json VARCHAR, tags VARCHAR, notes VARCHAR, is_merged BOOLEAN DEFAULT FALSE, created_at VARCHAR NOT NULL, updated_at VARCHAR NOT NULL);
        CREATE TABLE timeseries (dataset_id VARCHAR NOT NULL, row_index BIGINT NOT NULL, time_s DOUBLE, voltage_V FLOAT, current_A FLOAT, step_index BIGINT, step_type VARCHAR, half_cycle BIGINT, cycle BIGINT, temperature_C DOUBLE, PRIMARY KEY (dataset_id, row_index));
        CREATE TABLE mapping_profiles (profile_id VARCHAR PRIMARY KEY, name VARCHAR NOT NULL, format_json VARCHAR NOT NULL, created_at VARCHAR NOT NULL);
        INSERT INTO app_meta (key, value) VALUES ('schema_version', '6');
    """)
    con.close()

    # Open with ProjectDatabase -> triggers backup and migration
    db = ProjectDatabase.open(db_path)
    assert db.migration_message is not None
    assert f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message

    # Check backup file
    backups = list(tmp_path.glob("v6_project.v6_*.bak.batdb"))
    assert len(backups) == 1
    assert backups[0].stat().st_size > 0

    # Check version in app_meta
    v = db.connection.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()[0]
    assert int(v) == CURRENT_SCHEMA_VERSION

    # Check EIS tables were created
    tables = [r[0] for r in db.connection.execute("SELECT table_name FROM duckdb_tables()").fetchall()]
    assert "eis_spectra" in tables
    assert "eis_points" in tables

    db.close()


def test_catalog_eis_save_and_read(tmp_path: Path):
    """Test saving and reading EIS spectra and frequency points with derived columns."""
    db_path = tmp_path / "eis_catalog.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    # 1. Create a dataset and experiment
    ds_id = "ds_peis_01"
    catalog.create_dataset(
        DatasetMetadata(dataset_id=ds_id, name="PEIS Sweep 1", technique="peis", instrument="biologic")
    )
    exp_id = "EXP-0001"
    catalog.create_experiment(name="Cell A", experiment_id=exp_id)
    catalog.link_dataset_to_experiment(exp_id, ds_id, sequence_order=1)

    # 2. Prepare spectrum metadata
    spectrum = EISSpectrum(
        spectrum_id="spec_01_0",
        dataset_id=ds_id,
        spectrum_index=0,
        cycle=1,
        time_s=120.5,
        e_dc_V=3.85,
        i_dc_A=0.0,
        point_count=3,
        freq_min_Hz=0.1,
        freq_max_Hz=100000.0,
    )

    # 3. Points DataFrame with known values
    # Point 0: Z' = 50, -Z'' = 0 -> |Z| = 50, phase = 0 deg
    # Point 1: Z' = 50, -Z'' = 50 -> Z'' = -50 -> |Z| = 50*sqrt(2) ~ 70.7107, phase = -45 deg
    # Point 2: Z' = 0, -Z'' = 100 -> Z'' = -100 -> |Z| = 100, phase = -90 deg
    points_df = pd.DataFrame(
        {
            "point_index": [0, 1, 2],
            "freq_Hz": [100000.0, 1000.0, 0.1],
            "z_re_Ohm": [50.0, 50.0, 0.0],
            "minus_z_im_Ohm": [0.0, 50.0, 100.0],
            "z_we_ce_re": [50.0, 50.0, 0.0],
            "minus_z_we_ce_im": [0.0, 50.0, 100.0],
        }
    )

    catalog.save_eis_spectrum(spectrum, points_df)

    # 4. Fetch spectrum metadata
    spectra_ds = catalog.get_dataset_eis_spectra(ds_id)
    assert len(spectra_ds) == 1
    assert spectra_ds[0].spectrum_id == "spec_01_0"
    assert spectra_ds[0].point_count == 3
    assert pytest.approx(spectra_ds[0].e_dc_V, abs=1e-4) == 3.85

    spectra_exp = catalog.get_experiment_eis_spectra(exp_id)
    assert len(spectra_exp) == 1
    assert spectra_exp[0].spectrum_id == "spec_01_0"

    # 5. Fetch points and verify derived columns
    pts = catalog.get_eis_points("spec_01_0")
    assert len(pts) == 3
    assert Z_IM_COL in pts.columns
    assert Z_MOD_COL in pts.columns
    assert PHASE_COL in pts.columns

    # Check Point 0: 50 + j0
    assert pytest.approx(pts.loc[0, Z_RE_COL], abs=1e-4) == 50.0
    assert pytest.approx(pts.loc[0, MINUS_Z_IM_COL], abs=1e-4) == 0.0
    assert pytest.approx(pts.loc[0, Z_IM_COL], abs=1e-4) == 0.0
    assert pytest.approx(pts.loc[0, Z_MOD_COL], abs=1e-4) == 50.0
    assert pytest.approx(pts.loc[0, PHASE_COL], abs=1e-4) == 0.0

    # Check Point 1: 50 - j50
    assert pytest.approx(pts.loc[1, Z_RE_COL], abs=1e-4) == 50.0
    assert pytest.approx(pts.loc[1, MINUS_Z_IM_COL], abs=1e-4) == 50.0
    assert pytest.approx(pts.loc[1, Z_IM_COL], abs=1e-4) == -50.0
    assert pytest.approx(pts.loc[1, Z_MOD_COL], abs=1e-4) == 50.0 * np.sqrt(2)
    assert pytest.approx(pts.loc[1, PHASE_COL], abs=1e-4) == -45.0

    # Check Point 2: 0 - j100
    assert pytest.approx(pts.loc[2, Z_RE_COL], abs=1e-4) == 0.0
    assert pytest.approx(pts.loc[2, MINUS_Z_IM_COL], abs=1e-4) == 100.0
    assert pytest.approx(pts.loc[2, Z_IM_COL], abs=1e-4) == -100.0
    assert pytest.approx(pts.loc[2, Z_MOD_COL], abs=1e-4) == 100.0
    assert pytest.approx(pts.loc[2, PHASE_COL], abs=1e-4) == -90.0

    # 6. Fetch experiment points
    exp_pts = catalog.get_experiment_eis_points(exp_id)
    assert len(exp_pts) == 3
    assert "dataset_id" in exp_pts.columns
    assert "spectrum_index" in exp_pts.columns

    # 7. Test Compact preserves EIS tables, constraints, and data
    sz_before, sz_after = db.compact()
    assert sz_before > 0
    assert sz_after > 0

    # Verify constraints still present after compact
    constraints = db.connection.execute(
        "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
    ).fetchall()
    pk_map = {r[0]: (r[1], sorted(r[2])) for r in constraints if r[1] == "PRIMARY KEY"}
    assert pk_map.get("eis_spectra") == ("PRIMARY KEY", ["spectrum_id"])
    assert pk_map.get("eis_points") == ("PRIMARY KEY", ["point_index", "spectrum_id"])

    # Verify data intact after compact
    pts_after = catalog.get_eis_points("spec_01_0")
    assert len(pts_after) == 3
    assert pytest.approx(pts_after.loc[1, Z_MOD_COL], abs=1e-4) == 50.0 * np.sqrt(2)

    # 8. Test dataset deletion cascades to EIS tables
    catalog.delete_dataset(ds_id, confirm=True)
    assert len(catalog.get_dataset_eis_spectra(ds_id)) == 0
    assert len(catalog.get_eis_points("spec_01_0")) == 0
    remaining_spectra = db.connection.execute("SELECT count(*) FROM eis_spectra").fetchone()[0]
    remaining_points = db.connection.execute("SELECT count(*) FROM eis_points").fetchone()[0]
    assert remaining_spectra == 0
    assert remaining_points == 0

    db.close()
