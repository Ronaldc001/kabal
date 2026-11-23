"""Phase 10 step 10.5: capturing a PlotSpec from the Experiment / Compare views and loading it back."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache, panel_render, spec_capture
from kabal.ui.compare_view import CompareView
from kabal.ui.experiment_view import ExperimentView
from tests.evolution_fixtures import create_evolution_experiment

IDS = ["EXP-A", "EXP-B"]


@pytest.fixture()
def catalog(tmp_path: Path):
    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "capture.batdb")
    cat = CatalogManager(db)
    create_evolution_experiment(cat, "EXP-A", "Cell A")
    create_evolution_experiment(cat, "EXP-B", "Cell B", drift=0.05)
    yield cat
    db.close()
    figure_cache.clear()


def _experiment_view(catalog: CatalogManager) -> ExperimentView:
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-A")
    return view


def _compare_view(catalog: CatalogManager) -> CompareView:
    view = CompareView(catalog=catalog)
    view.set_selected_experiments(list(IDS))
    return view


def _traces(fig: Any) -> list[tuple[np.ndarray, np.ndarray]]:
    """The plotted data of a figure (traces with real data), independent of layout and legend entries."""
    return [
        (np.asarray(t.x, dtype=float), np.asarray(t.y, dtype=float))
        for t in fig.data
        if t.x is not None and len(t.x) and t.x[0] is not None
    ]


def _same_data(a: Any, b: Any) -> bool:
    ta, tb = _traces(a), _traces(b)
    return len(ta) == len(tb) > 0 and all(
        np.allclose(x1, x2, equal_nan=True) and np.allclose(y1, y2, equal_nan=True)
        for (x1, y1), (x2, y2) in zip(ta, tb, strict=True)
    )


# -------------------------------------------------------------------------------------------------------- Experiment view


def _set_experiment_state(view: ExperimentView) -> None:
    view.capacity_mode = "specific"
    view.cycle_mode = "Pick..."
    view.pick_cycle_spec = "1, 3-4"
    view.direction_mode = "Both"
    view.show_grid = True
    view.show_dqdv_peaks = True
    view.dqdv_peak_prominence = 0.08
    view.dqdv_max_peaks = 2


@pytest.mark.parametrize("kind", ps.CYCLING_KINDS)
def test_experiment_spec_reads_the_view_state(catalog, kind: str) -> None:
    view = _experiment_view(catalog)
    _set_experiment_state(view)
    spec = spec_capture.experiment_spec(view, kind)
    assert spec.kind == kind and spec.experiment_ids == ["EXP-A"] and spec.experiments[0].name == "Cell A"
    assert (
        (spec.cycles.mode, spec.cycles.pick) == ("pick", "1, 3-4")
        and spec.direction == "both"
        and spec.capacity_mode == "specific"
    )
    assert spec.display["show_grid"] is True
    if kind == "dqdv":
        assert (
            spec.display["show_peaks"] is True
            and spec.analysis["peak_prominence"] == 0.08
            and spec.analysis["max_peaks"] == 2
        )
        assert spec.analysis["delta_v_mV"] == view.delta_v_mv == 1.0  # the project's step (default 1 mV), written out
    if kind in ("profile", "dqdv"):
        assert spec.display["color_by"] == "cycle"
    assert spec.provenance["experiments"]["EXP-A"]["data_stamp"] and spec.provenance["engine"] == "native"
    assert ps.parse(ps.to_json(spec)).ok
    assert spec_capture.experiment_edit_problem(spec) is None


@pytest.mark.parametrize("kind", ps.CYCLING_KINDS)
def test_panel_draws_the_same_data_as_the_experiment_card(catalog, kind: str) -> None:
    view = _experiment_view(catalog)
    view.capacity_mode = "specific"
    view.cycle_mode = "Pick..."
    view.pick_cycle_spec = "1-3"
    view.direction_mode = "Discharge"
    view.refresh()
    card = {
        "profile": view._profiles_pane,
        "dqdv": view._dqdv_pane,
        "capacity_ce": view._efficiency_pane,
        "retention": view._retention_pane,
    }[kind].object
    assert card is not None
    panel = panel_render.render_spec(spec_capture.experiment_spec(view, kind), catalog).figure
    assert panel is not None and _same_data(panel, card), (
        f"{kind}: the panel plots other data than the card it was added from"
    )


def test_experiment_apply_is_the_inverse_of_capture_and_renders_nothing(
    catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _experiment_view(catalog)
    _set_experiment_state(source)
    specs = {k: spec_capture.experiment_spec(source, k) for k in ps.CYCLING_KINDS}

    target = _experiment_view(catalog)
    calls: list[str] = []
    monkeypatch.setattr(target, "refresh", lambda: calls.append("refresh"))
    monkeypatch.setattr(target, "_rerender_active_plots", lambda *a, **k: calls.append("rerender"))
    monkeypatch.setattr("kabal.ui.experiment_view.run_busy", lambda *a, **k: calls.append("run_busy"))
    spec_capture.apply_experiment(target, specs["dqdv"])
    assert calls == []  # silent: the caller renders once
    for kind, spec in specs.items():
        spec_capture.apply_experiment(target, spec)
        again = spec_capture.experiment_spec(target, kind)
        assert ps.recipe_key(again) == ps.recipe_key(spec), kind
    # the controls show the loaded values (the expanded panel's mirrors too)
    assert (
        target._cycle_mode_btn.value == "Pick..."
        and target._pick_input.value == "1, 3-4"
        and target._pick_input.visible
    )
    assert target._unit_mode_btn.value == "mAh/g" and target._direction_mode_btn.value == "Both"
    assert target._exp_grid_checkbox.value is True and target._exp_show_peaks_toggle.value is True
    assert (
        target._exp_prom_slider.value == 0.08
        and target._exp_max_peaks_slider.value == 2
        and target._exp_prom_slider.visible
    )


def test_experiment_apply_one_cycle_shows_the_stepper(catalog) -> None:
    view = _experiment_view(catalog)
    spec = ps.PlotSpec(
        **{**spec_capture.experiment_spec(view, "profile").__dict__, "cycles": ps.CycleSelection("one", 2, "")}
    )
    spec_capture.apply_experiment(view, spec)
    assert (
        view.cycle_mode == "One"
        and view.current_single_cycle == 2
        and view._stepper_box.visible
        and not view._pick_input.visible
    )


def test_what_the_experiment_view_cannot_express_is_reported(catalog) -> None:
    base = spec_capture.experiment_spec(_experiment_view(catalog), "dqdv")
    assert spec_capture.experiment_edit_problem(base) is None

    def problem(**changes: Any) -> str | None:
        analysis = {**base.analysis, **changes.pop("analysis", {})}
        display = {**base.display, **changes.pop("display", {})}
        return spec_capture.experiment_edit_problem(
            ps.PlotSpec(**{**base.__dict__, "analysis": analysis, "display": display, **changes})
        )

    assert (
        problem(analysis={"delta_v_mV": 2.0, "smoothing_window_mV": 20.0, "savgol_order": 2}) is None
    )  # the step is the project's setting: no special case
    assert "colours by experiment" in (problem(display={"color_by": "experiment"}) or "")
    assert "several experiments" in (
        problem(experiments=(ps.ExperimentRef("EXP-A"), ps.ExperimentRef("EXP-B")), display={"color_by": "experiment"})
        or ""
    )
    # the CE and retention options are shared with Compare now: the Experiment expand can show them, so they are no reason to switch view
    cap = spec_capture.experiment_spec(_experiment_view(catalog), "capacity_ce")
    assert (
        spec_capture.experiment_edit_problem(
            ps.PlotSpec(**{**cap.__dict__, "display": {**cap.display, "show_ce": False}})
        )
        is None
    )
    ret = spec_capture.experiment_spec(_experiment_view(catalog), "retention")
    assert (
        spec_capture.experiment_edit_problem(
            ps.PlotSpec(**{**ret.__dict__, "analysis": {**ret.analysis, "reference_cycle": 3}})
        )
        is None
    )


def test_capture_errors_are_messages_not_crashes(catalog) -> None:
    empty = ExperimentView(catalog=catalog)
    with pytest.raises(spec_capture.SpecCaptureError, match="Open an experiment"):
        spec_capture.experiment_spec(empty, "profile")
    with pytest.raises(spec_capture.SpecCaptureError, match="cannot be added"):
        spec_capture.experiment_spec(_experiment_view(catalog), "nyquist")
    compare = CompareView(catalog=catalog)
    with pytest.raises(spec_capture.SpecCaptureError, match="Select at least one experiment"):
        spec_capture.compare_spec(compare, "profile")
    view = _compare_view(catalog)
    view.ce_range_min, view.ce_range_max = 100.0, 90.0
    with pytest.raises(spec_capture.SpecCaptureError, match="ce_range"):
        spec_capture.compare_spec(view, "capacity_ce")


# ---------------------------------------------------------------------------------------------------------- Compare view


def _set_compare_state(view: CompareView) -> None:
    view.capacity_mode = "areal"
    view.cycle_mode = "Pick..."
    view.pick_cycle_spec = "1, 2"
    view.direction_mode = "Both"
    view.delta_v_mv, view.smoothing_window_mv, view.savgol_order = 4.0, 20.0, 2
    view.peak_prominence, view.dqdv_max_peaks, view.show_dqdv_peaks = 0.1, 2, True
    view.show_ce, view.ce_autoscale, view.ce_range_min, view.ce_range_max = False, True, 70.0, 99.0
    view.show_incomplete_cycles, view.retention_ref_cycle, view.retention_basis, view.show_grid = (
        True,
        2,
        "charge",
        True,
    )


@pytest.mark.parametrize("kind", ps.CYCLING_KINDS)
def test_compare_spec_reads_the_view_state_and_panel_matches_the_plot(catalog, kind: str) -> None:
    view = _compare_view(catalog)
    _set_compare_state(view)
    spec = spec_capture.compare_spec(view, kind)
    assert (
        spec.experiment_ids == IDS and spec.cycles == ps.CycleSelection("pick", 1, "1, 2") and spec.direction == "both"
    )
    assert spec.capacity_mode == "areal" and spec.display["show_grid"] is True
    if kind == "dqdv":
        assert spec.analysis == {
            "rate": {"steps": [], "match_by": "c_rate", "cycles_per_step": "all", "pick": "", "current_format": "auto"},
            "delta_v_mV": 4.0,
            "smoothing_window_mV": 20.0,
            "savgol_order": 2,
            "peak_prominence": 0.1,
            "max_peaks": 2,
            "cycle_origins": {},
            "potential_window": {"low": None, "high": None, "scale": "reference"},
            "branches": {"mode": "same", "charge": "", "discharge": ""},  # round 1123b: the view's default ("Same for both")
        }
    if kind == "capacity_ce":
        assert (spec.display["show_ce"], spec.display["ce_autoscale"], spec.display["ce_range"]) == (
            False,
            True,
            [70.0, 99.0],
        )
    if kind == "retention":
        assert spec.analysis == {"rate": {"steps": [], "match_by": "c_rate", "cycles_per_step": "all", "pick": "", "current_format": "auto"}, "reference_cycle": 2, "retention_basis": "charge", "reference_cycles": {}, "skip_partial_first": True, "cycle_origins": {}, "potential_window": {"low": None, "high": None, "scale": "reference"}}
    if kind in ("profile", "dqdv"):
        assert spec.display["color_by"] == "experiment"
    # the plot the Compare view shows (its One plot) and the panel built from the spec plot the same data
    view._one_plot_selector.value = spec_capture.ONE_PLOT_LABEL[kind]
    view.refresh()
    shown = view._one_plot_pane.object
    panel = panel_render.render_spec(spec, catalog, is_dashboard=False).figure
    assert panel is not None and shown is not None and panel.to_json() == shown.to_json()


def test_compare_apply_is_the_inverse_of_capture_and_renders_nothing(catalog, monkeypatch: pytest.MonkeyPatch) -> None:
    source = _compare_view(catalog)
    _set_compare_state(source)
    specs = {k: spec_capture.compare_spec(source, k) for k in ps.CYCLING_KINDS}

    target = _compare_view(catalog)
    calls: list[str] = []
    monkeypatch.setattr(target, "refresh", lambda: calls.append("refresh"))
    monkeypatch.setattr("kabal.ui.compare_view.run_busy", lambda *a, **k: calls.append("run_busy"))
    for kind, spec in specs.items():
        assert spec_capture.apply_compare(target, spec) == []
        assert ps.recipe_key(spec_capture.compare_spec(target, kind)) == ps.recipe_key(spec), kind
    assert calls == []
    assert target._cycle_mode_btn.value == "Pick..." == target._one_cycle_mode_btn.value
    assert target._pick_input.value == "1, 2" == target._one_pick_input.value and target._pick_input.visible
    assert (
        target._direction_mode_btn.value
        == "Both"
        == target._one_direction_mode_btn.value
        == target._one_cap_direction_btn.value
    )
    assert target._unit_mode_btn.value == "mAh/cm²" == target._one_unit_mode_btn.value
    assert (
        target._adv_delta_v_input.value == 4.0
        and target._adv_ce_min_input.value == 70.0
        and target._adv_ret_basis_select.value == "charge"
    )
    assert target._adv_show_peaks_check.value is True and target._adv_show_grid_check.value is True


def test_compare_apply_notes_a_by_cycle_spec(catalog) -> None:
    spec = spec_capture.experiment_spec(_experiment_view(catalog), "profile")
    notes = spec_capture.apply_compare(_compare_view(catalog), spec)
    assert notes and "coloured by cycle" in notes[0]


def test_one_plot_labels_cover_every_cycling_kind() -> None:
    assert set(spec_capture.ONE_PLOT_LABEL) == set(ps.CYCLING_KINDS)
    assert {v: k for k, v in spec_capture.ONE_PLOT_LABEL.items()} == spec_capture.KIND_OF_ONE_PLOT
