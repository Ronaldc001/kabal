"""Phase 12b on synthetic data with known answers: C-rate basis and labels, post-rate role, "no usable capacity", the Current selection,
the capacity-vs-rate summary, the composition capacities and the PlotSpec fields (``docs/phase_12_rate_capability_design.md`` §16).

Every synthetic half-cycle is a constant current for a fixed time, so capacities are I·t exactly.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from kabal.core import plotspec as ps
from kabal.core.analysis.efficiency import CycleSummaryRow
from kabal.core.analysis.rate import (
    NO_CAPACITY_NOTE,
    ROLE_POST_RATE,
    ROLE_RATE,
    ROLE_RECOVERY,
    RateSelection,
    combine_cycle_filters,
    detect_rate_steps,
    format_c_rate,
    parse_capacity_lines,
    rate_summary,
    resolve_one_c,
    selection_cycles,
    step_display_label,
    step_key,
    step_matches,
    step_options,
)
from kabal.core.filename_tokens import composition_key
from kabal.core.model import CURRENT_COL, TIME_COL, VOLTAGE_COL
from kabal.core.segmentation import segment_timeseries


def _protocol(steps: list[tuple[float, int, int]], dt: float = 10.0) -> pd.DataFrame:
    """Charge-first CC cycling: ``steps`` = [(|I| in A, cycles, points per half-cycle)], one rest point after each half-cycle."""
    t, v, i = [], [], []
    now = 0.0
    for current, n_cycles, pts in steps:
        for _ in range(n_cycles):
            for sign in (+1, -1):
                for k in range(pts):
                    t.append(now)
                    v.append(3.0 + sign * 0.5 * k / max(pts, 1))
                    i.append(sign * current)
                    now += dt
                t.append(now)
                v.append(3.0)
                i.append(0.0)
                now += dt
    seg, _ = segment_timeseries(pd.DataFrame({TIME_COL: t, VOLTAGE_COL: v, CURRENT_COL: i}), first_half_cycle="charge")
    return seg


# ---------------------------------------------------------------------------------------------------------------- C-rate basis


def test_c_rate_written_c_over_n_below_1c_and_nc_above() -> None:
    one_c_A = 170.0 * 1.7e-3 * 1e-3  # LFP 170 mAh/g x 1.7 mg = 0.289 mAh -> 0.289 mA (review answer 1)
    assert format_c_rate(2e-6 / one_c_A) == "C/145"  # 289 / 2 = 144.5 rounds half up
    assert format_c_rate(1e-6 / one_c_A) == "C/289"
    assert format_c_rate(20e-6 / one_c_A) == "C/14"
    assert format_c_rate(1.0) == "1C"
    assert format_c_rate(2.0) == "2C"
    assert format_c_rate(1.5) == "1.5C"
    assert format_c_rate(0.97) == "1C"
    assert format_c_rate(None) == "—" and format_c_rate(0.0) == "—"


def test_one_c_never_uses_the_file_battery_capacity() -> None:
    caps = {composition_key("LFP"): 170.0}
    file_only = {"theoretical_capacity_mAh_g": 1.395, "theoretical_capacity_source": "file", "active_mass_g": 1.7e-3, "composition": "LFP"}
    basis = resolve_one_c(file_only, caps)
    assert basis.source == "composition"
    assert basis.capacity_Ah == pytest.approx(170.0 * 1.7e-3 * 1e-3)
    assert resolve_one_c({**file_only, "composition": None}, caps).capacity_Ah is None  # the file value alone: unknown
    typed = {**file_only, "theoretical_capacity_mAh_g": 160.0, "theoretical_capacity_source": "user"}
    assert resolve_one_c(typed, caps).capacity_Ah == pytest.approx(160.0 * 1.7e-3 * 1e-3)  # the experiment's own value wins
    assert resolve_one_c(typed, caps).source == "user"
    assert resolve_one_c({**file_only, "composition": "lfp"}, caps).source == "composition"  # same key, other spelling
    no_mass = resolve_one_c({**file_only, "active_mass_g": None}, caps)
    assert no_mass.capacity_Ah is None and no_mass.theoretical_mAh_g == 170.0


def test_step_labels_show_current_and_c_rate_and_the_role() -> None:
    one_c_Ah = 170.0 * 1.7e-3 * 1e-3
    df = _protocol([(2e-6, 2, 20), (5e-6, 2, 20), (20e-6, 2, 20), (1e-6, 2, 20)])
    steps = detect_rate_steps(df, one_c_Ah=one_c_Ah)
    assert [s.label for s in steps] == ["2 µA · C/145", "5 µA · C/58", "20 µA · C/14", "1 µA · C/289"]
    assert steps[-1].role == ROLE_POST_RATE
    assert step_display_label(steps[-1]) == "post-rate · 1 µA · C/289"
    assert step_display_label(steps[0]) == "2 µA · C/145"
    rec = detect_rate_steps(_protocol([(2e-6, 2, 20), (5e-6, 2, 20), (2e-6, 2, 20)]), one_c_Ah=one_c_Ah)
    assert step_display_label(rec[-1]) == "2 µA · C/145 · recovery"


# ------------------------------------------------------------------------------------------------------------ no usable capacity


def test_a_step_that_passes_almost_no_charge_is_flagged() -> None:
    # 2 µA x 30 points x 10 s = 600 µAs; 20 µA x 1 point: no time under current -> 0 (below 2 % of the largest step)
    steps = detect_rate_steps(_protocol([(2e-6, 2, 30), (5e-6, 2, 30), (20e-6, 2, 1), (1e-6, 2, 30)]))
    assert [s.no_capacity for s in steps] == [False, False, True, False]
    assert steps[0].capacity_Ah == pytest.approx(2e-6 * 29 * 10 / 3600)  # trapezoid over 29 intervals between the 30 points
    assert NO_CAPACITY_NOTE == "no usable capacity (voltage limit reached)"
    assert not detect_rate_steps(_protocol([(2e-6, 3, 30)]))[0].no_capacity  # one step: never flagged


# ------------------------------------------------------------------------------------------------------------------- selection


def _steps():
    return detect_rate_steps(_protocol([(2e-6, 3, 10), (5e-6, 2, 10), (20e-6, 2, 10), (2e-6, 2, 10), (1e-6, 3, 10)]))


def test_selection_keeps_the_chosen_steps_and_cycles_per_step() -> None:
    steps = _steps()
    assert [s.role for s in steps] == [ROLE_RATE, ROLE_RATE, ROLE_RATE, ROLE_RECOVERY, ROLE_POST_RATE]
    assert _ranges(steps) == [(1, 3), (4, 5), (6, 7), (8, 9), (10, 12)]
    assert selection_cycles(steps, RateSelection()) is None  # All steps, all cycles: no restriction
    keys = (step_key(steps[0]), step_key(steps[3]))
    assert keys == ("rate:2e-06", "recovery:2e-06")  # same current, different role: two chips
    assert selection_cycles(steps, RateSelection(keys)) == [1, 2, 3, 8, 9]
    assert selection_cycles(steps, RateSelection((), "first")) == [1, 4, 6, 8, 10]
    assert selection_cycles(steps, RateSelection((), "last")) == [3, 5, 7, 9, 12]
    assert selection_cycles(steps, RateSelection((step_key(steps[4]),), "pick", "1, 3")) == [10, 12]
    assert selection_cycles(steps, RateSelection((step_key(steps[4]),), "pick", "last")) == [12]
    assert combine_cycle_filters([1, 2, 3, 10], [3, 10, 11]) == [3, 10]
    assert combine_cycle_filters(None, [4]) == [4] and combine_cycle_filters([4], None) == [4]
    assert combine_cycle_filters(None, None) is None
    assert selection_cycles(steps[:1], RateSelection(keys)) is None  # one step: the section is hidden, nothing narrows


def _ranges(steps):
    return [(s.start_cycle, s.end_cycle) for s in steps]


def test_compare_chips_are_the_union_matched_by_role_and_current() -> None:
    one_c_a = 2e-4  # 1C = 0.2 mAh
    a = detect_rate_steps(_protocol([(1e-5, 2, 10), (4e-5, 2, 10)]), one_c_Ah=one_c_a)
    b = detect_rate_steps(_protocol([(1.02e-5, 2, 10), (8e-5, 2, 10)]), one_c_Ah=4e-4)  # 10.2 µA: same current within 5 %
    opts = step_options([a, b])
    assert [k for _l, k in opts] == ["rate:1e-05", "rate:4e-05", "rate:8e-05"]
    labels = [lbl for lbl, _k in opts]
    assert labels[0] == "10 µA"  # the two cells run 10 µA at different C-rates (C/20, C/39): the chip shows the current only
    assert labels[1] == "40 µA · C/5"
    assert step_matches(b[0], "rate:1e-05") and not step_matches(b[1], "rate:1e-05")


# --------------------------------------------------------------------------------------------------------------------- summary


def _rows(steps, q_of_cycle):
    return [
        CycleSummaryRow(
            cycle=c, c_rate_label="—", c_rate_numeric=None, q_charge_Ah=q_of_cycle(c), q_discharge_Ah=q_of_cycle(c),
            q_charge_disp=q_of_cycle(c), q_discharge_disp=q_of_cycle(c), e_charge_Wh=0.0, e_discharge_Wh=0.0, e_charge_disp=0.0,
            e_discharge_disp=0.0, coulombic_efficiency_pct=100.0, energy_efficiency_pct=None, retention_pct=100.0, is_complete=True,
            status="complete",
        )
        for s in steps
        for c in s.cycles
    ]


def test_summary_mean_sd_and_retention_vs_the_lowest_rate() -> None:
    steps = _steps()  # 2 µA (1-3), 5 µA (4-5), 20 µA (6-7), 2 µA recovery (8-9), 1 µA post-rate (10-12)
    q = {1: 1.0, 2: 1.2, 3: 1.1, 4: 0.6, 5: 0.4, 6: 0.1, 7: 0.1, 8: 1.0, 9: 0.9, 10: 2.0, 11: 2.0, 12: 2.0}
    out = rate_summary(steps, _rows(steps, q.__getitem__))
    assert [r.n for r in out] == [3, 2, 2, 2, 3]
    assert out[0].mean == pytest.approx(1.1)
    assert out[0].sd == pytest.approx(float(np.std([1.0, 1.2, 1.1], ddof=1)))
    # reference = the lowest-current RATE step (2 µA); the 1 µA post-rate step is lower but never the reference
    assert out[0].retention_pct == pytest.approx(100.0)
    assert out[1].retention_pct == pytest.approx(0.5 / 1.1 * 100.0)
    assert out[3].retention_pct == pytest.approx(0.95 / 1.1 * 100.0)  # recovery: against the same reference
    assert out[4].retention_pct is None  # post-rate: shown separately, no retention
    single = rate_summary(steps, _rows(steps, q.__getitem__)[:1])
    assert single[0].n == 1 and single[0].sd is None and math.isnan(single[1].mean or math.nan)


def test_capacity_lines_of_the_composition_dictionary() -> None:
    entries, bad = parse_capacity_lines("LFP = 170\nV2S3-Li2S 1-1M: 512,5 mAh/g\n\nNMC=abc\nTiS2 = -3\nno separator")
    assert entries == {"LFP": 170.0, "V2S3-Li2S 1-1M": 512.5}
    assert bad == ["NMC=abc", "TiS2 = -3", "no separator"]


# -------------------------------------------------------------------------------------------------------------------- PlotSpec


def test_plotspec_stores_the_current_selection_and_old_specs_get_the_defaults() -> None:
    for kind in ps.CYCLING_KINDS:
        assert ps.default_analysis(kind)["rate"] == {"steps": [], "cycles_per_step": "all", "pick": ""}
    spec = ps.default_spec("profile", ["EXP-0001"])
    spec = ps.PlotSpec(
        **{**spec.__dict__, "analysis": {**spec.analysis, "rate": {"steps": ["rate:2e-06", "post_rate:1e-06"], "cycles_per_step": "last", "pick": ""}},
           "display": {**spec.display, "color_by": "current"}}
    )  # fmt: skip
    back = ps.parse(ps.to_json(spec))
    assert back.ok, back.issues
    assert back.spec.analysis["rate"]["steps"] == ["rate:2e-06", "post_rate:1e-06"]
    assert back.spec.analysis["rate"]["cycles_per_step"] == "last"
    assert back.spec.display["color_by"] == "current"
    old = ps.to_dict(ps.default_spec("capacity_ce", ["EXP-0001"]))
    old["analysis"].pop("rate")  # a panel saved before 12b
    parsed = ps.parse(old)
    assert parsed.ok and parsed.spec.analysis["rate"]["steps"] == []
    bad = ps.parse({**old, "analysis": {"rate": {"cycles_per_step": "middle"}}})
    assert any(i.path == "analysis.rate.cycles_per_step" for i in bad.issues)


# ---------------------------------------------------------------------------------------------------------------------- figures


def test_figures_hollow_markers_note_and_summary_points() -> None:
    from kabal.core.analysis.rate import steps_to_blocks
    from kabal.ui.plot_style import (
        build_efficiency_figure,
        build_rate_summary_figure,
        cycle_colors_by_step,
        rate_step_colors,
    )

    steps = detect_rate_steps(_protocol([(2e-6, 2, 30), (5e-6, 2, 30), (20e-6, 2, 1), (1e-6, 2, 30)]))
    q = {1: 1.0, 2: 1.0, 3: 0.5, 4: 0.5, 5: 0.001, 6: 0.001, 7: 1.4, 8: 1.4}
    rows = _rows(steps, q.__getitem__)
    fig = build_efficiency_figure([("E", "cell", rows, steps_to_blocks(steps))], view_type="capacity_ce", capacity_direction="Discharge")
    dis = next(t for t in fig.data if t.x is not None and len(t.x) == 8 and t.mode == "lines+markers")
    symbols = dict(zip(dis.x, dis.marker.symbol, strict=True))
    assert symbols[5] == "circle-open" and symbols[6] == "circle-open" and symbols[1] == "circle"
    names = {a.name: a.text for a in fig.layout.annotations}
    assert "no usable capacity" in names["rate-step-3-note"]
    assert "post-rate" in names["rate-step-4"]

    summary = rate_summary(steps, rows)
    sfig = build_rate_summary_figure([("E", "cell", summary)], mode="nominal")
    rate_trace = next(t for t in sfig.data if t.mode == "lines+markers" and t.yaxis in (None, "y"))
    assert list(rate_trace.x) == pytest.approx([2e-6, 5e-6, 20e-6])  # no 1C: x is the current; post-rate not on the line
    assert list(rate_trace.marker.symbol) == ["circle", "circle", "circle-open"]
    post = next(t for t in sfig.data if t.name == "Post-rate (not in retention)" and t.x[0] is not None)
    assert list(post.x) == pytest.approx([1e-6])
    assert any(a.name == "no-capacity-3" for a in sfig.layout.annotations)
    assert sfig.layout.xaxis.type == "log" and list(sfig.layout.xaxis.ticktext) == ["1 µA", "2 µA", "5 µA", "20 µA"]

    colors = rate_step_colors(steps)
    assert len(set(colors.values())) == 4
    by_cycle = cycle_colors_by_step(steps)
    assert by_cycle[7][0] == "post-rate · 1 µA" and by_cycle[1][1] == colors[1]
