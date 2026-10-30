"""Phase 11d (non-visual, core / storage): file-name tokens separated by "-", and re-reading the file-name metadata of stored scans."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.xrd.filename import parse_xrd_filename
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore


def test_a_hyphen_separates_tokens_so_the_batch_is_found() -> None:
    t = parse_xrd_filename("2026_10_13_RC-B21_V2S3Li2S-1-1M_pristine.raw")
    assert t.batch == "B21"
    assert t.date == "2026-10-13"


def test_a_hyphen_before_a_potential_is_still_a_separator_not_a_sign() -> None:
    assert parse_xrd_filename("PSD7004_LI-3p05V.xy").potential_V == 3.05
    assert parse_xrd_filename("PSD7004_Dischargeat_-0p13V.xy").potential_V == -0.13


@pytest.fixture()
def store(tmp_path: Path) -> XrdStore:
    db = ProjectDatabase.create_new(tmp_path / "t.batdb")
    return XrdStore(CatalogManager(db))


def _parsed(filename: str, seed: int) -> ParsedScan:
    x = np.arange(10.0, 60.0, 0.1)
    return ParsedScan(name=Path(filename).stem, two_theta=x, intensity=np.full_like(x, 10.0), wavelength=Wavelength.from_radiation("Cu", "file"),
                      format="ascii", source_filename=filename, file_hash=f"h{seed}")  # fmt: skip


def test_reread_proposes_the_corrected_potential_and_applies_it_as_unconfirmed(store: XrdStore) -> None:
    scan = store.add_scan(
        _parsed("2026_10_13_RC-B21_Dischargeat_-0p13V.xy", 1), potential_V=0.13
    )  # stored with the old (wrong) sign
    store.update_scan(scan.scan_id, potential_source="filename")
    changes = store.filename_changes([scan.scan_id])
    by_field = {c.field: c for c in changes}
    assert by_field["potential"].proposed == -0.13 and not by_field["potential"].locked
    assert by_field["batch"].proposed == "B21" and by_field["batch"].current is None
    store.apply_filename_changes(changes)
    after = store.require_scan(scan.scan_id)
    assert after.potential_V == -0.13 and after.potential_source == "filename"  # amber until confirmed
    assert after.batch == "B21" and after.unconfirmed_tokens["batch"] == "B21"
    assert store.filename_changes([scan.scan_id]) == []  # nothing left to change


def test_reread_never_treats_a_user_confirmed_value_as_free_to_overwrite(store: XrdStore) -> None:
    scan = store.add_scan(
        _parsed("2026_10_13_RC-B21_at_-0p13V.xy", 2), potential_V=0.5, batch="B24"
    )  # typed by the user
    changes = {c.field: c for c in store.filename_changes()}
    assert changes["potential"].locked
    assert "batch" not in changes  # a typed batch is manual: Re-read never even proposes a change to it
    # nothing is written by listing the changes
    assert store.require_scan(scan.scan_id).potential_V == 0.5 and store.require_scan(scan.scan_id).batch == "B24"


def test_heatmap_and_operando_y_range_follow_the_scans_not_the_cycling_window() -> None:
    from kabal.ui import xrd_plots as xp

    grid = np.linspace(20, 60, 50)
    pots = [-0.4, 0.5, 1.6]  # the cell was cycled between -0.6 and 2.4 V, the scans only cover -0.4 ... 1.6 V
    matrix = np.random.default_rng(0).random((3, 50))
    fig = xp.build_potential_heatmap_figure(grid, matrix, pots)
    lo, hi = fig.layout.yaxis.range
    assert -0.6 < lo <= -0.4 and 1.6 <= hi < 1.8, (lo, hi)  # data min / max plus a small pad
    op = xp.build_operando_figure(
        grid, matrix, [1.0, 2.0, 5.0], "Time (h)", voltage=(np.array([2.0, 3.0]), np.array([0.0, 9.0]))
    )
    lo, hi = op.layout.yaxis.range
    assert 0.5 < lo <= 1.0 and 5.0 <= hi < 5.5, (lo, hi)
    assert xp.data_y_range([]) is None and xp.data_y_range([2.0]) == [1.95, 2.05]


def test_pattern_versions_are_saved_renamed_deleted_and_keep_their_recipe(store: XrdStore) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.core.xrd.versions import recipe_lines

    scan = store.add_scan(_parsed("a.xy", 5))
    assert store.list_versions(scan.scan_id) == []
    prm = ProcessingParams(baseline="snip", snip_iterations=40, smooth=True, normalise="max")
    v1 = store.save_version(scan.scan_id, "SNIP 40, smoothed", prm)
    v2 = store.save_version(scan.scan_id, "Raw-ish", ProcessingParams())
    assert (v1.version_id, v2.version_id) == ("V1", "V2")
    got = store.get_version(scan.scan_id, "V1")
    assert got is not None and got.processing == prm and got.created_at and got.engine_version and got.kabal_version
    with pytest.raises(Exception, match="already has"):
        store.save_version(scan.scan_id, "snip 40, SMOOTHED", prm)
    store.rename_version(scan.scan_id, "V2", "Plain")
    assert [v.name for v in store.list_versions(scan.scan_id)] == ["SNIP 40, smoothed", "Plain"]
    assert store.delete_version(scan.scan_id, "V1") and not store.delete_version(scan.scan_id, "V1")
    assert store.save_version(scan.scan_id, "New", prm).version_id == "V1"  # the freed id is reused
    assert any("SNIP, 40 iterations" in ln for ln in recipe_lines(prm)) and any(
        "Savitzky" in ln for ln in recipe_lines(prm)
    )
    assert store.require_scan(scan.scan_id).processing == ProcessingParams()  # the active processing is untouched
