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

NORMALISATIONS = ("area", "max", "peak", "ref_area")
DEFAULT_NORMALISATION = "area"
DEFAULT_REF_HALF_WIDTH_DEG = 0.3

LABELS = {
    "area": "area over the common 2θ range", "max": "maximum", "peak": "an internal reference reflection",
    "ref_area": "the area of the reference peak",
}  # fmt: skip
#: the colour limits of a heatmap clip at this percentile of the visible values (2026-11-17; editable)
DEFAULT_CLIP_PCT = 99.0
MODES = ("intensity", "difference")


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
    ref_window: tuple[float, float] | list[float] | None = None,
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
    if method == "ref_area":
        from kabal.core.xrd.windows import window_area

        if not ref_window:
            raise ValueError("Reference peak (area): set the 2θ window of the reference reflection (Compare ▸ Display).")
        lo, hi = float(ref_window[0]), float(ref_window[1])
        for i in range(m.shape[0]):
            finite = np.isfinite(m[i])
            factors[i] = window_area(g[finite], m[i, finite], lo, hi).area if finite.any() else np.nan
        note = (
            f"Intensities are relative: every pattern is divided by the baseline-corrected area of the reference peak "
            f"({lo:g}–{hi:g}° 2θ)."
        )
    elif method == "peak":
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


def difference_rows(matrix: np.ndarray, ref_index: int) -> np.ndarray:
    """Every row minus the reference row (the reference row becomes 0): what grows is positive, what shrinks negative."""
    m = np.asarray(matrix, dtype=float)
    return m - m[int(ref_index)][None, :]


def noise_floor(matrix: np.ndarray) -> float:
    """The noise level of the rows: the robust scatter of second differences (median |Δ²| / 0.6745 / √6), over every row; the floor
    of a logarithmic colour scale, so the noise is not stretched over half the colours."""
    m = np.asarray(matrix, dtype=float)
    if m.ndim != 2 or m.shape[1] < 3:
        return 0.0
    d2 = m[:, :-2] - 2.0 * m[:, 1:-1] + m[:, 2:]
    d2 = d2[np.isfinite(d2)]
    return float(np.median(np.abs(d2)) / 0.6745 / np.sqrt(6.0)) if d2.size else 0.0


#: values below ``k · noise`` are gated out of the √ and log colour scales (drawn black) so the noise is not amplified
DEFAULT_NOISE_K = 3.0


def noise_gate(values: np.ndarray, noise: float | None, k: float = DEFAULT_NOISE_K) -> np.ndarray:
    """``values`` with every value below ``k · noise`` set to NaN (a gap, drawn black). No noise estimate: unchanged."""
    v = np.asarray(values, dtype=float).copy()
    if noise is None or not np.isfinite(noise) or noise <= 0:
        return v
    v[v < float(k) * float(noise)] = np.nan
    return v


def column_normalise(
    matrix: np.ndarray, noise: float | None, k: float = DEFAULT_NOISE_K
) -> tuple[np.ndarray, np.ndarray]:
    """Scale every 2θ column to its own maximum over the scans (rows), so weak and strong peaks are equally bright.

    Returns ``(scaled, masked)``: ``scaled`` in [0, 1] (negative values clipped to 0); ``masked`` is a boolean per column, True where
    the column's maximum is below ``k · noise`` (no real signal at that 2θ): those columns are NaN, never amplified noise."""
    m = np.asarray(matrix, dtype=float)
    with np.errstate(invalid="ignore"):
        top = np.nanmax(np.where(np.isfinite(m), m, -np.inf), axis=0)
    top = np.where(np.isfinite(top), top, 0.0)
    gate = float(k) * float(noise) if (noise is not None and np.isfinite(noise) and noise > 0) else 0.0
    masked = ~(top > max(gate, 0.0))
    out = np.full_like(m, np.nan)
    ok = ~masked
    out[:, ok] = np.clip(m[:, ok], 0.0, None) / top[ok][None, :]
    return out, masked


def colour_limits(
    values: np.ndarray, clip_pct: float = DEFAULT_CLIP_PCT, symmetric: bool = False
) -> tuple[float, float] | None:
    """``(low, high)`` of the colour scale from the VISIBLE values: the ``100 − clip`` and ``clip`` percentiles (so one hot pixel
    does not wash out the weak peaks); ``symmetric`` (difference mode): ± the ``clip`` percentile of |value|, centred on 0."""
    v = np.asarray(values, dtype=float)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return None
    pct = float(min(max(clip_pct, 50.0), 100.0))
    if symmetric:
        top = float(np.percentile(np.abs(v), pct))
        return (-top, top) if top > 0 else None
    lo, hi = float(np.percentile(v, 100.0 - pct)), float(np.percentile(v, pct))
    return (lo, hi) if hi > lo else None


__all__ = [
    "DEFAULT_CLIP_PCT",
    "DEFAULT_NOISE_K",
    "DEFAULT_NORMALISATION",
    "LABELS",
    "MODES",
    "NORMALISATIONS",
    "NormalisedRows",
    "colour_limits",
    "column_normalise",
    "difference_rows",
    "noise_floor",
    "noise_gate",
    "normalise_rows",
]
