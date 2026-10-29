"""Phase 11.1 / 11.3: 2θ-d-Q conversions, wavelength rule on calculations, baselines, Kα2 stripping, smoothing, normalisation."""

from __future__ import annotations

import math

import numpy as np
import pytest

from kabal.core.xrd import geometry as geo
from kabal.core.xrd import processing as pr
from kabal.core.xrd.model import Wavelength, WavelengthRequired, require_wavelength
from tests.xrd_fixtures import pseudo_voigt, synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
MO = Wavelength.from_radiation("Mo", "file")
SI_A = 5.43102  # Å, Si lattice parameter (NIST SRM 640 order of magnitude); d(111) = a / sqrt(3)
SI_D111 = SI_A / math.sqrt(3.0)


def test_si_111_conversions_at_cu_and_mo() -> None:
    assert SI_D111 == pytest.approx(3.1356, abs=1e-4)
    for wl in (CU, MO):
        expected = 2.0 * math.degrees(math.asin(wl.ka1 / (2.0 * SI_D111)))  # independent of the module under test
        tt = float(geo.d_to_two_theta(SI_D111, wl.ka1))
        assert tt == pytest.approx(expected, abs=1e-9)
        assert float(geo.two_theta_to_d(tt, wl.ka1)) == pytest.approx(SI_D111, abs=1e-9)
        assert float(geo.two_theta_to_q(tt, wl.ka1)) == pytest.approx(2.0 * math.pi / SI_D111, abs=1e-9)
        assert float(geo.q_to_two_theta(2.0 * math.pi / SI_D111, wl.ka1)) == pytest.approx(tt, abs=1e-9)
    assert float(geo.d_to_two_theta(SI_D111, CU.ka1)) == pytest.approx(28.44, abs=0.01)  # published Si(111) with Cu Ka1
    assert float(geo.d_to_two_theta(SI_D111, MO.ka1)) == pytest.approx(12.99, abs=0.01)
    # the same d at another wavelength
    cu_tt = geo.d_to_two_theta(SI_D111, CU.ka1)
    assert float(geo.convert_between_wavelengths(cu_tt, CU.ka1, MO.ka1)) == pytest.approx(12.99, abs=0.01)


def test_no_reflection_beyond_the_sphere_and_non_positive_angles() -> None:
    assert math.isnan(float(geo.d_to_two_theta(0.5, 1.5406)))  # lambda / 2d > 1
    assert math.isnan(float(geo.two_theta_to_d(0.0, 1.5406)))


def test_axis_values_need_a_wavelength_for_d_and_q() -> None:
    tt = np.array([20.0, 30.0])
    np.testing.assert_array_equal(geo.axis_values(tt, "2theta", None), tt)
    for axis in ("d", "Q"):
        with pytest.raises(WavelengthRequired):
            geo.axis_values(tt, axis, Wavelength())
        assert geo.axis_values(tt, axis, CU).shape == tt.shape
    with pytest.raises(WavelengthRequired):
        require_wavelength(None)


def test_comparison_plan_rules() -> None:
    assert geo.comparison_plan([CU, CU]) == ("2theta", [0, 1], [])
    axis, inc, notes = geo.comparison_plan([CU, MO])
    assert axis == "d" and inc == [0, 1] and "different wavelengths" in notes[-1]
    axis, inc, notes = geo.comparison_plan([Wavelength(), Wavelength()])
    assert axis == "2theta" and inc == [0, 1] and "No scan has a known wavelength" in notes[0]
    axis, inc, notes = geo.comparison_plan([CU, Wavelength(), CU])
    assert axis == "2theta" and inc == [0, 2] and "scan(s) 2" in notes[0]


def test_processing_params_json_round_trip_validation_and_digest() -> None:
    p = pr.ProcessingParams(baseline="snip", snip_iterations=80, smooth=True, normalise="max")
    assert pr.ProcessingParams.from_json(p.to_json()) == p
    assert pr.ProcessingParams.from_json("not json") == pr.ProcessingParams()
    assert pr.ProcessingParams.from_json(None) == pr.ProcessingParams()
    assert pr.ProcessingParams.from_json('{"baseline": "poly", "future_key": 3}').extra == {"future_key": 3}
    assert p.digest() != pr.ProcessingParams().digest()
    for bad in (
        pr.ProcessingParams(baseline="magic"),
        pr.ProcessingParams(smooth=True, smooth_window=10),
        pr.ProcessingParams(normalise="peak"),
        pr.ProcessingParams(arpls_ratio=2.0),
        pr.ProcessingParams(background_scale=-1.0),
    ):
        with pytest.raises(ValueError):
            bad.validate()
    assert pr.ProcessingParams().describe() == ["none"]


BG = (250.0, -4.0, 0.04)
PEAKS = [(28.44, 0.12, 0.5, 400.0), (47.30, 0.15, 0.5, 250.0), (56.12, 0.18, 0.5, 150.0)]


def _window_area(x: np.ndarray, y: np.ndarray, centre: float, half: float = 1.5) -> float:
    sel = np.abs(x - centre) <= half
    return float(np.trapezoid(y[sel], x[sel]))


@pytest.mark.parametrize(
    "params",
    [
        pr.ProcessingParams(baseline="poly", poly_order=3),
        pr.ProcessingParams(baseline="snip", snip_iterations=60),
        pr.ProcessingParams(baseline="arpls"),
    ],
    ids=["poly", "snip", "arpls"],
)
def test_baselines_recover_peak_areas_within_2_percent(params: pr.ProcessingParams) -> None:
    x, y, bg = synthetic_pattern(PEAKS, BG)
    true_signal = y - bg
    res = pr.process(x, y, params, CU)
    for pos, _fwhm, _eta, _area in PEAKS:
        got = _window_area(x, res.corrected, pos)
        want = _window_area(x, true_signal, pos)
        assert got == pytest.approx(want, rel=0.02), f"{params.baseline} at {pos}"
    assert res.baseline is not None and res.baseline.shape == x.shape


def test_baseline_comparison_returns_residuals() -> None:
    x, y, _ = synthetic_pattern(PEAKS, BG)
    cmp = pr.baseline_comparison(
        x,
        y,
        {
            "poly": pr.ProcessingParams(baseline="poly"),
            "snip": pr.ProcessingParams(baseline="snip"),
            "off": pr.ProcessingParams(),
        },
    )
    assert set(cmp) == {"poly", "snip"}  # "none" has no baseline
    for base, resid in cmp.values():
        np.testing.assert_allclose(base + resid, y)


def test_ka2_stripping_removes_a_synthetic_doublet() -> None:
    ka1, ka2, ratio = CU.ka1, CU.ka2, 0.5
    x = np.round(np.arange(20.0, 40.0, 0.01), 6)
    pos1 = 30.0
    pos2 = 2.0 * math.degrees(math.asin(ka2 / ka1 * math.sin(math.radians(pos1) / 2.0)))
    assert pos2 > pos1 + 0.05
    a1 = pseudo_voigt(x, pos1, 0.08, 0.3, 1000.0)
    a2 = pseudo_voigt(x, pos2, 0.08, 0.3, 1000.0 * ratio)
    out = pr.strip_ka2(x, a1 + a2, ka1, ka2, ratio)
    # the Kα2 line is gone: the result is the Kα1 pattern alone, to within 3 % of its maximum everywhere
    assert float(np.max(np.abs(out - a1))) < 0.03 * float(a1.max())
    assert float(np.trapezoid(out, x)) == pytest.approx(1000.0, rel=0.02)
    assert float(np.trapezoid(a1 + a2, x)) == pytest.approx(1500.0, rel=0.01)  # before stripping the area was 1.5x


def test_ka2_stripping_needs_the_wavelengths() -> None:
    x = np.linspace(10, 20, 200)
    with pytest.raises(WavelengthRequired):
        pr.process(x, np.ones_like(x), pr.ProcessingParams(strip_ka2=True), Wavelength())
    with pytest.raises(WavelengthRequired, match="Kα2"):
        pr.process(x, np.ones_like(x), pr.ProcessingParams(strip_ka2=True), Wavelength(1.54, None, None, "user"))
    out = pr.process(x, np.ones_like(x), pr.ProcessingParams(strip_ka2=True), CU)
    assert out.after_ka2.shape == x.shape


def test_background_subtraction_scale_and_partial_coverage() -> None:
    x = np.arange(10.0, 20.0, 0.1)
    y = np.full_like(x, 100.0)
    bx = np.arange(12.0, 18.0, 0.05)
    by = np.full_like(bx, 40.0)
    res = pr.process(x, y, pr.ProcessingParams(background_scan_id="XRD-0002", background_scale=0.5), None, (bx, by))
    inside = (x >= 12.0) & (x <= 17.95)
    assert np.allclose(res.corrected[inside], 80.0) and np.allclose(res.corrected[x < 11.9], 100.0)
    assert any("covers" in n for n in res.notes)
    with pytest.raises(ValueError, match="not available"):
        pr.process(x, y, pr.ProcessingParams(background_scan_id="XRD-0002"), None, None)


def test_smoothing_and_normalisations() -> None:
    x, y, _ = synthetic_pattern(PEAKS, (10.0, 0.0, 0.0))
    rng = np.random.default_rng(1)
    noisy = y + rng.normal(0, 3, y.size)
    sm = pr.process(x, noisy, pr.ProcessingParams(smooth=True, smooth_window=15, smooth_order=3), None)
    flat = x < 25.0  # away from the peaks, where smoothing can only remove noise
    assert np.std(sm.final[flat] - y[flat]) < 0.5 * np.std(noisy[flat] - y[flat])
    mx = pr.process(x, y, pr.ProcessingParams(normalise="max"), None)
    assert mx.final.max() == pytest.approx(1.0) and mx.norm_factor == pytest.approx(y.max())
    ar = pr.process(x, y, pr.ProcessingParams(normalise="area"), None)
    assert float(np.trapezoid(ar.final, x)) == pytest.approx(1.0)
    pk = pr.process(x, y, pr.ProcessingParams(normalise="peak", norm_peak_two_theta=47.3), None)
    sel = np.abs(x - 47.3) <= 0.25
    assert pk.final[sel].max() == pytest.approx(1.0)
    with pytest.raises(ValueError, match="No data near"):
        pr.process(x, y, pr.ProcessingParams(normalise="peak", norm_peak_two_theta=5.0), None)
    with pytest.raises(ValueError, match="not positive"):
        pr.process(x, -np.ones_like(x), pr.ProcessingParams(normalise="max"), None)


def test_stored_arrays_are_not_modified() -> None:
    x, y, _ = synthetic_pattern(PEAKS, BG)
    y0 = y.copy()
    pr.process(x, y, pr.ProcessingParams(baseline="arpls", smooth=True, normalise="max", strip_ka2=True), CU)
    np.testing.assert_array_equal(y, y0)
