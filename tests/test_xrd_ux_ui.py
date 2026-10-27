"""Phase 11d (non-visual UI): re-read filename metadata, and the other XRD UX round controls."""

from __future__ import annotations

import pytest  # noqa: F401

from kabal.storage.xrd import XrdStore
from kabal.ui.app import KabalApp
from tests.test_xrd_workspace_flow import _open, _sid, app  # noqa: F401  (app = fixture)


def test_reread_filename_metadata_shows_changes_and_applies_only_ticked(app: KabalApp) -> None:  # noqa: F811
    store = XrdStore(app.catalog)
    sid = _sid(app, "pristine")
    store.update_scan(sid, potential_V=0.13, potential_source="filename")
    # the stored file name of the fixture scan has no tokens: give it one (what an older import would have stored)
    app.catalog.con.execute("UPDATE xrd_scans SET source_filename = ? WHERE scan_id = ?", ["2026_10_13_RC-B21_Dischargeat_-0p13V.xy", sid])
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
    assert [v.name for v in store.list_versions(_sid(app, "charged"))] == ["SNIP + max"]  # "also for the other scans of this experiment"
    assert "SNIP + max (saved)" in sv.version_sel.options
    # the version can differ from the active processing afterwards
    sv.proc.baseline.value = "none"
    sv.proc.normalise.value = "none"
    sv.version_sel.value = versions[0].version_id
    assert sv.shown_processing.baseline == "snip" and sv.processing.baseline == "none"
    assert "Saved pattern “SNIP + max”" in sv.active_line.object
    spec = sv._star_spec(True)
    assert spec.analysis["processing"]["baseline"] == "snip" and spec.analysis["version"]["name"] == "SNIP + max"  # the panel is exact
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
    assert any("not tagged as background" in k for k in sv.proc.background.options) and "not tagged" in sv.proc.bg_note.object


def test_pattern_peaks_and_phases_plots_each_have_a_star(app: KabalApp) -> None:  # noqa: F811
    _sec, sv = _open(app, "pristine")
    heads = [o for o in sv.pattern_tab.objects + sv.peaks_tab.objects + sv.phases_tab.objects if "kabal-xrd-plot-head" in (getattr(o, "css_classes", None) or [])]
    assert len(heads) == 3 and len(sv._plot_stars) == 3
    for name, tab in (("Pattern", 0), ("Peaks", 2), ("Phases", 3)):
        sv.tabs.active = tab
        assert sv._star_spec(False).kind == "xrd_pattern"
        for star in sv._plot_stars:
            assert not star.widget.disabled or app.experiment_view.dashboard_hooks is None, name  # capturable whenever a dashboard exists
