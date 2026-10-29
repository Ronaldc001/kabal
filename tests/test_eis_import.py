"""Unit tests for Phase 9a Item 2: PEIS import, multi-spectra splitting, contextual column mapping, and empty PEIS handling."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.parsers import parse_file
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService

DATA_DIR = Path("tests/data")
OCV_MPR = DATA_DIR / "mpr_settings" / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_01_OCV_C10.mpr"
PEIS_MPR = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__02_PEIS_C04.mpr"
PEIS_MPT = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__04_PEIS_C04.mpt"
PEIS_COMPANION_MPR = (
    DATA_DIR
    / "local_mpr"
    / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__04_PEIS_C04.mpr"
)
EMPTY_PEIS_MPR = (
    DATA_DIR / "local_mpr" / "1-1M V2S3 Li2S" / "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_09_PEIS_C10.mpr"
)


def test_column_map_reconciliation_174_177_vs_step_0():
    """Verify reconciliation of column IDs 174-177 between Step 0 (OCV/GCPL) and PEIS."""
    import galvani.BioLogic as bl

    # ID 174 in default galvani is <Ewe>/V
    assert bl.VMPdata_colID_dtype_map[174][0] == "<Ewe>/V"

    # Contextual check: non-PEIS column list without PEIS keys (32, 33, 34) keeps 174 as <Ewe>/V
    from kabal.core.parsers.biologic_mpr import _contextual_vmp_dtype_from_colIDs

    dtype_non_eis, _ = _contextual_vmp_dtype_from_colIDs([4, 174])
    assert "time/s" in dtype_non_eis.names
    assert "<Ewe>/V" in dtype_non_eis.names
    assert "Phase(Zwe-ce)/deg" not in dtype_non_eis.names

    # Contextual check: PEIS column list with ID 32 context-switches 174-177 and 215 correctly
    dtype_eis, _ = _contextual_vmp_dtype_from_colIDs([32, 37, 38, 77, 174, 175, 176, 177, 215])
    assert "freq/Hz" in dtype_eis.names
    assert "Re(Z)/Ohm" in dtype_eis.names
    assert "-Im(Z)/Ohm" in dtype_eis.names
    assert "<Ewe>/V" in dtype_eis.names
    assert "Phase(Zwe-ce)/deg" in dtype_eis.names
    assert "|Zwe-ce|/Ohm" in dtype_eis.names
    assert "Re(Zwe-ce)/Ohm" in dtype_eis.names
    assert "-Im(Zwe-ce)/Ohm" in dtype_eis.names
    assert "<Ece>/V" in dtype_eis.names

    # Verify global map remains clean after contextual call
    assert bl.VMPdata_colID_dtype_map[174][0] == "<Ewe>/V"


def test_point_by_point_mpr_vs_mpt():
    """Numerical equivalence test between companion PEIS .mpr and .mpt files."""
    if not PEIS_MPT.exists():
        pytest.skip(f"Companion MPT not found: {PEIS_MPT}")
    if not PEIS_COMPANION_MPR.exists():
        pytest.skip(f"Companion MPR not found: {PEIS_COMPANION_MPR}")

    _, meta_mpr, _ = parse_file(PEIS_COMPANION_MPR)
    _, meta_mpt, _ = parse_file(PEIS_MPT)

    assert meta_mpr.eis_spectra is not None
    assert meta_mpt.eis_spectra is not None
    assert len(meta_mpr.eis_spectra) == len(meta_mpt.eis_spectra) == 3

    for idx in range(3):
        spec_r, df_r = meta_mpr.eis_spectra[idx]
        spec_t, df_t = meta_mpt.eis_spectra[idx]

        assert spec_r.point_count == spec_t.point_count == 205
        assert len(df_r) == len(df_t) == 205

        # Re(Z) and -Im(Z) must match to machine precision
        re_diff = np.max(np.abs(df_r["z_re_Ohm"].to_numpy() - df_t["z_re_Ohm"].to_numpy()))
        im_diff = np.max(np.abs(df_r["minus_z_im_Ohm"].to_numpy() - df_t["minus_z_im_Ohm"].to_numpy()))
        assert re_diff == pytest.approx(0.0, abs=1e-5), f"Re(Z) mismatch in sweep {idx}: {re_diff}"
        assert im_diff == pytest.approx(0.0, abs=1e-5), f"-Im(Z) mismatch in sweep {idx}: {im_diff}"

        # Frequency relative tolerance
        freq_rel_diff = np.max(
            np.abs(df_r["freq_Hz"].to_numpy() - df_t["freq_Hz"].to_numpy()) / df_t["freq_Hz"].to_numpy()
        )
        assert freq_rel_diff < 1e-4, f"Frequency mismatch in sweep {idx}: {freq_rel_diff}"


def test_phase_sign_and_derived_accuracy(tmp_path: Path):
    """Test EIS phase sign convention (capacitive is negative) and derived |Z|/phase accuracy."""
    import galvani

    if not PEIS_MPR.exists():
        pytest.skip(f"PEIS MPR not found: {PEIS_MPR}")

    # Read raw galvani record array
    mpr = galvani.MPRfile(str(PEIS_MPR))
    raw = mpr.data
    re_z = raw["Re(Z)/Ohm"].astype(np.float32)
    minus_im_z = raw["-Im(Z)/Ohm"].astype(np.float32)
    raw_mod = raw["|Z|/Ohm"].astype(np.float32)
    raw_phase = raw["Phase(Z)/deg"].astype(np.float32)

    # 1. Sign check: capacitive impedance (-Z'' > 0) has negative phase
    cap_mask = (minus_im_z > 0) & (re_z > 0)
    assert np.any(cap_mask), "Expected capacitive data points in sample spectrum"
    assert (raw_phase[cap_mask] < 0).all(), "Capacitive phase must be negative"

    # 2. Derived accuracy in catalog: check formula matches BioLogic raw data within float32 tolerance
    db_path = tmp_path / "phase_test.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    srv = ImportService(db, cat)

    res = srv.import_files([PEIS_MPR])
    assert len(res.imported_files) == 1
    exp_id = res.imported_experiment_ids[0]

    specs = cat.get_experiment_eis_spectra(exp_id)
    assert len(specs) == 1
    pts = cat.get_eis_points(specs[0].spectrum_id)

    # Compare derived columns
    mod_diff = np.max(np.abs(pts["z_mod_Ohm"].to_numpy() - raw_mod))
    phase_diff = np.max(np.abs(pts["phase_deg"].to_numpy() - raw_phase))

    assert mod_diff < 1e-4, f"Derived |Z| differs from BioLogic stored: {mod_diff}"
    assert phase_diff < 1e-4, f"Derived phase differs from BioLogic stored: {phase_diff}"

    db.close()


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
