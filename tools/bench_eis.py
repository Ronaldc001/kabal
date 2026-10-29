"""EIS Benchmark & Validation Tool for Kabal (Phase 9b).

Measures and validates:
1. Lin-KK validation (Schönleber et al. 2014):
   - Fast pure NumPy implementation (<15 ms).
   - Automated series capacitance (add_cap) for low-frequency capacitive tails.
   - Series inductance (add_ind) for high-frequency instrument cables.
   - M rule: largest M <= 40 with mu >= c (not "stop at first mu < c", which under-fits clean data).
   - Series C0 "Auto" decided from spectrum shape + fit gain (shared with DRT); tau = 1/(2 pi f_c).
2. Distribution of Relaxation Times (DRT):
   - Gaussian RBF Tikhonov regularization with analytical kernels (Wan et al. 2015).
   - Augmented state vector [x_gamma, R_inf, L0, C0] solved via bounded lsq_linear (x >= 0).
   - Fast optimal lambda search using non-negative GCV.
   - No hardcoded tau cutoff by default: preserves high-frequency bulk processes in solid electrolytes.
3. Synthetic circuit validation:
   - 2-RC and 3-RC clean circuits (max residual < 0.1 %, mu > 0.85).
   - 3-RC with 0.5 % Gaussian noise (residuals scale with noise level).
   - Low-frequency non-KK drift detection.
   - Stopping logic verification.
   - Synthetic RC + series L (recovers R_inf, L0, and true tau_peak with no spurious peaks).
"""

from __future__ import annotations

import argparse
import math
import time
from pathlib import Path
from typing import Any

import numpy as np
from scipy import integrate, optimize, signal
from scipy.linalg import toeplitz

from kabal.core.parsers.biologic_mpr import parse_biologic_mpr

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_MPR_DIR = REPO_ROOT / "tests" / "data" / "local_mpr"

# ---------------------------------------------------------------------------
# Pure NumPy Lin-KK Implementation (Schönleber et al. 2014)
# ---------------------------------------------------------------------------


#: Series capacitance "Auto" thresholds (shared by Lin-KK and DRT). Calibrated on the 22 spectra in
#: tests/data/local_mpr only: phase ratio -Z''/Z' at f_min is >= 0.437 for the tails and <= 0.157 for
#: the others; fit gain is >= 0.48 for the tails and <= 0.19 for the others. The C0-term threshold
#: does not discriminate on that set (kept as a sanity gate).
CAP_TAIL_POINTS = 6
CAP_MIN_PHASE_RATIO = 0.3
CAP_MIN_TERM = 0.10
CAP_MIN_GAIN = 0.30


def series_cap_shape(f_asc: np.ndarray, z_re: np.ndarray, z_im: np.ndarray) -> dict[str, Any]:
    """Shape features of the low-frequency end (arrays sorted by ascending frequency).

    tail_rising: -Z'' rises as f decreases over the lowest CAP_TAIL_POINTS points.
    phase_ratio: -Z''/Z' at f_min (small when the spectrum reaches the real axis).
    """
    k = min(CAP_TAIL_POINTS, len(f_asc))
    slope = float(np.polyfit(np.log(f_asc[:k]), -z_im[:k], 1)[0])
    ratio = float(-z_im[0] / z_re[0]) if z_re[0] > 0 else float("inf")
    return {"tail_rising": slope < 0.0, "phase_ratio": ratio}


def run_lin_kk(
    f: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    c: float | None = 0.85,
    max_m: int = 40,
    m_fixed: int | None = None,
    fit_type: str = "complex",
    add_cap: bool | str = "auto",
    add_ind: bool = True,
) -> dict[str, Any]:
    """Pure NumPy Lin-KK linearity test (Schönleber et al. 2014).

    Convention:
      f: frequency in Hz
      z_re: real part of impedance in Ohm
      z_im: imaginary part of impedance in Ohm (for capacitive systems, z_im < 0)
      add_cap: True, False, or 'auto' (checks if series capacitance C0 improves fit)
      add_ind: True (includes series inductance L0)
    """
    sort_idx = np.argsort(f)
    f_s = f[sort_idx]
    z_re_s = z_re[sort_idx]
    z_im_s = z_im[sort_idx]
    z_complex = z_re_s + 1j * z_im_s
    z_abs = np.abs(z_complex)
    w = 2.0 * math.pi * f_s
    n_pts = len(f_s)

    def _get_ts(m_rc: int) -> np.ndarray:
        t_max = 1.0 / (2.0 * math.pi * np.min(f_s))
        t_min = 1.0 / (2.0 * math.pi * np.max(f_s))
        if m_rc <= 1:
            return np.array([t_min])
        log_min = np.log10(t_min)
        log_max = np.log10(t_max)
        return 10.0 ** (log_min + (np.arange(m_rc) / (m_rc - 1.0)) * (log_max - log_min))

    def _fit_model(m_rc: int, cap_flag: bool):
        ts = _get_ts(m_rc)
        cols_re = [1.0 / z_abs]
        for tau in ts:
            denom = z_abs * (1.0 + (w * tau) ** 2)
            cols_re.append(1.0 / denom)
        if cap_flag:
            cols_re.append(np.zeros(n_pts))
        if add_ind:
            cols_re.append(np.zeros(n_pts))
        a_re = np.column_stack(cols_re)

        cols_im = [np.zeros(n_pts)]
        for tau in ts:
            denom = z_abs * (1.0 + (w * tau) ** 2)
            cols_im.append(-(w * tau) / denom)
        if cap_flag:
            cols_im.append(-1.0 / (w * z_abs))
        if add_ind:
            cols_im.append(w / z_abs)
        a_im = np.column_stack(cols_im)

        if fit_type == "complex":
            lhs = a_re.T @ a_re + a_im.T @ a_im
            rhs = a_re.T @ (z_re_s / z_abs) + a_im.T @ (z_im_s / z_abs)
            elements = np.linalg.solve(lhs, rhs)
        elif fit_type == "imag":
            a_im_sub = a_im[:, 1:]
            elem_im = np.linalg.pinv(a_im_sub) @ (z_im_s / z_abs)
            rc_resistors = elem_im[:m_rc]
            idx_extra = m_rc
            c_inv = elem_im[idx_extra] if cap_flag else 0.0
            if cap_flag:
                idx_extra += 1
            l0 = elem_im[idx_extra] if add_ind else 0.0
            z_rc = sum(r / (1.0 + 1j * w * tk) for r, tk in zip(rc_resistors, ts, strict=False))
            ws = 1.0 / (z_re_s**2 + z_im_s**2)
            r0 = float(np.sum(ws * (z_re_s - z_rc.real)) / np.sum(ws))
            elements = np.hstack([[r0], rc_resistors, ([c_inv] if cap_flag else []), ([l0] if add_ind else [])])
        else:
            a_re_sub = a_re[:, : m_rc + 1]
            elem_re = np.linalg.pinv(a_re_sub) @ (z_re_s / z_abs)
            r0 = elem_re[0]
            rc_resistors = elem_re[1:]
            z_rc = r0 + sum(r / (1.0 + 1j * w * tk) for r, tk in zip(rc_resistors, ts, strict=False))
            cols_im_extra = []
            if cap_flag:
                cols_im_extra.append(-1.0 / (w * z_abs))
            if add_ind:
                cols_im_extra.append(w / z_abs)
            if cols_im_extra:
                a_extra = np.column_stack(cols_im_extra)
                elem_extra = np.linalg.pinv(a_extra) @ ((z_im_s - z_rc.imag) / z_abs)
            else:
                elem_extra = np.array([])
            elements = np.hstack([elem_re, elem_extra])

        rc_resistors = elements[1 : m_rc + 1]
        neg_sum = np.sum(np.abs(rc_resistors[rc_resistors < 0]))
        pos_sum = np.sum(np.abs(rc_resistors[rc_resistors >= 0]))
        mu = 1.0 - (neg_sum / pos_sum if pos_sum > 0 else 1.0)

        z_fit = elements[0] + sum(r_k / (1.0 + 1j * w * tau_k) for r_k, tau_k in zip(rc_resistors, ts, strict=False))
        idx_e = m_rc + 1
        if cap_flag:
            c_inv_val = elements[idx_e]
            z_fit = z_fit - 1j * (c_inv_val / w)
            idx_e += 1
        if add_ind:
            l0_val = elements[idx_e]
            z_fit = z_fit + 1j * (w * l0_val)

        return elements, ts, mu, z_fit

    def _find_best_m(cap_flag: bool):
        if m_fixed is not None:
            elem, ts, mu_v, z_f = _fit_model(m_fixed, cap_flag)
            return m_fixed, elem, ts, mu_v, z_f

        if c is not None:
            # Largest M <= max_m with mu >= c. Stopping at the first mu < c under-fits clean
            # data (3-RC: M=12 -> ~2.8 % mean residual); mu is not monotone in M.
            best_tuple = None
            for m_try in range(5, max_m + 1):
                elem, ts, mu_val, z_fit = _fit_model(m_try, cap_flag)
                if mu_val >= c:
                    best_tuple = (m_try, elem, ts, mu_val, z_fit)
            if best_tuple is None:
                elem, ts, mu_val, z_fit = _fit_model(5, cap_flag)
                best_tuple = (5, elem, ts, mu_val, z_fit)
            return best_tuple
        else:
            elem, ts, mu_val, z_fit = _fit_model(max_m, cap_flag)
            return max_m, elem, ts, mu_val, z_fit

    cap_info: dict[str, Any] = {"mode": "auto" if add_cap == "auto" else ("on" if add_cap else "off")}
    if add_cap == "auto":
        shape = series_cap_shape(f_s, z_re_s, z_im_s)
        cap_info.update(shape)
        res_no = _find_best_m(False)
        res_cap = None
        if shape["tail_rising"] and shape["phase_ratio"] >= CAP_MIN_PHASE_RATIO:
            # Spectrum looks like an open-circuit capacitive tail: confirm with the fit.
            res_cap = _find_best_m(True)
            err_no = float(np.mean(np.abs(z_complex - res_no[4]) / z_abs))
            err_cap = float(np.mean(np.abs(z_complex - res_cap[4]) / z_abs))
            c_inv_val = float(res_cap[1][res_cap[0] + 1])
            cap_info["fit_gain"] = 1.0 - err_cap / err_no
            cap_info["c_inv"] = c_inv_val
            cap_info["cap_term_rel"] = (c_inv_val / w[0]) / abs(z_im_s[0])
        cap_used = (
            res_cap is not None
            and cap_info["c_inv"] > 0.0
            and cap_info["cap_term_rel"] >= CAP_MIN_TERM
            and cap_info["fit_gain"] >= CAP_MIN_GAIN
        )
        best_m, best_elements, _best_ts, best_mu, best_z_fit = res_cap if cap_used else res_no
    else:
        cap_used = bool(add_cap)
        best_m, best_elements, _best_ts, best_mu, best_z_fit = _find_best_m(cap_used)
    c_inv_fit = float(best_elements[best_m + 1]) if cap_used else 0.0

    err_complex = (z_complex - best_z_fit) / z_abs
    inv_sort = np.argsort(sort_idx)
    res_re_pct = err_complex.real[inv_sort] * 100.0
    res_im_pct = err_complex.imag[inv_sort] * 100.0
    res_mag_pct = np.abs(err_complex)[inv_sort] * 100.0

    return {
        "M": best_m,
        "mu": best_mu,
        "cap_used": cap_used,
        "c_inv": c_inv_fit,
        "cap_info": cap_info,
        "res_re_pct": res_re_pct,
        "res_im_pct": res_im_pct,
        "res_mag_pct": res_mag_pct,
        "max_res_pct": float(np.max(res_mag_pct)),
        "mean_res_pct": float(np.mean(res_mag_pct)),
        "points_above_1pct": int(np.sum(res_mag_pct > 1.0)),
        "total_points": n_pts,
    }


# ---------------------------------------------------------------------------
# RBF-Tikhonov Implementation (Wan et al. 2015, Ciucci et al.)
# ---------------------------------------------------------------------------


def tau_from_freq(freq: np.ndarray) -> np.ndarray:
    """Kabal tau convention: tau = 1/(2 pi f_c), the physical RC time constant (tau = R*C).

    Peak frequency labels are f_c = 1/(2 pi tau). Same convention as the Lin-KK tau grid and as the
    kernels below (omega * tau with omega = 2 pi f). Using tau = 1/f instead shifts the grid by 2 pi
    and leaves the top decade of the spectrum unrepresentable.
    """
    return 1.0 / (2.0 * math.pi * freq)


def g_i_gaussian(freq_n: float, tau_m: float, epsilon: float) -> float:
    alpha = 2.0 * math.pi * freq_n * tau_m
    integrand = lambda x: (1.0 / (1.0 + (alpha**2) * math.exp(2.0 * x))) * math.exp(-((epsilon * x) ** 2))
    val, _ = integrate.quad(integrand, -20, 20, epsabs=1e-8, epsrel=1e-8)
    return val


def g_ii_gaussian(freq_n: float, tau_m: float, epsilon: float) -> float:
    alpha = 2.0 * math.pi * freq_n * tau_m
    integrand = lambda x: (alpha / (math.exp(-x) + (alpha**2) * math.exp(x))) * math.exp(-((epsilon * x) ** 2))
    val, _ = integrate.quad(integrand, -20, 20, epsabs=1e-8, epsrel=1e-8)
    return val


def inner_prod_rbf_2_gaussian(freq_n: float, freq_m: float, epsilon: float) -> float:
    a = epsilon * math.log(freq_n / freq_m)
    return float(epsilon**3 * (3.0 - 6.0 * a**2 + a**4) * math.exp(-(a**2 / 2.0)) * math.sqrt(math.pi / 2.0))


def assemble_drt_matrices(freq_vec: np.ndarray, tau_vec: np.ndarray, fwhm_coeff: float = 0.5):
    """Assemble DRT discretization matrices.

    fwhm_coeff = 0.5 sets FWHM = 2 * delta for smooth RBF overlap without ripples.
    """
    fwhm = 2.0 * math.sqrt(math.log(2.0))
    delta = float(np.mean(np.diff(np.log(1.0 / freq_vec))))
    epsilon = fwhm / (2.0 * delta) if fwhm_coeff == 0.5 else (fwhm_coeff * fwhm / delta)

    r_re = np.array([g_i_gaussian(freq_vec[0], tau, epsilon) for tau in tau_vec])
    c_re = np.array([g_i_gaussian(f, tau_vec[0], epsilon) for f in freq_vec])
    a_re = toeplitz(c_re, r_re)

    r_im = np.array([g_ii_gaussian(freq_vec[0], tau, epsilon) for tau in tau_vec])
    c_im = np.array([g_ii_gaussian(f, tau_vec[0], epsilon) for f in freq_vec])
    a_im = toeplitz(c_im, r_im)

    r_m2 = np.array([inner_prod_rbf_2_gaussian(freq_vec[0], f, epsilon) for f in freq_vec])
    c_m2 = np.array([inner_prod_rbf_2_gaussian(f, freq_vec[0], epsilon) for f in freq_vec])
    m_2 = toeplitz(c_m2, r_m2)

    return a_re, a_im, m_2, epsilon


def solve_drt_augmented(
    a_re: np.ndarray,
    a_im: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    freq: np.ndarray,
    m_mat: np.ndarray,
    lam: float = 1e-3,
    include_r_inf: bool = True,
    include_ind: bool = True,
    include_cap: bool = True,
) -> tuple[np.ndarray, float, float, float]:
    """Solve DRT with R_inf, series L0, and series C0 via bounded lsq_linear."""
    n_pts, n_tau = a_re.shape
    w = 2.0 * math.pi * freq

    w_m, v_m = np.linalg.eigh(m_mat)
    w_pos = np.clip(w_m, 1e-12, None)
    l_reg = v_m @ np.diag(np.sqrt(w_pos)) @ v_m.T

    cols_re = [a_re]
    cols_im = [a_im]
    n_extra = 0
    if include_r_inf:
        cols_re.append(np.ones((n_pts, 1)))
        cols_im.append(np.zeros((n_pts, 1)))
        n_extra += 1
    if include_ind:
        cols_re.append(np.zeros((n_pts, 1)))
        cols_im.append(-w.reshape(-1, 1))
        n_extra += 1
    if include_cap:
        cols_re.append(np.zeros((n_pts, 1)))
        cols_im.append((1.0 / w).reshape(-1, 1))
        n_extra += 1

    a_fit = np.block([[np.column_stack(cols_re)], [np.column_stack(cols_im)]])
    b_fit = np.hstack([z_re, -z_im])

    a_reg = np.block([[math.sqrt(lam) * l_reg, np.zeros((n_tau, n_extra))]])
    b_reg = np.zeros(n_tau)

    a_aug = np.vstack([a_fit, a_reg])
    b_aug = np.hstack([b_fit, b_reg])

    lb = np.zeros(n_tau + n_extra)
    ub = np.full(n_tau + n_extra, np.inf)

    res = optimize.lsq_linear(a_aug, b_aug, bounds=(lb, ub))
    sol = res.x
    x_gamma = sol[:n_tau]
    idx = n_tau
    r_inf = float(sol[idx]) if include_r_inf else 0.0
    if include_r_inf:
        idx += 1
    l0 = float(sol[idx]) if include_ind else 0.0
    if include_ind:
        idx += 1
    c_inv = float(sol[idx]) if include_cap else 0.0
    c0 = 1.0 / c_inv if c_inv > 1e-12 else float("inf")

    return x_gamma, r_inf, l0, c0


def find_optimal_lambda_nnls(
    a_re: np.ndarray,
    a_im: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    freq: np.ndarray,
    m_mat: np.ndarray,
    n_lambdas: int = 13,
    include_cap: bool = True,
) -> tuple[float, np.ndarray, float, float, float]:
    """Find optimal regularization parameter lambda using non-negative GCV.

    include_cap: series capacitance C0 on/off (the same Auto/On/Off decision as Lin-KK).
    """
    n_pts, n_tau = a_re.shape
    w = 2.0 * math.pi * freq
    n_extra = 3 if include_cap else 2

    w_m, v_m = np.linalg.eigh(m_mat)
    w_pos = np.clip(w_m, 1e-12, None)
    l_reg = v_m @ np.diag(np.sqrt(w_pos)) @ v_m.T

    cols_re = [a_re, np.ones((n_pts, 1)), np.zeros((n_pts, 1))]
    cols_im = [a_im, np.zeros((n_pts, 1)), -w.reshape(-1, 1)]
    if include_cap:
        cols_re.append(np.zeros((n_pts, 1)))
        cols_im.append((1.0 / w).reshape(-1, 1))
    a_fit = np.block([[np.column_stack(cols_re)], [np.column_stack(cols_im)]])
    b_fit = np.hstack([z_re, -z_im])
    n = len(b_fit)

    lams = np.logspace(-6, 0, n_lambdas)
    best_gcv = float("inf")
    best_lam = 1e-3
    best_sol = None

    for lam in lams:
        a_reg = np.block([[math.sqrt(lam) * l_reg, np.zeros((n_tau, n_extra))]])
        b_reg = np.zeros(n_tau)
        res = optimize.lsq_linear(
            np.vstack([a_fit, a_reg]),
            np.hstack([b_fit, b_reg]),
            bounds=(np.zeros(n_tau + n_extra), np.full(n_tau + n_extra, np.inf)),
        )
        sol = res.x
        fit_res = b_fit - a_fit @ sol
        res_sq = float(np.sum(fit_res**2))
        k = int(np.sum(sol[:n_tau] > 1e-4)) + n_extra
        denom = (1.0 - k / n) ** 2
        gcv_val = (res_sq / n) / denom if (1.0 - k / n) > 0.05 else 1e12
        if gcv_val < best_gcv:
            best_gcv = gcv_val
            best_lam = float(lam)
            best_sol = sol

    x_gamma = best_sol[:n_tau]
    r_inf = float(best_sol[n_tau])
    l0 = float(best_sol[n_tau + 1])
    c_inv = float(best_sol[n_tau + 2]) if include_cap else 0.0
    c0 = 1.0 / c_inv if c_inv > 1e-12 else float("inf")
    return best_lam, x_gamma, r_inf, l0, c0


def evaluate_gamma_dense(
    x_vec: np.ndarray,
    tau_nodes: np.ndarray,
    tau_eval: np.ndarray,
    epsilon: float,
) -> np.ndarray:
    gamma = np.zeros_like(tau_eval, dtype=float)
    for m, tau_m in enumerate(tau_nodes):
        gamma += x_vec[m] * np.exp(-((epsilon * np.log(tau_eval / tau_m)) ** 2))
    return gamma


# ---------------------------------------------------------------------------
# Synthetic Validation Suite
# ---------------------------------------------------------------------------


def generate_synthetic_circuit(circuit_type: str, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    w = 2.0 * math.pi * f
    if circuit_type == "2-RC":
        r0 = 10.0
        l0 = 1e-6
        r1, tau1 = 50.0, 0.01
        r2, tau2 = 100.0, 0.0001
        z = r0 + 1j * w * l0 + r1 / (1.0 + 1j * w * tau1) + r2 / (1.0 + 1j * w * tau2)
    elif circuit_type == "3-RC":
        r0 = 5.0
        l0 = 2e-7
        r1, tau1 = 20.0, 0.1
        r2, tau2 = 50.0, 0.005
        r3, tau3 = 80.0, 0.0002
        z = r0 + 1j * w * l0 + r1 / (1.0 + 1j * w * tau1) + r2 / (1.0 + 1j * w * tau2) + r3 / (1.0 + 1j * w * tau3)
    elif circuit_type == "capacitive_tail":
        r0 = 10.0
        l0 = 1e-7
        r1, tau1 = 50.0, 0.01
        c0 = 1e-3
        z = r0 + 1j * w * l0 + r1 / (1.0 + 1j * w * tau1) + 1.0 / (1j * w * c0)
    elif circuit_type == "RC_plus_L":
        r_inf = 15.0
        l0 = 5e-7
        r1, tau1 = 50.0, 0.01
        z = r_inf + 1j * w * l0 + r1 / (1.0 + 1j * w * tau1)
    else:
        raise ValueError(f"Unknown circuit: {circuit_type}")
    return z.real, z.imag


def run_synthetic_validations() -> bool:
    """Run pure numerical validations against synthetic test circuits."""
    print("Running Synthetic Validations...")

    # 1. Clean 2-RC and 3-RC
    f = np.logspace(-2, 5, 71)
    z_re_2rc, z_im_2rc = generate_synthetic_circuit("2-RC", f)
    res_2rc = run_lin_kk(f, z_re_2rc, z_im_2rc, m_fixed=36)
    assert res_2rc["max_res_pct"] < 0.1, f"2-RC max res too high: {res_2rc['max_res_pct']}"
    assert res_2rc["mu"] > 0.85, f"2-RC mu too low: {res_2rc['mu']}"

    z_re_3rc, z_im_3rc = generate_synthetic_circuit("3-RC", f)
    res_3rc = run_lin_kk(f, z_re_3rc, z_im_3rc, m_fixed=21)
    assert res_3rc["max_res_pct"] < 0.1, f"3-RC max res too high: {res_3rc['max_res_pct']}"
    assert res_3rc["mu"] > 0.85, f"3-RC mu too low: {res_3rc['mu']}"

    # 2. 0.5% Gaussian noise
    z_mag = np.hypot(z_re_3rc, z_im_3rc)
    np.random.seed(42)
    sigma = 0.005 / math.sqrt(2.0)
    noise_re = np.random.normal(0, sigma, len(f)) * z_mag
    noise_im = np.random.normal(0, sigma, len(f)) * z_mag
    res_noisy = run_lin_kk(f, z_re_3rc + noise_re, z_im_3rc + noise_im, m_fixed=21)
    assert 0.2 < res_noisy["mean_res_pct"] < 0.8, f"Unexpected noise response: {res_noisy['mean_res_pct']}"

    # 3. Non-KK low-frequency drift
    z_drift = z_re_3rc.copy()
    low_f_mask = f < 0.1
    z_drift[low_f_mask] += 40.0 * (1.0 - f[low_f_mask] / 0.1)
    res_drift = run_lin_kk(f, z_drift, z_im_3rc, m_fixed=25, fit_type="imag")
    err_mag = res_drift["res_mag_pct"]
    assert float(np.max(err_mag[low_f_mask])) > 15.0
    assert float(np.max(err_mag[~low_f_mask])) < 1.0

    # 4. Stopping logic: largest M <= 40 with mu >= c. Stopping at the first mu < c gave M = 12 and
    #    ~2.8 % mean residual on this clean circuit, so assert on residuals, not on a fixed M.
    res_stop = run_lin_kk(f, z_re_3rc, z_im_3rc, c=0.85, max_m=40)
    assert res_stop["mu"] >= 0.85
    assert res_stop["M"] > 12
    assert res_stop["mean_res_pct"] < 0.01, f"3-RC auto-M mean res too high: {res_stop['mean_res_pct']}"
    assert not res_stop["cap_used"]

    # 4b. Auto-M under 0.5 % noise: residuals at the noise level (expected mean ~0.44 %).
    #     mu(M) is not monotone, so ~1 seed in 10 stops early; require >= 8 of 10 seeds.
    n_ok = 0
    for seed in range(10):
        rng = np.random.default_rng(seed)
        nz_re = z_re_3rc + rng.normal(0, sigma, len(f)) * z_mag
        nz_im = z_im_3rc + rng.normal(0, sigma, len(f)) * z_mag
        r_n = run_lin_kk(f, nz_re, nz_im, c=0.85, max_m=40, add_cap=False)
        n_ok += int(r_n["mean_res_pct"] < 0.6)
    assert n_ok >= 8, f"auto-M noise-level residuals on only {n_ok}/10 seeds"

    # 4c. Auto-M still flags LF drift (imag fit): residuals grow only below 0.1 Hz.
    res_drift_auto = run_lin_kk(f, z_drift, z_im_3rc, c=0.85, max_m=40, fit_type="imag", add_cap=False)
    err_auto = res_drift_auto["res_mag_pct"]
    assert float(np.max(err_auto[low_f_mask])) > 15.0
    assert float(np.max(err_auto[~low_f_mask])) < 1.0

    # 5. Capacitive tail
    z_re_tail, z_im_tail = generate_synthetic_circuit("capacitive_tail", f)
    res_tail_no = run_lin_kk(f, z_re_tail, z_im_tail, m_fixed=20, add_cap=False)
    res_tail_cap = run_lin_kk(f, z_re_tail, z_im_tail, m_fixed=20, add_cap=True)
    assert res_tail_no["max_res_pct"] > 50.0
    assert res_tail_cap["mean_res_pct"] < 0.5

    # 5b. Series C0 "Auto": On for the capacitive tail, Off for spectra that reach the real axis.
    assert run_lin_kk(f, z_re_tail, z_im_tail, add_cap="auto")["cap_used"]
    for name in ("2-RC", "3-RC", "RC_plus_L"):
        z_re_c, z_im_c = generate_synthetic_circuit(name, f)
        assert not run_lin_kk(f, z_re_c, z_im_c, add_cap="auto")["cap_used"], name

    # 6. DRT with RC + L (no spurious peak)
    f_drt_test = np.logspace(-2, 6, 81)
    z_re_l, z_im_l = generate_synthetic_circuit("RC_plus_L", f_drt_test)
    sort_d = np.argsort(f_drt_test)[::-1]
    f_d = f_drt_test[sort_d]
    tau_nodes = tau_from_freq(f_d)
    a_re, a_im, m_2, eps = assemble_drt_matrices(f_d, tau_nodes, fwhm_coeff=0.5)
    x_gamma, r_inf, l0, _ = solve_drt_augmented(a_re, a_im, z_re_l[sort_d], z_im_l[sort_d], f_d, m_2, lam=1e-3)
    assert abs(r_inf - 15.0) < 0.5
    assert abs(l0 - 5e-7) < 5e-8
    tau_eval = np.logspace(np.log10(np.min(tau_nodes)), np.log10(np.max(tau_nodes)), 300)
    gamma = evaluate_gamma_dense(x_gamma, tau_nodes, tau_eval, eps)
    peaks, _ = signal.find_peaks(gamma, height=0.05 * np.max(gamma), prominence=0.05 * np.max(gamma))
    assert len(peaks) == 1
    assert 0.008 < tau_eval[peaks[0]] < 0.012

    print("  All synthetic validations PASSED.")
    return True


# ---------------------------------------------------------------------------
# Benchmark Runner
# ---------------------------------------------------------------------------


def run_benchmark(data_dir: Path = LOCAL_MPR_DIR) -> None:
    """Run benchmark over all PEIS spectra in local_mpr and print narrow summary table."""
    if not data_dir.exists():
        print(f"Notice: local_mpr directory not found at {data_dir}. Skipping real-file benchmark.")
        return

    peis_files = sorted(data_dir.rglob("*PEIS*.mpr"))
    if not peis_files:
        print(f"Notice: No PEIS files found in {data_dir}. Skipping.")
        return

    print("\n" + "=" * 125)
    print("PHASE 9B BENCHMARK: LOCAL_MPR PEIS SPECTRA (FACTS ONLY, GEMINI.MD RULE 20)")
    print("=" * 125)
    header = f"{'Dataset':<6} | {'File / Step':<15} | {'#':<2} | {'E_dc (V)':<8} | {'M':<2} | {'mu':<5} | {'C0 (r=phase ratio, g=gain)':<26} | {'Max%':<5} | {'Mean%':<5} | {'>1%':<7} | {'Lam_opt':<7} | {'DRT Peaks (tau)':<25} | {'t_kk':<5} | {'t_drt':<5}"
    print(header)
    print("-" * 125)

    for f in peis_files:
        _, meta, _ = parse_biologic_mpr(f)
        if not meta.eis_spectra:
            continue

        dataset_tag = "ZQ6" if "ZQ6" in f.name else ("T02" if "T02" in f.name else "XCL08")
        step_tag = f.stem.split("__")[-1] if "__" in f.stem else f.stem[-12:]

        for s_idx, (spec, pts_df) in enumerate(meta.eis_spectra):
            f_arr = pts_df["freq_Hz"].to_numpy(dtype=float)
            z_re_arr = pts_df["z_re_Ohm"].to_numpy(dtype=float)
            minus_z_im_arr = pts_df["minus_z_im_Ohm"].to_numpy(dtype=float)
            z_im_arr = -minus_z_im_arr
            n_pts = len(f_arr)
            e_dc = spec.e_dc_V if spec.e_dc_V is not None else 0.0

            # 1. Lin-KK
            t0_kk = time.perf_counter()
            kk_res = run_lin_kk(f_arr, z_re_arr, z_im_arr, c=0.85, max_m=40, add_cap="auto", add_ind=True)
            t_kk_ms = (time.perf_counter() - t0_kk) * 1000.0

            # 2. DRT
            sort_d = np.argsort(f_arr)[::-1]
            f_drt = f_arr[sort_d]
            z_re_drt = z_re_arr[sort_d]
            z_im_drt = z_im_arr[sort_d]
            tau_nodes = tau_from_freq(f_drt)

            t0_drt = time.perf_counter()
            a_re, a_im, m_2, epsilon = assemble_drt_matrices(f_drt, tau_nodes, fwhm_coeff=0.5)
            best_lam, x_sol, _r_inf, _l0, _c0 = find_optimal_lambda_nnls(
                a_re, a_im, z_re_drt, z_im_drt, f_drt, m_2, n_lambdas=13, include_cap=kk_res["cap_used"]
            )
            tau_eval = np.logspace(np.log10(np.min(tau_nodes)), np.log10(np.max(tau_nodes)), 300)
            gamma_dense = evaluate_gamma_dense(x_sol, tau_nodes, tau_eval, epsilon)
            peaks, _ = signal.find_peaks(
                gamma_dense,
                height=0.01 * np.max(gamma_dense),
                prominence=0.01 * np.max(gamma_dense),
            )
            # Default: no hardcoded tau cutoff (preserves high-frequency bulk processes)
            tau_peaks = tau_eval[peaks]
            t_drt_ms = (time.perf_counter() - t0_drt) * 1000.0

            cap_str = "On" if kk_res["cap_used"] else "Off"
            cap_nfo = kk_res["cap_info"]
            gain_str = f"{cap_nfo['fit_gain']:.2f}" if "fit_gain" in cap_nfo else "-"
            cap_str = f"{cap_str} r={cap_nfo['phase_ratio']:.2f} g={gain_str}"
            f_max_hz = float(np.max(f_arr))
            peaks_str = ", ".join(
                f"{t:.1e}s/{1.0 / (2.0 * math.pi * t):.1e}Hz"
                + ("*" if 1.0 / (2.0 * math.pi * t) > f_max_hz / 10**0.5 else "")
                for t in tau_peaks[:3]
            )
            pts_str = f"{kk_res['points_above_1pct']}/{n_pts}"

            row = f"{dataset_tag:<6} | {step_tag:<15} | {s_idx:<2} | {e_dc:<8.2f} | {kk_res['M']:<2} | {kk_res['mu']:<5.3f} | {cap_str:<26} | {kk_res['max_res_pct']:<5.2f} | {kk_res['mean_res_pct']:<5.2f} | {pts_str:<7} | {best_lam:<7.1e} | {peaks_str:<25} | {t_kk_ms:<5.1f} | {t_drt_ms:<5.1f}"
            print(row)

    print("-" * 125)


def main() -> None:
    parser = argparse.ArgumentParser(description="Kabal EIS Lin-KK and DRT Benchmark Tool")
    parser.add_argument("--synthetic", action="store_true", help="Run only synthetic validation suite")
    parser.add_argument("--data-dir", type=Path, default=LOCAL_MPR_DIR, help="Path to local_mpr folder")
    args = parser.parse_args()

    run_synthetic_validations()
    if not args.synthetic:
        run_benchmark(args.data_dir)


if __name__ == "__main__":
    main()
