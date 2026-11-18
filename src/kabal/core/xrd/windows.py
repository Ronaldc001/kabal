"""Named 2θ windows around reflections, without a CIF (2026-11-17): the integrated area of a window after a local linear baseline,
the "Reference peak (area)" normalisation (an internal standard, e.g. an isolated LPSCl reflection at 60 wt%), and peak-window
tracking (area, centre and FWHM of each window across a series, with 1σ).

* **Local baseline**: the straight line through the mean intensity of the :data:`END_POINTS` points at each end of the window; the
  area is the trapezoid integral of the data minus that line over the window (deg × intensity). It does not depend on whether the
  pattern was baseline-corrected before.
* **1σ of an area** from counting statistics when the counts are known: σ_A = Δ2θ · √(Σ counts in the window), the baseline's own
  noise neglected (stated). Without counts, no σ.
* **Centre and FWHM** from a pseudo-Voigt fit in the window (``core.xrd.peaks.fit_peaks``, its 1σ scaled by the reduced χ²).
* **Reference-peak checks** across a series: missing (area not above 3σ, or not positive), shifted (centre more than
  :data:`SHIFT_FRACTION` of the window width from the median centre) or broadened (FWHM above :data:`BROADEN_FACTOR` × the median).
Pure functions; no I/O.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np

END_POINTS = 3
SHIFT_FRACTION = 0.25
BROADEN_FACTOR = 1.5
MISSING_SIGMAS = 3.0
_LINE = re.compile(r"^\s*(?P<name>.+?)\s*[:=]?\s+(?P<lo>[-+]?\d+(?:[.,]\d+)?)\s*(?:-|–|to|\s)\s*(?P<hi>[-+]?\d+(?:[.,]\d+)?)\s*$")


@dataclass(frozen=True)
class PeakWindow:
    name: str
    lo: float
    hi: float

    @property
    def width(self) -> float:
        return self.hi - self.lo

    def to_text(self) -> str:
        return f"{self.name}: {self.lo:.7g}–{self.hi:.7g}"


def parse_windows(text: str) -> list[PeakWindow]:
    """One window per line: ``name: lo–hi`` (``-``, ``–``, ``to`` or a space between the ends; a decimal comma is read). Raises
    ``ValueError`` naming the line that cannot be read, an empty range or a repeated name."""
    out: list[PeakWindow] = []
    for k, raw in enumerate((text or "").splitlines(), start=1):
        if not raw.strip():
            continue
        m = _LINE.match(raw)
        if m is None:
            raise ValueError(f"Line {k} ('{raw.strip()}'): write 'name: from–to' in the unit of the chosen axis, e.g. 'LPSCl (220): 29.5–30.5' (° 2θ).")
        lo, hi = (float(m.group(g).replace(",", ".")) for g in ("lo", "hi"))
        lo, hi = min(lo, hi), max(lo, hi)
        if not hi - lo > 0:
            raise ValueError(f"Line {k}: the window {lo:g}–{hi:g} is empty.")
        name = m.group("name").strip().rstrip(":").strip()
        if any(w.name.casefold() == name.casefold() for w in out):
            raise ValueError(f"Line {k}: the name '{name}' is used twice.")
        out.append(PeakWindow(name, lo, hi))
    return out


def windows_text(windows: list[PeakWindow]) -> str:
    return "\n".join(w.to_text() for w in windows)


def windows_to_q(windows: list[PeakWindow], axis: str, wavelength_A: float) -> list[PeakWindow]:
    """Windows typed on ``axis`` as windows in Q (Å⁻¹), the form the project stores (independent of the radiation)."""
    from kabal.core.xrd.geometry import window_to_q

    out = []
    for w in windows:
        try:
            lo, hi = window_to_q(w.lo, w.hi, axis, wavelength_A)
        except ValueError as exc:
            raise ValueError(f"{w.name}: {exc}") from exc
        out.append(PeakWindow(w.name, round(lo, 7), round(hi, 7)))
    return out


def windows_from_q(windows: list[PeakWindow], axis: str, wavelength_A: float) -> list[PeakWindow]:
    """Windows stored in Q as windows on ``axis`` for one wavelength; a window that does not exist there is left out."""
    from kabal.core.xrd.geometry import window_from_q

    out = []
    for w in windows:
        got = window_from_q(w.lo, w.hi, axis, wavelength_A)
        if got is not None:
            out.append(PeakWindow(w.name, round(got[0], 4), round(got[1], 4)))
    return out


@dataclass(frozen=True)
class WindowArea:
    area: float
    sigma: float | None
    n_points: int


def window_area(two_theta: np.ndarray, y: np.ndarray, lo: float, hi: float, counts: np.ndarray | None = None) -> WindowArea:
    """The integrated area of ``y`` in ``[lo, hi]`` above the local linear baseline (see the module doc); NaN when the window holds
    fewer than ``2 × END_POINTS + 1`` points."""
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    sel = (tt >= lo) & (tt <= hi) & np.isfinite(yy)
    n = int(sel.sum())
    if n < 2 * END_POINTS + 1:
        return WindowArea(float("nan"), None, n)
    x, v = tt[sel], yy[sel]
    order = np.argsort(x)
    x, v = x[order], v[order]
    x0, x1 = float(np.mean(x[:END_POINTS])), float(np.mean(x[-END_POINTS:]))
    y0, y1 = float(np.mean(v[:END_POINTS])), float(np.mean(v[-END_POINTS:]))
    base = y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 != x0 else np.full(x.shape, y0)
    area = float(np.trapezoid(v - base, x))
    sigma = None
    if counts is not None:
        c = np.asarray(counts, dtype=float)[sel]
        step = float(np.median(np.diff(x))) if x.size > 1 else 0.0
        sigma = float(step * math.sqrt(max(float(np.nansum(np.clip(c, 0, None))), 0.0)))
    return WindowArea(area, sigma, n)


def reference_area(two_theta: np.ndarray, y: np.ndarray, lo: float, hi: float) -> float:
    """The factor of the "Reference peak (area)" normalisation; raises ``ValueError`` when it is not positive (no peak there)."""
    a = window_area(two_theta, y, lo, hi).area
    if not (math.isfinite(a) and a > 0):
        raise ValueError(f"No reference peak in {lo:g}–{hi:g}° 2θ (its baseline-corrected area is {a:.3g}).")
    return a


@dataclass(frozen=True)
class WindowMetrics:
    """Area (± 1σ), centre and FWHM (± 1σ) of one window in one pattern; ``note`` says what failed."""

    area: float
    area_err: float | None
    centre: float | None
    centre_err: float | None
    fwhm: float | None
    fwhm_err: float | None
    note: str | None = None


def window_metrics(
    two_theta: np.ndarray, y: np.ndarray, window: PeakWindow, counts: np.ndarray | None = None
) -> WindowMetrics:
    """The three numbers of a tracked window (see the module doc)."""
    from kabal.core.xrd.peaks import fit_peaks

    a = window_area(two_theta, y, window.lo, window.hi, counts)
    centre = centre_err = fwhm = fwhm_err = None
    note = None
    if not math.isfinite(a.area):
        return WindowMetrics(a.area, None, None, None, None, None, f"fewer than {2 * END_POINTS + 1} points in the window")
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    sigma = np.sqrt(np.clip(np.asarray(counts, dtype=float), 1.0, None)) if counts is not None else None
    try:
        fits = fit_peaks(tt, yy, [0.5 * (window.lo + window.hi)], window_deg=window.width, mode="peak", sigma=sigma,
                         fwhm_guess=max(window.width / 4.0, 0.02))  # fmt: skip
    except ValueError as exc:
        fits, note = [], str(exc)
    if fits and fits[0].converged and window.lo <= fits[0].position <= window.hi:
        f = fits[0]
        centre, centre_err, fwhm, fwhm_err = f.position, f.position_err, f.fwhm, f.fwhm_err
    elif note is None:
        note = "the peak fit did not converge inside the window"
    return WindowMetrics(a.area, a.sigma, centre, centre_err, fwhm, fwhm_err, note)


def reference_warnings(names: list[str], metrics: list[WindowMetrics], window: PeakWindow, unit: str = "°") -> list[str]:
    """The checks of the reference peak across the patterns of a comparison (see the module doc). ``window``, the centres and the
    widths are all in one unit, named ``unit`` in the messages (degrees 2θ by default, Å⁻¹ when they were converted to Q)."""
    out: list[str] = []
    present: list[bool] = []
    for name, m in zip(names, metrics, strict=True):
        missing = not (math.isfinite(m.area) and m.area > 0) or (m.area_err is not None and m.area < MISSING_SIGMAS * m.area_err)
        present.append(not missing)
        if missing:
            out.append(f"{name}: the reference peak ({window.lo:g}–{window.hi:g}{unit}) is missing or below {MISSING_SIGMAS:g}σ")
    # a pattern without the peak has a meaningless fit: it is not judged for shift or width
    centres = [m.centre for m, ok in zip(metrics, present, strict=True) if ok and m.centre is not None]
    widths = [m.fwhm for m, ok in zip(metrics, present, strict=True) if ok and m.fwhm is not None]
    if len(centres) >= 2:
        med = float(np.median(centres))
        for name, m, ok in zip(names, metrics, present, strict=True):
            if ok and m.centre is not None and abs(m.centre - med) > SHIFT_FRACTION * window.width:
                out.append(f"{name}: the reference peak is shifted ({m.centre:.4g}{unit} vs median {med:.4g}{unit})")
    if len(widths) >= 2:
        medw = float(np.median(widths))
        for name, m, ok in zip(names, metrics, present, strict=True):
            if ok and m.fwhm is not None and medw > 0 and m.fwhm > BROADEN_FACTOR * medw:
                out.append(f"{name}: the reference peak is broadened (FWHM {m.fwhm:.4g}{unit} vs median {medw:.4g}{unit})")
    return out


__all__ = [
    "BROADEN_FACTOR",
    "END_POINTS",
    "SHIFT_FRACTION",
    "PeakWindow",
    "WindowArea",
    "WindowMetrics",
    "parse_windows",
    "reference_area",
    "reference_warnings",
    "window_area",
    "window_metrics",
    "windows_from_q",
    "windows_text",
    "windows_to_q",
]
