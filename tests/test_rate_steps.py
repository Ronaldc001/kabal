"""Rate-step detection from the measured current (Phase 12a, ``core/analysis/rate.py``), on synthetic data with known answers.

Every synthetic half-cycle is a constant current for a fixed time, so the expected steps, cycle ranges and currents are known exactly.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.rate import (
    ROLE_FORMATION,
    ROLE_POST_RATE,
    ROLE_RATE,
    ROLE_RECOVERY,
    ProgrammedSegment,
    cluster_currents,
    detect_rate_steps,
    dominant_current_A,
    format_current,
    half_cycle_currents,
    is_rate_series,
    one_c_capacity_Ah,
    steps_to_blocks,
)
from kabal.core.model import CURRENT_COL, TIME_COL, VOLTAGE_COL
from kabal.core.segmentation import segment_timeseries


def _protocol(steps: list[tuple[float, int]], *, noise: float = 0.0, seed: int = 0, dt: float = 10.0, pts: int = 30) -> pd.DataFrame:
    """Charge-first CC cycling: ``steps`` = [(|I| in A, number of cycles), ...]; each half-cycle has ``pts`` points ``dt`` apart, separated
    by one rest point. ``noise`` is a relative Gaussian noise on the current."""
    rng = np.random.default_rng(seed)
    t, v, i = [], [], []
    now = 0.0
    for current, n_cycles in steps:
        for _ in range(n_cycles):
            for sign in (+1, -1):
                for k in range(pts):
                    t.append(now)
                    v.append(3.0 + sign * 0.5 * k / pts)
                    i.append(sign * current * (1.0 + noise * rng.standard_normal()))
                    now += dt
                t.append(now)
                v.append(3.0)
                i.append(0.0)
                now += dt
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: v, CURRENT_COL: i})
    seg, _ = segment_timeseries(df, first_half_cycle="charge")
    return seg


def _ranges(steps):
    return [(s.start_cycle, s.end_cycle) for s in steps]


def test_a_lower_current_after_the_highest_is_post_rate_not_recovery() -> None:
    # review answer 2 (2026-11-04): recovery only on a return to the FIRST step's current; 1 µA after 2 µA ... 20 µA is post-rate
    df = _protocol([(2e-6, 3), (5e-6, 2), (10e-6, 2), (20e-6, 2), (1e-6, 3)])
    steps = detect_rate_steps(df)
    assert _ranges(steps) == [(1, 3), (4, 5), (6, 7), (8, 9), (10, 12)]
    assert [s.current_A for s in steps] == pytest.approx([2e-6, 5e-6, 10e-6, 20e-6, 1e-6])
    assert [s.role for s in steps] == [ROLE_RATE, ROLE_RATE, ROLE_RATE, ROLE_RATE, ROLE_POST_RATE]
    assert ROLE_RECOVERY not in [s.role for s in steps]
    assert [s.label for s in steps] == ["2 µA", "5 µA", "10 µA", "20 µA", "1 µA"]


def test_return_to_the_first_current_is_recovery_not_a_new_rate() -> None:
    steps = detect_rate_steps(_protocol([(1e-4, 2), (2e-4, 2), (5e-4, 2), (1e-4, 2)]))
    assert [s.role for s in steps] == [ROLE_RATE, ROLE_RATE, ROLE_RATE, ROLE_RECOVERY]


def test_only_the_first_return_is_recovery_and_later_steps_are_post_rate() -> None:
    steps = detect_rate_steps(_protocol([(1e-4, 2), (5e-4, 2), (2e-4, 2), (1e-4, 2), (3e-4, 2)]))
    assert [s.role for s in steps] == [ROLE_RATE, ROLE_RATE, ROLE_POST_RATE, ROLE_RECOVERY, ROLE_POST_RATE]


def test_a_descending_protocol_has_neither_recovery_nor_post_rate() -> None:
    steps = detect_rate_steps(_protocol([(5e-4, 2), (2e-4, 2), (1e-4, 2)]))
    assert [s.role for s in steps] == [ROLE_RATE, ROLE_RATE, ROLE_RATE]


def test_variable_number_of_cycles_and_a_single_cycle_step() -> None:
    steps = detect_rate_steps(_protocol([(1e-4, 1), (2e-4, 3), (4e-4, 10)]))
    assert [s.n_cycles for s in steps] == [1, 3, 10]


def test_noise_within_tolerance_does_not_split_steps() -> None:
    steps = detect_rate_steps(_protocol([(1e-4, 4), (2e-4, 4)], noise=0.005, seed=3))
    assert _ranges(steps) == [(1, 4), (5, 8)]


def test_tolerance_edges() -> None:
    # 4 % apart: same rate at ±5 %; 6 % apart: two rates
    assert len(detect_rate_steps(_protocol([(1e-4, 2), (1.04e-4, 2)]))) == 1
    assert len(detect_rate_steps(_protocol([(1e-4, 2), (1.06e-4, 2)]))) == 2
    assert len(detect_rate_steps(_protocol([(1e-4, 2), (1.06e-4, 2)]), tolerance=0.10)) == 1


def test_single_current_gives_one_step_and_no_blocks() -> None:
    steps = detect_rate_steps(_protocol([(1e-4, 5)]))
    assert len(steps) == 1
    assert steps[0].role == ROLE_RATE


def test_programmed_segments_label_force_boundaries_and_warn_on_disagreement() -> None:
    df = _protocol([(2e-6, 2), (2e-6, 2), (5e-6, 2)])
    t = df[TIME_COL].to_numpy()
    # three programmed techniques; the cycle boundaries in time are found from the data itself
    hc = half_cycle_currents(df)
    end_c2 = float(hc[hc["cycle"] == 2]["t_end_s"].max())
    end_c4 = float(hc[hc["cycle"] == 4]["t_end_s"].max())
    segs = [
        ProgrammedSegment(float(t[0]), end_c2 + 1.0, 2e-6, 1, "a_01_BCD.mpr"),
        ProgrammedSegment(end_c2 + 1.0, end_c4 + 1.0, 2e-6, 3, "a_03_BCD.mpr"),
        ProgrammedSegment(end_c4 + 1.0, float(t[-1]), 4e-6, 5, "a_05_BCD.mpr"),  # programmed 4 µA, measured 5 µA
    ]
    steps = detect_rate_steps(df, programmed=segs)
    assert _ranges(steps) == [(1, 2), (3, 4), (5, 6)]  # a new technique is a new step even at the same current
    assert [s.technique_index for s in steps] == [1, 3, 5]
    assert steps[0].role == ROLE_FORMATION  # the next step repeats its current (amber suggestion)
    assert steps[2].label == "4 µA"  # labelled with the programmed current
    assert steps[2].warnings and "differs from the programmed" in steps[2].warnings[0]
    assert not steps[0].warnings and not steps[1].warnings


def test_techniques_without_a_programmed_current_never_split_a_constant_current_run() -> None:
    # regression (T02 golden, Phase 12a): linked Modulo Bat techniques in C / N mode at one current are ONE step
    df = _protocol([(1e-4, 4)])
    t = df[TIME_COL].to_numpy()
    mid = float(t[len(t) // 2])
    segs = [ProgrammedSegment(float(t[0]), mid, None, 3), ProgrammedSegment(mid, float(t[-1]), None, 5)]
    steps = detect_rate_steps(df, programmed=segs)
    assert len(steps) == 1 and steps[0].label == "100 µA"


def test_c_rate_label_uses_the_specific_capacity_basis() -> None:
    exp = {"theoretical_capacity_mAh_g": 100.0, "active_mass_g": 0.002}  # 1C = 0.2 mAh -> 0.2 mA
    one_c = one_c_capacity_Ah(exp)
    assert one_c == pytest.approx(2e-4)
    steps = detect_rate_steps(_protocol([(1e-5, 2), (2e-4, 2)]), one_c_Ah=one_c)
    assert steps[0].c_rate == pytest.approx(0.05)
    assert steps[0].label == "10 µA · C/20"
    assert steps[1].label == "200 µA · 1C"
    assert one_c_capacity_Ah({"theoretical_capacity_mAh_g": None, "active_mass_g": 0.002}) is None


def test_asymmetric_protocol_steps_follow_the_varying_direction() -> None:
    rows_t, rows_i = [], []
    now = 0.0
    for dis in (1e-4, 1e-4, 4e-4, 4e-4):  # charge always 1e-4
        for cur in (1e-4, -dis):
            for _ in range(20):
                rows_t.append(now)
                rows_i.append(cur)
                now += 5.0
    df = pd.DataFrame({TIME_COL: rows_t, VOLTAGE_COL: np.full(len(rows_t), 3.0), CURRENT_COL: rows_i})
    seg, _ = segment_timeseries(df, first_half_cycle="charge")
    steps = detect_rate_steps(seg)
    assert _ranges(steps) == [(1, 2), (3, 4)]
    assert steps[1].charge_A == pytest.approx(1e-4)
    assert steps[1].discharge_A == pytest.approx(4e-4)


def test_blocks_carry_role_and_label() -> None:
    steps = detect_rate_steps(_protocol([(1e-4, 2), (3e-4, 2), (1e-4, 2)]))
    blocks = steps_to_blocks(steps)
    assert [(b.start_cycle, b.end_cycle, b.role) for b in blocks] == [(1, 2, "rate"), (3, 4, "rate"), (5, 6, "recovery")]
    assert blocks[0].c_rate_label == "100 µA"


def test_cluster_and_helpers() -> None:
    assert cluster_currents([1.0, 1.02, 2.0, 1.99, 4.0]) == [0, 0, 1, 1, 2]
    assert cluster_currents([]) == []
    assert format_current(2e-6) == "2 µA"
    assert format_current(1.5e-3) == "1.5 mA"
    assert format_current(1e-3) == "1 mA"
    assert format_current(None) == "—"
    assert is_rate_series([1e-4, 2e-4]) and not is_rate_series([1e-4, 1.01e-4]) and not is_rate_series([1e-4, None])
    df = _protocol([(3e-5, 1)])
    assert dominant_current_A(df) == pytest.approx(3e-5)
    assert dominant_current_A(pd.DataFrame()) is None
    assert detect_rate_steps(pd.DataFrame()) == []
