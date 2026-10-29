"""Phase 10 step 10.2: schema v10 (dashboards, dashboard_panels), migration v9 -> v10 with backup, Compact, CRUD."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import (
    COLUMN_CHOICES,
    NAME_MAX_LEN,
    DashboardError,
    DashboardStore,
)
from kabal.storage.database import DatabaseVersionError, ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION


def _pks(con) -> dict[str, list[str]]:
    return {
        r[0]: list(r[2])
        for r in con.execute(
            "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
        ).fetchall()
        if r[1] == "PRIMARY KEY"
    }


def test_schema_is_v10_and_new_database_has_both_tables(tmp_path: Path) -> None:
    assert CURRENT_SCHEMA_VERSION >= 10
    db = ProjectDatabase.create_new(tmp_path / "new.batdb")
    try:
        d = {r[0]: r[1] for r in db.connection.execute("DESCRIBE dashboards").fetchall()}
        p = {r[0]: r[1] for r in db.connection.execute("DESCRIBE dashboard_panels").fetchall()}
        assert set(d) == {"dashboard_id", "name", "description", "columns", "sort_order", "created_at", "updated_at"}
        assert set(p) == {
            "panel_id",
            "dashboard_id",
            "position",
            "w",
            "h",
            "title",
            "kind",
            "spec_version",
            "spec_json",
            "created_at",
            "updated_at",
        }
        pks = _pks(db.connection)
        assert pks["dashboards"] == ["dashboard_id"] and pks["dashboard_panels"] == ["panel_id"]
        idx = [r[0] for r in db.connection.execute("SELECT index_name FROM duckdb_indexes()").fetchall()]
        assert "idx_dashboard_panels_dashboard_id" in idx
    finally:
        db.close()


def _downgrade(path: Path, version: int, drop: tuple[str, ...]) -> None:
    con = duckdb.connect(str(path))
    for t in drop:
        con.execute(f"DROP TABLE IF EXISTS {t}")
    con.execute("UPDATE app_meta SET value=? WHERE key='schema_version'", [str(version)])
    con.execute("CHECKPOINT")
    con.close()


def test_migration_v9_to_v10_backs_up_and_adds_the_tables(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    ProjectDatabase.create_new(path).close()
    _downgrade(path, 9, ("dashboard_panels", "dashboards"))
    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message
        backups = list(tmp_path.glob("old.v9*.bak.batdb"))
        assert len(backups) == 1 and backups[0].stat().st_size > 0
        pks = _pks(db.connection)
        assert "dashboards" in pks and "dashboard_panels" in pks
        assert (
            int(db.connection.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0])
            == CURRENT_SCHEMA_VERSION
        )
        store = DashboardStore(CatalogManager(db))
        assert store.list_dashboards() == []  # usable straight after the migration
        store.create_dashboard("After migration")
    finally:
        db.close()
    bcon = duckdb.connect(str(backups[0]), read_only=True)  # the backup is the untouched v9 file
    try:
        tables = {r[0] for r in bcon.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        assert "dashboards" not in tables and "dashboard_panels" not in tables
        assert int(bcon.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]) == 9
    finally:
        bcon.close()


def test_migration_chain_from_v8_reaches_the_current_version(tmp_path: Path) -> None:
    path = tmp_path / "older.batdb"
    ProjectDatabase.create_new(path).close()
    _downgrade(path, 8, ("dashboard_panels", "dashboards", "drt_track_names"))
    db = ProjectDatabase.open(path)
    try:
        assert {"drt_track_names", "dashboards", "dashboard_panels"} <= set(_pks(db.connection))
        assert (
            int(db.connection.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0])
            == CURRENT_SCHEMA_VERSION
        )
    finally:
        db.close()


def test_a_newer_project_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "future.batdb"
    ProjectDatabase.create_new(path).close()
    con = duckdb.connect(str(path))
    con.execute("UPDATE app_meta SET value=? WHERE key='schema_version'", [str(CURRENT_SCHEMA_VERSION + 1)])
    con.execute("CHECKPOINT")
    con.close()
    with pytest.raises(DatabaseVersionError):
        ProjectDatabase.open(path)


# -------------------------------------------------------------------------------------------------------------- fixtures


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "dash.batdb")
    catalog = CatalogManager(db)
    catalog.create_experiment(name="Cell A", experiment_id="EXP-0001")
    catalog.create_experiment(name="Cell B", experiment_id="EXP-0002")
    yield db, catalog, DashboardStore(catalog)
    db.close()


def _spec(kind: str = "profile", *ids: str, title: str | None = None) -> ps.PlotSpec:
    spec = ps.default_spec(kind, [ps.ExperimentRef(i, f"name {i}") for i in (ids or ("EXP-0001",))])
    return ps.PlotSpec(**{**spec.__dict__, "title": title})


# ---------------------------------------------------------------------------------------------------------- dashboards


def test_create_list_rename_and_name_rules(project) -> None:
    _db, _cat, store = project
    a = store.create_dashboard("V2S3 cathodes")
    b = store.create_dashboard("  DRT   evolution ZQ6 ", columns=3)
    assert [d.name for d in store.list_dashboards()] == [
        "V2S3 cathodes",
        "DRT evolution ZQ6",
    ]  # spaces normalised, creation order
    assert (
        (a.columns, b.columns, a.panel_count) == (2, 3, 0)
        and a.dashboard_id.startswith("DASH-")
        and a.dashboard_id != b.dashboard_id
    )
    for bad in ("", "   ", "x" * (NAME_MAX_LEN + 1)):
        with pytest.raises(DashboardError):
            store.create_dashboard(bad)
    with pytest.raises(DashboardError, match="already exists"):
        store.create_dashboard("v2s3 CATHODES")  # unique ignoring case
    with pytest.raises(DashboardError):
        store.create_dashboard("Four", columns=4)
    renamed = store.rename_dashboard(a.dashboard_id, "V2S3 cathodes (final)")
    assert renamed.name == "V2S3 cathodes (final)" and renamed.updated_at >= a.updated_at
    assert (
        store.rename_dashboard(a.dashboard_id, "v2s3 cathodes (FINAL)").name == "v2s3 cathodes (FINAL)"
    )  # own name: allowed
    with pytest.raises(DashboardError):
        store.rename_dashboard(b.dashboard_id, "V2S3 cathodes (final)")
    with pytest.raises(DashboardError, match="no longer exists"):
        store.rename_dashboard("DASH-missing", "x")
    assert COLUMN_CHOICES == (2, 3)


def test_move_dashboards_and_delete_renumbers_and_clears_last_id(project) -> None:
    _db, _cat, store = project
    ids = [store.create_dashboard(n).dashboard_id for n in ("one", "two", "three")]
    assert [d.name for d in store.move_dashboard(ids[2], 0)] == ["three", "one", "two"]
    assert [d.name for d in store.move_dashboard(ids[2], 99)] == ["one", "two", "three"]
    store.set_last_dashboard_id(ids[1])
    assert store.get_last_dashboard_id() == ids[1]
    store.add_panel(ids[1], _spec())
    store.delete_dashboard(ids[1])
    assert [(d.name, d.sort_order) for d in store.list_dashboards()] == [("one", 0), ("three", 1)]
    assert store.get_last_dashboard_id() is None
    assert store.get_dashboard(ids[1]) is None
    assert _count(store, "dashboard_panels") == 0  # the panels went with it


def _count(store: DashboardStore, table: str) -> int:
    return int(store.catalog.con.execute(f"SELECT count(*) FROM {table}").fetchone()[0])


def test_duplicate_dashboard_copies_panels_with_new_ids(project) -> None:
    _db, _cat, store = project
    a = store.create_dashboard("Base", columns=3)
    p1 = store.add_panel(a.dashboard_id, _spec("dqdv", "EXP-0001", "EXP-0002"), w=2, h=2, title="Wide one")
    p2 = store.add_panel(a.dashboard_id, _spec("retention"))
    copy1 = store.duplicate_dashboard(a.dashboard_id)
    copy2 = store.duplicate_dashboard(a.dashboard_id)
    assert (copy1.name, copy2.name) == ("Base (copy)", "Base (copy 2)") and copy1.columns == 3
    panels = store.list_panels(copy1.dashboard_id)
    assert [(p.kind, p.w, p.h, p.title, p.position) for p in panels] == [
        ("dqdv", 2, 2, "Wide one", 0),
        ("retention", 1, 1, None, 1),
    ]
    assert [p.spec_json for p in panels] == [p1.spec_json, p2.spec_json]
    assert {p.panel_id for p in panels}.isdisjoint({p1.panel_id, p2.panel_id})
    assert store.duplicate_dashboard(a.dashboard_id, name="Named copy").name == "Named copy"
    assert len(store.list_panels(a.dashboard_id)) == 2  # the original is untouched


# --------------------------------------------------------------------------------------------------------------- panels


def test_add_panel_positions_sizes_and_stored_columns(project) -> None:
    _db, _cat, store = project
    d = store.create_dashboard("D")
    spec = _spec("dqdv", "EXP-0001", "EXP-0002", title="My dQ/dV")
    p1 = store.add_panel(d.dashboard_id, spec)
    p2 = store.add_panel(d.dashboard_id, _spec("capacity_ce"), w=2)
    p3 = store.add_panel(d.dashboard_id, _spec("nyquist"), position=0, h=2)
    assert [p.panel_id for p in store.list_panels(d.dashboard_id)] == [p3.panel_id, p1.panel_id, p2.panel_id]
    assert [p.position for p in store.list_panels(d.dashboard_id)] == [0, 1, 2]
    assert store.get_dashboard(d.dashboard_id).panel_count == 3  # type: ignore[union-attr]
    # kind and spec_version columns are copies of the JSON; the title lives only in its column
    for p in store.list_panels(d.dashboard_id):
        stored = json.loads(p.spec_json)
        assert (p.kind, p.spec_version) == (stored["kind"], stored["spec_version"]) and "title" not in stored
    assert p1.title == "My dQ/dV"
    parsed = p1.load_spec()
    assert parsed.ok and parsed.spec.title == "My dQ/dV" and parsed.spec.experiment_ids == ["EXP-0001", "EXP-0002"]  # type: ignore[union-attr]
    with pytest.raises(DashboardError):
        store.add_panel(d.dashboard_id, _spec(), w=3)  # wider than the dashboard's 2 columns
    with pytest.raises(DashboardError):
        store.add_panel(d.dashboard_id, _spec(), h=3)
    with pytest.raises(DashboardError, match="no longer exists"):
        store.add_panel("DASH-missing", _spec())


def test_update_panel_keeps_columns_in_sync_and_title_semantics(project) -> None:
    _db, _cat, store = project
    d = store.create_dashboard("D")
    p = store.add_panel(d.dashboard_id, _spec("profile"), title="First")
    q = store.update_panel(p.panel_id, spec=_spec("retention", "EXP-0002"))
    assert (q.kind, q.title) == ("retention", "First") and json.loads(q.spec_json)["experiments"][0]["id"] == "EXP-0002"
    assert store.update_panel(p.panel_id, w=2, h=2).spec_json == q.spec_json  # size only: spec untouched
    assert store.update_panel(p.panel_id, title="  Second   title ").title == "Second title"
    assert store.update_panel(p.panel_id, title=None).title is None  # None clears the title
    assert store.update_panel(p.panel_id, w=1).title is None  # leaving title out keeps it
    with pytest.raises(DashboardError):
        store.update_panel(p.panel_id, w=3)
    with pytest.raises(DashboardError, match="no longer exists"):
        store.update_panel("PNL-missing", w=1)


def test_many_updates_of_indexed_and_unindexed_columns_work(project) -> None:
    """DuckDB updates on a table with a primary key and a secondary index (position, spec_json, dashboard_id)."""
    _db, _cat, store = project
    a, b = store.create_dashboard("A"), store.create_dashboard("B")
    panels = [store.add_panel(a.dashboard_id, _spec("profile", "EXP-0001")) for _ in range(5)]
    for i in range(30):
        store.move_panel(panels[i % 5].panel_id, (i * 3) % 5)
        store.update_panel(panels[(i + 1) % 5].panel_id, spec=_spec("dqdv", "EXP-0002" if i % 2 else "EXP-0001"))
    moved = store.move_panel_to_dashboard(panels[0].panel_id, b.dashboard_id)
    assert moved.dashboard_id == b.dashboard_id
    assert sorted(p.position for p in store.list_panels(a.dashboard_id)) == [0, 1, 2, 3]
    assert [p.position for p in store.list_panels(b.dashboard_id)] == [0]
    assert _count(store, "dashboard_panels") == 5


def test_move_panel_within_and_between_dashboards(project) -> None:
    _db, _cat, store = project
    a, b = store.create_dashboard("A", columns=3), store.create_dashboard("B", columns=2)
    p = [store.add_panel(a.dashboard_id, _spec("profile"), w=3 if i == 1 else 1) for i in range(3)]
    assert [x.panel_id for x in store.move_panel(p[2].panel_id, 0)] == [p[2].panel_id, p[0].panel_id, p[1].panel_id]
    assert [x.position for x in store.list_panels(a.dashboard_id)] == [0, 1, 2]
    assert store.move_panel(p[2].panel_id, 99)[-1].panel_id == p[2].panel_id
    wide = store.move_panel_to_dashboard(
        p[1].panel_id, b.dashboard_id
    )  # 3 cells wide into a 2-column dashboard: narrowed
    assert (wide.dashboard_id, wide.w, wide.position) == (b.dashboard_id, 2, 0)
    assert [x.panel_id for x in store.list_panels(a.dashboard_id)] == [p[0].panel_id, p[2].panel_id]
    assert [x.position for x in store.list_panels(a.dashboard_id)] == [0, 1]
    assert store.move_panel_to_dashboard(p[0].panel_id, b.dashboard_id, position=0).position == 0
    assert [x.panel_id for x in store.list_panels(b.dashboard_id)] == [p[0].panel_id, p[1].panel_id]


def test_duplicate_and_remove_panel_renumber(project) -> None:
    _db, _cat, store = project
    d = store.create_dashboard("D")
    p = [store.add_panel(d.dashboard_id, _spec("profile")) for _ in range(3)]
    dup = store.duplicate_panel(p[0].panel_id)
    assert [x.panel_id for x in store.list_panels(d.dashboard_id)] == [
        p[0].panel_id,
        dup.panel_id,
        p[1].panel_id,
        p[2].panel_id,
    ]
    assert dup.spec_json == p[0].spec_json and dup.panel_id != p[0].panel_id
    store.remove_panel(p[1].panel_id)
    assert [x.position for x in store.list_panels(d.dashboard_id)] == [0, 1, 2]
    with pytest.raises(DashboardError):
        store.remove_panel(p[1].panel_id)


def test_set_columns_narrows_wide_panels(project) -> None:
    _db, _cat, store = project
    d = store.create_dashboard("D", columns=3)
    store.add_panel(d.dashboard_id, _spec(), w=3)
    store.add_panel(d.dashboard_id, _spec(), w=2)
    store.add_panel(d.dashboard_id, _spec(), w=1)
    assert store.set_columns(d.dashboard_id, 2).columns == 2
    assert [p.w for p in store.list_panels(d.dashboard_id)] == [2, 2, 1]
    with pytest.raises(DashboardError):
        store.set_columns(d.dashboard_id, 5)


def test_failed_change_rolls_back(project, monkeypatch: pytest.MonkeyPatch) -> None:
    _db, _cat, store = project
    d = store.create_dashboard("D")
    store.add_panel(d.dashboard_id, _spec())
    original = store._renumber

    def boom(*a, **k):
        original(*a, **k)
        raise RuntimeError("simulated failure after writing")

    monkeypatch.setattr(store, "_renumber", boom)
    with pytest.raises(RuntimeError):
        store.add_panel(d.dashboard_id, _spec("retention"))
    monkeypatch.undo()
    assert [p.kind for p in store.list_panels(d.dashboard_id)] == ["profile"]  # the half-written panel is gone


# ---------------------------------------------------------------------------------------------- queries and experiments


def test_recipe_lookup_ignores_provenance_title_and_names(project) -> None:
    _db, _cat, store = project
    d = store.create_dashboard("D")
    spec = _spec("dqdv", "EXP-0001")
    store.add_panel(d.dashboard_id, spec)
    store.add_panel(d.dashboard_id, _spec("dqdv", "EXP-0002"))
    again = ps.PlotSpec(**{**spec.__dict__, "title": "other", "provenance": {"engine_version": "9"},
                           "experiments": (ps.ExperimentRef("EXP-0001", "renamed"),)})  # fmt: skip
    hits = store.find_panels_with_recipe(again)
    assert [(h[0].name, h[1].kind) for h in hits] == [("D", "dqdv")]
    changed = ps.PlotSpec(
        **{**spec.__dict__, "display": {**spec.display, "show_peaks": not spec.display["show_peaks"]}}
    )
    assert store.find_panels_with_recipe(changed) == []
    assert len(store.panels_using_experiment("EXP-0002")) == 1 and store.panels_using_experiment("EXP-9") == []


def test_unreadable_stored_spec_is_reported_not_fatal(project) -> None:
    _db, _cat, store = project
    d = store.create_dashboard("D")
    good = store.add_panel(d.dashboard_id, _spec())
    bad = store.add_panel(d.dashboard_id, _spec("retention"))
    store._con.execute("UPDATE dashboard_panels SET spec_json = '{broken' WHERE panel_id = ?", [bad.panel_id])
    result = store.get_panel(bad.panel_id).load_spec()  # type: ignore[union-attr]
    assert result.spec is None and result.issues[0].code == "invalid_json"
    assert (
        store.find_panels_with_recipe(_spec())
        and store.panels_using_experiment("EXP-0001")[0].panel_id == good.panel_id
    )


def test_deleting_an_experiment_keeps_its_panels(project) -> None:
    _db, catalog, store = project
    d = store.create_dashboard("D")
    store.add_panel(d.dashboard_id, _spec("profile", "EXP-0001"))
    assert catalog.delete_experiment("EXP-0001", confirm=True)
    panel = store.list_panels(d.dashboard_id)[0]
    spec = panel.load_spec().spec
    assert spec is not None
    issues = ps.validate_against(spec, lambda eid: catalog.get_experiment(eid) is not None)
    assert [i.code for i in issues] == [
        "missing_experiment",
        "all_experiments_missing",
    ]  # the panel shows a placeholder


# ------------------------------------------------------------------------------------------- Compact, copy and persistence


def test_compact_keeps_dashboards_byte_for_byte_and_constraints(project) -> None:
    db, _cat, store = project
    d = store.create_dashboard("Keep me", columns=3, description="notes é")
    store.add_panel(d.dashboard_id, _spec("dqdv", "EXP-0001", "EXP-0002", title="Título"), w=2, h=2)
    store.add_panel(d.dashboard_id, _spec("drt_tracking", "EXP-0001"))
    store.set_last_dashboard_id(d.dashboard_id)
    before = [
        (p.panel_id, p.position, p.w, p.h, p.title, p.kind, p.spec_version, p.spec_json, p.created_at, p.updated_at)
        for p in store.list_panels(d.dashboard_id)
    ]
    info = store.get_dashboard(d.dashboard_id)
    db.compact()
    after = [
        (p.panel_id, p.position, p.w, p.h, p.title, p.kind, p.spec_version, p.spec_json, p.created_at, p.updated_at)
        for p in store.list_panels(d.dashboard_id)
    ]
    assert after == before and store.get_dashboard(d.dashboard_id) == info
    assert store.get_last_dashboard_id() == d.dashboard_id
    pks = _pks(db.connection)
    assert pks["dashboards"] == ["dashboard_id"] and pks["dashboard_panels"] == ["panel_id"]
    with pytest.raises(duckdb.ConstraintException):
        db.connection.execute(
            "INSERT INTO dashboard_panels VALUES (?, 'x', 0, 1, 1, NULL, 'profile', 1, '{}', 'now', 'now')",
            [before[0][0]],
        )
    idx = [r[0] for r in db.connection.execute("SELECT index_name FROM duckdb_indexes()").fetchall()]
    assert "idx_dashboard_panels_dashboard_id" in idx


def test_save_copy_and_reopen_keep_dashboards(project, tmp_path: Path) -> None:
    db, _cat, store = project
    d = store.create_dashboard("Persisted")
    p = store.add_panel(d.dashboard_id, _spec("bode", "EXP-0002"))
    copy_db = db.save_copy_as(tmp_path / "copy.batdb")
    try:
        copy_store = DashboardStore(CatalogManager(copy_db))
        assert [x.name for x in copy_store.list_dashboards()] == ["Persisted"]
        assert copy_store.list_panels(d.dashboard_id)[0].spec_json == p.spec_json
    finally:
        copy_db.close()
    path = Path(db.path) if hasattr(db, "path") else None
    if path is not None:
        db.close()
        reopened = ProjectDatabase.open(path)
        try:
            assert [x.name for x in DashboardStore(CatalogManager(reopened)).list_dashboards()] == ["Persisted"]
        finally:
            reopened.close()
