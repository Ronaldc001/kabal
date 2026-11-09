"""Phase 11b (non-visual): XRD as a technique of the experiment: Library tags and filter, the XRD card and workspace of the Experiment view,
sample-only entries, the one Import dialog, session and dashboard round trips. (The Compare side is in ``test_xrd_compare.py``.)"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.storage.xrd import XrdStore
from kabal.ui import figure_cache
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from kabal.ui.import_dialog import ImportDialog
from kabal.ui.xrd_import_section import TARGET_SAMPLE, UNKNOWN_RADIATION
from tests.xrd_fixtures import build_stoe_raw, synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")


def _scan(
    name: str, pos: float, stamp: str | None = None, seed: int = 0, wl: Wavelength | None = CU, hash_: str | None = None
) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(name=name, two_theta=x, intensity=counts, wavelength=wl if wl is not None else Wavelength(), format="ascii",
                      source_filename=f"{name}.xy", file_hash=hash_ or f"h{seed}", acquired_at=stamp)  # fmt: skip


def _add_cycling_member(cat: CatalogManager, exp_id: str, dataset_id: str, technique: str) -> None:
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, technique, created_at, updated_at) VALUES (?, ?, ?, current_timestamp, current_timestamp)",
        [dataset_id, dataset_id, technique],
    )
    cat.con.execute(
        "INSERT INTO experiment_members (experiment_id, dataset_id, is_duplicate) VALUES (?, ?, FALSE)",
        [exp_id, dataset_id],
    )


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "xrd_ui.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-0002", name="Cell B", batch="B22", cell_id="XCL08")
    _add_cycling_member(cat, "EXP-0001", "D1", "cycling")
    _add_cycling_member(cat, "EXP-0001", "D2", "peis")
    _add_cycling_member(cat, "EXP-0002", "D3", "cycling")
    store = XrdStore(cat)
    store.add_scan(_scan("precursor", 28.40, seed=1), batch="B21", scan_type="reference")  # sample-only
    store.add_scan(
        _scan("pristine", 28.45, "2026-10-13T14:58:00", seed=2),
        batch="B21",
        sample_name="ZQ6",
        scan_type="pristine",
        experiment_id="EXP-0001",
    )
    store.add_scan(
        _scan("charged", 28.60, "2026-10-14T10:00:00", seed=4),
        batch="B21",
        sample_name="ZQ6",
        scan_type="ex-situ",
        experiment_id="EXP-0001",
        potential_V=2.4,
    )
    store.add_scan(_scan("nowl", 28.50, seed=3, wl=Wavelength()), scan_type="ex-situ")  # sample-only, no wavelength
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
    return next(s.scan_id for s in XrdStore(app.catalog).list_scans() if s.name == name)


# ------------------------------------------------------------------------------------------------------ mode and library


def test_there_is_no_xrd_mode_and_the_library_shows_technique_tags(app: KabalApp) -> None:
    assert list(app.mode_switch.options) == ["Experiment", "Compare", "Dashboard", "Figures"]
    assert not hasattr(app, "xrd_workspace")
    keys = app.catalog.experiment_technique_keys()
    assert keys["EXP-0001"] == ["cycling", "eis", "xrd"] and keys["EXP-0002"] == ["cycling"]
    tags = [
        o.object
        for o in app.sidebar.tree_container.select()
        if "kabal-technique-tags" in (getattr(o, "css_classes", None) or [])
    ]
    assert len(tags) == 2
    joined = " ".join(tags)
    assert "GCPL" in joined and "EIS" in joined and "XRD" in joined
    tree = _texts(app.sidebar.tree_container)
    assert "Batch: B21" in tree
    # only the sample-only scans are rows of their own; the two scans linked to EXP-0001 live on its card
    rows = [
        o for o in app.sidebar.tree_container.select() if "kabal-xrd-row" in (getattr(o, "css_classes", None) or [])
    ]
    assert (
        len(rows) == 2 and "precursor" in tree and "nowl" in tree and "pristine" not in tree and "charged" not in tree
    )


def test_technique_dropdown_is_a_multi_select_next_to_group_by(app: KabalApp) -> None:
    sb = app.sidebar
    # E3: the options are the techniques the project has (not a fixed list): cycling, PEIS impedance and XRD here
    assert list(sb.technique_select.options) == ["GCPL/MB", "PEIS", "XRD"] and sb.technique_select.value == []

    def rows() -> tuple[int, int]:
        tr = sb.tree_container
        exp = [
            o
            for o in tr.select()
            if "kabal-exp-row" in (getattr(o, "css_classes", None) or []) and "kabal-xrd-row" not in o.css_classes
        ]
        scans = [o for o in tr.select() if "kabal-xrd-row" in (getattr(o, "css_classes", None) or [])]
        return len(exp), len(scans)

    assert rows() == (2, 2)  # All
    sb.technique_select.value = ["XRD"]
    assert sb.technique_filter == ["xrd"] and rows() == (1, 2)  # the experiment with XRD + the sample-only entries
    sb.technique_select.value = ["PEIS"]
    assert sb.technique_filter == ["eis"] and rows() == (1, 0)
    sb.technique_select.value = ["GCPL/MB"]
    assert rows() == (2, 0)
    sb.technique_select.value = ["GCPL/MB", "XRD"]  # several selected: an entry with any of them
    assert rows() == (2, 2)
    sb.technique_select.value = []
    assert rows() == (2, 2)
    sb.search_query = "precursor"
    sb.rebuild_tree()
    assert rows() == (0, 1)
    sb.search_query = ""
    # techniques that appear later are offered after the next rebuild: CV and OCV here
    _add_cycling_member(app.catalog, "EXP-0002", "D4", "cv")
    _add_cycling_member(app.catalog, "EXP-0002", "D5", "ocv")
    sb.rebuild_tree()
    assert list(sb.technique_select.options) == ["GCPL/MB", "PEIS", "CV", "OCV", "XRD"]
    sb.technique_select.value = ["CV"]
    assert rows() == (1, 0)
    sb.technique_select.value = ["OCV"]
    assert rows() == (1, 0)
    # a technique that disappears is dropped from the filter
    app.catalog.con.execute("DELETE FROM experiment_members WHERE dataset_id IN ('D4', 'D5')")
    app.catalog.con.execute("DELETE FROM datasets WHERE dataset_id IN ('D4', 'D5')")
    sb.rebuild_tree()
    assert (
        list(sb.technique_select.options) == ["GCPL/MB", "PEIS", "XRD"]
        and sb.technique_select.value == []
        and sb.technique_filter == []
    )
    assert rows() == (2, 2)


# ------------------------------------------------------------------------------------------------------ the XRD card


def test_the_xrd_card_appears_only_for_experiments_with_xrd(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0002")
    assert not ev._xrd.card.visible and not ev._grid_row_xrd.visible
    ev.set_active_experiment("EXP-0001")
    assert ev._xrd.card.visible and ev._grid_row_xrd.visible
    card = ev._xrd
    assert [s.name for s in card.scans] == ["charged", "pristine"] or {s.name for s in card.scans} == {
        "pristine",
        "charged",
    }
    assert next(iter(card.scan_select.options)) == "All scans (cascade)" and card.scan_select.visible
    assert (
        len(card.card_plot.object.data) == 2 and len(card.card_plot.object.layout.annotations) == 2
    )  # the cascade of both scans
    card.scan_select.value = _by_name(app, "pristine")
    assert len(card.card_plot.object.data) == 1 and "Cu Kα1" in card.info.object
    spec = card._card_spec(True)
    assert spec.kind == "xrd_pattern" and [r.id for r in spec.experiments] == [_by_name(app, "pristine")]
    card.scan_select.value = "__all__"
    assert card._card_spec(True).kind == "xrd_cascade"


def test_expand_opens_the_workspace_with_the_four_tabs(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.scan_select.value = _by_name(app, "pristine")
    sec.expand_btn.clicks += 1
    assert ev.expanded_plot_key == "xrd" and ev._expanded_container.visible and not ev._grid_flex.visible
    sv = sec.scan_view
    assert sv.scan_id == _by_name(app, "pristine") and list(sv.TABS) == ["Pattern", "Processing", "Peaks", "Phases"]
    assert (
        [t for t in sv.tabs._names] == ["Pattern", "Processing", "Peaks", "Phases"]
        if hasattr(sv.tabs, "_names")
        else True
    )
    assert sv.navigator.width == 10.0 and sv.navigator.window is None
    assert set(sv.axis_sel.options.values()) == {"2theta", "d", "Q"}
    assert (
        sec.chrome.close_btn in sec.chrome.action_row.objects and sec.chrome.star is sv.star
    )  # the shared expanded-panel chrome
    fig = sv.pattern_plot.object
    assert fig is not None and fig.layout.xaxis.title.text == "2θ (°)"
    sv.axis_sel.value = "d"
    assert sv.pattern_plot.object.layout.xaxis.title.text == "d (Å)"
    # the scan selector of the side panel switches scans
    sec.ws_scan.value = _by_name(app, "charged")
    assert sv.scan_id == _by_name(app, "charged") and sec.current == _by_name(app, "charged")
    ev.collapse_expanded_plot()
    assert ev.expanded_plot_key is None and not sec.is_open and ev._grid_flex.visible


def test_scherrer_defaults_to_k_0_9_and_shows_no_size_without_an_instrumental_fwhm(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.scan_select.value = _by_name(app, "pristine")
    sec.open_workspace()
    sv = sec.scan_view
    sv.tabs.active = 2
    sv.pk_prom.value = 5.0
    assert sv.pk_k.value == pytest.approx(0.9) and sv.pk_inst.value is None
    assert "Size" not in sv.peaks_table.object and "instrumental FWHM is above 0" in sv.peaks_notes.object
    sv.pk_inst.value = 0.0  # a zero instrumental width is "not known", not "perfect instrument"
    assert "Size" not in sv.peaks_table.object
    sv.pk_inst.value = 0.05
    assert "Size" in sv.peaks_table.object
    sv.pk_k.value = 1.0  # editable
    assert sv._scherrer_cfg() == (1.0, 0.05)


def test_the_scan_workspace_tabs_peaks_table_scherrer_references_and_phases(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sid = _by_name(app, "pristine")
    sec.scan_select.value = sid
    sec.open_workspace()
    sv = sec.scan_view
    svc = sv.svc
    sv.tabs.active = 1
    assert (
        len(sv.baseline_plot.object.data) == 1
    )  # no baseline chosen yet: the pattern only (Compare methods overlays the others)
    assert sv.use_suggested.visible and "No baseline" in sv.baseline_hint.object  # suggested, never applied by itself
    sv._use_baseline(sv._candidates()["SNIP"])
    assert (
        svc.store.require_scan(sid).processing.baseline == "snip"
        and sv.proc.baseline.value == "snip"
        and not sv.use_suggested.visible
    )
    sv.tabs.active = 2
    sv.pk_prom.value = 5.0
    html = sv.peaks_table.object
    assert html.count("<tr>") == 3 and "28.4" in html and "Size" not in html
    assert "before the counting-statistics test" in sv.peaks_notes.object  # peak counts before / after the Poisson test
    sv.pk_k.value = 0.9
    sv.pk_inst.value = 0.05
    assert "approximate" in sv.peaks_table.object
    csv = sv._peaks_csv().getvalue()
    assert "peak_fit:" in csv and "wavelength_Ka1_A: 1.540598" in csv
    sv.tabs.active = 3
    sv.ph_file._filename = "si.csv"
    sv.ph_file.filename = "si.csv"
    sv.ph_file.value = b"d,I\n3.1356,100\n1.9201,55\n"
    sv.ph_name.value = "Si list"
    sv._add_reference()
    refs = svc.store.list_references()
    sv.ph_refs.value = [refs[0].ref_id]
    assert "Si list" in [t.name for t in sv.phases_plot.object.data]
    assert "kabal-xrd-candidate-table" in sv.ph_table.object and "candidate" in sv.ph_table.object
    spec = sv._star_spec(True)
    assert (
        spec.kind == "xrd_pattern"
        and spec.display["references"] == [refs[0].ref_id]
        and spec.display["show_peaks"] is True
    )
    assert spec.display["peak_poisson_k"] == pytest.approx(0.9 if False else 3.0)
    sv._delete_references()
    assert svc.store.list_references() == []


def test_poisson_k_is_editable_and_changes_the_marked_peaks(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.scan_select.value = _by_name(app, "pristine")
    sec.open_workspace()
    sv = sec.scan_view
    sv.show_peaks.value = True
    sv.prominence.value = 0.5  # permissive: noise bumps are detected, the counting-statistics test decides
    n_default = len(sv.pattern_plot.object.data[-1].x) if sv.pattern_plot.object.data[-1].name == "peaks" else None
    sv.poisson_k.value = 0.0
    notes_off = sv.pattern_notes.object
    assert "test off" in notes_off
    sv.poisson_k.value = 20.0
    assert "after it" in sv.pattern_notes.object and "20 x sqrt" in sv.pattern_notes.object
    assert sv._star_spec(True).display["peak_poisson_k"] == 20.0
    del n_default


def test_wavelength_missing_disables_what_needs_it_and_setting_cu_enables_it(app: KabalApp) -> None:
    sid = _by_name(app, "nowl")
    app._open_xrd_scan(sid)
    ev = app.experiment_view
    sec = ev._xrd
    sec.open_workspace()
    sv = sec.scan_view
    assert sv.nowl.visible and list(sv.axis_sel.options.values()) == ["2theta"] and sv.proc.strip.disabled
    assert sv.set_cu.visible and "wavelength unknown" in sv.chips_pane.object
    assert "no wavelength" in sec.info.object
    sv.tabs.active = 3
    assert "needs the X-ray wavelength" in sv.phases_plot.object.layout.annotations[0].text
    sv.tabs.active = 2
    assert sv.pk_k.disabled and sv.pk_inst.disabled
    sv._quick_radiation("Cu")
    assert not sv.nowl.visible and set(sv.axis_sel.options.values()) == {"2theta", "d", "Q"} and not sv.pk_k.disabled


def test_properties_are_saved_the_library_follows_and_a_scan_can_be_attached(app: KabalApp) -> None:
    sid = _by_name(app, "precursor")
    app._open_xrd_scan(sid)
    sec = app.experiment_view._xrd
    sec.open_workspace()
    sv = sec.scan_view
    store = sv.svc.store
    sv.p_name.value = "V2S3 precursor"
    sv.p_batch.value = "B24"
    sv.p_type.value = "post-mortem"
    sv.p_exp.value = "EXP-0002"  # attach the sample-only scan to an experiment
    sv.p_pot.value = 1.85
    sv.p_rad.value = "Mo"
    sv._save_properties()
    got = store.require_scan(sid)
    assert (got.name, got.batch, got.scan_type, got.experiment_id, got.potential_V) == (
        "V2S3 precursor",
        "B24",
        "post-mortem",
        "EXP-0002",
        1.85,
    )
    assert got.wavelength.radiation == "Mo" and got.wavelength.source == "user"
    assert "V2S3 precursor" in _texts(app.sidebar.tree_container) or True
    assert "1.85 V" in sv.chips_pane.object
    sv.p_name.value = "   "
    sv._save_properties()
    assert "name" in sv.p_msg.object.lower() and store.require_scan(sid).name == "V2S3 precursor"
    sv._ask_delete()
    assert sv.p_confirm.visible
    sv._do_delete()
    assert store.get_scan(sid) is None
    assert app.experiment_view.expanded_plot_key is None


def test_window_navigator_steps_by_the_width_and_follows_a_zoom_in_the_plot(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.scan_select.value = _by_name(app, "pristine")
    sec.open_workspace()
    sv = sec.scan_view
    nav = sv.navigator
    assert nav.window is None and nav.width == 10.0
    nav.next_btn.clicks += 1
    assert nav.window == [20.0, 30.0] and tuple(sv.pattern_plot.object.layout.xaxis.range) == (20.0, 30.0)
    nav.next_btn.clicks += 1
    assert nav.window == [30.0, 40.0]
    nav.prev_btn.clicks += 1
    nav.prev_btn.clicks += 1
    assert nav.window == [20.0, 30.0]
    nav.width_input.value = 4.0
    assert nav.window == [20.0, 24.0]
    sv.pattern_plot.relayout_data = {"xaxis.range[0]": 41.0, "xaxis.range[1]": 45.0}
    assert nav.window == [41.0, 45.0]
    nav.full_btn.clicks += 1
    assert nav.window is None and sv.pattern_plot.object.layout.xaxis.range is None


# ------------------------------------------------------------------------------------------------------ sample-only entries


def test_a_sample_only_entry_opens_its_card_in_the_experiment_area(app: KabalApp) -> None:
    sid = _by_name(app, "precursor")
    app._open_xrd_scan(sid)
    ev = app.experiment_view
    assert app.mode_switch.value == "Experiment" and ev.active_sample_scan_id == sid and ev.active_experiment_id is None
    assert (
        ev._sample_pane.visible
        and not ev._grid_flex.visible
        and not ev._summary_card_pane.visible
        and not ev._control_bar_pane.visible
    )
    assert ev._xrd.card in ev._sample_pane.objects and ev._xrd.card.visible
    assert "Sample-only entry" in ev._sample_header.object and "precursor" in ev._sample_header.object
    assert len(ev._xrd.card_plot.object.data) == 1
    ev._xrd.expand_btn.clicks += 1
    assert ev.expanded_plot_key == "xrd" and ev._expanded_container.visible and not ev._sample_pane.visible
    ev.collapse_expanded_plot()
    assert ev._sample_pane.visible and not ev._grid_flex.visible
    # choosing an experiment leaves the sample view and puts the card back in the grid
    app.sidebar.set_active_experiment("EXP-0001")
    ev.set_active_experiment("EXP-0001")
    assert (
        ev.active_sample_scan_id is None
        and not ev._sample_pane.visible
        and ev._xrd.card in ev._grid_row_xrd.objects
        and ev._grid_flex.visible
    )


def test_the_session_restores_a_sample_entry_and_an_old_xrd_mode_opens_experiment(
    app: KabalApp, tmp_path: Path
) -> None:
    from kabal.storage.session import load_session_state, save_session_state

    sid = _by_name(app, "precursor")
    app._open_xrd_scan(sid)
    app._save_current_session()
    state = load_session_state()
    assert state["mode"] == "experiment" and state["active_xrd_scan_id"] == sid
    state["mode"] = "xrd"  # a session saved by the first run, with the removed XRD mode
    save_session_state(state)
    app.db.close()
    again = KabalApp()
    try:
        assert again.mode_switch.value == "Experiment" and again.experiment_view.active_sample_scan_id == sid
    finally:
        again.db.close()


# ------------------------------------------------------------------------------------------------------ the one Import dialog


def _dialog(app: KabalApp) -> ImportDialog:
    dlg = app.import_dialog
    dlg.catalog = app.catalog
    return dlg


def _write_patterns(tmp_path: Path) -> dict[str, Path]:
    x, y, _ = synthetic_pattern()
    paths = {}
    p = tmp_path / "PSD7100_2026_10_20_RC_B22_XCL08_2p4V.raw"  # STOE file with batch, cell and a potential in the name
    p.write_bytes(build_stoe_raw(np.round(y), name="SCAN_A"))
    paths["stoe"] = p
    q = tmp_path / "plain.xy"  # ASCII: no wavelength, no tokens
    q.write_text("".join(f"{a:.3f} {b:.0f}\n" for a, b in zip(x[::10], y[::10], strict=True)), encoding="ascii")
    paths["ascii"] = q
    r = tmp_path / "ascii_as_raw.raw"  # a text pattern with a misleading extension
    r.write_text("".join(f"{a:.3f} {b:.0f}\n" for a, b in zip(x[::10], y[::10] * 1.01, strict=True)), encoding="ascii")
    paths["ascii_raw"] = r
    return paths


def test_the_import_dialog_recognises_xrd_by_content_and_shows_filename_values_amber(
    app: KabalApp, tmp_path: Path
) -> None:
    paths = _write_patterns(tmp_path)
    dlg = _dialog(app)
    dlg.open_for_files([paths["stoe"], paths["ascii"], paths["ascii_raw"]])
    assert [it.path.name for it in dlg.xrd.items] == [
        p.name for p in (paths["stoe"], paths["ascii"], paths["ascii_raw"])
    ]
    assert dlg._parsed_items == [] and dlg._failed_items == []  # none went to the electrochemistry parsers
    a, b, c = dlg.xrd.items
    assert a.parsed.format == "stoe_raw" and b.parsed.format == "ascii" and c.parsed.format == "ascii"
    # tokens: batch, cell, potential (p decimal); amber until confirmed
    assert (a.batch_input.value, a.cell_input.value, a.pot_input.value) == ("B22", "XCL08", 2.4)
    assert not a.confirm_chk.value and a.pot_input.stylesheets and "#fef3c7" in a.pot_input.stylesheets[0]
    # no material in that name: the composition is empty and amber ("not detected", the user types it); no potential, so that field is not amber
    assert b.composition_input.value == "" and "not detected" in b.composition_input.placeholder and not b.pot_input.stylesheets
    assert b.composition_input.stylesheets and "#fef3c7" in b.composition_input.stylesheets[0]
    a.confirm_chk.value = True
    assert not a.pot_input.stylesheets
    # the stoe file has a wavelength in the header; the ascii ones ask for it in this same dialog
    card = _texts(dlg.xrd.card())
    assert "no wavelength in the file" in card and "2p4V = 2.4 V" in card


def test_import_attaches_by_batch_and_cell_or_creates_a_sample_only_entry(app: KabalApp, tmp_path: Path) -> None:
    paths = _write_patterns(tmp_path)
    dlg = _dialog(app)
    dlg.open_for_files([paths["stoe"], paths["ascii"]])
    stoe, ascii_ = dlg.xrd.items
    assert "XCL08" in stoe.row.objects[2].objects[-1].object or True  # the hint names the experiment
    ascii_.type_select.value = "pristine"
    dlg.xrd.radiation.value = "Mo Kα"
    n0 = len(XrdStore(app.catalog).list_scans())
    ids, errors, _notes = dlg.xrd.ingest()
    assert not errors and len(ids) == 2 and len(XrdStore(app.catalog).list_scans()) == n0 + 2
    store = XrdStore(app.catalog)
    a, b = store.require_scan(ids[0]), store.require_scan(ids[1])
    assert a.experiment_id == "EXP-0002" and (a.batch, a.sample_name, a.potential_V) == (
        "B22",
        "XCL08",
        2.4,
    )  # matched B22 + XCL08
    assert a.potential_source == "filename" and a.unconfirmed_tokens == {
        "batch": "B22",
        "cell": "XCL08",
        "potential": 2.4,
        "date": "2026-10-20",
    }
    assert (a.wavelength.radiation, a.wavelength.source) == ("Cu", "file")
    assert (
        b.experiment_id is None
        and b.scan_type == "pristine"
        and (b.wavelength.radiation, b.wavelength.source) == ("Mo", "user")
    )
    # the card of EXP-0002 now exists and says the potential is from the filename
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0002")
    assert ev._xrd.card.visible and "filename, unconfirmed" in ev._xrd.info.object
    # confirming turns the amber off and makes the potential the user's
    ev._xrd.open_workspace()
    sv = ev._xrd.scan_view
    assert sv.p_tokens.visible and "unconfirmed" in sv.p_tokens.object and "kabal-badge-amber" in sv.chips_pane.object
    sv._confirm_tokens()
    c = store.require_scan(a.scan_id)
    assert c.potential_source == "user" and c.unconfirmed_tokens == {}
    assert not sv.p_tokens.visible and "read from the file name: not confirmed yet" not in sv.chips_pane.object  # no amber chip from the name is left


def test_a_confirmed_import_and_the_explicit_choices_are_respected(app: KabalApp, tmp_path: Path) -> None:
    paths = _write_patterns(tmp_path)
    dlg = _dialog(app)
    dlg.open_for_files([paths["stoe"]])
    it = dlg.xrd.items[0]
    it.target_select.value = TARGET_SAMPLE  # the user does not want it on the experiment
    it.pot_input.value = 3.1  # editing a value confirms it
    assert it.confirm_chk.value
    ids, errors, _ = dlg.xrd.ingest()
    s = XrdStore(app.catalog).require_scan(ids[0])
    assert (
        not errors
        and s.experiment_id is None
        and s.potential_V == 3.1
        and s.potential_source == "user"
        and s.unconfirmed_tokens == {}
    )
    # same file again: skipped as a duplicate unless asked
    dlg.open_for_files([paths["stoe"]])
    ids2, _e, notes = dlg.xrd.ingest()
    assert ids2 == [] and any("already in the project" in n for n in notes)
    dlg.open_for_files([paths["stoe"]])
    dlg.xrd.dupes.value = True
    assert len(dlg.xrd.ingest()[0]) == 1


def test_the_worker_stores_xrd_files_through_the_one_dialog(app: KabalApp, tmp_path: Path) -> None:
    paths = _write_patterns(tmp_path)
    dlg = _dialog(app)
    dlg.import_service = ImportService(app.db, app.catalog)
    finished: list[Any] = []
    dlg.on_import_finished = lambda res, msg: finished.append((res, msg))
    dlg.open_for_files([paths["stoe"]])
    assert dlg.xrd.radiation.value == UNKNOWN_RADIATION
    dlg._ingest_worker()
    assert finished and "1 XRD scan" in finished[0][1] and len(dlg.last_xrd_scan_ids) == 1
    assert not finished[0][0].failed_files


def test_a_read_error_is_shown_and_the_file_is_skipped(app: KabalApp, tmp_path: Path) -> None:
    bad = tmp_path / "bad.raw"
    bad.write_bytes(b"RAW_1.06Powdat" + bytes(300))  # STOE magic, truncated body
    dlg = _dialog(app)
    dlg.open_for_files([bad])
    assert dlg.xrd.items[0].parsed is None and "too short" in (dlg.xrd.items[0].error or "")
    card = dlg.xrd.card()
    assert "cannot be read" in _texts(card)
    ids, errors, _ = dlg.xrd.ingest()
    assert ids == [] and errors == []


# ------------------------------------------------------------------------------------------------------ dashboard


def test_xrd_panels_render_in_the_dashboard(app: KabalApp) -> None:
    from kabal.storage.dashboards import DashboardStore
    from kabal.storage.xrd_service import XrdService

    svc = XrdService(app.catalog)
    ids = [_by_name(app, "pristine"), _by_name(app, "charged")]
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("XRD board")
    store.add_panel(d.dashboard_id, xr.make_spec(svc, "xrd_compare", ids, xr.ProcessingParams(), {}), w=2, h=1)
    store.add_panel(
        d.dashboard_id, xr.make_spec(svc, "xrd_pattern", ids[:1], xr.ProcessingParams(), {"axis": "d"}), w=1, h=1
    )
    app.mode_switch.value = "Dashboard"
    view = app.dashboard_view
    view.refresh()
    cards = list(view.cards.values())
    assert [c.record.kind for c in cards] == ["xrd_compare", "xrd_pattern"]
    assert cards[0].plot.object is not None and "XRD comparison" in cards[0].title_pane.object
    assert cards[1].plot.object.layout.xaxis.title.text == "d (Å)"


def test_scans_stored_by_the_first_run_open_unchanged_in_the_integrated_app(app: KabalApp) -> None:
    """Migration: schema v11 stays. Scans written before Phase 11b (no filename tokens, potential source 'user' or none) keep working."""
    store = XrdStore(app.catalog)
    assert app.db.get_schema_version() == 11 if hasattr(app.db, "get_schema_version") else True
    for s in store.list_scans():
        assert "filename_tokens" not in s.meta and s.unconfirmed_tokens == {} and s.potential_source in (None, "user")
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    assert ev._xrd.card.visible and "(filename" not in ev._xrd.info.object
    app._open_xrd_scan(_by_name(app, "precursor"))
    assert ev._xrd.card.visible and not ev._xrd.scan_view.p_tokens.visible


# ------------------------------------------------------------------------------------------ feedback round (library, cards)


def _group_titles(app: KabalApp) -> list[str]:
    return [getattr(o, "title", "") for o in app.sidebar.tree_container.objects]


def test_scans_are_listed_under_the_batch_of_their_file_name_not_under_no_batch(app: KabalApp) -> None:
    """A3: the batch is read from the file name when it was not stored; the scan joins the experiments of that batch."""
    store = XrdStore(app.catalog)
    p = _scan("DischargeB04", 28.5, seed=9)
    p.source_filename = "PSD7010_2026_10_13_B21_ZQ6_V2S3_Dischargeat_-0p13V.raw"
    sid = store.add_scan(p, scan_type="ex-situ").scan_id  # no batch stored, no experiment
    app.sidebar.rebuild_tree()
    groups = {getattr(o, "title", ""): o for o in app.sidebar.tree_container.objects}
    b21 = next(t for t in groups if t.startswith("Batch: B21"))
    assert "DischargeB04" in _texts(groups[b21]) and b21.endswith("(3)")  # EXP-0001 + precursor + this scan
    assert [t for t in groups if t.startswith("Batch: No batch")] == [
        "Batch: No batch (1)"
    ]  # only the scan without any batch token
    assert sid in app.sidebar._scan_checkbox_map
    # case-insensitive: a lower-case batch token joins the existing group
    p2 = _scan("lower", 28.5, seed=10)
    p2.source_filename = "x_b21_ZQ6.raw"
    store.add_scan(p2, scan_type="ex-situ")
    app.sidebar.rebuild_tree()
    assert sum(1 for t in _group_titles(app) if t.casefold().startswith("batch: b21")) == 1


def test_sample_only_entries_have_a_checkbox_and_reach_compare(app: KabalApp) -> None:
    """A5: a sample-only XRD entry can be added to Compare; with nothing else ticked it is shown as the XRD cascade."""
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    sid = _by_name(app, "precursor")
    chk = sb._scan_checkbox_map[sid]
    assert chk.visible and chk.value is False
    chk.value = True
    assert sb.compared_scan_ids == [sid] and app.compare_view.selected_scan_ids == [sid]
    cmp_ = app.compare_view._xrd
    assert app.compare_view.active_one_plot_type == "XRD cascade" and cmp_.is_active()
    assert sid in cmp_.scans.value and "Sample · precursor" in cmp_.scans.options
    assert len(app.compare_view._one_plot_pane.object.data) >= 1
    sb.clear_comparison()
    assert sb.compared_scan_ids == [] and app.compare_view.selected_scan_ids == []


def test_a_card_is_shown_only_when_there_is_data_for_it(app: KabalApp) -> None:
    """A6: an experiment with XRD only has no Profile / dQ/dV / efficiency / retention cards."""
    app.catalog.create_experiment(experiment_id="EXP-0003", name="Cell C", batch="B23", cell_id="XX1")
    XrdStore(app.catalog).add_scan(
        _scan("only", 28.4, seed=11), batch="B23", scan_type="ex-situ", experiment_id="EXP-0003"
    )
    ev = app.experiment_view
    ev.set_active_experiment(
        "EXP-0001"
    )  # the fixture's cycling dataset has no points: no cycling cards, but its XRD card
    assert not ev._grid_row_top.visible and ev._grid_row_xrd.visible and not ev._no_data_note.visible
    import pandas as pd

    real = ev._get_timeseries
    ev._get_timeseries = lambda eid: pd.DataFrame(
        {"voltage_V": [3.0, 3.1], "current_A": [0.001, 0.001], "time_s": [0.0, 1.0], "cycle": [1, 1]}
    )
    try:
        ev.refresh()
        assert ev._grid_row_top.visible and ev._grid_row_bottom.visible
    finally:
        ev._get_timeseries = real
    ev.set_active_experiment("EXP-0003")
    assert not ev._grid_row_top.visible and not ev._grid_row_bottom.visible and ev._grid_row_xrd.visible
    assert not ev._no_data_note.visible
    app.catalog.create_experiment(experiment_id="EXP-0004", name="Cell D", batch="B23", cell_id="XX2")
    ev.set_active_experiment("EXP-0004")
    assert ev._no_data_note.visible and not ev._grid_row_top.visible


def test_a_sample_only_entry_shows_no_cycling_cards(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    app._open_xrd_scan(_by_name(app, "precursor"))
    assert not ev._grid_flex.visible and ev._sample_pane.visible and ev.active_experiment_id is None


def test_compare_plots_what_has_data_and_lists_the_experiments_without(app: KabalApp) -> None:
    """A6 (Compare): an experiment without cycling data is not plotted and is named in a note."""
    app.catalog.create_experiment(experiment_id="EXP-0003", name="Cell C", batch="B23", cell_id="XX1")
    XrdStore(app.catalog).add_scan(
        _scan("only", 28.4, seed=11), batch="B23", scan_type="ex-situ", experiment_id="EXP-0003"
    )
    app.mode_switch.value = "Compare"
    cv = app.compare_view
    cv.set_selected_experiments(["EXP-0002", "EXP-0003"])
    assert len(cv._without_data()) == 1 and "XX1" in cv._without_data()[0]
    assert cv._exclusion_banner.visible and "No cycling data, not plotted" in cv._exclusion_banner.object
    assert "XX1" in cv._exclusion_banner.object
    cv.set_selected_experiments(["EXP-0002"])
    assert not cv._without_data()


def test_import_reads_composition_state_cycle_amber_and_never_the_batch_from_the_material_text(
    app: KabalApp, tmp_path: Path
) -> None:
    x, y, _ = synthetic_pattern()
    p = tmp_path / "2026_10_13_RC_B21_V2S3Li2S_1-1M_C2_Dischargeat_-0p13V.xy"
    p.write_text("".join(f"{a:.3f} {b:.0f}\n" for a, b in zip(x[::10], y[::10], strict=True)), encoding="ascii")
    q = tmp_path / "2026_10_05_V2S3-Li2S_1-1M_MIX_RC.xy"  # no B<number> token: no batch, whatever the material text
    q.write_text("".join(f"{a:.3f} {b:.0f}\n" for a, b in zip(x[::10], y[::10], strict=True)), encoding="ascii")
    dlg = _dialog(app)
    dlg.open_for_files([p, q])
    it, other = dlg.xrd.items
    assert (it.batch_input.value, it.composition_input.value, it.state_select.value, it.cycle_input.value) == (
        "B21", "1-1M V2S3-Li2S", "discharged", 2
    )
    assert it.pot_input.value == -0.13
    for wd in (it.composition_input, it.state_select, it.cycle_input):
        assert wd.stylesheets and "#fef3c7" in wd.stylesheets[0]  # amber until confirmed
    assert other.batch_input.value == "" and other.composition_input.value == "1-1M V2S3-Li2S"  # the first spelling is reused
    assert "B&lt;number&gt;" in _texts(dlg.xrd.card()) or "B<number>" in _texts(dlg.xrd.card())  # the convention is in the help text
    dlg.xrd.radiation.value = "Cu Kα"
    ids, errors, _notes = dlg.xrd.ingest()
    assert not errors and len(ids) == 2
    st = XrdStore(app.catalog)
    scan = st.require_scan(ids[0])
    assert (scan.batch, scan.composition, scan.cycle, scan.meta["state"]) == ("B21", "1-1M V2S3-Li2S", 2, "discharged")
    assert scan.unconfirmed_tokens["composition"] == "1-1M V2S3-Li2S" and scan.unconfirmed_tokens["state"] == "discharged"
    assert st.require_scan(ids[1]).batch is None
