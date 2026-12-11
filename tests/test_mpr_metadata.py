"""Tests for EC-Lab .mpr metadata extraction (Phase 8e.2).

Acceptance criteria:
1. Extract active mass, characteristic mass, electrode area, and battery capacity
   from VMP settings module.
2. Validation: module shortname, version guard (version 0), structural text alignment checks,
   and plausibility ranges (reject NaN/inf/<=0). Clean refusal without guessing.
3. Mass logic: active mass from 'Mass of active material', characteristic mass stored separately.
   If both exist and differ by > 0.1%, generate AMBER warning. If match, no warning.
4. Battery capacity -> nominal_capacity_mAh and theoretical_capacity_mAh_g.
5. Comments block is never parsed for numerical values (e.g. composite mass).
6. Cross-check against twin .mpt headers for all test pairs.
"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest

from kabal.core.parsers.biologic_mpr import (
    extract_mpr_vmp_settings,
    parse_biologic_mpr,
)
from kabal.core.parsers.biologic_mpt import parse_biologic_mpt

DATA_DIR = Path("tests/data")
MPR_SETTINGS_DIR = DATA_DIR / "mpr_settings"
LOCAL_MPR_DIR = DATA_DIR / "local_mpr"


def _parse_mps_values(mps_path: Path) -> dict[str, float]:
    """Parse reference values from EC-Lab .mps settings file."""
    content = mps_path.read_text(encoding="latin1")
    values = {}
    for line in content.splitlines():
        line = line.strip()
        if line.startswith("Mass of active material :"):
            val_str = line.split(":")[1].replace("mg", "").strip().replace(",", ".")
            values["active_mass_mg"] = float(val_str)
        elif line.startswith("Characteristic mass :"):
            val_str = line.split(":")[1].replace("mg", "").strip().replace(",", ".")
            values["characteristic_mass_mg"] = float(val_str)
        elif line.startswith("Battery capacity :"):
            val_str = line.split(":")[1].replace("mA.h", "").strip().replace(",", ".")
            values["battery_capacity_mAh"] = float(val_str)
        elif line.startswith("Electrode surface area :"):
            val_str = line.split(":")[1].split("cm")[0].strip().replace(",", ".")
            values["area_cm2"] = float(val_str)
    return values


@pytest.mark.parametrize(
    ("mps_name", "mpr_name"),
    [
        (
            "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01.mps",
            "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_01_OCV_C10.mpr",
        ),
        (
            "2026_9_16_Cyc_b22_1-3M_V2S3-Li2S_0p05C_ZQ6_.mps",
            "2026_9_16_Cyc_b22_1-3M_V2S3-Li2S_0p05C_ZQ6__01_OCV_C13.mpr",
        ),
        (
            "2026_9_16_Cyc_b23_1-8M_V2S3-Li2S_0p05C_T02.mps",
            "2026_9_16_Cyc_b23_1-8M_V2S3-Li2S_0p05C_T02_01_OCV_C14.mpr",
        ),
    ],
)
def test_mpr_settings_match_reference_mps(mps_name: str, mpr_name: str):
    """Verify that settings extracted from .mpr match reference .mps files."""
    mps_path = MPR_SETTINGS_DIR / mps_name
    mpr_path = MPR_SETTINGS_DIR / mpr_name

    if not mps_path.exists() or not mpr_path.exists():
        pytest.skip(f"Test files {mps_name} or {mpr_name} not found")

    mps_vals = _parse_mps_values(mps_path)
    assert "active_mass_mg" in mps_vals
    assert "characteristic_mass_mg" in mps_vals
    assert "area_cm2" in mps_vals
    assert "battery_capacity_mAh" in mps_vals

    extracted, warnings = extract_mpr_vmp_settings(mpr_path)
    assert extracted is not None
    assert warnings == []

    assert pytest.approx(extracted["active_mass_mg"], rel=1e-4) == mps_vals["active_mass_mg"]
    assert pytest.approx(extracted["characteristic_mass_mg"], rel=1e-4) == mps_vals["characteristic_mass_mg"]
    assert pytest.approx(extracted["area_cm2"], rel=1e-4) == mps_vals["area_cm2"]
    assert pytest.approx(extracted["battery_capacity_mAh"], rel=1e-4) == mps_vals["battery_capacity_mAh"]

    # Also test high-level parse_biologic_mpr
    _df, meta, _ = parse_biologic_mpr(mpr_path)
    assert pytest.approx(meta.active_mass_g, rel=1e-4) == mps_vals["active_mass_mg"] / 1000.0
    assert pytest.approx(meta.characteristic_mass_g, rel=1e-4) == mps_vals["characteristic_mass_mg"] / 1000.0
    assert pytest.approx(meta.area_cm2, rel=1e-4) == mps_vals["area_cm2"]
    assert pytest.approx(meta.nominal_capacity_mAh, rel=1e-4) == mps_vals["battery_capacity_mAh"]


def test_mpr_settings_ses08_extraction_and_comment_integrity():
    """Verify XCL08 metadata extraction, twin .mpt cross-check, and comments block not parsed."""
    mpr_path = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    mpt_path = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"

    if not mpr_path.exists() or not mpt_path.exists():
        pytest.skip("XCL08 sample files not found")

    extracted, warnings = extract_mpr_vmp_settings(mpr_path)
    assert extracted is not None
    assert warnings == []

    assert pytest.approx(extracted["active_mass_mg"], rel=1e-4) == 4.928
    assert pytest.approx(extracted["characteristic_mass_mg"], rel=1e-4) == 4.928
    assert pytest.approx(extracted["area_cm2"], rel=1e-4) == 0.785
    assert pytest.approx(extracted["battery_capacity_mAh"], rel=1e-4) == 3.699
    assert extracted["electrode_material"].endswith(" 1:1M V2S3:Li2S")  # free text read verbatim from the real file
    assert extracted["reference_electrode"] == "(unspecified)"
    assert "COMPOSITE MASS 5,76mg" in extracted["comment"]

    # Cross-check with .mpt
    _, mpt_meta, _ = parse_biologic_mpt(mpt_path)
    assert pytest.approx(extracted["active_mass_g"], rel=1e-4) == mpt_meta.active_mass_g
    assert pytest.approx(extracted["area_cm2"], rel=1e-4) == mpt_meta.area_cm2
    assert pytest.approx(extracted["battery_capacity_mAh"], rel=1e-4) == mpt_meta.nominal_capacity_mAh

    # Verify comments block was NOT parsed into composite_mass_g (PRD rule)
    _df, meta, _ = parse_biologic_mpr(mpr_path)
    assert meta.composite_mass_g is None
    assert meta.active_mass_g == pytest.approx(0.004928, rel=1e-4)


def test_mass_discrepancy_warning_and_plausibility():
    """Test mass discrepancy detection (>0.1%) and plausibility bounds."""
    mpr_path = MPR_SETTINGS_DIR / "2026_9_16_Cyc_b23_1-8M_V2S3-Li2S_0p05C_T02_01_OCV_C14.mpr"
    if not mpr_path.exists():
        pytest.skip("mpr file not found")

    raw_bytes = mpr_path.read_bytes()

    # Locate VMP Set module payload in binary
    idx = raw_bytes.find(b"MODULEVMP Set   ")
    assert idx != -1

    # Offset to data payload:
    # "MODULE" (6) + header (59 bytes) = 65 bytes after idx
    payload_start = idx + 6 + 59

    # 1. Test differing masses: active = 5.0 mg, char = 6.0 mg (diff > 0.1%)
    modified = bytearray(raw_bytes)
    struct.pack_into("<f", modified, payload_start + 263, 5.0)
    struct.pack_into("<f", modified, payload_start + 588, 6.0)

    extracted, warnings = extract_mpr_vmp_settings(io.BytesIO(modified))
    assert extracted is not None
    assert pytest.approx(extracted["active_mass_mg"], rel=1e-4) == 5.0
    assert pytest.approx(extracted["characteristic_mass_mg"], rel=1e-4) == 6.0
    assert any("File masses differ: active 5 mg vs characteristic 6 mg" in w for w in warnings)

    # 2. Test matching masses: active = 5.0 mg, char = 5.002 mg (diff = 0.04% <= 0.1%)
    modified2 = bytearray(raw_bytes)
    struct.pack_into("<f", modified2, payload_start + 263, 5.0)
    struct.pack_into("<f", modified2, payload_start + 588, 5.002)
    extracted2, warnings2 = extract_mpr_vmp_settings(io.BytesIO(modified2))
    assert extracted2 is not None
    assert not any("File masses differ" in w for w in warnings2)

    # 3. Test out-of-range mass (< 0.01 mg)
    modified3 = bytearray(raw_bytes)
    struct.pack_into("<f", modified3, payload_start + 263, 0.005)
    extracted3, warnings3 = extract_mpr_vmp_settings(io.BytesIO(modified3))
    assert extracted3["active_mass_g"] is None
    assert any("outside plausibility range" in w for w in warnings3)

    # 4. Test NaN mass
    modified4 = bytearray(raw_bytes)
    struct.pack_into("<f", modified4, payload_start + 263, float("nan"))
    extracted4, warnings4 = extract_mpr_vmp_settings(io.BytesIO(modified4))
    assert extracted4["active_mass_g"] is None
    assert any("Active mass is non-positive or NaN" in w for w in warnings4)

    # 5. Test out-of-range area (> 100 cm2)
    modified5 = bytearray(raw_bytes)
    struct.pack_into("<f", modified5, payload_start + 529, 150.0)
    extracted5, warnings5 = extract_mpr_vmp_settings(io.BytesIO(modified5))
    assert extracted5["area_cm2"] is None
    assert any("Electrode area" in w and "outside plausibility range" in w for w in warnings5)

    # 6. Test out-of-range capacity (0 or negative)
    modified6 = bytearray(raw_bytes)
    struct.pack_into("<f", modified6, payload_start + 604, -1.0)
    extracted6, warnings6 = extract_mpr_vmp_settings(io.BytesIO(modified6))
    assert extracted6["battery_capacity_mAh"] is None
    assert any("Battery capacity is non-positive or NaN" in w for w in warnings6)


def test_unsupported_version_cleanly_refused():
    """Verify that an unsupported VMP Set module version is refused cleanly without guessing."""
    mpr_path = MPR_SETTINGS_DIR / "2026_9_16_Cyc_b23_1-8M_V2S3-Li2S_0p05C_T02_01_OCV_C14.mpr"
    if not mpr_path.exists():
        pytest.skip("mpr file not found")

    raw_bytes = mpr_path.read_bytes()
    idx = raw_bytes.find(b"MODULEVMP Set   ")
    assert idx != -1

    # In VMPmodule_hdr_v2:
    # shortname: 10, longname: 25, max_length: 4, length: 4, version: 4 (starts at offset 10 + 25 + 4 + 4 = 43)
    version_offset = idx + 6 + 43
    modified = bytearray(raw_bytes)
    struct.pack_into("<I", modified, version_offset, 99)  # version 99

    extracted, warnings = extract_mpr_vmp_settings(io.BytesIO(modified))
    assert extracted is None
    assert any("Unsupported VMP Set module version 99" in w for w in warnings)


def test_structural_failure_cleanly_refused():
    """Verify that corrupted text string lengths at alignment offsets refuse extraction cleanly."""
    mpr_path = MPR_SETTINGS_DIR / "2026_9_16_Cyc_b23_1-8M_V2S3-Li2S_0p05C_T02_01_OCV_C14.mpr"
    if not mpr_path.exists():
        pytest.skip("mpr file not found")

    raw_bytes = mpr_path.read_bytes()
    idx = raw_bytes.find(b"MODULEVMP Set   ")
    assert idx != -1
    payload_start = idx + 6 + 59

    # Corrupt material length prefix at offset 286 to 250 (> 128)
    modified = bytearray(raw_bytes)
    modified[payload_start + 286] = 250

    extracted, warnings = extract_mpr_vmp_settings(io.BytesIO(modified))
    assert extracted is None
    assert any("Structural alignment failed: invalid material length prefix" in w for w in warnings)


@pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present")
def test_all_local_mpr_files_metadata_extraction():
    """Iterate over all .mpr files in local_mpr; assert successful extraction and consistency."""
    mpr_files = sorted(LOCAL_MPR_DIR.rglob("*.mpr"))
    assert len(mpr_files) > 0

    for mpr_path in mpr_files:
        extracted, warnings = extract_mpr_vmp_settings(mpr_path)
        assert extracted is not None, f"Failed extraction for {mpr_path}"
        assert extracted["active_mass_g"] is not None, f"Missing active mass in {mpr_path}"
        assert extracted["characteristic_mass_g"] is not None, f"Missing characteristic mass in {mpr_path}"
        assert extracted["area_cm2"] is not None, f"Missing area in {mpr_path}"
        assert extracted["battery_capacity_mAh"] is not None, f"Missing battery capacity in {mpr_path}"
        assert warnings == [], f"Unexpected warnings for {mpr_path}: {warnings}"

        # If a twin .mpt exists in the same folder, cross check
        twin_mpt = mpr_path.with_suffix(".mpt")
        if twin_mpt.exists():
            _, mpt_meta, _ = parse_biologic_mpt(twin_mpt)
            assert pytest.approx(extracted["active_mass_g"], rel=1e-4) == mpt_meta.active_mass_g
            assert pytest.approx(extracted["area_cm2"], rel=1e-4) == mpt_meta.area_cm2
            assert pytest.approx(extracted["battery_capacity_mAh"], rel=1e-4) == mpt_meta.nominal_capacity_mAh
