"""Backgrounds under XPS peaks (Phase 14b; design section 6).

Pure functions on one region ``(binding energy, intensity)``; the stored points never change. The binding-energy axis may run either
way (the PHI files store it high -> low); every function works on an ascending copy and returns the background on the input order.

* **Shirley** (default): B(E) = I_lo + (I_hi − I_lo) · A(E) / A_total, with A(E) the area of (data − B) between the low-BE endpoint
  and E. The usual fixed-point iteration diverged on half of the user's narrow regions (the normalising area swings through zero), so
  the fixed point is solved directly: it obeys B′(E) = c·(y − B) with B(lo) = I_lo, c = (I_hi − I_lo) / A_total. For a given c that is
  a linear recurrence (trapezoids); c is the FIRST root of B_c(hi) = I_hi searched from 0 in the sign of the step (where the iteration
  converges, the two agree). No root, or a root whose background hugs the data (the area between data and background below
  ``SHIRLEY_MIN_AREA_FRACTION`` of the area above the straight line between the endpoints), means no Shirley step fits the range:
  that is reported with what to do (narrow the range, or use Linear / Tougaard), never hidden.
* **Tougaard**: universal cross-section K(T) = B·T / (C + T²)², T = E − E′ ≥ 0 the energy loss; the background at E is
  ∫ K(E − E′) [j(E′) − I_lo] dE′ over E′ from the low-BE endpoint to E, plus I_lo. C = 1643 eV² (design section 6, editable); B is
  fitted so the background meets the data at the high-BE endpoint.
* **Linear**: the straight line between the two endpoint levels.

Endpoint levels are the mean intensity within ``avg_eV`` (default ±0.3 eV, design section 6) of each endpoint inside the range.
A range may be split into two backgrounds at ``split_eV`` (a window that holds two separate lines); a **joint** region (the B21
``O1s`` window, which also holds V 2p) keeps ONE background over the whole window.
"""

from __future__ import annotations

import itertools
import json
import math
from dataclasses import asdict, dataclass, field

import numpy as np

METHODS = ("shirley", "tougaard", "linear", "none")
METHOD_LABELS = {"shirley": "Shirley", "tougaard": "Tougaard", "linear": "Linear", "none": "None"}
DEFAULT_METHOD = "shirley"
ENDPOINT_AVG_EV = 0.3
#: a Shirley background must leave at least this share of the area that a straight background leaves (proposal, 2026-11-16)
SHIRLEY_MIN_AREA_FRACTION = 0.2
#: the search for c (per eV): a log grid from 1e-4 to 10^2.5 in the sign of the step, refined by Brent's method
SHIRLEY_C_GRID = np.concatenate([[0.0], np.logspace(-4, 2.5, 80)])
TOUGAARD_C_EV2 = 1643.0
MIN_POINTS = 5


@dataclass(frozen=True)
class BackgroundSpec:
    """The user's background choice for one region (stored as JSON with the sample). Energies are on the AS-MEASURED axis, so a
    later calibration moves the range with the peaks; ``None`` = the window edge."""

    method: str = DEFAULT_METHOD
    lo_eV: float | None = None
    hi_eV: float | None = None
    #: two backgrounds, split at this energy (``None`` = one background over the range, the joint case)
    split_eV: float | None = None
    avg_eV: float = ENDPOINT_AVG_EV
    tougaard_C: float = TOUGAARD_C_EV2

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_dict(cls, d: object) -> BackgroundSpec:
        if not isinstance(d, dict):
            return cls()
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        try:
            spec = cls(**known)
        except TypeError:
            return cls()
        return spec if spec.method in METHODS else cls()

    @classmethod
    def from_json(cls, text: str | None) -> BackgroundSpec:
        try:
            return cls.from_dict(json.loads(text)) if text else cls()
        except ValueError:
            return cls()

    @property
    def label(self) -> str:
        return METHOD_LABELS.get(self.method, self.method)


@dataclass(frozen=True)
class BackgroundResult:
    """``background`` on the input axis order (NaN outside the range); ``ok`` False = no background (``message`` says why)."""

    background: np.ndarray
    ok: bool
    message: str
    segments: list[tuple[float, float]] = field(default_factory=list)
    shirley_c: list[float] = field(default_factory=list)
    tougaard_B: list[float] = field(default_factory=list)


def endpoint_level(e: np.ndarray, y: np.ndarray, at: float, avg_eV: float) -> float:
    """Mean of ``y`` within ``avg_eV`` of ``at`` (``e`` ascending); the nearest point when the window holds none."""
    m = np.abs(e - at) <= avg_eV + 1e-12
    if not m.any():
        return float(y[int(np.argmin(np.abs(e - at)))])
    return float(np.mean(y[m]))


def endpoint_point(e: np.ndarray, y: np.ndarray, at: float, avg_eV: float) -> tuple[float, float]:
    """``(mean energy, mean intensity)`` of the points within ``avg_eV`` of ``at``: inside a range the window is one-sided, so its level
    belongs to its mean energy, not to the endpoint itself."""
    m = np.abs(e - at) <= avg_eV + 1e-12
    if not m.any():
        i = int(np.argmin(np.abs(e - at)))
        return float(e[i]), float(y[i])
    return float(np.mean(e[m])), float(np.mean(y[m]))


def _shirley_curve(e: np.ndarray, y: np.ndarray, i_lo: float, c: float) -> np.ndarray:
    """B′ = c·(y − B), B(e[0]) = i_lo, by trapezoids (exact for a straight line between points)."""
    b = np.empty_like(y, dtype=float)
    b[0] = i_lo
    for i in range(1, y.size):
        h = e[i] - e[i - 1]
        b[i] = (b[i - 1] * (1.0 - 0.5 * c * h) + 0.5 * c * h * (y[i - 1] + y[i])) / (1.0 + 0.5 * c * h)
    return b


def shirley(e: np.ndarray, y: np.ndarray, avg_eV: float = ENDPOINT_AVG_EV) -> tuple[np.ndarray, float]:
    """Shirley background over the whole of ``e`` (ascending). Returns ``(background, c)``; raises ``ValueError`` with a message for the
    user when no Shirley step fits the range."""
    from scipy.optimize import brentq

    i_lo = endpoint_level(e, y, float(e[0]), avg_eV)
    i_hi = endpoint_level(e, y, float(e[-1]), avg_eV)
    step = i_hi - i_lo
    if step == 0:
        return np.full_like(y, i_lo, dtype=float), 0.0
    hi_window = np.abs(e - e[-1]) <= avg_eV + 1e-12
    if not hi_window.any():
        hi_window = np.zeros(e.size, dtype=bool)
        hi_window[-1] = True
    sign = 1.0 if step > 0 else -1.0

    def miss(c: float) -> float:
        return float(np.mean(_shirley_curve(e, y, i_lo, sign * c)[hi_window]) - i_hi)

    values = [miss(c) for c in SHIRLEY_C_GRID]
    root = None
    for a, b, fa, fb in zip(SHIRLEY_C_GRID[:-1], SHIRLEY_C_GRID[1:], values[:-1], values[1:], strict=True):
        if fa == 0.0:
            root = float(a)
            break
        if fa * fb < 0:
            root = float(brentq(miss, a, b, xtol=1e-12))
            break
    advice = "narrow the range (move its ends closer to the peaks) or use Linear or Tougaard"
    if root is None:
        raise ValueError(f"No Shirley step reaches the high-BE end ({i_hi:.0f} c/s from {i_lo:.0f} c/s): {advice}.")
    bg = _shirley_curve(e, y, i_lo, sign * root)
    e_lo, l_lo = endpoint_point(e, y, float(e[0]), avg_eV)
    e_hi, l_hi = endpoint_point(e, y, float(e[-1]), avg_eV)
    line = l_lo + (l_hi - l_lo) * (e - e_lo) / (e_hi - e_lo) if e_hi != e_lo else np.full_like(y, l_lo, dtype=float)
    above_line = float(np.trapezoid(np.clip(y - line, 0.0, None), e))
    left = float(np.trapezoid(y - bg, e))
    if above_line > 0 and left < SHIRLEY_MIN_AREA_FRACTION * above_line:
        raise ValueError(
            f"The only Shirley step that reaches the high-BE end follows the data and leaves {max(left, 0.0) / above_line:.0%} of the "
            f"peak area (a straight background leaves 100 %): {advice}."
        )
    return bg, sign * root


def linear(e: np.ndarray, y: np.ndarray, avg_eV: float = ENDPOINT_AVG_EV) -> np.ndarray:
    """The straight line through the two endpoint levels, each at the mean energy of its averaging window (``e`` ascending)."""
    e_lo, i_lo = endpoint_point(e, y, float(e[0]), avg_eV)
    e_hi, i_hi = endpoint_point(e, y, float(e[-1]), avg_eV)
    if e_hi == e_lo:
        return np.full_like(y, i_lo, dtype=float)
    return i_lo + (i_hi - i_lo) * (e - e_lo) / (e_hi - e_lo)


def tougaard_integral(e: np.ndarray, j: np.ndarray, c: float = TOUGAARD_C_EV2) -> np.ndarray:
    """S(E) = ∫ T / (C + T²)² · j(E′) dE′ over E′ ≤ E (``e`` ascending; trapezoids on the measured grid). The background is B · S."""
    n = e.size
    s = np.zeros(n, dtype=float)
    for i in range(1, n):
        t = e[i] - e[: i + 1]
        k = t / (c + t * t) ** 2
        f = k * j[: i + 1]
        s[i] = float(np.sum(0.5 * (f[1:] + f[:-1]) * np.diff(e[: i + 1])))
    return s


def tougaard(e: np.ndarray, y: np.ndarray, avg_eV: float = ENDPOINT_AVG_EV, c: float = TOUGAARD_C_EV2) -> tuple[np.ndarray, float]:
    """Tougaard background (universal cross-section, ``e`` ascending) with B fitted to the high-BE endpoint. Returns
    ``(background, B)``; raises ``ValueError`` when no positive B meets the endpoint."""
    i_lo = endpoint_level(e, y, float(e[0]), avg_eV)
    s = tougaard_integral(e, y - i_lo, c)
    m = np.abs(e - e[-1]) <= avg_eV + 1e-12
    s_hi = float(np.mean(s[m])) if m.any() else float(s[-1])
    i_hi = endpoint_level(e, y, float(e[-1]), avg_eV)
    if not (s_hi > 0 and math.isfinite(s_hi)):
        raise ValueError("Tougaard: the spectrum holds no intensity above its low-BE level.")
    b = (i_hi - i_lo) / s_hi
    if not (b > 0 and math.isfinite(b)):
        raise ValueError("Tougaard: the high-BE end is not above the low-BE end, so no loss background fits.")
    return i_lo + b * s, b


def compute_background(spec: BackgroundSpec, be: np.ndarray, y: np.ndarray) -> BackgroundResult:
    """The background of ``spec`` on one region (``be`` as stored, either order)."""
    be = np.asarray(be, dtype=float)
    y = np.asarray(y, dtype=float)
    out = np.full(be.shape, np.nan)
    if spec.method == "none":
        return BackgroundResult(out, True, "No background.")
    if spec.method not in METHODS:
        return BackgroundResult(out, False, f"Unknown background '{spec.method}'.")
    if be.size != y.size or be.size < MIN_POINTS:
        return BackgroundResult(out, False, f"The region has fewer than {MIN_POINTS} points.")
    order = np.argsort(be)
    e, yy = be[order], y[order]
    lo = float(e[0]) if spec.lo_eV is None else float(spec.lo_eV)
    hi = float(e[-1]) if spec.hi_eV is None else float(spec.hi_eV)
    lo, hi = min(lo, hi), max(lo, hi)
    lo, hi = max(lo, float(e[0])), min(hi, float(e[-1]))
    if spec.avg_eV is None or not (spec.avg_eV >= 0 and math.isfinite(spec.avg_eV)):
        return BackgroundResult(out, False, "The endpoint averaging must be a number of eV ≥ 0.")
    edges = [lo, hi]
    if spec.split_eV is not None:
        if not (lo < spec.split_eV < hi):
            return BackgroundResult(out, False, f"Split at {spec.split_eV:g} eV: it must lie inside the range {lo:.2f}–{hi:.2f} eV.")
        edges = [lo, float(spec.split_eV), hi]
    bg_sorted = np.full(e.shape, np.nan)
    segments, iters, bs, notes = [], [], [], []
    for a, b in itertools.pairwise(edges):
        m = (e >= a - 1e-9) & (e <= b + 1e-9)
        if int(m.sum()) < MIN_POINTS:
            return BackgroundResult(out, False, f"The range {a:.2f}–{b:.2f} eV holds fewer than {MIN_POINTS} points.")
        es, ys = e[m], yy[m]
        if spec.method == "shirley":
            try:
                seg, c_val = shirley(es, ys, spec.avg_eV)
            except ValueError as exc:
                return BackgroundResult(out, False, f"Shirley on {a:.2f}–{b:.2f} eV: {exc}")
            iters.append(c_val)
        elif spec.method == "linear":
            seg = linear(es, ys, spec.avg_eV)
        else:
            try:
                seg, bval = tougaard(es, ys, spec.avg_eV, spec.tougaard_C)
            except ValueError as exc:
                return BackgroundResult(out, False, str(exc))
            bs.append(bval)
            notes.append(f"B = {bval:.4g} eV², C = {spec.tougaard_C:g} eV²")
        bg_sorted[m] = seg
        segments.append((a, b))
    out[order] = bg_sorted
    ranges = " + ".join(f"{a:.2f}–{b:.2f} eV" for a, b in segments)
    extra = f" · {'; '.join(notes)}" if notes else ""
    return BackgroundResult(out, True, f"{spec.label} background · {ranges}{extra}.", segments, iters, bs)


def subtract(y: np.ndarray, background: np.ndarray) -> np.ndarray:
    """Data minus background inside the range, NaN outside it."""
    return np.asarray(y, dtype=float) - np.asarray(background, dtype=float)


__all__ = [
    "DEFAULT_METHOD",
    "ENDPOINT_AVG_EV",
    "METHODS",
    "METHOD_LABELS",
    "TOUGAARD_C_EV2",
    "BackgroundResult",
    "BackgroundSpec",
    "compute_background",
    "endpoint_level",
    "endpoint_point",
    "linear",
    "shirley",
    "subtract",
    "tougaard",
    "tougaard_integral",
]
