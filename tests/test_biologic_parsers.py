"""Tests for BioLogic EC-Lab parsers (.mpt, .mpr, .txt) and validation reports.

Acceptance criteria for Phase 1a:
1. All BioLogic sample files parse to canonical model.
2. Capacity cross-check: recomputed capacity_Ah agrees with instrument capacity within 0.5%.
3. MPR vs MPT equivalence: time, voltage, current match within float tolerance.
4. Markdown validation reports generated for BioLogic cycling files.
"""

from pathlib import Path

import numpy as np
import pytest

from kabal.core.parsers.biologic_mpr import parse_biologic_mpr
from kabal.core.parsers.biologic_mpt import parse_biologic_mpt
from kabal.core.parsers.biologic_txt import parse_biologic_txt

DATA_DIR = Path("tests/data")
REPORTS_DIR = Path("tests/reports")

# Confirmed by user: theoretical capacity for V2S3:Li2S active material
V2S3_THEORETICAL_CAPACITY_MAH_G = 375.0


@pytest.fixture(scope="session", autouse=True)
def ensure_reports_dir():
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def test_biologic_mpt_03_metadata_and_parsing():
    """Verify metadata extraction and parsing of 03_MB .mpt."""
    fpath = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    if not fpath.exists():
        pytest.skip("Sample file not found")

    df, meta, _ = parse_biologic_mpt(
        fpath,
        theoretical_capacity_mAh_g=V2S3_THEORETICAL_CAPACITY_MAH_G,
    )

    # Metadata checks
    assert meta.instrument == "biologic"
    assert meta.technique == "cycling"
    assert meta.mass_type == "active"
    assert pytest.approx(0.004928, rel=1e-5) == meta.active_mass_g
    assert meta.composite_mass_g is None
    assert meta.active_fraction == 1.0
    assert "COMPOSITE MASS 5,76mg" in meta.header_extra.get("comment", "")
    assert meta.header_extra.get("filename") == fpath.name
    assert pytest.approx(3.699, rel=1e-5) == meta.nominal_capacity_mAh
    assert pytest.approx(0.785, rel=1e-5) == meta.area_cm2
    assert meta.first_half_cycle == "discharge"
    assert meta.header_extra.get("channel") == 4

    # Current mode per step
    steps = meta.header_extra.get("steps", {})
    assert 1 in steps
    assert steps[1]["current_mode"] == "manual"
    assert pytest.approx(92.45, rel=1e-3) == steps[1]["ctrl_val"]

    # C-rate basis check: theoretical 375 mAh/g * 0.004928 g = 1.848 mAh
    expected_basis_mAh = V2S3_THEORETICAL_CAPACITY_MAH_G * meta.active_mass_g
    assert pytest.approx(expected_basis_mAh, rel=1e-4) == meta.header_extra["c_rate_basis_mAh"]

    # Applied current 92.45 uA relative to 1.848 mAh gives 0.05 C (C/20)
    # Check c_rate on active points
    active_mask = np.abs(df["current_A"]) > 1e-9
    assert np.any(active_mask)
    c_rates = df.loc[active_mask, "c_rate"].to_numpy()
    assert pytest.approx(0.05, rel=1e-3) == np.median(c_rates)

    # Data shape and columns
    assert len(df) == 8711
    assert "time_s" in df.columns
    assert "voltage_V" in df.columns
    assert "current_A" in df.columns
    assert "capacity_Ah" in df.columns
    assert "half_cycle" in df.columns


def test_biologic_mpt_05_metadata_and_parsing():
    """Verify parsing of complementary charge file 05_MB .mpt."""
    fpath = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt"
    if not fpath.exists():
        pytest.skip("Sample file not found")

    df, meta, _ = parse_biologic_mpt(
        fpath,
        theoretical_capacity_mAh_g=V2S3_THEORETICAL_CAPACITY_MAH_G,
    )

    assert meta.first_half_cycle == "charge"
    assert len(df) == 6353
    # Check that current is positive (charge)
    active_mask = np.abs(df["current_A"]) > 1e-9
    assert np.all(df.loc[active_mask, "current_A"] > 0)


def test_biologic_txt_headerless():
    """Verify headerless .txt parsing against corresponding .mpt."""
    txt_path = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.txt"
    mpt_path = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    if not txt_path.exists() or not mpt_path.exists():
        pytest.skip("Sample files not found")

    df_txt, _, _ = parse_biologic_txt(txt_path)
    df_mpt, _, _ = parse_biologic_mpt(mpt_path)

    assert len(df_txt) == len(df_mpt)
    assert np.allclose(df_txt["time_s"], df_mpt["time_s"], atol=1e-5)
    assert np.allclose(df_txt["voltage_V"], df_mpt["voltage_V"], atol=1e-4)
    assert np.allclose(df_txt["current_A"], df_mpt["current_A"], atol=1e-8)


def test_biologic_mpr_parsing_and_equivalence():
    """Verify binary .mpr parsing and equivalence to .mpt within float tolerance."""
    for base_id in ["03_MB", "05_MB"]:
        mpt_files = list(DATA_DIR.glob(f"*{base_id}*.mpt"))
        mpr_files = list(DATA_DIR.glob(f"*{base_id}*.mpr"))
        if not mpt_files or not mpr_files:
            continue

        mpt_path = mpt_files[0]
        mpr_path = mpr_files[0]

        df_mpt, _, _ = parse_biologic_mpt(mpt_path)
        df_mpr, _, _ = parse_biologic_mpr(mpr_path)

        assert len(df_mpr) == len(df_mpt), f"Row count mismatch for {base_id}"

        # Assert equivalence within float tolerance
        assert np.allclose(df_mpr["time_s"], df_mpt["time_s"], atol=1e-5), f"Time mismatch in {base_id}"
        assert np.allclose(df_mpr["voltage_V"], df_mpt["voltage_V"], atol=1e-4), f"Voltage mismatch in {base_id}"
        assert np.allclose(df_mpr["current_A"], df_mpt["current_A"], atol=1e-8), f"Current mismatch in {base_id}"


def test_capacity_cross_check_acceptance():
    """Acceptance test: recomputed capacity agrees with instrument capacity within 0.5% per half-cycle."""
    mpt_files = sorted(DATA_DIR.glob("*_MB_*.mpt"))
    if not mpt_files:
        pytest.skip("No cycling MPT sample files found")

    for fpath in mpt_files:
        df, _, _ = parse_biologic_mpt(fpath, theoretical_capacity_mAh_g=V2S3_THEORETICAL_CAPACITY_MAH_G)
        assert "instrument_capacity_Ah" in df.columns

        # Verify each half-cycle
        for hc in range(1, df["half_cycle"].max() + 1):
            sub = df[df["half_cycle"] == hc]
            calc_cap_Ah = sub["capacity_Ah"].max()
            inst_cap_Ah = sub["instrument_capacity_Ah"].max()

            if inst_cap_Ah > 1e-8:
                rel_diff_pct = abs(calc_cap_Ah - inst_cap_Ah) / inst_cap_Ah * 100.0
                assert rel_diff_pct < 0.5, (
                    f"Capacity cross-check failed for {fpath.name} HC {hc}: calc={calc_cap_Ah * 1e3:.4f} mAh, inst={inst_cap_Ah * 1e3:.4f} mAh, diff={rel_diff_pct:.4f}%"
                )


def test_generate_validation_reports(tmp_path: Path):
    """Generate Markdown validation reports for BioLogic cycling samples."""
    mpt_files = sorted(DATA_DIR.glob("*_MB_*.mpt"))
    for fpath in mpt_files:
        df, meta, warnings = parse_biologic_mpt(fpath, theoretical_capacity_mAh_g=V2S3_THEORETICAL_CAPACITY_MAH_G)

        report_lines = [
            f"# Validation Report: {meta.source_filename}",
            "",
            "## 1. Dataset Metadata",
            f"- **Instrument:** {meta.instrument.title()}",
            f"- **Technique:** {meta.technique.upper()}",
            f"- **First Half-Cycle:** {meta.first_half_cycle.title()}",
            f"- **Active Mass:** {meta.active_mass_g * 1e3:.3f} mg" if meta.active_mass_g else "- **Active Mass:** N/A",
            f"- **Composite Mass:** {meta.composite_mass_g * 1e3:.3f} mg"
            if meta.composite_mass_g
            else "- **Composite Mass:** N/A",
            f"- **Active Fraction:** {meta.active_fraction * 100:.2f} %",
            f"- **Nominal Battery Capacity (Header):** {meta.nominal_capacity_mAh:.3f} mAh"
            if meta.nominal_capacity_mAh
            else "- **Nominal Capacity:** N/A",
            f"- **C-rate Capacity Basis Used:** {meta.header_extra.get('c_rate_basis_mAh'):.3f} mAh",
            f"- **Programmed Step Current Mode:** {meta.header_extra.get('steps', {}).get(1, {}).get('current_mode', 'N/A')}",
            f"- **Surface Area:** {meta.area_cm2} cm²" if meta.area_cm2 else "- **Area:** N/A",
            "",
            "## 2. Half-Cycle Capacity Cross-Check Table",
            "| Half-Cycle | Step Type | Total Duration (h) | Time Under Current (h) | Rest Time (h) | Calculated Capacity (mAh) | Instrument Capacity (mAh) | Discrepancy (%) | Status |",
            "|---|---|---|---|---|---|---|---|---|",
        ]

        for hc in range(1, df["half_cycle"].max() + 1):
            sub = df[df["half_cycle"] == hc]
            step_type = str(sub["step_type"].iloc[len(sub) // 2])
            total_dur_h = (sub["time_s"].iloc[-1] - sub["time_s"].iloc[0]) / 3600.0
            dt = np.diff(sub["time_s"].values, prepend=sub["time_s"].values[0])
            active_mask = sub["current_A"].abs() > 1e-9
            active_time_h = dt[active_mask].sum() / 3600.0
            rest_time_h = dt[~active_mask].sum() / 3600.0
            calc_cap_mAh = sub["capacity_Ah"].max() * 1e3
            inst_cap_mAh = (
                sub["instrument_capacity_Ah"].max() * 1e3 if "instrument_capacity_Ah" in sub.columns else np.nan
            )

            if not np.isnan(inst_cap_mAh) and inst_cap_mAh > 1e-5:
                diff_pct = abs(calc_cap_mAh - inst_cap_mAh) / inst_cap_mAh * 100.0
                status = "PASS (< 0.5%)" if diff_pct < 0.5 else "FAIL"
                report_lines.append(
                    f"| {hc} | `{step_type}` | {total_dur_h:.2f} | {active_time_h:.2f} | {rest_time_h:.2f} | {calc_cap_mAh:.5f} | {inst_cap_mAh:.5f} | {diff_pct:.4f} % | {status} |"
                )
            else:
                report_lines.append(
                    f"| {hc} | `{step_type}` | {total_dur_h:.2f} | {active_time_h:.2f} | {rest_time_h:.2f} | {calc_cap_mAh:.5f} | N/A | N/A | OK |"
                )

        warning_lines = [f"- {w}" for w in warnings] if warnings else ["- None"]
        report_lines.extend(
            [
                "",
                "## 3. Parser Warnings",
                *warning_lines,
                "",
            ]
        )

        report_file = tmp_path / f"validation_{Path(meta.source_filename).stem}.md"
        report_file.write_text("\n".join(report_lines), encoding="utf-8")
        assert report_file.exists()
        assert (REPORTS_DIR / f"validation_{Path(meta.source_filename).stem}.md").exists()


def test_biologic_mpr_start_date_matches_mpt():
    """Verify that BioLogic .mpr parser extracts startdate matching .mpt Acquisition started on."""
    from datetime import date

    from kabal.core.linking import group_datasets_into_experiments
    from kabal.core.parsers.biologic_mpr import _robust_parse_biologic_date

    mpr_path = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"
    mpt_path = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"

    if not mpr_path.exists() or not mpt_path.exists():
        pytest.skip("Sample files not found")

    mpr_df, mpr_meta, _ = parse_biologic_mpr(mpr_path)
    _mpt_df, mpt_meta, _ = parse_biologic_mpt(mpt_path)

    # 1. Check MPR extracted start date
    assert "startdate" in mpr_meta.header_extra
    assert mpr_meta.header_extra["startdate"] == "2026-09-22"

    # 2. Check MPT acquisition started on header
    assert "acquisition_started_on" in mpt_meta.header_extra
    # MPT header is "09/22/2026 17:36:55.466" -> date is 2026-09-22
    assert "09/22/2026" in mpt_meta.header_extra["acquisition_started_on"]

    # 3. Test robust parser on European day-first format (e.g. 16/09/26)
    assert _robust_parse_biologic_date(b"16/09/26") == date(2026, 9, 16)
    assert _robust_parse_biologic_date(b"09/22/26") == date(2026, 9, 22)

    # 4. Grouping into an experiment sets start_date and start_date_source="file"
    groups = group_datasets_into_experiments([(mpr_df, mpr_meta)])
    assert len(groups) == 1
    exp = groups[0]
    assert exp.start_date == "2026-09-22"
    assert exp.start_date_source == "file"
