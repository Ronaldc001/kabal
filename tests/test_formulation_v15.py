"""Closing the formulation work (2026-11-06 review): a CAM mass derived from the composite mass × the CAM share is the amber active
mass (a stored mass wins), and schema v15 removes the old *Active fraction* field, migrating it into CAM components.

Synthetic values with known answers: 8.20 mg composite × 30 % CAM = 2.46 mg; 1C = 750.63 mAh/g × 2.46 mg = 1.8465498 mAh.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from kabal.core import formulation as fm
from kabal.core.requirements import get_field_status
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import ACTIVE_FRACTION_ARCHIVE_KEY, CURRENT_SCHEMA_VERSION

B21 = fm.Formulation.of([("V2S3-based", fm.CAM, 30.0), ("CNF", fm.ADDITIVE, 10.0), ("LPSCl", fm.ELECTROLYTE, 60.0)])


@pytest.fixture()
def cat(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "f.batdb")
    yield CatalogManager(db)
    db.close()


def test_derived_cam_mass_is_the_amber_active_mass(cat: CatalogManager) -> None:
    cat.create_experiment(experiment_id="EXP-1", name="r01", batch="B21", cell_id="T01", composite_mass_g=8.2e-3,
                          theoretical_capacity_mAh_g=750.63, theoretical_capacity_source="user")  # fmt: skip
    cat.set_batch_formulation("B21", B21)
    e = cat.get_experiment("EXP-1")
    assert e["active_mass_g"] == pytest.approx(2.46e-3)
    assert e["active_mass_source"] == "formulation" and e["active_mass_confirmed"] is False
    assert e["active_mass_stored_g"] is None
    status, desc = get_field_status("active_mass_g", e)
    assert status == "AMBER" and "composite mass × CAM %" in desc and "2.460 mg" in desc
    assert cat.one_c_basis(e).capacity_Ah == pytest.approx(750.63e-3 * 2.46e-3 * 1e3 / 1e3)  # 1.8465 mAh
    # never written: the stored column stays empty
    (stored,) = cat.con.execute("SELECT active_mass_g FROM experiments WHERE experiment_id = 'EXP-1'").fetchone()
    assert stored is None
    # the list views see the same amber mass
    (listed,) = [x for x in cat.list_experiments() if x["experiment_id"] == "EXP-1"]
    assert listed["active_mass_g"] == pytest.approx(2.46e-3) and listed["active_mass_source"] == "formulation"


def test_a_stored_active_mass_wins(cat: CatalogManager) -> None:
    cat.create_experiment(experiment_id="EXP-1", name="r01", batch="B21", cell_id="T01", composite_mass_g=8.2e-3,
                          active_mass_g=2.5e-3, active_mass_source="file")  # fmt: skip
    cat.set_batch_formulation("B21", B21)
    e = cat.get_experiment("EXP-1")
    assert e["active_mass_g"] == pytest.approx(2.5e-3) and e["active_mass_source"] == "file"
    # confirming the derived value (no stored mass) stores it as typed
    cat.create_experiment(experiment_id="EXP-2", name="r02", batch="B21", cell_id="T02", composite_mass_g=8.2e-3)
    e2 = cat.get_experiment("EXP-2")
    cat.update_experiment("EXP-2", active_mass_g=e2["active_mass_g"], active_mass_confirmed=True, active_mass_source="user")
    e2 = cat.get_experiment("EXP-2")
    assert e2["active_mass_source"] == "user" and e2["active_mass_stored_g"] == pytest.approx(2.46e-3)


def test_no_formulation_or_no_composite_means_no_derived_mass(cat: CatalogManager) -> None:
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B21", cell_id="T01", composite_mass_g=8.2e-3)
    assert cat.get_experiment("EXP-1")["active_mass_g"] is None  # no formulation
    cat.create_experiment(experiment_id="EXP-2", name="b", batch="B21", cell_id="T02")
    cat.set_batch_formulation("B21", B21)
    assert cat.get_experiment("EXP-2")["active_mass_g"] is None  # no composite mass


def test_editor_hint_says_the_derived_mass_is_used(cat: CatalogManager) -> None:
    from kabal.ui.metadata_editor import MetadataEditor

    cat.create_experiment(experiment_id="EXP-1", name="r01", batch="B21", cell_id="T01", composite_mass_g=8.2e-3)
    cat.set_batch_formulation("B21", B21)
    col = MetadataEditor(catalog=cat)._build_formulation_section(cat.get_experiment("EXP-1"), "EXP-1")
    hint = next(o for o in col.objects if "kabal-formulation-hint" in (o.css_classes or []))
    assert "2.460 mg" in hint.object and "used as the amber active mass" in hint.object


def test_header_marks_the_derived_mass(cat: CatalogManager) -> None:
    from kabal.ui.experiment_view import ExperimentView

    cat.create_experiment(experiment_id="EXP-1", name="r01", batch="B21", cell_id="T01", composite_mass_g=8.2e-3)
    cat.set_batch_formulation("B21", B21)
    exp = cat.get_experiment("EXP-1")
    view = ExperimentView()
    view._render_summary_card(exp, first_q=None, first_q_unit="mAh/g", first_q_nom_mAh=None)
    text = view._summary_card_pane[2].object
    assert "kabal-mass-derived" in text and "2.460 mg (from formulation)" in text


def _v14_with_fractions(path: Path) -> None:
    """A v14 project (columns as v14 had them) with four experiments carrying old active fractions."""
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    for i, batch in enumerate(["B01", "B21", "B22", "B23", "B07"], start=1):
        cat.create_experiment(experiment_id=f"EXP-{i}", name=f"e{i}", batch=batch, cell_id=f"C{i}")
    cat.set_batch_formulation("B21", B21)  # EXP-2: the batch already says 30 % CAM
    cat.set_experiment_formulation("EXP-3", B21)  # EXP-3: its own formulation (kept)
    db.close()
    con = duckdb.connect(str(path))
    for (idx,) in con.execute("SELECT index_name FROM duckdb_indexes() WHERE table_name = 'experiments'").fetchall():
        con.execute(f"DROP INDEX {idx}")
    con.execute("ALTER TABLE experiments DROP COLUMN rate_settings_json")
    con.execute("ALTER TABLE experiments ADD COLUMN active_fraction DOUBLE DEFAULT 1.0")
    con.execute("ALTER TABLE samples ADD COLUMN active_fraction DOUBLE DEFAULT 1.0")
    for eid, frac in [("EXP-1", 0.3), ("EXP-2", 0.3), ("EXP-3", 0.5), ("EXP-4", 1.0), ("EXP-5", 1.5)]:
        con.execute("UPDATE experiments SET active_fraction = ? WHERE experiment_id = ?", [frac, eid])
    con.execute("UPDATE app_meta SET value='14' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()


def test_migration_v14_to_v15_moves_active_fraction_into_cam_components(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    _v14_with_fractions(path)
    db = ProjectDatabase.open(path)
    try:
        assert CURRENT_SCHEMA_VERSION == 20 and "migrated to schema v20" in (db.migration_message or "")  # v16 figure templates, v17 XPS, v18 XPS samples, v19 name source
        assert len(list(tmp_path.glob("old.v14*.bak.batdb"))) == 1  # Kabal's own backup before migrating
        cat = CatalogManager(db)
        cols = {r[0] for r in cat.con.execute("SELECT column_name FROM information_schema.columns WHERE table_name='experiments'").fetchall()}
        assert "active_fraction" not in cols and "rate_settings_json" in cols
        scols = {r[0] for r in cat.con.execute("SELECT column_name FROM information_schema.columns WHERE table_name='samples'").fetchall()}
        assert "active_fraction" not in scols
        e1 = cat.get_experiment("EXP-1")
        assert e1["formulation_label"] == "CAM 30 % · rest (old active fraction) 70 %"
        assert e1["formulation_confirmed"] is False and e1["formulation_inherited"] is False
        assert fm.from_dict(e1["effective_formulation"]).cam_fraction == pytest.approx(0.30)
        e2 = cat.get_experiment("EXP-2")
        assert e2["formulation_inherited"] is True and e2["formulation_label"] == B21.label()  # same CAM share: nothing written
        e3 = cat.get_experiment("EXP-3")
        assert e3["formulation_label"] == B21.label() and e3["formulation_inherited"] is False  # own formulation kept
        assert cat.get_experiment("EXP-4")["formulation_label"] == ""  # 1.0 = the old default: nothing to migrate
        assert cat.get_experiment("EXP-5")["formulation_label"] == ""  # 1.5 is not a fraction
        archive = json.loads(db.get_meta(ACTIVE_FRACTION_ARCHIVE_KEY))
        assert archive["EXP-1"] == {"active_fraction": 0.3, "action": "migrated: CAM component"}
        assert archive["EXP-2"]["action"].startswith("dropped: the formulation already")
        assert archive["EXP-3"]["action"].startswith("dropped: the experiment has its own")
        assert archive["EXP-5"]["action"] == "dropped: outside 0–1" and "EXP-4" not in archive
        # the index on notebook_id is back
        idx = {r[0] for r in cat.con.execute("SELECT index_name FROM duckdb_indexes() WHERE table_name='experiments'").fetchall()}
        assert "idx_experiments_notebook_id" in idx
    finally:
        db.close()
