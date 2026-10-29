"""Phase evolution (Phase 11d, redesigned in the consolidation run): how much of each reference phase is in each scan of a series.

Per scan the peaks are detected on the chosen data (prominence, then the counting-statistics test) and the ones near a reflection of
a phase are fitted with a pseudo-Voigt (``peaks.fit_peaks``). A phase reflection is

* **detected** when a fitted peak that passed the Poisson test lies within the tolerance of its calculated 2θ: its fitted area (with
  the fit's 1σ) is the amount of that phase in this scan;
* **overlapped** when, in addition, a reflection of ANOTHER phase lies within one FWHM of that peak: the area cannot be shared out, so
  none is assigned and the other phase is named;
* **not detected** otherwise: the area is 0 (never a negative or a noise-derived value).

Pure functions: no Panel, DuckDB or storage imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from kabal.core.xrd import peaks as pk
from kabal.core.xrd.phases import StickPattern

NORMALISATIONS = ("max", "first", "none")
NORMALISATION_LABELS = {
    "max": "relative to the largest positive area of each phase",
    "first": "relative to the first scan where the phase is detected",
    "none": "fitted area (counts · °)",
}
#: vertical axis title for each normalisation
Y_TITLES = {
    "max": "Relative area (largest of each phase = 1)",
    "first": "Relative area (first detection = 1)",
    "none": "Fitted area (counts · °)",
}

DETECTED = "detected"
NOT_DETECTED = "not_detected"
OVERLAPPED = "overlapped"
NO_DATA = "no_data"
OUT_OF_RANGE = "out_of_range"
#: A phase is followed through at most this many of its strongest reflections (the one detected in most scans is kept).
N_CANDIDATES = 3
#: Reflections weaker than this fraction of the phase's strongest in the scanned range are not candidates.
MIN_CANDIDATE_REL = 0.2
#: Reflections of OTHER phases weaker than this fraction of their strongest are ignored when looking for an overlap.
MIN_OVERLAP_REL = 0.1


@dataclass(frozen=True)
class Reflection:
    """The strongest calculated reflection of a phase inside a 2θ range."""

    two_theta: float
    d: float
    hkl: str
    intensity: float


def format_hkl(hkl: str) -> str:
    """``"1 0 4"`` -> ``{104}`` (single-digit indices run together, otherwise they stay separated); empty stays empty."""
    parts = hkl.split()
    if not parts:
        return ""
    joined = "".join(parts) if all(len(p) == 1 for p in parts) else " ".join(parts)
    return "{" + joined + "}"


def strongest_reflection(stick: StickPattern, two_theta_range: tuple[float, float] | None = None) -> Reflection | None:
    """The calculated reflection with the highest intensity (inside ``two_theta_range`` when given); ``None`` when there is none."""
    ranked = ranked_reflections(stick, two_theta_range, 1, 0.0)
    return ranked[0] if ranked else None


def ranked_reflections(
    stick: StickPattern,
    two_theta_range: tuple[float, float] | None = None,
    n: int = N_CANDIDATES,
    min_rel: float = MIN_CANDIDATE_REL,
) -> list[Reflection]:
    """Up to ``n`` reflections, strongest first, each at least ``min_rel`` of the strongest one inside the range."""
    tt = np.asarray(stick.two_theta, dtype=float)
    inten = np.asarray(stick.intensity, dtype=float)
    ok = np.isfinite(tt) & np.isfinite(inten)
    if two_theta_range is not None:
        ok &= (tt >= two_theta_range[0]) & (tt <= two_theta_range[1])
    if not ok.any():
        return []
    idx = np.flatnonzero(ok)
    idx = idx[np.argsort(-inten[idx], kind="stable")]
    top = float(inten[idx[0]])
    out = []
    for i in idx[:n]:
        if top > 0 and inten[i] < min_rel * top:
            break
        out.append(
            Reflection(float(tt[i]), float(stick.d[i]), stick.hkl[i] if i < len(stick.hkl) else "", float(inten[i]))
        )
    return out


def integrate_window(two_theta: np.ndarray, y: np.ndarray, center: float, width: float) -> float:
    """Area of ``y`` over ``center ± width/2`` above the line through the two window ends (counts · degrees).

    Returns NaN when the window is not covered by the data (fewer than 3 points inside, or a window end outside the pattern).
    """
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    lo, hi = center - width / 2.0, center + width / 2.0
    if tt.size < 3 or lo < tt[0] or hi > tt[-1]:
        return float("nan")
    m = (tt >= lo) & (tt <= hi)
    if m.sum() < 3:
        return float("nan")
    x, v = tt[m], yy[m]
    line = v[0] + (v[-1] - v[0]) * (x - x[0]) / (x[-1] - x[0])
    return float(np.trapezoid(v - line, x))


# ------------------------------------------------------------------------------------------------------ tracking a phase


@dataclass
class ScanInput:
    """One scan for :func:`track_phases`: the chosen data version (un-normalised) and the reference sticks on its 2θ axis.

    ``final`` is what peaks are detected on, ``corrected`` (baseline-corrected counts) what is fitted, ``raw`` gives the counting
    statistics. ``sticks`` has one entry per phase (``None`` where the phase could not be placed on this scan's axis)."""

    two_theta: np.ndarray
    final: np.ndarray
    corrected: np.ndarray
    raw: np.ndarray
    sticks: list[StickPattern | None]


@dataclass(frozen=True)
class PhasePoint:
    """What one scan says about one phase."""

    status: str  # DETECTED | NOT_DETECTED | OVERLAPPED | OUT_OF_RANGE | NO_DATA
    area: float = float("nan")  # counts · degrees: fitted area when detected, 0 when not detected, NaN otherwise
    area_err: float = float("nan")
    position: float = float("nan")  # fitted 2θ of the peak (detected / overlapped)
    fwhm: float = float("nan")
    overlapped_with: str = ""

    @property
    def weak(self) -> bool:
        """A detection whose uncertainty is as large as its area (the fit cannot tell the amount from zero)."""
        return self.status == DETECTED and bool(self.area_err >= self.area)


@dataclass
class PhaseSeries:
    """One phase through the series: the reflection followed and a :class:`PhasePoint` per scan."""

    name: str
    reflection: str  # e.g. "28.44° {111}"
    points: list[PhasePoint] = field(default_factory=list)


def _good_fit(f: pk.PeakFit) -> bool:
    return bool(
        f.converged
        and np.isfinite(f.position)
        and np.isfinite(f.area)
        and f.area > 0
        and np.isfinite(f.fwhm)
        and f.fwhm > 0
    )


def _reflection_key(d: float) -> float:
    """Identity of a reflection across scans: its d-spacing (independent of the wavelength a scan was measured with)."""
    return round(float(d), 3)


def _reflections_in_range(st: StickPattern | None, lo: float, hi: float) -> dict[float, Reflection]:
    """Every calculated reflection of a phase inside ``[lo, hi]`` (2θ), by :func:`_reflection_key`; the strongest wins a tie."""
    out: dict[float, Reflection] = {}
    if st is None:
        return out
    tt = np.asarray(st.two_theta, dtype=float)
    inten = np.asarray(st.intensity, dtype=float)
    for i in range(min(tt.size, inten.size, len(st.d))):
        if not (np.isfinite(tt[i]) and np.isfinite(inten[i]) and lo <= tt[i] <= hi):
            continue
        key = _reflection_key(st.d[i])
        if key not in out or inten[i] > out[key].intensity:
            out[key] = Reflection(float(tt[i]), float(st.d[i]), st.hkl[i] if i < len(st.hkl) else "", float(inten[i]))
    return out


def _candidates(per_scan: list[dict[float, Reflection]]) -> list[tuple[float, Reflection]]:
    """The reflections a phase may be followed through, chosen ONCE over all the scans (so a point means the same reflection in every
    scan): the strongest ones inside the 2θ range of any scan, at least ``MIN_CANDIDATE_REL`` of the strongest."""
    merged: dict[float, Reflection] = {}
    for refl in per_scan:
        for key, r in refl.items():
            if key not in merged or r.intensity > merged[key].intensity:
                merged[key] = r
    ranked = sorted(merged.items(), key=lambda kv: -kv[1].intensity)
    if not ranked:
        return []
    top = ranked[0][1].intensity
    out = []
    for key, r in ranked[:N_CANDIDATES]:
        if top > 0 and r.intensity < MIN_CANDIDATE_REL * top:
            break
        out.append((key, r))
    return out


def track_phases(
    scans: list[ScanInput], names: list[str], window_deg: float = 1.0, prominence: float = 0.02, min_distance: float = 0.2,
    poisson_k: float | None = pk.POISSON_K,
) -> list[PhaseSeries]:  # fmt: skip
    """Follow every phase through the scans (see the module text). ``window_deg`` is the fit window; a reflection is matched to a
    peak within ``window_deg / 2`` of its calculated 2θ. Every scan gets a point for every phase: a reflection outside a scan's 2θ
    range is ``OUT_OF_RANGE`` there, and a phase that could not be placed on a scan's axis (no wavelength) is ``NO_DATA``."""
    tol = window_deg / 2.0
    n_ph = len(names)
    ranges = [(float(sc.two_theta[0]), float(sc.two_theta[-1])) if sc.two_theta.size else (0.0, -1.0) for sc in scans]
    in_range = [
        [_reflections_in_range(st, lo, hi) for st in sc.sticks] for sc, (lo, hi) in zip(scans, ranges, strict=True)
    ]
    cands = [_candidates([in_range[s][p] for s in range(len(scans))]) for p in range(n_ph)]
    # per scan: for each phase, for each candidate -> (reflection followed in this scan, point)
    grid: list[list[list[tuple[Reflection, PhasePoint]]]] = []
    for s, sc in enumerate(scans):
        targets = [in_range[s][p][key].two_theta for p in range(n_ph) for key, _r in cands[p] if key in in_range[s][p]]
        fits: list[pk.PeakFit] = []
        if targets and sc.two_theta.size >= 5:
            found = pk.detect_peaks(sc.two_theta, sc.final, prominence, min_distance)
            kept = pk.poisson_filter(found, sc.corrected, sc.raw, poisson_k).kept
            near = sorted({p.two_theta for p in kept if any(abs(p.two_theta - t) <= tol for t in targets)})
            if near:
                sigma = np.sqrt(np.maximum(sc.raw, 1.0))
                fits = [
                    f
                    for f in pk.fit_peaks(sc.two_theta, sc.corrected, near, window_deg, "window", sigma)
                    if _good_fit(f)
                ]
        # reflections of every phase that could hide behind a fitted peak
        others: list[tuple[int, np.ndarray]] = []
        for p, st in enumerate(sc.sticks):
            if st is None or len(st.intensity) == 0:
                others.append((p, np.array([])))
                continue
            inten = np.asarray(st.intensity, dtype=float)
            top = float(inten.max()) if inten.size else 0.0
            sel = inten >= MIN_OVERLAP_REL * top if top > 0 else np.zeros(inten.shape, dtype=bool)
            others.append((p, np.asarray(st.two_theta, dtype=float)[sel]))
        per_phase: list[list[tuple[Reflection, PhasePoint]]] = []
        for p in range(n_ph):
            row: list[tuple[Reflection, PhasePoint]] = []
            for key, pool_refl in cands[p]:
                if sc.sticks[p] is None:
                    row.append((pool_refl, PhasePoint(NO_DATA)))
                    continue
                refl = in_range[s][p].get(key)
                if refl is None:
                    row.append((pool_refl, PhasePoint(OUT_OF_RANGE)))
                    continue
                match = min(
                    (f for f in fits if abs(f.position - refl.two_theta) <= tol),
                    key=lambda f, r=refl: abs(f.position - r.two_theta),
                    default=None,
                )
                if match is None:
                    row.append((refl, PhasePoint(NOT_DETECTED, 0.0, 0.0)))
                    continue
                hit = next(
                    (
                        names[q]
                        for q, pos in others
                        if q != p and pos.size and bool(np.any(np.abs(pos - match.position) < match.fwhm))
                    ),
                    "",
                )
                if hit:
                    row.append(
                        (refl, PhasePoint(OVERLAPPED, float("nan"), float("nan"), match.position, match.fwhm, hit))
                    )
                else:
                    row.append((refl, PhasePoint(DETECTED, match.area, match.area_err, match.position, match.fwhm)))
            per_phase.append(row)
        grid.append(per_phase)
    out: list[PhaseSeries] = []
    for p in range(n_ph):
        if not cands[p]:
            out.append(PhaseSeries(names[p], "", [PhasePoint(NO_DATA) for _ in scans]))
            continue

        def score(k: int, p: int = p) -> tuple[int, int]:
            n_det = sum(1 for g in grid if g[p][k][1].status == DETECTED)
            n_ovl = sum(1 for g in grid if g[p][k][1].status == OVERLAPPED)
            return (
                n_det,
                -n_ovl,
            )  # most detections first, then the fewest overlaps; a tie keeps the stronger reflection

        best = max(range(len(cands[p])), key=lambda k: (score(k), -k))
        first = cands[p][best][1]
        label = f"{first.two_theta:.2f}°" + (f" {format_hkl(first.hkl)}" if first.hkl else "")
        out.append(PhaseSeries(names[p], label, [g[p][best][1] for g in grid]))
    return out


# ---------------------------------------------------------------------------------------------------------- normalising


def normalise_reference(values: list[float], mode: str) -> float | None:
    """The divisor that puts one phase's areas on a common scale (``None`` when there is none, or for ``none``).

    ``max``: the largest POSITIVE value; ``first``: the first positive value."""
    if mode not in NORMALISATIONS:
        raise ValueError(f"Unknown normalisation '{mode}' (use one of {NORMALISATIONS}).")
    arr = np.asarray(values, dtype=float)
    pos = arr[np.isfinite(arr) & (arr > 0)]
    if mode == "none" or pos.size == 0:
        return None
    return float(pos.max()) if mode == "max" else float(pos[0])


def normalise_series(values: list[float], mode: str) -> list[float]:
    """Put one phase's areas on a common scale: ``max`` (largest positive = 1), ``first`` (first positive = 1) or ``none``."""
    ref = normalise_reference(values, mode)
    arr = np.asarray(values, dtype=float)
    if ref is None:
        return [float(v) for v in arr]
    return [float(v / ref) for v in arr]


#: The electrochemical state of an ex-situ scan, set by the user (``scan.meta["state"]``): where the sample was taken from.
STATES = ("charged", "discharged", "pristine", "unknown")
STATE_LABELS = {"charged": "Charged", "discharged": "Discharged", "pristine": "Pristine", "unknown": "Unknown"}
_LEG_OF_STATE = {"charged": "charge", "discharged": "discharge", "pristine": "pristine"}


def state_of(meta: dict[str, object] | None) -> str:
    """The state stored in a scan's metadata (``unknown`` when none; the older ``leg`` key, ``charge`` / ``discharge``, still counts)."""
    meta = meta or {}
    state = meta.get("state")
    if state in STATES:
        return str(state)
    legacy = {"charge": "charged", "discharge": "discharged"}.get(str(meta.get("leg")))
    return legacy or "unknown"


def leg_of_state(state: str) -> str:
    """The branch a state puts a scan on: ``charge`` / ``discharge`` / ``pristine`` (a start point: marker only), else ``""``."""
    return _LEG_OF_STATE.get(state, "")


def legs_from_potentials(potentials: list[float]) -> list[str]:
    """``"charge"`` (potential rising towards the next scan), ``"discharge"`` (falling) or ``""`` (unknown / flat) per scan, in the
    order given; the last scan takes the direction of the step before it. Inferred from the potentials only."""
    e = np.asarray(potentials, dtype=float)
    out = [""] * e.size
    for i in range(e.size):
        j = i + 1 if i + 1 < e.size else i - 1
        if j < 0 or j >= e.size or not (np.isfinite(e[i]) and np.isfinite(e[j])):
            continue
        d = (e[j] - e[i]) if j > i else (e[i] - e[j])
        out[i] = "charge" if d > 1e-9 else ("discharge" if d < -1e-9 else "")
    return out
