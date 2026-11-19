"""The potential window of the cycling plots (2026-11-19, ``core.analysis.potential_window``): only what happens while the potential is
inside the window counts, in every capacity, CE, retention, profile and dQ/dV, in Experiment, Analyze, Compare and the Dashboard.

Synthetic profiles with known answers (constant current, linear potential: the charge inside a window is the window's share of the
half-cycle), then the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent)."""

from __future__ import annotations

import re
from typing import Any

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.dqdv import prepare_dqdv_series
from kabal.core.analysis.efficiency import compute_cycle_summary
from kabal.core.analysis.potential_window import (
    CE_WINDOW_NOTE,
    PotentialWindow,
    interval_fractions,
    to_data_scale,
    window_of,
    windowed_profile,
)
from kabal.core.analysis.profiles import prepare_profile_series
from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_TYPE_COL,
    TIME_COL,
    VOLTAGE_COL,
)
from tests.test_current_note import project, real  # noqa: F401  (the real-cell fixture)

I_A = 1e-3  # 1 mA
HOUR = 3600.0


def _half(t0: float, v_from: float, v_to: float, sign: int, hc: int, n: int = 3601) -> pd.DataFrame:
    """One constant-current half-cycle of one hour (1 mAh) with the potential linear from ``v_from`` to ``v_to``."""
    t = np.linspace(0.0, HOUR, n)
    return pd.DataFrame(
        {
            TIME_COL: t0 + t,
            VOLTAGE_COL: v_from + (v_to - v_from) * t / HOUR,
            CURRENT_COL: sign * I_A,
            STEP_TYPE_COL: "cc_charge" if sign > 0 else "cc_discharge",
            HALF_CYCLE_COL: hc,
            CAPACITY_COL: I_A * t / HOUR,
        }
    )


def _cell(discharge_to: float = 1.0) -> pd.DataFrame:
    """Two cycles, discharge first: 2.0 → ``discharge_to`` V, then 1.0 → 2.0 V; 1 mAh each way."""
    parts = []
    t0 = 0.0
    hc = 1
    for cyc in (1, 2):
        for v_from, v_to, sign in ((2.0, discharge_to, -1), (1.0, 2.0, +1)):
            part = _half(t0, v_from, v_to, sign, hc)
            part[CYCLE_COL] = cyc
            parts.append(part)
            t0 += HOUR + 1.0
            hc += 1
    return pd.concat(parts, ignore_index=True)


# ---------------------------------------------------------------------------------------------------------------------- pure parts


def test_interval_fractions_share_of_each_interval_inside_the_window() -> None:
    w = PotentialWindow(1.0, 2.0)
    v = np.array([0.5, 1.5, 2.5, 2.5, 1.5, 1.5])
    # 0.5→1.5: half inside; 1.5→2.5: half; 2.5→2.5 flat outside; 2.5→1.5: half; 1.5→1.5 flat inside
    assert interval_fractions(v, w).tolist() == [0.5, 0.5, 0.0, 0.5, 1.0]
    assert interval_fractions(v, PotentialWindow()).tolist() == [1.0] * 5
    assert interval_fractions(v, PotentialWindow(low=2.0)).tolist() == [0.0, 0.5, 1.0, 0.5, 0.0]


def test_window_text_open_ends_and_validation() -> None:
    assert PotentialWindow(1.0, 2.0).text("Li-In") == "1.00–2.00 V vs Li-In"
    assert PotentialWindow(low=1.0).text() == "≥ 1.00 V"
    assert PotentialWindow(high=2.0).text("Li+/Li") == "≤ 2.00 V vs Li+/Li"
    assert not window_of(None).active and not window_of((None, None)).active and window_of((None, 2.0)).active
    with pytest.raises(ValueError, match="empty"):
        PotentialWindow(2.0, 1.0)


def test_a_window_typed_vs_li_is_moved_onto_the_data_scale() -> None:
    # Li-In is +0.62 V vs Li+/Li: 1.62–2.62 V vs Li+/Li is 1.00–2.00 V vs Li-In (the data's scale)
    w = to_data_scale(PotentialWindow(1.62, 2.62), 0.62)
    assert w.low == pytest.approx(1.0) and w.high == pytest.approx(2.0)
    from kabal.ui.cycling_render import data_window

    w2 = data_window(PotentialWindow(1.62, 2.62), {"effective_reference_electrode": "Li-In"}, "li")
    assert (round(w2.low, 9), round(w2.high, 9)) == (1.0, 2.0)
    assert data_window(PotentialWindow(1.0, 2.0), {"effective_reference_electrode": "Li-In"}, "reference") == PotentialWindow(1.0, 2.0)


# ------------------------------------------------------------------------------------------------------------- synthetic, known


def test_capacity_of_each_half_cycle_counts_only_the_charge_inside_the_window() -> None:
    df = _cell()
    _sum, full = compute_cycle_summary(df, first_half_cycle="discharge")
    assert [round(r.q_discharge_Ah * 1e3, 6) for r in full] == [1.0, 1.0]
    _sum, rows = compute_cycle_summary(df, first_half_cycle="discharge", potential_window=(1.25, 1.75))
    # linear 1 V over 1 mAh: the 0.5 V window holds exactly half of each half-cycle, both ways
    for r in rows:
        assert r.q_discharge_Ah * 1e3 == pytest.approx(0.5, abs=1e-9)
        assert r.q_charge_Ah * 1e3 == pytest.approx(0.5, abs=1e-9)
        assert r.coulombic_efficiency_pct == pytest.approx(100.0)
        assert r.retention_pct == pytest.approx(100.0)
    # an open end: everything above 1.8 V is 0.2 of each half-cycle
    _sum, rows = compute_cycle_summary(df, first_half_cycle="discharge", potential_window=(1.8, None))
    assert rows[0].q_discharge_Ah * 1e3 == pytest.approx(0.2, abs=1e-9)
    # a window covering everything changes nothing
    _sum, rows = compute_cycle_summary(df, first_half_cycle="discharge", potential_window=(0.0, 5.0))
    assert [r.q_discharge_Ah for r in rows] == pytest.approx([r.q_discharge_Ah for r in full], abs=1e-15)


def test_ce_inside_a_window_can_differ_from_100_percent_without_any_loss() -> None:
    # the discharge runs 2.0 → 0.5 V (1 mAh over 1.5 V), the charge 1.0 → 2.0 V (1 mAh over 1 V): no loss at all, CE = 100 %
    df = _cell(discharge_to=0.5)
    _sum, full = compute_cycle_summary(df, first_half_cycle="discharge")
    assert full[0].coulombic_efficiency_pct == pytest.approx(100.0)
    _sum, rows = compute_cycle_summary(df, first_half_cycle="discharge", potential_window=(1.0, 2.0))
    assert rows[0].q_discharge_Ah * 1e3 == pytest.approx(2.0 / 3.0, abs=1e-9)  # 1 V of the 1.5 V discharge
    assert rows[0].q_charge_Ah * 1e3 == pytest.approx(1.0, abs=1e-9)
    assert rows[0].coulombic_efficiency_pct == pytest.approx(150.0)
    assert "without any real loss" in CE_WINDOW_NOTE or "without any" in CE_WINDOW_NOTE


def test_profile_keeps_the_points_inside_and_counts_capacity_from_the_window_entry() -> None:
    df = _cell()
    traces = prepare_profile_series(df, {"experiment_id": "X"}, max_points_per_trace=None, potential_window=(1.25, 1.75))
    assert traces
    for tr in traces:
        assert tr.voltage_V.min() >= 1.25 - 1e-12 and tr.voltage_V.max() <= 1.75 + 1e-12
        assert tr.capacity_display[0] == pytest.approx(0.0, abs=1e-6)  # mAh: starts where the potential enters the window
        assert tr.capacity_display[-1] == pytest.approx(0.5, abs=1e-3)  # and ends at the windowed capacity
    _w, inside = windowed_profile(np.array([0.0, 1.0, 2.0]), np.array([0.0, 1.0, 2.0]), PotentialWindow(0.5, 1.5))
    assert inside.tolist() == [False, True, False]


def test_dqdv_is_computed_from_the_points_inside_the_window_only() -> None:
    df = _cell()
    traces = prepare_dqdv_series(df, {"experiment_id": "X"}, potential_window=(1.2, 1.8), trim_ir=False, find_peaks_enabled=False)
    assert traces
    for tr in traces:
        assert tr.voltage_V.min() >= 1.2 - 1e-9 and tr.voltage_V.max() <= 1.8 + 1e-9
        # 1 mAh per volt everywhere on a linear profile
        assert np.median(np.abs(tr.dq_dv)) == pytest.approx(1.0, rel=1e-3)


# ------------------------------------------------------------------------------------------------------------------ real rate cell


def _summary(catalog: Any, rate_id: str, window: Any) -> list[Any]:
    from kabal.core.analysis.efficiency import compute_cycle_summary_cached

    exp = catalog.get_experiment(rate_id)
    df = catalog.get_experiment_timeseries(rate_id)
    _s, rows = compute_cycle_summary_cached(df=df, first_half_cycle=exp.get("first_half_cycle") or "discharge", potential_window=window)
    return rows


@real
def test_real_cell_window_integration_is_additive_and_bounded(project) -> None:  # noqa: F811
    """On the user's rate cell: a window covering the whole range changes nothing; two adjacent windows add up to their union;
    every windowed capacity is at most the full one."""
    catalog, rate_id, _other = project
    df = catalog.get_experiment_timeseries(rate_id)
    v = df[VOLTAGE_COL].to_numpy(dtype=float)
    lo, hi = float(np.nanmin(v)), float(np.nanmax(v))
    mid = lo + 0.5 * (hi - lo)
    full = _summary(catalog, rate_id, None)
    assert len(full) > 4
    every = _summary(catalog, rate_id, (lo - 1.0, hi + 1.0))
    assert [r.q_discharge_Ah for r in every] == pytest.approx([r.q_discharge_Ah for r in full], rel=1e-12, abs=1e-18)
    low_part = _summary(catalog, rate_id, (lo - 1.0, mid))
    high_part = _summary(catalog, rate_id, (mid, hi + 1.0))
    for f, a, b in zip(full, low_part, high_part, strict=True):
        for q in ("q_charge_Ah", "q_discharge_Ah"):
            assert getattr(a, q) + getattr(b, q) == pytest.approx(getattr(f, q), rel=1e-9, abs=1e-15)
            assert getattr(a, q) <= getattr(f, q) * (1 + 1e-12) and getattr(b, q) <= getattr(f, q) * (1 + 1e-12)
    assert sum(r.q_discharge_Ah for r in high_part) < sum(r.q_discharge_Ah for r in full)  # the window really removes charge


def _ys(trace: Any) -> list[float]:
    """The finite y values of a trace (plotly may hold them as a tuple or a numpy array)."""
    y = getattr(trace, "y", None)
    if y is None:
        return []
    return [float(v) for v in y if v is not None and np.isfinite(float(v))]


def _clean(text: str) -> list[str]:
    return [ln.strip() for ln in re.sub(r"<[^>]+>", "\n", text).splitlines() if ln.strip()]


@real
def test_real_cell_window_in_experiment_compare_and_dashboard(project) -> None:  # noqa: F811
    """The window typed in the Experiment view is in its PlotSpec, the Dashboard and Compare draw the same capacities from it, the
    profile points stay inside it, and the note under the plot names it."""
    from kabal.core import plotspec as ps
    from kabal.ui import panel_render, spec_capture
    from kabal.ui.compare_view import CompareView
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    exp = catalog.get_experiment(rate_id)
    ref = str(exp.get("effective_reference_electrode") or "")
    df = catalog.get_experiment_timeseries(rate_id)
    v = df[VOLTAGE_COL].to_numpy(dtype=float)
    lo, hi = float(np.nanmin(v)), float(np.nanmax(v))
    w_lo, w_hi = round(lo + 0.3 * (hi - lo), 2), round(lo + 0.7 * (hi - lo), 2)

    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    full_y = [y for t in view._efficiency_pane.object.data if t.yaxis in (None, "y") for y in _ys(t)]
    view.potential_window_low, view.potential_window_high, view.potential_window_scale = w_lo, w_hi, "reference"
    view._rerender_active_plots()
    text = f"{w_lo:.2f}–{w_hi:.2f} V vs {ref or 'reference'}"
    assert f"Capacity in {text}" in _clean(view._card_current_lines["efficiency"].object)
    assert CE_WINDOW_NOTE in _clean(view._card_current_lines["efficiency"].object)
    assert f"Points in {text}" in _clean(view._card_current_lines["profiles"].object)
    assert CE_WINDOW_NOTE not in _clean(view._card_current_lines["retention"].object)
    for tr in view._profiles_pane.object.data:  # every profile point inside the window (the axis is on the data's own scale)
        ys = _ys(tr)
        if ys and tr.yaxis in (None, "y"):
            assert min(ys) >= w_lo - 1e-9 and max(ys) <= w_hi + 1e-9
    win_y = [y for t in view._efficiency_pane.object.data if t.yaxis in (None, "y") for y in _ys(t)]
    assert win_y and max(win_y) < max(full_y)

    for kind in ("capacity_ce", "retention", "profile", "dqdv"):
        spec = spec_capture.experiment_spec(view, kind, with_provenance=False)
        assert ps.potential_window_of(spec) == ((w_lo, w_hi), "reference")
        res = panel_render.render_spec(spec, catalog, is_dashboard=True)
        assert res.figure is not None, res.message
        assert any(ln.endswith(text) for ln in res.footnotes), res.footnotes
        assert not any("in " + text in str(t.name) for t in res.figure.data)  # never in the legend
    spec = spec_capture.experiment_spec(view, "capacity_ce", with_provenance=False)
    dash = panel_render.render_spec(spec, catalog, is_dashboard=True).figure
    dash_y = sorted(round(y, 9) for t in dash.data if t.yaxis in (None, "y") for y in _ys(t))
    assert dash_y == sorted(round(y, 9) for y in win_y)

    cmp_view = CompareView(catalog=catalog)
    cmp_view.set_selected_experiments([rate_id])
    spec_capture.apply_compare(cmp_view, spec)
    assert (cmp_view.potential_window_low, cmp_view.potential_window_high) == (w_lo, w_hi)
    cmp_view._one_plot_selector.value = "Capacity & CE"
    cmp_view.refresh()
    cmp_y = sorted(round(y, 9) for t in cmp_view._one_plot_pane.object.data if t.yaxis in (None, "y") for y in _ys(t))
    assert cmp_y == dash_y
    assert f"Capacity in {text}" in _clean(cmp_view._current_note_pane.object)
    # the rate card: its summary from the windowed capacities, and the note
    rate_spec = spec_capture.experiment_spec(view, "rate_summary", with_provenance=False)
    assert ps.potential_window_of(rate_spec)[0] == (w_lo, w_hi)
    assert any(ln == f"Capacity in {text}" for ln in panel_render.render_spec(rate_spec, catalog, is_dashboard=True).footnotes)


@real
def test_window_fields_in_plot_options_set_the_view_state_and_refuse_an_empty_window(project) -> None:  # noqa: F811
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    c = view._cycling
    c.set_kind("capacity_ce")
    w = c.window
    assert w.box.visible  # in Plot Options of every cycling plot
    ref = str(catalog.get_experiment(rate_id).get("effective_reference_electrode") or "reference")
    assert f"V vs {ref}" in w.unit.object
    w.low.value = 3.0
    w.high.value = 3.6
    assert (view.potential_window_low, view.potential_window_high, view.potential_window_scale) == (3.0, 3.6, "reference")
    assert CE_WINDOW_NOTE in w.note.object
    assert "Capacity in 3.00–3.60 V" in " ".join(_clean(view._card_current_lines["efficiency"].object))
    w.low.value = 3.8  # not below "to": refused, said in amber, nothing changes
    assert (view.potential_window_low, view.potential_window_high) == (3.0, 3.6)
    assert "Not applied" in w.note.object
    w.low.value = None
    w.high.value = None
    assert (view.potential_window_low, view.potential_window_high) == (None, None)
    assert not any("Capacity in" in ln for ln in _clean(view._card_current_lines["efficiency"].object))
