"""Differential capacity (dQ/dV) analysis per PRD Section 9.2.

Features:
- Segment filter: Constant-Current (CC) points only (|I| > rest_threshold); CV steps and rests strictly excluded.
- Monotonic envelope: running maximum for charge, running minimum for discharge; skips noise backtracks.
- Uniform voltage grid interpolation (step ΔV default 1.0 mV, adjustable 0.5–10.0 mV).
- ΔV resolution estimation from consecutive point differences; warns if ΔV is much finer than data resolution.
- Edge artifacts: optional auto-detection / trim of initial IR jump at half-cycle start.
- Numerical differentiation with numpy.gradient.
- Savitzky-Golay smoothing with window defined in mV (converted to nearest odd number of grid points for current ΔV).
- Raw dQ/dV preserved for optional overlay (honesty about smoothing).
- Units: Nominal (mAh/V), Specific (mAh·g⁻¹·V⁻¹), Areal (mAh·cm⁻²·V⁻¹).
- Negative voltages supported without clipping (-0.6 to 2.4 V vs Li-In).
- Discharge sign: negative by default (literature standard), toggle for absolute values.
- Automated peak detection with scipy.signal.find_peaks (prominence adjustable).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from kabal.core._lazy import lazy_func

find_peaks = lazy_func("scipy.signal", "find_peaks")  # imported on first use (scipy.signal costs ~2 s at start)
savgol_filter = lazy_func("scipy.signal", "savgol_filter")

from kabal.core.analysis.filter import compute_active_current_mask
from kabal.core.model import (
    C_RATE_COL,
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_TYPE_COL,
    VOLTAGE_COL,
)

logger = logging.getLogger(__name__)

#: dQ/dV settings shared by the whole application (PRD 9.2: ΔV default 1 mV, adjustable 0.5-10 mV). One definition: the
#: Experiment and Compare views, the Properties sidebar, the project setting and the PlotSpec schema all read these.
DEFAULT_DELTA_V_MV = 1.0
DELTA_V_RANGE_MV = (0.5, 10.0)
DEFAULT_SMOOTHING_WINDOW_MV = 10.0
DEFAULT_SAVGOL_ORDER = 3
SAVGOL_ORDER_RANGE = (1, 9)


@dataclass
class DQDVPeak:
    """Detected peak in a dQ/dV curve."""

    voltage_V: float
    height: float  # dQ/dV value at peak
    prominence: float
    index: int


@dataclass
class DQDVTraceData:
    """Processed differential capacity trace data for a single half-cycle."""

    experiment_id: str
    display_name: str
    cycle: int
    half_cycle: int
    direction: str  # "charge" or "discharge"
    voltage_V: np.ndarray  # uniform voltage grid
    dq_dv: np.ndarray  # smoothed (or raw if smoothing off)
    dq_dv_raw: np.ndarray  # strictly unsmoothed dQ/dV
    unit_str: str  # "mAh/V", "mAh·g⁻¹·V⁻¹", "mAh·cm⁻²·V⁻¹"
    mode: str  # "nominal", "specific", or "areal"
    delta_V: float  # in Volts
    smoothing_window_mV: float
    effective_window_points: int
    peaks: list[DQDVPeak] = field(default_factory=list)
    raw_point_count: int = 0
    c_rate: float | None = None
    step_type: str = ""


def estimate_voltage_resolution(v: np.ndarray) -> float:
    """Estimate the median absolute voltage step between consecutive points in Volts.

    Returns estimated resolution in Volts, or 0.001 V (1 mV) fallback if insufficient data.
    """
    if len(v) < 2:
        return 0.001
    diffs = np.abs(np.diff(v))
    valid = diffs[diffs > 1e-7]
    if len(valid) == 0:
        return 0.001
    return float(np.median(valid))


def convert_smoothing_window_to_points(
    window_mV: float,
    delta_V_V: float,
    polyorder: int = 3,
) -> int:
    """Convert a smoothing window in mV to the nearest odd integer number of grid points.

    Guarantees:
    - Result is an odd integer.
    - Result is at least polyorder + 2 (so window > polyorder).
    """
    delta_V_mV = max(1e-4, delta_V_V * 1000.0)
    ideal_pts = max(3, round(window_mV / delta_V_mV))
    # Make odd
    if ideal_pts % 2 == 0:
        ideal_pts += 1
    # Ensure window > polyorder
    min_pts = polyorder + 2 if (polyorder + 2) % 2 != 0 else polyorder + 3
    return max(min_pts, ideal_pts)


def apply_monotonic_envelope(
    voltage: np.ndarray,
    capacity: np.ndarray,
    direction: str,
) -> tuple[np.ndarray, np.ndarray]:
    """Extract monotonic (V, Q) envelope per half-cycle, filtering noise loops.

    - Charge: running maximum of V. Keep only points where V advances strictly higher.
    - Discharge: running minimum of V. Keep only points where V advances strictly lower.
      Sorted ascending by V for subsequent grid interpolation.
    """
    if len(voltage) == 0:
        return np.array([]), np.array([])

    if direction == "charge":
        running_max = np.maximum.accumulate(voltage)
        advances = np.empty(len(voltage), dtype=bool)
        advances[0] = True
        advances[1:] = voltage[1:] > running_max[:-1]
        v_mono = voltage[advances]
        q_mono = capacity[advances]
        return v_mono, q_mono
    else:
        # Discharge
        running_min = np.minimum.accumulate(voltage)
        advances = np.empty(len(voltage), dtype=bool)
        advances[0] = True
        advances[1:] = voltage[1:] < running_min[:-1]
        v_mono = voltage[advances]
        q_mono = capacity[advances]
        # Sort ascending for interpolation on ascending voltage grid
        sort_idx = np.argsort(v_mono)
        return v_mono[sort_idx], q_mono[sort_idx]


def trim_initial_ir_jump(
    voltage: np.ndarray,
    capacity: np.ndarray,
    direction: str,
    auto_detect: bool = True,
    custom_trim_mV: float | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Trim initial ohmic IR jump at the start of a half-cycle to avoid edge peak artifacts."""
    if len(voltage) < 3:
        return voltage, capacity

    if custom_trim_mV is not None and custom_trim_mV > 0:
        trim_V = custom_trim_mV / 1000.0
        v_start = voltage[0] if direction == "charge" else voltage[-1]
        if direction == "charge":
            keep = voltage >= (v_start + trim_V)
        else:
            keep = voltage <= (v_start - trim_V)
        if np.sum(keep) >= 3:
            return voltage[keep], capacity[keep]
        return voltage, capacity

    if auto_detect:
        # Detect initial jump: difference between first two points
        diff0 = abs(voltage[1] - voltage[0])
        diff_rest = np.median(np.abs(np.diff(voltage[1:]))) if len(voltage) > 2 else 0.001
        # If the first step is > 3x median step, discard the first point
        if diff0 > 3.0 * diff_rest:
            return voltage[1:], capacity[1:]

    return voltage, capacity


def compute_dqdv_half_cycle(
    voltage_V: np.ndarray,
    capacity: np.ndarray,  # in display units (mAh, mAh/g, or mAh/cm²)
    direction: str,  # "charge" or "discharge"
    delta_V_V: float = DEFAULT_DELTA_V_MV * 1e-3,  # grid step in Volts (default 1 mV)
    apply_smoothing: bool = True,
    smoothing_window_mV: float = DEFAULT_SMOOTHING_WINDOW_MV,
    savgol_order: int = DEFAULT_SAVGOL_ORDER,
    discharge_negative: bool = True,
    trim_ir: bool = True,
    custom_trim_mV: float | None = None,
    find_peaks_enabled: bool = True,
    peak_prominence: float | None = None,
    max_peaks_per_trace: int = 3,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, int, list[DQDVPeak]] | None:
    """Compute differential capacity dQ/dV on a uniform voltage grid.

    Returns:
        (voltage_grid, dq_dv_smooth, dq_dv_raw, effective_window_pts, peaks) or None if skipped.
    """
    if len(voltage_V) < 4:
        return None

    # 1. Edge trim (initial IR jump)
    v_trimmed, q_trimmed = trim_initial_ir_jump(
        voltage_V,
        capacity,
        direction=direction,
        auto_detect=trim_ir,
        custom_trim_mV=custom_trim_mV,
    )
    if len(v_trimmed) < 4:
        return None

    # 2. Monotonic envelope
    v_mono, q_mono = apply_monotonic_envelope(v_trimmed, q_trimmed, direction=direction)
    if len(v_mono) < 4:
        return None

    v_min = float(np.min(v_mono))
    v_max = float(np.max(v_mono))
    v_span = v_max - v_min
    step = max(1e-5, float(delta_V_V))

    if v_span < step * 3:
        return None

    # 3. Uniform voltage grid
    v_grid = np.arange(v_min, v_max + step * 0.5, step)
    if len(v_grid) < 4:
        return None

    # 4. Interpolate capacity onto grid
    q_grid = np.interp(v_grid, v_mono, q_mono)

    # 5. Differentiate: dQ/dV with numpy.gradient
    dq_dv_raw = np.gradient(q_grid, v_grid)

    # 6. Savitzky-Golay smoothing
    eff_pts = convert_smoothing_window_to_points(
        smoothing_window_mV,
        delta_V_V=step,
        polyorder=savgol_order,
    )

    if apply_smoothing:
        n_grid = len(v_grid)
        if n_grid < eff_pts:
            # Clamp window to largest odd integer <= n_grid
            clamped = n_grid if n_grid % 2 != 0 else n_grid - 1
            if clamped > savgol_order:
                eff_pts = clamped
                dq_dv_smooth = savgol_filter(dq_dv_raw, window_length=eff_pts, polyorder=savgol_order)
            else:
                dq_dv_smooth = dq_dv_raw.copy()
        else:
            dq_dv_smooth = savgol_filter(dq_dv_raw, window_length=eff_pts, polyorder=savgol_order)
    else:
        dq_dv_smooth = dq_dv_raw.copy()

    # 7. Sign convention
    if direction == "discharge" and discharge_negative:
        dq_dv_smooth = -np.abs(dq_dv_smooth)
        dq_dv_raw = -np.abs(dq_dv_raw)
    else:
        dq_dv_smooth = np.abs(dq_dv_smooth)
        dq_dv_raw = np.abs(dq_dv_raw)

    # 8. Peak detection
    peaks_list: list[DQDVPeak] = []
    if find_peaks_enabled and len(v_grid) >= 5:
        # Determine target signal for peak detection (always positive amplitude)
        target_signal = -dq_dv_smooth if (direction == "discharge" and discharge_negative) else dq_dv_smooth
        sig_span = float(np.max(target_signal) - np.min(target_signal))
        if peak_prominence is not None:
            if 0.0 < peak_prominence <= 1.0 and sig_span > 0:
                prom = max(1e-6, peak_prominence * sig_span)
            else:
                prom = peak_prominence
        else:
            prom = max(0.01, 0.05 * sig_span)
        try:
            p_indices, p_props = find_peaks(target_signal, prominence=prom)
            prominences = p_props.get("prominences", np.zeros(len(p_indices)))
            for idx, p_idx in enumerate(p_indices):
                peaks_list.append(
                    DQDVPeak(
                        voltage_V=float(v_grid[p_idx]),
                        height=float(dq_dv_smooth[p_idx]),
                        prominence=float(prominences[idx]) if idx < len(prominences) else 0.0,
                        index=int(p_idx),
                    )
                )
            if max_peaks_per_trace is not None and len(peaks_list) > max_peaks_per_trace:
                # Keep most prominent peaks, then sort by voltage
                peaks_list = sorted(peaks_list, key=lambda p: p.prominence, reverse=True)[:max_peaks_per_trace]
                peaks_list = sorted(peaks_list, key=lambda p: p.voltage_V)
        except (ValueError, TypeError, IndexError) as e:
            logger.debug("Peak finding failed: %s", e)

    return v_grid, dq_dv_smooth, dq_dv_raw, eff_pts, peaks_list


def prepare_dqdv_series(
    df: pd.DataFrame,
    exp_metadata: dict[str, Any] | None = None,
    mode: str = "nominal",
    cycle_filter: list[int] | None = None,
    step_types: tuple[str, ...] = ("charge", "discharge"),
    delta_V_V: float = DEFAULT_DELTA_V_MV * 1e-3,
    apply_smoothing: bool = True,
    smoothing_window_mV: float = DEFAULT_SMOOTHING_WINDOW_MV,
    savgol_order: int = DEFAULT_SAVGOL_ORDER,
    discharge_negative: bool = True,
    trim_ir: bool = True,
    custom_trim_mV: float | None = None,
    find_peaks_enabled: bool = True,
    peak_prominence: float | None = None,
    max_peaks_per_trace: int = 3,
    reference_mass_g: float | None = None,
    rest_threshold_A: float = 1e-7,
    potential_window: Any = None,
) -> list[DQDVTraceData]:
    """Extract and compute dQ/dV traces for all requested cycles and half-cycles.

    Enforces:
    - Constant-Current (CC) points only (|I| > rest_threshold, step_type != "CV", not rest).
    - Monotonic envelope interpolation on uniform voltage grid.
    - Capacity scaled per display mode (nominal mAh/V, specific mAh·g⁻¹·V⁻¹, areal mAh·cm⁻²·V⁻¹).
    - ``potential_window`` ((low, high) in the data's volts): dQ/dV is computed from the points inside it only.
    """
    from kabal.core.analysis.potential_window import window_of

    window = window_of(potential_window)
    if df.empty or VOLTAGE_COL not in df.columns or CAPACITY_COL not in df.columns:
        return []

    exp_meta = exp_metadata or {}
    exp_id = exp_meta.get("experiment_id", "")
    display_name = exp_meta.get("name") or exp_id or "Experiment"
    cell_role = exp_meta.get("cell_role", "active")

    # 1. Capacity scaling factor
    mode_clean = mode.lower()
    divisor = 1.0
    unit_str = "mAh/V"

    if mode_clean == "specific":
        unit_str = "mAh·g⁻¹·V⁻¹"
        if cell_role == "control":
            if reference_mass_g is None or reference_mass_g <= 0:
                raise ValueError(
                    "Control cell has no active material. An explicit reference mass (e.g. composite mass) "
                    "is required to display specific differential capacity."
                )
            divisor = reference_mass_g
        else:
            mass_val = exp_meta.get("active_mass_g")
            if mass_val is None or mass_val <= 0:
                raise ValueError("Active mass is required to compute specific dQ/dV.")
            divisor = mass_val
    elif mode_clean == "areal":
        unit_str = "mAh·cm⁻²·V⁻¹"
        area_val = exp_meta.get("area_cm2")
        if area_val is None or area_val <= 0:
            raise ValueError("Electrode area is required to compute areal dQ/dV.")
        divisor = area_val

    if HALF_CYCLE_COL not in df.columns:
        return []

    traces: list[DQDVTraceData] = []
    grouped = df.groupby(HALF_CYCLE_COL, sort=True)

    for hc_idx, sub in grouped:
        if hc_idx == 0:
            continue

        cycle_val = int(sub[CYCLE_COL].iloc[0]) if CYCLE_COL in sub.columns else 1
        if cycle_filter is not None and cycle_val not in cycle_filter:
            continue

        # Determine segment direction (charge vs discharge)
        dir_str = "other"
        if STEP_TYPE_COL in sub.columns:
            st = str(sub[STEP_TYPE_COL].iloc[0]).lower()
            if "discharge" in st:
                dir_str = "discharge"
            elif "charge" in st:
                dir_str = "charge"

        if dir_str == "other" and CURRENT_COL in sub.columns:
            mean_curr = float(sub[CURRENT_COL].mean())
            if mean_curr > 1e-9:
                dir_str = "charge"
            elif mean_curr < -1e-9:
                dir_str = "discharge"

        if dir_str not in step_types:
            continue

        # Filter points under current AND EXCLUDE CV and REST steps via shared core filter
        active_mask = compute_active_current_mask(sub, exclude_cv=True)

        sub_cc = sub[active_mask]
        if window.active:
            sub_cc = sub_cc[window.contains(sub_cc[VOLTAGE_COL].to_numpy(dtype=float))]
        if len(sub_cc) < 4:
            continue

        volts = sub_cc[VOLTAGE_COL].to_numpy(dtype=float)

        # Capacity resets every half-cycle per PRD 6.1
        raw_cap_ah = sub_cc[CAPACITY_COL].to_numpy(dtype=float)
        if len(raw_cap_ah) > 0 and raw_cap_ah[0] > 0:
            raw_cap_ah = raw_cap_ah - raw_cap_ah[0]

        # Scaled capacity: Ah -> mAh (* 1000) / divisor
        cap_display = (raw_cap_ah * 1000.0) / divisor

        res = compute_dqdv_half_cycle(
            voltage_V=volts,
            capacity=cap_display,
            direction=dir_str,
            delta_V_V=delta_V_V,
            apply_smoothing=apply_smoothing,
            smoothing_window_mV=smoothing_window_mV,
            savgol_order=savgol_order,
            discharge_negative=discharge_negative,
            trim_ir=trim_ir,
            custom_trim_mV=custom_trim_mV,
            find_peaks_enabled=find_peaks_enabled,
            peak_prominence=peak_prominence,
            max_peaks_per_trace=max_peaks_per_trace,
        )

        if res is None:
            continue

        v_grid, dq_dv_smooth, dq_dv_raw, eff_pts, peaks = res

        c_rate_val = None
        if C_RATE_COL in sub_cc.columns:
            cr_series = sub_cc[C_RATE_COL].dropna()
            if not cr_series.empty:
                c_rate_val = float(cr_series.iloc[0])

        st_val = str(sub_cc[STEP_TYPE_COL].iloc[0]) if STEP_TYPE_COL in sub_cc.columns else ""

        traces.append(
            DQDVTraceData(
                experiment_id=exp_id,
                display_name=display_name,
                cycle=cycle_val,
                half_cycle=int(hc_idx),
                direction=dir_str,
                voltage_V=v_grid,
                dq_dv=dq_dv_smooth,
                dq_dv_raw=dq_dv_raw,
                unit_str=unit_str,
                mode=mode_clean,
                delta_V=delta_V_V,
                smoothing_window_mV=smoothing_window_mV,
                effective_window_points=eff_pts,
                peaks=peaks,
                raw_point_count=len(volts),
                c_rate=c_rate_val,
                step_type=st_val,
            )
        )

    return traces
