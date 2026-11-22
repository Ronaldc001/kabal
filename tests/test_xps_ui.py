"""Phase 14a (non-visual): XPS through the one Import dialog, the Library rows of XPS sample entries, the XPS card of the Experiment view
(region plot, calibration reference, state / potential with the ± button and the "check sign" hint) and the session round trip."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import numpy as np
import panel as pn
import pytest

from kabal.core.xps.calibration import Calibration
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.storage.xps import XpsStore
from kabal.ui import figure_cache
from kabal.ui.app import KabalApp
from kabal.ui.import_dialog import ImportDialog
from kabal.ui.xps_plots import X_TITLE_CAL, X_TITLE_RAW, build_region_figure
from kabal.ui.xps_section import AXIS_MEASURED, region_options
from tests.xps_fixtures import Region, axis, build_phi, c1s_survey_spectrum, gaussian


def _add_cycling_member(cat: CatalogManager, exp_id: str, dataset_id: str) -> None:
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, technique, created_at, updated_at) VALUES (?, ?, 'cycling', current_timestamp, current_timestamp)",
        [dataset_id, dataset_id],
    )
    cat.con.execute(
        "INSERT INTO experiment_members (experiment_id, dataset_id, is_duplicate) VALUES (?, ?, FALSE)", [exp_id, dataset_id]
    )


def _spectrum(position: str, c1s: float = 282.0) -> bytes:
    data = c1s_survey_spectrum(c1s, s2p_centre=159.5)
    return data.replace(b"DefectPosName: B25_035V_Dch_01", f"DefectPosName: {position}".encode())


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "xps_ui.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B25", cell_id="ZQ6")
    _add_cycling_member(cat, "EXP-0001", "D1")
    store = XpsStore(cat)
    for pos, exp in (("B25_prist_01", None), ("B25_035V_Dch_01", "EXP-0001")):
        data = _spectrum(pos)
        store.add_acquisition(parse_phi_bytes(data, f"Ronal_01_1_1_{pos}.spe"), data, batch="B25", experiment_id=exp)
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _texts(col: Any) -> str:
    out = []
    for o in col.select():
        for attr in ("object", "name"):
            v = getattr(o, attr, None)
            if isinstance(v, str):
                out.append(v)
    return " ".join(out)


def _by_name(app: KabalApp, name: str) -> str:
    return next(a.acq_id for a in XpsStore(app.catalog).list_acquisitions() if a.name == name)


# ------------------------------------------------------------------------------------------------------------- figure


def test_region_figure_runs_from_high_to_low_binding_energy_and_applies_the_shift() -> None:
    be = axis(296.0, -0.1, 201)
    y = 1000 + gaussian(be, 282.0, 1.2, 2e4)
    fig = build_region_figure(be, y, "C 1s", shift_eV=2.8, calibrated=True, marker_eV=284.8)
    x = np.asarray(fig.data[0].x)
    assert x[0] == pytest.approx(298.8) and x[-1] == pytest.approx(278.8)
    assert list(fig.layout.xaxis.range) == pytest.approx([298.8, 278.8])  # high binding energy on the left
    assert fig.layout.xaxis.title.text == X_TITLE_CAL
    raw = build_region_figure(be, y, "C 1s", shift_eV=2.8, calibrated=False)
    assert np.asarray(raw.data[0].x)[0] == pytest.approx(296.0) and raw.layout.xaxis.title.text == X_TITLE_RAW


# ------------------------------------------------------------------------------------------------------------- Library


def test_the_library_lists_xps_sample_entries_under_their_batch_with_a_tag(app: KabalApp) -> None:
    sb = app.sidebar
    sb.group_by = "Batch"
    sb.rebuild_tree()
    text = _texts(sb.tree_container)
    assert "B25_prist_01" in text and "XPS" in text
    assert "B25_035V_Dch_01" not in text  # linked to an experiment: it lives on the experiment's XPS card
    titles = [getattr(o, "title", "") for o in sb.tree_container.objects]
    assert any(t.startswith("Batch: B25") and "(2)" in t for t in titles)  # the experiment and the XPS entry
    sb.group_by = "Cell"
    sb.rebuild_tree()
    assert any(getattr(o, "title", "").startswith("Samples (XPS only)") for o in sb.tree_container.objects)
    sb.technique_filter = ["xrd"]
    sb.rebuild_tree()
    assert "B25_prist_01" not in _texts(sb.tree_container)
    assert "xps" in app.catalog.experiment_technique_keys()["EXP-0001"]


# ------------------------------------------------------------------------------------------------------------- card


def test_a_sample_entry_opens_its_card_with_c1s_shown_and_no_calibration(app: KabalApp) -> None:
    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    ev = app.experiment_view
    assert app.mode_switch.value == "Experiment" and ev.active_sample_xps_id == aid and ev.active_experiment_id is None
    assert ev._sample_pane.visible and not ev._grid_flex.visible
    assert ev._xps.card in ev._sample_pane.objects and ev._xps.card.visible
    assert "XPS sample entry" in ev._sample_header.object
    sec = ev._xps
    assert list(sec.region_select.options) == ["Survey", "C 1s", "S 2p"]
    assert sec.region_select.value == "C 1s" and sec.current_region == f"{aid}:2"  # C 1s first (regions are named file id : index)
    assert not sec.source_select.visible and sec.source_text.visible  # one copy of every line: the copy is named, no selector
    assert "C 1s</b> from file" in sec.source_text.object and "PE 27 eV" in sec.source_text.object
    assert "Surface-only" in sec.header_chips.object and "B25" in sec.header_chips.object and aid in sec.header_chips.object
    assert np.asarray(sec.plot.object.data[0].x)[0] == pytest.approx(296.0)  # no calibration yet
    assert "as measured" in sec.cal_line.object
    # choosing an experiment leaves the sample view and puts the card back in the grid
    app.sidebar.set_active_experiment("EXP-0001")
    ev.set_active_experiment("EXP-0001")
    assert ev.active_sample_xps_id is None and not ev._sample_pane.visible
    assert ev._xps.card in ev._grid_row_xps.objects and ev._grid_row_xps.visible
    assert [a.name for a in sec.acquisitions] == ["B25_035V_Dch_01"]


def test_c1s_calibration_is_stored_and_moves_every_region(app: KabalApp) -> None:
    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    sec.ref_select.value = "c1s"
    assert sec.ref_value.visible and sec.ref_value.value == "284.8" and not sec.ref_region.visible
    stored = XpsStore(app.catalog).require(aid).calibration
    assert stored.reference == "c1s" and stored.reference_eV == pytest.approx(284.8)
    assert sec.last_result is not None and sec.last_result.shift_eV == pytest.approx(2.8, abs=0.01)
    assert "ΔE = +2.80 eV" in sec.cal_line.object
    assert np.asarray(sec.plot.object.data[0].x)[0] == pytest.approx(296.0 + 2.8, abs=0.01)
    sec.select_region_label("S 2p")
    assert np.asarray(sec.plot.object.data[0].x)[0] == pytest.approx(175.0 + 2.8, abs=0.01)  # same shift for every region
    sec.axis_toggle.value = AXIS_MEASURED
    assert np.asarray(sec.plot.object.data[0].x)[0] == pytest.approx(175.0)
    # an internal peak: no value is assumed; the user types it
    sec.ref_select.value = "internal"
    assert sec.ref_value.value == "" and sec.ref_value.placeholder and sec.ref_region.visible  # empty with a placeholder, never NaN
    assert "Survey" not in sec.ref_region.options and list(sec.ref_region.options) == ["C 1s", "S 2p"]  # narrow regions only
    assert "enter the binding energy" in sec.cal_line.object
    sec.ref_region.value = f"{aid}:3"
    sec.ref_value.value = "161.6"
    cal = XpsStore(app.catalog).require(aid).calibration
    assert (cal.reference, cal.region_key, cal.reference_eV) == ("internal", f"{aid}:3", pytest.approx(161.6))
    assert sec.last_result.ok
    sec.set_calibration(Calibration("manual", manual_shift_eV=1.5))
    assert XpsStore(app.catalog).require(aid).calibration.manual_shift_eV == 1.5 and sec.manual_shift.visible


def test_state_potential_flip_and_check_sign(app: KabalApp) -> None:
    store = XpsStore(app.catalog)
    data = _spectrum("B21_013V_Dch_03")
    tokens = {"potential": {"value": 0.13, "confirmed": False}, "state": {"value": "discharged", "confirmed": False}}
    acq = store.add_acquisition(
        parse_phi_bytes(data, "x.spe"), data, batch="B21", state="discharged", potential_V=0.13, potential_from_filename=True,
        filename_tokens=tokens,
    )  # fmt: skip
    app._open_xps(acq.acq_id)
    sec = app.experiment_view._xps
    assert "check sign" in sec.sample_note.object and "from name, unconfirmed" in sec.sample_note.object
    assert sec.pot_input.stylesheets and sec.confirm_btn.visible
    sec.sign_btn.clicks += 1  # the minus was missing from the name
    fresh = store.require(acq.acq_id)
    assert fresh.potential_V == pytest.approx(-0.13) and fresh.potential_source == "user"
    assert "check sign" not in sec.sample_note.object and not sec.pot_input.stylesheets
    sec.confirm_btn.clicks += 1
    assert store.require(acq.acq_id).unconfirmed_tokens == {} and not sec.confirm_btn.visible


def test_the_session_restores_an_xps_sample_entry(app: KabalApp) -> None:
    from kabal.storage.session import load_session_state

    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    app._save_current_session()
    assert load_session_state()["active_xps_id"] == aid
    app.db.close()
    again = KabalApp()
    try:
        assert again.experiment_view.active_sample_xps_id == aid and again.sidebar.active_xps_id == aid
    finally:
        again.db.close()


# ------------------------------------------------------------------------------------------------------------- import


def _dialog(app: KabalApp) -> ImportDialog:
    dlg = app.import_dialog
    dlg.catalog = app.catalog
    return dlg


def _write(tmp_path: Path) -> dict[str, Path]:
    out = {}
    for key, pos in (("dch", "B21_-013V_Dch_03"), ("nominus", "B21_013V_Dch_04"), ("ch", "B21_21V_Ch_01")):
        p = tmp_path / f"Ronal_01_9_9_{pos}.spe"
        p.write_bytes(_spectrum(pos))
        out[key] = p
    be = axis(296.0, -0.1, 201)
    prof = build_phi(
        [Region("C1s", 6, 296.0, -0.1, np.stack([1000 + gaussian(be, 284.8, 1.2, 2e4)] * 2), 55.0)],
        file_type="DEPTHPRO", position_name="B21_05V_Dch_02", tables={"s": np.array([[90.0, 180.0]])},
    )  # fmt: skip
    out["pro"] = tmp_path / "Ronal_01_163_17_B21_05V_Dch_02_1.pro"
    out["pro"].write_bytes(prof)
    out["bad"] = tmp_path / "bad.spe"
    out["bad"].write_bytes(_spectrum("B21_x")[:-10])
    return out


def test_the_import_dialog_recognises_xps_by_content_and_shows_values_amber(app: KabalApp, tmp_path: Path) -> None:
    paths = _write(tmp_path)
    dlg = _dialog(app)
    dlg.open_for_files(list(paths.values()))
    items = {it.path.name: it for it in dlg.xps.items}
    assert len(items) == 5 and not dlg.xrd.items  # all recognised as XPS, none went to the electrochemistry parsers
    card = dlg.xps.card()
    text = _texts(card)
    assert "XPS acquisitions (4)" in card.title  # the depth profile is imported too (Phase 14e)
    assert "cannot be read" in text and "035V" in text
    assert "Depth profile: all its cycles are stored" in text and "Sputter cycles: 0 · 90 s (unverified)" in text
    dch = items[paths["dch"].name]
    assert dch.pot_input.value == pytest.approx(-0.13) and dch.state_select.value == "discharged" and dch.batch_input.value == "B21"
    assert dch.pot_input.stylesheets and not dch.confirm_chk.value  # amber until confirmed
    nominus = items[paths["nominus"].name]
    assert nominus.pot_input.value == pytest.approx(0.13) and "check sign" in nominus.sign_hint.object
    nominus.sign_btn.clicks += 1
    assert nominus.pot_input.value == pytest.approx(-0.13) and "check sign" not in nominus.sign_hint.object
    assert nominus.confirm_chk.value  # editing a value confirms the row
    assert items[paths["ch"].name].pot_input.value == pytest.approx(2.1)


def test_ingest_stores_spectra_and_profiles_and_skips_duplicates(app: KabalApp, tmp_path: Path) -> None:
    paths = _write(tmp_path)
    dlg = _dialog(app)
    dlg.import_service = ImportService(app.db, app.catalog)
    finished: list[Any] = []
    dlg.on_import_finished = lambda res, msg: finished.append((res, msg))
    dlg.open_for_files([paths["dch"], paths["nominus"], paths["pro"]])
    dlg._ingest_worker()
    assert finished and "3 XPS acquisitions" in finished[0][1] and len(dlg.last_xps_ids) == 3
    assert "check the sign" in finished[0][1]
    store = XpsStore(app.catalog)
    stored = {store.require(i).name: store.require(i) for i in dlg.last_xps_ids}
    prof = stored["B21_05V_Dch_02"]  # Phase 14e: the profile is a sample entry of its own with both cycles
    assert prof.is_entry and prof.n_cycles == 2 and store.is_profile(prof.acq_id) and prof.batch == "B21"
    a = stored["B21_-013V_Dch_03"]
    assert a.batch == "B21" and a.state == "discharged" and a.potential_V == pytest.approx(-0.13)
    assert a.potential_source == "filename" and set(a.unconfirmed_tokens) == {"batch", "state", "potential"}
    assert a.experiment_id is None and store.file_bytes(a.acq_id) == paths["dch"].read_bytes()
    # the same files again: already in the project, skipped
    dlg.open_for_files([paths["dch"]])
    assert dlg.xps.items[0].duplicate_of == [a.acq_id]
    ids, errors, notes = dlg.xps.ingest()
    assert ids == [] and errors == [] and any("already in the project" in n for n in notes)


# ------------------------------------------------------------------------------------------------------------- answers 11-14


def test_profile_row_shows_the_source_as_written_unverified_times_and_the_ar_note(app: KabalApp, tmp_path: Path) -> None:
    be = axis(296.0, -0.1, 201)
    prof = build_phi(
        [Region("C1s", 6, 296.0, -0.1, np.stack([1000 + gaussian(be, 284.8, 1.2, 2e4)] * 2), 55.0)],
        file_type="DEPTHPRO", position_name="B21_05V_Dch_02", tables={"s": np.array([[90.0, 180.0]])},
        extra_header="DepthCalDef: 1 Layer1 1 0.0000 0.0000 Ar+ 3.00 1.50 2 '2kV2x2_1myA' 2.000",
    )  # fmt: skip
    p = tmp_path / "Ronal_01_163_17_B21_05V_Dch_02_1.pro"
    p.write_bytes(prof)
    dlg = _dialog(app)
    dlg.open_for_files([p])
    text = _texts(dlg.xps.card())
    assert "Sputtered" in text and "Ar+ '2kV2x2_1myA'" in text
    assert "Sputter cycles: 0 · 90 s (unverified), 1 · 180 s (unverified)" in text
    assert "Monatomic Ar+ sputtering: metal reduction and preferential S loss can be beam-induced" in text


def test_check_sign_threshold_is_editable_in_the_dialog_and_the_card(app: KabalApp, tmp_path: Path) -> None:
    paths = _write(tmp_path)
    dlg = _dialog(app)
    dlg.open_for_files([paths["nominus"]])
    dlg.xps.card()
    it = dlg.xps.items[0]
    assert dlg.xps.check_sign_below.value == pytest.approx(0.2) and "check sign" in it.sign_hint.object
    dlg.xps.check_sign_below.value = 0.1  # 0.13 V is no longer "near 0 V"
    assert "check sign" not in it.sign_hint.object
    store = XpsStore(app.catalog)
    assert store.check_sign_threshold() == pytest.approx(0.1)  # a project setting
    dlg.xps.check_sign_below.value = 0.2
    acq = store.add_acquisition(parse_phi_bytes(paths["nominus"].read_bytes(), "n.spe"), None, batch="B21", state="discharged", potential_V=0.13)
    app._open_xps(acq.acq_id)
    sec = app.experiment_view._xps
    assert sec.check_sign_below.value == pytest.approx(0.2) and "check sign" in sec.sample_note.object
    sec.check_sign_below.value = 0.1
    assert "check sign" not in sec.sample_note.object and store.check_sign_threshold() == pytest.approx(0.1)


def test_surface_only_is_shown_in_the_card_library_and_header(app: KabalApp) -> None:
    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    ev = app.experiment_view
    assert "Surface-only" in ev._xps.sample_note.object and "Surface-only" in ev._xps.header_chips.object
    assert "XPS sample entry" in ev._sample_header.object  # the values are chips in the card, not repeated in the page header
    assert "Surface-only" in _texts(app.sidebar.tree_container)


def test_profile_figure_has_sputter_cycle_legend_source_and_note() -> None:
    from kabal.core.xps.profile import MONATOMIC_AR_NOTE
    from kabal.ui.xps_plots import build_profile_region_figure

    be = axis(175.0, -0.1, 201)
    y = np.stack([500 + gaussian(be, 161.5, 1.0, 4000)] * 2)
    fig = build_profile_region_figure(be, y, "S 2p", "Ar+ '2kV2x2_1myA'", MONATOMIC_AR_NOTE, [90.0, 180.0])
    assert [d.name for d in fig.data] == ["Sputter cycle 0 · 90 s (unverified)", "Sputter cycle 1 · 180 s (unverified)"]
    assert "sputtered with Ar+ '2kV2x2_1myA'" in fig.layout.title.text
    assert [a.text for a in fig.layout.annotations] == [MONATOMIC_AR_NOTE]
    plain = build_profile_region_figure(be, y, "S 2p", None, None, None)
    assert [d.name for d in plain.data] == ["Sputter cycle 0", "Sputter cycle 1"] and not plain.layout.annotations


def test_files_of_the_same_sample_are_one_entry_with_every_region(app: KabalApp) -> None:
    """Review of 2026-11-16: the PHI stores the acquisitions of one position in separate files (120 and 151 are both
    B25_035V_Dch_01); files with the same batch and name are ONE sample entry whose regions are the union of its files."""
    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    dup = store.add_acquisition(parse_phi_bytes(two, "Ronal_01_7_12_B25_prist_01.spe"), two, batch="B25")
    assert dup.entry_id == first and not dup.is_entry
    assert [a.name for a in store.list_acquisitions(batch="B25")].count("B25_prist_01") == 1  # one Library entry
    sb = app.sidebar
    sb.rebuild_tree()
    assert _texts(sb.tree_container).count("B25_prist_01") == 1
    app._open_xps(first)
    sec = app.experiment_view._xps
    # Survey and C 1s are in both files: both copies are kept, told apart by their file; S 2p only in the first
    assert list(sec.region_select.options) == ["Survey", "C 1s", "S 2p"]  # one chip per line
    assert list(region_options(sec.regions)) == [
        f"Survey · file {first} · PE 224 eV", f"Survey · file {dup.acq_id} · PE 224 eV",
        f"C 1s · file {first} · PE 27 eV", f"C 1s · file {dup.acq_id} · PE 27 eV", "S 2p",
    ]  # fmt: skip
    assert "2 files" in sec.regions_line.object and "3 regions: Survey, C 1s, S 2p" in sec.regions_line.object
    assert sec.region_select.value == "C 1s" and sec.current_region == f"{first}:2"  # the first copy is in use until the user chooses
    assert sec.source_select.visible and not sec.source_text.visible and "in 2 files" in sec.source_note.object
    assert list(sec.source_select.options) == [f"C 1s from file {first} · PE 27 eV", f"C 1s from file {dup.acq_id} · PE 27 eV"]
    sec.ref_select.value = "c1s"
    assert sec.last_result.shift_eV == pytest.approx(2.8, abs=0.01)  # C 1s of the first file (282 eV)
    sec.source_select.value = f"{dup.acq_id}:2"  # the user prefers the second copy: stored with the sample
    assert store.require(first).region_choice == {"C 1s": f"{dup.acq_id}:2"}
    assert store.calibration_result(first).shift_eV == pytest.approx(1.8, abs=0.01)  # its C 1s is at 283 eV
    assert sec.last_result.shift_eV == pytest.approx(1.8, abs=0.01)
    sec.select_region_label("S 2p")  # a region of the first file, moved by the shift measured in the second
    assert np.asarray(sec.plot.object.data[0].x)[0] == pytest.approx(175.0 + 1.8, abs=0.01)


def test_calibration_presets_in_the_card(app: KabalApp) -> None:
    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    assert "No presets yet" in sec.preset_list.object and "The app ships none" in sec.preset_list.object
    sec.ref_select.value = "preset"
    assert sec.preset_select.visible and "choose a preset" in sec.cal_line.object
    sec.preset_name.value = "S 2p3/2 (PS4)"
    sec.preset_line.value = "S2p"
    sec.preset_value.value = "161.6"
    sec.preset_source.value = "own measurement 2026-11"
    sec.preset_save.clicks += 1
    assert "S 2p3/2 (PS4)" in sec.preset_list.object and "own measurement 2026-11" in sec.preset_list.object
    sec.preset_select.value = next(iter(sec.preset_select.options.values()))
    cal = XpsStore(app.catalog).require(aid).calibration
    assert (cal.reference, cal.preset_name, cal.region_key, cal.reference_eV) == ("preset", "S 2p3/2 (PS4)", f"{aid}:3", 161.6)
    assert sec.ref_region.value == f"{aid}:3"  # the preset's line chose the S 2p region
    assert sec.last_result.ok and "own measurement 2026-11" in sec.cal_line.object
    notes = [a.text for a in sec.plot.object.layout.annotations]
    assert any("S 2p3/2 (PS4)" in n and "own measurement 2026-11" in n for n in notes)  # the plot shows which preset was used
    # deleting needs the typed word; the calibration keeps its copy
    sec.preset_delete_pick.value = cal.preset_id
    sec.preset_delete.clicks += 1
    assert XpsStore(app.catalog).list_presets()
    sec.preset_delete_confirm.value = "yes"
    sec.preset_delete.clicks += 1
    assert XpsStore(app.catalog).list_presets() == [] and XpsStore(app.catalog).require(aid).calibration.preset_name == "S 2p3/2 (PS4)"


def test_library_rows_show_the_region_chips_of_every_file_of_the_sample(app: KabalApp) -> None:
    """Review of 2026-11-16: each XPS Library row shows which regions the entry holds (Survey · C · O · S · P · Cl · V · Ti · Li)."""
    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    o1s = build_phi([Region("O1s", 8, 540.0, -0.1, 300.0 + gaussian(axis(540.0, -0.1, 201), 531.0, 1.0, 900.0))])
    o1s = o1s.replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    store.add_acquisition(parse_phi_bytes(o1s, "o.spe"), o1s, batch="B25")  # a second file of the same sample, O 1s only
    sb = app.sidebar
    sb.rebuild_tree()
    rows = [r for r in sb.tree_container.select(pn.Row) if "kabal-xps-row" in (r.css_classes or [])]
    row = next(r for r in rows if "B25_prist_01" in _texts(r))
    html_chips = next(o.object for o in row.select(pn.pane.HTML) if "kabal-xps-chips" in str(o.object))
    assert re.findall(r"class='kabal-xps-chip'[^>]*>([^<]+)<", html_chips) == ["Survey", "C", "O", "S"]
    assert first in sb._xps_tooltip(store.require(first)) and "2 files" in sb._xps_tooltip(store.require(first))


def test_redesigned_card_steps_calibration_chip_and_edit_drawer(app: KabalApp) -> None:
    """Review of 2026-11-16: guided steps with a help sentence each, the calibration as one chip with a popover, sample values in the
    Edit info drawer (potential as a text box: empty shows the placeholder, never NaN)."""
    from kabal.ui.xps_section import STEPS

    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    assert [it["value"] for it in sec.steps.items] == list(STEPS) and sec.steps.value == STEPS[0]
    assert [it["title"] for it in sec.steps.items] == ["Calibrate", "Background", "Fit", "Quantify"]
    assert [it["state"] for it in sec.steps.items] == ["todo", "locked", "locked", "locked"]
    assert sec.steps.items[1]["sub"] == "opens after Calibrate" and sec.steps.items[3]["sub"] == "opens after Calibrate"
    assert "corrects charging" in sec.step_help.object and sec.step_panel.objects == [sec.step_calibrate]
    sec.steps.value = STEPS[1]  # guided workflow (D): ② opens once ① is done
    assert sec.steps.value == STEPS[0] and "Not calibrated yet" in sec.step_status.object
    sec.continue_as_measured()
    assert sec.steps.value == STEPS[1] and sec.step_panel.objects == [sec.step_background]
    assert sec.steps.items[0]["state"] == "done" and sec.steps.items[0]["sub"] == "kept as measured"
    sec.steps.value = STEPS[2]  # built in 14c (tests/test_xps_fit_ui.py)
    assert "Coming in step" not in sec.step_help.object and sec.step_panel.objects == [sec.fit_step.panel]
    sec.steps.value = STEPS[3]  # locked until ③ is done
    assert sec.steps.value == STEPS[2]
    sec.fit_step.detect_btn.clicks += 1
    sec.steps.value = STEPS[3]
    assert "Coming in step" not in sec.step_help.object and sec.step_panel.objects == [sec.quant_step.panel]  # built in 14d
    sec.steps.value = STEPS[0]
    assert sec.cal_chip.name == "Calibration: none (as measured) ✎" and not sec.cal_popover.visible
    sec.cal_chip.clicks += 1
    assert sec.cal_popover.visible
    sec.ref_select.value = "c1s"
    assert sec.cal_chip.name == "Calibration: C 1s → 284.8 eV ✎"
    sec.ref_select.value = "internal"
    sec.ref_region.value = f"{aid}:3"
    assert sec.cal_chip.name == "Calibration: S 2p → … eV ✎"  # no value typed yet
    sec.ref_value.value = "161,6"  # a decimal comma is read
    assert sec.cal_chip.name == "Calibration: S 2p → 161.6 eV ✎"
    sec.popover_done.clicks += 1
    assert not sec.cal_popover.visible
    # the Edit info drawer: name, batch, potential (text box), threshold, files
    assert not sec.edit_drawer.is_open
    sec.edit_btn.clicks += 1
    assert sec.edit_drawer.is_open and "XPS-0001" in sec.files_list.object
    assert sec.pot_input.value == "" and sec.pot_input.placeholder  # no potential: empty with a placeholder
    sec.pot_input.value = "−0.13"
    assert XpsStore(app.catalog).require(aid).potential_V == pytest.approx(-0.13)
    assert "−0.13 V" in sec.header_chips.object
    sec.composition_input.value = "V2S3"
    assert XpsStore(app.catalog).require(aid).composition == "V2S3" and "V2S3" in sec.header_chips.object
    sec.edit_drawer.close()


def test_edit_info_detaches_a_file_grouped_by_mistake(app: KabalApp) -> None:
    """Review of 14b (answer 3): Edit info → Files → Detach file. The file becomes its own entry; the old entry forgets its regions
    (the copy in use, a background stored on it) and lists it no more; the Library shows both entries."""
    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    dup = store.add_acquisition(parse_phi_bytes(two, "Ronal_01_7_12_B25_prist_01.spe"), two, batch="B25")
    app._open_xps(first)
    sec = app.experiment_view._xps
    assert sec.detach_row.visible and list(sec.detach_select.options.values()) == [dup.acq_id]
    sec.source_select.value = f"{dup.acq_id}:2"  # the second file's C 1s in use
    assert store.require(first).region_choice == {"C 1s": f"{dup.acq_id}:2"}
    sec.detach_btn.clicks += 1
    assert sec.detach_ask.visible and "becomes a sample entry of its own" in sec.detach_note.object
    sec.detach_cancel.clicks += 1
    assert not sec.detach_ask.visible and store.require(dup.acq_id).entry_id == first  # nothing changed
    sec.detach_btn.clicks += 1
    sec.detach_confirm.clicks += 1
    assert store.require(dup.acq_id).is_entry
    assert [m.acq_id for m in store.members(first)] == [first] and store.require(first).region_choice == {}
    assert not sec.detach_row.visible and sec.current_region == f"{first}:2"  # back to its own C 1s
    assert [a.name for a in store.list_acquisitions(batch="B25")].count("B25_prist_01") == 2
    app.sidebar.rebuild_tree()
    assert _texts(app.sidebar.tree_container).count("B25_prist_01") == 2


def test_guided_workflow_progress_status_help_and_one_shift_for_every_region(app: KabalApp) -> None:
    """Review of 2026-11-16 (D): progress bar, a friendly status per step, the long explanations behind ⓘ, the constraints in a
    collapsed Advanced section, and the calibration moving every region of the sample (not only the survey)."""
    from kabal.ui.xps_guide import done_count
    from kabal.ui.xps_section import STEPS

    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    store = XpsStore(app.catalog)
    assert done_count(sec.guide) == 0 and sec.cal_primary.name == "Calibrate…" and sec.cal_skip.visible
    assert "binding energies as measured" in sec.sample_scope.object
    assert not any(p.visible for p in sec._help_panes) and sec.info_btn.name == "ⓘ How this step works"
    sec.info_btn.value = True
    assert all(p.visible for p in sec._help_panes) and sec.info_btn.name == "ⓘ Hide explanations"
    sec.info_btn.value = False
    sec.cal_primary.clicks += 1  # not calibrated: the primary action opens the calibration popover
    assert sec.cal_popover.visible
    sec.ref_select.value = "c1s"  # C 1s at 282 -> 284.8 eV: +2.8 eV
    status = sec.step_status.object
    n = len(store.sample_regions(aid))
    assert "✓ Calibrated with C 1s = 284.8 eV: a shift of +2.80 eV moves every region of this sample" in status
    assert f"({n} regions in 1 file)" in status and done_count(sec.guide) == 2  # ② computes already
    assert f"moves all {n} regions by +2.80 eV" in sec.sample_scope.object  # the Sample row of the box
    assert [it["state"] for it in sec.steps.items] == ["done", "done", "todo", "locked"]
    assert sec.steps.items[0]["sub"] == "shift +2.80 eV" and sec.steps.items[3]["sub"] == "opens after Fit"
    assert sec.cal_primary.name == "Next: ② Background →" and not sec.cal_skip.visible
    for r in sec.regions:  # every region is drawn on the shifted axis, not only the survey
        sec.select_region_label(r.line)
        be, _y = store.key_data(r.key)
        assert np.asarray(sec.plot.object.data[0].x, dtype=float)[0] == pytest.approx(be[0] + 2.8, abs=0.01), r.line
    sec.select_region_label("S 2p")
    sec.cal_primary.clicks += 1
    assert sec.steps.value == STEPS[1] and "✓ Shirley background ready for S 2p" in sec.step_status.object and not sec.bg_next.disabled
    sec.bg_next.clicks += 1
    fs = sec.fit_step
    assert sec.steps.value == STEPS[2] and "No fit of S 2p yet: press Detect peaks." in sec.step_status.object
    # round 1122g: the constraints are a grid in the details card (no collapsed "Advanced" card); Fit is the one primary (L) action
    assert "kabal-xps-fit-advanced" in fs.advanced.css_classes and not fs.next_btn.visible
    assert any("height: 40px" in s for s in fs.fit_btn.stylesheets) and not any("height: 40px" in s for s in fs.detect_btn.stylesheets)
    fs.detect_btn.clicks += 1
    assert "✓ Fitted 1 doublet · χ²/dof" in sec.step_status.object and done_count(sec.guide) == 3
    assert fs.next_btn.visible and sec.steps.items[2]["state"] == "done" and sec.steps.items[2]["sub"].startswith("1 doublet · χ²/dof")
    fs.next_btn.clicks += 1
    assert sec.steps.value == STEPS[3] and "Give each component a chemical-state name" in sec.step_status.object
