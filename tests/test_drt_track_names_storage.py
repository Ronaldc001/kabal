"""Phase 9b.2: schema v9 (drt_track_names), migration v8 -> v9 with backup, constraints after Compact, CRUD."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from kabal.core.analysis.drt_tracking import BOTH, TrackName
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION


def _pks(con) -> dict[str, list[str]]:
    return {
        r[0]: list(r[2])
        for r in con.execute(
            "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
        ).fetchall()
        if r[1] == "PRIMARY KEY"
    }


def test_new_database_has_track_names_with_primary_key(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "new.batdb")
    try:
        cols = {r[0]: r[1] for r in db.connection.execute("DESCRIBE drt_track_names").fetchall()}
        assert set(cols) == {
            "experiment_id",
            "direction",
            "log10_tau_center",
            "half_width_decade",
            "name",
            "updated_at",
        }
        assert sorted(_pks(db.connection)["drt_track_names"]) == ["direction", "experiment_id", "log10_tau_center"]
    finally:
        db.close()


def test_migration_v8_to_v9_backs_up_and_adds_table(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    ProjectDatabase.create_new(path).close()
    con = duckdb.connect(str(path))
    con.execute("DROP TABLE drt_track_names")
    con.execute("UPDATE app_meta SET value='8' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()

    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message
        backups = list(tmp_path.glob("old.v8_*.bak.batdb"))
        assert len(backups) == 1 and backups[0].stat().st_size > 0
        assert "drt_track_names" in _pks(db.connection)
        assert (
            int(db.connection.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0])
            == CURRENT_SCHEMA_VERSION
        )
    finally:
        db.close()
    # the backup is the untouched v8 file (no names table, version 8)
    bcon = duckdb.connect(str(backups[0]), read_only=True)
    try:
        tables = {r[0] for r in bcon.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        assert "drt_track_names" not in tables
        assert int(bcon.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]) == 8
    finally:
        bcon.close()


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "names.batdb")
    catalog = CatalogManager(db)
    catalog.create_experiment(name="Cell", experiment_id="EXP-0001")
    catalog.create_experiment(name="Other", experiment_id="EXP-0002")
    yield db, catalog
    db.close()


def test_names_roundtrip_rename_and_remove(project) -> None:
    _db, catalog = project
    assert catalog.get_drt_track_names("EXP-0001") == []
    catalog.set_drt_track_name("EXP-0001", -1.0, "SE bulk")
    catalog.set_drt_track_name("EXP-0001", -3.0, "CEI", direction="charge")
    catalog.set_drt_track_name("EXP-0002", -1.0, "elsewhere")
    got = catalog.get_drt_track_names("EXP-0001")
    assert got == [TrackName(-3.0, "CEI", "charge", 0.25), TrackName(-1.0, "SE bulk", BOTH, 0.25)]
    # rename in place: the band it replaces disappears, the new centre is the track's current median
    catalog.set_drt_track_name("EXP-0001", -0.95, "SE bulk (v2)", replaces=TrackName(-1.0, "SE bulk"))
    assert [(n.log10_tau_center, n.name) for n in catalog.get_drt_track_names("EXP-0001") if n.direction == BOTH] == [
        (-0.95, "SE bulk (v2)")
    ]
    # an empty name removes the band; other experiments are untouched
    catalog.set_drt_track_name("EXP-0001", -0.95, "  ", replaces=TrackName(-0.95, "SE bulk (v2)"))
    assert [n.name for n in catalog.get_drt_track_names("EXP-0001")] == ["CEI"]
    assert [n.name for n in catalog.get_drt_track_names("EXP-0002")] == ["elsewhere"]
    with pytest.raises(ValueError):
        catalog.set_drt_track_name("EXP-0001", -1.0, "x", direction="sideways")
    catalog.clear_drt_track_names("EXP-0001")
    assert catalog.get_drt_track_names("EXP-0001") == []


def test_compact_keeps_names_and_constraint(project) -> None:
    db, catalog = project
    catalog.set_drt_track_name("EXP-0001", -1.0, "SE bulk")
    db.compact()
    assert sorted(_pks(db.connection)["drt_track_names"]) == ["direction", "experiment_id", "log10_tau_center"]
    assert [n.name for n in catalog.get_drt_track_names("EXP-0001")] == ["SE bulk"]
    # the primary key still rejects a duplicate band
    with pytest.raises(duckdb.ConstraintException):
        db.connection.execute("INSERT INTO drt_track_names VALUES ('EXP-0001', 'both', -1.0, 0.25, 'dup', 'now')")


def test_deleting_experiment_removes_its_names(project) -> None:
    _db, catalog = project
    catalog.set_drt_track_name("EXP-0001", -1.0, "SE bulk")
    catalog.set_drt_track_name("EXP-0002", -1.0, "keep")
    assert catalog.delete_experiment("EXP-0001", confirm=True)
    assert catalog.get_drt_track_names("EXP-0001") == []
    assert [n.name for n in catalog.get_drt_track_names("EXP-0002")] == ["keep"]
