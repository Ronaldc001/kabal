"""Round 1122c follow-up: centre and area-ratio links in components and fit templates, on synthetic data with known answers.

* a 3-state P 2p template (P2S7 4- centre = PS4 3- + 1.30 eV, Li3P FWHM = PS4 3-) applied to 3 samples with different calibrations:
  the offset is kept exactly and every centre lands on its calibrated energy;
* the anchor missing from a sample (left out of the template fit) or dropped as not significant: the dependent falls back to its
  library energy ± its window and the notes say so; parsimony judges the dependents before their anchor;
* an area-ratio link is held exactly (also at a ratio that is not the true one);
* the store's link setters and the step ③ table / hover texts; a template applied only to the active analysis; mixed pass energies.
"""

from __future__ import annotations

import zlib

import numpy as np
import pytest

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.fit import Component, FitLimits, FitModel, components_at_limit, describe_links, link_dependents
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.states import StateName
from kabal.core.xps.templates import FitTemplate, TemplateState, build_model, fit_parsimonious, template_from_model
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_fit_step import COMPACT_COLUMNS, CONSTRAINT_COLUMNS, TABLE_COLUMNS, status_cell, status_parts
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian

G = 2.0 * np.sqrt(2.0 * np.log(2.0))

#: library energies (calibrated, P 2p3/2): P2S7 4- lies 1.30 eV above PS4 3-
PS4, P2S7, LI3P = "PS4 3-", "P2S7 4-", "Li3P"
LIB_P = [
    StateName(PS4, line="P 2p3/2", be_eV=132.0, source="synthetic"),
    StateName(P2S7, line="P 2p3/2", be_eV=133.3, source="synthetic"),
    StateName(LI3P, line="P 2p3/2", be_eV=127.4, source="synthetic"),
]
TRUE = {PS4: (132.0, 3000.0), P2S7: (133.3, 1500.0), LI3P: (127.4, 2000.0)}  # calibrated 2p3/2 energy, height (c/s)
TEMPLATE = "P 2p, 3 states"


def _peak(e: np.ndarray, c: float, fwhm: float, area: float) -> np.ndarray:
    s = fwhm / G
    return area / (s * np.sqrt(2 * np.pi)) * np.exp(-0.5 * ((e - c) / s) ** 2)


def _p2p(store: XpsStore, name: str, shift: float, states: tuple[str, ...] = (PS4, P2S7, LI3P), pe: float = 27.0) -> str:
    """C 1s at 284.8 − ``shift`` (so the calibration shift is ``shift``); P 2p doublets (0.86 eV, 2:1, FWHM 0.8 eV) of ``states`` at
    their TRUE calibrated energies − ``shift``; flat 400 c/s, noise σ 20 c/s (a fixed seed per name). Shirley over typed window ends
    with 20 points averaged (the automatic range sits at the noisy side minima: run report 1122c, part 3)."""
    be_c, be_p = axis(296.0, -0.1, 201), axis(142.0, -0.1, 251)
    p = np.zeros_like(be_p)
    for st in states:
        be, h = TRUE[st]
        p += gaussian(be_p, be - shift, 0.8, h) + gaussian(be_p, be - shift + 0.86, 0.8, h / 2)
    p += np.random.default_rng(zlib.crc32(name.encode())).normal(0.0, 20.0, p.size)
    data = build_phi([Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, 284.8 - shift, 1.2, 2e4)),
                      Region("P2p", 15, 142.0, -0.1, 400 + p, pass_energy=pe)], position_name=name)  # fmt: skip
    aid = store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B22").acq_id
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    store.set_background(aid, _key(store, aid), BackgroundSpec(lo_eV=117.1, hi_eV=141.9, avg_points=20))
    return aid


def _key(store: XpsStore, aid: str) -> str:
    return next(r.key for r in store.sample_regions(aid) if r.line == "P 2p")


def _by_state(store: XpsStore, aid: str) -> dict[str, Component]:
    return {c.state: c for c in store.fit_model(aid, _key(store, aid)).components}  # type: ignore[misc]


def _source_template(store: XpsStore, aid: str) -> FitTemplate:
    """Seed the 3 states, link P2S7 4- centre to PS4 3- + 1.30 eV and Li3P's FWHM to PS4 3-, fit, save the template."""
    key = _key(store, aid)
    store.seed_states(aid, key, 0.3)
    c = _by_state(store, aid)
    store.set_center_link(aid, key, c[P2S7].cid, c[PS4].cid, 1.30)
    store.set_fwhm_link(aid, key, c[LI3P].cid, c[PS4].cid)
    assert store.run_fit(aid, key).ok
    return store.save_fit_template(aid, key, TEMPLATE)


# ---------------------------------------------------------------------------------------------------------------- the store


def test_template_with_a_dbe_and_a_fwhm_link_on_three_calibrations(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(LIB_P)
    shifts = {"B22_prist_01": 2.5, "B22_050V_Dch_01": 1.8, "B22_21V_Ch_01": 3.1}
    ids = {n: _p2p(store, n, s) for n, s in shifts.items()}
    t = _source_template(store, ids["B22_prist_01"])
    st = {s.name: s for s in t.states}
    assert (st[P2S7].center_link, st[P2S7].center_offset, st[P2S7].window_eV) == (PS4, 1.30, 0.3)  # by NAME, with its fallback window
    assert st[LI3P].fwhm_link == PS4 and st[PS4].center_link is None and st[PS4].fwhm_link is None
    rows = {r["name"]: r for r in store.apply_template(TEMPLATE, list(ids.values()), prune=True)}
    for name, aid in ids.items():
        r = rows[name]
        assert r["fitted"] and r["kept"] == [PS4, P2S7, LI3P] and r["dropped"] == [], r
        c = _by_state(store, aid)
        assert c[P2S7].center_ref == c[PS4].cid and c[LI3P].fwhm_ref == c[PS4].cid
        assert c[P2S7].center - c[PS4].center == pytest.approx(1.30, abs=1e-9)  # the offset kept exactly, whatever the calibration
        assert c[LI3P].fwhm == c[PS4].fwhm
        shift = store.fit_axis(aid, _key(store, aid))[0]
        assert shift == pytest.approx(shifts[name], abs=0.02)
        for s in (PS4, P2S7, LI3P):  # each centre on its calibrated energy
            assert c[s].center + shift == pytest.approx(TRUE[s][0], abs=0.05), (name, s)


def test_anchor_dropped_as_not_significant_unlinks_its_dependents_and_says_so(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(LIB_P)
    src = _p2p(store, "B22_prist_01", 2.5)
    _source_template(store, src)
    gone = _p2p(store, "B22_21V_Ch_01", 2.0, states=(P2S7, LI3P))  # no PS4 3-: the anchor of both links
    (r,) = store.apply_template(TEMPLATE, [gone], prune=True)
    assert r["fitted"] and [d["name"] for d in r["dropped"]] == [PS4] and r["kept"] == [P2S7, LI3P], r
    note = next(n for n in r["notes"] if n.startswith(f"{PS4} was dropped, so {P2S7} is unlinked"))
    assert "its centre is refitted at its library energy ± 0.3 eV instead of PS4 3- +1.30 eV" in note
    assert any(n.startswith(f"{PS4} was dropped, so {LI3P} is unlinked") and "its FWHM is free" in n for n in r["notes"])
    c = _by_state(store, gone)
    assert c[P2S7].center_ref is None and c[LI3P].fwhm_ref is None
    assert c[P2S7].center + 2.0 == pytest.approx(133.3, abs=0.05)  # refitted at its own energy, inside its window
    assert set(store.not_detected(gone, _key(store, gone))) == {PS4}


def test_anchor_missing_from_the_template_fit_falls_back_to_the_library_energy() -> None:
    e = np.linspace(120.0, 140.0, 401)
    y = _peak(e, 133.3, 0.9, 3000.0) + _peak(e, 127.4, 0.9, 3000.0)
    t = FitTemplate("x", "C 1s", [TemplateState("A"), TemplateState("B", center_link="A", center_offset=1.3, window_eV=0.3),
                                  TemplateState("C", window_eV=0.3)])  # fmt: skip
    model, notes = build_model(t, e, y, 0.0, {"b": 133.3, "c": 127.4})  # A: no library energy, none in the template
    assert [c.state for c in model.components] == ["B", "C"]
    b = model.components[0]
    assert b.center_ref is None and (b.center_min, b.center_max) == (pytest.approx(133.0), pytest.approx(133.6))
    assert any(n.startswith("A: no library energy") for n in notes)
    assert "B: its anchor A is not in this fit, so it is placed at its library energy 133.30 eV ± 0.3 eV instead of A +1.30 eV" in notes


def test_parsimony_judges_the_dependents_before_their_anchor() -> None:
    e = np.linspace(280.0, 295.0, 301)
    y = _peak(e, 285.0, 1.2, 4000.0) + np.random.default_rng(5).normal(0.0, 5.0, e.size)  # only C is present
    t = FitTemplate("x", "C 1s", [TemplateState("A", window_eV=0.3), TemplateState("B", center_link="A", center_offset=1.0, window_eV=0.3),
                                  TemplateState("C", window_eV=0.3)])  # fmt: skip
    model, notes = build_model(t, e, y, 0.0, {"a": 290.0, "b": 291.0, "c": 285.0})
    assert notes == [] and [x.cid for x in link_dependents(model, model.components[0].cid)] == [model.components[1].cid]
    tf = fit_parsimonious(e, y, model)
    assert [d.name for d in tf.dropped] == ["B", "A"]  # the dependent first, then the anchor
    assert [c.state for c in tf.result.model.components] == ["C"] and tf.notes == []  # B had gone: nobody to unlink


def test_area_ratio_link_is_held_exactly_by_name() -> None:
    e = np.linspace(280.0, 295.0, 301)
    y = _peak(e, 285.0, 1.2, 4000.0) + _peak(e, 288.0, 1.2, 2000.0) + np.random.default_rng(2).normal(0.0, 5.0, e.size)
    for k in (0.5, 0.25):  # the true ratio, and one that is not: held either way
        t = FitTemplate("x", "C 1s", [TemplateState("A", window_eV=0.3), TemplateState("B", window_eV=0.3, area_link="A", area_ratio=k)])
        model, _notes = build_model(t, e, y, 0.0, {"a": 285.0, "b": 288.0})
        tf = fit_parsimonious(e, y, model, prune=False)
        a, b = tf.result.model.components
        assert b.area_ref == a.cid and b.area == pytest.approx(k * a.area, rel=1e-12)
        assert describe_links(tf.result.model, b) == {"area": f"→ A ×{k:g}"}
        if k == 0.5:  # the true ratio: the true areas
            assert a.area == pytest.approx(4000.0, rel=0.02) and b.area == pytest.approx(2000.0, rel=0.02)
    src = template_from_model("y", "C 1s", tf.result.model, 0.0)  # model → template: the link by name
    assert (src.states[1].area_link, src.states[1].area_ratio) == ("A", 0.25)


def test_store_link_setters_validate(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(LIB_P)
    aid = _p2p(store, "B22_prist_01", 2.5)
    key = _key(store, aid)
    store.seed_states(aid, key, 0.3)
    c = _by_state(store, aid)
    a, b, li = c[PS4].cid, c[P2S7].cid, c[LI3P].cid
    with pytest.raises(XpsStoreError, match="is not linked"):
        store.set_center_offset(aid, key, b, 1.3)
    store.set_center_link(aid, key, b, a)  # default offset: the current difference
    m = store.fit_model(aid, key)
    assert m.by_id(b).center_offset == pytest.approx(round(c[P2S7].center - c[PS4].center, 3))
    store.set_center_offset(aid, key, b, 1.30)
    m = store.fit_model(aid, key)
    assert m.by_id(b).center == pytest.approx(m.by_id(a).center + 1.30) and describe_links(m, m.by_id(b))["centre"] == "→ PS4 3- +1.30 eV"
    assert (m.by_id(b).center_min, m.by_id(b).center_max) == (c[P2S7].center_min, c[P2S7].center_max)  # the fallback window kept
    with pytest.raises(XpsStoreError, match="follows another component"):
        store.set_center_link(aid, key, li, b)  # b's centre is itself linked
    with pytest.raises(XpsStoreError, match="unlink them first"):
        store.set_center_link(aid, key, a, li)  # others follow a's centre
    with pytest.raises(XpsStoreError, match="within ± 20"):
        store.set_center_offset(aid, key, b, 45.0)
    store.set_center_link(aid, key, li, "locked")
    assert store.fit_model(aid, key).by_id(li).fix_center and describe_links(store.fit_model(aid, key), store.fit_model(aid, key).by_id(li)) == {"centre": "locked"}
    store.set_center_link(aid, key, b, "free")
    m = store.fit_model(aid, key)
    assert m.by_id(b).center_ref is None and m.by_id(b).center == pytest.approx(m.by_id(a).center + 1.30)
    with pytest.raises(XpsStoreError, match="positive"):
        store.set_area_link(aid, key, li, a, -1.0)
    store.set_area_link(aid, key, li, a, 0.5)
    m = store.fit_model(aid, key)
    assert m.by_id(li).area == pytest.approx(0.5 * m.by_id(a).area) and m.by_id(li).ratio == 0.5  # the doublet's partner ratio untouched
    store.set_area_ratio(aid, key, li, 0.7)
    assert store.fit_model(aid, key).by_id(li).area_ratio == 0.7
    store.set_area_link(aid, key, li, None)
    assert store.fit_model(aid, key).by_id(li).area_ref is None


def test_apply_writes_only_into_the_active_analysis_and_refuses_mixed_pe(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    store.save_state_names(LIB_P)
    src = _p2p(store, "B22_prist_01", 2.5)
    _source_template(store, src)
    tgt = _p2p(store, "B22_050V_Dch_01", 1.8)
    store.seed_states(tgt, _key(store, tgt), 0.3, chosen=[LI3P])  # the Default (★) analysis: one component
    before = store.analysis_state(tgt, "A1")["fits"]
    store.duplicate_analysis(tgt, name="Template try")  # opened: the active analysis
    plan = store.plan_template(TEMPLATE, [tgt])
    assert plan[0]["ok"] and plan[0]["analysis"] == "Template try"  # no ★: not the primary one
    assert store.apply_template(TEMPLATE, [tgt])[0]["fitted"]
    assert len(store.fit_model(tgt, _key(store, tgt)).components) == 3
    assert store.analysis_state(tgt, "A1")["fits"] == before  # the primary analysis is unchanged
    other = _p2p(store, "B22_x_01", 2.5, pe=55.0)
    assert store.sample_regions(other)[0].pass_energy_eV == 55.0 or store.sample_regions(other)[1].pass_energy_eV == 55.0
    row = store.plan_template(TEMPLATE, [other])[0]
    assert not row["ok"] and "pass energies are not mixed" in row["reason"]
    t = store.fit_template(TEMPLATE)
    t.name, t.pass_energy_eV = "no PE", None  # a template without a pass energy: refuses ticked samples of two PEs
    store._write_templates([*store.list_fit_templates(), t])
    with pytest.raises(XpsStoreError, match="different pass energies"):
        store.plan_template("no PE", [src, other])


# ---------------------------------------------------------------------------------------------------------------- the UI


def test_step3_table_shows_and_edits_centre_and_area_links(app: KabalApp) -> None:  # noqa: F811

    store = XpsStore(app.catalog)
    store.save_state_names(LIB_P)
    aid = _p2p(store, "B22_prist_01", 2.5)
    app.experiment_view.ticked_xps = lambda: [aid]
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.select_region_label("P 2p")
    sec.steps.value = "③ Fit"
    sec._draw()
    fs = sec.fit_step
    fs.seed_btn.clicks += 1
    t = fs.table.value
    assert list(t.columns) == TABLE_COLUMNS and list(t["Centre link"]) == ["free"] * 3 and list(t["Area link"]) == ["own"] * 3
    assert fs.table.editors["Centre link"]["values"] == ["free", "locked", "→ PS4 3-", "→ P2S7 4-", "→ Li3P"]
    # round 1122d: nine columns by default, the constraint columns behind "Constraints ▸" (the same button hides them again);
    # round 1122f: Line stays hidden in a one-line region
    assert fs.table.hidden_columns == [*CONSTRAINT_COLUMNS, "Line"] and fs.constraints_btn.name == "Constraints ▸"
    assert fs.table.layout == "fit_columns"
    fs.constraints_btn.clicks += 1
    assert fs.table.hidden_columns == ["Line"] and fs.constraints_btn.name == "Constraints ▾" and fs.show_constraints
    fs.constraints_btn.clicks += 1
    assert fs.table.hidden_columns == [*CONSTRAINT_COLUMNS, "Line"] and fs.constraints_btn.name == "Constraints ▸"
    row = {s: i for i, s in enumerate(t["State"])}
    fs.on_table_edit("Centre link", row[P2S7], "→ PS4 3-")
    fs.on_table_edit("ΔBE (eV)", row[P2S7], "1.30")
    fs.on_table_edit("Area link", row[LI3P], "→ PS4 3-")
    fs.on_table_edit("Area k", row[LI3P], "0.25")
    fs.on_table_edit("FWHM link", row[LI3P], store.fit_model(aid, _key(store, aid)).components[row[PS4]].name)
    t = fs.table.value
    assert t.iloc[row[P2S7]]["Centre link"] == "→ PS4 3- +1.30 eV" and t.iloc[row[P2S7]]["ΔBE (eV)"] == 1.3
    assert "→ PS4 3- +1.30 eV" in t.iloc[row[P2S7]]["Status"]
    assert t.iloc[row[LI3P]]["Area link"] == "→ PS4 3- ×0.25" and t.iloc[row[LI3P]]["Area k"] == 0.25
    m = store.fit_model(aid, _key(store, aid))
    assert fs.link_hover(m.components[row[P2S7]]) == "centre → PS4 3- +1.30 eV"
    assert fs.link_hover(m.components[row[LI3P]]) == "area → PS4 3- ×0.25 · FWHM = PS4 3-"
    with pytest.raises(XpsStoreError, match="No other component"):
        fs.on_table_edit("Centre link", row[PS4], "→ PS4 3-")  # itself
    fs.fit_btn.clicks += 1
    fig = sec.plot.object  # the hover of each component carries its links
    hovers = [tr.hovertemplate for tr in fig.data if tr.name and tr.name.startswith(P2S7)]
    assert hovers and "centre → PS4 3- +1.30 eV" in hovers[0]
    box = fs.templates
    box.name_input.value = TEMPLATE
    box.save_btn.clicks += 1
    assert "→ PS4 3- +1.30 eV" in box.summary.object and "area = 0.25 × PS4 3-" in box.summary.object  # the contents table


# ------------------------------------------------------------------------------------------------- round 1122d: Status and "at limit"


def _model() -> FitModel:
    a = Component("c1", "P 2p #1", 129.5, fwhm=0.8, area=4000.0, state=PS4)
    b = Component("c2", "P 2p #2", 127.7, fwhm=0.8, area=1000.0, state=P2S7, center_ref="c1", center_offset=-1.8, fix_fwhm=True)
    c = Component("c3", "P 2p #3", 125.0, fwhm=0.8, area=1000.0, state=LI3P, area_ref="c1", area_ratio=0.25)
    d = Component("c4", "P 2p #4", 131.0, fwhm=1.5, area=500.0, fwhm_min=0.5, fwhm_max=1.5)
    return FitModel([a, b, c, d])


def test_table_columns_default_nine_then_constraints() -> None:
    # round 1122f: "Line" after State (hidden in a one-line region, so nine show), "Peak type" last among the constraints
    assert COMPACT_COLUMNS == ["Name", "State", "Line", "Centre (eV)", "FWHM (eV)", "% Lor.", "Area", "± 1σ", "Doublet", "Status"]
    assert TABLE_COLUMNS == [*COMPACT_COLUMNS, *CONSTRAINT_COLUMNS] and len(CONSTRAINT_COLUMNS) == 10
    assert CONSTRAINT_COLUMNS[-1] == "Peak type"


def test_status_short_line_for_link_lock_ratio_at_limit_and_not_significant() -> None:
    m = _model()
    a, b, c, d = m.components
    assert status_parts(m, b, [], False) == (["→ PS4 3- −1.80 eV", "FWHM locked"], [])
    assert status_parts(m, c, [], False) == (["area = 0.25 × PS4 3-"], [])
    assert status_parts(m, d, ["FWHM max"], False) == (["free"], ["FWHM at limit ⚠"])
    assert status_parts(m, a, ["centre min"], False) == (["free"], ["centre at limit ⚠"])
    assert status_parts(m, a, [], True) == ([], ["not significant"])
    cell = status_cell(m, d, 0.0, FitLimits(), 120.0, 140.0, ["FWHM max"], False)
    assert "free · <span class='kabal-xps-fit-at-limit'" in cell and "color:#b45309" in cell  # amber
    assert "FWHM: free between 0.5 and 1.5 eV (this component)" in cell and "At limit: FWHM max" in cell  # the hover
    cell = status_cell(m, a, 0.0, FitLimits(), 120.0, 140.0, [], True)
    assert "kabal-xps-fit-not-sig" in cell and "color:#b45309" in cell


def test_at_limit_within_one_millielectronvolt() -> None:
    """A free FWHM within 0.001 eV of its min or max, or a centre on its window edge, is "at limit"; 0.002 eV inside is not."""
    m = _model()
    d = m.components[3]
    lo, hi = 120.0, 140.0
    assert components_at_limit(m, lo, hi, FitLimits()).get("c4") == ["FWHM max"]
    d.fwhm = 1.5 - 0.0009
    assert components_at_limit(m, lo, hi, FitLimits()).get("c4") == ["FWHM max"]
    d.fwhm = 1.5 - 0.002
    assert "c4" not in components_at_limit(m, lo, hi, FitLimits())
    d.fwhm, d.fwhm_min, d.fwhm_max = 0.5, None, None  # the project's 0.5 eV minimum
    assert components_at_limit(m, lo, hi, FitLimits()).get("c4") == ["FWHM min"]
    d.fwhm, d.center_min, d.center_max = 1.0, 130.7, 131.3
    d.center = 131.3
    assert components_at_limit(m, lo, hi, FitLimits()).get("c4") == ["centre max"]
    d.center = 131.298
    assert "c4" not in components_at_limit(m, lo, hi, FitLimits())
