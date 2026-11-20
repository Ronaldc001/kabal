"""Phase 11b (non-visual): XRD plot types in Compare - dropdown, picker restricted to experiments with XRD, side-panel controls, specs,
and the dashboard Edit round trip for XRD panels."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import panel as pn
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
from kabal.ui.xrd_compare import XRD_PLOT_TYPES
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
POTS = [3.0, 3.5, 4.0]


def _scan(name: str, pos: float, seed: int) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(
        name=name,
        two_theta=x,
        intensity=counts,
        wavelength=CU,
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"h{seed}",
    )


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


def _sid(app: KabalApp, name: str) -> str:
    return next(s.scan_id for s in XrdStore(app.catalog).list_scans() if s.name == name)


def test_xrd_types_are_in_the_plot_dropdown_only_when_the_project_has_xrd(app: KabalApp, tmp_path: Path) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    opts = list(cv._one_plot_selector.options)
    assert opts[:4] == ["Profile", "dQ/dV", "Capacity & CE", "Retention"]
    # operando is not offered: the scans have no timestamp inside the cycling
    assert opts[-7:] == [
        "XRD cascade",
        "XRD overlay",
        "XRD vs state of charge",
        "XRD heatmap vs potential",
        "XRD difference",
        "XRD phase evolution",
        "XRD peak windows",
    ]
    # a project without XRD does not offer them
    for s in XrdStore(app.catalog).list_scans():
        XrdStore(app.catalog).delete_scan(s.scan_id)
    cv.refresh()
    assert not any(o.startswith("XRD") for o in cv._one_plot_selector.options)


def test_xrd_operando_is_offered_only_when_the_scans_were_taken_during_the_cycling(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    assert "XRD operando" not in cv._one_plot_selector.options
    app.catalog.con.execute(
        "UPDATE datasets SET header_extra_json = ? WHERE dataset_id = 'D1'", ['{"started": "2026-01-01T10:00:00"}']
    )
    store = XrdStore(app.catalog)
    store.update_scan(
        _sid(app, "scan1"), acquired_at="2026-01-01T12:30:00"
    )  # 2.5 h after the start: the cycling lasts 2 h
    cv.refresh()
    assert "XRD operando" not in cv._one_plot_selector.options  # outside the cycling time range
    store.update_scan(_sid(app, "scan2"), acquired_at="2026-01-01T10:30:00")
    cv.refresh()
    assert "XRD operando" in cv._one_plot_selector.options
    cv._one_plot_selector.value = "XRD operando"
    assert cv._xrd.box.visible and cv._xrd._sec_operando.visible and len(cv._one_plot_pane.object.data) >= 1
    # the compared experiment loses the scan inside the cycling: the type is withdrawn and Compare falls back to the cascade
    store.update_scan(_sid(app, "scan2"), acquired_at="2026-01-02T10:30:00")
    cv.refresh()
    assert "XRD operando" not in cv._one_plot_selector.options and cv.active_one_plot_type == "XRD cascade"


def test_any_experiment_can_be_checked_while_an_xrd_plot_is_shown(app: KabalApp) -> None:
    """Regression: with an XRD plot active the Library used to hide the check boxes of experiments without XRD, so cycling / EIS
    experiments could not be added to a Compare selection. Every technique can be checked, in any mix."""
    cv = _to_compare(app, ["EXP-0001"])
    sb = app.sidebar
    cv._one_plot_selector.value = "XRD cascade"
    assert cv._xrd.is_active()
    assert sb._checkbox_map["EXP-0001"].visible and sb._checkbox_map["EXP-0002"].visible  # EXP-0002 has no XRD
    sb._checkbox_map["EXP-0002"].value = True  # the user ticks the cycling-only experiment
    assert sb.selected_comparison_experiment_ids == ["EXP-0001", "EXP-0002"]


def test_choosing_an_xrd_type_shows_the_xrd_controls_and_keeps_the_whole_picker(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001", "EXP-0002"])
    sb = app.sidebar
    assert cv._cycling.box.visible and not cv._xrd.box.visible
    cv._one_plot_selector.value = "XRD cascade"
    assert sb._checkbox_map["EXP-0001"].visible and sb._checkbox_map["EXP-0002"].visible
    assert cv._xrd.box.visible and not cv._cycling.box.visible
    assert cv._xrd.offset.visible and not cv._xrd.log_y.visible
    labels = list(cv._xrd.scans.options)
    assert any("scan1" in k for k in labels) and any("Sample · pristine" in k for k in labels)
    assert len(cv._xrd.scans.value) == 3  # the three scans of EXP-0001; the sample-only entry is offered, not selected
    assert cv._xrd.norm.value == "max" and cv._xrd.navigator.width == 10.0
    assert len(cv._one_plot_pane.object.data) == 3 and "No XRD scans for" in cv._xrd.notes.object
    cv._one_plot_selector.value = "Profile"
    assert (
        sb._checkbox_map["EXP-0001"].visible
        and sb._checkbox_map["EXP-0002"].visible
        and cv._cycling.box.visible
        and not cv._xrd.box.visible
    )


def test_compare_has_no_baseline_tools_and_each_scan_uses_its_active_processing(app: KabalApp) -> None:
    """C1: no baseline / smoothing / Kα2 controls in Compare; the per-scan Raw / Processed toggle replaces them."""
    cv = _to_compare(app, ["EXP-0001"])
    cv._one_plot_selector.value = "XRD overlay"
    x = cv._xrd
    for gone in ("auto_baseline", "proc", "options"):
        assert not hasattr(x, gone)
    names = " ".join(str(getattr(o, "name", "")) for o in x.box.select())
    assert "aseline" not in names and "Smooth" not in names and "Kα2" not in names and "Savitzky" not in names
    rows = (
        x._pattern_rows.objects
    )  # B3: one tidy row per selected experiment: its label and a dropdown of the patterns to use
    assert (
        len(rows) == 1
        and list(rows[0].objects[1].options.values()) == ["active", "raw"]
        and rows[0].objects[1].value == "active"
    )
    assert "EXP-0001" in rows[0].objects[0].object or "scans" in rows[0].objects[0].object
    assert not any(
        isinstance(o, pn.widgets.MultiChoice) and o.name == "Scans" for o in x.box.select()
    )  # the separate Scans picker is gone
    # scan1 gets a baseline in its own (stored) processing: Compare draws it processed ...
    store = XrdStore(app.catalog)
    id1 = _sid(app, "scan1")
    x.norm.value = "none"
    before = np.asarray(cv._one_plot_pane.object.data[0].y, dtype=float)
    store.set_processing(id1, ProcessingParams(baseline="snip"))
    cv.refresh()
    processed = np.asarray(cv._one_plot_pane.object.data[0].y, dtype=float)
    assert processed.mean() < before.mean() - 20  # the ~100 counts of background are subtracted
    # ... and raw when its toggle says so, without touching the other scans or the stored processing
    x._pattern_rows.objects[0].objects[1].value = "raw"
    assert id1 in x.raw_scans and x.raw_scans == set(x.scans.value)  # the choice is per experiment
    raw = np.asarray(cv._one_plot_pane.object.data[0].y, dtype=float)
    assert np.allclose(raw, before) and store.require_scan(id1).processing.baseline == "snip"
    assert x.selection()[id1] == ProcessingParams() and x.selection()[_sid(app, "scan2")] == ProcessingParams()


def test_the_window_applies_to_all_patterns_at_once(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    for label in ("XRD overlay", "XRD cascade", "XRD difference"):
        cv._one_plot_selector.value = label
        x.navigator._set([27.0, 30.0], notify=True)
        fig = cv._one_plot_pane.object
        assert list(fig.layout.xaxis.range) == pytest.approx([27.0, 30.0]), label
        x.navigator.reset()
    x.axis.value = "d"
    assert x.navigator.width_input.name == "Window width (Å)"  # follows the unit of the axis
    x.axis.value = "2theta"


def test_overlay_cascade_with_sticks_soc_heatmap_difference_and_tracking_through_the_controls(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD overlay"
    assert len(cv._one_plot_pane.object.data) == 3
    x.log_y.value = True
    assert cv._one_plot_pane.object.layout.yaxis.type == "log"
    cv._one_plot_selector.value = "XRD cascade"
    x.scan_order.value = "potential"  # 2026-11-20: the default is the reaction path; this test checks the shared potential axis
    ref = next(iter(x.refs.options.values()))
    x.refs.value = [ref]
    assert cv._one_plot_pane.object.data[-1].name == "Si list"  # stick band below the patterns
    cv._one_plot_selector.value = "XRD vs state of charge"
    assert x.prof_exp.value == "EXP-0001" and x.prof_dir.value == "charge" and x.prof_cycle.value == 1
    markers = next(t for t in cv._one_plot_pane.object.data if t.name == "scan potentials")
    assert list(markers.y) == pytest.approx(POTS)
    x.prof_dir.value = "discharge"
    assert "no discharge data" in x.notes.object
    x.prof_dir.value = "charge"
    # heatmap: the rows are ordered by potential whatever the order of the scans, and scans without E are left out with a note
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert x.hm_norm.value == "area" and not x.norm.visible and "relative" in x.hm_note.object
    x.scans.value = list(reversed(x.scans.value))
    hm = cv._one_plot_pane.object
    assert type(hm.data[0]).__name__ == "Heatmap" and list(hm.data[0].y) == pytest.approx(sorted(POTS))
    assert any("Intensities are relative" in a.text for a in hm.layout.annotations)
    no_e = _sid(app, "pristine")
    x.scans.value = [*x.scans.value, no_e]
    assert "no potential" in x.notes.object and len(cv._one_plot_pane.object.data[0].y) == 3
    x.scans.value = [v for v in x.scans.value if v != no_e]
    x.hm_norm.value = "peak"
    assert x.hm_peak.visible
    x.hm_peak.value = 47.3
    assert any("47.3" in a.text for a in cv._one_plot_pane.object.layout.annotations)
    # difference against a reference scan
    cv._one_plot_selector.value = "XRD difference"
    assert x._sec_diff.visible and x.diff_ref.value == _sid(app, "scan1")
    fig = cv._one_plot_pane.object
    diffs = lambda f: sorted(t.name for t in f.data if " − " in t.name)
    assert diffs(fig) == ["scan2 − scan1", "scan3 − scan1"] and "Difference" in fig.layout.yaxis2.title.text
    x.diff_ref.value = _sid(app, "scan3")
    assert diffs(cv._one_plot_pane.object) == ["scan1 − scan3", "scan2 − scan3"]
    # phase evolution against the potential (B5)
    cv._one_plot_selector.value = "XRD phase evolution"
    assert x._sec_evol.visible and x._sec_refs.visible and not x._sec_axis.visible
    x.refs.value = []
    assert "reference phase" in x.notes.object  # nothing chosen yet: it says what to do
    x.refs.value = [ref]
    fig = cv._one_plot_pane.object
    lines = [t for t in fig.data if t.name and t.name.startswith("Si list") and t.mode == "lines+markers"]
    assert len(lines) == 1 and fig.layout.xaxis.title.text == "Potential (V)"
    assert sorted(x_ for x_ in lines[0].x if x_ is not None) == pytest.approx(
        POTS
    )  # drawn in the order of measurement (acquisition time), whatever the potentials do
    assert "one line per phase" not in x.notes.object and "order of measurement" in x.notes.object


def test_the_star_captures_each_xrd_type_with_its_settings(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    store = XrdStore(app.catalog)
    store.set_processing(_sid(app, "scan1"), ProcessingParams(baseline="snip", snip_iterations=45))
    cv.refresh()
    kinds = {
        "XRD overlay": "xrd_compare", "XRD cascade": "xrd_cascade", "XRD vs state of charge": "xrd_soc",
        "XRD heatmap vs potential": "xrd_heatmap", "XRD difference": "xrd_diff", "XRD phase evolution": "xrd_phase_evol",
    }  # fmt: skip
    for label, kind in kinds.items():
        cv._one_plot_selector.value = label
        assert cv._one_star.widget.visible
        spec = cv.to_plot_spec(kind)
        assert spec.kind == kind and len(spec.experiments) == 3
        # the processing each scan has NOW travels with the panel
        assert (
            spec.analysis["scan_processing"][_sid(app, "scan1")]["baseline"] == "snip"
            and spec.analysis["scan_processing"][_sid(app, "scan1")]["snip_iterations"] == 45
        )
        assert (
            spec.analysis["scan_processing"][_sid(app, "scan2")]["baseline"] == "none"
            and spec.analysis["raw_scans"] == []
        )
    assert spec.analysis["evolution"] == {"window_deg": 1.0, "normalise": "max"}
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert cv.to_plot_spec("xrd_heatmap").analysis["heatmap"]["normalise"] == "area"
    cv._one_plot_selector.value = "XRD difference"
    assert cv.to_plot_spec("xrd_diff").analysis["diff"]["reference_scan_id"] == _sid(app, "scan1")
    cv._one_plot_selector.value = "XRD vs state of charge"
    x.prof_cycle.value = 1
    assert cv.to_plot_spec("xrd_soc").analysis["profile"] == {
        "experiment_id": "EXP-0001",
        "cycle": 1,
        "direction": "charge",
    }
    x._pattern_rows.objects[0].objects[1].value = "raw"
    spec = cv.to_plot_spec("xrd_soc")
    assert sorted(spec.analysis["raw_scans"]) == sorted(x.scans.value) and spec.analysis["scan_processing"] == {}
    assert all(p.endswith("|raw") for p in spec.analysis["patterns"])


def test_a_dashboard_panel_looks_like_the_compare_plot(app: KabalApp) -> None:
    """The recipe of every XRD type draws the same traces as Compare did (the processing is in the panel, not looked up again)."""
    from kabal.ui.panel_render import RenderResult

    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    store = XrdStore(app.catalog)
    store.set_processing(_sid(app, "scan1"), ProcessingParams(baseline="snip"))
    cv._one_plot_selector.value = "XRD cascade"
    x._pattern_rows.objects[0].objects[1].value = "raw"
    labels = (
        "XRD cascade",
        "XRD overlay",
        "XRD vs state of charge",
        "XRD difference",
        "XRD heatmap vs potential",
        "XRD phase evolution",
    )
    for label in labels:
        cv._one_plot_selector.value = label
        spec = cv.to_plot_spec(XRD_PLOT_TYPES[label])
        live = cv._one_plot_pane.object
        res = RenderResult(kind=spec.kind)
        xr.render_xrd_spec(spec, app.catalog, res)
        assert res.figure is not None and len(res.figure.data) == len(live.data), label
        for tp, tl in zip(res.figure.data, live.data, strict=True):
            for attr in ("x", "y", "z"):
                a, b = getattr(tp, attr, None), getattr(tl, attr, None)
                if a is not None and b is not None:
                    assert np.allclose(np.asarray(a, dtype=float), np.asarray(b, dtype=float), equal_nan=True), (
                        label,
                        attr,
                    )
    # processing changed in the scan after the panel was made: the panel does not move
    cv._one_plot_selector.value = "XRD cascade"
    snapshot = cv.to_plot_spec("xrd_cascade")
    before = RenderResult(kind="xrd_cascade")
    xr.render_xrd_spec(snapshot, app.catalog, before)
    store.set_processing(_sid(app, "scan1"), ProcessingParams(baseline="snip", snip_iterations=500))
    x.svc.clear_cache()
    after = RenderResult(kind="xrd_cascade")
    xr.render_xrd_spec(snapshot, app.catalog, after)
    assert np.allclose(
        np.asarray(before.figure.data[0].y, dtype=float), np.asarray(after.figure.data[0].y, dtype=float)
    )


def test_numbers_typed_in_compare_are_debounced_and_show_the_badge_near_the_plot(
    app: KabalApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    from kabal.ui import debounce

    cv = _to_compare(app, ["EXP-0001"])
    cv._one_plot_selector.value = "XRD cascade"
    x = cv._xrd
    assert cv._updating.pane in cv._plots_region.objects and x.updating is cv._updating
    monkeypatch.setattr(debounce, "DELAY_S", 0.15)
    calls: list[int] = []
    real = cv.refresh
    cv.refresh = lambda: (calls.append(1), real())  # type: ignore[method-assign]
    for v in (0.5, 0.6, 0.7, 0.8):
        x.offset.value = v
    assert cv._updating.visible and not calls
    time.sleep(0.5)
    assert len(calls) == 1 and not cv._updating.visible  # one redraw after the last change
    x.grid.value = True  # a check box acts at once
    assert len(calls) == 2


def _dashboard_with(
    app: KabalApp, kind: str, extra: dict[str, Any] | None = None, display: dict[str, Any] | None = None
) -> tuple[str, str]:
    svc = XrdService(app.catalog)
    ids = [s.scan_id for s in svc.store.list_scans(experiment_id="EXP-0001")]
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("XRD board")
    disp = (
        {"normalise": "max", **(display or {})}
        if kind in ("xrd_soc", "xrd_cascade", "xrd_compare", "xrd_diff")
        else (display or {})
    )
    spec = xr.make_spec(
        svc,
        kind,
        ids if kind != "xrd_pattern" else ids[:1],
        ProcessingParams(baseline="snip", normalise="max"),
        disp,
        extra,
    )
    panel = store.add_panel(d.dashboard_id, spec, w=2, h=1)
    return d.dashboard_id, getattr(panel, "panel_id", None) or store.list_panels(d.dashboard_id)[0].panel_id


def test_editing_a_series_panel_opens_compare_and_update_writes_it_back(app: KabalApp) -> None:
    _dash, pid = _dashboard_with(
        app, "xrd_soc", {"profile": {"experiment_id": "EXP-0001", "cycle": 1, "direction": "charge"}}
    )
    app._begin_edit_panel(pid)
    assert app.mode_switch.value == "Compare" and app._edit_session is not None
    cv = app.compare_view
    assert cv.active_one_plot_type == "XRD vs state of charge" and cv._xrd.prof_exp.value == "EXP-0001"
    assert len(cv._xrd.scans.value) == 3 and cv._xrd.norm.value == "max"
    assert cv._expanded_chrome.edit_box.visible  # Update panel / Cancel
    cv._xrd.norm.value = "area"
    app._update_edited_panel()
    assert app.mode_switch.value == "Dashboard"
    spec = DashboardStore(app.catalog).get_panel(pid).load_spec().spec
    assert (
        spec.kind == "xrd_soc"
        and spec.display["normalise"] == "area"
        and spec.analysis["profile"]["experiment_id"] == "EXP-0001"
    )
    assert set(spec.analysis["scan_processing"]) == {
        s.scan_id for s in XrdStore(app.catalog).list_scans(experiment_id="EXP-0001")
    }


def test_editing_a_heatmap_panel_restores_its_normalisation(app: KabalApp) -> None:
    _dash, pid = _dashboard_with(
        app, "xrd_heatmap", {"heatmap": {"normalise": "peak", "ref_two_theta": 47.3, "range": None}}
    )
    app._begin_edit_panel(pid)
    x = app.compare_view._xrd
    assert (
        app.compare_view.active_one_plot_type == "XRD heatmap vs potential"
        and x.hm_norm.value == "peak"
        and x.hm_peak.value == 47.3
    )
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
    assert (
        sv.options_card.visible and sv.default_note.visible and sv.set_default_btn.visible and not sv.persist_processing
    )
    assert ev._xrd.chrome.edit_box.visible
    sv.proc.smooth.value = True  # a change made while editing the panel
    assert svc.store.require_scan(scan_id).processing == stored_before  # ... does not touch the scan
    app._update_edited_panel()
    spec = DashboardStore(app.catalog).get_panel(pid).load_spec().spec
    assert spec.analysis["processing"]["smooth"] is True and spec.display["axis"] == "d"
    assert (
        svc.store.require_scan(scan_id).processing == stored_before and sv.persist_processing
    )  # the scan is still untouched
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


def test_editing_a_series_panel_with_a_sample_only_scan_ticks_it_in_the_library(app: KabalApp) -> None:
    svc = XrdService(app.catalog)
    ids = [s.scan_id for s in svc.store.list_scans(experiment_id="EXP-0001")]
    sample = _sid(app, "pristine")
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("Mixed")
    spec = xr.make_spec(
        svc,
        "xrd_cascade",
        [sample, *ids],
        ProcessingParams(),
        {"normalise": "max"},
        {"raw_scans": [], "scan_processing": {}},
    )
    store.add_panel(d.dashboard_id, spec, w=2, h=1)
    pid = store.list_panels(d.dashboard_id)[0].panel_id
    app._begin_edit_panel(pid)
    cv = app.compare_view
    assert (
        app.mode_switch.value == "Compare"
        and cv.selected_scan_ids == [sample]
        and app.sidebar.compared_scan_ids == [sample]
    )
    assert sample in cv._xrd.scans.value and len(cv._xrd.scans.value) == 4
    app._cancel_edit_panel()


def test_the_new_series_kinds_edit_in_compare_and_come_back_unchanged(app: KabalApp) -> None:
    svc = XrdService(app.catalog)
    ids = [s.scan_id for s in svc.store.list_scans(experiment_id="EXP-0001")]
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("More")
    base = {
        "raw_scans": [ids[2]],
        "scan_processing": {ids[0]: xr.processing_to_dict(ProcessingParams(baseline="snip"))},
    }
    specs = {
        "xrd_diff": xr.make_spec(svc, "xrd_diff", ids, ProcessingParams(), {"normalise": "max"}, {**base, "diff": {"reference_scan_id": ids[1]}}),
        "xrd_peak_track": xr.make_spec(svc, "xrd_peak_track", ids, ProcessingParams(), {"x_mode": "potential"}, {**base, "tracking": {"center": 28.55, "window_deg": 1.2, "gate_deg": 0.4, "max_gap": 1}}),
    }  # fmt: skip
    for spec in specs.values():
        store.add_panel(d.dashboard_id, spec, w=2, h=1)
    panels = {store.get_panel(p.panel_id).load_spec().spec.kind: p.panel_id for p in store.list_panels(d.dashboard_id)}
    app._begin_edit_panel(panels["xrd_diff"])
    x = app.compare_view._xrd
    assert (
        app.compare_view.active_one_plot_type == "XRD difference"
        and x.diff_ref.value == ids[1]
        and x.raw_scans == {ids[2]}
    )
    app._update_edited_panel()
    got = store.get_panel(panels["xrd_diff"]).load_spec().spec
    assert got.analysis["diff"]["reference_scan_id"] == ids[1] and got.analysis["raw_scans"] == [ids[2]]
    app._begin_edit_panel(panels["xrd_peak_track"])
    assert (
        app.compare_view.active_one_plot_type == "XRD reflection tracking"
        and x.trk_center.value == 28.55
        and x.trk_window.value == 1.2
        and x.trk_gap.value == 1
    )
    app._update_edited_panel()
    got = store.get_panel(panels["xrd_peak_track"]).load_spec().spec
    assert got.analysis["tracking"] == {"center": 28.55, "window_deg": 1.2, "gate_deg": 0.4, "max_gap": 1}


def test_scan_state_is_set_with_the_scan_chips_and_the_phase_evolution_in_compare_uses_it(app: KabalApp) -> None:
    """State and cycle are two chips of the open scan's metadata line (the only place they are edited); Compare has no state section."""
    from kabal.ui.xrd_widgets import CHIP_MENU_AMBER_CSS

    sec = app.experiment_view._xrd
    sec.set_experiment("EXP-0001")
    store = XrdStore(app.catalog)
    ids = [s.scan_id for s in store.list_scans(experiment_id="EXP-0001")]
    assert len(ids) == 3
    assert not hasattr(sec, "ws_state_box") and not hasattr(sec, "scan_list")  # the "Scans: state and cycle" panel is gone
    sec.open_workspace()
    sv = sec.scan_view
    # 2026-11-20 (the user's item 4): Scan properties has State and Cycle again, one stored value with these chips
    assert sv.p_state in sv.props_box.objects and sv.p_cycle in sv.props_box.objects
    chips = sv.state_chips
    assert list(chips.state_menu.items) == ["Unknown", "Pristine", "Discharged", "Charged"]
    assert chips.state_menu.name == "Unknown" and CHIP_MENU_AMBER_CSS in chips.state_menu.stylesheets  # unknown = amber
    assert chips.cycle_menu.name == "C1" and CHIP_MENU_AMBER_CSS not in chips.cycle_menu.stylesheets
    assert chips.state_menu in sv.chips_row.objects and chips.cycle_menu in sv.chips_row.objects

    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD phase evolution"
    assert not hasattr(x, "_sec_state")  # the section was removed from Compare
    x.refs.value = [next(iter(x.refs.options.values()))]
    main = lambda: next(
        t
        for t in cv._one_plot_pane.object.data
        if t.name and t.name.startswith("Si list") and t.mode == "lines+markers"
    )
    symbols = lambda: [s for s, y in zip(main().marker.symbol, main().y, strict=True) if y is not None]
    assert set(symbols()) == {"circle"}  # no state known: markers only

    for sid in ids[:2]:  # the state chip's menu: Discharged for two scans
        sv.show_scan(sid)
        chips.state_menu.clicked = "Discharged"
        assert chips.state_menu.name == "Discharged" and CHIP_MENU_AMBER_CSS not in chips.state_menu.stylesheets
    assert [store.require_scan(i).meta.get("state") for i in ids] == ["discharged", "discharged", None]
    cv.refresh()
    assert symbols().count("triangle-down") == 2  # ▼ for the two discharged scans

    sv.show_scan(ids[2])
    chips.state_menu.clicked = "Pristine"
    chips.cycle_menu.clicked = "C3"
    assert store.require_scan(ids[2]).cycle == 3 and chips.cycle_menu.name == "C3"
    chips.cycle_menu.clicked = "Other…"  # a higher cycle is typed
    assert chips.cycle_other.visible
    chips.cycle_other.value = 14
    assert store.require_scan(ids[2]).cycle == 14 and chips.cycle_menu.name == "C14" and not chips.cycle_other.visible
    cv.refresh()
    assert "square" in symbols()

    sv.show_scan(ids[0])
    assert chips.state_menu.name == "Discharged"
    chips.state_menu.clicked = "Unknown"
    assert store.require_scan(ids[0]).meta.get("state") is None and CHIP_MENU_AMBER_CSS in chips.state_menu.stylesheets

    # read from the file name and not confirmed: amber; picking the value shown confirms it
    meta = dict(store.require_scan(ids[1]).meta)
    meta["filename_tokens"] = {"state": {"value": "discharged", "confirmed": False}, "cycle": {"value": 1, "confirmed": False}}
    store._write_meta(ids[1], meta)
    sv.show_scan(ids[1])
    assert CHIP_MENU_AMBER_CSS in chips.state_menu.stylesheets and CHIP_MENU_AMBER_CSS in chips.cycle_menu.stylesheets
    chips.state_menu.clicked = "Discharged"
    chips.cycle_menu.clicked = "C1"
    assert CHIP_MENU_AMBER_CSS not in chips.state_menu.stylesheets and CHIP_MENU_AMBER_CSS not in chips.cycle_menu.stylesheets
    assert not {"state", "cycle"} & set(store.require_scan(ids[1]).unconfirmed_tokens)


def _highlight_matches_the_plot(cv: Any) -> None:
    from kabal.ui.compare_view import XRD_BUTTON
    from kabal.ui.xrd_compare import XRD_PLOT_TYPES

    shown = XRD_BUTTON if cv.active_one_plot_type in XRD_PLOT_TYPES else cv.active_one_plot_type
    assert cv._plot_buttons.value == shown, (cv._plot_buttons.value, cv.active_one_plot_type, list(cv._plot_buttons.options))


def test_the_highlighted_plot_button_always_matches_the_active_plot(app: KabalApp) -> None:
    """Regression: with an XRD plot active, adding a cycling-only experiment left Profile highlighted on an XRD cascade."""
    cv = _to_compare(app, ["EXP-0001"])
    cv._one_plot_selector.value = "XRD cascade"
    _highlight_matches_the_plot(cv)
    for exps in (["EXP-0001", "EXP-0002"], ["EXP-0002", "EXP-0001"], ["EXP-0001"]):  # add / reorder / remove the cycling-only one
        app.sidebar.set_comparison(exps)
        cv.set_selected_experiments(exps)
        cv.refresh()
        assert cv.active_one_plot_type == "XRD cascade"
        _highlight_matches_the_plot(cv)
    cv._one_plot_selector.value = "Capacity & CE"
    _highlight_matches_the_plot(cv)
    cv._one_plot_selector.value = "XRD overlay"  # another XRD view: the one XRD button stays highlighted
    _highlight_matches_the_plot(cv)
    app.sidebar.set_comparison(["EXP-0002"])  # no XRD in the selection: the plot falls back to a cycling one, highlighted
    cv.set_selected_experiments(["EXP-0002"])
    cv.refresh()
    assert cv.active_one_plot_type not in XRD_PLOT_TYPES
    _highlight_matches_the_plot(cv)


def test_reference_window_heatmap_options_and_peak_windows_in_the_controls(app: KabalApp) -> None:
    """Part D (2026-11-17): the reference window is a project setting, the heatmap modes are in the spec, windows are saved."""
    from kabal.core import plotspec as ps

    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert x.hm_mode.visible and x.hm_clip.value == 99.0 and not x._sec_ref.visible
    x.hm_norm.value = "ref_area"
    assert x._sec_ref.visible  # the window card shows when it is needed
    x.ref_lo.value, x.ref_hi.value = 28.0, 29.2
    from kabal.core.xrd.geometry import window_to_q

    lam = x._window_unit()[1]
    want_q = window_to_q(28.0, 29.2, "2theta", lam)  # the project keeps the window in Q, whatever the radiation
    assert XrdStore(app.catalog).reference_window_q() == pytest.approx(want_q, abs=1e-5)
    x.hm_column.value = True
    x.hm_noise_k.value = 4.0
    spec = x.to_spec(with_provenance=False)
    h = spec.analysis["heatmap"]
    assert h["ref_window_q"] == pytest.approx(list(want_q), abs=1e-5) and h["column_norm"] is True and h["noise_k"] == 4.0 and h["mode"] == "intensity"
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    out = x.figure()
    assert out.figure.data and any("own maximum" in n for n in out.notes)
    x.hm_mode.value = "difference"
    assert x.hm_ref.visible and x.hm_column.disabled and x.heatmap_norm()["column_norm"] is False
    # peak windows are validated and saved with the project
    cv._one_plot_selector.value = "XRD peak windows"
    x.win_text.value = "Main: 28.0-29.2\nOther: 47-48"
    from kabal.core.xrd.windows import parse_windows, windows_from_q, windows_text

    stored = parse_windows(XrdStore(app.catalog).peak_windows_q_text())  # kept in Q, shown back in 2θ
    assert windows_text(windows_from_q(stored, "2theta", lam)) == "Main: 28–29.2\nOther: 47–48"
    out = x.figure()
    assert out.figure.data and not any("Line" in n for n in out.notes)
    spec = x.to_spec(with_provenance=False)
    assert spec.kind == "xrd_window_track" and len(spec.analysis["windows_q"]) == 2 and spec.analysis["windows"] == []
    assert windows_text(windows_from_q(parse_windows("\n".join(spec.analysis["windows_q"])), "2theta", lam)) == "Main: 28–29.2\nOther: 47–48"
    x.win_text.value = "garbage"
    assert any("Line 1" in n for n in x.figure().notes)  # never silently dropped


def test_a_window_dragged_on_the_pattern_sets_the_reference_peak(app: KabalApp) -> None:
    """2026-11-18: drag the reference window on the pattern plot (2θ axis, "Reference peak (area)"), like the XPS Align window."""
    from kabal.ui import window_drag

    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD cascade"
    x.norm.value = "ref_area"
    x.axis.value = "2theta"
    out = x.figure()
    assert out.figure.data, out.notes
    assert out.figure.layout.dragmode == "select"
    helpers = [t for t in out.figure.data if t.meta == window_drag.HELPER_META]
    assert len(helpers) == 1 and helpers[0].showlegend is False
    assert any("Drag a window" in n for n in out.notes)
    # the pane reports a box selection: the window is stored with the project, rounded to 0.01°
    cv._one_plot_pane.object = out.figure
    x._watch_pane()
    cv._one_plot_pane.selected_data = {"range": {"x": [29.234, 28.0]}}
    assert (x.ref_lo.value, x.ref_hi.value) == pytest.approx((28.0, 29.234), abs=1e-3)
    stored_q = XrdStore(app.catalog).reference_window_q()
    assert stored_q is not None and stored_q == pytest.approx(x.reference_window_q(), abs=1e-5)
    cv._one_plot_pane.selected_data = {"range": {"x": [30.0, 30.01]}}  # too narrow: ignored
    assert x.reference_window_q() == pytest.approx(stored_q, abs=1e-5)
    x.norm.value = "max"  # without the reference normalisation a drag does nothing
    cv._one_plot_pane.selected_data = {"range": {"x": [40.0, 41.0]}}
    assert x.reference_window_q() == pytest.approx(stored_q, abs=1e-5)
    assert x.figure().figure.layout.dragmode != "select"


@pytest.fixture()
def lazy_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The app with the lazy cards switched on (they are off in the app, see ``LAZY_CARDS``)."""
    monkeypatch.setattr("kabal.ui.experiment_view.LAZY_CARDS", True)
    yield from app.__wrapped__(tmp_path)


def test_the_xrd_and_xps_cards_are_built_only_for_an_experiment_that_has_the_technique(lazy_app: KabalApp) -> None:
    """2026-11-18: the Experiment view builds its XRD / XPS cards lazily (EXP-0002 has no XRD)."""
    ev = lazy_app.experiment_view
    assert not ev._xrd.built and not ev._xps.built  # nothing built at start-up
    assert ev._xps.edit_drawer is not None  # but the page already has the XPS edit drawer to mount
    ev.set_active_experiment("EXP-0002")
    assert not ev._xrd.built and not ev._xps.built and ev._grid_row_xrd.visible is False
    ev.refresh_stars()  # a refresh that runs for every experiment does not build them either
    ev.show_edit_box(None)
    ev.collapse_expanded_quiet()
    assert not ev._xrd.built
    ev.set_active_experiment("EXP-0001")
    assert ev._xrd.built and ev._grid_row_xrd.visible is True and ev._xrd.card in ev._grid_row_xrd.objects
    ev.set_active_experiment("EXP-0002")  # a built card hides again for an experiment without scans
    assert ev._grid_row_xrd.visible is False


def test_the_heatmap_and_peak_windows_x_axis_can_be_q_or_d_with_each_scans_own_wavelength(app: KabalApp) -> None:
    """2026-11-18: heatmap x axis 2θ / Q / d; with Cu and Mo scans mixed only Q and d work; Peak windows report centre / FWHM per axis."""
    import numpy as np

    from kabal.core import plotspec as ps
    from kabal.core.xrd.model import Wavelength

    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    store = XrdStore(app.catalog)
    cv._one_plot_selector.value = "XRD cascade"  # the scans of the experiment are listed once an XRD view is active
    ids = list(x.scans.value)
    assert len(ids) >= 2
    store.set_wavelength([ids[0]], Wavelength(ka1=0.7093, ka2=0.7136, ratio=0.5, source="user"))  # one Mo scan among Cu ones
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert x.axis.visible  # the selector is there for the heatmap
    x.hm_norm.value = "area"
    x.axis.value = "2theta"
    out = x.figure()
    assert not out.figure.data and any("Q or d" in n for n in out.notes)  # mixed wavelengths: 2θ is refused, and says what to do
    x.axis.value = "Q"
    out = x.figure()
    hm = next(t for t in out.figure.data if t.type == "heatmap")
    q = np.asarray(hm.x, dtype=float)
    assert out.figure.layout.xaxis.title.text == "Q (Å⁻¹)" and np.all(np.diff(q) > 0) and "Q %{x" in hm.hovertemplate
    from kabal.core.xrd.geometry import two_theta_to_q

    scans = [store.require_scan(i) for i in ids]
    lams = [float(s_.wavelength.ka1) for s_ in scans]
    assert abs(lams[0] - 0.7093) < 1e-9 and any(abs(lam - 0.7093) > 0.1 for lam in lams[1:])  # Mo among Cu: really mixed
    lo = max(float(two_theta_to_q(s_.two_theta_min, lam)) for s_, lam in zip(scans, lams, strict=True))
    hi = min(float(two_theta_to_q(s_.two_theta_max, lam)) for s_, lam in zip(scans, lams, strict=True))
    assert abs(q[0] - lo) < 1e-9 and q[-1] <= hi + 1e-9  # the Q range every scan covers, whatever its radiation
    assert any("each is converted to Q" in n for n in out.notes) and "Å⁻¹ (Q)" in out.notes[-1] + " ".join(out.notes)
    x.axis.value = "d"
    out = x.figure()
    hm = next(t for t in out.figure.data if t.type == "heatmap")
    d = np.asarray(hm.x, dtype=float)
    assert out.figure.layout.xaxis.title.text == "d (Å)" and np.all(np.diff(d) > 0)  # increasing d
    assert abs(d[0] - 2 * np.pi / q[-1]) < 1e-9 and "non-linear" in hm.hovertemplate
    assert any("not linear" in n for n in out.notes)
    # the axis is part of the ☆ panel and survives the round trip
    spec = x.to_spec(with_provenance=False)
    assert spec.display["axis"] == "d"
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    # peak windows: the windows, centre and FWHM in the chosen unit
    cv._one_plot_selector.value = "XRD peak windows"
    x.win_text.value = "Main: 27.5-29.5"
    assert x.figure().figure.layout.yaxis2.title.text == "Centre (° 2θ)"
    x.wt_axis.value = "Q"
    qf = x.figure()
    assert qf.figure.layout.yaxis2.title.text == "Centre (Å⁻¹ (Q))" and qf.figure.layout.yaxis3.title.text == "FWHM (Å⁻¹ (Q))"
    assert qf.figure.data and any("converted with each scan's own wavelength" in n for n in qf.notes)
    assert x.to_spec(with_provenance=False).display["axis"] == "Q"


def test_switching_the_window_axis_shows_the_same_windows_in_another_unit(app: KabalApp) -> None:
    """2026-11-18: the reference and peak windows are typed in 2θ, Q or d; the project keeps them in Q, so switching loses nothing."""
    from kabal.core.xrd.geometry import two_theta_to_q
    from kabal.core.xrd.windows import parse_windows

    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD peak windows"
    lam = x._window_unit()[1]
    x.ref_lo.value, x.ref_hi.value = 28.0, 29.2
    x.win_text.value = "Main: 28.0-29.2"
    before = XrdStore(app.catalog).reference_window_q()
    x.ref_axis.value = "Q"  # the selector in the Reference peak card drives the one in Peak windows too
    assert x.wt_axis.value == "Q" and x.ref_lo.name == "Reference peak from (Å⁻¹)"
    assert x.ref_lo.value == pytest.approx(float(two_theta_to_q(28.0, lam)), abs=1e-3)
    w = parse_windows(x.win_text.value)[0]
    assert w.lo == pytest.approx(float(two_theta_to_q(28.0, lam)), abs=1e-3) and w.hi == pytest.approx(float(two_theta_to_q(29.2, lam)), abs=1e-3)
    assert XrdStore(app.catalog).reference_window_q() == pytest.approx(before, abs=1e-6)
    x.wt_axis.value = "d"
    assert x.ref_axis.value == "d" and x.ref_lo.value < x.ref_hi.value and 3.0 < x.ref_lo.value < 3.2
    x.wt_axis.value = "2theta"
    assert (x.ref_lo.value, x.ref_hi.value) == pytest.approx((28.0, 29.2), abs=1e-3)
    assert XrdStore(app.catalog).reference_window_q() == pytest.approx(before, abs=1e-6)
