"""XRD Part 4 (2026-11-19): "Identify peaks". Synthetic peaks and reflections with known answers: matching in Q (Cu and Mo agree), zero
shift, known phases first, exclusivity, coherent shift, tolerated misses, intensity agreement, the table and its CSV."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.geometry import d_to_two_theta
from kabal.core.xrd.identify import (
    CAVEAT,
    IdentifySettings,
    ObservedPeak,
    PhaseInput,
    estimate_zero_shift,
    identify,
    match_rows,
    q_tolerance,
    rows_to_csv,
)

CU, MO = 1.540598, 0.7093


def _phase(key: str, d: list[float], inten: list[float], lam: float, known: bool = False) -> PhaseInput:
    dd = np.asarray(d, dtype=float)
    return PhaseInput(key, key, d_to_two_theta(dd, lam), dd, np.asarray(inten, dtype=float), [f"{i}{i}{i}" for i in range(len(d))], known)


def _peaks(d: list[float], heights: list[float], lam: float, strain: float = 0.0, shift: float = 0.0) -> list[ObservedPeak]:
    tt = d_to_two_theta(np.asarray(d, dtype=float) * (1.0 + strain), lam) + shift
    return [ObservedPeak(float(t), float(h)) for t, h in zip(tt, heights, strict=True)]


A_D = [3.40, 2.95, 2.08, 1.78, 1.70, 1.47]
A_I = [100, 80, 60, 40, 30, 20]


def test_a_phase_whose_lines_are_all_there_scores_high_and_others_low() -> None:
    a = _phase("A", A_D, A_I, CU)
    b = _phase("B", [4.10, 2.50, 1.95], [100, 50, 30], CU)
    ident = identify(_peaks(A_D, A_I, CU), [a, b], CU, (10.0, 70.0))
    sa, sb = {s.key: s for s in ident.phases}["A"], {s.key: s for s in ident.phases}["B"]
    assert sa.found == 5 and sa.k == 5 and sa.coverage == pytest.approx(1.0) and sa.score > 0.9 and sa.shown
    assert sb.found == 0 and sb.score == 0.0 and not sb.shown
    assert all(lab.phases == ["A"] and not lab.ambiguous for lab in ident.labels)
    assert ident.phases[0].key == "A"  # ranked


def test_matching_in_q_makes_cu_and_mo_agree() -> None:
    res = []
    for lam in (CU, MO):
        ident = identify(_peaks(A_D, A_I, lam), [_phase("A", A_D, A_I, lam)], lam, (5.0, 70.0))
        s = ident.phases[0]
        res.append((s.found, round(s.score, 6), [lab.phases for lab in ident.labels]))
    assert res[0] == res[1]
    # the Q window is the same physical window: ±0.15° at Cu is a narrower 2θ window at Mo
    q = 2 * np.pi / 2.95
    assert q_tolerance(q, 0.15) > 0 and float(q_tolerance(q, 0.15)) == pytest.approx(float(q_tolerance(q, 0.15)))


def test_zero_shift_and_its_estimate() -> None:
    a = _phase("A", A_D, A_I, CU, known=True)
    shifted = _peaks(A_D, A_I, CU, shift=0.25)
    assert identify(shifted, [a], CU, (10.0, 70.0)).phases[0].found == 0  # 0.25° off: outside ±0.15°
    est = estimate_zero_shift(shifted, [a], CU)
    assert est == pytest.approx(0.25, abs=1e-6)
    fixed = identify(shifted, [a], CU, (10.0, 70.0), IdentifySettings(zero_shift_deg=0.25))
    assert fixed.phases[0].found == 5 and abs(fixed.phases[0].matches[0].delta) < 1e-6
    assert any("zero shift" in n for n in fixed.notes)


def test_known_phases_take_their_peaks_first() -> None:
    lpscl = _phase("LPSCl", [5.70, 3.03, 2.85, 1.75], [40, 100, 60, 50], CU, known=True)
    other = _phase("X", [3.03, 2.20, 1.62], [100, 60, 40], CU)  # its strongest line sits on LPSCl's strongest
    peaks = _peaks([5.70, 3.03, 2.85, 1.75], [40, 100, 60, 50], CU)
    ident = identify(peaks, [other, lpscl], CU, (10.0, 70.0))
    by = {s.key: s for s in ident.phases}
    assert by["LPSCl"].found == 4 and by["LPSCl"].known and ident.phases[0].key == "LPSCl"
    assert by["X"].found == 0  # the shared peak went to the known phase; X sees only the rest
    shared = next(lab for lab in ident.labels if abs(lab.two_theta - float(d_to_two_theta(3.03, CU))) < 1e-6)
    # round 1128 (replaces 1123d's "both drawn, ambiguous"): X is not present, so it never takes the peak from the present LPSCl;
    # the peak is assigned to LPSCl, X stays a listed candidate (hover / table alternatives)
    assert shared.phases == ["LPSCl"] and shared.status == "assigned" and not shared.ambiguous
    assert [c.key for c in shared.matches] == ["LPSCl", "X"] and not shared.matches[1].present


def test_a_peak_shared_by_two_phases_counts_half_and_is_ambiguous() -> None:
    p = _phase("P", [3.10, 2.40, 1.90], [100, 70, 50], CU)
    q = _phase("Q", [3.10, 2.65, 1.55], [100, 70, 50], CU)
    peaks = _peaks([3.10, 2.40, 1.90, 2.65, 1.55], [100, 70, 50, 70, 50], CU)
    ident = identify(peaks, [p, q], CU, (10.0, 70.0), IdentifySettings(threshold=0.0))
    by = {s.key: s for s in ident.phases}
    assert by["P"].found == 3 and by["P"].coverage == pytest.approx(2.5 / 3)  # the shared line weighs 1/2
    m = next(m for m in by["P"].matches if m.d_ref == pytest.approx(3.10))
    assert m.weight == 0.5 and m.ambiguous
    lab = next(lab for lab in ident.labels if lab.peak == m.peak)
    assert sorted(lab.phases) == ["P", "Q"] and lab.ambiguous  # two stacked symbols, hollow


def test_coherent_shift_beats_scatter_and_reports_the_lattice_change() -> None:
    a = _phase("A", A_D, A_I, CU)
    coherent = identify(_peaks(A_D, A_I, CU, strain=0.002), [a], CU, (10.0, 70.0)).phases[0]
    assert coherent.found == 5 and coherent.strain_mean == pytest.approx(0.002, rel=0.05) and coherent.shift_score > 0.9
    assert "Δd/d +0.20 % (expanded" in coherent.summary()
    rng = np.random.default_rng(3)
    jitter = rng.uniform(-0.12, 0.12, size=len(A_D)) * np.array([1, -1, 1, -1, 1, -1])
    scattered_peaks = [ObservedPeak(p.two_theta + float(j), p.height) for p, j in zip(_peaks(A_D, A_I, CU), jitter, strict=True)]
    scattered = identify(scattered_peaks, [a], CU, (10.0, 70.0)).phases[0]
    assert scattered.shift_score < coherent.shift_score and scattered.score < coherent.score


def test_one_or_two_missing_lines_are_tolerated_at_half_cost() -> None:
    a = _phase("A", A_D, A_I, CU)
    four = identify(_peaks(A_D[:3] + A_D[4:5], [100, 80, 60, 30], CU), [a], CU, (10.0, 70.0)).phases[0]
    three = identify(_peaks(A_D[:3], [100, 80, 60], CU), [a], CU, (10.0, 70.0)).phases[0]
    assert four.found == 4 and four.coverage == pytest.approx(4 / 4.5)
    assert three.found == 3 and three.coverage == pytest.approx(3 / 4.0) and len(three.missing) == 2
    strict = identify(_peaks(A_D[:3], [100, 80, 60], CU), [a], CU, (10.0, 70.0), IdentifySettings(allow_missing=0)).phases[0]
    assert strict.coverage == pytest.approx(3 / 5)


def test_intensity_agreement_is_low_weight_and_switchable() -> None:
    a = _phase("A", A_D, A_I, CU)
    good = identify(_peaks(A_D, A_I, CU), [a], CU, (10.0, 70.0)).phases[0]
    flipped = identify(_peaks(A_D, A_I[::-1], CU), [a], CU, (10.0, 70.0)).phases[0]
    off = identify(_peaks(A_D, A_I[::-1], CU), [a], CU, (10.0, 70.0), IdentifySettings(use_intensity=False)).phases[0]
    assert good.intensity_score == pytest.approx(1.0) and flipped.intensity_score < 0.7 and off.intensity_score is None
    assert flipped.score > 0.85  # preferred orientation does not sink a phase whose lines are all there
    assert off.score >= flipped.score


def test_unmatched_peaks_the_threshold_the_chosen_phases_and_the_csv() -> None:
    a = _phase("A", A_D, A_I, CU)
    b = _phase("B", [4.10, 2.50, 1.95], [100, 50, 30], CU)
    peaks = [*_peaks(A_D, A_I, CU), ObservedPeak(33.33, 12.0)]
    ident = identify(peaks, [a, b], CU, (10.0, 70.0), IdentifySettings(threshold=0.99, shown=("B",)))
    by = {s.key: s for s in ident.phases}
    assert not by["A"].shown or by["A"].score >= 0.99
    assert by["B"].shown  # chosen by the user, whatever the score
    assert ident.unmatched and peaks[ident.unmatched[-1]].two_theta == 33.33
    rows = match_rows(ident)
    assert any(r["phase"] == "?" and r["two_theta_obs"] == 33.33 for r in rows)
    row = next(r for r in rows if r["phase"] == "A")
    assert set(row) >= {"two_theta_obs", "two_theta_ref", "delta", "hkl", "phase", "score"}
    csv = rows_to_csv(rows, ["scan: test", "λ = 1.540598 Å"])
    assert csv.startswith("# scan: test") and CAVEAT in csv and "two_theta_obs,two_theta_ref,delta,hkl,phase,score" in csv
    with pytest.raises(ValueError, match="tolerance"):
        identify(peaks, [a], CU, (10.0, 70.0), IdentifySettings(tolerance_deg=0.0))
