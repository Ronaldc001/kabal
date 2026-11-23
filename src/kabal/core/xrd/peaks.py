"""Peak detection, pseudo-Voigt fitting (with uncertainties) and the Scherrer size estimate."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from kabal.core._lazy import lazy_func

least_squares = lazy_func("scipy.optimize", "least_squares")  # scipy is imported on first use
find_peaks = lazy_func("scipy.signal", "find_peaks")
peak_widths = lazy_func("scipy.signal", "peak_widths")
savgol_filter = lazy_func("scipy.signal", "savgol_filter")

from kabal.core.xrd.model import Wavelength, require_wavelength

#: A fitted area below this many times its own 1σ uncertainty is flagged ``low_significance`` (probably noise).
LOW_SIGNIFICANCE = 3.0
#: Default noise floor of the detection (prominence at least this many times the robust noise level).
NOISE_SIGMAS = 5.0
FWHM_TO_SIGMA = 2.0 * np.sqrt(2.0 * np.log(2.0))
PEAK_FIT_MODES = ("window", "peak")
#: Detection settings the Peaks tab starts with (prominence as a fraction of the range, minimum distance in °); the
#: measured references and the phase evolution use the same.
DEFAULT_PROMINENCE = 0.02
DEFAULT_MIN_DISTANCE = 0.2


def pseudo_voigt(x: np.ndarray, pos: float, fwhm: float, eta: float, area: float) -> np.ndarray:
    """Pseudo-Voigt of integrated ``area``: ``area * (eta * Lorentzian + (1 - eta) * Gaussian)``, common FWHM."""
    sigma = fwhm / FWHM_TO_SIGMA
    gauss = np.exp(-0.5 * ((x - pos) / sigma) ** 2) / (sigma * np.sqrt(2.0 * np.pi))
    gamma = fwhm / 2.0
    lor = gamma / np.pi / ((x - pos) ** 2 + gamma**2)
    return area * (eta * lor + (1.0 - eta) * gauss)


# ------------------------------------------------------------------------------------------------------- detection


@dataclass(frozen=True)
class DetectedPeak:
    two_theta: float
    height: float
    prominence: float
    fwhm_estimate: float
    index: int


def robust_noise(y: np.ndarray) -> float:
    """White-noise standard deviation of ``y`` from its second differences (median absolute deviation; peaks and a smooth
    background hardly contribute): 1.4826 x MAD(y[i-1] - 2 y[i] + y[i+1]) / sqrt(6)."""
    yy = np.asarray(y, dtype=float)
    if yy.size < 5:
        return 0.0
    d2 = yy[2:] - 2.0 * yy[1:-1] + yy[:-2]
    return float(1.4826 * np.median(np.abs(d2 - np.median(d2))) / np.sqrt(6.0))


def detect_peaks(
    two_theta: np.ndarray,
    y: np.ndarray,
    prominence_rel: float = 0.01,
    min_distance_deg: float = 0.2,
    min_height: float | None = None,
    noise_sigmas: float = NOISE_SIGMAS,
) -> list[DetectedPeak]:
    """Local maxima whose prominence is at least ``prominence_rel`` x (max - min) of ``y`` and ``noise_sigmas`` x the robust noise
    level (from the second differences, so a low-count pattern does not fill with noise bumps), and that are
    ``min_distance_deg`` apart (the higher one wins). Detection runs on a lightly smoothed copy; reported heights are ``y``'s."""
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    if tt.size < 5:
        return []
    step = float(np.median(np.diff(tt)))
    span = float(yy.max() - yy.min())
    if span <= 0:
        return []
    win = max(5, round(0.06 / step) | 1)
    win = min(win, (yy.size - 1) | 1)
    smooth = savgol_filter(yy, win, 2) if win >= 5 and win < yy.size else yy
    distance = max(1, round(min_distance_deg / step))
    noise = robust_noise(yy)
    kwargs = {"prominence": max(prominence_rel * span, noise_sigmas * noise), "distance": distance}
    if min_height is not None:
        kwargs["height"] = min_height
    idx, props = find_peaks(smooth, **kwargs)
    if idx.size == 0:
        return []
    widths = peak_widths(smooth, idx, rel_height=0.5)[0] * step
    return [
        DetectedPeak(float(tt[i]), float(yy[i]), float(props["prominences"][k]), float(widths[k]), int(i))
        for k, i in enumerate(idx)
    ]


# ------------------------------------------------------------------------------------- noise-based detection (round 1123g)

#: "Identify peaks" detection: a peak stands at least N local noise σ above its surroundings (prominence ≥ N·σ_local) and is at least
#: this wide (FWHM, degrees 2θ). Never relative to the scan's maximum: a small peak next to a huge one is found the same way.
DEFAULT_SENSITIVITY = 4.0
SENSITIVITY_RANGE = (2.0, 10.0)
DEFAULT_MIN_WIDTH_DEG = 0.05
#: the window (degrees 2θ) of the smooth curve whose residual is the noise, and of the sliding MAD of that residual
NOISE_SMOOTH_DEG = 0.1
NOISE_WINDOW_DEG = 2.0
#: a reflection tracked from other scans is "weak" from this significance on (σ)
WEAK_SIGMA = 2.0


def _odd(n: int) -> int:
    return n if n % 2 else n + 1


def local_noise(two_theta: np.ndarray, y: np.ndarray, smooth_deg: float = NOISE_SMOOTH_DEG, window_deg: float = NOISE_WINDOW_DEG) -> np.ndarray:
    """σ of the noise at every point (round 1123g): the residual of ``y`` after a smooth Savitzky–Golay curve (order 2, ``smooth_deg``
    wide, which follows the peaks and the background), its MAD in a sliding ``window_deg`` window, × 1.4826, divided by
    sqrt(1 − c₀) (c₀ = the smoother's central weight: white noise of σ leaves a residual of σ·sqrt(1 − c₀)). Never 0: floored at a
    tenth of the scan's median σ."""
    import pandas as pd

    from kabal.core._lazy import lazy_func

    savgol_coeffs = lazy_func("scipy.signal", "savgol_coeffs")
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    n = yy.size
    if n < 7:
        return np.full(n, max(robust_noise(yy), 1e-12))
    step = float(np.median(np.diff(tt))) or 1e-3
    win = min(_odd(max(5, round(smooth_deg / step))), _odd(n - 2))
    smooth = savgol_filter(yy, win, 2)
    c0 = float(savgol_coeffs(win, 2)[win // 2])
    resid = pd.Series(yy - smooth)
    w = max(7, round(window_deg / step))
    med = resid.rolling(w, center=True, min_periods=max(3, w // 4)).median()
    mad = (resid - med).abs().rolling(w, center=True, min_periods=max(3, w // 4)).median()
    sigma = (1.4826 * mad / np.sqrt(max(1.0 - c0, 1e-6))).to_numpy(dtype=float)
    good = np.isfinite(sigma) & (sigma > 0)
    typical = float(np.median(sigma[good])) if good.any() else max(robust_noise(yy), 1e-12)
    sigma = np.where(good, sigma, typical)
    return np.maximum(sigma, 0.1 * typical if typical > 0 else 1e-12)


@dataclass(frozen=True)
class NoisePeak(DetectedPeak):
    """A peak found by :func:`detect_peaks_noise`: also its local noise σ and its significance (prominence / σ)."""

    sigma: float = 0.0
    significance: float = 0.0


def _detection_curve(tt: np.ndarray, yy: np.ndarray) -> np.ndarray:
    step = float(np.median(np.diff(tt))) or 1e-3
    win = min(_odd(max(5, round(0.06 / step))), _odd(yy.size - 2))
    return savgol_filter(yy, win, 2) if 5 <= win < yy.size else yy


def detect_peaks_noise(
    two_theta: np.ndarray,
    y: np.ndarray,
    sensitivity: float = DEFAULT_SENSITIVITY,
    min_width_deg: float = DEFAULT_MIN_WIDTH_DEG,
    min_distance_deg: float = DEFAULT_MIN_DISTANCE,
) -> list[NoisePeak]:
    """Peaks whose prominence is at least ``sensitivity`` × the LOCAL noise σ (:func:`local_noise`) at the peak and whose FWHM is at
    least ``min_width_deg`` (round 1123g). Nothing is relative to the scan's maximum. Run on a lightly smoothed copy (0.06°), like
    :func:`detect_peaks`; the heights reported are ``y``'s; ``min_distance_deg`` apart (the higher one wins)."""
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    if tt.size < 7 or not np.isfinite(yy).any():
        return []
    step = float(np.median(np.diff(tt))) or 1e-3
    sigma = local_noise(tt, yy)
    curve = _detection_curve(tt, yy)
    idx, props = find_peaks(curve, prominence=0.0, distance=max(1, round(min_distance_deg / step)))
    if idx.size == 0:
        return []
    widths = peak_widths(curve, idx, rel_height=0.5)[0] * step
    out = []
    for k, i in enumerate(idx):
        sig = float(sigma[i])
        prom = float(props["prominences"][k])
        if prom >= float(sensitivity) * sig and widths[k] >= float(min_width_deg):
            out.append(NoisePeak(float(tt[i]), float(yy[i]), prom, float(widths[k]), int(i), sig, prom / sig if sig > 0 else float("inf")))
    return out


def significance_near(two_theta: np.ndarray, y: np.ndarray, center: float, tolerance_deg: float) -> tuple[float, float] | None:
    """``(2θ, significance in σ)`` of the strongest local maximum within ±``tolerance_deg`` of ``center`` (prominence / local σ), or
    None when there is no maximum there: the weak-peak search of the cross-scan tracking (round 1123g)."""
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    if tt.size < 7:
        return None
    curve = _detection_curve(tt, yy)
    idx, props = find_peaks(curve, prominence=0.0)
    sel = [k for k, i in enumerate(idx) if abs(tt[i] - center) <= tolerance_deg]
    if not sel:
        return None
    sigma = local_noise(tt, yy)
    best = max(sel, key=lambda k: props["prominences"][k] / max(sigma[idx[k]], 1e-12))
    i = int(idx[best])
    return float(tt[i]), float(props["prominences"][best] / max(float(sigma[i]), 1e-12))


#: Default k of the counting-statistics test (a peak must stand k x sqrt(raw counts) above the baseline).
POISSON_K = 3.0


@dataclass(frozen=True)
class PoissonResult:
    """The peaks that passed the counting-statistics test, the ones that did not, and the counts before / after."""

    kept: list[DetectedPeak]
    rejected: list[DetectedPeak]

    @property
    def n_before(self) -> int:
        return len(self.kept) + len(self.rejected)

    @property
    def n_after(self) -> int:
        return len(self.kept)


def poisson_filter(
    peaks: list[DetectedPeak], above_baseline: np.ndarray, raw_counts: np.ndarray, k: float | None = POISSON_K
) -> PoissonResult:
    """Keep a peak only if its height above the baseline exceeds ``k * sqrt(raw counts at the peak)`` (Poisson statistics of the
    counted photons). ``above_baseline`` is the baseline-corrected pattern in counts (not normalised); ``raw_counts`` the measured
    counts. ``k`` of ``None`` or 0 keeps everything."""
    if not k or k <= 0:
        return PoissonResult(list(peaks), [])
    kept: list[DetectedPeak] = []
    rejected: list[DetectedPeak] = []
    for p in peaks:
        height = float(above_baseline[p.index])
        sigma = float(np.sqrt(max(float(raw_counts[p.index]), 1.0)))
        (kept if height > k * sigma else rejected).append(p)
    return PoissonResult(kept, rejected)


# ------------------------------------------------------------------------------------------------------- fitting


@dataclass
class PeakFit:
    """One fitted reflection. ``*_err`` are 1σ from the Jacobian, scaled by the residual variance."""

    position: float
    fwhm: float
    eta: float
    area: float
    height: float
    position_err: float
    fwhm_err: float
    eta_err: float
    area_err: float
    window: tuple[float, float]
    n_points: int
    reduced_chi2: float
    converged: bool
    message: str = ""
    group: int = 0
    background: tuple[float, float] = (0.0, 0.0)  # constant and slope (per degree) at the window centre
    flags: list[str] = field(default_factory=list)


def _clusters(positions: list[float], window: float, mode: str) -> list[list[float]]:
    pos = sorted(positions)
    if mode == "peak":
        return [[p] for p in pos]
    groups: list[list[float]] = []
    for p in pos:
        if groups and p - groups[-1][-1] < window:
            groups[-1].append(p)
        else:
            groups.append([p])
    return groups


def fit_peaks(
    two_theta: np.ndarray,
    y: np.ndarray,
    positions: list[float],
    window_deg: float = 1.0,
    mode: str = "window",
    sigma: np.ndarray | None = None,
    fwhm_guess: float = 0.15,
) -> list[PeakFit]:
    """Fit pseudo-Voigt peaks at the given starting ``positions``.

    ``mode="window"`` fits peaks whose windows overlap together (shared linear background); ``mode="peak"`` fits each one alone
    in its own window. ``sigma`` (same length as ``y``) weights the points (for counts use ``sqrt(max(counts, 1))``); without it
    the fit is unweighted. Uncertainties are scaled by the reduced χ² so that they are meaningful either way.
    """
    if mode not in PEAK_FIT_MODES:
        raise ValueError(f"Unknown fit mode '{mode}' (use one of {PEAK_FIT_MODES}).")
    if window_deg <= 0:
        raise ValueError("The fit window must be positive.")
    tt = np.asarray(two_theta, dtype=float)
    yy = np.asarray(y, dtype=float)
    out: list[PeakFit] = []
    for g, group in enumerate(_clusters(list(positions), window_deg, mode)):
        lo = group[0] - window_deg / 2.0
        hi = group[-1] + window_deg / 2.0
        sel = (tt >= lo) & (tt <= hi)
        n_pts = int(sel.sum())
        n_par = 2 + 4 * len(group)
        if n_pts <= n_par:
            for p in group:
                out.append(
                    PeakFit(
                        p,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        (lo, hi),
                        n_pts,
                        np.nan,
                        False,
                        "too few points in the window",
                        g,
                        flags=["too_few_points"],
                    )
                )
            continue
        x, v = tt[sel], yy[sel]
        w = 1.0 / np.asarray(sigma, dtype=float)[sel] if sigma is not None else np.ones(n_pts)
        x0 = float(x.mean())
        base0 = float(np.percentile(v, 10))
        p0 = [base0, 0.0]
        lb = [-np.inf, -np.inf]
        ub = [np.inf, np.inf]
        for p in group:
            h = max(float(v[np.argmin(np.abs(x - p))]) - base0, 1e-9)
            area0 = h * fwhm_guess * 1.064
            p0 += [p, fwhm_guess, 0.5, area0]
            step = float(np.median(np.diff(x)))
            lb += [p - window_deg / 2.0, max(2.0 * step, 1e-4), 0.0, 0.0]
            ub += [p + window_deg / 2.0, window_deg, 1.0, np.inf]

        def model(params: np.ndarray, x: np.ndarray = x, x0: float = x0, group: list[float] = group) -> np.ndarray:
            m = params[0] + params[1] * (x - x0)
            for k in range(len(group)):
                pos, fwhm, eta, area = params[2 + 4 * k : 6 + 4 * k]
                m = m + pseudo_voigt(x, pos, fwhm, eta, area)
            return m

        def resid(params: np.ndarray, model=model, v: np.ndarray = v, w: np.ndarray = w) -> np.ndarray:
            return (model(params) - v) * w

        try:
            res = least_squares(resid, p0, bounds=(lb, ub), x_scale="jac", max_nfev=2000)
        except (ValueError, FloatingPointError) as e:  # pragma: no cover - defensive
            for p in group:
                out.append(
                    PeakFit(
                        p,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        np.nan,
                        (lo, hi),
                        n_pts,
                        np.nan,
                        False,
                        str(e),
                        g,
                        flags=["fit_failed"],
                    )
                )
            continue
        dof = n_pts - n_par
        rss = float(np.sum(res.fun**2))
        chi2 = rss / dof
        try:
            cov = np.linalg.inv(res.jac.T @ res.jac) * chi2
            err = np.sqrt(np.clip(np.diag(cov), 0.0, None))
        except np.linalg.LinAlgError:
            err = np.full(n_par, np.nan)
        for k in range(len(group)):
            pos, fwhm, eta, area = res.x[2 + 4 * k : 6 + 4 * k]
            e = err[2 + 4 * k : 6 + 4 * k]
            flags = []
            if eta <= 1e-6 or eta >= 1 - 1e-6:
                flags.append("eta_at_bound")
            if fwhm >= window_deg * 0.95:
                flags.append("fwhm_at_window")
            if not (np.isfinite(e[3]) and e[3] > 0 and area / e[3] >= LOW_SIGNIFICANCE):
                flags.append("low_significance")
            out.append(
                PeakFit(
                    float(pos),
                    float(fwhm),
                    float(eta),
                    float(area),
                    float(pseudo_voigt(np.array([pos]), pos, fwhm, eta, area)[0]),
                    float(e[0]),
                    float(e[1]),
                    float(e[2]),
                    float(e[3]),
                    (float(lo), float(hi)),
                    n_pts,
                    float(chi2),
                    bool(res.success),
                    res.message,
                    g,
                    (float(res.x[0]), float(res.x[1])),
                    flags,
                )
            )
    return sorted(out, key=lambda f: f.position)


# ------------------------------------------------------------------------------------------------------- Scherrer


@dataclass(frozen=True)
class ScherrerResult:
    """Crystallite size estimate. Always approximate: it assumes the stated K and ignores strain, so say so wherever it is shown."""

    size_A: float | None
    beta_deg: float | None
    k: float
    instrumental_fwhm_deg: float
    note: str
    approximate: bool = True


def scherrer(
    fwhm_deg: float,
    two_theta_deg: float,
    wavelength: Wavelength | None,
    k: float | None,
    instrumental_fwhm_deg: float | None,
) -> ScherrerResult:
    """τ = K λ / (β cos θ) with β = sqrt(FWHM² − FWHM_inst²). Needs λ, K and the instrumental FWHM (none is assumed)."""
    lam = require_wavelength(wavelength, "the Scherrer size")
    if k is None or k <= 0:
        raise ValueError("The Scherrer size needs the shape factor K (for example 0.9) chosen by you.")
    if instrumental_fwhm_deg is None or instrumental_fwhm_deg < 0:
        raise ValueError(
            "The Scherrer size needs the instrumental FWHM (a number, or fit an instrument-standard scan)."
        )
    if not fwhm_deg > 0:
        raise ValueError("The peak FWHM must be positive.")
    diff = fwhm_deg**2 - instrumental_fwhm_deg**2
    if diff <= 0:
        return ScherrerResult(
            None,
            None,
            k,
            instrumental_fwhm_deg,
            "The peak is not broader than the instrument: no size can be estimated.",
        )
    beta = float(np.sqrt(diff))
    theta = np.radians(two_theta_deg) / 2.0
    size = k * lam / (np.radians(beta) * np.cos(theta))
    return ScherrerResult(float(size), beta, k, instrumental_fwhm_deg, "approximate (Scherrer; strain ignored)")


def instrument_fwhm_from_standard(two_theta: np.ndarray, y: np.ndarray, near: float, window_deg: float = 1.0) -> float:
    """FWHM of the standard-scan reflection nearest to ``near`` (pseudo-Voigt fit), to use as the instrumental width."""
    cand = detect_peaks(two_theta, y, prominence_rel=0.05, min_distance_deg=0.2)
    if not cand:
        raise ValueError("No reflection was found in the standard scan.")
    start = min(cand, key=lambda c: abs(c.two_theta - near))
    fit = fit_peaks(two_theta, y, [start.two_theta], window_deg=window_deg, fwhm_guess=max(start.fwhm_estimate, 0.02))[
        0
    ]
    if not fit.converged or not np.isfinite(fit.fwhm):
        raise ValueError("The reflection of the standard scan could not be fitted.")
    return fit.fwhm
