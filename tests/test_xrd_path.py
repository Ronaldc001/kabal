"""Reaction path (Phase 11g): order, labels, phase evolution / peak tracking on the "Reaction path" axis, state and cycle controls."""

from __future__ import annotations

import pytest

from kabal.core.xrd.path import format_potential, path_labels, path_order
from tests.test_xrd_evolution import _add, _ref, _service, _traces

#: the user's example: pristine, discharge by falling potential, charge by rising potential
STATES = ["charged", "discharged", "pristine", "charged", "discharged"]
CYCLES = [1, 1, 1, 1, 1]
POTS = [2.0, -0.40, None, 1.6, -0.13]


def test_the_path_is_pristine_then_discharge_by_falling_then_charge_by_rising_potential() -> None:
    order = path_order(STATES, CYCLES, POTS)
    assert order == [2, 4, 1, 3, 0]  # P, D -0.13, D -0.40, C 1.60, C 2.00
    assert path_labels([STATES[i] for i in order], [CYCLES[i] for i in order], [POTS[i] for i in order]) == [
        "P", "D −0.13", "D −0.40", "C 1.60", "C 2.00",
    ]  # fmt: skip


def test_two_cycles_are_ordered_cycle_by_cycle_and_the_labels_carry_the_cycle() -> None:
    states = ["charged", "discharged", "discharged", "charged", "pristine"]
    cycles = [2, 2, 1, 1, 1]
    pots = [1.8, 0.2, 0.1, 1.6, None]
    order = path_order(states, cycles, pots)
    assert order == [4, 2, 3, 1, 0]  # P, D1, C1, D2, C2
    assert path_labels([states[i] for i in order], [cycles[i] for i in order], [pots[i] for i in order]) == [
        "P", "D1 0.10", "C1 1.60", "D2 0.20", "C2 1.80",
    ]  # fmt: skip


def test_unknown_state_goes_last_and_a_missing_potential_after_the_known_ones_of_its_branch() -> None:
    states = ["unknown", "discharged", "discharged", "pristine"]
    pots = [3.0, None, 0.5, None]
    order = path_order(states, [1] * 4, pots)
    assert order == [3, 2, 1, 0]
    assert path_labels(["unknown", "discharged"], [1, 1], [0.5, None]) == ["? 0.50", "D"]


def test_format_potential() -> None:
    assert format_potential(-0.13) == "−0.13" and format_potential(1.6) == "1.60" and format_potential(None) == ""
    assert format_potential(-0.001) == "0.00"  # rounds to zero: no minus sign


@pytest.fixture()
def series(tmp_path):
    """Five scans of one phase (shuffled), with the states of the user's example; the intensity falls along the path."""
    db, svc = _service(tmp_path)
    ids = []
    for i, (state, e, area) in enumerate(
        [("charged", 2.0, 40.0), ("discharged", -0.40, 80.0), ("pristine", None, 120.0), ("charged", 1.6, 60.0), ("discharged", -0.13, 100.0)]
    ):
        sid = _add(svc, f"s{i}", [(28.44, area)], i, e if e is not None else 0.0)
        if e is None:
            svc.store.update_scan(sid, potential_V=None)
        svc.store.set_scan_state([sid], state)
        ids.append(sid)
    yield svc, ids
    db.close()


def test_phase_evolution_on_the_reaction_path_orders_labels_and_joins_across_branches(series) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    svc, ids = series
    ref = _ref(svc, "Phase A", 28.44)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [ref], 1.0, "max", x_mode="path")
    fig = out.figure
    assert fig.layout.xaxis.title.text == "Reaction path"
    assert list(fig.layout.xaxis.ticktext) == ["P", "D −0.13", "D −0.40", "C 1.60", "C 2.00"]
    main = _traces(fig, "Phase A")["main"]
    xs = [x for x in main.x if x is not None]
    assert xs == [0.0, 1.0, 2.0, 3.0, 4.0]
    ys = [y for y in main.y if y is not None]
    assert ys == pytest.approx([1.0, 100 / 120, 80 / 120, 60 / 120, 40 / 120], rel=0.15)  # follows the path, not the import order
    assert None not in list(main.y)[:-1]  # consecutive steps are joined across the branches: no break (only the closing one)
    syms = [s for s, y in zip(main.marker.symbol, main.y, strict=True) if y is not None]
    assert syms == ["square", "triangle-down", "triangle-down", "triangle-up", "triangle-up"]
    assert any("Reaction path" in n for n in out.notes)


def test_potential_axis_still_breaks_the_line_between_branches(series) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    svc, ids = series
    ref = _ref(svc, "Phase A", 28.44)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [ref], 1.0, "max", x_mode="potential")
    main = _traces(out.figure, "Phase A")["main"]
    assert None in list(main.y)  # ▲/▼ branch lines: a line never runs from a discharge point to a charge point


def test_scans_without_a_state_are_last_on_the_path_and_not_joined(series) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    svc, ids = series
    svc.store.set_scan_state([ids[0]], "unknown")  # the 2.0 V scan
    ref = _ref(svc, "Phase A", 28.44)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [ref], 1.0, "max", x_mode="path")
    assert list(out.figure.layout.xaxis.ticktext)[-1] == "? 2.00"
    assert any("no state" in n for n in out.notes)
    main = _traces(out.figure, "Phase A")["main"]
    assert list(main.y)[4] is None  # the break before the unknown scan: it is a marker only, no line reaches it


def test_peak_tracking_has_a_reaction_path_axis(series) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    svc, ids = series
    out = xr.figure_peak_track(svc, ids, ProcessingParams(), 28.44, x_mode="path")
    assert out.figure.layout.xaxis4.title.text == "Reaction path" or any(
        a.title.text == "Reaction path" for a in out.figure.select_xaxes()
    )
    assert any(list(a.ticktext or ()) == ["P", "D −0.13", "D −0.40", "C 1.60", "C 2.00"] for a in out.figure.select_xaxes())


def test_state_and_cycle_are_stored_confirmed_by_picking_and_default_to_cycle_one(series) -> None:
    svc, ids = series
    st = svc.store
    assert st.require_scan(ids[0]).cycle == 1
    assert st.set_scan_cycle([ids[0]], 2) == 1 and st.require_scan(ids[0]).cycle == 2
    with pytest.raises(Exception, match="1 or higher"):
        st.set_scan_cycle([ids[0]], 0)
    # a state read from the file name is amber; picking one confirms it
    st.apply_filename_changes([])
    scan = st.require_scan(ids[1])
    meta = dict(scan.meta)
    meta["filename_tokens"] = {"state": {"value": "discharged", "confirmed": False}}
    st._write_meta(ids[1], meta)
    assert "state" in st.require_scan(ids[1]).unconfirmed_tokens
    st.set_scan_state([ids[1]], "charged")
    assert "state" not in st.require_scan(ids[1]).unconfirmed_tokens


# --------------------------------------------------------------------------------- Part 3 (2026-11-19): the scan order selector


def test_scan_order_potential_path_acquisition_and_pristine_with_its_potential() -> None:
    from kabal.core.xrd.path import scan_order, state_missing

    states = ["charged", "discharged", "pristine", "unknown", "charged", "discharged"]
    pots = [2.10, 0.50, 1.65, 1.0, 0.50, -0.40]
    times = [50.0, 20.0, 10.0, None, 40.0, 30.0]
    cycles = [1] * 6
    assert scan_order("potential", states, cycles, pots, times) == [5, 1, 4, 3, 2, 0]
    path = scan_order("path", states, cycles, pots, times)
    assert path == [2, 1, 5, 4, 0, 3]  # P 1.65, D 0.50, D −0.40, C 0.50, C 2.10, then the unknown one
    assert path_labels([states[i] for i in path], [1] * 6, [pots[i] for i in path]) == [
        "P 1.65", "D 0.50", "D −0.40", "C 0.50", "C 2.10", "? 1.00",
    ]  # fmt: skip  (the user's example; pristine shows its potential)
    assert scan_order("acquisition", states, cycles, pots, times) == [2, 1, 5, 4, 0, 3]  # no time: last
    assert [state_missing(s) for s in ("pristine", "unknown", None)] == [False, True, True]
    with pytest.raises(ValueError, match="Unknown scan order"):
        scan_order("bogus", states, cycles, pots, times)


def test_cascade_soc_and_heatmap_follow_the_chosen_order(series) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr
    from kabal.ui.xrd_plots import AMBER_TEXT

    svc, ids = series
    prm = ProcessingParams()
    svc.store.set_scan_state([ids[0]], "unknown")  # the 2.0 V scan: amber, last on the path
    # cascade: labels beside the traces; 2026-11-20: the path reads from the TOP down (the annotations are drawn bottom first)
    out = xr.figure_cascade(svc, ids, prm, order="path")
    labels = [a.text for a in out.figure.layout.annotations if a.name == "kabal-cascade-label"][::-1]
    assert [t.split(" · ")[0] for t in labels] == ["P", "D −0.13", "D −0.40", "C 1.60", "? 2.00"]
    amber = [a.font.color for a in out.figure.layout.annotations if a.name == "kabal-cascade-label"][::-1]
    assert amber[-1] == AMBER_TEXT and amber[0] != AMBER_TEXT
    assert any("no state" in n for n in out.notes)
    pot = xr.figure_cascade(svc, ids, prm, order="potential")
    assert next(a.text.split(" · ")[0] for a in pot.figure.layout.annotations if a.name == "kabal-cascade-label") != "P"
    # heatmap: every scan is a row in path order (top down), labelled ticks, amber for the missing state
    hm = xr.figure_heatmap(svc, ids, prm, norm={"normalise": "max"}, order="path")
    tick = list(hm.figure.layout.yaxis.ticktext)[::-1]
    assert [t.split(" · ")[0] for t in tick[:4]] == ["P", "D −0.13", "D −0.40", "C 1.60"] and AMBER_TEXT in tick[4]
    assert hm.figure.layout.yaxis.title.text == "Reaction path"
    assert len(hm.figure.data[0].y) == 5  # the pristine scan without a potential is a row too
    hm_pot = xr.figure_heatmap(svc, ids, prm, norm={"normalise": "max"}, order="potential")
    assert "Potential" in hm_pot.figure.layout.yaxis.title.text and len(hm_pot.figure.data[0].y) == 4  # no potential: left out
    # state of charge: stacked in path order (top down), its own axis for the labels
    soc = xr.figure_soc(svc, ids, prm, order="path")
    ys = [a for a in soc.figure.select_yaxes() if a.ticktext]
    assert ys and [t.split("<")[0] for t in ys[0].ticktext][::-1][:4] == ["P", "D −0.13", "D −0.40", "C 1.60"]
    assert any("own axis" in n for n in soc.notes)
    acq = xr.figure_cascade(svc, ids, prm, order="acquisition")
    assert [a.text.split(" · ")[0] for a in acq.figure.layout.annotations if a.name == "kabal-cascade-label"][-1] == "#1"


# ------------------------------------------------------------------- 2026-11-20: top-down reaction path and the y-axis labels


def test_potential_labels_text() -> None:
    from kabal.core.xrd.path import potential_labels

    states = ["pristine", "discharged", "discharged", "charged", "unknown", "unknown"]
    pots = [1.65, 0.50, -0.13, 1.65, 0.80, None]
    assert potential_labels(states, [1] * 6, pots) == ["Pristine", "D 0.50 V", "D −0.13 V", "C 1.65 V", "? 0.80 V", "?"]
    two = potential_labels(["discharged", "charged"], [1, 2], [0.5, 1.65])
    assert two == ["D1 0.50 V", "C2 1.65 V"]


def test_the_users_example_order_top_to_bottom() -> None:
    from kabal.core.xrd.path import path_order, potential_labels

    states = ["charged", "discharged", "pristine", "charged", "discharged", "charged", "discharged", "unknown"]
    pots = [1.65, -0.13, 2.0, 0.80, 0.50, 2.10, -0.40, 1.0]
    for direction, expected in (
        ("discharge_first", ["Pristine", "D 0.50 V", "D −0.13 V", "D −0.40 V", "C 0.80 V", "C 1.65 V", "C 2.10 V", "? 1.00 V"]),
        ("charge_first", ["Pristine", "C 0.80 V", "C 1.65 V", "C 2.10 V", "D 0.50 V", "D −0.13 V", "D −0.40 V", "? 1.00 V"]),
    ):
        order = path_order(states, [1] * 8, pots, direction)
        assert potential_labels([states[i] for i in order], [1] * 8, [pots[i] for i in order]) == expected


def _top_down_ticks(axis) -> list[str]:
    """The tick texts of a y axis from the top down (highest tick value first), amber spans stripped."""
    import re

    pairs = sorted(zip(axis.tickvals, axis.ticktext, strict=True), key=lambda p: -p[0])
    return [re.sub("<[^>]+>", "", t) for _v, t in pairs]


def test_y_label_modes_in_the_cascade_soc_and_heatmap(series) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr
    from kabal.ui.xrd_plots import AMBER_TEXT

    svc, ids = series  # charged 2.0, discharged -0.40, pristine, charged 1.6, discharged -0.13
    prm = ProcessingParams()
    svc.store.set_scan_state([ids[0]], "unknown")
    names = {sid: svc.store.require_scan(sid).name for sid in ids}
    expected = ["Pristine", "D −0.13 V", "D −0.40 V", "C 1.60 V", "? 2.00 V"]
    # cascade, potential labels: one tick per trace at its baseline, no numeric scale, the names stay on the right
    cas = xr.figure_cascade(svc, ids, prm, order="path", y_labels="potential")
    y = cas.figure.layout.yaxis
    assert y.tickmode == "array" and _top_down_ticks(y) == expected
    assert AMBER_TEXT in next(t for v, t in zip(y.tickvals, y.ticktext, strict=True) if v == min(y.tickvals))  # the unknown one, last
    side = [a.text for a in cas.figure.layout.annotations if a.name == "kabal-cascade-label"]
    assert set(side) <= set(names.values()) and len(side) == 5  # the names only, no "D 0.50 ·" prefix
    assert y.title.text == "Reaction path"
    # the ticks sit at the traces' baselines: the top tick belongs to the trace drawn highest
    lines = [t for t in cas.figure.data if t.mode == "lines"]
    top_trace = max(lines, key=lambda t: float(min(t.y)))
    assert top_trace.name == names[ids[2]]  # the pristine scan
    # sample name: the names as ticks, nothing on the right
    by_name = xr.figure_cascade(svc, ids, prm, order="path", y_labels="name")
    assert _top_down_ticks(by_name.figure.layout.yaxis)[0] == names[ids[2]]
    assert not [a for a in by_name.figure.layout.annotations if a.name == "kabal-cascade-label"]
    # relative intensity: the scale as before (no tick array)
    rel = xr.figure_cascade(svc, ids, prm, order="path", y_labels="intensity")
    assert rel.figure.layout.yaxis.tickmode != "array" and "offset" in rel.figure.layout.yaxis.title.text
    # the heatmap rows and the ordered state-of-charge stack follow the same order and labels
    hm = xr.figure_heatmap(svc, ids, prm, norm={"normalise": "max"}, order="path", y_labels="potential")
    assert _top_down_ticks(hm.figure.layout.yaxis) == expected
    soc = xr.figure_soc(svc, ids, prm, order="path", y_labels="potential")
    soc_y = next(a for a in soc.figure.select_yaxes() if a.ticktext)
    assert _top_down_ticks(soc_y) == expected
    soc_n = xr.figure_soc(svc, ids, prm, order="path", y_labels="name")
    assert _top_down_ticks(next(a for a in soc_n.figure.select_yaxes() if a.ticktext))[0] == names[ids[2]]
    assert not [a for a in soc_n.figure.layout.annotations if a.name == "kabal-soc-label"]



def test_cascade_and_heatmap_rows_take_typed_sample_labels(series) -> None:
    """2026-11-21 (second round): the cascade's and the heatmap's scan ticks are a sample axis: a label typed in Style ▸ Titles & labels
    replaces that scan's tick (screen and exports); the XRD panel's own label choice stays the mode; the Style mode does not override it."""
    import plotly.graph_objects as go

    from kabal.core import plot_text as ptx
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import app_style
    from kabal.ui import xrd_render as xr
    from kabal.ui.app_style import AppStyle, PlotLook

    svc, ids = series
    prm = ProcessingParams()
    names = {sid: svc.store.require_scan(sid).name for sid in ids}
    for fig in (
        xr.figure_cascade(svc, ids, prm, order="path", y_labels="potential").figure,
        xr.figure_heatmap(svc, ids, prm, norm={"normalise": "max"}, order="path", y_labels="potential").figure,
    ):
        assert ptx.fixed_mode(fig.layout.meta) == "state_potential"
        assert ptx.sample_rows(fig.layout.meta)[0] == (ids[2], "Pristine")  # the fields read top down, as the plot
        before = _top_down_ticks(fig.layout.yaxis)
        assert before[0] == "Pristine"
        look = PlotLook.of(text={"sample_labels": {ids[2]: "Fresh electrode"}, "label_mode": "display_name"})
        out = app_style.restyle(go.Figure(fig), AppStyle(), None, look)
        after = _top_down_ticks(out.layout.yaxis)
        assert after[0] == "Fresh electrode" and after[1:] == before[1:]  # the panel's mode (State + potential) is kept
    by_name = xr.figure_cascade(svc, ids, prm, order="path", y_labels="name").figure
    assert ptx.fixed_mode(by_name.layout.meta) == "display_name"
    out = app_style.restyle(go.Figure(by_name), AppStyle(), None, PlotLook.of(text={}))
    first = _top_down_ticks(out.layout.yaxis)[0]
    assert first == ptx._cut(names[ids[2]], 16) and len(first) <= 16  # the name, cut to the XRD tick length
