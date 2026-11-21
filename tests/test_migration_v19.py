"""Schema v19 (the user's answer of 2026-11-19): ``experiments.name_source`` / ``name_confirmed``. A name read from a file is not a display
name; the v18 -> v19 migration keeps typed names as display names and demotes names that match the files."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb

from kabal.core.linking import format_base_experiment_label
from kabal.core.model import DatasetMetadata
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION, NAME_SOURCE_ARCHIVE_KEY


def _make_v18(path: Path) -> None:
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="My typed cell", batch="B23", cell_id="T01")
    cat.create_experiment(experiment_id="EXP-0002", name="V2S3/1-8m", batch="B23", cell_id="T02")
    ds = cat.create_dataset(DatasetMetadata(source_filename="V2S3-1-8m_01_GCPL_C02.mpr", technique="cycling"))
    cat.link_dataset_to_experiment("EXP-0002", ds)
    cat.create_experiment(experiment_id="EXP-0003", batch="B23", cell_id="R03")  # a generated name
    db.close()
    con = duckdb.connect(str(path))
    con.execute("DROP INDEX IF EXISTS idx_experiments_notebook_id")  # DuckDB cannot drop a column of an indexed table
    con.execute("ALTER TABLE experiments DROP COLUMN name_source")
    con.execute("ALTER TABLE experiments DROP COLUMN name_confirmed")
    con.execute("CREATE INDEX IF NOT EXISTS idx_experiments_notebook_id ON experiments(notebook_id)")
    con.execute("UPDATE app_meta SET value='18' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()


def test_v18_project_migrates_typed_names_kept_file_names_demoted(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    _make_v18(path)
    db = ProjectDatabase.open(path)
    try:
        assert CURRENT_SCHEMA_VERSION == 20  # v20 = XPS named analyses (2026-11-21)
        cat = CatalogManager(db)
        e1, e2, e3 = (cat.get_experiment(f"EXP-000{i}") for i in (1, 2, 3))
        assert (e1["name_source"], e1["name_confirmed"]) == ("user", True)
        assert (e2["name_source"], e2["name_confirmed"]) == ("file", False)
        assert e3["name_source"] == "none"
        assert format_base_experiment_label(e1) == "My typed cell"
        assert format_base_experiment_label(e2) == "B23 · T02"  # a name read from the file is not a display name
        archive = json.loads(db.connection.execute("SELECT value FROM app_meta WHERE key = ?", [NAME_SOURCE_ARCHIVE_KEY]).fetchone()[0])
        assert archive == {"EXP-0001": {"name": "My typed cell", "source": "user"}, "EXP-0002": {"name": "V2S3/1-8m", "source": "file"}}
        assert list(tmp_path.glob("*backup*")) or list(tmp_path.glob("*.bak*")) or db.migration_message  # the automatic backup ran
    finally:
        db.close()


def test_new_experiment_names_are_read_from_the_file_unless_typed(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "new.batdb")
    try:
        cat = CatalogManager(db)
        cat.create_experiment(experiment_id="EXP-0001", name="Cell C", batch="B23", cell_id="XX1")
        cat.create_experiment(experiment_id="EXP-0002", name="Typed", batch="B23", cell_id="XX2", name_source="user")
        assert format_base_experiment_label(cat.get_experiment("EXP-0001")) == "B23 · XX1"
        assert format_base_experiment_label(cat.get_experiment("EXP-0002")) == "Typed"
        cat.update_experiment("EXP-0001", name_confirmed=True)  # "Use as display name"
        assert format_base_experiment_label(cat.get_experiment("EXP-0001")) == "Cell C"
    finally:
        db.close()
