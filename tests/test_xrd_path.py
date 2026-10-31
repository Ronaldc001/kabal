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
