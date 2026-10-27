"""Phase 11b (non-visual): XRD plot types in Compare - dropdown, picker restricted to experiments with XRD, side-panel controls, specs,
and the dashboard Edit round trip for XRD panels."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.storage.xrd_service import XrdService
from kabal.ui import figure_cache
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
POTS = [3.0, 3.5, 4.0]


def _scan(name: str, pos: float, seed: int) -> ParsedScan:
    x, y, _ = synthetic_pattern([(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02)
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(name=name, two_theta=x, intensity=counts, wavelength=CU, format="ascii", source_filename=f"{name}.xy", file_hash=f"h{seed}")


def _cycling(cat: CatalogManager, exp_id: str, ds: str) -> None:
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES (?, ?, 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')", [ds, ds],
    )  # fmt: skip
    cat.link_dataset_to_experiment(exp_id, ds, sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    cat.store_timeseries(
        ds,
        pd.DataFrame({"time_s": t, "voltage_V": 3.0 + t / 7200.0, "current_A": 1e-3, "capacity_Ah": 1e-3 * t / 3600.0, "step_index": 1,
                      "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}),
    )  # fmt: skip


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "cmp_ui.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-0002", name="Cell B", batch="B22", cell_id="XCL08")  # no XRD
    _cycling(cat, "EXP-0001", "D1")
    _cycling(cat, "EXP-0002", "D2")
    store = XrdStore(cat)
    for i, (e, pos) in enumerate(zip(POTS, (28.40, 28.55, 28.70), strict=True)):
        store.add_scan(_scan(f"scan{i + 1}", pos, i + 1), experiment_id="EXP-0001", potential_V=e, batch="B21")
    store.add_scan(_scan("pristine", 28.35, 9), scan_type="pristine")  # sample-only
    text = "d,I\n3.1356,100\n1.9201,55\n"
    store.add_reference("Si list", "peaklist", text, "si.csv", hashlib.sha256(text.encode()).hexdigest())
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _to_compare(app: KabalApp, exps: list[str]) -> Any:
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(exps)
    cv = app.compare_view
    cv.set_selected_experiments(exps)
    cv.refresh()
    return cv


def test_xrd_types_are_in_the_plot_dropdown_only_when_the_project_has_xrd(app: KabalApp, tmp_path: Path) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    opts = list(cv._one_plot_selector.options)
    assert opts[:4] == ["Profile", "dQ/dV", "Capacity & CE", "Retention"]
    assert opts[-4:] == ["XRD overlay", "XRD cascade", "XRD vs state of charge", "XRD heatmap vs potential"]
    # a project without XRD does not offer them
    XrdStore(app.catalog).delete_scan(next(s.scan_id for s in XrdStore(app.catalog).list_scans() if s.name == "pristine"))
    for s in XrdStore(app.catalog).list_scans():
        XrdStore(app.catalog).delete_scan(s.scan_id)
    cv.refresh()
    assert not any(o.startswith("XRD") for o in cv._one_plot_selector.options)


def test_choosing_an_xrd_type_restricts_the_picker_and_shows_the_xrd_controls(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001", "EXP-0002"])
    sb = app.sidebar
    assert sb.picker_restriction is None and cv._cycling.box.visible and not cv._xrd.box.visible
    cv._one_plot_selector.value = "XRD cascade"
    assert sb.picker_restriction == ["EXP-0001"]  # only experiments with XRD are offered
    assert sb._checkbox_map["EXP-0001"].visible and not sb._checkbox_map["EXP-0002"].visible
    assert cv._xrd.box.visible and not cv._cycling.box.visible
    assert cv._xrd.offset.visible and cv._xrd._cascade_box.visible and not cv._xrd._overlay_box.visible
    # defaults: scans of the compared experiments with XRD selected, normalised to the maximum, automatic baseline on, 10Â° window width
    labels = list(cv._xrd.scans.options)
    assert any("scan1" in k for k in labels) and any("Sample Â· pristine" in k for k in labels)
    assert len(cv._xrd.scans.value) == 3  # the three scans of EXP-0001; the sample-only entry is offered, not selected
    prm = cv._xrd.processing()
    assert prm.normalise == "max" and prm.baseline == "snip" and cv._xrd.navigator.width == 10.0
    fig = cv._one_plot_pane.object
    assert len(fig.data) == 3 and any("No XRD scans for" in n for n in [cv._xrd.notes.object])
    cv._xrd.auto_baseline.value = False  # easy to turn off
    assert cv._xrd.processing().baseline == "none"
    cv._one_plot_selector.value = "Profile"
    assert sb.picker_restriction is None and sb._checkbox_map["EXP-0002"].visible and cv._cycling.box.visible and not cv._xrd.box.visible
    cv._one_plot_selector.value = "XRD overlay"
    app.mode_switch.value = "Experiment"
    assert sb.picker_restriction is None  # the restriction only lives in Compare


def test_overlay_cascade_with_sticks_soc_and_heatmap_through_the_controls(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD overlay"
    assert len(cv._one_plot_pane.object.data) == 3
    x.log_y.value = True
    assert cv._one_plot_pane.object.layout.yaxis.type == "log"
    cv._one_plot_selector.value = "XRD cascade"
    ref = next(iter(x.refs.options.values()))
    x.refs.value = [ref]
    fig = cv._one_plot_pane.object
    assert fig.data[-1].name == "Si list"  # stick band below the patterns
    cv._one_plot_selector.value = "XRD vs state of charge"
    assert x.prof_exp.value == "EXP-0001" and x.prof_dir.value == "charge" and x.prof_cycle.value == 1
    fig = cv._one_plot_pane.object
    markers = next(t for t in fig.data if t.name == "scan potentials")
    assert list(markers.y) == pytest.approx(POTS)
    x.prof_dir.value = "discharge"
    assert any("no discharge data" in n for n in [x.notes.object])
    x.prof_dir.value = "charge"
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert x.hm_norm.value == "area" and not x.norm.visible and "relative" in x.hm_note.object
    hm = cv._one_plot_pane.object
    assert type(hm.data[0]).__name__ == "Heatmap" and any("Intensities are relative" in a.text for a in hm.layout.annotations)
    x.hm_norm.value = "peak"
    assert x.hm_peak.visible
    x.hm_peak.value = 47.3
    assert any("47.3" in a.text for a in cv._one_plot_pane.object.layout.annotations)


def test_the_star_captures_each_xrd_type_with_its_settings(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    kinds = {"XRD overlay": "xrd_compare", "XRD cascade": "xrd_cascade", "XRD vs state of charge": "xrd_soc", "XRD heatmap vs potential": "xrd_heatmap"}
    for label, kind in kinds.items():
        cv._one_plot_selector.value = label
        assert cv._one_star.widget.visible
        spec = cv.to_plot_spec(kind)
        assert spec.kind == kind and len(spec.experiments) == 3
        assert spec.analysis["processing"]["normalise"] == "max" and spec.analysis["processing"]["baseline"] == "snip"
    assert spec.analysis["heatmap"]["normalise"] == "area"  # the heatmap spec carries its (required) normalisation
    cv._one_plot_selector.value = "XRD vs state of charge"
    x.prof_cycle.value = 1
    assert cv.to_plot_spec("xrd_soc").analysis["profile"] == {"experiment_id": "EXP-0001", "cycle": 1, "direction": "charge"}


def _dashboard_with(app: KabalApp, kind: str, extra: dict[str, Any] | None = None, display: dict[str, Any] | None = None) -> tuple[str, str]:
    svc = XrdService(app.catalog)
    ids = [s.scan_id for s in svc.store.list_scans(experiment_id="EXP-0001")]
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("XRD board")
    spec = xr.make_spec(svc, kind, ids if kind != "xrd_pattern" else ids[:1], ProcessingParams(baseline="snip", normalise="max"), display or {}, extra)
    panel = store.add_panel(d.dashboard_id, spec, w=2, h=1)
    return d.dashboard_id, getattr(panel, "panel_id", None) or store.list_panels(d.dashboard_id)[0].panel_id


def test_editing_a_series_panel_opens_compare_and_update_writes_it_back(app: KabalApp) -> None:
    _dash, pid = _dashboard_with(app, "xrd_soc", {"profile": {"experiment_id": "EXP-0001", "cycle": 1, "direction": "charge"}})
    app._begin_edit_panel(pid)
    assert app.mode_switch.value == "Compare" and app._edit_session is not None
    cv = app.compare_view
    assert cv.active_one_plot_type == "XRD vs state of charge" and cv._xrd.prof_exp.value == "EXP-0001"
    assert len(cv._xrd.scans.value) == 3 and cv._xrd.auto_baseline.value is True
    assert cv._expanded_chrome.edit_box.visible  # Update panel / Cancel
    cv._xrd.norm.value = "area"
    app._update_edited_panel()
    assert app.mode_switch.value == "Dashboard"
    spec = DashboardStore(app.catalog).get_panel(pid).load_spec().spec
    assert spec.kind == "xrd_soc" and spec.analysis["processing"]["normalise"] == "area" and spec.analysis["profile"]["experiment_id"] == "EXP-0001"


def test_editing_a_heatmap_panel_restores_its_normalisation(app: KabalApp) -> None:
    _dash, pid = _dashboard_with(app, "xrd_heatmap", {"heatmap": {"normalise": "peak", "ref_two_theta": 47.3, "range": None}})
    app._begin_edit_panel(pid)
    x = app.compare_view._xrd
    assert app.compare_view.active_one_plot_type == "XRD heatmap vs potential" and x.hm_norm.value == "peak" and x.hm_peak.value == 47.3
    app._cancel_edit_panel()
    assert app.mode_switch.value == "Dashboard"


def test_editing_a_pattern_panel_opens_the_workspace_and_the_processing_stays_in_the_panel(app: KabalApp) -> None:
    _dash, pid = _dashboard_with(app, "xrd_pattern", display={"axis": "d", "window": [25.0, 35.0], "show_peaks": True})
    svc = XrdService(app.catalog)
    scan_id = DashboardStore(app.catalog).get_panel(pid).load_spec().spec.experiments[0].id
    stored_before = svc.store.require_scan(scan_id).processing
    app._begin_edit_panel(pid)
    ev = app.experiment_view
    assert app.mode_switch.value == "Experiment" and ev.expanded_plot_key == "xrd" and ev._xrd.is_open
    sv = ev._xrd.scan_view
    assert sv.scan_id == scan_id and sv.axis == "d" and sv.navigator.window == [25.0, 35.0] and sv.show_peaks.value
    assert sv.processing.baseline == "snip" and sv.processing.normalise == "max"  # the panel's processing
    assert sv.default_note.visible and sv.set_default_btn.visible and not sv.persist_processing
    assert ev._xrd.chrome.edit_box.visible
    sv.proc.smooth.value = True  # a change made while editing the panel
    assert svc.store.require_scan(scan_id).processing == stored_before  # ... does not touch the scan
    app._update_edited_panel()
    spec = DashboardStore(app.catalog).get_panel(pid).load_spec().spec
    assert spec.analysis["processing"]["smooth"] is True and spec.display["axis"] == "d"
    assert svc.store.require_scan(scan_id).processing == stored_before and sv.persist_processing  # the scan is still untouched
    # "Set as scan default" is the explicit way to store it
    app._begin_edit_panel(pid)
    sv.set_default_btn.clicks += 1
    assert svc.store.require_scan(scan_id).processing.smooth is True
    app._cancel_edit_panel()
    assert ev.expanded_plot_key is None and sv.persist_processing


def test_editing_a_pattern_panel_of_a_sample_only_scan(app: KabalApp) -> None:
    svc = XrdService(app.catalog)
    sid = next(s.scan_id for s in svc.store.list_scans() if s.name == "pristine")
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("Samples")
    store.add_panel(d.dashboard_id, xr.make_spec(svc, "xrd_pattern", [sid], ProcessingParams(), {}), w=1, h=1)
    pid = store.list_panels(d.dashboard_id)[0].panel_id
    app._begin_edit_panel(pid)
    ev = app.experiment_view
    assert ev.active_sample_scan_id == sid and ev.expanded_plot_key == "xrd" and ev._xrd.scan_view.scan_id == sid
    app._cancel_edit_panel()
    assert ev.expanded_plot_key is None
