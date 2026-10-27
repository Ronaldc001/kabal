"""Phase 11d (non-visual UI): re-read filename metadata, and the other XRD UX round controls."""

from __future__ import annotations

import pytest  # noqa: F401

from kabal.storage.xrd import XrdStore
from kabal.ui.app import KabalApp
from tests.test_xrd_workspace_flow import _open, _sid, app  # noqa: F401  (app = fixture)


def test_reread_filename_metadata_shows_changes_and_applies_only_ticked(app: KabalApp) -> None:
    store = XrdStore(app.catalog)
    sid = _sid(app, "pristine")
    store.update_scan(sid, potential_V=0.13, potential_source="filename")
    # the stored file name of the fixture scan has no tokens: give it one (what an older import would have stored)
    app.catalog.con.execute("UPDATE xrd_scans SET source_filename = ? WHERE scan_id = ?", ["2026_10_13_RC-B21_Dischargeat_-0p13V.xy", sid])
    sec, view = _open(app, "pristine")
    view.p_reread_one.clicks += 1
    labels = list(view.p_reread_list.options)
    assert any("potential" in lb and "-0.130 V" in lb for lb in labels), labels
    assert view.p_reread_apply.visible and all("confirmed value" not in lb for lb in view.p_reread_list.value)
    view.p_reread_apply.clicks += 1
    assert store.require_scan(sid).potential_V == -0.13
    assert store.require_scan(sid).potential_source == "filename"  # amber until the user confirms


def test_save_rename_delete_and_select_a_processed_pattern(app: KabalApp) -> None:
    store = XrdStore(app.catalog)
    sec, sv = _open(app, "pristine")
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
