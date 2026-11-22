"""2026-11-21 (third round): XPS workflow tools on synthetic files with known answers.

* This region: each copy of a line says what was done on it ("· ✓ fitted" / "· background"); Quantify names the copy it uses;
* Acquisition details (per file / region);
* Apply automatic Shirley to all regions;
* Seed from chemical states; Apply this fit model to ticked samples;
* the asymmetric line shape (LA).
"""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.fit import Component, FitModel, fit_region
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.state_seed import centre_warnings, seed_model, transfer_model
from kabal.core.xps.states import StateName
from kabal.storage.xps import XpsStore
from kabal.ui.app import KabalApp
from tests.test_xps_chemical_states import _fit, _sample
from tests.test_xps_ui import _by_name, app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import c1s_survey_spectrum

# ---------------------------------------------------------------------------------------------------------------- copies


def test_copy_status_says_fitted_background_or_nothing(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    s2p = next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")
    c1s = next(r.key for r in store.sample_regions(aid) if r.line == "C 1s")
    assert store.copy_status(aid, s2p) == "" and store.copy_status(aid, c1s) == ""
    store.set_background(aid, c1s, BackgroundSpec())
    assert store.copy_status(aid, c1s) == "background"
    _fit(store, aid)
    assert store.copy_status(aid, s2p) == "fitted"
    store.set_background(aid, s2p, BackgroundSpec(method="linear"))  # the fit no longer matches its background
    assert store.copy_status(aid, s2p) == "fit outdated"


def test_this_region_marks_each_copy_and_quantify_names_the_copy_used(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    dup = store.add_acquisition(parse_phi_bytes(two, "Ronal_01_7_12_B25_prist_01.spe"), two, batch="B25")
    store.set_background(first, f"{dup.acq_id}:2", BackgroundSpec())
    app._open_xps(first)
    sec = app.experiment_view._xps
    sec.select_region_label("C 1s")
    assert list(sec.source_select.options) == [
        f"C 1s from file {first} · PE 27 eV", f"C 1s from file {dup.acq_id} · PE 27 eV · background",
    ]  # fmt: skip
    assert "Quantify uses the copy chosen" in sec.source_note.object
    q = {r["line"]: r for r in store.quantify(first)["lines"]}
    assert q["C 1s"]["copies"] == 2 and q["C 1s"]["copy"] == f"file {first} · PE 27 eV"
    sec.source_select.value = f"{dup.acq_id}:2"
    q = {r["line"]: r for r in store.quantify(first)["lines"]}
    assert q["C 1s"]["key"] == f"{dup.acq_id}:2" and q["C 1s"]["copy"] == f"file {dup.acq_id} · PE 27 eV"
    quant = sec.quant_step
    quant.refresh()
    assert f"C 1s from file {dup.acq_id} · PE 27 eV (of 2)" in quant.sample_note.object


# ---------------------------------------------------------------------------------------------------------------- acquisition details


def test_acquisition_details_one_row_per_file_and_region(app: KabalApp) -> None:  # noqa: F811
    from kabal.ui.xps_details import ADVICE

    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    dup = store.add_acquisition(parse_phi_bytes(two, "Ronal_01_7_12_B25_prist_01.spe"), two, batch="B25")
    rows = store.acquisition_details(first)
    regs = store.sample_regions(first)
    assert len(rows) == len(regs) and {r["key"] for r in rows} == {r.key for r in regs}
    c1s = [r for r in rows if r["line"] == "C 1s"]
    assert [r["file"] for r in c1s] == [first, dup.acq_id] and [r["in_use"] for r in c1s] == [True, False]
    for r in rows:
        reg = next(x for x in regs if x.key == r["key"])
        assert r["pass_energy"] == reg.pass_energy_eV and r["step"] == abs(reg.step_eV) and r["points"] == reg.n_points
        assert r["be_hi"] == max(reg.start_eV, reg.end_eV) and r["be_lo"] == min(reg.start_eV, reg.end_eV)
        assert r["time"] is None  # the PHI header has a date only
    app._open_xps(first)
    sec = app.experiment_view._xps
    assert not sec.details.is_open and sec.details.table.object == ""  # closed by default, built when opened
    sec.details.toggle.clicks += 1
    assert sec.details.is_open and sec.details.table.object.count("kabal-xps-details-row") == len(rows)
    assert ADVICE in sec.details.table.object and "not decoded" in sec.details.table.object


# ---------------------------------------------------------------------------------------------------------------- automatic Shirley


def test_apply_automatic_shirley_to_all_regions(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    keys = {r.line: r.key for r in store.sample_regions(aid)}
    store.set_background(aid, keys["C 1s"], BackgroundSpec(method="linear", lo_eV=280.0, hi_eV=290.0))
    store.set_background(aid, keys["S 2p"], BackgroundSpec(split_eV=158.0))
    assert store.custom_backgrounds(aid) == [keys["C 1s"]]  # a split alone is not a custom range
    results = dict(store.apply_auto_shirley(aid))
    assert set(results) == {keys["C 1s"], keys["S 2p"]} and all(m == "" for m in results.values()), results
    for line, key in keys.items():
        spec = store.background_spec(aid, key)
        assert (spec.method, spec.lo_eV, spec.hi_eV) == ("shirley", None, None)
        assert spec.split_eV == (158.0 if line == "S 2p" else None)  # the typed split is kept
    # each region over its own automatic range (the side minima of its own peak)
    ranges = {line: (store.background_result(aid, k).lo_eV, store.background_result(aid, k).hi_eV) for line, k in keys.items()}
    assert 276 <= ranges["C 1s"][0] < 282.3 < ranges["C 1s"][1] <= 296 and 155 <= ranges["S 2p"][0] < 160.5 < ranges["S 2p"][1] <= 175
    assert all(store.background_result(aid, k).lo_auto and store.background_result(aid, k).hi_auto for k in keys.values())


def test_the_card_asks_before_replacing_backgrounds_the_user_set(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    keys = {r.line: r.key for r in store.sample_regions(aid)}
    _fit(store, aid)
    store.set_background(aid, keys["C 1s"], BackgroundSpec(method="linear"))
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.bg_all.clicks += 1
    assert sec.bg_all_go.visible and "Replace the backgrounds you set on C 1s" in sec.bg_all_note.object
    assert store.background_spec(aid, keys["C 1s"]).method == "linear"  # nothing changed yet
    sec.bg_all_go.clicks += 1
    assert not sec.bg_all_go.visible and store.background_spec(aid, keys["C 1s"]).method == "shirley"
    assert "Automatic Shirley set on 2 regions" in sec.bg_all_note.object


# ---------------------------------------------------------------------------------------------------------------- seed from states

#: the synthetic S 2p (``_sample``): 2p3/2 at 160.5 and 162.8 eV as measured; C 1s at 282.3 eV moved to 284.8 eV: shift +2.5 eV
LIBRARY = [
    StateName("Li2S", line="S 2p", be_eV=163.0, source="synthetic"),  # 160.5 + 2.5
    StateName("PS4", line="S 2p", be_eV=165.2, source="synthetic"),  # 0.1 eV from the peak at 162.8 + 2.5
    StateName("P-S-P", line="S 2p", be_eV=166.8, source="synthetic"),  # no peak there
    StateName("Sulfate", line="S 2p", be_eV=190.0, source="synthetic"),  # outside the window
    StateName("Li2CO3", line="C 1s", be_eV=290.0, source="synthetic"),  # another line
]


def _seeded_sample(store: XpsStore) -> tuple[str, str]:
    aid = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    store.save_state_names(LIBRARY)
    return aid, next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")


def test_seed_model_known_answer() -> None:
    e = np.linspace(155.0, 175.0, 201)
    y = np.exp(-0.5 * ((e - 160.5) / 0.6) ** 2) * 1000.0
    seeded = seed_model(e, y, "S 2p", LIBRARY, 2.5, None, 0.3)
    comps = seeded.model.components
    assert [c.name for c in comps] == ["Li2S", "PS4", "P-S-P"] and [c.state for c in comps] == ["Li2S", "PS4", "P-S-P"]
    assert [round(c.center, 6) for c in comps] == [160.5, 162.7, 164.3]  # library energy − shift
    assert all(c.center_min == pytest.approx(c.center - 0.3) and c.center_max == pytest.approx(c.center + 0.3) for c in comps)
    assert comps[0].fwhm == pytest.approx(2.3548 * 0.6, abs=0.05)  # the measured width of the main peak
    assert seeded.skipped == ["Sulfate (190 eV) lies outside the fitted range (157.5–177.5 eV)"]
    # the bound holds in the fit: a centre seeded 1 eV off may move at most the window
    far = seed_model(e, y, "S 2p", [StateName("X", line="S 2p", be_eV=164.0, source="s")], 2.5, None, 0.3).model
    res = fit_region(e, y, far)
    assert res.model.components[0].center == pytest.approx(161.5 - 0.3, abs=1e-6)  # stopped at its bound, not at the peak
    assert centre_warnings(res.model, "S 2p", [StateName("X", line="S 2p", be_eV=164.2, source="s")], 2.5, 0.3) == [
        "X: named X but centred 0.5 eV away from its library energy (164.2 eV)"
    ]


def test_seed_from_states_fits_and_flags_without_removing(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid, key = _seeded_sample(store)
    res, skipped = store.seed_from_states(aid, key, 0.3)
    assert res.ok and skipped and "Sulfate" in skipped[0]
    model = store.fit_model(aid, key)
    assert [c.name for c in model.components] == ["Li2S", "PS4", "P-S-P"]  # nothing removed
    assert all(c.doublet for c in model.components)  # S 2p is a doublet line
    centres = {c.name: c.center + 2.5 for c in model.components}
    assert centres["Li2S"] == pytest.approx(163.0, abs=0.05) and centres["PS4"] == pytest.approx(165.3, abs=0.05)
    assert all(abs(centres[r.name] - r.be_eV) <= 0.3 + 1e-6 for r in LIBRARY[:3])
    pspc = next(c for c in model.components if c.name == "P-S-P")
    assert pspc.cid in res.not_significant  # no peak at 166.8 eV: flagged
    shares = {s.state: s.fraction for s in store.region_shares(aid, key)[0]}
    assert shares["Li2S"] / shares["PS4"] == pytest.approx(2.0, rel=0.05)  # the known 2 : 1


def test_far_named_component_is_flagged_in_amber(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid, key = _seeded_sample(store)
    _fit(store, aid, names=("Li2S", "P-S-P"))  # the second doublet (165.3 eV calibrated) named P-S-P: library 166.8 eV
    assert store.centre_warnings(aid, key, 0.3) == ["S 2p #2: named P-S-P but centred 1.5 eV away from its library energy (166.8 eV)"]
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.select_region_label("S 2p")
    sec.steps.value = "③ Fit"
    sec._draw()
    assert "named P-S-P but centred 1.5 eV away" in sec.fit_step.warn_line.object  # round 1122g: amber, under Fit quality
    sec.fit_step.seed_btn.clicks += 1  # components exist: asks first
    assert sec.fit_step.detect_ask.visible and "Seed from chemical states replaces the 2 components" in sec.fit_step.detect_ask_text.object
    sec.fit_step.detect_replace.clicks += 1
    assert [c.name for c in store.fit_model(aid, key).components] == ["Li2S", "PS4", "P-S-P"]
    assert "Not significant (flagged in the table, kept): P-S-P" in sec.fit_step.last_seed_note
    assert "not significant" in sec.fit_step.table.value.iloc[2]["Status"] and "Centre: free within ± 0.3 eV" in sec.fit_step.table.value.iloc[0]["Status"]  # hover, since 1122d


# ---------------------------------------------------------------------------------------------------------------- one model for a series


def test_transfer_model_keeps_calibrated_centres_constraints_and_names() -> None:
    src = FitModel([
        Component("c1", "S 2p #1", 160.5, 1.2, area=600.0, state="Li2S"),
        Component("c2", "S 2p #2", 162.8, 1.2, area=300.0, state="PS4", fwhm_ref="c1", area_ref="c1", area_ratio=0.5),
        Component("c3", "S 2p #3", 164.0, 1.0, area=50.0, fix_center=True),
    ])  # fmt: skip
    e = np.linspace(150.0, 170.0, 201)
    y = np.full(e.shape, 9.5)  # integrated area 190 = 950 / 5
    out = transfer_model(src, 2.5, e, y, 2.7, 0.3)
    a, b, c = out.components
    assert [x.name for x in out.components] == ["S 2p #1", "S 2p #2", "S 2p #3"] and [a.state, b.state] == ["Li2S", "PS4"]
    assert a.center == pytest.approx(160.3) and b.center == pytest.approx(162.6)  # same calibrated energy: 163.0, 165.3
    assert (a.center_min, a.center_max) == (pytest.approx(160.0), pytest.approx(160.6))
    assert c.fix_center and c.center_min is None  # a fixed centre stays fixed, unbounded
    assert (b.fwhm_ref, b.area_ref, b.area_ratio) == ("c1", "c1", 0.5)  # links kept
    assert a.area == pytest.approx(120.0) and c.area == pytest.approx(10.0)  # × 190 / 950
    assert src.components[0].center == 160.5  # the source is untouched


def test_apply_fit_model_to_ticked_samples(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    src = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    other = _sample(store, "B21_100V_Dch_01", "discharged", 1.00)
    shifted = _sample(store, "B21_21V_Ch_01", "charged", 2.10)
    nos = _sample(store, "B21_noS_01", "charged", 2.50, s2p=False)
    for aid in (src, other, shifted, nos):
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    store.set_calibration(shifted, Calibration("c1s", reference_eV=285.0))  # another shift: its stored centres differ by 0.2 eV
    _fit(store, src)
    key = next(r.key for r in store.sample_regions(src) if r.line == "S 2p")
    plan = {r["name"]: r for r in store.plan_fit_transfer(src, key, [src, other, shifted, nos])}
    assert set(plan) == {"B21_100V_Dch_01", "B21_21V_Ch_01", "B21_noS_01"}  # the source itself left out
    assert plan["B21_noS_01"]["reason"] == "no S 2p region" and not plan["B21_noS_01"]["ok"]
    assert plan["B21_100V_Dch_01"]["ok"] and not plan["B21_100V_Dch_01"]["replaces"]
    rows = {r["name"]: r for r in store.apply_fit_model(src, key, [other, shifted, nos], 0.3)}
    assert rows["B21_100V_Dch_01"]["fitted"] and rows["B21_21V_Ch_01"]["fitted"] and not rows["B21_noS_01"]["fitted"]
    src_cal = {c.state: c.center + store.fit_axis(src, key)[0] for c in store.fit_model(src, key).components}
    for tid in (other, shifted):
        tkey = next(r.key for r in store.sample_regions(tid) if r.line == "S 2p")
        model = store.fit_model(tid, tkey)
        assert [c.state for c in model.components] == ["Li2S", "PS4"] and all(c.doublet for c in model.components)
        shift = store.fit_axis(tid, tkey)[0]
        assert all(abs(c.center + shift - src_cal[c.state]) <= 0.3 + 1e-6 for c in model.components)
        shares = {s.state: s.fraction for s in store.region_shares(tid, tkey)[0]}
        assert shares["Li2S"] / shares["PS4"] == pytest.approx(2.0, rel=0.05)
    assert store.fit_axis(shifted, key)[0] != store.fit_axis(src, key)[0]


def test_apply_fit_model_only_in_compare(app: KabalApp) -> None:  # noqa: F811
    """Round 1122g: "Apply this fit model to ticked samples" left the Experiment view (step ③ has no transfer box); Compare keeps it."""
    store = XpsStore(app.catalog)
    src = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    other = _sample(store, "B21_100V_Dch_01", "discharged", 1.00)
    for aid in (src, other):
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    _fit(store, src)
    app.experiment_view.ticked_xps = lambda: [src, other]
    app._open_xps(src)
    sec = app.experiment_view._xps
    sec.select_region_label("S 2p")
    assert not hasattr(sec.fit_step, "transfer")
    assert "Apply this fit model" not in str([getattr(o, "object", "") for o in sec.fit_step.help_panes()])
    # Compare: the model of the sample chosen in "Model from", for the Compare region
    xc = app.compare_view._xps
    xc.samples.options = {"B21_050V_Dch_01 (x)": src, "B21_100V_Dch_01 (y)": other}
    xc.samples.value = [src, other]
    xc._fill_lines()
    xc.line.value = "S 2p"
    assert xc.fit_src.value == src
    store_, s, key, ticked = xc._transfer_ctx()
    assert (s, ticked) == (src, [src, other]) and store_.region_line(s, key) == "S 2p"
    xc.transfer.preview_btn.clicks += 1
    assert "no components yet" in xc.transfer.table.object and "B21_100V_Dch_01" in xc.transfer.table.object
    xc.transfer.apply_btn.clicks += 1
    assert "Model applied and refitted in 1 sample" in xc.transfer.table.object
    tkey = next(r.key for r in store.sample_regions(other) if r.line == "S 2p")
    assert [c.state for c in store.fit_model(other, tkey).components] == ["Li2S", "PS4"]


# ---------------------------------------------------------------------------------------------------------------- Bars | Lines


def test_compare_chart_selector_is_stored_in_the_spec(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    ids = [_sample(store, "B21_050V_Dch_01", "discharged", 0.50), _sample(store, "B21_100V_Dch_01", "discharged", 1.00)]
    for aid in ids:
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
        _fit(store, aid)
    cv = app.compare_view
    xc = cv._xps
    cv.selected_xps_ids = list(ids)
    xc.plot_type = "XPS chemical states"
    cv.active_one_plot_type = "XPS chemical states"
    xc._synced_for = None
    xc.ensure_synced()
    xc.line.value = "S 2p"
    assert xc.chart.value == "Bars" and {t.type for t in xc.figure().figure.data} == {"bar"}
    xc.chart.value = "Lines"
    assert xc.display()["chart"] == "lines" and {t.type for t in xc.figure().figure.data} == {"scatter"}
    spec = xc.to_spec()
    assert spec.display["chart"] == "lines"
    xc.chart.value = "Bars"
    xc.apply_spec(spec)
    assert xc.chart.value == "Lines"


# ---------------------------------------------------------------------------------------------------------------- LA line shape


def test_la_shape_area_over_the_documented_range_and_lorentzian_limit() -> None:
    import math

    from kabal.core.xps.lineshapes import LA_AREA_HALF_WIDTH, la_curve

    x = np.linspace(270.0, 300.0, 3001)
    # α = β = 1, m = 0: a Lorentzian of FWHM F, scaled so its integral over E ± 20 F is the area: height = A / (F · atan(40))
    y = la_curve(x, 285.0, 0.8, 1.0, 1.0, 0.0, 1000.0)
    assert float(y.max()) == pytest.approx(1000.0 / (0.8 * math.atan(2 * LA_AREA_HALF_WIDTH)), rel=1e-3)
    for a, b, m in ((0.8, 3.0, 0.0), (0.8, 3.0, 0.5), (1.5, 1.5, 1.0)):
        fine = np.linspace(285.0 - 20 * 0.8, 285.0 + 20 * 0.8, 20001)
        assert float(np.trapezoid(la_curve(fine, 285.0, 0.8, a, b, m, 1000.0), fine)) == pytest.approx(1000.0, rel=2e-3)
    asym = la_curve(x, 285.0, 0.8, 0.8, 3.0, 0.3, 1000.0)
    hi_side = asym[(x > 287.0) & (x < 290.0)].sum()
    lo_side = asym[(x < 283.0) & (x > 280.0)].sum()
    assert hi_side > 5 * lo_side  # α < β: the tail is on the high-binding-energy side
    with pytest.raises(ValueError):
        la_curve(x, 285.0, 0.8, 0.5, 2.0, 0.0, 1.0)  # α = 0.5: the tail would not be integrable


def test_la_fit_recovers_a_synthetic_asymmetric_peak() -> None:
    from kabal.core.xps.lineshapes import la_curve

    rng = np.random.default_rng(7)
    e = np.linspace(280.0, 295.0, 301)
    truth = {"center": 284.4, "fwhm": 0.6, "la_alpha": 0.9, "la_beta": 3.0, "la_m": 0.4, "area": 8000.0}
    y = la_curve(e, truth["center"], truth["fwhm"], truth["la_alpha"], truth["la_beta"], truth["la_m"], truth["area"])
    y = y + rng.normal(0.0, 0.002 * float(y.max()), e.size)
    start = FitModel([Component("c1", "C 1s graphitic", 284.6, 1.0, area=6000.0, shape="la")])
    res = fit_region(e, y, start)
    assert res.ok, res.message
    c = res.model.components[0]
    assert c.center == pytest.approx(truth["center"], abs=0.01) and c.fwhm == pytest.approx(truth["fwhm"], rel=0.05)
    assert c.la_alpha == pytest.approx(truth["la_alpha"], rel=0.05) and c.la_beta == pytest.approx(truth["la_beta"], rel=0.15)
    assert c.la_m == pytest.approx(truth["la_m"], abs=0.05) and c.area == pytest.approx(truth["area"], rel=0.02)
    assert res.metrics["r2"] > 0.999 and "c1.la_alpha" in res.sigma
    gl_fit = fit_region(e, y, FitModel([Component("c1", "C 1s", 284.6, 1.0, area=6000.0)]))
    assert res.metrics["bic"] < gl_fit.metrics["bic"]  # the symmetric GL cannot follow the tail
    fixed = fit_region(e, y, FitModel([Component("c1", "C 1s", 284.6, 1.0, area=6000.0, shape="la", la_alpha=0.9, fix_la_alpha=True)]))
    assert fixed.ok and fixed.model.components[0].la_alpha == 0.9 and "c1.la_alpha" not in fixed.sigma
    # stored models without the LA fields keep their digest
    plain = FitModel([Component("c1", "C 1s", 284.6, 1.0, area=6000.0)])
    d = plain.to_dict()
    for comp in d["components"]:
        for k in ("la_alpha", "la_beta", "la_m", "fix_la_alpha", "fix_la_beta", "fix_la_m", "center_min", "center_max"):
            comp.pop(k)
    assert FitModel.from_dict(d).digest() == plain.digest()


def test_la_shape_in_the_component_details(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    key = next(r.key for r in store.sample_regions(aid) if r.line == "C 1s")
    store.set_fit_model(aid, key, FitModel([Component("c1", "C 1s #1", 282.3, 1.2, area=50000.0)]))
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.select_region_label("C 1s")
    sec.steps.value = "③ Fit"
    sec._draw()
    fs = sec.fit_step
    fs.selected = "c1"
    fs._fill_details()
    assert not fs.la_row.visible and "LA (asymmetric)" in fs.shape.options
    fs.shape.value = "la"
    assert store.fit_model(aid, key).components[0].shape == "la" and fs.la_row.visible
    fs.la_beta.value = 2.5
    fs.fix_la_beta.value = True
    comp = store.fit_model(aid, key).components[0]
    assert comp.la_beta == 2.5 and comp.fix_la_beta
    fs.run_fit()
    comp = store.fit_model(aid, key).components[0]
    assert comp.la_beta == 2.5 and "LA line shape: α" in fs.table.value.iloc[0]["Status"]  # in the Status hover since round 1122d


# ---------------------------------------------------------------------------------------------------------------- step 2 range line


def test_background_line_is_on_the_axis_shown(app: KabalApp) -> None:  # noqa: F811
    """2026-11-22: the step ② line gives the range on the axis shown (calibrated: as the From / To fields), not as measured."""
    from kabal.core.xps.background import compute_background

    store = XpsStore(app.catalog)
    aid = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))  # C 1s at 282.3 eV as measured: shift +2.5 eV
    key = next(r.key for r in store.sample_regions(aid) if r.line == "C 1s")
    bg = store.background_result(aid, key)
    lo, hi = bg.segments[0]
    assert bg.text() == bg.message and f"{lo:.2f}–{hi:.2f} eV" in bg.message
    assert f"{lo + 2.5:.2f}–{hi + 2.5:.2f} eV" in bg.text(2.5)
    be, y = store.key_data(key)
    bad = compute_background(BackgroundSpec(split_eV=200.0), be, y)
    assert not bad.ok and "Split at 202.50 eV" in bad.text(2.5)
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.select_region_label("C 1s")
    sec.steps.value = "② Background"
    sec._draw()
    assert f"{lo + 2.5:.2f}–{hi + 2.5:.2f} eV" in sec.bg_line.object
    assert sec.bg_lo.placeholder == f"auto · {lo + 2.5:.2f}"  # the field and the line agree
