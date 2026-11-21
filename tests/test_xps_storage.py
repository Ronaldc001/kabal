"""Phase 14a: schema v17 (XPS tables), the v16 -> v17 migration with backup, the XPS store, catalog hooks, Compact."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pytest

from kabal.core.xps.calibration import Calibration
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION
from kabal.storage.xps import XpsStore, XpsStoreError
from tests.xps_fixtures import Region, axis, build_phi, c1s_survey_spectrum, gaussian


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "xps.batdb")
    catalog = CatalogManager(db)
    yield db, catalog, XpsStore(catalog)
    db.close()


def _pks(con) -> dict[str, list[str]]:
    return {
        r[0]: list(r[2])
        for r in con.execute("SELECT table_name, constraint_type, constraint_column_names FROM duckdb_constraints()").fetchall()
        if r[1] == "PRIMARY KEY"
    }


def _add(store: XpsStore, data: bytes | None = None, **kw):
    data = data or c1s_survey_spectrum(282.0, s2p_centre=159.5)
    return store.add_acquisition(parse_phi_bytes(data, "Ronal_01_120_14_B25_035V_Dch_01.spe"), data, **kw)


def test_schema_is_v18_with_the_xps_tables(project) -> None:
    db, _cat, _store = project
    assert CURRENT_SCHEMA_VERSION == 20  # v20 = XPS named analyses (2026-11-21)
    tables = {r[0] for r in db.connection.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
    assert {"xps_acquisitions", "xps_regions", "xps_points"} <= tables
    pks = _pks(db.connection)
    assert pks["xps_acquisitions"] == ["acq_id"]
    assert pks["xps_regions"] == ["acq_id", "region_index"]
    assert pks["xps_points"] == ["acq_id", "region_index", "cycle_index", "point_index"]


def test_migration_v16_to_v17_backs_up_and_adds_the_tables(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    ProjectDatabase.create_new(path).close()
    con = duckdb.connect(str(path))
    for t in ("xps_points", "xps_regions", "xps_acquisitions"):
        con.execute(f"DROP TABLE {t}")
    con.execute("UPDATE app_meta SET value='16' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()
    db = ProjectDatabase.open(path)
    try:
        assert db.migration_message and "migrated to schema v20" in db.migration_message
        backups = list(tmp_path.glob("old.v16*.bak.batdb"))
        assert len(backups) == 1 and backups[0].stat().st_size > 0
        store = XpsStore(CatalogManager(db))
        assert store.list_acquisitions() == []
        _add(store)
    finally:
        db.close()
    bcon = duckdb.connect(str(backups[0]), read_only=True)
    try:
        tables = {r[0] for r in bcon.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
        assert "xps_acquisitions" not in tables
    finally:
        bcon.close()


def test_add_and_read_back(project) -> None:
    _db, _cat, store = project
    data = c1s_survey_spectrum(282.0, s2p_centre=159.5)
    tokens = {"batch": {"value": "B25", "confirmed": False}, "potential": {"value": 0.35, "confirmed": False}}
    acq = _add(store, data, batch="B25", state="discharged", potential_V=0.35, potential_from_filename=True, filename_tokens=tokens)
    assert acq.acq_id == "XPS-0001" and acq.name == "B25_035V_Dch_01"  # the position name is the default name
    assert acq.state == "discharged" and acq.potential_V == pytest.approx(0.35) and acq.potential_source == "filename"
    assert acq.unconfirmed_tokens == {"batch": "B25", "potential": 0.35}
    assert acq.file_type == "SPECTRUM" and acq.n_cycles == 1 and acq.position_id == 14 and acq.acquired_date == "2026-11-09"
    assert acq.calibration == Calibration()
    assert store.file_bytes(acq.acq_id) == data
    regs = store.regions(acq.acq_id)
    assert [r.label for r in regs] == ["Survey", "C 1s", "S 2p"]
    be, y = store.region_data(acq.acq_id, 2)
    np.testing.assert_allclose(be, axis(296.0, -0.1, 201))
    assert y.size == 201 and be[np.argmax(y)] == pytest.approx(282.0)
    assert store.find_by_hash(acq.file_hash)[0].acq_id == acq.acq_id
    assert _add(store).acq_id == "XPS-0002"
    with pytest.raises(XpsStoreError, match="no data points"):
        store.region_data(acq.acq_id, 9)


def test_profile_points_are_stored_per_cycle(project) -> None:
    _db, _cat, store = project
    be = axis(296.0, -0.1, 201)
    y = np.stack([800 + gaussian(be, 284.8, 1.2, 3000 * (1 - 0.3 * k)) for k in range(3)])
    data = build_phi([Region("C1s", 6, 296.0, -0.1, y, 55.0)], file_type="DEPTHPRO", tables={"s": np.array([[90, 180, 270]])})
    acq = store.add_acquisition(parse_phi_bytes(data, "p.pro"), data)
    assert acq.n_cycles == 3 and acq.meta["tables"]["s"] == [[90.0, 180.0, 270.0]]
    for c in range(3):
        np.testing.assert_allclose(store.region_data(acq.acq_id, 1, c)[1], y[c].astype(np.float32))


def test_update_confirms_and_validates(project) -> None:
    _db, cat, store = project
    tokens = {"potential": {"value": 0.13, "confirmed": False}, "state": {"value": "discharged", "confirmed": False}}
    acq = _add(store, state="discharged", potential_V=0.13, potential_from_filename=True, filename_tokens=tokens)
    acq = store.update_acquisition(acq.acq_id, potential_V=-0.13)  # the user corrects the missing minus
    assert acq.potential_V == pytest.approx(-0.13) and acq.potential_source == "user"
    assert acq.unconfirmed_tokens == {"state": "discharged"}
    acq = store.confirm_filename_tokens(acq.acq_id)
    assert acq.unconfirmed_tokens == {}
    with pytest.raises(XpsStoreError, match="Unknown state"):
        store.update_acquisition(acq.acq_id, state="half")
    with pytest.raises(XpsStoreError, match="cannot be edited"):
        store.update_acquisition(acq.acq_id, file_hash="x")
    with pytest.raises(XpsStoreError, match="does not exist"):
        store.update_acquisition(acq.acq_id, experiment_id="EXP-9999")
    with pytest.raises(XpsStoreError, match="finite"):
        store.update_acquisition(acq.acq_id, potential_V=float("nan"))
    assert store.update_acquisition(acq.acq_id, state="unknown").state is None
    assert "B25" not in cat.batch_names()
    store.update_acquisition(acq.acq_id, batch="  B25 ", composition="V2S3-Li2S")
    assert "B25" in cat.batch_names() and "V2S3-Li2S" in cat.composition_names()


def test_calibration_is_stored_and_applied(project) -> None:
    _db, _cat, store = project
    acq = _add(store)
    res = store.calibration_result(acq.acq_id, cal=Calibration("c1s"))
    assert res.ok and res.shift_eV == pytest.approx(2.8, abs=0.01)
    store.set_calibration(acq.acq_id, Calibration("c1s", reference_eV=285.0))
    assert store.require(acq.acq_id).calibration.reference_eV == 285.0
    assert store.calibration_result(acq.acq_id).shift_eV == pytest.approx(3.0, abs=0.01)


def test_link_tag_and_experiment_delete_unlinks(project) -> None:
    _db, cat, store = project
    exp_id = cat.create_experiment(name="Cell", batch="B25")
    acq = _add(store, experiment_id=exp_id)
    assert cat.experiments_with_xps() == [exp_id]
    assert "xps" in cat.experiment_technique_keys()[exp_id]
    assert "xps" in cat.technique_inventory()
    assert [a.acq_id for a in store.list_acquisitions(experiment_id=exp_id)] == [acq.acq_id]
    cat.delete_experiment(exp_id, confirm=True)
    kept = store.require(acq.acq_id)
    assert kept.experiment_id is None  # the acquisition stays, as a sample entry


def test_delete_and_add_errors(project) -> None:
    _db, _cat, store = project
    acq = _add(store)
    assert store.delete_acquisition(acq.acq_id)
    assert not store.delete_acquisition(acq.acq_id)
    con = store.catalog.con
    assert con.execute("SELECT count(*) FROM xps_points").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM xps_regions").fetchone()[0] == 0
    with pytest.raises(XpsStoreError, match="no longer exists"):
        store.require(acq.acq_id)
    with pytest.raises(XpsStoreError, match="Unknown state"):
        _add(store, state="half")
    with pytest.raises(XpsStoreError, match="does not exist"):
        _add(store, experiment_id="EXP-0042")


def test_compact_keeps_xps_rows_and_keys(project) -> None:
    db, _cat, store = project
    data = c1s_survey_spectrum()
    acq = _add(store, data)
    store.set_calibration(acq.acq_id, Calibration("c1s"))
    n_points = db.connection.execute("SELECT count(*) FROM xps_points").fetchone()[0]
    db.compact()
    assert db.connection.execute("SELECT count(*) FROM xps_points").fetchone()[0] == n_points
    assert store.file_bytes(acq.acq_id) == data
    assert store.require(acq.acq_id).calibration.reference == "c1s"
    pks = _pks(db.connection)
    assert pks["xps_points"] == ["acq_id", "region_index", "cycle_index", "point_index"]


def test_check_sign_threshold_is_a_project_setting(project) -> None:
    _db, _cat, store = project
    assert store.check_sign_threshold() == pytest.approx(0.2)
    acq = _add(store, state="discharged", potential_V=0.13)
    assert store.needs_sign_check(acq)
    assert store.set_check_sign_threshold(0.1) == pytest.approx(0.1)
    assert store.check_sign_threshold() == pytest.approx(0.1) and not store.needs_sign_check(acq)
    for bad in (0, -1, 6, "x"):
        with pytest.raises(XpsStoreError, match="check-sign threshold"):
            store.set_check_sign_threshold(bad)
    store.catalog.con.execute("UPDATE app_meta SET value = 'junk' WHERE key = 'xps_check_sign_below_V'")
    assert store.check_sign_threshold() == pytest.approx(0.2)  # an unreadable stored value falls back to the default


def test_sample_kind_and_sputter_source_are_stored(project) -> None:
    _db, _cat, store = project
    acq = _add(store)
    assert acq.sample_kind == "surface-only" and acq.sample_kind_label == "Surface-only" and acq.meta["sputter_source"] is None
    be = axis(296.0, -0.1, 201)
    y = np.stack([800 + gaussian(be, 284.8, 1.2, 3000)] * 2)
    data = build_phi(
        [Region("C1s", 6, 296.0, -0.1, y, 55.0)], file_type="DEPTHPRO", tables={"s": np.array([[90.0, 180.0]])},
        extra_header="DepthCalDef: 1 Layer1 1 0.0000 0.0000 Ar+ 3.00 1.50 2 '2kV2x2_1myA' 2.000",
    )  # fmt: skip
    prof = store.add_acquisition(parse_phi_bytes(data, "p.pro"), data)
    assert prof.sample_kind == "sputtered" and prof.meta["sputter_source"] == "Ar+ '2kV2x2_1myA'"


def test_presets_are_project_settings_and_calibrations_keep_a_snapshot(project) -> None:
    _db, _cat, store = project
    assert store.list_presets() == []  # none is built in
    p = store.save_preset("S 2p3/2 (PS4)", "S2p", 161.6, "own measurement")
    assert [x.name for x in store.list_presets()] == ["S 2p3/2 (PS4)"] and p.line == "S 2p"
    with pytest.raises(XpsStoreError, match="already exists"):
        store.save_preset("s 2P3/2 (ps4)", "S 2p", 161.0, "x")
    with pytest.raises(XpsStoreError, match="source"):
        store.save_preset("Other", "S 2p", 161.0, "")
    edited = store.save_preset("S 2p3/2 (PS4)", "S 2p", 161.7, "corrected", preset_id=p.preset_id)
    assert len(store.list_presets()) == 1 and edited.reference_eV == 161.7
    acq = _add(store)
    store.set_calibration(acq.acq_id, edited.calibration(3))
    assert store.delete_preset(p.preset_id) and store.list_presets() == [] and not store.delete_preset(p.preset_id)
    cal = store.require(acq.acq_id).calibration  # the calibration keeps its own copy of the deleted preset
    assert (cal.reference, cal.preset_name, cal.reference_eV, cal.preset_source) == ("preset", "S 2p3/2 (PS4)", 161.7, "corrected")
    assert store.calibration_result(acq.acq_id).ok
