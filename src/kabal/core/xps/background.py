"""Backgrounds under XPS peaks (Phase 14b; design sections 6 and 17.6–17.7).

Pure functions on one region ``(binding energy, intensity)``; the stored points never change. The binding-energy axis may run either
way (the PHI files store it high -> low); every function works on an ascending copy and returns the background on the input order.

* **Shirley** (default): B(E) = I_lo + (I_hi − I_lo) · A(E) / A_total, with A(E) the area of (data − B) between the low-BE endpoint
  and E. The usual fixed-point iteration diverged on half of the user's narrow regions (the normalising area swings through zero), so
  the fixed point is solved directly: it obeys B′(E) = c·(y − B) with B(lo) = I_lo, c = (I_hi − I_lo) / A_total. For a given c that is
  a linear recurrence (trapezoids); c is the FIRST root of B_c(hi) = I_hi searched from 0 in the sign of the step (where the iteration
  converges, the two agree). No root, a root whose background hugs the data (the area between data and background below
  ``SHIRLEY_MIN_AREA_FRACTION`` of the area above the straight line between the endpoints), or a background above the data beyond
  the noise means no Shirley step fits the range: that is reported with what to do (narrow the range, or use Linear / Tougaard),
  never hidden.
* **Tougaard**: universal cross-section K(T) = B·T / (C + T²)², T = E − E′ ≥ 0 the energy loss; the background at E is
  ∫ K(E − E′) [j(E′) − I_lo] dE′ over E′ from the low-BE endpoint to E, plus I_lo. C = 1643 eV² (design section 6, editable); B is
  fitted so the background meets the data at the high-BE endpoint.
* **Linear**: the straight line between the two endpoint levels.

**Range.** By default (``lo_eV`` / ``hi_eV`` = ``None``) the endpoints are placed automatically at the lowest point on each side of the
main peak inside the window (user's decision of 2026-11-16, ``auto_endpoints``); the user may type either end. Each endpoint level is
the mean of the ``avg_points`` measured points nearest the endpoint (default 5, editable), at their mean energy.

**Above the data.** A background may not lie above the data beyond the noise (user's decision of 2026-11-16): where the data minus the
background, smoothed over ``ABOVE_DATA_SMOOTH`` points, falls below −``ABOVE_DATA_SIGMA`` × its noise, a Shirley result is rejected
(with what to do) and a Linear / Tougaard result carries a warning. The noise is estimated from the region's own point-to-point scatter.

A range may be split into two backgrounds at ``split_eV`` (a window that holds two separate lines); a **joint** region (the B21
``O1s`` window, which also holds V 2p) keeps ONE background over the whole range.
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
#: points averaged at each endpoint (user's decision of 2026-11-16: "a few points", editable)
ENDPOINT_AVG_POINTS = 5
#: a Shirley background must leave at least this share of the area that a straight background leaves (user-approved 2026-11-16)
SHIRLEY_MIN_AREA_FRACTION = 0.2
#: the search for c (per eV): a log grid from 1e-4 to 10^2.5 in the sign of the step, refined by Brent's method
SHIRLEY_C_GRID = np.concatenate([[0.0], np.logspace(-4, 2.5, 80)])
#: "above the data beyond noise": data − background, smoothed over this many points, below −SIGMA × its noise (proposal 2026-11-16)
ABOVE_DATA_SMOOTH = 5
ABOVE_DATA_SIGMA = 4.0
#: the noise estimate is never below this share of the mean intensity
NOISE_FLOOR = 1e-3
#: the automatic endpoints look for the side minima on the data smoothed over this many points
AUTO_SMOOTH_POINTS = 5
TOUGAARD_C_EV2 = 1643.0
MIN_POINTS = 5
SHIRLEY_ADVICE = "narrow the range (move its ends closer to the peaks) or use Linear or Tougaard"

Ends = tuple[tuple[float, float], tuple[float, float]]


@dataclass(frozen=True)
class BackgroundSpec:
    """The user's background choice for one region (stored as JSON with the sample). Energies are on the AS-MEASURED axis, so a
    later calibration moves the range with the peaks; ``None`` = placed automatically at the side minima of the main peak."""

    method: str = DEFAULT_METHOD
    lo_eV: float | None = None
    hi_eV: float | None = None
    #: two backgrounds, split at this energy (``None`` = one background over the range, the joint case)
    split_eV: float | None = None
    avg_points: int = ENDPOINT_AVG_POINTS
    tougaard_C: float = TOUGAARD_C_EV2

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_dict(cls, d: object) -> BackgroundSpec:
        """A spec from stored JSON; unknown keys (the first 14b build's ``avg_eV``) are ignored, a bad value gives the default."""
        if not isinstance(d, dict):
            return cls()
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        try:
            spec = cls(**known)
        except TypeError:
            return cls()
        n = spec.avg_points
        if spec.method not in METHODS or not isinstance(n, int) or isinstance(n, bool) or n < 1:
            return cls()
        return spec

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
    """``background`` on the input axis order (NaN outside the range); ``ok`` False = no background (``message`` says why).
    ``lo_eV`` / ``hi_eV`` = the range used (automatic or typed; ``None`` when none was set)."""

    background: np.ndarray
    ok: bool
    message: str
    segments: list[tuple[float, float]] = field(default_factory=list)
    shirley_c: list[float] = field(default_factory=list)
    tougaard_B: list[float] = field(default_factory=list)
    lo_eV: float | None = None
    hi_eV: float | None = None
    lo_auto: bool = False
    hi_auto: bool = False
    warnings: list[str] = field(default_factory=list)
    #: ``message`` with its energies as ``{}`` fields (``energies``, as measured), so it can be said on the axis shown (:meth:`text`)
    template: str = ""
    energies: tuple[float, ...] = ()

    def text(self, shift_eV: float = 0.0) -> str:
        """``message`` with every energy moved by ``shift_eV`` (2026-11-22: the step ② line on the calibrated axis, as the From / To
        fields)."""
        if not self.template:
            return self.message
        return self.template.format(*(f"{v + shift_eV:.2f}" for v in self.energies))


def _said(template: str, *energies: float) -> dict:
    """``message`` / ``template`` / ``energies`` of a result whose text names energies (``{}`` fields, two decimals)."""
    return {"message": template.format(*(f"{v:.2f}" for v in energies)), "template": template, "energies": tuple(float(v) for v in energies)}


def _literal(text: str) -> str:
    return text.replace("{", "{{").replace("}", "}}")


def endpoint_point(e: np.ndarray, y: np.ndarray, at: float, n_points: int = ENDPOINT_AVG_POINTS) -> tuple[float, float]:
    """``(mean energy, mean intensity)`` of the ``n_points`` measured points nearest ``at`` (``e`` = the whole region, ascending). At a
    window edge the points are one-sided, so the level belongs to their mean energy, not to the edge itself."""
    n = max(1, min(int(n_points), e.size))
    idx = np.sort(np.argsort(np.abs(e - at), kind="stable")[:n])
    return float(np.mean(e[idx])), float(np.mean(y[idx]))


def endpoint_level(e: np.ndarray, y: np.ndarray, at: float, n_points: int = ENDPOINT_AVG_POINTS) -> float:
    """The mean intensity of the ``n_points`` measured points nearest ``at``."""
    return endpoint_point(e, y, at, n_points)[1]


def moving_mean(y: np.ndarray, n: int) -> np.ndarray:
    """Centred moving mean over ``n`` points (edges padded with the end values)."""
    y = np.asarray(y, dtype=float)
    n = max(1, min(int(n), y.size))
    if n == 1:
        return y.copy()
    pad = np.pad(y, (n // 2, n - 1 - n // 2), mode="edge")
    return np.convolve(pad, np.ones(n) / n, mode="valid")


def noise_sigma(y: np.ndarray) -> float:
    """The point-to-point noise of a spectrum: robust (median) scatter of the second differences, which a smooth peak barely touches;
    never below ``NOISE_FLOOR`` of the mean intensity (a noise-free curve would otherwise make any rounding "beyond the noise")."""
    y = np.asarray(y, dtype=float)
    if y.size < 3:
        return 0.0
    d2 = y[:-2] - 2.0 * y[1:-1] + y[2:]
    return max(float(np.median(np.abs(d2)) / 0.6745 / math.sqrt(6.0)), NOISE_FLOOR * float(np.mean(np.abs(y))))


def auto_endpoints(
    e: np.ndarray, y: np.ndarray, partner_eV: float | None = None, smooth: int = AUTO_SMOOTH_POINTS
) -> tuple[float, float]:
    """The automatic background range (``e`` ascending): the main peak is the highest point of the smoothed data above the straight
    line between the window edges (so a flank rising to an edge is not taken for the peak); each endpoint is the lowest smoothed point
    between the peak and that window edge. For a doublet line, ``partner_eV`` (its largest splitting) makes the high-BE search start
    beyond the partner, so the valley between 2p3/2 and 2p1/2 is never taken for the end. A peak at an edge keeps that edge."""
    s = moving_mean(y, smooth)
    line = s[0] + (s[-1] - s[0]) * (e - e[0]) / (e[-1] - e[0]) if e[-1] != e[0] else np.full_like(s, s[0])
    ip = int(np.argmax(s - line))
    il = int(np.argmin(s[: ip + 1]))
    start = ip
    if partner_eV is not None and partner_eV > 0:
        start = min(int(np.searchsorted(e, e[ip] + partner_eV)), e.size - 1)
    ih = start + int(np.argmin(s[start:]))
    return float(e[il]), float(e[ih])


def above_data(
    e: np.ndarray, y: np.ndarray, bg: np.ndarray, sigma: float, n_points: int = ENDPOINT_AVG_POINTS
) -> tuple[float, float] | None:
    """Where the background lies above the data beyond the noise: ``(energy, depth in noise units)`` of the worst point, or ``None``.
    The difference is smoothed over ``ABOVE_DATA_SMOOTH`` points; its noise unit also holds the noise of the endpoint levels the
    background passes through (``n_points`` averaged): σ·√(1/smooth + 1/n_points)."""
    if sigma <= 0 or y.size < ABOVE_DATA_SMOOTH:
        return None
    d = moving_mean(y - bg, ABOVE_DATA_SMOOTH)
    unit = sigma * math.sqrt(1.0 / ABOVE_DATA_SMOOTH + 1.0 / max(1, n_points))
    i = int(np.argmin(d))
    if d[i] < -ABOVE_DATA_SIGMA * unit:
        return float(e[i]), float(-d[i] / unit)
    return None


def shirley_grid(e: np.ndarray) -> np.ndarray:
    """The values of c scanned for the Shirley step: :data:`SHIRLEY_C_GRID` below 1 / h (h = the largest step of ``e``).

    Round 1122g (part C): the trapezoid recurrence of :func:`_shirley_curve` multiplies by (1 ∓ c·h/2) / (1 ± c·h/2) at every point. For a
    falling step (c < 0) that factor exceeds 1 and, at c·h/2 = 1, divides by zero: scanning c up to 10^2.5 eV⁻¹ overflowed to ±inf
    ("RuntimeWarning: overflow encountered in scalar divide") and an infinite miss could pass for a sign change. A Shirley step that
    relaxes within one point (c·h ≥ 1) follows the data and leaves no peak area, so it is never the answer; every root found on the test
    data lies below c·h/2 = 0.007."""
    h = float(np.max(np.abs(np.diff(e)))) if e.size > 1 else 0.0
    return SHIRLEY_C_GRID if h <= 0 else SHIRLEY_C_GRID[SHIRLEY_C_GRID * h < 1.0]


def _shirley_curve(e: np.ndarray, y: np.ndarray, i_lo: float, c: float) -> np.ndarray:
    """B′ = c·(y − B), B(e[0]) = i_lo, by trapezoids (exact for a straight line between points)."""
    b = np.empty_like(y, dtype=float)
    b[0] = i_lo
    for i in range(1, y.size):
        h = e[i] - e[i - 1]
        b[i] = (b[i - 1] * (1.0 - 0.5 * c * h) + 0.5 * c * h * (y[i - 1] + y[i])) / (1.0 + 0.5 * c * h)
    return b


def _ends(e: np.ndarray, y: np.ndarray, ends: Ends | None, n_points: int) -> Ends:
    if ends is not None:
        return ends
    return endpoint_point(e, y, float(e[0]), n_points), endpoint_point(e, y, float(e[-1]), n_points)


def shirley(
    e: np.ndarray, y: np.ndarray, ends: Ends | None = None, n_points: int = ENDPOINT_AVG_POINTS, sigma: float | None = None
) -> tuple[np.ndarray, float]:
    """Shirley background over the whole of ``e`` (ascending) between the endpoint levels ``ends`` = ((E_lo, I_lo), (E_hi, I_hi))
    (default: the ``n_points`` nearest each end of ``e``). Returns ``(background, c)``; raises ``ValueError`` with a message for the
    user when no Shirley step fits the range, or when the one that does lies above the data beyond the noise ``sigma`` (default: the
    noise of ``y``)."""
    from scipy.optimize import brentq

    (e_lo, i_lo), (e_hi, i_hi) = _ends(e, y, ends, n_points)
    sigma = noise_sigma(y) if sigma is None else sigma
    step = i_hi - i_lo
    if step == 0:
        bg, root = np.full_like(y, i_lo, dtype=float), 0.0
    else:
        sign = 1.0 if step > 0 else -1.0

        def miss(c: float) -> float:
            return float(_shirley_curve(e, y, i_lo, sign * c)[-1] - i_hi)

        grid = shirley_grid(e)
        values = [miss(c) for c in grid]
        found = None
        for a, b, fa, fb in zip(grid[:-1], grid[1:], values[:-1], values[1:], strict=True):
            if fa == 0.0:
                found = float(a)
                break
            if fa * fb < 0:
                found = float(brentq(miss, a, b, xtol=1e-12))
                break
        if found is None:
            raise ValueError(f"No Shirley step reaches the high-BE end ({i_hi:.0f} c/s from {i_lo:.0f} c/s): {SHIRLEY_ADVICE}.")
        root = sign * found
        bg = _shirley_curve(e, y, i_lo, root)
        line = i_lo + (i_hi - i_lo) * (e - e_lo) / (e_hi - e_lo) if e_hi != e_lo else np.full_like(y, i_lo, dtype=float)
        above_line = float(np.trapezoid(np.clip(y - line, 0.0, None), e))
        left = float(np.trapezoid(y - bg, e))
        if above_line > 0 and left < SHIRLEY_MIN_AREA_FRACTION * above_line:
            raise ValueError(
                f"The only Shirley step that reaches the high-BE end follows the data and leaves {max(left, 0.0) / above_line:.0%} of "
                f"the peak area (a straight background leaves 100 %): {SHIRLEY_ADVICE}."
            )
    worst = above_data(e, y, bg, sigma, n_points)
    if worst is not None:
        raise ValueError(f"The Shirley background lies above the data at {worst[0]:.2f} eV ({worst[1]:.0f}× the noise): {SHIRLEY_ADVICE}.")
    return bg, root


def linear(e: np.ndarray, y: np.ndarray, ends: Ends | None = None, n_points: int = ENDPOINT_AVG_POINTS) -> np.ndarray:
    """The straight line through the two endpoint levels, each at the mean energy of its points (``e`` ascending)."""
    (e_lo, i_lo), (e_hi, i_hi) = _ends(e, y, ends, n_points)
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


def tougaard(
    e: np.ndarray, y: np.ndarray, ends: Ends | None = None, n_points: int = ENDPOINT_AVG_POINTS, c: float = TOUGAARD_C_EV2
) -> tuple[np.ndarray, float]:
    """Tougaard background (universal cross-section, ``e`` ascending) from the low-BE level, with B fitted so it meets the high-BE
    level at the end of ``e``. Returns ``(background, B)``; raises ``ValueError`` when no positive B meets the endpoint."""
    (_e_lo, i_lo), (_e_hi, i_hi) = _ends(e, y, ends, n_points)
    s = tougaard_integral(e, y - i_lo, c)
    s_hi = float(s[-1])
    if not (s_hi > 0 and math.isfinite(s_hi)):
        raise ValueError("Tougaard: the spectrum holds no intensity above its low-BE level.")
    b = (i_hi - i_lo) / s_hi
    if not (b > 0 and math.isfinite(b)):
        raise ValueError("Tougaard: the high-BE end is not above the low-BE end, so no loss background fits.")
    return i_lo + b * s, b


def compute_background(spec: BackgroundSpec, be: np.ndarray, y: np.ndarray, partner_eV: float | None = None) -> BackgroundResult:
    """The background of ``spec`` on one region (``be`` as stored, either order); ``partner_eV`` = the doublet splitting of the region's
    line, for the automatic range (``auto_endpoints``)."""
    be = np.asarray(be, dtype=float)
    y = np.asarray(y, dtype=float)
    out = np.full(be.shape, np.nan)
    if spec.method == "none":
        return BackgroundResult(out, True, "No background.")
    if spec.method not in METHODS:
        return BackgroundResult(out, False, f"Unknown background '{spec.method}'.")
    if be.size != y.size or be.size < MIN_POINTS:
        return BackgroundResult(out, False, f"The region has fewer than {MIN_POINTS} points.")
    n_avg = spec.avg_points
    if not isinstance(n_avg, int) or isinstance(n_avg, bool) or n_avg < 1:
        return BackgroundResult(out, False, "The endpoint averaging must be a whole number of points ≥ 1.")
    order = np.argsort(be)
    e, yy = be[order], y[order]
    auto_lo, auto_hi = auto_endpoints(e, yy, partner_eV)
    lo = auto_lo if spec.lo_eV is None else float(spec.lo_eV)
    hi = auto_hi if spec.hi_eV is None else float(spec.hi_eV)
    lo_auto, hi_auto = spec.lo_eV is None, spec.hi_eV is None
    if lo > hi:
        lo, hi, lo_auto, hi_auto = hi, lo, hi_auto, lo_auto
    lo, hi = max(lo, float(e[0])), min(hi, float(e[-1]))
    meta = {"lo_eV": lo, "hi_eV": hi, "lo_auto": lo_auto, "hi_auto": hi_auto}
    edges = [lo, hi]
    if spec.split_eV is not None:
        if not (lo < spec.split_eV < hi):
            return BackgroundResult(out, False, **_said("Split at {} eV: it must lie inside the range {}–{} eV.", spec.split_eV, lo, hi), **meta)
        edges = [lo, float(spec.split_eV), hi]
    sigma = noise_sigma(yy)
    bg_sorted = np.full(e.shape, np.nan)
    segments: list[tuple[float, float]] = []
    iters: list[float] = []
    bs: list[float] = []
    notes: list[str] = []
    warnings: list[str] = []
    above: list[float] = []
    above_text: list[str] = []
    for a, b in itertools.pairwise(edges):
        m = (e >= a - 1e-9) & (e <= b + 1e-9)
        if int(m.sum()) < MIN_POINTS:
            return BackgroundResult(out, False, **_said(f"The range {{}}–{{}} eV holds fewer than {MIN_POINTS} points.", a, b), **meta)
        es, ys = e[m], yy[m]
        ends = (endpoint_point(e, yy, a, n_avg), endpoint_point(e, yy, b, n_avg))
        if spec.method == "shirley":
            try:
                seg, c_val = shirley(es, ys, ends, n_avg, sigma)
            except ValueError as exc:
                return BackgroundResult(out, False, **_said("Shirley on {}–{} eV: " + _literal(str(exc)), a, b), **meta)
            iters.append(c_val)
        elif spec.method == "linear":
            seg = linear(es, ys, ends, n_avg)
        else:
            try:
                seg, bval = tougaard(es, ys, ends, n_avg, spec.tougaard_C)
            except ValueError as exc:
                return BackgroundResult(out, False, str(exc), **meta)
            bs.append(bval)
            notes.append(f"B = {bval:.4g} eV², C = {spec.tougaard_C:g} eV²")
        if spec.method != "shirley":
            worst = above_data(es, ys, seg, sigma, n_avg)
            if worst is not None:
                warnings.append(f"lies above the data at {worst[0]:.2f} eV ({worst[1]:.0f}× the noise)")
                above.append(float(worst[0]))
                above_text.append(f"lies above the data at {{}} eV ({worst[1]:.0f}× the noise)")
        bg_sorted[m] = seg
        segments.append((a, b))
    out[order] = bg_sorted
    ranges = " + ".join("{}–{} eV" for _seg in segments)
    how = "auto range" if lo_auto and hi_auto else ("typed range" if not (lo_auto or hi_auto) else "auto / typed range")
    extra = _literal(f" · {'; '.join(notes)}") if notes else ""
    warn = f" Warning: the background {'; '.join(above_text)}." if above_text else ""
    said = _said(f"{_literal(spec.label)} background · {ranges} ({how}, {n_avg}-point ends){extra}.{warn}",
                 *[v for seg in segments for v in seg], *above)  # fmt: skip
    return BackgroundResult(out, True, said["message"], segments, iters, bs, lo, hi, lo_auto, hi_auto, warnings, said["template"],
                            said["energies"])  # fmt: skip


def subtract(y: np.ndarray, background: np.ndarray) -> np.ndarray:
    """Data minus background inside the range, NaN outside it."""
    return np.asarray(y, dtype=float) - np.asarray(background, dtype=float)


__all__ = [
    "DEFAULT_METHOD",
    "ENDPOINT_AVG_POINTS",
    "METHODS",
    "METHOD_LABELS",
    "TOUGAARD_C_EV2",
    "BackgroundResult",
    "BackgroundSpec",
    "above_data",
    "auto_endpoints",
    "compute_background",
    "endpoint_level",
    "endpoint_point",
    "linear",
    "moving_mean",
    "noise_sigma",
    "shirley",
    "subtract",
    "tougaard",
    "tougaard_integral",
]
