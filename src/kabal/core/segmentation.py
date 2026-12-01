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

#: A time gap starts a new half-cycle only when it is longer than ``time_gap_factor`` × the median sampling interval AND longer than
#: this (s). 2026-12-01: EC-Lab records a short half-cycle as two or three points (``..._07_BCD``: 0.45 s between its first and second
#: point, 0.0006 s median interval), which is no interruption; the factor alone split each such half-cycle in two.
MIN_TIME_GAP_S = 60.0

#: Where a file's half-cycle boundaries come from (2026-12-01): EC-Lab's own counter (``half cycle``, or ``cycle number`` = half cycle
#: // 2 in exported text files) when the file has one that counts, else Kabal's detection (current sign, step index Ns, time gaps).
CYCLE_SOURCE_EC_LAB = "ec_lab"
CYCLE_SOURCE_KABAL = "kabal"
CYCLE_SOURCES = (CYCLE_SOURCE_EC_LAB, CYCLE_SOURCE_KABAL)
#: the EC-Lab counter columns, in order of preference
EC_LAB_COUNTER_COLUMNS = ("half cycle", "cycle number")
#: EC-Lab writes the first point of a new half-cycle with the previous counter value; an increment is moved back to the current reversal
#: that started it when at most this many points lag behind it
COUNTER_LAG_MAX_POINTS = 5
#: a half-cycle is flagged as tiny (never merged or dropped) below this many points under current, or below TINY_SHARE of the file's
#: median half-cycle charge
TINY_POINTS = 5
TINY_SHARE = 0.05


def clean_step_indices(step_indices: np.ndarray | pd.Series | None) -> np.ndarray | None:
    """Step indices as int64 with a missing value (None / NaN / NA) replaced by -1, so that two missing values compare equal.

    2026-12-01: a file stored without a step column read back as NaN, and ``NaN != NaN`` made every point of a merged series its own
    half-cycle."""
    if step_indices is None:
        return None
    arr = np.asarray(step_indices)
    if arr.dtype.kind in "iub":
        return arr.astype(np.int64, copy=True)
    if arr.dtype.kind == "f":
        s = arr.astype(float, copy=True)
    else:
        s = pd.to_numeric(pd.Series(np.asarray(step_indices, dtype=object)), errors="coerce").to_numpy(dtype=float, copy=True)
    s[~np.isfinite(s)] = -1
    return s.astype(np.int64)


def counter_counts(counter: np.ndarray | None) -> bool:
    """True when an EC-Lab counter column holds at least two values. A counter that stays at one value (an MB technique run in a loop
    writes every loop with half cycle 0) carries no boundaries and is not used."""
    if counter is None or len(counter) == 0:
        return False
    c = pd.to_numeric(pd.Series(np.asarray(counter, dtype=object)), errors="coerce").dropna()
    return c.nunique() >= 2


def align_counter(counter: np.ndarray, current_A: np.ndarray, rest_threshold_A: float = 1e-9) -> np.ndarray:
    """EC-Lab's counter with each increment moved back to the current reversal that started the new half-cycle.

    EC-Lab writes the first point of a half-cycle (charge 0, step time 0) with the previous half-cycle's number and increments on the
    next point. When the points just before an increment are under current in the new direction, carry the old number, and number at
    most COUNTER_LAG_MAX_POINTS, and the point under current before them ran in the opposite direction, they take the new number.
    Missing values become -1."""
    c = clean_step_indices(counter)
    assert c is not None
    c = c.copy()
    i = np.asarray(current_A, dtype=float)
    states = np.where(i > rest_threshold_A, 1, np.where(i < -rest_threshold_A, -1, 0))
    for k in np.flatnonzero(c[1:] != c[:-1]) + 1:
        if states[k] == 0:
            continue
        old = c[k - 1]
        j = k - 1
        while j >= 0 and states[j] == states[k] and c[j] == old and k - j <= COUNTER_LAG_MAX_POINTS:
            j -= 1
        if j == k - 1 or j < 0 or states[j] == states[k] or c[j] != old:
            continue  # no lagging point, or the run is longer than a lag, or it does not follow a reversal
        p = j
        while p >= 0 and states[p] == 0:
            p -= 1
        if p >= 0 and states[p] == -states[k]:
            c[j + 1 : k] = c[k]
    return c


def counter_bounds(aligned: np.ndarray) -> list[int]:
    """Row indices where an aligned counter changes (what a file stores to rebuild its EC-Lab boundaries)."""
    a = np.asarray(aligned)
    return (np.flatnonzero(a[1:] != a[:-1]) + 1).astype(int).tolist()


def counter_from_bounds(n: int, bounds: list[int] | tuple[int, ...]) -> np.ndarray:
    """The counter rebuilt from its change rows: 0 up to the first bound, then +1 at each bound."""
    mark = np.zeros(n, dtype=np.int64)
    idx = np.asarray([b for b in bounds if 0 < int(b) < n], dtype=np.int64)
    if len(idx):
        np.add.at(mark, idx, 1)
    return np.cumsum(mark)


def tiny_half_cycles(df: pd.DataFrame, rest_threshold_A: float = 1e-9) -> list[int]:
    """The half-cycles (``half_cycle`` ids) with fewer than TINY_POINTS points under current or less than TINY_SHARE of the median
    half-cycle charge. Flagged for the user; never merged into a neighbour."""
    if df is None or df.empty or HALF_CYCLE_COL not in df.columns:
        return []
    act = df[(df[HALF_CYCLE_COL] > 0) & (df[CURRENT_COL].abs() > rest_threshold_A)]
    if act.empty:
        return []
    g = act.groupby(HALF_CYCLE_COL)
    pts = g.size()
    q = g[CAPACITY_COL].max() if CAPACITY_COL in act.columns else None
    tiny = set(pts[pts < TINY_POINTS].index.tolist())
    if q is not None and len(q) >= 3:
        med = float(np.median(q.to_numpy(dtype=float)))
        if med > 0:
            tiny |= set(q[q < TINY_SHARE * med].index.tolist())
    return sorted(int(h) for h in tiny)


def n_cycles_of(df: pd.DataFrame | None) -> int:
    """Number of cycles under current in a segmented frame."""
    if df is None or df.empty or CYCLE_COL not in df.columns:
        return 0
    return int(df.loc[df[HALF_CYCLE_COL] > 0, CYCLE_COL].nunique()) if HALF_CYCLE_COL in df.columns else int(df[CYCLE_COL].nunique())


def segment_file(
    df: pd.DataFrame,
    counter: np.ndarray | None,
    counter_column: str | None,
    *,
    capacity_basis_Ah: float | None = None,
    first_half_cycle: str | None = None,
) -> tuple[pd.DataFrame, str, dict]:
    """Segment one imported file (2026-12-01): with EC-Lab's counter when it counts, else Kabal's detection.

    Returns the segmented frame, its first half-cycle direction and the facts stored in the dataset's ``header_extra``:
    ``cycle_source_auto`` (``CYCLE_SOURCES``), ``n_cycles_kabal``, ``tiny_half_cycles`` (count), and with a counter that counts
    ``cycle_counter_column``, ``cycle_counter_bounds`` (rows where the aligned counter changes) and ``n_cycles_ec_lab``; a counter that
    stays at one value gives ``cycle_counter_note``."""
    steps = clean_step_indices(df[STEP_INDEX_COL].to_numpy()) if STEP_INDEX_COL in df.columns else None
    kabal_df, kabal_first = segment_timeseries(
        df.copy(), step_indices=steps, capacity_basis_Ah=capacity_basis_Ah, first_half_cycle=first_half_cycle
    )
    info: dict = {"cycle_source_auto": CYCLE_SOURCE_KABAL, "n_cycles_kabal": n_cycles_of(kabal_df)}
    if counter is not None and len(counter) == len(df) and counter_counts(counter):
        aligned = align_counter(np.asarray(counter), df[CURRENT_COL].to_numpy(dtype=float))
        ec_df, ec_first = segment_timeseries(
            df.copy(), step_indices=aligned, capacity_basis_Ah=capacity_basis_Ah, first_half_cycle=first_half_cycle,
            counter_rows=np.ones(len(df), dtype=bool),
        )  # fmt: skip
        info.update(
            cycle_source_auto=CYCLE_SOURCE_EC_LAB,
            cycle_counter_column=counter_column,
            cycle_counter_bounds=counter_bounds(aligned),
            n_cycles_ec_lab=n_cycles_of(ec_df),
            tiny_half_cycles=len(tiny_half_cycles(ec_df)),
        )
        return ec_df, ec_first, info
    if counter is not None and len(counter):
        info["cycle_counter_column"] = counter_column
        info["cycle_counter_note"] = "constant"
    info["tiny_half_cycles"] = len(tiny_half_cycles(kabal_df))
    return kabal_df, kabal_first, info


def cycle_source_auto(header_extra: dict | None) -> str:
    """The automatic cycle-number source stored with a file (``segment_file``); a file imported before 2026-12-01 has none: Kabal."""
    src = (header_extra or {}).get("cycle_source_auto")
    return src if src in CYCLE_SOURCES else CYCLE_SOURCE_KABAL


def ec_lab_counter(columns: dict | pd.DataFrame | np.ndarray) -> tuple[np.ndarray | None, str | None]:
    """EC-Lab's counter from a file's columns (a record array, a DataFrame or a name → array mapping): ``half cycle`` first, else
    ``cycle number``; (None, None) without either."""
    if isinstance(columns, pd.DataFrame):
        names = list(columns.columns)
    elif isinstance(columns, np.ndarray):
        names = list(columns.dtype.names or ())
    else:
        names = list(columns.keys())
    for col in EC_LAB_COUNTER_COLUMNS:
        if col in names:
            return np.asarray(columns[col]), col
    return None, None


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
    counter_rows: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, str]:
    """Segment cycling time-series into half-cycles.

    ``counter_rows``: the rows whose ``step_indices`` are EC-Lab's half-cycle counter (2026-12-01). There the counter is authoritative:
    a time gap never starts a new half-cycle.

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
    step_indices = clean_step_indices(step_indices)

    # Determine sign state per point: 1 for charge, -1 for discharge, 0 for rest
    states = np.zeros(n, dtype=int)
    states[current_A > rest_threshold_A] = 1
    states[current_A < -rest_threshold_A] = -1

    # Compute time deltas and typical sampling interval
    dt = np.diff(time_s, prepend=time_s[0])
    positive_dt = dt[dt > 0]
    median_dt = np.median(positive_dt) if len(positive_dt) > 0 else 1.0
    time_gap_threshold = max(time_gap_factor * median_dt, MIN_TIME_GAP_S)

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
            gap = dt[i] > time_gap_threshold and (counter_rows is None or not counter_rows[i])
            if (step_change and not _in_hold_run(i, hold_starts, step_indices)) or gap:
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
    counter_rows: np.ndarray | None = None,
) -> tuple[pd.DataFrame, str]:
    """Perform full segmentation pipeline on time series data. ``counter_rows``: see :func:`compute_half_cycles`.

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
        counter_rows=None if counter_rows is None else np.asarray(counter_rows, dtype=bool),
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
