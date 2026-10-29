"""Row normalisation of an XRD heatmap (Phase 11b).

A heatmap of patterns taken at different states of charge (or in operando) is only readable when the rows are on a common footing:
different counting times and sample amounts change every row's intensity. Normalisation is therefore **required** (there is no
"none"), and the figure always says that intensities are relative.

* ``area``: each row divided by its integral over the common 2θ range (default: the whole grid) → equal areas
* ``max``: each row divided by its maximum over the common range
* ``peak``: each row divided by the intensity of an internal reference reflection near a chosen 2θ (the maximum within ± half-width)

Pure numpy; the grid and the matrix come from ``core.xrd.operando``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

NORMALISATIONS = ("area", "max", "peak")
DEFAULT_NORMALISATION = "area"
DEFAULT_REF_HALF_WIDTH_DEG = 0.3

LABELS = {"area": "area over the common 2θ range", "max": "maximum", "peak": "an internal reference reflection"}


@dataclass
class NormalisedRows:
    """The normalised matrix, the divisor of every row and what was done (for the note under the figure)."""

    matrix: np.ndarray
    factors: np.ndarray  # NaN for a row that could not be normalised (its row is NaN too)
    note: str
    skipped: list[int] = field(default_factory=list)  # row indices that could not be normalised


def normalise_rows(
    grid: np.ndarray,
    matrix: np.ndarray,
    method: str,
    window: tuple[float, float] | list[float] | None = None,
    ref_two_theta: float | None = None,
    ref_half_width: float = DEFAULT_REF_HALF_WIDTH_DEG,
) -> NormalisedRows:
    """Normalise every row of ``matrix`` (rows = scans, columns = ``grid``).

    ``window`` restricts the common range used by ``area`` and ``max`` (degrees 2θ; ``None`` = the whole grid). ``peak`` needs
    ``ref_two_theta``. A row whose divisor is not positive and finite is returned as NaN and listed in ``skipped``.
    Raises ``ValueError`` for an unknown method (there is no "none") or for ``peak`` without a position.
    """
    if method not in NORMALISATIONS:
        raise ValueError(
            f"Choose how to normalise the heatmap: {', '.join(NORMALISATIONS)} (intensities are only comparable once normalised)."
        )
    g = np.asarray(grid, dtype=float)
    m = np.asarray(matrix, dtype=float)
    if m.ndim != 2 or m.shape[1] != g.size:
        raise ValueError("The matrix must have one column per grid point.")
    factors = np.full(m.shape[0], np.nan)
    if method == "peak":
        if ref_two_theta is None:
            raise ValueError("Enter the 2θ of the internal reference reflection to normalise to.")
        sel = (g >= ref_two_theta - ref_half_width) & (g <= ref_two_theta + ref_half_width)
        if not sel.any():
            raise ValueError(f"The reference position {ref_two_theta:g}° is outside the 2θ range of the scans.")
        for i in range(m.shape[0]):
            factors[i] = float(np.nanmax(m[i, sel])) if np.isfinite(m[i, sel]).any() else np.nan
        note = f"Intensities are relative: every pattern is divided by the height of the reflection at {ref_two_theta:g}° (±{ref_half_width:g}°)."
    else:
        lo, hi = (float(window[0]), float(window[1])) if window is not None else (float(g[0]), float(g[-1]))
        sel = (g >= lo) & (g <= hi)
        if sel.sum() < 2:
            raise ValueError("The normalisation range contains fewer than two points.")
        for i in range(m.shape[0]):
            row = m[i, sel]
            if not np.isfinite(row).any():
                continue
            factors[i] = float(np.trapezoid(np.nan_to_num(row), g[sel])) if method == "area" else float(np.nanmax(row))
        what = "its area" if method == "area" else "its maximum"
        note = f"Intensities are relative: every pattern is divided by {what} over {lo:.1f}–{hi:.1f}° 2θ."
    ok = np.isfinite(factors) & (factors > 0)
    out = np.full_like(m, np.nan)
    out[ok] = m[ok] / factors[ok, None]
    factors = np.where(ok, factors, np.nan)
    skipped = [int(i) for i in np.flatnonzero(~ok)]
    if skipped:
        note += f" {len(skipped)} pattern(s) could not be normalised and are left out."
    return NormalisedRows(out, factors, note, skipped)


__all__ = ["DEFAULT_NORMALISATION", "LABELS", "NORMALISATIONS", "NormalisedRows", "normalise_rows"]
