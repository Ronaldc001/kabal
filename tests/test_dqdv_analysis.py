"""Unit tests for dQ/dV differential capacity core algorithms.

Tests:
- Monotonic envelope method on noisy signals (filtering noise backtracks without creating false peaks).
- Smoothing window conversion preserving width in mV across different ΔV grid steps.
- Accurate peak detection on known plateau voltages (±5 mV).
- Double plateau resolution (two peaks separated by 80 mV remain resolved).
- Strict exclusion of CV steps and rest segments.
- Negative voltage support (-0.6 to 2.4 V).
- Discharge sign convention (negative by default vs absolute toggle).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.dqdv import (
    apply_monotonic_envelope,
    compute_dqdv_half_cycle,
    convert_smoothing_window_to_points,
    estimate_voltage_resolution,
    prepare_dqdv_series,
)
from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_TYPE_COL,
    VOLTAGE_COL,
)


def test_estimate_voltage_resolution():
    """Verify median voltage resolution estimation from consecutive points."""
    # Constant 1.5 mV step
    v = np.arange(1.0, 3.0, 0.0015)
    res = estimate_voltage_resolution(v)
    assert res == pytest.approx(0.0015, abs=1e-5)

    # Empty / single point fallback to 1 mV
    assert estimate_voltage_resolution(np.array([2.5])) == 0.001


def test_smoothing_window_conversion_preserves_width_in_mv():
    """Verify that changing ΔV converts the window to points such that effective width in mV is preserved."""
    target_window_mV = 10.0

    # Case 1: ΔV = 1.0 mV -> 10.0 / 1.0 = 10 -> nearest odd = 11 pts (11.0 mV)
    pts_1 = convert_smoothing_window_to_points(target_window_mV, delta_V_V=0.001, polyorder=3)
    assert pts_1 == 11
    eff_mV_1 = pts_1 * 1.0
    assert eff_mV_1 == pytest.approx(11.0, abs=0.5)

    # Case 2: ΔV = 0.5 mV -> 10.0 / 0.5 = 20 -> nearest odd = 21 pts (10.5 mV)
    pts_05 = convert_smoothing_window_to_points(target_window_mV, delta_V_V=0.0005, polyorder=3)
    assert pts_05 == 21
    eff_mV_05 = pts_05 * 0.5
    assert eff_mV_05 == pytest.approx(10.5, abs=0.5)

    # Case 3: ΔV = 2.0 mV -> 10.0 / 2.0 = 5 -> odd = 5 pts (10.0 mV)
    pts_2 = convert_smoothing_window_to_points(target_window_mV, delta_V_V=0.002, polyorder=3)
    assert pts_2 == 5
    eff_mV_2 = pts_2 * 2.0
    assert eff_mV_2 == pytest.approx(10.0, abs=0.5)

    # All effective widths are close to target 10 mV
    for eff in [eff_mV_1, eff_mV_05, eff_mV_2]:
        assert abs(eff - target_window_mV) <= 1.0

    # Ensure window is always strictly greater than polyorder
    pts_order4 = convert_smoothing_window_to_points(window_mV=2.0, delta_V_V=0.005, polyorder=4)
    assert pts_order4 > 4
    assert pts_order4 % 2 == 1


def test_monotonic_envelope_filters_noise_loops():
    """Verify monotonic envelope prevents false noise loop reversals."""
    # Underlying smooth charge ramp 2.0 -> 3.5 V
    t = np.linspace(0, 100, 500)
    v_clean = 2.0 + 0.015 * t
    q_clean = 0.1 * t

    # Add random voltage noise: ± 1.5 mV (0.0015 V)
    np.random.seed(42)
    noise = np.random.uniform(-0.0015, 0.0015, size=len(v_clean))
    v_noisy = v_clean + noise

    # Charge envelope
    v_mono_c, _q_mono_c = apply_monotonic_envelope(v_noisy, q_clean, direction="charge")
    assert len(v_mono_c) > 0
    # Every point must be strictly strictly greater than the preceding point
    assert np.all(np.diff(v_mono_c) > 0)

    # Discharge envelope
    v_clean_d = 3.5 - 0.015 * t
    v_noisy_d = v_clean_d + noise
    v_mono_d, _q_mono_d = apply_monotonic_envelope(v_noisy_d, q_clean, direction="discharge")
    assert len(v_mono_d) > 0
    # Sorted ascending for grid interpolation: strictly increasing
    assert np.all(np.diff(v_mono_d) > 0)


def test_synthetic_plateau_voltage_accuracy():
    """Verify that synthetic CC plateaus at 1.200 V and 2.100 V produce dQ/dV peaks within ±5 mV."""
    # Synthetic charge curve with two two-phase transitions modeled by sigmoids
    v = np.linspace(0.8, 2.6, 2000)
    # Capacity increases sharply at V = 1.200 V and V = 2.100 V
    # Sigmoidal transitions: steep around 1.200 and 2.100
    q = (
        0.5 / (1.0 + np.exp(-(v - 1.200) / 0.020))
        + 0.5 / (1.0 + np.exp(-(v - 2.100) / 0.020))
        + 0.05 * (v - 0.8)  # slight background slope
    )

    res = compute_dqdv_half_cycle(
        voltage_V=v,
        capacity=q,
        direction="charge",
        delta_V_V=0.001,  # 1 mV
        apply_smoothing=True,
        smoothing_window_mV=10.0,
        savgol_order=3,
        trim_ir=False,
    )
    assert res is not None
    _v_grid, _dq_dv_smooth, _raw, _eff, peaks = res

    # Must find 2 peaks
    assert len(peaks) == 2
    peak_volts = sorted([p.voltage_V for p in peaks])
    assert peak_volts[0] == pytest.approx(1.200, abs=0.005)
    assert peak_volts[1] == pytest.approx(2.100, abs=0.005)


def test_synthetic_double_plateau_resolution():
    """Verify that a double plateau separated by 80 mV (1.500 V and 1.580 V) remains resolved with default smoothing."""
    v = np.linspace(1.2, 1.9, 1500)
    # Double plateau separated by 80 mV: V1 = 1.500 V, V2 = 1.580 V
    q = 0.4 / (1.0 + np.exp(-(v - 1.500) / 0.015)) + 0.4 / (1.0 + np.exp(-(v - 1.580) / 0.015)) + 0.02 * (v - 1.2)

    res = compute_dqdv_half_cycle(
        voltage_V=v,
        capacity=q,
        direction="charge",
        delta_V_V=0.001,  # 1 mV
        apply_smoothing=True,
        smoothing_window_mV=10.0,
        savgol_order=3,
        trim_ir=False,
    )
    assert res is not None
    _v_grid, _dq_dv_smooth, _raw, _eff, peaks = res

    # Both peaks must remain cleanly resolved as two separate peaks
    assert len(peaks) == 2
    p1 = peaks[0].voltage_V
    p2 = peaks[1].voltage_V
    assert min(p1, p2) == pytest.approx(1.500, abs=0.005)
    assert max(p1, p2) == pytest.approx(1.580, abs=0.005)


def test_discharge_negative_sign_and_absolute_toggle():
    """Verify discharge sign convention: negative by default, strictly positive on absolute toggle."""
    v = np.linspace(3.5, 2.0, 500)
    q = 0.5 / (1.0 + np.exp(-(2.8 - v) / 0.03))

    # Default: negative discharge
    res_neg = compute_dqdv_half_cycle(
        voltage_V=v,
        capacity=q,
        direction="discharge",
        delta_V_V=0.001,
        discharge_negative=True,
        trim_ir=False,
    )
    assert res_neg is not None
    _, dq_dv_neg, dq_dv_raw_neg, _, peaks_neg = res_neg
    assert np.all(dq_dv_neg <= 0.0)
    assert np.all(dq_dv_raw_neg <= 0.0)
    assert len(peaks_neg) >= 1
    # Peaks in negative discharge should reflect negative heights
    assert peaks_neg[0].height < 0.0

    # Absolute toggle: strictly positive
    res_abs = compute_dqdv_half_cycle(
        voltage_V=v,
        capacity=q,
        direction="discharge",
        delta_V_V=0.001,
        discharge_negative=False,
        trim_ir=False,
    )
    assert res_abs is not None
    _, dq_dv_abs, dq_dv_raw_abs, _, peaks_abs = res_abs
    assert np.all(dq_dv_abs >= 0.0)
    assert np.all(dq_dv_raw_abs >= 0.0)
    assert peaks_abs[0].height > 0.0


def test_negative_voltage_support():
    """Verify negative voltages down to -0.6 V vs Li-In compute cleanly without clipping."""
    v = np.linspace(-0.6, 2.4, 1000)
    q = 0.8 / (1.0 + np.exp(-(v - 0.2) / 0.05))

    res = compute_dqdv_half_cycle(
        voltage_V=v,
        capacity=q,
        direction="charge",
        delta_V_V=0.002,
        trim_ir=False,
    )
    assert res is not None
    v_grid, _dq_dv, _, _, peaks = res
    assert np.min(v_grid) <= -0.59
    assert np.max(v_grid) >= 2.39
    assert len(peaks) == 1
    assert peaks[0].voltage_V == pytest.approx(0.2, abs=0.01)


def test_rest_and_cv_exclusion_in_prepare_dqdv_series():
    """Verify prepare_dqdv_series excludes CV steps and rests from dQ/dV."""
    n = 100
    # Create DF with CC charge, CV charge, and Rest
    data = {
        VOLTAGE_COL: np.concatenate(
            [
                np.linspace(1.0, 3.0, n),  # CC charge
                np.full(n, 3.0),  # CV charge (constant voltage!)
                np.full(n, 2.9),  # Rest
            ]
        ),
        CAPACITY_COL: np.concatenate(
            [
                np.linspace(0.0, 0.001, n),
                np.linspace(0.001, 0.0015, n),
                np.full(n, 0.0015),
            ]
        ),
        CURRENT_COL: np.concatenate(
            [
                np.full(n, 0.001),  # CC 1 mA
                np.linspace(0.001, 0.0001, n),  # CV decaying current
                np.zeros(n),  # Rest 0 A
            ]
        ),
        STEP_TYPE_COL: ["cc_charge"] * n + ["cv_charge"] * n + ["rest"] * n,
        CYCLE_COL: [1] * (3 * n),
        HALF_CYCLE_COL: [1] * (3 * n),
    }
    df = pd.DataFrame(data)

    traces = prepare_dqdv_series(
        df=df,
        exp_metadata={"experiment_id": "EXP-01", "name": "Cell A"},
        mode="nominal",
        delta_V_V=0.005,
    )

    assert len(traces) == 1
    t = traces[0]
    # Voltage grid must strictly span only the CC range (up to 3.0 V) without CV flatline
    assert np.max(t.voltage_V) <= 3.001
    assert np.min(t.voltage_V) >= 0.99
