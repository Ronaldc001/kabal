"""Phase 11.6-11.9 (non-visual): the XRD mode of the app, Library rows, scan view, compare / operando, import dialog, dashboard."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.ui import figure_cache
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from kabal.ui.xrd_import import UNKNOWN_RADIATION, XrdImportDialog
from tests.xrd_fixtures import build_stoe_raw, synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")


def _scan(name: str, pos: float, stamp: str | None = None, seed: int = 0, wl: Wavelength | None = CU, hash_: str | None = None) -> ParsedScan:
    x, y, _ = synthetic_pattern([(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02)
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(name=name, two_theta=x, intensity=counts, wavelength=wl if wl is not None else Wavelength(), format="ascii",
                      source_filename=f"{name}.xy", file_hash=hash_ or f"h{seed}", acquired_at=stamp)  # fmt: skip


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "xrd_ui.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    store = XrdStore(cat)
    store.add_scan(_scan("precursor", 28.40, seed=1), batch="B21", scan_type="reference")
    store.add_scan(_scan("pristine", 28.45, "2026-10-13T14:58:00", seed=2), batch="B21", sample_name="ZQ6", scan_type="pristine")
    store.add_scan(_scan("nowl", 28.50, seed=3, wl=Wavelength()), scan_type="ex-situ")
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


def test_mode_switch_has_the_xrd_mode_and_the_library_lists_scans_under_their_batch(app: KabalApp) -> None:
    assert list(app.mode_switch.options) == ["Experiment", "Compare", "Dashboard", "XRD"]
    tree = _texts(app.sidebar.tree_container)
    assert "Batch: B21  (3)" in tree.replace("▾", "").replace("  ", "  ")  # the experiment and the two scans of B21
    assert "precursor" in tree and "pristine" in tree and "nowl" in tree and "XRD" in tree
    assert "No batch  (1)" in tree.replace("▾", "")  # the scan without a batch has its own group
    rows = [o for o in app.sidebar.tree_container.select() if "kabal-xrd-row" in (getattr(o, "css_classes", None) or [])]
    assert len(rows) == 3
    # technique filter "xrd" keeps only the scans; search filters them
    app.sidebar.technique_filter = "xrd"
    app.sidebar.rebuild_tree()
    assert "Cell A" not in _texts(app.sidebar.tree_container) and "precursor" in _texts(app.sidebar.tree_container)
    app.sidebar.technique_filter = "cycling"
    app.sidebar.rebuild_tree()
    assert "precursor" not in _texts(app.sidebar.tree_container)
    app.sidebar.technique_filter = "All"
    app.sidebar.search_query = "pristine"
    app.sidebar.rebuild_tree()
    assert "pristine" in _texts(app.sidebar.tree_container) and "precursor" not in _texts(app.sidebar.tree_container)


def test_opening_a_scan_shows_the_xrd_view_with_its_figure(app: KabalApp) -> None:
    ws = app.xrd_workspace
    scan_id = ws.service.store.list_scans(scan_type="pristine")[0].scan_id
    app._open_xrd_scan(scan_id)
    assert app.mode_switch.value == "XRD" and app._canvas_container.objects == [app._edit_banner, ws.panel()]
    sv = ws.scan_view
    assert sv.scan_id == scan_id and "pristine" in sv.header.object and "Cu Kα1" in sv.header.object and "2026-10-13 14:58" in sv.header.object
    fig = sv.pattern_plot.object
    assert fig is not None and len(fig.data) == 1 and fig.layout.xaxis.title.text == "2θ (°)"
    assert not sv.nowl.visible and set(sv.axis_sel.options.values()) == {"2theta", "d", "Q"}
    sv.axis_sel.value = "d"
    assert sv.pattern_plot.object.layout.xaxis.title.text == "d (Å)"
    assert app.sidebar.active_xrd_scan_id == scan_id


def test_a_scan_without_wavelength_disables_what_needs_it_and_setting_cu_enables_it(app: KabalApp) -> None:
    ws = app.xrd_workspace
    sid = ws.service.store.list_scans()[-1].scan_id  # "nowl" sorts last (no batch group is last? check by name)
    sid = next(s.scan_id for s in ws.service.store.list_scans() if s.name == "nowl")
    ws.show_scan(sid)
    sv = ws.scan_view
    assert sv.nowl.visible and "No X-ray wavelength" in sv.nowl.object
    assert list(sv.axis_sel.options.values()) == ["2theta"] and sv.proc.strip.disabled
    assert sv.set_cu.visible and "wavelength unknown" in sv.header.object
    sv.tabs.active = 3  # Phases
    assert "needs the X-ray wavelength" in sv.phases_plot.object.layout.annotations[0].text
    sv.tabs.active = 2  # Peaks: Scherrer inputs are disabled
    assert sv.pk_k.disabled and sv.pk_inst.disabled and "wavelength" in sv.peaks_notes.object
    sv._quick_radiation("Cu")
    assert not sv.nowl.visible and set(sv.axis_sel.options.values()) == {"2theta", "d", "Q"} and not sv.pk_k.disabled
    assert ws.service.store.require_scan(sid).wavelength.source == "user"


def test_the_four_tabs_peaks_table_scherrer_references_and_phases_ranking(app: KabalApp) -> None:
    ws = app.xrd_workspace
    sid = next(s.scan_id for s in ws.service.store.list_scans() if s.name == "pristine")
    ws.show_scan(sid)
    sv = ws.scan_view
    # Baseline tab: three baselines compared, the pattern and residuals drawn
    sv.tabs.active = 1
    assert len(sv.baseline_plot.object.data) == 1 + 3 + 3
    sv._use_baseline(sv._candidates()["SNIP"])
    assert ws.service.store.require_scan(sid).processing.baseline == "snip" and sv.proc.baseline.value == "snip"
    # Peaks tab: table of fitted reflections; Scherrer appears only with K and an instrumental width
    sv.tabs.active = 2
    sv.pk_prom.value = 5.0  # the default (1 % of the range) also finds noise bumps in this noisy synthetic pattern
    html = sv.peaks_table.object
    assert html.count("<tr>") == 3 and "28.4" in html and "Size" not in html  # header row + two peaks
    sv.pk_k.value = 0.9
    sv.pk_inst.value = 0.05
    assert "approximate" in sv.peaks_table.object and "τ" in sv.peaks_table.object
    csv = sv._peaks_csv().getvalue()
    assert "peak_fit:" in csv and "wavelength_Ka1_A: 1.540598" in csv
    # Phases tab: add a peak list as reference, tick it, ranking says "candidate"
    sv.tabs.active = 3
    sv.ph_file._filename = "si.csv"
    sv.ph_file.filename = "si.csv"
    sv.ph_file.value = b"d,I\n3.1356,100\n1.9201,55\n"
    sv.ph_name.value = "Si list"
    sv._add_reference()
    refs = ws.service.store.list_references()
    assert [r.name for r in refs] == ["Si list"]
    sv.ph_refs.value = [refs[0].ref_id]
    assert "Si list" in [t.name for t in sv.phases_plot.object.data]
    assert "kabal-xrd-candidate-table" in sv.ph_table.object and "candidate" in sv.ph_table.object
    # the star captures the Phases view with its references
    spec = sv._star_spec(True)
    assert spec.kind == "xrd_pattern" and spec.display["references"] == [refs[0].ref_id] and spec.display["show_peaks"] is True
    sv._delete_references()
    assert ws.service.store.list_references() == []


def test_properties_are_saved_and_the_library_follows(app: KabalApp) -> None:
    ws = app.xrd_workspace
    sid = next(s.scan_id for s in ws.service.store.list_scans() if s.name == "precursor")
    ws.show_scan(sid)
    sv = ws.scan_view
    sv.p_name.value = "V2S3 precursor"
    sv.p_batch.value = "B24"
    sv.p_type.value = "post-mortem"
    sv.p_exp.value = "EXP-0001"
    sv.p_pot.value = 1.85
    sv.p_ref.value = "Li/Li+"
    sv.p_rad.value = "Mo"
    sv._save_properties()
    got = ws.service.store.require_scan(sid)
    assert (got.name, got.batch, got.scan_type, got.experiment_id, got.potential_V, got.reference_electrode) == (
        "V2S3 precursor", "B24", "post-mortem", "EXP-0001", 1.85, "Li/Li+")  # fmt: skip
    assert got.wavelength.radiation == "Mo" and got.wavelength.source == "user"
    assert "Batch: B24" in _texts(app.sidebar.tree_container) and "V2S3 precursor" in sv.header.object and "E = 1.850 V" in sv.header.object
    sv.p_name.value = "   "
    sv._save_properties()
    assert "name" in sv.p_msg.object.lower() and ws.service.store.require_scan(sid).name == "V2S3 precursor"
    sv._ask_delete()
    assert sv.p_confirm.visible
    sv._do_delete()
    assert ws.service.store.get_scan(sid) is None and sid not in _texts(app.sidebar.tree_container)


def test_window_navigator_steps_by_the_width_and_follows_a_zoom_in_the_plot(app: KabalApp) -> None:
    ws = app.xrd_workspace
    ws.show_scan(next(s.scan_id for s in ws.service.store.list_scans() if s.name == "pristine"))
    sv = ws.scan_view
    nav = sv.navigator
    assert nav.window is None and nav.width == 10.0
    nav.next_btn.clicks += 1
    assert nav.window == [20.0, 30.0] and tuple(sv.pattern_plot.object.layout.xaxis.range) == (20.0, 30.0)
    nav.next_btn.clicks += 1
    assert nav.window == [30.0, 40.0]
    nav.prev_btn.clicks += 1
    nav.prev_btn.clicks += 1
    assert nav.window == [20.0, 30.0]  # clamped at the start of the data
    nav.width_input.value = 4.0
    assert nav.window == [20.0, 24.0]
    sv.pattern_plot.relayout_data = {"xaxis.range[0]": 41.0, "xaxis.range[1]": 45.0}
    assert nav.window == [41.0, 45.0]
    nav.full_btn.clicks += 1
    assert nav.window is None and sv.pattern_plot.object.layout.xaxis.range is None
    # on the d axis the window stays in degrees 2θ
    sv.axis_sel.value = "d"
    sv.pattern_plot.relayout_data = {"xaxis.range[0]": 4.4, "xaxis.range[1]": 2.2}
    assert nav.window[0] == pytest.approx(20.0, abs=0.5) and nav.window[1] == pytest.approx(40.5, abs=1.0)


def test_compare_and_operando_views(app: KabalApp) -> None:
    ws = app.xrd_workspace
    store = ws.service.store
    ids = [s.scan_id for s in store.list_scans() if s.name in ("precursor", "pristine")]
    ws.select_for_series(ids, "Compare")
    cv = ws.compare_view
    assert len(cv.plot.object.data) == 2 and cv.plot.object.layout.xaxis.title.text == "2θ (°)"
    cv.mode.value = "Cascade"
    assert len(cv.plot.object.data) == 2 and len(cv.plot.object.layout.annotations) == 2
    cv.axis.value = "Q"
    assert cv.plot.object.layout.xaxis.title.text == "Q (Å⁻¹)"
    spec = cv._star_spec(True)
    assert spec.kind == "xrd_cascade" and spec.display["axis"] == "Q" and [r.id for r in spec.experiments] == ids
    store.set_wavelength([ids[0]], Wavelength.from_radiation("Mo"))
    ws.compare_view.refresh()
    assert cv.plot.object.layout.xaxis.title.text == "Q (Å⁻¹)"  # mixed radiation: Q (never 2θ)
    cv.axis.value = "2theta"
    assert cv.plot.object.layout.xaxis.title.text == "d (Å)" and any("different" in n for n in cv.notes.object.split("</li>"))
    # operando: needs two scans with the same wavelength
    store.set_wavelength([ids[0]], Wavelength.from_radiation("Cu"))
    ws.select_for_series(ids, "Operando")
    ov = ws.operando_view
    assert type(ov.map_plot.object.data[0]).__name__ == "Heatmap"
    ov.center.value = 28.4
    ov._render_track()
    assert ov.track_plot.object is not None
    assert ov._map_spec(True).kind == "xrd_operando" and ov._track_spec(True).analysis["tracking"]["center"] == 28.4


def test_import_dialog_reads_files_reports_problems_and_applies_the_chosen_radiation(app: KabalApp, tmp_path: Path) -> None:
    x, y, _ = synthetic_pattern()
    good = tmp_path / "SCAN_A.raw"
    good.write_bytes(build_stoe_raw(np.round(y), name="SCAN_A"))
    nowl = tmp_path / "plain.xy"
    nowl.write_text("".join(f"{a:.3f} {b:.0f}\n" for a, b in zip(x[::10], y[::10], strict=True)), encoding="ascii")
    bad = tmp_path / "broken.raw"
    bad.write_bytes(b"not a pattern")
    done: list[Any] = []
    notes: list[tuple[str, str]] = []
    dlg = XrdImportDialog(lambda: app.catalog, lambda: None, lambda ids, b: done.append((ids, b)), lambda lvl, msg: notes.append((lvl, msg)))
    dlg.open_for_files([good, nowl, bad])
    assert dlg.import_btn.name == "Import 2 scans" and not dlg.import_btn.disabled
    assert "not a supported XRD file" in _texts(dlg.rows) and "no wavelength in the file" in _texts(dlg.rows) and "stoe_raw" in _texts(dlg.rows)
    dlg.batch.value = "B25"
    dlg.sample.value = "ZQ7"
    dlg.scan_type.value = "operando"
    assert all(it.type_select.value == "operando" for it in dlg._items if it.parsed is not None)
    assert dlg.radiation.value == UNKNOWN_RADIATION
    dlg.radiation.value = "Mo Kα"  # only for the file that has none
    dlg._do_import()
    assert done and len(done[0][0]) == 2 and done[0][1] == "B25"
    store = XrdStore(app.catalog)
    a = store.require_scan(done[0][0][0])
    b = store.require_scan(done[0][0][1])
    assert (a.batch, a.sample_name, a.scan_type) == ("B25", "ZQ7", "operando")
    assert (a.wavelength.radiation, a.wavelength.source) == ("Cu", "file")  # the wavelength of the file is kept
    assert (b.wavelength.radiation, b.wavelength.source) == ("Mo", "user")
    assert notes and notes[-1][0] == "success"
    # the same files again: skipped as duplicates unless asked
    notes.clear()
    dlg2 = XrdImportDialog(lambda: app.catalog, lambda: None, lambda ids, b: done.append((ids, b)), lambda lvl, msg: notes.append((lvl, msg)))
    dlg2.open_for_files([good])
    assert "Already in the project as" in _texts(dlg2.rows)
    n_before = len(store.list_scans())
    dlg2._do_import()
    assert len(store.list_scans()) == n_before and "already in the project" in notes[-1][1]
    dlg2.open_for_files([good])
    dlg2.dupes.value = True
    dlg2._do_import()
    assert len(store.list_scans()) == n_before + 1


def test_xrd_panels_render_in_the_dashboard_and_the_session_restores_the_mode(app: KabalApp, tmp_path: Path) -> None:
    from kabal.storage.dashboards import DashboardStore

    ws = app.xrd_workspace
    ids = [s.scan_id for s in ws.service.store.list_scans() if s.name in ("precursor", "pristine")]
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("XRD board")
    store.add_panel(d.dashboard_id, xr.make_spec(ws.service, "xrd_compare", ids, xr.ProcessingParams(), {}), w=2, h=1)
    store.add_panel(d.dashboard_id, xr.make_spec(ws.service, "xrd_pattern", ids[:1], xr.ProcessingParams(), {"axis": "d"}), w=1, h=1)
    app.mode_switch.value = "Dashboard"
    view = app.dashboard_view
    view.refresh()
    cards = list(view.cards.values())
    assert [c.record.kind for c in cards] == ["xrd_compare", "xrd_pattern"]
    first = cards[0]
    assert first.plot.object is not None and "XRD comparison" in first.title_pane.object
    assert cards[1].plot.object.layout.xaxis.title.text == "d (Å)"
    app._open_xrd_scan(ids[0])
    app._save_current_session()
    from kabal.storage.session import load_session_state

    state = load_session_state()
    assert state["mode"] == "xrd" and state["active_xrd_scan_id"] == ids[0]
    app2_path = app.active_project_path
    app.db.close()
    assert app2_path is not None
    again = KabalApp()  # no path: the last project and the mode come from the saved session
    try:
        assert again.mode_switch.value == "XRD" and again.xrd_workspace.scan_view.scan_id == ids[0]
    finally:
        again.db.close()
