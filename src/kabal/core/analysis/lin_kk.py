"""Native Lin-KK (linear Kramers-Kronig) validity test for impedance spectra.

Reference
---------
Boukamp, B. A. (1995), "A Linear Kronig-Kramers Transform Test for Immittance Data Validation",
J. Electrochem. Soc. 142(6), 1885-1894; and Schoenleber, M., Klotz, D., Ivers-Tiffee, E. (2014),
"A Method for Improving the Robustness of linear Kramers-Kronig Validity Tests",
Electrochim. Acta 131, 20-27. (Both cited from memory; implemented from their description and
from ``docs/phase_9b_design.md``. No third-party implementation was copied or translated.)

Model and derivation
--------------------
Any causal, linear, time-invariant impedance can be represented by a series of ``M`` Voigt
elements (parallel R_k || C_k, time constant tau_k = R_k C_k) plus an ohmic resistance R_0::

    Z_fit(w) = R_0 + sum_k R_k / (1 + j w tau_k) [+ 1/(j w C_0)] [+ j w L_0]

with ``w = 2 pi f``. Each Voigt term is itself Kramers-Kronig compliant, so a good fit of the
measured spectrum with ``tau_k`` fixed (log-spaced between ``1/(2 pi f_max)`` and
``1/(2 pi f_min)``, see ``docs/phase_9b_design.md`` section 1.1) proves the data are KK-consistent.
With ``tau_k`` fixed, the unknowns ``[R_0, R_1..R_M, (1/C_0), L_0]`` enter linearly. Dividing every
equation by ``|Z(w)|`` (Boukamp's proportional weighting) gives the real/imaginary design matrices::

    A_re[:, 0] = 1/|Z|        A_re[:, k] = 1 / (|Z| (1 + w^2 tau_k^2))
    A_im[:, 0] = 0            A_im[:, k] = -w tau_k / (|Z| (1 + w^2 tau_k^2))
    A_im[:, C] = -1/(w |Z|)   A_im[:, L] = w / |Z|

and the complex fit solves the normal equations
``(A_re^T A_re + A_im^T A_im) theta = A_re^T (Z'/|Z|) + A_im^T (Z''/|Z|)``.

Fit types
---------
``complex`` (default), ``imag`` (fit the imaginary part only and predict the real part: a stricter
KK test) and ``real`` (the converse).

Number of Voigt elements
------------------------
Schoenleber's metric ``mu = 1 - sum|R_k<0| / sum|R_k>=0|`` measures over-fitting (negative
resistances). The M rule (project decision, design doc 2.2) is the *largest* ``M <= 40`` with
``mu >= c`` (default ``c = 0.85``): stopping at the first ``mu < c`` under-fits clean data, and
``mu`` is not monotone in ``M``.

Series capacitance C_0 (Auto / On / Off)
----------------------------------------
Open-circuit spectra end in a capacitive tail that the Voigt series alone cannot follow. In Auto
mode C_0 is switched on only if (design doc 2.4) (1) -Z'' rises as f decreases over the lowest
``CAP_TAIL_POINTS`` points, (2) ``-Z''/Z'`` at ``f_min`` is at least ``CAP_MIN_PHASE_RATIO``,
(3) the C_0 term is at least ``CAP_MIN_TERM`` of ``|Z''|`` at ``f_min`` and (4) adding C_0 reduces
the mean residual by at least ``CAP_MIN_GAIN``. The thresholds were calibrated on 22 spectra of one
cell family only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

#: Series C0 "Auto" thresholds (see module docstring).
CAP_TAIL_POINTS = 6
CAP_MIN_PHASE_RATIO = 0.3
CAP_MIN_TERM = 0.10
CAP_MIN_GAIN = 0.30

DEFAULT_C = 0.85
DEFAULT_MAX_M = 40
MIN_M = 5

C0_MODES = ("auto", "on", "off")
FIT_TYPES = ("complex", "imag", "real")


@dataclass
class KKResult:
    """Outcome of a Lin-KK test. Arrays are in the order of the input points."""

    m: int
    mu: float
    c: float
    fit_type: str
    c0_mode: str
    c0_used: bool
    c0_info: dict[str, Any]
    r0: float
    l0: float
    c_inv: float
    res_re_pct: np.ndarray
    res_im_pct: np.ndarray
    res_mag_pct: np.ndarray
    n_points: int
    engine: str = ""
    engine_version: str = ""
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def mean_res_pct(self) -> float:
        """Mean magnitude residual in percent."""
        return float(np.mean(self.res_mag_pct))

    @property
    def max_res_pct(self) -> float:
        """Maximum magnitude residual in percent."""
        return float(np.max(self.res_mag_pct))

    def pass_mask(self, threshold_pct: float) -> np.ndarray:
        """True where both |Re| and |Im| residuals are within the threshold (percent)."""
        return (np.abs(self.res_re_pct) <= threshold_pct) & (np.abs(self.res_im_pct) <= threshold_pct)

    def flag_mask(self, threshold_pct: float) -> np.ndarray:
        """True where the larger of |Re| and |Im| residual exceeds the threshold (percent): ``~pass_mask``."""
        return ~self.pass_mask(threshold_pct)

    def count_above(self, threshold_pct: float) -> int:
        """Number of points whose magnitude residual exceeds the threshold."""
        return int(np.sum(self.res_mag_pct > threshold_pct))


#: "Exclude KK-flagged points" modes (2026-12-02): ``ends`` removes only the flagged points that form a contiguous run from
#: the high- or the low-frequency end; ``any`` removes every flagged point.
EXCLUDE_MODES = ("ends", "any")


def exclusion_mask(flags: np.ndarray, freq: np.ndarray, mode: str = "ends") -> np.ndarray:
    """Points to exclude (True) from the KK ``flags`` (True = above the threshold), in the order of ``freq``.

    ``mode="any"``: every flagged point. ``mode="ends"``: walking from the highest frequency down and from the lowest
    frequency up, the flagged points met before the first unflagged one; an interior flagged point (one with an
    unflagged point on each side in frequency) is never excluded. The frequency order is used, not the file order.
    """
    flags = np.asarray(flags, dtype=bool)
    if mode == "any":
        return flags.copy()
    if mode != "ends":
        raise ValueError(f"Unknown exclusion mode {mode!r} (expected one of {EXCLUDE_MODES})")
    out = np.zeros(len(flags), dtype=bool)
    if len(flags) == 0:
        return out
    order = np.argsort(np.asarray(freq, dtype=float), kind="stable")
    for idx in (order, order[::-1]):  # from the low-frequency end, then from the high-frequency end
        for i in idx:
            if not flags[i]:
                break
            out[i] = True
    return out


def series_cap_shape(f_asc: np.ndarray, z_re: np.ndarray, z_im: np.ndarray) -> dict[str, Any]:
    """Shape features of the low-frequency end (arrays sorted by ascending frequency).

    tail_rising: -Z'' rises as f decreases over the lowest CAP_TAIL_POINTS points.
    phase_ratio: -Z''/Z' at f_min (small when the spectrum reaches the real axis).
    """
    k = min(CAP_TAIL_POINTS, len(f_asc))
    slope = float(np.polyfit(np.log(f_asc[:k]), -z_im[:k], 1)[0]) if k >= 2 else 0.0
    ratio = float(-z_im[0] / z_re[0]) if z_re[0] > 0 else float("inf")
    return {"tail_rising": slope < 0.0, "phase_ratio": ratio}


def _tau_grid(f_asc: np.ndarray, m_rc: int) -> np.ndarray:
    """Log-spaced Voigt time constants, tau = 1/(2 pi f_c), spanning the measured range."""
    t_max = 1.0 / (2.0 * math.pi * float(np.min(f_asc)))
    t_min = 1.0 / (2.0 * math.pi * float(np.max(f_asc)))
    if m_rc <= 1:
        return np.array([t_min])
    log_min = math.log10(t_min)
    log_max = math.log10(t_max)
    return 10.0 ** (log_min + (np.arange(m_rc) / (m_rc - 1.0)) * (log_max - log_min))


def _fit_model(
    f_asc: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    m_rc: int,
    cap_flag: bool,
    add_ind: bool,
    fit_type: str,
) -> tuple[np.ndarray, np.ndarray, float, np.ndarray]:
    """Fit the Voigt-series model with ``m_rc`` elements. Returns (elements, tau, mu, z_fit).

    ``elements`` is ``[R_0, R_1..R_M, (1/C_0 if cap_flag), (L_0 if add_ind)]``.
    """
    z_complex = z_re + 1j * z_im
    z_abs = np.abs(z_complex)
    w = 2.0 * math.pi * f_asc
    n_pts = len(f_asc)
    ts = _tau_grid(f_asc, m_rc)

    cols_re = [1.0 / z_abs]
    for tau in ts:
        cols_re.append(1.0 / (z_abs * (1.0 + (w * tau) ** 2)))
    if cap_flag:
        cols_re.append(np.zeros(n_pts))
    if add_ind:
        cols_re.append(np.zeros(n_pts))
    a_re = np.column_stack(cols_re)

    cols_im = [np.zeros(n_pts)]
    for tau in ts:
        cols_im.append(-(w * tau) / (z_abs * (1.0 + (w * tau) ** 2)))
    if cap_flag:
        cols_im.append(-1.0 / (w * z_abs))
    if add_ind:
        cols_im.append(w / z_abs)
    a_im = np.column_stack(cols_im)

    if fit_type == "complex":
        lhs = a_re.T @ a_re + a_im.T @ a_im
        rhs = a_re.T @ (z_re / z_abs) + a_im.T @ (z_im / z_abs)
        elements = np.linalg.solve(lhs, rhs)
    elif fit_type == "imag":
        a_im_sub = a_im[:, 1:]
        elem_im = np.linalg.pinv(a_im_sub) @ (z_im / z_abs)
        rc_resistors = elem_im[:m_rc]
        idx_extra = m_rc
        c_inv = elem_im[idx_extra] if cap_flag else 0.0
        if cap_flag:
            idx_extra += 1
        l0 = elem_im[idx_extra] if add_ind else 0.0
        z_rc = sum(r / (1.0 + 1j * w * tk) for r, tk in zip(rc_resistors, ts, strict=False))
        ws = 1.0 / (z_re**2 + z_im**2)
        r0 = float(np.sum(ws * (z_re - z_rc.real)) / np.sum(ws))
        elements = np.hstack([[r0], rc_resistors, ([c_inv] if cap_flag else []), ([l0] if add_ind else [])])
    else:  # "real"
        a_re_sub = a_re[:, : m_rc + 1]
        elem_re = np.linalg.pinv(a_re_sub) @ (z_re / z_abs)
        r0 = elem_re[0]
        rc_resistors = elem_re[1:]
        z_rc = r0 + sum(r / (1.0 + 1j * w * tk) for r, tk in zip(rc_resistors, ts, strict=False))
        cols_extra = []
        if cap_flag:
            cols_extra.append(-1.0 / (w * z_abs))
        if add_ind:
            cols_extra.append(w / z_abs)
        if cols_extra:
            a_extra = np.column_stack(cols_extra)
            elem_extra = np.linalg.pinv(a_extra) @ ((z_im - z_rc.imag) / z_abs)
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
        z_fit = z_fit - 1j * (elements[idx_e] / w)
        idx_e += 1
    if add_ind:
        z_fit = z_fit + 1j * (w * elements[idx_e])
    return elements, ts, float(mu), z_fit


def _find_best_m(
    f_asc: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    cap_flag: bool,
    add_ind: bool,
    fit_type: str,
    c: float | None,
    max_m: int,
    m_fixed: int | None,
) -> tuple[int, np.ndarray, np.ndarray, float, np.ndarray]:
    """Select M: the largest M <= max_m with mu >= c (M = 5 if none qualifies)."""
    if m_fixed is not None:
        el, ts, mu, zf = _fit_model(f_asc, z_re, z_im, m_fixed, cap_flag, add_ind, fit_type)
        return m_fixed, el, ts, mu, zf
    if c is None:
        el, ts, mu, zf = _fit_model(f_asc, z_re, z_im, max_m, cap_flag, add_ind, fit_type)
        return max_m, el, ts, mu, zf
    best = None
    for m_try in range(MIN_M, max_m + 1):
        el, ts, mu, zf = _fit_model(f_asc, z_re, z_im, m_try, cap_flag, add_ind, fit_type)
        if mu >= c:
            best = (m_try, el, ts, mu, zf)
    if best is None:
        el, ts, mu, zf = _fit_model(f_asc, z_re, z_im, MIN_M, cap_flag, add_ind, fit_type)
        best = (MIN_M, el, ts, mu, zf)
    return best


def run_lin_kk(
    f: np.ndarray,
    z_re: np.ndarray,
    z_im: np.ndarray,
    *,
    c: float | None = DEFAULT_C,
    max_m: int = DEFAULT_MAX_M,
    m_fixed: int | None = None,
    fit_type: str = "complex",
    c0_mode: str = "auto",
    add_ind: bool = True,
) -> KKResult:
    """Run the Lin-KK test.

    Args:
        f: frequency in Hz (any order).
        z_re: real part of the impedance in Ohm.
        z_im: imaginary part in Ohm (negative for a capacitive system).
        c: mu threshold for the choice of M (None: always use ``max_m``).
        max_m: largest number of Voigt elements tried.
        m_fixed: force a number of Voigt elements (skips the M search).
        fit_type: ``"complex"``, ``"imag"`` or ``"real"``.
        c0_mode: ``"auto"``, ``"on"`` or ``"off"`` for the series capacitance.
        add_ind: include the series inductance L_0.
    """
    if fit_type not in FIT_TYPES:
        raise ValueError(f"Unknown fit_type {fit_type!r}; expected one of {FIT_TYPES}.")
    if c0_mode not in C0_MODES:
        raise ValueError(f"Unknown c0_mode {c0_mode!r}; expected one of {C0_MODES}.")
    f = np.asarray(f, dtype=float)
    z_re = np.asarray(z_re, dtype=float)
    z_im = np.asarray(z_im, dtype=float)
    if len(f) < MIN_M + 2:
        raise ValueError(f"Lin-KK needs at least {MIN_M + 2} points; got {len(f)}.")

    sort_idx = np.argsort(f)
    f_s, re_s, im_s = f[sort_idx], z_re[sort_idx], z_im[sort_idx]
    z_complex = re_s + 1j * im_s
    z_abs = np.abs(z_complex)
    w = 2.0 * math.pi * f_s

    def search(cap_flag: bool) -> tuple[int, np.ndarray, np.ndarray, float, np.ndarray]:
        return _find_best_m(f_s, re_s, im_s, cap_flag, add_ind, fit_type, c, max_m, m_fixed)

    info: dict[str, Any] = {"mode": c0_mode}
    if c0_mode == "auto":
        shape = series_cap_shape(f_s, re_s, im_s)
        info.update(shape)
        res_no = search(False)
        res_cap = None
        if shape["tail_rising"] and shape["phase_ratio"] >= CAP_MIN_PHASE_RATIO:
            res_cap = search(True)
            err_no = float(np.mean(np.abs(z_complex - res_no[4]) / z_abs))
            err_cap = float(np.mean(np.abs(z_complex - res_cap[4]) / z_abs))
            c_inv_val = float(res_cap[1][res_cap[0] + 1])
            info["fit_gain"] = 1.0 - err_cap / err_no
            info["c_inv"] = c_inv_val
            info["cap_term_rel"] = (c_inv_val / w[0]) / abs(im_s[0])
        cap_used = bool(
            res_cap is not None
            and info["c_inv"] > 0.0
            and info["cap_term_rel"] >= CAP_MIN_TERM
            and info["fit_gain"] >= CAP_MIN_GAIN
        )
        best = res_cap if cap_used else res_no
    else:
        cap_used = c0_mode == "on"
        best = search(cap_used)
    info["resolved"] = cap_used

    best_m, elements, _ts, best_mu, z_fit = best
    c_inv_fit = float(elements[best_m + 1]) if cap_used else 0.0
    l0_fit = float(elements[-1]) if add_ind else 0.0
    err = (z_complex - z_fit) / z_abs
    inv = np.argsort(sort_idx)
    return KKResult(
        m=int(best_m),
        mu=float(best_mu),
        c=float(c) if c is not None else float("nan"),
        fit_type=fit_type,
        c0_mode=c0_mode,
        c0_used=cap_used,
        c0_info=info,
        r0=float(elements[0]),
        l0=l0_fit,
        c_inv=c_inv_fit,
        res_re_pct=err.real[inv] * 100.0,
        res_im_pct=err.imag[inv] * 100.0,
        res_mag_pct=np.abs(err)[inv] * 100.0,
        n_points=len(f),
    )
