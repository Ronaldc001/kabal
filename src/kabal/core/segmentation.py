"""Segmentation engine for battery cycling datasets.

Per PRD Section 6.1 and Section 6.3:
- Internal units are SI (seconds, volts, amperes, ampere-hours, watt-hours).
- Sign convention: positive = charge, negative = discharge.
- Capacity: cumulative ∫|I|dt reset to 0 at the start of each half-cycle, always positive.
- Energy: cumulative ∫|V·I|dt reset per half-cycle.
- Half-cycle detection:
  - Current sign transitions (charge ↔ discharge), ignoring rests.
  - Step/sequence index changes (e.g. Ns, cycle number) as primary boundary cue.
  - Time gaps (> 10x median Δt) as fallback boundary cue for separated single-direction files.
- Cycle definition: starts at 1, cycle = first_half_cycle direction + subsequent opposite half-cycle.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from kabal.core.model import (
    C_RATE_COL,
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    ENERGY_COL,
    HALF_CYCLE_COL,
    STEP_INDEX_COL,
    STEP_TYPE_COL,
    TIME_COL,
    VOLTAGE_COL,
)

#: Hold detection (Phase 12, design 3.4): the potentiostatic part of a CC-CV step, or a CA step inside a cycling series. A hold keeps
#: the voltage within ``HOLD_V_TOL`` of its median while the current falls below ``(1 - HOLD_I_TOL)`` of the CC current and decays by at
#: least ``HOLD_DECAY`` (first / last current); a CC step on a flat plateau keeps its current and is never a hold.
HOLD_V_TOL = 0.005
HOLD_I_TOL = 0.05
HOLD_DECAY = 1.5
#: a hold step that follows a CC step of the same direction continues its half-cycle when it starts within this voltage of the CC end
HOLD_JOIN_V = 0.02
HOLD_MIN_POINTS = 3


def _decays(abs_i: np.ndarray) -> bool:
    """The current falls by at least HOLD_DECAY from the start to the end (medians of the first / last few points)."""
    k = max(1, min(5, len(abs_i) // 4))
    start, end = float(np.median(abs_i[:k])), float(np.median(abs_i[-k:]))
    return end > 0 and start / end >= HOLD_DECAY


def is_hold_segment(voltage_V: np.ndarray, current_A: np.ndarray) -> bool:
    """True when a step under current is potentiostatic: flat voltage (within +/- HOLD_V_TOL of its median) and a decaying current."""
    if len(voltage_V) < HOLD_MIN_POINTS:
        return False
    v = np.asarray(voltage_V, dtype=float)
    if not np.all(np.isfinite(v)) or np.max(np.abs(v - np.median(v))) > HOLD_V_TOL:
        return False
    return _decays(np.abs(np.asarray(current_A, dtype=float)))


def detect_holds(
    voltage_V: np.ndarray,
    current_A: np.ndarray,
    half_cycles: np.ndarray,
    rest_threshold_A: float = 1e-9,
) -> np.ndarray:
    """Boolean mask of the hold points (the CV part of a CC-CV half-cycle, or a CA hold joined to it).

    Per half-cycle: the CC current is the median |I| of the points within HOLD_I_TOL of the 95th percentile; hold candidates are the
    later points below ``(1 - HOLD_I_TOL)`` of it whose voltage stays within HOLD_V_TOL of the candidates' median and whose current decays.
    """
    n = len(current_A)
    mask = np.zeros(n, dtype=bool)
    if n == 0 or voltage_V is None or len(voltage_V) != n:
        return mask
    v_all = np.asarray(voltage_V, dtype=float)
    i_all = np.asarray(current_A, dtype=float)
    hcs = np.asarray(half_cycles)
    sel = np.flatnonzero((np.abs(i_all) > rest_threshold_A) & (hcs > 0))
    if len(sel) == 0:
        return mask
    sel = sel[np.argsort(hcs[sel], kind="stable")]  # points of each half-cycle together, in time order
    cuts = np.flatnonzero(np.diff(hcs[sel])) + 1
    for idx in np.split(sel, cuts):
        if len(idx) < HOLD_MIN_POINTS + 1:
            continue
        abs_i = np.abs(i_all[idx])
        p95 = float(np.percentile(abs_i, 95))
        i_cc = float(np.median(abs_i[abs_i >= (1.0 - HOLD_I_TOL) * p95]))
        below = abs_i < (1.0 - HOLD_I_TOL) * i_cc
        if not below.any():
            continue
        first_cc = int(np.argmax(~below))  # holds come after the CC part
        cand = below & (np.arange(len(idx)) > first_cc)
        if cand.sum() < HOLD_MIN_POINTS:
            continue
        v = v_all[idx]
        v_hold = float(np.median(v[cand]))
        hold = cand & (np.abs(v - v_hold) <= HOLD_V_TOL)
        if hold.sum() < HOLD_MIN_POINTS or not _decays(abs_i[hold]):
            continue
        # the start of the hold, while its current is still within HOLD_I_TOL of the CC current: the points just before it at the
        # hold voltage (the potentiostat holds from the moment the limit is reached)
        k = int(np.argmax(hold))
        while k > 0 and not hold[k - 1] and abs(v[k - 1] - v_hold) <= HOLD_V_TOL:
            k -= 1
            hold[k] = True
        mask[idx[hold]] = True
    return mask


def compute_half_cycles(
    time_s: np.ndarray,
    current_A: np.ndarray,
    step_indices: np.ndarray | None = None,
    rest_threshold_A: float = 1e-9,
    time_gap_factor: float = 10.0,
    voltage_V: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, str]:
    """Segment cycling time-series into half-cycles.

    With ``voltage_V``, a potentiostatic hold step (CV / CA) that follows a CC step of the same direction at the same voltage stays in
    that half-cycle instead of starting a new one (Phase 12: CA counts as cycling only as a hold step inside a series).

    Returns:
        half_cycles: 1D int array of half-cycle indices (0 for pre-test rest, 1..N for half-cycles)
        half_cycle_directions: 1D str array ("charge", "discharge", "rest") per half-cycle index
        first_half_cycle_direction: "charge" or "discharge"
    """
    n = len(time_s)
    if n == 0:
        return np.array([], dtype=int), np.array([], dtype=object), "charge"

    # Determine sign state per point: 1 for charge, -1 for discharge, 0 for rest
    states = np.zeros(n, dtype=int)
    states[current_A > rest_threshold_A] = 1
    states[current_A < -rest_threshold_A] = -1

    # Compute time deltas and typical sampling interval
    dt = np.diff(time_s, prepend=time_s[0])
    positive_dt = dt[dt > 0]
    median_dt = np.median(positive_dt) if len(positive_dt) > 0 else 1.0
    time_gap_threshold = time_gap_factor * median_dt

    # first point of each run of one step index that is a hold continuing the previous CC half-cycle (not a new half-cycle)
    hold_starts: set[int] = set()
    if voltage_V is not None and step_indices is not None and len(voltage_V) == n and n > 1:
        v_arr = np.asarray(voltage_V, dtype=float)
        steps_arr = np.asarray(step_indices)
        bounds = np.flatnonzero(steps_arr[1:] != steps_arr[:-1]) + 1
        starts = np.concatenate(([0], bounds))
        ends = np.concatenate((bounds, [n]))
        for a, b in zip(starts, ends, strict=True):
            if a == 0:
                continue
            act = np.flatnonzero(states[a:b] != 0) + a
            prev_act = np.flatnonzero(states[:a] != 0)
            if len(act) == 0 or len(prev_act) == 0 or states[prev_act[-1]] != states[act[0]]:
                continue
            if abs(v_arr[act[0]] - v_arr[prev_act[-1]]) > HOLD_JOIN_V:
                continue
            if is_hold_segment(v_arr[act], current_A[act]):
                hold_starts.add(int(a))

    half_cycles = np.zeros(n, dtype=int)
    current_hc = 0
    active_direction = 0  # 1 for charge, -1 for discharge
    directions_list: list[str] = ["rest"]  # index 0 is rest/unassigned

    first_direction: str | None = None

    for i in range(n):
        state = states[i]

        if state == 0:
            # Point is at rest
            half_cycles[i] = current_hc
            continue

        # Active point (charge or discharge)
        is_new_hc = False

        if current_hc == 0:
            # First active segment in the file
            is_new_hc = True
        elif state != active_direction:
            # Direction reversal (charge ↔ discharge)
            is_new_hc = True
        else:
            # Same direction as previous active segment.
            # Check primary signal: step_index (Ns) change
            step_change = step_indices is not None and i > 0 and step_indices[i] != step_indices[i - 1]
            if (step_change and not _in_hold_run(i, hold_starts, step_indices)) or dt[i] > time_gap_threshold:
                is_new_hc = True

        if is_new_hc:
            current_hc += 1
            active_direction = state
            dir_str = "charge" if state > 0 else "discharge"
            directions_list.append(dir_str)
            if first_direction is None:
                first_direction = dir_str

        half_cycles[i] = current_hc

    if first_direction is None:
        first_direction = "charge"

    return half_cycles, np.array(directions_list, dtype=object), first_direction


def _in_hold_run(i: int, hold_starts: set[int], step_indices: np.ndarray | None) -> bool:
    """True when point ``i`` belongs to a step run that starts at one of ``hold_starts``."""
    if not hold_starts or step_indices is None:
        return False
    j = i
    while j > 0 and step_indices[j - 1] == step_indices[i]:
        j -= 1
    return j in hold_starts


def assign_cycles(
    half_cycles: np.ndarray,
    half_cycle_directions: np.ndarray,
    first_direction: str = "charge",
) -> np.ndarray:
    """Assign cycle index starting at 1 per PRD Section 6.3.

    A cycle consists of the first_half_cycle direction followed by the opposite direction.
    """
    n = len(half_cycles)
    cycles = np.zeros(n, dtype=int)
    if n == 0 or len(half_cycle_directions) <= 1:
        return cycles

    # Map each half-cycle ID to a cycle number
    max_hc = half_cycles.max()
    hc_to_cycle = np.zeros(max_hc + 1, dtype=int)

    current_cycle = 1
    cycle_started = False

    for hc_id in range(1, max_hc + 1):
        direction = half_cycle_directions[hc_id]
        if direction == first_direction:
            if cycle_started:
                current_cycle += 1
            cycle_started = True
            hc_to_cycle[hc_id] = current_cycle
        else:
            # Opposite direction completes the current cycle
            hc_to_cycle[hc_id] = current_cycle

    for i in range(n):
        hc = half_cycles[i]
        if hc > 0:
            cycles[i] = hc_to_cycle[hc]

    return cycles


def integrate_half_cycle_quantities(
    time_s: np.ndarray,
    voltage_V: np.ndarray,
    current_A: np.ndarray,
    half_cycles: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute cumulative capacity (Ah) and energy (Wh) reset to 0 per half-cycle.

    Fully vectorized trapezoidal integration across half-cycles without Python loops.
    Capacity: ∫|I|dt / 3600 (always positive).
    Energy: ∫|V·I|dt / 3600.
    """
    n = len(time_s)
    if n <= 1:
        return np.zeros(n, dtype=float), np.zeros(n, dtype=float)

    dt = np.diff(time_s, prepend=time_s[0])
    dt = np.maximum(dt, 0.0)

    # Mark boundary transitions: index 0 or when half_cycle changes
    hc_change = np.empty(n, dtype=bool)
    hc_change[0] = True
    hc_change[1:] = half_cycles[1:] != half_cycles[:-1]

    # At boundaries or where half_cycle == 0, dt contribution is 0
    dt[hc_change | (half_cycles == 0)] = 0.0

    i_abs = np.abs(current_A)
    p_abs = np.abs(voltage_V * current_A)

    i_prev = np.empty_like(i_abs)
    i_prev[0] = i_abs[0]
    i_prev[1:] = i_abs[:-1]

    p_prev = np.empty_like(p_abs)
    p_prev[0] = p_abs[0]
    p_prev[1:] = p_abs[:-1]

    i_trapz = 0.5 * (i_abs + i_prev)
    p_trapz = 0.5 * (p_abs + p_prev)

    d_cap = (i_trapz * dt) / 3600.0
    d_energy = (p_trapz * dt) / 3600.0

    cum_cap = np.cumsum(d_cap)
    cum_eng = np.cumsum(d_energy)

    # Subtract baseline offset for each half-cycle group
    base_cap = np.zeros(n, dtype=float)
    base_cap[hc_change] = cum_cap[hc_change]
    base_cap = np.maximum.accumulate(base_cap)

    base_eng = np.zeros(n, dtype=float)
    base_eng[hc_change] = cum_eng[hc_change]
    base_eng = np.maximum.accumulate(base_eng)

    capacity_Ah = cum_cap - base_cap
    energy_Wh = cum_eng - base_eng

    capacity_Ah[half_cycles == 0] = 0.0
    energy_Wh[half_cycles == 0] = 0.0

    return capacity_Ah, energy_Wh


def classify_step_types(
    voltage_V: np.ndarray,
    current_A: np.ndarray,
    rest_threshold_A: float = 1e-9,
    half_cycles: np.ndarray | None = None,
) -> np.ndarray:
    """Classify each point into canonical step types: cc_charge, cc_discharge, cv_charge, cv_discharge, rest, other.

    With ``half_cycles`` the hold points (:func:`detect_holds`) are ``cv_charge`` / ``cv_discharge``."""
    n = len(voltage_V)
    step_types = np.array(["other"] * n, dtype=object)

    rest_mask = np.abs(current_A) <= rest_threshold_A
    charge_mask = current_A > rest_threshold_A
    discharge_mask = current_A < -rest_threshold_A

    step_types[rest_mask] = "rest"
    step_types[charge_mask] = "cc_charge"
    step_types[discharge_mask] = "cc_discharge"

    if half_cycles is not None and len(half_cycles) == n:
        hold = detect_holds(voltage_V, current_A, half_cycles, rest_threshold_A)
        step_types[hold & charge_mask] = "cv_charge"
        step_types[hold & discharge_mask] = "cv_discharge"
    return step_types


def compute_c_rates(
    current_A: np.ndarray,
    half_cycles: np.ndarray,
    capacity_basis_Ah: float | None,
) -> np.ndarray:
    """Compute C-rate per half-cycle: |mean current| / capacity_basis_Ah."""
    n = len(current_A)
    c_rates = np.full(n, np.nan, dtype=float)

    if capacity_basis_Ah is None or capacity_basis_Ah <= 0 or n == 0:
        return c_rates

    max_hc = half_cycles.max()
    for hc_id in range(1, max_hc + 1):
        idx = np.where(half_cycles == hc_id)[0]
        if len(idx) == 0:
            continue
        # Mean current in this half-cycle (excluding rest points if any)
        i_sub = np.abs(current_A[idx])
        active_sub = i_sub[i_sub > 1e-9]
        if len(active_sub) > 0:
            mean_i = np.mean(active_sub)
            c_rates[idx] = mean_i / capacity_basis_Ah

    return c_rates


def segment_timeseries(
    df: pd.DataFrame,
    step_indices: np.ndarray | None = None,
    capacity_basis_Ah: float | None = None,
    first_half_cycle: str | None = None,
    rest_threshold_A: float = 1e-9,
    time_gap_factor: float = 10.0,
) -> tuple[pd.DataFrame, str]:
    """Perform full segmentation pipeline on time series data.

    Returns the augmented canonical DataFrame and the detected first_half_cycle direction.
    """
    time_s = df[TIME_COL].to_numpy(dtype=float)
    voltage_V = df[VOLTAGE_COL].to_numpy(dtype=float)
    current_A = df[CURRENT_COL].to_numpy(dtype=float)

    if step_indices is None and STEP_INDEX_COL in df.columns:
        step_indices = df[STEP_INDEX_COL].to_numpy()

    # 1. Compute half-cycles
    half_cycles, directions, detected_first_dir = compute_half_cycles(
        time_s=time_s,
        current_A=current_A,
        step_indices=step_indices,
        rest_threshold_A=rest_threshold_A,
        time_gap_factor=time_gap_factor,
        voltage_V=voltage_V,
    )

    first_dir = first_half_cycle if first_half_cycle in ("charge", "discharge") else detected_first_dir

    # 2. Assign cycles
    cycles = assign_cycles(
        half_cycles=half_cycles,
        half_cycle_directions=directions,
        first_direction=first_dir,
    )

    # 3. Integrate capacity and energy
    capacity_Ah, energy_Wh = integrate_half_cycle_quantities(
        time_s=time_s,
        voltage_V=voltage_V,
        current_A=current_A,
        half_cycles=half_cycles,
    )

    # 4. Classify step types
    step_types = classify_step_types(
        voltage_V=voltage_V,
        current_A=current_A,
        rest_threshold_A=rest_threshold_A,
        half_cycles=half_cycles,
    )

    # 5. Compute C-rates
    c_rates = compute_c_rates(
        current_A=current_A,
        half_cycles=half_cycles,
        capacity_basis_Ah=capacity_basis_Ah,
    )

    # Assign to DataFrame
    df[HALF_CYCLE_COL] = half_cycles
    df[CYCLE_COL] = cycles
    df[CAPACITY_COL] = capacity_Ah
    df[ENERGY_COL] = energy_Wh
    df[STEP_TYPE_COL] = pd.Categorical(
        step_types, categories=["cc_charge", "cc_discharge", "cv_charge", "cv_discharge", "rest", "other"]
    )
    df[C_RATE_COL] = c_rates

    return df, first_dir
