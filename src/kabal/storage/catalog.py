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

import copy
import json
import logging
import re
import threading
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from kabal.core.analysis.dqdv import (
    DEFAULT_DELTA_V_MV,
    DEFAULT_SAVGOL_ORDER,
    DEFAULT_SMOOTHING_WINDOW_MV,
    DELTA_V_RANGE_MV,
    SAVGOL_ORDER_RANGE,
)
from kabal.core.analysis.drt import DRTResult
from kabal.core.analysis.drt_tracking import BOTH, NAME_BAND_DECADES, TrackName
from kabal.core.analysis.engine import DEFAULT_KK_THRESHOLD_PCT
from kabal.core.linking import (
    FILE_ROLE_IGNORE,
    MemberSpan,
    format_experiment_display_name,
    merge_layout,
    parse_datetime_flexible,
    started_of,
)
from kabal.core.model import (
    C_RATE_COL,
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    ENERGY_COL,
    FREQ_COL,
    HALF_CYCLE_COL,
    MINUS_Z_IM_COL,
    MINUS_Z_WE_CE_IM_COL,
    PHASE_COL,
    STEP_INDEX_COL,
    STEP_TYPE_COL,
    TEMPERATURE_COL,
    TIME_COL,
    VOLTAGE_COL,
    Z_IM_COL,
    Z_MOD_COL,
    Z_RE_COL,
    Z_WE_CE_RE_COL,
    DatasetMetadata,
    EISSpectrum,
)
from kabal.core.parsers import parse_file
from kabal.core.segmentation import (
    CYCLE_SOURCE_EC_LAB,
    CYCLE_SOURCE_KABAL,
    CYCLE_SOURCES,
    clean_step_indices,
    compute_c_rates,
    counter_from_bounds,
    cycle_source_auto,
    integrate_half_cycle_quantities,
    segment_timeseries,
)
from kabal.core.techniques import cycling_sql_list, is_cycling
from kabal.storage.database import ProjectDatabase

logger = logging.getLogger(__name__)

#: Seconds one DRT spectrum takes before the project has measured its own (middle of the 1.2-1.4 s of Phase 9d Step 0).
DEFAULT_DRT_SECONDS_PER_SPECTRUM = 1.3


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
            self._con: duckdb.DuckDBPyConnection | None = None
            self._local = None
            self._lock = None
            self._main_thread = None
        else:
            self._db = None
            self._con = db
            self._local = threading.local()
            self._lock = threading.RLock()
            self._main_thread = threading.current_thread()
        self._timeseries_cache: dict[str, pd.DataFrame] = {}
        #: (kind, key) -> (project write count, value): reads memoised until the next write (2026-11-30)
        self._read_memo: dict[tuple[str, str], tuple[int, Any]] = {}
        try:
            self.load_composition_terms()
        except Exception:  # a connection without the schema yet (created before migration): the defaults stay
            logger.debug("Composition dictionary not loaded", exc_info=True)

    # ------------------------------------------------------------------------------------- composition dictionary (Phase 11g.5)

    COMPOSITION_TERMS_KEY = "composition_terms"

    def composition_terms(self) -> list[str]:
        """The project's composition dictionary: the default abbreviations (LFP, NMC, ...) until the user edits it, plus learned terms."""
        from kabal.core.filename_tokens import DEFAULT_TERMS

        raw = self.get_meta(self.COMPOSITION_TERMS_KEY)
        if not raw:
            return list(DEFAULT_TERMS)
        try:
            terms = json.loads(raw)
        except ValueError:
            logger.warning("The composition dictionary of this project is unreadable; the defaults are used")
            return list(DEFAULT_TERMS)
        return [str(t) for t in terms if str(t).strip()] if isinstance(terms, list) else list(DEFAULT_TERMS)

    def load_composition_terms(self) -> None:
        """Make the parser use this project's dictionary (``core.filename_tokens.set_known_terms``)."""
        from kabal.core.filename_tokens import set_known_terms

        set_known_terms(self.composition_terms())

    def set_composition_terms(self, terms: list[str]) -> list[str]:
        """Replace the dictionary (the user edited it); duplicates that differ only in case are dropped. Returns the stored list."""
        seen: dict[str, str] = {}
        for t in terms:
            t = " ".join(str(t).split())
            if t:
                seen.setdefault(t.casefold(), t)
        stored = sorted(seen.values(), key=str.casefold)
        self.set_meta(self.COMPOSITION_TERMS_KEY, json.dumps(stored))
        self.load_composition_terms()
        return stored

    # ------------------------------------------------------------------------- theoretical capacity per composition (Phase 12b)

    COMPOSITION_CAPACITIES_KEY = "composition_capacities"

    def composition_capacities(self) -> dict[str, dict[str, Any]]:
        """The composition dictionary's theoretical capacities: ``{composition_key: {"display", "mAh_g", "basis", "source"}}`` (project
        metadata, no schema change). ``basis`` says what one gram is (default ``CAM``: the active mixture without electrolyte or
        additives = Kabal's active mass); ``source`` where the value comes from (e.g. "group spreadsheet")."""
        cached = getattr(self, "_capacities_cache", None)
        if cached is not None:
            return {k: dict(v) for k, v in cached.items()}
        raw = self.get_meta(self.COMPOSITION_CAPACITIES_KEY)
        out: dict[str, dict[str, Any]] = {}
        if raw:
            try:
                data = json.loads(raw)
            except ValueError:
                logger.warning("The composition capacities of this project are unreadable; none are used")
                data = {}
            if isinstance(data, dict):
                for key, entry in data.items():
                    if isinstance(entry, dict) and isinstance(entry.get("mAh_g"), (int, float)) and entry["mAh_g"] > 0:
                        out[str(key)] = {
                            "display": str(entry.get("display") or key), "mAh_g": float(entry["mAh_g"]),
                            "basis": str(entry.get("basis") or "CAM"), "source": str(entry.get("source") or ""),
                        }  # fmt: skip
        self._capacities_cache = out
        return {k: dict(v) for k, v in out.items()}

    def composition_capacity_values(self) -> dict[str, dict[str, Any]]:
        """``{composition_key: entry}`` (what ``core.analysis.rate.resolve_one_c`` reads)."""
        return self.composition_capacities()

    def set_composition_capacities(self, entries: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Replace the capacities: ``{composition as typed: mAh/g | {"mAh_g", "basis", "source"}}`` (values <= 0 are dropped). Every
        cached time series is recomputed on the next read (its C-rate column depends on 1C)."""
        from kabal.core.filename_tokens import composition_key

        data: dict[str, dict[str, Any]] = {}
        for display, value in entries.items():
            entry = value if isinstance(value, dict) else {"mAh_g": value}
            key = composition_key(display)
            q = entry.get("mAh_g")
            if key and q is not None and float(q) > 0:
                data[key] = {
                    "display": " ".join(str(display).split()), "mAh_g": float(q), "basis": str(entry.get("basis") or "CAM"),
                    "source": str(entry.get("source") or ""),
                }  # fmt: skip
        self.set_meta(self.COMPOSITION_CAPACITIES_KEY, json.dumps(data, ensure_ascii=False))
        self._capacities_cache = None
        self.clear_timeseries_cache()
        return data

    def one_c_basis(self, exp: dict[str, Any] | None) -> Any:
        """1C of an experiment (``core.analysis.rate.OneC``): its own typed theoretical capacity, else its composition's, × active mass.
        The file's battery capacity is never used (review answer 1, 2026-11-04). The one resolver of the project."""
        from kabal.core.analysis.rate import RateSettings, apply_typed_one_c

        base = self.theoretical_basis(exp)
        typed = RateSettings.from_json((exp or {}).get("rate_settings_json")).one_c_mA if exp else None
        return apply_typed_one_c(base, typed)

    def theoretical_basis(self, exp: dict[str, Any] | None) -> Any:
        """The theoretical capacity behind an experiment's 1C (``OneC`` without a manually typed 1C: typed capacity > dictionary)."""
        from kabal.core.analysis.rate import resolve_one_c

        return resolve_one_c(exp, self.composition_capacity_values())

    def set_typed_one_c(self, experiment_id: str, one_c_mA: float | None) -> None:
        """Store (or clear with ``None``) the 1C typed in the plot options as this experiment's manual 1C; every plot of it uses it."""
        from dataclasses import replace

        settings = replace(self.rate_settings(experiment_id), one_c_mA=one_c_mA)
        self.set_rate_settings(experiment_id, settings)
        self.recompute_experiment_c_rates(experiment_id)

    def learn_composition(self, composition: str | None) -> list[str]:
        """The user confirmed or typed ``composition``: its parts the parser does not know yet join the dictionary. Returns the new terms."""
        from kabal.core.filename_tokens import learn_terms

        new = learn_terms(composition)
        if new:
            self.set_composition_terms([*self.composition_terms(), *new])
            logger.info("Composition dictionary learned: %s", ", ".join(new))
        return new

    def clear_timeseries_cache(self, dataset_id: str | None = None) -> None:
        """Clear cached timeseries dataframes. If dataset_id is None, clears all."""
        if dataset_id is None:
            self._timeseries_cache.clear()
        else:
            self._timeseries_cache.pop(dataset_id, None)

    def _delete_dataset_records(self, dataset_id: str) -> None:
        """Permanently delete timeseries, eis points, eis spectra, and dataset row for dataset_id."""
        self.con.execute("DELETE FROM timeseries WHERE dataset_id = ?", [dataset_id])
        self.delete_drt_for_dataset(dataset_id)
        self.con.execute(
            """
            DELETE FROM eis_points WHERE spectrum_id IN (
                SELECT spectrum_id FROM eis_spectra WHERE dataset_id = ?
            )
            """,
            [dataset_id],
        )
        self.con.execute("DELETE FROM eis_spectra WHERE dataset_id = ?", [dataset_id])
        self.con.execute("DELETE FROM datasets WHERE dataset_id = ?", [dataset_id])
        self.clear_timeseries_cache(dataset_id)

    @property
    def revision(self) -> int | None:
        """The project's write count (``ProjectDatabase.revision``); None for a bare connection (no views are kept then)."""
        return self._db.revision if self._db is not None else None

    @property
    def con(self) -> duckdb.DuckDBPyConnection:
        """DuckDB connection or thread-local cursor."""
        if self._db is not None:
            return self._db.connection
        if self._con is None:
            raise RuntimeError("Database connection is closed.")
        if threading.current_thread() is self._main_thread:
            return self._con
        cur = getattr(self._local, "cursor", None)
        if cur is None:
            with self._lock:
                cur = self._con.cursor()
            self._local.cursor = cur
        return cur

    @property
    def lock(self) -> threading.RLock:
        """Lock for serializing write transactions if needed."""
        if self._db is not None:
            return self._db.lock
        if self._lock is None:
            self._lock = threading.RLock()
        return self._lock

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        """Retrieve a string metadata value from app_meta."""
        if self._db is not None:
            return self._db.get_meta(key, default)
        row = self.con.execute("SELECT value FROM app_meta WHERE key = ?", [key]).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        """Set a metadata key-value pair in app_meta."""
        if self._db is not None:
            self._db.set_meta(key, value)
            return
        self.con.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", [key, value])

    # =========================================================================
    # Experiment ID & Notebook ID Validation
    # =========================================================================

    def get_next_experiment_id(self) -> str:
        """Assign sequential, project-unique ID (EXP-0001, EXP-0002, ...) at storage time."""
        with self.lock:
            row = self.con.execute("SELECT value FROM app_meta WHERE key = 'next_experiment_seq'").fetchone()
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
            warning = f"Notebook ID '{clean_id}' is already used by experiment(s): {', '.join(other_ids)}."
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
                sample_id, name, cell_role, composite_mass_g,
                area_cm2, tags, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                sid,
                name,
                cell_role,
                composite_mass_g,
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
        cursor = self.con.execute("SELECT * FROM samples WHERE sample_id = ?", [sample_id])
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

    def batch_reference_electrode(self, batch: str | None) -> str:
        """The reference electrode set as the default of a batch ('' when none)."""
        if not batch:
            return ""
        row = self.con.execute("SELECT reference_electrode FROM batches WHERE batch_id = ?", [batch]).fetchone()
        return str(row[0] or "").strip() if row else ""

    def set_batch_reference_electrode(self, batch: str, reference_electrode: str) -> None:
        """Make ``reference_electrode`` the default of every experiment of ``batch`` that does not state its own."""
        value = (reference_electrode or "").strip()
        if self.get_batch(batch) is None:
            self.create_batch(batch, batch_id=batch)
        self.update_batch(batch, reference_electrode=value)

    # ----------------------------------------------------------------------------------- electrode formulation (Phase 12, v14)

    def batch_formulation(self, batch: str | None):  # -> kabal.core.formulation.Formulation
        """The default formulation of a batch (empty when none)."""
        from kabal.core import formulation as fm

        if not batch:
            return fm.Formulation()
        row = self.con.execute("SELECT formulation_json FROM batches WHERE batch_id = ?", [batch]).fetchone()
        return fm.from_json(row[0] if row else "")

    def set_batch_formulation(self, batch: str, formulation: Any) -> None:
        """Make ``formulation`` (a ``Formulation``; an empty one clears it) the default of every experiment of ``batch`` without its own."""
        if self.get_batch(batch) is None:
            self.create_batch(batch, batch_id=batch)
        self.update_batch(batch, formulation_json=formulation.to_json())
        for (eid,) in self.con.execute("SELECT experiment_id FROM experiments WHERE batch = ?", [batch]).fetchall():
            self.recompute_experiment_c_rates(eid)  # a CAM mass derived from the batch formulation changes 1C

    def set_experiment_formulation(self, experiment_id: str, formulation: Any) -> None:
        """Override the batch formulation for one experiment (an empty ``Formulation`` returns it to the batch default)."""
        self.update_experiment(experiment_id, formulation_json=formulation.to_json())

    def confirm_batch_formulation(self, batch: str) -> None:
        """Confirm the (amber) default formulation of ``batch``."""
        f = self.batch_formulation(batch)
        if not f.is_empty and not f.confirmed:
            self.update_batch(batch, formulation_json=f.with_confirmed().to_json())

    def confirm_experiment_formulation(self, experiment_id: str) -> None:
        """Confirm what this experiment uses: its own formulation, else its batch's (amber until confirmed)."""
        from kabal.core import formulation as fm

        exp = self.con.execute("SELECT formulation_json, batch FROM experiments WHERE experiment_id = ?", [experiment_id]).fetchone()
        if not exp:
            return
        own = fm.from_json(exp[0])
        if not own.is_empty:
            if not own.confirmed:
                self.update_experiment(experiment_id, formulation_json=own.with_confirmed().to_json())
        elif exp[1]:
            self.confirm_batch_formulation(str(exp[1]))

    # project-level reusable formulation templates (app_meta, no schema change)
    FORMULATION_TEMPLATES_KEY = "formulation_templates"

    def formulation_templates(self) -> dict[str, Any]:  # -> {name: kabal.core.formulation.Formulation}
        """``{template name: Formulation}`` (alphabetical)."""
        from kabal.core import formulation as fm

        found = fm.templates_from_json(self.get_meta(self.FORMULATION_TEMPLATES_KEY))
        return dict(sorted(found.items(), key=lambda kv: kv[0].casefold()))

    def save_formulation_template(self, name: str, formulation: Any) -> None:
        """Add or replace a template (its components; confirmation and template name of ``formulation`` are not kept)."""
        from kabal.core import formulation as fm

        key = " ".join((name or "").split())
        if not key:
            raise ValueError("A formulation template needs a name")
        if formulation.is_empty:
            raise ValueError("A formulation template needs at least one component")
        templates = self.formulation_templates()
        templates[key] = fm.Formulation(formulation.components, template=key)
        self.set_meta(self.FORMULATION_TEMPLATES_KEY, fm.templates_to_json(templates))

    def delete_formulation_template(self, name: str) -> None:
        """Remove a template (batches and experiments keep the components they were given)."""
        from kabal.core import formulation as fm

        templates = self.formulation_templates()
        if templates.pop(name, None) is not None:
            self.set_meta(self.FORMULATION_TEMPLATES_KEY, fm.templates_to_json(templates))

    def apply_formulation_template(self, name: str, *, batch: str | None = None, experiment_id: str | None = None,
                                   confirmed: bool = True, source: str = "") -> Any:  # fmt: skip
        """Copy template ``name`` into a batch default or one experiment's override. ``confirmed=False`` stores it as an amber
        suggestion (what Kabal applies for the user); applied by the user in the editor it is confirmed."""
        from kabal.core import formulation as fm

        templates = self.formulation_templates()
        if name not in templates:
            raise ValueError(f"No formulation template named {name!r}")
        if (batch is None) == (experiment_id is None):
            raise ValueError("Apply a template to a batch or to an experiment")
        f = fm.apply_template(templates[name], name, confirmed=confirmed, source=source)
        if batch is not None:
            self.set_batch_formulation(batch, f)
        else:
            self.set_experiment_formulation(str(experiment_id), f)
        return f

    def formulation_labels(self) -> dict[str, str]:
        """``{experiment_id: formulation label}`` for every experiment (own, else its batch's; ``""`` when none): Library group / filter."""
        from kabal.core import formulation as fm

        rows = self.con.execute(
            "SELECT e.experiment_id, e.formulation_json, b.formulation_json FROM experiments e LEFT JOIN batches b ON b.batch_id = e.batch"
        ).fetchall()
        return {str(eid): fm.effective(own, inh)[0].group_key() for eid, own, inh in rows}

    def batch_names(self) -> list[str]:
        """Every batch name in use: batch records, experiments, XRD scans and XPS acquisitions (for the batch autocomplete)."""
        rows = self.con.execute(
            "SELECT batch_id FROM batches UNION SELECT batch FROM experiments UNION SELECT batch FROM xrd_scans "
            "UNION SELECT batch FROM xps_acquisitions"
        ).fetchall()
        return sorted({str(r[0]).strip() for r in rows if r[0] and str(r[0]).strip()}, key=str.casefold)

    def composition_names(self) -> list[str]:
        """Every composition in use (experiments, XRD scans and XPS acquisitions), without duplicates, alphabetical."""
        rows = self.con.execute(
            "SELECT composition FROM experiments WHERE coalesce(composition, '') <> '' "
            "UNION SELECT composition FROM xrd_scans WHERE coalesce(composition, '') <> '' "
            "UNION SELECT composition FROM xps_acquisitions WHERE coalesce(composition, '') <> ''"
        ).fetchall()
        return sorted({str(r[0]).strip() for r in rows if r[0] and str(r[0]).strip()}, key=str.casefold)

    def reread_experiment_name_tokens(self, experiment_ids: list[str], composition_only: bool = False) -> int:
        """Read the composition (and the C-rate) from the source file names of the members of the experiments (Phase 11g).

        Only experiments whose composition is empty or still an unconfirmed file-name suggestion are touched: a typed or confirmed value is
        never overwritten. The result is stored as an amber suggestion and reuses an existing spelling of the same composition.
        ``composition_only`` leaves the file-name C-rate as it is. Returns how many experiments changed."""
        from kabal.core.filename_tokens import match_composition, parse_c_rate, parse_composition

        known = self.composition_names()
        changed = 0
        for eid in experiment_ids:
            exp = self.get_experiment(eid)
            if not exp:
                continue
            if exp.get("composition") and (exp.get("composition_confirmed") or exp.get("composition_source") != "filename"):
                continue
            names = [str(m.get("source_filename") or "") for m in exp.get("members", []) if not m.get("is_duplicate")]
            comp = next((c for c in (parse_composition(n) for n in names) if c), None)
            rate = next((r[0] for r in (parse_c_rate(n) for n in names) if r), None)
            fields: dict[str, Any] = {}
            if comp:
                comp = match_composition(comp, known) or comp
                if comp != (exp.get("composition") or ""):
                    fields.update(composition=comp, composition_source="filename", composition_confirmed=False)
                    known.append(comp)
            if not composition_only and rate is not None and rate != exp.get("filename_c_rate"):
                fields["filename_c_rate"] = rate
            if fields:
                self.update_experiment(eid, **fields)
                changed += 1
        return changed

    def reference_offsets(self) -> dict[str, float]:
        """The offsets (V vs Li+/Li) of the user-defined reference electrodes of this project."""
        rows = self.con.execute("SELECT name, offset_V FROM reference_offsets ORDER BY name").fetchall()
        return {str(n): float(v) for n, v in rows}

    def set_reference_offset(self, name: str, offset_V: float) -> None:
        """Define (or change) the offset of a reference electrode that Kabal does not know; the plots use it at once."""
        from kabal.core import reference_electrode as rel

        ref = (name or "").strip()
        if not ref:
            raise ValueError("A reference electrode needs a name.")
        if ref in rel.KNOWN_OFFSETS_V:
            raise ValueError(f"'{ref}' is a known reference (its offset is fixed).")
        self.con.execute(
            "INSERT OR REPLACE INTO reference_offsets (name, offset_V) VALUES (?, ?)", [ref, float(offset_V)]
        )
        self.load_reference_offsets()

    def load_reference_offsets(self) -> None:
        """Give the user-defined offsets of this project to ``core.reference_electrode``."""
        from kabal.core import reference_electrode as rel

        rel.set_custom_offsets(self.reference_offsets())

    def effective_reference_electrode(self, experiment_id: str | None) -> tuple[str, str]:
        """``(reference electrode, where it comes from)`` of an experiment: its own field, else its batch's default.

        The source is ``experiment``, ``batch`` or ``none`` (then the reference is '')."""
        exp = self.get_experiment(experiment_id) if experiment_id else None
        if not exp:
            return "", "none"
        own = str(exp.get("reference_electrode") or "").strip()
        if own:
            return own, "experiment"
        inherited = self.batch_reference_electrode(exp.get("batch"))
        return (inherited, "batch") if inherited else ("", "none")

    def delete_batch(self, batch_id: str, confirm: bool = False) -> bool:
        """Permanently delete batch, all its experiments, member datasets, timeseries, and raw files. Requires confirm=True."""
        if not confirm:
            raise ValueError("Batch deletion requires explicit confirmation (confirm=True).")

        b = self.get_batch(batch_id)
        b_name = b["name"] if b else batch_id

        in_tx = False
        try:
            self.con.execute("BEGIN TRANSACTION")
            in_tx = True

            # 1. Find all experiments for this batch (by batch name or batch_id)
            exp_rows = self.con.execute(
                "SELECT experiment_id, merged_dataset_id FROM experiments WHERE batch = ? OR batch = ?",
                [batch_id, b_name],
            ).fetchall()

            for exp_id, merged_id in exp_rows:
                # Get member datasets
                mem_rows = self.con.execute(
                    "SELECT dataset_id FROM experiment_members WHERE experiment_id = ?", [exp_id]
                ).fetchall()
                for (ds_id,) in mem_rows:
                    other_count = self.con.execute(
                        "SELECT count(*) FROM experiment_members WHERE dataset_id = ? AND experiment_id != ?",
                        [ds_id, exp_id],
                    ).fetchone()[0]
                    if other_count == 0:
                        self._delete_dataset_records(ds_id)

                if merged_id:
                    self._delete_dataset_records(merged_id)

                self.con.execute("DELETE FROM experiment_members WHERE experiment_id = ?", [exp_id])
                self.con.execute("DELETE FROM experiments WHERE experiment_id = ?", [exp_id])
                # as delete_experiment: DRT track names go, linked XRD scans stay in the project, unlinked (Phase 10f)
                self.con.execute("DELETE FROM drt_track_names WHERE experiment_id = ?", [exp_id])
                self.con.execute("UPDATE xrd_scans SET experiment_id = NULL WHERE experiment_id = ?", [exp_id])
                self.con.execute("UPDATE xps_acquisitions SET experiment_id = NULL WHERE experiment_id = ?", [exp_id])
                self.clear_timeseries_cache(f"exp_{exp_id}")

            # 2. Delete any remaining datasets assigned to this batch_id
            ds_rows = self.con.execute("SELECT dataset_id FROM datasets WHERE batch_id = ?", [batch_id]).fetchall()
            for (ds_id,) in ds_rows:
                self.con.execute("DELETE FROM experiment_members WHERE dataset_id = ?", [ds_id])
                self._delete_dataset_records(ds_id)

            # 3. Delete batch record
            self.con.execute("DELETE FROM batches WHERE batch_id = ? OR name = ?", [batch_id, b_name])

            # 4. Clean up orphan raw files
            self.con.execute(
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

            self.con.execute("COMMIT")
            return True
        except Exception:
            if in_tx:
                self.con.execute("ROLLBACK")
            raise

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
        composition: str | None = None,
        composition_source: str = "none",
        composition_confirmed: bool = False,
        filename_c_rate: float | None = None,
        description: str = "",
        channel: int | str | None = None,
        start_date: str | None = None,
        start_date_source: str = "none",
        start_date_confirmed: bool = False,
        merged_dataset_id: str | None = None,
        link_confidence: float = 0.0,
        is_ambiguous: bool = False,
        notes: str = "",
        active_mass_g: float | None = None,
        active_mass_source: str = "none",
        active_mass_confirmed: bool = False,
        characteristic_mass_g: float | None = None,
        characteristic_mass_source: str = "none",
        characteristic_mass_confirmed: bool = False,
        composite_mass_g: float | None = None,
        composite_mass_source: str = "none",
        composite_mass_confirmed: bool = False,
        area_cm2: float | None = None,
        area_source: str = "none",
        area_confirmed: bool = False,
        theoretical_capacity_mAh_g: float | None = None,
        theoretical_capacity_source: str = "none",
        theoretical_capacity_confirmed: bool = False,
        nominal_capacity_mAh: float | None = None,
        nominal_capacity_source: str = "none",
        nominal_capacity_confirmed: bool = False,
        cell_role: str = "active",
        cell_role_confirmed: bool = False,
        reference_electrode: str = "",
        reference_electrode_source: str = "none",
        reference_electrode_confirmed: bool = False,
        conflict_warnings: list[str] | None = None,
        name_source: str | None = None,
        name_confirmed: bool = False,
    ) -> str:
        """Create a new experiment record with sequential ID EXP-xxxx. A ``name`` given here is taken as read from the file (``name_source``
        ``file``, not a display name) unless ``name_source="user"`` says the user typed it (schema v19)."""
        exp_id = experiment_id or self.get_next_experiment_id()
        if name_source is None:
            name_source = "file" if name else "none"

        # Check notebook ID duplicate warning
        self.check_notebook_id_duplicate(notebook_id, current_experiment_id=exp_id)

        display_name = name
        if not display_name:
            display_name = format_experiment_display_name(
                batch=batch,
                cell_id=cell_id,
                description=description,
                notebook_id=notebook_id,
                fallback=f"Experiment {exp_id}",
            )

        now_iso = datetime.now(UTC).isoformat()
        chan_str = str(channel) if channel is not None else None
        warn_json = json.dumps(conflict_warnings) if conflict_warnings else None

        self.con.execute(
            """
            INSERT INTO experiments (
                experiment_id, notebook_id, name, base_name, batch,
                batch_source, batch_confirmed, cell_id, cell_id_source, cell_id_confirmed,
                description, channel, start_date, start_date_source, start_date_confirmed,
                merged_dataset_id, link_confidence, is_ambiguous, notes,
                active_mass_g, active_mass_source, active_mass_confirmed,
                characteristic_mass_g, characteristic_mass_source, characteristic_mass_confirmed,
                composite_mass_g, composite_mass_source, composite_mass_confirmed,
                area_cm2, area_source, area_confirmed,
                theoretical_capacity_mAh_g, theoretical_capacity_source, theoretical_capacity_confirmed,
                nominal_capacity_mAh, nominal_capacity_source, nominal_capacity_confirmed,
                cell_role, cell_role_confirmed,
                reference_electrode, reference_electrode_source, reference_electrode_confirmed,
                conflict_warnings_json,
                created_at, updated_at,
                composition, composition_source, composition_confirmed, filename_c_rate
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                description,
                chan_str,
                start_date,
                start_date_source,
                start_date_confirmed,
                merged_dataset_id,
                link_confidence,
                is_ambiguous,
                notes,
                active_mass_g,
                active_mass_source,
                active_mass_confirmed,
                characteristic_mass_g,
                characteristic_mass_source,
                characteristic_mass_confirmed,
                composite_mass_g,
                composite_mass_source,
                composite_mass_confirmed,
                area_cm2,
                area_source,
                area_confirmed,
                theoretical_capacity_mAh_g,
                theoretical_capacity_source,
                theoretical_capacity_confirmed,
                nominal_capacity_mAh,
                nominal_capacity_source,
                nominal_capacity_confirmed,
                cell_role,
                cell_role_confirmed,
                reference_electrode or "",
                reference_electrode_source,
                reference_electrode_confirmed,
                warn_json,
                now_iso,
                now_iso,
                composition or "",
                composition_source,
                composition_confirmed,
                filename_c_rate,
            ],
        )
        self.con.execute(
            "UPDATE experiments SET name_source = ?, name_confirmed = ? WHERE experiment_id = ?",
            [name_source, bool(name_confirmed or name_source == "user"), exp_id],
        )
        return exp_id

    def _memo_get(self, kind: str, key: str) -> tuple[bool, Any]:
        """A value stored by :meth:`_memo_put` at the project's current write count (2026-11-30: one open asked for the same
        experiment 15-26 times, about 50 ms each in the live server). A copy is returned: callers may change what they get."""
        rev = self.revision
        if rev is None:
            return False, None
        hit = self._read_memo.get((kind, key))
        if hit is None or hit[0] != rev:
            return False, None
        return True, copy.deepcopy(hit[1])

    def _memo_put(self, kind: str, key: str, rev: int | None, value: Any) -> None:
        """Store ``value`` read at write count ``rev`` (taken BEFORE the read: a write during the read makes it stale at once)."""
        if rev is None:
            return
        if len(self._read_memo) > 512:
            self._read_memo.clear()
        self._read_memo[(kind, key)] = (rev, copy.deepcopy(value))

    def get_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        """Fetch experiment by experiment_id, including its members (memoised per project write count)."""
        found, value = self._memo_get("experiment", experiment_id)
        if found:
            return value
        rev = self.revision
        exp = self._get_experiment_uncached(experiment_id)
        self._memo_put("experiment", experiment_id, rev, exp)
        return exp

    def _get_experiment_uncached(self, experiment_id: str) -> dict[str, Any] | None:
        cursor = self.con.execute("SELECT * FROM experiments WHERE experiment_id = ?", [experiment_id])
        cols = [c[0] for c in cursor.description]
        row = cursor.fetchone()
        if not row:
            return None
        exp = dict(zip(cols, row, strict=False))
        if exp.get("conflict_warnings_json"):
            exp["conflict_warnings"] = _safe_json_loads(exp["conflict_warnings_json"], [])
        else:
            exp["conflict_warnings"] = []
        exp["members"] = self.get_experiment_members(experiment_id)
        # what the plots use: the experiment's own reference electrode, else the default of its batch (``reference_electrode`` stays as stored)
        own = str(exp.get("reference_electrode") or "").strip()
        inherited = "" if own else self.batch_reference_electrode(exp.get("batch"))
        exp["effective_reference_electrode"] = own or inherited
        exp["reference_electrode_inherited"] = bool(inherited)
        # the formulation first: a CAM mass derived from it is the amber active mass that 1C and the specific values then use
        self._apply_formulation(exp)
        # one source of truth for the theoretical capacity (utilization, C-rates, warnings, the editor): typed value > dictionary
        try:
            basis = self.theoretical_basis(exp)  # the capacity, not a typed 1C (that one is only a current: see one_c_basis)
        except Exception:  # an unreadable dictionary never hides an experiment; the cause is logged
            logger.exception("Could not resolve 1C of %s", experiment_id)
            basis = None
        exp["effective_theoretical_capacity_mAh_g"] = basis.theoretical_mAh_g if basis else None
        exp["effective_theoretical_capacity_source"] = basis.source if basis else "none"
        exp["effective_theoretical_capacity_basis"] = basis.basis if basis else ""
        exp["effective_theoretical_capacity_detail"] = basis.detail if basis else ""
        return exp

    #: ``active_mass_source`` of a CAM mass derived from the composite mass × the formulation's CAM fraction (never stored)
    DERIVED_MASS_SOURCE = "formulation"

    def _apply_formulation(self, exp: dict[str, Any], batch_json: str | None = None) -> dict[str, Any]:
        """Add the electrode formulation (own, else the batch default) and the masses it implies to an experiment dict, in place.

        A stored active mass always wins. Without one, the CAM mass derived from the stored composite mass × the CAM fraction becomes
        the experiment's active mass as an amber value (``active_mass_source = "formulation"``, unconfirmed), used by 1C and every
        specific value like a mass read from a file, until the user types or confirms one. It is never written to the database
        (``active_mass_stored_g`` keeps what is stored)."""
        from kabal.core import formulation as fm

        if "active_mass_stored_g" in exp:  # applied already (list → get)
            return exp
        if batch_json is None:
            batch_json = self._batch_formulation_json(exp.get("batch"))
        form, inherited = fm.effective(exp.get("formulation_json"), batch_json)
        check = fm.check_masses(exp.get("active_mass_g"), exp.get("composite_mass_g"), form)
        exp["active_mass_stored_g"] = exp.get("active_mass_g")
        exp["effective_formulation"] = form.to_dict()  # plain values: experiment dicts are copied and serialised elsewhere
        exp["formulation_inherited"] = inherited
        exp["formulation_label"] = form.label()
        exp["formulation_template"] = form.template
        exp["formulation_confirmed"] = form.confirmed or form.is_empty
        exp["formulation_problems"] = form.problems()
        exp["formulation_mass_check"] = asdict(check)
        if check.derived_active_g is not None and not exp.get("active_mass_g"):
            exp["active_mass_g"] = check.derived_active_g
            exp["active_mass_source"] = self.DERIVED_MASS_SOURCE
            exp["active_mass_confirmed"] = False
        return exp

    # ----------------------------------------------------------------------------------- rate settings (Phase 12e, schema v15)

    def rate_settings(self, experiment_id: str):  # -> kabal.core.analysis.rate.RateSettings
        """The user's rate-series decisions for one experiment (formation confirmation, excluded cycles); defaults when none."""
        from kabal.core.analysis.rate import RateSettings

        row = self.con.execute("SELECT rate_settings_json FROM experiments WHERE experiment_id = ?", [experiment_id]).fetchone()
        return RateSettings.from_json(row[0] if row else "")

    def set_rate_settings(self, experiment_id: str, settings: Any) -> None:
        """Store ``settings`` (a ``RateSettings``; the defaults clear the column). Logged; the plots read it on the next render.

        A change of the file roles rebuilds the merged series (its cache is cleared)."""
        old = self.rate_settings(experiment_id)
        self.update_experiment(experiment_id, rate_settings_json=settings.to_json())
        logger.info("Rate settings of %s: %s", experiment_id, settings.to_json() or "defaults")
        if tuple(settings.file_roles) != tuple(old.file_roles) or tuple(settings.cycle_sources) != tuple(old.cycle_sources):
            self.recompute_experiment_c_rates(experiment_id)

    def file_roles(self, experiment_id: str) -> dict[str, str]:
        """``{dataset_id: role}`` the user chose for the experiment's files (``core.linking.FILE_ROLES``); a file absent here follows
        the suggestion (2026-11-30)."""
        try:
            return dict(self.rate_settings(experiment_id).file_roles)
        except Exception:  # an unreadable setting must never hide the data; logged
            logger.exception("Could not read the file roles of %s", experiment_id)
            return {}

    def cycling_file_infos(self, experiment_id: str) -> list[Any]:
        """``core.cycle_check.FileInfo`` of each canonical cycling member (header start time, cycles in its own cycle column), in
        member order. One query for the cycle counts."""
        from kabal.core.cycle_check import FileInfo

        rows = self.con.execute(
            f"""
            SELECT m.dataset_id, d.source_filename, d.header_extra_json
            FROM experiment_members m JOIN datasets d ON m.dataset_id = d.dataset_id
            WHERE m.experiment_id = ? AND m.is_canonical = TRUE AND NOT m.is_duplicate AND d.technique IN ({cycling_sql_list()})
            ORDER BY m.sequence_order ASC, m.dataset_id ASC
            """,
            [experiment_id],
        ).fetchall()
        if not rows:
            return []
        ids = [r[0] for r in rows]
        counts = dict(
            self.con.execute(
                f"SELECT dataset_id, max(cycle) FROM timeseries WHERE dataset_id IN ({', '.join('?' for _ in ids)}) GROUP BY dataset_id",
                ids,
            ).fetchall()
        )
        chosen = self.cycle_sources(experiment_id)
        out = []
        for r in rows:
            hx = _safe_json_loads(r[2], {}) if r[2] else {}
            auto = cycle_source_auto(hx)
            src = chosen.get(r[0], auto)
            if src == CYCLE_SOURCE_EC_LAB and not hx.get("cycle_counter_bounds"):
                src = CYCLE_SOURCE_KABAL  # no EC-Lab counter stored for this file
            stored = int(counts.get(r[0]) or 0)
            n_ec = hx.get("n_cycles_ec_lab")
            n_k = hx.get("n_cycles_kabal")
            n = n_ec if src == CYCLE_SOURCE_EC_LAB and n_ec is not None else (n_k if n_k is not None else stored)
            out.append(
                FileInfo(
                    r[0], r[1] or r[0], started_of(hx), int(n),
                    cycle_source=src, cycle_source_auto=auto, n_cycles_ec_lab=n_ec, n_cycles_kabal=n_k if n_k is not None else None,
                    counter_column=hx.get("cycle_counter_column"), counter_note=hx.get("cycle_counter_note"),
                    tiny_half_cycles=int(hx.get("tiny_half_cycles") or 0),
                )
            )  # fmt: skip
        return out

    def dominant_currents(self, dataset_ids: list[str]) -> dict[str, float]:
        """``{dataset_id: median |I| of its points under current}`` (``core.analysis.rate.dominant_current_A``) in one query, without
        reading the files' rows into memory (2026-12-01: Edit → Files read every file of an experiment for it, 1.1 s for the mixed one).
        A file without a point under current is absent."""
        from kabal.core.analysis.rate import REST_THRESHOLD_A

        if not dataset_ids:
            return {}
        rows = self.con.execute(
            f"""
            SELECT dataset_id, median(abs(CAST(current_A AS DOUBLE))) FROM timeseries
            WHERE dataset_id IN ({", ".join("?" for _ in dataset_ids)}) AND abs(current_A) > ?
            GROUP BY dataset_id
            """,
            [*dataset_ids, REST_THRESHOLD_A],
        ).fetchall()
        return {str(k): float(v) for k, v in rows if v is not None}

    def cycle_check(self, experiment_id: str, df: pd.DataFrame | None = None) -> Any:
        """``core.cycle_check.CycleCheck`` of the experiment's shown cycles (``df``: its timeseries, read when not given) against the
        cycles in its files' own cycle columns (ignored files left out)."""
        from kabal.core.cycle_check import check_cycle_count

        if df is None:
            df = self.get_experiment_timeseries(experiment_id)
        if df is None or df.empty or CYCLE_COL not in df.columns:
            return check_cycle_count(0, [])
        n = int(df.loc[df[HALF_CYCLE_COL] > 0, CYCLE_COL].nunique()) if HALF_CYCLE_COL in df.columns else int(df[CYCLE_COL].nunique())
        roles = self.file_roles(experiment_id)
        files = [f.n_cycles for f in self.cycling_file_infos(experiment_id) if roles.get(f.key) != FILE_ROLE_IGNORE]
        return check_cycle_count(n, files)

    def set_file_role(self, experiment_id: str, dataset_id: str, role: str | None) -> None:
        """Store one file's role (``None`` / ``"auto"`` = back to the suggestion) and rebuild the merged series."""
        import dataclasses

        settings = self.rate_settings(experiment_id)
        roles = {k: v for k, v in settings.file_roles if k != dataset_id}
        if role and role != "auto":
            roles[dataset_id] = role
        self.set_rate_settings(experiment_id, dataclasses.replace(settings, file_roles=tuple(sorted(roles.items()))))

    def cycle_sources(self, experiment_id: str) -> dict[str, str]:
        """``{dataset_id: source}`` the user chose for where a file's cycle numbers come from (``core.segmentation.CYCLE_SOURCES``); a
        file absent here follows its automatic choice (2026-12-01)."""
        try:
            return dict(self.rate_settings(experiment_id).cycle_sources)
        except Exception:  # an unreadable setting must never hide the data; logged
            logger.exception("Could not read the cycle sources of %s", experiment_id)
            return {}

    def set_cycle_source(self, experiment_id: str, dataset_id: str, source: str | None) -> None:
        """Store one file's cycle-number source (``None`` / ``"auto"`` = its automatic choice) and rebuild the merged series."""
        import dataclasses

        settings = self.rate_settings(experiment_id)
        chosen = {k: v for k, v in settings.cycle_sources if k != dataset_id}
        if source and source != "auto":
            if source not in CYCLE_SOURCES:
                raise ValueError(f"Unknown cycle source {source!r}")
            chosen[dataset_id] = source
        self.set_rate_settings(experiment_id, dataclasses.replace(settings, cycle_sources=tuple(sorted(chosen.items()))))
        logger.info("Cycle source of %s in %s: %s", dataset_id, experiment_id, source or "auto")

    def _batch_formulation_map(self) -> dict[str, str]:
        """``{batch_id: formulation_json}`` of every batch (one query for a list of experiments)."""
        return {str(b): str(j or "") for b, j in self.con.execute("SELECT batch_id, formulation_json FROM batches").fetchall()}

    def _batch_formulation_json(self, batch: str | None) -> str:
        if not batch:
            return ""
        row = self.con.execute("SELECT formulation_json FROM batches WHERE batch_id = ?", [batch]).fetchone()
        return str(row[0] or "") if row else ""

    def get_experiment_for_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        """Fetch the parent experiment for a dataset (whether a member or merged dataset)."""
        row = self.con.execute(
            "SELECT experiment_id FROM experiment_members WHERE dataset_id = ? LIMIT 1",
            [dataset_id],
        ).fetchone()
        if not row or not row[0]:
            row = self.con.execute(
                "SELECT experiment_id FROM experiments WHERE merged_dataset_id = ? LIMIT 1",
                [dataset_id],
            ).fetchone()
        if row and row[0]:
            return self.get_experiment(row[0])
        return None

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

        batch_forms = self._batch_formulation_map()  # before the main query: a second query on the connection resets its cursor
        cursor = self.con.execute(query, params)
        cols = [c[0] for c in cursor.description]
        results = []
        for row in cursor.fetchall():
            exp = dict(zip(cols, row, strict=False))
            if exp.get("conflict_warnings_json"):
                exp["conflict_warnings"] = _safe_json_loads(exp["conflict_warnings_json"], [])
            else:
                exp["conflict_warnings"] = []
            exp["members"] = self.get_experiment_members(exp["experiment_id"])
            self._apply_formulation(exp, batch_forms.get(exp.get("batch") or "", ""))
            results.append(exp)
        return results

    def recompute_experiment_c_rates(self, experiment_id: str) -> None:
        """Invalidate timeseries cache for all datasets in this experiment so c_rate is recomputed on read."""
        self.clear_timeseries_cache(f"exp_{experiment_id}")
        self.clear_timeseries_cache(f"{experiment_id}_merged")
        members = self.con.execute(
            "SELECT dataset_id FROM experiment_members WHERE experiment_id = ?",
            [experiment_id],
        ).fetchall()
        for (ds_id,) in members:
            self.clear_timeseries_cache(ds_id)

    def update_experiment(self, experiment_id: str, **kwargs: Any) -> dict[str, Any]:
        """Update experiment fields."""
        if not kwargs:
            exp = self.get_experiment(experiment_id)
            if not exp:
                raise ValueError(f"Experiment not found: {experiment_id}")
            return exp

        if "notebook_id" in kwargs:
            self.check_notebook_id_duplicate(kwargs["notebook_id"], current_experiment_id=experiment_id)

        if "conflict_warnings" in kwargs:
            warns = kwargs.pop("conflict_warnings")
            kwargs["conflict_warnings_json"] = json.dumps(warns) if warns else None

        kwargs["updated_at"] = datetime.now(UTC).isoformat()
        if "channel" in kwargs and kwargs["channel"] is not None:
            kwargs["channel"] = str(kwargs["channel"])

        set_clauses = [f"{k} = ?" for k in kwargs]
        values = list(kwargs.values()) + [experiment_id]
        self.con.execute(
            f"UPDATE experiments SET {', '.join(set_clauses)} WHERE experiment_id = ?",
            values,
        )
        if kwargs.get("composition") and kwargs.get("composition_confirmed"):
            self.learn_composition(kwargs["composition"])  # confirmed or typed by the user: its unknown parts are recognised next time

        # Requirement 4: Recompute stored c_rate values when active mass or capacities change
        if any(
            k in kwargs
            for k in ["active_mass_g", "theoretical_capacity_mAh_g", "theoretical_capacity_source", "nominal_capacity_mAh", "composition",
                      "composite_mass_g", "formulation_json"]
        ):  # 1C = theoretical capacity (typed, else the composition's) × mass (Phase 12b; the mass may come from the formulation)
            self.recompute_experiment_c_rates(experiment_id)

        exp = self.get_experiment(experiment_id)
        if not exp:
            raise ValueError(f"Experiment not found after update: {experiment_id}")
        return exp

    def delete_experiment(self, experiment_id: str, confirm: bool = False) -> bool:
        """Permanently delete an experiment, member datasets, timeseries, and raw files. Requires confirm=True."""
        if not confirm:
            raise ValueError("Experiment deletion requires explicit confirmation (confirm=True).")

        exp = self.get_experiment(experiment_id)
        if not exp:
            return False

        in_tx = False
        try:
            self.con.execute("BEGIN TRANSACTION")
            in_tx = True

            # 1. Get member datasets
            mem_rows = self.con.execute(
                "SELECT dataset_id FROM experiment_members WHERE experiment_id = ?", [experiment_id]
            ).fetchall()
            member_ds_ids = [r[0] for r in mem_rows]

            # 2. For each member dataset, if not part of another experiment, delete timeseries & dataset
            for ds_id in member_ds_ids:
                other_count = self.con.execute(
                    "SELECT count(*) FROM experiment_members WHERE dataset_id = ? AND experiment_id != ?",
                    [ds_id, experiment_id],
                ).fetchone()[0]
                if other_count == 0:
                    self._delete_dataset_records(ds_id)

            # 3. If there is a merged dataset, delete it
            merged_id = exp.get("merged_dataset_id")
            if merged_id:
                self._delete_dataset_records(merged_id)
            self.clear_timeseries_cache(f"exp_{experiment_id}")

            # 4. Delete membership links and experiment row
            self.con.execute("DELETE FROM experiment_members WHERE experiment_id = ?", [experiment_id])
            self.con.execute("DELETE FROM experiments WHERE experiment_id = ?", [experiment_id])
            self.con.execute("DELETE FROM drt_track_names WHERE experiment_id = ?", [experiment_id])
            # XRD scans linked to the experiment stay (they belong to the batch / sample); only the link goes
            self.con.execute("UPDATE xrd_scans SET experiment_id = NULL WHERE experiment_id = ?", [experiment_id])
            # XPS acquisitions likewise (Phase 14a)
            self.con.execute("UPDATE xps_acquisitions SET experiment_id = NULL WHERE experiment_id = ?", [experiment_id])

            # 5. Clean up orphan raw files
            self.con.execute(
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

            self.con.execute("COMMIT")
            return True
        except Exception:
            if in_tx:
                self.con.execute("ROLLBACK")
            raise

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
        time_offset_s: float = 0.0,
        cycle_offset: int = 0,
        half_cycle_offset: int = 0,
        step_index_offset: int = 0,
    ) -> None:
        """Link a dataset to an experiment in experiment_members table."""
        breakdown_json = json.dumps(score_breakdown) if score_breakdown else None
        em_cols = [c[0] for c in self.con.execute("DESCRIBE experiment_members").fetchall()]
        if "time_offset_s" in em_cols:
            self.con.execute(
                """
                INSERT OR REPLACE INTO experiment_members (
                    experiment_id, dataset_id, sequence_order, is_canonical,
                    is_duplicate, duplicate_of_id, linking_score, score_breakdown_json,
                    time_offset_s, cycle_offset, half_cycle_offset, step_index_offset
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    time_offset_s,
                    cycle_offset,
                    half_cycle_offset,
                    step_index_offset,
                ],
            )
        else:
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
        self.clear_timeseries_cache(dataset_id)

    def unlink_dataset_from_experiment(self, experiment_id: str, dataset_id: str) -> None:
        """Remove a dataset from an experiment."""
        self.con.execute(
            "DELETE FROM experiment_members WHERE experiment_id = ? AND dataset_id = ?",
            [experiment_id, dataset_id],
        )

    def get_experiment_members(self, experiment_id: str) -> list[dict[str, Any]]:
        """Get member datasets for an experiment ordered by sequence_order (memoised per project write count)."""
        found, value = self._memo_get("members", experiment_id)
        if found:
            return value
        rev = self.revision
        members = self._get_experiment_members_uncached(experiment_id)
        self._memo_put("members", experiment_id, rev, members)
        return members

    def _get_experiment_members_uncached(self, experiment_id: str) -> list[dict[str, Any]]:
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

    def experiment_programmed_segments(self, experiment_id: str) -> list[Any]:
        """The programmed techniques of an experiment's cycling members (EC-Lab ``.mps`` read at import, Phase 12a) on the experiment's
        time axis, as ``core.analysis.rate.ProgrammedSegment``; empty when no settings file was imported with the data."""
        from kabal.core.analysis.rate import ProgrammedSegment
        from kabal.core.parsers.biologic_mps import programmed_current_A

        rows = self.con.execute(
            f"""
            SELECT m.time_offset_s, d.header_extra_json, d.source_filename
            FROM experiment_members m
            JOIN datasets d ON m.dataset_id = d.dataset_id
            WHERE m.experiment_id = ? AND NOT m.is_duplicate AND d.technique IN ({cycling_sql_list()})
            ORDER BY m.sequence_order ASC NULLS LAST
            """,
            [experiment_id],
        ).fetchall()
        out: list[Any] = []
        for offset, hdr_json, fname in rows:
            step = (_safe_json_loads(hdr_json, {}) or {}).get("ec_lab_protocol")
            if not isinstance(step, dict) or step.get("t_start_s") is None or step.get("t_end_s") is None:
                continue
            off = float(offset or 0.0)
            out.append(
                ProgrammedSegment(
                    t_start_s=float(step["t_start_s"]) + off,
                    t_end_s=float(step["t_end_s"]) + off,
                    current_A=programmed_current_A(step),
                    technique_index=step.get("technique_index"),
                    filename=str(fname or ""),
                )
            )
        return out

    def experiment_technique_keys(self) -> dict[str, list[str]]:
        """Technique keys (``cycling`` / ``eis`` / ``cv`` / ``ocv`` / ``xrd``, see ``core.techniques``) of every experiment, derived from
        the data it holds: the techniques of its non-duplicate member datasets, and ``xrd`` when XRD scans are linked to it."""
        from kabal.core.techniques import technique_keys

        with self.lock:
            rows = self.con.execute(
                """
                SELECT e.experiment_id, d.technique
                FROM experiments e
                LEFT JOIN experiment_members m ON m.experiment_id = e.experiment_id AND NOT m.is_duplicate
                LEFT JOIN datasets d ON d.dataset_id = m.dataset_id
                UNION ALL
                SELECT e.experiment_id, d.technique
                FROM experiments e
                JOIN datasets d ON d.dataset_id = e.merged_dataset_id
                """
            ).fetchall()
            xrd_rows = self.con.execute(
                "SELECT DISTINCT experiment_id FROM xrd_scans WHERE experiment_id IS NOT NULL"
            ).fetchall()
            xps_rows = self.con.execute(
                "SELECT DISTINCT experiment_id FROM xps_acquisitions WHERE experiment_id IS NOT NULL AND coalesce(sample_id, acq_id) = acq_id"
            ).fetchall()
        techniques: dict[str, list[str | None]] = {}
        for exp_id, tech in rows:
            techniques.setdefault(exp_id, []).append(tech)
        with_xrd = {r[0] for r in xrd_rows}
        with_xps = {r[0] for r in xps_rows}
        return {eid: technique_keys(ts, eid in with_xrd, eid in with_xps) for eid, ts in techniques.items()}

    def technique_inventory(self) -> dict[str, set[str]]:
        """The techniques the project holds: canonical key -> the raw technique strings stored for it (``xrd`` when there are XRD scans,
        linked or not). Used to offer only existing techniques in the Library's Technique dropdown."""
        from kabal.core.techniques import normalize_technique

        with self.lock:
            rows = self.con.execute("SELECT DISTINCT technique FROM datasets WHERE technique IS NOT NULL").fetchall()
            n_scans = self.con.execute("SELECT COUNT(*) FROM xrd_scans").fetchone()[0]
            n_xps = self.con.execute("SELECT COUNT(*) FROM xps_acquisitions").fetchone()[0]
        out: dict[str, set[str]] = {}
        for (raw,) in rows:
            key = normalize_technique(raw)
            if key:
                out.setdefault(key, set()).add(str(raw).lower())
        if n_scans:
            out.setdefault("xrd", set()).add("xrd")
        if n_xps:
            out.setdefault("xps", set()).add("xps")
        return out

    def experiments_with_xps(self) -> list[str]:
        """Ids of the experiments that have at least one XPS acquisition linked (Phase 14a)."""
        with self.lock:
            rows = self.con.execute(
                "SELECT DISTINCT experiment_id FROM xps_acquisitions WHERE experiment_id IS NOT NULL AND coalesce(sample_id, acq_id) = acq_id"
            ).fetchall()
        return sorted(r[0] for r in rows)

    def experiments_with_xrd(self) -> list[str]:
        """Ids of the experiments that have at least one XRD scan linked."""
        with self.lock:
            rows = self.con.execute(
                "SELECT DISTINCT experiment_id FROM xrd_scans WHERE experiment_id IS NOT NULL"
            ).fetchall()
        return sorted(r[0] for r in rows)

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

        # Record source dtype per dataset (Phase 8h: float32 for .mpr, float64 for maccor/text)
        inst = (metadata.instrument or "").lower()
        src_fn = (metadata.source_filename or "").lower()
        if inst == "maccor" or (src_fn.endswith(".txt") and "bio-logic" not in inst):
            v_dtype = "float64"
            i_dtype = "float64"
        else:
            v_dtype = "float32"
            i_dtype = "float32"

        ds_cols = [c[0] for c in self.con.execute("DESCRIBE datasets").fetchall()]
        if "voltage_dtype" in ds_cols:
            self.con.execute(
                """
                INSERT OR REPLACE INTO datasets (
                    dataset_id, name, technique, instrument, source_filename,
                    file_hash, sample_id, batch_id, first_half_cycle,
                    voltage_dtype, current_dtype,
                    header_extra_json, parser_warnings_json,
                    tags, notes, is_merged, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    metadata.first_half_cycle,
                    v_dtype,
                    i_dtype,
                    header_extra_json,
                    warnings_json,
                    tags_json,
                    metadata.notes,
                    is_merged,
                    now_iso,
                    now_iso,
                ],
            )
        else:
            self.con.execute(
                """
                INSERT OR REPLACE INTO datasets (
                    dataset_id, name, technique, instrument, source_filename,
                    file_hash, sample_id, batch_id, first_half_cycle,
                    header_extra_json, parser_warnings_json,
                    tags, notes, is_merged, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        self.clear_timeseries_cache(metadata.dataset_id)
        return metadata.dataset_id

    def get_dataset(self, dataset_id: str) -> dict[str, Any] | None:
        """Fetch raw dataset row by dataset_id as dictionary (or virtual merged dataset)."""
        cursor = self.con.execute("SELECT * FROM datasets WHERE dataset_id = ?", [dataset_id])
        cols = [c[0] for c in cursor.description]
        row = cursor.fetchone()
        if not row:
            # Check if this is an experiment's merged dataset
            exp_row = self.con.execute(
                "SELECT * FROM experiments WHERE merged_dataset_id = ? OR experiment_id = ?",
                [dataset_id, dataset_id.removesuffix("_merged")],
            ).fetchone()
            if exp_row:
                exp_cols = [c[0] for c in self.con.description]
                exp_dict = dict(zip(exp_cols, exp_row, strict=False))
                first_hc_row = self.con.execute(
                    f"""
                    SELECT d.first_half_cycle
                    FROM experiment_members em
                    JOIN datasets d ON em.dataset_id = d.dataset_id
                    WHERE em.experiment_id = ? AND em.is_canonical = TRUE AND NOT em.is_duplicate
                      AND d.technique IN ({cycling_sql_list()})
                    ORDER BY em.sequence_order ASC, em.dataset_id ASC
                    LIMIT 1
                    """,
                    [exp_dict.get("experiment_id")],
                ).fetchone()
                first_hc = (
                    first_hc_row[0]
                    if first_hc_row and first_hc_row[0]
                    else (exp_dict.get("first_half_cycle") or "charge")
                )
                return {
                    "dataset_id": dataset_id,
                    "name": f"{exp_dict.get('name', dataset_id)} (Merged Cycling)",
                    "technique": "cycling",
                    "instrument": "biologic",
                    "source_filename": "",
                    "file_hash": "",
                    "sample_id": exp_dict.get("cell_id"),
                    "batch_id": exp_dict.get("batch"),
                    "first_half_cycle": first_hc,
                    "voltage_dtype": "float32",
                    "current_dtype": "float32",
                    "header_extra": {"is_merged": True, "experiment_id": exp_dict.get("experiment_id")},
                    "header_extra_json": json.dumps(
                        {"is_merged": True, "experiment_id": exp_dict.get("experiment_id")}
                    ),
                    "parser_warnings": [],
                    "tags": ["merged"],
                    "notes": "",
                    "is_merged": True,
                    "created_at": exp_dict.get("created_at"),
                    "updated_at": exp_dict.get("updated_at"),
                }
            return None
        res = dict(zip(cols, row, strict=False))
        if res.get("header_extra_json"):
            res["header_extra"] = _safe_json_loads(res["header_extra_json"], {})
        if res.get("parser_warnings_json"):
            res["parser_warnings"] = _safe_json_loads(res["parser_warnings_json"], [])
        if res.get("tags"):
            res["tags"] = _safe_json_loads(res["tags"], [])

        return res

    def get_dataset_metadata(self, dataset_id: str) -> DatasetMetadata | None:
        """Reconstruct DatasetMetadata instance from database record."""
        row = self.get_dataset(dataset_id)
        if not row:
            return None

        # Cell-level metadata is retrieved from the parent experiment (Single Source of Truth)
        exp_row = self.con.execute(
            """
            SELECT e.* FROM experiments e
            LEFT JOIN experiment_members em ON e.experiment_id = em.experiment_id
            WHERE em.dataset_id = ? OR e.merged_dataset_id = ? OR e.experiment_id = ?
            LIMIT 1
            """,
            [dataset_id, dataset_id, dataset_id.removesuffix("_merged")],
        ).fetchone()

        exp: dict[str, Any] = {}
        if exp_row:
            cols = [c[0] for c in self.con.description]
            exp = dict(zip(cols, exp_row, strict=False))
            self._apply_formulation(exp)  # the derived (amber) CAM mass, as in get_experiment

        return DatasetMetadata(
            dataset_id=row["dataset_id"],
            name=row["name"],
            sample_id=row.get("sample_id"),
            cell_role=exp.get("cell_role") or row.get("cell_role", "active"),
            technique=row.get("technique") or "unknown",
            instrument=row.get("instrument") or "unknown",
            source_filename=row.get("source_filename") or "",
            file_hash=row.get("file_hash") or "",
            import_date=row.get("created_at") or "",
            mass_type="active",
            composite_mass_g=exp.get("composite_mass_g"),
            active_mass_g=exp.get("active_mass_g"),
            mass_source=exp.get("active_mass_source") or "none",
            mass_confirmed=bool(exp.get("active_mass_confirmed")),
            theoretical_capacity_mAh_g=exp.get("theoretical_capacity_mAh_g"),
            theoretical_capacity_source=exp.get("theoretical_capacity_source") or "none",
            theoretical_capacity_confirmed=bool(exp.get("theoretical_capacity_confirmed")),
            nominal_capacity_mAh=exp.get("nominal_capacity_mAh"),
            nominal_capacity_source=exp.get("nominal_capacity_source") or "none",
            nominal_capacity_confirmed=bool(exp.get("nominal_capacity_confirmed")),
            header_extra=row.get("header_extra") or {},
            area_cm2=exp.get("area_cm2"),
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

        # Include virtual merged datasets if requested
        if include_merged:
            exps = self.con.execute(
                "SELECT experiment_id, name, merged_dataset_id, cell_id, batch, created_at, updated_at "
                "FROM experiments WHERE merged_dataset_id IS NOT NULL"
            ).fetchall()
            for e_id, e_name, m_id, s_id, b_id, c_at, u_at in exps:
                if sample_id and s_id != sample_id:
                    continue
                if batch_id and b_id != batch_id:
                    continue
                results.append(
                    {
                        "dataset_id": m_id,
                        "name": f"{e_name} (Merged Cycling)",
                        "technique": "cycling",
                        "instrument": "biologic",
                        "source_filename": "",
                        "file_hash": "",
                        "sample_id": s_id,
                        "batch_id": b_id,
                        "first_half_cycle": "charge",
                        "voltage_dtype": "float32",
                        "current_dtype": "float32",
                        "header_extra": {"is_merged": True, "experiment_id": e_id},
                        "header_extra_json": json.dumps({"is_merged": True, "experiment_id": e_id}),
                        "parser_warnings": [],
                        "tags": ["merged"],
                        "notes": "",
                        "is_merged": True,
                        "created_at": c_at,
                        "updated_at": u_at,
                    }
                )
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

        # Extract cell-level metadata and route to parent experiment (Single Source of Truth)
        cell_keys_map = {
            "active_mass_g": "active_mass_g",
            "mass_confirmed": "active_mass_confirmed",
            "active_mass_confirmed": "active_mass_confirmed",
            "mass_source": "active_mass_source",
            "active_mass_source": "active_mass_source",
            "composite_mass_g": "composite_mass_g",
            "composite_mass_confirmed": "composite_mass_confirmed",
            "composite_mass_source": "composite_mass_source",
            "area_cm2": "area_cm2",
            "area_confirmed": "area_confirmed",
            "area_source": "area_source",
            "theoretical_capacity_mAh_g": "theoretical_capacity_mAh_g",
            "theoretical_capacity_confirmed": "theoretical_capacity_confirmed",
            "theoretical_capacity_source": "theoretical_capacity_source",
            "nominal_capacity_mAh": "nominal_capacity_mAh",
            "nominal_capacity_confirmed": "nominal_capacity_confirmed",
            "nominal_capacity_source": "nominal_capacity_source",
        }
        exp_updates = {}
        for k, exp_k in cell_keys_map.items():
            if k in kwargs:
                exp_updates[exp_k] = kwargs.pop(k)

        if exp_updates:
            exp_row = self.con.execute(
                "SELECT experiment_id FROM experiment_members WHERE dataset_id = ? LIMIT 1",
                [dataset_id],
            ).fetchone()
            if exp_row and exp_row[0]:
                self.update_experiment(exp_row[0], **exp_updates)

        if not kwargs:
            ds = self.get_dataset(dataset_id)
            if not ds:
                raise ValueError(f"Dataset not found: {dataset_id}")
            return ds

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

    # Alias for convenience and backwards compatibility
    update_dataset = update_dataset_metadata

    def delete_dataset(self, dataset_id: str, confirm: bool = False) -> bool:
        """Permanently delete dataset, its timeseries, and orphan raw files. Requires confirm=True."""
        if not confirm:
            raise ValueError("Dataset deletion requires explicit confirmation (confirm=True).")

        ds = self.get_dataset(dataset_id)
        if not ds:
            return False

        in_tx = False
        try:
            self.con.execute("BEGIN TRANSACTION")
            in_tx = True

            # Find experiments this dataset belonged to
            exp_rows = self.con.execute(
                "SELECT DISTINCT experiment_id FROM experiment_members WHERE dataset_id = ?", [dataset_id]
            ).fetchall()
            exp_ids = [r[0] for r in exp_rows]

            # Clear duplicate references pointing to this dataset
            self.con.execute(
                "UPDATE experiment_members SET is_duplicate = FALSE, duplicate_of_id = NULL WHERE duplicate_of_id = ?",
                [dataset_id],
            )

            self.con.execute("DELETE FROM experiment_members WHERE dataset_id = ?", [dataset_id])
            self._delete_dataset_records(dataset_id)

            # Clean up orphan raw files
            self.con.execute(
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

            self.con.execute("COMMIT")
            in_tx = False

            # Rebuild merged cycling dataset if any experiment was affected
            for exp_id in exp_ids:
                try:
                    self.rebuild_experiment_merged_dataset(exp_id)
                except Exception as e:  # noqa: BLE001
                    logger.warning("Could not rebuild merged dataset for %s after dataset deletion: %s", exp_id, e)

            return True
        except Exception:
            if in_tx:
                self.con.execute("ROLLBACK")
            raise

    # =========================================================================
    # Timeseries Storage & Retrieval
    # =========================================================================

    def store_timeseries(self, dataset_id: str, df: pd.DataFrame) -> None:
        """Store timeseries rows in DuckDB using high-speed registered view.

        Table is keyed by (dataset_id, row_index).
        Stores only the core measurement and indexing columns (Phase 8h: derived
        columns capacity_Ah, energy_Wh, c_rate are computed on read).
        """
        # Invalidate memory cache
        self.clear_timeseries_cache(dataset_id)

        # Delete existing timeseries if any
        self.con.execute("DELETE FROM timeseries WHERE dataset_id = ?", [dataset_id])

        if df.empty:
            return

        df_insert = df.copy()
        df_insert["dataset_id"] = dataset_id
        df_insert["row_index"] = np.arange(len(df_insert), dtype=np.int64)

        # Standardize stored columns
        for col in [
            TIME_COL,
            VOLTAGE_COL,
            CURRENT_COL,
            STEP_INDEX_COL,
            STEP_TYPE_COL,
            HALF_CYCLE_COL,
            CYCLE_COL,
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
                    step_index, step_type, half_cycle, cycle, temperature_C
                )
                SELECT
                    dataset_id, row_index, time_s, voltage_V, current_A,
                    step_index, step_type, half_cycle, cycle, temperature_C
                FROM {view_name}
                """
            )
        finally:
            self.con.unregister(view_name)

    def get_timeseries(self, dataset_id: str, *, apply_origin: bool = True) -> pd.DataFrame:
        """Fetch timeseries as canonical DataFrame ordered by row_index. When the dataset belongs to an experiment whose first cycle is
        set ("Treat cycle N as cycle 1", ``core.analysis.cycle_origin``) the cycles are renumbered and the earlier ones hidden;
        ``apply_origin=False`` gives the file's own numbering (what the XRD / EIS code needs: every row, in time)."""
        df = self._get_timeseries_raw(dataset_id)
        if not apply_origin or df is None or df.empty:
            return df
        return self._with_origin(df, self._experiment_of_dataset(dataset_id))

    def _experiment_of_dataset(self, dataset_id: str) -> str | None:
        """The experiment a dataset (or a ``..._merged`` virtual dataset) belongs to."""
        row = self.con.execute(
            "SELECT experiment_id FROM experiments WHERE merged_dataset_id = ? OR experiment_id = ?",
            [dataset_id, dataset_id.removesuffix("_merged")],
        ).fetchone()
        if row:
            return str(row[0])
        row = self.con.execute("SELECT experiment_id FROM experiment_members WHERE dataset_id = ? LIMIT 1", [dataset_id]).fetchone()
        return str(row[0]) if row else None

    def _with_origin(self, df: pd.DataFrame, experiment_id: str | None) -> pd.DataFrame:
        """``df`` renumbered by the experiment's stored first cycle (unchanged when it is 1)."""
        if not experiment_id:
            return df
        from kabal.core.analysis.cycle_origin import renumber

        try:
            first = self.rate_settings(experiment_id).first_cycle
        except Exception:  # an unreadable setting must never hide the data; logged
            logger.exception("Could not read the first cycle of %s", experiment_id)
            return df
        out = renumber(df, first)
        return df if out is None else out

    def _get_timeseries_raw(self, dataset_id: str) -> pd.DataFrame:
        # 1. Check in-memory cache
        if dataset_id in self._timeseries_cache:
            return self._timeseries_cache[dataset_id].copy()

        # 2. Check if this is a virtual merged dataset (no direct rows in timeseries)
        has_direct_ts = self.con.execute(
            "SELECT 1 FROM timeseries WHERE dataset_id = ? LIMIT 1", [dataset_id]
        ).fetchone()
        if not has_direct_ts:
            exp_row = self.con.execute(
                "SELECT experiment_id FROM experiments WHERE merged_dataset_id = ? OR experiment_id = ?",
                [dataset_id, dataset_id.removesuffix("_merged")],
            ).fetchone()
            if exp_row:
                return self.get_experiment_timeseries(exp_row[0], apply_origin=False)
            if dataset_id.endswith("_merged"):
                exp_id = dataset_id.replace("ds_", "").replace("_merged", "")
                return self.get_experiment_timeseries(exp_id, apply_origin=False)

        # 3. Query DuckDB for core measurement columns
        df = self.con.execute(
            """
            SELECT
                time_s, voltage_V, current_A, step_index, step_type,
                half_cycle, cycle, temperature_C
            FROM timeseries
            WHERE dataset_id = ?
            ORDER BY row_index ASC
            """,
            [dataset_id],
        ).df()

        if df.empty:
            return df

        # Clean null columns if all NaN
        if "temperature_C" in df.columns and df["temperature_C"].isna().all():
            df = df.drop(columns=["temperature_C"])

        # Physical storage in DuckDB is FLOAT (float32) for voltage_V and current_A across all sources.
        # (datasets.voltage_dtype and current_dtype are preserved in datasets table for provenance).
        df[VOLTAGE_COL] = df[VOLTAGE_COL].astype(np.float32)
        df[CURRENT_COL] = df[CURRENT_COL].astype(np.float32)

        # Compute derived columns on read
        half_cycles = df[HALF_CYCLE_COL].to_numpy(dtype=int)
        time_s = df[TIME_COL].to_numpy(dtype=float)
        voltage_V = df[VOLTAGE_COL].to_numpy(dtype=float)
        current_A = df[CURRENT_COL].to_numpy(dtype=float)

        capacity_Ah, energy_Wh = integrate_half_cycle_quantities(
            time_s=time_s,
            voltage_V=voltage_V,
            current_A=current_A,
            half_cycles=half_cycles,
        )
        df[CAPACITY_COL] = capacity_Ah
        df[ENERGY_COL] = energy_Wh

        # Compute c_rate
        # C-rate basis (Phase 12b): theoretical capacity (typed, else the composition's) × active mass; never the file's battery capacity
        exp_row = self.con.execute(
            """
            SELECT e.experiment_id
            FROM experiments e
            JOIN experiment_members em ON e.experiment_id = em.experiment_id
            WHERE em.dataset_id = ?
            LIMIT 1
            """,
            [dataset_id],
        ).fetchone()
        c_basis_Ah = self.one_c_basis(self.get_experiment(exp_row[0])).capacity_Ah if exp_row else None

        df[C_RATE_COL] = compute_c_rates(
            current_A=current_A,
            half_cycles=half_cycles,
            capacity_basis_Ah=c_basis_Ah,
        )
        if c_basis_Ah and c_basis_Ah > 0:
            nan_active = df[C_RATE_COL].isna() & (np.abs(current_A) > 1e-9)
            if nan_active.any():
                df.loc[nan_active, C_RATE_COL] = np.abs(current_A[nan_active]) / c_basis_Ah

        self._timeseries_cache[dataset_id] = df
        return df.copy()

    def get_experiment_timeseries(self, experiment_id: str, *, apply_origin: bool = True) -> pd.DataFrame:
        """Fetch unified cycling timeseries for an experiment, merged on read from canonical members (cycles renumbered by the
        experiment's first cycle unless ``apply_origin`` is False, see :meth:`get_timeseries`)."""
        df = self._get_experiment_timeseries_raw(experiment_id)
        if not apply_origin or df is None or df.empty:
            return df
        return self._with_origin(df, experiment_id)

    def _get_experiment_timeseries_raw(self, experiment_id: str) -> pd.DataFrame:
        cache_key = f"exp_{experiment_id}"
        if cache_key in self._timeseries_cache:
            return self._timeseries_cache[cache_key].copy()

        # Query canonical cycling members
        members = self.con.execute(
            f"""
            SELECT m.dataset_id, m.sequence_order, m.time_offset_s, d.header_extra_json
            FROM experiment_members m
            JOIN datasets d ON m.dataset_id = d.dataset_id
            WHERE m.experiment_id = ? AND m.is_canonical = TRUE AND NOT m.is_duplicate
              AND (d.technique IN ({cycling_sql_list()}))
            ORDER BY m.sequence_order ASC, m.dataset_id ASC
            """,
            [experiment_id],
        ).fetchall()

        if not members:
            # Fallback: check all canonical members regardless of technique
            all_canonical = self.con.execute(
                """
                SELECT m.dataset_id
                FROM experiment_members m
                WHERE m.experiment_id = ? AND m.is_canonical = TRUE AND NOT m.is_duplicate
                ORDER BY m.sequence_order ASC
                """,
                [experiment_id],
            ).fetchall()
            if len(all_canonical) == 1:
                return self._get_timeseries_raw(all_canonical[0][0])
            exp = self.get_experiment(experiment_id)
            if exp:
                m_id = exp.get("merged_dataset_id")
                if m_id and m_id != f"{experiment_id}_merged":
                    has_rows = self.con.execute(
                        "SELECT 1 FROM timeseries WHERE dataset_id = ? LIMIT 1", [m_id]
                    ).fetchone()
                    if has_rows:
                        return self._get_timeseries_raw(m_id)
            return pd.DataFrame()

        roles = self.file_roles(experiment_id)
        kept = [m for m in members if roles.get(m[0]) != FILE_ROLE_IGNORE]
        if kept and len(kept) < len(members):  # files the user set to "Ignore" are left out of the merged series (2026-11-30)
            members = kept

        # 2026-12-01: each file's half-cycle boundaries come from its EC-Lab counter (stored as change rows) or Kabal's detection
        chosen = self.cycle_sources(experiment_id)
        counter_bounds_of: dict[str, list[int]] = {}
        resegment_single = False
        for m in members:
            hx = _safe_json_loads(m[3], {}) if m[3] else {}
            auto = cycle_source_auto(hx)
            src = chosen.get(m[0], auto)
            bounds = hx.get("cycle_counter_bounds")
            if src == CYCLE_SOURCE_EC_LAB and isinstance(bounds, list) and bounds:
                counter_bounds_of[m[0]] = [int(b) for b in bounds]
            if src != auto:
                resegment_single = True

        if len(members) == 1 and not resegment_single:
            res = self._get_timeseries_raw(members[0][0])
            self._timeseries_cache[cache_key] = res
            return res.copy()

        # Load all constituent members in a single query (one query per experiment, not per member)
        member_ids = [m[0] for m in members]
        placeholders = ", ".join("?" for _ in member_ids)
        concat_df = self.con.execute(
            f"""
            SELECT
                dataset_id, time_s, voltage_V, current_A, step_index, step_type,
                half_cycle, cycle, temperature_C
            FROM timeseries
            WHERE dataset_id IN ({placeholders})
            ORDER BY dataset_id, row_index ASC
            """,
            member_ids,
        ).df()

        if concat_df.empty:
            return pd.DataFrame()

        if "temperature_C" in concat_df.columns and concat_df["temperature_C"].isna().all():
            concat_df = concat_df.drop(columns=["temperature_C"])

        # The boundary key of each row: a file with its EC-Lab counter in use gets its own counter range (a file boundary is always a
        # boundary), the other files their step index (missing = -1, never NaN: 2026-12-01)
        seg_key = clean_step_indices(concat_df[STEP_INDEX_COL].to_numpy())
        ds_col = concat_df["dataset_id"].to_numpy()
        for k, ds_id in enumerate(member_ids):
            bounds = counter_bounds_of.get(ds_id)
            if not bounds:
                continue
            pos = np.flatnonzero(ds_col == ds_id)  # in row_index order (query order)
            seg_key[pos] = (1 << 40) + k * (1 << 24) + counter_from_bounds(len(pos), bounds)
        concat_df["_seg_key"] = seg_key

        # Phase 12a: members with EC-Lab step numbers whose times overlap (restart at 0 without a clock time) are chained in step order;
        # 2026-11-30: files of different runs are never interleaved (core.linking.merge_layout)
        t_range = concat_df.groupby("dataset_id")[TIME_COL].agg(["min", "max"])
        spans = [
            MemberSpan(
                m[0], m[1], started_of(_safe_json_loads(m[3], {}) if m[3] else {}), float(t_range.loc[m[0], "min"]),
                float(t_range.loc[m[0], "max"]), float(m[2] or 0.0), roles.get(m[0], ""),
            )
            for m in members
            if m[0] in t_range.index
        ]  # fmt: skip
        layout = merge_layout(spans)
        for note in layout.notes:
            logger.info("Experiment %s: %s", experiment_id, note)
        for ds_id, offset in layout.offsets.items():
            if offset != 0.0:
                mask = concat_df["dataset_id"] == ds_id
                concat_df.loc[mask, TIME_COL] += offset

        seq_of = {m[0]: (m[1] if m[1] is not None else 1 << 30) for m in members}
        concat_df["_seq"] = concat_df["dataset_id"].map(seq_of)
        concat_df["_rank"] = concat_df["dataset_id"].map(layout.rank).fillna(0)
        concat_df = concat_df.sort_values(by=["_rank", TIME_COL, "_seq"], kind="stable").reset_index(drop=True)
        concat_df = concat_df.drop(columns=["dataset_id", "_seq", "_rank"])

        # Capacity basis for C-rate
        exp = self.get_experiment(experiment_id)
        c_basis_Ah = self.one_c_basis(exp).capacity_Ah if exp else None  # never the file's battery capacity (Phase 12b)

        # Re-segment to obtain unified half-cycles, cycles, capacities, energy, c_rates
        active_mask = concat_df[CURRENT_COL].abs() > 1e-9
        if active_mask.any():
            first_active_current = float(concat_df.loc[active_mask, CURRENT_COL].iloc[0])
            derived_first_dir = "charge" if first_active_current > 0 else "discharge"
        else:
            derived_first_dir = "charge"

        seg_key = concat_df.pop("_seg_key").to_numpy()
        segmented_df, _ = segment_timeseries(
            concat_df,
            step_indices=seg_key,
            counter_rows=seg_key >= (1 << 40),
            capacity_basis_Ah=c_basis_Ah,
            first_half_cycle=derived_first_dir,
        )

        self._timeseries_cache[cache_key] = segmented_df
        merged_id = f"{experiment_id}_merged"
        self._timeseries_cache[merged_id] = segmented_df
        return segmented_df.copy()

    # =========================================================================
    # Merged Cycling Cache Rebuild
    # =========================================================================

    def rebuild_experiment_merged_dataset(self, experiment_id: str) -> str | None:
        """Rebuild derived merged cycling view metadata and offsets for an experiment."""
        exp = self.get_experiment(experiment_id)
        if not exp:
            return None

        # Fetch canonical members
        members_info = [
            m for m in self.get_experiment_members(experiment_id) if m.get("is_canonical") and not m.get("is_duplicate")
        ]

        # Filter for cycling / mod-bat members
        cycling_members_info = []
        for m_info in members_info:
            ds_id = m_info["dataset_id"]
            meta = self.get_dataset_metadata(ds_id)
            if not meta:
                continue
            tech = (m_info.get("technique") or meta.technique or "").lower()
            if is_cycling(tech):
                cycling_members_info.append(m_info)

        if len(cycling_members_info) < 2:
            self.update_experiment(experiment_id, merged_dataset_id=None)
            return None

        # Compute time offsets for members
        exp_start_dt = None
        for m_info in cycling_members_info:
            ds_id = m_info["dataset_id"]
            meta = self.get_dataset_metadata(ds_id)
            hdr = meta.header_extra if meta and meta.header_extra else {}
            dt = parse_datetime_flexible(
                hdr.get("started") or hdr.get("startdate") or hdr.get("acquisition_started_on") or hdr.get("timestamp")
            )
            if dt:
                exp_start_dt = dt
                break

        for m_info in cycling_members_info:
            ds_id = m_info["dataset_id"]
            meta = self.get_dataset_metadata(ds_id)
            hdr = meta.header_extra if meta and meta.header_extra else {}
            m_dt = parse_datetime_flexible(
                hdr.get("started") or hdr.get("startdate") or hdr.get("acquisition_started_on") or hdr.get("timestamp")
            )
            t_first = self.con.execute("SELECT min(time_s) FROM timeseries WHERE dataset_id = ?", [ds_id]).fetchone()[0]
            offset_s = 0.0
            if t_first is not None and t_first < 1.0 and exp_start_dt and m_dt and m_dt > exp_start_dt:
                offset_s = (m_dt - exp_start_dt).total_seconds()
            self.con.execute(
                "UPDATE experiment_members SET time_offset_s = ? WHERE experiment_id = ? AND dataset_id = ?",
                [offset_s, experiment_id, ds_id],
            )

        merged_id = f"{experiment_id}_merged"
        self.update_experiment(experiment_id, merged_dataset_id=merged_id)
        notice = f"Rebuilt merged dataset for experiment {experiment_id}."
        logger.info(notice)
        return notice

    # Alias for backwards compatibility
    rebuild_merged_cycling_dataset = rebuild_experiment_merged_dataset

    # =========================================================================
    # Reprocess from Stored Raw Files
    # =========================================================================

    def reprocess_dataset(
        self,
        dataset_id: str,
        new_file_path: str | Path | None = None,
        preserve_user_edits: bool = True,
    ) -> tuple[dict[str, Any], list[str]]:
        """Reprocess dataset from a given file path or re-import.

        Per PRD Section 8.3 & Phase 8h:
        - Only fields whose *_source is 'file' (or 'none') are refreshed.
        - User-entered or confirmed fields (mass, area, theoretical capacity, names,
          batch, cell_id, links, cell_role, notebook_id) are NEVER overwritten.
        - Rebuilds merged cycling dataset view if this dataset belongs to an experiment.
        """
        ds = self.get_dataset(dataset_id)
        if not ds:
            raise ValueError(f"Dataset not found: {dataset_id}")

        if new_file_path is not None:
            parse_target = Path(new_file_path)
            if not parse_target.is_file():
                raise FileNotFoundError(f"Reprocess file not found: {parse_target}")
            new_df, new_meta, warnings = parse_file(parse_target)
        else:
            src_fn = ds.get("source_filename") or ""
            if src_fn and Path(src_fn).is_file():
                new_df, new_meta, warnings = parse_file(Path(src_fn))
            else:
                raise ValueError(
                    f"Raw file blobs are no longer stored in Kabal projects (Phase 8h). "
                    f"Please provide new_file_path or re-import '{src_fn}' to reprocess."
                )

        # Build updated metadata preserving user edits (file-level only)
        updated_fields: dict[str, Any] = {}
        if preserve_user_edits:
            updated_fields["name"] = ds["name"]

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

        # If part of an experiment, rebuild merged cycling view
        if mem_row and mem_row[0]:
            self.rebuild_experiment_merged_dataset(mem_row[0])

        updated_ds = self.get_dataset(dataset_id)
        assert updated_ds is not None
        return updated_ds, warnings

    def reprocess_experiment(self, experiment_id: str, preserve_user_edits: bool = True) -> list[str]:
        """Reprocess all member datasets of an experiment, preserving experiment user edits."""
        exp = self.get_experiment(experiment_id)
        if not exp:
            raise ValueError(f"Experiment not found: {experiment_id}")

        members = self.get_experiment_members(experiment_id)
        all_warnings: list[str] = []
        for m in members:
            _, warns = self.reprocess_dataset(m["dataset_id"], preserve_user_edits=preserve_user_edits)
            all_warnings.extend(warns)

        # Rebuild merged cycling dataset
        self.rebuild_experiment_merged_dataset(experiment_id)

        # Recompute c_rate with experiment's capacity basis
        self.recompute_experiment_c_rates(experiment_id)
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
                    OR description ILIKE ?
                    OR start_date ILIKE ?
                    OR notes ILIKE ?
                )
            """
            params.extend([q_like] * 9)

        sql += " ORDER BY experiment_id ASC"
        batch_forms = self._batch_formulation_map()  # before the main query: a second query on the connection resets its cursor
        cursor = self.con.execute(sql, params)
        cols = [c[0] for c in cursor.description]
        results = []
        for row in cursor.fetchall():
            exp = dict(zip(cols, row, strict=False))
            exp["members"] = self.get_experiment_members(exp["experiment_id"])
            self._apply_formulation(exp, batch_forms.get(exp.get("batch") or "", ""))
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

    # =========================================================================
    # EIS Spectra and Frequency-Domain Points (Phase 9a)
    # =========================================================================

    def save_eis_spectrum(self, spectrum: EISSpectrum, points_df: pd.DataFrame) -> None:
        """Save an EIS spectrum record and its frequency-domain points."""
        self.con.execute(
            """
            INSERT OR REPLACE INTO eis_spectra (
                spectrum_id, dataset_id, spectrum_index, cycle, time_s,
                e_dc_V, i_dc_A, point_count, freq_min_Hz, freq_max_Hz
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                spectrum.spectrum_id,
                spectrum.dataset_id,
                spectrum.spectrum_index,
                spectrum.cycle,
                spectrum.time_s,
                spectrum.e_dc_V,
                spectrum.i_dc_A,
                spectrum.point_count,
                spectrum.freq_min_Hz,
                spectrum.freq_max_Hz,
            ],
        )

        self.con.execute("DELETE FROM eis_points WHERE spectrum_id = ?", [spectrum.spectrum_id])

        if points_df is None or len(points_df) == 0:
            return

        df_insert = points_df.copy()
        df_insert["spectrum_id"] = spectrum.spectrum_id
        if "point_index" not in df_insert.columns:
            df_insert["point_index"] = range(len(df_insert))

        for col in ["z_we_ce_re", "minus_z_we_ce_im"]:
            if col not in df_insert.columns:
                df_insert[col] = None

        view_name = f"view_eis_{uuid.uuid4().hex[:8]}"
        self.con.register(view_name, df_insert)
        try:
            self.con.execute(
                f"""
                INSERT INTO eis_points (
                    spectrum_id, point_index, freq_Hz, z_re_Ohm, minus_z_im_Ohm,
                    z_we_ce_re, minus_z_we_ce_im
                )
                SELECT
                    spectrum_id,
                    CAST(point_index AS INTEGER),
                    CAST(freq_Hz AS FLOAT),
                    CAST(z_re_Ohm AS FLOAT),
                    CAST(minus_z_im_Ohm AS FLOAT),
                    CAST(z_we_ce_re AS FLOAT),
                    CAST(minus_z_we_ce_im AS FLOAT)
                FROM {view_name}
                ORDER BY point_index ASC
                """
            )
        finally:
            self.con.unregister(view_name)

    def get_dataset_eis_spectra(self, dataset_id: str) -> list[EISSpectrum]:
        """Fetch all EIS spectra belonging to a dataset ordered by spectrum_index."""
        cursor = self.con.execute(
            """
            SELECT spectrum_id, dataset_id, spectrum_index, cycle, time_s,
                   e_dc_V, i_dc_A, point_count, freq_min_Hz, freq_max_Hz
            FROM eis_spectra
            WHERE dataset_id = ?
            ORDER BY spectrum_index ASC
            """,
            [dataset_id],
        )
        cols = [d[0] for d in cursor.description]
        return [EISSpectrum(**dict(zip(cols, row, strict=False))) for row in cursor.fetchall()]

    def get_experiment_eis_spectra(self, experiment_id: str) -> list[EISSpectrum]:
        """Fetch all EIS spectra belonging to non-duplicate datasets of this experiment."""
        cursor = self.con.execute(
            """
            SELECT s.spectrum_id, s.dataset_id, s.spectrum_index, s.cycle, s.time_s,
                   s.e_dc_V, s.i_dc_A, s.point_count, s.freq_min_Hz, s.freq_max_Hz
            FROM eis_spectra s
            JOIN experiment_members m ON s.dataset_id = m.dataset_id
            WHERE m.experiment_id = ? AND m.is_duplicate = FALSE
            ORDER BY m.sequence_order ASC NULLS LAST, s.spectrum_index ASC
            """,
            [experiment_id],
        )
        cols = [d[0] for d in cursor.description]
        return [EISSpectrum(**dict(zip(cols, row, strict=False))) for row in cursor.fetchall()]

    def get_eis_points(self, spectrum_id: str) -> pd.DataFrame:
        """Fetch frequency-domain impedance points for a spectrum with derived columns."""
        df = self.con.execute(
            """
            SELECT point_index, freq_Hz, z_re_Ohm, minus_z_im_Ohm, z_we_ce_re, minus_z_we_ce_im
            FROM eis_points
            WHERE spectrum_id = ?
            ORDER BY point_index ASC
            """,
            [spectrum_id],
        ).df()
        if df.empty:
            return pd.DataFrame(
                columns=[
                    "point_index",
                    FREQ_COL,
                    Z_RE_COL,
                    MINUS_Z_IM_COL,
                    Z_IM_COL,
                    Z_MOD_COL,
                    PHASE_COL,
                    Z_WE_CE_RE_COL,
                    MINUS_Z_WE_CE_IM_COL,
                ]
            )

        z_re = df["z_re_Ohm"].to_numpy(dtype=np.float32)
        minus_z_im = df["minus_z_im_Ohm"].to_numpy(dtype=np.float32)
        z_im = -minus_z_im
        df["z_im_Ohm"] = z_im
        df["z_mod_Ohm"] = np.hypot(z_re, minus_z_im)
        df["phase_deg"] = np.degrees(np.arctan2(z_im, z_re))
        return df

    def get_experiment_eis_points(self, experiment_id: str) -> pd.DataFrame:
        """Fetch all EIS points for an experiment with derived columns and spectrum metadata."""
        df = self.con.execute(
            """
            SELECT p.spectrum_id, p.point_index, p.freq_Hz, p.z_re_Ohm, p.minus_z_im_Ohm,
                   p.z_we_ce_re, p.minus_z_we_ce_im,
                   s.dataset_id, s.spectrum_index, s.cycle, s.time_s, s.e_dc_V, s.i_dc_A
            FROM eis_points p
            JOIN eis_spectra s ON p.spectrum_id = s.spectrum_id
            JOIN experiment_members m ON s.dataset_id = m.dataset_id
            WHERE m.experiment_id = ? AND m.is_duplicate = FALSE
            ORDER BY m.sequence_order ASC NULLS LAST, s.spectrum_index ASC, p.point_index ASC
            """,
            [experiment_id],
        ).df()
        if df.empty:
            return df

        z_re = df["z_re_Ohm"].to_numpy(dtype=np.float32)
        minus_z_im = df["minus_z_im_Ohm"].to_numpy(dtype=np.float32)
        z_im = -minus_z_im
        df["z_im_Ohm"] = z_im
        df["z_mod_Ohm"] = np.hypot(z_re, minus_z_im)
        df["phase_deg"] = np.degrees(np.arctan2(z_im, z_re))
        return df

    # =========================================================================
    # DRT cache and EIS preferences (Phase 9b.1)
    # =========================================================================

    def save_drt_result(
        self,
        spectrum_id: str,
        param_hash: str,
        result: DRTResult,
        *,
        params_json: str,
        kk_threshold_pct: float | None,
        excluded_count: int,
    ) -> None:
        """Store (or replace) a DRT result keyed by (spectrum_id, method, param_hash)."""

        def _arr(a: np.ndarray | None) -> list[float] | None:
            return None if a is None else [float(v) for v in np.asarray(a, dtype=np.float64)]

        self.con.execute(
            """
            INSERT OR REPLACE INTO drt_results (
                spectrum_id, method, param_hash, tau_s, gamma_Ohm, gamma_div10_Ohm, gamma_x10_Ohm,
                lambda_used, lambda_criterion, lambda_found, criterion_direction,
                criterion_lambdas, criterion_values, r_inf_Ohm, l0_H, c0_F, c0_mode, c0_decision,
                c0_info_json, kk_threshold_pct, excluded_count, n_points, f_min_Hz, f_max_Hz,
                epsilon, params_json, engine, engine_version, created_at
            ) VALUES (?, ?, ?, ?::FLOAT[], ?::FLOAT[], ?::FLOAT[], ?::FLOAT[], ?, ?, ?, ?, ?::DOUBLE[],
                      ?::DOUBLE[], ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                spectrum_id,
                result.method,
                param_hash,
                _arr(result.tau),
                _arr(result.gamma),
                _arr(result.gamma_div10),
                _arr(result.gamma_x10),
                float(result.lam),
                result.lambda_criterion,
                bool(result.lambda_found),
                result.criterion_direction,
                _arr(result.lambda_grid),
                _arr(result.criterion_values),
                float(result.r_inf),
                float(result.l0),
                None if result.c0 is None else float(result.c0),
                result.c0_mode,
                bool(result.c0_used),
                json.dumps(result.c0_info, default=_json_scalar),
                kk_threshold_pct,
                int(excluded_count),
                int(result.n_points),
                float(result.f_min_hz),
                float(result.f_max_hz),
                float(result.epsilon),
                params_json,
                result.engine,
                result.engine_version,
                datetime.now(UTC).isoformat(),
            ],
        )

    def get_drt_result(self, spectrum_id: str, method: str, param_hash: str) -> DRTResult | None:
        """Return the cached DRT result, or None on a cache miss."""
        row = self.con.execute(
            """
            SELECT tau_s, gamma_Ohm, gamma_div10_Ohm, gamma_x10_Ohm, lambda_used, lambda_criterion,
                   lambda_found, criterion_direction, criterion_lambdas, criterion_values, r_inf_Ohm,
                   l0_H, c0_F, c0_mode, c0_decision, c0_info_json, epsilon, n_points, f_min_Hz,
                   f_max_Hz, engine, engine_version
            FROM drt_results
            WHERE spectrum_id = ? AND method = ? AND param_hash = ?
            """,
            [spectrum_id, method, param_hash],
        ).fetchone()
        if row is None:
            return None

        def _np(v: Any) -> np.ndarray | None:
            return None if v is None else np.asarray(v, dtype=np.float64)

        return DRTResult(
            method=method,
            tau=_np(row[0]),
            gamma=_np(row[1]),
            gamma_div10=_np(row[2]),
            gamma_x10=_np(row[3]),
            lam=float(row[4]),
            lambda_criterion=row[5],
            lambda_found=bool(row[6]),
            lambda_grid=_np(row[8]) if row[8] is not None else np.array([]),
            criterion_values=_np(row[9]) if row[9] is not None else np.array([]),
            criterion_direction=row[7] or "min",
            r_inf=float(row[10]),
            l0=float(row[11]),
            c0=None if row[12] is None else float(row[12]),
            c0_mode=row[13],
            c0_used=bool(row[14]),
            c0_info=_safe_json_loads(row[15], {}),
            epsilon=float(row[16]),
            n_points=int(row[17]),
            f_min_hz=float(row[18]),
            f_max_hz=float(row[19]),
            res_re_pct=np.array([]),
            res_im_pct=np.array([]),
            engine=row[20],
            engine_version=row[21],
        )

    def get_drt_provenance(self, spectrum_id: str, method: str, param_hash: str) -> dict[str, Any] | None:
        """Stored inputs of a cached DRT result (KK threshold, excluded count, params JSON)."""
        row = self.con.execute(
            """
            SELECT kk_threshold_pct, excluded_count, params_json, created_at
            FROM drt_results WHERE spectrum_id = ? AND method = ? AND param_hash = ?
            """,
            [spectrum_id, method, param_hash],
        ).fetchone()
        if row is None:
            return None
        return {
            "kk_threshold_pct": row[0],
            "excluded_count": int(row[1]),
            "params": _safe_json_loads(row[2], {}),
            "created_at": row[3],
        }

    def delete_drt_for_dataset(self, dataset_id: str) -> None:
        """Delete every cached DRT result of the spectra of a dataset."""
        self.con.execute(
            """
            DELETE FROM drt_results WHERE spectrum_id IN (
                SELECT spectrum_id FROM eis_spectra WHERE dataset_id = ?
            )
            """,
            [dataset_id],
        )

    # ----------------------------------------------------------------------------- DRT track names (Phase 9b.2)

    def get_drt_track_names(self, experiment_id: str) -> list[TrackName]:
        """Stored track-name bands of an experiment."""
        rows = self.con.execute(
            """
            SELECT log10_tau_center, name, direction, half_width_decade
            FROM drt_track_names WHERE experiment_id = ? ORDER BY log10_tau_center, direction
            """,
            [experiment_id],
        ).fetchall()
        return [TrackName(float(r[0]), str(r[1]), str(r[2]), float(r[3])) for r in rows]

    def set_drt_track_name(
        self,
        experiment_id: str,
        log10_tau_center: float,
        name: str,
        direction: str = BOTH,
        half_width: float = NAME_BAND_DECADES,
        replaces: TrackName | None = None,
    ) -> None:
        """Name (or rename) the track band at ``log10_tau_center``. An empty name removes the band.

        ``replaces`` is the band the track already carries: it is updated in place (its centre moves to the
        track's current median), so renaming never leaves two bands for one track.
        """
        if direction not in (BOTH, "discharge", "charge"):
            raise ValueError(f"Unknown direction {direction!r}")
        name = name.strip()
        if replaces is not None:
            self.con.execute(
                "DELETE FROM drt_track_names WHERE experiment_id = ? AND direction = ? AND log10_tau_center = ?",
                [experiment_id, replaces.direction, replaces.log10_tau_center],
            )
        self.con.execute(
            "DELETE FROM drt_track_names WHERE experiment_id = ? AND direction = ? AND log10_tau_center = ?",
            [experiment_id, direction, float(log10_tau_center)],
        )
        if name:
            self.con.execute(
                """
                INSERT INTO drt_track_names
                    (experiment_id, direction, log10_tau_center, half_width_decade, name, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    experiment_id,
                    direction,
                    float(log10_tau_center),
                    float(half_width),
                    name,
                    datetime.now(UTC).isoformat(),
                ],
            )

    def clear_drt_track_names(self, experiment_id: str) -> None:
        """Remove every track name of an experiment."""
        self.con.execute("DELETE FROM drt_track_names WHERE experiment_id = ?", [experiment_id])

    def get_kk_threshold_pct(self) -> float:
        """User's Lin-KK residual threshold in percent (the only Lin-KK value that is stored)."""
        raw = self.get_meta("eis_kk_threshold_pct")
        try:
            val = float(raw) if raw is not None else DEFAULT_KK_THRESHOLD_PCT
        except ValueError:
            return DEFAULT_KK_THRESHOLD_PCT
        return val if val > 0 else DEFAULT_KK_THRESHOLD_PCT

    def set_kk_threshold_pct(self, value: float) -> None:
        """Persist the Lin-KK residual threshold (percent, > 0)."""
        if not value > 0:
            raise ValueError("KK threshold must be positive.")
        self.set_meta("eis_kk_threshold_pct", repr(float(value)))

    def get_drt_seconds_per_spectrum(self) -> float:
        """Running value of the time one DRT spectrum takes in this project (s), for the "Compute (≈ N s)" estimate.

        Starts at ``DEFAULT_DRT_SECONDS_PER_SPECTRUM`` (the middle of the 1.2-1.4 s measured in Phase 9d Step 0) and follows
        what the computations of the project really took.
        """
        raw = self.get_meta("drt_seconds_per_spectrum")
        try:
            val = float(raw) if raw is not None else DEFAULT_DRT_SECONDS_PER_SPECTRUM
        except ValueError:
            return DEFAULT_DRT_SECONDS_PER_SPECTRUM
        return val if val > 0 else DEFAULT_DRT_SECONDS_PER_SPECTRUM

    def record_drt_time(self, seconds: float, n_spectra: int) -> float:
        """Fold a measured computation (``n_spectra`` computed in ``seconds``) into the running value; returns the new value.

        The running value is the mean over all spectra measured so far in the project (the default counts as no measurement).
        """
        if not (seconds > 0 and n_spectra > 0):
            return self.get_drt_seconds_per_spectrum()
        try:
            n_before = int(self.get_meta("drt_seconds_samples") or 0)
        except ValueError:
            n_before = 0
        old = self.get_drt_seconds_per_spectrum() if n_before > 0 else 0.0
        new = (old * n_before + float(seconds)) / (n_before + n_spectra)
        self.set_meta("drt_seconds_per_spectrum", repr(new))
        self.set_meta("drt_seconds_samples", str(n_before + n_spectra))
        return new

    def get_dqdv_settings(self) -> tuple[float, float, int]:
        """The project's dQ/dV settings ``(delta_v_mV, smoothing_window_mV, savgol_order)``; defaults for what is not stored or invalid."""
        out: list[float | int] = []
        for key, default, convert in (
            ("dqdv_delta_v_mV", DEFAULT_DELTA_V_MV, float),
            ("dqdv_smoothing_window_mV", DEFAULT_SMOOTHING_WINDOW_MV, float),
            ("dqdv_savgol_order", DEFAULT_SAVGOL_ORDER, int),
        ):
            raw = self.get_meta(key)
            try:
                out.append(convert(raw) if raw is not None else default)
            except ValueError:
                out.append(default)
        delta, window, order = float(out[0]), float(out[1]), int(out[2])
        if not DELTA_V_RANGE_MV[0] <= delta <= DELTA_V_RANGE_MV[1]:
            delta = DEFAULT_DELTA_V_MV
        if not window > 0:
            window = DEFAULT_SMOOTHING_WINDOW_MV
        if not SAVGOL_ORDER_RANGE[0] <= order <= SAVGOL_ORDER_RANGE[1]:
            order = DEFAULT_SAVGOL_ORDER
        return delta, window, order

    def set_dqdv_settings(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """Persist the project's dQ/dV settings (one value per project, shared by every view). Raises ValueError when out of range."""
        if not DELTA_V_RANGE_MV[0] <= delta_v_mV <= DELTA_V_RANGE_MV[1]:
            raise ValueError(f"ΔV must be between {DELTA_V_RANGE_MV[0]:g} and {DELTA_V_RANGE_MV[1]:g} mV.")
        if not smoothing_window_mV > 0:
            raise ValueError("The smoothing window must be positive.")
        if not SAVGOL_ORDER_RANGE[0] <= savgol_order <= SAVGOL_ORDER_RANGE[1]:
            raise ValueError(
                f"The polynomial order must be between {SAVGOL_ORDER_RANGE[0]} and {SAVGOL_ORDER_RANGE[1]}."
            )
        self.set_meta("dqdv_delta_v_mV", repr(float(delta_v_mV)))
        self.set_meta("dqdv_smoothing_window_mV", repr(float(smoothing_window_mV)))
        self.set_meta("dqdv_savgol_order", repr(int(savgol_order)))


def _json_scalar(obj: Any) -> Any:
    """JSON fallback for numpy scalars."""
    if isinstance(obj, np.generic):
        return obj.item()
    raise TypeError(f"Not JSON serialisable: {type(obj)!r}")
