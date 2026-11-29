"""Phase 11c (non-visual): the XRD workspace flow: scan selector, Pattern | Processing | Peaks | Phases, Raw / Processed data, the active
processing line, the star capturing everything, debounced numeric inputs and the reference-phase list."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.ui import debounce, figure_cache
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from kabal.ui.panel_render import RenderResult
from kabal.ui.xrd_widgets import active_processing_line
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")


def _scan(name: str, pos: float, seed: int, background: float = 100.0) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (background, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(
        name=name,
        two_theta=x,
        intensity=counts,
        wavelength=CU,
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"w{seed}",
    )


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "xrd_flow.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    store = XrdStore(cat)
    store.add_scan(_scan("pristine", 28.45, 2), batch="B21", scan_type="pristine", experiment_id="EXP-0001")
    store.add_scan(
        _scan("charged", 28.60, 4), batch="B21", scan_type="ex-situ", experiment_id="EXP-0001", potential_V=2.4
    )
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _sid(app: KabalApp, name: str) -> str:
    return next(s.scan_id for s in XrdStore(app.catalog).list_scans() if s.name == name)


def _open(app: KabalApp, name: str = "pristine"):
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.scan_select.value = _sid(app, name)
    sec.open_workspace()
    return sec, sec.scan_view


def _first_y(fig: Any) -> np.ndarray:
    return np.asarray(fig.data[0].y, dtype=float)


# ------------------------------------------------------------------------------------------------------------- B1


def test_the_scan_selector_is_at_the_top_of_the_workspace_and_all_tabs_follow_it(app: KabalApp) -> None:
    sec, sv = _open(app)
    assert (
        sec.ws_scan_box.visible and sec.ws_scan_box is sec.layout.objects[1].objects[0]
    )  # first thing of the main area
    assert set(sec.ws_scan.options.values()) == {_sid(app, "pristine"), _sid(app, "charged")}
    for tab in range(4):
        sv.tabs.active = tab
        sec.ws_scan.value = _sid(app, "charged")
        assert sv.scan_id == _sid(app, "charged") and "charged" in sv.header.object
        sec.ws_scan.value = _sid(app, "pristine")
        assert sv.scan_id == _sid(app, "pristine") and "pristine" in sv.header.object
        assert sv.tabs.active == tab  # the tab stays while the scan changes


def test_the_selector_is_hidden_when_the_experiment_has_one_scan(app: KabalApp) -> None:
    XrdStore(app.catalog).delete_scan(_sid(app, "charged"))
    sec, _sv = _open(app)
    assert not sec.ws_scan_box.visible


# ------------------------------------------------------------------------------------------------------------- B2


def test_tabs_and_the_pattern_data_toggle(app: KabalApp) -> None:
    _sec, sv = _open(app)
    assert list(sv.TABS) == ["Pattern", "Processing", "Peaks", "Phases"]
    assert list(sv.pat_view.options) == ["Raw", "Processed", "Both"] and sv.pat_view.value == "processed"
    sv._use_baseline(ProcessingParams(baseline="snip"))
    sv.tabs.active = 0
    sv.pat_view.value = "raw"
    raw = _first_y(sv.pattern_plot.object)
    sv.pat_view.value = "processed"
    processed = _first_y(sv.pattern_plot.object)
    sv.pat_view.value = "both"
    both = sv.pattern_plot.object
    assert len(both.data) == 2 and {t.name for t in both.data} == {"pristine", "raw"}
    assert (
        raw.max() > processed.max() + 30 and processed.min() < raw.min() - 30
    )  # the baseline (~100 counts) is gone from the processed trace


def test_the_active_processing_is_always_summarised(app: KabalApp) -> None:
    _sec, sv = _open(app)
    # the status line: "Version: [Active processing ▾] · no baseline · Kα2 off"
    assert sv.version_sel in sv.status_row.objects and sv.active_line in sv.status_row.objects
    assert sv.status_row.objects.index(sv.version_sel) < sv.status_row.objects.index(sv.active_line)
    assert "· no baseline · Kα2 off" in sv.active_line.object
    sv._use_baseline(ProcessingParams(baseline="snip", snip_iterations=60))
    assert "· SNIP 60 it. · Kα2 off" in sv.active_line.object
    for tab in range(4):  # round 1128: the line sits above the toolbar (nothing between the toolbar and the plot), whichever tab is open
        sv.tabs.active = tab
        assert sv.status_row.visible and sv.active_line.visible and sv.status_row in sv.main.objects
    objs = sv.main.objects
    assert objs.index(sv.tabs.bar) < objs.index(sv.status_row) < objs.index(sv.toolbar) == objs.index(sv.tabs.content) - 1
    # the toolbar holds View, Window and Data only; Export is an icon button next to the star
    assert sv.version_sel not in sv.toolbar.objects and sv.export_pattern not in sv.toolbar.objects
    assert sv.export_pattern in sv.title_actions.objects and sv.export_pattern.label == "⬇" and sv.export_pattern.description == "Export CSV"
    t = sv.title_actions.objects
    assert t.index(sv.export_pattern) == t.index(sv.star.widget) - 1


def test_active_processing_line_text() -> None:
    assert active_processing_line(ProcessingParams()) == "Active: no baseline · Kα2 off"
    assert (
        active_processing_line(ProcessingParams(baseline="snip", snip_iterations=60)) == "Active: SNIP 60 it. · Kα2 off"
    )
    p = ProcessingParams(
        baseline="poly", poly_order=4, strip_ka2=True, smooth=True, smooth_window=9, smooth_order=2, normalise="max"
    )
    assert (
        active_processing_line(p) == "Active: polynomial order 4 · Kα2 on · smoothing 9/2 · normalised to the maximum"
    )
    assert active_processing_line(
        ProcessingParams(baseline="arpls", arpls_lambda=1e5, background_scan_id="XRD-0001", background_scale=0.8)
    ).startswith("Active: arPLS λ 100000 · Kα2 off · holder background ×0.8")
    assert active_processing_line(ProcessingParams(baseline="snip"), "Panel processing").startswith(
        "Panel processing: SNIP"
    )


def test_the_processing_tab_holds_the_stages_and_the_baseline_comparison(app: KabalApp) -> None:
    _sec, sv = _open(app)
    sv.tabs.active = 1
    # background / Kα2, baseline, smoothing and normalisation are titled sections of the tab, beside the comparison plot
    classes = [c for o in sv.processing_tab.select() for c in (getattr(o, "css_classes", None) or [])]
    for sec in (
        "kabal-xrd-sec-instrument",
        "kabal-xrd-sec-baseline",
        "kabal-xrd-sec-smooth",
        "kabal-xrd-sec-norm",
        "kabal-xrd-sec-comparison",
    ):
        assert sec in classes
    assert len(sv.baseline_plot.object.data) == 1  # no baseline chosen: the pattern only
    sv.bl_compare.value = True
    assert len(sv.baseline_plot.object.data) == 1 + 3 + 3  # pattern + three baselines + three residuals
    sv.bl_compare.value = False
    sv._use_baseline(sv._candidates()["arPLS"])
    assert len(sv.baseline_plot.object.data) == 1 + 1 + 1  # ONE baseline section: the chosen method previewed live
    assert not hasattr(sv, "bl_apply_snip") and not hasattr(sv, "bl_use_snip")  # the duplicated "Use …" block is gone
    assert sv.svc.store.require_scan(sv.scan_id).processing.baseline == "arpls" and sv.proc.baseline.value == "arpls"
    assert "arPLS" in sv.active_line.object


# ------------------------------------------------------------------------------------------------------------- B3


def test_peaks_and_phases_have_a_data_selector_defaulting_to_processed(app: KabalApp) -> None:
    _sec, sv = _open(app)
    assert sv.pk_data.value == "processed" and sv.ph_data.value == "processed"
    assert list(sv.pk_data.options) == ["Processed", "Raw"] and list(sv.ph_data.options) == ["Processed", "Raw"]
    sv._use_baseline(ProcessingParams(baseline="snip"))
    sv.tabs.active = 2
    sv.pk_prom.value = 5.0
    processed_y = _first_y(sv.peaks_plot.object)
    sv.pk_data.value = "raw"
    raw_y = _first_y(sv.peaks_plot.object)
    assert not np.allclose(processed_y, raw_y) and raw_y.mean() > processed_y.mean() + 20
    sv.tabs.active = 3
    sv.ph_data.value = "raw"
    assert _first_y(sv.phases_plot.object).mean() > processed_y.mean() + 20


# ------------------------------------------------------------------------------------------------------------- B4


def _render(app: KabalApp, spec: Any) -> RenderResult:
    res = RenderResult(kind=spec.kind)
    xr.render_xrd_spec(spec, app.catalog, res)
    return res


def test_the_star_captures_everything_and_the_panel_looks_the_same(app: KabalApp) -> None:
    _sec, sv = _open(app)
    prm = ProcessingParams(
        baseline="snip", snip_iterations=40, strip_ka2=True, smooth=True, smooth_window=7, smooth_order=2
    )
    sv.proc.set_params(prm)
    sv._processing_changed(sv.proc.read())
    sv.axis_sel.value = "d"
    sv.navigator._set([26.0, 32.0], notify=False)
    captured: dict[str, Any] = {}

    def check(label: str, live_plot: Any) -> Any:
        """Capture the star's spec and compare the dashboard figure with the live one, trace by trace."""
        spec = sv._star_spec(True)
        captured[label] = spec
        a = spec.analysis
        assert (
            spec.experiments[0].id == sv.scan_id
            and a["processing"]["baseline"] == "snip"
            and a["processing"]["snip_iterations"] == 40
        )
        assert (
            a["processing"]["strip_ka2"] is True and a["processing"]["smooth"] is True
        )  # the FULL processing travels with the panel
        assert spec.display["axis"] == "d" and spec.display["window"] == pytest.approx([26.0, 32.0])
        panel_fig, live_fig = _render(app, spec).figure, live_plot.object
        assert panel_fig is not None
        assert [t.name for t in panel_fig.data] == [t.name for t in live_fig.data], label
        for tp, tl in zip(panel_fig.data, live_fig.data, strict=True):
            assert np.allclose(np.asarray(tp.x, dtype=float), np.asarray(tl.x, dtype=float), equal_nan=True), label
            assert np.allclose(np.asarray(tp.y, dtype=float), np.asarray(tl.y, dtype=float), equal_nan=True), label
        return spec

    sv.tabs.active = 0
    sv.pat_view.value = "raw"
    assert check("pattern-raw", sv.pattern_plot).analysis["data"] == "raw"
    sv.pat_view.value = "processed"
    assert check("pattern-processed", sv.pattern_plot).analysis["data"] == "processed"
    sv.pat_view.value = "both"
    sv.show_peaks.value = True
    spec_both = check("pattern-both", sv.pattern_plot)
    assert spec_both.display["show_raw"] is True and spec_both.display["show_peaks"] is True
    sv.tabs.active = 2
    sv.pk_data.value = "processed"
    sv.pk_prom.value = 4.0
    sv.pk_window.value = 0.8
    sv.poisson_k.value = 2.0
    peaks = check("peaks", sv.peaks_plot)
    assert (
        peaks.display["show_fits"] is True
        and peaks.display["fit_window"] == pytest.approx(0.8)
        and peaks.display["peak_poisson_k"] == pytest.approx(2.0)
    )
    assert peaks.display["peak_prominence"] == pytest.approx(0.04)
    sv.pk_data.value = "raw"
    assert check("peaks-raw", sv.peaks_plot).analysis["data"] == "raw"


def test_the_phases_star_keeps_the_references_and_the_data_choice(app: KabalApp) -> None:
    _sec, sv = _open(app)
    sv.ph_file._filename = "si.csv"
    sv.ph_file.filename = "si.csv"
    sv.ph_file.value = b"d,I\n3.1356,100\n1.9201,55\n"
    sv.ph_name.value = "Si list"
    sv._add_reference()
    rid = sv.svc.store.list_references()[0].ref_id
    sv.tabs.active = 3
    sv.ph_refs.value = [rid]
    sv.ph_data.value = "raw"
    spec = sv._star_spec(True)
    assert spec.analysis["data"] == "raw" and spec.display["references"] == [rid] and spec.display["show_peaks"] is True
    assert "Si list" in [t.name for t in _render(app, spec).figure.data]


# ------------------------------------------------------------------------------------------------------------- D1 / D2


def test_controls_are_grouped_in_titled_sections(app: KabalApp) -> None:
    _sec, sv = _open(app)
    for tab, expected in (
        (1, "kabal-xrd-sec-instrument"),
        (2, "kabal-xrd-sec-detect"),
        (3, "kabal-xrd-sec-refs"),
    ):
        sv.tabs.active = tab
        tab_obj = (sv.pattern_tab, sv.processing_tab, sv.peaks_tab, sv.phases_tab)[tab]
        classes = [c for o in tab_obj.select() for c in (getattr(o, "css_classes", None) or [])]
        assert expected in classes and "kabal-xrd-section-title" in classes


def test_numeric_inputs_are_debounced_and_show_an_updating_badge(
    app: KabalApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sec, sv = _open(app)
    sv.tabs.active = 2
    monkeypatch.setattr(debounce, "DELAY_S", 0.15)
    renders: list[int] = []
    real = sv._render_active
    sv._render_deb._fn = lambda: (renders.append(1), real())
    for v in (3.0, 3.5, 4.0, 4.5, 5.0):  # five quick changes of one number
        sv.pk_prom.value = v
    assert sv.updating.visible and not renders  # pending: the badge is up, nothing recomputed yet
    time.sleep(0.5)
    assert len(renders) == 1 and not sv.updating.visible  # one recompute after the last change
    assert "updating" in sv.updating.pane.object
    # a select / check box acts at once
    n = len(renders)
    sv.pk_mode.value = "peak"
    assert len(renders) == n  # (the debouncer is not involved: _render_active ran directly)


def test_a_processing_number_waits_for_the_last_change(app: KabalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    _sec, sv = _open(app)
    sv._use_baseline(ProcessingParams(baseline="snip"))
    monkeypatch.setattr(debounce, "DELAY_S", 0.15)
    calls: list[ProcessingParams] = []
    sv.proc._on_change = lambda p: calls.append(p)
    for v in (20, 30, 40, 50):
        sv.proc.snip_iter.value = v
    assert not calls and sv.updating.visible
    time.sleep(0.5)
    assert len(calls) == 1 and calls[0].snip_iterations == 50 and not sv.updating.visible
    sv.proc.strip.value = True  # a check box is not debounced
    assert len(calls) == 2 and calls[1].strip_ka2 is True


def test_the_window_width_is_debounced(app: KabalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    _sec, sv = _open(app)
    monkeypatch.setattr(debounce, "DELAY_S", 0.15)
    seen: list[list[float] | None] = []
    sv.navigator._on_change = lambda: seen.append(sv.navigator.window)
    for w in (4.0, 6.0, 8.0):
        sv.navigator.width_input.value = w
    assert not seen
    time.sleep(0.5)
    assert len(seen) == 1 and seen[0] is not None and seen[0][1] - seen[0][0] == pytest.approx(8.0)


# ------------------------------------------------------------------------------------------------------------- D3


def test_the_reference_phases_section_has_a_search_a_scrolling_list_and_add_remove(app: KabalApp) -> None:
    _sec, sv = _open(app)
    sv.tabs.active = 3
    store = sv.svc.store
    for i in range(14):
        store.add_reference(f"Phase {i:02d}", "peaklist", f"d,I\n{3.0 + i * 0.01},100\n", f"p{i}.csv", f"hash{i}")
    store.add_reference("Li2S", "peaklist", "d,I\n3.3,100\n", "li2s.csv", "hash-li2s")
    sv._load_references()
    title = sv.ph_section.head.name
    assert "Reference phases (15)" in title and "kabal-xrd-sec-refs" in sv.ph_section.css_classes
    assert (
        sv.ph_list.scroll and sv.ph_list.max_height == 290 and len(sv.ph_refs.options) == 15
    )  # ~10 rows visible, the rest scrolls
    sv.ph_search.value_input = "li2"
    assert list(sv.ph_refs.options) == ["Li2S (peak list)"]
    sv.ph_search.value_input = "zzz"
    assert not sv.ph_refs.options and "No reference phase matches" in sv.ph_info.object
    sv.ph_search.value_input = ""
    assert len(sv.ph_refs.options) == 15
    # ticked phases stay listed while searching; remove deletes the ticked ones and updates the count
    li2s = next(v for k, v in sv.ph_refs.options.items() if k.startswith("Li2S"))
    sv.ph_refs.value = [li2s]
    sv.ph_search.value_input = "phase 03"
    assert any(k.startswith("Li2S") for k in sv.ph_refs.options) and any(
        k.startswith("Phase 03") for k in sv.ph_refs.options
    )
    sv.ph_search.value_input = ""
    sv._delete_references()
    assert "Reference phases (14)" in sv.ph_section.head.name and len(store.list_references()) == 14


def test_matched_candidates_are_highlighted_in_the_list_and_the_table(app: KabalApp) -> None:
    _sec, sv = _open(app)
    sv.tabs.active = 3
    store = sv.svc.store
    # the synthetic pattern has reflections at 28.45 and 47.3 degrees 2theta: d(Cu Ka1) = 3.135 and 1.920 Angstrom
    store.add_reference("Matches", "peaklist", "d,I\n3.1347,100\n1.9204,60\n", "m.csv", "hm")
    store.add_reference("Far away", "peaklist", "d,I\n2.5,100\n1.5,60\n", "f.csv", "hf")
    sv._load_references()
    sv.ph_refs.value = list(sv.ph_refs.options.values())
    assert "kabal-xrd-match" in sv.ph_table.object
    marked = [k for k in sv.ph_refs.options if k.startswith("● ")]
    assert marked == ["● Matches (peak list)"] and "candidate that matches" in sv.ph_legend.object
