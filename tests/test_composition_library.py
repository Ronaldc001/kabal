"""Composition (schema v13): migration, experiments and scans, re-read, Library grouping / filter / action bar (Phase 11g)."""

from __future__ import annotations

from pathlib import Path

import duckdb
import panel as pn
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION
from kabal.storage.xrd import XrdStore
from kabal.ui import library_actions as la
from kabal.ui.catalog_sidebar import CatalogSidebar
from tests.test_xrd_compare import _scan

XRD_NAMES = [
    "2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V",
    "2026_10_13_RC_B21_V2S3-LI2S_1-1M_Dischargeat_-0p40V",
    "2026_10_13_RC_B21_V2S3Li2S_1-3M_Chargeat_1p6V",
]


@pytest.fixture()
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "comp.batdb")
    cat = CatalogManager(db)
    yield cat, XrdStore(cat)
    db.close()


def _member(cat: CatalogManager, exp_id: str, filename: str, n: int = 1) -> None:
    """Give an experiment a member dataset with a source file name (the rest of the dataset row is irrelevant here)."""
    ds = f"DS-{exp_id}-{n}"
    now = "2026-10-31T00:00:00+00:00"
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        [ds, filename, filename, now, now],
    )
    cat.con.execute(
        "INSERT INTO experiment_members (experiment_id, dataset_id, sequence_order) VALUES (?, ?, ?)", [exp_id, ds, n]
    )


def test_migration_v12_to_v13_adds_the_columns_and_keeps_the_data(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-1", name="old", batch="B21", cell_id="ZQ6")
    db.close()
    con = duckdb.connect(str(path))
    for (idx,) in con.execute("SELECT index_name FROM duckdb_indexes() WHERE table_name = 'experiments'").fetchall():
        con.execute(f"DROP INDEX {idx}")
    for col in ("composition", "composition_source", "composition_confirmed", "filename_c_rate"):
        con.execute(f"ALTER TABLE experiments DROP COLUMN {col}")
    con.execute("ALTER TABLE xrd_scans DROP COLUMN composition")
    con.execute("UPDATE app_meta SET value='12' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()
    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message
        assert CURRENT_SCHEMA_VERSION == 20  # v20 = XPS named analyses, v14 = formulation, v15 = rate settings (Phase 12e), v16 = figure templates (Phase 8d), v17 = XPS (Phase 14a), v18 = XPS samples, v19 = experiment name source
        assert len(list(tmp_path.glob("old.v12*.bak.batdb"))) == 1
        exp = CatalogManager(db).get_experiment("EXP-1")
        assert exp["batch"] == "B21" and exp["composition"] == "" and exp["composition_confirmed"] is False
        st = XrdStore(CatalogManager(db))
        scan = st.add_scan(_scan("s", 28.4, 1), composition="V2S3-Li2S_1-1M")
        assert scan.composition == "V2S3-Li2S_1-1M"
    finally:
        db.close()


def test_scan_composition_is_stored_edited_and_a_typed_one_is_manual(project) -> None:
    cat, st = project
    scan = st.add_scan(_scan(XRD_NAMES[0], 28.4, 1), composition="V2S3Li2S_1-1M")
    assert scan.composition == "V2S3Li2S_1-1M"
    scan = st.update_scan(scan.scan_id, composition="  V2S3   Li2S  ")
    assert scan.composition == "V2S3 Li2S"
    assert st.update_scan(scan.scan_id, composition="").composition is None
    assert cat.composition_names() == []


def test_reread_fills_composition_state_and_cycle_of_existing_scans_amber_and_never_touches_confirmed_values(project) -> None:
    _cat, st = project
    a = st.add_scan(_scan(XRD_NAMES[0], 28.4, 1))
    b = st.add_scan(_scan(XRD_NAMES[1], 28.5, 2))
    c = st.add_scan(_scan(XRD_NAMES[2] + "_C2", 28.6, 3))
    keep = st.add_scan(_scan(XRD_NAMES[2], 28.7, 4), composition="Mine")
    for s in (a, b, c, keep):  # the file name is the scan's name here; store it as the source file name too
        st._con.execute("UPDATE xrd_scans SET source_filename = name WHERE scan_id = ?", [s.scan_id])
    changes = st.filename_changes([a.scan_id, b.scan_id, c.scan_id, keep.scan_id])
    by = {(ch.scan_id, ch.field): ch for ch in changes}
    assert by[(a.scan_id, "composition")].proposed == "1-1M V2S3-Li2S"
    assert by[(b.scan_id, "composition")].proposed == "1-1M V2S3-Li2S"  # the spelling of the first scan is reused
    assert by[(c.scan_id, "composition")].proposed == "1-3M V2S3-Li2S"
    assert by[(a.scan_id, "state")].proposed == "discharged" and by[(c.scan_id, "state")].proposed == "charged"
    assert by[(c.scan_id, "cycle")].proposed == 2 and (a.scan_id, "cycle") not in by
    assert by[(keep.scan_id, "composition")].locked  # typed by the user: unticked in the UI, never applied by default
    st.apply_filename_changes([ch for ch in changes if not ch.locked])
    a2 = st.require_scan(a.scan_id)
    assert a2.composition == "1-1M V2S3-Li2S" and a2.meta["state"] == "discharged"
    assert {"composition", "state", "potential"} <= set(a2.unconfirmed_tokens)  # amber until confirmed
    assert st.require_scan(keep.scan_id).composition == "Mine"
    assert st.require_scan(c.scan_id).cycle == 2 and st.require_scan(a.scan_id).cycle == 1
    st.confirm_filename_tokens(a.scan_id)
    assert st.require_scan(a.scan_id).unconfirmed_tokens == {}
    assert [ch.field for ch in st.filename_changes([a.scan_id])] == []  # nothing left to change


def test_reread_fills_the_composition_of_existing_experiments_from_their_files(project) -> None:
    cat, _st = project
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B22", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-2", name="b", batch="B22", cell_id="ZQ7")
    cat.create_experiment(experiment_id="EXP-3", name="c", batch="B22", cell_id="ZQ8", composition="Typed", composition_confirmed=True)
    _member(cat, "EXP-1", "1-3M_V2S3-Li2S_0p05C.mpr")
    _member(cat, "EXP-2", "V2S3-LI2S-1-8M_Cyc_0p05C.mpr")
    _member(cat, "EXP-3", "1-3M_V2S3-Li2S_0p05C.mpr")
    assert cat.reread_experiment_name_tokens(["EXP-1", "EXP-2", "EXP-3"]) == 2
    e1, e2, e3 = (cat.get_experiment(i) for i in ("EXP-1", "EXP-2", "EXP-3"))
    assert (e1["composition"], e1["composition_source"], e1["composition_confirmed"], e1["filename_c_rate"]) == (
        "1-3M V2S3-Li2S", "filename", False, 0.05
    )
    assert e2["composition"] == "1-8M V2S3-Li2S" and e3["composition"] == "Typed"
    assert cat.reread_experiment_name_tokens(["EXP-1"]) == 0  # nothing new


def test_the_library_groups_by_composition_ignoring_case_and_separators_and_filters_by_it(project) -> None:
    cat, st = project
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B21", cell_id="ZQ6", composition="V2S3Li2S_1-1M")
    cat.create_experiment(experiment_id="EXP-2", name="b", batch="B21", cell_id="ZQ7", composition="V2S3-LI2S_1-1M")
    cat.create_experiment(experiment_id="EXP-3", name="c", batch="B21", cell_id="ZQ8", composition="V2S3-Li2S_1-3M")
    cat.create_experiment(experiment_id="EXP-4", name="d", batch="B21", cell_id="ZQ9")
    st.add_scan(_scan("x1", 28.4, 1), composition="v2s3 li2s 1-1m")
    sb = CatalogSidebar(catalog=cat)
    sb.group_by_select.value = "Composition"

    def headers() -> list[str]:
        out = []
        for sec in sb.tree_container:
            btn = next((b for b in sec[0].select(pn.widgets.Button) if b.name), sec[0]) if hasattr(sec, "__getitem__") else sec
            out.append(str(getattr(btn, "name", "")))
        return out

    heads = headers()
    assert len(heads) == 3 and [h for h in heads if "No composition" in h] == [heads[-1]]
    one_one = next(h for h in heads if "1-1M" in h)
    assert "Composition: V2S3-LI2S_1-1M" in one_one and "(3)" in one_one  # two experiments + the scan, one group
    assert "1-3M" in heads[1] and "(1)" in heads[1]  # alphabetical order
    # the filter: one option per composition (spelling-insensitive); picking one keeps only its experiments and scans
    assert list(sb.composition_select.options) == ["V2S3-LI2S_1-1M", "V2S3-Li2S_1-3M"]  # the first spelling in string order represents each key
    sb.composition_select.value = ["V2S3-LI2S_1-1M"]
    assert sb.composition_filter == ["V2S3-LI2S_1-1M"]
    sb.group_by_select.value = "None"
    rows = [r for r in sb.tree_container]
    assert len(rows) == 3  # EXP-1, EXP-2 and the scan
    sb.composition_select.value = []
    assert len([r for r in sb.tree_container]) == 5


def test_the_action_bar_assigns_a_composition_reusing_an_existing_spelling_and_rereads_names(project) -> None:
    cat, st = project
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B21", cell_id="ZQ6", composition="V2S3Li2S_1-1M", composition_confirmed=True)
    cat.create_experiment(experiment_id="EXP-2", name="b", batch="B21", cell_id="ZQ7")
    free = st.add_scan(_scan(XRD_NAMES[0], 28.4, 1))
    st._con.execute("UPDATE xrd_scans SET source_filename = name WHERE scan_id = ?", [free.scan_id])
    assert la.apply_composition(cat, ["EXP-2"], [free.scan_id], "v2s3-li2s_1-1M") == 2
    assert cat.get_experiment("EXP-2")["composition"] == "V2S3Li2S_1-1M"  # the existing spelling
    assert cat.get_experiment("EXP-2")["composition_confirmed"] is True
    assert st.require_scan(free.scan_id).composition == "V2S3Li2S_1-1M"
    la.apply_composition(cat, ["EXP-2"], [], "")  # blank clears
    assert cat.get_experiment("EXP-2")["composition"] == ""
    st.update_scan(free.scan_id, composition="")
    assert la.apply_reread(cat, [], [free.scan_id]) >= 1
    assert st.require_scan(free.scan_id).composition == "V2S3Li2S_1-1M"
    assert "Assign composition…" in la.MENU_KEYS and "Re-read file names" in la.MENU_KEYS


def test_importing_a_real_cycling_file_stores_the_composition_from_its_name(tmp_path: Path) -> None:
    """The import pipeline (not only Re-read) reads the composition: a real file of tests/data with ``..._B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_...``."""
    from kabal.storage.service import ImportService

    real = Path("tests/data/2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr")
    db = ProjectDatabase.create_new(tmp_path / "imp.batdb")
    try:
        cat = CatalogManager(db)
        ImportService(db, cat).import_files([real])
        exps = cat.search_experiments()
        assert len(exps) == 1
        e = exps[0]
        assert e["composition"] == "1-1M V2S3-Li2S"
        assert (e["composition_source"], bool(e["composition_confirmed"]), e["filename_c_rate"]) == ("filename", False, 0.05)
        assert e["batch"] == "B24" and e["cell_id"] == "XCL08"
        assert cat.composition_names() == ["1-1M V2S3-Li2S"]
    finally:
        db.close()


def test_the_project_dictionary_is_stored_edited_and_learns_from_a_confirmed_composition(project) -> None:
    from kabal.core.filename_tokens import DEFAULT_TERMS, parse_composition, set_known_terms

    cat, st = project
    try:
        assert cat.composition_terms() == list(DEFAULT_TERMS)  # a new project starts with the defaults
        assert parse_composition("2026_09_01_B22_LNMO_0p1C") is None
        cat.create_experiment(experiment_id="EXP-1", name="a", batch="B22", cell_id="ZQ6")
        cat.update_experiment("EXP-1", composition="1-1M LNMO-Li2S", composition_confirmed=True, composition_source="user")
        assert "LNMO" in cat.composition_terms()  # learned from the confirmed composition
        assert parse_composition("2026_09_01_B22_LNMO_0p1C") == "LNMO"
        scan = st.add_scan(_scan("s", 28.4, 1))
        st.update_scan(scan.scan_id, composition="SiC-graphite")  # typed by the user on a scan
        assert "SiC" in cat.composition_terms() or "graphite" in cat.composition_terms()
        stored = cat.set_composition_terms(["LFP", "lfp", " NMC ", ""])  # edited by the user: duplicates (case) dropped
        assert stored == ["LFP", "NMC"] and parse_composition("2026_09_01_B22_LNMO_0p1C") is None
        again = CatalogManager(cat._db)  # reopening the project loads its dictionary
        assert again.composition_terms() == ["LFP", "NMC"]
    finally:
        set_known_terms(DEFAULT_TERMS)
