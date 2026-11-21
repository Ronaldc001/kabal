"""2026-11-20: semi-quantification from Identify peaks (``core.xrd.semiquant``), on synthetic Gaussian peaks of known area."""

from __future__ import annotations

import math

import numpy as np
import pytest

from kabal.core.xrd import peaks as pk
from kabal.core.xrd import semiquant as sq
from kabal.core.xrd.identify import CU_KA1, IdentifySettings, ObservedPeak, PhaseInput, identify

TT = np.arange(20.0, 60.0, 0.01)
SIGMA_DEG = 0.05


def _gauss(center: float, area: float) -> np.ndarray:
    return area / (SIGMA_DEG * math.sqrt(2 * math.pi)) * np.exp(-0.5 * ((TT - center) / SIGMA_DEG) ** 2)


def _phase(key: str, *two_theta: float, known: bool = False) -> PhaseInput:
    tt = np.array(two_theta, dtype=float)
    d = CU_KA1 / (2.0 * np.sin(np.radians(tt / 2.0)))
    return PhaseInput(key, key, tt, d, np.full(tt.size, 100.0), [f"({i})" for i in range(tt.size)], known)


def _scan(areas: dict[float, float], phases: list[PhaseInput], threshold: float = 0.0):
    y = 50.0 + sum(_gauss(c, a) for c, a in areas.items())  # a flat background of 50 counts per point
    found = pk.detect_peaks(TT, y, 0.02, 0.2)
    peaks = [ObservedPeak(p.two_theta, p.height) for p in found]
    ident = identify(peaks, phases, CU_KA1, (TT[0], TT[-1]), IdentifySettings(threshold=threshold, k_strongest=1))
    areas_out = sq.peak_areas(TT, y, [p.two_theta for p in found], [p.fwhm_estimate for p in found], counts=y)
    return ident, areas_out, sq.phase_signals(ident, areas_out)


def test_peak_areas_recover_the_known_areas() -> None:
    _ident, areas, _sig = _scan({25.0: 100.0, 35.0: 300.0, 45.0: 200.0}, [_phase("A", 25.0)])
    got = sorted((round(a.two_theta, 1), a.area) for a in areas)
    for (pos, area), want in zip(got, (100.0, 300.0, 200.0), strict=True):
        assert area == pytest.approx(want, rel=0.02), pos
    # 1σ from the counts in the window: Δ2θ · √(Σ counts)
    a = areas[0]
    sel = (TT >= a.lo) & (TT <= a.hi)
    y = 50.0 + _gauss(25.0, 100.0) + _gauss(35.0, 300.0) + _gauss(45.0, 200.0)
    assert a.sigma == pytest.approx(0.01 * math.sqrt(float(y[sel].sum())), rel=1e-6)


def test_windows_are_cut_between_close_peaks() -> None:
    wins = sq.peak_windows(TT, [30.0, 30.3], [0.2, 0.2])  # ± 0.3° each, but only 0.3° apart
    assert wins[0][1] == pytest.approx(30.15) and wins[1][0] == pytest.approx(30.15)


def test_share_and_relative_to_the_internal_standard() -> None:
    phases = [_phase("A", 25.0), _phase("B", 35.0), _phase("Std", 45.0, known=True)]
    _ident, _areas, sig = _scan({25.0: 100.0, 35.0: 300.0, 45.0: 200.0}, phases)
    assert [p.key for p in sig.phases] == ["Std", "A", "B"]  # known first, as ranked
    shares = {k: sig.share(k) for k in ("A", "B", "Std")}
    assert shares["A"][0] == pytest.approx(100 / 600, rel=0.03)
    assert shares["B"][0] == pytest.approx(300 / 600, rel=0.03)
    assert sum(v[0] for v in shares.values()) == pytest.approx(1.0)
    rel_a, sig_a = sig.relative("A", "Std")
    assert rel_a == pytest.approx(0.5, rel=0.03) and sig.relative("B", "Std")[0] == pytest.approx(1.5, rel=0.03)
    assert sig.relative("Std", "Std")[0] == pytest.approx(1.0)
    # 1σ propagated from the counts
    a, s = sig.get("A"), sig.get("Std")
    assert sig_a == pytest.approx(rel_a * math.sqrt((a.sigma / a.area) ** 2 + (s.sigma / s.area) ** 2))
    _share_a, sig_share = shares["A"]
    rest = sig.total - a.area
    sig_rest = math.sqrt(sum(p.sigma**2 for p in sig.phases if p.key != "A"))
    assert sig_share == pytest.approx(math.sqrt((rest * a.sigma) ** 2 + (a.area * sig_rest) ** 2) / sig.total**2)


def test_ambiguous_peaks_are_left_out_of_every_phase() -> None:
    # B and C both have a line on the 35° peak: it cannot be split, so neither phase gets it
    phases = [_phase("A", 25.0), _phase("B", 35.0), _phase("C", 35.02)]
    _ident, _areas, sig = _scan({25.0: 100.0, 35.0: 300.0}, phases)
    assert sig.get("A").area == pytest.approx(100.0, rel=0.02)
    for k in ("B", "C"):
        p = sig.get(k)
        if p is not None:
            assert p.area == 0.0 and p.left_out == 1
    assert sig.share("A")[0] == pytest.approx(1.0)
    assert any("not determinable: its peaks are ambiguous" in n for n in sig.notes)


def test_phases_below_the_threshold_do_not_take_part_and_no_standard_gives_none() -> None:
    phases = [_phase("A", 25.0), _phase("Ghost", 52.0)]  # no peak at 52°: score 0
    _ident, _areas, sig = _scan({25.0: 100.0}, phases, threshold=0.5)
    assert [p.key for p in sig.phases] == ["A"]
    assert sig.relative("A", "Ghost") is None and sig.share("Ghost") is None


def test_a_phase_with_only_ambiguous_peaks_is_not_determinable_never_zero() -> None:
    # 2026-11-21: B and C overlap on 35°: they have no value (never 0 %), A's share is over the determinable phases only
    phases = [_phase("A", 25.0), _phase("B", 35.0), _phase("C", 35.02)]
    _ident, _areas, sig = _scan({25.0: 100.0, 35.0: 300.0}, phases)
    for k in ("B", "C"):
        p = sig.get(k)
        if p is not None:
            assert not p.determinable and p.reason == "not determinable: its peaks are ambiguous"
            assert sig.share(k) is None and sig.relative(k, "A") is None and sig.relative("A", k) is None
    assert [p.key for p in sig.undetermined] == [k for k in ("B", "C") if sig.get(k) is not None]
    assert sig.total == pytest.approx(sig.get("A").area)


def test_shares_sum_to_one_over_the_determinable_phases() -> None:
    a = sq.PhaseSignal("a", "A", 300.0, 10.0, (20.0,), 0, False)
    b = sq.PhaseSignal("b", "B", 100.0, 5.0, (30.0,), 0, False)
    lp = sq.PhaseSignal("lp", "LPSCl", 0.0, 0.0, (), 2, True, ambiguous=2)
    sig = sq.ScanSignals([a, b, lp])
    assert sig.share("a")[0] == pytest.approx(0.75) and sig.share("b")[0] == pytest.approx(0.25)
    assert sig.share("lp") is None and lp.reason == "not determinable: its peaks are ambiguous"
    # 1σ of the share uses only the determinable phases
    assert sig.share("a")[1] == pytest.approx(math.sqrt((100 * 10) ** 2 + (300 * 5) ** 2) / 400**2)
    none = sq.PhaseSignal("n", "N", 0.0, 0.0, (), 0, False)
    assert none.reason == "not determinable: no matched peak with a positive area"


def test_a_phase_below_the_threshold_with_only_ambiguous_peaks_is_kept_as_not_determinable() -> None:
    phases = [_phase("A", 25.0, 45.0), _phase("B", 35.0), _phase("C", 35.02)]
    _ident, _areas, sig = _scan({25.0: 100.0, 35.0: 300.0, 45.0: 100.0}, phases, threshold=0.99)
    for k in ("B", "C"):
        p = sig.get(k)
        assert p is not None and p.below_threshold and not p.determinable and sig.share(k) is None
