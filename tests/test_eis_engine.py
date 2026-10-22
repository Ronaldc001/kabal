"""Phase 9b.1 item 1: native Lin-KK / DRT engine (synthetic suite ported from tools/bench_eis.py)."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import numpy as np
import pytest

from kabal.core.analysis import drt as drt_mod
from kabal.core.analysis import engine, lin_kk
from kabal.core.analysis.drt import derive_peaks, fc_from_tau, tau_from_freq

REPO = Path(__file__).resolve().parent.parent
LOCAL_ZQ6_04 = sorted((REPO / "tests" / "data" / "local_mpr").glob("*/*ZQ6__04_PEIS_C13.mpr"))


def synthetic(circuit: str, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Synthetic circuits with known answers (same definitions as tools/bench_eis.py)."""
    w = 2.0 * math.pi * f
    if circuit == "2-RC":
        z = 10.0 + 1j * w * 1e-6 + 50.0 / (1 + 1j * w * 0.01) + 100.0 / (1 + 1j * w * 1e-4)
    elif circuit == "3-RC":
        z = (
            5.0
            + 1j * w * 2e-7
            + 20.0 / (1 + 1j * w * 0.1)
            + 50.0 / (1 + 1j * w * 0.005)
            + 80.0 / (1 + 1j * w * 2e-4)
        )
    elif circuit == "capacitive_tail":
        z = 10.0 + 1j * w * 1e-7 + 50.0 / (1 + 1j * w * 0.01) + 1.0 / (1j * w * 1e-3)
    elif circuit == "RC_plus_L":
        z = 15.0 + 1j * w * 5e-7 + 50.0 / (1 + 1j * w * 0.01)
    else:
        raise ValueError(circuit)
    return z.real, z.imag


F = np.logspace(-2, 5, 71)
SIGMA = 0.005 / math.sqrt(2.0)


def test_tau_convention() -> None:
    f = np.array([1.0, 100.0, 1e6])
    tau = tau_from_freq(f)
    assert tau[0] == pytest.approx(1.0 / (2 * math.pi))
    assert np.allclose(fc_from_tau(tau), f)


def test_clean_circuits_fixed_m() -> None:
    r2 = engine.run_kk(F, *synthetic("2-RC", F), m_fixed=36)
    r3 = engine.run_kk(F, *synthetic("3-RC", F), m_fixed=21)
    for r in (r2, r3):
        assert r.max_res_pct < 0.1
        assert r.mu > 0.85
    assert r2.engine == "native" and r2.engine_version


def test_m_rule_largest_m_with_mu_above_c() -> None:
    """Rule: largest M <= 40 with mu >= c (stopping at the first mu < c gave M=12, ~2.8 %)."""
    res = engine.run_kk(F, *synthetic("3-RC", F), c=0.85, c0_mode="off")
    assert res.mu >= 0.85
    assert res.m > 12
    assert res.mean_res_pct < 0.01
    res2 = engine.run_kk(F, *synthetic("2-RC", F), c=0.85, c0_mode="off")
    assert res2.mean_res_pct < 0.01 and res2.m > 7


@pytest.mark.parametrize("circuit", ["single-RC", "2-RC", "3-RC"])
def test_m_selection_scans_whole_range_independently(circuit: str) -> None:
    """The chosen M is the largest in 5..40 with mu >= c, from an independent scan of every M."""
    if circuit == "single-RC":
        f = np.logspace(0, 5, 51)
        w = 2 * math.pi * f
        z = 12.0 + 45.0 / (1.0 + 1j * w * 45.0 * 1e-5)
        z_re, z_im = z.real, z.imag
    else:
        f = F
        z_re, z_im = synthetic(circuit, F)
    order = np.argsort(f)
    scan = {
        m: lin_kk._fit_model(f[order], z_re[order], z_im[order], m, False, True, "complex")[2]
        for m in range(5, 41)
    }
    expected = max((m for m, mu in scan.items() if mu >= 0.85), default=5)
    assert engine.run_kk(f, z_re, z_im, c0_mode="off").m == expected


def test_noise_level_residuals_on_most_seeds() -> None:
    """0.5 % noise: mean residual at noise level (expected ~0.44 %) on >= 8 of 10 seeds."""
    z_re, z_im = synthetic("3-RC", F)
    mag = np.hypot(z_re, z_im)
    n_ok = 0
    for seed in range(10):
        rng = np.random.default_rng(seed)
        r = engine.run_kk(
            F,
            z_re + rng.normal(0, SIGMA, len(F)) * mag,
            z_im + rng.normal(0, SIGMA, len(F)) * mag,
            c0_mode="off",
        )
        n_ok += int(r.mean_res_pct < 0.6)
    assert n_ok >= 8


def test_noise_fixed_m_scales_with_noise() -> None:
    z_re, z_im = synthetic("3-RC", F)
    mag = np.hypot(z_re, z_im)
    np.random.seed(42)
    r = engine.run_kk(
        F,
        z_re + np.random.normal(0, SIGMA, len(F)) * mag,
        z_im + np.random.normal(0, SIGMA, len(F)) * mag,
        m_fixed=21,
    )
    assert 0.2 < r.mean_res_pct < 0.8


@pytest.mark.parametrize("auto_m", [False, True])
def test_lf_drift_localised_with_imag_fit(auto_m: bool) -> None:
    """A non-KK real-part drift below 0.1 Hz is flagged only there (imag fit)."""
    z_re, z_im = synthetic("3-RC", F)
    low = F < 0.1
    z_drift = z_re.copy()
    z_drift[low] += 40.0 * (1.0 - F[low] / 0.1)
    kw = {"c0_mode": "off", "fit_type": "imag"}
    r = engine.run_kk(F, z_drift, z_im, **kw) if auto_m else engine.run_kk(F, z_drift, z_im, m_fixed=25, **kw)
    assert float(np.max(r.res_mag_pct[low])) > 15.0
    assert float(np.max(r.res_mag_pct[~low])) < 1.0


def test_capacitive_tail_needs_series_c0() -> None:
    z_re, z_im = synthetic("capacitive_tail", F)
    off = engine.run_kk(F, z_re, z_im, m_fixed=20, c0_mode="off")
    on = engine.run_kk(F, z_re, z_im, m_fixed=20, c0_mode="on")
    assert off.max_res_pct > 50.0
    assert on.mean_res_pct < 0.5
    assert on.c_inv > 0 and on.c0_used


def test_c0_auto_decisions_synthetic() -> None:
    tail = engine.run_kk(F, *synthetic("capacitive_tail", F), c0_mode="auto")
    assert tail.c0_used and tail.c0_info["resolved"]
    assert tail.c0_info["phase_ratio"] >= 0.3 and tail.c0_info["tail_rising"]
    assert tail.c0_info["fit_gain"] >= 0.30
    for name in ("2-RC", "3-RC", "RC_plus_L"):
        r = engine.run_kk(F, *synthetic(name, F), c0_mode="auto")
        assert not r.c0_used, name
        assert "fit_gain" not in r.c0_info  # shape gates already say Off


def test_pass_mask_and_threshold() -> None:
    z_re, z_im = synthetic("3-RC", F)
    z_re = z_re.copy()
    z_re[10] *= 1.2  # one outlier
    r = engine.run_kk(F, z_re, z_im, c0_mode="off")
    strict = r.pass_mask(0.5)
    assert r.pass_mask(50.0).all()
    assert not strict[10] and strict.sum() < len(F)
    assert r.count_above(0.5) > 0


def test_drt_rc_plus_l_recovers_parameters() -> None:
    f = np.logspace(-2, 6, 81)
    z_re, z_im = synthetic("RC_plus_L", f)
    res = engine.run_drt(f, z_re, z_im, c0_used=False, c0_mode="off", lambda_mode="manual", lam=1e-3)
    assert abs(res.r_inf - 15.0) < 0.5
    assert abs(res.l0 - 5e-7) < 5e-8
    assert res.c0 is None and not res.c0_used
    peaks = derive_peaks(res.tau, res.gamma, res.f_min_hz, res.f_max_hz, rel_prominence=0.05)
    assert len(peaks) == 1
    assert 0.008 < peaks[0].tau_s < 0.012
    # R_peak = integral of gamma over ln tau = the RC resistance (50 Ohm)
    assert peaks[0].r_peak_Ohm == pytest.approx(50.0, rel=0.05)
    assert peaks[0].f_c_Hz == pytest.approx(1.0 / (2 * math.pi * peaks[0].tau_s))
    assert peaks[0].label == "P1" and not peaks[0].near_limit


def test_drt_capacitive_tail_with_c0() -> None:
    f = np.logspace(-2, 6, 81)
    z_re, z_im = synthetic("capacitive_tail", f)
    res = engine.run_drt(f, z_re, z_im, c0_mode="auto", lambda_mode="manual", lam=1e-3)
    assert res.c0_used and res.c0 == pytest.approx(1e-3, rel=0.1)
    assert res.c0_info.get("resolved") is True


def test_lambda_criteria_and_boundary() -> None:
    f = np.logspace(-2, 6, 61)
    z_re, z_im = synthetic("2-RC", f)
    rng = np.random.default_rng(3)
    mag = np.hypot(z_re, z_im)
    z_re = z_re + rng.normal(0, SIGMA, len(f)) * mag
    z_im = z_im + rng.normal(0, SIGMA, len(f)) * mag
    prob = drt_mod.build_problem(f, z_re, z_im, include_cap=False)
    seen = {}
    for crit in drt_mod.LAMBDA_CRITERIA:
        sel = drt_mod.select_lambda(prob, crit, n_lambdas=9)
        assert drt_mod.LAMBDA_MIN <= sel.lam <= drt_mod.LAMBDA_MAX
        assert len(sel.grid) == len(sel.values) == 9
        assert sel.found == (sel.lam not in (sel.grid[0], sel.grid[-1]))
        seen[crit] = sel.lam
    # modified GCV penalises dof more -> never a smaller lambda than GCV
    assert seen["mgcv"] >= seen["gcv"]
    assert seen["gcvtol"] >= seen["gcv"]


def test_gcv_tolerance_rule() -> None:
    gcv = np.array([5.0, 1.0, 1.01, 1.04, 1.06, 1.02, 2.0])
    # the run above the minimum stops at the first value outside +5 % (index 4), later dips do not count
    assert drt_mod.gcv_tolerance_index(gcv, 1, 0.05) == 3
    assert drt_mod.gcv_tolerance_index(gcv, 1, 0.0) == 1
    assert drt_mod.gcv_tolerance_index(gcv, 1, 0.10) == 5
    prob = _noisy_rc_problem()
    sel_min = drt_mod.select_lambda(prob, "gcv")
    sel_tol = drt_mod.select_lambda(prob, "gcvtol")
    np.testing.assert_allclose(sel_tol.values, sel_min.values)
    i_min = int(np.argmin(sel_min.values))
    i_tol = int(np.argmin(np.abs(sel_tol.grid - sel_tol.lam)))
    assert i_tol >= i_min
    assert sel_tol.values[i_tol] <= sel_min.values[i_min] * (1 + drt_mod.GCV_TOLERANCE) + 1e-15


def test_sensitivity_curves_and_near_limit_flag() -> None:
    f = np.logspace(-1, 6, 61)
    z_re, z_im = synthetic("RC_plus_L", f)
    res = engine.run_drt(f, z_re, z_im, c0_used=False, lambda_mode="manual", lam=1e-3, sensitivity=True)
    assert res.gamma_div10 is not None and res.gamma_x10 is not None
    assert res.gamma_div10.shape == res.gamma.shape == res.gamma_x10.shape
    # a peak right at f_max is flagged, one mid-band is not
    tau = np.logspace(-9, 1, 400)
    g = np.exp(-((np.log(tau / 1e-8)) ** 2) / 0.1) + np.exp(-((np.log(tau / 1e-2)) ** 2) / 0.1)
    peaks = derive_peaks(tau, g, f_min_hz=0.1, f_max_hz=1e7)
    assert [p.label for p in peaks] == ["P1", "P2"]
    assert peaks[0].near_limit and not peaks[1].near_limit


def test_param_hash_is_canonical() -> None:
    a = engine.param_hash({"b": 1, "a": [1.0, 2.0], "c": np.float64(0.5)})
    b = engine.param_hash({"c": 0.5, "a": [1.0, 2.0], "b": 1})
    assert a == b and len(a) == 64
    assert a != engine.param_hash({"c": 0.5, "a": [1.0, 2.0], "b": 2})


def test_unknown_options_raise() -> None:
    with pytest.raises(ValueError):
        engine.run_kk(F, *synthetic("2-RC", F), fit_type="bogus")
    with pytest.raises(ValueError):
        engine.run_kk(F, *synthetic("2-RC", F), c0_mode="maybe")
    with pytest.raises(ValueError):
        engine.get_backend("nope")


@pytest.mark.skipif(not LOCAL_ZQ6_04, reason="local ZQ6 04_PEIS sample not present")
def test_engine_matches_bench_on_jj6_04_spectrum_0(tmp_path: Path) -> None:
    """Engine == tools/bench_eis.py on the identical arrays (from get_eis_points)."""
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.service import ImportService

    spec = importlib.util.spec_from_file_location("bench_eis", REPO / "tools" / "bench_eis.py")
    assert spec and spec.loader
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)

    db = ProjectDatabase.create_new(tmp_path / "bench_cmp.batdb")
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files([LOCAL_ZQ6_04[0]])
        spectra = catalog.get_dataset_eis_spectra(res.imported_dataset_ids[0])
        f, z_re, z_im = engine.spectrum_arrays(catalog.get_eis_points(spectra[0].spectrum_id))
    finally:
        db.close()

    kk = engine.run_kk(f, z_re, z_im)
    bk = bench.run_lin_kk(f, z_re, z_im)
    assert kk.m == bk["M"] and kk.c0_used == bk["cap_used"]
    assert kk.mu == pytest.approx(bk["mu"], rel=1e-12)
    np.testing.assert_allclose(kk.res_mag_pct, bk["res_mag_pct"], rtol=1e-9, atol=1e-9)

    lam = 3.2e-6
    order = np.argsort(f)[::-1]
    fd = f[order]
    tau = bench.tau_from_freq(fd)
    a_re, a_im, m2, eps = bench.assemble_drt_matrices(fd, tau)
    x_b, r_inf_b, l0_b, _ = bench.solve_drt_augmented(
        a_re, a_im, z_re[order], z_im[order], fd, m2, lam=lam, include_cap=kk.c0_used
    )
    prob = drt_mod.build_problem(f, z_re, z_im, include_cap=kk.c0_used)
    sol = drt_mod.solve_lambda(prob, lam)
    assert prob.epsilon == pytest.approx(eps, rel=1e-12)
    np.testing.assert_allclose(sol[: len(fd)], x_b, atol=1e-5 * float(np.max(x_b)))
    assert sol[len(fd)] == pytest.approx(r_inf_b, rel=1e-6)
    assert sol[len(fd) + 1] == pytest.approx(l0_b, abs=1e-9)
    # same dense gamma
    te = np.logspace(np.log10(tau.min()), np.log10(tau.max()), 300)
    g_b = bench.evaluate_gamma_dense(x_b, tau, te, eps)
    g_e = drt_mod.evaluate_gamma(sol[: len(fd)], prob.tau, te, prob.epsilon)
    np.testing.assert_allclose(g_e, g_b, atol=1e-5 * float(np.max(g_b)))


def _noisy_rc_problem(seed: int = 3):
    f = np.logspace(-1, 6, 61)
    z_re, z_im = synthetic("2-RC", f)
    rng = np.random.default_rng(seed)
    mag = np.hypot(z_re, z_im)
    return drt_mod.build_problem(
        f, z_re + rng.normal(0, SIGMA, len(f)) * mag, z_im + rng.normal(0, SIGMA, len(f)) * mag, include_cap=False
    )


@pytest.mark.parametrize("lam", [1e-8, 1e-7, 1e-6, 1e-4])
def test_solver_satisfies_nnls_optimality_conditions(lam: float) -> None:
    """Exact solution: gradient ~ 0 where x > 0, and >= 0 where x == 0 (lsq_linear/trf missed this at small lambda)."""
    prob = _noisy_rc_problem()
    sol = drt_mod.solve_lambda(prob, lam)
    nt, ne = prob.n_tau, prob.n_extra
    a_reg = np.block([[math.sqrt(lam) * prob.l_reg, np.zeros((nt, ne))]])
    a = np.vstack([prob.a_fit, a_reg])
    b = np.hstack([prob.b_fit, np.zeros(nt)])
    grad = a.T @ (a @ sol - b)
    scale = float(np.linalg.norm(a.T @ b))
    assert (sol >= 0).all()
    assert np.max(np.abs(grad[sol > 0])) < 1e-8 * scale
    assert np.min(grad[sol == 0], initial=0.0) > -1e-8 * scale


def test_default_lambda_grid_and_smooth_gcv_curve() -> None:
    assert drt_mod.DEFAULT_N_LAMBDAS == 49 and drt_mod.LAMBDA_MIN == 1e-10 and drt_mod.LAMBDA_MAX == 1e2
    prob = _noisy_rc_problem()
    sel = drt_mod.select_lambda(prob, "gcv")
    assert len(sel.grid) == 49 and sel.grid[0] == pytest.approx(1e-10) and sel.grid[-1] == pytest.approx(1e2)
    steps = np.abs(np.diff(np.log10(sel.values)))
    assert steps.max() < 0.5, f"GCV zig-zags: largest step {steps.max():.2f} decades"
    assert sel.lam == pytest.approx(float(sel.grid[int(np.argmin(sel.values))]))

def _gauss(tau: np.ndarray, centre: float, height: float, width: float = 0.15) -> np.ndarray:
    return height * np.exp(-((np.log10(tau / centre)) ** 2) / (2 * width**2))


def test_robust_peak_rule_thresholds() -> None:
    tau = np.logspace(-6, 1, 400)
    centre = _gauss(tau, 1e-4, 1.0) + _gauss(tau, 1e-2, 1.0) + _gauss(tau, 1e0, 1.0)
    # lambda/10 and lambda*10: peak 1 shifted by 0.2 decade (kept), peak 2 missing in lambda*10 (lost),
    # peak 3 present but with a third of the area (R differs by far more than 30 %)
    lo = _gauss(tau, 10**-3.8, 1.0) + _gauss(tau, 1e-2, 1.0) + _gauss(tau, 1e0, 1.0)
    hi = _gauss(tau, 10**-4.2, 1.0) + _gauss(tau, 1e0, 0.3)
    peaks = derive_peaks(tau, centre, 1e-3, 1e8)
    assert [p.robust for p in peaks] == [None, None, None]
    drt_mod.mark_robust(peaks, tau, lo, hi, 1e-3, 1e8)
    assert [p.robust for p in peaks] == [True, False, False]
    # a shift beyond 0.25 decade is not robust
    far = _gauss(tau, 10**-3.6, 1.0) + _gauss(tau, 1e-2, 1.0) + _gauss(tau, 1e0, 1.0)
    p2 = drt_mod.mark_robust(derive_peaks(tau, centre, 1e-3, 1e8), tau, far, far, 1e-3, 1e8)
    assert [p.robust for p in p2] == [False, True, True]
    assert drt_mod.ROBUST_TAU_DECADES == 0.25 and drt_mod.ROBUST_R_REL == 0.30


def test_result_peaks_carry_robust_flag_only_with_sensitivity() -> None:
    f = np.logspace(-1, 6, 61)
    z_re, z_im = synthetic("RC_plus_L", f)
    with_sens = engine.run_drt(f, z_re, z_im, c0_used=False, lambda_mode="manual", lam=1e-4, sensitivity=True)
    without = engine.run_drt(f, z_re, z_im, c0_used=False, lambda_mode="manual", lam=1e-4, sensitivity=False)
    assert all(p.robust is not None for p in with_sens.peaks())
    assert all(p.robust is None for p in without.peaks())


def test_gcv_tolerance_default_is_ten_percent_and_default_criterion() -> None:
    import inspect

    assert drt_mod.GCV_TOLERANCE == 0.10
    assert inspect.signature(drt_mod.select_lambda).parameters["criterion"].default == "gcvtol"
    assert inspect.signature(drt_mod.run_drt).parameters["lambda_mode"].default == "gcvtol"
