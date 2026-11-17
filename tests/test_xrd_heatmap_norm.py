"""Phase 11b: heatmap row normalisation (required; area / max / reference peak) on synthetic data with known answers."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.heatmap import NORMALISATIONS, normalise_rows
from tests.xrd_fixtures import pseudo_voigt


def _matrix() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    grid = np.arange(10.0, 50.0, 0.02)
    areas = np.array([100.0, 300.0, 50.0])
    heights = np.array([1.0, 2.0, 4.0])  # of the reference reflection at 28.4
    rows = []
    for a, h in zip(areas, heights, strict=True):
        ref = pseudo_voigt(grid, 28.4, 0.1, 0.5, 1.0)
        ref = ref / ref.max() * h
        other = pseudo_voigt(grid, 40.0, 0.12, 0.5, a)
        rows.append(ref + other)
    return grid, np.vstack(rows), areas


def test_normalisation_is_required_and_there_is_no_none() -> None:
    assert NORMALISATIONS == ("area", "max", "peak", "ref_area")
    grid, m, _ = _matrix()
    with pytest.raises(ValueError, match="Choose how to normalise"):
        normalise_rows(grid, m, "none")
    with pytest.raises(ValueError, match="2θ of the internal reference"):
        normalise_rows(grid, m, "peak")
    with pytest.raises(ValueError, match="outside the 2θ range"):
        normalise_rows(grid, m, "peak", ref_two_theta=80.0)


def test_area_normalisation_gives_equal_areas_over_the_common_range() -> None:
    grid, m, _ = _matrix()
    out = normalise_rows(grid, m, "area")
    areas = np.trapezoid(out.matrix, grid, axis=1)
    np.testing.assert_allclose(areas, 1.0, rtol=1e-12)
    assert "relative" in out.note and "area" in out.note and out.skipped == []
    win = normalise_rows(grid, m, "area", window=(35.0, 45.0))  # a chosen common range
    sel = (grid >= 35.0) & (grid <= 45.0)
    np.testing.assert_allclose(np.trapezoid(win.matrix[:, sel], grid[sel], axis=1), 1.0, rtol=1e-12)


def test_max_normalisation_puts_every_row_maximum_at_one() -> None:
    grid, m, _ = _matrix()
    out = normalise_rows(grid, m, "max")
    np.testing.assert_allclose(np.nanmax(out.matrix, axis=1), 1.0, rtol=1e-12)
    np.testing.assert_allclose(out.factors, m.max(axis=1))


def test_reference_peak_normalisation_makes_that_reflection_equal_in_every_row() -> None:
    grid, m, _ = _matrix()
    out = normalise_rows(grid, m, "peak", ref_two_theta=28.4)
    sel = (grid >= 28.1) & (grid <= 28.7)
    np.testing.assert_allclose(out.matrix[:, sel].max(axis=1), 1.0, rtol=1e-9)
    assert "28.4" in out.note
    # every other point is the measured intensity divided by that row's own reference height
    i40 = np.argmin(abs(grid - 40.0))
    np.testing.assert_allclose(out.matrix[:, i40], m[:, i40] / m[:, sel].max(axis=1), rtol=1e-12)
    # and the heights of the reference reflection (1, 2, 4) are what the divisors follow, to within the tail of the other peak
    np.testing.assert_allclose(out.factors, [1.0, 2.0, 4.0], rtol=0.02)


def test_a_row_that_cannot_be_normalised_is_left_out_and_reported() -> None:
    grid, m, _ = _matrix()
    m = m.copy()
    m[1, :] = 0.0
    out = normalise_rows(grid, m, "area")
    assert out.skipped == [1] and np.isnan(out.matrix[1]).all() and np.isfinite(out.matrix[0]).all()
    assert "1 pattern(s) could not be normalised" in out.note
