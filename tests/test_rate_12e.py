"""Phase 12e: the Rate capability card as a Dashboard plot (PlotSpec v3 kind ``rate_summary``), cycles excluded from the per-step
mean, the formation suggestion confirmed / rejected, and the two retention modes.

Synthetic data with known answers (every half-cycle is a constant current for a fixed time; capacities given per cycle), plus the user's
real BCD files when present (``tests/data/rate_bcd/``, git-ignored; those tests are skipped otherwise).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.core.analysis.rate import (
    RETENTION_MODES,
    ROLE_FORMATION,
    ROLE_RATE,
    RateSettings,
    apply_rate_settings,
    detect_rate_steps,
    excluded_summary_cycles,
    format_cycle_list,
    parse_cycle_list,
    rate_summary,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests.test_rate_12b import _protocol, _rows, _steps

# --------------------------------------------------------------------------------------------------------------- settings


def test_settings_json_round_trip_and_bad_values() -> None:
    s = RateSettings(formation="confirmed", excluded_cycles=(3, 7, 8), exclude_first_per_step=True)
    assert RateSettings.from_json(s.to_json()) == s
    assert RateSettings().to_json() == "" and RateSettings.from_json("") == RateSettings()
    assert RateSettings.from_json("{bad") == RateSettings()
    odd = RateSettings.from_json('{"formation": "maybe", "excluded_cycles": [5, "x", -1, true, 5], "exclude_first_per_step": 1}')
    assert odd == RateSettings(formation="suggested", excluded_cycles=(5,), exclude_first_per_step=False)


def test_cycle_lists_parse_and_format() -> None:
    assert parse_cycle_list("7, 13-14; 2") == (2, 7, 13, 14)
    assert parse_cycle_list("  ") == ()
    for bad in ("x", "9-7", "3-"):
        with pytest.raises(ValueError):
            parse_cycle_list(bad)
    assert format_cycle_list((2, 7, 13, 14, 15)) == "2, 7, 13-15"


# -------------------------------------------------------------------------------------------------------------- formation


def _formation_steps():
    """2 µA (1-2) then 2 µA again in a new technique? No: formation = step 1 whose current step 2 repeats. Built as 1 µA ×2 at a
    slightly different current (within ±5 %), then 2 µA, 5 µA: step 1 = formation suggestion."""
    from kabal.core.analysis.rate import ProgrammedSegment

    df = _protocol([(2e-6, 2, 10), (2e-6, 3, 10), (5e-6, 2, 10)])
    t_end_1 = float(df[df["cycle"] == 2]["time_s"].max()) + 5.0
    t_end_2 = float(df[df["cycle"] == 5]["time_s"].max()) + 5.0
    segs = [
        ProgrammedSegment(0.0, t_end_1, 2e-6, 1),
        ProgrammedSegment(t_end_1, t_end_2, 2e-6, 2),
        ProgrammedSegment(t_end_2, 1e9, 5e-6, 3),
    ]
    return detect_rate_steps(df, programmed=segs)


def test_formation_is_a_suggestion_until_confirmed_or_rejected() -> None:
    steps = _formation_steps()
    assert [s.role for s in steps] == [ROLE_FORMATION, ROLE_RATE, ROLE_RATE] and not steps[0].role_confirmed
    confirmed = apply_rate_settings(_formation_steps(), RateSettings(formation="confirmed"))
    assert confirmed[0].role == ROLE_FORMATION and confirmed[0].role_confirmed
    rejected = apply_rate_settings(_formation_steps(), RateSettings(formation="rejected"))
    assert rejected[0].role == ROLE_RATE and rejected[0].role_confirmed and "formation" not in rejected[0].label
    # a decision about a suggestion that is not made is ignored
    plain = apply_rate_settings(_steps(), RateSettings(formation="rejected"))
    assert plain[0].role == ROLE_RATE and not plain[0].role_confirmed


def test_rejected_formation_becomes_the_retention_reference() -> None:
    q = {1: 2.0, 2: 2.0, 3: 1.0, 4: 1.0, 5: 1.0, 6: 0.5, 7: 0.5}
    kept = rate_summary(_formation_steps(), _rows(_formation_steps(), q.__getitem__))
    assert kept[0].retention_pct is None and kept[2].retention_pct == pytest.approx(50.0)  # vs step 2 (first RATE step)
    steps = apply_rate_settings(_formation_steps(), RateSettings(formation="rejected"))
    out = rate_summary(steps, _rows(steps, q.__getitem__))
    assert out[0].retention_pct == pytest.approx(100.0) and out[2].retention_pct == pytest.approx(25.0)  # vs step 1 now


# ------------------------------------------------------------------------------------------------------- exclusions, retention


Q = {1: 1.0, 2: 1.2, 3: 1.1, 4: 0.6, 5: 0.4, 6: 0.1, 7: 0.1, 8: 1.0, 9: 0.9, 10: 2.0, 11: 1.8, 12: 1.6}


def test_excluded_cycles_leave_the_mean_and_sd() -> None:
    steps = _steps()  # 2 µA (1-3), 5 µA (4-5), 20 µA (6-7), 2 µA recovery (8-9), 1 µA post-rate (10-12)
    rows = _rows(steps, Q.__getitem__)
    out = rate_summary(steps, rows, exclude={2})
    assert out[0].values == [1.0, 1.1] and out[0].excluded == [2]
    assert out[0].mean == pytest.approx(1.05) and out[0].sd == pytest.approx(float(np.std([1.0, 1.1], ddof=1)))
    assert out[1].retention_pct == pytest.approx(0.5 / 1.05 * 100.0)  # the reference mean follows the exclusion
    first = excluded_summary_cycles(steps, RateSettings(exclude_first_per_step=True, excluded_cycles=(12,)))
    assert first == {1, 4, 6, 8, 10, 12}
    out2 = rate_summary(steps, rows, exclude=first)
    assert out2[0].values == [1.2, 1.1] and out2[1].values == [0.4] and out2[1].sd is None and out2[4].values == [1.8]


def test_retention_vs_first_step_and_within_each_step() -> None:
    steps = _steps()
    rows = _rows(steps, Q.__getitem__)
    assert RETENTION_MODES == ps.RATE_RETENTION_MODES
    vs_first = rate_summary(steps, rows, retention_mode="first_step")
    assert vs_first[0].retention_pct == pytest.approx(100.0) and vs_first[4].retention_pct is None
    within = rate_summary(steps, rows, retention_mode="step_first_cycle")
    assert within[0].retention_pct == pytest.approx(1.1 / 1.0 * 100.0)  # last / first cycle of step 1
    assert within[1].retention_pct == pytest.approx(0.4 / 0.6 * 100.0)
    assert within[4].retention_pct == pytest.approx(1.6 / 2.0 * 100.0)  # post-rate gets its own within-step value
    within_x = rate_summary(steps, rows, retention_mode="step_first_cycle", exclude={3})
    assert within_x[0].retention_pct == pytest.approx(1.2 / 1.0 * 100.0)  # the last INCLUDED cycle
    with pytest.raises(ValueError):
        rate_summary(steps, rows, retention_mode="nonsense")


# ------------------------------------------------------------------------------------------------------------- PlotSpec v3


def test_plotspec_v3_has_the_rate_summary_kind_and_v2_specs_still_parse() -> None:
    assert ps.SPEC_VERSION >= 3 and "rate_summary" in ps.KINDS and "rate_summary" not in ps.CYCLING_KINDS
    spec = ps.default_spec("rate_summary", ["EXP-1"])
    assert spec.analysis == {
        "retention_mode": "first_step", "cycle_origins": {}, "potential_window": {"low": None, "high": None, "scale": "reference"},
    } and spec.display == {"show_retention": True, "show_grid": False}
    back = ps.parse(ps.to_json(spec))
    assert back.ok and back.spec == spec
    old = ps.parse({"spec_version": 2, "kind": "capacity_ce", "experiments": [{"id": "A"}]})
    assert old.ok and old.spec.spec_version == ps.SPEC_VERSION and [i.code for i in old.issues if i.code == "migrated"] == ["migrated"] * (ps.SPEC_VERSION - 2)
    bad = ps.parse({"spec_version": 3, "kind": "rate_summary", "experiments": [{"id": "A"}], "analysis": {"retention_mode": "x"}})
    assert ps.bad_paths(bad) == ["analysis.retention_mode"]


def test_catalog_stores_rate_settings(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "r.batdb")
    try:
        cat = CatalogManager(db)
        cat.create_experiment(experiment_id="EXP-1", name="a", batch="B1", cell_id="C1")
        assert cat.rate_settings("EXP-1") == RateSettings()
        s = RateSettings(formation="rejected", excluded_cycles=(2, 3))
        cat.set_rate_settings("EXP-1", s)
        assert cat.rate_settings("EXP-1") == s
        assert cat.get_experiment("EXP-1")["rate_settings_json"] == s.to_json()
        cat.set_rate_settings("EXP-1", RateSettings())
        assert cat.get_experiment("EXP-1")["rate_settings_json"] == ""
    finally:
        db.close()


# ------------------------------------------------------------------------------------------------------- real BCD files

DATA = Path(__file__).parent / "data" / "rate_bcd"
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"
real = pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/")


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory):
    from kabal.storage.service import ImportService

    if not (DATA / f"{ROOT}.mps").is_file():
        pytest.skip("real rate files not in tests/data/rate_bcd/")
    db = ProjectDatabase.create_new(tmp_path_factory.mktemp("rate_12e") / "rate.batdb")
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files(sorted(p for p in DATA.iterdir() if p.is_file()), skip_format_duplicates=True)
        for exp_id in res.imported_experiment_ids:
            catalog.rebuild_experiment_merged_dataset(exp_id)
        catalog.set_composition_capacities({"LFP": 170.0})
        yield catalog, res.imported_experiment_ids[0]
    finally:
        db.close()


def _view(catalog, exp_id):
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)
    return view


@real
def test_star_on_the_rate_card_and_the_dashboard_panel_match(project) -> None:
    from kabal.ui import panel_render, spec_capture

    catalog, exp_id = project
    view = _view(catalog, exp_id)
    view.rate_retention_mode = "step_first_cycle"
    spec = spec_capture.experiment_spec(view, "rate_summary")
    assert spec.kind == "rate_summary" and spec.analysis["retention_mode"] == "step_first_cycle" and spec.direction == "discharge"
    back = ps.parse(ps.to_json(spec)).spec
    res = panel_render.render_spec(back, catalog, is_dashboard=True)
    assert res.figure is not None and res.message is None, res.message
    assert res.title.startswith("Rate capability · ") and "retention within each step" in res.subtitle
    card = view._rate_pane.object
    view._rerender_active_plots()
    card = view._rate_pane.object
    pts = lambda fig: sorted((round(float(x), 9), round(float(y), 9)) for t in fig.data if t.mode == "lines+markers" for x, y in zip(t.x, t.y) if x is not None)
    assert pts(res.figure) == pts(card)  # the panel draws the card's capacity points
    # the Edit round trip loads the retention mode back into a fresh view
    other = _view(catalog, exp_id)
    spec_capture.apply_experiment(other, back)
    assert other.rate_retention_mode == "step_first_cycle" and spec_capture.experiment_edit_problem(back) is None


@real
def test_excluding_cycles_on_the_card_changes_the_table_and_the_panel(project) -> None:
    from kabal.ui import panel_render, spec_capture

    catalog, exp_id = project
    view = _view(catalog, exp_id)
    steps = view._rate_steps
    first = steps[0]
    view._rate_exclude_input.value = f"{first.start_cycle}"
    try:
        assert catalog.rate_settings(exp_id).excluded_cycles == (first.start_cycle,)
        assert f"excluded {first.start_cycle}" in view._rate_table.object
        res = panel_render.render_spec(spec_capture.experiment_spec(view, "rate_summary"), catalog)
        assert any(f"cycle {first.start_cycle} excluded" in n for n in res.notes)
        view._rate_exclude_input.value = "abc"  # a typo is shown and nothing is saved
        assert "not a cycle number" in view._rate_exclude_msg.object
        assert catalog.rate_settings(exp_id).excluded_cycles == (first.start_cycle,)
    finally:
        catalog.set_rate_settings(exp_id, RateSettings())


@real
def test_no_formation_suggestion_on_the_real_series(project) -> None:
    catalog, exp_id = project
    view = _view(catalog, exp_id)
    assert view._rate_steps[0].role == ROLE_RATE
    assert not view._rate_formation_row.visible


def test_panel_meta_stamps_saved_before_v15_still_match(tmp_path: Path) -> None:
    """Removing the Active fraction (v15) and adding the rate settings must not flag every existing dashboard panel."""
    from kabal.ui import panel_render

    db = ProjectDatabase.create_new(tmp_path / "s.batdb")
    try:
        cat = CatalogManager(db)
        cat.create_experiment(experiment_id="EXP-1", name="a", batch="B1", cell_id="C1", active_mass_g=2e-3)
        exp = dict(cat.get_experiment("EXP-1"), active_fraction=1.0)
        old_fields = (
            "active_mass_g", "composite_mass_g", "active_fraction", "characteristic_mass_g", "area_cm2",
            "theoretical_capacity_mAh_g", "nominal_capacity_mAh", "cell_role", "first_half_cycle", "reference_electrode",
        )  # fmt: skip  (META_STAMP_FIELDS before v15)
        before = ps.stamp([f"{k}={exp.get(k)!r}" for k in old_fields])
        assert panel_render.experiment_stamps(cat, ["EXP-1"])["EXP-1"][1] == before
        cat.set_rate_settings("EXP-1", RateSettings(excluded_cycles=(2,)))
        assert panel_render.experiment_stamps(cat, ["EXP-1"])["EXP-1"][1] != before  # a rate decision is a metadata change
    finally:
        db.close()
