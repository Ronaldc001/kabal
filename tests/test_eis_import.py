"""Unit tests for Phase 9a Item 2: PEIS import, multi-spectra splitting, contextual column mapping, and empty PEIS handling."""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.parsers import parse_file
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService

DATA_DIR = Path("tests/data")
OCV_MPR = DATA_DIR / "mpr_settings" / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_01_OCV_C10.mpr"
PEIS_MPR = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__02_PEIS_C04.mpr"
PEIS_MPT = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__04_PEIS_C04.mpt"
EMPTY_PEIS_MPR = DATA_DIR / "local_mpr" / "1-1M V2S3 Li2S" / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_09_PEIS_C10.mpr"


def test_contextual_column_174_mapping():
    """Verify that OCV parsing and PEIS parsing coexist without column 174 conflict."""
    # 1. Parse OCV file (uses column 174 as <Ewe>/V)
    df_ocv, meta_ocv, _ = parse_file(OCV_MPR)
    assert meta_ocv.technique == "ocv"
    assert len(df_ocv) > 0
    assert (df_ocv["voltage_V"] > 0).all()

    # 2. Parse PEIS file (uses column 174 as Phase(Zwe-ce)/deg and 32 as freq/Hz)
    _, meta_peis, _ = parse_file(PEIS_MPR)
    assert meta_peis.technique == "peis"
    assert meta_peis.eis_spectra is not None
    assert len(meta_peis.eis_spectra) == 1
    spec, pts_df = meta_peis.eis_spectra[0]
    assert spec.point_count == 205
    assert len(pts_df) == 205
    assert "freq_Hz" in pts_df.columns
    assert "z_re_Ohm" in pts_df.columns
    assert "minus_z_im_Ohm" in pts_df.columns

    # 3. Parse OCV again to verify column map was safely restored
    df_ocv2, meta_ocv2, _ = parse_file(OCV_MPR)
    assert meta_ocv2.technique == "ocv"
    assert len(df_ocv2) == len(df_ocv)


def test_peis_mpt_multi_spectra_splitting():
    """Verify that multi-sweep PEIS .mpt files are split per loop/cycle into distinct spectra."""
    if not PEIS_MPT.exists():
        pytest.skip(f"MPT test file not found: {PEIS_MPT}")

    _, meta, _ = parse_file(PEIS_MPT)
    assert meta.technique == "peis"
    assert meta.eis_spectra is not None
    assert len(meta.eis_spectra) == 3

    cycles = [s[0].cycle for s in meta.eis_spectra]
    assert cycles == [1, 2, 3]

    for idx, (spec, pts_df) in enumerate(meta.eis_spectra):
        assert spec.spectrum_index == idx
        assert spec.point_count == 205
        assert len(pts_df) == 205
        assert pytest.approx(spec.freq_min_Hz, abs=0.01) == 0.05
        assert pytest.approx(spec.freq_max_Hz, rel=0.01) == 7e6


def test_import_peis_service_and_empty_skip(tmp_path: Path):
    """Test importing PEIS files, linking to experiment, and cleanly skipping empty PEIS files."""
    db_path = tmp_path / "peis_import.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    files_to_import = [PEIS_MPR, PEIS_MPT]
    if EMPTY_PEIS_MPR.exists():
        files_to_import.append(EMPTY_PEIS_MPR)

    res = service.import_files(files_to_import)

    # Verify summary: 2 imported, 1 skipped (if empty file present), 0 failed
    expected_skipped = 1 if EMPTY_PEIS_MPR.exists() else 0
    assert len(res.imported_files) == 2
    assert len(res.skipped_files) == expected_skipped
    assert len(res.failed_files) == 0

    if expected_skipped > 0:
        assert any("empty" in w.lower() for w in res.warnings)

    # Verify experiments and spectra in database
    assert len(res.imported_experiment_ids) == 1
    exp_id = res.imported_experiment_ids[0]

    spectra = catalog.get_experiment_eis_spectra(exp_id)
    assert len(spectra) == 4  # 1 from MPR + 3 from MPT

    for spec in spectra:
        pts = catalog.get_eis_points(spec.spectrum_id)
        assert len(pts) == 205
        assert "z_mod_Ohm" in pts.columns
        assert "phase_deg" in pts.columns
        assert (pts["freq_Hz"] >= 0.04).all()

    # Exact re-import should skip files cleanly
    res_reimport = service.import_files([PEIS_MPR])
    assert len(res_reimport.imported_files) == 0
    assert len(res_reimport.skipped_files) == 1
    assert len(res_reimport.failed_files) == 0

    db.close()
