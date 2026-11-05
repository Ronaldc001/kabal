"""One source of truth for the theoretical capacity (Phase 12, 2026-11-05): experiment typed value > composition dictionary; the EC-Lab
battery capacity (÷ mass) is never used, even when it was confirmed. The user's V2S3 checks: 1C = 750.63 mAh/g × CAM mass.

The B11 · RC02 case is reproduced synthetically from the values read in the user's projects: active mass 4 mg, EC-Lab battery capacity
3.247 mAh, stored theoretical capacity 3.247 / 0.004 = 811.75 mAh/g with source ``file`` (confirmed in one project).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.analysis.rate import format_capacity_table, parse_capacity_table, resolve_one_c
from kabal.core.filename_tokens import composition_key, parse_composite_mass_token
from kabal.core.linking import extract_filename_metadata
from kabal.core.requirements import effective_theoretical_capacity, get_field_status
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase

V2S3_MAH_G = 750.63  # the user's group spreadsheet, per gram of CAM (V2S3 + Li2S)
#: standard atomic weights (g/mol) for the check of the user's 1:1 molar example
M_V, M_S, M_LI = 50.9415, 32.06, 6.94
M_V2S3 = 2 * M_V + 3 * M_S
M_LI2S = 2 * M_LI + M_S


def test_the_users_v2s3_checks() -> None:
    caps = {composition_key("V2S3 only"): {"mAh_g": V2S3_MAH_G, "basis": "CAM", "source": "group spreadsheet"}}
    one = resolve_one_c({"composition": "V2S3 only", "active_mass_g": 2e-3}, caps)
    assert one.capacity_Ah * 1e3 == pytest.approx(1.501, abs=5e-4)  # 2 mg V2S3 -> 1.501 mAh
    assert (one.source, one.basis, one.detail) == ("composition", "CAM", "group spreadsheet")
    li2s_mg = 2.0 * M_LI2S / M_V2S3  # 1:1 molar with 2 mg V2S3
    assert li2s_mg == pytest.approx(0.464, abs=5e-4)
    caps[composition_key("1-1M V2S3-Li2S")] = {"mAh_g": V2S3_MAH_G}
    mix = resolve_one_c({"composition": "1-1M V2S3-Li2S", "active_mass_g": (2.0 + li2s_mg) * 1e-3}, caps)
    assert mix.capacity_Ah * 1e3 == pytest.approx(1.849, abs=5e-4)  # CAM = V2S3 + Li2S -> 1.849 mAh


def test_spellings_of_one_composition_share_the_entry() -> None:
    assert composition_key("V2S3-LI2S-1-3M") == composition_key("1-3M V2S3-Li2S")
    assert composition_key("V2S3-LI2S-1-8M") == composition_key("1-8M V2S3-Li2S")


def test_b11_file_value_is_never_used_even_confirmed() -> None:
    b11 = {
        "composition": "V2S3 only", "active_mass_g": 0.004, "theoretical_capacity_mAh_g": 811.7499947547913,
        "theoretical_capacity_source": "file", "theoretical_capacity_confirmed": True, "nominal_capacity_mAh": 3.246999979019165,
        "nominal_capacity_source": "file",
    }  # fmt: skip
    assert resolve_one_c(b11, {}).capacity_Ah is None  # no dictionary: no 1C, no utilization (never 811.75)
    one = resolve_one_c(b11, {composition_key("V2S3 only"): V2S3_MAH_G})
    assert one.theoretical_mAh_g == V2S3_MAH_G and one.capacity_Ah == pytest.approx(V2S3_MAH_G * 0.004e-3)
    typed = {**b11, "theoretical_capacity_mAh_g": 760.0, "theoretical_capacity_source": "user"}
    assert resolve_one_c(typed, {composition_key("V2S3 only"): V2S3_MAH_G}).theoretical_mAh_g == 760.0  # manual > dictionary
    assert effective_theoretical_capacity(b11) is None  # requirements without the catalog's effective value: file -> unused


def test_dictionary_table_format() -> None:
    entries, bad = parse_capacity_table(
        "V2S3 only = 750.63 | CAM | group spreadsheet\n1-1M V2S3-Li2S = 750,63 mAh/g | per gram of CAM | group spreadsheet\nLFP = 170\nx | y"
    )
    assert bad == ["x | y"]
    assert entries["V2S3 only"] == {"mAh_g": 750.63, "basis": "CAM", "source": "group spreadsheet"}
    assert entries["1-1M V2S3-Li2S"]["basis"] == "CAM" and entries["LFP"] == {"mAh_g": 170.0, "basis": "CAM", "source": ""}
    text = format_capacity_table({"k": {"display": "V2S3 only", "mAh_g": 750.63, "basis": "CAM", "source": "group spreadsheet"}})
    assert text == "V2S3 only = 750.63 | CAM | group spreadsheet"
    assert parse_capacity_table(text)[0]["V2S3 only"]["source"] == "group spreadsheet"


def test_composite_mass_from_the_file_name_never_becomes_active_mass() -> None:
    assert parse_composite_mass_token("x_5p00mg-Composite_XCL08") == (pytest.approx(5.76e-3), "5p00mg-Composite")
    meta = extract_filename_metadata("2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr")
    assert meta["composite_mass_g"] == pytest.approx(5.76e-3) and meta["active_mass_g"] is None
    assert parse_composite_mass_token("x_2p0mgLFP") is None


def test_catalog_puts_one_effective_value_on_every_experiment(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "p.batdb")
    try:
        cat = CatalogManager(db)
        eid = cat.create_experiment(
            name="B11 · RC02", batch="B11", cell_id="RC02", composition="V2S3 only", active_mass_g=0.004, active_mass_source="file",
            theoretical_capacity_mAh_g=811.7499947547913, theoretical_capacity_source="file", theoretical_capacity_confirmed=True,
            nominal_capacity_mAh=3.246999979019165, nominal_capacity_source="file",
        )  # fmt: skip
        eid = eid if isinstance(eid, str) else eid["experiment_id"]
        exp = cat.get_experiment(eid)
        assert exp["effective_theoretical_capacity_mAh_g"] is None and exp["effective_theoretical_capacity_source"] == "none"
        status, msg = get_field_status("theoretical_capacity_mAh_g", exp, None)
        assert status == "NORMAL" and "811.75" in msg and "not used" in msg  # shown as file information, never amber-to-confirm
        cat.set_composition_capacities({"V2S3 only": {"mAh_g": V2S3_MAH_G, "basis": "CAM", "source": "group spreadsheet"}})
        exp = cat.get_experiment(eid)
        assert exp["effective_theoretical_capacity_mAh_g"] == V2S3_MAH_G
        assert (exp["effective_theoretical_capacity_source"], exp["effective_theoretical_capacity_detail"]) == ("composition", "group spreadsheet")
        assert effective_theoretical_capacity(exp) == V2S3_MAH_G
        assert cat.one_c_basis(exp).capacity_Ah == pytest.approx(V2S3_MAH_G * 0.004e-3)
        assert "dictionary" in get_field_status("theoretical_capacity_mAh_g", exp, None)[1]
        stored = cat.composition_capacities()[composition_key("V2S3 only")]
        assert stored == {"display": "V2S3 only", "mAh_g": V2S3_MAH_G, "basis": "CAM", "source": "group spreadsheet"}
    finally:
        db.close()


def test_header_utilization_uses_the_dictionary_value() -> None:
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView()
    exp = {
        "experiment_id": "EXP-0001", "name": "B11 · RC02", "batch": "B11", "cell_id": "RC02", "composition": "V2S3 only",
        "active_mass_g": 0.004, "active_mass_confirmed": True, "theoretical_capacity_mAh_g": 811.7499947547913,
        "theoretical_capacity_source": "file", "theoretical_capacity_confirmed": True, "start_date": "2026-10-27",
    }  # fmt: skip
    # first discharge 2.676 mAh = 669 mAh/g: 82.4 % of 811.75 (the old value), 89.1 % of 750.63
    view._render_summary_card(exp, first_q=669.0, first_q_unit="mAh/g", first_q_nom_mAh=2.676)
    html_text = view._summary_card_pane[2].object
    assert "Utilization" not in html_text  # no catalog / no dictionary: no theoretical capacity, so no utilization (never 811.75)
    exp_dict = {**exp, "effective_theoretical_capacity_mAh_g": V2S3_MAH_G}
    from kabal.core.analysis import rate

    orig = rate.resolve_one_c
    try:
        rate_caps = {composition_key("V2S3 only"): V2S3_MAH_G}
        import kabal.ui.experiment_view as ev

        ev.resolve_one_c = lambda e, caps=None: orig(e, rate_caps)
        view._render_summary_card(exp_dict, first_q=669.0, first_q_unit="mAh/g", first_q_nom_mAh=2.676)
    finally:
        ev.resolve_one_c = orig
    html_text = view._summary_card_pane[2].object
    assert f"{2.676 / 0.004 / V2S3_MAH_G * 100:.1f}%" in html_text and "750.6 mAh/g" in html_text
