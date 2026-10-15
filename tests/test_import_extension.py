"""Tests for in-progress experiment update detection ('same measurement, extended').

Per Phase 8e.2 (Step 7):
- Detect when a newly imported file starts at the same absolute time and its first N
  points match an already stored dataset (N = stored length).
- Default action 'Update existing': replaces timeseries with full dataset, keeps all
  experiment metadata and user edits.
- Never creates a second overlapping dataset.
- Test: import a truncated copy (first half of a real test file, written to tmp_path),
  then the full file -> one dataset, full length, metadata preserved.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kabal.core.linking import check_is_extension
from kabal.core.parsers import parse_file
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService

DATA_DIR = Path("tests/data")
REAL_FILE = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"


def test_check_is_extension_unit():
    """Unit test for check_is_extension helper."""
    if not REAL_FILE.exists():
        pytest.skip("Test file not found")

    df_full, _, _ = parse_file(REAL_FILE)
    n = len(df_full)
    assert n > 100

    # Half slice
    df_half = df_full.iloc[: n // 2].copy()

    # Extension holds
    assert check_is_extension(df_full, df_half) is True

    # Reverse does NOT hold
    assert check_is_extension(df_half, df_full) is False

    # Same length does NOT hold
    assert check_is_extension(df_full, df_full) is False

    # Altered values in the prefix does NOT hold
    df_corrupt = df_full.copy()
    df_corrupt.iloc[0, 1] += 1.0  # modify voltage
    assert check_is_extension(df_corrupt, df_half) is False


def test_import_in_progress_extended_file(tmp_path: Path):
    """Integration test: import truncated file first, edit user metadata, then import full file.

    Asserts:
    1. Single dataset in experiment (never creates overlapping second dataset).
    2. Timeseries updated to full length.
    3. User metadata and notes preserved.
    """
    if not REAL_FILE.exists():
        pytest.skip("Test file not found")

    # 1. Prepare truncated copy in tmp_path (never modifying tests/data)
    lines = REAL_FILE.read_text(encoding="latin1").splitlines(keepends=True)
    header_end = 0
    for i, line in enumerate(lines):
        if line.startswith(("mode\t", "ox/red\t")) or "time/s" in line:
            header_end = i + 1
            break

    data_lines = lines[header_end:]
    half_count = len(data_lines) // 2
    trunc_lines = lines[:header_end] + data_lines[:half_count]

    trunc_path = tmp_path / "truncated_run.mpt"
    trunc_path.write_text("".join(trunc_lines), encoding="latin1")

    # Also copy full file to tmp_path with a distinctive name
    full_path = tmp_path / "full_run.mpt"
    shutil.copyfile(REAL_FILE, full_path)

    # 2. Setup project database and service
    db_file = tmp_path / "extension_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    # 3. Import truncated file
    res1 = service.import_files([trunc_path])
    assert len(res1.imported_files) == 1
    assert len(res1.imported_experiment_ids) == 1
    exp_id = res1.imported_experiment_ids[0]

    # Verify initial stored length
    exp_members = catalog.get_experiment_members(exp_id)
    assert len(exp_members) == 1
    ds_id = exp_members[0]["dataset_id"]
    ts1 = catalog.get_timeseries(ds_id)
    assert len(ts1) == half_count

    # 4. User modifies metadata on the experiment
    catalog.update_experiment(
        exp_id,
        notes="Important user observation: in-progress run.",
        active_mass_g=0.005500,
        active_mass_source="user",
        active_mass_confirmed=True,
    )

    # 5. Import full file (simulating later re-import of ongoing technique)
    res2 = service.import_files([full_path])

    # Assert it was recognized as an updated file, NOT a new dataset or duplicate
    assert len(res2.updated_files) == 1
    assert res2.updated_files[0] == full_path.name
    assert len(res2.update_matches) == 1
    match = res2.update_matches[0]
    assert match["matched_dataset_id"] == ds_id
    assert match["added_points"] == len(data_lines) - half_count
    assert len(res2.imported_dataset_ids) == 0

    # 6. Verify single dataset in experiment (never create a second overlapping dataset)
    members_after = catalog.get_experiment_members(exp_id)
    assert len(members_after) == 1
    assert members_after[0]["dataset_id"] == ds_id

    # 7. Verify timeseries updated to full length
    ts2 = catalog.get_timeseries(ds_id)
    assert len(ts2) == len(data_lines)
    assert len(ts2) > len(ts1)

    # 8. Verify user edits and metadata preserved
    exp_after = catalog.get_experiment(exp_id)
    assert exp_after is not None
    assert exp_after["notes"] == "Important user observation: in-progress run."
    assert exp_after["active_mass_g"] == pytest.approx(0.005500)
    assert exp_after["active_mass_source"] == "user"
    assert exp_after["active_mass_confirmed"] is True

    db.close()
