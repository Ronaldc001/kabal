"""Import service and pipeline for Kabal storage.

Per PRD Section 8.1, 8.2, 8.3:
- Pipeline: file reading -> SHA-256 hash check -> raw bytes storage -> parsing
  -> duplicate detection (by file_hash and values) -> linking into experiments
  -> sequential EXP-xxxx assignment -> bulk timeseries ingestion -> merged cycling cache.
- Non-canonical duplicate representations flagged and stored with 0 timeseries rows.
- Merged cycling dataset stored as derived cache (is_merged = true).
- Storage may import core; core must never import storage.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from kabal.core.detect import detect_file_format
from kabal.core.linking import (
    extract_filename_metadata,
    group_datasets_into_experiments,
)
from kabal.core.model import DatasetMetadata
from kabal.core.parsers import parse_file
from kabal.core.parsers.biologic_loop import parse_biologic_loop, validate_loop_indexes
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase

logger = logging.getLogger(__name__)


@dataclass
class ImportResult:
    """Summary of an import operation."""

    imported_dataset_ids: list[str] = field(default_factory=list)
    imported_experiment_ids: list[str] = field(default_factory=list)
    duplicate_dataset_ids: list[str] = field(default_factory=list)
    skipped_file_hashes: list[str] = field(default_factory=list)
    imported_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    failed_files: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rebuilt_merged_experiment_ids: list[str] = field(default_factory=list)

    @property
    def total_imported(self) -> int:
        """Total number of newly created datasets (canonical + duplicates)."""
        return len(self.imported_dataset_ids) + len(self.duplicate_dataset_ids)

    def status_summary(self) -> str:
        """Honest summary in standard format: 'Imported X files, Y skipped, Z failed'."""
        x = len(self.imported_files)
        y = len(self.skipped_files)
        z = len(self.failed_files)
        return f"Imported {x} files, {y} skipped, {z} failed"

    def details_list(self) -> list[str]:
        """List of detailed items explaining skipped, failed, or warned items."""
        details: list[str] = []
        if self.failed_files:
            details.append("Failures:")
            for fn, reason in self.failed_files:
                details.append(f"  • {fn}: {reason}")
        if self.skipped_files:
            details.append("Skipped (duplicates):")
            for fn in self.skipped_files:
                details.append(f"  • {fn}")
        if self.warnings:
            details.append("Warnings:")
            for w in self.warnings:
                details.append(f"  • {w}")
        return details

    def full_report(self) -> str:
        """Full human-readable honest report."""
        summary = self.status_summary()
        details = self.details_list()
        if details:
            return summary + "\n\n" + "\n".join(details)
        return summary

    def summary(self) -> str:
        """User-readable summary string."""
        return self.full_report()


class ImportService:
    """Coordinates parsing, deduplication, experiment linking, and DuckDB storage."""

    def __init__(
        self, db: ProjectDatabase, catalog: CatalogManager | None = None
    ) -> None:
        self.db = db
        self.catalog = catalog or CatalogManager(db)

    def cleanup_orphan_raw_files(self) -> int:
        """Delete raw files that are not referenced by any dataset in the project.

        Returns:
            The number of deleted orphan raw file records.
        """
        try:
            before = self.db.connection.execute("SELECT count(*) FROM raw_files").fetchone()[0]
            self.db.connection.execute(
                """
                DELETE FROM raw_files
                WHERE file_hash NOT IN (
                    SELECT DISTINCT file_hash FROM datasets WHERE file_hash IS NOT NULL
                )
                """
            )
            after = self.db.connection.execute("SELECT count(*) FROM raw_files").fetchone()[0]
            deleted = before - after
            if deleted > 0:
                logger.info("Cleaned up %d orphan raw files from database", deleted)
            return deleted
        except duckdb.Error as e:
            logger.warning("Could not clean up orphan raw files: %s", e)
            return 0

    def import_files(
        self,
        file_paths: list[str | Path],
        sample_id: str | None = None,
        batch_id: str | None = None,
        skip_hash_duplicates: bool = True,
        gap_threshold_hours: float = 48.0,
    ) -> ImportResult:
        """Import a batch of files into the project database transactionally.

        Args:
            file_paths: List of file paths to import.
            sample_id: Optional sample ID to assign to imported datasets.
            batch_id: Optional batch ID to assign to imported datasets.
            skip_hash_duplicates: If True, files whose SHA-256 is already stored in datasets are skipped.
            gap_threshold_hours: Time gap threshold for candidate experiment grouping.

        Returns:
            ImportResult containing statistics and IDs of imported entities.
        """
        # 0. Clean up any existing orphan raw files before import
        self.cleanup_orphan_raw_files()

        result = ImportResult()
        parsed_items: list[tuple[pd.DataFrame, DatasetMetadata]] = []
        loop_files: list[tuple[Path, str]] = []
        raw_blobs: dict[str, tuple[str, bytes, str]] = {}

        # 1. Read files, verify hash, buffer raw blobs, parse into canonical model
        for f_path in file_paths:
            path = Path(f_path).resolve()
            if not path.is_file():
                warn = f"File not found: {path}"
                result.warnings.append(warn)
                result.failed_files.append((path.name, "File not found"))
                logger.warning(warn)
                continue

            blob = path.read_bytes()
            file_hash = hashlib.sha256(blob).hexdigest()
            now_iso = datetime.now(UTC).isoformat()

            # Hash dedup: must check datasets (not just raw_files)
            existing_ds = self.db.connection.execute(
                """
                SELECT d.dataset_id, d.source_filename, e.experiment_id, e.name
                FROM datasets d
                LEFT JOIN experiment_members em ON d.dataset_id = em.dataset_id
                LEFT JOIN experiments e ON em.experiment_id = e.experiment_id
                WHERE d.file_hash = ?
                LIMIT 1
                """,
                [file_hash],
            ).fetchone()

            if existing_ds and skip_hash_duplicates:
                existing_ds_id, _existing_src, existing_exp_id, existing_exp_name = existing_ds
                loc = (
                    f"in Experiment '{existing_exp_name or existing_exp_id}' (Dataset '{existing_ds_id}')"
                    if existing_exp_id
                    else f"as Dataset '{existing_ds_id}'"
                )
                dup_msg = f"File '{path.name}' already imported {loc}"
                result.skipped_file_hashes.append(file_hash)
                result.skipped_files.append(path.name)
                result.warnings.append(dup_msg)
                logger.info("Skipped duplicate file: %s", dup_msg)
                continue

            # Buffer raw blob in memory; only committed if import succeeds
            raw_blobs[file_hash] = (path.name, blob, now_iso)

            # Check if file is a BioLogic Loop index helper file
            fmt = detect_file_format(path)
            if fmt == "biologic_loop":
                loop_files.append((path, file_hash))
                result.imported_files.append(path.name)
                continue

            # Parse file
            try:
                df, meta, warns = parse_file(path)
            except Exception as e:
                # Requirement 5: Undecodable .mpr (e.g. PEIS with column 175):
                # Do not drop the file. Attach to experiment as "undecoded", store raw file,
                # show export as .mpt message, and allow reprocessing later.
                if path.suffix.lower() == ".mpr" or blob.startswith(b"BIO-LOGIC"):
                    fn_meta = extract_filename_metadata(path.name)
                    warn_msg = (
                        f"Cannot decode .mpr format for {path.name}: This .mpr version is not supported yet. "
                        "Please export as .mpt from EC-Lab."
                    )
                    meta = DatasetMetadata(
                        dataset_id=str(uuid.uuid4()),
                        name=path.name,
                        source_filename=path.name,
                        file_hash=file_hash,
                        instrument="biologic",
                        technique=fn_meta.get("technique") or "undecoded",
                        tags="undecoded",
                        notes="",
                        parser_warnings=[warn_msg],
                        header_extra={"status": "undecoded", "error": str(e)},
                    )
                    df = pd.DataFrame()
                    warns = [warn_msg]
                    logger.warning(warn_msg)
                else:
                    err_msg = f"Failed to parse {path.name}: {e}"
                    result.warnings.append(err_msg)
                    result.failed_files.append((path.name, str(e)))
                    logger.exception(err_msg)
                    raw_blobs.pop(file_hash, None)
                    continue

            meta.file_hash = file_hash
            meta.source_filename = path.name
            meta.notes = ""  # Rule 2: Notes are user-only and start EMPTY
            if sample_id and not meta.sample_id:
                meta.sample_id = sample_id

            result.imported_files.append(path.name)
            result.warnings.extend(warns)
            parsed_items.append((df, meta))

        # Process loop files: attach indices to matching measurement data file
        for loop_path, _loop_hash in loop_files:
            try:
                loop_indices = parse_biologic_loop(loop_path)
            except (ValueError, OSError, RuntimeError) as e:
                result.warnings.append(f"Could not parse loop file {loop_path.name}: {e}")
                continue

            target_stem = loop_path.stem.removesuffix("_LOOP")

            matched = False
            # 1. Look in currently parsed items
            for df_item, meta_item in parsed_items:
                item_stem = Path(meta_item.source_filename).stem
                if item_stem == target_stem or item_stem.startswith(target_stem) or target_stem.startswith(item_stem):
                    matched = True
                    if meta_item.header_extra is None:
                        meta_item.header_extra = {}
                    meta_item.header_extra["loop_start_rows"] = loop_indices
                    meta_item.header_extra["loop_filename"] = loop_path.name
                    loop_warns = validate_loop_indexes(df_item, loop_indices)
                    if loop_warns:
                        meta_item.parser_warnings.extend(loop_warns)
                        result.warnings.extend(loop_warns)
                    break

            # 2. Look in already stored datasets
            if not matched:
                existing_datasets = self.catalog.list_datasets()
                for d_rec in existing_datasets:
                    src_fn = d_rec.get("source_filename") or ""
                    d_stem = Path(src_fn).stem
                    if d_stem and (d_stem == target_stem or d_stem.startswith(target_stem) or target_stem.startswith(d_stem)):
                        matched = True
                        d_id = d_rec["dataset_id"]
                        d_meta = self.catalog.get_dataset_metadata(d_id)
                        if d_meta:
                            if d_meta.header_extra is None:
                                d_meta.header_extra = {}
                            d_meta.header_extra["loop_start_rows"] = loop_indices
                            d_meta.header_extra["loop_filename"] = loop_path.name
                            d_df = self.catalog.get_timeseries(d_id)
                            loop_warns = validate_loop_indexes(d_df, loop_indices)
                            if loop_warns:
                                d_meta.parser_warnings.extend(loop_warns)
                                result.warnings.extend(loop_warns)
                            self.catalog.update_dataset(
                                d_id,
                                header_extra_json=json.dumps(d_meta.header_extra),
                                parser_warnings_json=json.dumps(d_meta.parser_warnings),
                            )
                        break

            if not matched:
                msg = f"Loop index file without matching data file, skipped: {loop_path.name}"
                result.warnings.append(msg)
                logger.info(msg)

        if not parsed_items:
            self.db.checkpoint()
            return result

        # 2. Duplicate detection by values & experiment linking
        groups = group_datasets_into_experiments(
            parsed_items, gap_threshold_hours=gap_threshold_hours
        )

        # 3. Transactional database commit: raw_files + experiments + datasets + timeseries
        self.db.connection.execute("BEGIN TRANSACTION")
        try:
            # Insert raw files
            for f_hash, (f_name, f_blob, f_time) in raw_blobs.items():
                self.db.connection.execute(
                    """
                    INSERT OR REPLACE INTO raw_files (
                        file_hash, filename, filesize_bytes, file_blob, imported_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    [f_hash, f_name, len(f_blob), f_blob, f_time],
                )

            # Store experiments, datasets, members, and timeseries
            for grp in groups:
                exp_id = self.catalog.get_next_experiment_id()
                result.imported_experiment_ids.append(exp_id)

                nb_warn = self.catalog.check_notebook_id_duplicate(
                    grp.notebook_id, current_experiment_id=exp_id
                )
                if nb_warn:
                    result.warnings.append(nb_warn)

                exp_name = grp.name
                if not exp_name:
                    from kabal.core.linking import format_experiment_display_name
                    exp_name = format_experiment_display_name(
                        batch=grp.batch,
                        cell_id=grp.cell_id,
                        notebook_id=grp.notebook_id,
                        fallback=f"Experiment {exp_id}",
                    )

                if grp.conflict_warnings:
                    result.warnings.extend(grp.conflict_warnings)

                self.catalog.create_experiment(
                    experiment_id=exp_id,
                    notebook_id=grp.notebook_id,
                    name=exp_name,
                    base_name=grp.base_name,
                    batch=grp.batch,
                    batch_source=grp.batch_source,
                    batch_confirmed=grp.batch_confirmed,
                    cell_id=grp.cell_id,
                    cell_id_source=grp.cell_id_source,
                    cell_id_confirmed=grp.cell_id_confirmed,
                    channel=grp.channel,
                    start_date=grp.start_date,
                    start_date_source=grp.start_date_source,
                    start_date_confirmed=grp.start_date_confirmed,
                    link_confidence=grp.link_confidence,
                    is_ambiguous=grp.is_ambiguous,
                    notes="",
                    active_mass_g=grp.active_mass_g,
                    active_mass_source=grp.active_mass_source,
                    active_mass_confirmed=grp.active_mass_confirmed,
                    composite_mass_g=grp.composite_mass_g,
                    composite_mass_source=grp.composite_mass_source,
                    composite_mass_confirmed=grp.composite_mass_confirmed,
                    active_fraction=grp.active_fraction,
                    area_cm2=grp.area_cm2,
                    area_source=grp.area_source,
                    area_confirmed=grp.area_confirmed,
                    theoretical_capacity_mAh_g=grp.theoretical_capacity_mAh_g,
                    theoretical_capacity_source=grp.theoretical_capacity_source,
                    theoretical_capacity_confirmed=grp.theoretical_capacity_confirmed,
                    nominal_capacity_mAh=grp.nominal_capacity_mAh,
                    nominal_capacity_source=grp.nominal_capacity_source,
                    nominal_capacity_confirmed=grp.nominal_capacity_confirmed,
                    cell_role=grp.cell_role,
                    cell_role_confirmed=grp.cell_role_confirmed,
                    conflict_warnings=grp.conflict_warnings,
                )

                # Store members
                for mem in grp.members:
                    ds_id = mem.dataset_id
                    if mem.metadata.notes is None:
                        mem.metadata.notes = ""
                    self.catalog.create_dataset(mem.metadata, is_merged=False, batch_id=batch_id)

                    score_dict = (
                        mem.score_breakdown.__dict__ if mem.score_breakdown else None
                    )
                    self.catalog.link_dataset_to_experiment(
                        experiment_id=exp_id,
                        dataset_id=ds_id,
                        sequence_order=mem.sequence_index,
                        is_canonical=not mem.is_duplicate,
                        is_duplicate=mem.is_duplicate,
                        duplicate_of_id=mem.duplicate_of_id,
                        linking_score=(
                            mem.score_breakdown.total_score if mem.score_breakdown else 0.0
                        ),
                        score_breakdown=score_dict,
                    )

                    # Storage size rule: duplicate representations and undecoded files store 0 timeseries rows
                    if mem.is_duplicate:
                        result.duplicate_dataset_ids.append(ds_id)
                    elif mem.metadata.header_extra and mem.metadata.header_extra.get("status") == "undecoded":
                        result.imported_dataset_ids.append(ds_id)
                    else:
                        result.imported_dataset_ids.append(ds_id)
                        self.catalog.store_timeseries(ds_id, mem.df)

                # Store merged dataset cache if available
                if grp.merged_dataset is not None:
                    merged_df, merged_meta = grp.merged_dataset
                    merged_id = f"{exp_id}_merged"
                    merged_meta.dataset_id = merged_id
                    merged_meta.name = f"{exp_name} (Merged Cycling)"
                    merged_meta.technique = "cycling"
                    merged_meta.notes = ""

                    self.catalog.create_dataset(merged_meta, is_merged=True, batch_id=batch_id)
                    self.catalog.store_timeseries(merged_id, merged_df)
                    self.catalog.update_experiment(exp_id, merged_dataset_id=merged_id)
                    result.rebuilt_merged_experiment_ids.append(exp_id)

            self.db.connection.execute("COMMIT")
        except Exception:
            self.db.connection.execute("ROLLBACK")
            raise

        self.db.checkpoint()
        return result

    def replace_dataset_file(
        self,
        dataset_id: str,
        new_file_path: str | Path,
    ) -> dict[str, Any]:
        """Replace the raw file for an existing dataset, reprocess, and preserve confirmed/user metadata.

        Per Requirement 4:
        - Choose a new file for an existing dataset.
        - Store the new raw file in raw_files.
        - Reprocess (re-parse and store timeseries).
        - PRESERVE all user-entered/confirmed fields:
          active_mass_g, mass_confirmed, mass_source,
          area_cm2, theoretical_capacity_mAh_g, notes, cell_role, sample_id, etc.
        - If dataset belongs to an experiment with a merged dataset, rebuild merged dataset.
        - Return dictionary describing what changed and what was preserved.
        """
        path = Path(new_file_path).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Replacement file not found: {path}")

        old_ds = self.catalog.get_dataset(dataset_id)
        if not old_ds:
            raise ValueError(f"Dataset not found: {dataset_id}")

        blob = path.read_bytes()
        new_hash = hashlib.sha256(blob).hexdigest()

        # Store raw blob in raw_files
        now_iso = datetime.now(UTC).isoformat()
        self.db.connection.execute(
            """
            INSERT OR REPLACE INTO raw_files (
                file_hash, filename, filesize_bytes, file_blob, imported_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [new_hash, path.name, len(blob), blob, now_iso],
        )

        # Parse replacement file
        new_df, new_meta, warns = parse_file(path)

        # Capture old timeseries row count
        old_df = self.catalog.get_timeseries(dataset_id)
        old_rows = len(old_df)

        # Get parent experiment if present
        exp_row = self.db.connection.execute(
            "SELECT experiment_id FROM experiment_members WHERE dataset_id = ? LIMIT 1",
            [dataset_id],
        ).fetchone()
        exp_id = exp_row[0] if exp_row else None
        exp = self.catalog.get_experiment(exp_id) if exp_id else None

        # Preserve user-entered / confirmed fields
        user_preserved: dict[str, Any] = {}

        # 1. Active mass
        if exp and (exp.get("active_mass_confirmed") or exp.get("active_mass_source") == "user"):
            active_mass_g = exp.get("active_mass_g")
            mass_confirmed = True
            mass_source = "user"
            user_preserved["active_mass_g"] = active_mass_g
            user_preserved["mass_confirmed"] = mass_confirmed
        else:
            active_mass_g = new_meta.active_mass_g
            mass_confirmed = False
            mass_source = "file" if active_mass_g is not None else "none"
            if exp_id:
                self.catalog.update_experiment(
                    exp_id,
                    active_mass_g=active_mass_g,
                    active_mass_source=mass_source,
                    active_mass_confirmed=mass_confirmed,
                )

        # 2. Area
        if exp and exp.get("area_cm2") is not None:
            area_cm2 = exp.get("area_cm2")
            user_preserved["area_cm2"] = area_cm2
        else:
            area_cm2 = new_meta.area_cm2
            if exp_id and area_cm2 is not None:
                self.catalog.update_experiment(exp_id, area_cm2=area_cm2)

        # 3. Theoretical capacity
        if exp and exp.get("theoretical_capacity_mAh_g") is not None:
            theo_cap = exp.get("theoretical_capacity_mAh_g")
            user_preserved["theoretical_capacity_mAh_g"] = theo_cap
        else:
            theo_cap = new_meta.theoretical_capacity_mAh_g
            if exp_id and theo_cap is not None:
                self.catalog.update_experiment(exp_id, theoretical_capacity_mAh_g=theo_cap)

        # 4. Notes
        notes = (exp.get("notes") if exp else "") or old_ds.get("notes") or ""
        if notes:
            user_preserved["notes"] = notes

        # 5. Name: preserve custom name if different from old source filename
        old_src = old_ds.get("source_filename") or ""
        old_name = old_ds.get("name") or ""
        if old_name and old_name != old_src:
            final_name = old_name
            user_preserved["name"] = final_name
        else:
            final_name = path.name

        # Store replacement timeseries
        self.catalog.store_timeseries(dataset_id, new_df)

        # Update dataset metadata in DuckDB
        self.catalog.update_dataset_metadata(
            dataset_id,
            name=final_name,
            source_filename=path.name,
            file_hash=new_hash,
            technique=new_meta.technique,
            instrument=new_meta.instrument,
            parser_warnings=warns,
            header_extra=new_meta.header_extra or {},
        )

        # Rebuild merged cycling dataset if this dataset is part of an experiment
        if exp_id and exp and exp.get("merged_dataset_id"):
            self.catalog.rebuild_merged_cycling_dataset(exp_id)


        self.db.checkpoint()

        return {
            "dataset_id": dataset_id,
            "old_filename": old_src,
            "new_filename": path.name,
            "old_rows": old_rows,
            "new_rows": len(new_df),
            "preserved_fields": user_preserved,
            "warnings": warns,
        }
