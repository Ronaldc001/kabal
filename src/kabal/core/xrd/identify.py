"""Identify peaks against reference phases (XRD Part 4, 2026-11-19; plan section C, extended for composite samples).

Pure numpy: no UI, no storage. The caller detects the peaks of a processed pattern and gives the reflections of every checked reference
(a CIF phase or a measured reference spectrum) on the scan's wavelength.

Matching is done in **Q** (Å⁻¹), so Cu and Mo scans agree: the tolerance is typed in degrees 2θ *for Cu Kα1* (default ±0.15°) and turned
into a Q window at each reflection, ``ΔQ = (4π / λ_Cu) · cos θ_Cu · Δ(2θ)/2``. An optional global zero shift (degrees 2θ of the scan) is
subtracted from the observed positions first.

Phase score (composite samples hold many phases):

1. **coverage**: of the ``k`` strongest expected reflections inside the measured range, how many have a peak; up to ``allow_missing``
   misses (preferred orientation) cost half;
2. **coherent shift**: the matched reflections of a real phase move together: the spread of their Δd/d is compared with the tolerance
   (a single line cannot be tested: neutral 0.5; the test counts fully from 4 lines, a third with 2); the mean Δd/d is reported as the
   implied (isotropic) lattice change. A sample-height / zero offset also moves the lines (by a constant Δ2θ, not a constant Δd/d):
   check the zero shift before reading Δd/d as a lattice change;
3. **known phases first**: phases marked "known present" take their peaks first; the other phases are matched only on the remaining peaks;
4. **exclusivity**: a peak matched by several phases counts ``1 / n`` for each, and is marked ambiguous;
5. **intensity agreement**: observed vs expected relative heights of the matched lines; low weight and switchable (preferred orientation).

``score = (0.6 · coverage + 0.3 · shift + w_I · intensity) / (0.9 + w_I)`` (``w_I`` = 0.1, 0 when off or not testable). A positional
match is a hint, not proof: the caller says so wherever scores are shown.

What is DRAWN (round 1123d) does not follow the claiming of rules 3–4: every phase with a reflection within the tolerance of a peak is on
that peak (:attr:`PeakLabel.phases`, every phase, in rank order), so a second phase is never hidden because a known phase claimed the
peak first or because shared peaks lowered its score. A peak with several phases is ambiguous; :attr:`PeakLabel.matches` gives each
candidate's Δ2θ and score (the hover). ``score`` / ``shown`` / :attr:`PhaseScore.matches` (the table, the semi-quantification) keep the
claiming rules; ``shown`` is "likely present" (score at or above the threshold, known, or chosen by the user).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

#: Cu Kα1 (Å): the tolerance is typed in degrees 2θ for this wavelength and converted to Q
CU_KA1 = 1.540598
DEFAULT_TOLERANCE_DEG = 0.15
DEFAULT_K = 5
DEFAULT_THRESHOLD = 0.5
INTENSITY_WEIGHT = 0.1
W_COVERAGE, W_SHIFT = 0.6, 0.3
#: one symbol per phase, in the order of the checked references (the colour comes from the same position)
PHASE_SYMBOLS = ("circle", "triangle-up", "square", "diamond", "star", "pentagon", "hexagon", "triangle-down", "cross", "x")
CAVEAT = "A positional match is a hint, not proof: confirm a phase with its full pattern (and chemistry)."


@dataclass(frozen=True)
class ObservedPeak:
    """A detected peak: its 2θ (degrees, as measured) and its height in the plotted pattern; round 1123h: its prominence in local
    noise σ and its FWHM (degrees) when the detection measured them (the hover of its marker)."""

    two_theta: float
    height: float
    significance: float | None = None
    fwhm: float | None = None


@dataclass(frozen=True)
class PhaseInput:
    """The reflections of one reference on the scan's wavelength (``two_theta`` degrees, ``d`` Å, relative ``intensity`` 0–100)."""

    key: str
    name: str
    two_theta: np.ndarray
    d: np.ndarray
    intensity: np.ndarray
    hkl: list[str]
    known: bool = False


@dataclass(frozen=True)
class IdentifySettings:
    tolerance_deg: float = DEFAULT_TOLERANCE_DEG  # ±, degrees 2θ for Cu Kα1 (converted to Q)
    zero_shift_deg: float = 0.0  # subtracted from the observed 2θ
    k_strongest: int = DEFAULT_K
    allow_missing: int | None = None  # None: 2 when k >= 5, 1 when k >= 3, else 0
    use_intensity: bool = True
    threshold: float = DEFAULT_THRESHOLD  # phases at or above it get symbols
    shown: tuple[str, ...] = ()  # phases the user chose to show whatever their score

    def allowed_missing(self, k: int) -> int:
        if self.allow_missing is not None:
            return max(0, int(self.allow_missing))
        return 2 if k >= 5 else (1 if k >= 3 else 0)


@dataclass(frozen=True)
class Match:
    """One observed peak explained by one reflection of one phase."""

    phase: str  # key
    phase_name: str
    peak: int  # index into the observed peaks
    two_theta_obs: float  # as measured
    two_theta_ref: float  # the reflection on the scan's wavelength, plus the zero shift (where it should be observed)
    delta: float  # obs − ref, degrees 2θ
    hkl: str
    d_obs: float
    d_ref: float
    weight: float  # 1 / number of phases claiming the peak
    ambiguous: bool


@dataclass
class PhaseScore:
    key: str
    name: str
    score: float
    found: int
    k: int
    missing: list[float]  # 2θ of the strongest expected reflections without a peak
    strain_mean: float | None  # mean Δd/d of the matched reflections (implied lattice change), None without matches
    strain_sd: float | None
    shift_score: float
    intensity_score: float | None
    coverage: float
    known: bool
    shown: bool
    matches: list[Match] = field(default_factory=list)
    #: 1123d: the peaks with a reflection of this phase within the tolerance, whatever the claiming (0 = it draws nothing)
    peaks_near: int = 0

    def summary(self) -> str:
        parts = [f"{self.found} of {self.k} strongest found"]
        if self.strain_mean is not None and len({m.peak for m in self.matches}) >= 2:
            sign = "expanded" if self.strain_mean > 0 else "contracted"
            parts.append(f"Δd/d {self.strain_mean * 100:+.2f} % ({sign}, spread {100 * (self.strain_sd or 0):.2f} %)")
        if self.intensity_score is not None:
            parts.append(f"intensity {self.intensity_score:.2f}")
        return " · ".join(parts)


@dataclass(frozen=True)
class Candidate:
    """One phase with a reflection within the tolerance of a peak (round 1123d): Δ2θ = observed − reference (degrees), its score."""

    key: str
    name: str
    delta: float
    score: float
    hkl: str = ""


@dataclass
class PeakLabel:
    """What is drawn on one observed peak (round 1123d): every phase with a reflection within the tolerance (several = ambiguous,
    their symbols side by side), and each candidate's Δ2θ and score for the hover."""

    peak: int
    two_theta: float
    phases: list[str]  # keys of every phase within the tolerance of this peak, in rank order
    candidates: list[str]  # their names (the hover)
    ambiguous: bool
    matches: list[Candidate] = field(default_factory=list)


@dataclass
class Identification:
    peaks: list[ObservedPeak]
    phases: list[PhaseScore]  # ranked: known first, then by score
    labels: list[PeakLabel]
    settings: IdentifySettings
    wavelength: float
    notes: list[str] = field(default_factory=list)
    #: round 1123g: the weak peaks tracked into this scan from the other scans (``core.xrd.tracking.WeakPeak``); never scored
    weak: list = field(default_factory=list)

    @property
    def unmatched(self) -> list[int]:
        """The peaks no phase explains within the tolerance (the "?" peaks)."""
        return [lab.peak for lab in self.labels if not lab.phases]

    def label_of(self, peak: int) -> PeakLabel | None:
        return next((lab for lab in self.labels if lab.peak == peak), None)


def q_of(two_theta: np.ndarray | float, wavelength: float) -> np.ndarray:
    return 4.0 * np.pi * np.sin(np.radians(np.asarray(two_theta, dtype=float)) / 2.0) / float(wavelength)


def q_tolerance(q_ref: np.ndarray | float, tolerance_deg: float) -> np.ndarray:
    """The Q window (Å⁻¹) of ±``tolerance_deg`` (degrees 2θ for Cu Kα1) at each reflection ``q_ref``."""
    s = np.clip(np.asarray(q_ref, dtype=float) * CU_KA1 / (4.0 * np.pi), 0.0, 0.999)
    cos_theta = np.maximum(np.sqrt(1.0 - s**2), 0.1)  # beyond the Cu range: a floor, never a zero window
    return 4.0 * np.pi / CU_KA1 * cos_theta * np.radians(float(tolerance_deg)) / 2.0


def _match_phase(phase: PhaseInput, q_obs: np.ndarray, available: np.ndarray, tol_deg: float) -> dict[int, int]:
    """``{reflection index: peak index}``: each reflection to the nearest available peak inside its Q window."""
    out: dict[int, int] = {}
    if not available.any():
        return out
    q_ref = 2.0 * np.pi / np.asarray(phase.d, dtype=float)
    tol = q_tolerance(q_ref, tol_deg)
    idx = np.flatnonzero(available)
    for r, (qr, tq) in enumerate(zip(q_ref, tol, strict=True)):
        if not math.isfinite(qr):
            continue
        diff = np.abs(q_obs[idx] - qr)
        j = int(np.argmin(diff))
        if diff[j] <= tq:
            out[r] = int(idx[j])
    return out


def identify(
    peaks: list[ObservedPeak],
    phases: list[PhaseInput],
    wavelength: float,
    two_theta_range: tuple[float, float],
    settings: IdentifySettings | None = None,
) -> Identification:
    """Score every phase against the observed peaks and say which phases sit on which peak (see the module docstring)."""
    st = settings or IdentifySettings()
    if st.tolerance_deg <= 0:
        raise ValueError("The matching tolerance must be positive.")
    if not wavelength or wavelength <= 0:
        raise ValueError("Identifying peaks needs the X-ray wavelength of the scan.")
    n = len(peaks)
    tt_obs = np.array([p.two_theta for p in peaks], dtype=float)
    q_obs = q_of(tt_obs - st.zero_shift_deg, wavelength) if n else np.zeros(0)
    lo, hi = float(two_theta_range[0]), float(two_theta_range[1])
    all_peaks = np.ones(n, dtype=bool)
    # 3) known phases first: they claim their peaks; the others see only the rest
    known = [ph for ph in phases if ph.known]
    others = [ph for ph in phases if not ph.known]
    assign: dict[str, dict[int, int]] = {}
    for ph in known:
        assign[ph.key] = _match_phase(ph, q_obs, all_peaks, st.tolerance_deg)
    claimed_by_known = np.zeros(n, dtype=bool)
    for ph in known:
        for p in assign[ph.key].values():
            claimed_by_known[p] = True
    remaining = ~claimed_by_known
    for ph in others:
        assign[ph.key] = _match_phase(ph, q_obs, remaining, st.tolerance_deg)
    # every phase near each peak, whatever was claimed first (what is drawn and the hover; 1123d): its closest reflection there
    near: list[list[str]] = [[] for _ in range(n)]
    free: dict[str, dict[int, tuple[float, str]]] = {}  # phase key -> {peak: (Δ2θ, hkl)}
    for ph in phases:
        tt_ref_all = np.asarray(ph.two_theta, dtype=float)
        best: dict[int, tuple[float, str]] = {}
        for r, p in _match_phase(ph, q_obs, all_peaks, st.tolerance_deg).items():
            delta = float(tt_obs[p] - (tt_ref_all[r] + st.zero_shift_deg))
            if p not in best or abs(delta) < abs(best[p][0]):
                best[p] = (delta, ph.hkl[r] if r < len(ph.hkl) else "")
        free[ph.key] = best
        for p in best:
            near[p].append(ph.name)
    # 4) exclusivity: how many phases (of the same group) claim each peak
    claims = np.zeros(n, dtype=int)
    for ph in phases:
        for p in set(assign[ph.key].values()):
            claims[p] += 1
    scores: list[PhaseScore] = []
    for ph in phases:
        a = assign[ph.key]
        tt_ref = np.asarray(ph.two_theta, dtype=float)
        inside = np.flatnonzero((tt_ref + st.zero_shift_deg >= lo) & (tt_ref + st.zero_shift_deg <= hi))
        strongest = inside[np.argsort(-np.asarray(ph.intensity, dtype=float)[inside], kind="stable")][: max(1, int(st.k_strongest))]
        k = int(strongest.size)
        matches: list[Match] = []
        for r, p in sorted(a.items(), key=lambda kv: kv[1]):
            d_obs = float(2.0 * np.pi / q_obs[p])
            ref_obs_tt = float(tt_ref[r] + st.zero_shift_deg)
            matches.append(Match(
                ph.key, ph.name, p, float(tt_obs[p]), ref_obs_tt, float(tt_obs[p] - ref_obs_tt), ph.hkl[r] if r < len(ph.hkl) else "",
                d_obs, float(ph.d[r]), 1.0 / max(1, int(claims[p])), bool(claims[p] > 1 or len(near[p]) > 1),
            ))  # fmt: skip
        # 1) + 4) coverage of the k strongest, each found line weighted by its exclusivity; tolerated misses cost half
        found_w, found, missing = 0.0, 0, []
        for r in strongest:
            p = a.get(int(r))
            if p is None:
                missing.append(float(tt_ref[r] + st.zero_shift_deg))
            else:
                found += 1
                found_w += 1.0 / max(1, int(claims[p]))
        allowed = st.allowed_missing(k)
        denom = k - 0.5 * min(len(missing), allowed) if k else 1.0
        coverage = min(1.0, found_w / denom) if k and denom > 0 else 0.0
        # 2) coherent shift
        strains = np.array([(m.d_obs - m.d_ref) / m.d_ref for m in matches]) if matches else np.zeros(0)
        uniq = {m.peak for m in matches}
        if len(uniq) >= 2:
            q_ref = 2.0 * np.pi / np.array([m.d_ref for m in matches])
            rel_tol = float(np.median(q_tolerance(q_ref, st.tolerance_deg) / q_ref))
            sd = float(np.std(strains))
            raw_shift = float(math.exp(-((sd / max(0.5 * rel_tol, 1e-12)) ** 2)))
            # two lines always agree a little: the test gains weight with the number of lines (full from 4 lines on)
            shift_score = 0.5 + (raw_shift - 0.5) * min(1.0, (len(uniq) - 1) / 3.0)
        else:
            sd = float(np.std(strains)) if strains.size else None  # type: ignore[assignment]
            shift_score = 0.5  # one line: the shift cannot be tested
        strain_mean = float(np.mean(strains)) if strains.size else None
        # 5) intensity agreement (low weight, switchable)
        inten: float | None = None
        if st.use_intensity and len(uniq) >= 2:
            obs_h = np.array([max(peaks[m.peak].height, 0.0) for m in matches])
            exp_i = np.array([float(ph.intensity[r]) for r, _p in sorted(a.items(), key=lambda kv: kv[1])])
            if obs_h.max() > 0 and exp_i.max() > 0:
                inten = float(np.clip(1.0 - np.mean(np.abs(obs_h / obs_h.max() - exp_i / exp_i.max())), 0.0, 1.0))
        w_i = INTENSITY_WEIGHT if inten is not None else 0.0
        score = 0.0 if found == 0 else (W_COVERAGE * coverage + W_SHIFT * shift_score + w_i * (inten or 0.0)) / (W_COVERAGE + W_SHIFT + w_i)
        scores.append(PhaseScore(
            ph.key, ph.name, float(score), found, k, missing, strain_mean, sd, shift_score, inten, coverage, ph.known, False, matches,
        ))  # fmt: skip
    for s in scores:
        s.shown = s.known or s.key in st.shown or (s.score >= st.threshold and s.found > 0)
    ranked = sorted(scores, key=lambda s: (not s.known, -s.score, -s.found, s.name))
    labels: list[PeakLabel] = []  # what is drawn: every phase near the peak, not only the shown ("likely present") ones (1123d)
    for p in range(n):
        cands = [Candidate(s.key, s.name, free[s.key][p][0], s.score, free[s.key][p][1]) for s in ranked if p in free.get(s.key, {})]
        on = [c.key for c in cands]
        labels.append(PeakLabel(p, float(tt_obs[p]), on, [c.name for c in cands], len(on) > 1, cands))
    for s in scores:
        s.peaks_near = sum(1 for p in range(n) if p in free.get(s.key, {}))
    notes = []
    if st.zero_shift_deg:
        notes.append(f"Observed positions corrected by a zero shift of {st.zero_shift_deg:+.3f}° 2θ.")
    return Identification(list(peaks), ranked, labels, st, float(wavelength), notes)


def estimate_zero_shift(peaks: list[ObservedPeak], phases: list[PhaseInput], wavelength: float, tolerance_deg: float = 0.3) -> float | None:
    """The median Δ2θ (observed − reference) of the known phases' matched reflections, with a wide tolerance: a hint for the zero shift.
    None when no known phase matches."""
    known = [ph for ph in phases if ph.known]
    if not known or not peaks:
        return None
    tt_obs = np.array([p.two_theta for p in peaks], dtype=float)
    q_obs = q_of(tt_obs, wavelength)
    deltas: list[float] = []
    for ph in known:
        for r, p in _match_phase(ph, q_obs, np.ones(len(peaks), dtype=bool), tolerance_deg).items():
            deltas.append(float(tt_obs[p] - float(ph.two_theta[r])))
    return float(np.median(deltas)) if deltas else None


def candidate_text(c: Candidate) -> str:
    """``LPSCl (Δ2θ +0.012°, score 0.84)``: one candidate of an ambiguous peak (hover and table, round 1123d)."""
    return f"{c.name} (Δ2θ {c.delta:+.3f}°, score {c.score:.2f})"


def ambiguous_note(label: PeakLabel | None) -> str:
    """The table's flag of a peak within the tolerance of several phases: "ambiguous: A (Δ2θ …), B (Δ2θ …)"; empty otherwise."""
    if label is None or len(label.matches) < 2:
        return ""
    return "ambiguous: " + "; ".join(candidate_text(c) for c in label.matches)


#: the table's note for a phase with no matched peak in the scan (round 1123d)
NO_MATCH = "no match"


def match_rows(ident: Identification) -> list[dict[str, object]]:
    """The table of matches (one row per phase on a peak, by the claiming rules; then the unmatched peaks; then one "no match" row
    per phase without any matched peak): 2θ obs, 2θ ref, Δ, hkl, phase, score and a ``note`` (1123d: the candidates of an ambiguous
    peak, or "no match")."""
    score = {s.key: s for s in ident.phases}
    rows: list[dict[str, object]] = []
    for s in ident.phases:
        for m in s.matches:
            note = ambiguous_note(ident.label_of(m.peak))
            rows.append({
                "two_theta_obs": round(m.two_theta_obs, 4), "two_theta_ref": round(m.two_theta_ref, 4), "delta": round(m.delta, 4),
                "hkl": m.hkl, "phase": m.phase_name, "score": round(score[m.phase].score, 3), "ambiguous": bool(m.ambiguous or note),
                "shown": score[m.phase].shown, "known": score[m.phase].known, "note": note,
            })  # fmt: skip
    for p in ident.unmatched:
        rows.append({"two_theta_obs": round(ident.peaks[p].two_theta, 4), "two_theta_ref": None, "delta": None, "hkl": "", "phase": "?",
                     "score": None, "ambiguous": False, "shown": True, "known": False, "note": ""})  # fmt: skip
    rows.sort(key=lambda r: (float(r["two_theta_obs"]), str(r["phase"])))  # type: ignore[arg-type]
    for s in ident.phases:
        if not s.matches:
            why = NO_MATCH if not s.peaks_near else f"{NO_MATCH} (its peaks near a reflection went to the known phases)"
            rows.append({"two_theta_obs": None, "two_theta_ref": None, "delta": None, "hkl": "", "phase": s.name, "score": round(s.score, 3),
                         "ambiguous": False, "shown": s.shown, "known": s.known, "note": why})  # fmt: skip
    return rows


def rows_to_csv(rows: list[dict[str, object]], header_lines: list[str] | None = None) -> str:
    """CSV text of :func:`match_rows`, with ``#`` header lines (scan, wavelength, settings, the caveat)."""
    cols = ["two_theta_obs", "two_theta_ref", "delta", "hkl", "phase", "score", "ambiguous", "shown", "known", "note"]
    lines = [f"# {h}" for h in (header_lines or [])]
    lines.append(f"# {CAVEAT}")
    lines.append(",".join(cols))
    for r in rows:
        vals = []
        for c in cols:
            v = r.get(c)
            text = "" if v is None else str(v)
            vals.append(f'"{text}"' if ("," in text or '"' in text) else text)
        lines.append(",".join(vals))
    return "\n".join(lines) + "\n"


__all__ = [
    "CAVEAT", "CU_KA1", "DEFAULT_K", "DEFAULT_THRESHOLD", "DEFAULT_TOLERANCE_DEG", "NO_MATCH", "PHASE_SYMBOLS", "Candidate",
    "Identification", "IdentifySettings", "Match", "ObservedPeak", "PeakLabel", "PhaseInput", "PhaseScore", "ambiguous_note",
    "candidate_text", "estimate_zero_shift", "identify", "match_rows", "q_of", "q_tolerance", "rows_to_csv",
]  # fmt: skip
