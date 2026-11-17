"""Phase 11d (non-visual UI): re-read filename metadata, and the other XRD UX round controls."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd import XrdStore
from kabal.ui.app import KabalApp
from tests.test_xrd_workspace_flow import _open, _sid, app  # noqa: F401  (app = fixture)


def test_reread_filename_metadata_shows_changes_and_applies_only_ticked(app: KabalApp) -> None:  # noqa: F811
    store = XrdStore(app.catalog)
    sid = _sid(app, "pristine")
    store.update_scan(sid, potential_V=0.13, potential_source="filename")
    # the stored file name of the fixture scan has no tokens: give it one (what an older import would have stored)
    app.catalog.con.execute(
        "UPDATE xrd_scans SET source_filename = ? WHERE scan_id = ?", ["2026_10_13_RC-B21_Dischargeat_-0p13V.xy", sid]
    )
    _sec, view = _open(app, "pristine")
    view.p_reread_one.clicks += 1
    labels = list(view.p_reread_list.options)
    assert any("potential" in lb and "-0.130 V" in lb for lb in labels), labels
    assert view.p_reread_apply.visible and all("confirmed value" not in lb for lb in view.p_reread_list.value)
    view.p_reread_apply.clicks += 1
    assert store.require_scan(sid).potential_V == -0.13
    assert store.require_scan(sid).potential_source == "filename"  # amber until the user confirms


def test_save_rename_delete_and_select_a_processed_pattern(app: KabalApp) -> None:  # noqa: F811
    store = XrdStore(app.catalog)
    _sec, sv = _open(app, "pristine")
    sv.tabs.active = 1
    raw_first = float(sv.pattern_plot.object.data[0].y[0]) if sv.pattern_plot.object is not None else 0.0  # noqa: F841
    sv.proc.baseline.value = "snip"
    sv.proc.normalise.value = "max"
    sv.sv_name.value = "SNIP + max"
    sv.sv_btn.clicks += 1
    versions = store.list_versions(sv.scan_id)
    assert [v.name for v in versions] == ["SNIP + max"]
    assert [v.name for v in store.list_versions(_sid(app, "charged"))] == [
        "SNIP + max"
    ]  # "also for the other scans of this experiment"
    assert "SNIP + max (saved)" in sv.version_sel.options
    # the version can differ from the active processing afterwards
    sv.proc.baseline.value = "none"
    sv.proc.normalise.value = "none"
    sv.version_sel.value = versions[0].version_id
    assert sv.shown_processing.baseline == "snip" and sv.processing.baseline == "none"
    # the status line names the saved version in its dropdown and gives that version's recipe
    assert sv.version_sel.value == versions[0].version_id
    assert "· SNIP 60 it. · Kα2 off · normalised to the maximum" in sv.active_line.object
    spec = sv._star_spec(True)
    assert (
        spec.analysis["processing"]["baseline"] == "snip" and spec.analysis["version"]["name"] == "SNIP + max"
    )  # the panel is exact
    sv.sv_rename.value = "Final"
    sv.sv_rename_btn.clicks += 1
    assert store.list_versions(sv.scan_id)[0].name == "Final"
    sv.sv_delete_btn.clicks += 1
    assert store.list_versions(sv.scan_id) == [] and sv.version_id == "active"


def test_only_scans_tagged_background_are_offered_as_holder_background(app: KabalApp) -> None:  # noqa: F811
    store = XrdStore(app.catalog)
    _sec, sv = _open(app, "pristine")
    assert list(sv.proc.background.options.values()) == [""]  # nothing is tagged yet: only "None"
    assert "No scan is tagged" in sv.proc.bg_note.object
    store.update_scan(_sid(app, "charged"), scan_type="background")
    sv.refresh()
    assert list(sv.proc.background.options.values()) == ["", _sid(app, "charged")]
    assert sv.proc.background.value == ""  # default: None
    # a file dropped into the field is stored with the tag and chosen
    xs = [f"{10 + 0.1 * i:.3f} {100 + i % 7}" for i in range(300)]
    sv._add_background_file("empty_capillary.xy", ("\n".join(xs) + "\n").encode())
    bg = next(s for s in store.list_scans() if s.name == "empty_capillary")
    assert bg.scan_type == "background" and sv.processing.background_scan_id == bg.scan_id
    assert store.require_scan(sv.scan_id).processing.background_scan_id == bg.scan_id
    # a project made before the tag: a chosen scan that is not a background stays selectable, with a warning
    store.update_scan(bg.scan_id, scan_type="reference")
    sv.refresh()
    assert (
        any("not tagged as background" in k for k in sv.proc.background.options)
        and "not tagged" in sv.proc.bg_note.object
    )


def test_one_star_at_the_top_right_of_the_title_captures_the_visible_tab(app: KabalApp) -> None:  # noqa: F811
    """The per-plot titles and stars are gone (the tab names the plot): the one star next to the scan title captures whatever tab is open."""
    _sec, sv = _open(app, "pristine")
    # ⬇ (CSV) ☆ ⤓ on the right of the title: the star, then its Export button (Phase 8d F3, the same order as the plot cards)
    actions = sv.title_row.objects[-1].objects
    assert actions[-2] is sv.star.widget and sv.star.widget.name == "☆ Add to dashboard"
    assert actions[-1] is sv.star.export.widget
    assert not sv._plot_stars
    for name, tab in (("Pattern", 0), ("Peaks", 2), ("Phases", 3)):
        sv.tabs.active = tab
        assert sv._star_spec(False).kind == "xrd_pattern"
        assert not sv.star.widget.disabled or app.experiment_view.dashboard_hooks is None, (
            name
        )  # capturable whenever a dashboard exists


# ------------------------------------------------------------------------------------------------- Compare (B1 - B5)


def _compare_app():
    """The Compare fixture of test_xrd_compare (two experiments, one with XRD, a sample-only scan, a peak-list phase)."""
    from tests import test_xrd_compare as tc

    return tc


def test_plot_buttons_show_only_the_plots_that_have_data(app_cmp) -> None:
    tc = _compare_app()
    app = app_cmp  # noqa: F811
    cv = tc._to_compare(app, ["EXP-0001", "EXP-0002"])
    assert list(cv._plot_buttons.options) == [
        "Profile",
        "dQ/dV",
        "Capacity & CE",
        "Retention",
        "XRD",
    ]  # no EIS data, one XRD experiment
    cv._plot_buttons.value = "XRD"
    assert cv.active_one_plot_type == "XRD cascade" and cv._xrd.box.visible
    assert cv._xrd.view.value == "Cascade"
    # B2: the compact view selector inside the XRD controls
    assert list(cv._xrd.view.options) == [
        "Cascade",
        "Overlay",
        "vs state of charge",
        "Heatmap vs potential",
        "Difference",
        "Phase evolution",
        "Peak windows",
    ]
    cv._xrd.view.value = "Heatmap vs potential"
    assert cv.active_one_plot_type == "XRD heatmap vs potential" and cv._plot_buttons.value == "XRD"
    cv._plot_buttons.value = "dQ/dV"
    assert cv.active_one_plot_type == "dQ/dV" and not cv._xrd.box.visible
    cv._plot_buttons.value = "XRD"
    assert cv.active_one_plot_type == "XRD heatmap vs potential"  # the XRD button reopens the view used last
    # an experiment without XRD data: the XRD button goes away
    cv = tc._to_compare(app, ["EXP-0002"])
    assert "XRD" not in cv._plot_buttons.options and cv.active_one_plot_type == "Profile"


def test_each_experiment_has_one_row_to_choose_its_pattern_with_saved_versions(app_cmp) -> None:
    tc = _compare_app()
    app = app_cmp  # noqa: F811
    store = XrdStore(app.catalog)
    for name in ("scan1", "scan2", "scan3"):
        store.save_version(tc._sid(app, name), "SNIP 60", ProcessingParams(baseline="snip", snip_iterations=60))
    cv = tc._to_compare(app, ["EXP-0001"])
    cv._plot_buttons.value = "XRD"
    cv._xrd.norm.value = "none"
    rows = cv._xrd._pattern_rows.objects
    assert len(rows) == 1
    sel = rows[0].objects[1]
    assert list(sel.options.values()) == ["active", "raw", "v:snip 60"] and "SNIP 60 (saved)" in sel.options
    before = np.asarray(cv._one_plot_pane.object.data[0].y, dtype=float)
    sel.value = "v:snip 60"
    after = np.asarray(cv._one_plot_pane.object.data[0].y, dtype=float)
    assert after.mean() < before.mean() - 20  # the SNIP baseline of the saved pattern is subtracted
    spec = cv.to_plot_spec("xrd_cascade")
    assert all(
        p.split("|")[1:] == ["V1", "SNIP 60"] for p in spec.analysis["patterns"]
    )  # the ⓘ of the panel can say which pattern it is
    assert all(v["baseline"] == "snip" for v in spec.analysis["scan_processing"].values())


def test_the_reference_phase_picker_searches_and_colours_the_ticked_phases(app_cmp) -> None:
    tc = _compare_app()
    app = app_cmp  # noqa: F811
    store = XrdStore(app.catalog)
    store.add_reference("Li2S", "peaklist", "d,I\n3.3,100\n", "l.csv", "h1")
    cv = tc._to_compare(app, ["EXP-0001"])
    cv._plot_buttons.value = "XRD"
    pk = cv._xrd.ref_picker
    assert len(pk.choice.options) == 2
    pk.search.value_input = "li2"
    assert list(pk.choice.options) == ["Li2S (peak list)"]
    pk.search.value_input = ""
    pk.choice.value = [v for k, v in pk.choice.options.items() if k.startswith("Si list")]
    pk.search.value_input = "li2"
    assert any("Si list" in k for k in pk.choice.options)  # a ticked phase stays listed while searching
    assert "Si list" in pk.legend.object and "background:#b91c1c" in pk.legend.object  # colour + label per phase
    assert cv._one_plot_pane.object.data[-1].name == "Si list"  # the stick band below the patterns


@pytest.fixture()
def app_cmp(tmp_path):
    from tests import test_xrd_compare as tc

    gen = tc.app.__wrapped__(tmp_path) if hasattr(tc.app, "__wrapped__") else None
    assert gen is not None
    app = next(gen)  # noqa: F811
    try:
        yield app
    finally:
        with pytest.raises(StopIteration):
            next(gen)


def test_a_panel_from_a_computation_has_a_recipe_with_methods_versions_and_engine(app: KabalApp) -> None:  # noqa: F811
    from kabal.ui import xrd_render as xr
    from kabal.ui.panel_render import RenderResult

    store = XrdStore(app.catalog)
    _sec, sv = _open(app, "pristine")
    sv.proc.baseline.value = "snip"
    sv.sv_name.value = "SNIP for the panel"
    sv.sv_btn.clicks += 1
    sv.version_sel.value = store.list_versions(sv.scan_id)[0].version_id
    spec = sv._star_spec(True)
    res = RenderResult(kind=spec.kind)
    xr.render_xrd_spec(spec, app.catalog, res)
    text = res.recipe
    assert "SNIP for the panel" in text and "SNIP, 60 iterations" in text and "Kα2 stripping: off" in text
    assert "XRD processing engine" in text and "file parser" in text and "Kabal " in text
    # a comparison panel names the pattern behind each scan
    ids = [_sid(app, "pristine"), _sid(app, "charged")]
    svc = sv.svc
    cmp_spec = xr.make_spec(svc, "xrd_cascade", ids, ProcessingParams(), {}, {"raw_scans": [ids[1]], "patterns": [f"{ids[0]}|active", f"{ids[1]}|raw"],
                                                                             "scan_processing": {ids[0]: xr.processing_to_dict(ProcessingParams(baseline="snip"))}})  # fmt: skip
    res2 = RenderResult(kind=cmp_spec.kind)
    xr.render_xrd_spec(cmp_spec, app.catalog, res2)
    assert (
        "charged: raw counts" in res2.recipe
        and "pristine: active processing" in res2.recipe
        and "Baseline: SNIP" in res2.recipe
    )


def test_a_phase_evolution_panel_round_trips_through_compare(app_cmp) -> None:
    tc = _compare_app()
    app = app_cmp  # noqa: F811
    cv = tc._to_compare(app, ["EXP-0001"])
    cv._plot_buttons.value = "XRD"
    x = cv._xrd
    cv._xrd.view.value = "Phase evolution"
    x.refs.value = [next(iter(x.refs.options.values()))]
    x.evol_window.value = 0.8
    x.evol_norm.value = "first"
    spec = cv.to_plot_spec("xrd_phase_evol")
    assert spec.analysis["evolution"] == {"window_deg": 0.8, "normalise": "first"} and spec.display[
        "references"
    ] == list(x.refs.value)
    x.evol_window.value, x.evol_norm.value = 1.0, "max"
    x.refs.value = []
    cv.apply_plot_spec(spec)
    assert (
        cv.active_one_plot_type == "XRD phase evolution"
        and x.evol_window.value == 0.8
        and x.evol_norm.value == "first"
        and len(x.refs.value) == 1
    )
