"""DuckDB schema definitions, table initialization, and migration management.

Per PRD Section 8.1 and Section 8.2:
- Single portable .batdb project file.
- Strict schema with app_meta, raw_files, batches, samples, experiments,
  experiment_members, datasets, timeseries, and mapping_profiles.
- timeseries table is keyed by (dataset_id, row_index) with an index on dataset_id
  to accommodate duplicate timestamps from instruments.
- Migration runner ensures forward-compatibility and version verification from day one.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import duckdb

CURRENT_SCHEMA_VERSION = 3


class DatabaseVersionError(Exception):
    """Raised when the database schema version is incompatible with the application."""


SCHEMA_TABLE_STATEMENTS = [
    # 1. Application metadata (key-value store)
    """
    CREATE TABLE IF NOT EXISTS app_meta (
        key VARCHAR PRIMARY KEY,
        value VARCHAR
    );
    """,
    # 2. Raw files storage for lossless reprocessing
    """
    CREATE TABLE IF NOT EXISTS raw_files (
        file_hash VARCHAR PRIMARY KEY,
        filename VARCHAR NOT NULL,
        filesize_bytes BIGINT NOT NULL,
        file_blob BLOB NOT NULL,
        imported_at VARCHAR NOT NULL
    );
    """,
    # 3. Batches
    """
    CREATE TABLE IF NOT EXISTS batches (
        batch_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        description VARCHAR,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
    """,
    # 4. Samples
    """
    CREATE TABLE IF NOT EXISTS samples (
        sample_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        cell_role VARCHAR DEFAULT 'active',
        composite_mass_g DOUBLE,
        active_fraction DOUBLE DEFAULT 1.0,
        area_cm2 DOUBLE,
        tags VARCHAR,
        notes VARCHAR,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
    """,
    # 5. Experiments (Single physical cell definition & metadata)
    """
    CREATE TABLE IF NOT EXISTS experiments (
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
        description VARCHAR DEFAULT '',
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
    """,
    # 6. Experiment members (single source of truth for membership)
    """
    CREATE TABLE IF NOT EXISTS experiment_members (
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
    """,
    # 7. Datasets metadata entity (File-level artifacts and header evidence only)
    """
    CREATE TABLE IF NOT EXISTS datasets (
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
    """,
    # 8. Timeseries rows
    """
    CREATE TABLE IF NOT EXISTS timeseries (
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
    """,
    # 9. Mapping profiles (reserved for deferred generic importer)
    """
    CREATE TABLE IF NOT EXISTS mapping_profiles (
        profile_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        format_json VARCHAR NOT NULL,
        created_at VARCHAR NOT NULL
    );
    """,
]

SCHEMA_INDEX_STATEMENTS = [
    "CREATE INDEX IF NOT EXISTS idx_timeseries_dataset_id ON timeseries(dataset_id);",
    "CREATE INDEX IF NOT EXISTS idx_datasets_sample_id ON datasets(sample_id);",
    "CREATE INDEX IF NOT EXISTS idx_datasets_batch_id ON datasets(batch_id);",
    "CREATE INDEX IF NOT EXISTS idx_datasets_file_hash ON datasets(file_hash);",
    "CREATE INDEX IF NOT EXISTS idx_exp_members_dataset_id ON experiment_members(dataset_id);",
    "CREATE INDEX IF NOT EXISTS idx_experiments_notebook_id ON experiments(notebook_id);",
]


def init_database_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Execute DDL statements to create tables and indexes."""
    for stmt in SCHEMA_TABLE_STATEMENTS:
        con.execute(stmt)
    for stmt in SCHEMA_INDEX_STATEMENTS:
        con.execute(stmt)
    # Ensure reference electrode and start date columns exist on existing databases
    for col, dflt, col_type in [
        ("reference_electrode", "''", "VARCHAR"),
        ("reference_electrode_source", "'none'", "VARCHAR"),
        ("reference_electrode_confirmed", "FALSE", "BOOLEAN"),
        ("start_date_source", "'none'", "VARCHAR"),
        ("start_date_confirmed", "FALSE", "BOOLEAN"),
    ]:
        try:
            con.execute(f"ALTER TABLE experiments ADD COLUMN IF NOT EXISTS {col} {col_type} DEFAULT {dflt}")
        except duckdb.Error:
            pass


# Registry of schema migrations: maps starting version (e.g., 1) to migration callable
MIGRATIONS: dict[int, Callable[[duckdb.DuckDBPyConnection], None]] = {}


def register_migration(
    from_version: int,
) -> Callable[[Callable[[duckdb.DuckDBPyConnection], None]], Callable[[duckdb.DuckDBPyConnection], None]]:
    """Decorator to register a migration function from a specific schema version."""
    def decorator(
        fn: Callable[[duckdb.DuckDBPyConnection], None],
    ) -> Callable[[duckdb.DuckDBPyConnection], None]:
        MIGRATIONS[from_version] = fn
        return fn

    return decorator


def _resolve_migration_field(
    members: list[dict[str, Any]],
    conflict_warnings: list[str],
    val_key: str,
    conf_key: str,
    _src_key: str,
    label: str,
    default_val: Any = None,
) -> tuple[Any, str, bool]:
    if not members:
        return default_val, "none", False

    # 1. Check user confirmed values
    confirmed_entries = [
        (m.get("source_filename") or m["dataset_id"], m[val_key])
        for m in members
        if val_key in m and m[val_key] is not None and bool(m.get(conf_key))
    ]
    if confirmed_entries:
        unique_vals = list({val for _, val in confirmed_entries})
        if len(unique_vals) == 1:
            return unique_vals[0], "user", True
        else:
            details = ", ".join(f"{fn}: {v}" for fn, v in confirmed_entries)
            conflict_warnings.append(f"{label} conflict among confirmed values: {details}")
            return unique_vals[0], "conflict", False

    # 2. Check unconfirmed file values
    file_entries = [
        (m.get("source_filename") or m["dataset_id"], m[val_key])
        for m in members
        if val_key in m and m[val_key] is not None
    ]
    if file_entries:
        unique_vals = list({val for _, val in file_entries})
        if len(unique_vals) == 1:
            return unique_vals[0], "file", False
        else:
            details = ", ".join(f"{fn}: {v}" for fn, v in file_entries)
            conflict_warnings.append(f"{label} conflict among member files: {details}")
            return unique_vals[0], "conflict", False

    return default_val, "none", False


@register_migration(1)
def migrate_v1_to_v2(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v1 to v2: move cell-level metadata to experiments.

    Per Phase 4 Part A:
    - Add cell-level columns to experiments.
    - Backfill from member datasets: prefer user-confirmed values; if member datasets
      have differing confirmed or file values, set field to conflict and record warning.
    - Drop cell-level columns from datasets (single source of truth).
    """
    import json

    # 1. Add cell metadata columns to experiments
    exp_cols = [
        "active_mass_g DOUBLE",
        "active_mass_source VARCHAR DEFAULT 'none'",
        "active_mass_confirmed BOOLEAN DEFAULT FALSE",
        "composite_mass_g DOUBLE",
        "composite_mass_source VARCHAR DEFAULT 'none'",
        "composite_mass_confirmed BOOLEAN DEFAULT FALSE",
        "active_fraction DOUBLE DEFAULT 1.0",
        "area_cm2 DOUBLE",
        "area_source VARCHAR DEFAULT 'none'",
        "area_confirmed BOOLEAN DEFAULT FALSE",
        "theoretical_capacity_mAh_g DOUBLE",
        "theoretical_capacity_source VARCHAR DEFAULT 'none'",
        "theoretical_capacity_confirmed BOOLEAN DEFAULT FALSE",
        "nominal_capacity_mAh DOUBLE",
        "nominal_capacity_source VARCHAR DEFAULT 'none'",
        "nominal_capacity_confirmed BOOLEAN DEFAULT FALSE",
        "cell_role VARCHAR DEFAULT 'active'",
        "cell_role_confirmed BOOLEAN DEFAULT FALSE",
        "conflict_warnings_json VARCHAR",
    ]
    for col_def in exp_cols:
        try:
            con.execute(f"ALTER TABLE experiments ADD COLUMN IF NOT EXISTS {col_def}")
        except duckdb.Error:
            pass

    # 2. Check if datasets table has old columns to migrate
    ds_cols_info = con.execute("PRAGMA table_info('datasets')").fetchall()
    ds_col_names = {c[1] for c in ds_cols_info}

    if "active_mass_g" in ds_col_names or "mass_confirmed" in ds_col_names:
        # Fetch all experiments
        experiments = con.execute("SELECT experiment_id FROM experiments").fetchall()
        for (exp_id,) in experiments:
            # Fetch member datasets
            mem_query = """
                SELECT d.*, s.cell_role as sample_cell_role
                FROM datasets d
                JOIN experiment_members em ON d.dataset_id = em.dataset_id
                LEFT JOIN samples s ON d.sample_id = s.sample_id
                WHERE em.experiment_id = ?
            """
            cursor = con.execute(mem_query, [exp_id])
            desc = [c[0] for c in cursor.description]
            members = [dict(zip(desc, row, strict=False)) for row in cursor.fetchall()]

            conflict_warnings: list[str] = []

            active_mass, mass_src, mass_conf = _resolve_migration_field(
                members, conflict_warnings, "active_mass_g", "mass_confirmed", "mass_source", "Active mass"
            )
            comp_mass, comp_src, comp_conf = _resolve_migration_field(
                members, conflict_warnings, "composite_mass_g", "mass_confirmed", "mass_source", "Composite mass"
            )
            act_frac, _frac_src, _frac_conf = _resolve_migration_field(
                members, conflict_warnings, "active_fraction", "mass_confirmed", "mass_source", "Active fraction", default_val=1.0
            )
            area, area_src, area_conf = _resolve_migration_field(
                members, conflict_warnings, "area_cm2", "area_confirmed", "area_source", "Electrode area"
            )
            theo, theo_src, theo_conf = _resolve_migration_field(
                members, conflict_warnings, "theoretical_capacity_mAh_g", "theoretical_capacity_confirmed", "theoretical_capacity_source", "Theoretical capacity"
            )
            nom, nom_src, nom_conf = _resolve_migration_field(
                members, conflict_warnings, "nominal_capacity_mAh", "nominal_capacity_confirmed", "nominal_capacity_source", "Nominal capacity"
            )

            role_val = "active"
            for m in members:
                if m.get("sample_cell_role"):
                    role_val = m["sample_cell_role"]
                    break
                elif m.get("cell_role"):
                    role_val = m["cell_role"]
                    break

            warn_json = json.dumps(conflict_warnings) if conflict_warnings else None

            con.execute(
                """
                UPDATE experiments SET
                    active_mass_g = ?, active_mass_source = ?, active_mass_confirmed = ?,
                    composite_mass_g = ?, composite_mass_source = ?, composite_mass_confirmed = ?,
                    active_fraction = ?,
                    area_cm2 = ?, area_source = ?, area_confirmed = ?,
                    theoretical_capacity_mAh_g = ?, theoretical_capacity_source = ?, theoretical_capacity_confirmed = ?,
                    nominal_capacity_mAh = ?, nominal_capacity_source = ?, nominal_capacity_confirmed = ?,
                    cell_role = ?, conflict_warnings_json = ?
                WHERE experiment_id = ?
                """,
                [
                    active_mass,
                    mass_src,
                    mass_conf,
                    comp_mass,
                    comp_src,
                    comp_conf,
                    act_frac,
                    area,
                    area_src,
                    area_conf,
                    theo,
                    theo_src,
                    theo_conf,
                    nom,
                    nom_src,
                    nom_conf,
                    role_val,
                    warn_json,
                    exp_id,
                ],
            )

        # 3. Drop cell-level columns from datasets (single source of truth)
        cols_to_drop = [
            "active_mass_g",
            "composite_mass_g",
            "active_fraction",
            "mass_type",
            "mass_source",
            "mass_confirmed",
            "theoretical_capacity_mAh_g",
            "theoretical_capacity_source",
            "theoretical_capacity_confirmed",
            "nominal_capacity_mAh",
            "nominal_capacity_source",
            "nominal_capacity_confirmed",
            "area_cm2",
        ]
        for c in cols_to_drop:
            try:
                con.execute(f"ALTER TABLE datasets DROP COLUMN IF EXISTS {c}")
            except duckdb.Error:
                pass


@register_migration(2)
def migrate_v2_to_v3(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v2 to v3: add experiment description.

    Per Phase 8e.3:
    - Add description column to experiments table.
    - Fill description from each experiment's stored source filenames.
    - Update experiment name/label with description.
    """
    from kabal.core.linking import extract_filename_metadata

    try:
        con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS description VARCHAR DEFAULT ''")
    except duckdb.Error:
        pass

    cursor = con.execute("SELECT experiment_id, batch, cell_id, notebook_id, name FROM experiments")
    desc_cols = [c[0] for c in cursor.description]
    experiments = [dict(zip(desc_cols, row, strict=False)) for row in cursor.fetchall()]

    for exp in experiments:
        exp_id = exp["experiment_id"]
        fn_rows = con.execute(
            """
            SELECT d.source_filename
            FROM datasets d
            JOIN experiment_members em ON d.dataset_id = em.dataset_id
            WHERE em.experiment_id = ?
            ORDER BY em.sequence_order
            """,
            [exp_id],
        ).fetchall()

        found_desc = ""
        for (src_fn,) in fn_rows:
            if src_fn:
                fn_meta = extract_filename_metadata(src_fn)
                fn_desc = fn_meta.get("description", "")
                if fn_desc:
                    found_desc = fn_desc
                    break

        con.execute(
            "UPDATE experiments SET description = ? WHERE experiment_id = ?",
            [found_desc, exp_id],
        )


def migrate_database(con: duckdb.DuckDBPyConnection) -> int:
    """Check database schema_version and run sequential migrations if needed.

    Returns:
        Current (or updated) schema version integer.

    Raises:
        DatabaseVersionError: If the database schema version is newer than CURRENT_SCHEMA_VERSION.
    """
    # Verify app_meta exists
    table_check = con.execute(
        "SELECT count(*) FROM information_schema.tables WHERE table_name = 'app_meta'"
    ).fetchone()
    if not table_check or table_check[0] == 0:
        init_database_schema(con)
        return CURRENT_SCHEMA_VERSION

    row = con.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()
    if not row or not row[0]:
        db_version = 1
    else:
        try:
            db_version = int(row[0])
        except ValueError as e:
            raise DatabaseVersionError(f"Corrupt schema_version in app_meta: {row[0]}") from e

    if db_version > CURRENT_SCHEMA_VERSION:
        raise DatabaseVersionError(
            f"Database schema version {db_version} is newer than application schema version "
            f"{CURRENT_SCHEMA_VERSION}. Please update Kabal to open this project."
        )

    # Apply registered migrations sequentially
    while db_version < CURRENT_SCHEMA_VERSION:
        if db_version not in MIGRATIONS:
            raise DatabaseVersionError(
                f"No migration registered to upgrade from schema version {db_version} to {db_version + 1}."
            )
        MIGRATIONS[db_version](con)
        db_version += 1
        con.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('schema_version', ?)",
            [str(db_version)],
        )

    return db_version
