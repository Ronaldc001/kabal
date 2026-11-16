"""XPS line shapes (Phase 14c; design section 7.1).

* **GL(m)**, the CasaXPS product form: ``exp(−4 ln2 (1 − m/100) u²) / (1 + 4 (m/100) u²)`` with u = (x − E)/F, m = 0 … 100
  (% Lorentzian), height 1 at the centre. As in CasaXPS, F is the width parameter called "FWHM": it is the exact full width at half
  maximum for m = 0 and m = 100 and close to it in between. The area per unit height and unit F, ``gl_unit_area(m)``, is integrated
  numerically (design 7.1) and cached.
* **Pseudo-Voigt** (η = m/100), area-normalised, the same function as the XRD peaks (``core/xrd/peaks.pseudo_voigt``).

Every component of a fit is ``area × shape / (area of the shape)``, so the fitted parameter is the area itself.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from kabal.core.xrd.peaks import pseudo_voigt

SHAPES = ("gl", "pv")
SHAPE_LABELS = {"gl": "GL (product)", "pv": "Pseudo-Voigt"}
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


def profile(shape: str, x: np.ndarray, center: float, fwhm: float, mix: float, area: float) -> np.ndarray:
    """One peak of integrated ``area`` (``mix`` = % Lorentzian, 0 … 100)."""
    if shape == "pv":
        return pseudo_voigt(np.asarray(x, dtype=float), center, fwhm, min(max(mix, 0.0), 100.0) / 100.0, area)
    return area * gl(x, center, fwhm, mix) / (fwhm * gl_unit_area(mix))


def height_of(shape: str, fwhm: float, mix: float, area: float) -> float:
    """The peak height of a component of this area."""
    return float(profile(shape, np.array([0.0]), 0.0, fwhm, mix, area)[0])


def area_for_height(shape: str, fwhm: float, mix: float, height: float) -> float:
    """The area that gives this peak height."""
    unit = height_of(shape, fwhm, mix, 1.0)
    return float(height / unit) if unit > 0 else 0.0


__all__ = ["SHAPES", "SHAPE_LABELS", "area_for_height", "gl", "gl_unit_area", "height_of", "profile"]
