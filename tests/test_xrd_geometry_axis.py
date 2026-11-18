"""2026-11-18: the Q grid of scans measured with different wavelengths and a peak expressed in Q or d."""

from __future__ import annotations

import numpy as np

from kabal.core.xrd.geometry import peak_in_axis, two_theta_to_d, two_theta_to_q
from kabal.core.xrd.operando import q_grid

CU, MO = 1.540598, 0.7093


def _pattern(lam: float, q0: float, start: float, end: float, step: float = 0.02) -> tuple[np.ndarray, np.ndarray]:
    """A single reflection at the same Q (hence the same d) seen with another wavelength: it sits at another 2θ."""
    tt = np.arange(start, end, step)
    centre = float(np.degrees(2 * np.arcsin(q0 * lam / (4 * np.pi))))
    return tt, 1000.0 * np.exp(-0.5 * ((tt - centre) / 0.1) ** 2)


def test_the_same_reflection_lands_in_the_same_q_column_whatever_the_wavelength() -> None:
    q0 = 2.2
    pats = [_pattern(CU, q0, 10, 80), _pattern(MO, q0, 5, 40)]
    grid, mat = q_grid(pats, [CU, MO])
    assert mat.shape == (2, grid.size) and np.all(np.diff(grid) > 0)
    peaks = grid[np.argmax(mat, axis=1)]
    assert np.all(np.abs(peaks - q0) < 0.03)  # both rows peak at the true Q to within a column or two
    lo = max(two_theta_to_q(10, CU), two_theta_to_q(5, MO))
    hi = min(two_theta_to_q(79.98, CU), two_theta_to_q(39.98, MO))
    assert abs(grid[0] - lo) < 1e-9 and grid[-1] <= hi + 1e-9


def test_no_common_q_range_is_an_error_not_an_empty_map() -> None:
    import pytest

    with pytest.raises(ValueError, match="no Q range in common"):
        q_grid([_pattern(CU, 1.0, 10, 20), _pattern(MO, 1.0, 60, 70)], [CU, MO])


def test_a_peak_in_q_and_d_uses_the_scans_own_wavelength() -> None:
    c, ce, w, we = peak_in_axis(28.0, 0.01, 0.2, 0.01, "Q", CU)
    assert abs(c - two_theta_to_q(28.0, CU)) < 1e-12
    expected_w = abs(two_theta_to_q(28.1, CU) - two_theta_to_q(27.9, CU))
    assert abs(w - expected_w) < 1e-12 and ce is not None and ce > 0 and we is not None and abs(we - 0.01 * expected_w / 0.2) < 1e-12
    cd, _ced, wd, _wed = peak_in_axis(28.0, 0.01, 0.2, 0.01, "d", CU)
    assert abs(cd - two_theta_to_d(28.0, CU)) < 1e-12 and wd > 0
    assert peak_in_axis(28.0, 0.01, 0.2, None, "2theta", CU) == (28.0, 0.01, 0.2, None)
    assert np.isnan(peak_in_axis(28.0, None, float("nan"), None, "Q", CU)[2])
