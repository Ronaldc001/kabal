"""Bragg geometry: 2θ <-> d <-> Q. Every function needs the wavelength (Å); none guesses one."""

from __future__ import annotations

import numpy as np

from kabal.core.xrd.model import Wavelength, require_wavelength

AXES = ("2theta", "d", "Q")
AXIS_LABELS = {"2theta": "2θ (°)", "d": "d (Å)", "Q": "Q (Å⁻¹)"}


def two_theta_to_d(two_theta_deg: np.ndarray | float, wavelength_A: float) -> np.ndarray:
    """d = λ / (2 sin θ), in Å. Non-positive angles give ``nan``."""
    tt = np.asarray(two_theta_deg, dtype=float)
    s = np.sin(np.radians(tt) / 2.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(s > 0, wavelength_A / (2.0 * s), np.nan)


def d_to_two_theta(d_A: np.ndarray | float, wavelength_A: float) -> np.ndarray:
    """2θ in degrees from d; ``nan`` where λ / (2d) > 1 (no reflection)."""
    d = np.asarray(d_A, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        s = wavelength_A / (2.0 * d)
    ok = (s > 0) & (s <= 1)
    return np.where(ok, 2.0 * np.degrees(np.arcsin(np.where(ok, s, 0.0))), np.nan)


def two_theta_to_q(two_theta_deg: np.ndarray | float, wavelength_A: float) -> np.ndarray:
    """Q = 4π sin θ / λ, in Å⁻¹."""
    tt = np.asarray(two_theta_deg, dtype=float)
    return 4.0 * np.pi * np.sin(np.radians(tt) / 2.0) / wavelength_A


def q_to_two_theta(q_invA: np.ndarray | float, wavelength_A: float) -> np.ndarray:
    q = np.asarray(q_invA, dtype=float)
    s = q * wavelength_A / (4.0 * np.pi)
    ok = (s >= 0) & (s <= 1)
    return np.where(ok, 2.0 * np.degrees(np.arcsin(np.where(ok, s, 0.0))), np.nan)


def d_to_q(d_A: np.ndarray | float) -> np.ndarray:
    return 2.0 * np.pi / np.asarray(d_A, dtype=float)


def axis_values(two_theta_deg: np.ndarray, axis: str, wl: Wavelength | None) -> np.ndarray:
    """The x values of ``two_theta_deg`` on ``axis`` ("2theta" needs no wavelength; "d" and "Q" raise without one)."""
    if axis == "2theta":
        return np.asarray(two_theta_deg, dtype=float)
    lam = require_wavelength(wl, f"the {axis} axis")
    if axis == "d":
        return two_theta_to_d(two_theta_deg, lam)
    if axis == "Q":
        return two_theta_to_q(two_theta_deg, lam)
    raise ValueError(f"Unknown axis '{axis}' (use one of {AXES})")


def convert_between_wavelengths(two_theta_deg: np.ndarray, from_A: float, to_A: float) -> np.ndarray:
    """The 2θ at which the same d would appear with another wavelength."""
    return d_to_two_theta(two_theta_to_d(two_theta_deg, from_A), to_A)


def comparison_plan(wavelengths: list[Wavelength | None]) -> tuple[str, list[int], list[str]]:
    """Axis and member scans of a comparison: ``(axis, included indices, notes for the user)``.

    * every wavelength known and equal -> 2θ;
    * every wavelength known, not all equal (mixed radiation) -> d (the angles are not comparable);
    * no wavelength known at all -> 2θ with a warning (the radiation of the scans is unknown);
    * some known, some not -> only the scans with a wavelength are drawn (a scan without one cannot be put on a common axis).
    """
    known = [i for i, w in enumerate(wavelengths) if w is not None and w.known]
    if not known:
        return (
            "2theta",
            list(range(len(wavelengths))),
            [
                "No scan has a known wavelength: shown against 2θ only. Scans measured with different radiation are not comparable in 2θ."
            ],
        )
    notes: list[str] = []
    if len(known) < len(wavelengths):
        left = [str(i + 1) for i in range(len(wavelengths)) if i not in known]
        notes.append(f"Left out (no wavelength): scan(s) {', '.join(left)}.")
    ref = float(wavelengths[known[0]].ka1)  # type: ignore[union-attr,arg-type]
    if all(abs(float(wavelengths[i].ka1) - ref) < 1e-5 for i in known):  # type: ignore[union-attr,arg-type]
        return "2theta", known, notes
    notes.append("The scans use different wavelengths: drawn against d (or Q), not 2θ.")
    return "d", known, notes


#: The wavelength used to convert a typed or stored window when no scan offers one (Cu Kα1); the UI says so when it is used.
DEFAULT_WAVELENGTH_A = 1.5406


def window_to_q(lo: float, hi: float, axis: str, wavelength_A: float) -> tuple[float, float]:
    """A window typed on ``axis`` (2θ in degrees, Q in Å⁻¹ or d in Å) as ``(from, to)`` in Q, the wavelength-independent form that
    the project stores. ``ValueError`` when an end lies outside what the wavelength can reach (2θ ≥ 180°, d < λ / 2)."""
    if axis == "Q":
        a, b = float(lo), float(hi)
    elif axis == "d":
        a, b = (float(v) for v in d_to_q(np.array([lo, hi], dtype=float)))
    else:
        a, b = (float(v) for v in two_theta_to_q(np.array([lo, hi], dtype=float), wavelength_A))
    if not (np.isfinite(a) and np.isfinite(b)):
        raise ValueError("The window cannot be converted to Q.")
    return (min(a, b), max(a, b))


def window_from_q(q_lo: float, q_hi: float, axis: str, wavelength_A: float) -> tuple[float, float] | None:
    """A stored Q window on ``axis`` for one wavelength (``None`` when it does not exist there, e.g. beyond 180° 2θ)."""
    if axis == "Q":
        a, b = float(q_lo), float(q_hi)
    elif axis == "d":
        with np.errstate(divide="ignore", invalid="ignore"):
            a, b = (float(v) for v in 2.0 * np.pi / np.array([q_lo, q_hi], dtype=float))
    else:
        a, b = (float(v) for v in q_to_two_theta(np.array([q_lo, q_hi], dtype=float), wavelength_A))
    if not (np.isfinite(a) and np.isfinite(b)) or a == b:
        return None
    return (min(a, b), max(a, b))


def peak_in_axis(
    centre_tt: float, centre_err: float | None, fwhm_tt: float, fwhm_err: float | None, axis: str, wavelength_A: float,
) -> tuple[float, float | None, float, float | None]:
    """A fitted peak (centre, FWHM and their 1σ, all in degrees 2θ) expressed on ``axis`` with the scan's own wavelength.

    The centre is converted point-wise. Widths are the span of the converted edges (``centre ± half width``), and an error is half
    the span of ``centre ± error``, i.e. a first-order propagation. d (and Q at large angles) are non-linear in 2θ, so a width
    is only exact at the centre. ``"2theta"`` returns the input unchanged; ``nan`` in gives ``nan`` out.
    """
    if axis == "2theta":
        return centre_tt, centre_err, fwhm_tt, fwhm_err
    fn = two_theta_to_d if axis == "d" else two_theta_to_q

    def span(half: float) -> float:
        return abs(float(fn(centre_tt + half, wavelength_A)) - float(fn(centre_tt - half, wavelength_A)))

    c = float(fn(centre_tt, wavelength_A))
    c_err = span(float(centre_err)) / 2.0 if centre_err is not None else None
    w = span(fwhm_tt / 2.0) if np.isfinite(fwhm_tt) else float("nan")
    w_err = (float(fwhm_err) * (w / fwhm_tt)) if (fwhm_err is not None and fwhm_tt and np.isfinite(w)) else None
    return c, c_err, w, w_err
