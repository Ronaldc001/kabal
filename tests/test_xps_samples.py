"""XPS sample grouping (review of 2026-11-16, schema v18): the PHI stores the acquisitions of one stage position in separate files;
files with the same batch and name are ONE sample entry whose regions are the union of its files (``core.xps.samples``,
``XpsStore``), and the v17 -> v18 migration groups the files of an existing project."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from kabal.core.xps.calibration import Calibration
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.samples import (
    SampleRegion,
    chosen_regions,
    file_number,
    group_key,
    joint_window_suggested,
    line_groups,
    order_regions,
    region_chips,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore, XpsStoreError
from tests.xps_fixtures import c1s_survey_spectrum

# ------------------------------------------------------------------------------------------------------------------ core


def _r(acq: str, idx: int, name: str, z: int, order: int, n: int = 201, step: float = -0.1, pe: float = 27.0) -> SampleRegion:
    return SampleRegion(f"{acq}:{idx}", acq, idx, name, z, n, 300.0, step, pe, acq, None, order)


def test_group_key_ignores_case_and_spacing() -> None:
    assert group_key("B21", "B21_-013V_Dch_01") == group_key(" b21 ", "b21_-013v_dch_01  ")
    assert group_key("B21", "B21_-013V_Dch_01") != group_key("B25", "B21_-013V_Dch_01")
    assert group_key(None, "x") == group_key("", "X")


def test_file_number_comes_from_the_header_file_desc() -> None:
    assert file_number("Ronal_01_120_14_B25_035V_Dch_01.spe", "Ronal_01") == "120"
    assert file_number("other_120.spe", "Ronal_01") is None
    assert file_number("Ronal_01_120.spe", None) is None


def test_regions_are_ordered_survey_first_then_lines_with_their_copies_together() -> None:
    regs = [
        _r("A", 1, "Su1s", 111, 0), _r("A", 2, "C1s", 6, 0), _r("B", 1, "Su1s", 111, 1), _r("B", 2, "Li1s", 3, 1),
        _r("B", 3, "C1s", 6, 1), _r("A", 3, "S2p", 16, 0),
    ]  # fmt: skip
    ordered = [r.key for r in order_regions(regs)]
    assert ordered == ["A:1", "B:1", "A:2", "B:3", "A:3", "B:2"]
    groups = line_groups(regs)
    assert list(groups) == ["Survey", "C 1s", "S 2p", "Li 1s"] and [r.key for r in groups["C 1s"]] == ["A:2", "B:3"]
    assert chosen_regions(regs)["C 1s"].key == "A:2"  # the first copy until the user chooses
    assert chosen_regions(regs, {"C 1s": "B:3"})["C 1s"].key == "B:3"
    assert chosen_regions(regs, {"C 1s": "gone:9"})["C 1s"].key == "A:2"  # a stale choice falls back


def test_region_chips_follow_the_users_element_order() -> None:
    lines = [("O1s", 8), ("Li1s", 3), ("Su1s", 111), ("Ti2p", 22), ("C1s", 6), ("Zn2p", 30), ("Cl2p", 17), ("S2p", 16), ("P2p", 15)]
    assert region_chips(lines) == ["Survey", "C", "O", "S", "P", "Cl", "Ti", "Li", "Zn"]
    assert region_chips([("C1s", 6)]) == ["C"]


def test_a_wide_o1s_window_is_suggested_as_a_joint_region() -> None:
    narrow = [_r("A", i, n, z, 0) for i, (n, z) in enumerate([("C1s", 6), ("S2p", 16), ("P2p", 15)], start=2)]
    wide = _r("A", 7, "O1s", 8, 0, n=331)  # 33 eV against 20 eV, as in the B21 files
    usual = _r("A", 7, "O1s", 8, 0, n=201)
    assert joint_window_suggested(wide, [*narrow, wide])
    assert not joint_window_suggested(usual, [*narrow, usual])
    assert not joint_window_suggested(narrow[0], [*narrow, wide])  # only O 1s


# --------------------------------------------------------------------------------------------------------------- storage


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "xps.batdb")
    catalog = CatalogManager(db)
    yield db, catalog, XpsStore(catalog)
    db.close()


def _file(position: str, c1s: float = 282.0, s2p: float | None = None) -> bytes:
    return c1s_survey_spectrum(c1s, s2p_centre=s2p).replace(b"DefectPosName: B25_035V_Dch_01", f"DefectPosName: {position}".encode())


def _add(store: XpsStore, position: str, filename: str, batch: str | None = "B21", **kw):
    data = _file(position, **{k: kw.pop(k) for k in ("c1s", "s2p") if k in kw})
    return store.add_acquisition(parse_phi_bytes(data, filename), data, batch=batch, **kw)


def test_files_with_the_same_batch_and_name_join_one_entry(project) -> None:
    _db, cat, store = project
    a = _add(store, "B21_-013V_Dch_01", "Ronal_01_170_19_B21_-013V_Dch_01.spe", s2p=159.5)
    b = _add(store, "B21_-013V_Dch_01", "Ronal_01_171_19_B21_-013V_Dch_01.spe", c1s=283.0)
    other_batch = _add(store, "B21_-013V_Dch_01", "x.spe", batch="B25")
    alone = _add(store, "B21_-013V_Dch_01", "y.spe", group=False)
    assert a.is_entry and b.entry_id == a.acq_id and not b.is_entry
    assert other_batch.is_entry and alone.is_entry
    assert [e.acq_id for e in store.list_acquisitions()] == [a.acq_id, alone.acq_id, other_batch.acq_id]
    assert len(store.list_files()) == 4
    assert [m.acq_id for m in store.members(a.acq_id)] == [a.acq_id, b.acq_id]
    regs = store.sample_regions(a.acq_id)
    assert [r.line for r in regs] == ["Survey", "Survey", "C 1s", "C 1s", "S 2p"]
    assert {r.acq_id for r in regs} == {a.acq_id, b.acq_id}
    # sample values live on the entry: a file of it is refused
    with pytest.raises(XpsStoreError, match="change the sample entry"):
        store.update_acquisition(b.acq_id, state="charged")
    with pytest.raises(XpsStoreError, match="change the sample entry"):
        store.set_calibration(b.acq_id, Calibration("c1s", reference_eV=284.8))
    # the technique inventory and the batch rows count entries, not files
    assert cat.technique_inventory()["xps"] == {"xps"}


def test_one_calibration_moves_every_file_of_the_sample_and_the_chosen_copy_counts(project) -> None:
    _db, _cat, store = project
    a = _add(store, "S1", "a.spe", s2p=159.5)
    b = _add(store, "S1", "b.spe", c1s=283.0)
    store.set_calibration(a.acq_id, Calibration("c1s", reference_eV=284.8))
    assert store.calibration_result(a.acq_id).shift_eV == pytest.approx(2.8, abs=0.01)
    assert store.calibration_result(a.acq_id).reference_region == f"{a.acq_id}:2"
    store.set_region_choice(a.acq_id, "C 1s", f"{b.acq_id}:2")
    res = store.calibration_result(a.acq_id)
    assert res.shift_eV == pytest.approx(1.8, abs=0.01) and res.reference_region == f"{b.acq_id}:2"
    with pytest.raises(XpsStoreError, match="not a C 1s region"):
        store.set_region_choice(a.acq_id, "C 1s", f"{a.acq_id}:3")
    # an internal peak in another file of the sample
    store.set_calibration(a.acq_id, Calibration("internal", reference_eV=284.0, region_key=f"{b.acq_id}:2"))
    assert store.calibration_result(a.acq_id).shift_eV == pytest.approx(1.0, abs=0.01)


def test_deleting_an_entry_deletes_every_file_and_a_file_can_be_detached(project) -> None:
    db, _cat, store = project
    a = _add(store, "S1", "a.spe")
    b = _add(store, "S1", "b.spe")
    c = _add(store, "S1", "c.spe")
    detached = store.detach_file(c.acq_id)
    assert detached.is_entry and [m.acq_id for m in store.members(a.acq_id)] == [a.acq_id, b.acq_id]
    with pytest.raises(XpsStoreError, match="is the sample entry itself"):
        store.detach_file(a.acq_id)
    assert store.delete_acquisition(a.acq_id)
    assert [f.acq_id for f in store.list_files()] == [c.acq_id]
    n_points = db.connection.execute("SELECT count(*) FROM xps_points WHERE acq_id IN (?, ?)", [a.acq_id, b.acq_id]).fetchone()[0]
    assert n_points == 0


def test_migration_v17_to_v18_groups_the_files_of_a_project(tmp_path: Path) -> None:
    path = tmp_path / "v17.batdb"
    db = ProjectDatabase.create_new(path)
    store = XpsStore(CatalogManager(db))
    a = _add(store, "B21_-013V_Dch_01", "a.spe", group=False)
    b = _add(store, "B21_-013V_Dch_01", "b.spe", group=False, s2p=159.5)
    c = _add(store, "b21_-013v_dch_01 ", "c.spe", group=False, batch=" B21")
    d = _add(store, "B21_prist_01", "d.spe", group=False)
    # before v18 each file was its own entry; only the second file had a calibration (an internal S 2p peak, by index)
    store.set_calibration(b.acq_id, Calibration("internal", reference_eV=161.0, region_index=3))
    db.close()
    con = duckdb.connect(str(path))
    con.execute("UPDATE xps_acquisitions SET sample_id = NULL")
    con.execute("UPDATE app_meta SET value='17' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()
    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and "migrated to schema v19" in db.migration_message
        store = XpsStore(CatalogManager(db))
        entries = store.list_acquisitions()
        assert [e.acq_id for e in entries] == [a.acq_id, d.acq_id]
        assert [m.acq_id for m in store.members(a.acq_id)] == [a.acq_id, b.acq_id, c.acq_id]
        cal = store.require(a.acq_id).calibration  # adopted from the only calibrated file, its region named by key
        assert (cal.reference, cal.region_key) == ("internal", f"{b.acq_id}:3")
        assert store.calibration_result(a.acq_id).shift_eV == pytest.approx(161.0 - 159.5, abs=0.02)
    finally:
        db.close()
