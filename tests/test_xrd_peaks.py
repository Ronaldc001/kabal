"""Phase 11.4: peak detection, pseudo-Voigt fitting with uncertainties, Scherrer."""

from __future__ import annotations

import math

import numpy as np
import pytest

from kabal.core.xrd import peaks as pk
from kabal.core.xrd.model import Wavelength, WavelengthRequired
from tests.xrd_fixtures import pseudo_voigt as fixture_pv
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
TRUE = [(28.44, 0.12, 0.5, 400.0), (47.30, 0.15, 0.3, 250.0), (56.12, 0.18, 0.7, 150.0)]


def test_module_pseudo_voigt_equals_the_fixture_and_has_the_stated_area_and_fwhm() -> None:
    x = np.linspace(20, 40, 40001)
    y = pk.pseudo_voigt(x, 30.0, 0.2, 0.4, 500.0)
    np.testing.assert_allclose(y, fixture_pv(x, 30.0, 0.2, 0.4, 500.0))
    assert float(np.trapezoid(y, x)) == pytest.approx(
        500.0, rel=5e-3
    )  # the Lorentzian tails beyond +-10 deg hold 0.25 %
    half = y >= y.max() / 2
    assert float(x[half][-1] - x[half][0]) == pytest.approx(0.2, abs=2e-3)


def _noisy(seed: int = 3) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x, y, _ = synthetic_pattern(TRUE, (150.0, -1.0, 0.0))
    rng = np.random.default_rng(seed)
    counts = rng.poisson(y).astype(float)
    return x, counts, np.sqrt(np.maximum(counts, 1.0))


def test_detection_finds_the_three_peaks_and_respects_distance() -> None:
    x, counts, _ = _noisy()
    found = pk.detect_peaks(x, counts, prominence_rel=0.05, min_distance_deg=0.3)
    assert [round(f.two_theta, 1) for f in found] == [28.4, 47.3, 56.1]
    assert all(f.prominence > 0 and f.fwhm_estimate > 0 for f in found)
    # two lines 0.1 deg apart collapse into one when the minimum distance is larger
    x2, y2, _ = synthetic_pattern([(30.0, 0.05, 0.5, 100.0), (30.1, 0.05, 0.5, 80.0)], (5.0, 0.0, 0.0))
    assert len(pk.detect_peaks(x2, y2, 0.05, 0.05)) == 2
    assert len(pk.detect_peaks(x2, y2, 0.05, 0.3)) == 1
    assert pk.detect_peaks(x, np.ones_like(x)) == []  # flat: no peaks


def test_fit_recovers_position_fwhm_area_and_uncertainties_are_honest() -> None:
    x, counts, sigma = _noisy()
    fits = pk.fit_peaks(x, counts, [28.4, 47.3, 56.1], window_deg=1.5, sigma=sigma)
    assert len(fits) == 3
    for fit, (pos, fwhm, _eta, area) in zip(fits, TRUE, strict=True):
        assert fit.converged and fit.n_points > 20
        assert fit.position == pytest.approx(pos, abs=max(0.01, 4 * fit.position_err))
        assert fit.fwhm == pytest.approx(fwhm, rel=0.08)
        assert fit.area == pytest.approx(area, rel=0.05)
        assert 0 < fit.position_err < 0.02 and fit.fwhm_err > 0 and fit.area_err > 0
        assert abs(fit.area - area) < 4 * fit.area_err + 0.02 * area


def test_overlapping_doublet_is_fitted_jointly_in_window_mode() -> None:
    x, y, _ = synthetic_pattern([(30.0, 0.12, 0.5, 300.0), (30.2, 0.12, 0.5, 150.0)], (50.0, 0.0, 0.0))
    fits = pk.fit_peaks(x, y, [30.0, 30.2], window_deg=1.0, mode="window")
    assert fits[0].group == fits[1].group
    assert fits[0].position == pytest.approx(30.0, abs=0.005) and fits[1].position == pytest.approx(30.2, abs=0.005)
    assert fits[0].area == pytest.approx(300.0, rel=0.02) and fits[1].area == pytest.approx(150.0, rel=0.02)
    alone = pk.fit_peaks(x, y, [30.0, 30.2], window_deg=1.0, mode="peak")
    assert alone[0].group != alone[1].group


def test_fit_edge_cases() -> None:
    x = np.linspace(10, 12, 8)
    bad = pk.fit_peaks(x, np.ones_like(x), [11.0], window_deg=1.0)
    assert not bad[0].converged and "too_few_points" in bad[0].flags
    with pytest.raises(ValueError, match="Unknown fit mode"):
        pk.fit_peaks(x, x, [11.0], mode="x")
    with pytest.raises(ValueError, match="positive"):
        pk.fit_peaks(x, x, [11.0], window_deg=0)


def test_scherrer_value_and_requirements() -> None:
    fwhm, tt, inst = 0.2, 30.0, 0.1
    beta = math.radians(math.sqrt(fwhm**2 - inst**2))
    want = 0.9 * 1.540598 / (beta * math.cos(math.radians(tt / 2)))
    res = pk.scherrer(fwhm, tt, CU, 0.9, inst)
    assert res.size_A == pytest.approx(want, rel=1e-9) and res.approximate and "approximate" in res.note
    assert res.beta_deg == pytest.approx(math.sqrt(fwhm**2 - inst**2))
    narrow = pk.scherrer(0.09, tt, CU, 0.9, inst)
    assert narrow.size_A is None and "not broader" in narrow.note
    with pytest.raises(WavelengthRequired):
        pk.scherrer(fwhm, tt, Wavelength(), 0.9, inst)
    with pytest.raises(ValueError, match="shape factor"):
        pk.scherrer(fwhm, tt, CU, None, inst)
    with pytest.raises(ValueError, match="instrumental"):
        pk.scherrer(fwhm, tt, CU, 0.9, None)


def test_instrument_fwhm_from_a_standard_scan() -> None:
    x, y, _ = synthetic_pattern([(28.44, 0.08, 0.5, 1000.0), (47.3, 0.09, 0.5, 600.0)], (20.0, 0.0, 0.0))
    assert pk.instrument_fwhm_from_standard(x, y, near=28.0) == pytest.approx(0.08, rel=0.03)
    assert pk.instrument_fwhm_from_standard(x, y, near=47.0) == pytest.approx(0.09, rel=0.03)


def test_a_fit_on_pure_noise_is_flagged_low_significance_and_real_peaks_are_not() -> None:
    x, counts, sigma = _noisy()
    real = pk.fit_peaks(x, counts, [28.44], window_deg=1.5, sigma=sigma)[0]
    assert "low_significance" not in real.flags
    rng = np.random.default_rng(11)
    flat = rng.poisson(100.0, x.size).astype(float)
    noise = pk.fit_peaks(x, flat, [35.0], window_deg=1.0, sigma=np.sqrt(np.maximum(flat, 1.0)))[0]
    assert "low_significance" in noise.flags


def test_the_noise_floor_keeps_a_low_count_pattern_free_of_noise_bumps() -> None:
    x, y, _ = synthetic_pattern([(28.4, 0.12, 0.5, 60.0), (47.3, 0.15, 0.5, 40.0)], (40.0, 0.0, 0.0), 10.0, 70.0, 0.015)
    counts = np.random.default_rng(21).poisson(y).astype(float)
    sigma = pk.robust_noise(counts)
    assert sigma == pytest.approx(np.sqrt(40.0), rel=0.15)  # Poisson noise of the background level
    loose = pk.detect_peaks(x, counts, prominence_rel=0.01, min_distance_deg=0.3, noise_sigmas=0.0)
    floored = pk.detect_peaks(x, counts, prominence_rel=0.01, min_distance_deg=0.3)
    assert len(loose) > 10  # without a noise floor the noise bumps of a 1 % threshold are found
    assert [round(p.two_theta, 1) for p in floored] == [28.4, 47.3]
    assert all(p.prominence >= pk.NOISE_SIGMAS * sigma * 0.99 for p in floored)
