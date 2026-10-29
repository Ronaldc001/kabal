"""Phase 11.2: schema v11 (xrd_scans, xrd_points, xrd_references), migration, CRUD, stamps, Compact and copies."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pytest

from kabal.core.xrd import XRD_PARSER_VERSION
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION
from kabal.storage.xrd import XrdStore, XrdStoreError
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")


def _pks(con) -> dict[str, list[str]]:
    return {
        r[0]: list(r[2])
        for r in con.execute(
            "SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()"
        ).fetchall()
        if r[1] == "PRIMARY KEY"
    }


def _parsed(
    name: str = "scan", seed: int = 0, wl: Wavelength | None = None, esd: bool = False, file_hash: str = "h"
) -> ParsedScan:
    x, y, _ = synthetic_pattern()
    rng = np.random.default_rng(seed)
    counts = rng.poisson(y).astype(float)
    return ParsedScan(
        name=name, two_theta=x, intensity=counts, esd=np.sqrt(np.maximum(counts, 1)) if esd else None,
        wavelength=CU if wl is None else wl, format="stoe_raw", source_filename=f"{name}.raw", file_hash=file_hash + str(seed),
        acquired_at="2026-10-05T15:49:00", meta={"k": 1}, comment="first heat",
    )  # fmt: skip


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "xrd.batdb")
    catalog = CatalogManager(db)
    catalog.create_experiment(name="Cell A", experiment_id="EXP-0001")
    yield db, catalog, XrdStore(catalog)
    db.close()


def test_new_database_has_the_xrd_tables_and_primary_keys(project) -> None:
    db, _cat, _store = project
    assert CURRENT_SCHEMA_VERSION >= 11
    pks = _pks(db.connection)
    assert (
        pks["xrd_scans"] == ["scan_id"]
        and pks["xrd_points"] == ["scan_id", "point_index"]
        and pks["xrd_references"] == ["ref_id"]
    )
    cols = {r[0] for r in db.connection.execute("DESCRIBE xrd_scans").fetchall()}
    assert {"batch", "scan_type", "experiment_id", "potential_V", "acquired_at", "wavelength_ka1_A", "wavelength_source",
            "ka2_ka1_ratio", "processing_json", "file_hash", "parser_version"} <= cols  # fmt: skip


def test_migration_v10_to_v11_backs_up_and_adds_the_tables(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    ProjectDatabase.create_new(path).close()
    con = duckdb.connect(str(path))
    for t in ("xrd_points", "xrd_scans", "xrd_references"):
        con.execute(f"DROP TABLE IF EXISTS {t}")
    con.execute("UPDATE app_meta SET value='10' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()
    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in db.migration_message
        backups = list(tmp_path.glob("old.v10*.bak.batdb"))
        assert len(backups) == 1 and backups[0].stat().st_size > 0
        store = XrdStore(CatalogManager(db))
        assert store.list_scans() == []
        store.add_scan(_parsed())  # usable straight after the migration
    finally:
        db.close()
    bcon = duckdb.connect(str(backups[0]), read_only=True)
    try:
        tables = {r[0] for r in bcon.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        assert "xrd_scans" not in tables
        assert int(bcon.execute("SELECT value FROM app_meta WHERE key='schema_version'").fetchone()[0]) == 10
    finally:
        bcon.close()


def test_add_scan_round_trips_points_exactly_and_records_the_provenance(project) -> None:
    _db, _cat, store = project
    p = _parsed("PSD1", esd=True)
    s = store.add_scan(p, batch="B21", sample_name="V2S3 · 1 M", scan_type="pristine", notes="n")
    assert s.scan_id == "XRD-0001" and s.n_points == p.n_points
    tt, y, esd = store.get_points(s.scan_id)
    np.testing.assert_array_equal(tt, p.two_theta)
    np.testing.assert_array_equal(y, p.intensity)
    np.testing.assert_allclose(esd, p.esd)
    assert (s.batch, s.sample_name, s.scan_type) == ("B21", "V2S3 · 1 M", "pristine")
    assert s.parser_version == XRD_PARSER_VERSION and s.file_format == "stoe_raw" and s.source_filename == "PSD1.raw"
    assert s.meta["k"] == 1 and s.meta["comment"] == "first heat"
    assert s.acquired_at == "2026-10-05T15:49:00"
    assert s.two_theta_min == pytest.approx(10.0) and s.two_theta_max == pytest.approx(70.0)
    assert s.wavelength.source == "file" and s.wavelength.radiation == "Cu" and s.has_wavelength
    s2 = store.add_scan(_parsed("PSD2", seed=2))
    assert s2.scan_id == "XRD-0002"
    _, _, no_esd = store.get_points(s2.scan_id)
    assert no_esd is None


def test_scan_without_experiment_and_without_wavelength_is_a_normal_scan(project) -> None:
    _db, _cat, store = project
    s = store.add_scan(_parsed("ref", wl=Wavelength()), scan_type="reference")
    assert s.experiment_id is None and not s.has_wavelength and s.wavelength_source == "none" and s.radiation is None
    store.set_wavelength([s.scan_id], Wavelength.from_radiation("Mo"))
    got = store.require_scan(s.scan_id)
    assert got.wavelength_source == "user" and got.wavelength.radiation == "Mo" and got.ka2_ka1_ratio == 0.5
    with pytest.raises(XrdStoreError, match="radiation"):
        store.set_wavelength([s.scan_id], Wavelength())


def test_validation_messages(project) -> None:
    _db, _cat, store = project
    with pytest.raises(XrdStoreError, match="Scan type"):
        store.add_scan(_parsed(), scan_type="weird")
    with pytest.raises(XrdStoreError, match="does not exist"):
        store.add_scan(_parsed(), experiment_id="EXP-9999")
    s = store.add_scan(_parsed())
    with pytest.raises(XrdStoreError, match="name"):
        store.update_scan(s.scan_id, name="   ")
    with pytest.raises(XrdStoreError, match="cannot be edited"):
        store.update_scan(s.scan_id, wavelength_ka1_A=1.0)
    with pytest.raises(XrdStoreError, match="timestamp"):
        store.update_scan(s.scan_id, acquired_at="yesterday")
    with pytest.raises(XrdStoreError, match="finite"):
        store.update_scan(s.scan_id, potential_V=float("nan"))
    with pytest.raises(XrdStoreError, match="no longer exists"):
        store.require_scan("XRD-0099")


def test_update_link_potential_and_filters(project) -> None:
    _db, _cat, store = project
    a = store.add_scan(_parsed("a", 1), batch="B21", scan_type="pristine")
    b = store.add_scan(_parsed("b", 2), batch="B21", scan_type="operando")
    c = store.add_scan(_parsed("c", 3), scan_type="reference")
    u = store.update_scan(b.scan_id, experiment_id="EXP-0001", potential_V=2.1, reference_electrode="Li/Li+")
    assert (
        u.experiment_id == "EXP-0001"
        and u.potential_V == 2.1
        and u.potential_source == "user"
        and u.reference_electrode == "Li/Li+"
    )
    assert [s.scan_id for s in store.list_scans(batch="B21")] == [a.scan_id, b.scan_id]
    assert [s.scan_id for s in store.list_scans(batch="")] == [c.scan_id]
    assert [s.scan_id for s in store.list_scans(scan_type="operando")] == [b.scan_id]
    assert [s.scan_id for s in store.list_scans(experiment_id="EXP-0001")] == [b.scan_id]
    assert store.update_scan(b.scan_id, potential_V=None).potential_source is None


def test_deleting_the_experiment_keeps_its_scans_and_clears_the_link(project) -> None:
    _db, cat, store = project
    s = store.add_scan(_parsed(), experiment_id="EXP-0001", scan_type="operando")
    assert cat.delete_experiment("EXP-0001", confirm=True)
    got = store.require_scan(s.scan_id)
    assert got.experiment_id is None and got.scan_type == "operando"


def test_processing_is_stored_without_touching_the_points_and_changes_the_meta_stamp_only(project) -> None:
    _db, _cat, store = project
    s = store.add_scan(_parsed())
    d0, m0 = store.data_stamp(s.scan_id), store.meta_stamp(s.scan_id)
    _tt0, y0, _ = store.get_points(s.scan_id)
    prm = ProcessingParams(baseline="snip", smooth=True, normalise="max")
    store.set_processing(s.scan_id, prm)
    assert store.require_scan(s.scan_id).processing == prm
    assert store.data_stamp(s.scan_id) == d0 and store.meta_stamp(s.scan_id) != m0
    _tt1, y1, _ = store.get_points(s.scan_id)
    np.testing.assert_array_equal(y0, y1)
    with pytest.raises(ValueError):
        store.set_processing(s.scan_id, ProcessingParams(baseline="nope"))
    store.set_wavelength([s.scan_id], Wavelength.from_radiation("Mo"))
    assert store.meta_stamp(s.scan_id) != m0


def test_delete_scan_removes_points_and_clears_holder_references(project) -> None:
    db, _cat, store = project
    holder = store.add_scan(_parsed("holder", 1), scan_type="reference")
    s = store.add_scan(_parsed("sample", 2))
    store.set_processing(s.scan_id, ProcessingParams(background_scan_id=holder.scan_id, background_scale=0.9))
    assert store.delete_scan(holder.scan_id) and not store.delete_scan(holder.scan_id)
    assert (
        db.connection.execute("SELECT count(*) FROM xrd_points WHERE scan_id = ?", [holder.scan_id]).fetchone()[0] == 0
    )
    assert store.require_scan(s.scan_id).processing.background_scan_id is None


def test_find_by_hash_reports_a_file_imported_twice(project) -> None:
    _db, _cat, store = project
    s = store.add_scan(_parsed("x", 1, file_hash="same"))
    assert [f.scan_id for f in store.find_by_hash(s.file_hash)] == [s.scan_id]
    assert store.find_by_hash("nope") == []


def test_references_crud_and_unique_names(project) -> None:
    _db, _cat, store = project
    r = store.add_reference("Si", "cif", "data_Si\n", "si.cif", "abc")
    assert store.get_reference(r.ref_id).content == "data_Si\n" and r.source == "cif"
    with pytest.raises(XrdStoreError, match="already exists"):
        store.add_reference("si", "peaklist", "d,I\n3,100\n")
    with pytest.raises(XrdStoreError, match="empty"):
        store.add_reference("E", "peaklist", "  ")
    with pytest.raises(XrdStoreError, match="'cif' or a 'peaklist'"):
        store.add_reference("E", "pdf", "x")
    assert [x.name for x in store.list_references()] == ["Si"]
    assert store.delete_reference(r.ref_id) and not store.delete_reference(r.ref_id)


def test_compact_keeps_everything_byte_for_byte_and_the_constraints(project) -> None:
    db, _cat, store = project
    s = store.add_scan(_parsed("é scan", esd=True), batch="B21", scan_type="post-mortem", notes="ünï")
    store.set_processing(s.scan_id, ProcessingParams(baseline="arpls"))
    ref = store.add_reference("Ref ü", "peaklist", "d,I\n3.1,100\n")
    before_scan = store.require_scan(s.scan_id)
    before_pts = store.get_points(s.scan_id)
    db.compact()
    assert store.require_scan(s.scan_id) == before_scan
    after = store.get_points(s.scan_id)
    for a, b in zip(before_pts, after, strict=True):
        np.testing.assert_array_equal(a, b)
    assert store.get_reference(ref.ref_id) == ref
    pks = _pks(db.connection)
    assert pks["xrd_scans"] == ["scan_id"] and pks["xrd_points"] == ["scan_id", "point_index"]
    with pytest.raises(duckdb.ConstraintException):
        db.connection.execute("INSERT INTO xrd_points VALUES (?, 0, 1.0, 1.0, NULL)", [s.scan_id])
    nxt = store.add_scan(_parsed("next", 9))
    assert nxt.scan_id == "XRD-0002"  # the counter survives Compact


def test_save_copy_and_reopen_keep_scans(project, tmp_path: Path) -> None:
    db, _cat, store = project
    s = store.add_scan(_parsed(), batch="B24")
    copy_db = db.save_copy_as(tmp_path / "copy.batdb")
    try:
        cs = XrdStore(CatalogManager(copy_db))
        assert [x.scan_id for x in cs.list_scans()] == [s.scan_id]
        np.testing.assert_array_equal(cs.get_points(s.scan_id)[1], store.get_points(s.scan_id)[1])
    finally:
        copy_db.close()
    path = Path(db.path)
    db.close()
    reopened = ProjectDatabase.open(path)
    try:
        assert [x.name for x in XrdStore(CatalogManager(reopened)).list_scans()] == ["scan"]
    finally:
        reopened.close()
