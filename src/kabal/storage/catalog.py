"""Catalog management and CRUD operations for Kabal storage.

Per PRD Section 8.2 and Section 8.3:
- Sequential experiment IDs: EXP-0001, EXP-0002, ...
- Lab notebook ID: optional free-text reference, warns (does not block) on duplicate,
  preserved on reprocess.
- Confirmation states persisted: batch_source/batch_confirmed, cell_id_source/cell_id_confirmed,
  mass_source/mass_confirmed, etc.
- Catalog CRUD for samples, batches, experiments, datasets, experiment members.
- Reprocess: re-runs parser from raw_files blob preserving all user edits.
- Merged cycling cache: derived data rebuilt automatically when members change.
"""

from __future__ import annotations

import json
import logging
import re
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from kabal.core.linking import (
    ExperimentMember,
    format_experiment_display_name,
    merge_experiment_cycling,
)
from kabal.core.model import (
    C_RATE_COL,
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    ENERGY_COL,
    HALF_CYCLE_COL,
    STEP_INDEX_COL,
    STEP_TYPE_COL,
    TEMPERATURE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.parsers import parse_file
from kabal.storage.database import ProjectDatabase

logger = logging.getLogger(__name__)


def _safe_json_loads(val: Any, default: Any) -> Any:
    """Safely parse a JSON string or return default on decode error or empty."""
    if not val:
        return default
    try:
        return json.loads(val)
    except (json.JSONDecodeError, TypeError):
        return default


class CatalogManager:

    """Provides high-level CRUD, search, and reprocessing operations over a Kabal database."""

    def __init__(self, db: ProjectDatabase | duckdb.DuckDBPyConnection) -> None:
        if isinstance(db, ProjectDatabase):
            self._db: ProjectDatabase | None = db
            self._con = db.connection
        else:
            self._db = None
            self._con = db

    @property
    def con(self) -> duckdb.DuckDBPyConnection:
        """DuckDB connection."""
        if self._db is not None:
            return self._db.connection
        return self._con

    # =========================================================================
    # Experiment ID & Notebook ID Validation
    # =========================================================================

    def get_next_experiment_id(self) -> str:
        """Assign sequential, project-unique ID (EXP-0001, EXP-0002, ...) at storage time."""
        row = self.con.execute(
            "SELECT value FROM app_meta WHERE key = 'next_experiment_seq'"
        ).fetchone()
        seq = 1
        if row and row[0]:
            try:
                seq = int(row[0])
            except ValueError:
                seq = 1

        # Check existing experiment IDs to prevent collision
        max_row = self.con.execute(
            "SELECT experiment_id FROM experiments WHERE experiment_id LIKE 'EXP-%' ORDER BY experiment_id DESC LIMIT 1"
        ).fetchone()
        if max_row and max_row[0]:
            m = re.match(r"^EXP-(\d+)$", str(max_row[0]))
            if m:
                max_num = int(m.group(1))
                if max_num >= seq:
                    seq = max_num + 1

        exp_id = f"EXP-{seq:04d}"
        self.con.execute(
            "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('next_experiment_seq', ?)",
            [str(seq + 1)],
        )
        return exp_id

    def check_notebook_id_duplicate(
        self, notebook_id: str | None, current_experiment_id: str | None = None
    ) -> str | None:
        """Check if notebook_id is already used by another experiment.

        Returns warning message string if duplicate found, else None.
        """
        if not notebook_id or not notebook_id.strip():
            return None

        clean_id = notebook_id.strip()
        query = "SELECT experiment_id FROM experiments WHERE notebook_id = ?"
        params: list[Any] = [clean_id]
        if current_experiment_id:
            query += " AND experiment_id != ?"
            params.append(current_experiment_id)

        rows = self.con.execute(query, params).fetchall()
        if rows:
            other_ids = [r[0] for r in rows]
            warning = (
                f"Notebook ID '{clean_id}' is already used by experiment(s): {', '.join(other_ids)}."
            )
            logger.warning(warning)
            return warning
        return None

    # =========================================================================
    # Samples CRUD
    # =========================================================================

    def create_sample(
        self,
        name: str,
        cell_role: str = "active",
        composite_mass_g: float | None = None,
        active_fraction: float = 1.0,
        area_cm2: float | None = None,
        tags: list[str] | None = None,
        notes: str = "",
        sample_id: str | None = None,
    ) -> str:
        """Create a new sample record."""
        sid = sample_id or f"SMP-{uuid.uuid4().hex[:8]}"
        now_iso = datetime.now(UTC).isoformat()
        tags_json = json.dumps(tags or [])

        self.con.execute(
            """
            INSERT INTO samples (
                sample_id, name, cell_role, composite_mass_g, active_fraction,
                area_cm2, tags, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                sid,
                name,
                cell_role,
                composite_mass_g,
                active_fraction,
                area_cm2,
                tags_json,
                notes,
                now_iso,
                now_iso,
            ],
        )
        return sid

    def get_sample(self, sample_id: str) -> dict[str, Any] | None:
        """Fetch sample by sample_id."""
        cursor = self.con.execute(
            "SELECT * FROM samples WHERE sample_id = ?", [sample_id]
        )
        cols = [c[0] for c in cursor.description]
        row = cursor.fetchone()
        if not row:
            return None
        res = dict(zip(cols, row, strict=False))
        if res.get("tags"):
            res["tags"] = _safe_json_loads(res["tags"], [])
        return res

    def list_samples(self) -> list[dict[str, Any]]:
        """List all samples."""
        cursor = self.con.execute("SELECT * FROM samples ORDER BY name ASC")
        cols = [c[0] for c in cursor.description]
        results = []
        for row in cursor.fetchall():
            d = dict(zip(cols, row, strict=False))
            if d.get("tags"):
                d["tags"] = _safe_json_loads(d["tags"], [])
            results.append(d)
        return results


    def update_sample(self, sample_id: str, **kwargs: Any) -> dict[str, Any]:
        """Update sample fields."""
        if not kwargs:
            sample = self.get_sample(sample_id)
            if not sample:
                raise ValueError(f"Sample not found: {sample_id}")
            return sample

        kwargs["updated_at"] = datetime.now(UTC).isoformat()
        if "tags" in kwargs and isinstance(kwargs["tags"], (list, set)):
            kwargs["tags"] = json.dumps(list(kwargs["tags"]))

        set_clauses = [f"{k} = ?" for k in kwargs]
        values = list(kwargs.values()) + [sample_id]
        self.con.execute(
            f"UPDATE samples SET {', '.join(set_clauses)} WHERE sample_id = ?",
            values,
        )
        sample = self.get_sample(sample_id)
        if not sample:
            raise ValueError(f"Sample not found after update: {sample_id}")
        return sample

    def delete_sample(self, sample_id: str, confirm: bool = False) -> bool:
        """Delete sample by sample_id. Requires confirm=True."""
        if not confirm:
            raise ValueError("Sample deletion requires explicit confirmation (confirm=True).")
        self.con.execute("UPDATE datasets SET sample_id = NULL WHERE sample_id = ?", [sample_id])
        self.con.execute("DELETE FROM samples WHERE sample_id = ?", [sample_id])
        return True

    # =========================================================================
    # Batches CRUD
    # =========================================================================

    def create_batch(
        self,
        name: str,
        description: str = "",
        batch_id: str | None = None,
    ) -> str:
        """Create a new batch record."""
        bid = batch_id or name
        now_iso = datetime.now(UTC).isoformat()
        self.con.execute(
            """
            INSERT INTO batches (batch_id, name, description, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [bid, name, description, now_iso, now_iso],
        )
        return bid

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        """Fetch batch by batch_id."""
        cursor = self.con.execute("SELECT * FROM batches WHERE batch_id = ?", [batch_id])
        cols = [c[0] for c in cursor.description]
        row = cursor.fetchone()
        return dict(zip(cols, row, strict=False)) if row else None

    def list_batches(self) -> list[dict[str, Any]]:
        """List all batches."""
        cursor = self.con.execute("SELECT * FROM batches ORDER BY name ASC")
        cols = [c[0] for c in cursor.description]
        return [dict(zip(cols, r, strict=False)) for r in cursor.fetchall()]

    def update_batch(self, batch_id: str, **kwargs: Any) -> dict[str, Any]:
        """Update batch fields."""
        if not kwargs:
            b = self.get_batch(batch_id)
            if not b:
                raise ValueError(f"Batch not found: {batch_id}")
            return b

        kwargs["updated_at"] = datetime.now(UTC).isoformat()
        set_clauses = [f"{k} = ?" for k in kwargs]
        values = list(kwargs.values()) + [batch_id]
        self.con.execute(
            f"UPDATE batches SET {', '.join(set_clauses)} WHERE batch_id = ?",
            values,
        )
        b = self.get_batch(batch_id)
        if not b:
            raise ValueError(f"Batch not found after update: {batch_id}")
        return b

    def delete_batch(self, batch_id: str, confirm: bool = False) -> bool:
        """Delete batch by batch_id. Requires confirm=True."""
        if not confirm:
            raise ValueError("Batch deletion requires explicit confirmation (confirm=True).")
        self.con.execute("UPDATE datasets SET batch_id = NULL WHERE batch_id = ?", [batch_id])
        self.con.execute("DELETE FROM batches WHERE batch_id = ?", [batch_id])
        return True

    # =========================================================================
    # Experiments CRUD
    # =========================================================================

    def create_experiment(
        self,
        experiment_id: str | None = None,
        notebook_id: str | None = None,
        name: str | None = None,
        base_name: str | None = None,
        batch: str | None = None,
        batch_source: str = "none",
        batch_confirmed: bool = False,
        cell_id: str | None = None,
        cell_id_source: str = "none",
        cell_id_confirmed: bool = False,
        channel: int | str | None = None,
        merged_dataset_id: str | None = None,
        link_confidence: float = 0.0,
        is_ambiguous: bool = False,
        notes: str = "",
    ) -> str:
        """Create a new experiment record with sequential ID EXP-xxxx."""
        exp_id = experiment_id or self.get_next_experiment_id()

        # Check notebook ID duplicate warning
        self.check_notebook_id_duplicate(notebook_id, current_experiment_id=exp_id)

        display_name = name
        if not display_name:
            display_name = format_experiment_display_name(
                batch=batch,
                cell_id=cell_id,
                notebook_id=notebook_id,
                fallback=f"Experiment {exp_id}",
            )

        now_iso = datetime.now(UTC).isoformat()
        chan_str = str(channel) if channel is not None else None

        self.con.execute(
            """
            INSERT INTO experiments (
                experiment_id, notebook_id, name, base_name, batch,
                batch_source, batch_confirmed, cell_id, cell_id_source, cell_id_confirmed,
                channel, merged_dataset_id, link_confidence, is_ambiguous, notes,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                exp_id,
                notebook_id,
                display_name,
                base_name,
                batch,
                batch_source,
                batch_confirmed,
                cell_id,
                cell_id_source,
                cell_id_confirmed,
                chan_str,
                merged_dataset_id,
                link_confidence,
                is_ambiguous,
                notes,
                now_iso,
                now_iso,
            ],
        )
        return exp_id

    def get_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        """Fetch experiment by experiment_id, including its members."""
        cursor = self.con.execute(
            "SELECT * FROM experiments WHERE experiment_id = ?", [experiment_id]
        )
        cols = [c[0] for c in cursor.description]
        row = cursor.fetchone()
        if not row:
            return None
        exp = dict(zip(cols, row, strict=False))
        exp["members"] = self.get_experiment_members(experiment_id)
        return exp

    def list_experiments(
        self,
        batch: str | None = None,
        cell_id: str | None = None,
        notebook_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """List experiments with optional filters."""
        query = "SELECT * FROM experiments WHERE 1=1"
        params: list[Any] = []
        if batch:
            query += " AND batch = ?"
            params.append(batch)
        if cell_id:
            query += " AND cell_id = ?"
            params.append(cell_id)
        if notebook_id:
            query += " AND notebook_id = ?"
            params.append(notebook_id)
        query += " ORDER BY experiment_id ASC"

        cursor = self.con.execute(query, params)
        cols = [c[0] for c in cursor.description]
        results = []
        for row in cursor.fetchall():
            exp = dict(zip(cols, row, strict=False))
            exp["members"] = self.get_experiment_members(exp["experiment_id"])
            results.append(exp)
        return results

    def update_experiment(self, experiment_id: str, **kwargs: Any) -> dict[str, Any]:
        """Update experiment fields."""
        if not kwargs:
            exp = self.get_experiment(experiment_id)
            if not exp:
                raise ValueError(f"Experiment not found: {experiment_id}")
            return exp

        if "notebook_id" in kwargs:
            self.check_notebook_id_duplicate(kwargs["notebook_id"], current_experiment_id=experiment_id)

        kwargs["updated_at"] = datetime.now(UTC).isoformat()
        if "channel" in kwargs and kwargs["channel"] is not None:
            kwargs["channel"] = str(kwargs["channel"])

        set_clauses = [f"{k} = ?" for k in kwargs]
        values = list(kwargs.values()) + [experiment_id]
        self.con.execute(
            f"UPDATE experiments SET {', '.join(set_clauses)} WHERE experiment_id = ?",
            values,
        )
        exp = self.get_experiment(experiment_id)
        if not exp:
            raise ValueError(f"Experiment not found after update: {experiment_id}")
        return exp

    def delete_experiment(self, experiment_id: str, confirm: bool = False) -> bool:
        """Delete an experiment and its membership links. Requires confirm=True."""
        if not confirm:
            raise ValueError("Experiment deletion requires explicit confirmation (confirm=True).")

        exp = self.get_experiment(experiment_id)
        if not exp:
            return False

        # If there is a merged dataset, delete it
        merged_id = exp.get("merged_dataset_id")
        if merged_id:
            self.delete_dataset(merged_id, confirm=True)

        self.con.execute(
            "DELETE FROM experiment_members WHERE experiment_id = ?", [experiment_id]
        )
        self.con.execute(
            "DELETE FROM experiments WHERE experiment_id = ?", [experiment_id]
        )
        return True

    # =========================================================================
    # Experiment Members
    # =========================================================================

    def link_dataset_to_experiment(
        self,
        experiment_id: str,
        dataset_id: str,
        sequence_order: int | None = None,
        is_canonical: bool = True,
        is_duplicate: bool = False,
        duplicate_of_id: str | None = None,
        linking_score: float = 0.0,
        score_breakdown: dict[str, Any] | None = None,
    ) -> None:
        """Link a dataset to an experiment in experiment_members table."""
        breakdown_json = json.dumps(score_breakdown) if score_breakdown else None
        self.con.execute(
            """
            INSERT OR REPLACE INTO experiment_members (
                experiment_id, dataset_id, sequence_order, is_canonical,
                is_duplicate, duplicate_of_id, linking_score, score_breakdown_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                experiment_id,
                dataset_id,
                sequence_order,
                is_canonical,
                is_duplicate,
                duplicate_of_id,
                linking_score,
                breakdown_json,
            ],
        )

    def unlink_dataset_from_experiment(self, experiment_id: str, dataset_id: str) -> None:
        """Remove a dataset from an experiment."""
        self.con.execute(
            "DELETE FROM experiment_members WHERE experiment_id = ? AND dataset_id = ?",
            [experiment_id, dataset_id],
        )

    def get_experiment_members(self, experiment_id: str) -> list[dict[str, Any]]:
        """Get member datasets for an experiment ordered by sequence_order."""
        cursor = self.con.execute(
            """
            SELECT m.*, d.name AS dataset_name, d.technique, d.instrument, d.source_filename
            FROM experiment_members m
            LEFT JOIN datasets d ON m.dataset_id = d.dataset_id
            WHERE m.experiment_id = ?
            ORDER BY m.sequence_order ASC NULLS LAST, m.dataset_id ASC
            """,
            [experiment_id],
        )
        cols = [c[0] for c in cursor.description]
        members = []
        for row in cursor.fetchall():
            d = dict(zip(cols, row, strict=False))
            if d.get("score_breakdown_json"):
                d["score_breakdown"] = _safe_json_loads(d["score_breakdown_json"], None)
            members.append(d)
        return members


    # =========================================================================
    # Datasets CRUD & Metadata
    # =========================================================================

    def create_dataset(
        self,
        metadata: DatasetMetadata,
        is_merged: bool = False,
        batch_id: str | None = None,
    ) -> str:
        """Create a dataset record from DatasetMetadata."""
        now_iso = datetime.now(UTC).isoformat()
        header_extra_json = json.dumps(metadata.header_extra, default=str)
        warnings_json = json.dumps(metadata.parser_warnings)
        tags_json = json.dumps(metadata.tags)

        self.con.execute(
            """
            INSERT OR REPLACE INTO datasets (
                dataset_id, name, technique, instrument, source_filename,
                file_hash, sample_id, batch_id, mass_type, composite_mass_g,
                active_fraction, active_mass_g, mass_source, mass_confirmed,
                theoretical_capacity_mAh_g, theoretical_capacity_source, theoretical_capacity_confirmed,
                nominal_capacity_mAh, nominal_capacity_source, nominal_capacity_confirmed,
                area_cm2, first_half_cycle, header_extra_json, parser_warnings_json,
                tags, notes, is_merged, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                metadata.dataset_id,
                metadata.name,
                metadata.technique,
                metadata.instrument,
                metadata.source_filename,
                metadata.file_hash,
                metadata.sample_id,
                batch_id,
                metadata.mass_type,
                metadata.composite_mass_g,
                metadata.active_fraction,
                metadata.active_mass_g,
                metadata.mass_source,
                metadata.mass_confirmed,
                metadata.theoretical_capacity_mAh_g,
                metadata.theoretical_capacity_source,
                metadata.theoretical_capacity_confirmed,
                metadata.nominal_capacity_mAh,
                metadata.nominal_capacity_source,
                metadata.nominal_capacity_confirmed,
                metadata.area_cm2,
                metadata.first_half_cycle,
                header_extra_json,
                warnings_json,
                tags_json,
                metadata.notes,
                is_merged,
                now_iso,
                now_iso,
            ],
        )
        return metadata.dataset_id

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        """Fetch raw dataset row by dataset_id as dictionary."""
        cursor = self.con.execute(
            "SELECT * FROM datasets WHERE dataset_id = ?", [dataset_id]
        )
        cols = [c[0] for c in cursor.description]
        row = cursor.fetchone()
        if not row:
            return None
        res = dict(zip(cols, row, strict=False))
        if res.get("header_extra_json"):
            res["header_extra"] = _safe_json_loads(res["header_extra_json"], {})
        if res.get("parser_warnings_json"):
            res["parser_warnings"] = _safe_json_loads(res["parser_warnings_json"], [])
        if res.get("tags"):
            res["tags"] = _safe_json_loads(res["tags"], [])

        # Join cell_role and sample_name from samples table
        res["cell_role"] = "active"
        if res.get("sample_id"):
            sample = self.get_sample(res["sample_id"])
            if sample:
                res["cell_role"] = sample.get("cell_role", "active")
                res["sample_name"] = sample.get("name")
        return res


    def get_dataset_metadata(self, dataset_id: str) -> DatasetMetadata | None:
        """Reconstruct DatasetMetadata instance from database record."""
        row = self.get_dataset(dataset_id)
        if not row:
            return None

        return DatasetMetadata(
            dataset_id=row["dataset_id"],
            name=row["name"],
            sample_id=row.get("sample_id"),
            cell_role=row.get("cell_role", "active"),
            technique=row.get("technique") or "unknown",
            instrument=row.get("instrument") or "unknown",
            source_filename=row.get("source_filename") or "",
            file_hash=row.get("file_hash") or "",
            import_date=row.get("created_at") or "",
            mass_type=row.get("mass_type") or "active",
            composite_mass_g=row.get("composite_mass_g"),
            active_fraction=row.get("active_fraction") if row.get("active_fraction") is not None else 1.0,
            active_mass_g=row.get("active_mass_g"),
            mass_source=row.get("mass_source") or "none",
            mass_confirmed=bool(row.get("mass_confirmed")),
            theoretical_capacity_mAh_g=row.get("theoretical_capacity_mAh_g"),
            theoretical_capacity_source=row.get("theoretical_capacity_source") or "none",
            theoretical_capacity_confirmed=bool(row.get("theoretical_capacity_confirmed")),
            nominal_capacity_mAh=row.get("nominal_capacity_mAh"),
            nominal_capacity_source=row.get("nominal_capacity_source") or "none",
            nominal_capacity_confirmed=bool(row.get("nominal_capacity_confirmed")),
            header_extra=row.get("header_extra") or {},
            area_cm2=row.get("area_cm2"),
            first_half_cycle=row.get("first_half_cycle") or "charge",
            tags=row.get("tags") or [],
            notes=row.get("notes") or "",
            parser_warnings=row.get("parser_warnings") or [],
        )

    def list_datasets(
        self,
        sample_id: str | None = None,
        batch_id: str | None = None,
        include_merged: bool = True,
        include_duplicates: bool = True,
    ) -> list[dict[str, Any]]:
        """List datasets with optional filtering."""
        query = "SELECT d.* FROM datasets d WHERE 1=1"
        params: list[Any] = []
        if sample_id:
            query += " AND d.sample_id = ?"
            params.append(sample_id)
        if batch_id:
            query += " AND d.batch_id = ?"
            params.append(batch_id)
        if not include_merged:
            query += " AND d.is_merged = FALSE"
        if not include_duplicates:
            query += " AND d.dataset_id NOT IN (SELECT dataset_id FROM experiment_members WHERE is_duplicate = TRUE)"
        query += " ORDER BY d.created_at ASC"

        cursor = self.con.execute(query, params)
        cols = [c[0] for c in cursor.description]
        results = []
        for row in cursor.fetchall():
            d = dict(zip(cols, row, strict=False))
            if d.get("header_extra_json"):
                d["header_extra"] = _safe_json_loads(d["header_extra_json"], {})
            if d.get("parser_warnings_json"):
                d["parser_warnings"] = _safe_json_loads(d["parser_warnings_json"], [])
            if d.get("tags"):
                d["tags"] = _safe_json_loads(d["tags"], [])
            results.append(d)
        return results


    def update_dataset_metadata(self, dataset_id: str, **kwargs: Any) -> dict[str, Any]:
        """Update dataset metadata fields."""
        if not kwargs:
            ds = self.get_dataset(dataset_id)
            if not ds:
                raise ValueError(f"Dataset not found: {dataset_id}")
            return ds

        # Delegate cell_role to samples table
        cell_role = kwargs.pop("cell_role", None)
        if cell_role is not None:
            curr_ds = self.get_dataset(dataset_id)
            sid = curr_ds.get("sample_id") if curr_ds else None
            if not sid:
                s_name = curr_ds.get("name") if curr_ds else dataset_id
                sid = self.create_sample(name=s_name, cell_role=cell_role)
                kwargs["sample_id"] = sid
            else:
                self.update_sample(sid, cell_role=cell_role)

        # Ensure sample record exists if sample_id is explicitly set
        if kwargs.get("sample_id"):
            sid = kwargs["sample_id"]
            if not self.get_sample(sid):
                curr_ds = self.get_dataset(dataset_id)
                current_role = curr_ds.get("cell_role", "active") if curr_ds else "active"
                self.create_sample(sample_id=sid, name=sid, cell_role=current_role)

        kwargs["updated_at"] = datetime.now(UTC).isoformat()
        if "header_extra" in kwargs:
            kwargs["header_extra_json"] = json.dumps(kwargs.pop("header_extra"), default=str)
        if "parser_warnings" in kwargs:
            kwargs["parser_warnings_json"] = json.dumps(kwargs.pop("parser_warnings"))
        if "tags" in kwargs and isinstance(kwargs["tags"], (list, set)):
            kwargs["tags"] = json.dumps(list(kwargs["tags"]))

        set_clauses = [f"{k} = ?" for k in kwargs]
        values = list(kwargs.values()) + [dataset_id]
        self.con.execute(
            f"UPDATE datasets SET {', '.join(set_clauses)} WHERE dataset_id = ?",
            values,
        )
        ds = self.get_dataset(dataset_id)
        if not ds:
            raise ValueError(f"Dataset not found after update: {dataset_id}")
        return ds

    def delete_dataset(self, dataset_id: str, confirm: bool = False) -> bool:
        """Delete dataset and its timeseries. Requires confirm=True."""
        if not confirm:
            raise ValueError("Dataset deletion requires explicit confirmation (confirm=True).")

        self.con.execute("DELETE FROM timeseries WHERE dataset_id = ?", [dataset_id])
        self.con.execute("DELETE FROM experiment_members WHERE dataset_id = ?", [dataset_id])
        self.con.execute("DELETE FROM datasets WHERE dataset_id = ?", [dataset_id])
        return True

    # =========================================================================
    # Timeseries Storage & Retrieval
    # =========================================================================

    def store_timeseries(self, dataset_id: str, df: pd.DataFrame) -> None:
        """Store timeseries rows in DuckDB using high-speed registered view.

        Table is keyed by (dataset_id, row_index).
        """
        # Delete existing timeseries if any
        self.con.execute("DELETE FROM timeseries WHERE dataset_id = ?", [dataset_id])

        if df.empty:
            return

        df_insert = df.copy()
        df_insert["dataset_id"] = dataset_id
        df_insert["row_index"] = np.arange(len(df_insert), dtype=np.int64)

        # Standardize required columns
        for col in [
            TIME_COL,
            VOLTAGE_COL,
            CURRENT_COL,
            STEP_INDEX_COL,
            STEP_TYPE_COL,
            HALF_CYCLE_COL,
            CYCLE_COL,
            CAPACITY_COL,
            ENERGY_COL,
            C_RATE_COL,
            "instrument_capacity_Ah",
            TEMPERATURE_COL,
        ]:
            if col not in df_insert.columns:
                df_insert[col] = None

        df_insert[STEP_TYPE_COL] = df_insert[STEP_TYPE_COL].astype(str).replace({"nan": None, "None": None})

        view_name = f"view_ts_{uuid.uuid4().hex[:8]}"
        self.con.register(view_name, df_insert)
        try:
            self.con.execute(
                f"""
                INSERT INTO timeseries (
                    dataset_id, row_index, time_s, voltage_V, current_A,
                    step_index, step_type, half_cycle, cycle,
                    capacity_Ah, energy_Wh, c_rate, instrument_capacity_Ah, temperature_C
                )
                SELECT
                    dataset_id, row_index, time_s, voltage_V, current_A,
                    step_index, step_type, half_cycle, cycle,
                    capacity_Ah, energy_Wh, c_rate, instrument_capacity_Ah, temperature_C
                FROM {view_name}
                """
            )
        finally:
            self.con.unregister(view_name)

    def get_timeseries(self, dataset_id: str) -> pd.DataFrame:
        """Fetch timeseries as canonical DataFrame ordered by row_index."""
        df = self.con.execute(
            """
            SELECT
                time_s, voltage_V, current_A, step_index, step_type,
                half_cycle, cycle, capacity_Ah, energy_Wh, c_rate,
                instrument_capacity_Ah, temperature_C
            FROM timeseries
            WHERE dataset_id = ?
            ORDER BY row_index ASC
            """,
            [dataset_id],
        ).df()

        # Clean null columns if all NaN
        if "instrument_capacity_Ah" in df.columns and df["instrument_capacity_Ah"].isna().all():
            df = df.drop(columns=["instrument_capacity_Ah"])
        if "temperature_C" in df.columns and df["temperature_C"].isna().all():
            df = df.drop(columns=["temperature_C"])

        return df

    # =========================================================================
    # Merged Cycling Cache Rebuild
    # =========================================================================

    def rebuild_experiment_merged_dataset(self, experiment_id: str) -> str | None:
        """Rebuild derived merged cycling dataset for an experiment.

        Returns user notification string if rebuilt, else None.
        """
        exp = self.get_experiment(experiment_id)
        if not exp:
            return None

        # Fetch canonical members
        members_info = [
            m for m in self.get_experiment_members(experiment_id)
            if m.get("is_canonical") and not m.get("is_duplicate")
        ]

        # Filter for cycling / mod-bat members
        cycling_members: list[ExperimentMember] = []
        for m_info in members_info:
            ds_id = m_info["dataset_id"]
            meta = self.get_dataset_metadata(ds_id)
            if not meta:
                continue
            df = self.get_timeseries(ds_id)
            if df.empty:
                continue
            tech = m_info.get("technique") or meta.technique
            t_start = float(df[TIME_COL].iloc[0]) if len(df) > 0 else 0.0
            t_end = float(df[TIME_COL].iloc[-1]) if len(df) > 0 else 0.0
            exp_mem = ExperimentMember(
                dataset_id=ds_id,
                metadata=meta,
                df=df,
                sequence_index=m_info.get("sequence_order"),
                technique=tech,
                t_start_s=t_start,
                t_end_s=t_end,
            )
            cycling_members.append(exp_mem)

        if len(cycling_members) < 2:
            old_merged_id = exp.get("merged_dataset_id")
            if old_merged_id:
                self.delete_dataset(old_merged_id, confirm=True)
                self.update_experiment(experiment_id, merged_dataset_id=None)
            return None

        # Merge using core/linking
        merged = merge_experiment_cycling(cycling_members)
        if merged is not None:

            merged_df, merged_meta = merged
            merged_id = exp.get("merged_dataset_id") or f"{experiment_id}_merged"
            merged_meta.dataset_id = merged_id
            merged_meta.name = f"{exp['name']} (Merged Cycling)"
            merged_meta.technique = "cycling"

            # Store metadata & timeseries
            self.create_dataset(merged_meta, is_merged=True)
            self.store_timeseries(merged_id, merged_df)

            if exp.get("merged_dataset_id") != merged_id:
                self.update_experiment(experiment_id, merged_dataset_id=merged_id)

            notice = f"Rebuilt merged dataset for experiment {experiment_id}."
            logger.info(notice)
            return notice
        else:
            # If no merged dataset could be created but one existed previously, remove it
            old_merged_id = exp.get("merged_dataset_id")
            if old_merged_id:
                self.delete_dataset(old_merged_id, confirm=True)
                self.update_experiment(experiment_id, merged_dataset_id=None)
            return None

    # =========================================================================
    # Reprocess from Stored Raw Files
    # =========================================================================

    def reprocess_dataset(
        self, dataset_id: str, preserve_user_edits: bool = True
    ) -> tuple[dict[str, Any], list[str]]:
        """Reprocess dataset from its stored raw file blob.

        Per PRD Section 8.3:
        - Only fields whose *_source is 'file' (or 'none') are refreshed.
        - User-entered or confirmed fields (mass, area, theoretical capacity, names,
          batch, cell_id, links, cell_role, notebook_id) are NEVER overwritten.
        - Rebuilds merged cycling dataset if this dataset belongs to an experiment.
        """
        ds = self.get_dataset(dataset_id)
        if not ds:
            raise ValueError(f"Dataset not found: {dataset_id}")

        file_hash = ds.get("file_hash")
        if not file_hash:
            raise ValueError(f"Dataset {dataset_id} has no file_hash and cannot be reprocessed.")

        raw_row = self.con.execute(
            "SELECT filename, file_blob FROM raw_files WHERE file_hash = ?", [file_hash]
        ).fetchone()
        if not raw_row:
            raise ValueError(f"Raw file blob not found for hash: {file_hash}")

        raw_filename, raw_blob = raw_row[0], raw_row[1]

        # Write to temporary file with original filename suffix
        ext = Path(raw_filename).suffix
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(bytes(raw_blob))
            tmp_path = Path(tmp.name)

        try:
            new_df, new_meta, warnings = parse_file(tmp_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink()

        # Build updated metadata preserving user edits
        updated_fields: dict[str, Any] = {}

        if preserve_user_edits:
            # Name: preserve if custom or confirmed
            updated_fields["name"] = ds["name"]

            # Mass preservation:
            if ds.get("mass_confirmed") or ds.get("mass_source") == "user":
                updated_fields["composite_mass_g"] = ds.get("composite_mass_g")
                updated_fields["active_fraction"] = ds.get("active_fraction")
                updated_fields["active_mass_g"] = ds.get("active_mass_g")
                updated_fields["mass_type"] = ds.get("mass_type")
                updated_fields["mass_source"] = ds.get("mass_source")
                updated_fields["mass_confirmed"] = ds.get("mass_confirmed")
            else:
                updated_fields["composite_mass_g"] = new_meta.composite_mass_g
                updated_fields["active_fraction"] = new_meta.active_fraction
                updated_fields["active_mass_g"] = new_meta.active_mass_g
                updated_fields["mass_type"] = new_meta.mass_type
                updated_fields["mass_source"] = new_meta.mass_source
                updated_fields["mass_confirmed"] = new_meta.mass_confirmed

            # Theoretical capacity preservation:
            if (
                ds.get("theoretical_capacity_confirmed")
                or ds.get("theoretical_capacity_source") == "user"
            ):
                updated_fields["theoretical_capacity_mAh_g"] = ds.get("theoretical_capacity_mAh_g")
                updated_fields["theoretical_capacity_source"] = ds.get("theoretical_capacity_source")
                updated_fields["theoretical_capacity_confirmed"] = ds.get("theoretical_capacity_confirmed")
            else:
                updated_fields["theoretical_capacity_mAh_g"] = new_meta.theoretical_capacity_mAh_g
                updated_fields["theoretical_capacity_source"] = new_meta.theoretical_capacity_source
                updated_fields["theoretical_capacity_confirmed"] = new_meta.theoretical_capacity_confirmed

            # Nominal capacity preservation:
            if ds.get("nominal_capacity_confirmed") or ds.get("nominal_capacity_source") == "user":
                updated_fields["nominal_capacity_mAh"] = ds.get("nominal_capacity_mAh")
                updated_fields["nominal_capacity_source"] = ds.get("nominal_capacity_source")
                updated_fields["nominal_capacity_confirmed"] = ds.get("nominal_capacity_confirmed")
            else:
                updated_fields["nominal_capacity_mAh"] = new_meta.nominal_capacity_mAh
                updated_fields["nominal_capacity_source"] = new_meta.nominal_capacity_source
                updated_fields["nominal_capacity_confirmed"] = new_meta.nominal_capacity_confirmed

            # Area preservation:
            if ds.get("area_cm2") is not None and new_meta.area_cm2 is None:
                updated_fields["area_cm2"] = ds.get("area_cm2")
            else:
                updated_fields["area_cm2"] = new_meta.area_cm2

        else:
            updated_fields["composite_mass_g"] = new_meta.composite_mass_g
            updated_fields["active_fraction"] = new_meta.active_fraction
            updated_fields["active_mass_g"] = new_meta.active_mass_g
            updated_fields["mass_type"] = new_meta.mass_type
            updated_fields["mass_source"] = new_meta.mass_source
            updated_fields["mass_confirmed"] = new_meta.mass_confirmed
            updated_fields["theoretical_capacity_mAh_g"] = new_meta.theoretical_capacity_mAh_g
            updated_fields["theoretical_capacity_source"] = new_meta.theoretical_capacity_source
            updated_fields["theoretical_capacity_confirmed"] = new_meta.theoretical_capacity_confirmed
            updated_fields["nominal_capacity_mAh"] = new_meta.nominal_capacity_mAh
            updated_fields["nominal_capacity_source"] = new_meta.nominal_capacity_source
            updated_fields["nominal_capacity_confirmed"] = new_meta.nominal_capacity_confirmed
            updated_fields["area_cm2"] = new_meta.area_cm2

        # Parser extra & warnings are refreshed
        updated_fields["header_extra"] = new_meta.header_extra
        updated_fields["parser_warnings"] = warnings
        updated_fields["first_half_cycle"] = new_meta.first_half_cycle

        self.update_dataset_metadata(dataset_id, **updated_fields)

        # Check membership: if duplicate representation, do not store timeseries
        mem_row = self.con.execute(
            "SELECT experiment_id, is_duplicate FROM experiment_members WHERE dataset_id = ?",
            [dataset_id],
        ).fetchone()

        is_duplicate = bool(mem_row[1]) if mem_row else False
        if not is_duplicate:
            self.store_timeseries(dataset_id, new_df)

        # If part of an experiment, rebuild merged cycling cache
        if mem_row and mem_row[0]:
            self.rebuild_experiment_merged_dataset(mem_row[0])

        updated_ds = self.get_dataset(dataset_id)
        assert updated_ds is not None
        return updated_ds, warnings

    def reprocess_experiment(
        self, experiment_id: str, preserve_user_edits: bool = True
    ) -> list[str]:
        """Reprocess all member datasets of an experiment, preserving experiment user edits."""
        exp = self.get_experiment(experiment_id)
        if not exp:
            raise ValueError(f"Experiment not found: {experiment_id}")

        members = self.get_experiment_members(experiment_id)
        all_warnings: list[str] = []
        for m in members:
            _, warns = self.reprocess_dataset(
                m["dataset_id"], preserve_user_edits=preserve_user_edits
            )
            all_warnings.extend(warns)

        # Rebuild merged cycling dataset
        self.rebuild_experiment_merged_dataset(experiment_id)
        return all_warnings

    # =========================================================================
    # Search and Filter
    # =========================================================================

    def search_experiments(
        self,
        query: str = "",
        batch: str | None = None,
        cell_id: str | None = None,
        notebook_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search and filter experiments by query, batch, cell_id, or notebook_id."""
        sql = "SELECT * FROM experiments WHERE 1=1"
        params: list[Any] = []

        if batch:
            sql += " AND batch = ?"
            params.append(batch)
        if cell_id:
            sql += " AND cell_id = ?"
            params.append(cell_id)
        if notebook_id:
            sql += " AND notebook_id = ?"
            params.append(notebook_id)

        if query:
            q_like = f"%{query}%"
            sql += """
                AND (
                    experiment_id ILIKE ?
                    OR name ILIKE ?
                    OR notebook_id ILIKE ?
                    OR base_name ILIKE ?
                    OR batch ILIKE ?
                    OR cell_id ILIKE ?
                    OR notes ILIKE ?
                )
            """
            params.extend([q_like] * 7)

        sql += " ORDER BY experiment_id ASC"
        cursor = self.con.execute(sql, params)
        cols = [c[0] for c in cursor.description]
        results = []
        for row in cursor.fetchall():
            exp = dict(zip(cols, row, strict=False))
            exp["members"] = self.get_experiment_members(exp["experiment_id"])
            results.append(exp)
        return results

    def search_datasets(
        self,
        query: str = "",
        technique: str | None = None,
        instrument: str | None = None,
        sample_id: str | None = None,
        batch_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Search and filter datasets by query, technique, instrument, sample, or batch."""
        sql = "SELECT * FROM datasets WHERE 1=1"
        params: list[Any] = []

        if technique:
            sql += " AND technique = ?"
            params.append(technique)
        if instrument:
            sql += " AND instrument = ?"
            params.append(instrument)
        if sample_id:
            sql += " AND sample_id = ?"
            params.append(sample_id)
        if batch_id:
            sql += " AND batch_id = ?"
            params.append(batch_id)

        if query:
            q_like = f"%{query}%"
            sql += """
                AND (
                    dataset_id ILIKE ?
                    OR name ILIKE ?
                    OR source_filename ILIKE ?
                    OR tags ILIKE ?
                    OR notes ILIKE ?
                )
            """
            params.extend([q_like] * 5)

        sql += " ORDER BY created_at ASC"
        cursor = self.con.execute(sql, params)
        cols = [c[0] for c in cursor.description]
        results = []
        for row in cursor.fetchall():
            d = dict(zip(cols, row, strict=False))
            if d.get("header_extra_json"):
                d["header_extra"] = _safe_json_loads(d["header_extra_json"], {})
            if d.get("parser_warnings_json"):
                d["parser_warnings"] = _safe_json_loads(d["parser_warnings_json"], [])
            if d.get("tags"):
                d["tags"] = _safe_json_loads(d["tags"], [])
            results.append(d)
        return results

