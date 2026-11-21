"""Schema v12: ``batches.reference_electrode`` and ``reference_offsets`` come from a real v11 -> v12 migration (no lazy ALTER on first use)."""

from __future__ import annotations

from pathlib import Path

import duckdb

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION


def _make_v11(path: Path) -> None:
    """A project as schema v11 left it: batches without the reference column, no reference_offsets table."""
    db = ProjectDatabase.create_new(path)
    CatalogManager(db).create_batch("B21", batch_id="B21")
    db.close()
    con = duckdb.connect(str(path))
    con.execute("ALTER TABLE batches DROP COLUMN reference_electrode")
    con.execute("DROP TABLE reference_offsets")
    con.execute("UPDATE app_meta SET value='11' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()


def test_new_database_has_the_v12_columns_and_the_table(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "new.batdb")
    try:
        assert CURRENT_SCHEMA_VERSION == 20  # v20 = XPS named analyses, v13 = composition, v14 = formulation, v15 = rate settings (Phase 12e), v16 = figure templates (Phase 8d), v17 = XPS (Phase 14a), v18 = XPS samples, v19 = experiment name source; the v12 columns are still there
        cols = {r[0] for r in db.connection.execute("DESCRIBE batches").fetchall()}
        assert "reference_electrode" in cols
        assert db.connection.execute("SELECT count(*) FROM reference_offsets").fetchone()[0] == 0
    finally:
        db.close()


def test_v11_project_migrates_backs_up_and_keeps_its_batches(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    _make_v11(path)
    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message
        backups = list(tmp_path.glob("old.v11*.bak.batdb"))
        assert len(backups) == 1 and backups[0].stat().st_size > 0
        cat = CatalogManager(db)
        assert cat.get_batch("B21") is not None and cat.batch_reference_electrode("B21") == ""
        cat.create_experiment(experiment_id="EXP-0001", name="a", batch="B21")
        assert cat.get_experiment("EXP-0001")["effective_reference_electrode"] == ""  # reading works on the migrated project
        cat.set_batch_reference_electrode("B21", "Li-In")  # no column is added on first use any more: it exists
        assert cat.batch_reference_electrode("B21") == "Li-In"
        assert cat.effective_reference_electrode("EXP-0001") == ("Li-In", "batch")
        assert db.connection.execute("SELECT count(*) FROM reference_offsets").fetchone()[0] == 0
    finally:
        db.close()
    bcon = duckdb.connect(str(backups[0]), read_only=True)
    try:
        cols = {r[0] for r in bcon.execute("DESCRIBE batches").fetchall()}
        assert "reference_electrode" not in cols  # the backup is the untouched v11 file
        assert int(bcon.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]) == 11
    finally:
        bcon.close()
