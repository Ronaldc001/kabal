"""XPS "Calibration check" (2026-11-22): is every ticked sample calibrated the same way, and does its reference peak look alike?

One row per sample: the calibration method (C 1s / a preset's name / internal peak), the reference line, the shift applied, the
reference line's position on the calibrated axis (the 2p3/2 centre of a doublet, else the main peak), its FWHM, its pass energy and
the file it comes from. Position and FWHM come from the region's current fit (its largest component); without one they are measured
on the background-subtracted peak and marked "(no fit)". Below the table: the spread of the calibrated positions (max − min) and the
median FWHM.

The spread is taken over the samples on the majority's reference line. Amber flags (:func:`check_flags`):

* a method or reference line other than the majority's;
* a reference FWHM more than :data:`FWHM_FLAG_FRACTION` (20 %) above the median (a second chemical species such as LiCl under
  the reference peak, or differential charging);
* a reference line at a pass energy other than the majority's.

Pure functions; the store gathers the rows (``XpsStore.calibration_check``).
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from kabal.core._lazy import lazy_func
from kabal.core.xps.calibration import SMOOTH_ORDER, SMOOTH_POINTS, measure_peak

savgol_filter = lazy_func("scipy.signal", "savgol_filter")

#: a reference FWHM more than this fraction above the median is flagged
FWHM_FLAG_FRACTION = 0.20
NO_FIT = "(no fit)"


@dataclass
class CheckRow:
    """One sample of the check. ``position_eV`` is on the calibrated axis; ``source`` says where position and FWHM come from (``fit``
    or ``no fit``); ``problem`` says why a value is missing. ``flags`` are filled by :func:`check_flags`."""

    acq_id: str
    name: str
    method: str  # "C 1s", the preset's name, "internal peak", "manual shift", "none"
    method_key: tuple  # what makes two calibrations "the same method": (kind, preset name or reference value)
    line: str | None
    shift_eV: float | None
    position_eV: float | None = None
    fwhm_eV: float | None = None
    pass_energy_eV: float | None = None
    filename: str | None = None
    source: str = ""
    problem: str = ""
    flags: list[str] = field(default_factory=list)


def half_max_width(be: np.ndarray, y: np.ndarray, at_eV: float) -> float:
    """Full width at half maximum of the peak whose maximum is at ``at_eV``, on the smoothed curve (the calibration's smoothing),
    with linear interpolation of both half-maximum crossings. Raises ``ValueError`` when a side never falls below half maximum
    inside the data (the peak is cut by the range)."""
    order = np.argsort(np.asarray(be, dtype=float))
    x = np.asarray(be, dtype=float)[order]
    v = np.asarray(y, dtype=float)[order]
    if x.size < 3:
        raise ValueError("fewer than 3 points")
    n = min(SMOOTH_POINTS, x.size if x.size % 2 else x.size - 1)
    vs = savgol_filter(v, n, min(SMOOTH_ORDER, n - 1)) if n >= 3 else v
    i = int(np.argmin(np.abs(x - at_eV)))
    half = vs[i] / 2.0
    if not half > 0:
        raise ValueError("the peak has no positive height")
    left = i
    while left > 0 and vs[left] > half:
        left -= 1
    right = i
    while right < x.size - 1 and vs[right] > half:
        right += 1
    if vs[left] > half or vs[right] > half:
        raise ValueError("the peak does not fall to half its height inside the range")

    def cross(a: int, b: int) -> float:
        if vs[b] == vs[a]:
            return float(x[a])
        return float(x[a] + (half - vs[a]) * (x[b] - x[a]) / (vs[b] - vs[a]))

    return abs(cross(right - 1, right) - cross(left, left + 1))


def measure_unfitted(be: np.ndarray, sub: np.ndarray) -> tuple[float, float]:
    """``(position, FWHM)`` of the main peak of background-subtracted data (as-measured axis): the smoothed maximum (refined by a
    parabola, as the calibration measures it) and its full width at half maximum."""
    pos = measure_peak(be, sub)
    return pos, half_max_width(be, sub, pos)


def _majority(values: list) -> object | None:
    """The most common value, or ``None`` when there is no strict majority holder (a tie between the most common values)."""
    counts = Counter(values).most_common()
    if not counts or (len(counts) > 1 and counts[0][1] == counts[1][1]):
        return None
    return counts[0][0]


def check_flags(rows: list[CheckRow]) -> dict[str, float | None]:
    """Fill each row's ``flags`` and return ``{"spread_eV", "median_fwhm_eV", "spread_line"}``: the spread is taken over the samples
    on the majority's reference line (``spread_line``); ``None`` when there are too few values."""
    for r in rows:
        r.flags = []
    calibrated = [r for r in rows if r.line is not None]
    method = _majority([(r.method_key, r.line) for r in calibrated])
    method_text = next((f"{r.method} on {r.line}" if r.method != r.line else r.method for r in calibrated
                        if (r.method_key, r.line) == method), "")  # fmt: skip
    pes = [r.pass_energy_eV for r in calibrated if r.pass_energy_eV is not None]
    pe_major = _majority([round(p, 3) for p in pes])
    fwhms = [r.fwhm_eV for r in rows if r.fwhm_eV is not None and math.isfinite(r.fwhm_eV)]
    median = statistics.median(fwhms) if fwhms else None
    # the spread compares like with like: the samples on the majority's reference line (another line is flagged instead)
    line = method[1] if method is not None else _majority([r.line for r in calibrated])
    positions = [r.position_eV for r in rows if r.line == line and r.position_eV is not None and math.isfinite(r.position_eV)]
    spread = (max(positions) - min(positions)) if len(positions) >= 2 else None
    for r in rows:
        if r.line is None:
            if len(rows) > 1:
                r.flags.append(f"no reference line ({r.method})")
            continue
        if method is not None and (r.method_key, r.line) != method:
            r.flags.append(f"method / reference differs from the majority ({method_text})")
        if pe_major is not None and r.pass_energy_eV is not None and round(r.pass_energy_eV, 3) != pe_major:
            r.flags.append(f"pass energy {r.pass_energy_eV:g} eV, the majority is at {pe_major:g} eV")
        if median and r.fwhm_eV is not None and r.fwhm_eV > (1.0 + FWHM_FLAG_FRACTION) * median:
            r.flags.append(
                f"FWHM {100.0 * (r.fwhm_eV / median - 1.0):.0f} % above the median (a second species under the peak, e.g. LiCl, "
                "or differential charging?)"
            )
    return {"spread_eV": spread, "median_fwhm_eV": median, "spread_line": line}


__all__ = ["FWHM_FLAG_FRACTION", "NO_FIT", "CheckRow", "check_flags", "half_max_width", "measure_unfitted"]
