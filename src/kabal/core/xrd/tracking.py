"""Cross-scan tracking of identified reflections (round 1123g).

A reflection of a reference phase that is identified in at least half of the compared scans is looked for in the other scans at a lower
threshold: within the same tolerance around where it should be (its d spacing on that scan's wavelength, plus the zero shift), the
strongest local maximum that stands at least ``weak_sigma`` (default 2) local noise σ above its surroundings is a **weak** peak of that
phase: drawn with the phase symbol hollow, hover "weak: 2.6σ, tracked from 5 of 7 scans". Weak peaks never change a phase's score and
are left out of the semi-quantification unless the user includes them.

A reflection already drawn in a scan (a detected peak within the tolerance carries that phase) is not looked for again.

Pure numpy: the caller gives each scan's identification and its processed pattern (the data the peaks were detected on).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from kabal.core.xrd.peaks import WEAK_SIGMA, significance_near

#: a reflection is tracked when it is identified in at least this fraction of the scans (and in at least one scan)
MIN_FRACTION = 0.5


@dataclass(frozen=True)
class WeakPeak:
    """A reflection found in this scan only at the lower threshold, tracked from the scans where it was identified."""

    key: str  # the phase (reference id)
    name: str
    two_theta: float  # where the local maximum is (as measured)
    significance: float  # prominence / local σ
    found_in: int  # scans where the reflection was identified
    n_scans: int
    d_ref: float
    hkl: str = ""

    def hover(self) -> str:
        """ "weak: 2.6σ, tracked from 5 of 7 scans"."""
        return f"weak: {self.significance:.1f}σ, tracked from {self.found_in} of {self.n_scans} scans"


@dataclass(frozen=True)
class ScanPattern:
    """What the tracking needs of one scan: its processed pattern (2θ, y) and wavelength (Å)."""

    two_theta: np.ndarray
    y: np.ndarray
    wavelength: float


def _reflections(ident: object) -> dict[tuple[str, float], tuple[str, str]]:
    """``{(phase key, d_ref rounded): (phase name, hkl)}`` of the reflections identified in one scan."""
    out: dict[tuple[str, float], tuple[str, str]] = {}
    for s in ident.phases:  # type: ignore[attr-defined]
        for m in s.matches:
            out[(m.phase, round(float(m.d_ref), 5))] = (m.phase_name, m.hkl)
    return out


def _two_theta(d: float, wavelength: float) -> float | None:
    s = wavelength / (2.0 * d)
    return float(2.0 * math.degrees(math.asin(s))) if 0.0 < s < 1.0 else None


def _drawn(ident: object, key: str, two_theta: float, tolerance_deg: float) -> bool:
    # round 1128: a phase within the tolerance of a peak that another phase was assigned is still "on" that peak (a candidate)
    return any(
        (key in lab.phases or any(c.key == key for c in getattr(lab, "matches", []) or [])) and abs(lab.two_theta - two_theta) <= tolerance_deg
        for lab in ident.labels  # type: ignore[attr-defined]
    )


def track_weak_peaks(
    idents: Mapping[str, object],
    patterns: Mapping[str, ScanPattern],
    tolerance_deg: float,
    zero_shift_deg: float = 0.0,
    weak_sigma: float = WEAK_SIGMA,
    min_fraction: float = MIN_FRACTION,
) -> dict[str, list[WeakPeak]]:
    """``{scan id: [WeakPeak]}`` (see the module doc). ``idents``: the identification of each scan; ``patterns``: the pattern each was
    detected on. Needs two scans or more; a scan without a pattern is skipped."""
    ids = [sid for sid in idents if sid in patterns]
    n = len(ids)
    out: dict[str, list[WeakPeak]] = {sid: [] for sid in ids}
    if n < 2:
        return out
    per_scan = {sid: _reflections(idents[sid]) for sid in ids}
    counts: dict[tuple[str, float], int] = {}
    names: dict[tuple[str, float], tuple[str, str]] = {}
    for refl in per_scan.values():
        for k, v in refl.items():
            counts[k] = counts.get(k, 0) + 1
            names.setdefault(k, v)
    tracked = {k: c for k, c in counts.items() if c >= max(1, math.ceil(min_fraction * n))}
    for sid in ids:
        pat = patterns[sid]
        tt = np.asarray(pat.two_theta, dtype=float)
        if tt.size < 7:
            continue
        lo, hi = float(tt.min()), float(tt.max())
        for (key, d_ref), found in sorted(tracked.items()):
            if (key, d_ref) in per_scan[sid]:
                continue
            expected = _two_theta(d_ref, pat.wavelength)
            if expected is None:
                continue
            expected += zero_shift_deg
            if not (lo + tolerance_deg <= expected <= hi - tolerance_deg):
                continue
            if _drawn(idents[sid], key, expected, tolerance_deg):
                continue
            hit = significance_near(tt, pat.y, expected, tolerance_deg)
            if hit is None or hit[1] < weak_sigma:
                continue
            name, hkl = names[(key, d_ref)]
            out[sid].append(WeakPeak(key, name, hit[0], hit[1], found, n, d_ref, hkl))
    return out


__all__ = ["MIN_FRACTION", "ScanPattern", "WeakPeak", "track_weak_peaks"]
