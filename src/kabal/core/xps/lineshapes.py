"""XPS line shapes (Phase 14c; design section 7.1).

* **GL(m)**, the CasaXPS product form: ``exp(−4 ln2 (1 − m/100) u²) / (1 + 4 (m/100) u²)`` with u = (x − E)/F, m = 0 … 100
  (% Lorentzian), height 1 at the centre. As in CasaXPS, F is the width parameter called "FWHM": it is the exact full width at half
  maximum for m = 0 and m = 100 and close to it in between. The area per unit height and unit F, ``gl_unit_area(m)``, is integrated
  numerically (design 7.1) and cached.
* **Pseudo-Voigt** (η = m/100), area-normalised, the same function as the XRD peaks (``core/xrd/peaks.pseudo_voigt``).
* **LA(α, β, m)**, an asymmetric Lorentzian convolved with a Gaussian, in the style of CasaXPS's LA line shape (2026-11-21, third
  round; for metals and graphitic carbon). With L(u) = 1 / (1 + 4 u²), u = (x − E)/F: the high-binding-energy side (x > E, where the
  tail of a metal or of graphitic carbon lies) is L^α and the low side L^β (α < β gives a tail towards high BE; α = β = 1 is a
  Lorentzian of FWHM F). That curve is convolved with a Gaussian whose FWHM is **m in eV** (0 = no convolution). This is NOT
  CasaXPS's exact parametrisation: CasaXPS's third parameter is an integer width index whose meaning was not verified here, so m is
  defined in eV instead, and α, β follow the definition above. Every exponent must exceed 0.5 for the tails to be integrable.
  **Area**: the integral over E ± :data:`LA_AREA_HALF_WIDTH` × F (a finite range, as the tail of L^α with α near 0.5 decays slowly);
  the curve is scaled so that integral equals the component's area. The curve is computed on a uniform grid (at most
  :data:`LA_MAX_POINTS` points, step ≤ F/40 and ≤ m/8) and interpolated onto the data.

Every component of a fit is ``area × shape / (area of the shape)``, so the fitted parameter is the area itself.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from kabal.core.xrd.peaks import pseudo_voigt

SHAPES = ("gl", "pv", "la")
SHAPE_LABELS = {"gl": "GL (product)", "pv": "Pseudo-Voigt", "la": "LA (asymmetric)"}
#: LA: the area is the integral over centre ± this many F (see the module doc)
LA_AREA_HALF_WIDTH = 20.0
#: LA: start values (α, β, m in eV) and the bounds of a free α / β and m (eV)
LA_DEFAULTS = (1.0, 1.0, 0.5)
LA_EXP_BOUNDS = (0.55, 20.0)
LA_M_BOUNDS = (0.0, 3.0)
LA_MAX_POINTS = 40001
LN2 = math.log(2.0)


def gl(x: np.ndarray, center: float, fwhm: float, m: float) -> np.ndarray:
    """GL(m), height 1 (CasaXPS product form)."""
    f = m / 100.0
    u2 = ((np.asarray(x, dtype=float) - center) / fwhm) ** 2
    return np.exp(-4.0 * LN2 * (1.0 - f) * u2) / (1.0 + 4.0 * f * u2)


@lru_cache(maxsize=512)
def _gl_unit_area_cached(m_key: float) -> float:
    from scipy.integrate import quad

    f = m_key / 100.0

    def g(u: float) -> float:
        return math.exp(-4.0 * LN2 * (1.0 - f) * u * u) / (1.0 + 4.0 * f * u * u)

    val, _err = quad(g, -np.inf, np.inf, limit=200, epsabs=1e-12, epsrel=1e-10)
    return float(val)


def gl_unit_area(m: float) -> float:
    """∫ GL(m) du for F = 1 and height 1 (m = 0: √(π / (4 ln2)); m = 100: π/2)."""
    return _gl_unit_area_cached(round(float(min(max(m, 0.0), 100.0)), 6))


def la_curve(x: np.ndarray, center: float, fwhm: float, alpha: float, beta: float, m: float, area: float) -> np.ndarray:
    """LA(α, β, m) of integrated ``area`` over centre ± :data:`LA_AREA_HALF_WIDTH` × ``fwhm`` (module doc)."""
    x = np.asarray(x, dtype=float)
    f = float(fwhm)
    if not (f > 0 and math.isfinite(f)) or not (alpha > 0.5 and beta > 0.5) or m < 0:
        raise ValueError("LA needs F > 0, α and β above 0.5 and m ≥ 0.")
    half = LA_AREA_HALF_WIDTH * f
    pad = 4.0 * m
    lo = min(center - half, float(x.min()) if x.size else center) - pad
    hi = max(center + half, float(x.max()) if x.size else center) + pad
    step = min(f / 40.0, m / 8.0 if m > 0 else math.inf)
    n = int(min(LA_MAX_POINTS, math.ceil((hi - lo) / step) + 1))
    u = np.linspace(lo, hi, n)
    t = 1.0 / (1.0 + 4.0 * ((u - center) / f) ** 2)
    curve = np.where(u >= center, t**alpha, t**beta)
    if m > 0:
        from scipy.signal import fftconvolve

        du = u[1] - u[0]
        sigma = m / (2.0 * math.sqrt(2.0 * LN2))
        nk = math.ceil(4.0 * sigma / du)
        k = np.arange(-nk, nk + 1) * du
        g = np.exp(-0.5 * (k / sigma) ** 2)
        curve = fftconvolve(curve, g / g.sum(), mode="same")
    inside = (u >= center - half) & (u <= center + half)
    norm = float(np.trapezoid(curve[inside], u[inside]))
    return area * np.interp(x, u, curve) / norm if norm > 0 else np.zeros_like(x)


def profile(
    shape: str, x: np.ndarray, center: float, fwhm: float, mix: float, area: float, la: tuple[float, float, float] | None = None
) -> np.ndarray:
    """One peak of integrated ``area`` (``mix`` = % Lorentzian, 0 … 100; ``la`` = (α, β, m) of the LA shape)."""
    if shape == "la":
        a, b, m = la or LA_DEFAULTS
        return la_curve(x, center, fwhm, a, b, m, area)
    if shape == "pv":
        return pseudo_voigt(np.asarray(x, dtype=float), center, fwhm, min(max(mix, 0.0), 100.0) / 100.0, area)
    return area * gl(x, center, fwhm, mix) / (fwhm * gl_unit_area(mix))


def height_of(shape: str, fwhm: float, mix: float, area: float, la: tuple[float, float, float] | None = None) -> float:
    """The peak height of a component of this area (LA: the maximum, which a Gaussian convolution moves off the centre a little)."""
    if shape == "la":
        x = np.linspace(-3.0 * fwhm, 3.0 * fwhm, 601)
        return float(np.max(profile(shape, x, 0.0, fwhm, mix, area, la)))
    return float(profile(shape, np.array([0.0]), 0.0, fwhm, mix, area)[0])


def area_for_height(shape: str, fwhm: float, mix: float, height: float, la: tuple[float, float, float] | None = None) -> float:
    """The area that gives this peak height."""
    unit = height_of(shape, fwhm, mix, 1.0, la)
    return float(height / unit) if unit > 0 else 0.0


__all__ = [
    "LA_AREA_HALF_WIDTH", "LA_DEFAULTS", "LA_EXP_BOUNDS", "LA_M_BOUNDS", "SHAPES", "SHAPE_LABELS", "area_for_height", "gl", "gl_unit_area",
    "height_of", "la_curve", "profile",
]  # fmt: skip
