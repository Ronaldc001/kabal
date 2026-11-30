"""Database connection, lifecycle management, and file safety for Kabal projects (.batdb).

Per PRD Section 8.1:
- One DuckDB file per project (.batdb).
- Actions: New project, Open project, Save a copy as.
- Portable: moving or copying to another PC restores everything.
- Safety:
  - Always CHECKPOINT on close so no .wal file is left behind.
  - On open, if a leftover .wal exists, recover and warn:
    "Recovered leftover write-ahead log (.wal). Project was saved cleanly."
  - If locked / open by another process, show:
    "This project is already open in another window or is locked by another program (e.g. sync)."
"""

from __future__ import annotations

import contextlib
import gc
import logging
import re
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

import duckdb

from kabal.storage.schema import (
    CURRENT_SCHEMA_VERSION,
    SCHEMA_INDEX_STATEMENTS,
    SCHEMA_TABLE_STATEMENTS,
    DatabaseVersionError,
    init_database_schema,
    migrate_database,
    normalise_formulation_json,
)

logger = logging.getLogger(__name__)

CANONICAL_PRIMARY_KEYS: dict[str, list[str]] = {
    "app_meta": ["key"],
    "batches": ["batch_id"],
    "samples": ["sample_id"],
    "experiments": ["experiment_id"],
    "experiment_members": ["experiment_id", "dataset_id"],
    "datasets": ["dataset_id"],
    "timeseries": ["dataset_id", "row_index"],
    "mapping_profiles": ["profile_id"],
    "raw_files": ["file_hash"],
    "eis_spectra": ["spectrum_id"],
    "eis_points": ["spectrum_id", "point_index"],
    "drt_results": ["spectrum_id", "method", "param_hash"],
    "drt_track_names": ["experiment_id", "direction", "log10_tau_center"],
    "dashboards": ["dashboard_id"],
    "dashboard_panels": ["panel_id"],
    "xrd_scans": ["scan_id"],
    "xrd_points": ["scan_id", "point_index"],
    "xrd_references": ["ref_id"],
    "figure_templates": ["template_id"],
    "figures": ["figure_id"],
    "xps_acquisitions": ["acq_id"],
    "xps_regions": ["acq_id", "region_index"],
    "xps_points": ["acq_id", "region_index", "cycle_index", "point_index"],
}


class StorageError(Exception):
    """Base exception for storage and database operations."""


class ProjectLockedError(StorageError):
    """Raised when the database file is locked by another process or open in another window."""


LOCKED_MESSAGE = "This project is already open in another window or is locked by another program (e.g. sync)."
_LOCK_HINTS = ("lock", "conflict", "used by another process", "already open", "cannot access the file")
#: DuckDB names the process that holds the file: 'File is already open in C:\...\python.exe (PID 23092)'
_HOLDER_RE = re.compile(r"already open in\s+(?P<exe>.+?)\s*\(PID (?P<pid>\d+)\)", re.IGNORECASE | re.DOTALL)


def locked_message(exc: BaseException) -> str | None:
    """The message for the user when ``exc`` (from ``duckdb.connect``) says the file is held by another process, else None.

    With the holder's PID when DuckDB gives it: "This project is open in another process (PID 23092, python.exe). ..."."""
    text = str(exc)
    if not any(k in text.lower() for k in _LOCK_HINTS):
        return None
    m = _HOLDER_RE.search(text)
    if m is None:
        return LOCKED_MESSAGE
    exe = Path(m.group("exe").strip().strip('"')).name
    return (
        f"This project is open in another process (PID {m.group('pid')}, {exe}). "
        "Close it there (another Kabal window, or a sync program) and try again."
    )


#: Statements that change the project (counted by ``ProjectDatabase.revision``)
_WRITE_WORDS = ("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER", "REPLACE", "COPY")
#: ``app_meta`` keys that are bookkeeping, not project content: writing them does not change what a view shows
_BOOKKEEPING_META = frozenset({"updated_at", "last_viewed_experiment_id", "compare_selection"})


class _CountingConnection:
    """A DuckDB connection (or thread cursor) whose ``execute`` / ``executemany`` count the writes of the project (2026-11-30, views
    kept alive across mode switches: a view whose inputs did not change is not rebuilt). Everything else is the connection's own."""

    __slots__ = ("_db", "_raw")

    def __init__(self, raw: duckdb.DuckDBPyConnection, db: ProjectDatabase) -> None:
        self._raw = raw
        self._db = db

    def _note(self, query: object, params: object) -> None:
        if not isinstance(query, str) or not query.lstrip()[:8].upper().startswith(_WRITE_WORDS):
            return
        if "app_meta" in query:
            key = params[0] if isinstance(params, (list, tuple)) and params else None
            if key in _BOOKKEEPING_META or "('updated_at'," in query.replace(" ", ""):
                return
        self._db._revision += 1

    def execute(self, query: object, *args: object, **kwargs: object) -> duckdb.DuckDBPyConnection:
        out = self._raw.execute(query, *args, **kwargs)  # type: ignore[arg-type]
        self._note(query, args[0] if args else kwargs.get("parameters"))
        return out

    def executemany(self, query: object, *args: object, **kwargs: object) -> duckdb.DuckDBPyConnection:
        out = self._raw.executemany(query, *args, **kwargs)  # type: ignore[arg-type]
        self._note(query, None)
        return out

    def __getattr__(self, name: str) -> object:
        return getattr(self._raw, name)


class ProjectDatabase:
    """Manages the connection and lifecycle of a Kabal .batdb DuckDB database."""

    def __init__(
        self,
        path: Path,
        con: duckdb.DuckDBPyConnection,
        wal_recovered: bool = False,
        recovery_message: str | None = None,
        migration_message: str | None = None,
        repair_message: str | None = None,
        repair_warning: str | None = None,
    ) -> None:
        self._path = path.resolve()
        self._con: duckdb.DuckDBPyConnection | None = con
        self._wal_recovered = wal_recovered
        self._recovery_message = recovery_message
        self._migration_message = migration_message
        self._repair_message = repair_message
        self._repair_warning = repair_warning
        self._local = threading.local()
        self._lock = threading.RLock()
        self._main_thread = threading.current_thread()
        self._revision = 0

    @property
    def path(self) -> Path:
        """Absolute Path to the project database file."""
        return self._path

    @property
    def connection(self) -> duckdb.DuckDBPyConnection:
        """Active DuckDB connection handle or thread-local cursor (its writes are counted, :attr:`revision`)."""
        if self._con is None:
            raise StorageError("Database connection is closed.")
        if threading.current_thread() is self._main_thread:
            return _CountingConnection(self._con, self)  # type: ignore[return-value]
        cur = getattr(self._local, "cursor", None)
        if cur is None:
            with self._lock:
                cur = self._con.cursor()
            self._local.cursor = cur
        return _CountingConnection(cur, self)  # type: ignore[return-value]

    @property
    def revision(self) -> int:
        """How many writes changed the project since it was opened (session bookkeeping in ``app_meta`` excluded). A view built at
        one revision is still current at the same revision (2026-11-30)."""
        return self._revision

    @property
    def lock(self) -> threading.RLock:
        """Lock for serializing operations across threads if needed."""
        return self._lock

    def cursor(self) -> duckdb.DuckDBPyConnection:
        """Create a new independent cursor for concurrent execution."""
        if self._con is None:
            raise StorageError("Database connection is closed.")
        with self._lock:
            return self._con.cursor()

    @property
    def wal_recovered(self) -> bool:
        """True if a leftover .wal file was recovered during open."""
        return self._wal_recovered

    @property
    def recovery_message(self) -> str | None:
        """User-facing warning message if a leftover .wal file was recovered, else None."""
        return self._recovery_message

    @property
    def migration_message(self) -> str | None:
        """User-facing informational message if project was migrated to a new schema version."""
        return self._migration_message

    @property
    def repair_message(self) -> str | None:
        """User-facing informational message if project constraints were repaired on open."""
        return self._repair_message

    @property
    def repair_warning(self) -> str | None:
        """User-facing warning message if constraints are missing and auto-repair was skipped due to duplicate keys."""
        return self._repair_warning

    @classmethod
    def create_new(cls, filepath: str | Path, overwrite: bool = False) -> ProjectDatabase:
        """Create a new Kabal project database with default schema and metadata.

        Args:
            filepath: Path to the target .batdb file.
            overwrite: If True, overwrite existing file. If False and file exists, raise FileExistsError.
        """
        path = Path(filepath).resolve()
        if path.exists() and not overwrite:
            raise FileExistsError(f"Database file already exists: {path}")

        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and overwrite:
            # Checkpoint or remove existing file cleanly
            path.unlink()
            wal = path.with_name(path.name + ".wal")
            if wal.exists():
                wal.unlink()

        try:
            con = duckdb.connect(str(path))
        except Exception as e:
            locked = locked_message(e)
            if locked is not None:
                raise ProjectLockedError(locked) from e
            raise StorageError(f"Failed to create database: {e}") from e

        init_database_schema(con)

        now_iso = datetime.now(UTC).isoformat()
        con.execute(
            """
            INSERT OR REPLACE INTO app_meta (key, value) VALUES
                ('schema_version', ?),
                ('kabal_version', ?),
                ('created_at', ?),
                ('updated_at', ?),
                ('next_experiment_seq', ?)
            """,
            [str(CURRENT_SCHEMA_VERSION), "0.1.0", now_iso, now_iso, "1"],
        )
        con.execute("CHECKPOINT")
        return cls(path, con)

    @classmethod
    def open(cls, filepath: str | Path, read_only: bool = False) -> ProjectDatabase:
        """Open an existing Kabal project database.

        Checks for leftover .wal files, applies schema migrations, and handles process locks.
        """
        path = Path(filepath).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"Project database file not found: {path}")

        wal_path = path.with_name(path.name + ".wal")
        leftover_wal = wal_path.exists() and wal_path.stat().st_size > 0

        try:
            con = duckdb.connect(str(path), read_only=read_only)
        except Exception as e:
            locked = locked_message(e)
            if locked is not None:
                raise ProjectLockedError(locked) from e
            raise StorageError(f"Failed to open project file: {e}") from e

        recovery_msg: str | None = None
        if leftover_wal and not read_only:
            # DuckDB automatically replays WAL on open; flush it to disk via CHECKPOINT
            try:
                con.execute("CHECKPOINT")
            except duckdb.Error as e:
                logger.warning("Error checkpointing recovered WAL: %s", e)
            recovery_msg = "Recovered leftover write-ahead log (.wal). Project was saved cleanly."
            logger.warning(recovery_msg)

        # Check if migration is needed before running it
        version_row = None
        try:
            version_row = con.execute("SELECT value FROM app_meta WHERE key = 'schema_version'").fetchone()
        except duckdb.Error:
            pass

        current_db_ver = 1
        if version_row and version_row[0]:
            with contextlib.suppress(ValueError):
                current_db_ver = int(version_row[0])

        backup_file: Path | None = None
        migration_msg: str | None = None
        if current_db_ver < CURRENT_SCHEMA_VERSION and not read_only:
            if current_db_ver >= 5:
                ts_str = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
                backup_file = path.with_name(f"{path.stem}.v{current_db_ver}_{ts_str}.bak{path.suffix}")
            else:
                backup_file = path.with_name(f"{path.stem}.v{current_db_ver}.bak{path.suffix}")
            logger.info(
                "Database migration required (v%d -> v%d). Creating backup at %s",
                current_db_ver,
                CURRENT_SCHEMA_VERSION,
                backup_file.name,
            )
            con.execute("CHECKPOINT")
            con.close()
            shutil.copy2(path, backup_file)
            logger.info("Created backup before migration: %s", backup_file.name)
            con = duckdb.connect(str(path), read_only=False)

        # Run schema migration or verification
        try:
            new_ver = migrate_database(con)
            if current_db_ver < new_ver:
                bak_name = backup_file.name if backup_file else f"{path.stem}.v{current_db_ver}.bak.batdb"
                migration_msg = f"Project migrated to schema v{new_ver}. Backup saved as '{bak_name}'."
                logger.info(migration_msg)
        except Exception as e:
            con.close()
            if backup_file and backup_file.exists():
                logger.error("Migration failed (%s). Rolling back to untouched backup: %s", e, backup_file.name)
                shutil.copy2(backup_file, path)
            if isinstance(e, DatabaseVersionError):
                raise
            raise StorageError(f"Database migration failed: {e}") from e

        if not read_only:
            try:
                n_form = normalise_formulation_json(con)
                if n_form:
                    logger.info("Rewrote %d formulation(s) of the first v14 build as component lists", n_form)
            except duckdb.Error:
                logger.exception("Could not normalise the stored electrode formulations")

        repair_msg: str | None = None
        repair_warn: str | None = None
        if not read_only:
            con, repair_msg, repair_warn = cls._check_and_repair_constraints(path, con, read_only=read_only)

        return cls(
            path,
            con,
            wal_recovered=leftover_wal,
            recovery_message=recovery_msg,
            migration_message=migration_msg,
            repair_message=repair_msg,
            repair_warning=repair_warn,
        )

    def save_copy_as(self, new_filepath: str | Path) -> ProjectDatabase:
        """Save a complete, clean copy of the database to another path and return the copy database.

        Uses native DuckDB COPY FROM DATABASE to guarantee zero file-locking collisions on Windows.
        """
        with self._lock:
            if self._con is None:
                raise StorageError("Cannot copy a closed database.")

            new_path = Path(new_filepath).resolve()
            new_path.parent.mkdir(parents=True, exist_ok=True)
            if new_path.exists():
                new_path.unlink()
                wal = new_path.with_name(new_path.name + ".wal")
                if wal.exists():
                    wal.unlink()

            self.checkpoint()

            db_name = self._con.execute("SELECT current_database()").fetchone()[0]
            posix_path = new_path.as_posix()
            self._con.execute(f"ATTACH '{posix_path}' AS copy_db")
            try:
                self._con.execute(f'COPY FROM DATABASE "{db_name}" TO copy_db')
            finally:
                self._con.execute("DETACH copy_db")

        return ProjectDatabase.open(new_path)

    def checkpoint(self) -> None:
        """Force a DuckDB CHECKPOINT to flush WAL to the primary database file."""
        with self._lock:
            if self._con is not None:
                try:
                    self._con.execute("CHECKPOINT")
                except (duckdb.Error, OSError) as exc:
                    logger.warning("CHECKPOINT skipped or failed: %s", exc)

    @classmethod
    def _rebuild_database(
        cls, src_path: Path, dst_path: Path, src_con: duckdb.DuckDBPyConnection | None = None
    ) -> None:
        """Rebuild a database from src_path into dst_path using canonical DDL and sorted data."""
        if dst_path.exists():
            dst_path.unlink()

        should_close_con = False
        con = src_con
        if con is None:
            con = duckdb.connect(str(src_path), read_only=False)
            should_close_con = True

        orig_db = con.execute("SELECT current_database()").fetchone()[0]
        escaped_dst = dst_path.as_posix()
        con.execute(f"ATTACH '{escaped_dst}' AS dst;")

        try:
            con.execute("USE dst;")
            # 1. Execute canonical table statements (guarantees PRIMARY KEY, NOT NULL, DEFAULT constraints)
            for stmt in SCHEMA_TABLE_STATEMENTS:
                con.execute(stmt)

            # 2. Copy tables from original database to dst
            src_tables = [
                r[0]
                for r in con.execute(
                    "SELECT table_name FROM duckdb_tables() WHERE database_name = ?",
                    [orig_db],
                ).fetchall()
            ]

            for t in src_tables:
                if t == "timeseries":
                    con.execute(f"""
                        INSERT INTO dst.timeseries (
                            dataset_id, row_index, time_s, voltage_V, current_A,
                            step_index, step_type, half_cycle, cycle, temperature_C
                        )
                        SELECT
                            dataset_id, row_index, time_s,
                            CAST(voltage_V AS FLOAT) as voltage_V,
                            CAST(current_A AS FLOAT) as current_A,
                            step_index, step_type, half_cycle, cycle, temperature_C
                        FROM "{orig_db}".timeseries
                        ORDER BY dataset_id, row_index;
                    """)
                elif t == "eis_points":
                    con.execute(f"""
                        INSERT INTO dst.eis_points (
                            spectrum_id, point_index, freq_Hz, z_re_Ohm, minus_z_im_Ohm, z_we_ce_re, minus_z_we_ce_im
                        )
                        SELECT
                            spectrum_id, point_index,
                            CAST(freq_Hz AS FLOAT) as freq_Hz,
                            CAST(z_re_Ohm AS FLOAT) as z_re_Ohm,
                            CAST(minus_z_im_Ohm AS FLOAT) as minus_z_im_Ohm,
                            CAST(z_we_ce_re AS FLOAT) as z_we_ce_re,
                            CAST(minus_z_we_ce_im AS FLOAT) as minus_z_we_ce_im
                        FROM "{orig_db}".eis_points
                        ORDER BY spectrum_id, point_index;
                    """)
                elif t == "eis_spectra":
                    con.execute(f"""
                        INSERT INTO dst.eis_spectra (
                            spectrum_id, dataset_id, spectrum_index, cycle, time_s,
                            e_dc_V, i_dc_A, point_count, freq_min_Hz, freq_max_Hz
                        )
                        SELECT
                            spectrum_id, dataset_id, spectrum_index, cycle, time_s,
                            CAST(e_dc_V AS FLOAT) as e_dc_V,
                            CAST(i_dc_A AS FLOAT) as i_dc_A,
                            point_count,
                            CAST(freq_min_Hz AS FLOAT) as freq_min_Hz,
                            CAST(freq_max_Hz AS FLOAT) as freq_max_Hz
                        FROM "{orig_db}".eis_spectra
                        ORDER BY spectrum_id;
                    """)
                elif t == "xrd_points":
                    con.execute(f"""
                        INSERT INTO dst.xrd_points (scan_id, point_index, two_theta_deg, intensity, esd)
                        SELECT scan_id, point_index, two_theta_deg, intensity, esd
                        FROM "{orig_db}".xrd_points
                        ORDER BY scan_id, point_index;
                    """)
                else:
                    dst_cols = [c[0] for c in con.execute(f"DESCRIBE dst.{t}").fetchall()]
                    src_cols = [c[0] for c in con.execute(f'DESCRIBE "{orig_db}".{t}').fetchall()]
                    common = [c for c in dst_cols if c in src_cols]
                    if common:
                        cols_str = ", ".join(common)
                        con.execute(f'INSERT INTO dst.{t} ({cols_str}) SELECT {cols_str} FROM "{orig_db}".{t};')

            # 3. Create secondary indexes from SCHEMA_INDEX_STATEMENTS (runs in dst)
            for stmt in SCHEMA_INDEX_STATEMENTS:
                con.execute(stmt)

            # 4. Restore sequence tracking: update next_experiment_seq in app_meta to max(EXP-####) + 1
            max_row = con.execute(
                f"SELECT experiment_id FROM \"{orig_db}\".experiments WHERE experiment_id LIKE 'EXP-%' ORDER BY experiment_id DESC LIMIT 1"
            ).fetchone()
            max_seq = 1
            if max_row and max_row[0]:
                m = re.match(r"^EXP-(\d+)$", str(max_row[0]))
                if m:
                    max_seq = int(m.group(1)) + 1
            con.execute(
                "INSERT OR REPLACE INTO dst.app_meta (key, value) VALUES ('next_experiment_seq', ?)",
                [str(max_seq)],
            )

            # 5. Checkpoint dst to write clean database file with 0 WAL
            con.execute("CHECKPOINT dst;")
            with contextlib.suppress(Exception):
                db_sz = con.execute(
                    "SELECT database_size, total_blocks, used_blocks, free_blocks FROM pragma_database_size()"
                ).fetchone()
                if db_sz:
                    logger.info(
                        "Rebuilt database stats: size=%s, total_blocks=%d, used_blocks=%d, free_blocks=%d",
                        db_sz[0],
                        db_sz[1],
                        db_sz[2],
                        db_sz[3],
                    )
        finally:
            with contextlib.suppress(Exception):
                con.execute(f'USE "{orig_db}";')
            with contextlib.suppress(Exception):
                con.execute("DETACH dst;")
            if should_close_con:
                con.close()

    @classmethod
    def _check_and_repair_constraints(
        cls, path: Path, con: duckdb.DuckDBPyConnection, read_only: bool
    ) -> tuple[duckdb.DuckDBPyConnection, str | None, str | None]:
        """Check if duckdb_constraints() matches canonical schema; repair if missing and duplicate-free."""
        existing_constraints = con.execute(
            "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
        ).fetchall()
        tbl_names = {
            r[0]
            for r in con.execute(
                "SELECT table_name FROM duckdb_tables() WHERE database_name = current_database()"
            ).fetchall()
        }

        # Check if canonical primary keys are present
        missing_pk_tables = []
        for table, pk_cols in CANONICAL_PRIMARY_KEYS.items():
            if table not in tbl_names:
                continue
            has_pk = any(
                c[0] == table and c[1] == "PRIMARY KEY" and sorted(c[2]) == sorted(pk_cols)
                for c in existing_constraints
            )
            if not has_pk:
                missing_pk_tables.append(table)

        if not missing_pk_tables:
            return con, None, None

        logger.warning("Database %s has missing constraints on tables: %s", path.name, ", ".join(missing_pk_tables))

        # Check PK duplicates
        has_duplicates = False
        dup_details: list[str] = []
        for table in missing_pk_tables:
            pk_cols = CANONICAL_PRIMARY_KEYS[table]
            cols_str = ", ".join(pk_cols)
            try:
                dups = con.execute(
                    f"SELECT {cols_str}, COUNT(*) FROM {table} GROUP BY {cols_str} HAVING COUNT(*) > 1 LIMIT 5;"
                ).fetchall()
                if dups:
                    has_duplicates = True
                    dup_details.append(f"{table} ({cols_str}): {len(dups)} duplicate(s)")
            except duckdb.Error:
                pass

        if has_duplicates:
            msg = (
                f"Missing constraints detected, but duplicate keys found in {', '.join(dup_details)}. "
                "Automatic repair skipped."
            )
            logger.error("Database %s: %s", path.name, msg)
            return con, None, msg

        if read_only:
            return con, None, None

        # No duplicates -> Create backup and rebuild
        ts_str = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        backup_file = path.with_name(f"{path.stem}.repair_{ts_str}.bak{path.suffix}")

        temp_db = path.with_name(f"{path.stem}_repair_temp.batdb")
        if temp_db.exists():
            temp_db.unlink()

        try:
            cls._rebuild_database(src_path=path, dst_path=temp_db, src_con=con)
            with contextlib.suppress(duckdb.Error, OSError):
                con.execute("CHECKPOINT")
            con.close()
            gc.collect()

            shutil.copy2(path, backup_file)
            logger.info("Created backup before database repair: %s", backup_file.name)

            temp_db.replace(path)
        except Exception as e:
            if temp_db.exists():
                with contextlib.suppress(OSError):
                    temp_db.unlink()
            if backup_file.exists():
                shutil.copy2(backup_file, path)
            con = duckdb.connect(str(path), read_only=read_only)
            raise StorageError(f"Database constraint repair failed: {e}") from e

        con = duckdb.connect(str(path), read_only=read_only)
        repair_msg = f"Project repaired: constraints restored. Backup saved as '{backup_file.name}'."
        logger.info(repair_msg)
        return con, repair_msg, None

    def compact(self) -> tuple[int, int]:
        """Compact the database file by rebuilding it into a clean file with canonical schema and replacing the original.

        Returns:
            (size_before_bytes, size_after_bytes)
        """
        if self._con is None:
            raise StorageError("Database connection is closed.")

        with self._lock:
            # 1. Flush any pending WAL
            try:
                self._con.execute("CHECKPOINT")
            except (duckdb.Error, OSError) as e:
                logger.warning("Checkpoint before compact skipped: %s", e)
            size_before = self._path.stat().st_size

            # 2. Rebuild in a clean temporary file using self._con
            temp_db = self._path.with_name(f"{self._path.stem}_compact_temp.batdb")
            if temp_db.exists():
                temp_db.unlink()

            try:
                self._rebuild_database(src_path=self._path, dst_path=temp_db, src_con=self._con)

                # 3. Now that temp_db is built and detached, close self._con to release file lock, replace file, and reopen
                self._con.close()
                self._con = None
                gc.collect()

                wal = self._path.with_name(self._path.name + ".wal")
                if wal.exists():
                    wal.unlink()

                temp_db.replace(self._path)
                size_after = self._path.stat().st_size
                logger.info("Project compacted: %d bytes -> %d bytes", size_before, size_after)
                return size_before, size_after
            except Exception as exc:
                if temp_db.exists():
                    with contextlib.suppress(OSError):
                        temp_db.unlink()
                raise StorageError(f"Database compaction failed: {exc}") from exc
            finally:
                if temp_db.exists():
                    with contextlib.suppress(OSError):
                        temp_db.unlink()
                # Always restore database connection
                if self._con is None:
                    self._con = duckdb.connect(str(self._path), read_only=False)

    def close(self) -> None:
        """Checkpoint and safely close the DuckDB connection."""
        with self._lock:
            if self._con is not None:
                try:
                    self._con.execute("CHECKPOINT")
                except duckdb.Error as e:
                    logger.warning("CHECKPOINT on close of %s failed: %s", self._path.name, e)
                try:
                    self._con.close()
                except duckdb.Error as e:
                    logger.warning("Closing %s failed: %s", self._path.name, e)
                self._con = None
                logger.info("Closed project %s", self._path.name)

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        """Retrieve a string metadata value from app_meta."""
        row = self.connection.execute("SELECT value FROM app_meta WHERE key = ?", [key]).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        """Set a metadata key-value pair in app_meta and bump updated_at."""
        now_iso = datetime.now(UTC).isoformat()
        with self._lock:
            self.connection.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", [key, value])
            self.connection.execute("INSERT OR REPLACE INTO app_meta (key, value) VALUES ('updated_at', ?)", [now_iso])

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()
