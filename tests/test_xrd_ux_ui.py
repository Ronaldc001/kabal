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
