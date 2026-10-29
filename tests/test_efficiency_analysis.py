"""Unit tests for efficiency and cycle summary analysis.

Per PRD Section 9.3 and Phase 7 specifications:
- Per-cycle summary: cycle, c_rate, Q_charge, Q_discharge, E_charge, E_discharge,
  CE, EE, retention.
- Points under current: uses only points with |I| > rest_threshold_A and non-rest steps.
- Energies computed from ∫|V·I|dt (trapezoidal integration).
- Coulombic efficiency depends on first_half_cycle:
  - Discharge-first: CE = Q_charge / Q_discharge (same cycle)
  - Charge-first: CE = Q_discharge / Q_charge (same cycle)
- Incomplete cycles get CE = NaN, EE = NaN, and are marked.
- Retention: user-selectable reference cycle (default cycle 1) and basis (discharge or charge).
- C-rate label formatting and block detection for rate capability.
- Validation numbers (Rule 14 grounded in approved reports):
  - ZQ3 CE: Cycle 1 = 94.73 %, Cycle 2 = 97.50 %, Cycle 3 = 97.81 %, Cycle 4 = NaN
  - XCL08 merged CE: Cycle 1 = 92.76 %, Cycle 2 = 96.65 %, Cycle 3 = 97.32 %, Cycle 4 = NaN
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.efficiency import (
    _integrate_active_segment,
    compute_cycle_summary,
    detect_c_rate_blocks,
    format_c_rate_label,
)
from kabal.core.model import (
    C_RATE_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_TYPE_COL,
    TIME_COL,
    VOLTAGE_COL,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService

DATA_DIR = Path(__file__).parent / "data"


def test_energy_trapezoidal_integration():
    """Verify trapezoidal integration of ∫|V·I|dt for known constant V and I."""
    # Constant 3.5 V, 0.02 A, duration 3600 s (1 hour)
    # Expected Q = 0.02 Ah, E = 3.5 * 0.02 = 0.07 Wh
    t = np.array([0.0, 300.0, 900.0, 1800.0, 3600.0])
    v = np.full_like(t, 3.5)
    i = np.full_like(t, 0.02)

    q_Ah, e_Wh = _integrate_active_segment(t, v, i)
    assert q_Ah == pytest.approx(0.02, rel=1e-4)
    assert e_Wh == pytest.approx(0.07, rel=1e-4)

    # Discharge: negative current
    i_dis = np.full_like(t, -0.02)
    q_Ah_dis, e_Wh_dis = _integrate_active_segment(t, v, i_dis)
    assert q_Ah_dis == pytest.approx(0.02, rel=1e-4)
    assert e_Wh_dis == pytest.approx(0.07, rel=1e-4)


def test_ce_discharge_first():
    """Verify CE = Q_charge / Q_discharge for discharge-first cycles."""
    # Cycle 1: Dis: 0.050 Ah, Ch: 0.045 Ah -> CE = 90.0%
    # Cycle 2: Dis: 0.044 Ah, Ch: 0.0418 Ah -> CE = 95.0%
    rows_data = []
    # Cycle 1 Dis
    rows_data.append(
        {
            TIME_COL: 0.0,
            VOLTAGE_COL: 3.5,
            CURRENT_COL: -0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            STEP_TYPE_COL: "discharge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 3600.0,
            VOLTAGE_COL: 2.0,
            CURRENT_COL: -0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            STEP_TYPE_COL: "discharge",
        }
    )
    # Cycle 1 Ch
    rows_data.append(
        {
            TIME_COL: 3601.0,
            VOLTAGE_COL: 2.5,
            CURRENT_COL: 0.045,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "charge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 7201.0,
            VOLTAGE_COL: 4.2,
            CURRENT_COL: 0.045,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "charge",
        }
    )

    # Cycle 2 Dis
    rows_data.append(
        {
            TIME_COL: 7202.0,
            VOLTAGE_COL: 3.5,
            CURRENT_COL: -0.044,
            CYCLE_COL: 2,
            HALF_CYCLE_COL: 3,
            STEP_TYPE_COL: "discharge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 10802.0,
            VOLTAGE_COL: 2.0,
            CURRENT_COL: -0.044,
            CYCLE_COL: 2,
            HALF_CYCLE_COL: 3,
            STEP_TYPE_COL: "discharge",
        }
    )
    # Cycle 2 Ch
    rows_data.append(
        {
            TIME_COL: 10803.0,
            VOLTAGE_COL: 2.5,
            CURRENT_COL: 0.0418,
            CYCLE_COL: 2,
            HALF_CYCLE_COL: 4,
            STEP_TYPE_COL: "charge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 14403.0,
            VOLTAGE_COL: 4.2,
            CURRENT_COL: 0.0418,
            CYCLE_COL: 2,
            HALF_CYCLE_COL: 4,
            STEP_TYPE_COL: "charge",
        }
    )

    df = pd.DataFrame(rows_data)
    sum_df, rows = compute_cycle_summary(df, first_half_cycle="discharge")
    assert len(rows) == 2
    assert len(sum_df) == 2
    assert rows[0].cycle == 1
    assert rows[0].is_complete is True
    assert rows[0].coulombic_efficiency_pct == pytest.approx(90.0, abs=0.01)

    assert rows[1].cycle == 2
    assert rows[1].is_complete is True
    assert rows[1].coulombic_efficiency_pct == pytest.approx(95.0, abs=0.01)


def test_ce_charge_first():
    """Verify CE = Q_discharge / Q_charge for charge-first cycles."""
    # Cycle 1: Ch: 0.050 Ah, Dis: 0.045 Ah -> CE = 90.0%
    rows_data = []
    # Cycle 1 Ch
    rows_data.append(
        {TIME_COL: 0.0, VOLTAGE_COL: 2.5, CURRENT_COL: 0.05, CYCLE_COL: 1, HALF_CYCLE_COL: 1, STEP_TYPE_COL: "charge"}
    )
    rows_data.append(
        {
            TIME_COL: 3600.0,
            VOLTAGE_COL: 4.2,
            CURRENT_COL: 0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            STEP_TYPE_COL: "charge",
        }
    )
    # Cycle 1 Dis
    rows_data.append(
        {
            TIME_COL: 3601.0,
            VOLTAGE_COL: 3.5,
            CURRENT_COL: -0.045,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "discharge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 7201.0,
            VOLTAGE_COL: 2.0,
            CURRENT_COL: -0.045,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "discharge",
        }
    )

    df = pd.DataFrame(rows_data)
    sum_df, rows = compute_cycle_summary(df, first_half_cycle="charge")
    assert len(rows) == 1
    assert len(sum_df) == 1
    assert rows[0].is_complete is True
    assert rows[0].coulombic_efficiency_pct == pytest.approx(90.0, abs=0.01)


def test_incomplete_cycle_handling():
    """Verify that incomplete cycles yield CE = NaN, EE = NaN, and status = incomplete."""
    rows_data = []
    # Cycle 1 complete (dis then ch)
    rows_data.append(
        {
            TIME_COL: 0.0,
            VOLTAGE_COL: 3.5,
            CURRENT_COL: -0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            STEP_TYPE_COL: "discharge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 3600.0,
            VOLTAGE_COL: 2.0,
            CURRENT_COL: -0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            STEP_TYPE_COL: "discharge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 3601.0,
            VOLTAGE_COL: 2.5,
            CURRENT_COL: 0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "charge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 7201.0,
            VOLTAGE_COL: 4.2,
            CURRENT_COL: 0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "charge",
        }
    )

    # Cycle 2 incomplete (only discharge half-cycle)
    rows_data.append(
        {
            TIME_COL: 7202.0,
            VOLTAGE_COL: 3.5,
            CURRENT_COL: -0.05,
            CYCLE_COL: 2,
            HALF_CYCLE_COL: 3,
            STEP_TYPE_COL: "discharge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 10802.0,
            VOLTAGE_COL: 2.0,
            CURRENT_COL: -0.05,
            CYCLE_COL: 2,
            HALF_CYCLE_COL: 3,
            STEP_TYPE_COL: "discharge",
        }
    )

    df = pd.DataFrame(rows_data)
    sum_df, rows = compute_cycle_summary(df, first_half_cycle="discharge")
    assert len(rows) == 2
    assert len(sum_df) == 2
    assert rows[0].is_complete is True
    assert rows[0].status == "complete"
    assert rows[0].coulombic_efficiency_pct is not None

    assert rows[1].is_complete is False
    assert rows[1].status == "incomplete_charge"
    assert rows[1].coulombic_efficiency_pct is None
    assert rows[1].energy_efficiency_pct is None


def test_points_under_current_only():
    """Verify that rest periods (|I| < rest_threshold or step_type == 'rest') are excluded."""
    rows_data = []
    # Active discharge
    rows_data.append(
        {
            TIME_COL: 0.0,
            VOLTAGE_COL: 3.5,
            CURRENT_COL: -0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            STEP_TYPE_COL: "discharge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 3600.0,
            VOLTAGE_COL: 2.0,
            CURRENT_COL: -0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 1,
            STEP_TYPE_COL: "discharge",
        }
    )
    # Rest after discharge (zero current)
    rows_data.append(
        {TIME_COL: 3601.0, VOLTAGE_COL: 2.2, CURRENT_COL: 0.0, CYCLE_COL: 1, HALF_CYCLE_COL: 1, STEP_TYPE_COL: "rest"}
    )
    rows_data.append(
        {TIME_COL: 5000.0, VOLTAGE_COL: 2.25, CURRENT_COL: 0.0, CYCLE_COL: 1, HALF_CYCLE_COL: 1, STEP_TYPE_COL: "rest"}
    )
    # Active charge
    rows_data.append(
        {
            TIME_COL: 5001.0,
            VOLTAGE_COL: 2.5,
            CURRENT_COL: 0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "charge",
        }
    )
    rows_data.append(
        {
            TIME_COL: 8601.0,
            VOLTAGE_COL: 4.2,
            CURRENT_COL: 0.05,
            CYCLE_COL: 1,
            HALF_CYCLE_COL: 2,
            STEP_TYPE_COL: "charge",
        }
    )

    df = pd.DataFrame(rows_data)
    sum_df, rows = compute_cycle_summary(df, first_half_cycle="discharge")
    assert len(rows) == 1
    assert len(sum_df) == 1
    # Capacity should correspond exactly to the 3600 s active discharge and 3600 s active charge
    assert rows[0].q_discharge_Ah == pytest.approx(0.05, rel=1e-3)
    assert rows[0].q_charge_Ah == pytest.approx(0.05, rel=1e-3)
    assert rows[0].coulombic_efficiency_pct == pytest.approx(100.0, rel=1e-3)


def test_c_rate_label_formatting():
    """Verify C-rate fraction formatting (C/20, C/10, 1C, etc.)."""
    assert format_c_rate_label(0.05) == "C/20"
    assert format_c_rate_label(0.1) == "C/10"
    assert format_c_rate_label(0.2) == "C/5"
    assert format_c_rate_label(0.5) == "C/2"
    assert format_c_rate_label(1.0) == "1C"
    assert format_c_rate_label(2.0) == "2C"
    assert format_c_rate_label(0.0333) == "C/30"
    assert format_c_rate_label(None) == "—"


def test_detect_c_rate_blocks():
    """Verify rate capability block detection for shaded bands."""
    rows_data = []
    # Cycles 1-5 at C/20 (0.05), Cycles 6-10 at C/10 (0.1), Cycles 11-15 at C/5 (0.2)
    for c in range(1, 16):
        cr = 0.05 if c <= 5 else (0.1 if c <= 10 else 0.2)
        rows_data.append(
            {
                TIME_COL: 0.0,
                VOLTAGE_COL: 3.5,
                CURRENT_COL: -0.01,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2 - 1,
                STEP_TYPE_COL: "discharge",
                C_RATE_COL: cr,
            }
        )
        rows_data.append(
            {
                TIME_COL: 3600.0,
                VOLTAGE_COL: 2.0,
                CURRENT_COL: -0.01,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2 - 1,
                STEP_TYPE_COL: "discharge",
                C_RATE_COL: cr,
            }
        )
        rows_data.append(
            {
                TIME_COL: 3601.0,
                VOLTAGE_COL: 2.5,
                CURRENT_COL: 0.01,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2,
                STEP_TYPE_COL: "charge",
                C_RATE_COL: cr,
            }
        )
        rows_data.append(
            {
                TIME_COL: 7201.0,
                VOLTAGE_COL: 4.0,
                CURRENT_COL: 0.01,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2,
                STEP_TYPE_COL: "charge",
                C_RATE_COL: cr,
            }
        )
    df = pd.DataFrame(rows_data)
    _sum_df, rows = compute_cycle_summary(df)
    blocks = detect_c_rate_blocks(rows)
    assert len(blocks) == 3
    assert blocks[0].start_cycle == 1
    assert blocks[0].end_cycle == 5
    assert blocks[0].c_rate_label == "C/20"

    assert blocks[1].start_cycle == 6
    assert blocks[1].end_cycle == 10
    assert blocks[1].c_rate_label == "C/10"

    assert blocks[2].start_cycle == 11
    assert blocks[2].end_cycle == 15
    assert blocks[2].c_rate_label == "C/5"


def test_retention_basis_and_reference_cycle():
    """Verify retention calculation with selectable basis and reference cycle."""
    rows_data = []
    caps_dis = [0.20, 0.18, 0.16]
    caps_ch = [0.18, 0.17, 0.15]
    for idx, (cd, cc) in enumerate(zip(caps_dis, caps_ch, strict=False)):
        c = idx + 1
        rows_data.append(
            {
                TIME_COL: 0.0,
                VOLTAGE_COL: 3.5,
                CURRENT_COL: -cd,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2 - 1,
                STEP_TYPE_COL: "discharge",
            }
        )
        rows_data.append(
            {
                TIME_COL: 3600.0,
                VOLTAGE_COL: 2.0,
                CURRENT_COL: -cd,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2 - 1,
                STEP_TYPE_COL: "discharge",
            }
        )
        rows_data.append(
            {
                TIME_COL: 3601.0,
                VOLTAGE_COL: 2.5,
                CURRENT_COL: cc,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2,
                STEP_TYPE_COL: "charge",
            }
        )
        rows_data.append(
            {
                TIME_COL: 7201.0,
                VOLTAGE_COL: 4.2,
                CURRENT_COL: cc,
                CYCLE_COL: c,
                HALF_CYCLE_COL: c * 2,
                STEP_TYPE_COL: "charge",
            }
        )
    df = pd.DataFrame(rows_data)

    # 1. Basis: discharge, ref: cycle 1
    _df1, sum_d1 = compute_cycle_summary(df, reference_cycle=1, retention_basis="discharge")
    assert sum_d1[0].retention_pct == pytest.approx(100.0)
    assert sum_d1[1].retention_pct == pytest.approx(90.0)  # 0.18 / 0.20
    assert sum_d1[2].retention_pct == pytest.approx(80.0)  # 0.16 / 0.20

    # 2. Basis: discharge, ref: cycle 2
    _df2, sum_d2 = compute_cycle_summary(df, reference_cycle=2, retention_basis="discharge")
    assert sum_d2[0].retention_pct == pytest.approx((0.20 / 0.18) * 100.0)
    assert sum_d2[1].retention_pct == pytest.approx(100.0)
    assert sum_d2[2].retention_pct == pytest.approx((0.16 / 0.18) * 100.0)

    # 3. Basis: charge, ref: cycle 1
    _df3, sum_c1 = compute_cycle_summary(df, reference_cycle=1, retention_basis="charge")
    assert sum_c1[0].retention_pct == pytest.approx(100.0)
    assert sum_c1[1].retention_pct == pytest.approx((0.17 / 0.18) * 100.0)
    assert sum_c1[2].retention_pct == pytest.approx((0.15 / 0.18) * 100.0)


def test_jj3_validation(tmp_path: Path):
    """Validate ZQ3 efficiency metrics against approved Phase 1c report values.

    Expected CE (discharge-first):
    Cycle 1: 94.73 %
    Cycle 2: 97.50 %
    Cycle 3: 97.81 %
    Cycle 4: NaN (incomplete cycle)
    """
    jj3_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    if not jj3_file.exists():
        pytest.skip(f"Sample file {jj3_file.name} not found.")

    db_path = tmp_path / "jj3_eff.batdb"
    db = ProjectDatabase.create_new(db_path, overwrite=True)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    res = service.import_files([jj3_file])
    assert len(res.imported_files) == 1

    exp = catalog.search_experiments()[0]
    members = catalog.get_experiment_members(exp["experiment_id"])
    ds_id = exp.get("merged_dataset_id") or members[0]["dataset_id"]
    df = catalog.get_timeseries(ds_id)

    meta = catalog.get_dataset_metadata(ds_id)
    first_hc = meta.first_half_cycle if meta else exp.get("first_half_cycle")
    sum_df, rows = compute_cycle_summary(df, first_half_cycle=first_hc)

    assert len(rows) >= 4
    assert len(sum_df) >= 4
    # Cycle 1
    assert rows[0].cycle == 1
    assert rows[0].is_complete is True
    assert rows[0].coulombic_efficiency_pct == pytest.approx(94.73, abs=0.05)

    # Cycle 2
    assert rows[1].cycle == 2
    assert rows[1].is_complete is True
    assert rows[1].coulombic_efficiency_pct == pytest.approx(97.50, abs=0.05)

    # Cycle 3
    assert rows[2].cycle == 3
    assert rows[2].is_complete is True
    assert rows[2].coulombic_efficiency_pct == pytest.approx(97.81, abs=0.05)

    # Cycle 4 (incomplete)
    assert rows[3].cycle == 4
    assert rows[3].is_complete is False
    assert rows[3].coulombic_efficiency_pct is None or math.isnan(rows[3].coulombic_efficiency_pct)

    db.close()


def test_ses08_merged_validation(tmp_path: Path):
    """Validate XCL08 merged efficiency metrics against approved Phase 1c report values.

    Expected CE (discharge-first):
    Cycle 1: 92.76 %
    Cycle 2: 96.65 %
    Cycle 3: 97.32 %
    Cycle 4: NaN (incomplete cycle)
    """
    f1 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f2 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt"
    if not f1.exists() or not f2.exists():
        pytest.skip("XCL08 sample files not found.")

    db_path = tmp_path / "ses08_eff.batdb"
    db = ProjectDatabase.create_new(db_path, overwrite=True)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    res = service.import_files([f1, f2])
    assert len(res.imported_files) == 2

    exps = catalog.list_experiments()
    ses_exp = next(e for e in exps if "XCL08" in e["name"] or "B24" in e["name"])
    merged_id = ses_exp["merged_dataset_id"]
    df = catalog.get_timeseries(merged_id)

    meta = catalog.get_dataset_metadata(merged_id)
    sum_df, rows = compute_cycle_summary(df, first_half_cycle=meta.first_half_cycle)

    assert len(rows) >= 4
    assert len(sum_df) >= 4
    # Cycle 1
    assert rows[0].cycle == 1
    assert rows[0].is_complete is True
    assert rows[0].coulombic_efficiency_pct == pytest.approx(92.76, abs=0.05)

    # Cycle 2
    assert rows[1].cycle == 2
    assert rows[1].is_complete is True
    assert rows[1].coulombic_efficiency_pct == pytest.approx(96.65, abs=0.05)

    # Cycle 3
    assert rows[2].cycle == 3
    assert rows[2].is_complete is True
    assert rows[2].coulombic_efficiency_pct == pytest.approx(97.32, abs=0.05)

    # Cycle 4 (incomplete)
    assert rows[3].cycle == 4
    assert rows[3].is_complete is False
    assert rows[3].coulombic_efficiency_pct is None or math.isnan(rows[3].coulombic_efficiency_pct)

    db.close()


def test_data_tab_matches_cycle_summary(tmp_path: Path):
    """Verify single source of truth: Data tab cycle summary uses exact compute_cycle_summary DataFrame."""
    jj3_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    if not jj3_file.exists():
        pytest.skip("ZQ3 sample file not found.")

    db_path = tmp_path / "jj3_sync.batdb"
    db = ProjectDatabase.create_new(db_path, overwrite=True)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    res = service.import_files([jj3_file])
    assert len(res.imported_files) == 1

    exp = catalog.search_experiments()[0]
    members = catalog.get_experiment_members(exp["experiment_id"])
    ds_id = exp.get("merged_dataset_id") or members[0]["dataset_id"]
    df = catalog.get_timeseries(ds_id)
    meta = catalog.get_dataset_metadata(ds_id)
    first_hc = meta.first_half_cycle if meta else exp.get("first_half_cycle")

    sum_df, rows = compute_cycle_summary(
        df,
        first_half_cycle=first_hc,
        mode="nominal",
    )
    assert not sum_df.empty
    assert "Cycle" in sum_df.columns
    assert "CE (%)" in sum_df.columns
    assert "Retention (%)" in sum_df.columns
    assert len(sum_df) == len(rows)

    db.close()


def test_compute_cycle_summary_missing_normalization_raises():
    """Verify compute_cycle_summary strictly raises ValueError when required divisor is missing."""
    df = pd.DataFrame(
        [
            {
                TIME_COL: 0.0,
                VOLTAGE_COL: 3.5,
                CURRENT_COL: -0.05,
                CYCLE_COL: 1,
                HALF_CYCLE_COL: 1,
                STEP_TYPE_COL: "discharge",
            },
            {
                TIME_COL: 3600.0,
                VOLTAGE_COL: 2.0,
                CURRENT_COL: -0.05,
                CYCLE_COL: 1,
                HALF_CYCLE_COL: 1,
                STEP_TYPE_COL: "discharge",
            },
        ]
    )

    # 1. Specific mode without active mass
    with pytest.raises(ValueError, match="(?i)active mass"):
        compute_cycle_summary(df, mode="specific", active_mass_g=None)

    with pytest.raises(ValueError, match="(?i)active mass"):
        compute_cycle_summary(df, mode="specific", active_mass_g=0.0)

    # 2. Areal mode without electrode area
    with pytest.raises(ValueError, match="(?i)electrode area"):
        compute_cycle_summary(df, mode="areal", area_cm2=None)

    with pytest.raises(ValueError, match="(?i)electrode area"):
        compute_cycle_summary(df, mode="areal", area_cm2=0.0)


def test_profile_end_capacity_matches_cycle_summary(tmp_path: Path):
    """Verify that profile end capacity equals the cycle-summary capacity for sample files."""
    from kabal.core.analysis.profiles import prepare_profile_series

    # Test ZQ3
    jj3_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    if jj3_file.exists():
        db_path = tmp_path / "jj3_comp.batdb"
        db = ProjectDatabase.create_new(db_path, overwrite=True)
        catalog = CatalogManager(db)
        service = ImportService(db, catalog)
        service.import_files([jj3_file])

        exp = catalog.search_experiments()[0]
        members = catalog.get_experiment_members(exp["experiment_id"])
        ds_id = exp.get("merged_dataset_id") or members[0]["dataset_id"]
        df = catalog.get_timeseries(ds_id)
        first_hc = exp.get("first_half_cycle") or "discharge"

        _, eff_rows = compute_cycle_summary(df, first_half_cycle=first_hc, mode="nominal")
        traces = prepare_profile_series(df, exp_metadata=exp, mode="nominal")

        for r in eff_rows:
            if not r.is_complete:
                continue
            dis_traces = [t for t in traces if t.cycle == r.cycle and t.direction == "discharge"]
            ch_traces = [t for t in traces if t.cycle == r.cycle and t.direction == "charge"]
            if dis_traces:
                assert dis_traces[0].raw_max_capacity == pytest.approx(r.q_discharge_disp, rel=1e-5)
            if ch_traces:
                assert ch_traces[0].raw_max_capacity == pytest.approx(r.q_charge_disp, rel=1e-5)

        db.close()

    # Test XCL08 merged
    f1 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    f2 = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt"
    if f1.exists() and f2.exists():
        db_path = tmp_path / "ses08_comp.batdb"
        db = ProjectDatabase.create_new(db_path, overwrite=True)
        catalog = CatalogManager(db)
        service = ImportService(db, catalog)
        service.import_files([f1, f2])

        exps = catalog.list_experiments()
        exp = exps[0]
        ds_id = exp.get("merged_dataset_id")
        df = catalog.get_timeseries(ds_id)
        first_hc = exp.get("first_half_cycle") or "discharge"

        _, eff_rows = compute_cycle_summary(df, first_half_cycle=first_hc, mode="nominal")
        traces = prepare_profile_series(df, exp_metadata=exp, mode="nominal")

        for r in eff_rows:
            if not r.is_complete:
                continue
            dis_traces = [t for t in traces if t.cycle == r.cycle and t.direction == "discharge"]
            ch_traces = [t for t in traces if t.cycle == r.cycle and t.direction == "charge"]
            if dis_traces:
                assert dis_traces[0].raw_max_capacity == pytest.approx(r.q_discharge_disp, rel=1e-5)
            if ch_traces:
                assert ch_traces[0].raw_max_capacity == pytest.approx(r.q_charge_disp, rel=1e-5)

        db.close()


def test_current_filter_excludes_majority_rest_points_without_step_type():
    """Verify that a half-cycle with 70% rest points and no step_type column excludes the rests."""
    from kabal.core.analysis.filter import compute_active_current_mask

    # 300 active points at 1 mA (0.001 A)
    n_active = 300
    active_current = np.full(n_active, 1e-3) + np.linspace(-1e-5, 1e-5, n_active)

    # 700 rest points with noise current around 1e-10 A (70% rest)
    n_rest = 700
    rest_current = np.random.default_rng(42).uniform(-1e-10, 1e-10, n_rest)

    all_current = np.concatenate([active_current, rest_current])
    df_half_cycle = pd.DataFrame(
        {
            "current_A": all_current,
            "voltage_V": np.linspace(3.0, 4.2, len(all_current)),
        }
    )

    # No step_type column present
    assert "step_type" not in df_half_cycle.columns

    mask = compute_active_current_mask(df_half_cycle)

    # All active points should be retained
    assert mask[:n_active].all()
    # All 70% rest points must be excluded
    assert not mask[n_active:].any()
    assert mask.sum() == n_active
