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

import logging
import re
from collections.abc import Callable
from typing import Any

import duckdb

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 20


class DatabaseVersionError(Exception):
    """Raised when the database schema version is incompatible with the application."""


#: DRT cache (Phase 9b.1). One row per (spectrum, method, parameter hash); dense curves as FLOAT[].
#: Lin-KK is computed on read and never stored (only the user's threshold lives in app_meta).
DRT_RESULTS_DDL = """
    CREATE TABLE IF NOT EXISTS drt_results (
        spectrum_id VARCHAR NOT NULL,
        method VARCHAR NOT NULL,
        param_hash VARCHAR NOT NULL,
        tau_s FLOAT[] NOT NULL,
        gamma_Ohm FLOAT[] NOT NULL,
        gamma_div10_Ohm FLOAT[],
        gamma_x10_Ohm FLOAT[],
        lambda_used DOUBLE NOT NULL,
        lambda_criterion VARCHAR NOT NULL,
        lambda_found BOOLEAN NOT NULL,
        criterion_direction VARCHAR,
        criterion_lambdas DOUBLE[],
        criterion_values DOUBLE[],
        r_inf_Ohm DOUBLE NOT NULL,
        l0_H DOUBLE NOT NULL,
        c0_F DOUBLE,
        c0_mode VARCHAR NOT NULL,
        c0_decision BOOLEAN NOT NULL,
        c0_info_json VARCHAR,
        kk_threshold_pct DOUBLE,
        excluded_count INTEGER NOT NULL DEFAULT 0,
        n_points INTEGER NOT NULL,
        f_min_Hz DOUBLE NOT NULL,
        f_max_Hz DOUBLE NOT NULL,
        epsilon DOUBLE NOT NULL,
        params_json VARCHAR NOT NULL,
        engine VARCHAR NOT NULL,
        engine_version VARCHAR NOT NULL,
        created_at VARCHAR NOT NULL,
        PRIMARY KEY (spectrum_id, method, param_hash)
    );
"""


#: User names of DRT peak tracks (Phase 9b.2). One row per named band of an experiment: the band is
#: ``log10_tau_center`` +- ``half_width_decade``; ``direction`` is 'both', 'discharge' or 'charge'.
DRT_TRACK_NAMES_DDL = """
    CREATE TABLE IF NOT EXISTS drt_track_names (
        experiment_id VARCHAR NOT NULL,
        direction VARCHAR NOT NULL DEFAULT 'both',
        log10_tau_center DOUBLE NOT NULL,
        half_width_decade DOUBLE NOT NULL DEFAULT 0.25,
        name VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL,
        PRIMARY KEY (experiment_id, direction, log10_tau_center)
    );
    """

#: Dashboards (Phase 10). A dashboard is an ordered flow grid of panels; a panel holds a PlotSpec (the recipe of one plot,
#: ``core/plotspec.py``) as canonical JSON text. ``kind`` and ``spec_version`` copy the JSON's fields so panels can be listed
#: and migrated without parsing; the panel title lives only in the ``title`` column. No foreign keys (like the rest of the
#: schema): ``DashboardStore.delete_dashboard`` removes the panels of a dashboard in one transaction.
DASHBOARDS_DDL = """
    CREATE TABLE IF NOT EXISTS dashboards (
        dashboard_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        description VARCHAR DEFAULT '',
        columns INTEGER NOT NULL DEFAULT 2,
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
"""

DASHBOARD_PANELS_DDL = """
    CREATE TABLE IF NOT EXISTS dashboard_panels (
        panel_id VARCHAR PRIMARY KEY,
        dashboard_id VARCHAR NOT NULL,
        position INTEGER NOT NULL,
        w INTEGER NOT NULL DEFAULT 1,
        h INTEGER NOT NULL DEFAULT 1,
        title VARCHAR,
        kind VARCHAR NOT NULL,
        spec_version INTEGER NOT NULL,
        spec_json VARCHAR NOT NULL,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
"""

DASHBOARD_PANELS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_dashboard_panels_dashboard_id ON dashboard_panels(dashboard_id);"
)

#: Publication figures (Phase 8d, schema v16; ``docs/phase_8d_figures_design.md`` section 10). ``figure_templates`` holds the project's
#: style templates (``core/figure_template.py``; the five built-ins are code, not rows); ``figures`` is created now for the composer
#: (step F4) so that v16 is one migration, and stays empty until then. No foreign keys: a figure keeps a snapshot of its template.
FIGURE_TEMPLATES_DDL = """
    CREATE TABLE IF NOT EXISTS figure_templates (
        template_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        template_version INTEGER NOT NULL,
        template_json VARCHAR NOT NULL,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
"""

FIGURES_DDL = """
    CREATE TABLE IF NOT EXISTS figures (
        figure_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0,
        template_id VARCHAR,
        template_snapshot_json VARCHAR NOT NULL,
        layout_json VARCHAR NOT NULL,
        figure_version INTEGER NOT NULL,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
"""


#: XPS (Phase 14a, schema v17; ``docs/phase_14_xps_design.md`` section 11). One row per acquisition (a PHI ``.spe``; a ``.pro`` depth
#: profile later, with ``n_cycles`` > 1). Like an XRD scan it belongs to a batch / sample and may link to an experiment. The original
#: bytes live in ``file_blob`` (NOT in ``raw_files``: the catalog's orphan clean-up removes raw files no dataset references). The
#: calibration is a stored choice (``calibration_json``); the points are never changed.
XPS_ACQUISITIONS_DDL = """
    CREATE TABLE IF NOT EXISTS xps_acquisitions (
        acq_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        batch VARCHAR,
        composition VARCHAR,
        experiment_id VARCHAR,
        state VARCHAR,
        potential_V DOUBLE,
        potential_source VARCHAR,
        position_id INTEGER,
        position_name VARCHAR,
        file_type VARCHAR NOT NULL,
        n_cycles INTEGER NOT NULL,
        acquired_date VARCHAR,
        source_filename VARCHAR,
        file_hash VARCHAR,
        file_format VARCHAR,
        parser_version VARCHAR,
        photon_energy_eV DOUBLE,
        source_label VARCHAR,
        calibration_json VARCHAR,
        meta_json VARCHAR,
        notes VARCHAR,
        file_blob BLOB,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL,
        sample_id VARCHAR
    );
"""

#: The acquired regions of an acquisition (``SpectralRegDef`` rows); ``raw_fields_json`` keeps the header values whose meaning is not verified.
XPS_REGIONS_DDL = """
    CREATE TABLE IF NOT EXISTS xps_regions (
        acq_id VARCHAR NOT NULL,
        region_index INTEGER NOT NULL,
        name VARCHAR NOT NULL,
        atomic_number INTEGER,
        n_points INTEGER NOT NULL,
        start_eV DOUBLE NOT NULL,
        step_eV DOUBLE NOT NULL,
        pass_energy_eV DOUBLE,
        raw_fields_json VARCHAR,
        PRIMARY KEY (acq_id, region_index)
    );
"""

#: Intensities in counts per second as stored, per region and cycle (one cycle for a single spectrum), with the stored binding energy.
XPS_POINTS_DDL = """
    CREATE TABLE IF NOT EXISTS xps_points (
        acq_id VARCHAR NOT NULL,
        region_index INTEGER NOT NULL,
        cycle_index INTEGER NOT NULL,
        point_index INTEGER NOT NULL,
        be_eV DOUBLE NOT NULL,
        intensity_cps DOUBLE NOT NULL,
        PRIMARY KEY (acq_id, region_index, cycle_index, point_index)
    );
"""


#: XRD (Phase 11, schema v11). A scan belongs to a batch / sample and needs no electrochemistry; the link to an experiment, the
#: potential and the timestamp are optional. ``processing_json`` holds the stored processing parameters (the results are
#: derived on read). ``wavelength_source`` is 'file', 'user' or 'none' (no wavelength: 2theta display only).
XRD_SCANS_DDL = """
    CREATE TABLE IF NOT EXISTS xrd_scans (
        scan_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        batch VARCHAR,
        sample_name VARCHAR,
        scan_type VARCHAR NOT NULL DEFAULT 'ex-situ',
        experiment_id VARCHAR,
        potential_V DOUBLE,
        potential_source VARCHAR,
        reference_electrode VARCHAR,
        acquired_at VARCHAR,
        source_filename VARCHAR,
        file_hash VARCHAR,
        file_format VARCHAR,
        parser_version VARCHAR,
        radiation VARCHAR,
        wavelength_ka1_A DOUBLE,
        wavelength_ka2_A DOUBLE,
        ka2_ka1_ratio DOUBLE,
        wavelength_source VARCHAR NOT NULL DEFAULT 'none',
        ratio_source VARCHAR DEFAULT 'none',
        two_theta_min DOUBLE,
        two_theta_max DOUBLE,
        step_deg DOUBLE,
        time_per_step_s DOUBLE,
        geometry VARCHAR DEFAULT 'unknown',
        n_points INTEGER NOT NULL,
        notes VARCHAR,
        meta_json VARCHAR,
        processing_json VARCHAR,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL,
        composition VARCHAR
    );
"""

XRD_POINTS_DDL = """
    CREATE TABLE IF NOT EXISTS xrd_points (
        scan_id VARCHAR NOT NULL,
        point_index INTEGER NOT NULL,
        two_theta_deg DOUBLE NOT NULL,
        intensity DOUBLE NOT NULL,
        esd DOUBLE,
        PRIMARY KEY (scan_id, point_index)
    );
"""

#: The project's phase library: a CIF text or a peak list (CSV text), kept as imported.
XRD_REFERENCES_DDL = """
    CREATE TABLE IF NOT EXISTS xrd_references (
        ref_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        source VARCHAR NOT NULL,
        source_filename VARCHAR,
        file_hash VARCHAR,
        content VARCHAR NOT NULL,
        created_at VARCHAR NOT NULL
    );
"""

#: Offsets (V vs Li+/Li) of the reference electrodes the user defined with "Other…"; the known ones live in ``core/reference_electrode.py``.
REFERENCE_OFFSETS_DDL = """
    CREATE TABLE IF NOT EXISTS reference_offsets (
        name VARCHAR PRIMARY KEY,
        offset_V DOUBLE NOT NULL
    );
"""

SCHEMA_TABLE_STATEMENTS = [
    # 1. Application metadata (key-value store)
    """
    CREATE TABLE IF NOT EXISTS app_meta (
        key VARCHAR PRIMARY KEY,
        value VARCHAR
    );
    """,
    # 2. Raw files storage metadata (no raw blobs stored per Phase 8h)
    """
    CREATE TABLE IF NOT EXISTS raw_files (
        file_hash VARCHAR PRIMARY KEY,
        filename VARCHAR NOT NULL,
        filesize_bytes BIGINT NOT NULL,
        mtime DOUBLE DEFAULT 0.0,
        first_n_fingerprint VARCHAR,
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
        updated_at VARCHAR NOT NULL,
        reference_electrode VARCHAR DEFAULT '',
        formulation_json VARCHAR DEFAULT ''
    );
    """,
    # 4. Samples
    """
    CREATE TABLE IF NOT EXISTS samples (
        sample_id VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        cell_role VARCHAR DEFAULT 'active',
        composite_mass_g DOUBLE,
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
        name_source VARCHAR DEFAULT 'none',
        name_confirmed BOOLEAN DEFAULT FALSE,
        base_name VARCHAR,
        batch VARCHAR,
        batch_source VARCHAR DEFAULT 'none',
        batch_confirmed BOOLEAN DEFAULT FALSE,
        cell_id VARCHAR,
        cell_id_source VARCHAR DEFAULT 'none',
        cell_id_confirmed BOOLEAN DEFAULT FALSE,
        composition VARCHAR DEFAULT '',
        composition_source VARCHAR DEFAULT 'none',
        composition_confirmed BOOLEAN DEFAULT FALSE,
        filename_c_rate DOUBLE,
        formulation_json VARCHAR DEFAULT '',
        rate_settings_json VARCHAR DEFAULT '',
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
        characteristic_mass_g DOUBLE,
        characteristic_mass_source VARCHAR DEFAULT 'none',
        characteristic_mass_confirmed BOOLEAN DEFAULT FALSE,
        composite_mass_g DOUBLE,
        composite_mass_source VARCHAR DEFAULT 'none',
        composite_mass_confirmed BOOLEAN DEFAULT FALSE,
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
        time_offset_s DOUBLE DEFAULT 0.0,
        cycle_offset INTEGER DEFAULT 0,
        half_cycle_offset INTEGER DEFAULT 0,
        step_index_offset INTEGER DEFAULT 0,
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
        voltage_dtype VARCHAR DEFAULT 'float32',
        current_dtype VARCHAR DEFAULT 'float32',
        header_extra_json VARCHAR,
        parser_warnings_json VARCHAR,
        tags VARCHAR,
        notes VARCHAR,
        is_merged BOOLEAN DEFAULT FALSE,
        created_at VARCHAR NOT NULL,
        updated_at VARCHAR NOT NULL
    );
    """,
    # 8. Timeseries rows (only core measurement and indexing columns; derived columns computed on read)
    """
    CREATE TABLE IF NOT EXISTS timeseries (
        dataset_id VARCHAR NOT NULL,
        row_index BIGINT NOT NULL,
        time_s DOUBLE,
        voltage_V FLOAT,
        current_A FLOAT,
        step_index BIGINT,
        step_type VARCHAR,
        half_cycle BIGINT,
        cycle BIGINT,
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
    # 10. EIS spectra (Potentio/Galvano Electrochemical Impedance Spectroscopy sweeps)
    """
    CREATE TABLE IF NOT EXISTS eis_spectra (
        spectrum_id VARCHAR PRIMARY KEY,
        dataset_id VARCHAR NOT NULL,
        spectrum_index INTEGER NOT NULL,
        cycle INTEGER,
        time_s DOUBLE,
        e_dc_V FLOAT,
        i_dc_A FLOAT,
        point_count INTEGER NOT NULL,
        freq_min_Hz FLOAT,
        freq_max_Hz FLOAT
    );
    """,
    # 11. EIS measurement points (Frequency domain impedance data)
    """
    CREATE TABLE IF NOT EXISTS eis_points (
        spectrum_id VARCHAR NOT NULL,
        point_index INTEGER NOT NULL,
        freq_Hz FLOAT NOT NULL,
        z_re_Ohm FLOAT NOT NULL,
        minus_z_im_Ohm FLOAT NOT NULL,
        z_we_ce_re FLOAT,
        minus_z_we_ce_im FLOAT,
        PRIMARY KEY (spectrum_id, point_index)
    );
    """,
    # 12. DRT result cache (Phase 9b.1)
    DRT_RESULTS_DDL,
    # 13. DRT track names (Phase 9b.2)
    DRT_TRACK_NAMES_DDL,
    # 14. Dashboards and their panels (Phase 10)
    DASHBOARDS_DDL,
    DASHBOARD_PANELS_DDL,
    # 15. XRD scans, points and the phase library (Phase 11)
    XRD_SCANS_DDL,
    XRD_POINTS_DDL,
    XRD_REFERENCES_DDL,
    # 16. Offsets of user-defined reference electrodes
    REFERENCE_OFFSETS_DDL,
    # 17. Publication figures: style templates and (from step F4) composed figures (Phase 8d)
    FIGURE_TEMPLATES_DDL,
    FIGURES_DDL,
    # 18. XPS acquisitions, regions and points (Phase 14a)
    XPS_ACQUISITIONS_DDL,
    XPS_REGIONS_DDL,
    XPS_POINTS_DDL,
]

SCHEMA_INDEX_STATEMENTS = [
    # Note: No secondary index on timeseries(dataset_id). Physical storage ordered by
    # (dataset_id, row_index) allows DuckDB zone-map block skipping to outperform ART indexes
    # while saving ~42% disk space.
    # Similarly, eis_points is physically ordered by (spectrum_id, point_index) without an ART index.
    "CREATE INDEX IF NOT EXISTS idx_datasets_sample_id ON datasets(sample_id);",
    "CREATE INDEX IF NOT EXISTS idx_datasets_batch_id ON datasets(batch_id);",
    "CREATE INDEX IF NOT EXISTS idx_datasets_file_hash ON datasets(file_hash);",
    "CREATE INDEX IF NOT EXISTS idx_exp_members_dataset_id ON experiment_members(dataset_id);",
    "CREATE INDEX IF NOT EXISTS idx_experiments_notebook_id ON experiments(notebook_id);",
    "CREATE INDEX IF NOT EXISTS idx_eis_spectra_dataset_id ON eis_spectra(dataset_id);",
    DASHBOARD_PANELS_INDEX,
]


def init_database_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Execute DDL statements to create tables and indexes."""
    for stmt in SCHEMA_TABLE_STATEMENTS:
        con.execute(stmt)
    for stmt in SCHEMA_INDEX_STATEMENTS:
        con.execute(stmt)
    # Ensure reference electrode, start date, and characteristic mass columns exist on existing databases
    for col, dflt, col_type in [
        ("reference_electrode", "''", "VARCHAR"),
        ("reference_electrode_source", "'none'", "VARCHAR"),
        ("reference_electrode_confirmed", "FALSE", "BOOLEAN"),
        ("start_date_source", "'none'", "VARCHAR"),
        ("start_date_confirmed", "FALSE", "BOOLEAN"),
        ("characteristic_mass_g", "NULL", "DOUBLE"),
        ("characteristic_mass_source", "'none'", "VARCHAR"),
        ("characteristic_mass_confirmed", "FALSE", "BOOLEAN"),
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
                members,
                conflict_warnings,
                "active_fraction",
                "mass_confirmed",
                "mass_source",
                "Active fraction",
                default_val=1.0,
            )
            area, area_src, area_conf = _resolve_migration_field(
                members, conflict_warnings, "area_cm2", "area_confirmed", "area_source", "Electrode area"
            )
            theo, theo_src, theo_conf = _resolve_migration_field(
                members,
                conflict_warnings,
                "theoretical_capacity_mAh_g",
                "theoretical_capacity_confirmed",
                "theoretical_capacity_source",
                "Theoretical capacity",
            )
            nom, nom_src, nom_conf = _resolve_migration_field(
                members,
                conflict_warnings,
                "nominal_capacity_mAh",
                "nominal_capacity_confirmed",
                "nominal_capacity_source",
                "Nominal capacity",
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


@register_migration(3)
def migrate_v3_to_v4(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v3 to v4: add characteristic mass and backfill empty metadata from raw .mpr.

    Per Phase 8e.2:
    - Add characteristic_mass_g, characteristic_mass_source, characteristic_mass_confirmed columns to experiments.
    - When stored raw .mpr is available in raw_files, backfill empty mass/area/capacity
      (AMBER, source='file', confirmed=False) without overwriting user values.
    """
    import io

    from kabal.core.parsers.biologic_mpr import extract_mpr_vmp_settings

    # 1. Add characteristic mass columns if not present
    for col, dflt, col_type in [
        ("characteristic_mass_g", "NULL", "DOUBLE"),
        ("characteristic_mass_source", "'none'", "VARCHAR"),
        ("characteristic_mass_confirmed", "FALSE", "BOOLEAN"),
    ]:
        try:
            con.execute(f"ALTER TABLE experiments ADD COLUMN IF NOT EXISTS {col} {col_type} DEFAULT {dflt}")
        except duckdb.Error:
            pass

    # 2. Query experiments that have any empty metadata field
    cursor = con.execute("""
        SELECT experiment_id,
               active_mass_g, active_mass_source, active_mass_confirmed,
               characteristic_mass_g, characteristic_mass_source, characteristic_mass_confirmed,
               area_cm2, area_source, area_confirmed,
               nominal_capacity_mAh, nominal_capacity_source, nominal_capacity_confirmed,
               theoretical_capacity_mAh_g, theoretical_capacity_source, theoretical_capacity_confirmed
        FROM experiments
    """)
    desc_cols = [c[0] for c in cursor.description]
    experiments = [dict(zip(desc_cols, row, strict=False)) for row in cursor.fetchall()]

    for exp in experiments:
        exp_id = exp["experiment_id"]

        need_active_mass = (exp.get("active_mass_g") is None) and not bool(exp.get("active_mass_confirmed"))
        need_char_mass = (exp.get("characteristic_mass_g") is None) and not bool(
            exp.get("characteristic_mass_confirmed")
        )
        need_area = (exp.get("area_cm2") is None) and not bool(exp.get("area_confirmed"))
        need_nom_cap = (exp.get("nominal_capacity_mAh") is None) and not bool(exp.get("nominal_capacity_confirmed"))
        need_theo_cap = (exp.get("theoretical_capacity_mAh_g") is None) and not bool(
            exp.get("theoretical_capacity_confirmed")
        )

        if not (need_active_mass or need_char_mass or need_area or need_nom_cap or need_theo_cap):
            continue

        raw_rows = con.execute(
            """
            SELECT rf.file_blob, rf.filename
            FROM datasets d
            JOIN experiment_members em ON d.dataset_id = em.dataset_id
            JOIN raw_files rf ON d.file_hash = rf.file_hash
            WHERE em.experiment_id = ?
            ORDER BY em.sequence_order
            """,
            [exp_id],
        ).fetchall()

        for file_blob, filename in raw_rows:
            if not filename or not filename.lower().endswith(".mpr") or not file_blob:
                continue

            extracted, _ = extract_mpr_vmp_settings(io.BytesIO(file_blob))
            if not extracted:
                continue

            updates: dict[str, Any] = {}
            if need_active_mass and extracted.get("active_mass_g") is not None:
                updates["active_mass_g"] = extracted["active_mass_g"]
                updates["active_mass_source"] = "file"
                updates["active_mass_confirmed"] = False
                need_active_mass = False

            if need_char_mass and extracted.get("characteristic_mass_g") is not None:
                updates["characteristic_mass_g"] = extracted["characteristic_mass_g"]
                updates["characteristic_mass_source"] = "file"
                updates["characteristic_mass_confirmed"] = False
                need_char_mass = False

            if need_area and extracted.get("area_cm2") is not None:
                updates["area_cm2"] = extracted["area_cm2"]
                updates["area_source"] = "file"
                updates["area_confirmed"] = False
                need_area = False

            if need_nom_cap and extracted.get("battery_capacity_mAh") is not None:
                updates["nominal_capacity_mAh"] = extracted["battery_capacity_mAh"]
                updates["nominal_capacity_source"] = "file"
                updates["nominal_capacity_confirmed"] = False
                need_nom_cap = False

            if need_theo_cap:
                act_m = updates.get("active_mass_g", exp.get("active_mass_g"))
                nom_c = updates.get("nominal_capacity_mAh", exp.get("nominal_capacity_mAh"))
                if act_m and nom_c and act_m > 0:
                    updates["theoretical_capacity_mAh_g"] = nom_c / act_m
                    updates["theoretical_capacity_source"] = "file"
                    updates["theoretical_capacity_confirmed"] = False
                    need_theo_cap = False

            if updates:
                set_clauses = [f"{k} = ?" for k in updates]
                vals = list(updates.values()) + [exp_id]
                con.execute(f"UPDATE experiments SET {', '.join(set_clauses)} WHERE experiment_id = ?", vals)

            if not (need_active_mass or need_char_mass or need_area or need_nom_cap or need_theo_cap):
                break


@register_migration(4)
def migrate_v4_to_v5(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v4 to v5: recompute first_half_cycle and cycle segmentation from stored timeseries."""
    import pandas as pd

    from kabal.core.model import CURRENT_COL, STEP_INDEX_COL, TIME_COL, VOLTAGE_COL
    from kabal.core.segmentation import segment_timeseries

    datasets = con.execute("""
        SELECT dataset_id, first_half_cycle
        FROM datasets
        WHERE technique = 'cycling'
    """).fetchall()

    for ds_id, stored_fhc in datasets:
        rows = con.execute(
            """
            SELECT row_index, time_s, voltage_V, current_A, step_index
            FROM timeseries
            WHERE dataset_id = ?
            ORDER BY row_index ASC
        """,
            [ds_id],
        ).fetchall()

        if not rows:
            continue

        df = pd.DataFrame(rows, columns=["row_index", TIME_COL, VOLTAGE_COL, CURRENT_COL, STEP_INDEX_COL])
        active_pts = df[df[CURRENT_COL].abs() > 1e-9]
        if active_pts.empty:
            continue

        first_active_dir = "charge" if active_pts[CURRENT_COL].iloc[0] > 0 else "discharge"
        if first_active_dir != stored_fhc:
            seg_df, _ = segment_timeseries(df, first_half_cycle=first_active_dir)
            seg_df["step_type"] = seg_df["step_type"].astype(str)
            con.execute("UPDATE datasets SET first_half_cycle = ? WHERE dataset_id = ?", [first_active_dir, ds_id])
            con.register(
                "temp_seg_df", seg_df[["row_index", "half_cycle", "cycle", "capacity_Ah", "energy_Wh", "step_type"]]
            )
            con.execute(
                """
                UPDATE timeseries
                SET half_cycle = t.half_cycle,
                    cycle = t.cycle,
                    capacity_Ah = t.capacity_Ah,
                    energy_Wh = t.energy_Wh,
                    step_type = t.step_type
                FROM temp_seg_df t
                WHERE timeseries.dataset_id = ? AND timeseries.row_index = t.row_index
            """,
                [ds_id],
            )
            con.unregister("temp_seg_df")


@register_migration(5)
def migrate_v5_to_v6(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v5 to v6:
    - Remove raw_files.file_blob; add mtime and first_n_fingerprint.
    - Add time/cycle/step offsets to experiment_members.
    - Add voltage_dtype and current_dtype to datasets.
    - Remove duplicate stored merged datasets and timeseries.
    - Drop derived columns (capacity_Ah, energy_Wh, c_rate, instrument_capacity_Ah) from timeseries.
    - Flush with CHECKPOINT.
    """
    import json

    from kabal.core.linking import parse_datetime_flexible
    from kabal.core.model import compute_timeseries_fingerprint

    # 1. Update raw_files: add mtime and first_n_fingerprint, backfill fingerprint
    rf_cols = [c[0] for c in con.execute("DESCRIBE raw_files").fetchall()]
    if "mtime" not in rf_cols:
        con.execute("ALTER TABLE raw_files ADD COLUMN mtime DOUBLE DEFAULT 0.0;")
    if "first_n_fingerprint" not in rf_cols:
        con.execute("ALTER TABLE raw_files ADD COLUMN first_n_fingerprint VARCHAR;")

    raw_files = con.execute("SELECT file_hash FROM raw_files").fetchall()
    for (f_hash,) in raw_files:
        ds_row = con.execute("SELECT dataset_id FROM datasets WHERE file_hash = ? LIMIT 1", [f_hash]).fetchone()
        if ds_row:
            ds_id = ds_row[0]
            pts = con.execute(
                """
                SELECT time_s, voltage_V, current_A 
                FROM timeseries 
                WHERE dataset_id = ? 
                ORDER BY row_index ASC 
                LIMIT 100
            """,
                [ds_id],
            ).fetchdf()
            if not pts.empty:
                fp = compute_timeseries_fingerprint(pts)
                con.execute("UPDATE raw_files SET first_n_fingerprint = ? WHERE file_hash = ?", [fp, f_hash])

    if "file_blob" in rf_cols:
        con.execute("ALTER TABLE raw_files DROP COLUMN file_blob;")

    # 2. Update experiment_members: add offsets
    em_cols = [c[0] for c in con.execute("DESCRIBE experiment_members").fetchall()]
    if "time_offset_s" not in em_cols:
        con.execute("ALTER TABLE experiment_members ADD COLUMN time_offset_s DOUBLE DEFAULT 0.0;")
    if "cycle_offset" not in em_cols:
        con.execute("ALTER TABLE experiment_members ADD COLUMN cycle_offset INTEGER DEFAULT 0;")
    if "half_cycle_offset" not in em_cols:
        con.execute("ALTER TABLE experiment_members ADD COLUMN half_cycle_offset INTEGER DEFAULT 0;")
    if "step_index_offset" not in em_cols:
        con.execute("ALTER TABLE experiment_members ADD COLUMN step_index_offset INTEGER DEFAULT 0;")

    # Populate time_offset_s for existing members
    exps = con.execute("SELECT experiment_id FROM experiments").fetchall()
    for (exp_id,) in exps:
        ds_cols = [r[1] for r in con.execute("PRAGMA table_info('datasets')").fetchall()]
        hdr_col = "header_extra_json" if "header_extra_json" in ds_cols else "header_extra"
        members = con.execute(
            f"""
            SELECT m.dataset_id, m.sequence_order, d.{hdr_col}
            FROM experiment_members m
            JOIN datasets d ON m.dataset_id = d.dataset_id
            WHERE m.experiment_id = ? AND NOT m.is_duplicate AND (d.technique IN ('cycling', 'mb', 'gcpl', 'cyc'))
            ORDER BY m.sequence_order ASC
        """,
            [exp_id],
        ).fetchall()
        if len(members) <= 1:
            continue
        exp_start_dt = None
        for _ds_id, _seq, hdr_json in members:
            hdr = json.loads(hdr_json) if hdr_json else {}
            dt = parse_datetime_flexible(
                hdr.get("started") or hdr.get("startdate") or hdr.get("acquisition_started_on") or hdr.get("timestamp")
            )
            if dt:
                exp_start_dt = dt
                break

        for ds_id, _seq, hdr_json in members:
            hdr = json.loads(hdr_json) if hdr_json else {}
            m_dt = parse_datetime_flexible(
                hdr.get("started") or hdr.get("startdate") or hdr.get("acquisition_started_on") or hdr.get("timestamp")
            )
            t_first = con.execute("SELECT min(time_s) FROM timeseries WHERE dataset_id = ?", [ds_id]).fetchone()[0]
            if t_first is not None and t_first < 1.0 and exp_start_dt and m_dt and m_dt > exp_start_dt:
                offset_s = (m_dt - exp_start_dt).total_seconds()
                con.execute(
                    "UPDATE experiment_members SET time_offset_s = ? WHERE experiment_id = ? AND dataset_id = ?",
                    [offset_s, exp_id, ds_id],
                )

    # 3. Update datasets: add voltage_dtype and current_dtype
    ds_cols = [c[0] for c in con.execute("DESCRIBE datasets").fetchall()]
    if "voltage_dtype" not in ds_cols:
        con.execute("ALTER TABLE datasets ADD COLUMN voltage_dtype VARCHAR DEFAULT 'float32';")
    if "current_dtype" not in ds_cols:
        con.execute("ALTER TABLE datasets ADD COLUMN current_dtype VARCHAR DEFAULT 'float32';")

    con.execute("""
        UPDATE datasets
        SET voltage_dtype = 'float64', current_dtype = 'float64'
        WHERE instrument = 'maccor' OR source_filename LIKE '%.txt'
    """)

    # 4. Deduplication: Drop stored merged datasets from datasets and timeseries
    if "is_merged" in ds_cols:
        con.execute("DELETE FROM datasets WHERE is_merged = TRUE OR dataset_id LIKE '%_merged';")
    else:
        con.execute("DELETE FROM datasets WHERE dataset_id LIKE '%_merged';")
    con.execute("DELETE FROM timeseries WHERE dataset_id LIKE '%_merged';")

    # 5. Drop derived columns from timeseries and convert voltage_V, current_A to FLOAT
    ts_cols = [c[0] for c in con.execute("DESCRIBE timeseries").fetchall()]
    con.execute("DROP INDEX IF EXISTS idx_timeseries_dataset_id;")
    for col in ["capacity_Ah", "energy_Wh", "c_rate", "instrument_capacity_Ah"]:
        if col in ts_cols:
            con.execute(f"ALTER TABLE timeseries DROP COLUMN {col};")
    ts_info = {r[1]: r[2] for r in con.execute("PRAGMA table_info('timeseries')").fetchall()}
    if ts_info.get("voltage_V") != "FLOAT":
        con.execute("ALTER TABLE timeseries ALTER COLUMN voltage_V TYPE FLOAT;")
    if ts_info.get("current_A") != "FLOAT":
        con.execute("ALTER TABLE timeseries ALTER COLUMN current_A TYPE FLOAT;")
    # Do not recreate idx_timeseries_dataset_id; zone maps on (dataset_id, row_index)
    # ordered storage provide superior filter pushdown without ART memory/disk overhead.

    # 6. Flush changes
    con.execute("CHECKPOINT;")


@register_migration(from_version=6)
def migrate_v6_to_v7(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v6 to v7: add eis_spectra and eis_points tables."""
    con.execute("""
        CREATE TABLE IF NOT EXISTS eis_spectra (
            spectrum_id VARCHAR PRIMARY KEY,
            dataset_id VARCHAR NOT NULL,
            spectrum_index INTEGER NOT NULL,
            cycle INTEGER,
            time_s DOUBLE,
            e_dc_V FLOAT,
            i_dc_A FLOAT,
            point_count INTEGER NOT NULL,
            freq_min_Hz FLOAT,
            freq_max_Hz FLOAT
        );
    """)
    con.execute("""
        CREATE TABLE IF NOT EXISTS eis_points (
            spectrum_id VARCHAR NOT NULL,
            point_index INTEGER NOT NULL,
            freq_Hz FLOAT NOT NULL,
            z_re_Ohm FLOAT NOT NULL,
            minus_z_im_Ohm FLOAT NOT NULL,
            z_we_ce_re FLOAT,
            minus_z_we_ce_im FLOAT,
            PRIMARY KEY (spectrum_id, point_index)
        );
    """)
    con.execute("CREATE INDEX IF NOT EXISTS idx_eis_spectra_dataset_id ON eis_spectra(dataset_id);")
    con.execute("CHECKPOINT;")


@register_migration(from_version=7)
def migrate_v7_to_v8(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v7 to v8: add the drt_results cache table."""
    con.execute(DRT_RESULTS_DDL)
    con.execute("CHECKPOINT;")


@register_migration(from_version=8)
def migrate_v8_to_v9(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v8 to v9: add the drt_track_names table."""
    con.execute(DRT_TRACK_NAMES_DDL)
    con.execute("CHECKPOINT;")


@register_migration(from_version=9)
def migrate_v9_to_v10(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v9 to v10: add the dashboards and dashboard_panels tables."""
    con.execute(DASHBOARDS_DDL)
    con.execute(DASHBOARD_PANELS_DDL)
    con.execute(DASHBOARD_PANELS_INDEX)
    con.execute("CHECKPOINT;")


@register_migration(from_version=10)
def migrate_v10_to_v11(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v10 to v11: add the XRD tables (xrd_scans, xrd_points, xrd_references)."""
    con.execute(XRD_SCANS_DDL)
    con.execute(XRD_POINTS_DDL)
    con.execute(XRD_REFERENCES_DDL)
    con.execute("CHECKPOINT;")


@register_migration(from_version=11)
def migrate_v11_to_v12(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v11 to v12: the batch default reference electrode column and the user-defined reference offsets."""
    con.execute("ALTER TABLE batches ADD COLUMN IF NOT EXISTS reference_electrode VARCHAR DEFAULT ''")
    con.execute(REFERENCE_OFFSETS_DDL)
    con.execute("CHECKPOINT;")


@register_migration(from_version=12)
def migrate_v12_to_v13(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v12 to v13: the composition of an experiment (read from the file name, amber until confirmed) and of an XRD
    scan, and the C-rate written in the file name (metadata only, never used in a calculation)."""
    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS composition VARCHAR DEFAULT ''")
    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS composition_source VARCHAR DEFAULT 'none'")
    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS composition_confirmed BOOLEAN DEFAULT FALSE")
    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS filename_c_rate DOUBLE")
    con.execute("ALTER TABLE xrd_scans ADD COLUMN IF NOT EXISTS composition VARCHAR")
    con.execute("CHECKPOINT;")


@register_migration(from_version=13)
def migrate_v13_to_v14(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v13 to v14 (Phase 12): the electrode formulation in wt% (CAM, conductive additive, solid electrolyte) as a
    batch default (``batches.formulation_json``) and a per-experiment override (``experiments.formulation_json``, empty = inherit)."""
    con.execute("ALTER TABLE batches ADD COLUMN IF NOT EXISTS formulation_json VARCHAR DEFAULT ''")
    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS formulation_json VARCHAR DEFAULT ''")
    normalise_formulation_json(con)
    con.execute("CHECKPOINT;")


def normalise_formulation_json(con: duckdb.DuckDBPyConnection) -> int:
    """Within v14: rewrite formulations stored by the first v14 build (three fixed fields: ``cam_pct``, ``additive_*``,
    ``electrolyte_*``) as the component list (name, role, wt%). Lossless and idempotent; run on every writable open. Returns the
    number of rows rewritten."""
    import json

    from kabal.core import formulation as fm

    n = 0
    for table, key in (("batches", "batch_id"), ("experiments", "experiment_id")):
        cols = {r[0] for r in con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table]).fetchall()}  # fmt: skip
        if "formulation_json" not in cols:
            continue
        rows = con.execute(f"SELECT {key}, formulation_json FROM {table} WHERE coalesce(formulation_json, '') LIKE '%cam_pct%' "
                           "OR coalesce(formulation_json, '') LIKE '%additive_name%' OR coalesce(formulation_json, '') LIKE "
                           "'%electrolyte_name%'").fetchall()  # fmt: skip
        for row_id, text in rows:
            try:
                d = json.loads(text)
            except (TypeError, ValueError):
                continue
            if fm.is_legacy(d):
                con.execute(f"UPDATE {table} SET formulation_json = ? WHERE {key} = ?", [fm.from_dict(d).to_json(), row_id])
                n += 1
    return n


#: app_meta key that keeps every old ``active_fraction`` value the v15 migration met (nothing is lost, even when not migrated)
ACTIVE_FRACTION_ARCHIVE_KEY = "migrated_active_fraction_v15"


@register_migration(from_version=14)
def migrate_v14_to_v15(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v14 to v15 (Phase 12e).

    1. The old per-experiment *Active fraction* (``experiments.active_fraction``, mass fraction of active material, default 1.0)
       overlapped with the CAM share of the electrode formulation and is removed. A value other than 1.0 becomes the experiment's own
       formulation ``CAM <f×100> % · rest (old active fraction) <100 − f×100> %``, unconfirmed (amber), unless the formulation the
       experiment already uses (own or batch) has the same CAM share (± 0.05 points) or the experiment has its own formulation (kept;
       never overwritten). ``samples.active_fraction`` (legacy, not shown) is dropped too. Every value other than 1.0 is archived in
       ``app_meta[ACTIVE_FRACTION_ARCHIVE_KEY]`` with what was done to it.
    2. ``experiments.rate_settings_json``: per-experiment rate-capability settings (formation confirmation, excluded cycles).
    """
    import json

    from kabal.core import formulation as fm

    def columns(table: str) -> set[str]:
        return {r[0] for r in con.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table]).fetchall()}  # fmt: skip

    archive: dict[str, dict[str, object]] = {}
    if "active_fraction" in columns("experiments"):
        batch_forms = {str(b): str(j or "") for b, j in con.execute("SELECT batch_id, formulation_json FROM batches").fetchall()}
        rows = con.execute(
            "SELECT experiment_id, active_fraction, coalesce(formulation_json, ''), batch FROM experiments "
            "WHERE active_fraction IS NOT NULL AND abs(active_fraction - 1.0) > 1e-12"
        ).fetchall()
        for exp_id, frac, own_json, batch in rows:
            frac = float(frac)
            own = fm.from_json(own_json)
            used, _inh = fm.effective(own_json, batch_forms.get(str(batch or ""), ""))
            if not (0.0 < frac < 1.0):
                action = "dropped: outside 0–1"
            elif used.cam_fraction is not None and abs(used.cam_fraction - frac) <= 5e-4:
                action = "dropped: the formulation already has this CAM share"
            elif not own.is_empty:
                action = "dropped: the experiment has its own formulation (kept unchanged)"
            else:
                cam = round(frac * 100.0, 6)
                new = fm.Formulation.of(
                    [("", fm.CAM, cam), ("rest (old active fraction)", fm.OTHER, round(100.0 - cam, 6))],
                    confirmed=False,
                    source="from the old Active fraction field",
                )
                con.execute("UPDATE experiments SET formulation_json = ? WHERE experiment_id = ?", [new.to_json(), exp_id])
                action = "migrated: CAM component"
            archive[str(exp_id)] = {"active_fraction": frac, "action": action}
        con.execute("DROP INDEX IF EXISTS idx_experiments_notebook_id;")  # DuckDB cannot drop a column of an indexed table
        con.execute("ALTER TABLE experiments DROP COLUMN active_fraction")
        con.execute("CREATE INDEX IF NOT EXISTS idx_experiments_notebook_id ON experiments(notebook_id);")
    if "active_fraction" in columns("samples"):
        for sid, frac in con.execute(
            "SELECT sample_id, active_fraction FROM samples WHERE active_fraction IS NOT NULL AND abs(active_fraction - 1.0) > 1e-12"
        ).fetchall():
            archive[f"sample:{sid}"] = {"active_fraction": float(frac), "action": "dropped: legacy sample field"}
        con.execute("ALTER TABLE samples DROP COLUMN active_fraction")
    if archive:
        con.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", [ACTIVE_FRACTION_ARCHIVE_KEY, json.dumps(archive)]
        )
        logger.info("v15: old active fractions handled: %s", archive)
    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS rate_settings_json VARCHAR DEFAULT ''")
    con.execute("CHECKPOINT;")


@register_migration(from_version=15)
def migrate_v15_to_v16(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v15 to v16 (Phase 8d): the ``figure_templates`` and ``figures`` tables. Nothing else changes; an old project
    opens with no templates of its own (the built-in presets are always available)."""
    con.execute(FIGURE_TEMPLATES_DDL)
    con.execute(FIGURES_DDL)
    con.execute("CHECKPOINT;")



@register_migration(from_version=16)
def migrate_v16_to_v17(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v16 to v17 (Phase 14a): the XPS tables ``xps_acquisitions``, ``xps_regions`` and ``xps_points``. Tables only;
    nothing existing changes."""
    con.execute(XPS_ACQUISITIONS_DDL)
    con.execute(XPS_REGIONS_DDL)
    con.execute(XPS_POINTS_DDL)
    con.execute("CHECKPOINT;")

@register_migration(from_version=17)
def migrate_v17_to_v18(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v17 to v18 (XPS review of 2026-11-16): ``xps_acquisitions.sample_id``. The PHI stores the acquisitions of
    one sample in separate files; files with the same batch and name become ONE sample entry, whose id is the first file's id
    (``core.xps.samples.group_key``). The entry keeps its own calibration (a peak region is now named by its key ``XPS-0001:6``); an
    entry without one adopts the calibration of its only calibrated file. The files' own rows and points are not changed."""
    import json

    from kabal.core.xps.samples import group_key, region_key

    con.execute("ALTER TABLE xps_acquisitions ADD COLUMN IF NOT EXISTS sample_id VARCHAR")
    rows = con.execute("SELECT acq_id, batch, name, calibration_json FROM xps_acquisitions ORDER BY acq_id").fetchall()
    groups: dict[tuple[str, str], list[tuple[str, str | None]]] = {}
    for acq_id, batch, name, cal_json in rows:
        groups.setdefault(group_key(batch, name), []).append((acq_id, cal_json))

    def keyed(acq_id: str, cal_json: str | None) -> str | None:
        try:
            cal = json.loads(cal_json) if cal_json else None
        except ValueError:
            return cal_json
        if not isinstance(cal, dict) or cal.get("reference") in (None, "none"):
            return None
        if cal.get("region_index") is not None and not cal.get("region_key"):
            cal["region_key"] = region_key(acq_id, int(cal["region_index"]))
        return json.dumps(cal)

    for members in groups.values():
        entry_id = members[0][0]
        con.execute(
            f"UPDATE xps_acquisitions SET sample_id = ? WHERE acq_id IN ({', '.join('?' * len(members))})",
            [entry_id, *[m[0] for m in members]],
        )
        own = keyed(entry_id, members[0][1])
        if own is None:
            calibrated = [(a, keyed(a, c)) for a, c in members[1:] if keyed(a, c) is not None]
            own = calibrated[0][1] if len(calibrated) == 1 else None
        if own is not None:
            con.execute("UPDATE xps_acquisitions SET calibration_json = ? WHERE acq_id = ?", [own, entry_id])
    con.execute("CHECKPOINT;")


#: ``app_meta`` key: what the v18 -> v19 migration decided for each experiment's stored name (JSON {experiment id: {name, source}})
NAME_SOURCE_ARCHIVE_KEY = "v19_name_sources"


def _name_key(text: str) -> str:
    """A name compared with a file name: case, separators and the extension ignored."""
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", str(text or "").strip())
    return re.sub(r"[\s_\-./\\]+", "", stem).lower()


@register_migration(from_version=18)
def migrate_v18_to_v19(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v18 to v19 (the user's answer of 2026-11-19): ``experiments.name_source`` / ``name_confirmed``. A name read from
    a file is NOT a display name; only one the user typed or confirmed is. Existing names: a generated name (empty, batch · cell, the
    automatic long name, the id, the base name) gets ``none``; a name that matches the base name or the start of a member file's name
    (case and separators ignored) gets ``file`` (unconfirmed, amber in the metadata editor, where one click confirms it); any other name
    was typed in the metadata editor and gets ``user`` (confirmed). Every decision is archived in ``app_meta[NAME_SOURCE_ARCHIVE_KEY]``."""
    import json

    from kabal.core.linking import stored_custom_name

    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS name_source VARCHAR DEFAULT 'none'")
    con.execute("ALTER TABLE experiments ADD COLUMN IF NOT EXISTS name_confirmed BOOLEAN DEFAULT FALSE")
    cols = ["experiment_id", "notebook_id", "name", "base_name", "batch", "cell_id", "description", "start_date"]
    rows = con.execute(f"SELECT {', '.join(cols)} FROM experiments").fetchall()
    files: dict[str, list[str]] = {}
    for eid, fname in con.execute(
        "SELECT m.experiment_id, d.source_filename FROM experiment_members m JOIN datasets d ON d.dataset_id = m.dataset_id"
    ).fetchall():
        if fname:
            files.setdefault(str(eid), []).append(str(fname))
    archive: dict[str, dict[str, str]] = {}
    for row in rows:
        rec = dict(zip(cols, row, strict=True))
        custom = stored_custom_name(rec)  # no source yet: the generated names are recognised here
        eid = str(rec["experiment_id"])
        if not custom:
            continue  # stays 'none'
        key = _name_key(custom)
        from_file = bool(key) and (
            key == _name_key(rec.get("base_name") or "") or any(_name_key(f).startswith(key) for f in files.get(eid, []))
        )
        source, confirmed = ("file", False) if from_file else ("user", True)
        con.execute(
            "UPDATE experiments SET name_source = ?, name_confirmed = ? WHERE experiment_id = ?", [source, confirmed, eid]
        )
        archive[eid] = {"name": custom, "source": source}
    if archive:
        con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", [NAME_SOURCE_ARCHIVE_KEY, json.dumps(archive)])
        logger.info("v19: experiment name sources: %s", archive)
    con.execute("CHECKPOINT;")


@register_migration(from_version=19)
def migrate_v19_to_v20(con: duckdb.DuckDBPyConnection) -> None:
    """Migrate schema from v19 to v20 (the user's request of 2026-11-21): named XPS analyses. Each sample entry's current analysis (its
    calibration, backgrounds, fits, chemical-state names and quantification choices, which stay where they are as the working state)
    becomes its first analysis "Default", active and ★ primary (``meta.sample.analyses``; ``core.xps.analyses``). No column changes;
    nothing else is touched (the automatic backup of the project is made before any migration)."""
    import json

    from kabal.core.xps import analyses as an

    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if "xps_acquisitions" not in tables:
        con.execute("CHECKPOINT;")
        return
    rows = con.execute(
        "SELECT acq_id, meta_json FROM xps_acquisitions WHERE sample_id IS NULL OR sample_id = acq_id ORDER BY acq_id"
    ).fetchall()
    done = []
    for acq_id, meta_json in rows:
        try:
            meta = json.loads(meta_json) if meta_json else {}
        except ValueError:
            logger.warning("v20: XPS %s has unreadable settings; left as it is (it opens with one analysis, Default)", acq_id)
            continue
        if not isinstance(meta, dict):
            continue
        sample = meta.get("sample") if isinstance(meta.get("sample"), dict) else {}
        if sample.get("analyses"):
            continue
        sample["analyses"] = an.registry(sample)
        meta["sample"] = sample
        con.execute("UPDATE xps_acquisitions SET meta_json = ? WHERE acq_id = ?", [json.dumps(meta, default=str), acq_id])
        done.append(acq_id)
    if done:
        logger.info("v20: XPS samples given their first analysis 'Default': %s", ", ".join(done))
    con.execute("CHECKPOINT;")


def migrate_database(con: duckdb.DuckDBPyConnection) -> int:
    """Check database schema_version and run sequential migrations if needed.

    Returns:
        Current (or updated) schema version integer.

    Raises:
        DatabaseVersionError: If the database schema version is newer than CURRENT_SCHEMA_VERSION.
    """
    # Verify app_meta exists
    table_check = con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = 'app_meta'").fetchone()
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
