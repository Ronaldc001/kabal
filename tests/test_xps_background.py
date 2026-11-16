"""Phase 14b: XPS backgrounds (``core/xps/background.py``) on synthetic spectra with known answers."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.background import (
    BackgroundSpec,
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


def test_endpoint_level_is_the_mean_inside_the_window() -> None:
    y = np.arange(E.size, dtype=float)
    assert endpoint_level(E, y, 276.0, 0.3) == pytest.approx(np.mean(y[:4]))  # 276.0 … 276.3
    assert endpoint_level(E, y, 276.0, 0.0) == pytest.approx(0.0)


def test_linear_background_of_a_straight_line_is_the_line() -> None:
    y = 100.0 + 3.0 * (E - 276.0)
    assert np.allclose(linear(E, y, 0.3), y)


def test_shirley_recovers_a_shirley_step_exactly() -> None:
    """y = peak + I_lo + (I_hi − I_lo) · (peak area below E) / (total peak area): that background is Shirley's fixed point."""
    peak = _gauss(E, 285.0, 0.8, 2.0e4)
    i_lo, i_hi = 1000.0, 1800.0
    cum = _cumtrapz(E, peak)
    true_bg = i_lo + (i_hi - i_lo) * cum / cum[-1]
    bg, c = shirley(E, peak + true_bg, 0.3)
    assert c == pytest.approx((i_hi - i_lo) / cum[-1], rel=1e-3)  # B' = c·(y − B): c = step / peak area
    assert np.max(np.abs(bg - true_bg)) < 1e-3 * (i_hi - i_lo)
    # the same on the files' order (high -> low) through compute_background
    res = compute_background(BackgroundSpec("shirley"), E[::-1], (peak + true_bg)[::-1])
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
    bg, b_fit = tougaard(e, j, avg_eV=0.0, c=c)
    assert b_fit == pytest.approx(b_true, rel=1e-3)
    assert np.max(np.abs((j - bg) - f)) < 1e-2 * f.max()


def test_split_range_gives_two_backgrounds_and_a_joint_range_one() -> None:
    peak = _gauss(E, 280.0, 0.6, 5e3) + _gauss(E, 291.0, 0.6, 5e3)
    y = 500.0 + peak
    joint = compute_background(BackgroundSpec("linear"), E, y)
    split = compute_background(BackgroundSpec("linear", split_eV=286.0), E, y)
    assert joint.ok and joint.segments == [(276.0, 296.0)]
    assert split.ok and split.segments == [(276.0, 286.0), (286.0, 296.0)] and "+" in split.message
    bad = compute_background(BackgroundSpec("linear", split_eV=300.0), E, y)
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
    res = compute_background(BackgroundSpec("tougaard"), E, y)
    assert not res.ok and "Tougaard" in res.message


def test_spec_json_round_trip_and_bad_input() -> None:
    spec = BackgroundSpec("tougaard", lo_eV=507.0, hi_eV=540.0, split_eV=None, avg_eV=0.5, tougaard_C=1643.0)
    assert BackgroundSpec.from_json(spec.to_json()) == spec
    assert BackgroundSpec.from_json("not json") == BackgroundSpec()
    assert BackgroundSpec.from_dict({"method": "magic"}) == BackgroundSpec()


def test_shirley_with_a_falling_high_be_end_uses_a_negative_step() -> None:
    peak = _gauss(E, 285.0, 0.8, 2.0e4)
    i_lo, i_hi = 1800.0, 1000.0
    cum = _cumtrapz(E, peak)
    true_bg = i_lo + (i_hi - i_lo) * cum / cum[-1]
    bg, c = shirley(E, peak + true_bg, 0.3)
    assert c < 0 and np.max(np.abs(bg - true_bg)) < 1e-3 * abs(i_hi - i_lo)


def test_no_shirley_step_fits_data_that_keep_rising_past_the_peak() -> None:
    """The user's S 2p / Cl 2p / Li 1s windows of cycled samples: the high-BE end lies far above any Shirley step of the peak (the
    plain iteration diverged on them). The result says so and what to do; it is not a background that hugs the data."""
    peak = _gauss(E, 278.5, 0.6, 3.0e3)
    y = 400.0 + peak + 25.0 * np.clip(E - 280.0, 0.0, None) ** 1.2  # a rising flank after the peak
    res = compute_background(BackgroundSpec("shirley"), E, y)
    assert not res.ok and "narrow the range" in res.message and "Linear or Tougaard" in res.message
    assert compute_background(BackgroundSpec("linear"), E, y).ok
