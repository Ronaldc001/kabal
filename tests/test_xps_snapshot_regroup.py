"""User's requests of 2026-11-17 for XPS: ☆ panels render as saved (snapshot + "fit updated since saved · Refresh"), "Regroup XPS entries"
in the Library, and XPS samples chosen with the Library ticks. Synthetic files with known answers."""

from __future__ import annotations

import numpy as np
import pytest

import kabal.core.plotspec as ps
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.regroup import RegroupItem, plan_regroup
from kabal.storage.xps import XpsStore
from kabal.ui import panel_render
from kabal.ui import xps_compare_render as xr
from kabal.ui.app import KabalApp
from tests.test_xps_compare import _named_fit, samples  # noqa: F401  (the fixture is used by name)
from tests.test_xps_profile import profile_bytes
from tests.test_xps_ui import app  # noqa: F401
from tests.xps_fixtures import Region, axis, build_phi, gaussian


def _spec(store: XpsStore, ids: list[str], kind: str, analysis: dict) -> ps.PlotSpec:
    analysis = {**analysis, "samples": ids, "snapshot": xr.capture_snapshot(store, kind, {**analysis, "samples": ids})}
    return ps.PlotSpec(kind=kind, experiments=tuple(ps.ExperimentRef(i, store.require(i).name) for i in ids), analysis=analysis, display={})


def _s2p_peak(trace) -> float:
    return float(np.asarray(trace.x)[int(np.argmax(trace.y))])


# ---------------------------------------------------------------------------------------------------------------- snapshot


def test_a_panel_renders_as_saved_and_offers_refresh_when_the_calibration_changed(samples, app: KabalApp) -> None:  # noqa: F811
    store, ids = samples
    spec = _spec(store, ids, "xps_overlay", {"line": "S 2p", "show": "data", "normalise": "none"})
    assert set(spec.analysis["snapshot"]) == set(ids) and all("shift" in v for v in spec.analysis["snapshot"].values())
    back = ps.parse(ps.to_json(spec))
    assert back.ok and back.spec.analysis["snapshot"] == spec.analysis["snapshot"]  # the snapshot survives the round trip

    first = panel_render.render_spec(back.spec, app.catalog)
    assert not first.snapshot_stale and not first.badges
    saved_peak = _s2p_peak(next(t for t in first.figure.data if t.name.startswith("B21_21V_Ch_01")))

    store.set_calibration(ids[0], Calibration("c1s", reference_eV=285.8))  # the charged sample: +1.0 eV
    again = panel_render.render_spec(back.spec, app.catalog)
    assert again.snapshot_stale and [b.code for b in again.badges] == ["fit_updated"]
    assert "B21_21V_Ch_01" in again.badges[0].detail
    assert _s2p_peak(next(t for t in again.figure.data if t.name.startswith("B21_21V_Ch_01"))) == pytest.approx(saved_peak)  # as saved

    fresh = _spec(store, ids, "xps_overlay", {"line": "S 2p", "show": "data", "normalise": "none"})  # Refresh = capture again
    now = panel_render.render_spec(fresh, app.catalog)
    assert not now.snapshot_stale
    assert _s2p_peak(next(t for t in now.figure.data if t.name.startswith("B21_21V_Ch_01"))) == pytest.approx(saved_peak + 1.0, abs=0.11)


def test_the_shares_of_a_panel_are_the_saved_fit(samples, app: KabalApp) -> None:  # noqa: F811
    store, ids = samples
    _named_fit(store, ids[0], 6000.0, 3000.0)
    spec = _spec(store, ids[:1], "xps_shares", {"line": "S 2p", "x_mode": "samples"})
    saved = {name: f for name, f, _sg in spec.analysis["snapshot"][ids[0]]["shares"]}
    assert set(saved) == {"Li2S", "PS4^3-"} and sum(saved.values()) == pytest.approx(1.0, abs=1e-4)
    _named_fit(store, ids[0], 3000.0, 6000.0)  # the user fits again with the starting areas swapped
    live_now, _ = xr.figure_shares(store, {"samples": ids[:1], "line": "S 2p", "x_mode": "samples"}, {})
    live = next(t for t in live_now.data if t.name == "Li2S").y[0]
    assert abs(live - 100.0 * saved["Li2S"]) > 0.5  # the fit really changed (otherwise this test proves nothing)
    res = panel_render.render_spec(spec, app.catalog)
    assert res.snapshot_stale and res.badges[0].text == "fit updated since saved"
    li = next(t for t in res.figure.data if t.name == "Li2S")
    assert li.y[0] == pytest.approx(100.0 * saved["Li2S"], abs=1e-3)  # still the saved fit; the Compare view follows the current one


def test_a_panel_without_a_snapshot_follows_the_samples(samples, app: KabalApp) -> None:  # noqa: F811
    _store, ids = samples
    spec = ps.PlotSpec(
        kind="xps_overlay", experiments=tuple(ps.ExperimentRef(i, "x") for i in ids), analysis={"samples": ids, "line": "S 2p"}, display={}
    )
    res = panel_render.render_spec(spec, app.catalog)
    assert res.figure is not None and not res.snapshot_stale and not res.badges


# ---------------------------------------------------------------------------------------------------------------- regroup (core)


def test_the_regroup_plan_merges_by_batch_and_name_and_never_decides_a_contradiction() -> None:
    a = RegroupItem("XPS-0001", "B25", "B25_035V_Dch_01", state="discharged", potential_V=0.35)
    b = RegroupItem("XPS-0002", "b25", "b25_035v_dch_01 ", experiment_id="EXP-1")  # same sample: case and spacing ignored
    c = RegroupItem("XPS-0003", "B25", "B25_020V_Dch_02", potential_V=0.2)
    d = RegroupItem("XPS-0004", "B25", "B25_020V_Dch_02", potential_V=0.5)  # contradicts c
    e = RegroupItem("XPS-0005", "B11", "B25_035V_Dch_01")  # another batch: another sample
    plan = plan_regroup([d, e, c, b, a])
    assert [(s.target, s.absorbed) for s in plan.steps] == [("XPS-0001", ("XPS-0002",))]
    assert plan.steps[0].fill == {"experiment_id": "EXP-1"} and plan.n_merged == 1
    assert [k.ids for k in plan.skipped] == [("XPS-0003", "XPS-0004")] and "potential" in plan.skipped[0].reason
    assert plan_regroup([a, e]).steps == []


# ---------------------------------------------------------------------------------------------------------------- regroup (store)


def _surface(store: XpsStore, name: str, group: bool = False) -> str:
    be = axis(175.0, -0.1, 201)
    data = build_phi([Region("S2p", 16, 175.0, -0.1, 500 + gaussian(be, 162.0, 1.0, 6000))], position_name=name)
    return store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B21", group=group).acq_id


def test_regroup_merges_a_profile_and_its_surface_spectra_into_one_entry(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    before = {e.acq_id for e in store.list_acquisitions()}  # the app fixture may hold entries already
    surf = _surface(store, "B21_05V_Dch_02")
    pdata = profile_bytes(position="B21_05V_Dch_02")
    prof = store.add_acquisition(parse_phi_bytes(pdata, "p.pro"), pdata, batch="B21", group=False).acq_id
    store.set_calibration(surf, Calibration("c1s", reference_eV=284.8))
    other = _surface(store, "B21_prist_01")
    assert {e.acq_id for e in store.list_acquisitions()} == before | {surf, prof, other}
    plan = store.regroup_plan()
    assert [(s.target, s.absorbed) for s in plan.steps if s.target == surf] == [(surf, (prof,))] and len(plan.steps) == 1
    store.regroup_entries(plan)
    assert {e.acq_id for e in store.list_acquisitions()} == before | {surf, other}
    assert [m.acq_id for m in store.members(surf)] == [surf, prof]
    assert store.require(surf).calibration.reference == "c1s"  # the target keeps its own settings
    assert store.main_scope(surf) in ("surface", "profile") and store.has_surface(surf) and store.is_profile(surf)
    assert store.regroup_plan().steps == []  # nothing left to merge
    # a plot given the absorbed id shows the entry it joined
    assert [e.acq_id for e in xr.ordered_entries(store, [prof, surf])] == [surf]


def test_regroup_keeps_the_absorbed_entrys_named_analyses_renamed(app: KabalApp) -> None:  # noqa: F811
    """2026-11-21: the merged entry's analyses are kept as “<name> (from <entry>)” with their own state; the target's active and ★
    primary analyses do not change."""
    store = XpsStore(app.catalog)
    surf = _surface(store, "B21_07V_Dch_02")
    pdata = profile_bytes(position="B21_07V_Dch_02")
    prof = store.add_acquisition(parse_phi_bytes(pdata, "p.pro"), pdata, batch="B21", group=False).acq_id
    store.set_calibration(surf, Calibration("c1s", reference_eV=284.8))
    store.set_calibration(prof, Calibration("c1s", reference_eV=285.0))  # the absorbed entry's Default
    store.duplicate_analysis(prof, name="Three doublets")
    store.set_calibration(prof, Calibration("c1s", reference_eV=284.6))  # its second analysis (active)
    prof_name = store.require(prof).name
    before = (store.active_analysis(surf).analysis_id, store.primary_analysis(surf).analysis_id)
    plan = store.regroup_plan()
    store.regroup_entries(next(p for p in [plan] if any(s.target == surf for s in p.steps)))
    infos = store.list_analyses(surf)
    names = [i.name for i in infos]
    assert names == ["Default", f"Default (from {prof_name})", f"Three doublets (from {prof_name})"], names
    assert (store.active_analysis(surf).analysis_id, store.primary_analysis(surf).analysis_id) == before
    assert store.require(surf).calibration.reference_eV == 284.8  # the target's own work is untouched
    by_name = {i.name: i.analysis_id for i in infos}
    assert store.analysis_state(surf, by_name[f"Default (from {prof_name})"])["calibration"]["reference_eV"] == 285.0
    assert store.analysis_state(surf, by_name[f"Three doublets (from {prof_name})"])["calibration"]["reference_eV"] == 284.6


# ---------------------------------------------------------------------------------------------------------------- Library ticks


def test_xps_samples_are_chosen_with_the_library_ticks(samples, app: KabalApp) -> None:  # noqa: F811
    _store, ids = samples
    cv = app.compare_view
    cv.catalog = app.catalog
    sb = app.sidebar
    sb.rebuild_tree()
    assert set(ids) <= set(sb._xps_checkbox_map)  # every XPS row has a Compare tick
    sb.toggle_xps_comparison(ids[1], True)
    sb.toggle_xps_comparison(ids[2], True)
    assert sb.selected_comparison_xps_ids == [ids[1], ids[2]]
    cv.set_selected_xps(sb.selected_comparison_xps_ids)
    assert cv.active_one_plot_type == "XPS overlay" and cv._xps.is_active()  # nothing else ticked: the XPS overlay opens
    assert list(cv._xps.samples.value) == [ids[1], ids[2]] and "2 samples ticked in the Library" in cv._xps.samples_note.object
    assert len(cv._one_plot_pane.object.data) == 2
    sb.toggle_xps_comparison(ids[1], False)
    cv.set_selected_xps(sb.selected_comparison_xps_ids)
    assert list(cv._xps.samples.value) == [ids[2]] and len(cv._one_plot_pane.object.data) == 1
    sb.clear_comparison()
    assert sb.selected_comparison_xps_ids == []
    # a deleted entry leaves the ticks silently
    sb.toggle_xps_comparison(ids[0], True)
    XpsStore(app.catalog).delete_acquisition(ids[0])
    sb.prune_missing()
    assert sb.selected_comparison_xps_ids == []
