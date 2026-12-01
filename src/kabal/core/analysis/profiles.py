"""Profile analysis, cycle extraction, LTTB downsampling, and capacity rescaling.

Per PRD Section 9.1 and Phase 5 Specifications:
- Nominal: voltage (V) vs capacity (mAh).
- Specific: voltage (V) vs specific capacity (mAh/g).
- Areal: voltage (V) vs areal capacity (mAh/cm²).
- Control cells: Specific mode requires explicitly selected reference mass (e.g. composite mass).
- Capacity resets to 0 at every half-cycle.
- Handles negative voltages without clipping (e.g. XCL08 -0.6 to 3.7 V, ZQ3 -0.6 to 2.4 V).
- Cycle selector: explicit lists, ranges, every Nth, keywords (all, first, last).
- Largest-Triangle-Three-Buckets (LTTB) downsampling capped at ~5,000 points per trace.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.analysis.filter import compute_active_current_mask
from kabal.core.analysis.potential_window import PotentialWindow, window_of, windowed_profile
from kabal.core.model import (
    C_RATE_COL,
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_TYPE_COL,
    VOLTAGE_COL,
)


@dataclass
class ProfileTraceData:
    """Processed trace data for a single half-cycle charge/discharge curve."""

    experiment_id: str
    display_name: str
    cycle: int
    half_cycle: int
    direction: str  # "charge" or "discharge"
    voltage_V: np.ndarray
    capacity_display: np.ndarray  # in mAh, mAh/g, or mAh/cm²
    raw_max_capacity: float  # maximum capacity in this half-cycle in display units
    raw_point_count: int
    mode: str  # "nominal", "specific", or "areal"
    c_rate: float | None = None
    step_type: str = ""


def min_max_decimate(
    x: np.ndarray,
    y: np.ndarray,
    max_points: int = 2000,
) -> tuple[np.ndarray, np.ndarray]:
    """Decimate (x, y) coordinates to ~max_points using min-max decimation.

    Preserves first point, last point, and the global voltage (y) extremes of each half-cycle.
    Local extrema in each bucket are preserved in their original chronological order.
    If len(x) <= max_points or max_points <= 4, returns (x, y) untouched.
    """
    n = len(x)
    if n <= max_points or max_points <= 4:
        return x, y

    # Number of buckets: each bucket yields up to 2 points (local min and local max)
    n_buckets = max(1, max_points // 2)
    bucket_size = n / n_buckets

    selected_indices: set[int] = {0, n - 1}

    # Always preserve global min and global max
    global_min_idx = int(np.argmin(y))
    global_max_idx = int(np.argmax(y))
    selected_indices.add(global_min_idx)
    selected_indices.add(global_max_idx)

    for i in range(n_buckets):
        start = int(i * bucket_size)
        end = int((i + 1) * bucket_size) if i < n_buckets - 1 else n
        if start >= end:
            continue
        sub_y = y[start:end]
        min_in_bucket = start + int(np.argmin(sub_y))
        max_in_bucket = start + int(np.argmax(sub_y))
        selected_indices.add(min_in_bucket)
        selected_indices.add(max_in_bucket)

    sorted_idx = np.array(sorted(selected_indices), dtype=int)
    return x[sorted_idx], y[sorted_idx]


def lttb_downsample(
    x: np.ndarray,
    y: np.ndarray,
    n_bins: int = 5000,
) -> tuple[np.ndarray, np.ndarray]:
    """Downsample (x, y) coordinates using the Largest-Triangle-Three-Buckets (LTTB) algorithm.

    Preserves peaks, valleys, and transitions while drastically reducing point counts.
    If len(x) <= n_bins or n_bins <= 2, returns (x, y) untouched.
    """
    n = len(x)
    if n <= n_bins or n_bins <= 2:
        return x, y

    # Pre-allocate output arrays
    sampled_x = np.empty(n_bins, dtype=x.dtype)
    sampled_y = np.empty(n_bins, dtype=y.dtype)

    # First and last points are always retained
    sampled_x[0] = x[0]
    sampled_y[0] = y[0]
    sampled_x[-1] = x[-1]
    sampled_y[-1] = y[-1]

    # Bucket size for the intermediate n_bins - 2 buckets
    bucket_size = (n - 2) / (n_bins - 2)

    prev_x = x[0]
    prev_y = y[0]

    for i in range(n_bins - 2):
        # Current bucket range
        c_start = int(np.floor((i + 0) * bucket_size)) + 1
        c_end = int(np.floor((i + 1) * bucket_size)) + 1
        c_end = min(c_end, n - 1)

        # Next bucket range (for computing average triangle reference point)
        n_start = int(np.floor((i + 1) * bucket_size)) + 1
        n_end = int(np.floor((i + 2) * bucket_size)) + 1
        n_end = min(n_end, n)

        if n_start >= n_end:
            avg_x = x[-1]
            avg_y = y[-1]
        else:
            avg_x = np.mean(x[n_start:n_end])
            avg_y = np.mean(y[n_start:n_end])

        # Find point in current bucket that maximizes triangle area
        bx = x[c_start:c_end]
        by = y[c_start:c_end]

        if len(bx) == 0:
            continue

        # Area = 0.5 * |(prev_x - avg_x)(by - prev_y) - (prev_x - bx)(avg_y - prev_y)|
        areas = np.abs((prev_x - avg_x) * (by - prev_y) - (prev_x - bx) * (avg_y - prev_y))
        max_idx = np.argmax(areas)

        best_x = bx[max_idx]
        best_y = by[max_idx]

        sampled_x[i + 1] = best_x
        sampled_y[i + 1] = best_y

        prev_x = best_x
        prev_y = best_y

    return sampled_x, sampled_y


def get_default_cycle_selection(available_cycles: list[int]) -> list[int]:
    """Return default cycles to display per Phase 5 adjustment 4.

    If total cycles <= 10: select all cycles.
    Otherwise: select 1, 2, 5, 10, 20, 50, 100... plus the last cycle.
    """
    if not available_cycles:
        return []
    sorted_cycles = sorted(set(available_cycles))
    if len(sorted_cycles) <= 10:
        return sorted_cycles

    max_c = sorted_cycles[-1]
    decade_steps: list[int] = []
    d = 1
    while d <= max_c:
        for m in (1, 2, 5):
            val = m * d
            if val <= max_c:
                decade_steps.append(val)
        d *= 10

    selected = [c for c in sorted_cycles if c in decade_steps]
    if sorted_cycles[-1] not in selected:
        selected.append(sorted_cycles[-1])
    return selected


def parse_cycle_spec(spec_str: str, available_cycles: list[int]) -> list[int]:
    """Parse a flexible cycle specification string into a list of cycle integers.

    Supported patterns:
    - "all": returns all available cycles
    - "default": returns default logarithmic selection
    - "first": returns the minimum available cycle
    - "last": returns the maximum available cycle
    - Explicit list: "1, 2, 5"
    - Ranges: "1-10", "1:10", "1..10"
    - Step/Modulo: "every 5", "every 2"
    - Combined: "1, 2, 5-10, every 20, last"
    """
    if not available_cycles:
        return []

    sorted_avail = sorted(set(available_cycles))
    min_c = sorted_avail[0]
    max_c = sorted_avail[-1]

    s = spec_str.strip().lower()
    if not s or s == "all":
        return sorted_avail
    if s == "default":
        return get_default_cycle_selection(sorted_avail)

    selected: set[int] = set()
    tokens = [t.strip() for t in s.split(",") if t.strip()]

    for t in tokens:
        if t == "all":
            selected.update(sorted_avail)
        elif t == "first":
            selected.add(min_c)
        elif t == "last":
            selected.add(max_c)
        elif t.startswith("every"):
            m = re.search(r"every\s+(\d+)", t)
            if m:
                step = int(m.group(1))
                if step > 0:
                    selected.update(c for c in sorted_avail if (c - min_c) % step == 0)
        else:
            # Check for range: "X-Y", "X:Y", "X..Y"
            rng_match = re.match(r"^(\d+)\s*(?:-|:|\.\.)\s*(\d+)$", t)
            if rng_match:
                start_c = int(rng_match.group(1))
                end_c = int(rng_match.group(2))
                low = min(start_c, end_c)
                high = max(start_c, end_c)
                selected.update(c for c in sorted_avail if low <= c <= high)
            else:
                # Single integer
                try:
                    c_int = int(t)
                    if c_int in sorted_avail:
                        selected.add(c_int)
                except ValueError:
                    pass

    return sorted(selected)


def _segment_direction(sub: pd.DataFrame) -> str:
    """``charge`` / ``discharge`` / ``other`` of one half-cycle: its step type, else the sign of its mean current (positive = charge)."""
    if STEP_TYPE_COL in sub.columns and len(sub):
        st = str(sub[STEP_TYPE_COL].iloc[0]).lower()
        if "discharge" in st:
            return "discharge"
        if "charge" in st:
            return "charge"
    if CURRENT_COL in sub.columns and len(sub):
        mean_curr = float(sub[CURRENT_COL].mean())
        if mean_curr > 1e-9:
            return "charge"
        if mean_curr < -1e-9:
            return "discharge"
    return "other"


def first_half_cycle_direction(df: pd.DataFrame | None) -> str | None:
    """The direction (``charge`` / ``discharge``) of the first half-cycle with one (half-cycle 0, the initial rest, is skipped), or None.
    Used for the "Auto" reaction-path direction of XRD (2026-11-20)."""
    if df is None or df.empty or HALF_CYCLE_COL not in df.columns:
        return None
    for hc_idx, sub in df.groupby(HALF_CYCLE_COL, sort=True):
        if hc_idx == 0:
            continue
        d = _segment_direction(sub)
        if d in ("charge", "discharge"):
            return d
    return None


def prepare_profile_series(
    df: pd.DataFrame,
    exp_metadata: dict[str, Any],
    mode: str = "nominal",
    cycle_filter: list[int] | None = None,
    step_types: tuple[str, ...] = ("charge", "discharge"),
    reference_mass_g: float | None = None,
    max_points_per_trace: int | None = None,
    rest_threshold_A: float = 1e-9,
    potential_window: PotentialWindow | tuple[float | None, float | None] | None = None,
) -> list[ProfileTraceData]:
    """Extract and rescale voltage vs capacity half-cycle profile traces.

    Plots only points under current (CC and CV steps, |I| > rest_threshold_A),
    excluding rest/OCV relaxation points within half-cycles.

    Parameters:
        df: Timeseries DataFrame containing voltage_V, capacity_Ah, cycle, half_cycle, current_A.
        exp_metadata: Experiment metadata dictionary (active_mass_g, area_cm2, cell_role, etc.).
        mode: Capacity display mode: "nominal" (mAh), "specific" (mAh/g), or "areal" (mAh/cm²).
        cycle_filter: Specific cycles to extract (None = extract all).
        step_types: Tuple of directions to include: ("charge", "discharge"), ("charge",), etc.
        reference_mass_g: Optional reference mass in grams for control cells in specific mode.
        max_points_per_trace: Threshold above which min-max decimation is applied. None (the default since 2026-12-01) keeps every
            point: the figure holds the full data for its exports, and only the copy sent to the browser is thinned
            (``ui.app_style.display_budget``).
        rest_threshold_A: Current threshold in Amperes below which points are considered rest/OCV.
        potential_window: (low, high) in the data's volts: only the points inside are kept, on a capacity axis that counts only
            the charge passed inside the window (``core.analysis.potential_window``).

    Returns:
        List of ProfileTraceData objects for each requested half-cycle curve.
    """
    if df.empty or VOLTAGE_COL not in df.columns or CAPACITY_COL not in df.columns:
        return []

    exp_id = exp_metadata.get("experiment_id", "")
    display_name = exp_metadata.get("name") or exp_id or "Experiment"
    cell_role = exp_metadata.get("cell_role", "active")
    window = window_of(potential_window)

    # 1. Determine scaling factor and divisor
    mode_clean = mode.lower()
    divisor = 1.0  # nominal mode divisor

    if mode_clean == "specific":
        if cell_role == "control":
            if reference_mass_g is None or reference_mass_g <= 0:
                raise ValueError(
                    "Control cell has no active material. An explicit reference mass (e.g. composite mass) "
                    "is required to display specific capacity."
                )
            divisor = reference_mass_g
        else:
            mass_val = exp_metadata.get("active_mass_g")
            if mass_val is None or mass_val <= 0:
                raise ValueError("Active mass is required to compute specific capacity (mAh/g).")
            divisor = mass_val
    elif mode_clean == "areal":
        area_val = exp_metadata.get("area_cm2")
        if area_val is None or area_val <= 0:
            raise ValueError("Electrode area (cm²) is required to compute areal capacity (mAh/cm²).")
        divisor = area_val

    # 2. Iterate by half-cycle
    traces: list[ProfileTraceData] = []
    if HALF_CYCLE_COL not in df.columns:
        return []

    grouped = df.groupby(HALF_CYCLE_COL, sort=True)

    for hc_idx, sub in grouped:
        if hc_idx == 0:
            # Half-cycle 0 is initial rest
            continue

        cycle_val = int(sub[CYCLE_COL].iloc[0]) if CYCLE_COL in sub.columns else 1
        if cycle_filter is not None and cycle_val not in cycle_filter:
            continue

        dir_str = _segment_direction(sub)
        if dir_str not in step_types:
            continue

        # Filter to points under current via shared core filter (CC and CV steps; exclude rest/OCV)
        active_mask = compute_active_current_mask(sub, exclude_cv=False)

        sub_active = sub[active_mask]
        if sub_active.empty:
            continue

        # Voltage (V) - NEVER clipped at 0 V
        volts = sub_active[VOLTAGE_COL].to_numpy(dtype=float)

        # Capacity (Ah -> mAh / divisor)
        # Capacity resets every half-cycle per PRD 6.1
        raw_cap_ah = sub_active[CAPACITY_COL].to_numpy(dtype=float)
        if len(raw_cap_ah) > 0 and raw_cap_ah[0] > 0:
            raw_cap_ah = raw_cap_ah - raw_cap_ah[0]
        if window.active:  # only the points inside the window, the capacity counted from where the potential enters it
            raw_cap_ah, inside = windowed_profile(raw_cap_ah, volts, window)
            raw_cap_ah, volts = raw_cap_ah[inside], volts[inside]
            sub_active = sub_active[inside]
            if len(volts) == 0:
                continue

        # Rescale: Ah -> mAh is * 1000.0; then / divisor
        cap_display = (raw_cap_ah * 1000.0) / divisor

        raw_max_q = float(np.max(cap_display)) if len(cap_display) > 0 else 0.0
        n_raw = len(volts)

        # Apply min-max decimation if above threshold (display only; None for full export)
        if max_points_per_trace is not None and n_raw > max_points_per_trace:
            sampled_q, sampled_v = min_max_decimate(cap_display, volts, max_points=max_points_per_trace)
        else:
            sampled_q, sampled_v = cap_display, volts

        c_rate_val = None
        if C_RATE_COL in sub_active.columns:
            cr_series = sub_active[C_RATE_COL].dropna()
            if not cr_series.empty:
                c_rate_val = float(cr_series.iloc[0])

        st_val = str(sub_active[STEP_TYPE_COL].iloc[0]) if STEP_TYPE_COL in sub_active.columns else ""

        trace = ProfileTraceData(
            experiment_id=exp_id,
            display_name=display_name,
            cycle=cycle_val,
            half_cycle=int(hc_idx),
            direction=dir_str,
            voltage_V=sampled_v,
            capacity_display=sampled_q,
            raw_max_capacity=raw_max_q,
            raw_point_count=n_raw,
            mode=mode_clean,
            c_rate=c_rate_val,
            step_type=st_val,
        )
        traces.append(trace)

    return traces
