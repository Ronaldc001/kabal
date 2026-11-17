"""Phase 14c: XPS line shapes and fitting (``core/xps/lineshapes.py``, ``core/xps/fit.py``) on synthetic spectra with known answers."""

from __future__ import annotations

import math

import numpy as np
import pytest

from kabal.core.xps.doublets import FACTORY_DEFAULTS, DoubletDefault, doublet_for, validate
from kabal.core.xps.fit import (
    Component,
    FitModel,
    abbe,
    component_curve,
    detect_and_fit,
    envelope,
    fit_region,
    suggest_components,
    validate_model,
)
from kabal.core.xps.lineshapes import gl, gl_unit_area, profile

E = np.round(np.arange(155.0, 170.0 + 1e-9, 0.05), 6)
RNG = np.random.default_rng(140)
S2P = doublet_for("S 2p")
TI2P = doublet_for("Ti 2p")


def _area(x: np.ndarray, y: np.ndarray) -> float:
    return float(np.sum(0.5 * (y[1:] + y[:-1]) * np.diff(x)))


def test_gl_limits_widths_and_areas() -> None:
    assert gl_unit_area(0.0) == pytest.approx(math.sqrt(math.pi / (4.0 * math.log(2.0))), rel=1e-9)
    assert gl_unit_area(100.0) == pytest.approx(math.pi / 2.0, rel=1e-9)
    for m in (0.0, 100.0):  # F is the exact FWHM at the two ends (CasaXPS convention in between)
        assert gl(np.array([0.6]), 0.0, 1.2, m)[0] == pytest.approx(0.5, abs=1e-12)
    x = np.linspace(-200.0, 200.0, 400001)
    for shape, m in (("gl", 0.0), ("gl", 30.0), ("pv", 30.0)):
        tol = 1e-6 if m == 0 else 2e-3  # Lorentzian tails beyond ±200 eV
        assert _area(x, profile(shape, x, 0.0, 1.1, m, 1234.0)) == pytest.approx(1234.0, rel=tol)


def _s2p(center: float, area: float, fwhm: float = 0.9) -> np.ndarray:
    c = Component("t", "t", center, fwhm, 30.0, area).apply_doublet(S2P)
    return component_curve(c, E)


def test_an_s2p_doublet_is_fitted_back_and_its_constraint_holds_exactly() -> None:
    truth = _s2p(161.5, 6000.0)
    noise = 15.0
    y = truth + RNG.normal(0.0, noise, E.size)
    start = Component("c1", "S 2p #1", 161.2, 1.2, 30.0, 4000.0).apply_doublet(S2P)
    res = fit_region(E, y, FitModel([start]))
    c = res.model.components[0]
    assert res.ok and c.splitting == 1.18 and c.ratio == 0.5  # fixed by the table, untouched by the fit
    assert abs(c.center - 161.5) < 3 * res.sigma["c1.center"] + 1e-3
    assert abs(c.area - 6000.0) < 3 * res.sigma["c1.area"]
    peaks = c.peaks()
    assert peaks[1][0] == pytest.approx(peaks[0][0] + 1.18) and peaks[1][2] == pytest.approx(0.5 * peaks[0][2])
    assert res.metrics["r2"] > 0.99 and 0.7 < res.metrics["abbe"] < 1.3
    assert res.metrics["rms"] == pytest.approx(noise, rel=0.2) and res.metrics["noise"] == pytest.approx(noise, rel=0.25)


def test_ti2p_lets_the_2p_half_partner_be_broader_and_fits_its_splitting_in_bounds() -> None:
    e = np.round(np.arange(449.0, 469.0 + 1e-9, 0.05), 6)
    truth = Component("t", "t", 456.0, 1.2, 30.0, 8000.0, splitting=5.95, doublet=True, ratio=0.5, fwhm_ratio=1.45, fwhm_ratio_max=2.0)
    y = component_curve(truth, e) + RNG.normal(0.0, 10.0, e.size)
    start = Component("c1", "Ti 2p #1", 455.8, 1.0, 30.0, 6000.0).apply_doublet(TI2P)
    assert start.splitting_min == 5.7 and start.splitting_max == 6.1 and start.fwhm_ratio_max == 2.0
    res = fit_region(e, y, FitModel([start]))
    c = res.model.components[0]
    assert c.splitting == pytest.approx(5.95, abs=0.02) and c.fwhm_ratio == pytest.approx(1.45, abs=0.05)
    assert 5.7 <= c.splitting <= 6.1 and 1.0 <= c.fwhm_ratio <= 2.0


def test_links_hold_offset_width_and_area_ratio() -> None:
    y = _s2p(160.0, 5000.0) + _s2p(161.6, 2000.0) + RNG.normal(0.0, 10.0, E.size)
    a = Component("c1", "A", 160.1, 1.0, 30.0, 4000.0).apply_doublet(S2P)
    b = Component("c2", "B", 161.5, 1.0, 30.0, 1500.0, center_ref="c1", center_offset=1.6, fwhm_ref="c1").apply_doublet(S2P)
    res = fit_region(E, y, FitModel([a, b]))
    fa, fb = res.model.components
    assert fb.center - fa.center == pytest.approx(1.6, abs=1e-12) and fb.fwhm == fa.fwhm
    assert res.sigma["c2.center"] == res.sigma["c1.center"]
    assert fb.area / fa.area == pytest.approx(0.4, abs=0.03)
    ratio = FitModel([a, replace_area(b, "c1", 0.25)])
    res2 = fit_region(E, y, ratio)
    assert res2.model.components[1].area == pytest.approx(0.25 * res2.model.components[0].area, rel=1e-12)


def replace_area(c: Component, ref: str, ratio: float) -> Component:
    from dataclasses import replace

    return replace(c, area_ref=ref, area_ratio=ratio)


def test_models_that_cannot_be_fitted_say_why() -> None:
    a = Component("c1", "A", 160.0)
    assert validate_model(FitModel()) == "Add a component first."
    assert "no longer exists" in validate_model(FitModel([Component("c2", "B", 161.0, fwhm_ref="c9")]))
    assert "itself" in validate_model(FitModel([Component("c1", "A", 160.0, area_ref="c1")]))
    chain = FitModel([a, Component("c2", "B", 161.0, fwhm_ref="c1"), Component("c3", "C", 162.0, fwhm_ref="c2")])
    assert "itself linked" in validate_model(chain)
    res = fit_region(E, np.zeros_like(E), chain)
    assert not res.ok and "itself linked" in res.message


def test_abbe_criterion_is_one_for_noise_and_small_for_structure() -> None:
    assert abbe(RNG.normal(0.0, 1.0, 4000)) == pytest.approx(1.0, abs=0.06)
    assert abbe(np.sin(np.linspace(0.0, 6.0, 400))) < 0.01


def test_bic_formula() -> None:
    from kabal.core.xps.fit import bic

    assert bic(200.0, 100, 3) == pytest.approx(100 * math.log(2.0) + 3 * math.log(100))
    assert math.isnan(bic(0.0, 100, 3)) and math.isnan(bic(1.0, 0, 3))


def test_detect_finds_two_sulfur_species_and_stops_at_the_noise() -> None:
    y = _s2p(160.0, 6000.0) + _s2p(162.2, 2500.0) + RNG.normal(0.0, 12.0, E.size)
    res = detect_and_fit(E, y, "S 2p", S2P)
    centres = sorted(c.center for c in res.model.components)
    assert res.ok and len(centres) == 2 and "Detected and fitted 2 components" in res.message
    # every model tried is kept with its BIC: 1 and 2 doublets kept (ΔBIC < 0), a third tried for comparison only, never kept
    cands = res.candidates
    assert [c.n for c in cands[:2]] == [1, 2] and cands[0].dbic is None and cands[1].dbic < 0 and cands[0].kept and cands[1].kept
    assert cands[1].bic == pytest.approx(res.metrics["bic"]) and cands[1].dbic == pytest.approx(cands[1].bic - cands[0].bic)
    assert all(not c.kept and c.note for c in cands[2:]) and len(cands) <= 3
    assert all(c.info_only for c in cands[2:] if "no peak stands out" in c.note)  # never kept on ΔBIC alone
    assert centres == [pytest.approx(160.0, abs=0.05), pytest.approx(162.2, abs=0.05)]
    assert all(c.doublet and c.splitting == 1.18 for c in res.model.components)
    assert [c.name for c in res.model.components] == ["S 2p #1", "S 2p #2"]
    flat = detect_and_fit(E, RNG.normal(0.0, 12.0, E.size), "S 2p", S2P)
    assert not flat.ok and "No peak stands out" in flat.message


def test_add_component_goes_where_the_signal_is_unexplained() -> None:
    y = _s2p(160.0, 6000.0) + _s2p(163.0, 3000.0)
    one = FitModel([Component("c1", "S 2p #1", 160.0, 0.9, 30.0, 6000.0).apply_doublet(S2P)])
    new = suggest_components(E, y, one, "S 2p", S2P, max_new=1, force=True)
    assert len(new) == 1 and new[0].center == pytest.approx(163.0, abs=0.1) and new[0].name == "S 2p #2" and new[0].cid == "c2"


def test_flags_at_bound_and_not_significant() -> None:
    y = _s2p(160.0, 6000.0) + RNG.normal(0.0, 12.0, E.size)
    ghost = Component("c2", "ghost", 166.0, 1.0, 30.0, 50.0).apply_doublet(S2P)
    res = fit_region(E, y, FitModel([Component("c1", "main", 160.1, 1.0, 30.0, 5000.0).apply_doublet(S2P), ghost]))
    assert "c2" in res.not_significant or any("went to 0" in w for w in res.warnings)


def test_model_json_round_trip_and_digest() -> None:
    m = FitModel([Component("c1", "S 2p #1", 160.0, 0.9, 30.0, 100.0).apply_doublet(S2P), Component("c2", "x", 165.0, fwhm_ref="c1")])
    back = FitModel.from_dict(m.to_dict())
    assert back == m and back.digest() == m.digest()
    back.components[0].center = 160.1
    assert back.digest() != m.digest()
    assert FitModel.from_dict("junk") == FitModel()
    assert np.allclose(envelope(m, E), component_curve(m.components[0], E) + component_curve(m.components[1], E))


def test_doublet_table_defaults_and_validation() -> None:
    assert [d.line for d in FACTORY_DEFAULTS] == ["S 2p", "P 2p", "Cl 2p", "V 2p", "Ti 2p"]
    assert doublet_for("Ti 2p (2)") == TI2P and doublet_for("C 1s") is None
    assert all(validate(d) is None for d in FACTORY_DEFAULTS)
    assert "bounds" in validate(DoubletDefault("X 2p", 1.0, 0.5, None))
    assert "inside its bounds" in validate(DoubletDefault("X 2p", 2.0, 0.5, 1.0))
    assert "positive" in validate(DoubletDefault("X 2p", 0.0))


def test_fwhm_limits_bound_the_fit_and_are_validated() -> None:
    from kabal.core.xps.fit import FitLimits

    assert FitLimits() == FitLimits(0.5, 6.0)  # user's answer of 2026-11-16
    narrow = _s2p(160.0, 3000.0, fwhm=0.3) + RNG.normal(0.0, 5.0, E.size)
    start = FitModel([Component("c1", "S 2p #1", 160.0, 1.0, 30.0, 3000.0).apply_doublet(S2P)])
    res = fit_region(E, narrow, start)
    assert res.model.components[0].fwhm == pytest.approx(0.5, abs=1e-4) and any("FWHM of S 2p #1 is at its bound (0.5)" in w for w in res.warnings)
    loose = fit_region(E, narrow, start, limits=FitLimits(0.1, 6.0))
    assert loose.model.components[0].fwhm == pytest.approx(0.3, abs=0.02)
    assert "positive" in FitLimits(0.0, 6.0).validate() and "above the smallest" in FitLimits(2.0, 1.0).validate()
    assert "at most" in FitLimits(0.5, 50.0).validate() and FitLimits.from_dict({"fwhm_min": -1}) == FitLimits()
    assert FitLimits.from_dict(FitLimits(0.7, 4.0).to_dict()) == FitLimits(0.7, 4.0)


# ------------------------------------------------------------------------------------------- weights (B) and weak signals (C)

TI_E = np.round(np.arange(445.0, 470.0 + 1e-9, 0.1), 6)


def _ti(center: float, area: float, fwhm: float = 1.4) -> np.ndarray:
    c = Component("t", "t", center, fwhm, 30.0, area).apply_doublet(TI2P)
    c.fwhm_ratio = 1.4
    return component_curve(c, TI_E)


def test_poisson_sigma_follows_the_square_root_of_the_counts() -> None:
    from kabal.core.xps.fit import poisson_sigma

    rng = np.random.default_rng(7)
    counts = 2000.0 + 8000.0 * np.exp(-0.5 * ((E - 162.0) / 0.8) ** 2)
    y = rng.poisson(counts).astype(float)
    sig = poisson_sigma(y)
    assert np.median(sig / np.sqrt(counts)) == pytest.approx(1.0, abs=0.1)  # σ = √counts for counts
    assert sig[np.argmax(counts)] > 2.0 * sig[0]  # larger where the intensity is
    scaled = poisson_sigma(y / 4.0)  # c/s with an unknown time: σ scales with the data, not with √
    assert np.median(scaled / sig) == pytest.approx(0.25, abs=0.03)


def test_a_weighted_fit_reaches_chi2_of_one_on_counting_noise_and_uses_its_bic() -> None:
    from kabal.core.xps.fit import bic, poisson_sigma

    rng = np.random.default_rng(8)
    base = 3000.0
    truth = _s2p(161.0, 9000.0)
    raw = rng.poisson(base + truth).astype(float)
    sub = raw - base
    sig = poisson_sigma(raw)
    start = FitModel([Component("c1", "S 2p #1", 160.8, 1.2, 30.0, 6000.0).apply_doublet(S2P)])
    res = fit_region(E, sub, start, sigma=sig)
    m = res.metrics
    assert res.ok and m["weighted"] == 1.0 and m["chi2_red"] == pytest.approx(1.0, abs=0.2)
    chi2 = m["chi2_red"] * (m["n_points"] - m["n_free"])
    assert m["bic"] == pytest.approx(bic(chi2, int(m["n_points"]), int(m["n_free"]), weighted=True))
    assert abs(res.model.components[0].area - 9000.0) < 3 * res.sigma["c1.area"]
    plain = fit_region(E, sub, start)
    assert plain.metrics["weighted"] == 0.0 and "chi2_red" not in plain.metrics
    assert not fit_region(E, sub, start, sigma=sig[:-1]).ok


def test_peak_seeds_measure_widths_and_merge_doublet_partners() -> None:
    from kabal.core.xps.fit import NORMAL, WEAK, find_peaks_seeds, seed_components

    one = _ti(456.0, 20000.0)  # 2p3/2 at 456.0, partner at 462.0: two maxima one splitting apart -> ONE doublet seed
    seeds = find_peaks_seeds(TI_E, one, TI2P)
    assert len(seeds) == 1 and seeds[0][0] == pytest.approx(456.0, abs=0.1) and seeds[0][2] == pytest.approx(1.4, abs=0.15)
    assert len(find_peaks_seeds(TI_E, one, None)) == 2  # as singlets, both maxima count
    rng = np.random.default_rng(9)
    weak = _ti(451.0, 400.0) + _ti(455.7, 420.0) + rng.normal(0.0, 19.0, TI_E.size)  # like 151 Ti 2p: 4.7 eV apart, ~140 c/s
    found = find_peaks_seeds(TI_E, weak, TI2P, WEAK)
    assert sorted(round(c) for c, _h, _w in found)[:2] == [451, 456] or sorted(round(c) for c, _h, _w in found)[:2] == [451, 455]
    assert len(find_peaks_seeds(TI_E, weak, TI2P, NORMAL)) <= len(found)
    comps = seed_components(TI_E, one, "Ti 2p", TI2P)
    assert len(comps) == 1 and comps[0].doublet and comps[0].fwhm == pytest.approx(1.4, abs=0.15)


def test_weak_detect_finds_two_weak_doublets_that_normal_detect_merges() -> None:
    from kabal.core.xps.fit import WEAK

    rng = np.random.default_rng(10)
    y = _ti(451.0, 450.0) + _ti(455.7, 450.0) + rng.normal(0.0, 19.0, TI_E.size)
    res = detect_and_fit(TI_E, y, "Ti 2p", TI2P, settings=WEAK)
    centres = sorted(c.center for c in res.model.components)
    assert res.ok and len(centres) >= 2 and centres[0] == pytest.approx(451.0, abs=0.3) and any(abs(c - 455.7) < 0.3 for c in centres)


def test_place_component_puts_a_doublet_where_asked() -> None:
    from kabal.core.xps.fit import FitError, place_component

    y = _s2p(160.0, 6000.0) + _s2p(163.0, 1500.0)
    one = FitModel([Component("c1", "S 2p #1", 160.0, 0.9, 30.0, 6000.0).apply_doublet(S2P)])
    c = place_component(E, y, one, 163.0, "S 2p", S2P)
    assert c.center == 163.0 and c.doublet and c.splitting == 1.18 and c.name == "S 2p #2" and c.cid == "c2"
    assert c.fwhm == pytest.approx(0.9, abs=0.2) and c.area > 0
    with pytest.raises(FitError, match="outside the fit range"):
        place_component(E, y, one, 150.0, "S 2p", S2P)
