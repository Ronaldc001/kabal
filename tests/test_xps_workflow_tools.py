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
from kabal.core.xps.fit import fit_region
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.state_seed import centre_warnings, seed_model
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
    assert "named P-S-P but centred 1.5 eV away" in sec.fit_step.metrics.object
    sec.fit_step.seed_btn.clicks += 1  # components exist: asks first
    assert sec.fit_step.detect_ask.visible and "Seed from chemical states replaces the 2 components" in sec.fit_step.detect_ask_text.object
    sec.fit_step.detect_replace.clicks += 1
    assert [c.name for c in store.fit_model(aid, key).components] == ["Li2S", "PS4", "P-S-P"]
    assert "Not significant (flagged in the table, kept): P-S-P" in sec.fit_step.last_seed_note
    assert "not significant" in sec.fit_step.table.value.iloc[2]["Status"] and "centre ± 0.3 eV" in sec.fit_step.table.value.iloc[0]["Status"]
