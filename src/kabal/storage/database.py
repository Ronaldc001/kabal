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
import logging
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self

import duckdb

from kabal.storage.schema import (
    CURRENT_SCHEMA_VERSION,
    DatabaseVersionError,
    init_database_schema,
    migrate_database,
)

logger = logging.getLogger(__name__)


class StorageError(Exception):
    """Base exception for storage and database operations."""


class ProjectLockedError(StorageError):
    """Raised when the database file is locked by another process or open in another window."""


class ProjectDatabase:
    """Manages the connection and lifecycle of a Kabal .batdb DuckDB database."""

    def __init__(
        self,
        path: Path,
        con: duckdb.DuckDBPyConnection,
        wal_recovered: bool = False,
        recovery_message: str | None = None,
        migration_message: str | None = None,
    ) -> None:
        self._path = path.resolve()
        self._con: duckdb.DuckDBPyConnection | None = con
        self._wal_recovered = wal_recovered
        self._recovery_message = recovery_message
        self._migration_message = migration_message
        self._local = threading.local()
        self._lock = threading.RLock()
        self._main_thread = threading.current_thread()

    @property
    def path(self) -> Path:
        """Absolute Path to the project database file."""
        return self._path

    @property
    def connection(self) -> duckdb.DuckDBPyConnection:
        """Active DuckDB connection handle or thread-local cursor."""
        if self._con is None:
            raise StorageError("Database connection is closed.")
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
            msg = str(e).lower()
            if any(k in msg for k in ["lock", "conflict", "used by another process", "already open", "cannot access the file"]):
                raise ProjectLockedError(
                    "This project is already open in another window or is locked by another program (e.g. sync)."
                ) from e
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
            msg = str(e).lower()
            if any(k in msg for k in ["lock", "conflict", "used by another process", "already open", "cannot access the file"]):
                raise ProjectLockedError(
                    "This project is already open in another window or is locked by another program (e.g. sync)."
                ) from e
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
                migration_msg = (
                    f"Project migrated to schema v{new_ver}. Backup saved as '{bak_name}'."
                )
                logger.info(migration_msg)
        except Exception as e:
            con.close()
            if backup_file and backup_file.exists():
                logger.error("Migration failed (%s). Rolling back to untouched backup: %s", e, backup_file.name)
                shutil.copy2(backup_file, path)
            if isinstance(e, DatabaseVersionError):
                raise
            raise StorageError(f"Database migration failed: {e}") from e

        return cls(
            path,
            con,
            wal_recovered=leftover_wal,
            recovery_message=recovery_msg,
            migration_message=migration_msg,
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
                self._con.execute("CHECKPOINT")

    def close(self) -> None:
        """Checkpoint and safely close the DuckDB connection."""
        with self._lock:
            if self._con is not None:
                try:
                    self._con.execute("CHECKPOINT")
                except duckdb.Error as e:
                    logger.debug("Error during close checkpoint: %s", e)
                try:
                    self._con.close()
                except duckdb.Error as e:
                    logger.debug("Error during close: %s", e)
                self._con = None

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        """Retrieve a string metadata value from app_meta."""
        row = self.connection.execute(
            "SELECT value FROM app_meta WHERE key = ?", [key]
        ).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        """Set a metadata key-value pair in app_meta and bump updated_at."""
        now_iso = datetime.now(UTC).isoformat()
        with self._lock:
            self.connection.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES (?, ?)", [key, value]
            )
            self.connection.execute(
                "INSERT OR REPLACE INTO app_meta (key, value) VALUES ('updated_at', ?)", [now_iso]
            )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

