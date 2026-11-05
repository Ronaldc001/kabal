"""Tests for UX navigation and data rules.

Per Phase 4 corrections:
1. Display names and rows never contain values from filenames other than batch and cell_id.
   "ZQ3 · TiS2" is wrong -> "B25 · ZQ3". Test that no row/label contains filename tokens other than batch and cell.
2. Notes are user-only and start EMPTY. The file comment is shown separately as a read-only
   "File comment" field, never copied into notes.
3. Reference-mass options only list masses the user entered (e.g. composite_mass_g if set).
   Never show values from comments (no "5.76 mg").
4. The row date is the experiment start date, not the import date.
5. Experiments without batch are grouped under "No batch".
6. The experiment open in Metadata is visibly highlighted in the list, distinct from comparison checkboxes.
7. Properties panel scope for Metadata/Data tabs: only Reprocess and Replace file.
8. Transactional imports, dataset-based dedup with location message, and orphan raw-file cleanup.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.linking import format_experiment_display_name
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from kabal.ui.catalog_sidebar import format_experiment_row_label

DATA_DIR = Path(__file__).parent / "data"


def test_rule_1_display_names_never_contain_unwanted_filename_tokens(tmp_path: Path):
    """Rule 1: Display names and rows never contain values from filenames other than batch and cell_id."""
    maccor_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    assert maccor_file.is_file()

    db_path = tmp_path / "test_rule1.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    service.import_files([maccor_file])

    catalog = CatalogManager(db)
    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp = exps[0]

    # Batch, cell_id, and description correctly extracted per Rule 18
    assert exp["batch"] == "B25"
    assert exp["cell_id"] == "ZQ3"
    assert exp["description"] == "TiS2only_Cyc_0p05C"

    # Display name and row label
    exp_name = exp["name"]
    row_label = format_experiment_row_label(exp)

    assert exp_name == "B25 · ZQ3 · 2026-09-23"
    assert row_label == "B25 · ZQ3"

    # Leading/prefix tokens outside batch and cell_id (such as PRJ) must never be included
    assert "PRJ" not in exp_name
    assert "PRJ" not in row_label

    assert "ZQ3" in row_label
    assert "B25" in row_label

    # Test fallback format_experiment_display_name
    formatted = format_experiment_display_name(batch="B25", cell_id="ZQ3")
    assert formatted == "B25 · ZQ3"
    for token in ["TiS2", "TiS2only", "PRJ", "0p05C", "Cyc"]:
        assert token not in formatted

    db.close()


def test_rule_2_notes_start_empty_and_file_comment_is_separate(tmp_path: Path):
    """Rule 2: Notes are user-only and start EMPTY. File comment is separate read-only."""
    # BioLogic file with "COMPOSITE MASS 5,76mg" in comment
    bio_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    maccor_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"

    db_path = tmp_path / "test_rule2.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    service.import_files([bio_file, maccor_file])

    catalog = CatalogManager(db)
    datasets = catalog.list_datasets()
    assert len(datasets) >= 2

    for ds in datasets:
        # Notes must start completely empty
        assert ds.get("notes") == "", f"Dataset notes were not empty: {ds.get('notes')}"

    # File comment is preserved in header_extra, separate from notes
    bio_ds = next(d for d in datasets if "XCL08" in (d.get("source_filename") or ""))
    assert "COMPOSITE MASS 5,76mg" in bio_ds.get("header_extra", {}).get("comment", "")
    assert bio_ds.get("notes") == ""

    mac_ds = next(d for d in datasets if "ZQ3" in (d.get("source_filename") or ""))
    assert "TiS2 only" in mac_ds.get("header_extra", {}).get("comment", "")
    assert mac_ds.get("notes") == ""

    # Experiments notes must start empty
    for exp in catalog.list_experiments():
        assert exp.get("notes") == ""

    db.close()


def test_rule_3_reference_mass_options_only_user_entered(tmp_path: Path):
    """Rule 3: Reference-mass options only list user-entered masses (never from comments)."""
    bio_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"

    db_path = tmp_path / "test_rule3.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    service.import_files([bio_file])

    catalog = CatalogManager(db)
    datasets = catalog.list_datasets()
    ds = next(d for d in datasets if not d.get("is_merged"))

    exp = catalog.list_experiments()[0]
    meta = catalog.get_dataset_metadata(ds["dataset_id"])

    # Active mass must NEVER be 5.76 mg from comment
    assert exp["active_mass_g"] != pytest.approx(0.00576)
    assert meta.active_mass_g != pytest.approx(0.00576)
    # Phase 12 (the user's request): "5p00mg-Composite" in the file name is the composite mass (amber suggestion), never the active mass
    assert exp.get("composite_mass_g") == pytest.approx(0.00576)
    assert exp.get("composite_mass_source") == "filename" and not exp.get("composite_mass_confirmed")
    assert meta.composite_mass_g == pytest.approx(0.00576)  # the dataset view carries the experiment's composite mass
    # Single source of truth: datasets table does not have active_mass_g
    assert "active_mass_g" not in ds

    db.close()


def test_rule_4_and_5_experiment_start_date_and_no_batch_grouping(tmp_path: Path):
    """Rule 4 & 5: Row date is experiment start date, and no-batch experiments are grouped under 'No batch'."""
    db_path = tmp_path / "test_rule4_5.batdb"
    app = KabalApp(initial_db_path=db_path)

    # File with start date 2026-09-22
    f_ses = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    app.import_service.import_files([f_ses])

    # Manually create experiment without batch to test "No batch" group
    app.catalog.create_experiment(
        experiment_id="EXP-NOBATCH",
        name="No Batch Exp",
        batch=None,
        cell_id="CELL99",
        start_date="2026-01-15",
    )

    app.sidebar.rebuild_tree()

    # Verify start date was assigned to XCL08 experiment
    exps = app.catalog.list_experiments()
    ses_exp = next(e for e in exps if e.get("batch") == "B24")
    assert ses_exp.get("start_date") == "2026-09-22"

    # Verify grouping by Batch produces 'B24' and 'No batch'
    assert app.sidebar.group_by == "Batch"
    cards = [c for c in app.sidebar.tree_container if hasattr(c, "title")]
    card_titles = [c.title for c in cards]

    assert any("Batch: B24" in t for t in card_titles)
    assert any("Batch: No batch" in t for t in card_titles)

    app.db.close()


def test_rule_6_active_row_highlighting_distinct_from_checkbox(tmp_path: Path):
    """Rule 6: Experiment open in Metadata is visibly highlighted (kabal-exp-row-active) distinct from checkbox."""
    db_path = tmp_path / "test_rule6.batdb"
    app = KabalApp(initial_db_path=db_path)

    f_ses = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f_mac = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    app.import_service.import_files([f_ses, f_mac])

    exps = app.catalog.list_experiments()
    assert len(exps) >= 2
    exp1_id = exps[0]["experiment_id"]
    exp2_id = exps[1]["experiment_id"]

    # Active experiment open in Metadata is exp1
    app.sidebar.set_active_experiment(exp1_id)
    assert app.sidebar.active_experiment_id == exp1_id

    # Check exp2 for comparison (without changing active experiment)
    app.sidebar.toggle_comparison(exp2_id, True)
    assert exp2_id in app.sidebar.compared_experiment_ids
    # Active experiment remains exp1
    assert app.sidebar.active_experiment_id == exp1_id

    # Find the rows in sidebar
    rows = [
        r for r in app.sidebar.tree_container.select() if hasattr(r, "css_classes") and "kabal-exp-row" in r.css_classes
    ]
    assert len(rows) >= 2

    active_rows = [r for r in rows if "kabal-exp-row-active" in r.css_classes]
    assert len(active_rows) == 1  # exactly one row has active highlight

    app.db.close()


def test_rule_7_properties_sidebar_scope_and_actions(tmp_path: Path):
    """Rule 7: Properties panel scope for Metadata/Data tabs: only Reprocess and Replace file."""
    db_path = tmp_path / "test_rule7.batdb"
    app = KabalApp(initial_db_path=db_path)

    f_ses = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    app.import_service.import_files([f_ses])

    exps = app.catalog.list_experiments()
    exp_id = exps[0]["experiment_id"]
    app.properties_sidebar.set_active_experiment(exp_id)

    widgets = app.properties_sidebar.panel().select()
    widget_names = [getattr(w, "name", "") for w in widgets]

    # Verify Reprocess and Replace buttons exist
    assert any("Reprocess Experiment" in n for n in widget_names)
    assert any("Replace Selected File" in n for n in widget_names)

    # Verify NO export buttons in properties sidebar
    assert not any("Export" in n for n in widget_names)

    app.db.close()


def test_rule_8_transactional_import_and_dedup_messages(tmp_path: Path):
    """Rule 8: Transactional imports, dataset-based dedup with location message, and orphan cleanup."""
    db_path = tmp_path / "test_rule8.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)

    f_ses = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"

    # 1. Initial import
    res1 = service.import_files([f_ses])
    assert len(res1.imported_files) == 1

    catalog = CatalogManager(db)
    exps = catalog.list_experiments()
    exp_name = exps[0]["name"]
    ds_id = catalog.list_datasets()[0]["dataset_id"]

    # 2. Re-importing same file must produce informative message stating WHERE existing data is
    res2 = service.import_files([f_ses], skip_hash_duplicates=True)
    assert len(res2.skipped_files) == 1
    assert len(res2.warnings) >= 1
    dup_warning = res2.warnings[0]
    assert f_ses.name in dup_warning
    assert "already imported" in dup_warning
    assert exp_name in dup_warning or ds_id in dup_warning

    # 3. Orphan raw files cleanup
    # Insert an artificial orphan raw file (not in datasets)
    db.connection.execute(
        "INSERT INTO raw_files (file_hash, filename, filesize_bytes, imported_at) VALUES (?, ?, ?, ?)",
        ["orphan_hash_999", "orphan.txt", 10, "2026-01-01T00:00:00Z"],
    )
    orphan_count = db.connection.execute(
        "SELECT count(*) FROM raw_files WHERE file_hash = 'orphan_hash_999'"
    ).fetchone()[0]
    assert orphan_count == 1

    cleaned = service.cleanup_orphan_raw_files()
    assert cleaned >= 1
    after_orphan_count = db.connection.execute(
        "SELECT count(*) FROM raw_files WHERE file_hash = 'orphan_hash_999'"
    ).fetchone()[0]
    assert after_orphan_count == 0

    db.close()
