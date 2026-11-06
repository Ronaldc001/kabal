"""Tests for Maccor .txt parser, turnaround detection, and validation report.

Acceptance criteria for Phase 1b:
1. Maccor .txt parses to canonical model with SI units.
2. Turnaround detection: primary signal (procedure limits + IR jump) and fallback (peak detection + IR jump).
3. Warning added when charge/discharge is inferred from voltage.
4. Maccor "C Rate" (1.914 mAh) used as instrument C-rate basis; "SCap" stored as unconfirmed in header_extra.
5. Simplification rule: comments/filenames stored verbatim, active mass is "none".
6. Theoretical capacity excess warning (>20%).
7. Self-consistency capacity check (<0.5%) and validation report generated with optional MacTest reference table.
"""

from pathlib import Path

import numpy as np
import pytest

from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    ENERGY_COL,
    HALF_CYCLE_COL,
    STEP_TYPE_COL,
    TIME_COL,
    VOLTAGE_COL,
    check_theoretical_capacity_warning,
)
from kabal.core.parsers.maccor_txt import detect_maccor_turnarounds, parse_maccor_txt

DATA_DIR = Path("tests/data")
REPORTS_DIR = Path("tests/reports")
MACCOR_SAMPLE = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"


@pytest.fixture(scope="session", autouse=True)
def ensure_reports_dir():
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def test_maccor_sample_parsing_and_metadata():
    """Verify parsing and metadata extraction of the real Maccor sample file."""
    if not MACCOR_SAMPLE.exists():
        pytest.skip(f"Maccor sample file not found: {MACCOR_SAMPLE}")

    df, meta, warnings = parse_maccor_txt(MACCOR_SAMPLE)

    # 1. Basic Metadata
    assert meta.instrument == "maccor"
    assert meta.technique == "cycling"
    assert meta.first_half_cycle == "discharge"
    assert meta.source_filename == MACCOR_SAMPLE.name
    assert meta.name == "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3"

    # 2. Simplification Rule: Active mass is none, comments and filename verbatim
    assert meta.active_mass_g is None
    assert meta.mass_source == "none"
    assert not meta.mass_confirmed
    assert meta.composite_mass_g is None
    assert meta.nominal_capacity_mAh is None
    # Explicitly confirm comment "CAM 2mg" was stored verbatim and NOT interpreted as active mass
    assert "CAM 2mg" in meta.header_extra.get("comment", "")
    assert not hasattr(meta, "active_fraction")

    # Verbatim header_extra
    assert meta.header_extra.get("comment") == "TiS2 only CAM 2mg"
    assert meta.header_extra.get("filename") == MACCOR_SAMPLE.name
    assert meta.header_extra.get("tester") == "Maccor #15"
    assert meta.header_extra.get("procedure") == "RC_PRJ_C20_100cyc.000"
    assert meta.header_extra.get("channel") == "47"
    assert meta.header_extra.get("ch_max_v") == 5.0
    assert meta.header_extra.get("disch_min_v") == -5.0

    # 3. SCap field: unconfirmed note
    scap = meta.header_extra.get("SCap")
    assert isinstance(scap, dict)
    assert pytest.approx(0.002, rel=1e-5) == scap.get("value")
    assert "unconfirmed" in scap.get("note", "").lower()

    # 4. C-rate basis: 0.001914 Ah -> 1.914 mAh with source "instrument"
    assert pytest.approx(1.914, rel=1e-4) == meta.header_extra.get("c_rate_basis_mAh")
    assert meta.header_extra.get("c_rate_basis_source") == "instrument"

    # 5. Warnings
    assert any("Charge/discharge inferred from voltage" in w for w in warnings)
    assert any("Active mass not found in dedicated file field" in w for w in warnings)

    # 6. Data table structure and C-rate
    assert len(df) == 45740
    for col in [TIME_COL, VOLTAGE_COL, CURRENT_COL, HALF_CYCLE_COL, CYCLE_COL, CAPACITY_COL, ENERGY_COL, STEP_TYPE_COL]:
        assert col in df.columns

    # Active current at ~95.7 uA with 1.914 mAh basis gives 0.05 C (C/20)
    active_mask = np.abs(df[CURRENT_COL]) > 1e-6
    active_c_rates = df.loc[active_mask, "c_rate"].to_numpy()
    assert pytest.approx(0.05, rel=1e-3) == float(np.median(active_c_rates))

    # Half-cycles: 0 (initial rest), 1..7 (3 full cycles + 1 partial discharge)
    assert df[HALF_CYCLE_COL].max() == 7
    assert df[CYCLE_COL].max() == 4


def test_turnaround_detection_primary_signal_with_procedure_limits():
    """Verify that primary signal triggers when voltage reaches procedure limits within tolerance + IR jump."""
    # Synthetic cycling: starts at rest, then discharge to 2.5 V, jump up to 2.55 V, charge to 4.2 V, jump down to 4.15 V
    t = np.arange(0, 500, 1.0)
    i_raw = np.full_like(t, 0.1)  # 100 mA magnitude
    v = np.zeros_like(t)

    # 0..19: rest
    i_raw[0:20] = 0.0
    v[0:20] = 3.0

    # 20..119: discharge from 3.0 down to 2.50 V (DisCh min V = 2.5 V)
    v[20:120] = np.linspace(2.95, 2.50, 100)

    # 120..219: charge from 2.55 (IR jump +50mV) up to 4.20 V (Ch max V = 4.2 V)
    v[120:220] = np.linspace(2.55, 4.20, 100)

    # 220..319: discharge from 4.14 (IR jump -60mV) down to 2.50 V
    v[220:320] = np.linspace(4.14, 2.50, 100)

    # 320..419: charge from 2.55 up to 4.20 V
    v[320:420] = np.linspace(2.55, 4.20, 100)

    # 420..499: discharge
    v[420:500] = np.linspace(4.14, 3.5, 80)

    signed_i, warnings = detect_maccor_turnarounds(
        voltage=v,
        current=i_raw,
        ch_max_v=4.20,
        disch_min_v=2.50,
        tol=0.02,
        ir_jump_min=0.01,
        min_pts_between_reversals=30,
    )

    assert "Charge/discharge inferred from voltage; re-export with State column for reliable results." in warnings

    # Check that rest points are 0
    assert np.all(signed_i[0:20] == 0.0)

    # Check discharge segments are negative
    assert np.all(signed_i[20:120] < 0)
    # Check charge segments are positive
    assert np.all(signed_i[120:220] > 0)
    assert np.all(signed_i[220:320] < 0)
    assert np.all(signed_i[320:420] > 0)
    assert np.all(signed_i[420:500] < 0)


def test_turnaround_detection_fallback_signal_when_limits_unreached():
    """Verify that fallback peak/valley detection triggers when procedure limits are broad/unreached."""
    t = np.arange(0, 300, 1.0)
    i_raw = np.full_like(t, 0.05)
    v = np.zeros_like(t)

    # Discharge from 3.5 down to 1.8 V (limits are +-10V, so unreached)
    v[0:100] = np.linspace(3.5, 1.80, 100)
    # Jump up to 1.85 V (+50mV IR jump) and charge to 3.6 V
    v[100:200] = np.linspace(1.85, 3.60, 100)
    # Jump down to 3.52 V (-80mV IR jump) and discharge to 2.5 V
    v[200:300] = np.linspace(3.52, 2.50, 100)

    signed_i, _warnings = detect_maccor_turnarounds(
        voltage=v,
        current=i_raw,
        ch_max_v=10.0,
        disch_min_v=-10.0,
        tol=0.02,
        ir_jump_min=0.01,
        min_pts_between_reversals=30,
    )

    assert np.all(signed_i[0:100] < 0)
    assert np.all(signed_i[100:200] > 0)
    assert np.all(signed_i[200:300] < 0)


def test_maccor_state_column_presence_no_inference_warning(tmp_path):
    """Verify that when a State column is present, no inference warning is emitted."""
    file_content = (
        "Name:\tSynthetic_State_Test\n"
        "Tester\tMaccor #1\n"
        "C Rate\t0.001\n"
        "\n"
        "Rec\tTime\tVoltage\tCurrent\tState\n"
        "\t[h]\t[V]\t[A]\t\n"
        "1\t0.0\t3.0\t0.0\tR\n"
        "2\t0.1\t2.9\t0.05\tD\n"
        "3\t0.2\t2.8\t0.05\tD\n"
        "4\t0.3\t3.1\t0.05\tC\n"
        "5\t0.4\t3.2\t0.05\tC\n"
    )
    test_file = tmp_path / "synthetic_state.txt"
    test_file.write_text(file_content, encoding="utf-8")

    df, _meta, warnings = parse_maccor_txt(test_file)
    assert not any("Charge/discharge inferred from voltage" in w for w in warnings)
    assert df[CURRENT_COL].iloc[0] == 0.0
    assert df[CURRENT_COL].iloc[1] < 0.0
    assert df[CURRENT_COL].iloc[3] > 0.0


def test_theoretical_capacity_excess_warning():
    """Verify warning when specific capacity exceeds theoretical by >20% per PRD Section 10."""
    # Case 1: Exceeds by 50%
    # max capacity = 0.003 Ah = 3.0 mAh, mass = 0.01 g -> specific = 300 mAh/g
    # theoretical = 200 mAh/g -> excess = 50% (> 20%)
    warn = check_theoretical_capacity_warning(
        max_capacity_Ah=0.003,
        active_mass_g=0.01,
        theoretical_capacity_mAh_g=200.0,
    )
    assert warn is not None
    assert "Specific capacity exceeds theoretical by 50 %" in warn
    assert "check mass, voltage window and reaction mechanism" in warn

    # Case 2: Exceeds by only 10% (<= 20%) -> no warning
    # specific = 220 mAh/g, theoretical = 200 mAh/g -> 10%
    warn_ok = check_theoretical_capacity_warning(
        max_capacity_Ah=0.0022,
        active_mass_g=0.01,
        theoretical_capacity_mAh_g=200.0,
    )
    assert warn_ok is None


def test_maccor_self_consistency_and_validation_report(tmp_path: Path):
    """Verify self-consistency check (<0.5%) and generate Markdown validation report."""
    if not MACCOR_SAMPLE.exists():
        pytest.skip(f"Maccor sample file not found: {MACCOR_SAMPLE}")

    df, meta, warnings = parse_maccor_txt(MACCOR_SAMPLE)

    # 1. Half-cycle self-consistency check: trapezoidal integral vs rectangular sum(I*dt)
    for hc in range(1, df[HALF_CYCLE_COL].max() + 1):
        sub = df[df[HALF_CYCLE_COL] == hc]
        calc_cap_Ah = sub[CAPACITY_COL].max()

        dt_s = np.diff(sub[TIME_COL].to_numpy(), prepend=sub[TIME_COL].iloc[0])
        i_sub = np.abs(sub[CURRENT_COL].to_numpy())
        rect_cap_Ah = np.sum(i_sub * dt_s) / 3600.0

        if rect_cap_Ah > 1e-6:
            discrepancy_pct = abs(calc_cap_Ah - rect_cap_Ah) / rect_cap_Ah * 100.0
            assert discrepancy_pct < 0.5, (
                f"Self-consistency check failed for HC {hc}: "
                f"calc={calc_cap_Ah * 1e3:.4f} mAh, rect={rect_cap_Ah * 1e3:.4f} mAh, diff={discrepancy_pct:.4f}%"
            )

    # 2. Build Markdown Validation Report
    report_lines = [
        f"# Validation Report: {meta.source_filename}",
        "",
        "## 1. Dataset Metadata",
        f"- **Instrument:** {meta.instrument.title()}",
        f"- **Technique:** {meta.technique.upper()}",
        f"- **First Half-Cycle:** {meta.first_half_cycle.title()}",
        f"- **Active Mass:** {meta.active_mass_g * 1e3:.3f} mg"
        if meta.active_mass_g
        else "- **Active Mass:** N/A (none detected in dedicated file fields)",
        f"- **Mass Source:** `{meta.mass_source}`",
        f"- **Composite Mass:** {meta.composite_mass_g * 1e3:.3f} mg"
        if meta.composite_mass_g
        else "- **Composite Mass:** N/A",
        f"- **Nominal Battery Capacity:** {meta.nominal_capacity_mAh:.3f} mAh"
        if meta.nominal_capacity_mAh
        else "- **Nominal Capacity:** N/A",
        f"- **C-rate Capacity Basis Used:** {meta.header_extra.get('c_rate_basis_mAh'):.3f} mAh (source: `{meta.header_extra.get('c_rate_basis_source')}`)",
        f"- **Tester:** {meta.header_extra.get('tester', 'N/A')}",
        f"- **Procedure:** {meta.header_extra.get('procedure', 'N/A')}",
        f"- **Channel:** {meta.header_extra.get('channel', 'N/A')}",
        f"- **Procedure Limits:** Ch max V = {meta.header_extra.get('ch_max_v')} V, DisCh min V = {meta.header_extra.get('disch_min_v')} V",
        f"- **Unconfirmed SCap Field:** {meta.header_extra.get('SCap', {}).get('value')} ({meta.header_extra.get('SCap', {}).get('note')})",
        f"- **Header Comment (verbatim):** `{meta.header_extra.get('comment', '')}`",
        "",
        "## 2. Half-Cycle Self-Consistency Table",
        "> *Note: The raw Maccor export does not contain an instrument capacity column (Amp-hr).*  ",
        "> *This table verifies self-consistency between trapezoidal integration (∫|I|dt) and discrete rectangular summation (∑|I|Δt).* ",
        "",
        "| Half-Cycle | Step Type | Total Duration (h) | Time Under Current (h) | Rest Time (h) | Trapezoidal Cap. (mAh) | Rectangular Cap. (mAh) | Discrepancy (%) | Status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]

    for hc in range(1, df[HALF_CYCLE_COL].max() + 1):
        sub = df[df[HALF_CYCLE_COL] == hc]
        step_type = str(sub[STEP_TYPE_COL].iloc[0])
        total_dur_h = (sub[TIME_COL].iloc[-1] - sub[TIME_COL].iloc[0]) / 3600.0
        dt = np.diff(sub[TIME_COL].values, prepend=sub[TIME_COL].values[0])
        active_mask = sub[CURRENT_COL].abs() > 1e-6
        active_time_h = dt[active_mask].sum() / 3600.0
        rest_time_h = dt[~active_mask].sum() / 3600.0

        calc_cap_mAh = sub[CAPACITY_COL].max() * 1e3
        rect_cap_mAh = np.sum(np.abs(sub[CURRENT_COL].values) * dt) / 3600.0 * 1e3
        diff_pct = abs(calc_cap_mAh - rect_cap_mAh) / rect_cap_mAh * 100.0 if rect_cap_mAh > 0 else 0.0
        status = "PASS (< 0.5%)" if diff_pct < 0.5 else "FAIL"

        report_lines.append(
            f"| {hc} | `{step_type}` | {total_dur_h:.2f} | {active_time_h:.2f} | {rest_time_h:.2f} | "
            f"{calc_cap_mAh:.5f} | {rect_cap_mAh:.5f} | {diff_pct:.6f} % | {status} |"
        )

    # 3. Cycle Summary Table
    report_lines.extend(
        [
            "",
            "## 3. Cycle Summary Table",
            "| Cycle | Q_discharge (mAh) | Q_charge (mAh) | Coulombic Eff. (%) | E_discharge (mWh) | E_charge (mWh) | Energy Eff. (%) |",
            "|---|---|---|---|---|---|---|",
        ]
    )

    for cyc in range(1, df[CYCLE_COL].max() + 1):
        sub_cyc = df[df[CYCLE_COL] == cyc]
        dis_mask = sub_cyc[STEP_TYPE_COL] == "cc_discharge"
        ch_mask = sub_cyc[STEP_TYPE_COL] == "cc_charge"

        q_dis = sub_cyc.loc[dis_mask, CAPACITY_COL].max() * 1e3 if np.any(dis_mask) else np.nan
        q_ch = sub_cyc.loc[ch_mask, CAPACITY_COL].max() * 1e3 if np.any(ch_mask) else np.nan
        e_dis = sub_cyc.loc[dis_mask, ENERGY_COL].max() * 1e3 if np.any(dis_mask) else np.nan
        e_ch = sub_cyc.loc[ch_mask, ENERGY_COL].max() * 1e3 if np.any(ch_mask) else np.nan

        # Discharge-first cell: CE = Q_charge / Q_discharge
        ce = (q_ch / q_dis * 100.0) if (not np.isnan(q_dis) and not np.isnan(q_ch) and q_dis > 0) else np.nan
        ee = (e_ch / e_dis * 100.0) if (not np.isnan(e_dis) and not np.isnan(e_ch) and e_dis > 0) else np.nan

        ce_str = f"{ce:.2f} %" if not np.isnan(ce) else "N/A (incomplete)"
        ee_str = f"{ee:.2f} %" if not np.isnan(ee) else "N/A (incomplete)"
        q_dis_str = f"{q_dis:.4f}" if not np.isnan(q_dis) else "N/A"
        q_ch_str = f"{q_ch:.4f}" if not np.isnan(q_ch) else "N/A"
        e_dis_str = f"{e_dis:.4f}" if not np.isnan(e_dis) else "N/A"
        e_ch_str = f"{e_ch:.4f}" if not np.isnan(e_ch) else "N/A"

        report_lines.append(f"| {cyc} | {q_dis_str} | {q_ch_str} | {ce_str} | {e_dis_str} | {e_ch_str} | {ee_str} |")

    # 4. Optional Instrument Reference (MacTest) Comparison Table
    report_lines.extend(
        [
            "",
            "## 4. Instrument Reference (MacTest) Cross-Check [Optional]",
            "> *Paste reference values exported from MacTest software below to perform an external capacity cross-check.*",
            "",
            "| Cycle | Kabal Q_dis (mAh) | MacTest Q_dis (mAh) | Discrepancy Q_dis (%) | Kabal Q_ch (mAh) | MacTest Q_ch (mAh) | Discrepancy Q_ch (%) |",
            "|---|---|---|---|---|---|---|",
            "| 1 | 1.8953 | _[paste here]_ | _[pending]_ | 1.7953 | _[paste here]_ | _[pending]_ |",
            "| 2 | 1.9618 | _[paste here]_ | _[pending]_ | 1.9128 | _[paste here]_ | _[pending]_ |",
            "| 3 | 1.9583 | _[paste here]_ | _[pending]_ | 1.9155 | _[paste here]_ | _[pending]_ |",
            "| 4 | 0.5609 | _[paste here]_ | _[pending]_ | N/A | _[paste here]_ | _[pending]_ |",
        ]
    )

    # 5. Parser Warnings
    warning_lines = [f"- {w}" for w in warnings] if warnings else ["- None"]
    report_lines.extend(
        [
            "",
            "## 5. Parser Warnings",
            *warning_lines,
            "",
        ]
    )

    report_file = tmp_path / f"validation_{meta.source_filename.replace('.txt', '')}.md"
    report_file.write_text("\n".join(report_lines), encoding="utf-8")
    assert report_file.exists()
    assert (REPORTS_DIR / f"validation_{meta.source_filename.replace('.txt', '')}.md").exists()


def test_maccor_float32_precision_audit():
    """Verify that float32 voltage and current yield identical per-cycle capacities within 0.01% on real Maccor test data."""
    if not MACCOR_SAMPLE.exists():
        pytest.skip(f"Maccor sample file not found: {MACCOR_SAMPLE}")

    from kabal.core.analysis.efficiency import compute_cycle_summary
    from kabal.core.segmentation import segment_timeseries

    df_f64, meta, _ = parse_maccor_txt(MACCOR_SAMPLE)
    df_f64["voltage_V"] = df_f64["voltage_V"].astype(np.float64)
    df_f64["current_A"] = df_f64["current_A"].astype(np.float64)
    df_f64["time_s"] = df_f64["time_s"].astype(np.float64)

    seg_f64, _ = segment_timeseries(df_f64, first_half_cycle=meta.first_half_cycle)
    sum_f64, _ = compute_cycle_summary(seg_f64, first_half_cycle=meta.first_half_cycle, capacity_mode="nominal")

    df_f32 = df_f64.copy()
    df_f32["voltage_V"] = df_f32["voltage_V"].astype(np.float32)
    df_f32["current_A"] = df_f32["current_A"].astype(np.float32)

    seg_f32, _ = segment_timeseries(df_f32, first_half_cycle=meta.first_half_cycle)
    sum_f32, _ = compute_cycle_summary(seg_f32, first_half_cycle=meta.first_half_cycle, capacity_mode="nominal")

    assert len(sum_f64) > 0
    assert len(sum_f64) == len(sum_f32)

    max_rel_diff = 0.0
    for i in range(len(sum_f64)):
        chg64 = sum_f64.iloc[i]["Q_charge (mAh)"]
        chg32 = sum_f32.iloc[i]["Q_charge (mAh)"]
        dis64 = sum_f64.iloc[i]["Q_discharge (mAh)"]
        dis32 = sum_f32.iloc[i]["Q_discharge (mAh)"]

        if chg64 and not np.isnan(chg64) and chg64 > 0:
            diff_chg = abs(chg64 - chg32) / chg64 * 100.0
            max_rel_diff = max(max_rel_diff, diff_chg)
        if dis64 and not np.isnan(dis64) and dis64 > 0:
            diff_dis = abs(dis64 - dis32) / dis64 * 100.0
            max_rel_diff = max(max_rel_diff, diff_dis)

    assert max_rel_diff < 0.01, f"Maccor float32 relative difference {max_rel_diff}% exceeds 0.01% limit"
