"""Tests for format and technique detection pipeline."""

from pathlib import Path

import pytest

from kabal.core.detect import detect_file_format, detect_technique

DATA_DIR = Path("tests/data")


@pytest.mark.parametrize(
    "filename, expected_format, expected_technique",
    [
        (
            "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt",
            "maccor_txt",
            "cycling",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr",
            "biologic_mpr",
            "ocv",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__02_PEIS_C04.mpr",
            "biologic_mpr",
            "eis",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr",
            "biologic_mpr",
            "cycling",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt",
            "biologic_mpt",
            "cycling",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt",
            "biologic_txt",
            "cycling",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__04_PEIS_C04.mpt",
            "biologic_mpt",
            "eis",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpr",
            "biologic_mpr",
            "cycling",
        ),
        (
            "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt",
            "biologic_mpt",
            "cycling",
        ),
    ],
)
def test_sample_files_detection(filename: str, expected_format: str, expected_technique: str):
    file_path = DATA_DIR / filename
    if not file_path.exists():
        pytest.skip(f"Sample file {filename} not found")

    fmt = detect_file_format(file_path)
    assert fmt == expected_format, f"Format mismatch for {filename}: expected {expected_format}, got {fmt}"

    tech = detect_technique(file_path, detected_format=fmt)
    assert tech == expected_technique, f"Technique mismatch for {filename}: expected {expected_technique}, got {tech}"


def test_txt_classification_signature_distinction():
    """Verify that biologic headerless .txt and maccor .txt are distinguished by content, not extension."""
    bio_txt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"
    maccor_txt = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"

    assert bio_txt.suffix == ".txt"
    assert maccor_txt.suffix == ".txt"

    assert detect_file_format(bio_txt) == "biologic_txt"
    assert detect_file_format(maccor_txt) == "maccor_txt"


def test_every_txt_in_data_dir_classified_as_correct_instrument():
    """Acceptance criteria Phase 1b: every .txt sample in tests/data/ is classified as the correct instrument."""
    txt_files = list(DATA_DIR.glob("*.txt"))
    assert len(txt_files) >= 2, "Expected at least 2 .txt sample files in tests/data"

    for txt_file in txt_files:
        fmt = detect_file_format(txt_file)
        if "PRJ" in txt_file.name:
            assert fmt == "maccor_txt", f"Expected maccor_txt for {txt_file.name}, got {fmt}"
        elif "SES" in txt_file.name or "MB" in txt_file.name:
            assert fmt == "biologic_txt", f"Expected biologic_txt for {txt_file.name}, got {fmt}"
        else:
            assert fmt in ("maccor_txt", "biologic_txt"), f"Unrecognized format {fmt} for {txt_file.name}"
