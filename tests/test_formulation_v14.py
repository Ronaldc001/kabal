"""Phase 12 (schema v14): electrode formulation as a list of components (name, role, wt%) per batch with a per-experiment override,
project templates (amber when Kabal applies them), the masses it implies, the Library group / filter, the Experiment header
(formulation line, mass mismatch, utilization above 100 %), the in-v14 rewrite of the first build's fixed fields, and composition-only
re-read.

B21 · T01 numbers are the ones read in the user's bat2 project (active mass 2.46 mg) and given by the user (CAM 30 %, CNF 10 %, LPSCl 60 %).
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import panel as pn
import pytest

from kabal.core import formulation as fm
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.schema import CURRENT_SCHEMA_VERSION
from kabal.ui.catalog_sidebar import NO_FORMULATION, CatalogSidebar

B21 = fm.Formulation.of([("V2S3-based", fm.CAM, 30.0), ("CNF", fm.ADDITIVE, 10.0), ("LPSCl", fm.ELECTROLYTE, 60.0)])
B21_LABEL = "CAM (V2S3-based) 30 % · CNF 10 % · LPSCl 60 %"
LFP = fm.Formulation.of([("LFP", "CAM", 90), ("carbon black", "conductive additive", 5), ("PVDF", "binder", 5)])


@pytest.fixture()
def cat(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "f.batdb")
    yield CatalogManager(db)
    db.close()


def test_components_label_json_round_trip_and_problems() -> None:
    assert B21.label() == B21_LABEL and B21.cam_fraction == pytest.approx(0.30)
    assert fm.from_json(B21.to_json()) == B21 and B21.problems() == []
    assert fm.Formulation().to_json() == "" and fm.from_json("").is_empty and fm.from_json("{bad").is_empty
    bad = fm.Formulation.of([("", "CAM", 30), ("CNF", "additive", 10), ("LPSCl", "SE", 50)])  # role aliases normalised
    assert [c.role for c in bad.components] == [fm.CAM, fm.ADDITIVE, fm.ELECTROLYTE]
    assert any("add up to 90 %" in p for p in bad.problems())
    assert fm.Formulation.of([("x", "CAM", 120)]).cam_fraction is None
    assert any("CAM role" in p for p in fm.Formulation.of([("CNF", fm.ADDITIVE, 100)]).problems())


def test_universal_liquid_cell_two_additives_two_cams() -> None:
    assert LFP.problems() == [] and LFP.cam_fraction == pytest.approx(0.90)
    assert LFP.label() == "CAM (LFP) 90 % · carbon black 5 % · PVDF 5 %"
    assert not any(c.role == fm.ELECTROLYTE for c in LFP.components)  # no solid electrolyte needed
    two_add = fm.Formulation.of([("NMC811", "CAM", 94), ("Super P", "conductive additive", 2), ("CNT", "conductive additive", 1),
                                 ("PVDF", "binder", 3)])  # fmt: skip
    assert two_add.problems() == [] and two_add.cam_fraction == pytest.approx(0.94)
    two_cam = fm.Formulation.of([("V2S3", "CAM", 20), ("Li2S", "CAM", 10), ("CNF", "conductive additive", 10),
                                 ("LPSCl", "solid electrolyte", 60)])  # fmt: skip
    assert two_cam.cam_fraction == pytest.approx(0.30)  # CAM mass for 1C = sum of the CAM-role components
    assert fm.check_masses(2.46e-3, None, two_cam).derived_composite_g == pytest.approx(2.46e-3 / 0.30)
    assert fm.Formulation.of([("V2S3", "CAM", None), ("CNF", "conductive additive", 10)]).cam_fraction is None


def test_first_v14_build_fields_read_as_components() -> None:
    legacy = json.dumps({"cam_pct": 30.0, "additive_name": "CNF", "additive_pct": 10.0, "electrolyte_name": "LPSCl",
                         "electrolyte_pct": 60.0})  # fmt: skip
    f = fm.from_json(legacy)
    assert [(c.name, c.role, c.pct) for c in f.components] == [("", fm.CAM, 30.0), ("CNF", fm.ADDITIVE, 10.0),
                                                                ("LPSCl", fm.ELECTROLYTE, 60.0)]  # fmt: skip
    assert f.label() == "CAM 30 % · CNF 10 % · LPSCl 60 %" and f.confirmed


def test_b21_masses_derived_both_ways_and_the_2_percent_flag() -> None:
    chk = fm.check_masses(2.46e-3, None, B21)
    assert chk.derived_composite_g == pytest.approx(2.46e-3 / 0.30)  # 8.20 mg
    assert round(chk.derived_composite_g * 1e3, 2) == 8.2
    assert fm.check_masses(None, 8.2e-3, B21).derived_active_g == pytest.approx(2.46e-3)
    ok = fm.check_masses(2.46e-3, 8.21e-3, B21)  # 8.21 vs 8.20 mg: 0.1 % apart
    assert ok.mismatch == pytest.approx(0.01 / 8.2, rel=1e-6) and not ok.disagrees
    off = fm.check_masses(2.46e-3, 8.5e-3, B21)  # 3.7 % apart
    assert off.disagrees and "more than 2 %" in fm.mismatch_message(2.46e-3, 8.5e-3, B21, off)
    assert fm.check_masses(2.46e-3, 8.5e-3, fm.Formulation()) == fm.MassCheck()  # no CAM: nothing derived, nothing flagged


def test_migration_v13_to_v14_adds_the_columns(tmp_path: Path) -> None:
    path = tmp_path / "old.batdb"
    db = ProjectDatabase.create_new(path)
    CatalogManager(db).create_experiment(experiment_id="EXP-1", name="old", batch="B21", cell_id="T01")
    db.close()
    con = duckdb.connect(str(path))
    for (idx,) in con.execute("SELECT index_name FROM duckdb_indexes() WHERE table_name = 'experiments'").fetchall():
        con.execute(f"DROP INDEX {idx}")
    con.execute("ALTER TABLE experiments DROP COLUMN formulation_json")
    con.execute("ALTER TABLE batches DROP COLUMN formulation_json")
    con.execute("UPDATE app_meta SET value='13' WHERE key='schema_version'")
    con.execute("CHECKPOINT")
    con.close()
    db = ProjectDatabase.open(path)
    try:
        assert f"migrated to schema v{CURRENT_SCHEMA_VERSION}" in (db.migration_message or "")
        assert len(list(tmp_path.glob("old.v13*.bak.batdb"))) == 1
        exp = CatalogManager(db).get_experiment("EXP-1")
        assert exp["formulation_json"] == "" and exp["formulation_label"] == "" and exp["batch"] == "B21"
    finally:
        db.close()


def test_first_v14_build_rows_are_rewritten_on_open(tmp_path: Path) -> None:
    path = tmp_path / "v14a.batdb"
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B21", cell_id="T01")
    legacy = json.dumps({"cam_pct": 30.0, "additive_name": "CNF", "additive_pct": 10.0, "electrolyte_name": "LPSCl",
                         "electrolyte_pct": 60.0})  # fmt: skip
    cat.create_batch("B21", batch_id="B21")
    cat.con.execute("UPDATE batches SET formulation_json = ? WHERE batch_id = 'B21'", [legacy])
    cat.con.execute("UPDATE experiments SET formulation_json = ? WHERE experiment_id = 'EXP-1'", [legacy])
    db.close()
    db = ProjectDatabase.open(path)
    try:
        for table in ("batches", "experiments"):
            (text,) = CatalogManager(db).con.execute(f"SELECT formulation_json FROM {table}").fetchone()
            d = json.loads(text)
            assert "components" in d and "cam_pct" not in d and len(d["components"]) == 3
        assert not list(tmp_path.glob("v14a.v*.bak.batdb"))  # same schema version: no migration, no backup
    finally:
        db.close()


def test_batch_default_experiment_override_and_library_labels(cat: CatalogManager) -> None:
    cat.create_experiment(experiment_id="EXP-1", name="r01", batch="B21", cell_id="T01", active_mass_g=2.46e-3)
    cat.create_experiment(experiment_id="EXP-2", name="r02", batch="B21", cell_id="T02")
    cat.create_experiment(experiment_id="EXP-3", name="jj6", batch="B22", cell_id="ZQ6")
    cat.set_batch_formulation("B21", B21)
    e1 = cat.get_experiment("EXP-1")
    assert e1["formulation_label"] == B21_LABEL and e1["formulation_inherited"] is True and e1["formulation_confirmed"] is True
    assert e1["formulation_mass_check"]["derived_composite_g"] == pytest.approx(2.46e-3 / 0.3)
    cat.set_experiment_formulation("EXP-2", LFP)
    e2 = cat.get_experiment("EXP-2")
    assert e2["formulation_label"] == LFP.label() and e2["formulation_inherited"] is False
    assert cat.formulation_labels() == {"EXP-1": B21_LABEL, "EXP-2": LFP.label(), "EXP-3": ""}
    cat.set_experiment_formulation("EXP-2", fm.Formulation())  # back to the batch default
    assert cat.get_experiment("EXP-2")["formulation_label"] == B21_LABEL
    cat.update_experiment("EXP-1", composite_mass_g=8.6e-3)  # 4.9 % from 8.20 mg
    assert cat.get_experiment("EXP-1")["formulation_mass_check"]["mismatch"] > fm.MASS_MISMATCH_TOL


def test_templates_apply_amber_confirm_and_delete(cat: CatalogManager) -> None:
    cat.create_experiment(experiment_id="EXP-1", name="r01", batch="B21", cell_id="T01", active_mass_g=2.46e-3)
    cat.create_experiment(experiment_id="EXP-2", name="lfp", batch="L1", cell_id="C1")
    cat.save_formulation_template("V2S3 composite 30/10/60", B21)
    cat.save_formulation_template("LFP liquid 90/5/5", LFP)
    assert list(cat.formulation_templates()) == ["LFP liquid 90/5/5", "V2S3 composite 30/10/60"]
    with pytest.raises(ValueError):
        cat.save_formulation_template(" ", B21)
    f = cat.apply_formulation_template("V2S3 composite 30/10/60", batch="B21", confirmed=False, source="applied by Kabal")
    assert f.template == "V2S3 composite 30/10/60" and not f.confirmed
    e1 = cat.get_experiment("EXP-1")
    assert e1["formulation_label"] == B21_LABEL and e1["formulation_confirmed"] is False
    assert e1["formulation_template"] == "V2S3 composite 30/10/60"
    cat.confirm_experiment_formulation("EXP-1")  # inherited → confirms the batch default
    assert cat.get_experiment("EXP-1")["formulation_confirmed"] is True and cat.batch_formulation("B21").confirmed
    cat.apply_formulation_template("LFP liquid 90/5/5", experiment_id="EXP-2")  # applied by the user: confirmed
    assert cat.get_experiment("EXP-2")["formulation_confirmed"] is True
    cat.delete_formulation_template("V2S3 composite 30/10/60")
    assert list(cat.formulation_templates()) == ["LFP liquid 90/5/5"]
    assert cat.get_experiment("EXP-1")["formulation_label"] == B21_LABEL  # the batch keeps its components
    with pytest.raises(ValueError):
        cat.apply_formulation_template("nope", batch="B21")


def test_editor_section_rows_template_and_confirm(cat: CatalogManager) -> None:
    from kabal.ui.metadata_editor import MetadataEditor

    cat.create_experiment(experiment_id="EXP-1", name="r01", batch="B21", cell_id="T01", active_mass_g=2.46e-3)
    cat.save_formulation_template("V2S3 composite 30/10/60", B21)
    cat.apply_formulation_template("V2S3 composite 30/10/60", batch="B21", confirmed=False, source="applied by Kabal")
    ed = MetadataEditor(catalog=cat)
    col = ed._build_formulation_section(cat.get_experiment("EXP-1"), "EXP-1")
    rows_box = next(o for o in col.objects if "kabal-formulation-rows" in (o.css_classes or []))
    assert len(rows_box.objects) == 3
    hint = next(o for o in col.objects if "kabal-formulation-hint" in (o.css_classes or []))
    assert "not confirmed" in hint.object and "8.20 mg" in hint.object
    confirm = next(o for o in col.objects if "kabal-formulation-confirm" in (o.css_classes or []))
    assert confirm.visible
    confirm.clicks += 1
    assert cat.batch_formulation("B21").confirmed and not confirm.visible
    rows_box.objects[0].objects[2].value = 25.0  # editing a field makes a confirmed override for this experiment
    e = cat.get_experiment("EXP-1")
    assert e["formulation_inherited"] is False and e["formulation_confirmed"] is True
    assert any("add up to 95 %" in p for p in e["formulation_problems"])


def test_library_groups_and_filters_by_formulation(cat: CatalogManager) -> None:
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B21", cell_id="T01")
    cat.create_experiment(experiment_id="EXP-2", name="b", batch="B21", cell_id="T02")
    cat.create_experiment(experiment_id="EXP-3", name="c", batch="B22", cell_id="ZQ6")
    cat.set_batch_formulation("B21", B21)
    sb = CatalogSidebar(catalog=cat)
    sb.group_by_select.value = "Formulation"
    heads = [str(next(b for b in sec[0].select(pn.widgets.Button) if b.name).name) for sec in sb.tree_container]  # the header is [tick box, title]
    assert len(heads) == 2 and f"Formulation: {B21_LABEL}" in heads[0] and "(2)" in heads[0]
    assert NO_FORMULATION in heads[1] and "(1)" in heads[1]
    assert list(sb.formulation_select.options) == [B21_LABEL, NO_FORMULATION]
    sb.formulation_select.value = [NO_FORMULATION]
    sb.group_by_select.value = "None"
    assert len(list(sb.tree_container)) == 1
    sb.formulation_select.value = []
    assert len(list(sb.tree_container)) == 3


def test_reread_composition_only_leaves_the_c_rate_token(cat: CatalogManager) -> None:
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B21", cell_id="T01")
    now = "2026-11-05T00:00:00+00:00"
    name = "2026_9_16_Cyc_b21_1-1M_V2S3-Li2S_0p05C_T01_03_MB_C10.mpr"
    cat.con.execute("INSERT INTO datasets (dataset_id, name, source_filename, created_at, updated_at) VALUES ('D1', ?, ?, ?, ?)",
                    [name, name, now, now])  # fmt: skip
    cat.con.execute("INSERT INTO experiment_members (experiment_id, dataset_id, sequence_order) VALUES ('EXP-1', 'D1', 1)")
    assert cat.reread_experiment_name_tokens(["EXP-1"], composition_only=True) == 1
    e = cat.get_experiment("EXP-1")
    assert (e["composition"], e["composition_source"], e["composition_confirmed"], e["filename_c_rate"]) == (
        "1-1M V2S3-Li2S", "filename", False, None
    )


def _header(exp: dict, q_mAh: float) -> str:
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView()
    view._render_summary_card(exp, first_q=q_mAh / exp["active_mass_g"], first_q_unit="mAh/g", first_q_nom_mAh=q_mAh)
    return view._summary_card_pane[2].object


def test_header_utilization_above_100_is_a_note_and_shows_formulation_and_mismatch() -> None:
    from kabal.ui.experiment_view import UTIL_ABOVE_NOTE

    assert UTIL_ABOVE_NOTE == (
        "Above theoretical: possible extra capacity from electrolyte decomposition (SE + carbon), or check the mass basis"
    )
    exp = {
        "experiment_id": "EXP-0005", "name": "B21 · T01", "batch": "B21", "cell_id": "T01", "composition": "1-1M V2S3-Li2S",
        "active_mass_g": 2.46e-3, "active_mass_confirmed": True, "theoretical_capacity_mAh_g": 750.63,
        "theoretical_capacity_source": "user", "theoretical_capacity_confirmed": True, "start_date": "2026-09-16",
        "formulation_label": B21_LABEL, "formulation_inherited": True, "effective_formulation": B21.to_dict(),
        "formulation_confirmed": True, "formulation_problems": [],
        "formulation_mass_check": fm.check_masses(2.46e-3, None, B21).__dict__,
    }  # fmt: skip
    q = 2.191  # mAh, a first discharge above 1C = 1.8465 mAh
    html_text = _header(exp, q)
    assert f"{q / 2.46e-3 / 750.63 * 100:.1f}%" in html_text and "kabal-util-above-note" in html_text
    assert "electrolyte decomposition" in html_text and "kabal-badge-red" not in html_text
    assert f"{B21_LABEL} (batch)" in html_text and "composite 8.20 mg (from formulation)" in html_text
    assert "kabal-formulation-unconfirmed" not in html_text
    below = _header(exp, 1.5)
    assert "kabal-util-above-note" not in below
    exp_bad = {**exp, "composite_mass_g": 8.6e-3, "formulation_mass_check": fm.check_masses(2.46e-3, 8.6e-3, B21).__dict__}
    assert "kabal-mass-mismatch" in _header(exp_bad, 1.5)
    amber = _header({**exp, "formulation_confirmed": False, "formulation_template": "V2S3 composite 30/10/60",
                     "formulation_problems": ["the percentages add up to 95 %, not 100 %"]}, 1.5)  # fmt: skip
    assert "kabal-formulation-unconfirmed" in amber and "kabal-formulation-problem" in amber and "V2S3 composite 30/10/60" in amber
