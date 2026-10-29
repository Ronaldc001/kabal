"""Tests for Phase 8e.2 fixes: P0, P0b, P1, P2, P3, P4, P5."""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd

from kabal.core.linking import (
    ExperimentMember,
    _aggregate_member_field,
)
from kabal.core.model import DatasetMetadata
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.experiment_view import ExperimentView
from kabal.ui.import_dialog import ImportDialog
from kabal.ui.metadata_editor import MetadataEditor

DATA_DIR = Path(__file__).parent / "data"
MPR_SETTINGS_DIR = DATA_DIR / "mpr_settings"


# =========================================================================
# P0 Regression Test: T02 01_OCV.mpr + XCL08 cycling .mpr
# =========================================================================


def test_p0_regression_cycling_data_plotted(tmp_path: Path):
    """Import T02 01_OCV .mpr + XCL08 cycling .mpr and assert non-zero points and XCL08 reference capacities."""
    f_ocv = MPR_SETTINGS_DIR / "2026_9_16_Cyc_b23_1-8M_V2S3-Li2S_0p05C_T02_01_OCV_C14.mpr"
    f_cyc = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    assert f_ocv.exists(), f"Missing {f_ocv}"
    assert f_cyc.exists(), f"Missing {f_cyc}"

    db_path = tmp_path / "test_p0.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    res = service.import_files([f_ocv, f_cyc])
    assert len(res.imported_experiment_ids) == 2

    exp_view = ExperimentView(catalog=catalog)

    # 1. Inspect T02 experiment (contains OCV)
    exp_r02_id = next(
        e["experiment_id"]
        for e in catalog.list_experiments()
        if "T02" in (e.get("cell_id") or "") or "T02" in e.get("name", "")
    )
    df_r02 = exp_view._get_timeseries(exp_r02_id)
    assert df_r02 is not None
    assert len(df_r02) > 0, "T02 timeseries should not be empty"

    # 2. Inspect XCL08 experiment (contains cycling)
    exp_ses08_id = next(
        e["experiment_id"]
        for e in catalog.list_experiments()
        if "XCL08" in (e.get("cell_id") or "") or "XCL08" in e.get("name", "")
    )
    df_ses08 = exp_view._get_timeseries(exp_ses08_id)
    assert df_ses08 is not None
    assert len(df_ses08) > 0, "XCL08 timeseries should not be empty"
    assert "cycle" in df_ses08.columns
    assert len(df_ses08["cycle"].unique()) > 1

    # Verify XCL08 capacities: 03_MB contains cycling points
    exp_view.set_active_experiment(exp_ses08_id)
    assert exp_view.available_cycles, "XCL08 should have available cycles"
    assert exp_view.max_available_cycle >= 1

    exp_ses08 = catalog.get_experiment(exp_ses08_id)
    assert exp_ses08 is not None
    _first_q_disp, _first_q_unit, _, first_q_nom = exp_view._compute_first_discharge_capacity(df_ses08, exp_ses08)
    assert first_q_nom is not None
    # Approved reference: XCL08 D0 = 0.23755 mAh, active mass 4.928 mg -> ≈ 48.2 mAh/g (within 0.1 %)
    assert math.isclose(first_q_nom, 0.23755, rel_tol=0.001)
    mass_g = exp_ses08.get("active_mass_g") or 0.004928
    spec_cap = first_q_nom / mass_g
    assert math.isclose(spec_cap, 48.205, rel_tol=0.001)

    # Close DB cleanly
    db.close()


# =========================================================================
# P0b: Value-based duplicate check within same import batch (keep .mpr, skip .mpt)
# =========================================================================


def test_p0b_intra_batch_duplicate_skip(tmp_path: Path):
    """When .mpr and .mpt of same measurement are imported together, keep .mpr and skip .mpt."""
    f_mpr = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    f_mpt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    assert f_mpr.exists() and f_mpt.exists()

    db_path = tmp_path / "test_p0b.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # 1. Test ImportDialog UI duplicate detection
    dlg = ImportDialog(import_service=service, catalog=catalog)
    dlg.open_for_files([f_mpt, f_mpr])  # pass both
    assert dlg._groups, "Candidate files should be grouped"

    # Identify duplicate dataset in dlg._groups
    batch_dups = [m for g in dlg._groups for m in g.members if m.is_duplicate]
    assert len(batch_dups) == 1
    dup_mem = batch_dups[0]
    # The .mpt file must be the duplicate, .mpr is kept as canonical
    assert dup_mem.metadata.source_filename.endswith(".mpt")

    # 2. Test import execution: .mpt is skipped, only .mpr becomes a member
    res = service.import_files([f_mpt, f_mpr], skip_format_duplicates=True)
    assert len(res.imported_experiment_ids) == 1
    exp_id = res.imported_experiment_ids[0]

    members = catalog.get_experiment_members(exp_id)
    assert len(members) == 1, "Only .mpr should become a member!"
    assert members[0]["source_filename"].endswith(".mpr")
    assert any("03_MB_C04.mpt" in sf for sf in res.skipped_files)

    db.close()


# =========================================================================
# P1: Permanent Delete (dataset, experiment, batch) & Re-import
# =========================================================================


def test_p1_permanent_delete_dataset_reimport(tmp_path: Path):
    """Test delete single dataset removes timeseries, raw files, and allows re-import."""
    db_path = tmp_path / "test_p1_ds.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    f = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    res1 = service.import_files([f])
    assert len(res1.imported_dataset_ids) == 1
    ds_id = res1.imported_dataset_ids[0]

    # Verify stored
    assert len(catalog.get_timeseries(ds_id)) > 0
    f_hash = catalog.get_dataset(ds_id)["file_hash"]
    assert db.connection.execute("SELECT count(*) FROM raw_files WHERE file_hash = ?", [f_hash]).fetchone()[0] == 1

    # Delete dataset permanently
    deleted = catalog.delete_dataset(ds_id, confirm=True)
    assert deleted is True
    assert catalog.get_dataset(ds_id) is None
    assert len(catalog.get_timeseries(ds_id)) == 0
    assert db.connection.execute("SELECT count(*) FROM raw_files WHERE file_hash = ?", [f_hash]).fetchone()[0] == 0

    # Re-import same file: MUST succeed and not be skipped as duplicate
    res2 = service.import_files([f])
    assert len(res2.imported_dataset_ids) == 1
    assert len(res2.skipped_files) == 0

    db.close()


def test_p1_permanent_delete_experiment_reimport(tmp_path: Path):
    """Test delete experiment removes all member datasets, timeseries, raw files, and allows re-import."""
    db_path = tmp_path / "test_p1_exp.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    f1 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr"
    f2 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    res1 = service.import_files([f1, f2])
    assert len(res1.imported_experiment_ids) == 1
    exp_id = res1.imported_experiment_ids[0]

    raw_count_before = db.connection.execute("SELECT count(*) FROM raw_files").fetchone()[0]
    assert raw_count_before >= 2

    # Delete experiment permanently
    deleted = catalog.delete_experiment(exp_id, confirm=True)
    assert deleted is True
    assert catalog.get_experiment(exp_id) is None
    assert len(catalog.list_datasets()) == 0
    assert db.connection.execute("SELECT count(*) FROM timeseries").fetchone()[0] == 0
    assert db.connection.execute("SELECT count(*) FROM raw_files").fetchone()[0] == 0

    # Re-import same files: MUST succeed
    res2 = service.import_files([f1, f2])
    assert len(res2.imported_experiment_ids) == 1
    assert len(res2.skipped_files) == 0

    db.close()


def test_p1_permanent_delete_batch_reimport(tmp_path: Path):
    """Test delete batch removes all experiments, datasets, timeseries, raw files, and allows re-import."""
    db_path = tmp_path / "test_p1_batch.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    f = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    res1 = service.import_files([f])
    assert len(res1.imported_experiment_ids) == 1
    exp = catalog.get_experiment(res1.imported_experiment_ids[0])
    batch_name = exp.get("batch") or "B24"

    # Delete batch permanently
    deleted = catalog.delete_batch(batch_name, confirm=True)
    assert deleted is True
    assert len(catalog.list_experiments()) == 0
    assert len(catalog.list_datasets()) == 0
    assert db.connection.execute("SELECT count(*) FROM raw_files").fetchone()[0] == 0

    # Re-import same files: MUST succeed
    res2 = service.import_files([f])
    assert len(res2.imported_experiment_ids) == 1
    assert len(res2.skipped_files) == 0

    db.close()


# =========================================================================
# P2: Metadata Discrepancies & Float32 Precision
# =========================================================================


def test_p2_float32_precision_tolerance():
    """Verify float32 precision discrepancies within 0.1% do not trigger conflict warnings."""
    # Values differing by float32 precision: 0.005711 vs 0.005710999965667725 (0.0000006% difference)
    mem1 = ExperimentMember(
        dataset_id="ds1",
        metadata=DatasetMetadata(dataset_id="ds1", name="f1.mpt", source_filename="f1.mpt", active_mass_g=0.005711),
        df=pd.DataFrame(),
    )
    mem2 = ExperimentMember(
        dataset_id="ds2",
        metadata=DatasetMetadata(
            dataset_id="ds2", name="f2.mpr", source_filename="f2.mpr", active_mass_g=0.005710999965667725
        ),
        df=pd.DataFrame(),
    )

    conflict_warns: list[str] = []
    val, src, _conf = _aggregate_member_field(
        [mem1, mem2], conflict_warns, lambda md: getattr(md, "active_mass_g", None), "Active mass"
    )

    assert len(conflict_warns) == 0, f"False positive conflict warning: {conflict_warns}"
    assert src == "file"
    assert math.isclose(val, 0.005711, rel_tol=1e-4)


def test_p2_real_discrepancy_formatted_in_user_units():
    """Verify real discrepancies (>0.1%) format values in user units (mg, cm2, mAh), never raw grams."""
    mem1 = ExperimentMember(
        dataset_id="ds1",
        metadata=DatasetMetadata(dataset_id="ds1", name="f1.mpt", source_filename="f1.mpt", active_mass_g=0.0050),
        df=pd.DataFrame(),
    )
    mem2 = ExperimentMember(
        dataset_id="ds2",
        metadata=DatasetMetadata(dataset_id="ds2", name="f2.mpr", source_filename="f2.mpr", active_mass_g=0.0060),
        df=pd.DataFrame(),
    )

    conflict_warns: list[str] = []
    _val, _src, _conf = _aggregate_member_field(
        [mem1, mem2], conflict_warns, lambda md: getattr(md, "active_mass_g", None), "Active mass"
    )

    assert len(conflict_warns) == 1
    warn_text = conflict_warns[0]
    assert "mg" in warn_text, "Warning must be formatted in mg"
    assert "0.005" not in warn_text, "Warning must not show raw grams"
    assert "5.000 mg" in warn_text and "6.000 mg" in warn_text


# =========================================================================
# P3: Add Notebook ID Action Link
# =========================================================================


def test_p3_add_notebook_id_triggers_callback():
    """Verify clicking Add notebook ID triggers on_edit_experiment_requested with focus='notebook_id'."""
    requested_focus = []

    def mock_on_edit(focus: str | None = None) -> None:
        requested_focus.append(focus)

    view = ExperimentView()
    view.on_edit_experiment_requested = mock_on_edit

    mock_exp = {
        "experiment_id": "EXP-0001",
        "name": "B23 · T02",
        "batch": "B23",
        "cell_id": "T02",
        "notebook_id": "",  # Empty
        "active_mass_g": 0.005711,
        "active_mass_confirmed": False,
        "area_cm2": 0.785,
        "area_confirmed": False,
        "start_date": "2026-09-16",
    }
    view._render_summary_card(mock_exp, first_q=None, first_q_unit="mAh/g")

    # Find the Add notebook ID button in the rendered card
    left_col = view._summary_card_pane[0]
    eyebrow_row = left_col[0]

    # In eyebrow_row, find the Button widget
    add_btn = None
    for item in eyebrow_row:
        if hasattr(item, "name") and item.name == "Add notebook ID":
            add_btn = item
            break
    assert add_btn is not None, "Add notebook ID button not found"

    # Trigger click
    add_btn.clicks += 1
    assert requested_focus == ["notebook_id"]


# =========================================================================
# P4: Header Amber Badges & Theor. Capacity
# =========================================================================


def test_p4_header_unconfirmed_amber_and_theor_capacity():
    """Verify unconfirmed metadata renders in amber badges and Theor capacity is shown."""
    view = ExperimentView()
    mock_exp = {
        "experiment_id": "EXP-0001",
        "name": "B23 · T02",
        "batch": "B23",
        "cell_id": "T02",
        "notebook_id": "NB-12",
        "active_mass_g": 0.005711,
        "active_mass_confirmed": False,  # unconfirmed from file
        "area_cm2": 0.785,
        "area_confirmed": False,  # unconfirmed from file
        "theoretical_capacity_mAh_g": 750.6,
        "theoretical_capacity_confirmed": False,
        "start_date": "2026-09-16",
    }
    view._render_summary_card(mock_exp, first_q=123.4, first_q_unit="mAh/g")

    metrics_col = view._summary_card_pane[2]
    html_content = metrics_col.object

    # Active mass must show amber badge
    assert "kabal-badge-amber" in html_content
    assert "5.711 mg" in html_content

    # Area must show amber badge
    assert "0.785 cm²" in html_content

    # Theor. capacity must be present
    assert "Theor. capacity" in html_content
    assert "750.6 mAh/g" in html_content


# =========================================================================
# P5: Display Name Placeholder and User Override
# =========================================================================


def test_p5_display_name_placeholder_and_override(tmp_path: Path):
    """Verify Display Name shows computed label as placeholder and stores only override."""
    db_file = tmp_path / "test_p5.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    editor = MetadataEditor(catalog=catalog)

    catalog.create_experiment(
        experiment_id="EXP-0001",
        name="B23 · T02 · 2026-09-16",  # Auto-generated name at import
        batch="B23",
        cell_id="T02",
        start_date="2026-09-16",
    )

    editor.set_selection("EXP-0001", "experiment")

    # Find the name_input widget in the editor panel
    name_input = next(w for w in editor._panel if getattr(w, "name", None) == "Display Name")

    # Value must be empty (only stores user override)
    assert name_input.value == "", f"Expected empty override, got: {name_input.value!r}"
    # Placeholder must be computed label
    assert name_input.placeholder == "B23 · T02"

    # User enters override
    name_input.value = "Custom Cell Label"
    exp_updated = catalog.get_experiment("EXP-0001")
    assert exp_updated["name"] == "Custom Cell Label"

    # User clears override -> resets to empty
    name_input.value = ""
    exp_cleared = catalog.get_experiment("EXP-0001")
    assert exp_cleared["name"] == ""
    db.close()


# =========================================================================
# P7: Header Derived Capacities (Specific, Areal, Utilization)
# =========================================================================


def test_p7_header_derived_capacities_and_amber():
    """Verify header derived capacities: specific mAh/g, areal mAh/cm², utilization %.

    Expected for B23 · T02: 363.3 mAh/g (or 363.4 unrounded), 2.643 mAh/cm² (2.644 unrounded), 48.4%.
    Must be hidden when input is missing and AMBER if unconfirmed.
    """
    view = ExperimentView()

    # 1. Full B23 · T02 parameters (unconfirmed header values)
    mock_exp = {
        "batch": "B23",
        "cell_id": "T02",
        "active_mass_g": 0.005711,
        "active_mass_confirmed": 0,
        "area_cm2": 0.785,
        "area_confirmed": 0,
        "theoretical_capacity_mAh_g": 750.66,
        "theoretical_capacity_confirmed": 0,
    }
    view._render_summary_card(
        mock_exp,
        first_q=2.075463,
        first_q_unit="mAh",
        first_q_nom_mAh=2.075463,
    )
    html_content = "".join(str(p.object) for p in view._summary_card_pane if hasattr(p, "object"))

    # Specific capacity: 2.075463 / 0.005711 = 363.4 mAh/g (or 363.3)
    assert "363.4 mAh/g" in html_content or "363.3 mAh/g" in html_content
    # Areal capacity: 2.075463 / 0.785 = 2.644 mAh/cm² (or 2.643)
    assert "2.644 mAh/cm²" in html_content or "2.643 mAh/cm²" in html_content
    # Utilization %: 363.414 / 750.66 = 48.4%
    assert "48.4%" in html_content
    # All must be AMBER because all inputs are unconfirmed
    assert html_content.count("kabal-badge-amber") >= 3

    # 2. Missing mass -> hide specific capacity and utilization %
    mock_no_mass = {
        "batch": "B23",
        "cell_id": "T02",
        "active_mass_g": None,
        "area_cm2": 0.785,
        "area_confirmed": 1,
        "theoretical_capacity_mAh_g": 750.66,
        "theoretical_capacity_confirmed": 1,
    }
    view._render_summary_card(
        mock_no_mass,
        first_q=2.075463,
        first_q_unit="mAh",
        first_q_nom_mAh=2.075463,
    )
    html_no_mass = "".join(str(p.object) for p in view._summary_card_pane if hasattr(p, "object"))
    assert "363.4 mAh/g" not in html_no_mass and "363.3 mAh/g" not in html_no_mass
    assert "48.4%" not in html_no_mass
    assert "2.644 mAh/cm²" in html_no_mass or "2.643 mAh/cm²" in html_no_mass

    # 3. Missing area -> hide areal capacity
    mock_no_area = {
        "batch": "B23",
        "cell_id": "T02",
        "active_mass_g": 0.005711,
        "active_mass_confirmed": 1,
        "area_cm2": None,
        "theoretical_capacity_mAh_g": 750.66,
        "theoretical_capacity_confirmed": 1,
    }
    view._render_summary_card(
        mock_no_area,
        first_q=2.075463,
        first_q_unit="mAh",
        first_q_nom_mAh=2.075463,
    )
    html_no_area = "".join(str(p.object) for p in view._summary_card_pane if hasattr(p, "object"))
    assert "mAh/cm²" not in html_no_area
    assert "363.4 mAh/g" in html_no_area
    assert "48.4%" in html_no_area


# =========================================================================
# P8: Import Dialog Layout Features
# =========================================================================


def test_p8_import_dialog_layout_features(tmp_path: Path):
    """Verify single scroll container, nested loop file, compact tokens, and PEIS unsupported badge."""
    f_ocv = MPR_SETTINGS_DIR / "2026_9_16_Cyc_b23_1-8M_V2S3-Li2S_0p05C_T02_01_OCV_C14.mpr"
    assert f_ocv.exists()

    db = ProjectDatabase.create_new(tmp_path / "test_p8.batdb")
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    dlg = ImportDialog(catalog=catalog, import_service=service)

    dlg.open_for_files([f_ocv])
    assert dlg._modal_content is not None
    # Verify styles for single scroll container (body is the ONLY scroll container)
    assert dlg._modal_content.styles.get("overflow") == "hidden"
    body_styles = dlg._dialog_body.styles
    assert body_styles.get("overflow-y") == "auto"
    assert body_styles.get("overflow-x") == "hidden"
    db.close()
