"""Phase 14c (non-visual): the card's Fit step: Detect peaks, Add component, table edits (on the axis shown), details (fixed values,
links, doublet), Fit with its quality line, stale results, the project's doublet table, and fits forgotten on detach."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.doublets import FACTORY_DEFAULTS, DoubletDefault
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_fit_step import CONTROL_HELP, TABLE_COLUMNS
from kabal.ui.xps_section import STEPS
from tests.test_xps_ui import _by_name, app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import c1s_survey_spectrum


def _to_fit(app: KabalApp, line: str = "S 2p"):  # noqa: F811
    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.select_region_label(line)
    sec.continue_as_measured()  # ① done; ② is done when the default background computes
    sec.steps.value = STEPS[2]
    assert sec.steps.value == STEPS[2]
    return aid, sec, sec.fit_step


def test_fit_step_is_built_with_one_help_sentence_per_control(app: KabalApp) -> None:  # noqa: F811
    _aid, sec, fs = _to_fit(app)
    assert "Coming in step" not in sec.step_help.object and sec.step_panel.objects == [fs.panel]
    for key in ("detect", "add", "fit", "clear", "doublets"):
        assert CONTROL_HELP[key].split(":")[0] in fs.buttons_help.object
    assert "No components yet" in fs.metrics.object and "Detect peaks" in fs.metrics.object
    fig = sec.plot.object
    assert [d.name for d in fig.data] == ["Data − background"]  # the subtracted data only, before any component


def test_detect_then_edit_then_fit(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    fs.detect_btn.clicks += 1
    model, result, stale = store.fit_record(aid, key)
    assert result is not None and not stale and len(model.components) == 1  # one doublet (the fixture's S 2p at 159.5 eV)
    c = model.components[0]
    assert c.doublet and c.splitting == 1.18 and c.center == pytest.approx(159.5, abs=0.02)
    assert list(fs.table.value.columns) == TABLE_COLUMNS and fs.table.value.iloc[0]["Name"] == "S 2p #1"
    assert "Δ 1.18 eV · 2:1" in fs.table.value.iloc[0]["Doublet"]
    assert "R² " in fs.metrics.object and "Abbe" in fs.metrics.object and "weighted for counting noise" in fs.metrics.object
    names = [d.name for d in sec.plot.object.data]
    assert names == [
        "Data − background", "S 2p #1 (2p3/2 + 2p1/2)", "Envelope", "Expected noise ±2σ (upper)", "Expected noise ±2σ", "Residual"
    ]  # fmt: skip
    # the residual strip carries the expected noise band: ±2σ of the weighted fit's counting noise, point by point
    _e, _y, sig = store.fit_data(aid, key)
    upper, lower = sec.plot.object.data[3], sec.plot.object.data[4]
    assert np.asarray(upper.y, dtype=float) == pytest.approx(2 * sig) and np.asarray(lower.y, dtype=float) == pytest.approx(-2 * sig)
    assert lower.fill == "tonexty" and upper.yaxis == lower.yaxis == sec.plot.object.data[5].yaxis == "y2"
    assert sec.residual_help.visible and "A good fit: residual inside the band, no pattern, χ²/dof ≈ 1." in sec.residual_help.object
    # an edit in the table (on the axis shown) makes the result stale; Fit refreshes it
    fs.on_table_edit("Centre (eV)", 0, "159.0")
    model, _result, stale = store.fit_record(aid, key)
    assert stale and model.components[0].center == pytest.approx(159.0)
    assert "Not fitted since the last change" in fs.metrics.object and "not fitted since the last change" in sec.plot.object.layout.title.text
    with pytest.raises(XpsStoreError):
        fs.on_table_edit("FWHM (eV)", 0, "-1")
    sec._safe(lambda: fs.on_table_edit("FWHM (eV)", 0, "abc"))  # refused with a message, nothing stored
    assert store.fit_model(aid, key).components[0].fwhm == pytest.approx(model.components[0].fwhm)
    fs.fit_btn.clicks += 1
    model, result, stale = store.fit_record(aid, key)
    assert not stale and model.components[0].center == pytest.approx(159.5, abs=0.02)


def test_centres_are_typed_on_the_calibrated_axis(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app)
    sec.steps.value = STEPS[0]
    sec.ref_select.value = "c1s"  # C 1s at 282 -> 284.8: +2.8 eV
    sec.steps.value = STEPS[2]
    fs.detect_btn.clicks += 1
    assert fs.table.value.iloc[0]["Centre (eV)"] == pytest.approx(159.5 + 2.8, abs=0.02)
    with pytest.raises(XpsStoreError, match="needs a name"):
        fs.on_table_edit("Name", 0, "  ")
    fs.on_table_edit("Centre (eV)", 0, "162.0")
    assert XpsStore(app.catalog).fit_model(aid, sec.current_region).components[0].center == pytest.approx(162.0 - 2.8, abs=1e-6)


def test_add_component_details_links_and_remove(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    fs.add_btn.clicks += 1
    fs.add_btn.clicks += 1  # a second one, where the first leaves signal unexplained (forced: the data hold one doublet)
    model = store.fit_model(aid, key)
    assert [c.name for c in model.components] == ["S 2p #1", "S 2p #2"] and fs.selected == "c2"
    assert fs.details.visible and "S 2p #2" in fs.detail_title.object
    # links: FWHM of #2 = #1; centre of #2 follows #1 with the current offset
    fs.fwhm_ref.value = "S 2p #1"
    fs.center_ref.value = "S 2p #1"
    m = store.fit_model(aid, key)
    c1, c2 = m.components
    assert c2.fwhm_ref == "c1" and c2.center_ref == "c1" and c2.center_offset == pytest.approx(round(c2.center - c1.center, 3))
    # round 1122d: with two components, #2 = #1 is one FWHM for the whole region, shown "FWHM shared" (the hover names the link)
    assert "→ S 2p #1" in fs.table.value.iloc[1]["Status"] and "FWHM shared" in fs.table.value.iloc[1]["Status"]
    fs.center_offset.value = 2.0
    assert store.fit_model(aid, key).components[1].center_offset == 2.0
    # keep fixed, and the doublet switch
    fs.fix_area.value = True
    assert store.fit_model(aid, key).components[1].fix_area and "area fixed" in fs.table.value.iloc[1]["Status"]
    fs.doublet.value = False
    assert not store.fit_model(aid, key).components[1].doublet
    # removing #1 frees the values linked to it
    fs.table.selection = [0]
    fs.remove_btn.clicks += 1
    m = store.fit_model(aid, key)
    assert [c.name for c in m.components] == ["S 2p #2"] and m.components[0].center_ref is None and m.components[0].fwhm_ref is None
    # round 1122g: the row's trash icon removed #1 above through the details header; Undo brings it back
    fs.undo.undo_btn.clicks += 1
    assert [c.name for c in store.fit_model(aid, key).components] == ["S 2p #1", "S 2p #2"]
    # ⋯ ▸ Remove all components asks first (red confirm), then clears; Undo is offered again
    fs.more_menu.clicked = "clear"
    assert fs.clear_ask.visible and "Remove all 2 components" in fs.clear_ask_text.object
    fs.clear_btn.clicks += 1
    assert store.fit_model(aid, key).components == [] and fs.table.value.empty and not fs.clear_ask.visible and fs.undo.panel.visible


def test_a_singlet_line_cannot_become_a_doublet_without_a_table_row(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app, "C 1s")
    fs.detect_btn.clicks += 1
    comp = XpsStore(app.catalog).fit_model(aid, sec.current_region).components[0]
    assert not comp.doublet and comp.name == "C 1s #1"
    fs.doublet.value = True  # refused with a message (no C 1s row in the doublet table); the switch shows the stored value again
    assert fs.doublet.value is False and not XpsStore(app.catalog).fit_model(aid, sec.current_region).components[0].doublet
    with pytest.raises(XpsStoreError, match="C 1s is an s level"):  # round 1122g (B e): says why and what to do
        fs._loading = True
        fs.doublet.value = True
        fs._loading = False
        fs._apply_details()


def test_the_doublet_table_is_a_project_setting(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    assert store.list_line_defaults() == list(FACTORY_DEFAULTS)
    fs.doublets_btn.clicks += 1
    assert fs.doublet_popover.visible and list(fs.doublet_table.value["Line"]) == ["S 2p", "P 2p", "Cl 2p", "V 2p", "Ti 2p"]
    df = fs.doublet_table.value.copy()
    df.loc[0, "Splitting"] = 1.2
    fs.doublet_table.value = df
    fs.doublet_save.clicks += 1
    assert store.region_doublet(aid, sec.current_region) == DoubletDefault("S 2p", 1.2, source=FACTORY_DEFAULTS[0].source)
    fs.detect_btn.clicks += 1
    assert store.fit_model(aid, sec.current_region).components[0].splitting == 1.2
    df.loc[0, "Min (eV)"] = 1.5  # min without max: refused
    fs.doublet_table.value = df
    with pytest.raises(XpsStoreError, match="both bounds"):
        fs.save_doublet_table()
    fs.doublet_reset.clicks += 1
    assert store.list_line_defaults() == list(FACTORY_DEFAULTS)


def test_no_background_means_no_fit_and_says_where_to_go(app: KabalApp) -> None:  # noqa: F811
    from kabal.core.xps.background import BackgroundSpec

    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    store.set_background(aid, sec.current_region, BackgroundSpec("shirley", lo_eV=170.0, hi_eV=170.2))  # too few points
    sec._draw()
    assert "No background to fit on" in fs.metrics.object and "step ②" in fs.metrics.object
    with pytest.raises(XpsStoreError, match="No background"):
        fs.detect()


def test_detaching_a_file_drops_the_fits_of_its_regions(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    dup = store.add_acquisition(parse_phi_bytes(two, "Ronal_01_7_12_B25_prist_01.spe"), two, batch="B25")
    store.detect_fit(first, f"{dup.acq_id}:2")
    store.detect_fit(first, f"{first}:3")
    assert set(store.require(first).sample_settings["fits"]) == {f"{dup.acq_id}:2", f"{first}:3"}
    store.detach_file(dup.acq_id)
    assert set(store.require(first).sample_settings["fits"]) == {f"{first}:3"}
    assert np.isfinite(store.fit_record(first, f"{first}:3")[1]["metrics"]["r2"])


def test_fwhm_limits_are_a_project_setting_and_outdate_older_fits(app: KabalApp) -> None:  # noqa: F811
    from kabal.core.xps.fit import FitLimits

    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    assert store.fit_limits() == FitLimits() and (fs.fwhm_min.value, fs.fwhm_max.value) == (0.5, 6.0)
    fs.detect_btn.clicks += 1
    assert store.fit_status(aid, sec.current_region)[2] is None
    fs.fwhm_min.value = 0.6
    assert store.fit_limits() == FitLimits(0.6, 6.0)
    assert store.fit_status(aid, sec.current_region)[2] == "the FWHM limits changed" and "FWHM limits changed" in fs.metrics.object
    fs.fwhm_max.value = 0.2  # below the smallest: refused, the inputs show the stored limits again
    assert store.fit_limits() == FitLimits(0.6, 6.0) and fs.fwhm_max.value == 6.0
    fs.fit_btn.clicks += 1
    assert store.fit_status(aid, sec.current_region)[2] is None


def test_detect_keeps_the_models_it_tried_and_the_user_can_pick_one(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    fs.detect_btn.clicks += 1
    cands = store.fit_candidates(aid, key)
    assert cands and cands[0]["n"] == 1 and cands[0]["in_use"] and fs.models_box.visible
    assert fs.models.value.startswith("1 doublet · BIC ") and "kept: a peak stands out and the BIC is lower" in fs.models.value
    assert "BIC " in fs.metrics.object
    # a model with one more doublet where no peak stands out: its ΔBIC is information only, never selectable (answer of 2026-11-17)
    assert len(cands) == 2 and cands[1]["info_only"] and fs.models.options == [fs.models.value]
    assert "ΔBIC" in fs.models_info.object and "information only" in fs.models_info.object and "Place peak" in fs.models_info.object
    with pytest.raises(XpsStoreError, match="information only"):
        store.use_candidate(aid, key, 2)
    assert len(store.fit_model(aid, key).components) == 1
    with pytest.raises(XpsStoreError, match="No detected model with 7"):
        store.use_candidate(aid, key, 7)
    fs.fit_btn.clicks += 1  # a plain fit keeps the models tried
    assert len(store.fit_candidates(aid, key)) == len(cands)
    from kabal.core.xps.background import BackgroundSpec

    store.set_background(aid, key, BackgroundSpec("linear"))  # another background: the models tried no longer apply
    assert store.fit_candidates(aid, key) == []


def test_fits_follow_the_calibration_and_warn_when_uncalibrated(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    assert store.fit_axis(aid) == (0.0, store.fit_axis(aid)[1]) and "not calibrated" in store.fit_axis(aid)[1]
    fs.detect_btn.clicks += 1
    # round 1122g: warnings are amber lines under the Fit quality card (``warn_line``), the statistics inside the card
    assert "not calibrated" in fs.warn_line.object and "step ① Calibrate" in fs.warn_line.object
    measured = store.fit_model(aid, key).components[0].center
    assert fs.table.value.iloc[0]["Centre (eV)"] == pytest.approx(measured, abs=1e-3)
    sec.steps.value = STEPS[0]
    sec.ref_select.value = "c1s"  # C 1s at 282 -> 284.8: +2.8 eV
    sec.steps.value = STEPS[2]
    _model, _result, why = store.fit_status(aid, key)
    assert why == "the calibration changed: the centres moved by +2.800 eV with it"
    assert "calibration changed" in fs.metrics.object and "not calibrated" not in fs.warn_line.object
    assert fs.table.value.iloc[0]["Centre (eV)"] == pytest.approx(measured + 2.8, abs=0.01)  # the centre moved with the axis
    assert store.fit_candidates(aid, key) == []  # the models tried were on the old axis
    fs.fit_btn.clicks += 1
    assert store.fit_status(aid, key)[2] is None and store._fit_record(aid, key)["shift_eV"] == pytest.approx(2.8, abs=0.01)


def test_chemical_state_names_are_a_project_list_given_to_components(app: KabalApp) -> None:  # noqa: F811
    import pandas as pd

    from kabal.core.xps.states import StateName

    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    assert store.list_state_names() == [] and "Chemical states…" in fs.buttons_help.object
    fs.states_btn.clicks += 1
    assert fs.state_popover.visible and fs.state_table.value.empty
    fs.state_add.clicks += 1
    fs.state_add.clicks += 1
    cols = ["Name", "Line", "Group", "BE (eV)", "Source", "Note"]
    fs.state_table.value = pd.DataFrame(
        [["PS4^3-", "", "", "", "", "my reference"], ["  Li2S ", None, None, None, None, None], ["", "", "", "", "", ""]],
        columns=cols, dtype=object,
    )
    fs.state_save.clicks += 1
    assert store.list_state_names() == [StateName("PS4^3-", "my reference"), StateName("Li2S", "")]
    fs.detect_btn.clicks += 1
    assert fs.table.editors["State"] == {"type": "list", "values": ["", "PS4^3-", "Li2S"]}
    cid = store.fit_model(aid, key).components[0].cid
    fs.on_table_edit("State", 0, "PS4^3-")
    model, result, stale = store.fit_record(aid, key)
    assert model.components[0].state == "PS4^3-" and not stale  # a label: the fit stays current
    assert result["model"]["components"][0]["state"] == "PS4^3-" and fs.table.value.iloc[0]["State"] == "PS4^3-"
    assert fs.state_select.value == "PS4^3-"
    fs.state_select.value = "Li2S"  # the details panel gives the same choice
    assert store.fit_model(aid, key).components[0].state == "Li2S"
    with pytest.raises(XpsStoreError, match="not in the chemical-state list"):
        store.set_component_state(aid, key, cid, "Ti–O")
    with pytest.raises(XpsStoreError, match="'Li2S' \\(1 component\\)"):  # in use: cannot be removed
        store.save_state_names([StateName("PS4^3-")])
    with pytest.raises(XpsStoreError, match="twice"):
        store.save_state_names([StateName("Li2S"), StateName("li2s")])
    assert store.state_name_usage() == {"Li2S": 1}
    fs.on_table_edit("State", 0, "")
    assert store.fit_model(aid, key).components[0].state is None
    store.save_state_names([StateName("PS4^3-")])
    assert [s.name for s in store.list_state_names()] == ["PS4^3-"]


def test_state_names_do_not_change_the_fit_digest_and_14c_fits_stay_current() -> None:
    import hashlib
    import json

    from kabal.core.xps.fit import Component, FitModel

    m = FitModel([Component("c1", "S 2p #1", 160.0, 0.9, 30.0, 100.0)])
    named = FitModel([Component("c1", "S 2p #1", 160.0, 0.9, 30.0, 100.0, state="Li2S")])
    assert m.digest() == named.digest()
    old_fields = {"state", "splitting_source", "center_min", "center_max", "la_alpha", "la_beta", "la_m", "fix_la_alpha", "fix_la_beta",
                  "fix_la_m", "fwhm_min", "fwhm_max", "fwhm_bounds_typed", "line", "peak_kind", "line_by_hand"}  # a 14c-1 record has none
    comps = [{k: v for k, v in c.to_dict().items() if k not in old_fields} for c in m.components]
    legacy = hashlib.sha256(json.dumps({"components": comps, "engine": "14c-1"}, sort_keys=True).encode()).hexdigest()[:16]
    assert m.matches_digest(legacy) and not m.matches_digest("0" * 16)


def test_detect_again_asks_first_and_keeps_the_names(app: KabalApp) -> None:  # noqa: F811
    from kabal.core.xps.states import StateName

    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    store.save_state_names([StateName("Li2S")])
    fs.detect_btn.clicks += 1  # no components yet: no question
    assert not fs.detect_ask.visible and len(store.fit_model(aid, key).components) == 1
    fs.on_table_edit("State", 0, "Li2S")
    fs.on_table_edit("Name", 0, "main sulfide")
    fs.detect_btn.clicks += 1  # now it asks
    assert fs.detect_ask.visible and "replaces the 1 component" in fs.detect_ask_text.object and "0.3 eV" in fs.detect_ask_text.object
    fs.detect_cancel.clicks += 1
    assert not fs.detect_ask.visible and store.fit_model(aid, key).components[0].name == "main sulfide"
    fs.detect_btn.clicks += 1
    fs.detect_replace.clicks += 1
    c = store.fit_model(aid, key).components[0]
    assert not fs.detect_ask.visible and c.state == "Li2S" and c.name == "main sulfide"  # same place: the names moved
    assert all(m["result"]["model"]["components"][0]["state"] == "Li2S" for m in store.fit_candidates(aid, key))


def test_transfer_names_matches_by_centre_within_0p3_ev() -> None:
    from kabal.core.xps.fit import Component, transfer_names

    old = [Component("c1", "S 2p #1", 160.0, state="Li2S"), Component("c2", "bridging S", 161.5), Component("c3", "S 2p #3", 163.0, state="x")]
    new = [Component("c1", "S 2p #1", 161.7), Component("c2", "S 2p #2", 160.25), Component("c3", "S 2p #3", 163.5)]
    assert transfer_names(old, new, "S 2p") == 2
    assert (new[1].state, new[0].name, new[0].state) == ("Li2S", "bridging S", None)
    assert new[2].state is None and new[2].name == "S 2p #3"  # 0.5 eV away: not matched, the name is dropped


def test_weak_signal_and_place_peak(app: KabalApp) -> None:  # noqa: F811
    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    fs.weak.value = True
    fs.detect_btn.clicks += 1
    n0 = len(store.fit_model(aid, key).components)
    assert n0 >= 1 and "weighted for counting noise" in fs.metrics.object and "χ²/dof" in fs.metrics.object
    fs.on_plot_click({"points": [{"x": 165.0}]})  # Place peak is off: a click does nothing
    assert len(store.fit_model(aid, key).components) == n0
    fs.place_btn.value = True
    assert fs.place_btn.name == "Click on the plot…"
    fs.on_plot_click({"points": [{"x": 163.0}]})  # the axis shown is as measured here
    model, result, stale = store.fit_record(aid, key)
    assert len(model.components) == n0 + 1 and any(abs(c.center - 163.0) < 1.5 for c in model.components)
    assert result is not None and not stale and not fs.place_btn.value and fs.place_btn.name == "Place peak"
    fs.place_btn.value = True
    with pytest.raises(XpsStoreError, match="outside the fit range"):
        fs.place_at(120.0)


def test_survey_peaks_are_labelled_and_the_library_suggests_names(app: KabalApp) -> None:  # noqa: F811
    from kabal.core.xps.states import StateName

    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    sec.steps.value = STEPS[0]
    sec.select_region_label("Survey")
    names = [d.name for d in sec.plot.object.data]
    assert "Peak labels" in names and sec.survey_note.visible and "srdata.nist.gov/xps" in sec.survey_note.object
    labels = next(d for d in sec.plot.object.data if d.name == "Peak labels")
    assert "C 1s" in list(labels.text)  # the fixture's C 1s peak sits inside its C 1s region
    assert any("in your C 1s region" in h for h in labels.customdata)
    sec.select_region_label("S 2p")
    assert not sec.survey_note.visible
    sec.steps.value = STEPS[2]
    fs.detect_btn.clicks += 1
    centre = store.fit_model(aid, sec.current_region).components[0].center  # uncalibrated: shift 0
    store.save_state_names([StateName("Li2S-test", line="S 2p", be_eV=round(centre + 0.2, 3), source="test value")])
    sec._draw()
    assert "Suggested: <b>Li2S-test</b>" in fs.suggest_text.object and "Δ -0.20 eV" in fs.suggest_text.object
    assert fs.suggest_use.visible
    fs.suggest_use.clicks += 1
    assert store.fit_model(aid, sec.current_region).components[0].state == "Li2S-test" and not fs.suggest_use.visible
    fs.states_btn.clicks += 1
    assert list(fs.state_table.value.columns) == ["Name", "Line", "Group", "BE (eV)", "Source", "Note"]
    assert "srdata.nist.gov/xps" in fs.nist_link.object


def test_fix_splitting_from_another_fit_records_the_source(app: KabalApp) -> None:  # noqa: F811
    """Answer of 2026-11-17: a weak region's doublets take the splitting fitted on another sample (151 Ti 2p ← 149 Ti 2p)."""
    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    other = _by_name(app, "B25_035V_Dch_01")
    key_first = next(r.key for r in store.sample_regions(first) if r.line == "S 2p")
    store.detect_fit(first, key_first)
    fitted = store.fit_model(first, key_first).components[0].splitting
    app._open_xps(other)
    sec = app.experiment_view._xps
    sec.select_region_label("S 2p")
    sec.continue_as_measured()
    sec.steps.value = STEPS[2]
    fs = sec.fit_step
    fs.detect_btn.clicks += 1
    key = sec.current_region
    srcs = store.splitting_sources(other, key)
    assert srcs and srcs[0]["value"] == pytest.approx(fitted) and "B25_prist_01" in srcs[0]["label"]
    assert fs.split_row.visible and next(iter(fs.split_from.options)) == srcs[0]["label"]
    fs.split_from.value = srcs[0]["label"]
    store.save_line_defaults([])  # (the value must not come from the table)
    fs.split_fix.clicks += 1
    c = store.fit_model(other, key).components[0]
    assert c.splitting == pytest.approx(fitted) and c.splitting_min is None and "B25_prist_01" in c.splitting_source
    assert store.fit_status(other, key)[2] == "the components changed"
    assert "fixed from B25_prist_01" in fs.doublet_info.object and "(from another fit)" in fs.table.value.iloc[0]["Doublet"]
    fs.fit_btn.clicks += 1
    assert store.fit_model(other, key).components[0].splitting == pytest.approx(fitted)  # fixed: the fit keeps it
    with pytest.raises(XpsStoreError, match="positive"):
        store.fix_splitting(other, key, -1.0, "x")
    store.reset_line_defaults()
    fs.split_table.clicks += 1
    assert store.fit_model(other, key).components[0].splitting_source is None


def test_identification_shows_on_hover_of_region_and_fit_plots(app: KabalApp) -> None:  # noqa: F811
    _aid, sec, fs = _to_fit(app)
    fs.detect_btn.clicks += 1
    data = sec.plot.object.data[0]
    assert data.name == "Data − background" and "%{customdata}" in data.hovertemplate
    assert len(data.customdata) == len(data.x) and "in your S 2p region" in data.customdata[0]
    sec.steps.value = STEPS[0]
    sec.select_region_label("Survey")
    trace = sec.plot.object.data[0]
    assert "%{customdata}" in trace.hovertemplate and len(trace.customdata) == len(trace.x)
    assert any("element-level candidate (± several eV)" in h for h in trace.customdata)
