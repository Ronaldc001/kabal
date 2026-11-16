"""Phase 14b: XPS backgrounds (``core/xps/background.py``) on synthetic spectra with known answers."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.background import (
    BackgroundSpec,
    auto_endpoints,
    compute_background,
    endpoint_level,
    linear,
    shirley,
    tougaard,
    tougaard_integral,
)


def _gauss(e: np.ndarray, c: float, w: float, a: float) -> np.ndarray:
    return a * np.exp(-0.5 * ((e - c) / w) ** 2)


def _cumtrapz(e: np.ndarray, f: np.ndarray) -> np.ndarray:
    out = np.zeros_like(f)
    out[1:] = np.cumsum(0.5 * (f[1:] + f[:-1]) * np.diff(e))
    return out


E = np.round(np.arange(276.0, 296.0 + 1e-9, 0.1), 6)  # ascending, 201 points (the C 1s window of the files)
FULL = {"lo_eV": 276.0, "hi_eV": 296.0}  # the whole window, typed (the default range is automatic)
RNG = np.random.default_rng(14)


def test_endpoint_level_is_the_mean_of_the_nearest_points() -> None:
    y = np.arange(E.size, dtype=float)
    assert endpoint_level(E, y, 276.0, 4) == pytest.approx(np.mean(y[:4]))  # one-sided at the edge: 276.0 … 276.3
    assert endpoint_level(E, y, 276.0, 1) == pytest.approx(0.0)
    assert endpoint_level(E, y, 286.0, 5) == pytest.approx(y[100])  # centred inside the window


def test_linear_background_of_a_straight_line_is_the_line() -> None:
    y = 100.0 + 3.0 * (E - 276.0)
    assert np.allclose(linear(E, y, n_points=4), y)


def test_shirley_recovers_a_shirley_step_exactly() -> None:
    """y = peak + I_lo + (I_hi − I_lo) · (peak area below E) / (total peak area): that background is Shirley's fixed point."""
    peak = _gauss(E, 285.0, 0.8, 2.0e4)
    i_lo, i_hi = 1000.0, 1800.0
    cum = _cumtrapz(E, peak)
    true_bg = i_lo + (i_hi - i_lo) * cum / cum[-1]
    bg, c = shirley(E, peak + true_bg, n_points=4)
    assert c == pytest.approx((i_hi - i_lo) / cum[-1], rel=1e-3)  # B' = c·(y − B): c = step / peak area
    assert np.max(np.abs(bg - true_bg)) < 1e-3 * (i_hi - i_lo)
    # the same on the files' order (high -> low) through compute_background
    res = compute_background(BackgroundSpec("shirley", **FULL), E[::-1], (peak + true_bg)[::-1])
    assert res.ok and "Shirley background" in res.message and np.max(np.abs(res.background - true_bg[::-1])) < 1e-3 * (i_hi - i_lo)


def test_tougaard_recovers_the_loss_background_and_its_b() -> None:
    """j = F + B·∫K(E − E′) j(E′) dE′ (built point by point from low to high BE); Tougaard must return F and B."""
    c, b_true = 1643.0, 2866.0
    e = np.round(np.arange(270.0, 330.0 + 1e-9, 0.1), 6)
    f = _gauss(e, 285.0, 0.8, 1.0e4)
    j = np.zeros_like(f)
    for i in range(e.size):  # the integral only uses E' <= E: solve forwards
        t = e[i] - e[: i + 1]
        k = b_true * t / (c + t * t) ** 2
        g = k * np.append(j[:i], 0.0)
        integral_without_self = float(np.sum(0.5 * (g[1:] + g[:-1]) * np.diff(e[: i + 1]))) if i else 0.0
        j[i] = f[i] + integral_without_self  # K(0) = 0, so the point itself adds nothing
    s = tougaard_integral(e, j, c)
    assert np.allclose(b_true * s, j - f, rtol=1e-6, atol=1e-6)
    bg, b_fit = tougaard(e, j, n_points=1, c=c)
    assert b_fit == pytest.approx(b_true, rel=1e-3)
    assert np.max(np.abs((j - bg) - f)) < 1e-2 * f.max()


def test_split_range_gives_two_backgrounds_and_a_joint_range_one() -> None:
    peak = _gauss(E, 280.0, 0.6, 5e3) + _gauss(E, 291.0, 0.6, 5e3)
    y = 500.0 + peak
    joint = compute_background(BackgroundSpec("linear", **FULL), E, y)
    split = compute_background(BackgroundSpec("linear", split_eV=286.0, **FULL), E, y)
    assert joint.ok and joint.segments == [(276.0, 296.0)]
    assert split.ok and split.segments == [(276.0, 286.0), (286.0, 296.0)] and "+" in split.message
    bad = compute_background(BackgroundSpec("linear", split_eV=300.0, **FULL), E, y)
    assert not bad.ok and "must lie inside" in bad.message


def test_range_limits_and_outside_values() -> None:
    y = 200.0 + _gauss(E, 285.0, 0.8, 1e4)
    res = compute_background(BackgroundSpec("shirley", lo_eV=280.0, hi_eV=290.0), E, y)
    assert res.ok and res.segments == [(280.0, 290.0)]
    assert np.isnan(res.background[E < 279.95]).all() and np.isnan(res.background[E > 290.05]).all()
    assert not np.isnan(res.background[(E >= 280.0) & (E <= 290.0)]).any()
    none = compute_background(BackgroundSpec("none"), E, y)
    assert none.ok and np.isnan(none.background).all()
    tiny = compute_background(BackgroundSpec("shirley", lo_eV=285.0, hi_eV=285.2), E, y)
    assert not tiny.ok and "fewer than" in tiny.message


def test_tougaard_refuses_a_spectrum_that_falls_to_high_binding_energy() -> None:
    y = 2000.0 - 10.0 * (E - 276.0) + _gauss(E, 285.0, 0.8, 1e4)
    res = compute_background(BackgroundSpec("tougaard", **FULL), E, y)
    assert not res.ok and "Tougaard" in res.message


def test_spec_json_round_trip_and_bad_input() -> None:
    spec = BackgroundSpec("tougaard", lo_eV=507.0, hi_eV=540.0, split_eV=None, avg_points=7, tougaard_C=1643.0)
    assert BackgroundSpec.from_json(spec.to_json()) == spec
    assert BackgroundSpec.from_json("not json") == BackgroundSpec()
    assert BackgroundSpec.from_dict({"method": "magic"}) == BackgroundSpec()
    assert BackgroundSpec.from_dict({"method": "linear", "avg_points": 0}) == BackgroundSpec()
    # a spec stored by the first 14b build (±eV averaging) keeps its method and range; the averaging becomes the default points
    assert BackgroundSpec.from_dict({"method": "linear", "lo_eV": 280.0, "avg_eV": 0.3}) == BackgroundSpec("linear", lo_eV=280.0)


def test_shirley_with_a_falling_high_be_end_uses_a_negative_step() -> None:
    peak = _gauss(E, 285.0, 0.8, 2.0e4)
    i_lo, i_hi = 1800.0, 1000.0
    cum = _cumtrapz(E, peak)
    true_bg = i_lo + (i_hi - i_lo) * cum / cum[-1]
    bg, c = shirley(E, peak + true_bg, n_points=4)
    assert c < 0 and np.max(np.abs(bg - true_bg)) < 1e-3 * abs(i_hi - i_lo)


def test_no_shirley_step_fits_data_that_keep_rising_past_the_peak() -> None:
    """The user's S 2p / Cl 2p / Li 1s windows of cycled samples: the high-BE end lies far above any Shirley step of the peak (the
    plain iteration diverged on them). Over the full window the result says so and what to do; the automatic range ends at the minimum
    after the peak, where a Shirley step fits."""
    peak = _gauss(E, 278.5, 0.6, 3.0e3)
    y = 400.0 + peak + 25.0 * np.clip(E - 280.0, 0.0, None) ** 1.2  # a rising flank after the peak
    res = compute_background(BackgroundSpec("shirley", **FULL), E, y)
    assert not res.ok and "narrow the range" in res.message and "Linear or Tougaard" in res.message
    assert compute_background(BackgroundSpec("linear", **FULL), E, y).ok
    auto = compute_background(BackgroundSpec("shirley"), E, y)
    assert auto.ok and auto.hi_auto and auto.hi_eV < 282.0, auto.message


def test_automatic_endpoints_sit_at_the_side_minima_of_the_main_peak() -> None:
    """A peak at 285 eV on a valley-shaped background (minima at 280 and 291 eV, rising to both window edges)."""
    y = 1000.0 + 15.0 * (E - 280.0) ** 2 * (E < 280) + 15.0 * (E - 291.0) ** 2 * (E > 291) + _gauss(E, 285.0, 0.8, 1e4)
    lo, hi = auto_endpoints(E, y)
    assert lo == pytest.approx(280.0, abs=0.25) and hi == pytest.approx(291.0, abs=0.25)
    res = compute_background(BackgroundSpec("linear"), E, y)
    assert res.lo_auto and res.hi_auto and res.segments == [(lo, hi)] and "auto range" in res.message
    typed = compute_background(BackgroundSpec("linear", lo_eV=278.0), E, y)
    assert typed.lo_eV == 278.0 and not typed.lo_auto and typed.hi_auto and "auto / typed range" in typed.message


def test_a_rising_flank_at_the_window_edge_is_not_the_main_peak() -> None:
    y = 500.0 + _gauss(E, 279.0, 0.6, 3e3) + 400.0 * np.clip(E - 286.0, 0.0, None)  # the flank ends higher than the peak
    lo, hi = auto_endpoints(E, y)
    assert lo < 278.0 and 281.0 < hi <= 286.1


def test_the_doublet_partner_is_inside_the_automatic_range() -> None:
    """Ti 2p-like: 2p3/2 at 456 eV, 2p1/2 at +5.9 eV (broader, half the area). Without the splitting the high end falls in the valley
    between the partners; with it, beyond the 2p1/2."""
    e = np.round(np.arange(449.0, 469.0 + 1e-9, 0.1), 6)
    y = 3000.0 + _gauss(e, 456.0, 0.8, 4e3) + _gauss(e, 461.9, 1.2, 1.33e3) + 40.0 * (e - 449.0)
    assert auto_endpoints(e, y)[1] < 461.0
    assert auto_endpoints(e, y, partner_eV=6.1)[1] > 463.0
    assert compute_background(BackgroundSpec("shirley"), e, y, partner_eV=6.1).hi_eV > 463.0


def test_shirley_lying_above_the_data_is_rejected_and_linear_warns() -> None:
    """Data with a dip below the straight line between the endpoints: the Shirley and the straight line pass above the data there by
    far more than the noise."""
    y = 1000.0 + _gauss(E, 283.0, 0.7, 8e3) - 300.0 * np.exp(-0.5 * ((E - 289.0) / 1.5) ** 2) + RNG.normal(0.0, 10.0, E.size)
    res = compute_background(BackgroundSpec("shirley", **FULL), E, y)
    assert not res.ok and "lies above the data" in res.message and "narrow the range" in res.message
    lin = compute_background(BackgroundSpec("linear", **FULL), E, y)
    assert lin.ok and lin.warnings and "Warning: the background lies above the data" in lin.message


def test_noise_alone_never_counts_as_above_the_data() -> None:
    """A clean Shirley step with counting-like noise: no rejection (the rule is beyond the noise, on a smoothed difference)."""
    peak = _gauss(E, 285.0, 0.8, 2.0e4)
    cum = _cumtrapz(E, peak)
    y0 = peak + 1000.0 + 800.0 * cum / cum[-1]
    for seed in range(20):
        y = y0 + np.random.default_rng(seed).normal(0.0, np.sqrt(y0))
        assert compute_background(BackgroundSpec("shirley", **FULL), E, y).ok, seed
