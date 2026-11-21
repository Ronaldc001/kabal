"""Named XPS analyses (the user's request of 2026-11-21; schema v20, ``core.xps.analyses``): several analyses per sample, each with its
own calibration, backgrounds, fits (components, constraints, chemical-state names) and quantification choices; one ★ primary used by
Compare and the Dashboard unless a panel names another one; the v19 -> v20 migration keeps the current results as "Default"."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from kabal.core.xps import analyses as an
from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.states import StateName
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui import xps_compare_render as xr
from tests.test_xps_compare import _named_fit, _sample


@pytest.fixture()
def store(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "an.batdb")
    try:
        st = XpsStore(CatalogManager(db))
        st.save_state_names([StateName(n) for n in ("Li2S", "PS4^3-", "polysulfide")])
        yield st
    finally:
        db.close()


def _s2p(store: XpsStore, aid: str) -> str:
    return next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")


def _everything(store: XpsStore, aid: str) -> dict:
    """What an analysis shows in each step: calibration, background, fit (with names) and quantification."""
    key = _s2p(store, aid)
    q = store.quantify(aid)
    shares, _ = store.region_shares(aid, key)
    return {
        "calibration": store.require(aid).calibration.to_json(),
        "background": store.background_spec(aid, key).to_json(),
        "fit": [(c.name, c.state) for c in store.fit_model(aid, key).components],
        "shares": [(s.state, round(s.fraction, 6)) for s in shares],
        "excluded": q["excluded_lines"],
        "areas": [(r["line"], None if r["area"] is None else round(r["area"], 3)) for r in q["lines"]],
    }


# ---------------------------------------------------------------------------------------------------------- core (pure dicts)


def test_a_sample_without_analyses_has_one_default_and_names_are_unique() -> None:
    reg = an.registry({})
    assert [i["name"] for i in reg["items"]] == ["Default"] and reg["active"] == reg["primary"] == "A1"
    sample, cal, new_id = an.add({"backgrounds": {"k": 1}}, {"reference": "c1s", "reference_eV": 284.8}, "Two doublets")
    assert new_id == "A2" and an.registry(sample)["active"] == "A2" and "backgrounds" not in sample and cal == {"reference": "none"}
    with pytest.raises(an.AnalysisError, match="already has an analysis named"):
        an.add(sample, cal, "  two   DOUBLETS ")
    with pytest.raises(an.AnalysisError, match="Type a name"):
        an.rename(sample, "A1", "   ")
    with pytest.raises(an.AnalysisError, match="at least one"):
        an.delete({}, None, "A1")


# ---------------------------------------------------------------------------------------------------------- the store


def test_duplicate_is_independent_and_switching_restores_every_step(store: XpsStore) -> None:
    aid = _sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1)
    key = _s2p(store, aid)
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    store.set_background(aid, key, BackgroundSpec(method="linear"))
    _named_fit(store, aid, 6000.0, 3000.0)
    store.set_line_included(aid, "C 1s", False)
    default = _everything(store, aid)
    assert default["fit"] == [("S 2p #1", "Li2S"), ("S 2p #2", "PS4^3-")] and default["excluded"] == ["C 1s"]

    copy_id = store.duplicate_analysis(aid)
    assert [(i.name, i.active, i.primary) for i in store.list_analyses(aid)] == [("Default", False, True), ("Default (copy)", True, False)]
    assert _everything(store, aid) == default  # a copy starts identical ...
    # ... and is independent: change every step of the copy
    store.set_calibration(aid, Calibration("c1s", reference_eV=285.0))
    store.set_background(aid, key, BackgroundSpec(method="shirley"))
    store.set_component_state(aid, key, store.fit_model(aid, key).components[0].cid, "polysulfide")
    store.set_line_included(aid, "C 1s", True)
    changed = _everything(store, aid)
    assert changed != default and changed["fit"][0] == ("S 2p #1", "polysulfide") and changed["excluded"] == []

    store.switch_analysis(aid, "A1")  # back to Default: every step as it was
    assert _everything(store, aid) == default
    store.switch_analysis(aid, copy_id)  # and the copy kept its own
    assert _everything(store, aid) == changed

    # a new analysis starts empty: as measured, default background, no fit, every line included
    store.new_analysis(aid, "Three doublets")
    empty = _everything(store, aid)
    assert Calibration.from_json(empty["calibration"]).reference == "none" and empty["fit"] == [] and empty["excluded"] == []
    assert json.loads(empty["background"])["method"] == BackgroundSpec().method


def test_primary_rename_delete_and_the_projection_used_by_compare(store: XpsStore) -> None:
    aid = _sample(store, "B21_prist_01", 160.5, 282.0, "pristine", None)
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    second = store.duplicate_analysis(aid, name="Shifted")
    store.set_calibration(aid, Calibration("c1s", reference_eV=285.2))
    # the card works on "Shifted"; Compare (primary) still sees Default, a panel naming "Shifted" sees it
    primary = XpsStore(store.catalog, analysis=an.PRIMARY)
    named = XpsStore(store.catalog, analysis="shifted")
    assert primary.require(aid).calibration.reference_eV == 284.8
    assert named.require(aid).calibration.reference_eV == 285.2
    assert XpsStore(store.catalog, analysis="no such").require(aid).calibration.reference_eV == 284.8  # unknown name: the primary
    # a write through the projection lands in that analysis, never in the working one
    primary.set_calibration(aid, Calibration("c1s", reference_eV=284.6))
    assert store.require(aid).calibration.reference_eV == 285.2
    assert primary.require(aid).calibration.reference_eV == 284.6
    store.switch_analysis(aid, "A1")
    assert store.require(aid).calibration.reference_eV == 284.6
    # ★ and rename
    store.set_primary_analysis(aid, second)
    store.rename_analysis(aid, second, "C 1s at 285.2")
    assert [(i.name, i.primary) for i in store.list_analyses(aid)] == [("Default", False), ("C 1s at 285.2", True)]
    assert XpsStore(store.catalog, analysis=an.PRIMARY).require(aid).calibration.reference_eV == 285.2
    with pytest.raises(XpsStoreError, match="already has an analysis named"):
        store.rename_analysis(aid, "A1", "c 1s at 285.2")
    # deleting the active analysis opens the primary; deleting the primary makes the active one primary
    store.delete_analysis(aid, "A1")
    assert [(i.name, i.active, i.primary) for i in store.list_analyses(aid)] == [("C 1s at 285.2", True, True)]
    assert store.require(aid).calibration.reference_eV == 285.2
    with pytest.raises(XpsStoreError, match="at least one"):
        store.delete_analysis(aid, second)


def test_compare_figures_follow_the_analysis_they_are_given(store: XpsStore) -> None:
    ids = [_sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1), _sample(store, "B21_prist_01", 160.5, 282.0, "pristine", None)]
    for i in ids:
        _named_fit(store, i, 6000.0, 3000.0)
    store.duplicate_analysis(ids[0], name="Renamed states")
    key = _s2p(store, ids[0])
    for c in store.fit_model(ids[0], key).components:
        store.set_component_state(ids[0], key, c.cid, "polysulfide")
    a = {"samples": ids, "line": "S 2p", "x_mode": "samples"}
    prim, _ = xr.figure_shares(XpsStore(store.catalog, analysis=an.PRIMARY), a, {})
    named, _ = xr.figure_shares(XpsStore(store.catalog, analysis="Renamed states"), a, {})
    assert {t.name for t in prim.data} == {"Li2S", "PS4^3-"}
    assert "polysulfide" in {t.name for t in named.data}


def test_export_analysis_has_parameters_and_results(store: XpsStore) -> None:
    aid = _sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1)
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    _named_fit(store, aid, 6000.0, 3000.0)
    out = store.export_analysis(aid)
    j = out["json"]
    assert j["analysis"] == "Default" and j["primary"] and j["sample"] == "B21_21V_Ch_01" and "284.8 eV" in j["calibration"]
    assert j["state"]["calibration"]["reference"] == "c1s" and "fits" in j["state"]
    json.dumps(j)  # JSON-ready
    assert {c["state"] for c in out["components"]} == {"Li2S", "PS4^3-"} and all("position" in c or "center" in c for c in out["components"])
    assert {r["line"] for r in out["quantification"]} == {"C 1s", "S 2p"}
    assert {s["state"] for s in out["species"]} >= {"Li2S", "PS4^3-"}


# ---------------------------------------------------------------------------------------------------------- the migration


def test_v19_project_migrates_with_its_current_results_as_default(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    db = ProjectDatabase.create_new(path)
    st = XpsStore(CatalogManager(db))
    aid = _sample(st, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1)
    st.set_calibration(aid, Calibration("c1s", reference_eV=284.8))
    _named_fit(st, aid, 6000.0, 3000.0)
    before = _everything(st, aid)
    db.close()
    # make it a v19 project: no registry stored
    con = duckdb.connect(str(path))
    meta = json.loads(con.execute("SELECT meta_json FROM xps_acquisitions WHERE acq_id = ?", [aid]).fetchone()[0])
    meta.get("sample", {}).pop("analyses", None)
    con.execute("UPDATE xps_acquisitions SET meta_json = ? WHERE acq_id = ?", [json.dumps(meta), aid])
    con.execute("UPDATE app_meta SET value='19' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()
    db = ProjectDatabase.open(path)
    try:
        assert CURRENT_SCHEMA_VERSION == 20 and "migrated to schema v20" in (db.migration_message or "")
        assert list(tmp_path.glob("*.bak*")), "the automatic backup was not made"
        st = XpsStore(CatalogManager(db))
        stored = st._raw_entry(aid).sample_settings["analyses"]
        assert stored == {"items": [{"id": "A1", "name": "Default", "state": None}], "active": "A1", "primary": "A1"}
        assert _everything(st, aid) == before  # the current results are kept as they were
        assert _everything(XpsStore(st.catalog, analysis=an.PRIMARY), aid) == before
    finally:
        db.close()


# ---------------------------------------------------------------------------------------------------------- the card and Compare


def test_the_card_bar_creates_switches_renames_and_deletes(tmp_path: Path) -> None:
    import io
    import zipfile

    from kabal.ui import figure_cache
    from kabal.ui.app import KabalApp

    figure_cache.clear()
    db_path = tmp_path / "card.batdb"
    db = ProjectDatabase.create_new(db_path)
    st = XpsStore(CatalogManager(db))
    aid = _sample(st, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1)
    db.close()
    app = KabalApp(initial_db_path=db_path)
    app._open_xps(aid)
    sec = app.experiment_view._xps
    bar = sec.analysis_bar
    assert list(bar.select.options) == ["★ Default"] and bar.delete_btn.disabled and bar.primary_btn.disabled
    sec.ref_select.value = "c1s"  # calibrate the Default analysis in the card
    store = XpsStore(app.catalog)
    assert store.require(aid).calibration.reference == "c1s"
    # ⧉ Duplicate: the copy is shown, Default stays primary
    bar.dup_btn.clicks += 1
    assert list(bar.select.options) == ["★ Default", "Default (copy)"] and bar.select.value == "A2"
    assert not bar.primary_btn.disabled and not bar.delete_btn.disabled
    # + New: an empty analysis, the card shows it as measured
    bar.new_btn.clicks += 1
    assert bar.name_box.visible
    bar.name_input.value = "As measured"
    bar.name_ok.clicks += 1
    assert not bar.name_box.visible and bar.select.value == "A3" and sec.ref_select.value == "none"
    # switching back restores the calibration in the card's controls
    bar.select.value = "A1"
    assert sec.ref_select.value == "c1s" and store.require(aid).calibration.reference == "c1s"
    # ✎ Rename and ★ Primary
    bar.select.value = "A3"
    bar.rename_btn.clicks += 1
    bar.name_input.value = "Raw"
    bar.name_ok.clicks += 1
    bar.primary_btn.clicks += 1
    assert list(bar.select.options) == ["Default", "Default (copy)", "★ Raw"]
    # ⤓ Export analysis: a .zip with the parameters (JSON) and the results (CSV)
    data = bar._export_payload().getvalue()
    names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
    assert names == {"analysis.json", "components.csv", "quantification_lines.csv", "chemical_states.csv"}
    assert json.loads(zipfile.ZipFile(io.BytesIO(data)).read("analysis.json"))["analysis"] == "Raw"
    # 🗑 Delete asks for "yes"
    bar.delete_btn.clicks += 1
    assert bar.delete_box.visible and "Raw" in bar.delete_note.object
    bar.delete_ok.clicks += 1  # nothing typed: refused
    assert len(store.list_analyses(aid)) == 3
    bar.delete_confirm.value = "yes"
    bar.delete_ok.clicks += 1
    assert [i.name for i in store.list_analyses(aid)] == ["Default", "Default (copy)"]
    assert store.primary_analysis(aid).name == store.active_analysis(aid).name  # the analysis then shown became primary


def test_compare_uses_the_primary_unless_a_name_is_chosen_and_the_spec_keeps_it(store: XpsStore) -> None:
    from types import SimpleNamespace

    from kabal.ui.xps_compare import PRIMARY_LABEL, XpsCompare

    ids = [_sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1), _sample(store, "B21_prist_01", 160.5, 282.0, "pristine", None)]
    for i in ids:
        store.set_calibration(i, Calibration("c1s", reference_eV=284.8))
    store.duplicate_analysis(ids[0], name="Shifted")
    store.set_calibration(ids[0], Calibration("c1s", reference_eV=285.8))  # the card shows "Shifted"
    host = SimpleNamespace(catalog=store.catalog, selected_experiment_ids=[], selected_xps_ids=ids, active_one_plot_type="XPS overlay",
                           refresh=lambda: None, _one_plot_selector=None)  # fmt: skip
    x = XpsCompare(host)
    x.ensure_synced()
    assert list(x.analysis_sel.options) == [PRIMARY_LABEL, "Default (all)", "Shifted (1 of 2)"] and x.analysis_sel.value == ""
    assert x.store.require(ids[0]).calibration.reference_eV == 284.8  # primary (Default), not the card's "Shifted"
    x.analysis_sel.value = "Shifted"
    assert x.store.require(ids[0]).calibration.reference_eV == 285.8
    spec = x.to_spec()
    assert spec.analysis["xps_analysis"] == "Shifted"
    from kabal.core import plotspec as ps

    back = ps.parse(ps.to_json(spec))
    assert back.ok and back.spec.analysis["xps_analysis"] == "Shifted"
    fig = x.figure().figure
    assert fig is not None and "No analysis “Shifted” in B21_prist_01" in x.notes.object
    x.analysis_sel.value = ""
    assert "xps_analysis" not in x.to_spec().analysis
