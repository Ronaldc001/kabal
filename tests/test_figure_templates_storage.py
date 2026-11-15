"""Phase 8d step F1: schema v16 (figure_templates, figures), the v15 -> v16 migration with backup, the template store, Compact."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import duckdb
import pytest

from kabal.core import figure_template as ft
from kabal.core.figure_template import TemplateError
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.figure_templates import DEFAULT_KEY, FigureTemplateStore
from kabal.storage.schema import CURRENT_SCHEMA_VERSION


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "fig.batdb")
    catalog = CatalogManager(db)
    yield db, catalog, FigureTemplateStore(catalog)
    db.close()


def _pks(con) -> dict[str, list[str]]:
    return {
        r[0]: list(r[2])
        for r in con.execute(
            "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
        ).fetchall()
        if r[1] == "PRIMARY KEY"
    }


# ------------------------------------------------------------------------------------------------------------------ schema


def test_schema_v16_tables_exist_in_a_new_project(project) -> None:
    db, _cat, _store = project
    assert CURRENT_SCHEMA_VERSION >= 16  # v17 = XPS (Phase 14a)
    cols = {r[0] for r in db.connection.execute("DESCRIBE figure_templates").fetchall()}
    assert cols == {"template_id", "name", "template_version", "template_json", "created_at", "updated_at"}
    fcols = {r[0] for r in db.connection.execute("DESCRIBE figures").fetchall()}
    assert fcols == {
        "figure_id", "name", "sort_order", "template_id", "template_snapshot_json", "layout_json", "figure_version",
        "created_at", "updated_at",
    }  # fmt: skip
    pks = _pks(db.connection)
    assert pks["figure_templates"] == ["template_id"] and pks["figures"] == ["figure_id"]


def test_migration_v15_to_v16_backs_up_and_adds_the_tables(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    ProjectDatabase.create_new(path).close()
    con = duckdb.connect(str(path))
    con.execute("DROP TABLE figure_templates")
    con.execute("DROP TABLE figures")
    con.execute("UPDATE app_meta SET value='15' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()
    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message
        backups = list(tmp_path.glob("old.v15*.bak.batdb"))
        assert len(backups) == 1 and backups[0].stat().st_size > 0
        store = FigureTemplateStore(CatalogManager(db))
        assert store.project_templates() == []  # an old project opens with the built-ins only
        assert [t.name for t in store.all_templates()] == [t.name for t in ft.BUILTIN_TEMPLATES]
        assert store.default_template().id == ft.DEFAULT_TEMPLATE_ID  # and the same look as before
        store.create("After migration")
    finally:
        db.close()
    bcon = duckdb.connect(str(backups[0]), read_only=True)  # the backup is the untouched v15 file
    try:
        tables = {r[0] for r in bcon.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        assert "figure_templates" not in tables and "figures" not in tables
        assert int(bcon.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]) == 15
    finally:
        bcon.close()


# ------------------------------------------------------------------------------------------------------------------ store


def test_create_starts_from_kabal_screen_with_a_unique_name(project) -> None:
    _db, _cat, store = project
    a = store.create("My style")
    b = store.create("my style")  # same name ignoring case
    assert (a.name, b.name) == ("My style", "my style (2)")
    assert a.id != b.id and a.id.startswith("tpl-") and not a.is_builtin
    assert a.based_on == ft.DEFAULT_TEMPLATE_ID
    assert replace(a, id="", name="", origin="", based_on="").content_hash() == ft.BUILTIN_TEMPLATES[0].content_hash()
    assert [t.id for t in store.project_templates()] == [a.id, b.id]
    assert store.get(a.id) == a and store.get("builtin:origin-like") is ft.builtin_by_id("builtin:origin-like")
    assert store.get("tpl-missing") is None


def test_a_name_may_not_be_empty_or_a_builtin_name(project) -> None:
    _db, _cat, store = project
    with pytest.raises(TemplateError, match="needs a name"):
        store.create("   ")
    t = store.create("Slide 16:9")  # a built-in's name: made unique, never shadows it
    assert t.name == "Slide 16:9 (2)"
    with pytest.raises(TemplateError, match="already exists"):
        store.rename(t.id, "slide 16:9")


def test_duplicate_copies_any_template_including_a_builtin(project) -> None:
    _db, _cat, store = project
    copy = store.duplicate("builtin:origin-like")
    assert copy.name == "Origin-like (copy)" and not copy.is_builtin and copy.based_on == "builtin:origin-like"
    assert copy.palette == ft.builtin_by_id("builtin:origin-like").palette
    again = store.duplicate(copy.id)
    assert again.name == "Origin-like (copy) (copy)"
    with pytest.raises(TemplateError, match="no longer exists"):
        store.duplicate("tpl-gone")


def test_save_persists_edits_and_survives_reopening(tmp_path: Path) -> None:
    path = tmp_path / "persist.batdb"
    db = ProjectDatabase.create_new(path)
    store = FigureTemplateStore(CatalogManager(db))
    t = store.create("Edit me")
    edited = replace(t, sizes=replace(t.sizes, axis_title=14.0), palette=replace(t.palette, categorical=("#112233", "#445566")))
    store.save(edited)
    db.close()
    db2 = ProjectDatabase.open(path)
    try:
        back = FigureTemplateStore(CatalogManager(db2)).get(t.id)
        assert back is not None and back.sizes.axis_title == 14.0 and back.palette.categorical == ("#112233", "#445566")
        assert back.name == "Edit me" and back.origin == ft.ORIGIN_PROJECT
    finally:
        db2.close()


def test_builtins_cannot_be_saved_renamed_or_deleted(project) -> None:
    _db, _cat, store = project
    builtin = ft.BUILTIN_TEMPLATES[0]
    with pytest.raises(TemplateError, match="read-only"):
        store.save(replace(builtin, sizes=replace(builtin.sizes, tick=11.0)))
    with pytest.raises(TemplateError, match="read-only"):
        store.rename(builtin.id, "Mine")
    with pytest.raises(TemplateError, match="cannot be deleted"):
        store.delete(builtin.id)
    assert store.get(builtin.id) == builtin


def test_save_refuses_a_name_used_by_another_template_and_a_deleted_one(project) -> None:
    _db, _cat, store = project
    a, b = store.create("A"), store.create("B")
    with pytest.raises(TemplateError, match="already exists"):
        store.save(replace(b, name="a"))
    store.save(replace(b, name="B"))  # its own name is fine
    store.delete(a.id)
    with pytest.raises(TemplateError, match="no longer exists"):
        store.save(replace(a, sizes=replace(a.sizes, tick=11.0)))


def test_delete_removes_the_row_and_resets_the_default(project) -> None:
    _db, cat, store = project
    t = store.create("Doomed")
    store.set_default(t.id)
    assert store.default_id() == t.id and cat.get_meta(DEFAULT_KEY) == t.id
    store.delete(t.id)
    assert store.get(t.id) is None
    assert store.default_id() == ft.DEFAULT_TEMPLATE_ID and cat.get_meta(DEFAULT_KEY) == ""


def test_delete_is_refused_while_a_saved_figure_uses_the_template(project) -> None:
    db, _cat, store = project
    t = store.create("In use")
    db.connection.execute(
        "INSERT INTO figures VALUES ('fig-1', 'Fig 3 rate series', 0, ?, '{}', '{}', 1, 'now', 'now')", [t.id]
    )
    assert store.figures_using(t.id) == ["Fig 3 rate series"]
    with pytest.raises(TemplateError, match="Fig 3 rate series"):
        store.delete(t.id)
    assert store.get(t.id) is not None
    db.connection.execute("DELETE FROM figures")
    store.delete(t.id)


def test_default_is_kabal_screen_until_set_and_survives_a_dangling_value(project) -> None:
    _db, cat, store = project
    assert store.default_id() == ft.DEFAULT_TEMPLATE_ID and store.default_template().name == "Kabal (screen)"
    store.set_default("builtin:slide-16x9")
    assert store.default_template().name == "Slide 16:9"
    store.set_default(ft.DEFAULT_TEMPLATE_ID)
    assert cat.get_meta(DEFAULT_KEY) == ""
    cat.set_meta(DEFAULT_KEY, "tpl-vanished")
    assert store.default_id() == ft.DEFAULT_TEMPLATE_ID  # a dangling id falls back to the app default
    with pytest.raises(TemplateError, match="no longer exists"):
        store.set_default("tpl-vanished")


def test_unreadable_rows_are_hidden_and_reported_not_silent(project) -> None:
    db, _cat, store = project
    good = store.create("Good")
    now = "2026-11-09T00:00:00+00:00"
    db.connection.execute("INSERT INTO figure_templates VALUES ('tpl-bad', 'Bad', 1, '{not json', ?, ?)", [now, now])
    newer = json.dumps({**ft.BUILTIN_TEMPLATES[0].to_dict(), "template_version": 99})
    db.connection.execute("INSERT INTO figure_templates VALUES ('tpl-new', 'Newer', 99, ?, ?, ?)", [newer, now, now])
    assert [t.id for t in store.project_templates()] == [good.id]
    assert len(store.problems) == 2 and any("tpl-bad" in p for p in store.problems) and any("tpl-new" in p for p in store.problems)


def test_row_values_win_over_a_hand_edited_json(project) -> None:
    db, _cat, store = project
    t = store.create("Honest")
    hacked = json.dumps({**t.to_dict(), "id": "builtin:kabal-screen", "origin": "builtin"})
    db.connection.execute("UPDATE figure_templates SET template_json = ? WHERE template_id = ?", [hacked, t.id])
    back = store.get(t.id)
    assert back is not None and back.id == t.id and not back.is_builtin


# ---------------------------------------------------------------------------------------------------- import / export


def test_export_then_import_into_another_project_keeps_every_setting(tmp_path: Path) -> None:
    db1 = ProjectDatabase.create_new(tmp_path / "a.batdb")
    s1 = FigureTemplateStore(CatalogManager(db1))
    t = s1.create("Group style")
    t = s1.save(replace(t, palette=replace(t.palette, categorical=("#010203", "#040506")), lines=replace(t.lines, width_pt=2.25)))
    text = s1.export_text([t.id, "builtin:origin-like"])
    db1.close()
    db2 = ProjectDatabase.create_new(tmp_path / "b.batdb")
    try:
        s2 = FigureTemplateStore(CatalogManager(db2))
        result = s2.import_text(text)
        assert [x.name for x in result.added] == ["Group style", "Origin-like (2)"] and result.warnings == (
            "'Origin-like' already exists; imported as 'Origin-like (2)'.",
        )
        imported = s2.get(result.added[0].id)
        assert imported is not None and imported.palette.categorical == ("#010203", "#040506") and imported.lines.width_pt == 2.25
        assert imported.id == t.id  # a free id is kept
        assert result.added[1].name == "Origin-like (2)" and not result.added[1].is_builtin
        assert result.added[1].id.startswith("tpl-")  # a built-in's id is never reused
    finally:
        db2.close()


def test_import_keeps_both_on_an_id_or_name_clash(project) -> None:
    _db, _cat, store = project
    t = store.create("Same")
    result = store.import_text(store.export_text([t.id]))
    assert result.added[0].id != t.id and result.added[0].name == "Same (2)"
    assert len(store.project_templates()) == 2


def test_import_is_all_or_nothing_and_says_why(project) -> None:
    _db, _cat, store = project
    store.create("Existing")
    with pytest.raises(TemplateError, match="not valid JSON"):
        store.import_text("{broken")
    with pytest.raises(TemplateError, match="not a Kabal figure template"):
        store.import_text('{"hello": "world"}')
    assert len(store.project_templates()) == 1


def test_import_reports_replaced_invalid_values(project) -> None:
    _db, _cat, store = project
    d = ft.BUILTIN_TEMPLATES[1].to_dict()
    d["id"], d["name"], d["origin"] = "tpl-zzzz0001", "Hand edited", "project"
    d["sizes"]["axis_title"] = 900
    result = store.import_text(json.dumps(d))
    assert result.added[0].sizes.axis_title == ft.Sizes().axis_title
    assert any("sizes.axis_title" in w for w in result.warnings)


def test_export_needs_something_to_export(project) -> None:
    _db, _cat, store = project
    with pytest.raises(TemplateError, match="Nothing to export"):
        store.export_text(["tpl-gone"])


# ------------------------------------------------------------------------------------------------------------------ Compact


def test_compact_keeps_templates_the_default_and_the_constraints(project) -> None:
    db, _cat, store = project
    a = store.create("Keep me")
    a = store.save(replace(a, ticks=replace(a.ticks, major_len_pt=7.5)))
    store.set_default(a.id)
    before = [(t.id, t.name, t.to_json()) for t in store.project_templates()]
    db.connection.execute(
        "INSERT INTO figures VALUES ('fig-1', 'F', 0, ?, '{}', '{}', 1, 'now', 'now')", [a.id]
    )
    db.compact()
    assert [(t.id, t.name, t.to_json()) for t in store.project_templates()] == before
    assert store.default_id() == a.id
    assert db.connection.execute("SELECT count(*) FROM figures").fetchone()[0] == 1
    pks = _pks(db.connection)
    assert pks["figure_templates"] == ["template_id"] and pks["figures"] == ["figure_id"]
    with pytest.raises(duckdb.ConstraintException):
        db.connection.execute("INSERT INTO figure_templates VALUES (?, 'x', 1, '{}', 'now', 'now')", [a.id])
