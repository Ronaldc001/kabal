"""2026-11-22: pass-energy safety, on a synthetic sample group with S 2p at PE 27 eV in one file and at PE 55 eV in another.

* default copy = the lowest pass energy (unless chosen in This region; the choice is saved with the named analysis);
* Compare: a "Pass energy" selector; only spectra at that PE (each sample's copy at that PE); samples without it are counted out with
  "no S 2p at PE 27 eV"; hover text = file, PE, step; the mixed-PE banner when copies at different PEs end up in one plot;
* "Apply this fit model" and the line-relative ratios never mix pass energies.
"""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps import analyses as an
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.samples import chosen_regions, default_copy
from kabal.storage.xps import XpsStore
from kabal.ui import xps_compare_render as xr
from kabal.ui.app import KabalApp
from tests.test_xps_chemical_states import _fit
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian


def _file(store: XpsStore, name: str, pe: float, date: str, c1s: bool = True, fname: str | None = None) -> str:
    """One PHI file; at PE 55 eV the counts are doubled (a wider analyser slit: more signal, less resolution)."""
    be_c, be_s = axis(296.0, -0.1, 201), axis(175.0, -0.1, 201)
    k = 2.0 if pe > 30 else 1.0
    s = k * gaussian(be_s, 160.5, 0.6, 6000) + gaussian(be_s, 161.68, 0.6, 3000) + gaussian(be_s, 162.8, 0.6, 3000) + gaussian(be_s, 163.98, 0.6, 1500)
    regions = [Region("S2p", 16, 175.0, -0.1, 500 + s, pass_energy=pe)]
    if c1s:
        regions.insert(0, Region("C1s", 6, 296.0, -0.1, 1000 + k * gaussian(be_c, 282.3, 1.2, 2e4), pass_energy=pe))
    data = build_phi(regions, position_name=name, file_date=date)
    return store.add_acquisition(parse_phi_bytes(data, fname or f"{name}_{pe:g}.spe"), data, batch="B21", state="discharged",
                                 potential_V=0.5).acq_id  # fmt: skip


@pytest.fixture()
def group(app: KabalApp) -> tuple[XpsStore, dict[str, str]]:  # noqa: F811
    store = XpsStore(app.catalog)
    both55 = _file(store, "B21_050V_Dch_01", 55.0, "2026 11 9")  # imported first: PE 55 ...
    _file(store, "B21_050V_Dch_01", 27.0, "2026 11 10")  # ... then PE 27 of the same sample (same name: one entry)
    only55 = _file(store, "B21_100V_Dch_01", 55.0, "2026 11 9")
    only27 = _file(store, "B21_21V_Ch_01", 27.0, "2026 11 9")
    ids = {"both": both55, "only55": only55, "only27": only27}
    for aid in ids.values():
        store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    return store, ids


def _s2p(store: XpsStore, aid: str) -> list:
    return [r for r in store.sample_regions(aid) if r.line == "S 2p"]


def _fit_all(store: XpsStore, aid: str) -> None:
    """Every S 2p copy of a sample fitted (two doublets, Li2S : PS4 = 2 : 1)."""
    from kabal.core.xps.fit import Component, FitModel

    for r in _s2p(store, aid):
        d = store.region_doublet(aid, r.key)
        comps = [Component("a", "S 2p #1", 160.5, 1.4, area=6000.0).apply_doublet(d), Component("b", "S 2p #2", 162.8, 1.4, area=3000.0).apply_doublet(d)]
        comps[0].state, comps[1].state = "Li2S", "PS4"
        store.set_fit_model(aid, r.key, FitModel(comps))
        store.run_fit(aid, r.key)


def test_default_copy_is_the_lowest_pass_energy_and_the_choice_belongs_to_the_analysis(group) -> None:
    store, ids = group
    copies = _s2p(store, ids["both"])
    assert [c.pass_energy_eV for c in copies] == [55.0, 27.0]  # file order: PE 55 first
    assert default_copy(copies).pass_energy_eV == 27.0
    entry = store.require(ids["both"])
    assert chosen_regions(store.sample_regions(ids["both"]), entry.region_choice)["S 2p"].pass_energy_eV == 27.0
    # a choice in This region wins, and is part of the named analysis
    store.set_region_choice(ids["both"], "S 2p", copies[0].key)
    assert store.require(ids["both"]).region_choice == {"S 2p": copies[0].key}
    assert "region_choice" in an.ANALYSIS_KEYS
    store.duplicate_analysis(ids["both"], name="PE 27")  # the copy is active now: its choice starts as the source's
    store.set_region_choice(ids["both"], "S 2p", copies[1].key)
    infos = {i.name: i.analysis_id for i in store.list_analyses(ids["both"])}
    assert store.analysis_state(ids["both"], infos["Default"])["region_choice"] == {"S 2p": copies[0].key}
    assert store.analysis_state(ids["both"], infos["PE 27"])["region_choice"] == {"S 2p": copies[1].key}


def test_compare_shows_only_one_pass_energy_and_counts_the_others_out(group) -> None:
    store, ids = group
    samples = list(ids.values())
    assert xr.pe_options(store, samples, "S 2p") == [(27.0, 2), (55.0, 2)]
    assert xr.default_pe(xr.pe_options(store, samples, "S 2p")) == 27.0  # a tie: the lowest
    fig, notes = xr.figure_regions(store, {"samples": samples, "line": "S 2p", "pass_energy": 27.0}, {}, stacked=False)
    assert len(fig.data) == 2 and notes[0] == "2 of 3 samples"
    assert "Skipped B21_100V_Dch_01: no S 2p at PE 27 eV" in notes
    assert not any(n.startswith("Mixed pass energies") for n in notes)
    hover = " ".join(t.hovertemplate for t in fig.data)
    assert "B21_050V_Dch_01_27.spe · PE 27 eV · step 0.1 eV" in hover and "PE 55" not in hover
    # PE 55: the sample with both copies is drawn with its PE 55 copy, although its sample view uses the PE 27 one
    fig55, notes55 = xr.figure_regions(store, {"samples": samples, "line": "S 2p", "pass_energy": 55.0}, {}, stacked=True)
    assert len(fig55.data) == 2 and "Skipped B21_21V_Ch_01: no S 2p at PE 55 eV" in notes55
    assert "B21_050V_Dch_01_55.spe · PE 55 eV" in " ".join(t.hovertemplate for t in fig55.data)


def test_mixed_pass_energies_banner_when_forced(group) -> None:
    store, ids = group
    # a plot saved before 2026-11-22 has no pass energy: each sample's copy in use, here 27 and 55 eV together
    fig, notes = xr.figure_regions(store, {"samples": list(ids.values()), "line": "S 2p"}, {}, stacked=False)
    assert len(fig.data) == 3
    assert notes[0] == "Mixed pass energies in this plot: 27, 55 eV. Shapes and areas are not comparable."
    for aid in ids.values():
        _fit_all(store, aid)
    _fig, shares_notes = xr.figure_shares(store, {"samples": list(ids.values()), "line": "S 2p"}, {})
    assert shares_notes[0].startswith("Mixed pass energies in this plot: 27, 55 eV")
    _fig, one = xr.figure_shares(store, {"samples": list(ids.values()), "line": "S 2p", "pass_energy": 27.0}, {})
    assert not one[0].startswith("Mixed") and "2 of 3 samples" in one


def test_line_relative_ratios_use_the_same_pass_energy(group) -> None:
    store, ids = group
    for aid in ids.values():
        _fit_all(store, aid)
    both = store.require(ids["both"])
    area27, why27 = store.line_area(both.acq_id, "C 1s", 27.0)
    area55, why55 = store.line_area(both.acq_id, "C 1s", 55.0)
    assert area27 and area55 and area27 != area55 and why27 is None and why55 is None
    # a sample without C 1s at PE 55: no ratio, said why
    store27 = store.require(ids["only27"])
    assert store.line_area(store27.acq_id, "C 1s", 55.0) == (None, "no C 1s at PE 55 eV (areas at different pass energies are not compared)")


def test_apply_fit_model_refuses_to_mix_pass_energies(group) -> None:
    store, ids = group
    src = ids["only27"]
    _fit(store, src)
    key = _s2p(store, src)[0].key
    plan = {r["name"]: r for r in store.plan_fit_transfer(src, key, list(ids.values()))}
    assert not plan["B21_100V_Dch_01"]["ok"]
    assert plan["B21_100V_Dch_01"]["reason"] == (
        "no S 2p at PE 27 eV (only 55 eV; the model comes from PE 27 eV and pass energies are not mixed)"
    )
    both = plan["B21_050V_Dch_01"]
    assert both["ok"] and both["pe"] == 27.0 and both["key"] == _s2p(store, ids["both"])[1].key
    # from a PE 55 source, the sample with both copies gets its PE 55 copy (not the PE 27 copy in use)
    src55 = ids["only55"]
    _fit(store, src55)
    plan55 = {r["name"]: r for r in store.plan_fit_transfer(src55, _s2p(store, src55)[0].key, list(ids.values()))}
    assert plan55["B21_050V_Dch_01"]["key"] == _s2p(store, ids["both"])[0].key and plan55["B21_050V_Dch_01"]["pe"] == 55.0
    rows = {r["name"]: r for r in store.apply_fit_model(src55, _s2p(store, src55)[0].key, list(ids.values()))}
    assert rows["B21_050V_Dch_01"]["fitted"] and not rows["B21_21V_Ch_01"]["fitted"]
    assert np.isfinite(rows["B21_050V_Dch_01"]["r2"])


def test_compare_pass_energy_selector(app: KabalApp, group) -> None:  # noqa: F811
    _store, ids = group
    cv = app.compare_view
    xc = cv._xps
    cv.selected_xps_ids = list(ids.values())
    xc.plot_type = cv.active_one_plot_type = "XPS overlay"
    xc._synced_for = None
    xc.ensure_synced()
    xc.line.value = "S 2p"
    assert list(xc.pe.options) == ["27 eV (2 of 3 samples)", "55 eV (2 of 3 samples)"] and xc.pe.value == 27.0
    assert xc.analysis()["pass_energy"] == 27.0
    fig = xc.figure().figure
    assert len(fig.data) == 2 and not xc.pe_banner.visible
    xc.pe.value = 55.0
    assert len(xc.figure().figure.data) == 2 and "no S 2p at PE 55 eV" in xc.notes.object
    spec = xc.to_spec()
    assert spec.analysis["pass_energy"] == 55.0
    old = spec.__class__(**{**spec.__dict__, "analysis": {k: v for k, v in spec.analysis.items() if k != "pass_energy"}})
    xc.apply_spec(old)  # a plot saved before the selector existed: each sample's copy in use
    assert xc.pe.value is None
    xc.figure()
    assert xc.pe_banner.visible and "Mixed pass energies in this plot: 27, 55 eV" in xc.pe_banner.object


def test_choosing_a_copy_back_and_forth_in_this_region(app: KabalApp, group) -> None:  # noqa: F811
    """The copy selector follows each choice (a refresh used to set it back to the copy shown before, so choosing that copy again did
    nothing)."""
    store, ids = group
    copies = _s2p(store, ids["both"])
    app._open_xps(ids["both"])
    sec = app.experiment_view._xps
    sec.select_region_label("S 2p")
    assert sec.current_region == copies[1].key  # the lowest PE by default
    for target in (copies[0], copies[1], copies[0]):
        sec.source_select.value = target.key
        assert sec.current_region == target.key and sec.source_select.value == target.key
        assert store.require(ids["both"]).region_choice["S 2p"] == target.key
