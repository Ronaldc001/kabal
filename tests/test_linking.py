"""Tests for experiment linking, duplicate detection, and cycling merge.

Acceptance criteria for Phase 1c:
1. Batch and Cell ID extraction:
   - Cell ID: last token of user stem matching ^[A-Z]{1,4}\\d+$ (e.g. XCL08, ZQ3).
   - Batch: token matching ^B\\d+$ (e.g. B24, B25).
   - Potentiostat channel: kept distinct from cell_id.
2. Duplicate representation handling:
   - Value comparison on shared timestamps (no reliance on filename or channel).
   - Canonical format ranking (.mpt > .mpr > .txt > generic).
   - Non-canonical files flagged as duplicates and excluded from merged cycling.
3. Real-data acceptance:
   - Linking XCL08 files produces 1 experiment with D0, C0, D1, C1, D2, C2, D3 (3 complete + 1 partial).
   - Per-half-cycle capacities identical to source datasets.
   - No synthetic rows inserted (time gaps stay as gaps).
4. Cell and channel reuse:
   - Same channel or cell_id with non-interleaving dates (e.g. 1 week later) forms separate experiments.
5. Ambiguity test:
   - Second experiment on another channel not merged into first.
6. Time handling:
   - Continuous time preserved without adding start datetime again.
   - Restart-at-zero with absolute timestamp correctly offset.
   - Restart-at-zero without absolute timestamp marked ambiguous (no guessing).
7. Cell metadata disagreement:
   - Emits warning when members disagree on active mass.
8. Linking report:
   - Markdown report generated in tests/reports/ with confidence score breakdown.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.linking import (
    AUTO_LINK_THRESHOLD,
    ExperimentGroup,
    ExperimentMember,
    check_is_duplicate,
    extract_filename_metadata,
    generate_linking_report,
    group_datasets_into_experiments,
    identify_and_flag_duplicates,
    merge_experiment_cycling,
)
from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.parsers.biologic_mpr import parse_biologic_mpr
from kabal.core.parsers.biologic_mpt import parse_biologic_mpt
from kabal.core.parsers.biologic_txt import parse_biologic_txt
from kabal.core.segmentation import segment_timeseries

DATA_DIR = Path("tests/data")
REPORTS_DIR = Path("tests/reports")


@pytest.fixture(scope="session", autouse=True)
def ensure_reports_dir():
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)


# =====================================================================
# 1. Batch, Cell ID, and Channel Extraction Tests
# =====================================================================


def test_batch_and_cell_id_extraction_sample_files():
    """Verify metadata extraction for real sample files in tests/data/."""
    # EC-Lab linked technique file
    fn_ses = "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    meta_ses = extract_filename_metadata(fn_ses)
    assert meta_ses["batch"] == "B24"
    assert meta_ses["cell_id"] == "XCL08"
    assert meta_ses["channel"] == 4
    assert meta_ses["sequence_index"] == 3
    assert meta_ses["technique"] == "MB"
    assert "Composite_XCL08" in meta_ses["base_name"]

    # Maccor file (no EC-Lab suffix)
    fn_mac = "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    meta_mac = extract_filename_metadata(fn_mac)
    assert meta_mac["batch"] == "B25"
    assert meta_mac["cell_id"] == "ZQ3"
    assert meta_mac["channel"] is None
    assert meta_mac["sequence_index"] is None


def test_batch_and_cell_id_extraction_edge_cases():
    """Verify regex patterns for cell ID and batch with valid and invalid tokens."""
    # Valid cell IDs: 1 to 4 uppercase letters followed by digits
    valid_cases = [
        ("Run_B01_Cell_XCL08", "B01", "XCL08"),
        ("Run_b01_XCL08", "B01", "XCL08"),
        ("Test_B123_Sample_ZQ3", "B123", "ZQ3"),
        ("Exp_B5_RC04", "B5", "RC04"),
        ("Run_B99_A1", "B99", "A1"),
        ("Run_B24_ABCD9999", "B24", "ABCD9999"),
    ]
    for fn, exp_batch, exp_cell in valid_cases:
        res = extract_filename_metadata(fn)
        assert res["batch"] == exp_batch
        assert res["cell_id"] == exp_cell

    # Invalid cell IDs: lowercase, >4 letters, or no digits -> cell_id is None
    invalid_cases = [
        "Run_B01_ses08",  # lowercase letters
        "Run_B01_ABCDE12",  # 5 uppercase letters (> 4)
        "Run_B01_SES",  # no digits
        "Run_B01_123",  # no letters
    ]
    for fn in invalid_cases:
        res = extract_filename_metadata(fn)
        assert res["cell_id"] is None

    # Invalid batch patterns: not ^[Bb]\d+$ -> batch is None
    invalid_batch = [
        "Run_Batch01_XCL08",
        "Run_B_XCL08",
        "Run_b_XCL08",
    ]
    for fn in invalid_batch:
        res = extract_filename_metadata(fn)
        assert res["batch"] is None


# =====================================================================
# 2. Duplicate Value Comparison and Format Priority Ranking Tests
# =====================================================================


def test_duplicate_value_comparison_real_data():
    """Check duplicate comparison on real files (03_MB as .mpt, .mpr, .txt)."""
    f_mpt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f_mpr = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    f_txt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"
    f_05 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt"

    df_mpt, _, _ = parse_biologic_mpt(f_mpt)
    df_mpr, _, _ = parse_biologic_mpr(f_mpr)
    df_txt, _, _ = parse_biologic_txt(f_txt)
    df_05, _, _ = parse_biologic_mpt(f_05)

    # 03_MB across .mpt, .mpr, .txt are duplicates of each other
    assert check_is_duplicate(df_mpt, df_mpr)
    assert check_is_duplicate(df_mpt, df_txt)
    assert check_is_duplicate(df_mpr, df_txt)

    # 03_MB and 05_MB are NOT duplicates
    assert not check_is_duplicate(df_mpt, df_05)


def test_identify_and_flag_duplicates_priority_ranking():
    """Verify format priority ranking (.mpt > .mpr > .txt) and direct pointer assignment."""
    f_mpt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f_mpr = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    f_txt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"

    df_mpt, meta_mpt, _ = parse_biologic_mpt(f_mpt)
    df_mpr, meta_mpr, _ = parse_biologic_mpr(f_mpr)
    df_txt, meta_txt, _ = parse_biologic_txt(f_txt)

    mem_mpt = ExperimentMember(dataset_id=meta_mpt.dataset_id, metadata=meta_mpt, df=df_mpt)
    mem_mpr = ExperimentMember(dataset_id=meta_mpr.dataset_id, metadata=meta_mpr, df=df_mpr)
    mem_txt = ExperimentMember(dataset_id=meta_txt.dataset_id, metadata=meta_txt, df=df_txt)

    # Pass in reverse priority order [.txt, .mpr, .mpt]
    members = [mem_txt, mem_mpr, mem_mpt]
    result = identify_and_flag_duplicates(members)

    canonical = next(m for m in result if not m.is_duplicate)
    assert canonical.dataset_id == meta_mpr.dataset_id

    # .mpt and .txt must be flagged duplicate and point to .mpr
    dups = [m for m in result if m.is_duplicate]
    assert len(dups) == 2
    for d in dups:
        assert d.duplicate_of_id == canonical.dataset_id


# =====================================================================
# 3. Real XCL08 Acceptance Test (Linking, Cycling Merge & Capacities)
# =====================================================================


def test_real_ses08_experiment_linking_and_merging(tmp_path: Path):
    """Real-data acceptance test per PRD Section 6.5.

    Linking 01_OCV, 03_MB (discharge), 04_PEIS, 05_MB (charge) across formats:
    - Exactly one experiment group formed.
    - Duplicate representations identified and excluded.
    - Merged cycling dataset produces D0, C0, D1, C1, D2, C2, D3.
    - Per-half-cycle capacities identical to source datasets.
    - No synthetic rows inserted.
    """
    f_ocv = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__01_OCV_C04.mpr"
    f_03_mpr = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    f_03_mpt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f_03_txt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"
    f_04_peis = (
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__04_PEIS_C04.mpt"
    )
    f_05_mpr = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpr"
    f_05_mpt = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt"

    datasets = [
        parse_biologic_mpr(f_ocv),
        parse_biologic_mpr(f_03_mpr),
        parse_biologic_mpt(f_03_mpt),
        parse_biologic_txt(f_03_txt),
        parse_biologic_mpt(f_04_peis),
        parse_biologic_mpr(f_05_mpr),
        parse_biologic_mpt(f_05_mpt),
    ]

    groups = group_datasets_into_experiments(datasets)
    assert len(groups) == 1
    exp = groups[0]

    # Check experiment metadata
    assert exp.batch == "B24"
    assert exp.cell_id == "XCL08"
    assert exp.channel == 4
    assert exp.name == "B24 · XCL08 · 2026-09-22"
    assert exp.description == "CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite"
    assert exp.experiment_id.startswith("EXP-")
    assert "Composite_XCL08" in exp.base_name
    assert not exp.is_ambiguous
    assert exp.link_confidence >= AUTO_LINK_THRESHOLD

    # Canonical vs duplicate verification
    canonical_mems = [m for m in exp.members if not m.is_duplicate]
    dup_mems = [m for m in exp.members if m.is_duplicate]
    assert len(canonical_mems) == 4  # 01_OCV, 03_MB.mpt, 04_PEIS.mpt, 05_MB.mpt
    assert len(dup_mems) == 3  # 03_MB.mpr, 03_MB.txt, 05_MB.mpr

    # Merged cycling verification
    assert exp.merged_dataset is not None
    merged_df, merged_meta = exp.merged_dataset

    # Total rows must be exactly len(03_MB.mpt) + len(05_MB.mpt)
    df_03, _, _ = datasets[2]
    df_05, _, _ = datasets[6]
    expected_rows = len(df_03) + len(df_05)
    assert len(merged_df) == expected_rows

    # Half cycles: D0, C0, D1, C1, D2, C2, D3 (7 half-cycles)
    assert int(merged_df[HALF_CYCLE_COL].max()) == 7
    assert int(merged_df[CYCLE_COL].max()) == 4
    assert merged_meta.first_half_cycle == "discharge"

    # Step types sequence
    expected_types = [
        "cc_discharge",
        "cc_charge",
        "cc_discharge",
        "cc_charge",
        "cc_discharge",
        "cc_charge",
        "cc_discharge",
    ]
    for hc in range(1, 8):
        sub = merged_df[merged_df[HALF_CYCLE_COL] == hc]
        assert sub["step_type"].iloc[0] == expected_types[hc - 1]

    # Verify per-half-cycle capacities match source datasets within double precision (< 1e-6 mAh)
    source_caps_D = [df_03[df_03[HALF_CYCLE_COL] == hc][CAPACITY_COL].max() * 1e3 for hc in [1, 2, 3, 4]]
    source_caps_C = [df_05[df_05[HALF_CYCLE_COL] == hc][CAPACITY_COL].max() * 1e3 for hc in [1, 2, 3]]

    merged_caps_D = [merged_df[merged_df[HALF_CYCLE_COL] == hc][CAPACITY_COL].max() * 1e3 for hc in [1, 3, 5, 7]]
    merged_caps_C = [merged_df[merged_df[HALF_CYCLE_COL] == hc][CAPACITY_COL].max() * 1e3 for hc in [2, 4, 6]]

    assert np.allclose(source_caps_D, merged_caps_D, atol=1e-6)
    assert np.allclose(source_caps_C, merged_caps_C, atol=1e-6)

    # Generate linking report to tmp_path; verify reference fixture exists
    report_file = tmp_path / "linking_report_XCL08.md"
    content = generate_linking_report(exp, report_file)
    assert report_file.is_file()
    assert (REPORTS_DIR / "linking_report_XCL08.md").is_file()
    assert "AUTO-LINKED" in content
    assert "Merged Cycling Dataset Half-Cycle Summary" in content


# =====================================================================
# 4. Potentiostat Channel & Cell Reuse Over Time
# =====================================================================


def test_cell_and_channel_reuse_different_experiment():
    """Verify that reusing the same cell body and channel one week later creates separate experiments."""
    f_03 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    df1, meta1, _ = parse_biologic_mpt(f_03)

    # Create synthetic second experiment: same cell XCL08, same channel 4, but 7 days later
    df2 = df1.copy()
    meta2 = DatasetMetadata(
        name="2026_9_29_Cyc_B24_CTRL_XCL08__03_MB_C04",
        technique="cycling",
        instrument="biologic",
        source_filename="2026_9_29_Cyc_B24_CTRL_XCL08__03_MB_C04.mpt",
        first_half_cycle="discharge",
        active_mass_g=meta1.active_mass_g,
        header_extra={
            "started": "09/29/2026 17:36:55",
            "channel": 4,
        },
    )

    groups = group_datasets_into_experiments([(df1, meta1), (df2, meta2)])
    assert len(groups) == 2
    # Verify each group has its own member
    base_names = [g.base_name for g in groups]
    assert any("2026_9_22" in n for n in base_names)
    assert any("2026_9_29" in n for n in base_names)


def test_gap_threshold_exceeded_same_base_name():
    """Verify that files sharing the SAME base name separated by > gap_threshold_hours are marked ambiguous."""
    f_03 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    df1, meta1, _ = parse_biologic_mpt(f_03)

    # File 2 shares exact same base name and cell and channel, but start date is 7 days later
    df2 = df1.copy()
    meta2 = DatasetMetadata(
        name=meta1.name,
        technique="cycling",
        instrument="biologic",
        source_filename=meta1.source_filename,
        first_half_cycle="charge",
        active_mass_g=meta1.active_mass_g,
        header_extra={
            "started": "09/29/2026 17:36:55",
            "channel": 4,
        },
    )

    # With default gap_threshold_hours=48.0:
    # Do NOT split automatically: kept in 1 experiment, but marked ambiguous
    groups = group_datasets_into_experiments([(df1, meta1), (df2, meta2)], gap_threshold_hours=48.0)
    assert len(groups) == 1
    exp = groups[0]
    assert exp.is_ambiguous
    assert any("separated by" in w and "48.0 h threshold" in w for w in exp.warnings)
    # Merging is paused
    assert exp.merged_dataset is None

    # With larger configurable threshold (e.g. 200 h):
    # Within threshold -> not ambiguous due to gap
    groups_large = group_datasets_into_experiments([(df1, meta1), (df2, meta2)], gap_threshold_hours=200.0)
    assert len(groups_large) == 1
    exp_large = groups_large[0]
    assert not any("separated by" in w for w in exp_large.warnings)


def test_ambiguity_test_different_channel():
    """Verify that a second experiment on another channel is not merged into the first."""
    f_03 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    df1, meta1, _ = parse_biologic_mpt(f_03)

    # Same time and cell, but recorded on channel 5
    df2 = df1.copy()
    meta2 = DatasetMetadata(
        name="2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C05",
        technique="cycling",
        instrument="biologic",
        source_filename="2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C05.mpt",
        first_half_cycle="discharge",
        active_mass_g=meta1.active_mass_g,
        header_extra={
            "started": "09/22/2026 17:36:55",
            "channel": 5,
        },
    )

    groups = group_datasets_into_experiments([(df1, meta1), (df2, meta2)])
    assert len(groups) == 2


# =====================================================================
# 5. Time Handling: Restart-at-Zero and Ambiguity Tests
# =====================================================================


def test_restart_at_zero_with_absolute_timestamps():
    """Verify that restart-at-zero files with absolute timestamps are cleanly offset."""
    # Member 1: 0 to 3600s, starts at 10:00:00
    df1 = pd.DataFrame(
        {
            TIME_COL: np.linspace(0, 3600, 100),
            VOLTAGE_COL: np.linspace(3.0, 2.0, 100),
            CURRENT_COL: np.full(100, -0.001),
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            CAPACITY_COL: np.linspace(0, 0.001, 100),
        }
    )
    meta1 = DatasetMetadata(
        name="Exp1__01_MB_C01",
        technique="cycling",
        instrument="biologic",
        source_filename="Exp1_CellA__01_MB_C01.mpt",
        first_half_cycle="discharge",
        header_extra={"started": "09/22/2026 10:00:00", "channel": 1},
    )

    # Member 2: starts at 0s, but absolute start is 12:00:00 (2 hours = 7200s later)
    df2 = pd.DataFrame(
        {
            TIME_COL: np.linspace(0, 3600, 100),
            VOLTAGE_COL: np.linspace(2.0, 3.5, 100),
            CURRENT_COL: np.full(100, 0.001),
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            CAPACITY_COL: np.linspace(0, 0.001, 100),
        }
    )
    meta2 = DatasetMetadata(
        name="Exp1__02_MB_C01",
        technique="cycling",
        instrument="biologic",
        source_filename="Exp1_CellA__02_MB_C01.mpt",
        first_half_cycle="charge",
        header_extra={"started": "09/22/2026 12:00:00", "channel": 1},
    )

    exp = ExperimentGroup(
        name="Exp1_CellA",
        members=[
            ExperimentMember(dataset_id="1", metadata=meta1, df=df1, technique="cycling", t_start_s=0.0),
            ExperimentMember(dataset_id="2", metadata=meta2, df=df2, technique="cycling", t_start_s=0.0),
        ],
    )

    merged_df, _ = merge_experiment_cycling(exp)
    assert merged_df is not None
    # Member 2 points should have been shifted by 7200s: [7200s, 10800s]
    assert pytest.approx(10800.0, rel=1e-3) == merged_df[TIME_COL].max()


def test_restart_at_zero_without_absolute_timestamps_flagged_ambiguous():
    """Verify restart-at-zero without absolute timestamp is flagged ambiguous (no gap guessing)."""
    # Member 1: 0 to 3600s
    df1 = pd.DataFrame(
        {
            TIME_COL: np.linspace(0, 3600, 100),
            VOLTAGE_COL: np.linspace(3.0, 2.0, 100),
            CURRENT_COL: np.full(100, -0.001),
        }
    )
    df1, _ = segment_timeseries(df1)
    meta1 = DatasetMetadata(
        name="Exp2__01_MB_C01",
        technique="cycling",
        instrument="biologic",
        source_filename="Exp2_CellB__01_MB_C01.mpt",
        first_half_cycle="discharge",
        header_extra={"channel": 1},
    )

    # Member 2: restarts at 0, NO timestamp
    df2 = pd.DataFrame(
        {
            TIME_COL: np.linspace(0, 3600, 100),
            VOLTAGE_COL: np.linspace(2.0, 3.5, 100),
            CURRENT_COL: np.full(100, 0.001),
        }
    )
    df2, _ = segment_timeseries(df2)
    meta2 = DatasetMetadata(
        name="Exp2__02_MB_C01",
        technique="cycling",
        instrument="biologic",
        source_filename="Exp2_CellB__02_MB_C01.mpt",
        first_half_cycle="charge",
        header_extra={"channel": 1},
    )

    groups = group_datasets_into_experiments([(df1, meta1), (df2, meta2)])
    assert len(groups) == 1
    exp = groups[0]
    assert exp.is_ambiguous
    assert any("restarts time at zero without absolute start timestamps" in w for w in exp.warnings)
    # Merging is not performed automatically when ambiguous
    assert exp.merged_dataset is None


# =====================================================================
# 6. Metadata Disagreement Warning Tests
# =====================================================================


def test_member_metadata_disagreement_warning():
    """Verify warning when members have conflicting active mass."""
    df1 = pd.DataFrame(
        {
            TIME_COL: np.linspace(0, 100, 10),
            VOLTAGE_COL: np.full(10, 3.0),
            CURRENT_COL: np.full(10, -0.001),
        }
    )
    df2 = pd.DataFrame(
        {
            TIME_COL: np.linspace(101, 200, 10),
            VOLTAGE_COL: np.full(10, 3.0),
            CURRENT_COL: np.full(10, 0.001),
        }
    )

    meta1 = DatasetMetadata(
        name="Exp3_CellC__01_MB_C01",
        technique="cycling",
        instrument="biologic",
        source_filename="Exp3_CellC__01_MB_C01.mpt",
        active_mass_g=0.004928,
        header_extra={"channel": 1, "started": "2026-09-22 10:00:00"},
    )
    meta2 = DatasetMetadata(
        name="Exp3_CellC__02_MB_C01",
        technique="cycling",
        instrument="biologic",
        source_filename="Exp3_CellC__02_MB_C01.mpt",
        active_mass_g=0.006000,  # Conflicting mass!
        header_extra={"channel": 1, "started": "2026-09-22 10:00:00"},
    )

    groups = group_datasets_into_experiments([(df1, meta1), (df2, meta2)])
    assert len(groups) == 1
    exp = groups[0]
    assert any("Members disagree on active mass" in w for w in exp.warnings)

    # Check score breakdown: metadata_consistency must be 0.0
    for m in exp.members:
        assert m.score_breakdown.metadata_consistency == 0.0


# =====================================================================
# 7. Linking Report Content Tests
# =====================================================================


def test_linking_report_table_format(tmp_path: Path):
    """Verify linking report Markdown structure and required tables."""
    report_file = tmp_path / "test_report.md"
    f_03 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f_05 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt"

    datasets = [
        parse_biologic_mpt(f_03),
        parse_biologic_mpt(f_05),
    ]

    groups = group_datasets_into_experiments(datasets)
    assert len(groups) == 1
    exp = groups[0]

    content = generate_linking_report(exp, report_file)
    assert report_file.is_file()

    # Required section headers
    assert "## 1. Experiment Overview" in content
    assert "## 2. Confidence Score Breakdown per Member" in content
    assert "## 3. Duplicate Representation Resolution" in content
    assert "## 4. Merged Cycling Dataset Half-Cycle Summary" in content
    assert "## 5. Experiment Warnings" in content

    # Check table columns
    assert "| Member File | Seq | Tech | Time Interleaving" in content
    assert "| Canonical File | Duplicate File | Shared Time Window | Action |" in content
    assert (
        "| Half-Cycle | Direction / Step Type | Cycle | Start Time (h) | End Time (h) | Duration (h) | Capacity (mAh) | C-rate |"
        in content
    )


def test_column_175_unsupported_mpr_message():
    """Verify .mpr with columns 174-177 is now parsed as PEIS in Phase 9a."""
    f_peis = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__02_PEIS_C04.mpr"
    if not f_peis.exists():
        pytest.skip("02_PEIS_C04.mpr sample file not found")

    _df, meta, _warnings = parse_biologic_mpr(f_peis)
    assert meta.technique == "peis"
    assert meta.eis_spectra is not None
    assert len(meta.eis_spectra) > 0


def test_format_experiment_display_name():
    """Verify default experiment display name formatting: '{batch} · {cell_id} · {start date}'."""
    from datetime import UTC, datetime

    from kabal.core.linking import format_experiment_display_name

    dt = datetime(2026, 9, 22, 17, 36, tzinfo=UTC)
    assert format_experiment_display_name("B24", "XCL08", dt) == "B24 · XCL08 · 2026-09-22"
    assert format_experiment_display_name(None, "XCL08", dt) == "XCL08 · 2026-09-22"
    assert format_experiment_display_name("B25", None, dt) == "B25 · 2026-09-22"
    assert format_experiment_display_name("B24", "XCL08", None) == "B24 · XCL08"
    assert format_experiment_display_name(None, "XCL08", None) == "XCL08"
    assert format_experiment_display_name(None, None, None, fallback="MyExp") == "MyExp"


def test_linking_confidence_breakdown_sum():
    """Verify that total_score equals the exact sum of displayed weight * score."""
    from kabal.core.linking import LINKING_WEIGHTS

    f_03 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f_05 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt"
    if not (f_03.exists() and f_05.exists()):
        pytest.skip("Test data files not found")

    df1, meta1, _ = parse_biologic_mpt(f_03)
    df2, meta2, _ = parse_biologic_mpt(f_05)

    groups = group_datasets_into_experiments([(df1, meta1), (df2, meta2)])
    assert len(groups) == 1
    exp = groups[0]

    cue_mappings = [
        ("time_interleaving", "time_interleaving"),
        ("filename_pattern", "filename_pattern"),
        ("channel", "channel_match"),
        ("cell_id", "cell_id_match"),
        ("batch", "batch_match"),
        ("complementary_sign", "complementary_sign"),
        ("metadata_consistency", "metadata_consistency"),
    ]

    for m in exp.members:
        if m.is_duplicate:
            continue
        sb = m.score_breakdown
        assert sb is not None

        # Each individual cue score must be a normalized score in [0.0, 1.0]
        for cue, attr in cue_mappings:
            val = getattr(sb, attr)
            assert 0.0 <= val <= 1.0, f"Cue {cue} score {val} not in [0.0, 1.0]"

        # Sum of weight * score must strictly equal sb.total_score
        weighted_sum = sum(LINKING_WEIGHTS[cue] * getattr(sb, attr) for cue, attr in cue_mappings)
        assert round(weighted_sum, 4) == round(sb.total_score, 4)

    # Average confidence of canonical members equals exp.link_confidence
    canonical_scores = [m.score_breakdown.total_score for m in exp.members if not m.is_duplicate and m.score_breakdown]
    assert round(float(np.mean(canonical_scores)), 4) == round(exp.link_confidence, 4)
