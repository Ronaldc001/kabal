"""2026-12-01: an experiment with many cycles opens with at most 20 of them in the profile and dQ/dV (first, last, each current step's
first and last, evenly spaced), says "Showing 20 of N cycles", and draws every cycle with Show all. The same rule in the Experiment
card, Compare and a dashboard panel (the PlotSpec carries ``show_all_cycles``)."""

from __future__ import annotations

from datetime import datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from kabal.core import plotspec as ps
from kabal.core.cycle_check import DEFAULT_SHOWN_CYCLES, default_cycle_subset
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests.test_mixed_runs_1130 import _cycling, _store

N_CYCLES = 40
STARTED = datetime(2026, 7, 1, 10, 0, 0)  # noqa: DTZ001 - EC-Lab headers carry no time zone


def test_subset_keeps_ends_and_every_step() -> None:
    steps = [(1, 52), (53, 59), (60, 65), (66, 71), (72, 77), (78, 83)]  # the mixed experiment's six currents
    sub = default_cycle_subset(range(1, 84), steps)
    assert len(sub) == DEFAULT_SHOWN_CYCLES and sub == sorted(set(sub))
    for a, b in steps:
        assert a in sub and b in sub
    assert default_cycle_subset([3, 1, 2]) == [1, 2, 3]  # few cycles: all of them
    even = default_cycle_subset(range(1, 1001))
    assert len(even) == DEFAULT_SHOWN_CYCLES and even[0] == 1 and even[-1] == 1000
    gaps = [b - a for a, b in pairwise(even)]
    assert max(gaps) < 2.5 * (1000 / DEFAULT_SHOWN_CYCLES)  # spread over the whole run, not bunched at the start


def test_plotspec_field() -> None:
    assert ps.default_display("profile")["show_all_cycles"] is False
    assert ps.default_display("dqdv")["show_all_cycles"] is False


@pytest.fixture
def stored(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "many.batdb")
    try:
        cat = CatalogManager(db)
        exp_id, _ids = _store(cat, [_cycling("cellM_01_BCD.mpr", 1e-6, N_CYCLES, 0.0, 10.0, STARTED)])
        yield cat, exp_id
    finally:
        db.close()


def _cycles(fig: Any) -> set[int]:
    out = set()
    for t in fig.data:
        data = getattr(t, "customdata", None)
        if data is not None and len(data) and len(data[0]) >= 3 and str(data[0][1]).lstrip("-").isdigit():
            out.add(int(data[0][1]))
    return out


def test_prepare_cycling_data_default_subset_and_show_all(stored) -> None:
    from kabal.ui.cycling_render import CyclingInputs, plot_note_lines, prepare_cycling_data

    cat, exp_id = stored
    data = prepare_cycling_data(cat, [exp_id], CyclingInputs(direction="Both", parts=("profile",)))
    assert len({t.cycle for t in data.profile_traces}) == DEFAULT_SHOWN_CYCLES
    assert data.cycle_caps[exp_id] == (DEFAULT_SHOWN_CYCLES, N_CYCLES) and data.cycle_totals[exp_id] == N_CYCLES
    assert any(f"showing 20 of {N_CYCLES} cycles" in line for line in plot_note_lines(data, "profile"))
    every = prepare_cycling_data(cat, [exp_id], CyclingInputs(direction="Both", parts=("profile",), show_all_cycles=True))
    assert len({t.cycle for t in every.profile_traces}) == N_CYCLES and not every.cycle_caps
    # an explicit Pick of more than 20 cycles is drawn as picked
    picked = prepare_cycling_data(
        cat, [exp_id], CyclingInputs(direction="Both", parts=("profile",), cycle_filter=tuple(range(1, 31)), cycle_mode="pick")
    )
    assert len({t.cycle for t in picked.profile_traces}) == 30


def test_experiment_view_show_all_and_the_same_cycles_in_a_dashboard(stored) -> None:
    from kabal.ui import panel_render, spec_capture
    from kabal.ui.experiment_view import ExperimentView

    cat, exp_id = stored
    view = ExperimentView(catalog=cat)
    view.set_active_experiment(exp_id)
    shown = _cycles(view._profiles_pane.object)
    assert len(shown) == DEFAULT_SHOWN_CYCLES and 1 in shown and N_CYCLES in shown
    assert view._show_all_btn.visible and view._show_all_btn.name == "Show all"
    assert f"Showing 20 of {N_CYCLES} cycles" in view._cycles_shown_pane.object
    # a dashboard panel of this card draws the same cycles
    spec = spec_capture.experiment_spec(view, "profile", with_provenance=False)
    assert spec.display["show_all_cycles"] is False
    assert _cycles(panel_render.render_spec(spec, cat, is_dashboard=True).figure) == shown

    view._toggle_show_all_cycles()
    assert len(_cycles(view._profiles_pane.object)) == N_CYCLES
    assert view._show_all_btn.name == "Show 20" and f"Showing all {N_CYCLES} cycles" in view._cycles_shown_pane.object
    spec = spec_capture.experiment_spec(view, "profile", with_provenance=False)
    assert spec.display["show_all_cycles"] is True
    assert len(_cycles(panel_render.render_spec(spec, cat, is_dashboard=True).figure)) == N_CYCLES
    # another experiment opens with its default subset again
    view.set_active_experiment(None)
    view.set_active_experiment(exp_id)
    assert view.show_all_cycles is False


def test_compare_view_show_all(stored) -> None:
    from kabal.ui import spec_capture
    from kabal.ui.compare_view import CompareView

    cat, exp_id = stored
    cmp = CompareView(catalog=cat)
    cmp.set_selected_experiments([exp_id])
    cmp.direction_mode = "Both"
    cmp._one_plot_selector.value = spec_capture.ONE_PLOT_LABEL["profile"]
    cmp.refresh()
    assert len(_cycles(cmp._one_plot_pane.object)) == DEFAULT_SHOWN_CYCLES
    assert cmp._cycling.show_all_chk.visible
    cmp._cycling.show_all_chk.value = True  # the Cycles box of the side panel
    assert cmp.show_all_cycles is True
    cmp.refresh()
    assert len(_cycles(cmp._one_plot_pane.object)) == N_CYCLES


def test_file_currents_from_one_query_equal_the_frames(tmp_path: Path) -> None:
    """Edit → Files labels each file with its median |I| from one DuckDB query (no rows read into memory): the same value."""
    from kabal.core.analysis.rate import dominant_current_A

    db = ProjectDatabase.create_new(tmp_path / "cur.batdb")
    try:
        cat = CatalogManager(db)
        _exp, ids = _store(cat, [_cycling(f"cellC_{2 * k + 1:02d}_BCD.mpr", cur, 3, 1000.0 * k, 5.0, STARTED) for k, cur in enumerate((2e-6, 5e-6))])
        got = cat.dominant_currents(list(ids.values()))
        for ds in ids.values():
            assert got[ds] == pytest.approx(dominant_current_A(cat.get_timeseries(ds, apply_origin=False)), rel=1e-6)
        assert cat.dominant_currents([]) == {}
    finally:
        db.close()
