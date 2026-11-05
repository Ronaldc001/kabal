"""Phase 12c/12d: the molar-ratio helper (reference only) and the potentiostatic hold (CV part of CC-CV / CA hold) detection.

Known answers are computed in the test from the formula (q = nF/(3.6 M)) or from the synthetic signal (I·t integrals), never typed in.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core import composition_capacity as cc
from kabal.core.analysis.rate import detect_rate_steps, half_cycle_currents
from kabal.core.model import CURRENT_COL, STEP_INDEX_COL, STEP_TYPE_COL, TIME_COL, VOLTAGE_COL
from kabal.core.segmentation import detect_holds, segment_timeseries

W = cc.ATOMIC_WEIGHTS
F = cc.FARADAY_C_MOL


# ---------------------------------------------------------------------------------------------------------------- molar-ratio helper


def test_molar_masses_and_capacity_formula() -> None:
    assert cc.molar_mass("V2S3") == pytest.approx(2 * W["V"] + 3 * W["S"])
    assert cc.molar_mass("Li2S") == pytest.approx(2 * W["Li"] + W["S"])
    assert cc.molar_mass("Li6PS5Cl") == pytest.approx(6 * W["Li"] + W["P"] + 5 * W["S"] + W["Cl"])
    assert cc.molar_mass("Ca(OH)2") == pytest.approx(W["Ca"] + 2 * (W["O"] + W["H"]))
    m = cc.molar_mass("V2S3")
    assert cc.specific_capacity_mAh_g(6, m) == pytest.approx(6 * F / (3.6 * m))
    with pytest.raises(ValueError):
        cc.molar_mass("Xx2")


def test_users_companion_mass_and_mixture() -> None:
    assert cc.companion_mass(2.0, "V2S3", "Li2S") == pytest.approx(0.464, abs=5e-4)  # 1:1 molar with 2 mg V2S3
    mix = cc.mixture_capacity([cc.Component("V2S3", 1, 6), cc.Component("Li2S", 1, 2)])
    m1, m2 = cc.molar_mass("V2S3"), cc.molar_mass("Li2S")
    w1 = m1 / (m1 + m2)
    expected = w1 * 6 * F / (3.6 * m1) + (1 - w1) * 2 * F / (3.6 * m2)
    assert mix.capacity_mAh_g == pytest.approx(expected) and mix.components[0].mass_fraction == pytest.approx(w1)
    assert "reference only" in mix.text()


@pytest.mark.parametrize(
    ("composition", "formulas", "ratio"),
    [
        ("1-1M V2S3-Li2S", ["V2S3", "Li2S"], [1.0, 1.0]),
        ("V2S3-LI2S-1-3M", ["V2S3", "Li2S"], [1.0, 3.0]),
        ("1-8M V2S3-Li2S", ["V2S3", "Li2S"], [1.0, 8.0]),
        ("V2S3 only", ["V2S3"], [1.0]),
    ],
)
def test_ratio_from_composition(composition: str, formulas: list[str], ratio: list[float]) -> None:
    assert cc.ratio_from_composition(composition) == (formulas, ratio)


def test_ratio_from_unreadable_composition() -> None:
    assert cc.ratio_from_composition("LFP") is None and cc.ratio_from_composition("") is None


def test_helper_never_writes_the_dictionary(tmp_path: Path) -> None:
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.ui.molar_helper import MolarHelper

    db = ProjectDatabase.create_new(tmp_path / "h.batdb")
    try:
        cat = CatalogManager(db)
        cat.set_composition_capacities({"1-1M V2S3-Li2S": {"mAh_g": 750.63, "basis": "CAM", "source": "group spreadsheet"}})
        before = cat.composition_capacities()
        helper = MolarHelper(cat.composition_capacities, composition="1-1M V2S3-Li2S")
        out = helper.run()
        assert "Mixture (reference)" in out and "750.63 mAh/g" in out and "does not change it" in out
        assert cat.composition_capacities() == before
        helper.composition.value = "V2S3-LI2S-1-3M"
        helper.electrons.value = "V2S3 = 6"
        assert "Li2S" in helper.run() and cat.composition_capacities() == before  # missing n: asks, writes nothing
    finally:
        db.close()


# -------------------------------------------------------------------------------------------------------------------------- holds


def _cccv(n_cycles: int = 3, i_cc: float = 1e-4, v_max: float = 2.5, tau: float = 600.0, hold_s: float = 1800.0, dt: float = 10.0,
          separate_step: bool = False) -> tuple[pd.DataFrame, float, float]:  # fmt: skip
    """Discharge first: CC discharge to 1.0 V, CC charge to v_max then a CV hold (exponential current decay). Returns the frame, the
    hold charge of one cycle and the CC charge of one cycle (both from the generated current, trapezoid)."""
    t, v, i, step = [], [], [], []
    t0 = 0.0
    s = 0
    q_hold = q_cc = 0.0
    for _ in range(n_cycles):
        s += 1
        n = 360
        for k in range(n):  # CC discharge 3600 s
            t.append(t0 + k * dt); v.append(2.0 - 1.0 * k / n); i.append(-i_cc); step.append(s)
        t0 += n * dt
        s += 1
        for k in range(n):  # CC charge 3600 s, voltage rising to v_max
            t.append(t0 + k * dt); v.append(1.0 + (v_max - 1.0) * (k + 1) / n); i.append(i_cc); step.append(s)
        t0 += n * dt
        if separate_step:
            s += 1
        m = int(hold_s / dt)
        tt = np.arange(m) * dt
        cur = i_cc * np.exp(-(tt + dt) / tau)
        for k in range(m):
            t.append(t0 + tt[k]); v.append(v_max); i.append(float(cur[k])); step.append(s)
        q_hold = float(np.trapezoid(cur, tt) / 3600.0)
        q_cc = i_cc * (n - 1) * dt / 3600.0
        t0 += m * dt
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: v, CURRENT_COL: i, STEP_INDEX_COL: step})
    return df, q_hold, q_cc


@pytest.mark.parametrize("separate_step", [False, True])
def test_cccv_hold_is_labelled_and_the_step_current_is_the_cc_current(separate_step: bool) -> None:
    df, q_hold, q_cc = _cccv(separate_step=separate_step, tau=1800.0, hold_s=3600.0)
    seg, first = segment_timeseries(df.copy())
    assert first == "discharge"
    assert int(seg["cycle"].max()) == 3  # a CA hold step joins its CC half-cycle: no extra cycles
    st = seg[STEP_TYPE_COL].astype(str)
    assert (st == "cv_charge").sum() > 0 and (st == "cv_discharge").sum() == 0
    assert not st[seg[CURRENT_COL] < 0].str.startswith("cv").any()
    hc = half_cycle_currents(seg)
    ch = hc[hc["direction"] == "charge"]
    assert ch["current_A"].to_numpy() == pytest.approx(1e-4)  # CC current, not the median of CC + hold
    assert ch["q_hold_Ah"].to_numpy() == pytest.approx(q_hold, rel=0.05)
    steps = detect_rate_steps(seg)
    assert len(steps) == 1 and steps[0].hold_share_discharge == 0.0
    assert steps[0].hold_share_charge == pytest.approx(q_hold / (q_hold + q_cc), rel=0.05) and steps[0].hold_share_charge > 0.2
    assert any("CV hold" in w for w in steps[0].warnings)


def test_constant_current_on_a_flat_plateau_and_a_lower_cc_step_are_not_holds() -> None:
    n = 400
    t = np.arange(2 * n) * 10.0
    v = np.full(2 * n, 2.1) + 1e-4 * np.sin(np.arange(2 * n))  # flat plateau
    i = np.concatenate([np.full(n, 1e-4), np.full(n, 5e-5)])  # CC, then a lower CC step in the same direction
    hcs = np.ones(2 * n, dtype=int)
    assert not detect_holds(v, i, hcs).any()
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: v, CURRENT_COL: i, STEP_INDEX_COL: np.repeat([1, 2], n)})
    seg, _ = segment_timeseries(df)
    assert int(seg["half_cycle"].max()) == 2  # the lower CC step stays its own half-cycle (not a hold)
    assert not seg[STEP_TYPE_COL].astype(str).str.startswith("cv").any()
