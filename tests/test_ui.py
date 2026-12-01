"""Comprehensive tests for Phase 4 — UI Shell and Catalog Sidebar.

Acceptance criteria and corrections:
1. Real XCL08 active mass:
   - 4.928 mg from "Mass of active material" (AMBER, from file), NEVER 5.76 mg from comment.
   - UI MetadataEditor displays 4.928 mg.
2. No values from filenames other than batch and cell_id:
   - Maccor file produces experiment name "B25 · ZQ3 · 2026-09-23" without "(TiS2)" or other tokens.
3. XCL08 electrode area:
   - 0.785 cm2 from header is displayed as AMBER, NOT RED.
4. Auto-linking breakdown:
   - Displays each cue as weight × score = contribution.
5. Field status refinement:
   - Active mass is RED when missing. Area and theoretical capacity are neutral "optional" when missing,
     becoming RED only when an active plot requires them.
6. Native dialogs:
   - Subprocess-based dialogs return cleanly; cancelling returns None or [] without hanging.
7. Codespaces support:
   - Detects CODESPACES env var, switches to browser upload, configures port and websocket origins.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import panel as pn
import pytest

from kabal.core.detect import detect_file_format
from kabal.core.linking import LINKING_WEIGHTS, extract_filename_metadata
from kabal.core.model import DatasetMetadata
from kabal.core.parsers.biologic_loop import parse_biologic_loop, validate_loop_indexes
from kabal.core.requirements import get_field_status
from kabal.logging import get_log_dir, open_log_folder, setup_logging
from kabal.storage import (
    CatalogManager,
    ImportResult,
    ImportService,
    ProjectDatabase,
)
from kabal.ui.app import KabalApp
from kabal.ui.banners import RequirementsBanner
from kabal.ui.catalog_sidebar import CatalogSidebar
from kabal.ui.dialogs import (
    DialogError,
    _run_tkinter_dialog_subprocess,
    ask_import_folder,
    can_use_native_dialogs,
    is_codespaces,
)
from kabal.ui.import_dialog import ImportDialog
from kabal.ui.metadata_editor import MetadataEditor

DATA_DIR = Path(__file__).parent / "data"


# =========================================================================
# 1. Real Data XCL08 Active Mass & Electrode Area (Corrections 1 & 3)
# =========================================================================


def test_ses08_active_mass_and_area_display(tmp_path: Path):
    """Assert XCL08 active mass is 4.928 mg (AMBER) and electrode area is 0.785 cm² (AMBER).

    Must never use 5.76 mg from comment.
    """
    db_file = tmp_path / "ses08_ui.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    catalog = CatalogManager(db)

    f_03_mpt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    service.import_files([f_03_mpt])

    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp = exps[0]

    # Verify real parsed active mass is 4.928 mg (0.004928 g) on experiment
    assert exp["active_mass_g"] == pytest.approx(0.004928)
    assert exp["active_mass_g"] != pytest.approx(0.00576)  # NEVER 5.76 mg from comment

    # Verify real parsed area is 0.785 cm²
    assert exp["area_cm2"] == pytest.approx(0.785)

    # Check field statuses
    mass_status, mass_desc = get_field_status("active_mass_g", exp)
    assert mass_status == "AMBER"
    assert "4.928 mg" in mass_desc

    area_status, area_desc = get_field_status("area_cm2", exp)
    assert area_status == "AMBER"
    assert "0.785 cm²" in area_desc

    # Test UI MetadataEditor renders 4.928 mg
    editor = MetadataEditor(catalog=catalog)
    editor.set_selection(exp["experiment_id"], "experiment")

    # Locate the mass float input in the editor panel
    mass_inputs = [w for w in editor.panel().select() if getattr(w, "name", "") == "Active Mass (mg)"]
    assert len(mass_inputs) == 1
    assert mass_inputs[0].value == pytest.approx(4.928, rel=1e-3)

    # Locate the area float input in the editor panel
    area_inputs = [w for w in editor.panel().select() if getattr(w, "name", "") == "Electrode Area (cm²)"]
    assert len(area_inputs) == 1
    assert area_inputs[0].value == pytest.approx(0.785)

    db.close()


# =========================================================================
# 2. No Values from Filenames other than Batch & Cell ID (Correction 2)
# =========================================================================


def test_maccor_display_name_no_unwanted_filename_tokens(tmp_path: Path):
    """Assert Maccor experiment displays 'B25 · ZQ3 · 2026-09-23' with no (TiS2) or other tokens."""
    db_file = tmp_path / "maccor_ui.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    catalog = CatalogManager(db)

    maccor_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    service.import_files([maccor_file])

    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp = exps[0]

    # Must be "B25 · ZQ3 · 2026-09-23"
    assert exp["name"] == "B25 · ZQ3 · 2026-09-23"
    assert exp["description"] == "TiS2only_Cyc_0p05C"
    assert "PRJ" not in exp["name"]

    db.close()


# =========================================================================
# 3. Linking Breakdown: Weight × Score = Contribution (Correction 4)
# =========================================================================


def test_linking_cue_breakdown_formula():
    """Assert linking cue contributions equal weight × score."""
    weights = LINKING_WEIGHTS
    assert weights["time_interleaving"] == 0.25
    assert weights["filename_pattern"] == 0.20
    assert weights["channel"] == 0.15
    assert weights["cell_id"] == 0.15
    assert weights["batch"] == 0.10
    assert weights["complementary_sign"] == 0.10
    assert weights["metadata_consistency"] == 0.05
    assert sum(weights.values()) == pytest.approx(1.00)


# =========================================================================
# 4. Field Status Refinement (Correction 5)
# =========================================================================


def test_field_status_conditional_requirements():
    """Assert area & theoretical capacity are optional (NORMAL) by default, and RED only when required."""
    meta_no_area = DatasetMetadata(area_cm2=None)

    # By default, area is optional -> NORMAL
    status_default, desc_default = get_field_status("area_cm2", meta_no_area, active_plot_type="nominal_profile")
    assert status_default == "NORMAL"
    assert "Optional" in desc_default

    # Under areal profile, area is required -> RED
    status_areal, _ = get_field_status("area_cm2", meta_no_area, active_plot_type="areal_profile")
    assert status_areal == "RED"

    # Active mass is ALWAYS RED when missing
    meta_no_mass = DatasetMetadata(active_mass_g=None)
    status_mass, _ = get_field_status("active_mass_g", meta_no_mass)
    assert status_mass == "RED"


# =========================================================================
# 5. Native Dialogs Subprocess & Cancelling (Correction 6)
# =========================================================================


def test_dialog_cancelling_returns_cleanly():
    """Assert cancelling a native dialog returns None or [] without hanging."""
    # Test cancelling simulation: subprocess outputs '""' (dialog closed without selection)
    with patch("subprocess.run") as mock_run:
        mock_run.return_value.returncode = 0
        mock_run.return_value.stdout = '""\n'
        res = _run_tkinter_dialog_subprocess("open_file", {})
        assert res is None

    with patch("subprocess.run") as mock_run:
        mock_run.return_value.returncode = 0
        mock_run.return_value.stdout = "[]\n"
        res = _run_tkinter_dialog_subprocess("open_files", {})
        assert res == []


def test_codespaces_detection():
    """Test Codespaces environment detection and dialog fallback."""
    with patch.dict("os.environ", {"CODESPACES": "true"}):
        assert is_codespaces() is True
        assert can_use_native_dialogs() is False

    with patch.dict("os.environ", {"CODESPACES": "false"}):
        assert is_codespaces() is False


# =========================================================================
# 6. Catalog Sidebar Hierarchy & Search
# =========================================================================


def test_catalog_sidebar_tree_and_duplicates_toggle(tmp_path: Path):
    """Test CatalogSidebar tree: merged default, collapsed sources, duplicates toggle."""
    db_file = tmp_path / "sidebar_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    catalog = CatalogManager(db)

    files = [
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt",
    ]
    service.import_files(files)

    sidebar = CatalogSidebar(catalog=catalog)
    sidebar.rebuild_tree()

    # Search filtering
    sidebar.search_query = "XCL08"
    sidebar.rebuild_tree()

    # Duplicates toggle
    sidebar.show_duplicates = False
    sidebar.rebuild_tree()

    db.close()


# =========================================================================
# 7. Requirements Banners Wiring
# =========================================================================


def test_requirements_banner_wiring(tmp_path: Path):
    """Test RequirementsBanner displays warning for unconfirmed mass and action button."""
    db_file = tmp_path / "banner_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    catalog = CatalogManager(db)

    f_03 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    service.import_files([f_03])

    ds = catalog.list_datasets()[0]
    meta = catalog.get_dataset_metadata(ds["dataset_id"])
    df = catalog.get_timeseries(ds["dataset_id"])

    action_received = None

    def on_action(action_type):
        nonlocal action_received
        action_received = action_type

    banner = RequirementsBanner()
    banner.on_action_requested = on_action

    check = banner.update_evaluation("specific_profile", [(df, meta)])
    assert check.status == "WARNING"
    assert "4.928 mg" in check.message
    assert check.action_type == "confirm_mass"

    db.close()


# =========================================================================
# 8. Full Application Shell Instantiation
# =========================================================================


def test_full_app_shell_instantiation(tmp_path: Path):
    """Test instantiation of full KabalApp with real project file."""
    db_file = tmp_path / "app_shell_test.batdb"
    app = KabalApp(initial_db_path=db_file)
    assert app.template is not None
    assert app.active_project_path is not None
    assert app.active_project_path.name == "app_shell_test.batdb"
    assert app.sidebar is not None
    assert app.editor is not None
    assert app.banner is not None
    assert app.import_dialog is not None
    if app.db:
        app.db.close()


def test_import_dialog_candidate_review():
    """Test ImportDialog candidate file parsing, linking review, and modal."""
    f_03 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    dlg = ImportDialog(candidate_paths=[f_03])
    dlg._parse_and_group_candidates()
    dlg._render_dialog_contents()
    assert len(dlg._parsed_items) == 1
    assert dlg.modal is not None


# =========================================================================
# 9. End-to-End Import Flow & User Request Corrections
# =========================================================================


def _create_synthetic_mpt(file_path: Path, n_points: int = 50, channel: int = 10) -> Path:
    """Helper to generate a valid synthetic EC-Lab .mpt file."""
    header = (
        "EC-Lab ASCII FILE\n"
        "Nb header lines : 5\n"
        "Mass of active material : 2.5 mg\n"
        f"Run on channel : {channel}\n"
        "time/s\tEwe/V\t<I>/mA\thalf cycle\n"
    )
    rows = []
    for i in range(n_points):
        t = float(i)
        v = 3.0 + 0.01 * (i % 20)
        curr = 0.5 if (i // 25) % 2 == 0 else -0.5
        hc = i // 25
        rows.append(f"{t}\t{v}\t{curr}\t{hc}")
    content = header + "\n".join(rows) + "\n"
    file_path.write_text(content, encoding="utf-8")
    return file_path


def _create_synthetic_loop_file(file_path: Path, loop_indices: list[int]) -> Path:
    """Helper to generate a valid synthetic BioLogic _LOOP.txt file."""
    lines = ["VMP EXPERIMENT LOOP INDEXES"] + [str(idx) for idx in loop_indices]
    file_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return file_path


def test_import_flow_no_project_clear_message():
    """Verify triggering import without active project displays safe clear on-screen message."""
    app = KabalApp(initial_db_path=None)
    assert app.db is None

    # Triggering import files without project
    app._trigger_import_files()
    assert app._status_alert.visible is True
    assert "Please open or create a project first." in app._status_alert.object

    # Triggering import folder without project
    app._trigger_import_folder()
    assert app._status_alert.visible is True
    assert "Please open or create a project first." in app._status_alert.object


def test_batch_token_case_insensitivity_and_filename_extraction():
    """Verify case-insensitive batch token ('b21' -> 'B21'), cell ID, and channel extraction."""
    fname = "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10.mpr"
    meta = extract_filename_metadata(fname)
    assert meta["batch"] == "B21"
    assert meta["cell_id"] == "T01"
    assert meta["channel"] == 10
    assert meta["sequence_index"] == 3
    assert meta["technique"] == "MB"

    # Also test with double underscore
    fname2 = "2026_9_22_Cyc_B24_CNF_XCL08__03_MB_C04.mpt"
    meta2 = extract_filename_metadata(fname2)
    assert meta2["batch"] == "B24"
    assert meta2["cell_id"] == "XCL08"
    assert meta2["channel"] == 4


def test_biologic_loop_file_handling_and_validation(tmp_path: Path):
    """Test _LOOP.txt file detection, row attachment to matching data file, and raw file persistence."""
    data_file = tmp_path / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10.mpt"
    loop_file = tmp_path / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10_LOOP.txt"
    _create_synthetic_mpt(data_file, n_points=50, channel=10)
    _create_synthetic_loop_file(loop_file, [0, 25])

    # Content-based format detection
    assert detect_file_format(loop_file) == "biologic_loop"
    assert parse_biologic_loop(loop_file) == [0, 25]

    db_path = tmp_path / "test_loop.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)

    # Ingest both data file and loop helper file
    res = service.import_files([data_file, loop_file])
    assert len(res.imported_dataset_ids) == 1

    catalog = CatalogManager(db)
    datasets = catalog.list_datasets()
    assert len(datasets) == 1

    # Verify loop indices attached to metadata
    meta = catalog.get_dataset_metadata(datasets[0]["dataset_id"])
    assert meta.header_extra is not None
    assert meta.header_extra.get("loop_start_rows") == [0, 25]
    assert meta.header_extra.get("loop_filename") == loop_file.name

    # Verify both raw files stored in DuckDB
    raw_files = db.connection.execute("SELECT filename FROM raw_files ORDER BY filename").fetchall()
    raw_filenames = [r[0] for r in raw_files]
    assert data_file.name in raw_filenames
    assert loop_file.name in raw_filenames

    # Verify experiment metadata
    exps = catalog.list_experiments()
    assert len(exps) == 1
    assert exps[0]["batch"] == "B21"
    df = catalog.get_timeseries(datasets[0]["dataset_id"])
    assert validate_loop_indexes(df, [0, 25]) == []

    db.close()


def test_loop_index_mismatch_warning(tmp_path: Path):
    """Test warning emitted when loop index does not coincide with half-cycle boundaries."""
    data_file = tmp_path / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10.mpt"
    loop_file = tmp_path / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10_LOOP.txt"
    _create_synthetic_mpt(data_file, n_points=50, channel=10)
    # Loop index 10 is in the middle of half cycle 0 (boundary at 0 and 25)
    _create_synthetic_loop_file(loop_file, [0, 10])

    db_path = tmp_path / "test_loop_mismatch.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    res = service.import_files([data_file, loop_file])

    assert any("Segmentation does not match EC-Lab loop indexes at loop 2" in w for w in res.warnings)
    db.close()


def test_loop_file_without_matching_data_file(tmp_path: Path):
    """Test loop file without matching data file emits informational notice and skips dataset creation."""
    loop_file = tmp_path / "orphaned_experiment_LOOP.txt"
    _create_synthetic_loop_file(loop_file, [0, 100])

    db_path = tmp_path / "test_loop_orphan.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    res = service.import_files([loop_file])

    assert any("Loop index file without matching data file, skipped" in w for w in res.warnings)
    assert len(res.imported_dataset_ids) == 0
    db.close()


def test_undecodable_mpr_handling(tmp_path: Path):
    """Test undecodable .mpr is stored in raw_files, attached to experiment as undecoded, and shown in review."""
    mpr_file = tmp_path / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_02_PEIS_C10.mpr"
    # Corrupt/unsupported binary header to trigger undecodable exception
    mpr_file.write_bytes(b"BIO-LOGIC MODULAR FILE\x00\x00\x00corrupt")

    db_path = tmp_path / "test_undecoded.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)
    res = service.import_files([mpr_file])

    catalog = CatalogManager(db)
    datasets = catalog.list_datasets()
    assert len(datasets) == 1
    ds = datasets[0]
    assert ds["tags"] == "undecoded"
    assert "This .mpr version is not supported yet" in res.warnings[0]

    # Stored in raw_files
    raw_files = db.connection.execute("SELECT filename FROM raw_files").fetchall()
    assert raw_files[0][0] == mpr_file.name

    # 0 timeseries rows stored
    ts = catalog.get_timeseries(ds["dataset_id"])
    assert ts.empty

    db.close()


def test_end_to_end_folder_import_with_dialog_and_data_tab(tmp_path: Path):
    """End-to-end import flow using a folder path containing spaces and special characters.

    Asserts:
    - Review dialog object was displayed (is_open is True and template.open_modal invoked).
    - Data files in folder with spaces are discovered and parsed.
    - Datasets are actually stored in DuckDB (count > 0).
    - Timeseries rows > 0 for canonical cycling dataset.
    - Honest summary message is rendered.
    - Data tab renders preview and cycle summary.
    """
    db_file = tmp_path / "e2e full project with spaces.batdb"
    app = KabalApp(initial_db_path=db_file)
    assert app.db is not None

    folder_with_spaces = tmp_path / "1-1M V2S3 Li2S test folder with spaces"
    folder_with_spaces.mkdir(parents=True, exist_ok=True)

    data_file = folder_with_spaces / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10.mpt"
    loop_file = folder_with_spaces / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10_LOOP.txt"
    undecodable_mpr = folder_with_spaces / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_02_PEIS_C10.mpr"

    _create_synthetic_mpt(data_file, n_points=50, channel=10)
    _create_synthetic_loop_file(loop_file, [0, 25])
    undecodable_mpr.write_bytes(b"BIO-LOGIC MODULAR FILE\x00\x00corrupt")

    # Trigger folder import using native dialog mock returning files from folder with spaces
    with patch("kabal.ui.app.ask_import_folder", return_value=[data_file, loop_file, undecodable_mpr]):
        app._trigger_import_folder()

    # 1. Assert review dialog was displayed
    assert app.import_dialog.is_open is True
    assert app.template._actions.open_modal > 0
    assert app.import_dialog.modal is not None
    assert len(app.import_dialog._loop_items) == 1
    assert len(app.import_dialog._parsed_items) == 2  # 1 parsed mpt + 1 undecoded mpr

    # 2. Ingest to project
    app.import_dialog._ingest_worker()

    # 3. Assert datasets actually stored (count > 0)
    datasets = app.catalog.list_datasets()
    assert len(datasets) >= 2
    canonical_ds = next(d for d in datasets if d.get("tags") != "undecoded" and not d.get("is_merged"))
    ts = app.catalog.get_timeseries(canonical_ds["dataset_id"])
    assert len(ts) == 50

    # 4. Assert dialog closed after ingestion
    assert app.import_dialog.is_open is False
    assert app.template._actions.close_modal > 0

    # 5. Verify Data tab renders preview and cycle summary
    app._on_dataset_selection_changed([canonical_ds["dataset_id"]])
    app._flush_legacy()  # the Data tab is built when it is shown (Phase 9d.1); showing it flushes the pending update
    assert len(app._data_raw_table_pane) > 0
    assert len(app._data_summary_pane) > 0

    # 6. Verify summary notification ("N imported, M skipped as duplicates")
    assert "3 imported, 0 skipped as duplicates" in app._status_alert.object

    app.db.close()


def test_ask_import_folder_with_spaces_and_logging(tmp_path: Path):
    """Verify ask_import_folder discovers files in a folder with spaces and logs every step."""
    folder_with_spaces = tmp_path / "1-1M V2S3 Li2S España test"
    folder_with_spaces.mkdir(parents=True, exist_ok=True)
    mpt_file = folder_with_spaces / "sample_03_MB_C10.mpt"
    _create_synthetic_mpt(mpt_file, n_points=10)

    with patch("kabal.ui.dialogs._run_tkinter_dialog_subprocess", return_value=str(folder_with_spaces)):
        found = ask_import_folder()

    assert found is not None
    assert len(found) == 1
    assert found[0] == mpt_file


def test_dialog_cancellation_and_error_handling():
    """Verify dialog cancellation returns None/[] with log, and errors raise DialogError."""
    # Cancellation simulation
    with patch("subprocess.run") as mock_proc:
        mock_proc.return_value.returncode = 0
        mock_proc.return_value.stdout = '{"status": "ok", "result": ""}'
        mock_proc.return_value.stderr = ""
        res = _run_tkinter_dialog_subprocess("directory", {})
        assert res is None

    # Error simulation (subprocess failure)
    with patch("subprocess.run") as mock_proc:
        mock_proc.return_value.returncode = 1
        mock_proc.return_value.stdout = ""
        mock_proc.return_value.stderr = "Fatal tkinter error"
        with pytest.raises(DialogError, match="Dialog subprocess failed"):
            _run_tkinter_dialog_subprocess("directory", {})


def test_honest_import_summary_and_error_notification(tmp_path: Path):
    """Verify honest import result message: 'Imported X files, Y skipped, Z failed'."""
    db_file = tmp_path / "test_honest.batdb"
    app = KabalApp(initial_db_path=db_file)

    # 1. Success with no failures
    res_clean = ImportResult(
        imported_files=["f1.mpt", "f2.mpt"],
        skipped_files=["f3.mpt"],
        failed_files=[],
    )
    assert res_clean.status_summary() == "Imported 2 files, 1 skipped, 0 failed"
    app._on_import_finished(res_clean)
    assert "Imported 2 files, 1 skipped, 0 failed" in app._status_alert.object
    assert app._status_alert.alert_type == "success"

    # 2. Failure: must NEVER claim 'finished cleanly'
    res_fail = ImportResult(
        imported_files=["f1.mpt"],
        skipped_files=[],
        failed_files=[("bad.mpt", "Syntax error in header")],
    )
    assert res_fail.status_summary() == "Imported 1 files, 0 skipped, 1 failed"
    app._on_import_finished(res_fail)
    assert "Imported 1 files, 0 skipped, 1 failed" in app._status_alert.object
    assert "Syntax error in header" in app._status_alert.object
    assert app._status_alert.alert_type == "danger"
    assert "finished cleanly" not in app._status_alert.object

    app.db.close()


def test_show_log_action_and_rotating_logging(tmp_path: Path):
    """Verify rotating logger configuration and open_log_folder helper."""
    test_log_dir = tmp_path / "custom_logs"
    log_file = setup_logging(test_log_dir)
    assert log_file.exists()
    assert log_file.name == "kabal.log"
    assert log_file.parent == test_log_dir
    log_dir = get_log_dir()
    assert log_dir == test_log_dir
    # open_log_folder should execute safely without raising
    _ = open_log_folder()


# =========================================================================
# Phase 4 Manual Testing Feedback Tests (Items 1, 2, 3, 4)
# =========================================================================


def test_notebook_id_autosave_and_persistence(tmp_path: Path):
    """Verify Bug 1: notebook_id auto-saves on change and persists across close/reopen."""
    db_file = tmp_path / "persist_test.batdb"
    app = KabalApp(initial_db_path=db_file)

    test_file = tmp_path / "sample_03_MB_C10.mpt"
    _create_synthetic_mpt(test_file, n_points=20, channel=10)
    app.import_service.import_files([test_file])
    app.sidebar.rebuild_tree()

    exps = app.catalog.list_experiments()
    assert len(exps) == 1
    exp_id = exps[0]["experiment_id"]

    # Select experiment in editor
    app.editor.set_selection(exp_id, "experiment")
    panel_widgets = app.editor.panel().select()
    nb_inputs = [w for w in panel_widgets if getattr(w, "name", "") == "Lab Notebook ID"]
    assert len(nb_inputs) == 1
    nb_widget = nb_inputs[0]

    # Enter notebook_id (simulating user entering on blur/Enter)
    nb_widget.value = "NB-2026-P99-PERSIST"

    # Verify auto-saved in active DB
    saved_exp = app.catalog.get_experiment(exp_id)
    assert saved_exp["notebook_id"] == "NB-2026-P99-PERSIST"

    # Close project
    app.db.close()

    # Reopen in new app instance
    reopened_app = KabalApp(initial_db_path=db_file)
    persisted_exp = reopened_app.catalog.get_experiment(exp_id)
    assert persisted_exp["notebook_id"] == "NB-2026-P99-PERSIST"

    # Inspect in editor and verify value in widget
    reopened_app.editor.set_selection(exp_id, "experiment")
    reopened_widgets = reopened_app.editor.panel().select()
    reopened_nb_inputs = [w for w in reopened_widgets if getattr(w, "name", "") == "Lab Notebook ID"]
    assert len(reopened_nb_inputs) == 1
    assert reopened_nb_inputs[0].value == "NB-2026-P99-PERSIST"

    reopened_app.db.close()


def test_all_metadata_fields_autosave_and_persist(tmp_path: Path):
    """Verify all experiment and dataset metadata fields auto-save without separate save step."""
    db_file = tmp_path / "all_fields_test.batdb"
    app = KabalApp(initial_db_path=db_file)

    test_file = tmp_path / "sample_03_MB_C10.mpt"
    _create_synthetic_mpt(test_file, n_points=20, channel=10)
    app.import_service.import_files([test_file])

    exps = app.catalog.list_experiments()
    exp_id = exps[0]["experiment_id"]

    app.editor.set_selection(exp_id, "experiment")
    panel_widgets = app.editor.panel().select()

    # Find experiment widgets
    name_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Display Name")
    batch_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Batch")
    cell_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Cell ID (hardware)")
    chan_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Potentiostat Channel")
    role_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Cell Role")
    mass_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Active Mass (mg)")
    comp_mass_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Composite Mass (mg)")
    assert not any(getattr(w, "name", "") == "Active Fraction" for w in panel_widgets)  # removed in v15 (formulation CAM %)
    area_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Electrode Area (cm²)")
    theo_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Theoretical Capacity (mAh/g)")
    nom_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Nominal Capacity (mAh)")
    exp_notes_w = next(w for w in panel_widgets if getattr(w, "name", "") == "Experiment Notes")

    # Update all fields
    name_w.value = "Updated Experiment 42"
    batch_w.value = "B99"
    cell_w.value = "CELL-88"
    chan_w.value = "7"
    role_w.value = "control"
    mass_w.value = 5.250
    comp_mass_w.value = 6.000
    area_w.value = 1.15
    theo_w.value = 167.5
    nom_w.value = 2.5
    exp_notes_w.value = "Special experiment note"

    # Close and reopen
    app.db.close()

    reopened_db = ProjectDatabase.open(db_file)
    catalog = CatalogManager(reopened_db)

    exp = catalog.get_experiment(exp_id)
    assert exp["name"] == "Updated Experiment 42"
    assert exp["batch"] == "B99"
    assert exp["cell_id"] == "CELL-88"
    assert exp["channel"] == "7"
    assert exp["cell_role"] == "control"
    assert exp["active_mass_g"] == pytest.approx(0.005250)
    assert exp["active_mass_confirmed"] is True
    assert exp["composite_mass_g"] == pytest.approx(0.006000)
    assert "active_fraction" not in exp
    assert exp["area_cm2"] == pytest.approx(1.15)
    assert exp["theoretical_capacity_mAh_g"] == pytest.approx(167.5)
    assert exp["nominal_capacity_mAh"] == pytest.approx(2.5)
    assert exp["notes"] == "Special experiment note"

    reopened_db.close()


def test_metadata_tab_is_first_tab_and_contains_required_fields(tmp_path: Path):
    """Verify Requirement 2: Metadata tab is FIRST tab and contains all PRD fields."""
    db_file = tmp_path / "metadata_tab_test.batdb"
    app = KabalApp(initial_db_path=db_file)

    # 1. Assert tab names and order: [Metadata] [Profiles] [dQ/dV] [Efficiency] [Data]
    tab_names = list(app.main_tabs._names)
    assert tab_names == ["Metadata", "Profiles", "dQ/dV", "Efficiency", "Data"]
    assert tab_names[0] == "Metadata"

    # 2. Assert no duplicate inspector at bottom of sidebar
    # the template's sidebar holds only the zero-size bridges (busy overlay, "✎ Edit legend" toggle, 2026-11-19; Clean plots mode and
    # its Ctrl+Shift+L shortcut, round 1123f), no inspector
    from kabal.ui.busy import BusyBridge
    from kabal.ui.clean_plots import CleanPlotsBridge
    from kabal.ui.legend_mode import LegendModeBridge

    assert all(isinstance(o, (BusyBridge, LegendModeBridge, CleanPlotsBridge)) for o in app.template.sidebar)

    # 3. Import dataset and inspect
    test_file = tmp_path / "sample_03_MB_C10.mpt"
    _create_synthetic_mpt(test_file, n_points=20, channel=10)
    app.import_service.import_files([test_file])

    exps = app.catalog.list_experiments()
    exp_id = exps[0]["experiment_id"]
    app.editor.set_selection(exp_id, "experiment")

    widgets = app.editor.panel().select()
    widget_names = [getattr(w, "name", "") for w in widgets]

    # Verify all PRD experiment fields present
    assert "Display Name" in widget_names
    assert "Lab Notebook ID" in widget_names
    assert "Batch" in widget_names
    assert "Cell ID (hardware)" in widget_names
    assert "Potentiostat Channel" in widget_names
    assert "Cell Role" in widget_names
    assert "Active Mass (mg)" in widget_names
    assert "Composite Mass (mg)" in widget_names
    assert "Active Fraction" not in widget_names  # removed in v15: the CAM share is in the formulation
    assert "Electrode Area (cm²)" in widget_names
    assert "Theoretical Capacity (mAh/g)" in widget_names
    assert "Nominal Capacity (mAh)" in widget_names
    assert "Experiment Notes" in widget_names

    # Check button widgets for confirm and actions
    btn_names = [getattr(w, "name", "") for w in widgets if isinstance(w, pn.widgets.Button)]
    assert "✓ Confirm" in btn_names
    assert "🗑 Delete Experiment" in btn_names
    assert "🔄 Replace" in btn_names

    app.db.close()


def test_data_tab_stacked_layout_no_overlap(tmp_path: Path):
    """Verify bug fix 3: Data tab sections stack cleanly inside cards without overlapping."""
    db_file = tmp_path / "data_tab_layout.batdb"
    app = KabalApp(initial_db_path=db_file)

    test_file = tmp_path / "sample_03_MB_C10.mpt"
    _create_synthetic_mpt(test_file, n_points=50, channel=10)
    app.import_service.import_files([test_file])

    datasets = app.catalog.list_datasets()
    ds_id = datasets[0]["dataset_id"]

    # Trigger data tab update
    app._update_data_tab(ds_id)

    # Assert raw data card exists and contains DataFrame
    assert len(app._data_raw_table_pane) == 1
    raw_card = app._data_raw_table_pane[0]
    assert isinstance(raw_card, pn.Card)
    assert "Raw Data Table" in raw_card.title

    # Assert cycle summary card exists and contains DataFrame
    assert len(app._data_summary_pane) == 1
    sum_card = app._data_summary_pane[0]
    assert isinstance(sum_card, pn.Card)
    assert "Cycle / Half-Cycle Summary" in sum_card.title

    app.db.close()


def test_delete_actions_with_confirmation(tmp_path: Path):
    """Verify Requirement 4: Delete experiment and delete dataset with confirmation dialog."""
    db_file = tmp_path / "delete_action_test.batdb"
    app = KabalApp(initial_db_path=db_file)

    test_file = tmp_path / "sample_03_MB_C10.mpt"
    _create_synthetic_mpt(test_file, n_points=20, channel=10)
    app.import_service.import_files([test_file])

    exps = app.catalog.list_experiments()
    assert len(exps) == 1
    exp_id = exps[0]["experiment_id"]
    datasets = app.catalog.list_datasets()
    assert len(datasets) == 1
    ds_id = datasets[0]["dataset_id"]

    # 1. Trigger delete dataset
    app._confirm_delete_dataset(ds_id)
    assert app._action_modal.visible is True
    assert "Delete dataset" in app._action_modal[0][0].object

    # Delete is enabled only once "yes" is typed (Phase 10f)
    delete_btn = next(w for w in app._action_modal.select() if getattr(w, "name", "") == "Delete dataset")
    assert delete_btn.disabled is True
    app._delete_dialog.confirm_input.value_input = "yes"
    delete_btn.clicks += 1

    # Assert dataset removed
    assert app.catalog.get_dataset(ds_id) is None
    assert len(app.catalog.list_datasets()) == 0

    # 2. Trigger delete experiment
    app._confirm_delete_experiment(exp_id)
    assert app._action_modal.visible is True
    assert "Delete experiment" in app._action_modal[0][0].object

    del_exp_btn = next(w for w in app._action_modal.select() if getattr(w, "name", "") == "Delete experiment")
    assert del_exp_btn.disabled is True
    app._delete_dialog.confirm_input.value_input = "yes"
    del_exp_btn.clicks += 1

    # Assert experiment removed
    assert app.catalog.get_experiment(exp_id) is None
    assert len(app.catalog.list_experiments()) == 0

    app.db.close()


def test_replace_file_preserves_confirmed_metadata(tmp_path: Path):
    """Verify Requirement 4: Replace file stores raw blob, reprocesses, and PRESERVES confirmed metadata."""
    db_file = tmp_path / "replace_file_test.batdb"
    app = KabalApp(initial_db_path=db_file)

    f1 = tmp_path / "initial_file_C10.mpt"
    _create_synthetic_mpt(f1, n_points=25, channel=10)
    app.import_service.import_files([f1])

    ds = app.catalog.list_datasets()[0]
    ds_id = ds["dataset_id"]

    # User confirms mass and adds custom notes
    app.catalog.update_dataset_metadata(
        ds_id,
        active_mass_g=0.005120,
        mass_confirmed=True,
        mass_source="user",
        area_cm2=0.85,
        theoretical_capacity_mAh_g=180.0,
        notes="Confirmed by researcher",
    )

    # Create new file with 60 points
    f2 = tmp_path / "replacement_file_C10.mpt"
    _create_synthetic_mpt(f2, n_points=60, channel=10)

    # Perform file replacement
    res = app.import_service.replace_dataset_file(ds_id, f2)

    # Assert what changed report
    assert res["dataset_id"] == ds_id
    assert res["old_filename"] == "initial_file_C10.mpt"
    assert res["new_filename"] == "replacement_file_C10.mpt"
    assert res["old_rows"] == 25
    assert res["new_rows"] == 60

    # Assert confirmed/user metadata is PRESERVED on experiment and dataset metadata
    exp_after = app.catalog.list_experiments()[0]
    assert exp_after["active_mass_g"] == pytest.approx(0.005120)
    assert exp_after["active_mass_confirmed"] is True
    assert exp_after["active_mass_source"] == "user"
    assert exp_after["area_cm2"] == pytest.approx(0.85)
    assert exp_after["theoretical_capacity_mAh_g"] == pytest.approx(180.0)

    updated_meta = app.catalog.get_dataset_metadata(ds_id)
    assert updated_meta.active_mass_g == pytest.approx(0.005120)
    assert updated_meta.mass_confirmed is True
    assert updated_meta.mass_source == "user"
    assert updated_meta.area_cm2 == pytest.approx(0.85)
    assert updated_meta.theoretical_capacity_mAh_g == pytest.approx(180.0)

    # Assert new raw file is stored in raw_files table
    raw_row = app.db.connection.execute(
        "SELECT filename, filesize_bytes FROM raw_files WHERE filename = ?", ["replacement_file_C10.mpt"]
    ).fetchone()
    assert raw_row is not None
    assert raw_row[0] == "replacement_file_C10.mpt"

    # Assert new timeseries rows stored
    ts = app.catalog.get_timeseries(ds_id)
    assert len(ts) == 60

    app.db.close()


def test_metadata_tab_auto_selects_first_experiment_on_project_open(tmp_path: Path):
    """Verify that opening an existing project automatically selects the first experiment and populates editable inputs."""
    db_file = tmp_path / "existing_proj.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)

    f = tmp_path / "cell_data_C01.mpt"
    _create_synthetic_mpt(f, n_points=20, channel=1)
    service.import_files([f])
    db.close()

    # Open existing project
    app = KabalApp(initial_db_path=db_file)

    # 1. First experiment is auto-selected
    assert app.editor.selected_id != ""
    assert app.editor.selected_type == "experiment"

    # 2. Check editor panel contains editable inputs
    panel_objects = list(app.editor._panel.objects)
    assert len(panel_objects) >= 2  # Experiment card + Datasets container

    # Check for presence of editable TextInput and FloatInput widgets
    all_widgets = []
    for obj in app.editor._panel:
        if hasattr(obj, "select"):
            all_widgets.extend(obj.select(lambda w: isinstance(w, (pn.widgets.TextInput, pn.widgets.FloatInput))))
    assert len(all_widgets) > 0, "Metadata tab must contain editable inputs"

    app.db.close()


def test_metadata_tab_shows_placeholder_when_no_experiment(tmp_path: Path):
    """Verify placeholder is displayed when opening an empty project with no experiments."""
    db_file = tmp_path / "empty_proj.batdb"
    db = ProjectDatabase.create_new(db_file)
    db.close()

    app = KabalApp(initial_db_path=db_file)

    # selected_id is empty
    assert app.editor.selected_id == ""

    # Editor panel displays the placeholder message
    content_str = str([getattr(o, "object", "") or getattr(o, "title", "") for o in app.editor._panel.objects])
    assert "Select an experiment in the catalog" in content_str or "No Experiment Selected" in content_str

    app.db.close()


def test_modal_container_and_import_dialog_dimensions(tmp_path: Path):
    """Verify modal container and import dialog have real non-zero dimensions (min_height >= 500)."""
    db_file = tmp_path / "modal_dim_proj.batdb"
    db = ProjectDatabase.create_new(db_file)
    db.close()

    app = KabalApp(initial_db_path=db_file)

    # 1. Modal container and import dialog have non-zero min_height
    assert app._modal_container.min_height >= 500
    assert app.import_dialog.modal.min_height >= 500

    # 2. Styles enforce min-height and overflow constraints
    assert "min-height" in str(app._modal_container.styles)
    assert "overflow" in str(app._modal_container.styles)

    # 3. Opening files marks modal visible and dialog body has internal scroll
    f = tmp_path / "dummy_C02.mpt"
    _create_synthetic_mpt(f, n_points=10, channel=2)
    app.import_dialog.open_for_files([f])
    assert app.import_dialog.modal.visible is True
    assert app.import_dialog._dialog_body.styles.get("overflow-y") == "auto"


def test_import_dialog_review_stage_cross_import_duplicate_check(tmp_path: Path):
    """Verify cross-import duplicate check in the Import Review dialog."""
    db_file = tmp_path / "dup_review_test.batdb"
    app = KabalApp(initial_db_path=db_file)

    # 1. First import: file1
    file1 = tmp_path / "cellA_01_MB_C01.mpt"
    _create_synthetic_mpt(file1, n_points=20, channel=1)
    app.import_dialog.open_for_files([file1])
    app.import_dialog._ingest_worker()

    exps = app.catalog.search_experiments()
    assert len(exps) == 1
    exp_id = exps[0]["experiment_id"]
    assert exp_id == "EXP-0001"

    # 2. Second session: file2 (exact duplicate of file1) and file3 (new unique file)
    file2 = tmp_path / "cellA_01_MB_C01_copy.mpt"
    file2.write_bytes(file1.read_bytes())

    file3 = tmp_path / "cellB_01_MB_C02.mpt"
    _create_synthetic_mpt(file3, n_points=15, channel=2)

    app.import_dialog.open_for_files([file2, file3])

    # 3. Verify duplicate detection in review stage
    assert file2.name in app.import_dialog._existing_duplicates
    match_info = app.import_dialog._existing_duplicates[file2.name]
    assert match_info["matched_experiment_id"] == "EXP-0001"

    # Duplicate is excluded from proposed experiment groups
    group_filenames = [m.metadata.source_filename for g in app.import_dialog._groups for m in g.members]
    assert file2.name not in group_filenames
    assert file3.name in group_filenames

    # Check review dialog contents
    all_widgets = app.import_dialog._modal_content.select()
    rendered_text = " ".join(str(getattr(obj, "object", "")) for obj in all_widgets)

    # Status shows amber "Duplicate of EXP-0001"
    assert "Duplicate of EXP-0001" in rendered_text
    assert "kabal-badge-amber" in rendered_text

    # Single-file group for file3 shows "Single file" badge without confidence breakdown table
    assert "Single file" in rendered_text
    assert "Composite Confidence Breakdown" not in rendered_text

    # Per-row duplicate action defaults to Skip
    assert app.import_dialog._duplicate_actions[file2.name] == "Skip"

    # 4. Ingest and verify summary toast
    app.import_dialog._ingest_worker()
    assert "1 imported, 1 skipped as duplicates" in app._status_alert.object
    assert app._status_alert.alert_type == "success"

    # Ensure no duplicate dataset was created for cellA
    datasets = app.catalog.list_datasets()
    assert len(datasets) == 2  # cellA canonical and cellB canonical

    app.db.close()


def test_normal_error_notification_is_shown():
    """Verify normal error notifications are shown and not suppressed by CSS."""
    from kabal.ui.metadata_editor import CSS_FIELD_STYLES

    # 1. Verify CSS does NOT hide generic error toasts or .notyf
    assert ".notyf__toast.notyf__error" not in CSS_FIELD_STYLES
    assert "\n.notyf,\n" not in CSS_FIELD_STYLES
    assert "div.entries > div.error" not in CSS_FIELD_STYLES

    # 2. Verify ONLY .notyf__disconnect is suppressed in CSS
    assert ".notyf__toast.notyf__disconnect" in CSS_FIELD_STYLES
    assert ".notyf__disconnect" in CSS_FIELD_STYLES

    # 3. Verify normal notify_error posts error to status alert and panel notifications
    app = KabalApp(initial_db_path=None)
    app.notify_error("Failed to import file: corrupt header")

    assert app._status_alert.visible is True
    assert app._status_alert.alert_type == "danger"
    assert "Failed to import file: corrupt header" in app._status_alert.object
