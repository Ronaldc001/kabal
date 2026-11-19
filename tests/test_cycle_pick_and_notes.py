"""2026-11-19: cycle picking in every cycling plot, and notes under the plot, never in the legend.

* Pick... narrows Capacity & CE and Retention too ("2-16" shows only cycles 2–16); First / Last / One apply to profiles and dQ/dV only.
* The picked numbers are the DISPLAYED cycle numbers after "Treat cycle N as cycle 1" (each experiment its own numbering).
* "Steps matched by current" and the "Current: ..." notes are muted lines under the plot; no legend title carries a note.

Synthetic steps with known answers, then the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from kabal.core.analysis.rate import RateSelection, RateStep, capacity_pick, picked_cycles, selection_cycles
from kabal.ui import panel_render, spec_capture
from tests.test_current_note import project, real  # noqa: F401  (the real-cell fixture)


def _steps() -> list[RateStep]:
    def st(i: int, a: int, b: int, cur: float) -> RateStep:
        return RateStep(index=i, start_cycle=a, end_cycle=b, current_A=cur, charge_A=cur, discharge_A=cur)

    return [st(1, 1, 5, 2e-6), st(2, 6, 10, 5e-6), st(3, 11, 15, 1e-5)]


def test_pick_is_the_displayed_cycle_numbers_for_capacity_and_profiles() -> None:
    cycles = list(range(1, 21))
    assert picked_cycles("2-16", cycles) == list(range(2, 17))
    assert picked_cycles("", cycles) is None  # empty: no restriction
    assert picked_cycles("1, last", cycles) == [1, 20]
    # Capacity & CE / Retention: only Pick narrows them
    assert capacity_pick(RateSelection((), "pick", "2-16"), cycles) == set(range(2, 17))
    for mode in ("all", "first", "last", "one"):
        assert capacity_pick(RateSelection((), mode, "2-16"), cycles) is None
    # a rate series: profiles keep the picked numbers of the selected steps (no longer positions inside each step)
    assert selection_cycles(_steps(), RateSelection((), "pick", "4-7")) == [4, 5, 6, 7]


def test_pick_follows_each_experiments_own_numbering() -> None:
    from kabal.ui.cycling_render import apply_rate_selection

    # an experiment renumbered by "Treat cycle 3 as cycle 1" shows cycles 1..18: "last" is its own last cycle
    prof, cap, _steps_shown = apply_rate_selection([], RateSelection((), "pick", "2, last"), (2, 30), list(range(1, 19)))
    assert prof == [2, 18] and cap is None


# ------------------------------------------------------------------------------------------------------------------ real rate cell


def _xs(fig: Any) -> list[float]:
    out: list[float] = []
    for t in fig.data:
        x = getattr(t, "x", None)
        if x is None or getattr(t, "yaxis", None) not in (None, "y", "y2"):
            continue
        out += [float(v) for v in x if v is not None and np.isfinite(float(v))]
    return out


@real
def test_pick_2_16_narrows_capacity_and_retention_in_every_view_and_first_last_one_do_not(project) -> None:  # noqa: F811
    from kabal.ui.compare_view import CompareView
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    all_x = set(_xs(view._efficiency_pane.object))
    assert min(all_x) < 2 and max(all_x) > 16  # the cell has cycles outside 2–16
    view.cycle_mode, view.pick_cycle_spec = "Pick...", "2-16"
    view._rerender_active_plots()
    for pane in (view._efficiency_pane, view._retention_pane):
        xs = _xs(pane.object)
        assert xs and min(xs) >= 2 and max(xs) <= 16
    for kind in ("capacity_ce", "retention"):
        spec = spec_capture.experiment_spec(view, kind, with_provenance=False)
        dash = panel_render.render_spec(spec, catalog, is_dashboard=True).figure
        assert sorted(set(_xs(dash))) == sorted(set(_xs(getattr(view, "_efficiency_pane" if kind == "capacity_ce" else "_retention_pane").object)))
        cmp_view = CompareView(catalog=catalog)
        cmp_view.set_selected_experiments([rate_id])
        spec_capture.apply_compare(cmp_view, spec)
        cmp_view._one_plot_selector.value = spec_capture.ONE_PLOT_LABEL[kind]
        cmp_view.refresh()
        xs = _xs(cmp_view._one_plot_pane.object)
        assert xs and min(xs) >= 2 and max(xs) <= 16
    # First / Last / One leave the capacity plots alone
    for mode in ("First", "Last", "One"):
        view.cycle_mode = mode
        view._rerender_active_plots()
        assert set(_xs(view._efficiency_pane.object)) == all_x, mode


@real
def test_picked_numbers_are_the_displayed_ones_after_treat_cycle_n_as_cycle_1(project) -> None:  # noqa: F811
    from kabal.ui import figure_cache
    from kabal.ui.cycle_numbering import store_first_cycle
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    store_first_cycle(catalog, rate_id, 3, True)  # file cycle 3 is shown as cycle 1
    try:
        figure_cache.clear()
        view = ExperimentView(catalog=catalog)
        view.set_active_experiment(rate_id)
        view.cycle_mode, view.pick_cycle_spec = "Pick...", "2-4"
        view._rerender_active_plots()
        xs = sorted({int(x) for x in _xs(view._efficiency_pane.object)})
        assert xs == [2, 3, 4]  # the shown numbers (file cycles 4–6), not the file's 2–4
        hover = " ".join(str(t.hovertemplate) for t in view._efficiency_pane.object.data if t.hovertemplate)
        assert "File cycle = cycle + 2" in hover
    finally:
        store_first_cycle(catalog, rate_id, 1, False)


@real
def test_no_note_in_any_legend_and_steps_matched_is_a_line_under_the_plot(project) -> None:  # noqa: F811
    from kabal.ui.compare_view import CompareView
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, other_id = project
    if other_id is None:
        pytest.skip("second cell not available")
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    key = view._rate_steps[0]
    from kabal.core.analysis.rate import step_key

    for kind in ("profile", "dqdv", "capacity_ce", "retention"):
        cmp_view = CompareView(catalog=catalog)
        cmp_view.set_selected_experiments([rate_id, other_id])
        cmp_view.rate_selected_keys = [step_key(key, "current")]
        cmp_view.rate_match_by = "current"
        cmp_view._one_plot_selector.value = spec_capture.ONE_PLOT_LABEL[kind]
        cmp_view.refresh()
        fig = cmp_view._one_plot_pane.object
        title = fig.layout.legend.title.text if fig.layout.legend and fig.layout.legend.title else None
        assert not title, (kind, title)
        assert not any("matched" in str(t.name or "").lower() or str(t.name or "").startswith("Current") for t in fig.data)
        assert "Steps matched by current" in str(cmp_view._current_note_pane.object), kind
        spec = spec_capture.compare_spec(cmp_view, kind, with_provenance=False)
        res = panel_render.render_spec(spec, catalog, is_dashboard=True)
        assert res.figure is not None, res.message
        dash_title = res.figure.layout.legend.title.text if res.figure.layout.legend.title else None
        assert not dash_title and "Steps matched by current" in res.footnotes, (kind, res.footnotes)
    # the single-experiment views: no legend title either
    for pane in (view._profiles_pane, view._dqdv_pane, view._efficiency_pane, view._retention_pane):
        assert not (pane.object.layout.legend.title and pane.object.layout.legend.title.text)


@real
def test_side_panel_greys_first_last_one_on_capacity_plots_and_states_the_pick_rule(project) -> None:  # noqa: F811
    from kabal.ui.expanded_panel import GREY_PER_CYCLE_CSS, PICK_RULE
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    c = view._cycling
    for kind, grey in (("profile", False), ("dqdv", False), ("capacity_ce", True), ("retention", True), ("rate_summary", True)):
        c.set_kind(kind)
        assert (GREY_PER_CYCLE_CSS in c.cycle_mode_btn.stylesheets) is grey, kind
        assert c.per_cycle_note.visible is grey, kind
        assert "profiles and dQ/dV only" in c.per_cycle_note.object if grey else True
    view.cycle_mode = "Pick..."
    c.sync_cycle_visibility()
    assert c.pick_input.visible and c.pick_rule.visible and "Treat cycle N as cycle 1" in PICK_RULE
    view.cycle_mode = "All"
    c.sync_cycle_visibility()
    assert not c.pick_rule.visible
