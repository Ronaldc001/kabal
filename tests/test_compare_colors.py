"""Phase 8d review round: Compare's colour modes (by experiment / by current / experiment × current) for the cycling plots."""

from __future__ import annotations

import numpy as np
import plotly.graph_objects as go
import pytest

from kabal.core import plot_look as pl
from kabal.core import plotspec as ps
from kabal.core.analysis.efficiency import CycleSummaryRow
from kabal.core.analysis.profiles import ProfileTraceData
from kabal.core.analysis.rate import ROLE_POST_RATE, ROLE_RATE, RateStep
from kabal.ui import app_style, compare_colors, panel_render
from kabal.ui.app_style import AppStyle
from kabal.ui.plot_style import RATE_STEP_PALETTE, build_efficiency_figure, build_profile_figure, get_dataset_color


def _step(index: int, first: int, last: int, amps: float, role: str = ROLE_RATE) -> RateStep:
    return RateStep(index=index, start_cycle=first, end_cycle=last, current_A=amps, charge_A=amps, discharge_A=-amps, role=role)


#: cell A: 1 µA (cycles 1-2), 5 µA (3-4), post-rate 1 µA (5); cell B: 1.01 µA (1-2), 5 µA (3-4)
STEPS = {
    "A": [_step(0, 1, 2, 1e-6), _step(1, 3, 4, 5e-6), _step(2, 5, 5, 1e-6, ROLE_POST_RATE)],
    "B": [_step(0, 1, 2, 1.01e-6), _step(1, 3, 4, 5e-6)],
}
INFO = [{"experiment_id": "A", "display_name": "Cell A"}, {"experiment_id": "B", "display_name": "Cell B"}]


def _trace(exp: str, cycle: int, direction: str) -> ProfileTraceData:
    q = np.linspace(0.0, 1.0, 20)
    return ProfileTraceData(
        experiment_id=exp, display_name=f"Cell {exp}", cycle=cycle, half_cycle=2 * cycle, direction=direction,
        voltage_V=3.0 + 0.1 * q * (1 if direction == "charge" else -1), capacity_display=q, raw_max_capacity=1.0, raw_point_count=20,
        mode="nominal",
    )  # fmt: skip


def _profile() -> go.Figure:
    traces = [_trace(e, c, d) for e in ("A", "B") for c in (1, 3, 5) for d in ("charge", "discharge") if not (e == "B" and c == 5)]
    return build_profile_figure(traces=traces, is_single_exp=False, comparison_info=INFO)


def _row(cycle: int) -> CycleSummaryRow:
    return CycleSummaryRow(
        cycle=cycle, c_rate_label="", c_rate_numeric=None, q_charge_Ah=1e-3, q_discharge_Ah=1e-3, q_charge_disp=1.0, q_discharge_disp=1.0 - 0.01 * cycle,
        e_charge_Wh=0.0, e_discharge_Wh=0.0, e_charge_disp=0.0, e_discharge_disp=0.0, coulombic_efficiency_pct=99.0, energy_efficiency_pct=None,
        retention_pct=100.0 - cycle, is_complete=True, status="complete",
    )  # fmt: skip


def _capacity() -> go.Figure:
    summaries = [("A", "Cell A", [_row(c) for c in range(1, 6)], []), ("B", "Cell B", [_row(c) for c in range(1, 5)], [])]
    return build_efficiency_figure(datasets_summary=summaries, view_type="capacity_ce", capacity_direction="Discharge", show_ce=False)


def _colours_of(fig: go.Figure, eid: str, cycle: int) -> set[str]:
    return {t.line.color for t in fig.data if t.legendgroup == eid and t.customdata is not None and int(t.customdata[0][1]) == cycle}


@pytest.fixture(autouse=True)
def _clean() -> None:
    app_style.set_active_style(AppStyle(), refresh=False)


def test_currents_are_matched_across_cells_and_numbered_from_the_lowest() -> None:
    classes = compare_colors.current_classes(STEPS)
    assert classes[("A", 1)][0].index == classes[("B", 1)][0].index == 0  # 1 µA and 1.01 µA are one current
    assert classes[("A", 3)][0].index == 1
    assert classes[("A", 5)] [0].index == 0 and classes[("A", 5)][1] is True  # post-rate at 1 µA
    assert classes[("B", 1)][1] is False


def test_by_current_gives_every_cell_the_colour_of_its_current() -> None:
    out = compare_colors.recolour(_profile(), "profile", "current", STEPS, order=["A", "B"], names={"A": "Cell A", "B": "Cell B"})
    low, high = RATE_STEP_PALETTE[0], RATE_STEP_PALETTE[1]
    assert _colours_of(out, "A", 1) == _colours_of(out, "B", 1) == {low}
    assert _colours_of(out, "A", 3) == _colours_of(out, "B", 3) == {high}
    post = [t for t in out.data if t.legendgroup == "A" and t.customdata is not None and int(t.customdata[0][1]) == 5]
    assert {t.line.dash for t in post} == {"dash", "dot"}  # post-rate: charge dashed, discharge dotted
    assert out is not _profile()


def test_experiment_x_current_shades_each_cells_hue_light_to_dark_with_a_grouped_legend() -> None:
    out = compare_colors.recolour(_profile(), "profile", "experiment_current", STEPS, order=["A", "B"], names={"A": "Cell A", "B": "Cell B"})
    a_low, a_high = next(iter(_colours_of(out, "A", 1))), next(iter(_colours_of(out, "A", 3)))
    b_low = next(iter(_colours_of(out, "B", 1)))
    assert a_low != a_high and a_low != b_low

    def lum(c: str) -> int:
        return sum(int(c[i : i + 2], 16) for i in (1, 3, 5))

    assert lum(a_low) > lum(a_high)  # lowest current lightest
    assert a_high == get_dataset_color(0) or lum(a_high) <= lum(get_dataset_color(0))  # the highest is the hue itself or darker
    legend = [t for t in out.data if t.showlegend and not str(t.legendgroup).startswith("__")]
    assert [t.legendgroup for t in legend] == ["A", "A", "A", "B", "B"]  # grouped by experiment
    assert legend[0].legendgrouptitle.text == "Cell A" and legend[3].legendgrouptitle.text == "Cell B"
    assert legend[1].legendgrouptitle.text is None
    assert any("post-rate" in t.name and t.line.dash == "dash" for t in legend)


def test_a_capacity_trace_is_cut_into_one_trace_per_current() -> None:
    out = compare_colors.recolour(_capacity(), "capacity_ce", "current", STEPS, order=["A", "B"], names={"A": "Cell A", "B": "Cell B"})
    a_traces = [t for t in out.data if t.legendgroup == "exp_A" and t.x is not None and len(t.x) and t.x[0] is not None]
    by_x = {tuple(t.x): t for t in a_traces}
    assert set(by_x) == {(1, 2), (3, 4), (5,)}
    assert by_x[(1, 2)].line.color == RATE_STEP_PALETTE[0] and by_x[(3, 4)].line.color == RATE_STEP_PALETTE[1]
    assert by_x[(5,)].line.dash == "dash"  # the discharge line of a post-rate step


def test_a_figure_without_cells_is_left_alone() -> None:
    fig = _profile()
    assert compare_colors.recolour(fig, "nyquist", "current", STEPS, order=["A", "B"], names={}) is fig


def test_experiment_mode_keeps_the_look_but_makes_series_and_shades_their_cycles() -> None:
    """Review 2026-11-14: in Colour by experiment every curve is still one series (experiment × current when the experiment ran several
    currents, else the experiment), the legend is the builder's, and the cycles of a series go light -> dark in the series colour."""
    built = _profile()
    legend_before = [t.name for t in built.data if t.showlegend]
    base = {t.legendgroup: t.line.color for t in built.data if t.legendgroup in ("A", "B") and t.customdata is not None}
    out = compare_colors.recolour(built, "profile", "experiment", STEPS, order=["A", "B"], names={"A": "Cell A", "B": "Cell B"})
    assert [t.name for t in out.data if t.showlegend] == legend_before
    data = [t for t in out.data if t.legendgroup in ("A", "B") and t.customdata is not None]
    keys = {(t.legendgroup, int(t.customdata[0][1])): t.meta["kabal_key"] for t in data}
    assert keys[("A", 1)] != keys[("A", 3)] and keys[("A", 1)].startswith("A@")  # two currents: two series
    for t in data:
        k, n = t.meta["kabal_cycle"]
        assert t.meta["kabal_series"] == base[t.legendgroup]
        assert t.line.color == (pl.shades(base[t.legendgroup], n)[k] if n > 1 else base[t.legendgroup])
    # A, current 1: cycles 1 and 2 of the step, here cycle 1 only -> one shade = the series colour; A, 5 µA: cycle 3 only
    # an experiment with one current (no steps) is ONE series keyed by its legend group, "all cycles"
    one = compare_colors.recolour(_profile(), "profile", "experiment", {}, order=["A", "B"], names={"A": "Cell A", "B": "Cell B"})
    a = [t for t in one.data if t.legendgroup == "A" and t.customdata is not None]
    assert {t.meta["kabal_key"] for t in a} == {"A"} and {t.meta["kabal_label"] for t in a} == {"all cycles"}
    shades = {t.line.color for t in a}
    assert shades == set(pl.shades(base["A"], 3))  # cycles 1, 3, 5: three shades, lightest first
    first = next(t for t in a if int(t.customdata[0][1]) == 1)
    last = next(t for t in a if int(t.customdata[0][1]) == 5)
    assert first.line.color == pl.shades(base["A"], 3)[0] and last.line.color == pl.shades(base["A"], 3)[2]


def test_consistent_experiment_colours_shade_the_experiments_own_colour() -> None:
    out = compare_colors.recolour(_profile(), "profile", "experiment_current", STEPS, order=["A", "B"], names={"A": "Cell A", "B": "Cell B"})
    style = AppStyle(consistent_colors=True, experiment_colors={"A": 3, "B": 0})
    shown = app_style.styled_copy(out, style)
    palette = style.template.palette.categorical
    from kabal.core.plot_look import shades

    assert _colours_of(shown, "A", 3) == {shades(palette[3], 2)[1]}
    assert _colours_of(shown, "A", 1) == {shades(palette[3], 2)[0]}


def test_the_mode_is_a_display_field_of_the_cycling_specs_and_the_panel_renderer_reads_it() -> None:
    for kind in ("profile", "dqdv", "capacity_ce", "retention"):
        assert "experiment_current" in ps.DISPLAY_FIELDS[kind]["color_by"].choices
    spec = ps.default_spec("retention", ["A", "B"])
    spec = ps.PlotSpec(**{**spec.__dict__, "display": {**spec.display, "color_by": "experiment_current"}})
    assert panel_render.cycling_display_from_spec(spec).compare_color == "experiment_current"
    one = ps.default_spec("profile", ["A"])
    one = ps.PlotSpec(**{**one.__dict__, "display": {**one.display, "color_by": "current"}})
    d = panel_render.cycling_display_from_spec(one)
    assert d.color_by_current and d.compare_color == "experiment"  # the Experiment view's own colour by current
