"""Tests for core requirements engine and field status determination."""

from __future__ import annotations

import pandas as pd

from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.requirements import (
    evaluate_dataset_for_plot,
    evaluate_plot_requirements,
    get_field_status,
)


def _make_dummy_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            TIME_COL: [0.0, 10.0, 20.0, 30.0],
            VOLTAGE_COL: [3.0, 3.5, 3.8, 4.0],
            CURRENT_COL: [0.05, 0.05, -0.05, -0.05],
            HALF_CYCLE_COL: [1, 1, 2, 2],
            CYCLE_COL: [1, 1, 1, 1],
            CAPACITY_COL: [0.0, 0.0005, 0.0, 0.0005],
        }
    )


def test_nominal_profile_requirements():
    df = _make_dummy_df()
    meta = DatasetMetadata(name="Test")
    res = evaluate_dataset_for_plot("nominal_profile", df, meta)
    assert res.status == "READY"

    # Missing voltage
    df_no_v = df.drop(columns=[VOLTAGE_COL])
    res_no_v = evaluate_dataset_for_plot("nominal_profile", df_no_v, meta)
    assert res_no_v.status == "BLOCKED"
    assert "no usable voltage/current data" in res_no_v.message


def test_specific_profile_requirements():
    df = _make_dummy_df()
    # Missing mass -> BLOCKED
    meta = DatasetMetadata(name="No Mass", active_mass_g=None)
    res = evaluate_dataset_for_plot("specific_profile", df, meta)
    assert res.status == "BLOCKED"
    assert res.action_type == "enter_mass"

    # Unconfirmed mass from file -> WARNING
    meta_unconfirmed = DatasetMetadata(
        name="Unconfirmed",
        active_mass_g=0.004928,
        mass_source="file",
        mass_confirmed=False,
    )
    res_unconf = evaluate_dataset_for_plot("specific_profile", df, meta_unconfirmed)
    assert res_unconf.status == "WARNING"
    assert "4.928 mg" in res_unconf.message
    assert res_unconf.action_type == "confirm_mass"

    # Confirmed mass -> READY
    meta_confirmed = DatasetMetadata(
        name="Confirmed",
        active_mass_g=0.004928,
        mass_source="user",
        mass_confirmed=True,
    )
    res_conf = evaluate_dataset_for_plot("specific_profile", df, meta_confirmed)
    assert res_conf.status == "READY"


def test_control_cell_requirements():
    df = _make_dummy_df()
    meta_ctrl = DatasetMetadata(name="Control", cell_role="control", active_mass_g=None)
    # Control cell without reference mass is BLOCKED for specific profile
    res_spec = evaluate_dataset_for_plot("specific_profile", df, meta_ctrl)
    assert res_spec.status == "BLOCKED"
    assert "Select reference mass" in res_spec.message

    # With reference mass chosen -> INFO banner
    res_spec_ref = evaluate_dataset_for_plot("specific_profile", df, meta_ctrl, reference_mass_g=0.005)
    assert res_spec_ref.status == "INFO"
    assert "Control cell — no active material" in res_spec_ref.message

    # Nominal profile for control cell -> INFO banner
    res_nom = evaluate_dataset_for_plot("nominal_profile", df, meta_ctrl)
    assert res_nom.status == "INFO"


def test_areal_profile_requirements():
    df = _make_dummy_df()
    meta_no_area = DatasetMetadata(name="No Area", area_cm2=None)
    res = evaluate_dataset_for_plot("areal_profile", df, meta_no_area)
    assert res.status == "BLOCKED"
    assert res.action_type == "enter_area"

    meta_area = DatasetMetadata(name="With Area", area_cm2=0.785)
    res_ok = evaluate_dataset_for_plot("areal_profile", df, meta_area)
    assert res_ok.status == "READY"


def test_field_status_refinement():
    # 1. Active mass: RED when missing
    meta_missing = DatasetMetadata(active_mass_g=None, mass_source="none")
    status, _ = get_field_status("active_mass_g", meta_missing)
    assert status == "RED"

    # Unconfirmed from file -> AMBER
    meta_amber = DatasetMetadata(active_mass_g=0.004928, mass_source="file", mass_confirmed=False)
    status, desc = get_field_status("active_mass_g", meta_amber)
    assert status == "AMBER"
    assert "4.928 mg" in desc

    # Confirmed -> NORMAL
    meta_normal = DatasetMetadata(active_mass_g=0.004928, mass_source="user", mass_confirmed=True)
    status, _ = get_field_status("active_mass_g", meta_normal)
    assert status == "NORMAL"

    # 2. Area:
    # Present in header (XCL08: 0.785 cm2) -> AMBER
    meta_ses08_area = DatasetMetadata(area_cm2=0.785, instrument="biologic")
    status, _ = get_field_status("area_cm2", meta_ses08_area)
    assert status == "AMBER"

    # Missing area: NORMAL (optional) when default plot, RED when areal_profile active
    meta_no_area = DatasetMetadata(area_cm2=None)
    status_default, desc = get_field_status("area_cm2", meta_no_area, active_plot_type="nominal_profile")
    assert status_default == "NORMAL"
    assert "Optional" in desc

    status_areal, _ = get_field_status("area_cm2", meta_no_area, active_plot_type="areal_profile")
    assert status_areal == "RED"

    # 3. Batch and Cell ID:
    meta_tags = {"batch": "B24", "batch_source": "filename", "batch_confirmed": False}
    status, _ = get_field_status("batch", meta_tags)
    assert status == "AMBER"

    meta_tags["batch_confirmed"] = True
    status, _ = get_field_status("batch", meta_tags)
    assert status == "NORMAL"


def test_multi_dataset_evaluation():
    df = _make_dummy_df()
    meta1 = DatasetMetadata(name="Ready Cell", active_mass_g=0.005, mass_confirmed=True)
    meta2 = DatasetMetadata(name="Blocked Cell", active_mass_g=None)

    res = evaluate_plot_requirements("specific_profile", [(df, meta1), (df, meta2)])
    assert res.status == "WARNING"
    assert len(res.excluded_datasets) == 1
    assert res.excluded_datasets[0][0] == "Blocked Cell"


def test_warning_label_uses_render_time_experiment_label():
    """Verify warnings use render-time experiment label (e.g. B23 · T02) instead of raw name/filename."""
    df = _make_dummy_df()
    meta = {
        "batch": "B23",
        "cell_id": "T02",
        "name": "V2S3/1-8m",
        "source_filename": "V2S3/1-8m_01.mpt",
        "active_mass_g": 0.002345,
        "active_mass_confirmed": False,
        "active_mass_source": "file",
    }
    res = evaluate_plot_requirements("specific_profile", [(df, meta)])
    assert res.status == "WARNING"
    assert "B23 · T02" in res.message
    assert "V2S3/1-8m" not in res.message
