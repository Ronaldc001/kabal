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

import numpy as np
import scipy.signal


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
    peaks, props = scipy.signal.find_peaks(im_sorted, prominence=prom)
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
