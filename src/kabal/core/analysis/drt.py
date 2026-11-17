"""Native DRT (distribution of relaxation times) by Tikhonov-regularised RBF discretisation.

References (cited from memory; implemented from their description and ``docs/phase_9b_design.md``,
no third-party implementation was copied or translated)
-------------------------------------------------------------------------------------------------
* Wan, T. H., Saccoccio, M., Chen, C., Ciucci, F. (2015), "Influence of the Discretization Methods
  on the Distribution of Relaxation Times Deconvolution: Implementing Radial Basis Functions with
  DRTtools", Electrochim. Acta 184, 483-499 (Gaussian RBF discretisation, analytical kernels).
* Saccoccio, M., Wan, T. H., Chen, C., Ciucci, F. (2014), "Optimal Regularization in Distribution
  of Relaxation Times applied to Electrochemical Impedance Spectroscopy: Ridge and Lasso
  Regression Methods - A Theoretical and Experimental Study", Electrochim. Acta 147, 470-482
  (GCV / modified GCV / robust GCV / L-curve selection of the regularisation parameter).
* Lukas, M. A. (2006), "Robust generalized cross-validation for choosing the regularization
  parameter", Inverse Problems 22, 1883 (robust GCV).

Model and derivation
--------------------
The polarisation impedance is ``Z(w) = R_inf + j w L + 1/(j w C_0) + int g(ln tau) / (1 + j w tau) dln tau``
with ``tau = 1/(2 pi f_c)`` (design doc 1.1) and ``w = 2 pi f``. The distribution is expanded on
Gaussian radial basis functions centred on the nodes ``tau_m``::

    g(ln tau) = sum_m x_m exp(-(eps ln(tau/tau_m))^2),  x_m >= 0

Substituting gives the linear system ``Z' = R_inf + A_re x`` and ``-Z'' = -w L + c_inv/w + A_im x``
with the analytic-in-structure kernel integrals (``x = ln(tau/tau_m)``, ``alpha = w_n tau_m``)::

    A_re[n,m] = int exp(-(eps x)^2) / (1 + alpha^2 e^{2x}) dx
    A_im[n,m] = int exp(-(eps x)^2) alpha / (e^{-x} + alpha^2 e^{x}) dx

Because the nodes are log-uniform and ``alpha`` depends only on ``f_n / f_m``, both matrices are
Toeplitz: only one row and one column are integrated (here with a dense trapezoid rule on
``|x| <= 8/eps``, accurate to machine precision for these analytic integrands).

Tikhonov regularisation penalises the ``derivative_order = 2`` roughness ``x^T M x`` where
``M[n,m] = int g_n''(x) g_m''(x) dx`` (closed form for Gaussians). The augmented, non-negative
problem ``min ||A theta - b||^2 + lambda x^T M x, theta >= 0`` with
``theta = [x, R_inf, L, c_inv]`` is solved with ``scipy.optimize.lsq_linear`` using the symmetric
square root of ``M``. ``R_inf``, ``L`` and ``c_inv`` (the last only when series C_0 is on) are not
penalised.

Regularisation parameter
------------------------
The linear smoother restricted to the active (non-zero) parameters is
``H = A_P (A_P^T A_P + lambda L_P^T L_P)^-1 A_P^T`` with effective dof ``tr(H)``. With ``N`` real
equations and residual ``r``::

    GCV  = (||r||^2 / N) / (1 - tr(H)/N)^2
    mGCV = (||r||^2 / N) / (1 - phi tr(H)/N)^2                    (phi = MGCV_PHI)
    rGCV = (rho + (1 - rho) tr(H^2)/N) * GCV                      (rho = RGCV_RHO)

and the L-curve criterion is the maximum curvature of ``(log||r||, log sqrt(x^T M x))`` against
``log lambda``. ``MGCV_PHI`` and ``RGCV_RHO`` are **[ASSUMPTION]** values (not taken from a source
we could verify). A minimum on the first or last grid value is reported as *not found* (boundary).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from kabal.core._lazy import lazy_func, lazy_module

optimize = lazy_module("scipy.optimize")  # imported on first use
signal = lazy_module("scipy.signal")
toeplitz = lazy_func("scipy.linalg", "toeplitz")

LAMBDA_MIN = 1e-10
LAMBDA_MAX = 1e2
DEFAULT_N_LAMBDAS = 49  # 4 per decade
LAMBDA_CRITERIA = ("gcv", "gcvtol", "mgcv", "rgcv", "lcurve")

#: "GCV + tolerance": the largest lambda (above the GCV minimum) whose GCV is within this fraction of the
#: minimum. GCV is nearly flat at small lambda, so its argmin is poorly determined; the tolerance rule
#: takes the smoothest solution that is statistically indistinguishable from it.
GCV_TOLERANCE = 0.10

#: Documented defaults of the peak robustness flag: a matching peak must exist within this many decades
#: of tau in both the lambda/10 and the lambda*10 solution, and its R must agree within this fraction.
ROBUST_TAU_DECADES = 0.25
ROBUST_R_REL = 0.30

#: [ASSUMPTION] stabilisation parameter of modified GCV (phi > 1 favours smoother solutions).
MGCV_PHI = 2.0
#: [ASSUMPTION] weight of robust GCV (Lukas 2006 suggests values around 0.3).
RGCV_RHO = 0.3


def criterion_constants_note(criterion: str) -> str | None:
    """Text naming the tuning constant of mGCV / rGCV and that it is an assumed default (else None)."""
    if criterion == "mgcv":
        return f"mGCV phi = {MGCV_PHI:g} (assumed default; no verified source)"
    if criterion == "rgcv":
        return f"rGCV rho = {RGCV_RHO:g} (assumed default; no verified source)"
    return None


CRITERION_TOOLTIP = (
    f"mGCV uses phi = {MGCV_PHI:g} and rGCV uses rho = {RGCV_RHO:g}. These are assumed defaults: "
    "no verified source recommends them (the pyimpspec documentation gives no values). GCV and L-curve "
    "have no such constants."
)

#: Relative prominence of a peak, as a fraction of the maximum of gamma.
PEAK_PROMINENCE = 0.01
#: A peak is "near measurement limit" within this many decades of f_max or f_min.
NEAR_LIMIT_DECADES = 0.5
N_DENSE = 400


def tau_from_freq(freq: np.ndarray) -> np.ndarray:
    """Kabal tau convention: tau = 1/(2 pi f_c), the physical RC time constant (tau = R*C)."""
    return 1.0 / (2.0 * math.pi * np.asarray(freq, dtype=float))


def fc_from_tau(tau: np.ndarray | float) -> np.ndarray:
    """Characteristic frequency f_c = 1/(2 pi tau)."""
    return 1.0 / (2.0 * math.pi * np.asarray(tau, dtype=float))


# ---------------------------------------------------------------------------
# Kernel matrices
# ---------------------------------------------------------------------------


def _trapezoid(y: np.ndarray, x: np.ndarray, axis: int = -1) -> np.ndarray:
    return np.trapezoid(y, x, axis=axis) if hasattr(np, "trapezoid") else np.trapz(y, x, axis=axis)


def _quad_axis(epsilon: float) -> tuple[np.ndarray, np.ndarray]:
    """Integration abscissae and Gaussian weights for |x| <= 8/eps (weight < 1e-27 outside)."""
    half = 8.0 / epsilon
    n = int(min(40001, max(2001, math.ceil(2.0 * half / 0.002) + 1)))
    x = np.linspace(-half, half, n)
    return x, np.exp(-((epsilon * x) ** 2))


def _g_real(alpha: np.ndarray, epsilon: float) -> np.ndarray:
    x, gauss = _quad_axis(epsilon)
    integrand = gauss[None, :] / (1.0 + (alpha[:, None] ** 2) * np.exp(2.0 * x)[None, :])
    return _trapezoid(integrand, x, axis=1)


def _g_imag(alpha: np.ndarray, epsilon: float) -> np.ndarray:
    x, gauss = _quad_axis(epsilon)
    integrand = gauss[None, :] * alpha[:, None] / (np.exp(-x)[None, :] + (alpha[:, None] ** 2) * np.exp(x)[None, :])
    return _trapezoid(integrand, x, axis=1)


def _inner_prod_rbf_2(freq_n: np.ndarray, freq_m: float, epsilon: float) -> np.ndarray:
    """Closed-form <g_n'', g_m''> for Gaussian RBFs (derivative order 2)."""
    a = epsilon * np.log(freq_n / freq_m)
    return epsilon**3 * (3.0 - 6.0 * a**2 + a**4) * np.exp(-(a**2) / 2.0) * math.sqrt(math.pi / 2.0)


def assemble_matrices(
    freq_desc: np.ndarray, tau: np.ndarray, fwhm_coeff: float = 0.5
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Assemble ``(A_re, A_im, M2, epsilon)`` for nodes ``tau`` and measured frequencies.

    ``fwhm_coeff = 0.5`` sets FWHM = 2 * delta (delta = mean node spacing in ln tau) so that
    neighbouring Gaussians overlap smoothly without grid ripple.
    """
    freq_desc = np.asarray(freq_desc, dtype=float)
    fwhm = 2.0 * math.sqrt(math.log(2.0))
    delta = float(np.mean(np.diff(np.log(1.0 / freq_desc))))
    epsilon = fwhm / (2.0 * delta) if fwhm_coeff == 0.5 else (fwhm_coeff * fwhm / delta)

    w0 = 2.0 * math.pi * freq_desc[0]
    r_re = _g_real(w0 * tau, epsilon)
    c_re = _g_real(2.0 * math.pi * freq_desc * tau[0], epsilon)
    a_re = toeplitz(c_re, r_re)

    r_im = _g_imag(w0 * tau, epsilon)
    c_im = _g_imag(2.0 * math.pi * freq_desc * tau[0], epsilon)
    a_im = toeplitz(c_im, r_im)

    # <g_n'', g_m''> is even in ln(f_n/f_m), so M2 is symmetric Toeplitz.
    m_2 = toeplitz(_inner_prod_rbf_2(freq_desc, freq_desc[0], epsilon))
    return a_re, a_im, m_2, float(epsilon)


@dataclass
class DRTProblem:
    """Everything needed to solve for any lambda on one spectrum (arrays in descending f)."""

    freq: np.ndarray
    z_re: np.ndarray
    z_im: np.ndarray
    tau: np.ndarray
    epsilon: float
    include_cap: bool
    a_fit: np.ndarray
    b_fit: np.ndarray
    l_reg: np.ndarray
    n_extra: int = field(init=False)

    def __post_init__(self) -> None:
        self.n_extra = 3 if self.include_cap else 2

    @property
    def n_tau(self) -> int:
        """Number of RBF nodes."""
        return len(self.tau)


def build_problem(
    freq: np.ndarray, z_re: np.ndarray, z_im: np.ndarray, *, include_cap: bool, fwhm_coeff: float = 0.5
) -> DRTProblem:
    """Sort by descending frequency, build the node grid (tau = 1/(2 pi f)) and the system."""
    freq = np.asarray(freq, dtype=float)
    order = np.argsort(freq)[::-1]
    f_d = freq[order]
    zr = np.asarray(z_re, dtype=float)[order]
    zi = np.asarray(z_im, dtype=float)[order]
    tau = tau_from_freq(f_d)
    a_re, a_im, m_2, eps = assemble_matrices(f_d, tau, fwhm_coeff)
    n_pts = len(f_d)
    w = 2.0 * math.pi * f_d

    w_m, v_m = np.linalg.eigh(m_2)
    l_reg = v_m @ np.diag(np.sqrt(np.clip(w_m, 1e-12, None))) @ v_m.T

    cols_re = [a_re, np.ones((n_pts, 1)), np.zeros((n_pts, 1))]
    cols_im = [a_im, np.zeros((n_pts, 1)), -w.reshape(-1, 1)]
    if include_cap:
        cols_re.append(np.zeros((n_pts, 1)))
        cols_im.append((1.0 / w).reshape(-1, 1))
    a_fit = np.block([[np.column_stack(cols_re)], [np.column_stack(cols_im)]])
    b_fit = np.hstack([zr, -zi])
    return DRTProblem(f_d, zr, zi, tau, eps, include_cap, a_fit, b_fit, l_reg)


def solve_lambda(problem: DRTProblem, lam: float) -> np.ndarray:
    """Non-negative regularised solution ``theta = [x, R_inf, L, (c_inv)]`` for one lambda."""
    n_tau, n_extra = problem.n_tau, problem.n_extra
    a_reg = np.block([[math.sqrt(lam) * problem.l_reg, np.zeros((n_tau, n_extra))]])
    a_aug = np.vstack([problem.a_fit, a_reg])
    b_aug = np.hstack([problem.b_fit, np.zeros(n_tau)])
    n_par = n_tau + n_extra
    try:
        sol, _ = optimize.nnls(a_aug, b_aug, maxiter=50 * n_par)
    except RuntimeError:
        # Lawson-Hanson hit its iteration limit: fall back to the exact bounded active-set method.
        sol = optimize.lsq_linear(
            a_aug, b_aug, bounds=(np.zeros(n_par), np.full(n_par, np.inf)), method="bvls", max_iter=50 * n_par
        ).x
    return sol


def _criteria_at(problem: DRTProblem, lam: float, sol: np.ndarray) -> dict[str, float]:
    """Residual, roughness, effective dof and GCV-family values for one solved lambda."""
    a, b = problem.a_fit, problem.b_fit
    n = len(b)
    resid = b - a @ sol
    res_sq = float(resid @ resid)
    x = sol[: problem.n_tau]
    rough = float(np.linalg.norm(problem.l_reg @ x))

    col_norm = np.linalg.norm(a, axis=0)
    active = sol * col_norm > 1e-6 * float(np.linalg.norm(b))
    if not np.any(active):
        dof, dof2 = 0.0, 0.0
    else:
        a_p = a[:, active]
        reg = np.zeros((problem.n_tau + problem.n_extra,) * 2)
        reg[: problem.n_tau, : problem.n_tau] = lam * (problem.l_reg.T @ problem.l_reg)
        g = a_p.T @ a_p + reg[np.ix_(active, active)]
        sol_g = np.linalg.solve(g, a_p.T)
        hat = a_p @ sol_g
        dof = float(np.trace(hat))
        dof2 = float(np.sum(hat * hat))

    def gcv_like(phi: float) -> float:
        denom = 1.0 - phi * dof / n
        return (res_sq / n) / denom**2 if denom > 0.05 else float("inf")

    gcv = gcv_like(1.0)
    return {
        "res_norm": math.sqrt(res_sq),
        "rough": rough,
        "dof": dof,
        "gcv": gcv,
        "mgcv": gcv_like(MGCV_PHI),
        "rgcv": (RGCV_RHO + (1.0 - RGCV_RHO) * dof2 / n) * gcv if math.isfinite(gcv) else float("inf"),
    }


def _lcurve_curvature(log_lam: np.ndarray, res_norm: np.ndarray, rough: np.ndarray) -> np.ndarray:
    """Curvature of the L-curve (log res, log roughness) parameterised by log lambda."""
    xs = np.log10(np.clip(res_norm, 1e-300, None))
    ys = np.log10(np.clip(rough, 1e-300, None))
    dx, dy = np.gradient(xs, log_lam), np.gradient(ys, log_lam)
    ddx, ddy = np.gradient(dx, log_lam), np.gradient(dy, log_lam)
    denom = (dx**2 + dy**2) ** 1.5
    with np.errstate(divide="ignore", invalid="ignore"):
        kappa = np.where(denom > 0, (dx * ddy - dy * ddx) / denom, 0.0)
    return kappa


def gcv_tolerance_index(gcv: np.ndarray, i_min: int, tol: float = GCV_TOLERANCE) -> int:
    """Index of the largest lambda of the contiguous run above ``i_min`` with GCV <= (1 + tol) * min."""
    limit = gcv[i_min] * (1.0 + tol)
    i = i_min
    while i + 1 < len(gcv) and gcv[i + 1] <= limit:
        i += 1
    return i


@dataclass
class LambdaSelection:
    """Outcome of the lambda search on one spectrum."""

    criterion: str
    lam: float
    found: bool
    grid: np.ndarray
    values: np.ndarray
    direction: str  # "min" (GCV family) or "max" (L-curve curvature)
    solution: np.ndarray


def select_lambda(
    problem: DRTProblem,
    criterion: str = "gcvtol",
    n_lambdas: int = DEFAULT_N_LAMBDAS,
    lam_min: float = LAMBDA_MIN,
    lam_max: float = LAMBDA_MAX,
) -> LambdaSelection:
    """Evaluate the criterion on a log grid and pick the optimum (boundary = not found)."""
    if criterion not in LAMBDA_CRITERIA:
        raise ValueError(f"Unknown lambda criterion {criterion!r}; expected one of {LAMBDA_CRITERIA}.")
    grid = np.logspace(math.log10(lam_min), math.log10(lam_max), n_lambdas)
    sols, crit = [], []
    for lam in grid:
        sol = solve_lambda(problem, float(lam))
        sols.append(sol)
        crit.append(_criteria_at(problem, float(lam), sol))
    if criterion == "lcurve":
        values = _lcurve_curvature(
            np.log10(grid), np.array([c["res_norm"] for c in crit]), np.array([c["rough"] for c in crit])
        )
        interior = values.copy()
        interior[[0, -1]] = -np.inf
        idx = int(np.argmax(interior))
        found = bool(np.isfinite(interior[idx]) and 0 < idx < len(grid) - 1)
        direction = "max"
    else:
        values = np.array([c["gcv" if criterion == "gcvtol" else criterion] for c in crit])
        idx = int(np.argmin(values))
        found = 0 < idx < len(grid) - 1 and bool(np.isfinite(values[idx]))
        if criterion == "gcvtol" and found:
            idx = gcv_tolerance_index(values, idx, GCV_TOLERANCE)
            found = idx < len(grid) - 1
        direction = "min"
    return LambdaSelection(criterion, float(grid[idx]), found, grid, values, direction, sols[idx])


# ---------------------------------------------------------------------------
# Result, dense evaluation and peaks
# ---------------------------------------------------------------------------


def evaluate_gamma(x_vec: np.ndarray, tau_nodes: np.ndarray, tau_eval: np.ndarray, epsilon: float) -> np.ndarray:
    """gamma(tau) = sum_m x_m exp(-(eps ln(tau/tau_m))^2) on a dense grid (Ohm)."""
    z = epsilon * np.log(tau_eval[:, None] / tau_nodes[None, :])
    return np.exp(-(z**2)) @ x_vec


@dataclass
class DRTPeak:
    """One peak of gamma(ln tau). Labels are assigned by increasing tau (P1..Pn)."""

    label: str
    tau_s: float
    f_c_Hz: float
    r_peak_Ohm: float
    near_limit: bool
    #: True/False when the lambda/10 and lambda*10 curves are available (see ``mark_robust``), else None.
    robust: bool | None = None


def derive_peaks(
    tau: np.ndarray,
    gamma: np.ndarray,
    f_min_hz: float,
    f_max_hz: float,
    rel_prominence: float = PEAK_PROMINENCE,
) -> list[DRTPeak]:
    """Detect peaks on a dense gamma(tau) curve (ascending tau).

    Peaks are local maxima above ``rel_prominence`` of the maximum of gamma. ``R_peak`` is the
    integral of gamma over ln tau between the neighbouring minima. ``near_limit`` is set when
    f_c lies within half a decade of the measured f_max or f_min. No physical meaning is attached
    to any peak.
    """
    tau = np.asarray(tau, dtype=float)
    gamma = np.asarray(gamma, dtype=float)
    if len(tau) < 3 or not np.any(gamma > 0):
        return []
    order = np.argsort(tau)
    t, g = tau[order], gamma[order]
    ln_t = np.log(t)
    g_max = float(np.max(g))
    pk, _ = signal.find_peaks(g, prominence=rel_prominence * g_max)
    valleys, _ = signal.find_peaks(-g)
    bounds = np.concatenate([[0], valleys, [len(g) - 1]])
    hi_lim = f_max_hz / 10**NEAR_LIMIT_DECADES
    lo_lim = f_min_hz * 10**NEAR_LIMIT_DECADES
    out: list[DRTPeak] = []
    for i, p in enumerate(pk):
        lo = int(bounds[bounds < p].max())
        hi = int(bounds[bounds > p].min())
        r_val = float(_trapezoid(g[lo : hi + 1], ln_t[lo : hi + 1]))
        f_c = 1.0 / (2.0 * math.pi * float(t[p]))
        out.append(DRTPeak(f"P{i + 1}", float(t[p]), f_c, r_val, bool(f_c > hi_lim or f_c < lo_lim)))
    return out


def mark_robust(
    peaks: list[DRTPeak],
    tau: np.ndarray,
    gamma_div10: np.ndarray,
    gamma_x10: np.ndarray,
    f_min_hz: float,
    f_max_hz: float,
) -> list[DRTPeak]:
    """Set ``robust`` on each peak from the lambda/10 and lambda*10 solutions.

    A peak is robust when each of the two sensitivity curves has a peak within ``ROBUST_TAU_DECADES`` of
    its tau and the R of that peak is within ``ROBUST_R_REL`` of the peak's own R. A statement about
    stability against the regularisation only, not about physical meaning.
    """
    others = [derive_peaks(tau, g, f_min_hz, f_max_hz) for g in (gamma_div10, gamma_x10)]
    for p in peaks:
        ok = True
        for cand in others:
            near = [c for c in cand if abs(math.log10(c.tau_s / p.tau_s)) <= ROBUST_TAU_DECADES]
            if not near:
                ok = False
                break
            best = min(near, key=lambda c: abs(math.log10(c.tau_s / p.tau_s)))
            if p.r_peak_Ohm <= 0 or abs(best.r_peak_Ohm - p.r_peak_Ohm) / p.r_peak_Ohm > ROBUST_R_REL:
                ok = False
                break
        p.robust = ok
    return peaks


@dataclass
class DRTResult:
    """Outcome of a DRT run. ``tau``/``gamma`` are the dense curve stored and plotted."""

    method: str
    tau: np.ndarray
    gamma: np.ndarray
    gamma_div10: np.ndarray | None
    gamma_x10: np.ndarray | None
    lam: float
    lambda_criterion: str
    lambda_found: bool
    lambda_grid: np.ndarray
    criterion_values: np.ndarray
    criterion_direction: str
    r_inf: float
    l0: float
    c0: float | None
    c0_mode: str
    c0_used: bool
    c0_info: dict[str, Any]
    epsilon: float
    n_points: int
    f_min_hz: float
    f_max_hz: float
    res_re_pct: np.ndarray
    res_im_pct: np.ndarray
    engine: str = ""
    engine_version: str = ""

    def peaks(self) -> list[DRTPeak]:
        """Peaks derived on read from the stored dense curve."""
        peaks = derive_peaks(self.tau, self.gamma, self.f_min_hz, self.f_max_hz)
        if self.gamma_div10 is not None and self.gamma_x10 is not None:
            mark_robust(peaks, self.tau, self.gamma_div10, self.gamma_x10, self.f_min_hz, self.f_max_hz)
        return peaks


def _fit_residuals(problem: DRTProblem, sol: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Relative Re/Im residuals (percent of |Z|) in descending-frequency order."""
    n = len(problem.freq)
    fit = problem.a_fit @ sol
    z_abs = np.hypot(problem.z_re, problem.z_im)
    return (problem.b_fit[:n] - fit[:n]) / z_abs * 100.0, (problem.b_fit[n:] - fit[n:]) / z_abs * 100.0


def run_drt(
    freq: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    *,
    c0_used: bool,
    c0_mode: str = "auto",
    c0_info: dict[str, Any] | None = None,
    method: str = "tr_rbf",
    lambda_mode: str = "gcvtol",
    lam: float | None = None,
    n_lambdas: int = DEFAULT_N_LAMBDAS,
    sensitivity: bool = True,
    n_dense: int = N_DENSE,
    problem: DRTProblem | None = None,
) -> DRTResult:
    """Compute the DRT of one spectrum.

    Args:
        freq, z_re, z_im: spectrum (Hz, Ohm, Ohm; z_im negative for capacitive systems).
        c0_used: resolved series-capacitance decision (see ``lin_kk.run_lin_kk``).
        lambda_mode: ``"gcv" | "gcvtol" | "mgcv" | "rgcv" | "lcurve"`` (search) or ``"manual"`` (``lam``).
        sensitivity: also compute gamma at lambda/10 and lambda*10.
        problem: pre-built system to reuse (must match the data and ``c0_used``).
    """
    if method != "tr_rbf":
        raise ValueError(f"Unsupported DRT method {method!r}.")
    if len(freq) < 8:
        raise ValueError(f"DRT needs at least 8 points; got {len(freq)}.")
    prob = problem or build_problem(freq, z_re, z_im, include_cap=c0_used)
    if lambda_mode == "manual":
        if lam is None or not lam > 0:
            raise ValueError("Manual lambda mode needs a positive lambda.")
        sol = solve_lambda(prob, float(lam))
        grid, values, direction, found, crit = np.array([]), np.array([]), "min", True, "manual"
        lam_used = float(lam)
    else:
        sel = select_lambda(prob, lambda_mode, n_lambdas)
        sol, lam_used, found = sel.solution, sel.lam, sel.found
        grid, values, direction, crit = sel.grid, sel.values, sel.direction, sel.criterion

    n_tau = prob.n_tau
    tau_dense = np.logspace(np.log10(prob.tau.min()), np.log10(prob.tau.max()), n_dense)
    gamma = evaluate_gamma(sol[:n_tau], prob.tau, tau_dense, prob.epsilon)
    g_lo = g_hi = None
    if sensitivity:
        g_lo = evaluate_gamma(solve_lambda(prob, lam_used / 10.0)[:n_tau], prob.tau, tau_dense, prob.epsilon)
        g_hi = evaluate_gamma(solve_lambda(prob, lam_used * 10.0)[:n_tau], prob.tau, tau_dense, prob.epsilon)
    c_inv = float(sol[n_tau + 2]) if prob.include_cap else 0.0
    res_re, res_im = _fit_residuals(prob, sol)
    return DRTResult(
        method=method,
        tau=tau_dense,
        gamma=gamma,
        gamma_div10=g_lo,
        gamma_x10=g_hi,
        lam=lam_used,
        lambda_criterion=crit,
        lambda_found=found,
        lambda_grid=grid,
        criterion_values=values,
        criterion_direction=direction,
        r_inf=float(sol[n_tau]),
        l0=float(sol[n_tau + 1]),
        c0=(1.0 / c_inv) if (prob.include_cap and c_inv > 1e-12) else None,
        c0_mode=c0_mode,
        c0_used=bool(prob.include_cap),
        c0_info=dict(c0_info or {}),
        epsilon=prob.epsilon,
        n_points=len(prob.freq),
        f_min_hz=float(prob.freq.min()),
        f_max_hz=float(prob.freq.max()),
        res_re_pct=res_re,
        res_im_pct=res_im,
    )
