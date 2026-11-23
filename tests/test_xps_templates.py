"""Round 1122c, part 3: per-component constraints, fit templates and parsimonious fitting, on synthetic data with known answers.

* each constraint: centre window, FWHM min / max (a wide peak held under its FWHM max and flagged "at limit"), FWHM lock, FWHM link
  ("same as"), one shared FWHM, area ≥ 0;
* templates: save (states by name, doublet, constraints, links), load, apply to 3 samples with one state absent: dropped, stored as
  not detected with an upper bound, the other components not widened; refuses mixed pass energies.
"""

from __future__ import annotations

import zlib

import numpy as np
import pytest

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.fit import (
    Component,
    FitLimits,
    FitModel,
    components_at_limit,
    default_fwhm_bounds,
    fit_region,
    share_fwhm,
    shared_fwhm_anchor,
)
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.states import StateName
from kabal.core.xps.templates import (
    SHARED,
    FitTemplate,
    build_model,
    fit_parsimonious,
    remove_component,
    template_from_model,
)
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian

G = 2.0 * np.sqrt(2.0 * np.log(2.0))  # FWHM = G σ


def _peak(e: np.ndarray, c: float, fwhm: float, area: float) -> np.ndarray:
    s = fwhm / G
    return area / (s * np.sqrt(2 * np.pi)) * np.exp(-0.5 * ((e - c) / s) ** 2)


# ---------------------------------------------------------------------------------------------------------------- constraints


def test_default_fwhm_bounds_rule() -> None:
    assert default_fwhm_bounds(1.2) == (0.6, 1.8)
    assert default_fwhm_bounds(2.0) == (1.0, 2.5)  # 1.5 × 2.0 = 3.0 capped at 2.5 eV
    assert default_fwhm_bounds(0.6) == (0.5, 0.9)  # 0.3 under the project's smallest FWHM: 0.5


def test_wide_peak_is_held_under_its_fwhm_max_and_flagged_at_limit() -> None:
    e = np.linspace(280.0, 295.0, 301)
    y = _peak(e, 287.0, 3.0, 5000.0)  # a 3 eV wide peak
    m = FitModel([Component("a", "A", 287.0, 1.0, mix=0.0, area=3000.0, fwhm_min=0.5, fwhm_max=1.5)])
    res = fit_region(e, y, m)
    assert res.ok and res.model.components[0].fwhm == pytest.approx(1.5, abs=1e-6)  # held, not widened to 3 eV
    assert components_at_limit(res.model, float(e.min()), float(e.max())) == {"a": ["FWHM max"]}
    free = fit_region(e, y, FitModel([Component("a", "A", 287.0, 1.0, mix=0.0, area=3000.0)]))  # project limits 0.5–6 eV
    assert free.model.components[0].fwhm == pytest.approx(3.0, abs=0.02) and components_at_limit(free.model, 280.0, 295.0) == {}


def test_fwhm_min_lock_centre_window_and_area_bound() -> None:
    e = np.linspace(280.0, 295.0, 301)
    y = _peak(e, 287.0, 0.8, 5000.0)
    narrow = fit_region(e, y, FitModel([Component("a", "A", 287.0, 1.5, mix=0.0, area=3000.0, fwhm_min=1.2, fwhm_max=2.0)]))
    assert narrow.model.components[0].fwhm == pytest.approx(1.2, abs=1e-6)
    assert components_at_limit(narrow.model, 280.0, 295.0) == {"a": ["FWHM min"]}
    locked = fit_region(e, y, FitModel([Component("a", "A", 287.0, 1.1, mix=0.0, area=3000.0, fix_fwhm=True)]))
    assert locked.model.components[0].fwhm == 1.1 and components_at_limit(locked.model, 280.0, 295.0) == {}
    window = fit_region(e, y, FitModel([Component("a", "A", 286.0, 0.8, mix=0.0, area=3000.0, center_min=285.7, center_max=286.3)]))
    assert window.model.components[0].center == pytest.approx(286.3, abs=1e-6)
    assert components_at_limit(window.model, 280.0, 295.0) == {"a": ["centre max"]}
    empty = fit_region(e, y, FitModel([Component("a", "A", 287.0, 0.8, mix=0.0, area=3000.0),
                                       Component("b", "B", 292.0, 0.8, mix=0.0, area=100.0, center_min=291.8, center_max=292.2)]))
    assert empty.model.components[1].area >= 0.0  # area ≥ 0 always
    assert "area 0" in components_at_limit(empty.model, 280.0, 295.0).get("b", [])


def test_fwhm_link_and_one_shared_fwhm() -> None:
    e = np.linspace(280.0, 295.0, 301)
    y = _peak(e, 285.0, 1.0, 4000.0) + _peak(e, 288.0, 1.6, 4000.0) + _peak(e, 291.0, 1.3, 2000.0)
    comps = [Component(c, c.upper(), x, 1.2, mix=0.0, area=3000.0) for c, x in (("a", 285.0), ("b", 288.0), ("c", 291.0))]
    linked = FitModel([comps[0], Component.from_dict({**comps[1].to_dict(), "fwhm_ref": "a"}), comps[2]])
    res = fit_region(e, y, linked)
    a, b, c = res.model.components
    assert a.fwhm == pytest.approx(b.fwhm) and c.fwhm != pytest.approx(a.fwhm, abs=0.05)
    shared = share_fwhm(FitModel(comps))
    assert shared_fwhm_anchor(shared) == "a" and shared_fwhm_anchor(FitModel(comps)) is None
    r = fit_region(e, y, shared)
    assert len({round(x.fwhm, 9) for x in r.model.components}) == 1
    out = remove_component(shared, "a")  # the group moves to its next member, which becomes free
    assert out.components[0].fwhm_ref is None and out.components[1].fwhm_ref == "b"


# ---------------------------------------------------------------------------------------------------------------- parsimony (core)


def test_parsimony_drops_the_absent_state_with_a_bound_and_does_not_widen() -> None:
    e = np.linspace(280.0, 295.0, 301)
    rng = np.random.default_rng(3)
    y = _peak(e, 285.0, 1.2, 4000.0) + _peak(e, 288.0, 1.2, 2000.0) + rng.normal(0.0, 5.0, e.size)
    t = FitTemplate("C, 3 states", "C 1s", [])
    from kabal.core.xps.templates import TemplateState

    t.states = [TemplateState("A", window_eV=0.3), TemplateState("B", window_eV=0.3), TemplateState("X", window_eV=0.3)]
    model, notes = build_model(t, e, y, 0.0, {"a": 285.0, "b": 288.0, "x": 290.5})
    assert notes == [] and [c.name for c in model.components] == ["A", "B", "X"]
    assert all(c.fwhm_min == pytest.approx(0.6, abs=0.06) and c.fwhm_max == pytest.approx(1.8, abs=0.1) for c in model.components)
    tf = fit_parsimonious(e, y, model)
    assert [c.name for c in tf.result.model.components] == ["A", "B"]
    (d,) = tf.dropped
    assert d.name == "X" and d.bound == pytest.approx(max(d.area, 0.0) + 2.0 * (d.sigma or 0.0)) and d.bound > 0
    assert all(c.fwhm == pytest.approx(1.2, abs=0.05) for c in tf.result.model.components)  # not widened
    keep = fit_parsimonious(e, y, model, prune=False)
    assert [c.name for c in keep.result.model.components] == ["A", "B", "X"] and keep.dropped == []


def test_template_from_model_needs_names_and_keeps_constraints_by_name() -> None:
    a = Component("c1", "S #1", 160.5, 1.2, area=600.0, state="Li2S", center_min=160.2, center_max=160.8, fwhm_min=0.8, fwhm_max=1.4,
                  fwhm_bounds_typed=True)  # fmt: skip
    b = Component("c2", "S #2", 162.8, 1.2, area=300.0, state="PS4", fwhm_ref="c1", area_ref="c1", area_ratio=0.5)
    c = Component("c3", "S #3", 164.0, 1.0, area=50.0, state="P-S-P")  # its own FWHM: b's link is "same as", not "shared"
    t = template_from_model("S 2p, 3 states", "S 2p (2)", FitModel([a, b, c]), 2.5, 27.0, "src")
    assert t.line == "S 2p" and t.state_names == ["Li2S", "PS4", "P-S-P"] and t.pass_energy_eV == 27.0
    s1, s2, s3 = t.states
    assert s3.fwhm_link is None and s1.fwhm_link is None
    assert (s1.window_eV, s1.fwhm_min, s1.fwhm_max, s1.fwhm_typed, s1.be_eV) == (0.3, 0.8, 1.4, True, 163.0)
    assert (s2.fwhm_link, s2.area_link, s2.area_ratio) == ("Li2S", "Li2S", 0.5)
    assert FitTemplate.from_dict(t.to_dict()) == t  # save / load
    sh = template_from_model("x", "S 2p", share_fwhm(FitModel([a, b])), 0.0)
    assert [s.fwhm_link for s in sh.states] == [SHARED, SHARED]
    from kabal.core.xps.templates import TemplateError

    with pytest.raises(TemplateError, match="chemical-state name"):
        template_from_model("x", "S 2p", FitModel([Component("c1", "S #1", 160.5, 1.2)]), 0.0)


# ---------------------------------------------------------------------------------------------------------------- the store

LIB = [
    StateName("Li2S", line="S 2p3/2", be_eV=163.0, source="synthetic"),
    StateName("PS4 3-", line="S 2p3/2", be_eV=165.3, source="synthetic"),
]


def _s2p_sample(store: XpsStore, name: str, ps4: bool = True, pe: float = 27.0, s_scale: float = 1.0) -> str:
    """C 1s at 282.3 eV (calibrated to 284.8: shift +2.5); S 2p doublets (1.18 eV, 2:1) at 160.5 (Li2S) and 162.8 eV (PS4, half the
    area; left out with ``ps4=False``), FWHM 0.6 eV, noise σ 30 c/s (a fixed seed per name). The S 2p background is a Shirley over
    the typed window ends with 20 points averaged: the automatic range ends at the noisy side minima, which puts the background about
    one noise σ low and leaves an offset a weak component can absorb (reported in round 1122c), which is not what this test is about."""
    be_c, be_s = axis(296.0, -0.1, 201), axis(175.0, -0.1, 201)
    s = gaussian(be_s, 160.5, 0.6, 6000 * s_scale) + gaussian(be_s, 161.68, 0.6, 3000 * s_scale)
    if ps4:
        s = s + gaussian(be_s, 162.8, 0.6, 3000 * s_scale) + gaussian(be_s, 163.98, 0.6, 1500 * s_scale)
    rng = np.random.default_rng(zlib.crc32(name.encode()))
    s = s + rng.normal(0.0, 30.0, s.size)
    data = build_phi([Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, 282.3, 1.2, 2e4), pass_energy=pe),
                      Region("S2p", 16, 175.0, -0.1, 500 + s, pass_energy=pe)], position_name=name)  # fmt: skip
    aid = store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B21").acq_id
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    key = next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")
    store.set_background(aid, key, BackgroundSpec(lo_eV=155.1, hi_eV=174.9, avg_points=20))
    return aid


def _key(store: XpsStore, aid: str) -> str:
    return next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")


def test_template_save_load_apply_across_three_samples_one_state_absent(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(LIB)
    ids = [_s2p_sample(store, "B21_prist_01"), _s2p_sample(store, "B21_050V_Dch_01"), _s2p_sample(store, "B21_21V_Ch_01", ps4=False)]
    src = ids[0]
    store.seed_states(src, _key(store, src), 0.3)
    store.set_fwhm_link(src, _key(store, src), "c1", "shared")
    t = store.save_fit_template(src, _key(store, src), "S 2p, 2 states")
    assert [x.name for x in store.list_fit_templates()] == ["S 2p, 2 states"] and t.state_names == ["Li2S", "PS4 3-"]
    assert t.doublet is not None and t.doublet["splitting_eV"] == pytest.approx(1.18) and t.pass_energy_eV == 27.0
    with pytest.raises(XpsStoreError, match="exists already"):
        store.save_fit_template(src, _key(store, src), "s 2p,  2 STATES")
    plan = {r["name"]: r for r in store.plan_template("S 2p, 2 states", ids)}
    assert all(r["ok"] for r in plan.values()) and plan["B21_prist_01"]["replaces"] and not plan["B21_21V_Ch_01"]["replaces"]
    rows = {r["name"]: r for r in store.apply_template("S 2p, 2 states", ids, prune=True)}
    assert all(r["fitted"] for r in rows.values())
    for n in ("B21_prist_01", "B21_050V_Dch_01"):
        assert rows[n]["kept"] == ["Li2S", "PS4 3-"] and rows[n]["dropped"] == [] and rows[n]["r2"] > 0.99
    absent = rows["B21_21V_Ch_01"]
    assert absent["kept"] == ["Li2S"] and [d["name"] for d in absent["dropped"]] == ["PS4 3-"]
    d = absent["dropped"][0]
    assert d["bound"] == pytest.approx(max(d["area"], 0.0) + 2.0 * d["sigma"]) and "not significant" in d["reason"]
    nd = store.not_detected(ids[2], _key(store, ids[2]))
    assert set(nd) == {"PS4 3-"} and nd["PS4 3-"]["bound"] == pytest.approx(d["bound"]) and nd["PS4 3-"]["template"] == "S 2p, 2 states"
    li2s = store.fit_model(ids[2], _key(store, ids[2])).components[0]
    assert li2s.fwhm == pytest.approx(0.6, abs=0.05) and li2s.fwhm <= li2s.fwhm_max + 1e-9  # not widened
    assert li2s.center + 2.5 == pytest.approx(163.0, abs=0.05)
    for aid in ids[:2]:  # the shared FWHM came with the template
        assert shared_fwhm_anchor(store.fit_model(aid, _key(store, aid))) is not None
    store.run_fit(ids[2], _key(store, ids[2]))  # a refit keeps the n.d. record
    assert "PS4 3-" in store.not_detected(ids[2], _key(store, ids[2]))
    store.seed_states(ids[2], _key(store, ids[2]), 0.3)  # a new model from Seed starts without it
    assert store.not_detected(ids[2], _key(store, ids[2])) == {}


def test_template_refuses_other_pass_energies_and_constraint_setters(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(LIB)
    a = _s2p_sample(store, "B21_prist_01")
    b = _s2p_sample(store, "B21_x_01", pe=55.0)
    store.seed_states(a, _key(store, a), 0.3)
    store.save_fit_template(a, _key(store, a), "S 2p")
    plan = {r["name"]: r for r in store.plan_template("S 2p", [a, b])}
    assert {r.pass_energy_eV for r in store.sample_regions(b)} == {55.0}
    assert not plan["B21_x_01"]["ok"] and "pass energies are not mixed" in plan["B21_x_01"]["reason"]
    key = _key(store, a)
    store.set_fwhm_bounds(a, key, "c1", 0.9, 1.3)
    c = store.fit_model(a, key).by_id("c1")
    assert (c.fwhm_min, c.fwhm_max, c.fwhm_bounds_typed) == (0.9, 1.3, True) and 0.9 <= c.fwhm <= 1.3
    with pytest.raises(XpsStoreError, match="must be above"):
        store.set_fwhm_bounds(a, key, "c1", 2.0, 1.0)
    store.set_center_window(a, key, "c2", 0.5)  # around the library energy of PS4 3- (165.3 calibrated → 162.8 stored)
    c2 = store.fit_model(a, key).by_id("c2")
    assert (c2.center_min, c2.center_max) == (pytest.approx(162.3), pytest.approx(163.3))
    store.set_center_window(a, key, "c2", None)
    assert store.fit_model(a, key).by_id("c2").center_min is None
    store.set_fwhm_link(a, key, "c2", "c1")
    assert store.fit_model(a, key).by_id("c2").fwhm_ref == "c1"
    store.set_fwhm_link(a, key, "c2", None)
    assert store.fit_model(a, key).by_id("c2").fwhm_ref is None
    lim = FitLimits()
    assert lim.fwhm_max == 6.0  # the project's limits stay the fallback of a component without its own bounds


# ---------------------------------------------------------------------------------------------------------------- the UI


def test_step3_constraint_columns_and_templates_box(app: KabalApp) -> None:  # noqa: F811
    from kabal.ui.xps_fit_step import LINK_SHARED, TABLE_COLUMNS

    store = XpsStore(app.catalog)
    store.save_state_names(LIB)
    ids = [_s2p_sample(store, "B21_prist_01"), _s2p_sample(store, "B21_050V_Dch_01"), _s2p_sample(store, "B21_21V_Ch_01", ps4=False)]
    src, key = ids[0], _key(store, ids[0])
    app.experiment_view.ticked_xps = lambda: list(ids)
    app._open_xps(src)
    sec = app.experiment_view._xps
    sec.select_region_label("S 2p")
    sec.steps.value = "③ Fit"
    sec._draw()
    fs = sec.fit_step
    fs.seed_btn.clicks += 1
    t = fs.table.value
    assert list(t.columns) == TABLE_COLUMNS and t.iloc[0]["± eV"] == 0.3 and t.iloc[0]["FWHM max"] != ""
    assert fs.table.editors["FWHM link"]["values"][:2] == ["own", LINK_SHARED] and fs.table.editors["FWHM lock"] == {"type": "tickCross"}
    with pytest.raises(XpsStoreError, match="must be above the smallest"):  # under the min: refused (the table's handler says it)
        fs.on_table_edit("FWHM max", 0, "0.45")
    assert store.fit_model(src, key).components[0].fwhm_max != 0.45
    fs.on_table_edit("FWHM min", 0, "0.5")
    fs.on_table_edit("FWHM max", 0, "0.55")  # under the true 0.6 eV: the fit holds it there, flagged at limit
    fs.fit_btn.clicks += 1
    status = fs.table.value.iloc[0]["Status"]
    assert "FWHM at limit ⚠" in status and "At limit: FWHM max" in status  # the short line, and the full list in its hover
    fs.on_table_edit("FWHM max", 0, "")
    fs.on_table_edit("FWHM min", 0, "")
    fs.on_table_edit("± eV", 1, "0.4")
    assert fs.table.value.iloc[1]["± eV"] == 0.4
    fs.on_table_edit("FWHM lock", 1, True)
    assert store.fit_model(src, key).components[1].fix_fwhm
    fs.on_table_edit("FWHM lock", 1, False)
    fs.on_table_edit("FWHM link", 1, LINK_SHARED)
    assert shared_fwhm_anchor(store.fit_model(src, key)) == "c1" and list(fs.table.value["FWHM link"]) == [LINK_SHARED] * 2
    fs.fit_btn.clicks += 1
    box = fs.templates
    box.name_input.value = "S 2p, 2 states"
    box.save_btn.clicks += 1
    assert "Saved “S 2p, 2 states”" in box.message.object and box.select.value == "S 2p, 2 states"
    assert "Li2S" in box.summary.object and "FWHM shared" in box.summary.object and "kabal-xps-templates-contents" in box.summary.object
    assert box.prune.value  # on by default
    # round 1122g: step ③ applies to the sample shown only; several samples go through Compare's card (the samples in Compare)
    from kabal.ui.xps_fit_templates import FitTemplateBox

    cmp = FitTemplateBox(lambda: (store, None, None, "S 2p", list(ids)), can_save=False)
    cmp.refresh()
    cmp.select.value = "S 2p, 2 states"
    cmp.fill_checklist()
    assert sorted(cmp.checklist.value) == sorted(ids)
    cmp.preview_btn.clicks += 1
    assert cmp.apply_btn.name == "Apply to 3 samples" and "replaces its components" in cmp.table.object
    cmp.apply_btn.clicks += 1
    assert "applied and fitted in 3 samples" in cmp.table.object and "PS4 3- n.d. (area ≤" in cmp.table.object
    assert set(store.not_detected(ids[2], _key(store, ids[2]))) == {"PS4 3-"}
    xc = app.compare_view._xps  # Compare lists the templates of its region
    xc.samples.options = {"a (x)": ids[0], "b (y)": ids[1]}
    xc.samples.value = ids[:2]
    xc._fill_lines()
    xc.line.value = "S 2p"
    xc.templates.refresh()
    assert list(xc.templates.select.options.values()) == ["S 2p, 2 states"] and not xc.templates.save_btn.visible
    xc.templates.preview_btn.clicks += 1
    assert xc.templates.apply_btn.name == "Apply to 2 samples"
