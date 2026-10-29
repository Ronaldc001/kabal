"""Consolidation run: 2θ alignment and smoothing of a pattern difference (synthetic patterns with a known shift)."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.difference import difference, estimate_shift, smooth_difference


def _pattern(shift: float = 0.0, seed: int | None = None) -> tuple[np.ndarray, np.ndarray]:
    x = np.arange(15.0, 65.0, 0.02)
    y = 5.0 + sum(
        a * np.exp(-0.5 * ((x - c - shift) / 0.1) ** 2)
        for c, a in ((28.4, 100.0), (33.1, 40.0), (47.3, 70.0), (56.0, 25.0))
    )
    if seed is not None:
        y = y + np.random.default_rng(seed).normal(0.0, 1.0, x.size)
    return x, y


@pytest.mark.parametrize("shift", [0.0, 0.07, -0.13, 0.31])
def test_the_estimated_shift_recovers_a_known_displacement(shift: float) -> None:
    rx, ry = _pattern()
    x, y = _pattern(shift, seed=3)
    assert estimate_shift(rx, ry, x, y) == pytest.approx(shift, abs=0.01)


def test_the_shift_is_zero_when_the_patterns_barely_overlap() -> None:
    rx, ry = _pattern()
    assert estimate_shift(rx, ry, rx + 100.0, ry) == 0.0


def test_an_aligned_difference_of_a_shifted_copy_is_near_zero_and_the_unaligned_one_is_not() -> None:
    rx, ry = _pattern()
    x, y = _pattern(0.15)
    _x, _r, raw = difference(rx, ry, x, y)
    s = estimate_shift(rx, ry, x, y)
    xa, _ri, aligned = difference(rx, ry, x, y, s)
    assert np.nanmax(np.abs(aligned)) < 0.05 * np.nanmax(np.abs(raw))
    assert np.allclose(xa, x - s)


def test_the_difference_is_nan_outside_the_reference_and_smoothing_keeps_the_nan() -> None:
    rx, ry = _pattern()
    x = np.arange(10.0, 70.0, 0.02)
    _xa, _ri, diff = difference(rx, ry, x, np.ones_like(x))
    assert np.isnan(diff[x < 15.0]).all() and np.isfinite(diff[(x > 20.0) & (x < 60.0)]).all()
    sm = smooth_difference(diff, 21)
    assert np.isnan(sm[x < 15.0]).all() and np.isfinite(sm[(x > 20.0) & (x < 60.0)]).all()
    assert smooth_difference(diff, 3) is diff or np.array_equal(
        smooth_difference(diff, 3), diff, equal_nan=True
    )  # fewer than 5 points: off
