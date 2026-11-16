"""Phase 14d: XPS quantification (``core/xps/quant.py``) and the fit's area covariance, on synthetic numbers with known answers."""

from __future__ import annotations

import math

import numpy as np
import pytest

from kabal.core.xps.doublets import doublet_for
from kabal.core.xps.fit import Component, FitModel, component_curve, fit_region
from kabal.core.xps.quant import (
    SensitivityFactor,
    atomic_percent,
    integrated_area,
    state_shares,
    validate_sensitivity_factors,
)

S2P = doublet_for("S 2p")
E = np.round(np.arange(155.0, 170.0 + 1e-9, 0.05), 6)


def _c(cid: str, area: float, state: str | None = None) -> Component:
    return Component(cid, f"S 2p #{cid[1:]}", 160.0, 1.0, 30.0, area, state=state)


def test_shares_add_the_components_of_one_chemical_state() -> None:
    comps = [_c("c1", 300.0, "Li2S"), _c("c2", 100.0, "PS4^3-"), _c("c3", 100.0, "Li2S"), _c("c4", 500.0)]
    shares = state_shares(comps)
    assert [s.state for s in shares] == ["Li2S", "PS4^3-", "S 2p #4"] and [s.named for s in shares] == [True, True, False]
    assert [s.fraction for s in shares] == pytest.approx([0.4, 0.1, 0.5]) and shares[0].components == ("S 2p #1", "S 2p #3")
    assert all(s.sigma is None for s in shares)  # no uncertainty given: none shown
    doublet = Component("c1", "d", 160.0, 1.0, 30.0, 200.0, state="x").apply_doublet(S2P)  # total area = 200 × 1.5
    assert state_shares([doublet, _c("c2", 300.0, "y")])[0].fraction == pytest.approx(0.5)
    assert state_shares([]) == [] and state_shares([_c("c1", 0.0)]) == []


def test_share_uncertainty_uses_the_covariance_of_the_areas() -> None:
    comps = [_c("c1", 600.0, "a"), _c("c2", 400.0, "b")]
    s1, s2 = 30.0, 20.0
    independent = state_shares(comps, area_sigma={"c1": s1, "c2": s2})
    # f = A1 / (A1 + A2): σf² = (A2 σ1)² + (A1 σ2)² over T⁴ for independent areas
    expected = math.sqrt((400.0 * s1) ** 2 + (600.0 * s2) ** 2) / 1000.0**2
    assert independent[0].sigma == pytest.approx(expected) and independent[1].sigma == pytest.approx(expected)
    rho = -0.97  # strongly anti-correlated areas (as two overlapping components): a much larger σ of each share
    cov = [[s1 * s1, rho * s1 * s2], [rho * s1 * s2, s2 * s2]]
    corr = state_shares(comps, area_cov=cov)
    t = 1000.0
    g = np.array([400.0, -600.0]) / t**2
    assert corr[0].sigma == pytest.approx(math.sqrt(g @ np.array(cov) @ g)) and corr[0].sigma > 1.35 * expected
    assert state_shares(comps, area_cov=[[1.0]], area_sigma={"c1": s1, "c2": s2})[0].sigma == pytest.approx(expected)  # bad shape


def test_the_fit_gives_the_covariance_of_the_total_areas() -> None:
    rng = np.random.default_rng(14)
    truth = [Component("t1", "a", 160.0, 0.9, 30.0, 6000.0).apply_doublet(S2P), Component("t2", "b", 161.0, 0.9, 30.0, 3000.0).apply_doublet(S2P)]
    y = sum(component_curve(c, E) for c in truth) + rng.normal(0.0, 10.0, E.size)
    start = FitModel([
        Component("c1", "a", 160.1, 1.0, 30.0, 5000.0).apply_doublet(S2P), Component("c2", "b", 160.9, 1.0, 30.0, 2000.0).apply_doublet(S2P),
        Component("c3", "c", 165.0, 1.0, 30.0, 100.0, area_ref="c2", area_ratio=0.1),
    ])  # fmt: skip
    res = fit_region(E, y, start)
    cov = np.asarray(res.area_cov)
    assert cov.shape == (3, 3) and np.allclose(cov, cov.T)
    assert math.sqrt(cov[0, 0]) == pytest.approx(res.sigma["c1.area"] * 1.5, rel=1e-9)  # doublet: total = 1.5 × area
    assert math.sqrt(cov[2, 2]) == pytest.approx(math.sqrt(cov[1, 1]) * 0.1 / 1.5, rel=1e-9)  # linked: 0.1 × the 2p3/2 area of c2
    assert cov[0, 1] < 0  # overlapping doublets trade area
    assert res.to_dict()["area_cov"] == res.area_cov


def test_integrated_area_and_atomic_percent() -> None:
    x = np.linspace(-20.0, 20.0, 4001)
    y = 1000.0 * np.exp(-0.5 * (x / 1.5) ** 2)
    assert integrated_area(x[::-1], y[::-1]) == pytest.approx(1000.0 * 1.5 * math.sqrt(2 * math.pi), rel=1e-6)
    assert math.isnan(integrated_area(np.array([1.0]), np.array([1.0])))
    pct = atomic_percent({"S 2p": (600.0, 0.6), "Ti 2p": (2000.0, 2.0), "Li 1s": (100.0, 0.05)})
    assert pct == pytest.approx({"S 2p": 25.0, "Ti 2p": 25.0, "Li 1s": 50.0}) and sum(pct.values()) == pytest.approx(100.0)
    assert atomic_percent({"S 2p": (-5.0, 1.0)}) == {}


def test_sensitivity_factors_need_a_value_and_a_source() -> None:
    ok = [SensitivityFactor("S 2p", 0.7, "my instrument file"), SensitivityFactor("Ti 2p", 1.8, "same")]
    assert validate_sensitivity_factors(ok) is None
    assert "positive" in validate_sensitivity_factors([SensitivityFactor("S 2p", 0.0, "x")])
    assert "comes from" in validate_sensitivity_factors([SensitivityFactor("S 2p", 0.7, " ")])
    assert "twice" in validate_sensitivity_factors([*ok, SensitivityFactor("s 2p", 1.0, "x")])
    assert "line" in validate_sensitivity_factors([SensitivityFactor(" ", 1.0, "x")])
    assert SensitivityFactor.from_dict(ok[0].to_dict()) == ok[0] and SensitivityFactor.from_dict({"line": "x"}) is None
