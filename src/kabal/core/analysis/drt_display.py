"""Display scaling of the DRT evolution views (Phase 9b.3): cascade offset, heatmap colour limit and colour transforms.

Pure numpy (no UI). The ends of a DRT curve lie near the measured frequency limits and are poorly determined (a
peak there is flagged ``near_limit``); a single spike in such a region must not set the offset of the cascade or the
colour scale of the heatmap. The near-limit band is the same one ``derive_peaks`` uses: f_c within
``NEAR_LIMIT_DECADES`` of the measured f_max or f_min.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from kabal.core.analysis.drt import NEAR_LIMIT_DECADES

#: Percentile of gamma (inside the valid band) that sets the colour limit of the heatmap.
ROBUST_PERCENTILE = 99.0
COLOR_SCALES = ("linear", "sqrt", "log")
#: ``log`` colour scale: values below limit * LOG_FLOOR_RATIO take the lowest colour (3 decades are shown).
LOG_FLOOR_RATIO = 1e-3


def valid_tau_mask(tau: np.ndarray, f_min_hz: float | None, f_max_hz: float | None) -> np.ndarray:
    """True where f_c = 1/(2 pi tau) is farther than ``NEAR_LIMIT_DECADES`` from both measured frequency limits.

    Without a known frequency range everything is valid.
    """
    tau = np.asarray(tau, dtype=float)
    if f_min_hz is None or f_max_hz is None:
        return np.ones(tau.shape, dtype=bool)
    f_c = 1.0 / (2.0 * math.pi * tau)
    return (f_c <= f_max_hz / 10**NEAR_LIMIT_DECADES) & (f_c >= f_min_hz * 10**NEAR_LIMIT_DECADES)


def tau_window_mask(tau: np.ndarray, tau_min: float | None, tau_max: float | None) -> np.ndarray:
    """True where ``tau_min <= tau <= tau_max`` (an empty bound is open)."""
    tau = np.asarray(tau, dtype=float)
    m = np.ones(tau.shape, dtype=bool)
    if tau_min is not None:
        m &= tau >= tau_min
    if tau_max is not None:
        m &= tau <= tau_max
    return m


def parse_tau_range(lo_text: str, hi_text: str) -> tuple[float | None, float | None, str]:
    """``(tau_min, tau_max, message)`` from two text fields (seconds). An invalid or reversed range is ignored with a message."""
    out: list[float | None] = []
    for text in (lo_text, hi_text):
        text = (text or "").strip().replace(",", ".")
        if not text:
            out.append(None)
            continue
        try:
            v = float(text)
        except ValueError:
            return None, None, f"Invalid τ bound {text!r}: showing the full range."
        if not v > 0.0 or not math.isfinite(v):
            return None, None, f"τ bounds must be positive: showing the full range (got {text})."
        out.append(v)
    lo, hi = out
    if lo is not None and hi is not None and lo >= hi:
        return None, None, "τ min must be below τ max: showing the full range."
    return lo, hi, ""


def robust_peak_gamma(
    tau: np.ndarray,
    gamma: np.ndarray,
    f_min_hz: float | None,
    f_max_hz: float | None,
    tau_min: float | None = None,
    tau_max: float | None = None,
) -> float:
    """Largest gamma of a curve inside the valid band and the τ window (the whole curve when that is empty)."""
    tau = np.asarray(tau, dtype=float)
    gamma = np.asarray(gamma, dtype=float)
    window = tau_window_mask(tau, tau_min, tau_max)
    m = valid_tau_mask(tau, f_min_hz, f_max_hz) & window
    if not m.any():
        m = window if window.any() else np.ones(tau.shape, dtype=bool)
    return float(np.max(gamma[m]))


@dataclass(frozen=True)
class CurveLimits:
    """Measured frequency range of one curve (None = unknown)."""

    f_min_hz: float | None
    f_max_hz: float | None


def cascade_offset(
    curves: Sequence[tuple[np.ndarray, np.ndarray, CurveLimits]],
    normalize: bool,
    tau_min: float | None = None,
    tau_max: float | None = None,
) -> float:
    """Automatic cascade offset: 0.6 x the largest curve maximum, near-limit regions left out.

    With ``normalize`` every curve is divided by its own maximum first, so the offset is 0.6.
    """
    if normalize:
        return 0.6
    peak = max(
        (robust_peak_gamma(t, g, lim.f_min_hz, lim.f_max_hz, tau_min, tau_max) for t, g, lim in curves), default=0.0
    )
    return 0.6 * peak if peak > 0 else 1.0


def heatmap_color_limit(
    curves: Sequence[tuple[np.ndarray, np.ndarray, CurveLimits]],
    normalize: bool = False,
    tau_min: float | None = None,
    tau_max: float | None = None,
    percentile: float = ROBUST_PERCENTILE,
) -> float:
    """Colour limit (upper end of the scale): the 99th percentile of gamma over all curves, near-limit bands left out.

    With ``normalize`` each curve is divided by its own robust maximum first (the limit is then close to 1).
    Values above the limit saturate. Returns 1.0 when there is no positive value.
    """
    parts: list[np.ndarray] = []
    for tau, gamma, lim in curves:
        tau = np.asarray(tau, dtype=float)
        gamma = np.asarray(gamma, dtype=float)
        if normalize:
            peak = robust_peak_gamma(tau, gamma, lim.f_min_hz, lim.f_max_hz, tau_min, tau_max)
            gamma = gamma / peak if peak > 0 else gamma
        m = valid_tau_mask(tau, lim.f_min_hz, lim.f_max_hz) & tau_window_mask(tau, tau_min, tau_max)
        if m.any():
            parts.append(gamma[m])
    if not parts:
        return 1.0
    values = np.concatenate(parts)
    limit = float(np.percentile(values, percentile)) if values.size else 0.0
    return limit if limit > 0 and math.isfinite(limit) else 1.0


@dataclass
class ScaledZ:
    """Heatmap values mapped for the chosen colour scale, with colourbar ticks written in gamma units."""

    z: np.ndarray
    zmin: float
    zmax: float
    tickvals: list[float]
    ticktext: list[str]
    clipped_cells: int


def _fmt(v: float) -> str:
    return f"{v:.2g}"


def scale_z(z: np.ndarray, limit: float, scale: str) -> ScaledZ:
    """Map gamma values ``z`` (NaN = no data) to the colour axis: linear, sqrt or log, saturating above ``limit``.

    ``clipped_cells`` counts the cells above the limit. For ``log`` the scale spans ``LOG_FLOOR_RATIO`` x limit to limit.
    """
    if scale not in COLOR_SCALES:
        raise ValueError(f"Unknown colour scale {scale!r}")
    z = np.asarray(z, dtype=float)
    clipped = int(np.count_nonzero(z > limit))
    c = np.clip(z, 0.0, limit)
    fractions = [0.0, 0.25, 0.5, 0.75, 1.0]
    if scale == "linear":
        return ScaledZ(c, 0.0, limit, [f * limit for f in fractions], [_fmt(f * limit) for f in fractions], clipped)
    if scale == "sqrt":
        vals = [f * limit for f in fractions]
        return ScaledZ(
            np.sqrt(c), 0.0, math.sqrt(limit), [math.sqrt(v) for v in vals], [_fmt(v) for v in vals], clipped
        )
    floor = limit * LOG_FLOOR_RATIO
    zl = np.log10(np.maximum(c, floor))
    lo, hi = math.log10(floor), math.log10(limit)
    ticks = [10.0**e for e in range(math.ceil(lo), math.floor(hi) + 1)]
    return ScaledZ(zl, lo, hi, [math.log10(t) for t in ticks], [_fmt(t) for t in ticks], clipped)


def clipped_note(limit: float, unit: str = "Ω") -> str:
    """Colourbar annotation: ``▲ clipped above X Ω`` (or the unit-less value for normalised data)."""
    suffix = f" {unit}" if unit else ""
    return f"▲ clipped above {limit:.3g}{suffix}"


def log10_window(tau: Sequence[float], tau_min: float | None, tau_max: float | None) -> tuple[float, float]:
    """``(lo, hi)`` in log10 tau of the displayed range: the data range cropped by the user's bounds."""
    lo, hi = math.log10(min(tau)), math.log10(max(tau))
    if tau_min is not None:
        lo = max(lo, math.log10(tau_min))
    if tau_max is not None:
        hi = min(hi, math.log10(tau_max))
    if hi <= lo:  # the crop excludes the data: show the full range rather than nothing
        return math.log10(min(tau)), math.log10(max(tau))
    return lo, hi
