"""Energy calibration of an XPS acquisition (Phase 14a; design section 5).

One shift ΔE = E_ref − E_measured per acquisition (one spot at one time), applied to EVERY region of that acquisition. The stored
axis never changes: the shift is applied on read. References:

* ``none``: the axis as measured (the files say ``EnergyReference: none 0.0``);
* ``c1s``: adventitious carbon, the C 1s region's peak moved to ``reference_eV`` (default 284.8 eV, editable);
* ``internal``: the peak of a chosen region (e.g. S 2p3/2 of PS4³⁻ after sputtering) moved to a value the USER types (no value is
  assumed by the app, design Q6);
* ``manual``: a typed shift.

The measured position is the maximum of the Savitzky–Golay-smoothed region (inside an optional search window), refined by a
parabola through the three points around it. Peak fitting comes in step 14c; the method is stored with the result.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass

import numpy as np

from kabal.core._lazy import lazy_func
from kabal.core.xps.lines import region_line

savgol_filter = lazy_func("scipy.signal", "savgol_filter")  # imported on first use (scipy.signal costs ~2 s at start)

REFERENCES = ("none", "c1s", "internal", "preset", "manual")
REFERENCE_LABELS = {
    "none": "None (as measured)",
    "c1s": "C 1s (adventitious carbon)",
    "internal": "Internal peak",
    "preset": "Saved preset",
    "manual": "Manual shift",
}
DEFAULT_C1S_EV = 284.8
METHOD_SMOOTHED_MAX = "smoothed maximum"
#: Savitzky–Golay smoothing used to locate a maximum: 7 points, order 2 (0.7 eV at the 0.1 eV step of the files read)
SMOOTH_POINTS = 7
SMOOTH_ORDER = 2


@dataclass(frozen=True)
class Calibration:
    """The user's calibration choice for one acquisition (stored as JSON)."""

    reference: str = "none"
    reference_eV: float | None = None
    region_index: int | None = None  # internal: the region holding the reference peak (1-based, as in the file)
    #: since the sample grouping (schema v18) the region is named by its key ``XPS-0003:6`` (file id : index in that file); it wins
    #: over ``region_index``, which older calibrations of a single file still use
    region_key: str | None = None
    window_lo_eV: float | None = None  # optional search window on the AS-MEASURED axis
    window_hi_eV: float | None = None
    manual_shift_eV: float | None = None
    #: a saved project preset (``reference == "preset"``): a SNAPSHOT of it, so a later edit of the preset never changes a
    #: calibration already made; ``reference_eV`` holds the preset's value
    preset_id: str | None = None
    preset_name: str | None = None
    preset_line: str | None = None
    preset_source: str | None = None

    @property
    def label(self) -> str:
        """Short text for plots and notes: which reference this calibration uses."""
        if self.reference == "preset":
            return f"preset “{self.preset_name}” ({self.preset_line} = {self.reference_eV:g} eV; source: {self.preset_source})"
        if self.reference == "c1s":
            return f"C 1s = {self.reference_eV if self.reference_eV is not None else DEFAULT_C1S_EV:g} eV"
        if self.reference == "internal":
            v = f"{self.reference_eV:g} eV" if self.reference_eV is not None else "no value"
            return f"internal peak = {v}"
        if self.reference == "manual":
            return f"manual shift {self.manual_shift_eV if self.manual_shift_eV is not None else 0:+g} eV"
        return "none (as measured)"

    @property
    def reference_key(self) -> tuple:
        """What makes two calibrations 'the same reference' (Compare warns when samples differ)."""
        if self.reference == "preset":
            return ("preset", self.preset_line, self.reference_eV)
        if self.reference == "c1s":
            return ("c1s", self.reference_eV if self.reference_eV is not None else DEFAULT_C1S_EV)
        if self.reference == "internal":
            return ("internal", self.reference_eV)
        return (self.reference,)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str | None) -> Calibration:
        if not text:
            return cls()
        try:
            d = json.loads(text)
        except ValueError:
            return cls()
        if not isinstance(d, dict):
            return cls()
        known = {k: d.get(k) for k in cls.__dataclass_fields__}
        cal = cls(**known)
        return cal if cal.reference in REFERENCES else cls()


@dataclass(frozen=True)
class CalibrationResult:
    """``shift_eV`` to add to every binding energy of the acquisition; ``ok`` False = no shift could be computed (``message`` says why)."""

    shift_eV: float
    measured_eV: float | None
    ok: bool
    message: str
    method: str | None = None
    #: the region (index or key) whose peak was measured, for the plot's marker
    reference_region: object = None

    @property
    def summary(self) -> str:
        return self.message


def measure_peak(be: np.ndarray, y: np.ndarray, lo: float | None = None, hi: float | None = None) -> float:
    """Binding energy of the maximum of the smoothed spectrum inside ``[lo, hi]`` (whole region when ``None``).

    Raises ``ValueError`` when the window holds fewer than 3 points or the maximum sits on the window edge (no peak inside)."""
    be = np.asarray(be, dtype=float)
    y = np.asarray(y, dtype=float)
    if be.size != y.size or be.size < 3:
        raise ValueError("The region has fewer than 3 points.")
    n_smooth = min(SMOOTH_POINTS, be.size if be.size % 2 else be.size - 1)
    ys = savgol_filter(y, n_smooth, min(SMOOTH_ORDER, n_smooth - 1)) if n_smooth >= 3 else y
    mask = np.ones(be.size, dtype=bool)
    if lo is not None or hi is not None:
        a = -math.inf if lo is None else min(lo, hi if hi is not None else lo)
        b = math.inf if hi is None else max(hi, lo if lo is not None else hi)
        mask = (be >= a) & (be <= b)
    idx = np.flatnonzero(mask)
    if idx.size < 3:
        raise ValueError("The search window holds fewer than 3 points.")
    i = int(idx[np.argmax(ys[idx])])
    if i in (idx[0], idx[-1]):
        raise ValueError("The maximum lies on the edge of the search range: there is no peak inside it.")
    y0, y1, y2 = ys[i - 1], ys[i], ys[i + 1]
    denom = y0 - 2 * y1 + y2
    frac = 0.5 * (y0 - y2) / denom if denom != 0 else 0.0
    step = be[i + 1] - be[i]
    return float(be[i] + frac * step)


def find_c1s_region(regions: list[tuple[object, str, int | None]]) -> object | None:
    """Index (1-based) of the first C 1s region in ``[(index, name, atomic number), ...]``, or ``None``."""
    for index, name, z in regions:
        line = region_line(name, z)
        if line.element == "C" and line.orbital == "1s":
            return index
    return None


def compute_shift(
    cal: Calibration,
    regions: list[tuple[object, str, int | None]],
    data: dict[object, tuple[np.ndarray, np.ndarray]],
) -> CalibrationResult:
    """The shift of ``cal`` for one acquisition or sample (one cycle).

    ``regions`` lists ``(index or key, name, atomic number)``; ``data`` maps an index / key to its ``(binding energy as stored,
    intensity)``. For the C 1s reference the FIRST C 1s of ``regions`` is used (a sample lists the copy in use first).
    """
    ref = cal.reference
    if ref == "none":
        return CalibrationResult(0.0, None, True, "No calibration: binding energies as measured.")
    if ref == "manual":
        s = cal.manual_shift_eV
        if s is None or not math.isfinite(s):
            return CalibrationResult(0.0, None, False, "Manual shift: enter a shift in eV.")
        return CalibrationResult(float(s), None, True, f"Manual shift ΔE = {s:+.2f} eV.")
    if ref == "c1s":
        idx = find_c1s_region(regions)
        if idx is None:
            return CalibrationResult(0.0, None, False, "C 1s reference: this acquisition has no C 1s region.")
        target = cal.reference_eV if cal.reference_eV is not None else DEFAULT_C1S_EV
        what = "C 1s"
    elif ref in ("internal", "preset"):
        idx = cal.region_key if cal.region_key is not None else cal.region_index
        if ref == "preset" and not cal.preset_name:
            return CalibrationResult(0.0, None, False, "Saved preset: choose a preset (add one under Calibration presets).")
        kind = "Internal peak" if ref == "internal" else f"Preset “{cal.preset_name}”"
        if idx is None or idx not in data:
            return CalibrationResult(0.0, None, False, f"{kind}: choose the region that holds the reference peak.")
        if cal.reference_eV is None or not math.isfinite(cal.reference_eV):
            return CalibrationResult(0.0, None, False, f"{kind}: enter the binding energy of the reference peak.")
        target = cal.reference_eV
        name = next((n for i, n, _z in regions if i == idx), str(idx))
        what = region_line(name, next((z for i, _n, z in regions if i == idx), None)).label
        if ref == "preset":
            what = f"Preset “{cal.preset_name}” ({cal.preset_line}; source: {cal.preset_source}): {what}"
    else:
        return CalibrationResult(0.0, None, False, f"Unknown calibration reference '{ref}'.")
    if idx not in data:
        return CalibrationResult(0.0, None, False, f"{what}: the region has no data.")
    be, y = data[idx]
    try:
        measured = measure_peak(be, y, cal.window_lo_eV, cal.window_hi_eV)
    except ValueError as e:
        return CalibrationResult(0.0, None, False, f"{what}: {e}")
    shift = float(target) - measured
    return CalibrationResult(
        shift, measured, True,
        f"{what} measured at {measured:.2f} eV ({METHOD_SMOOTHED_MAX}) → {float(target):.2f} eV · ΔE = {shift:+.2f} eV.",
        METHOD_SMOOTHED_MAX, idx,
    )  # fmt: skip


def apply_shift(be: np.ndarray, shift_eV: float) -> np.ndarray:
    """Calibrated binding energies (the stored axis is never changed)."""
    return np.asarray(be, dtype=float) + float(shift_eV)


def mixed_references_warning(calibrations: dict[str, Calibration]) -> str | None:
    """A warning when the samples of one comparison are calibrated against different references (``{sample name: calibration}``),
    else ``None``. Used by the XPS Compare view (step 14f)."""
    groups: dict[tuple, list[str]] = {}
    labels: dict[tuple, str] = {}
    for name, cal in calibrations.items():
        groups.setdefault(cal.reference_key, []).append(name)
        labels.setdefault(cal.reference_key, cal.label)
    if len(groups) <= 1:
        return None
    parts = [f"{labels[k]}: {', '.join(v)}" for k, v in groups.items()]
    return "These samples use different energy references: " + " · ".join(parts)


__all__ = [
    "DEFAULT_C1S_EV",
    "METHOD_SMOOTHED_MAX",
    "REFERENCES",
    "REFERENCE_LABELS",
    "Calibration",
    "CalibrationResult",
    "apply_shift",
    "compute_shift",
    "find_c1s_region",
    "measure_peak",
    "mixed_references_warning",
]
