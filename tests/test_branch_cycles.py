"""Round 1123b: separate cycle selection for the charge and discharge branches of the dQ/dV (and V–Q) plots.

``core.analysis.branch_cycles`` reads the two picks (displayed cycle numbers, ranges), keeps the picked branch of each cycle and names a
picked cycle without that branch; ``ui.branch_look`` gives each drawn branch its own legend entry ("Cycle 1 · discharge") and key (Style
panel, "✎ Edit legend"); the PlotSpec stores the choice (``analysis.branches``) and a spec saved before reads as "Same for both".

Synthetic cells with known answers: cycles 1-3, discharge first; cycle 3 has no charge (an incomplete last cycle).
"""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import numpy as np
import pandas as pd
import pytest

from kabal.core import plotspec as ps
from kabal.core.analysis import branch_cycles as bc
from kabal.core.analysis.branch_cycles import BranchSelection
from kabal.core.analysis.cycle_origin import renumber
from kabal.core.analysis.dqdv import prepare_dqdv_series
from kabal.core.analysis.profiles import prepare_profile_series
from kabal.core.model import CAPACITY_COL, CURRENT_COL, CYCLE_COL, HALF_CYCLE_COL, STEP_TYPE_COL, TIME_COL, VOLTAGE_COL

N = 200  # points per half-cycle


def _half(direction: str, cycle: int, half: int, t0: float) -> pd.DataFrame:
    """One constant-current half-cycle with a plateau at 1.5 V (a dQ/dV peak there)."""
    x = np.linspace(0.0, 1.0, N)
    v = 1.5 + 0.45 * np.tanh(6.0 * (x - 0.5)) / np.tanh(3.0)
    sign = 1.0 if direction == "charge" else -1.0
    return pd.DataFrame(
        {
            TIME_COL: t0 + 3600.0 * x,
            VOLTAGE_COL: v if direction == "charge" else v[::-1],
            CURRENT_COL: np.full(N, sign * 1e-3),
            CAPACITY_COL: 1e-3 * x,
            STEP_TYPE_COL: [f"cc_{direction}"] * N,
            CYCLE_COL: [cycle] * N,
            HALF_CYCLE_COL: [half] * N,
        }
    )


def _cell(cycles: int = 3, incomplete_last: bool = True) -> pd.DataFrame:
    parts: list[pd.DataFrame] = []
    half = 0
    for c in range(1, cycles + 1):
        for direction in ("discharge", "charge"):
            if incomplete_last and c == cycles and direction == "charge":
                continue
            half += 1
            parts.append(_half(direction, c, half, 3600.0 * half))
    return pd.concat(parts, ignore_index=True)


def _own(df: pd.DataFrame) -> list[int]:
    return sorted({int(c) for c in df[CYCLE_COL] if c > 0})


# ------------------------------------------------------------------------------------------------------------- picks


def test_separate_picks_give_each_branch_its_own_cycles() -> None:
    by = bc.branch_cycles(BranchSelection("separate", "2", "1"), [1, 2, 3])
    assert by == {"charge": [2], "discharge": [1]}
    assert bc.union(by) == [1, 2]


@pytest.mark.parametrize(
    ("charge", "discharge", "expected"),
    [
        ("1-3", "1, 3", {"charge": [1, 2, 3], "discharge": [1, 3]}),
        ("2:3", "first, last", {"charge": [2, 3], "discharge": [1, 3]}),
        ("1, 2-3", "", {"charge": [1, 2, 3], "discharge": []}),  # an empty pick draws no branch of that direction (never "all")
        ("7, 1", "x, 2", {"charge": [1], "discharge": [2]}),  # numbers the experiment does not have and words are left out
    ],
)
def test_picks_accept_lists_and_ranges_like_the_pick_field(charge: str, discharge: str, expected: dict[str, list[int]]) -> None:
    assert bc.branch_cycles(BranchSelection("separate", charge, discharge), [1, 2, 3]) == expected


def test_the_chosen_rate_steps_narrow_both_picks() -> None:
    by = bc.branch_cycles(BranchSelection("separate", "1-3", "1-3"), [1, 2, 3], within=[2, 3])
    assert by == {"charge": [2, 3], "discharge": [2, 3]}


def test_only_the_picked_branch_of_each_cycle_is_kept() -> None:
    traces = [SimpleNamespace(cycle=c, direction=d) for c in (1, 2, 3) for d in ("discharge", "charge")]
    kept = bc.select_traces(traces, {"charge": [2], "discharge": [1, 3]})
    assert [(t.cycle, t.direction) for t in kept] == [(1, "discharge"), (2, "charge"), (3, "discharge")]


def test_dqdv_and_profile_traces_keep_discharge_1_and_charge_2() -> None:
    df = _cell()
    by = bc.branch_cycles(BranchSelection("separate", "2", "1"), _own(df))
    meta = {"experiment_id": "EXP-1", "name": "Cell"}
    dq = prepare_dqdv_series(df, meta, cycle_filter=bc.union(by), step_types=("charge", "discharge"), delta_V_V=0.005)
    prof = prepare_profile_series(df, meta, cycle_filter=bc.union(by), step_types=("charge", "discharge"))
    assert len(dq) == 4 and len(prof) == 4  # both branches of cycles 1 and 2 are prepared …
    for traces in (dq, prof):
        assert sorted((t.cycle, t.direction) for t in bc.select_traces(traces, by)) == [(1, "discharge"), (2, "charge")]  # … one is kept


def test_smoothing_and_the_potential_window_apply_per_branch_as_before() -> None:
    """A kept branch is the very trace "Same for both" draws: the selection only filters, it never recomputes."""
    df = _cell()
    meta = {"experiment_id": "EXP-1", "name": "Cell"}
    kw: dict[str, Any] = {"delta_V_V": 0.005, "smoothing_window_mV": 40.0, "potential_window": (1.2, 1.9)}
    same = prepare_dqdv_series(df, meta, cycle_filter=[1], step_types=("discharge",), **kw)
    by = bc.branch_cycles(BranchSelection("separate", "2", "1"), _own(df))
    sep = [t for t in bc.select_traces(prepare_dqdv_series(df, meta, cycle_filter=bc.union(by), step_types=("charge", "discharge"), **kw), by) if t.direction == "discharge"]
    assert len(same) == len(sep) == 1
    np.testing.assert_array_equal(same[0].voltage_V, sep[0].voltage_V)
    np.testing.assert_array_equal(same[0].dq_dv, sep[0].dq_dv)
    assert sep[0].voltage_V.min() >= 1.2 - 1e-9 and sep[0].voltage_V.max() <= 1.9 + 1e-9


# ----------------------------------------------------------------------------------------------------- missing branch


def test_a_picked_cycle_without_that_branch_is_skipped_with_a_note() -> None:
    df = _cell()  # cycle 3 has a discharge, no charge
    assert bc.branch_presence(df) == {"charge": {1, 2}, "discharge": {1, 2, 3}}
    by = bc.branch_cycles(BranchSelection("separate", "1, 3", "3"), _own(df))
    assert bc.missing_branch_notes(by, bc.branch_presence(df)) == ["Cycle 3 has no charge branch"]
    assert bc.missing_branch_notes(by, bc.branch_presence(df), "B21 · ZQ6") == ["B21 · ZQ6: Cycle 3 has no charge branch"]
    meta = {"experiment_id": "EXP-1", "name": "Cell"}
    traces = prepare_dqdv_series(df, meta, cycle_filter=bc.union(by), step_types=("charge", "discharge"), delta_V_V=0.005)
    assert sorted((t.cycle, t.direction) for t in bc.select_traces(traces, by)) == [(1, "charge"), (3, "discharge")]


def test_cycle_numbers_are_the_displayed_ones_after_treat_cycle_n_as_cycle_1() -> None:
    """"Treat cycle 2 as cycle 1": the file's cycle 2 is cycle 1 on the plot, and the picks read the plot's numbers."""
    df = renumber(_cell(), 2)
    assert _own(df) == [1, 2]
    by = bc.branch_cycles(BranchSelection("separate", "2", "1"), _own(df))
    assert by == {"charge": [2], "discharge": [1]}
    meta = {"experiment_id": "EXP-1", "name": "Cell"}
    kept = bc.select_traces(prepare_dqdv_series(df, meta, cycle_filter=bc.union(by), step_types=("charge", "discharge"), delta_V_V=0.005), by)
    assert [(t.cycle, t.direction) for t in kept] == [(1, "discharge")]  # displayed cycle 2 (the file's 3) has no charge
    first = df[(df[CYCLE_COL] == 1) & (df[STEP_TYPE_COL] == "cc_discharge")]
    assert set(first["cycle_original"]) == {2}  # … and displayed cycle 1 is the file's cycle 2
    assert bc.missing_branch_notes(by, bc.branch_presence(df)) == ["Cycle 2 has no charge branch"]


# ------------------------------------------------------------------------------------------------------------- PlotSpec


def test_branch_selection_round_trips_through_the_plotspec() -> None:
    for kind in ("dqdv", "profile"):
        spec = ps.default_spec(kind, [ps.ExperimentRef("EXP-1", "Cell")])
        spec = replace(spec, analysis={**spec.analysis, "branches": bc.to_dict(BranchSelection("separate", "2", "1, 3-5"))})
        back = ps.parse(ps.to_json(spec))
        assert back.ok and [i for i in back.issues if i.level != "info"] == []
        assert back.spec == spec
        assert ps.branches_of(back.spec) == BranchSelection("separate", "2", "1, 3-5")


def test_an_old_spec_opens_as_same_for_both() -> None:
    for kind in ("dqdv", "profile"):
        raw = json.loads(ps.to_json(ps.default_spec(kind, [ps.ExperimentRef("EXP-1", "Cell")])))
        raw["analysis"].pop("branches")  # saved before round 1123b
        got = ps.parse(raw)
        assert got.ok and [i for i in got.issues if i.level != "info"] == []
        assert got.spec.analysis["branches"] == {"mode": "same", "charge": "", "discharge": ""}
        assert ps.branches_of(got.spec) == BranchSelection() and not ps.branches_of(got.spec).separate
    assert ps.branches_of(ps.default_spec("capacity_ce", ["EXP-1"])) == BranchSelection()  # no branches on a capacity plot


def test_a_bad_branch_mode_is_reported_and_reset_to_same_for_both() -> None:
    raw = json.loads(ps.to_json(ps.default_spec("dqdv", ["EXP-1"])))
    raw["analysis"]["branches"] = {"mode": "both", "charge": "1", "discharge": "2"}
    got = ps.parse(raw)
    assert any(i.level == "error" and i.path == "analysis.branches.mode" for i in got.issues)
    assert ps.branches_of(got.spec).mode == "same"


def test_selection_of_tolerates_missing_and_unknown_values() -> None:
    assert bc.selection_of(None) == BranchSelection()
    assert bc.selection_of({"mode": "sideways"}) == BranchSelection()
    assert bc.selection_of({"mode": "separate", "charge": " 2 ", "discharge": None}) == BranchSelection("separate", "2", "")


# ------------------------------------------------------------------------------------------------ the look (no browser)


def _dqdv_traces() -> list[Any]:
    df = _cell()
    by = bc.branch_cycles(BranchSelection("separate", "2", "1"), _own(df))
    meta = {"experiment_id": "EXP-1", "name": "B21 · ZQ6"}
    return bc.select_traces(prepare_dqdv_series(df, meta, cycle_filter=bc.union(by), step_types=("charge", "discharge"), delta_V_V=0.005), by)


def _curves(fig: Any) -> list[Any]:
    return [t for t in fig.data if t.x is not None and len([v for v in t.x if v is not None]) and "lines" in str(t.mode)]


def test_one_experiment_gets_a_legend_entry_per_branch_charge_solid_discharge_dashed() -> None:
    from kabal.ui import app_style
    from kabal.ui.branch_look import apply_branch_look
    from kabal.ui.plot_style import build_dqdv_figure

    fig = apply_branch_look(build_dqdv_figure(traces=_dqdv_traces(), is_single_exp=True), single=True)
    assert sorted(t.name for t in fig.data if t.showlegend) == ["Cycle 1 · discharge", "Cycle 2 · charge"]
    assert fig.layout.showlegend
    dash = {app_style.trace_key(t): t.line.dash for t in _curves(fig)}
    assert dash == {"Cycle 1 · discharge": "dash", "Cycle 2 · charge": "solid"}
    assert not any(getattr(t.marker, "showscale", False) for t in fig.data if t.marker is not None)  # the legend names the cycles
    # the Style panel lists each branch under its own name; a colour, a line style and a legend name set for it apply to it alone
    assert [e.label for e in app_style.curve_entries(fig)] == ["Cycle 1 · discharge", "Cycle 2 · charge"]
    app_style.apply_legend_names(fig, {"Cycle 1 · discharge": "First discharge"})
    assert sorted(t.name for t in fig.data if t.showlegend) == ["Cycle 2 · charge", "First discharge"]


def test_colours_stay_per_cycle_as_before() -> None:
    from kabal.ui.branch_look import apply_branch_look
    from kabal.ui.plot_style import build_dqdv_figure

    built = build_dqdv_figure(traces=_dqdv_traces(), is_single_exp=True)
    before = [t.line.color for t in _curves(built)]
    after = [t.line.color for t in _curves(apply_branch_look(built, single=True))]
    assert before == after and len(set(after)) == 2


def test_a_comparison_groups_the_branches_under_the_experiment_display_name() -> None:
    from kabal.ui import app_style
    from kabal.ui.branch_look import apply_branch_look
    from kabal.ui.plot_style import build_dqdv_figure

    info = [{"experiment_id": "EXP-1", "display_name": "B21 · ZQ6", "has_traces": True}]
    fig = apply_branch_look(build_dqdv_figure(traces=_dqdv_traces(), is_single_exp=False, comparison_info=info), single=False)
    shown = [t for t in fig.data if t.showlegend]
    assert sorted(t.name for t in shown) == ["Cycle 1 · discharge", "Cycle 2 · charge"]  # the builder's experiment / Charge keys hidden
    assert [t.legendgrouptitle.text for t in shown if t.legendgrouptitle and t.legendgrouptitle.text] == ["B21 · ZQ6"]
    keys = sorted(app_style.trace_key(t) for t in _curves(fig))
    assert keys == ["EXP-1@Cycle 1 · discharge", "EXP-1@Cycle 2 · charge"]
    entries = app_style.curve_entries(fig)
    # the experiment's own row (its group key, for "each experiment group" in the Style panel: app_style.curve_entries), then its
    # two branch curves under its display name
    assert [(e.key, e.label, e.group_label) for e in entries] == [
        ("EXP-1", "B21 · ZQ6", ""), ("EXP-1@Cycle 1 · discharge", "Cycle 1 · discharge", "B21 · ZQ6"),
        ("EXP-1@Cycle 2 · charge", "Cycle 2 · charge", "B21 · ZQ6"),
    ]  # fmt: skip


def test_same_for_both_leaves_the_figure_as_built() -> None:
    """The look pass runs only in Separate mode (``cycling_render.build_cycling_figure``); a figure without branch curves is untouched."""
    import plotly.graph_objects as go

    from kabal.ui.branch_look import apply_branch_look

    fig = go.Figure(go.Scatter(x=[1, 2], y=[3, 4], mode="lines", name="CE"))
    assert apply_branch_look(fig, single=True) is fig


# ------------------------------------------------------------------------------------------ shared render (Compare / Dashboard)


class _Catalog:
    """The little of a catalog ``cycling_render.prepare_cycling_data`` reads (one experiment, its frame)."""

    def __init__(self, frames: dict[str, pd.DataFrame]) -> None:
        self.frames = frames

    def get_experiment(self, eid: str) -> dict[str, Any] | None:
        if eid not in self.frames:
            return None
        return {"experiment_id": eid, "name": f"Cell {eid}", "merged_dataset_id": f"DS-{eid}", "first_half_cycle": "discharge"}

    def get_timeseries(self, ds_id: str, apply_origin: bool = True) -> pd.DataFrame:
        return self.frames[ds_id.removeprefix("DS-")]

    def get_experiment_members(self, eid: str) -> list[dict[str, Any]]:
        return []

    def experiment_programmed_segments(self, eid: str) -> list[Any]:
        return []

    def one_c_basis(self, exp: dict[str, Any]) -> Any:
        return SimpleNamespace(capacity_Ah=None, source="missing")

    def rate_settings(self, eid: str) -> None:
        return None


def _inputs(branches: BranchSelection) -> Any:
    from kabal.ui.cycling_render import CyclingInputs

    return CyclingInputs(direction="Both", parts=("profile", "dqdv"), delta_v_mV=5.0, branches=branches)


def test_the_shared_render_keeps_the_picked_branches_and_notes_the_missing_one() -> None:
    from kabal.ui.cycling_render import plot_note_lines, prepare_cycling_data

    cat = _Catalog({"EXP-1": _cell(), "EXP-2": _cell()})
    data = prepare_cycling_data(cat, ["EXP-1", "EXP-2"], _inputs(BranchSelection("separate", "2, 3", "1")))  # type: ignore[arg-type]
    for traces in (data.dqdv_traces, data.profile_traces):
        assert sorted((t.experiment_id, t.cycle, t.direction) for t in traces) == [
            ("EXP-1", 1, "discharge"), ("EXP-1", 2, "charge"), ("EXP-2", 1, "discharge"), ("EXP-2", 2, "charge"),
        ]  # fmt: skip
    notes = [n for n in plot_note_lines(data, "dqdv") if "branch" in n]
    names = [data.label_map.get(e) or n.split(": ")[0] for e, n in zip(("EXP-1", "EXP-2"), notes, strict=True)]
    assert notes == [f"{name}: Cycle 3 has no charge branch" for name in names]  # several experiments: each note names its cell
    assert not [n for n in plot_note_lines(data, "capacity_ce") if "branch" in n]


def test_the_shared_render_with_same_for_both_is_unchanged() -> None:
    from kabal.ui.cycling_render import prepare_cycling_data

    cat = _Catalog({"EXP-1": _cell()})
    data = prepare_cycling_data(cat, ["EXP-1"], _inputs(BranchSelection()))  # type: ignore[arg-type]
    assert sorted((t.cycle, t.direction) for t in data.dqdv_traces) == [
        (1, "charge"), (1, "discharge"), (2, "charge"), (2, "discharge"), (3, "discharge"),
    ]  # fmt: skip
    assert data.branch_notes == []


def test_a_dashboard_panel_draws_the_branches_its_spec_stores() -> None:
    from kabal.ui import panel_render
    from kabal.ui.cycling_render import build_cycling_figure, prepare_cycling_data

    spec = ps.default_spec("dqdv", [ps.ExperimentRef("EXP-1", "Cell EXP-1")])
    spec = replace(
        spec, direction="both", analysis={**spec.analysis, "branches": bc.to_dict(BranchSelection("separate", "2", "1"))},
        display={**spec.display, "color_by": "cycle"},
    )  # fmt: skip
    cat = _Catalog({"EXP-1": _cell()})
    inputs = panel_render.cycling_inputs_from_spec(spec, cat, ["EXP-1"])  # type: ignore[arg-type]
    assert inputs.branches == BranchSelection("separate", "2", "1")
    display = panel_render.cycling_display_from_spec(spec)
    data = prepare_cycling_data(cat, ["EXP-1"], inputs)  # type: ignore[arg-type]
    fig = build_cycling_figure(
        "dqdv", data, inputs, display, reference_electrode="", cycle_label=None, uirevision="t", is_dashboard=True,
        cache_kind="test-branches", cache_ctx=("branches", tuple(data.bundle_keys)),
    )  # fmt: skip
    assert sorted(t.name for t in fig.data if t.showlegend) == ["Cycle 1 · discharge", "Cycle 2 · charge"]
