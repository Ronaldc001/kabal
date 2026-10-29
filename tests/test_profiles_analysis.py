"""Unit tests for charge/discharge profile extraction, LTTB downsampling, and capacity validation.

Per Phase 5 Requirements & Adjustments:
1. Sequential storage IDs (EXP-0001, EXP-0002) used in tests.
2. Capacity resets at every half-cycle.
3. Rescaling for nominal (mAh), specific (mAh/g), and areal (mAh/cm²).
4. Negative voltages (-0.6 to 3.7 V) are fully supported without clipping.
5. Control cells in specific mode require explicit reference mass.
6. Cycle selection: all if <= 10; otherwise 1, 2, 5, 10, 20... plus last.
7. Validation reports: XCL08 merged cycle 1 discharge = 0.23755 mAh (+- 0.5%);
   ZQ3 cycle 1 discharge = 1.8953 mAh (+- 0.5%).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.profiles import (
    get_default_cycle_selection,
    lttb_downsample,
    parse_cycle_spec,
    prepare_profile_series,
)
from kabal.core.model import (
    C_RATE_COL,
    CAPACITY_COL,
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


def _create_synthetic_cycling_df(
    n_cycles: int = 3,
    points_per_half: int = 50,
    has_negative_voltage: bool = False,
) -> pd.DataFrame:
    """Create a realistic segmented synthetic cycling DataFrame."""
    rows = []
    t_cursor = 0.0
    hc_id = 0

    for c in range(1, n_cycles + 1):
        # 1. Discharge
        hc_id += 1
        v_start = 3.8 if not has_negative_voltage else 2.5
        v_end = 2.0 if not has_negative_voltage else -0.5
        v_steps = np.linspace(v_start, v_end, points_per_half)
        # 1 Ah capacity integrated linearly
        q_steps = np.linspace(0.0, 0.001, points_per_half)  # 0 to 1 mAh in Ah

        for i in range(points_per_half):
            rows.append(
                {
                    TIME_COL: t_cursor,
                    VOLTAGE_COL: float(v_steps[i]),
                    CURRENT_COL: -0.001,  # -1 mA
                    HALF_CYCLE_COL: hc_id,
                    CYCLE_COL: c,
                    CAPACITY_COL: float(q_steps[i]),
                    STEP_TYPE_COL: "cc_discharge",
                    C_RATE_COL: 0.1,
                }
            )
            t_cursor += 36.0

        # 2. Charge
        hc_id += 1
        v_start = 2.0 if not has_negative_voltage else -0.5
        v_end = 3.8 if not has_negative_voltage else 3.6
        v_steps = np.linspace(v_start, v_end, points_per_half)
        q_steps = np.linspace(0.0, 0.00095, points_per_half)  # 0 to 0.95 mAh in Ah

        for i in range(points_per_half):
            rows.append(
                {
                    TIME_COL: t_cursor,
                    VOLTAGE_COL: float(v_steps[i]),
                    CURRENT_COL: 0.001,  # +1 mA
                    HALF_CYCLE_COL: hc_id,
                    CYCLE_COL: c,
                    CAPACITY_COL: float(q_steps[i]),
                    STEP_TYPE_COL: "cc_charge",
                    C_RATE_COL: 0.1,
                }
            )
            t_cursor += 36.0

    return pd.DataFrame(rows)


def test_prepare_profile_series_nominal_specific_areal():
    """Test capacity extraction and unit rescaling across nominal, specific, and areal modes."""
    df = _create_synthetic_cycling_df(n_cycles=2, points_per_half=30)
    exp_meta = {
        "experiment_id": "EXP-0001",
        "name": "B25 · Cell-1",
        "cell_role": "active",
        "active_mass_g": 0.002,  # 2 mg = 0.002 g
        "area_cm2": 1.5,
    }

    # 1. Nominal mode (mAh)
    traces_nom = prepare_profile_series(df, exp_meta, mode="nominal")
    assert len(traces_nom) == 4  # 2 cycles * 2 half-cycles (disch + ch)
    t1_nom = traces_nom[0]
    assert t1_nom.experiment_id == "EXP-0001"
    assert t1_nom.direction == "discharge"
    assert t1_nom.cycle == 1
    # Raw max capacity was 0.001 Ah = 1.0 mAh
    assert t1_nom.raw_max_capacity == pytest.approx(1.0)
    assert t1_nom.capacity_display[0] == pytest.approx(0.0)  # resets at half-cycle start
    assert t1_nom.capacity_display[-1] == pytest.approx(1.0)

    # 2. Specific mode (mAh / g)
    traces_spec = prepare_profile_series(df, exp_meta, mode="specific")
    t1_spec = traces_spec[0]
    # 1.0 mAh / 0.002 g = 500 mAh/g
    assert t1_spec.raw_max_capacity == pytest.approx(500.0)

    # 3. Areal mode (mAh / cm²)
    traces_areal = prepare_profile_series(df, exp_meta, mode="areal")
    t1_areal = traces_areal[0]
    # 1.0 mAh / 1.5 cm² = 0.66667 mAh/cm²
    assert t1_areal.raw_max_capacity == pytest.approx(1.0 / 1.5)


def test_negative_voltage_support_without_clipping():
    """Verify that negative voltages (e.g. -0.5 V to 3.6 V) are fully preserved and never clipped at 0."""
    df = _create_synthetic_cycling_df(n_cycles=1, points_per_half=20, has_negative_voltage=True)
    exp_meta = {
        "experiment_id": "EXP-0001",
        "name": "XCL08 · Reference",
        "cell_role": "active",
        "active_mass_g": 0.005,
    }

    traces = prepare_profile_series(df, exp_meta, mode="nominal")
    assert len(traces) == 2
    disch_trace = traces[0]
    assert np.min(disch_trace.voltage_V) < 0.0
    assert np.min(disch_trace.voltage_V) == pytest.approx(-0.5)


def test_control_cell_requires_reference_mass_in_specific_mode():
    """Verify that control cells block specific capacity without explicit reference mass."""
    df = _create_synthetic_cycling_df(n_cycles=1)
    exp_meta = {
        "experiment_id": "EXP-0002",
        "name": "B24 · Control",
        "cell_role": "control",
        "composite_mass_g": 0.00576,  # 5.76 mg
        "active_mass_g": None,
    }

    # Nominal mode works for control cells
    traces_nom = prepare_profile_series(df, exp_meta, mode="nominal")
    assert len(traces_nom) == 2

    # Specific mode without reference_mass_g MUST raise ValueError
    with pytest.raises(ValueError, match="Control cell has no active material"):
        prepare_profile_series(df, exp_meta, mode="specific", reference_mass_g=None)

    # Specific mode WITH explicit reference_mass_g succeeds
    traces_spec = prepare_profile_series(df, exp_meta, mode="specific", reference_mass_g=0.00576)
    assert len(traces_spec) == 2
    # 1.0 mAh / 0.00576 g = ~173.61 mAh/g
    assert traces_spec[0].raw_max_capacity == pytest.approx(1.0 / 0.00576)


def test_default_cycle_selection_logic():
    """Assert default cycle selection: all if <= 10; otherwise 1, 2, 5, 10, 20... plus last."""
    # Under or equal to 10 cycles: all selected
    cycles_small = list(range(1, 8))
    assert get_default_cycle_selection(cycles_small) == [1, 2, 3, 4, 5, 6, 7]

    cycles_ten = list(range(1, 11))
    assert get_default_cycle_selection(cycles_ten) == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

    # Large cycle count (e.g. 100 cycles)
    cycles_100 = list(range(1, 101))
    sel_100 = get_default_cycle_selection(cycles_100)
    assert sel_100 == [1, 2, 5, 10, 20, 50, 100]

    # Large cycle count ending on non-standard number (e.g. 42 cycles)
    cycles_42 = list(range(1, 43))
    sel_42 = get_default_cycle_selection(cycles_42)
    assert sel_42 == [1, 2, 5, 10, 20, 42]


def test_cycle_spec_parsing():
    """Verify parsing of explicit lists, ranges, every Nth, and keywords."""
    avail = list(range(1, 31))

    assert parse_cycle_spec("1, 2, 5", avail) == [1, 2, 5]
    assert parse_cycle_spec("1-5", avail) == [1, 2, 3, 4, 5]
    assert parse_cycle_spec("1..5", avail) == [1, 2, 3, 4, 5]
    assert parse_cycle_spec("first, last", avail) == [1, 30]
    assert parse_cycle_spec("every 10", avail) == [1, 11, 21]
    assert parse_cycle_spec("all", avail) == avail
    assert parse_cycle_spec("1, 5-8, last", avail) == [1, 5, 6, 7, 8, 30]


def test_lttb_downsampling_integrity():
    """Verify LTTB downsampling preserves endpoints, peaks, and respects bin count."""
    n_points = 20000
    x = np.linspace(0.0, 10.0, n_points)
    # Signal with a sharp distinct peak at x=5.0
    y = np.sin(x)
    y[10000] = 50.0  # Sharp peak

    down_x, down_y = lttb_downsample(x, y, n_bins=1000)
    assert len(down_x) == 1000
    assert len(down_y) == 1000
    # Endpoints preserved
    assert down_x[0] == x[0]
    assert down_y[0] == y[0]
    assert down_x[-1] == x[-1]
    assert down_y[-1] == y[-1]
    # Peak preserved
    assert np.max(down_y) == pytest.approx(50.0)

    # Small arrays untouched
    small_x = np.array([1.0, 2.0, 3.0])
    small_y = np.array([4.0, 5.0, 6.0])
    sx, _ = lttb_downsample(small_x, small_y, n_bins=5000)
    assert len(sx) == 3


def test_validation_reports_capacities(tmp_path: Path):
    """Assert plotted maximum capacities match validation reports within 0.5%.

    Validation targets:
    - XCL08 merged: 0.23755 mAh for cycle 1 discharge (+- 0.5%)
    - ZQ3: 1.8953 mAh for cycle 1 discharge (+- 0.5%)
    """
    db_file = tmp_path / "validation_proj.batdb"
    db = ProjectDatabase.create_new(db_file)
    service = ImportService(db)
    catalog = CatalogManager(db)

    # 1. XCL08 files
    ses_files = [
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt",
        DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__05_MB_C04.mpt",
    ]
    service.import_files(ses_files)

    exps = catalog.list_experiments()
    ses_exp = next(e for e in exps if "XCL08" in e["name"] or "B24" in e["name"])
    assert ses_exp["merged_dataset_id"] is not None

    df_ses = catalog.get_timeseries(ses_exp["merged_dataset_id"])
    ses_traces = prepare_profile_series(df_ses, ses_exp, mode="nominal", cycle_filter=[1], step_types=("discharge",))
    assert len(ses_traces) >= 1
    c1_disch_ses = ses_traces[0]
    assert c1_disch_ses.direction == "discharge"
    # Target: 0.23755 mAh within 0.5%
    assert c1_disch_ses.raw_max_capacity == pytest.approx(0.23755, rel=0.005)

    # 2. ZQ3 file
    jj3_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    service.import_files([jj3_file])

    exps_after = catalog.list_experiments()
    jj3_exp = next(e for e in exps_after if "ZQ3" in e["name"] or "B25" in e["name"])
    members_jj3 = catalog.get_experiment_members(jj3_exp["experiment_id"])
    ds_jj3_id = members_jj3[0]["dataset_id"]

    df_jj3 = catalog.get_timeseries(ds_jj3_id)
    jj3_traces = prepare_profile_series(df_jj3, jj3_exp, mode="nominal", cycle_filter=[1], step_types=("discharge",))
    assert len(jj3_traces) >= 1
    c1_disch_jj3 = jj3_traces[0]
    assert c1_disch_jj3.direction == "discharge"
    # Target: 1.8953 mAh within 0.5%
    assert c1_disch_jj3.raw_max_capacity == pytest.approx(1.8953, rel=0.005)

    db.close()


def test_synthetic_half_cycle_followed_by_rest_excludes_relaxation_points():
    """Verify that rest/relaxation points within a half-cycle are excluded from the V-Q profile.

    Per Phase 5 manual feedback:
    - Points under current (|I| > rest threshold) are plotted.
    - Post-cutoff rest relaxation points (voltage drop or upward hook at constant capacity) are excluded.
    - Initial IR drop is retained.
    - Plotted maximum capacity is unchanged.
    """
    rows = []
    # 1. Active CC discharge: starts with IR drop to 3.5 V, discharges to 2.0 V, accumulating 0.001 Ah (1 mAh)
    v_active = np.linspace(3.5, 2.0, 50)
    q_active = np.linspace(0.0, 0.001, 50)  # 0 to 1 mAh
    t = 0.0

    for i in range(50):
        rows.append(
            {
                TIME_COL: t,
                VOLTAGE_COL: float(v_active[i]),
                CURRENT_COL: -0.001,  # -1 mA
                HALF_CYCLE_COL: 1,
                CYCLE_COL: 1,
                CAPACITY_COL: float(q_active[i]),
                STEP_TYPE_COL: "cc_discharge",
                C_RATE_COL: 0.1,
            }
        )
        t += 10.0

    # 2. Post-cutoff relaxation rest inside the same half-cycle:
    # Current drops to 0, capacity remains 0.001 Ah, voltage relaxes upward from 2.0 V to 2.8 V
    v_rest = np.linspace(2.05, 2.8, 20)
    for i in range(20):
        rows.append(
            {
                TIME_COL: t,
                VOLTAGE_COL: float(v_rest[i]),
                CURRENT_COL: 0.0,  # 0 A (rest)
                HALF_CYCLE_COL: 1,
                CYCLE_COL: 1,
                CAPACITY_COL: 0.001,  # constant capacity
                STEP_TYPE_COL: "rest",
                C_RATE_COL: 0.0,
            }
        )
        t += 10.0

    df = pd.DataFrame(rows)
    exp_meta = {
        "experiment_id": "EXP-SYNTH-01",
        "name": "Synthetic Cell",
        "cell_role": "active",
    }

    traces = prepare_profile_series(df, exp_meta, mode="nominal", cycle_filter=[1])
    assert len(traces) == 1
    t1 = traces[0]

    # Exactly 50 active points kept; 20 rest points excluded
    assert t1.raw_point_count == 50
    assert len(t1.voltage_V) == 50

    # IR drop kept: initial voltage is 3.5 V
    assert t1.voltage_V[0] == pytest.approx(3.5)

    # Ends at cutoff voltage 2.0 V, NOT relaxation voltage 2.8 V
    assert t1.voltage_V[-1] == pytest.approx(2.0)

    # Maximum capacity is unchanged at exactly 1.0 mAh
    assert t1.raw_max_capacity == pytest.approx(1.0)
    assert t1.capacity_display[-1] == pytest.approx(1.0)
