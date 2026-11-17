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
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from kabal.core.detect import companion_export_of, detect_file_format
from kabal.core.linking import (
    FORMAT_PRIORITY,
    check_is_duplicate,
    check_is_extension,
    extract_filename_metadata,
    group_datasets_into_experiments,
    parse_datetime_flexible,
    split_groups,
)
from kabal.core.model import CYCLE_COL, TIME_COL, DatasetMetadata, compute_timeseries_fingerprint
from kabal.core.parsers import parse_file
from kabal.core.parsers.biologic_loop import parse_biologic_loop, validate_loop_indexes
from kabal.core.parsers.biologic_mps import attach_protocols, parse_biologic_mps, sibling_settings_files
from kabal.core.techniques import CYCLING_TECHNIQUES, is_cycling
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
    updated_files: list[str] = field(default_factory=list)
    skipped_files: list[str] = field(default_factory=list)
    failed_files: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    rebuilt_merged_experiment_ids: list[str] = field(default_factory=list)
    duplicate_matches: list[dict[str, Any]] = field(default_factory=list)
    update_matches: list[dict[str, Any]] = field(default_factory=list)
    #: EC-Lab helper files read but not stored as datasets (Phase 12a): ``(file name, what was done with it)``
    helper_files: list[tuple[str, str]] = field(default_factory=list)

    @property
    def total_imported(self) -> int:
        """Total number of newly created datasets (canonical + duplicates)."""
        return len(self.imported_dataset_ids) + len(self.duplicate_dataset_ids)

    def status_summary(self) -> str:
        """Honest summary in standard format: 'Imported X files, Y updated, Z skipped, W failed'."""
        x = len(self.imported_files)
        u = len(self.updated_files)
        y = len(self.skipped_files)
        z = len(self.failed_files)
        if u > 0:
            return f"Imported {x} files, {u} updated, {y} skipped, {z} failed"
        return f"Imported {x} files, {y} skipped, {z} failed"

    def details_list(self) -> list[str]:
        """List of detailed items explaining skipped, failed, or warned items."""
        details: list[str] = []
        if self.failed_files:
            details.append("Failures:")
            for fn, reason in self.failed_files:
                details.append(f"  • {fn}: {reason}")
        if self.helper_files:
            details.append("EC-Lab helper files (not datasets):")
            for fn, what in self.helper_files:
                details.append(f"  • {fn}: {what}")
        if self.updated_files:
            details.append("Updated (extended files):")
            for m in self.update_matches:
                details.append(
                    f"  • {m['new_filename']}: +{m['added_points']} points / +{m['added_cycles']} cycles "
                    f"for '{m['matched_source_filename']}' in '{m['matched_experiment_name']}'"
                )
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

    def __init__(self, db: ProjectDatabase, catalog: CatalogManager | None = None) -> None:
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
                AND filename NOT IN (
                    SELECT json_extract_string(header_extra_json, '$.loop_filename')
                    FROM datasets
                    WHERE header_extra_json IS NOT NULL
                      AND json_extract_string(header_extra_json, '$.loop_filename') IS NOT NULL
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

    def _find_existing_value_duplicate(
        self, df: pd.DataFrame, meta: DatasetMetadata, path: Path
    ) -> dict[str, Any] | None:
        """Check if df is a value-based duplicate of an existing dataset already in the database."""
        if df is None or df.empty or TIME_COL not in df.columns:
            return None

        t1_min = float(df[TIME_COL].iloc[0])
        t1_max = float(df[TIME_COL].iloc[-1])
        dur1 = t1_max - t1_min
        n_pts1 = len(df)

        new_dt = parse_datetime_flexible(
            (meta.header_extra.get("started") if meta.header_extra else None)
            or (meta.header_extra.get("startdate") if meta.header_extra else None)
            or (meta.header_extra.get("acquisition_started_on") if meta.header_extra else None)
            or (meta.header_extra.get("timestamp") if meta.header_extra else None)
        )

        existing_datasets = self.catalog.list_datasets()
        if not existing_datasets:
            return None

        for ex_ds in existing_datasets:
            if ex_ds.get("is_merged"):
                continue

            ex_id = ex_ds["dataset_id"]

            # 1. Physical cue: Technique compatibility
            ex_tech = (ex_ds.get("technique") or "").lower()
            new_tech = (meta.technique or "").lower()
            if ex_tech and new_tech and ex_tech not in ("unknown", "") and new_tech not in ("unknown", ""):
                cycling_set = set(CYCLING_TECHNIQUES)
                if (ex_tech in cycling_set) != (new_tech in cycling_set):
                    continue

            # 2. Physical cue: Absolute start datetime consistency (when known on both)
            ex_meta = self.catalog.get_dataset_metadata(ex_id)
            ex_dt = parse_datetime_flexible(
                (ex_meta.header_extra.get("started") if ex_meta and ex_meta.header_extra else None)
                or (ex_meta.header_extra.get("startdate") if ex_meta and ex_meta.header_extra else None)
                or (ex_meta.header_extra.get("acquisition_started_on") if ex_meta and ex_meta.header_extra else None)
                or (ex_meta.header_extra.get("timestamp") if ex_meta and ex_meta.header_extra else None)
            )
            if new_dt is not None and ex_dt is not None and new_dt.date() != ex_dt.date():
                continue

            # 3. Physical cue: Timeseries duration and point count bounds from DuckDB
            bounds = self.db.connection.execute(
                "SELECT min(time_s), max(time_s), count(*) FROM timeseries WHERE dataset_id = ?",
                [ex_id],
            ).fetchone()
            if not bounds or bounds[2] == 0:
                continue

            t2_min, t2_max, n_pts2 = float(bounds[0]), float(bounds[1]), int(bounds[2])
            if (n_pts1 > 0 and n_pts2 > 0) and (n_pts1 < 0.7 * n_pts2 or n_pts2 < 0.7 * n_pts1):
                continue

            overlap_start = max(t1_min, t2_min)
            overlap_end = min(t1_max, t2_max)
            if overlap_end <= overlap_start:
                continue
            dur2 = t2_max - t2_min
            overlap_dur = overlap_end - overlap_start
            if dur1 > 0 and (overlap_dur / dur1) < 0.85:
                continue
            if dur2 > 0 and (overlap_dur / dur2) < 0.85:
                continue

            # 5. Full value comparison on candidate
            ex_df = self.catalog.get_timeseries(ex_id, apply_origin=False)
            if ex_df is None or ex_df.empty:
                continue

            if check_is_duplicate(df, ex_df):
                exp_row = self.db.connection.execute(
                    """
                    SELECT e.experiment_id, e.name, e.start_date, e.start_date_source, e.start_date_confirmed
                    FROM experiment_members em
                    JOIN experiments e ON em.experiment_id = e.experiment_id
                    WHERE em.dataset_id = ?
                    LIMIT 1
                    """,
                    [ex_id],
                ).fetchone()
                matched_exp_id = exp_row[0] if exp_row else "unknown"
                matched_exp_name = exp_row[1] if exp_row else matched_exp_id
                matched_exp_start_date = exp_row[2] if exp_row else None
                # a date only suggested by the file name (Phase 12a) is replaced by a header date unless the user confirmed it
                if exp_row and exp_row[3] == "filename" and not exp_row[4]:
                    matched_exp_start_date = None

                new_s_date = new_dt.date().isoformat() if new_dt else None
                has_more_metadata = False
                extra_desc = []
                if new_s_date and not matched_exp_start_date:
                    has_more_metadata = True
                    extra_desc.append(f"start date: {new_s_date}")

                new_fmt_prio = FORMAT_PRIORITY.get(
                    meta.header_extra.get("format", meta.instrument) if meta.header_extra else meta.instrument, 5
                )
                ex_fmt_prio = (
                    FORMAT_PRIORITY.get(
                        (
                            ex_meta.header_extra.get("format", ex_meta.instrument)
                            if ex_meta and ex_meta.header_extra
                            else "unknown"
                        ),
                        5,
                    )
                    if ex_meta
                    else 5
                )
                if new_fmt_prio < ex_fmt_prio:
                    has_more_metadata = True
                    extra_desc.append(f"higher-fidelity format {path.suffix}")

                return {
                    "new_filename": path.name,
                    "new_path": path,
                    "new_metadata": meta,
                    "matched_dataset_id": ex_id,
                    "matched_source_filename": ex_ds.get("source_filename") or ex_ds.get("name") or ex_id,
                    "matched_experiment_id": matched_exp_id,
                    "matched_experiment_name": matched_exp_name,
                    "has_more_metadata": has_more_metadata,
                    "extra_metadata_description": ", ".join(extra_desc) if extra_desc else "additional metadata",
                }

        return None

    def _find_existing_value_extension(
        self, df: pd.DataFrame, meta: DatasetMetadata, path: Path
    ) -> dict[str, Any] | None:
        """Check if df is an extended continuation of an existing dataset in the database."""
        if df is None or df.empty or TIME_COL not in df.columns:
            return None

        n_pts1 = len(df)
        new_dt = parse_datetime_flexible(
            (meta.header_extra.get("started") if meta.header_extra else None)
            or (meta.header_extra.get("startdate") if meta.header_extra else None)
            or (meta.header_extra.get("acquisition_started_on") if meta.header_extra else None)
            or (meta.header_extra.get("timestamp") if meta.header_extra else None)
        )

        existing_datasets = self.catalog.list_datasets()
        if not existing_datasets:
            return None

        for ex_ds in existing_datasets:
            if ex_ds.get("is_merged"):
                continue

            ex_id = ex_ds["dataset_id"]

            # 1. Technique compatibility
            ex_tech = (ex_ds.get("technique") or "").lower()
            new_tech = (meta.technique or "").lower()
            if ex_tech and new_tech and ex_tech not in ("unknown", "") and new_tech not in ("unknown", ""):
                cycling_set = set(CYCLING_TECHNIQUES)
                if (ex_tech in cycling_set) != (new_tech in cycling_set):
                    continue

            # 2. Timeseries point count bound from DuckDB
            bounds = self.db.connection.execute(
                "SELECT count(*) FROM timeseries WHERE dataset_id = ?",
                [ex_id],
            ).fetchone()
            if not bounds:
                continue

            n_pts2 = int(bounds[0])
            if n_pts2 == 0 or n_pts1 <= n_pts2:
                continue

            # 3. Quick check: first_n_fingerprint mismatch (when both datasets have >= 100 points)
            if n_pts2 >= 100 and n_pts1 >= 100:
                new_fp = compute_timeseries_fingerprint(df)
                rf_row = self.db.connection.execute(
                    "SELECT first_n_fingerprint FROM raw_files WHERE file_hash = ?",
                    [ex_ds.get("file_hash")],
                ).fetchone()
                if rf_row and rf_row[0] and new_fp and rf_row[0] != new_fp:
                    continue

            # 4. Absolute start datetime consistency (when known on both)
            ex_meta = self.catalog.get_dataset_metadata(ex_id)
            ex_dt = parse_datetime_flexible(
                (ex_meta.header_extra.get("started") if ex_meta and ex_meta.header_extra else None)
                or (ex_meta.header_extra.get("startdate") if ex_meta and ex_meta.header_extra else None)
                or (ex_meta.header_extra.get("acquisition_started_on") if ex_meta and ex_meta.header_extra else None)
                or (ex_meta.header_extra.get("timestamp") if ex_meta and ex_meta.header_extra else None)
            )
            if new_dt is not None and ex_dt is not None and new_dt.date() != ex_dt.date():
                continue

            # 4. First N points value comparison
            ex_df = self.catalog.get_timeseries(ex_id, apply_origin=False)
            if ex_df is None or ex_df.empty:
                continue

            if check_is_extension(df, ex_df):
                exp_row = self.db.connection.execute(
                    """
                    SELECT e.experiment_id, e.name, e.start_date
                    FROM experiment_members em
                    JOIN experiments e ON em.experiment_id = e.experiment_id
                    WHERE em.dataset_id = ?
                    LIMIT 1
                    """,
                    [ex_id],
                ).fetchone()
                matched_exp_id = exp_row[0] if exp_row else "unknown"
                matched_exp_name = exp_row[1] if exp_row else matched_exp_id

                added_points = n_pts1 - n_pts2
                new_cyc = int(df[CYCLE_COL].max()) if CYCLE_COL in df.columns else 0
                ex_cyc = int(ex_df[CYCLE_COL].max()) if CYCLE_COL in ex_df.columns else 0
                added_cycles = max(0, new_cyc - ex_cyc)

                return {
                    "type": "extension",
                    "new_filename": path.name,
                    "new_path": path,
                    "new_metadata": meta,
                    "matched_dataset_id": ex_id,
                    "matched_source_filename": ex_ds.get("source_filename") or ex_ds.get("name") or ex_id,
                    "matched_experiment_id": matched_exp_id,
                    "matched_experiment_name": matched_exp_name,
                    "added_points": added_points,
                    "added_cycles": added_cycles,
                    "stored_points": n_pts2,
                    "new_points": n_pts1,
                }

        return None

    def use_file_as_source(self, duplicate_match: dict[str, Any]) -> dict[str, Any]:
        """Replace existing dataset with the higher-fidelity duplicate file and update experiment metadata."""
        dataset_id = duplicate_match["matched_dataset_id"]
        new_path = duplicate_match["new_path"]
        exp_id = duplicate_match.get("matched_experiment_id")

        res = self.replace_dataset_file(dataset_id, new_path)

        # Update experiment start_date if new metadata provided one and experiment has none
        new_meta = duplicate_match.get("new_metadata")
        if new_meta and exp_id:
            dt = parse_datetime_flexible(
                (new_meta.header_extra.get("startdate") if new_meta.header_extra else None)
                or (new_meta.header_extra.get("started") if new_meta.header_extra else None)
                or (new_meta.header_extra.get("acquisition_started_on") if new_meta.header_extra else None)
                or (new_meta.header_extra.get("timestamp") if new_meta.header_extra else None)
            )
            if dt:
                s_date = dt.date().isoformat()
                exp = self.catalog.get_experiment(exp_id)
                replaceable = exp.get("start_date_source") in ("none", "filename") and not exp.get("start_date_confirmed") if exp else False
                if exp and (not exp.get("start_date") or replaceable):
                    self.catalog.update_experiment(exp_id, start_date=s_date, start_date_source="file")

        return res

    def import_files(
        self,
        file_paths: list[str | Path],
        sample_id: str | None = None,
        batch_id: str | None = None,
        skip_hash_duplicates: bool = True,
        skip_format_duplicates: bool = False,
        gap_threshold_hours: float = 48.0,
        split_series: set[str] | None = None,
        progress: Callable[[str, int, int, str], None] | None = None,
    ) -> ImportResult:
        """Import a batch of files into the project database transactionally.

        Args:
            file_paths: List of file paths to import.
            sample_id: Optional sample ID to assign to imported datasets.
            batch_id: Optional batch ID to assign to imported datasets.
            skip_hash_duplicates: If True, files whose SHA-256 is already stored in datasets are skipped.
            gap_threshold_hours: Time gap threshold for candidate experiment grouping.
            split_series: Series roots (``base_name`` of a proposed experiment) the user chose NOT to assemble in the import dialog:
                each of their files becomes its own experiment (Phase 12a).

        Returns:
            ImportResult containing statistics and IDs of imported entities.

        ``progress(stage, k, n, file name)`` is called when the work on each file starts: stage ``"read"`` (k of n files read and parsed)
        and then ``"store"`` (k of n datasets written). It runs in the importing thread; an exception in it is logged and ignored.
        """

        def report(stage: str, k: int, n: int, name: str) -> None:
            if progress is None:
                return
            try:
                progress(stage, k, n, name)
            except Exception:  # a broken progress display must never fail an import
                logger.exception("Import progress callback failed")

        # 0. Clean up any existing orphan raw files before import
        self.cleanup_orphan_raw_files()

        result = ImportResult()
        parsed_items: list[tuple[pd.DataFrame, DatasetMetadata]] = []
        loop_files: list[tuple[Path, str]] = []
        protocols: list[Any] = []  # EC-Lab settings files (.mps) of this import
        raw_files_info: dict[str, tuple[str, int, float, str | None, str]] = {}

        resolved_paths = [Path(p).resolve() for p in file_paths]
        # Phase 12b: the series' .mps next to the data files is read even when it was not selected (programmed currents)
        for sib in sibling_settings_files(resolved_paths, resolved_paths):
            try:
                protocols.append(parse_biologic_mps(sib))
                result.helper_files.append((sib.name, "EC-Lab settings found next to the data files (not selected): protocol read"))
            except (ValueError, OSError) as e:
                result.warnings.append(f"Could not read the EC-Lab settings file {sib.name}: {e}")
        # 1. Read files, verify hash, buffer raw metadata, parse into canonical model
        for k_file, f_path in enumerate(file_paths, start=1):
            path = Path(f_path).resolve()
            report("read", k_file, len(file_paths), path.name)
            if not path.is_file():
                warn = f"File not found: {path}"
                result.warnings.append(warn)
                result.failed_files.append((path.name, "File not found"))
                logger.warning(warn)
                continue

            blob = path.read_bytes()
            file_hash = hashlib.sha256(blob).hexdigest()
            now_iso = datetime.now(UTC).isoformat()
            mtime = path.stat().st_mtime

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

            # Buffer raw metadata (no blobs stored per Phase 8h)
            raw_files_info[file_hash] = (path.name, len(blob), mtime, None, now_iso)

            # Check if file is a BioLogic Loop index helper file
            fmt = detect_file_format(path)
            if fmt == "biologic_loop":
                loop_files.append((path, file_hash))
                result.imported_files.append(path.name)
                continue
            if fmt == "generic":
                source_mpr = companion_export_of(path, resolved_paths)
                if source_mpr:
                    raw_files_info.pop(file_hash, None)
                    result.helper_files.append((path.name, f"partial EC-Lab export of {source_mpr} (the .mpr is imported)"))
                    continue
            if fmt in ("biologic_mps", "biologic_log"):
                raw_files_info.pop(file_hash, None)
                if fmt == "biologic_log":
                    result.helper_files.append((path.name, "EC-Lab log (.mpl): not needed, not imported"))
                    continue
                try:
                    protocol = parse_biologic_mps(path)
                except (ValueError, OSError) as e:
                    result.warnings.append(f"Could not read the EC-Lab settings file {path.name}: {e}")
                    logger.warning("Could not read settings file %s: %s", path.name, e)
                    continue
                protocols.append(protocol)
                result.warnings.extend(protocol.warnings)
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
                    raw_files_info.pop(file_hash, None)
                    continue

            fp = compute_timeseries_fingerprint(df) if not df.empty else None
            raw_files_info[file_hash] = (path.name, len(blob), mtime, fp, now_iso)

            meta.file_hash = file_hash
            meta.source_filename = path.name
            meta.notes = ""  # Rule 2: Notes are user-only and start EMPTY
            if sample_id and not meta.sample_id:
                meta.sample_id = sample_id

            # Check for empty PEIS files: skip with clear reason without failing
            if meta.technique == "peis" and (len(df) == 0 or not meta.eis_spectra):
                skip_msg = f"Empty PEIS run (0 points): {path.name}"
                result.skipped_files.append(path.name)
                result.warnings.append(skip_msg)
                raw_files_info.pop(file_hash, None)
                logger.info(skip_msg)
                continue

            # Check for extended continuation of an existing dataset in the project
            matched_ext = self._find_existing_value_extension(df, meta, path)
            if matched_ext is not None:
                raw_files_info.pop(file_hash, None)
                self.replace_dataset_file(matched_ext["matched_dataset_id"], path)
                result.updated_files.append(path.name)
                result.update_matches.append(matched_ext)
                update_msg = (
                    f"Updated file '{path.name}': +{matched_ext['added_points']} points / "
                    f"+{matched_ext['added_cycles']} cycles for existing dataset '{matched_ext['matched_source_filename']}' "
                    f"in Experiment '{matched_ext['matched_experiment_name']}'"
                )
                result.warnings.append(update_msg)
                logger.info(update_msg)
                continue

            # Check value-based duplicate against datasets ALREADY in the project
            matched_dup = self._find_existing_value_duplicate(df, meta, path)
            if matched_dup is not None:
                raw_files_info.pop(file_hash, None)
                result.skipped_files.append(path.name)
                warn_msg = (
                    f"File '{path.name}' is a duplicate of '{matched_dup['matched_source_filename']}' "
                    f"in Experiment '{matched_dup['matched_experiment_name']}'"
                )
                result.warnings.append(warn_msg)
                result.duplicate_matches.append(matched_dup)
                logger.info("Skipped value-based duplicate: %s", warn_msg)
                continue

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
                    if d_stem and (
                        d_stem == target_stem or d_stem.startswith(target_stem) or target_stem.startswith(d_stem)
                    ):
                        matched = True
                        d_id = d_rec["dataset_id"]
                        d_meta = self.catalog.get_dataset_metadata(d_id)
                        if d_meta:
                            if d_meta.header_extra is None:
                                d_meta.header_extra = {}
                            d_meta.header_extra["loop_start_rows"] = loop_indices
                            d_meta.header_extra["loop_filename"] = loop_path.name
                            d_df = self.catalog.get_timeseries(d_id, apply_origin=False)
                            loop_warns = validate_loop_indexes(d_df, loop_indices)
                            if loop_warns:
                                d_meta.parser_warnings.extend(loop_warns)
                                result.warnings.extend(loop_warns)
                            self.catalog.update_dataset_metadata(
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
            return result

        # Programmed protocol (.mps) of each data file it describes (Phase 12a): labels and checks the rate steps
        if protocols:
            result.warnings.extend(attach_protocols(parsed_items, protocols))
            for protocol in protocols:
                n = sum(1 for _df, m in parsed_items if (m.header_extra or {}).get("ec_lab_protocol", {}).get("settings_file") == protocol.filename)
                result.helper_files.append((protocol.filename, f"EC-Lab settings: protocol attached to {n} data file(s)"))

        # 2. Duplicate detection by values & experiment linking
        groups = group_datasets_into_experiments(parsed_items, gap_threshold_hours=gap_threshold_hours)
        if split_series:
            groups = split_groups(groups, split_series, gap_threshold_hours=gap_threshold_hours)

        # Remove skipped format duplicates from raw_files_info so they are not inserted into raw_files
        if skip_format_duplicates:
            for grp in groups:
                for mem in grp.members:
                    if mem.is_duplicate and mem.metadata.file_hash:
                        raw_files_info.pop(mem.metadata.file_hash, None)

        # 3. Transactional database commit: each file is one isolated transaction
        n_to_store = sum(len(g.members) for g in groups)
        n_stored = 0
        for grp in groups:
            exp_id = self.catalog.get_next_experiment_id()
            exp_created = False

            # Calculate time_offset_s for members
            exp_start_dt = None
            for mem in grp.members:
                hdr = mem.metadata.header_extra if mem.metadata and mem.metadata.header_extra else {}
                dt = parse_datetime_flexible(
                    hdr.get("started")
                    or hdr.get("startdate")
                    or hdr.get("acquisition_started_on")
                    or hdr.get("timestamp")
                )
                if dt:
                    exp_start_dt = dt
                    break

            for mem in grp.members:
                if mem.is_duplicate and skip_format_duplicates:
                    logger.info("Will skip duplicate format in batch: %s", mem.metadata.source_filename)
                    if mem.metadata.source_filename:
                        result.skipped_files.append(mem.metadata.source_filename)
                    continue

                ds_id = mem.dataset_id
                src_fn = mem.metadata.source_filename or "unknown"
                was_first_member = not exp_created

                with self.db.lock:
                    self.db.connection.execute("BEGIN TRANSACTION")
                    try:
                        # 1. Insert raw_file row if present
                        if mem.metadata.file_hash and mem.metadata.file_hash in raw_files_info:
                            f_name, f_size, f_mtime, f_fp, f_time = raw_files_info[mem.metadata.file_hash]
                            self.db.connection.execute(
                                """
                                INSERT OR REPLACE INTO raw_files (
                                    file_hash, filename, filesize_bytes, mtime, first_n_fingerprint, imported_at
                                ) VALUES (?, ?, ?, ?, ?, ?)
                                """,
                                [mem.metadata.file_hash, f_name, f_size, f_mtime, f_fp, f_time],
                            )

                        # Insert companion loop raw_file row if present
                        loop_fn = (
                            mem.metadata.header_extra.get("loop_filename")
                            if mem.metadata and mem.metadata.header_extra
                            else None
                        )
                        if loop_fn:
                            for l_path, l_hash in loop_files:
                                if l_path.name == loop_fn and l_hash in raw_files_info:
                                    lf_name, lf_size, lf_mtime, lf_fp, lf_time = raw_files_info[l_hash]
                                    self.db.connection.execute(
                                        """
                                        INSERT OR REPLACE INTO raw_files (
                                            file_hash, filename, filesize_bytes, mtime, first_n_fingerprint, imported_at
                                        ) VALUES (?, ?, ?, ?, ?, ?)
                                        """,
                                        [l_hash, lf_name, lf_size, lf_mtime, lf_fp, lf_time],
                                    )

                        # 2. Ensure parent experiment exists
                        if not exp_created:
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
                                    description=grp.description,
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
                                composition=grp.composition,
                                composition_source=grp.composition_source,
                                composition_confirmed=grp.composition_confirmed,
                                filename_c_rate=grp.filename_c_rate,
                                description=grp.description,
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
                                characteristic_mass_g=grp.characteristic_mass_g,
                                characteristic_mass_source=grp.characteristic_mass_source,
                                characteristic_mass_confirmed=grp.characteristic_mass_confirmed,
                                composite_mass_g=grp.composite_mass_g,
                                composite_mass_source=grp.composite_mass_source,
                                composite_mass_confirmed=grp.composite_mass_confirmed,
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
                            exp_created = True
                            if exp_id not in result.imported_experiment_ids:
                                result.imported_experiment_ids.append(exp_id)

                        # 3. Create dataset
                        n_stored += 1
                        report("store", n_stored, n_to_store, mem.metadata.source_filename or "")
                        if mem.metadata.notes is None:
                            mem.metadata.notes = ""
                        self.catalog.create_dataset(mem.metadata, is_merged=False, batch_id=batch_id)

                        # 4. Link dataset to experiment
                        score_dict = mem.score_breakdown.__dict__ if mem.score_breakdown else None
                        hdr = mem.metadata.header_extra if mem.metadata and mem.metadata.header_extra else {}
                        m_dt = parse_datetime_flexible(
                            hdr.get("started")
                            or hdr.get("startdate")
                            or hdr.get("acquisition_started_on")
                            or hdr.get("timestamp")
                        )
                        t_start = float(mem.df[TIME_COL].iloc[0]) if mem.df is not None and len(mem.df) > 0 else 0.0
                        time_offset_s = 0.0
                        if t_start < 1.0 and exp_start_dt and m_dt and m_dt > exp_start_dt:
                            time_offset_s = (m_dt - exp_start_dt).total_seconds()

                        self.catalog.link_dataset_to_experiment(
                            experiment_id=exp_id,
                            dataset_id=ds_id,
                            sequence_order=mem.sequence_index,
                            is_canonical=not mem.is_duplicate,
                            is_duplicate=mem.is_duplicate,
                            duplicate_of_id=mem.duplicate_of_id,
                            linking_score=(mem.score_breakdown.total_score if mem.score_breakdown else 0.0),
                            score_breakdown=score_dict,
                            time_offset_s=time_offset_s,
                        )

                        # 5. Store timeseries
                        if mem.is_duplicate:
                            result.duplicate_dataset_ids.append(ds_id)
                        elif mem.metadata.header_extra and mem.metadata.header_extra.get("status") == "undecoded":
                            result.imported_dataset_ids.append(ds_id)
                        else:
                            result.imported_dataset_ids.append(ds_id)
                            self.catalog.store_timeseries(ds_id, mem.df)

                        # 6. Store EIS spectra and frequency-domain points if present
                        if mem.metadata.eis_spectra:
                            for spec, pts_df in mem.metadata.eis_spectra:
                                spec.dataset_id = ds_id
                                spec.spectrum_id = f"{ds_id}_{spec.spectrum_index}"
                                self.catalog.save_eis_spectrum(spec, pts_df)

                        self.db.connection.execute("COMMIT")
                        if src_fn and src_fn not in result.imported_files:
                            result.imported_files.append(src_fn)
                    except Exception as exc:
                        self.db.connection.execute("ROLLBACK")
                        if was_first_member:
                            exp_created = False
                            if exp_id in result.imported_experiment_ids:
                                result.imported_experiment_ids.remove(exp_id)
                        err_str = str(exc)
                        logger.exception("Failed to import file %s: %s", src_fn, err_str)
                        result.failed_files.append((src_fn, err_str))
                        result.warnings.append(f"Failed to import file '{src_fn}': {err_str}")

        # Post-batch: set merged_dataset_id on experiments with 2+ cycling members
        for exp_id in result.imported_experiment_ids:
            members = self.catalog.get_experiment_members(exp_id)
            cycling_count = len(
                [
                    m
                    for m in members
                    if not m.get("is_duplicate") and is_cycling(m.get("technique"))
                ]
            )
            if cycling_count >= 2:
                merged_id = f"{exp_id}_merged"
                self.catalog.update_experiment(exp_id, merged_dataset_id=merged_id)
                result.rebuilt_merged_experiment_ids.append(exp_id)

        self.cleanup_orphan_raw_files()

        # At most one CHECKPOINT after the whole batch finishes, under db.lock, logging if it fails
        with self.db.lock:
            try:
                self.db.checkpoint()
            except (duckdb.Error, OSError) as exc:
                logger.warning("Checkpoint after batch import skipped: %s", exc)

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

        # Parse replacement file
        new_df, new_meta, warns = parse_file(path)
        fp = compute_timeseries_fingerprint(new_df) if not new_df.empty else None
        mtime = path.stat().st_mtime
        now_iso = datetime.now(UTC).isoformat()

        # Capture old timeseries row count
        old_df = self.catalog.get_timeseries(dataset_id, apply_origin=False)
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

        # 1b. Characteristic mass
        if exp and (exp.get("characteristic_mass_confirmed") or exp.get("characteristic_mass_source") == "user"):
            char_mass_g = exp.get("characteristic_mass_g")
            user_preserved["characteristic_mass_g"] = char_mass_g
        else:
            char_mass_g = new_meta.characteristic_mass_g
            char_mass_source = "file" if char_mass_g is not None else "none"

        # 2. Area
        if exp and exp.get("area_cm2") is not None:
            area_cm2 = exp.get("area_cm2")
            user_preserved["area_cm2"] = area_cm2
        else:
            area_cm2 = new_meta.area_cm2

        # 3. Theoretical capacity
        if exp and exp.get("theoretical_capacity_mAh_g") is not None:
            theo_cap = exp.get("theoretical_capacity_mAh_g")
            user_preserved["theoretical_capacity_mAh_g"] = theo_cap
        else:
            theo_cap = new_meta.theoretical_capacity_mAh_g

        # 3b. Nominal capacity
        if exp and exp.get("nominal_capacity_mAh") is not None:
            nom_cap = exp.get("nominal_capacity_mAh")
            user_preserved["nominal_capacity_mAh"] = nom_cap
        else:
            nom_cap = new_meta.nominal_capacity_mAh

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

        with self.db.lock:
            self.db.connection.execute("BEGIN TRANSACTION")
            try:
                # Store metadata in raw_files (Phase 8h: no blob)
                self.db.connection.execute(
                    """
                    INSERT OR REPLACE INTO raw_files (
                        file_hash, filename, filesize_bytes, mtime, first_n_fingerprint, imported_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [new_hash, path.name, len(blob), mtime, fp, now_iso],
                )

                if exp_id:
                    self.catalog.update_experiment(
                        exp_id,
                        active_mass_g=active_mass_g,
                        active_mass_source=mass_source,
                        active_mass_confirmed=mass_confirmed,
                        characteristic_mass_g=char_mass_g,
                        characteristic_mass_source=char_mass_source if char_mass_g is not None else "none",
                        characteristic_mass_confirmed=False,
                        area_cm2=area_cm2,
                        theoretical_capacity_mAh_g=theo_cap,
                        nominal_capacity_mAh=nom_cap,
                    )

                # Store replacement timeseries
                self.catalog.store_timeseries(dataset_id, new_df)

                # Store replacement EIS spectra if present
                if new_meta.eis_spectra:
                    self.catalog.delete_drt_for_dataset(dataset_id)
                    self.db.connection.execute(
                        """
                        DELETE FROM eis_points WHERE spectrum_id IN (
                            SELECT spectrum_id FROM eis_spectra WHERE dataset_id = ?
                        )
                        """,
                        [dataset_id],
                    )
                    self.db.connection.execute("DELETE FROM eis_spectra WHERE dataset_id = ?", [dataset_id])
                    for spec, pts_df in new_meta.eis_spectra:
                        spec.dataset_id = dataset_id
                        spec.spectrum_id = f"{dataset_id}_{spec.spectrum_index}"
                        self.catalog.save_eis_spectrum(spec, pts_df)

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
                    self.catalog.rebuild_experiment_merged_dataset(exp_id)

                self.db.connection.execute("COMMIT")
            except Exception:
                self.db.connection.execute("ROLLBACK")
                raise

        # Note: Do not CHECKPOINT inside per-file replace/import workers

        return {
            "dataset_id": dataset_id,
            "old_filename": old_src,
            "new_filename": path.name,
            "old_rows": old_rows,
            "new_rows": len(new_df),
            "preserved_fields": user_preserved,
            "warnings": warns,
        }
