"""Electrochemical Impedance Spectroscopy (EIS) analysis utilities.

Provides:
- Semicircle tops / apex detection using prominence-filtered local maxima of -Im(Z) vs log10(f).
- Nearest frequency point matching on log10 scale.
- 2-significant-digit measured frequency formatting ("4 Hz", "95 mHz").
- Nominal frequency formatting ("1 kHz").
- Frequency marker list parser with SI multipliers and presets.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import Any

import numpy as np

from kabal.core._lazy import lazy_module

scipy_signal = lazy_module("scipy.signal")  # imported on first use


def format_measured_freq(f: float) -> str:
    """Format measured frequency with 2 significant digits and standard SI prefix.

    Examples:
        4.0 -> "4 Hz"
        0.0952 -> "95 mHz"
        1234.0 -> "1.2 kHz"
        24500.0 -> "25 kHz"
        100000.0 -> "100 kHz"
        0.004 -> "4 mHz"
    """
    if f <= 0 or not np.isfinite(f):
        return ""

    if f >= 1e9:
        val = f / 1e9
        unit = "GHz"
    elif f >= 1e6:
        val = f / 1e6
        unit = "MHz"
    elif f >= 1e3:
        val = f / 1e3
        unit = "kHz"
    elif f >= 1.0:
        val = f
        unit = "Hz"
    elif f >= 1e-3:
        val = f * 1e3
        unit = "mHz"
    else:
        val = f * 1e6
        unit = "µHz"

    if val >= 99.5:
        # e.g. 500, 100, 240
        val_sig = round(val, -1) if round(val) % 10 != 0 and val > 100 else round(val)
        val_str = f"{val_sig:.0f}"
    elif val >= 9.95:
        val_str = f"{round(val):.0f}"
    else:
        val_str = f"{round(val, 1):.1f}".rstrip("0").rstrip(".")

    return f"{val_str} {unit}"


def format_nominal_freq(f: float) -> str:
    """Format nominal frequency value (e.g. 1000 -> '1 kHz', 0.1 -> '0.1 Hz', 50e-3 -> '50 mHz')."""
    if f <= 0 or not np.isfinite(f):
        return ""
    if f >= 1e9:
        val = f / 1e9
        unit = "GHz"
    elif f >= 1e6:
        val = f / 1e6
        unit = "MHz"
    elif f >= 1e3:
        val = f / 1e3
        unit = "kHz"
    elif f >= 1.0:
        val = f
        unit = "Hz"
    elif f >= 0.099 and abs(f - 0.1) < 1e-3:
        return "0.1 Hz"
    elif f >= 1e-3:
        val = f * 1e3
        unit = "mHz"
    else:
        val = f * 1e6
        unit = "µHz"

    # Format cleanly with at most 2 decimal places if needed
    val_str = f"{val:.2f}".rstrip("0").rstrip(".") if (val % 1 != 0) else f"{int(val)}"
    return f"{val_str} {unit}"


def parse_frequency_markers(
    spec: str,
    f_min: float | None = None,
    f_max: float | None = None,
) -> list[float]:
    """Parse frequency marker string into a sorted list of float frequencies in Hz (descending).

    Supports:
    - Preset: "every decade" -> generates 10^k within [f_min, f_max].
    - Custom comma-separated list: "1 MHz, 100 kHz, 1 kHz, 1 Hz, 0.1 Hz".
    """
    clean_spec = spec.strip().lower()
    if clean_spec in ("every decade", "every_decade", "decades"):
        low = f_min if (f_min is not None and f_min > 0) else 0.05
        high = f_max if (f_max is not None and f_max > 0) else 7e6
        low_exp = math.floor(math.log10(low))
        high_exp = math.ceil(math.log10(high))
        decades = [10.0**k for k in range(high_exp, low_exp - 1, -1) if low <= 10.0**k <= high]
        return sorted(decades, reverse=True)

    tokens = [t.strip() for t in spec.split(",") if t.strip()]
    freqs: list[float] = []
    pattern = re.compile(r"^([0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)\s*([a-zA-Zµ]*)?$")

    for tok in tokens:
        m = pattern.match(tok)
        if not m:
            continue
        val = float(m.group(1))
        raw_unit = (m.group(2) or "").strip()
        unit_lower = raw_unit.lower()

        if unit_lower == "ghz":
            mult = 1e9
        elif raw_unit == "mHz" or (unit_lower == "mhz" and "m" in raw_unit and "M" not in raw_unit):
            mult = 1e-3
        elif raw_unit == "MHz" or (unit_lower == "mhz" and "M" in raw_unit):
            mult = 1e6
        elif unit_lower in ("khz", "k"):
            mult = 1e3
        elif unit_lower == "hz":
            mult = 1.0
        elif unit_lower in ("uhz", "µhz", "u"):
            mult = 1e-6
        elif not raw_unit:
            mult = 1.0
        else:
            mult = 1.0

        f_calc = val * mult
        if f_calc > 0:
            if f_min is not None and f_calc < f_min * 0.5:
                continue
            if f_max is not None and f_calc > f_max * 2.0:
                continue
            freqs.append(f_calc)

    return sorted(freqs, reverse=True)


def find_nearest_freq_indices(
    freq_arr: np.ndarray | Sequence[float],
    target_freqs: list[float],
) -> list[tuple[int, float, float]]:
    """Find points in freq_arr closest in log10 frequency space to each target nominal frequency.

    Returns:
        List of (point_index, measured_freq_Hz, nominal_freq_Hz) sorted by point_index.
    """
    arr = np.asarray(freq_arr, dtype=float)
    if len(arr) == 0 or not target_freqs:
        return []
    valid = arr > 0
    if not np.any(valid):
        return []

    log_f = np.log10(np.where(valid, arr, 1.0))
    selected_indices: set[int] = set()
    result = []
    for f_target in target_freqs:
        if f_target <= 0:
            continue
        target_log = math.log10(f_target)
        diffs = np.abs(log_f - target_log)
        diffs[~valid] = np.inf
        best_idx = int(np.argmin(diffs))
        if best_idx not in selected_indices:
            selected_indices.add(best_idx)
            result.append((best_idx, float(arr[best_idx]), float(f_target)))

    return sorted(result, key=lambda x: x[0])


def detect_semicircle_apexes(
    freq_arr: np.ndarray | Sequence[float],
    minus_z_im: np.ndarray | Sequence[float],
    prominence_fraction: float = 0.08,
    min_decade_distance: float = 0.4,
) -> list[tuple[int, float]]:
    """Detect semicircle apexes (local maxima of -Im(Z) vs log10(f) with prominence filter).

    Returns:
        List of (point_index, measured_freq_Hz) sorted by point_index.
    """
    f_arr = np.asarray(freq_arr, dtype=float)
    im_arr = np.asarray(minus_z_im, dtype=float)
    if len(f_arr) < 3 or len(im_arr) < 3:
        return []

    valid = (f_arr > 0) & np.isfinite(im_arr)
    if np.count_nonzero(valid) < 3:
        return []

    # Sort in ascending frequency order for signal analysis
    order = np.argsort(f_arr[valid])
    f_sorted = f_arr[valid][order]
    im_sorted = im_arr[valid][order]
    orig_indices = np.where(valid)[0][order]

    span = float(np.ptp(im_sorted))
    if span <= 0:
        return []

    prom = max(0.05, span * prominence_fraction)
    peaks, props = scipy_signal.find_peaks(im_sorted, prominence=prom)
    if len(peaks) == 0:
        return []

    log_f = np.log10(f_sorted)
    prominences = props["prominences"]
    p_order = np.argsort(prominences)[::-1]

    # Cluster peaks by minimum frequency distance (keep most prominent)
    selected_log_f: list[float] = []
    selected_peaks: list[int] = []
    for p_idx in p_order:
        p = int(peaks[p_idx])
        lf = float(log_f[p])
        if any(abs(lf - slf) < min_decade_distance for slf in selected_log_f):
            continue
        selected_log_f.append(lf)
        selected_peaks.append(p)

    selected_peaks.sort()
    return [(int(orig_indices[p]), float(f_sorted[p])) for p in selected_peaks]


def derive_eis_spectrum_labels(
    spectra: Sequence[Any],
    cycle_end_times: dict[int, float] | None = None,
    spectrum_start_times: dict[str, float] | None = None,
    dataset_sequences: dict[str, int] | None = None,
    cycle_dataset_sequences: dict[int, int] | None = None,
    half_cycle_ends: Sequence[tuple[float, str, int]] | None = None,
) -> dict[str, str]:
    """Derive physically meaningful labels for EIS spectra based on experiment timeline.

    Rules:
    0. If `half_cycle_ends` (from `half_cycle_end_times`) is given, the last completed charge or
       discharge half-cycle before the spectrum names it: 'After discharge N' / 'After charge N' (N = cycle
       number of that half-cycle), or 'Before cycling' if none has ended yet.
    1. Otherwise, for each spectrum, find the last completed GCPL cycle that ended before the spectrum start time:
       - 'Before cycling' if none.
       - 'After cycle N' if cycle N ended before the spectrum.
    2. Append ' · <E_dc> V' (2 decimals) if DC potential is available.
    3. If several spectra share the same label, append ' (2)', ' (3)', etc.

    Returns:
        Mapping from spectrum_id to derived label string.
    """
    counts: dict[str, int] = {}
    result: dict[str, str] = {}

    for s in spectra:
        spec_id = getattr(s, "spectrum_id", "")
        ds_id = getattr(s, "dataset_id", "")
        e_dc = getattr(s, "e_dc_V", None)

        last_cycle: int | None = None
        half_label: str | None = None

        if half_cycle_ends:
            if spectrum_start_times and spec_id in spectrum_start_times:
                t_half = spectrum_start_times[spec_id]
            else:
                t_half = float(getattr(s, "time_s", 0.0) or 0.0)
            done = [h for h in half_cycle_ends if h[0] <= t_half + 1e-3]
            half_label = f"After {max(done)[1]} {max(done)[2]}" if done else "Before cycling"

        # Method A: Unified timeline timestamps
        if cycle_end_times is not None and len(cycle_end_times) > 0:
            if spectrum_start_times and spec_id in spectrum_start_times:
                t_start = spectrum_start_times[spec_id]
            else:
                t_start = float(getattr(s, "time_s", 0.0) or 0.0)

            completed = [c for c, t_end in cycle_end_times.items() if t_end <= t_start + 1e-3]
            if completed:
                last_cycle = max(completed)

        # Method B: Sequence order across member datasets
        elif (
            dataset_sequences is not None
            and len(dataset_sequences) > 0
            and cycle_dataset_sequences is not None
            and len(cycle_dataset_sequences) > 0
        ):
            seq = dataset_sequences.get(ds_id, 0)
            completed = [c for c, c_seq in cycle_dataset_sequences.items() if c_seq < seq]
            if completed:
                last_cycle = max(completed)

        # Method C: Local cycle attribute fallback
        else:
            c_val = getattr(s, "cycle", None)
            if c_val is not None and c_val > 1:
                last_cycle = c_val - 1

        if half_label is not None:
            cycle_part = half_label
        elif last_cycle is not None and last_cycle > 0:
            cycle_part = f"After cycle {last_cycle}"
        else:
            cycle_part = "Before cycling"

        if e_dc is not None and np.isfinite(e_dc):
            base_label = f"{cycle_part} · {e_dc:.2f} V"
        else:
            base_label = cycle_part

        count = counts.get(base_label, 0) + 1
        counts[base_label] = count

        if count == 1:
            label = base_label
        else:
            label = f"{base_label} ({count})"

        result[spec_id] = label

    return result


def half_cycle_end_times(timeseries: Any) -> list[tuple[float, str, int]]:
    """``(end_time_s, "charge" | "discharge", cycle)`` of every constant-current half-cycle.

    The direction is the sign of the mean current of the active samples (positive = charge), so it does
    not depend on cycle parity or on which direction the protocol starts with. Without a ``current_A``
    column the ``step_type`` column is used instead. Rest-only half-cycles and half-cycle 0 are ignored.
    The end time is the last sample of the half-cycle.
    """
    cols = {"half_cycle", "cycle", "time_s"}
    if timeseries is None or len(timeseries) == 0 or not cols.issubset(set(timeseries.columns)):
        return []
    has_current = "current_A" in timeseries.columns
    if not has_current and "step_type" not in timeseries.columns:
        return []
    out: list[tuple[float, str, int]] = []
    for hc, grp in timeseries.groupby("half_cycle"):
        if hc is None or int(hc) <= 0:
            continue
        end_time = float(grp["time_s"].max())
        if has_current:
            cur = grp["current_A"].to_numpy(dtype=float)
            active = np.abs(cur) > 1e-9
            if not active.any():
                continue
            kind = "charge" if float(np.mean(cur[active])) > 0 else "discharge"
            # Rest rows (e.g. the first row of the next technique) can trail a half-cycle: it ends at its last active sample.
            end_time = float(grp["time_s"].to_numpy(dtype=float)[active].max())
        else:
            kinds = {str(k).lower() for k in grp["step_type"].dropna().unique()}
            if any("discharge" in k for k in kinds):
                kind = "discharge"
            elif any("charge" in k for k in kinds):
                kind = "charge"
            else:
                continue
        out.append((end_time, kind, int(grp["cycle"].iloc[0])))
    return sorted(out)
