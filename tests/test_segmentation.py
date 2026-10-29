"""Tests for the segmentation engine."""

import numpy as np
import pandas as pd
import pytest

from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    HALF_CYCLE_COL,
    STEP_INDEX_COL,
    TIME_COL,
    VOLTAGE_COL,
)
from kabal.core.segmentation import (
    assign_cycles,
    compute_c_rates,
    compute_half_cycles,
    integrate_half_cycle_quantities,
    segment_timeseries,
)


def test_synthetic_constant_current_integration():
    """Verify capacity and energy integration on known constant current data."""
    # 1 hour of CC charge at 1.0 A and 3.5 V
    # Q = 1.0 A * 1.0 h = 1.0 Ah
    # E = 3.5 V * 1.0 A * 1.0 h = 3.5 Wh
    time_s = np.linspace(0, 3600, 3601)  # 1 sec steps
    voltage_V = np.full_like(time_s, 3.5)
    current_A = np.full_like(time_s, 1.0)
    half_cycles = np.ones(len(time_s), dtype=int)

    cap_Ah, energy_Wh = integrate_half_cycle_quantities(time_s, voltage_V, current_A, half_cycles)

    assert pytest.approx(1.0, rel=1e-5) == cap_Ah[-1]
    assert pytest.approx(3.5, rel=1e-5) == energy_Wh[-1]
    assert cap_Ah[0] == 0.0
    assert energy_Wh[0] == 0.0


def test_synthetic_charge_first_cycling():
    """Test full cycle indexing for charge-first cell."""
    # Pattern: Charge (1h) -> Discharge (1h) -> Charge (1h) -> Discharge (1h)
    time_s = np.arange(0, 400, 10, dtype=float)  # 40 points
    current_A = np.zeros_like(time_s)
    current_A[0:10] = 0.5  # HC 1: Charge
    current_A[10:20] = -0.5  # HC 2: Discharge
    current_A[20:30] = 0.5  # HC 3: Charge
    current_A[30:40] = -0.5  # HC 4: Discharge

    hcs, dirs, first_dir = compute_half_cycles(time_s, current_A)
    assert first_dir == "charge"
    assert hcs.max() == 4

    cycles = assign_cycles(hcs, dirs, first_direction=first_dir)
    # Cycle 1 = HC 1 + HC 2
    # Cycle 2 = HC 3 + HC 4
    assert np.all(cycles[0:10] == 1)
    assert np.all(cycles[10:20] == 1)
    assert np.all(cycles[20:30] == 2)
    assert np.all(cycles[30:40] == 2)


def test_synthetic_discharge_first_cycling():
    """Test full cycle indexing for discharge-first cell (e.g. TiS2 or Li-free cathodes)."""
    # Pattern: Discharge -> Charge -> Discharge -> Charge
    time_s = np.arange(0, 400, 10, dtype=float)
    current_A = np.zeros_like(time_s)
    current_A[0:10] = -0.5  # HC 1: Discharge
    current_A[10:20] = 0.5  # HC 2: Charge
    current_A[20:30] = -0.5  # HC 3: Discharge
    current_A[30:40] = 0.5  # HC 4: Charge

    hcs, dirs, first_dir = compute_half_cycles(time_s, current_A)
    assert first_dir == "discharge"
    assert hcs.max() == 4

    cycles = assign_cycles(hcs, dirs, first_direction=first_dir)
    # Cycle 1 = HC 1 (Discharge) + HC 2 (Charge)
    # Cycle 2 = HC 3 (Discharge) + HC 4 (Charge)
    assert np.all(cycles[0:10] == 1)
    assert np.all(cycles[10:20] == 1)
    assert np.all(cycles[20:30] == 2)
    assert np.all(cycles[30:40] == 2)


def test_synthetic_discharge_only_separated_by_time_gap():
    """Verify that multiple discharge segments with time gaps increment half_cycle and reset capacity."""
    # Segment 1: t=0..100s at -1A (sampling dt=1s)
    t1 = np.arange(0, 101, 1, dtype=float)
    i1 = np.full_like(t1, -1.0)

    # Segment 2: t=1000..1100s at -1A (gap = 900s >> 10x median dt of 1s)
    t2 = np.arange(1000, 1101, 1, dtype=float)
    i2 = np.full_like(t2, -1.0)

    # Segment 3: t=3000..3100s at -1A
    t3 = np.arange(3000, 3101, 1, dtype=float)
    i3 = np.full_like(t3, -1.0)

    time_s = np.concatenate([t1, t2, t3])
    current_A = np.concatenate([i1, i2, i3])
    voltage_V = np.full_like(time_s, 2.0)

    df = pd.DataFrame(
        {
            TIME_COL: time_s,
            VOLTAGE_COL: voltage_V,
            CURRENT_COL: current_A,
        }
    )

    df_seg, first_dir = segment_timeseries(df)

    assert first_dir == "discharge"
    # Should detect 3 distinct half-cycles
    assert df_seg[HALF_CYCLE_COL].max() == 3

    # Verify capacity resets to 0 at the start of each segment
    for hc in [1, 2, 3]:
        sub = df_seg[df_seg[HALF_CYCLE_COL] == hc]
        assert sub[CAPACITY_COL].iloc[0] == 0.0
        # 100 s at 1 A = 100 / 3600 Ah = ~0.02778 Ah
        expected_cap = 100.0 / 3600.0
        assert pytest.approx(expected_cap, rel=1e-4) == sub[CAPACITY_COL].iloc[-1]


def test_synthetic_discharge_only_separated_by_step_index():
    """Verify that multiple discharge segments with sequence index (Ns) changes increment half_cycle."""
    # Continuous time (no large time gap), but Ns changes from 1 to 2 to 3
    time_s = np.arange(0, 300, 1, dtype=float)
    current_A = np.full_like(time_s, -0.5)
    voltage_V = np.full_like(time_s, 2.5)

    step_indices = np.zeros_like(time_s, dtype=int)
    step_indices[0:100] = 1
    step_indices[100:200] = 2
    step_indices[200:300] = 3

    df = pd.DataFrame(
        {
            TIME_COL: time_s,
            VOLTAGE_COL: voltage_V,
            CURRENT_COL: current_A,
            STEP_INDEX_COL: step_indices,
        }
    )

    df_seg, first_dir = segment_timeseries(df, step_indices=step_indices)

    assert first_dir == "discharge"
    assert df_seg[HALF_CYCLE_COL].max() == 3

    # Check capacity resets at each step index change
    for hc in [1, 2, 3]:
        sub = df_seg[df_seg[HALF_CYCLE_COL] == hc]
        assert sub[CAPACITY_COL].iloc[0] == 0.0
        # 99 s at 0.5 A = 49.5 / 3600 Ah
        expected_cap = (99.0 * 0.5) / 3600.0
        assert pytest.approx(expected_cap, rel=1e-4) == sub[CAPACITY_COL].iloc[-1]


def test_c_rate_calculation():
    """Test C-rate computation against capacity basis."""
    current_A = np.array([0.1, 0.1, 0.1, -0.2, -0.2])
    half_cycles = np.array([1, 1, 1, 2, 2])
    capacity_basis_Ah = 2.0  # 2 Ah cell

    c_rates = compute_c_rates(current_A, half_cycles, capacity_basis_Ah)

    # HC 1: 0.1 A / 2.0 Ah = 0.05 C (C/20)
    # HC 2: 0.2 A / 2.0 Ah = 0.10 C (C/10)
    assert pytest.approx(0.05) == c_rates[0]
    assert pytest.approx(0.10) == c_rates[3]
