"""Tests for Phase 8e.3: Experiment Description and Disambiguation.

Per Phase 8e.3 / Rule 18:
1. Description field: store filename segment between batch token and cell ID
   (excluding leading date and trailing __NN_TECH_Cxx) verbatim, stripping leading/trailing '_' or '-'.
   Empty segment -> empty description.
2. Display: library rows, compare chips and plot legends show 'B22 · ZQ6 · <description>'
   (ellipsis in UI, full text on hover).
   If two experiments still have identical labels, append start date, then EXP id.
3. Linking: files with same batch + cell ID but different description must NOT be merged,
   even with same date and channel. Hard constraint, not a score.
4. Existing projects: on migration, fill description from each experiment's stored source filenames.
   Backup created before migration.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb

from kabal.core.linking import (
    disambiguate_experiment_labels,
    extract_filename_metadata,
    format_experiment_display_name,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION
from kabal.storage.service import ImportService
from kabal.ui.plot_style import format_plot_legend_name

# =====================================================================
# 1. Filename Description Extraction Tests
# =====================================================================


def test_extract_filename_description_real_files():
    """Verify description extracted between batch and cell ID from real test files."""
    fn_ses = "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    meta_ses = extract_filename_metadata(fn_ses)
    assert meta_ses["batch"] == "B24"
    assert meta_ses["cell_id"] == "XCL08"
    assert meta_ses["description"] == "CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite"

    fn_mac = "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    meta_mac = extract_filename_metadata(fn_mac)
    assert meta_mac["batch"] == "B25"
    assert meta_mac["cell_id"] == "ZQ3"
    assert meta_mac["description"] == "TiS2only_Cyc_0p05C"


def test_extract_filename_description_edge_cases():
    """Verify description stripping and empty segment cases."""
    # Empty segment between batch and cell ID
    meta1 = extract_filename_metadata("2026-01-01_B22_ZQ6__01_OCV_C01.mpr")
    assert meta1["batch"] == "B22"
    assert meta1["cell_id"] == "ZQ6"
    assert meta1["description"] == ""

    # Short description
    meta2 = extract_filename_metadata("B22_1-1M_ZQ6__01_OCV_C01.mpr")
    assert meta2["batch"] == "B22"
    assert meta2["cell_id"] == "ZQ6"
    assert meta2["description"] == "1-1M"

    # Stripping leading/trailing underscores and hyphens
    meta3 = extract_filename_metadata("2026_B22__-1-3M-_-__ZQ6__02_PEIS_C01.mpr")
    assert meta3["batch"] == "B22"
    assert meta3["cell_id"] == "ZQ6"
    assert meta3["description"] == "1-3M"

    # Missing batch
    meta4 = extract_filename_metadata("2026-01-01_Cell_ZQ6__01_OCV_C01.mpr")
    assert meta4["batch"] is None
    assert meta4["cell_id"] == "ZQ6"
    assert meta4["description"] == ""

    # Missing cell ID
    meta5 = extract_filename_metadata("2026-01-01_B22_sample_file__01_OCV_C01.mpr")
    assert meta5["batch"] == "B22"
    assert meta5["cell_id"] is None
    assert meta5["description"] == ""


# =====================================================================
# 2. Display Label Formatting and Disambiguation Tests
# =====================================================================


def test_format_experiment_display_name_with_description():
    """Verify format_experiment_display_name incorporates description."""
    assert format_experiment_display_name(batch="B22", cell_id="ZQ6", description="1-1M") == "B22 · ZQ6 · 1-1M"
    assert format_experiment_display_name(batch="B22", cell_id="ZQ6", description="") == "B22 · ZQ6"
    assert (
        format_experiment_display_name(notebook_id="NB42", batch="B22", cell_id="ZQ6", description="1-1M")
        == "NB42 · B22 · ZQ6 · 1-1M"
    )


def test_disambiguate_experiment_labels():
    """Verify disambiguation: base label only when unique, append description only on collision."""
    # 1. Unique base labels -> no description appended
    unique_exps = [
        {"experiment_id": "EXP-010", "batch": "B24", "cell_id": "XCL08", "description": "CTRL"},
        {"experiment_id": "EXP-011", "batch": "B25", "cell_id": "ZQ3", "description": "TiS2"},
    ]
    u_labels = disambiguate_experiment_labels(unique_exps)
    assert u_labels["EXP-010"] == "B24 · XCL08"
    assert u_labels["EXP-011"] == "B25 · ZQ3"

    # 2. Collision on batch + cell_id -> append description (truncated to ~24 chars with ellipsis)
    exps = [
        {
            "experiment_id": "EXP-001",
            "batch": "B22",
            "cell_id": "ZQ6",
            "description": "1-1M",
            "start_date": "2026-09-22",
        },
        {
            "experiment_id": "EXP-002",
            "batch": "B22",
            "cell_id": "ZQ6",
            "description": "1-3M",
            "start_date": "2026-09-22",
        },
        {
            "experiment_id": "EXP-003",
            "batch": "B22",
            "cell_id": "ZQ6",
            "description": "1-1M",
            "start_date": "2026-09-23",
        },
        {
            "experiment_id": "EXP-004",
            "batch": "B22",
            "cell_id": "ZQ6",
            "description": "1-1M",
            "start_date": "2026-09-23",
        },
    ]

    labels = disambiguate_experiment_labels(exps)

    # EXP-002 is unique by base label + description
    assert labels["EXP-002"] == "B22 · ZQ6 · 1-3M"

    # EXP-001 shared base label and description with EXP-003 and EXP-004, but has unique date 2026-09-22
    assert labels["EXP-001"] == "B22 · ZQ6 · 1-1M · 2026-09-22"

    # EXP-003 and EXP-004 share both base label, description and start date 2026-09-23 -> disambiguated with EXP id
    assert labels["EXP-003"] == "B22 · ZQ6 · 1-1M · 2026-09-23 · EXP-003"
    assert labels["EXP-004"] == "B22 · ZQ6 · 1-1M · 2026-09-23 · EXP-004"

    # 3. Description truncation when > 24 characters
    long_desc_exps = [
        {"experiment_id": "EXP-L1", "batch": "B22", "cell_id": "ZQ6", "description": "CTRL_FOR_1-1M-V2S3-Li2S_long"},
        {"experiment_id": "EXP-L2", "batch": "B22", "cell_id": "ZQ6", "description": "OTHER_DESC_1234567890123456"},
    ]
    l_labels = disambiguate_experiment_labels(long_desc_exps)
    assert l_labels["EXP-L1"] == "B22 · ZQ6 · CTRL_FOR_1-1M-V2S3-Li2S…"
    assert len("CTRL_FOR_1-1M-V2S3-Li2S…") == 24


def test_disambiguate_experiment_labels_no_date():
    """Verify disambiguation when start_date is missing."""
    exps = [
        {"experiment_id": "EXP-A", "batch": "B22", "cell_id": "ZQ6", "description": ""},
        {"experiment_id": "EXP-B", "batch": "B22", "cell_id": "ZQ6", "description": ""},
    ]
    labels = disambiguate_experiment_labels(exps)
    assert labels["EXP-A"] == "B22 · ZQ6 · EXP-A"
    assert labels["EXP-B"] == "B22 · ZQ6 · EXP-B"


def test_plot_legend_ellipsis():
    """Legend names (Phase 12b review e): up to 32 characters on one line; a longer display name wraps onto a second line at a
    separator instead of being cut; only a name longer than two lines ends with an ellipsis."""
    short_name = "B22 · ZQ6 · 1-1M"
    assert format_plot_legend_name(short_name) == short_name

    long_name = "B22 · ZQ6 · CTRL_FOR_1-1M-V2S3-Li2S_0p05C"
    wrapped = format_plot_legend_name(long_name)
    assert "<br>" in wrapped and "…" not in wrapped
    assert all(len(line) <= 32 for line in wrapped.split("<br>"))
    assert wrapped.replace("<br>", " ").split() == long_name.split() or wrapped.replace("<br>", "") == long_name

    very_long = "X" * 40 + "_" + "Y" * 60
    cut = format_plot_legend_name(very_long)
    assert cut.endswith("…") and len(cut.split("<br>")[1]) == 32


# =====================================================================
# 3. Linking Hard Constraint Test (Requirement 3)
# =====================================================================


def test_linking_hard_constraint_different_descriptions(tmp_path: Path):
    """Verify files with same batch + cell ID but different description are NOT merged.

    Hard constraint per Rule 18:
    Copy real test files to tmp_path under names differing only in description segment
    (e.g. '..._1-1M_...' vs '..._1-3M_...') and import together; assert 2 experiments.
    Never modify tests/data.
    """
    src_ocv = Path(
        "tests/data/2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr"
    )
    src_peis = Path(
        "tests/data/2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__02_PEIS_C04.mpr"
    )

    assert src_ocv.exists()
    assert src_peis.exists()

    # Create tmp copies: two files with '1-1M' and one file with '1-3M'
    f1 = tmp_path / "2026_9_22_Cyc_B24_1-1M_XCL08__01_OCV_C04.mpr"
    f2 = tmp_path / "2026_9_22_Cyc_B24_1-1M_XCL08__02_PEIS_C04.mpr"
    f3 = tmp_path / "2026_9_22_Cyc_B24_1-3M_XCL08__01_OCV_C04.mpr"

    shutil.copy2(src_ocv, f1)
    shutil.copy2(src_peis, f2)
    shutil.copy2(src_ocv, f3)

    db_file = tmp_path / "linking_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)

    # Import all 3 files together
    res = service.import_files([f1, f2, f3])

    # Assert exactly 2 experiments created: f1 + f2 in one experiment, f3 in a separate experiment
    assert len(res.imported_experiment_ids) == 2, (
        f"Expected 2 experiments, got {len(res.imported_experiment_ids)}: {res.imported_experiment_ids}"
    )

    exps = [service.catalog.get_experiment(eid) for eid in res.imported_experiment_ids]
    descriptions = {e["description"] for e in exps if e}
    assert descriptions == {"1-1M", "1-3M"}

    # Verify members
    exp_1m = next(e for e in exps if e["description"] == "1-1M")
    exp_3m = next(e for e in exps if e["description"] == "1-3M")

    m_1m = service.catalog.get_experiment_members(exp_1m["experiment_id"])
    m_3m = service.catalog.get_experiment_members(exp_3m["experiment_id"])

    assert len(m_1m) == 2  # OCV + PEIS merged into 1-1M experiment
    assert len(m_3m) == 1  # OCV in 1-3M experiment


# =====================================================================
# 4. Schema Migration v2 -> v3 with Backup (Requirement 4)
# =====================================================================


def _create_v2_database(db_path: Path) -> None:
    """Create a raw database with Schema Version 2."""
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
        start_date_source VARCHAR DEFAULT 'none',
        start_date_confirmed BOOLEAN DEFAULT FALSE,
        merged_dataset_id VARCHAR,
        link_confidence DOUBLE DEFAULT 0.0,
        is_ambiguous BOOLEAN DEFAULT FALSE,
        notes VARCHAR,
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
        reference_electrode VARCHAR DEFAULT '',
        reference_electrode_source VARCHAR DEFAULT 'none',
        reference_electrode_confirmed BOOLEAN DEFAULT FALSE,
        conflict_warnings_json VARCHAR,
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
        header_extra VARCHAR,
        parser_warnings VARCHAR,
        first_half_cycle VARCHAR,
        start_date VARCHAR,
        t_start_s DOUBLE,
        t_end_s DOUBLE,
        imported_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
    CREATE TABLE timeseries (
        dataset_id VARCHAR NOT NULL,
        row_index INTEGER NOT NULL,
        time_s DOUBLE NOT NULL,
        voltage_V DOUBLE NOT NULL,
        current_A DOUBLE NOT NULL,
        capacity_Ah DOUBLE NOT NULL,
        cycle INTEGER DEFAULT 1,
        half_cycle INTEGER DEFAULT 1,
        PRIMARY KEY (dataset_id, row_index)
    );
    CREATE TABLE mapping_profiles (
        profile_id VARCHAR PRIMARY KEY,
        instrument VARCHAR NOT NULL,
        delimiter VARCHAR,
        skip_rows INTEGER,
        header_row INTEGER,
        columns_mapping VARCHAR,
        created_at VARCHAR NOT NULL
    );
    """)

    con.execute("INSERT INTO app_meta (key, value) VALUES ('schema_version', '2')")

    # Insert an existing experiment with a source filename containing a description
    src_fn = "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr"
    con.execute("""
        INSERT INTO experiments (
            experiment_id, name, base_name, batch, cell_id, created_at, updated_at
        ) VALUES (
            'EXP-0001', 'B24 · XCL08', '2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08',
            'B24', 'XCL08', '2026-09-22T00:00:00Z', '2026-09-22T00:00:00Z'
        )
    """)
    con.execute(
        """
        INSERT INTO datasets (
            dataset_id, name, source_filename, imported_at, updated_at
        ) VALUES (
            'ds-1', 'OCV', ?, '2026-09-22T00:00:00Z', '2026-09-22T00:00:00Z'
        )
    """,
        [src_fn],
    )
    con.execute("""
        INSERT INTO experiment_members (
            experiment_id, dataset_id, sequence_order
        ) VALUES (
            'EXP-0001', 'ds-1', 1
        )
    """)
    con.close()


def test_migration_v2_to_v3_with_backup(tmp_path: Path):
    """Verify v2 -> v3 migration creates backup and backfills description from stored filename."""
    db_file = tmp_path / "project_v2.batdb"
    _create_v2_database(db_file)

    # Open with ProjectDatabase -> automatically creates backup before running migration
    db = ProjectDatabase.open(db_file)

    # 1. Assert backup was created
    backup_file = tmp_path / "project_v2.v2.bak.batdb"
    assert backup_file.exists(), f"Backup file {backup_file} was not created!"

    # 2. Assert schema version upgraded to CURRENT_SCHEMA_VERSION
    assert db.get_meta("schema_version") == str(CURRENT_SCHEMA_VERSION)

    # 3. Assert description was backfilled from source_filename and name is NOT rewritten
    catalog = CatalogManager(db)
    exp = catalog.get_experiment("EXP-0001")
    assert exp is not None
    assert exp["description"] == "CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite"
    assert exp["name"] == "B24 · XCL08"
    db.close()


def test_migration_preserves_user_edited_name(tmp_path: Path):
    """Verify migration v2 -> v3 preserves a user-edited experiment name."""
    db_file = tmp_path / "custom_name_project.batdb"
    _create_v2_database(db_file)

    # User edited experiment name in v2 before migration
    con = duckdb.connect(str(db_file))
    con.execute("UPDATE experiments SET name = 'Custom Cell Name Edited By User' WHERE experiment_id = 'EXP-0001'")
    con.close()

    # Open with ProjectDatabase -> triggers migration
    db = ProjectDatabase.open(db_file)
    catalog = CatalogManager(db)
    exp = catalog.get_experiment("EXP-0001")
    assert exp is not None
    assert exp["name"] == "Custom Cell Name Edited By User"
    assert exp["description"] == "CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite"
    db.close()


# =====================================================================
# 5. Metadata Sheet Persistence Tests
# =====================================================================


def test_metadata_sheet_description_edit(tmp_path: Path):
    """Verify description is editable and persisted in catalog."""
    db_file = tmp_path / "editor_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)

    exp_id = catalog.create_experiment(
        batch="B22",
        cell_id="ZQ6",
        description="1-1M",
    )
    exp = catalog.get_experiment(exp_id)
    assert exp["description"] == "1-1M"

    # User edits description
    catalog.update_experiment(exp_id, description="1-3M-custom")
    updated_exp = catalog.get_experiment(exp_id)
    assert updated_exp["description"] == "1-3M-custom"
