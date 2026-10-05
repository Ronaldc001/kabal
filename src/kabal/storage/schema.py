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

import duckdb

CURRENT_SCHEMA_VERSION = 1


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
    # 5. Experiments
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
        channel VARCHAR,
        merged_dataset_id VARCHAR,
        link_confidence DOUBLE DEFAULT 0.0,
        is_ambiguous BOOLEAN DEFAULT FALSE,
        notes VARCHAR,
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
    # 7. Datasets metadata entity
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


# Registry of schema migrations: maps starting version (e.g., 1) to migration callable
MIGRATIONS: dict[int, Callable[[duckdb.DuckDBPyConnection], None]] = {}


def register_migration(from_version: int) -> Callable[[Callable[[duckdb.DuckDBPyConnection], None]], Callable[[duckdb.DuckDBPyConnection], None]]:
    """Decorator to register a migration function from a specific schema version."""
    def decorator(fn: Callable[[duckdb.DuckDBPyConnection], None]) -> Callable[[duckdb.DuckDBPyConnection], None]:
        MIGRATIONS[from_version] = fn
        return fn
    return decorator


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
