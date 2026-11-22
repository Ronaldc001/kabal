"""Round 1122g, part C: the Shirley scan never evaluates an unstable step (no overflow), and its background matches an independent
iterative (Proctor–Sherwood) Shirley through the same end levels.

Synthetic spectra with known shape: a Gaussian peak (FWHM 1.5 eV, height 5000 c/s) on a sigmoid step of 400 c/s, rising or falling
towards high binding energy, 0.1 eV steps, Gaussian noise σ = 10 c/s (seed 1).
"""

from __future__ import annotations

import warnings

import numpy as np
import pytest

from kabal.core.xps.background import SHIRLEY_C_GRID, BackgroundSpec, compute_background, shirley_grid


def _iterative_shirley(e: np.ndarray, y: np.ndarray, i_lo: float, i_hi: float) -> np.ndarray:
    """B = I_lo + (I_hi − I_lo)·∫_{E_lo}^{E}(y − B) / ∫_{E_lo}^{E_hi}(y − B), iterated to a fixed point (e ascending)."""
    b = np.full_like(y, i_lo, dtype=float)
    for _ in range(500):
        d = y - b
        cum = np.concatenate([[0.0], np.cumsum(0.5 * (d[1:] + d[:-1]) * np.diff(e))])
        nb = i_lo + (i_hi - i_lo) * cum / cum[-1]
        if np.max(np.abs(nb - b)) < 1e-10 * np.max(np.abs(y)):
            return nb
        b = nb
    return b


def _spectrum(direction: float) -> tuple[np.ndarray, np.ndarray]:
    e = np.arange(500.0, 540.0, 0.1)
    rng = np.random.default_rng(1)
    step = 700 + direction * 200 * np.tanh((e - 520) / 1.2)
    return e, step + 5000 * np.exp(-4 * np.log(2) * ((e - 520) / 1.5) ** 2) + rng.normal(0, 10, e.size)


def test_scan_stays_below_one_over_h() -> None:
    e = np.arange(500.0, 540.0, 0.1)
    g = shirley_grid(e)
    assert g.max() * 0.1 < 1.0 and g.size < SHIRLEY_C_GRID.size and g[0] == 0.0


@pytest.mark.parametrize("direction", [1.0, -1.0])
def test_typed_range_no_overflow_and_matches_the_iterative_shirley(direction: float) -> None:
    e, y = _spectrum(direction)
    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)  # the falling step overflowed before the fix
        res = compute_background(BackgroundSpec(lo_eV=505.0, hi_eV=535.0), e, y)
    assert res.ok, res.message
    bg = np.asarray(res.background, dtype=float)
    m = np.isfinite(bg)
    ref = _iterative_shirley(e[m], y[m], float(bg[m][0]), float(bg[m][-1]))
    assert np.max(np.abs(bg[m] - ref)) < 1e-6 * (y.max() - y.min())
    assert (res.shirley_c[0] < 0) == (direction < 0)
