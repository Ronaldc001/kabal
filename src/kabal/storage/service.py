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
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from kabal.core.linking import (
    group_datasets_into_experiments,
)
from kabal.core.model import DatasetMetadata
from kabal.core.parsers import parse_file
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
    warnings: list[str] = field(default_factory=list)
    rebuilt_merged_experiment_ids: list[str] = field(default_factory=list)

    @property
    def total_imported(self) -> int:
        """Total number of newly created datasets (canonical + duplicates)."""
        return len(self.imported_dataset_ids) + len(self.duplicate_dataset_ids)

    def summary(self) -> str:
        """User-readable summary string."""
        lines = [
            f"Import complete: {len(self.imported_dataset_ids)} canonical datasets imported,",
            f"{len(self.duplicate_dataset_ids)} duplicate representations flagged,",
            f"{len(self.imported_experiment_ids)} experiments created,",
            f"{len(self.rebuilt_merged_experiment_ids)} merged cycling datasets built,",
            f"{len(self.skipped_file_hashes)} duplicate files skipped.",
        ]
        if self.warnings:
            lines.append(f"{len(self.warnings)} warning(s) emitted.")
        return " ".join(lines)


class ImportService:
    """Coordinates parsing, deduplication, experiment linking, and DuckDB storage."""

    def __init__(
        self, db: ProjectDatabase, catalog: CatalogManager | None = None
    ) -> None:
        self.db = db
        self.catalog = catalog or CatalogManager(db)

    def import_files(
        self,
        file_paths: list[str | Path],
        sample_id: str | None = None,
        batch_id: str | None = None,
        skip_hash_duplicates: bool = True,
        gap_threshold_hours: float = 48.0,
    ) -> ImportResult:
        """Import a batch of files into the project database.

        Args:
            file_paths: List of file paths to import.
            sample_id: Optional sample ID to assign to imported datasets.
            batch_id: Optional batch ID to assign to imported datasets.
            skip_hash_duplicates: If True, files whose SHA-256 is already stored in raw_files are skipped.
            gap_threshold_hours: Time gap threshold for candidate experiment grouping.

        Returns:
            ImportResult containing statistics and IDs of imported entities.
        """
        result = ImportResult()
        parsed_items: list[tuple[pd.DataFrame, DatasetMetadata]] = []

        # 1. Read files, verify hash, store raw blobs, parse into canonical model
        for f_path in file_paths:
            path = Path(f_path).resolve()
            if not path.is_file():
                warn = f"File not found: {path}"
                result.warnings.append(warn)
                logger.warning(warn)
                continue

            blob = path.read_bytes()
            file_hash = hashlib.sha256(blob).hexdigest()

            # Check hash in raw_files
            existing_row = self.db.connection.execute(
                "SELECT file_hash FROM raw_files WHERE file_hash = ?", [file_hash]
            ).fetchone()

            if existing_row and skip_hash_duplicates:
                result.skipped_file_hashes.append(file_hash)
                logger.info("Skipped duplicate file (by hash %s): %s", file_hash[:8], path.name)
                continue

            # Store raw blob in raw_files
            now_iso = datetime.now(UTC).isoformat()
            self.db.connection.execute(
                """
                INSERT OR REPLACE INTO raw_files (
                    file_hash, filename, filesize_bytes, file_blob, imported_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [file_hash, path.name, len(blob), blob, now_iso],
            )

            # Parse file
            try:
                df, meta, warns = parse_file(path)
            except Exception as e:
                err_msg = f"Failed to parse {path.name}: {e}"
                result.warnings.append(err_msg)
                logger.exception(err_msg)
                continue


            meta.file_hash = file_hash
            meta.source_filename = path.name
            if sample_id and not meta.sample_id:
                meta.sample_id = sample_id

            result.warnings.extend(warns)
            parsed_items.append((df, meta))

        if not parsed_items:
            self.db.checkpoint()
            return result

        # 2. Duplicate detection by values & experiment linking
        groups = group_datasets_into_experiments(
            parsed_items, gap_threshold_hours=gap_threshold_hours
        )

        # 3. Store experiments, datasets, members, and timeseries
        for grp in groups:
            # Assign sequential project experiment ID EXP-xxxx
            exp_id = self.catalog.get_next_experiment_id()
            result.imported_experiment_ids.append(exp_id)

            # Check lab notebook duplicate warning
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
                link_confidence=grp.link_confidence,
                is_ambiguous=grp.is_ambiguous,
                notes="",
            )

            # Store members
            for mem in grp.members:
                ds_id = mem.dataset_id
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

                # Storage size rule: duplicate representations store 0 timeseries rows
                if mem.is_duplicate:
                    result.duplicate_dataset_ids.append(ds_id)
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

                self.catalog.create_dataset(merged_meta, is_merged=True, batch_id=batch_id)
                self.catalog.store_timeseries(merged_id, merged_df)
                self.catalog.update_experiment(exp_id, merged_dataset_id=merged_id)
                result.rebuilt_merged_experiment_ids.append(exp_id)

        self.db.checkpoint()
        return result
