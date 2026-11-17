"""Non-destructive XRD processing: holder background, Kα2 stripping, baselines, smoothing, normalisation.

The stored data is never modified. A :class:`ProcessingParams` (JSON round trip) says what to do and :func:`process` derives the
result on read. Order: holder background -> Kα2 stripping -> baseline -> smoothing -> normalisation; every stage is optional.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, fields
from typing import Any

import numpy as np

from kabal.core._lazy import lazy_func, lazy_module

sparse = lazy_module("scipy.sparse")  # scipy is imported on first use
savgol_filter = lazy_func("scipy.signal", "savgol_filter")
spsolve = lazy_func("scipy.sparse.linalg", "spsolve")

from kabal.core.xrd.model import DEFAULT_KA2_KA1_RATIO, Wavelength, require_wavelength

BASELINE_METHODS = ("none", "poly", "snip", "arpls")
#: ``ref_area`` (2026-11-17): divided by the baseline-corrected integrated area of a 2θ window around an internal standard's reflection
NORMALISATIONS = ("none", "max", "area", "peak", "cps", "ref_area")
#: "cps" = counts per second: the counts divided by the scan's counting time (seconds per point / step, entered by the user)

PROCESSING_VERSION = "1"


@dataclass(frozen=True)
class ProcessingParams:
    """Everything that turns the stored pattern into the displayed one (all optional, defaults = no processing)."""

    background_scan_id: str | None = None  # empty capillary / holder scan
    background_scale: float = 1.0
    strip_ka2: bool = False
    ka2_ratio: float | None = None  # None = the scan's own ratio, else the default 0.5
    baseline: str = "none"
    poly_order: int = 3
    poly_iterations: int = 30
    snip_iterations: int = 60
    arpls_lambda: float = 1e5
    arpls_ratio: float = 1e-3
    smooth: bool = False
    smooth_window: int = 11
    smooth_order: int = 3
    normalise: str = "none"
    norm_peak_two_theta: float | None = None
    #: the 2θ window of "Reference peak (area)" (``ref_area``): [from, to] in degrees
    norm_window: tuple[float, float] | None = None
    extra: dict[str, Any] = field(default_factory=dict, compare=False)

    def __post_init__(self) -> None:
        # stored JSON gives a list: kept as a tuple of floats so the parameters stay hashable (cache keys)
        w = self.norm_window
        if w is not None and not isinstance(w, tuple):
            object.__setattr__(self, "norm_window", tuple(float(v) for v in w))

    def validate(self) -> None:
        """Raise ``ValueError`` (message for the user) when a parameter is out of range."""
        if self.baseline not in BASELINE_METHODS:
            raise ValueError(f"Unknown baseline method '{self.baseline}' (use one of {BASELINE_METHODS}).")
        if self.normalise not in NORMALISATIONS:
            raise ValueError(f"Unknown normalisation '{self.normalise}' (use one of {NORMALISATIONS}).")
        if not 0 <= self.poly_order <= 10:
            raise ValueError("Polynomial order must be between 0 and 10.")
        if self.poly_iterations < 1 or self.snip_iterations < 1:
            raise ValueError("Iteration counts must be at least 1.")
        if self.arpls_lambda <= 0 or not 0 < self.arpls_ratio < 1:
            raise ValueError("arPLS needs λ > 0 and a ratio between 0 and 1.")
        if self.smooth and (
            self.smooth_window < 3 or self.smooth_window % 2 == 0 or self.smooth_order > self.smooth_window - 2
        ):
            raise ValueError(
                "Smoothing needs an odd window of at least 3 points and an order of at most window − 2 (a high order barely smooths)."
            )
        if self.normalise == "peak" and self.norm_peak_two_theta is None:
            raise ValueError("Normalising to a peak needs the peak's 2θ.")
        if self.normalise == "ref_area" and not (
            self.norm_window is not None and len(self.norm_window) == 2 and float(self.norm_window[1]) > float(self.norm_window[0])
        ):
            raise ValueError("Reference peak (area) needs a 2θ window (from < to) around the reference reflection.")
        if self.background_scale < 0:
            raise ValueError("The holder background scale cannot be negative.")
        if self.ka2_ratio is not None and not 0 <= self.ka2_ratio <= 1:
            raise ValueError("The Kα2/Kα1 ratio must be between 0 and 1.")

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str | None) -> ProcessingParams:
        """Parse stored parameters; unknown keys are kept in ``extra``, a bad or empty text gives the defaults."""
        if not text:
            return cls()
        try:
            raw = json.loads(text)
        except (TypeError, ValueError):
            return cls()
        if not isinstance(raw, dict):
            return cls()
        names = {f.name for f in fields(cls)}
        known = {k: v for k, v in raw.items() if k in names and k != "extra"}
        extra = {k: v for k, v in raw.items() if k not in names}
        try:
            return cls(**known, extra=extra)
        except TypeError:
            return cls()

    def digest(self) -> str:
        """Short hash of the numbers that affect the result (cache key part)."""
        d = asdict(self)
        d.pop("extra", None)
        return hashlib.sha1(json.dumps(d, sort_keys=True).encode()).hexdigest()[:12]

    def describe(self) -> list[str]:
        """One line per active stage (used in export headers)."""
        out: list[str] = []
        if self.background_scan_id:
            out.append(f"holder background: scan {self.background_scan_id} x {self.background_scale:g}")
        if self.strip_ka2:
            out.append(
                f"Ka2 stripping (Rachinger), ratio {'scan value' if self.ka2_ratio is None else format(self.ka2_ratio, 'g')}"
            )
        if self.baseline == "poly":
            out.append(f"baseline: polynomial order {self.poly_order}, {self.poly_iterations} iterations")
        elif self.baseline == "snip":
            out.append(f"baseline: SNIP, {self.snip_iterations} iterations")
        elif self.baseline == "arpls":
            out.append(f"baseline: arPLS lambda {self.arpls_lambda:g}, ratio {self.arpls_ratio:g}")
        if self.smooth:
            out.append(f"smoothing: Savitzky-Golay window {self.smooth_window}, order {self.smooth_order}")
        if self.normalise == "peak":
            out.append(f"normalisation: peak at 2theta {self.norm_peak_two_theta:g}")
        elif self.normalise == "cps":
            out.append("normalisation: counts per second (counting time of the scan)")
        elif self.normalise != "none":
            out.append(f"normalisation: {self.normalise}")
        return out or ["none"]


# ---------------------------------------------------------------------------------------------------------- stages


def subtract_background(
    two_theta: np.ndarray, y: np.ndarray, bg_two_theta: np.ndarray, bg_y: np.ndarray, scale: float = 1.0
) -> tuple[np.ndarray, np.ndarray]:
    """``y - scale * bg`` with ``bg`` interpolated onto ``two_theta``; returns ``(result, covered)``.

    ``covered`` is True where the background scan covers the angle; outside it ``y`` is left unchanged (and flagged).
    """
    covered = (two_theta >= bg_two_theta[0] - 1e-9) & (two_theta <= bg_two_theta[-1] + 1e-9)
    bg = np.interp(two_theta, bg_two_theta, bg_y)
    out = np.where(covered, y - scale * bg, y)
    return out, covered


def strip_ka2(two_theta: np.ndarray, y: np.ndarray, ka1: float, ka2: float, ratio: float) -> np.ndarray:
    """Rachinger correction: ``I1(2θ) = I(2θ) - ratio * I1(2θ')`` where 2θ' is the angle whose Kα2 line falls at 2θ.

    Works on any ascending grid (linear interpolation of the already corrected part); negative values that come from noise are
    kept (not clipped) so that areas are not biased.
    """
    if not (ka2 > ka1 > 0):
        raise ValueError("Kα2 stripping needs λ(Kα2) > λ(Kα1) > 0.")
    tt = np.asarray(two_theta, dtype=float)
    out = np.asarray(y, dtype=float).copy()
    s = np.sin(np.radians(tt) / 2.0) * (ka1 / ka2)
    back = np.where(s <= 1.0, 2.0 * np.degrees(np.arcsin(np.clip(s, 0.0, 1.0))), -np.inf)
    first = tt[0]
    for i in range(1, tt.size):
        b = back[i]
        if b < first or b >= tt[i]:
            continue
        # interpolate in the already corrected values (indices < i)
        j = int(np.searchsorted(tt, b, side="right")) - 1
        j = min(max(j, 0), i - 1)
        j1 = min(j + 1, i - 1)
        if tt[j1] == tt[j]:
            v = out[j]
        else:
            v = out[j] + (out[j1] - out[j]) * (b - tt[j]) / (tt[j1] - tt[j])
        out[i] = y[i] - ratio * v
    return out


def baseline_poly(
    two_theta: np.ndarray, y: np.ndarray, order: int = 3, iterations: int = 30, tol: float = 1e-3
) -> np.ndarray:
    """Modified polynomial fit (Lieber & Mahadevan-Jansen): fit, clip the data to the fit from above, repeat.

    Stops after ``iterations`` or when the fit changes by less than ``tol`` (relative); iterating far beyond that only ratchets
    the baseline below the noise-free background.
    """
    x = (two_theta - two_theta.mean()) / max(np.ptp(two_theta), 1e-12)
    work = np.asarray(y, dtype=float).copy()
    fit = np.polynomial.polynomial.polyval(x, np.polynomial.polynomial.polyfit(x, work, order))
    for _ in range(iterations):
        work = np.minimum(work, fit)
        new_fit = np.polynomial.polynomial.polyval(x, np.polynomial.polynomial.polyfit(x, work, order))
        change = np.linalg.norm(new_fit - fit) / max(np.linalg.norm(fit), 1e-12)
        fit = new_fit
        if change < tol:
            break
    return fit


def baseline_snip(y: np.ndarray, iterations: int = 60) -> np.ndarray:
    """SNIP clipping (Morháč) on the LLS-transformed data with a decreasing window of ``iterations`` points."""
    v = np.log(np.log(np.sqrt(np.clip(y, 0.0, None) + 1.0) + 1.0) + 1.0)
    n = v.size
    m = int(min(iterations, (n - 1) // 2))
    for p in range(m, 0, -1):
        w = v.copy()
        w[p : n - p] = np.minimum(v[p : n - p], 0.5 * (v[: n - 2 * p] + v[2 * p :]))
        v = w
    return (np.exp(np.exp(v) - 1.0) - 1.0) ** 2 - 1.0


def baseline_arpls(y: np.ndarray, lam: float = 1e5, ratio: float = 1e-3, max_iter: int = 100) -> np.ndarray:
    """Asymmetrically reweighted penalised least squares (Baek et al. 2015)."""
    n = y.size
    d = sparse.diags([1.0, -2.0, 1.0], [0, 1, 2], shape=(n - 2, n), format="csc")
    h = lam * (d.T @ d)
    w = np.ones(n)
    z = np.zeros(n)
    for _ in range(max_iter):
        z = spsolve((sparse.diags(w, 0, format="csc") + h).tocsc(), w * y)
        r = y - z
        neg = r[r < 0]
        if neg.size < 2:
            break
        m, s = neg.mean(), neg.std()
        if s == 0:
            break
        wt = 1.0 / (1.0 + np.exp(np.clip(2.0 * (r - (2.0 * s - m)) / s, -500, 500)))
        if np.linalg.norm(w - wt) / np.linalg.norm(w) < ratio:
            w = wt
            break
        w = wt
    return z


def compute_baseline(two_theta: np.ndarray, y: np.ndarray, params: ProcessingParams) -> np.ndarray | None:
    """The baseline of ``params.baseline`` for ``y`` (``None`` for "none")."""
    if params.baseline == "poly":
        return baseline_poly(two_theta, y, params.poly_order, params.poly_iterations)
    if params.baseline == "snip":
        return baseline_snip(y, params.snip_iterations)
    if params.baseline == "arpls":
        return baseline_arpls(y, params.arpls_lambda, params.arpls_ratio)
    return None


def smooth_savgol(y: np.ndarray, window: int, order: int) -> np.ndarray:
    window = min(window, y.size if y.size % 2 == 1 else y.size - 1)
    return savgol_filter(y, window, min(order, window - 1))


def peak_height(two_theta: np.ndarray, y: np.ndarray, at: float, half_window: float = 0.25) -> float:
    sel = np.abs(two_theta - at) <= half_window
    if not sel.any():
        raise ValueError(f"No data near 2θ = {at:g} to normalise to.")
    return float(y[sel].max())


def normalise(
    two_theta: np.ndarray,
    y: np.ndarray,
    how: str,
    peak_two_theta: float | None = None,
    count_time_s: float | None = None,
    window: tuple[float, float] | list[float] | None = None,
) -> tuple[np.ndarray, float]:
    """``(y / factor, factor)``; ``factor`` is 1 for "none" and the counting time (s per point) for "cps".

    Raises ``ValueError`` when the reference is not positive or "cps" has no counting time (never a silent rescale)."""
    if how == "none":
        return y, 1.0
    if how == "cps":
        if count_time_s is None or not np.isfinite(count_time_s) or count_time_s <= 0:
            raise ValueError("Counts per second needs the scan's counting time (seconds per point); set it in the scan's properties.")
        return y / float(count_time_s), float(count_time_s)
    if how == "max":
        f = float(np.max(y))
    elif how == "area":
        f = float(np.trapezoid(y, two_theta))
    elif how == "ref_area":
        if window is None or len(window) != 2:
            raise ValueError("Reference peak (area) needs a 2θ window around the reference reflection.")
        from kabal.core.xrd.windows import reference_area

        f = reference_area(two_theta, y, float(window[0]), float(window[1]))
    elif how == "peak":
        if peak_two_theta is None:
            raise ValueError("Normalising to a peak needs the peak's 2θ.")
        f = peak_height(two_theta, y, peak_two_theta)
    else:
        raise ValueError(f"Unknown normalisation '{how}'.")
    if not f > 0:
        raise ValueError(f"Cannot normalise by {how}: the reference value is not positive ({f:g}).")
    return y / f, f


# --------------------------------------------------------------------------------------------------------- pipeline


@dataclass
class ProcessedPattern:
    """The stages of a processed pattern (arrays of the scan's length) plus notes for the user."""

    two_theta: np.ndarray
    raw: np.ndarray
    after_background: np.ndarray
    after_ka2: np.ndarray
    baseline: np.ndarray | None
    corrected: np.ndarray  # after the baseline subtraction (before smoothing)
    smoothed: np.ndarray
    final: np.ndarray  # smoothed and normalised: what the plots show
    norm_factor: float
    params: ProcessingParams
    notes: list[str] = field(default_factory=list)


def process(
    two_theta: np.ndarray,
    intensity: np.ndarray,
    params: ProcessingParams,
    wavelength: Wavelength | None = None,
    background: tuple[np.ndarray, np.ndarray] | None = None,
    count_time_s: float | None = None,
) -> ProcessedPattern:
    """Apply ``params`` to a pattern. Needs λ(Kα1), λ(Kα2) only for Kα2 stripping (raises ``WavelengthRequired`` without) and
    ``count_time_s`` (seconds per point) only for the "cps" normalisation."""
    params.validate()
    tt = np.asarray(two_theta, dtype=float)
    raw = np.asarray(intensity, dtype=float)
    notes: list[str] = []
    y = raw
    if params.background_scan_id:
        if background is None:
            raise ValueError("The holder background scan is not available (deleted or not loaded).")
        y, covered = subtract_background(tt, y, background[0], background[1], params.background_scale)
        if not covered.all():
            notes.append(
                f"The holder scan covers {covered.mean() * 100:.0f} % of the angles; no background was subtracted elsewhere."
            )
    after_bg = y
    if params.strip_ka2:
        ka1 = require_wavelength(wavelength, "Kα2 stripping")
        ka2 = wavelength.ka2 if wavelength is not None else None
        if not ka2:
            from kabal.core.xrd.model import WavelengthRequired

            raise WavelengthRequired("Kα2 stripping needs λ(Kα2); set the radiation in the scan's properties.")
        ratio = params.ka2_ratio
        if ratio is None:
            ratio = (
                wavelength.ratio if wavelength is not None and wavelength.ratio is not None else DEFAULT_KA2_KA1_RATIO
            )
        y = strip_ka2(tt, y, ka1, ka2, ratio)
    after_ka2 = y
    base = compute_baseline(tt, y, params)
    corrected = y - base if base is not None else y
    smoothed = smooth_savgol(corrected, params.smooth_window, params.smooth_order) if params.smooth else corrected
    final, factor = normalise(tt, smoothed, params.normalise, params.norm_peak_two_theta, count_time_s, params.norm_window)
    return ProcessedPattern(tt, raw, after_bg, after_ka2, base, corrected, smoothed, final, factor, params, notes)


def baseline_comparison(
    two_theta: np.ndarray, y: np.ndarray, candidates: dict[str, ProcessingParams]
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """For the Baseline tab: ``{label: (baseline, residual = y - baseline)}`` for several parameter sets on the same ``y``."""
    out: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for label, prm in candidates.items():
        prm.validate()
        base = compute_baseline(two_theta, y, prm)
        if base is not None:
            out[label] = (base, y - base)
    return out
