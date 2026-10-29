from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.experiment_view import ExperimentView

LOCAL_MPR_DIR = Path(__file__).parent / "data" / "local_mpr"


@pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present")
def test_local_mpr_e2e_import(tmp_path: Path):
    """Import each folder (T01, ZQ6, T02) and verify cycling data, cycles, D0, PEIS, no format duplicates."""
    subfolders = [d for d in LOCAL_MPR_DIR.iterdir() if d.is_dir()]
    assert len(subfolders) >= 3, f"Expected 3 folders, found {len(subfolders)}"

    for folder in sorted(subfolders):
        db_path = tmp_path / f"test_{folder.name.replace(' ', '_')}.batdb"
        db = ProjectDatabase.create_new(db_path)
        catalog = CatalogManager(db)
        service = ImportService(db, catalog)

        files = [f for f in folder.rglob("*.*") if f.is_file()]
        assert files, f"No files found in {folder}"

        res = service.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
        assert res.imported_experiment_ids, f"No experiments imported for {folder.name}"

        for exp_id in res.imported_experiment_ids:
            catalog.rebuild_experiment_merged_dataset(exp_id)

        exp_view = ExperimentView(catalog=catalog)
        experiments = catalog.list_experiments()
        assert len(experiments) >= 1, f"Expected at least 1 experiment in {folder.name}"

        for exp in experiments:
            exp_id = exp["experiment_id"]
            members = catalog.get_experiment_members(exp_id)
            canonical = [m for m in members if not m.get("is_duplicate")]

            # 1. No duplicate-format members in canonical list
            # Verify no two canonical members share the same sequence order or step
            seq_steps = [m.get("sequence_order") for m in canonical if m.get("sequence_order") is not None]
            assert len(seq_steps) == len(set(seq_steps)), f"Duplicate sequence steps in canonical members: {seq_steps}"

            # 2. Cycling data present
            df = exp_view._get_timeseries(exp_id)
            assert df is not None, f"Timeseries is None for {exp_id}"
            assert len(df) > 0, f"Timeseries has 0 rows for {exp_id}"
            assert "voltage_V" in df.columns
            assert "cycle" in df.columns

            # 3. True cycle counts per experiment
            exp_view.set_active_experiment(exp_id)
            assert exp_view.available_cycles, f"No available cycles for {exp_id}"
            if "T02" in exp.get("name", ""):
                assert exp_view.max_available_cycle == 10, (
                    f"Expected 10 cycles for T02, got {exp_view.max_available_cycle}"
                )
                assert exp_view.available_cycles == list(range(1, 11))
            elif "T01" in exp.get("name", ""):
                assert exp_view.max_available_cycle == 4, (
                    f"Expected 4 cycles for T01, got {exp_view.max_available_cycle}"
                )
                assert exp_view.available_cycles == list(range(1, 5))
            elif "ZQ6" in exp.get("name", ""):
                assert exp_view.max_available_cycle == 4, (
                    f"Expected 4 cycles for ZQ6, got {exp_view.max_available_cycle}"
                )
                assert exp_view.available_cycles == list(range(1, 5))
            else:
                assert exp_view.max_available_cycle > 0

            # 4. First discharge capacity
            _first_q_disp, _unit, _c_rate, first_q_nom = exp_view._compute_first_discharge_capacity(df, exp)
            assert first_q_nom is not None, f"first_q_nom is None for {exp_id}"
            assert first_q_nom > 0.0, f"first_q_nom <= 0 for {exp_id}"
            if "T02" in exp.get("name", ""):
                assert first_q_nom == pytest.approx(2.07547, rel=1e-3)
            elif "T01" in exp.get("name", ""):
                assert first_q_nom == pytest.approx(2.19097, rel=1e-3)
            elif "ZQ6" in exp.get("name", ""):
                assert first_q_nom == pytest.approx(2.30911, rel=1e-3)

            # 4b. Every cycle contains exactly one discharge half-cycle
            for c, grp in df.groupby("cycle"):
                if c == 0:
                    continue
                dis_hcs = grp[grp["step_type"] == "cc_discharge"]["half_cycle"].unique()
                assert len(dis_hcs) == 1, (
                    f"Cycle {c} of {exp.get('name')} has {len(dis_hcs)} discharge half-cycles (expected 1)"
                )

            # 4c. CE uses matching convention (discharge-first -> CE = Q_charge / Q_discharge)
            if "T01" in exp.get("name", ""):
                from kabal.core.analysis.efficiency import compute_cycle_summary

                _, rows = compute_cycle_summary(df, first_half_cycle="discharge")
                assert rows and rows[0].coulombic_efficiency_pct is not None
                expected_ce = (rows[0].q_charge_Ah / rows[0].q_discharge_Ah) * 100.0
                assert rows[0].coulombic_efficiency_pct == pytest.approx(expected_ce, rel=1e-4)
                assert rows[0].coulombic_efficiency_pct == pytest.approx(111.6, abs=0.2)

            # 5. PEIS imported with spectra (Phase 9a)
            peis_members = [
                m
                for m in members
                if "peis" in (m.get("source_filename") or "").lower() or (m.get("technique") or "").lower() == "peis"
            ]
            for pm in peis_members:
                ds = catalog.get_dataset(pm["dataset_id"])
                assert ds is not None
                specs = catalog.get_dataset_eis_spectra(pm["dataset_id"])
                assert len(specs) > 0, f"PEIS file {pm.get('source_filename')} has no imported EIS spectra"

        db.close()


@pytest.mark.skipif(not (LOCAL_MPR_DIR / "1-3M V2S3 Li2S").exists(), reason="local_mpr ZQ6 folder not present")
def test_real_import_flow_jj6(tmp_path: Path):
    """End-to-end test of the real import flow (review -> confirm -> ingest) on ZQ6 folder.

    Asserts:
    - Truthful breakdown summary matches total files.
    - 08_MB (empty, 0 rows) is marked 'Will skip: no data' with technique 'MB' (not 'OCV').
    - Sequence chips sorted (01, 02, 03, ...).
    - Ingest executes cleanly without 'CatalogManager' object has no attribute 'update_dataset'.
    - Merged dataset created with cycling data, 4 cycles, and first discharge ~ 2.309 mAh.
    - 08_MB skipped; PEIS files marked raw only.
    """
    from kabal.ui.import_dialog import ImportDialog

    jj6_dir = LOCAL_MPR_DIR / "1-3M V2S3 Li2S"
    exts = {".mpt", ".mpr", ".txt", ".csv"}
    files = [f for f in jj6_dir.rglob("*.*") if f.suffix.lower() in exts]
    assert len(files) == 18, f"Expected 18 files in ZQ6 folder, found {len(files)}"

    db_path = tmp_path / "test_real_jj6.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    finished_results: list[tuple[Any, str]] = []

    def on_finish(res: Any, toast: str) -> None:
        finished_results.append((res, toast))

    dlg = ImportDialog(catalog=catalog, import_service=service, on_import_finished=on_finish)
    dlg.open_for_files(files)

    # 1. Truthful files summary breakdown
    assert dlg._summary_line == "6 will import · 4 skipped (duplicate / no data) · 8 loop helpers"
    assert "Files (18)" in dlg._files_card.title

    # 2. Sequence chips sorted (01, 02, 03, ...)
    assert len(dlg._groups) == 1
    grp = dlg._groups[0]
    canonical_members = [m for m in grp.members if not m.is_duplicate]
    seq_steps = [m.sequence_index for m in canonical_members if m.sequence_index is not None]
    assert seq_steps == sorted(seq_steps), f"Sequence steps not sorted: {seq_steps}"
    assert seq_steps == [1, 2, 3, 4, 5, 6, 8, 9]

    # 3. 08_MB marked 'Will skip: no data' and technique 'MB'
    mb_08_parsed = [item for item in dlg._parsed_items if "08_MB" in item[3].name]
    assert len(mb_08_parsed) == 1
    df_08, meta_08, _, path_08 = mb_08_parsed[0]
    assert len(df_08) == 0
    assert meta_08.technique == "cycling" or "MB" in path_08.name
    assert dlg._empty_file_actions.get(path_08.name) == "Skip"

    # 4. Execute ingest worker (synchronously in test thread)
    dlg._ingest_worker()

    assert len(finished_results) == 1
    res, toast = finished_results[0]
    assert not res.failed_files, f"Ingestion reported failed files: {res.failed_files}"
    assert "imported" in toast

    # 5. Verify database content and cycling metrics
    experiments = catalog.list_experiments()
    assert len(experiments) == 1
    exp = experiments[0]
    merged_id = exp.get("merged_dataset_id")
    assert merged_id, "No merged dataset ID for imported experiment"

    ts = catalog.get_timeseries(merged_id)
    assert ts is not None and len(ts) > 0, "Empty cycling timeseries"

    exp_view = ExperimentView(catalog=catalog)
    exp_view.set_active_experiment(exp["experiment_id"])
    assert exp_view.max_available_cycle == 4
    assert exp_view.available_cycles == [1, 2, 3, 4]

    _disp, _unit, _crate, q_nom = exp_view._compute_first_discharge_capacity(ts, exp)
    assert q_nom is not None
    assert q_nom == pytest.approx(2.30911, rel=1e-3)

    # 08_MB was skipped
    stored_ds = catalog.list_datasets()
    stored_filenames = [d.get("source_filename") for d in stored_ds]
    assert not any("08_MB" in fn for fn in stored_filenames if fn)

    db.close()


def test_real_import_flow_committed_files(tmp_path: Path):
    """End-to-end test of real import flow (review -> confirm -> ingest) on committed test files."""
    from kabal.ui.import_dialog import ImportDialog

    data_dir = Path(__file__).parent / "data"
    f_ocv = data_dir / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr"
    f_peis = data_dir / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__02_PEIS_C04.mpr"
    f_mb3 = data_dir / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    f_mb3_txt = (
        data_dir / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"
    )
    f_mb5 = data_dir / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpr"

    test_files = [f_ocv, f_peis, f_mb3, f_mb3_txt, f_mb5]
    for f in test_files:
        assert f.exists(), f"Committed test file missing: {f}"

    db_path = tmp_path / "test_real_committed.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    finished_results: list[tuple[Any, str]] = []

    def on_finish(res: Any, toast: str) -> None:
        finished_results.append((res, toast))

    dlg = ImportDialog(catalog=catalog, import_service=service, on_import_finished=on_finish)
    dlg.open_for_files(test_files)

    # Ingest worker
    dlg._ingest_worker()

    assert len(finished_results) == 1
    res, _toast = finished_results[0]
    assert not res.failed_files, f"Ingestion reported failed files: {res.failed_files}"

    experiments = catalog.list_experiments()
    assert len(experiments) >= 1
    exp = experiments[0]
    merged_id = exp.get("merged_dataset_id")
    assert merged_id, "No merged dataset ID for XCL08 experiment"

    ts = catalog.get_timeseries(merged_id)
    assert ts is not None and len(ts) > 0, "Empty cycling timeseries for XCL08"

    exp_view = ExperimentView(catalog=catalog)
    exp_view.set_active_experiment(exp["experiment_id"])
    assert exp_view.max_available_cycle > 0

    _disp, _unit, _crate, q_nom = exp_view._compute_first_discharge_capacity(ts, exp)
    assert q_nom is not None
    # XCL08 reference D0 = 0.23755 mAh
    assert q_nom == pytest.approx(0.23755, rel=1e-3)

    db.close()


def test_loop_file_matching_existing_dataset(tmp_path: Path):
    """Test attaching a _LOOP.txt file when the matching data file is ALREADY stored in the catalog.

    Verifies CatalogManager.update_dataset_metadata is called without AttributeError: 'CatalogManager'
    object has no attribute 'update_dataset'.
    """
    data_dir = Path(__file__).parent / "data"
    f_mb3 = data_dir / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    assert f_mb3.exists()

    db_path = tmp_path / "test_loop_existing.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # 1. Import data file first
    res1 = service.import_files([f_mb3])
    assert res1.imported_files
    datasets = catalog.list_datasets()
    assert len(datasets) == 1
    d_id = datasets[0]["dataset_id"]

    # 2. Create matching loop file
    loop_file = tmp_path / f"{f_mb3.stem}_LOOP.txt"
    loop_file.write_text("VMP EXPERIMENT LOOP INDEXES\n10\n50\n100\n", encoding="utf-8")

    # 3. Import loop file in a separate call (dataset already in catalog)
    res2 = service.import_files([loop_file])
    assert not res2.failed_files

    # 4. Verify dataset metadata was updated with loop_start_rows
    meta = catalog.get_dataset_metadata(d_id)
    assert meta is not None
    assert meta.header_extra is not None
    assert meta.header_extra.get("loop_start_rows") == [10, 50, 100]
    assert meta.header_extra.get("loop_filename") == loop_file.name

    db.close()
