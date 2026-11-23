"""Semi-quantification from "Identify peaks" (2026-11-20): how the diffracted signal of a scan is shared among the identified phases.
**Never wt%**: the areas are not corrected for structure factors, absorption or preferred orientation (use Rietveld for wt%); the
numbers are for trends across a series only (:data:`LABEL`).

Pure numpy: no UI, no storage.

* **Peak area**: each detected peak is integrated in a window of ± :data:`HALF_WIDTH_FWHM` × its estimated FWHM (at least
  :data:`MIN_HALF_POINTS` steps), cut at the midpoint to a neighbouring peak, above the local straight baseline of
  ``core.xrd.windows.window_area`` (the mean of the 3 end points at each side). 1σ from counting statistics, σ_A = Δ2θ · √(Σ counts in
  the window); the baseline's own noise is neglected (as in the peak windows).
* **Phase area**: the sum of the areas of the peaks matched to the phase that are **not ambiguous** (a peak claimed by, or within the
  tolerance of, several phases cannot be split, so it is left out of every phase); σ adds in quadrature. Only phases with a score at or
  above the threshold, or marked known present, take part.
* **Not determinable** (2026-11-21): a phase taking part with no unambiguous matched peak of positive area in a scan has **no value**
  there (never 0 %: e.g. LPSCl in a V2S3–Li2S mix is certainly present, only its peaks overlap). :attr:`PhaseSignal.reason` says why.
  A phase **below** the threshold whose matched peaks are **all ambiguous** is kept too, flagged :attr:`PhaseSignal.below_threshold`
  (the score weights each line by its exclusivity, so shared peaks alone pull it under the threshold): it never counts in a share, and
  the UI shows it as not determinable only where the phase takes part in another scan of the series.
* **Phase signal share**: phase area ÷ the total over the **determinable** phases, with 1σ propagated
  (``σ_s = √((R σ_a)² + (a σ_R)²) / T²``, ``R = T − a``).
* **Relative to the internal standard**: phase area ÷ the standard's area, ``σ_r = r √((σ_a/a)² + (σ_s/s)²)``. Undefined (``None``)
  when the standard or the phase is not determinable in the scan.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from kabal.core.xrd.windows import window_area

LABEL = ("Semi-quantitative: trends only; not wt% (structure factors, absorption and preferred orientation are not corrected; use "
         "Rietveld for wt%)")  # fmt: skip
HALF_WIDTH_FWHM = 1.5
MIN_HALF_POINTS = 4
MODES = ("share", "standard")
X_MODES = ("bars", "path", "potential")


@dataclass(frozen=True)
class PeakArea:
    two_theta: float
    lo: float
    hi: float
    area: float  # NaN when the window holds too few points
    sigma: float | None


@dataclass(frozen=True)
class PhaseSignal:
    key: str
    name: str
    area: float  # sum over the unambiguous matched peaks (0 when none)
    sigma: float | None
    peaks: tuple[float, ...]  # 2θ of the peaks summed
    left_out: int  # matched peaks left out (ambiguous, or no positive area)
    known: bool
    ambiguous: int = 0  # of ``left_out``, the peaks left out because they are ambiguous
    below_threshold: bool = False  # kept only because every matched peak is ambiguous (never determinable)

    @property
    def determinable(self) -> bool:
        """At least one unambiguous matched peak with a positive area was summed."""
        return bool(self.peaks) and self.area > 0 and not self.below_threshold

    @property
    def reason(self) -> str | None:
        """Why the phase has no value in this scan (``None`` when it is determinable)."""
        if self.determinable:
            return None
        if self.ambiguous and self.ambiguous >= self.left_out:
            return "not determinable: its peaks are ambiguous"
        if self.ambiguous:
            return "not determinable: its peaks are ambiguous or have no area"
        return "not determinable: no matched peak with a positive area"


@dataclass
class ScanSignals:
    """The phases taking part in one scan and their summed areas (see the module doc)."""

    phases: list[PhaseSignal]
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        """Sum of the areas of the determinable phases."""
        return float(sum(p.area for p in self.phases if p.determinable))

    @property
    def undetermined(self) -> list[PhaseSignal]:
        """The phases (taking part, or below the threshold with only ambiguous peaks) that have no value in this scan."""
        return [p for p in self.phases if not p.determinable]

    def get(self, key: str) -> PhaseSignal | None:
        return next((p for p in self.phases if p.key == key), None)

    def share(self, key: str) -> tuple[float, float | None] | None:
        """``(share, 1σ)`` of a phase (0–1) over the determinable phases; ``None`` when the phase does not take part, is not
        determinable, or nothing was integrated."""
        p, total = self.get(key), self.total
        if p is None or not p.determinable or not total > 0:
            return None
        rest = total - p.area
        sig_rest = _quad([q.sigma for q in self.phases if q.key != key and q.determinable])
        if p.sigma is None or sig_rest is None:
            return p.area / total, None
        return p.area / total, math.sqrt((rest * p.sigma) ** 2 + (p.area * sig_rest) ** 2) / total**2

    def relative(self, key: str, standard: str) -> tuple[float, float | None] | None:
        """``(area / standard area, 1σ)``, ``None`` when either is missing or not determinable."""
        p, s = self.get(key), self.get(standard)
        if p is None or s is None or not s.determinable or not p.determinable:
            return None
        r = p.area / s.area
        if p.sigma is None or s.sigma is None:
            return r, None
        rel_a = p.sigma / p.area if p.area > 0 else 0.0
        sig = abs(r) * math.sqrt(rel_a**2 + (s.sigma / s.area) ** 2) if p.area > 0 else p.sigma / s.area
        return r, sig


def _quad(sigmas: list[float | None]) -> float | None:
    if any(s is None for s in sigmas):
        return None
    return float(math.sqrt(sum(float(s) ** 2 for s in sigmas)))  # type: ignore[arg-type]


def peak_windows(two_theta: np.ndarray, peaks: list[float], fwhms: list[float]) -> list[tuple[float, float]]:
    """``[(lo, hi)]`` per peak: ± :data:`HALF_WIDTH_FWHM` × FWHM (at least :data:`MIN_HALF_POINTS` steps), cut at the midpoints to the
    neighbouring peaks."""
    tt = np.asarray(two_theta, dtype=float)
    step = float(np.median(np.abs(np.diff(tt)))) if tt.size > 1 else 0.0
    order = np.argsort(np.asarray(peaks, dtype=float), kind="stable")
    pos = [float(peaks[i]) for i in order]
    out: list[tuple[float, float]] = [(0.0, 0.0)] * len(peaks)
    for k, i in enumerate(order):
        fw = float(fwhms[i]) if i < len(fwhms) and math.isfinite(float(fwhms[i])) and fwhms[i] > 0 else 0.0
        half = max(HALF_WIDTH_FWHM * fw, MIN_HALF_POINTS * step)
        lo, hi = pos[k] - half, pos[k] + half
        if k > 0:
            lo = max(lo, 0.5 * (pos[k - 1] + pos[k]))
        if k + 1 < len(pos):
            hi = min(hi, 0.5 * (pos[k] + pos[k + 1]))
        out[int(i)] = (lo, hi)
    return out


def peak_areas(two_theta: np.ndarray, y: np.ndarray, peaks: list[float], fwhms: list[float], counts: np.ndarray | None = None) -> list[PeakArea]:
    """The integrated area (±1σ) of every peak (see the module doc). ``y`` should be the baseline-corrected pattern in counts and
    ``counts`` the measured counts (for σ)."""
    out = []
    for p, (lo, hi) in zip(peaks, peak_windows(two_theta, peaks, fwhms), strict=True):
        wa = window_area(two_theta, y, lo, hi, counts)
        out.append(PeakArea(float(p), lo, hi, wa.area, wa.sigma))
    return out


def phase_signals(ident: object, areas: list[PeakArea], threshold: float | None = None) -> ScanSignals:
    """Sum the unambiguous matched peak areas per phase of an ``Identification`` (``core.xrd.identify``). Phases take part when their
    score is at or above ``threshold`` (default: the identification's own) or they are known present."""
    thr = float(ident.settings.threshold if threshold is None else threshold)  # type: ignore[attr-defined]
    out: list[PhaseSignal] = []
    notes: list[str] = []
    for s in ident.phases:  # type: ignore[attr-defined]
        below = not (s.known or (s.found > 0 and s.score >= thr))
        if below and not (s.matches and all(m.ambiguous for m in s.matches)):
            continue
        if below:
            n = len({m.peak for m in s.matches})
            out.append(PhaseSignal(s.key, s.name, 0.0, 0.0, (), n, bool(s.known), n, True))
            continue
        used: list[int] = []
        left = amb = 0
        for m in s.matches:
            if m.peak in used:
                continue
            a = areas[m.peak] if m.peak < len(areas) else None
            if m.ambiguous or a is None or not (math.isfinite(a.area) and a.area > 0):
                left += 1
                amb += 1 if m.ambiguous else 0
                continue
            used.append(m.peak)
        total = float(sum(areas[p].area for p in used))
        sig = _quad([areas[p].sigma for p in used]) if used else 0.0
        ps = PhaseSignal(s.key, s.name, total, sig, tuple(areas[p].two_theta for p in used), left, bool(s.known), amb)
        out.append(ps)
        if not ps.determinable:
            notes.append(f"{s.name}: {ps.reason} (no value; never 0 %).")
    return ScanSignals(out, notes)


def with_weak_peaks(signals: ScanSignals, weak: list[tuple[str, str, PeakArea]]) -> ScanSignals:
    """``signals`` with the areas of the weak (tracked) peaks added (round 1123g, "Include weak peaks"; off by default): ``weak`` =
    ``(phase key, phase name, area)``. A phase taking part gets them added; a phase not yet taking part takes part with them. Areas that
    are not positive are left out."""
    if not weak:
        return signals
    by_key: dict[str, list[tuple[str, PeakArea]]] = {}
    for key, name, a in weak:
        if math.isfinite(a.area) and a.area > 0:
            by_key.setdefault(key, []).append((name, a))
    if not by_key:
        return signals
    out: list[PhaseSignal] = []
    for p in signals.phases:
        extra = by_key.pop(p.key, [])
        if extra and not p.below_threshold:
            areas = [a for _n, a in extra]
            sig = _quad([p.sigma, *[a.sigma for a in areas]])
            p = PhaseSignal(p.key, p.name, p.area + float(sum(a.area for a in areas)), sig, p.peaks + tuple(a.two_theta for a in areas),
                            p.left_out, p.known, p.ambiguous, p.below_threshold)  # fmt: skip
        out.append(p)
    for key, extra in by_key.items():
        areas = [a for _n, a in extra]
        out.append(PhaseSignal(key, extra[0][0], float(sum(a.area for a in areas)), _quad([a.sigma for a in areas]),
                               tuple(a.two_theta for a in areas), 0, False))  # fmt: skip
    return ScanSignals(out, [*signals.notes, f"Weak (tracked) peaks included: {len(weak)} peak(s)."])


__all__ = [
    "HALF_WIDTH_FWHM", "LABEL", "MIN_HALF_POINTS", "MODES", "X_MODES", "PeakArea", "PhaseSignal", "ScanSignals", "peak_areas",
    "peak_windows", "phase_signals", "with_weak_peaks",
]  # fmt: skip
