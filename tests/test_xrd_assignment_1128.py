"""Round 1128 (xrd-ux, part 2): which phase a peak goes to when several phases match it.

Presence is decided first (the phase score, as before); each present phase's own shift Δd/d is estimated from its unambiguous peaks and
corrects all its reflections; a peak goes to the present phase with the smallest corrected distance, or is an *overlap* when two present
phases are within a third of the tolerance of each other; a phase that is not present never takes a peak. Synthetic reflections with
known answers (no real compound)."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.geometry import d_to_two_theta
from kabal.core.xrd.identify import OVERLAP_FRACTION, IdentifySettings, ObservedPeak, PhaseInput, identify
from kabal.core.xrd.semiquant import PeakArea, phase_signals
from tests.test_xrd_identify import CU, _peaks, _phase


def _tt(d: float) -> float:
    return float(d_to_two_theta(np.array([d]), CU)[0])


def _label_at(ident, two_theta: float):
    return min(ident.labels, key=lambda lab: abs(lab.two_theta - two_theta))


def _areas(ident) -> list[PeakArea]:
    return [PeakArea(p.two_theta, p.two_theta - 0.1, p.two_theta + 0.1, 100.0, 10.0) for p in ident.peaks]


def test_a_peak_shared_by_two_present_phases_is_an_overlap_and_left_out_of_the_semiquant() -> None:
    p = _phase("P", [3.10, 2.40, 1.90, 1.60], [100, 70, 50, 40], CU)
    q = _phase("Q", [3.10, 2.65, 2.20, 1.55], [100, 70, 50, 40], CU)
    peaks = _peaks([3.10, 2.40, 1.90, 1.60, 2.65, 2.20, 1.55], [100, 70, 50, 40, 70, 50, 40], CU)
    ident = identify(peaks, [p, q], CU, (10.0, 70.0))
    by = {s.key: s for s in ident.phases}
    assert by["P"].shown and by["Q"].shown  # both present from their own lines
    shared = _label_at(ident, _tt(3.10))
    assert shared.status == "overlap" and shared.ambiguous and sorted(shared.phases) == ["P", "Q"]
    assert ident.explained == 7 and ident.unexplained == 0
    for key in ("P", "Q"):  # each phase's own peaks are assigned to it, the shared one is an overlap of both
        mine = [m for m in by[key].matches if m.peak == shared.peak]
        assert len(mine) == 1 and mine[0].ambiguous and mine[0].weight == 0.5
        assert sum(1 for m in by[key].matches if not m.ambiguous) == 3
    sig = phase_signals(ident, _areas(ident))
    for key in ("P", "Q"):  # the overlap peak's area goes to neither phase
        ps = sig.get(key)
        assert ps is not None and ps.area == pytest.approx(300.0) and _tt(3.10) not in ps.peaks and ps.ambiguous == 1


def test_a_shifted_phase_wins_after_its_shift_correction_although_another_is_nominally_closer() -> None:
    eps = 0.003  # S is expanded: all its lines are observed at d (1 + 0.003)
    s_d = [4.00, 3.50, 3.20, 2.90]
    obs_s = [_tt(d * (1.0 + eps)) for d in s_d]
    shared_tt = obs_s[3]
    t_shared_tt = shared_tt + 0.07  # T has a line 0.07° from the observed peak
    t_d = [2.45, 2.10, 1.85]
    t_shared_d = CU / (2.0 * np.sin(np.radians(t_shared_tt) / 2.0))
    s = _phase("S", s_d, [100, 80, 60, 90], CU)
    t = PhaseInput("T", "T", np.array([t_shared_tt, *[_tt(d) for d in t_d]]), np.array([t_shared_d, *t_d]),
                   np.array([100.0, 80.0, 60.0, 50.0]), ["100", "110", "111", "200"])  # fmt: skip
    peaks = [ObservedPeak(tt, h) for tt, h in zip(obs_s, [100, 80, 60, 90], strict=True)]
    peaks += [ObservedPeak(_tt(d), h) for d, h in zip(t_d, [80, 60, 50], strict=True)]
    ident = identify(peaks, [s, t], CU, (10.0, 70.0))
    by = {k.key: k for k in ident.phases}
    assert by["S"].shown and by["T"].shown
    assert by["S"].shift == pytest.approx(eps, rel=0.02) and by["S"].shift_peaks == 3  # from its three unambiguous peaks
    lab = _label_at(ident, shared_tt)
    cand = {c.key: c for c in lab.matches}
    nominal_s = shared_tt - _tt(2.90)
    assert abs(nominal_s) > abs(cand["T"].delta)  # nominally T is closer ...
    assert abs(cand["S"].delta) < 0.01 and cand["T"].delta == pytest.approx(-0.07, abs=1e-6)
    assert (abs(cand["T"].delta) - abs(cand["S"].delta)) / 0.15 > OVERLAP_FRACTION
    assert lab.status == "assigned" and lab.phases == ["S"]  # ... but after S's own shift correction S is closest
    m = next(m for m in by["S"].matches if m.peak == lab.peak)
    assert not m.ambiguous and m.delta_corrected is not None and abs(m.delta_corrected) < 0.01 and abs(m.delta) > 0.07


def test_a_phase_that_is_not_present_never_takes_a_peak_from_a_present_one() -> None:
    a_d = [3.40, 2.95, 2.08, 1.78, 1.70]
    a = _phase("A", a_d, [100, 80, 60, 40, 30], CU)
    peaks = _peaks(a_d, [100, 80, 60, 40, 30], CU)
    stolen_tt = peaks[2].two_theta
    peaks[2] = ObservedPeak(stolen_tt + 0.10, 60.0)  # A's line is 0.10° off this peak ...
    n_d = CU / (2.0 * np.sin(np.radians(stolen_tt + 0.10) / 2.0))
    n = _phase("N", [float(n_d), 2.60, 2.25, 1.50, 1.30], [100, 90, 80, 70, 60], CU)  # ... N's strongest line sits exactly on it
    ident = identify(peaks, [a, n], CU, (10.0, 70.0), IdentifySettings(tolerance_deg=0.15))
    by = {s.key: s for s in ident.phases}
    assert by["A"].shown and not by["N"].shown and by["N"].status == "possible"
    lab = _label_at(ident, stolen_tt + 0.10)
    assert lab.status == "assigned" and lab.phases == ["A"] and not lab.ambiguous
    cand = {c.key: c for c in lab.matches}
    assert abs(cand["N"].delta) < abs(cand["A"].delta) and not cand["N"].present  # N is closer, and still does not take it
    a_match = next(m for m in by["A"].matches if m.peak == lab.peak)
    assert not a_match.ambiguous and a_match.weight == 1.0
    sig = phase_signals(ident, _areas(ident))
    assert sig.get("A").area == pytest.approx(500.0)  # all five of A's peaks count for A
    assert sig.get("N") is None or not sig.get("N").determinable


def test_the_phase_card_words() -> None:
    a = _phase("A", [3.40, 2.95, 2.08, 1.78, 1.70], [100, 80, 60, 40, 30], CU)
    b = _phase("B", [4.40, 3.70], [100, 50], CU)
    ident = identify(_peaks([3.40, 2.95, 2.08, 1.78], [100, 80, 60, 40], CU), [a, b], CU, (10.0, 70.0))
    by = {s.key: s for s in ident.phases}
    assert by["A"].status == "present" and by["A"].evidence() == "4 of 5 main peaks"
    assert by["B"].status == "not found" and by["B"].evidence() == "0 of 2 main peaks"
