"""Round 1123c, follow-ups of the separate charge / discharge cycle selection (1123b):

a. the Experiment view's top bar shows the Separate state as a chip ("Cycles: separate (C 2 · D 1)") that opens the Cycles card;
b. the branch selection is saved with the other view settings and restored after a restart;
c. a branch asked for that exists but draws nothing gets a note ("Cycle 3 · charge: no points inside the potential window …"), in
   Separate mode and, when a potential window is set, in "Same for both" too.

Written in round 1123c, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123c_tonight.txt``)."""

from __future__ import annotations

import os
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis import branch_cycles as bc
from kabal.core.analysis.branch_cycles import BranchSelection
from kabal.core.model import CYCLE_COL, VOLTAGE_COL
from tests.test_branch_cycles import _Catalog, _cell

DATA_DIR = Path(__file__).parent / "data"
SAMPLE = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"


def _split_cell() -> pd.DataFrame:
    """The synthetic cell of ``test_branch_cycles`` (cycles 1–3, cycle 3 without its charge) with every discharge moved 0.6 V down:
    discharge 0.45–1.35 V, charge 1.05–1.95 V. A window from 1.5 V keeps part of every charge and none of the discharges."""
    df = _cell()
    from kabal.core.model import STEP_TYPE_COL

    dis = df[STEP_TYPE_COL].astype(str).str.contains("discharge")
    df.loc[dis, VOLTAGE_COL] = df.loc[dis, VOLTAGE_COL] - 0.6
    return df


# ------------------------------------------------------------------------------------------------------------------- core


def test_chip_text() -> None:
    assert bc.chip_text(BranchSelection()) == ""
    assert bc.chip_text(BranchSelection("separate", "2", "1")) == "Cycles: separate (C 2 · D 1)"
    assert bc.chip_text(BranchSelection("separate", "", "1, 3-5")) == "Cycles: separate (C – · D 1, 3-5)"
    long = bc.chip_text(BranchSelection("separate", "1, 2, 3, 4, 5, 6, 7", "1"))
    assert "C 1, 2, 3, 4,…" in long and long.endswith("· D 1)")


def test_settings_default_to_same_for_both() -> None:
    assert bc.from_settings(None) == BranchSelection()
    assert bc.from_settings({"mode": "bogus"}) == BranchSelection()
    assert bc.from_settings({"mode": "separate", "charge": " 2 ", "discharge": "1"}) == BranchSelection(
        "separate", "2", "1"
    )


def test_branch_points_count_the_points_inside_the_window() -> None:
    df = _split_cell()
    every = bc.branch_points(df)
    assert set(every) == {(1, "discharge"), (1, "charge"), (2, "discharge"), (2, "charge"), (3, "discharge")}
    assert all(n > 0 for n in every.values())
    inside = bc.branch_points(df, 1.5, 2.8)
    assert all(inside[(c, "discharge")] == 0 for c in (1, 2, 3))
    assert all(0 < inside[(c, "charge")] < every[(c, "charge")] for c in (1, 2))


def test_expected_branches_same_for_both_and_separate() -> None:
    presence = bc.branch_presence(_cell())
    assert bc.expected_branches(None, ("charge",), presence) == [(1, "charge"), (2, "charge")]
    assert bc.expected_branches([2, 3], ("charge", "discharge"), presence) == [
        (2, "charge"),
        (2, "discharge"),
        (3, "discharge"),
    ]
    by = {"charge": [2, 3], "discharge": [1]}
    assert bc.expected_branches(None, (), presence, by) == [
        (2, "charge"),
        (1, "discharge"),
    ]  # cycle 3 has no charge: not expected


def test_cycle_ranges() -> None:
    assert bc.cycle_ranges([1, 2, 3, 5, 7, 8]) == "1–3, 5, 7–8"
    assert bc.cycle_ranges([4]) == "4" and bc.cycle_ranges([]) == ""


def test_the_notes_name_the_branch_and_the_window() -> None:
    expected = [(3, "charge")]
    assert bc.empty_branch_notes(expected, {(3, "charge"): 0}, "1.50–2.80 V") == [
        "Cycle 3 · charge: no points inside the potential window 1.50–2.80 V"
    ]
    assert bc.empty_branch_notes(expected, {(3, "charge"): 40}, "1.50–2.80 V") == []  # it has points: it is drawn
    assert bc.empty_branch_notes(expected, {}, "") == []  # no window: never "outside the window"
    # several cycles, one line; a name in front with several experiments
    many = [(1, "discharge"), (2, "discharge"), (3, "discharge"), (5, "discharge")]
    assert bc.empty_branch_notes(many, {}, "≥ 1.50 V", name="B21 · ZQ6") == [
        "B21 · ZQ6: Cycles 1–3, 5 · discharge: no points inside the potential window ≥ 1.50 V"
    ]
    # dQ/dV: points inside but no curve
    assert bc.empty_branch_notes(expected, {(3, "charge"): 4}, "", drawn=[]) == [
        "Cycle 3 · charge: too few points for dQ/dV"
    ]
    assert bc.empty_branch_notes(expected, {(3, "charge"): 4}, "", drawn=[(3, "charge")]) == []


# ------------------------------------------------------------------------------------------------ shared render (Compare / Dashboard)


def _inputs(branches: BranchSelection, window: tuple[float | None, float | None] | None) -> object:
    from kabal.ui.cycling_render import CyclingInputs

    return CyclingInputs(
        direction="Both", parts=("profile", "dqdv"), delta_v_mV=5.0, branches=branches, potential_window=window
    )


def test_separate_a_picked_branch_outside_the_window_gets_a_note() -> None:
    from kabal.ui.cycling_render import plot_note_lines, prepare_cycling_data

    cat = _Catalog({"EXP-1": _split_cell()})
    data = prepare_cycling_data(cat, ["EXP-1"], _inputs(BranchSelection("separate", "2", "1"), (1.5, 2.8)))  # type: ignore[arg-type]
    for kind in ("profile", "dqdv"):
        lines = plot_note_lines(data, kind)
        assert "Cycle 1 · discharge: no points inside the potential window 1.50–2.80 V vs reference" in lines, lines
        assert not [ln for ln in lines if "charge:" in ln and "discharge" not in ln]  # the charge of cycle 2 is drawn
    assert sorted((t.cycle, t.direction) for t in data.profile_traces if len(t.voltage_V)) == [(2, "charge")]


def test_same_for_both_with_a_window_notes_every_branch_left_out_in_one_line() -> None:
    from kabal.ui.cycling_render import plot_note_lines, prepare_cycling_data

    cat = _Catalog({"EXP-1": _split_cell()})
    data = prepare_cycling_data(cat, ["EXP-1"], _inputs(BranchSelection(), (1.5, 2.8)))  # type: ignore[arg-type]
    lines = plot_note_lines(data, "profile")
    assert "Cycles 1–3 · discharge: no points inside the potential window 1.50–2.80 V vs reference" in lines, lines
    # no window: nothing to say
    plain = prepare_cycling_data(cat, ["EXP-1"], _inputs(BranchSelection(), None))  # type: ignore[arg-type]
    assert plain.empty_notes == {}


def test_two_experiments_name_their_cell() -> None:
    from kabal.ui.cycling_render import prepare_cycling_data

    cat = _Catalog({"EXP-1": _split_cell(), "EXP-2": _cell()})
    data = prepare_cycling_data(cat, ["EXP-1", "EXP-2"], _inputs(BranchSelection("separate", "2", "1"), (1.5, 2.8)))  # type: ignore[arg-type]
    notes = data.empty_notes["profile"]
    assert len(notes) == 1 and notes[0].endswith(
        ": Cycle 1 · discharge: no points inside the potential window 1.50–2.80 V vs reference"
    )


def test_a_dashboard_panel_with_nothing_drawn_says_why() -> None:
    from dataclasses import replace

    from kabal.core import plotspec as ps
    from kabal.ui import panel_render

    spec = ps.default_spec("profile", [ps.ExperimentRef("EXP-1", "Cell EXP-1")])
    spec = replace(spec, analysis={**spec.analysis, "branches": bc.to_dict(BranchSelection("separate", "", "1")),
                                   "potential_window": {"low": 1.5, "high": 2.8, "scale": "reference"}})  # fmt: skip
    cat = _Catalog({"EXP-1": _split_cell()})
    inputs = panel_render.cycling_inputs_from_spec(spec, cat, ["EXP-1"])  # type: ignore[arg-type]
    from kabal.ui.cycling_render import prepare_cycling_data

    data = prepare_cycling_data(cat, ["EXP-1"], inputs)  # type: ignore[arg-type]
    assert not [t for t in data.profile_traces if len(t.voltage_V)]
    assert data.empty_notes["profile"] == [
        "Cycle 1 · discharge: no points inside the potential window 1.50–2.80 V vs reference"
    ]


# ------------------------------------------------------------------------------------------------------ Experiment view (real file)

real = pytest.mark.skipif(not SAMPLE.exists(), reason="sample cycling file missing")


@pytest.fixture
def session_file(tmp_path: Path):
    path = tmp_path / "session.json"
    old = os.environ.get("KABAL_SESSION_FILE")
    os.environ["KABAL_SESSION_FILE"] = str(path)
    yield path
    if old is not None:
        os.environ["KABAL_SESSION_FILE"] = old
    else:
        os.environ.pop("KABAL_SESSION_FILE", None)


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, str]:
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.service import ImportService

    db_path = tmp_path / "branches_1123c.batdb"
    db = ProjectDatabase.create_new(db_path)
    ImportService(db).import_files([SAMPLE])
    exp_id = CatalogManager(db).list_experiments()[0]["experiment_id"]
    db.close()
    return db_path, exp_id


def _open(db_path: Path, exp_id: str):
    from kabal.ui.app import KabalApp

    app = KabalApp(initial_db_path=db_path)
    app.sidebar.set_active_experiment(exp_id)
    app._on_item_inspected(exp_id, "experiment")
    return app


def _separate(ev, charge: str, discharge: str) -> None:
    c = ev._cycling
    c.branch_btn.value = "Separate"
    c.branch_charge_input.value = charge
    c.branch_discharge_input.value = discharge


@real
def test_the_top_bar_chip_shows_separate_and_opens_the_cycles_card(project, session_file) -> None:
    db_path, exp_id = project
    ev = _open(db_path, exp_id).experiment_view
    assert not ev._branch_chip.visible  # Same for both: no chip
    ev._expand_plot("dqdv", "dQ/dV")
    _separate(ev, "2", "1")
    assert ev.branch_mode == "separate"
    assert ev._branch_chip.visible and ev._branch_chip.name == "Cycles: separate (C 2 · D 1)"
    ev.collapse_expanded_plot()
    ev._cycling.cycles_section.toggle(False)
    ev._branch_chip.clicks += 1  # the chip opens the expanded dQ/dV with its Cycles card open
    assert ev.expanded_plot_key == "dqdv" and ev._cycling.cycles_section.is_open
    ev._cycling.branch_btn.value = "Same for both"
    assert not ev._branch_chip.visible


@real
def test_the_branch_selection_survives_a_restart(project, session_file) -> None:
    from kabal.storage.session import load_session_state
    from kabal.ui.app import KabalApp

    db_path, exp_id = project
    app1 = _open(db_path, exp_id)
    ev = app1.experiment_view
    ev._expand_plot("dqdv", "dQ/dV")
    _separate(ev, "2", "1")
    saved = load_session_state(session_file)
    assert saved["view_settings"]["branches"] == {"mode": "separate", "charge": "2", "discharge": "1"}
    ev.collapse_expanded_plot()
    if app1.db:
        app1.db.close()

    app2 = KabalApp(initial_db_path=None)  # a new session: restored from the session file
    ev2 = app2.experiment_view
    assert (ev2.branch_mode, ev2.branch_charge, ev2.branch_discharge) == ("separate", "2", "1")
    assert ev2._branch_chip.visible and ev2._branch_chip.name == "Cycles: separate (C 2 · D 1)"
    assert ev2._cycling.branch_btn.value == "Separate" and ev2._cycling.branch_charge_input.value == "2"


def test_an_old_session_without_branches_opens_as_same_for_both() -> None:
    from kabal.ui.experiment_view import ExperimentView

    view = ExperimentView(catalog=None)
    view.restore_view_settings({"cycle_mode": "All", "direction_mode": "Both"})
    assert view.branch_mode == "same" and not view._branch_chip.visible
    view.restore_view_settings({"branches": {"mode": "separate", "charge": "", "discharge": "1"}})
    assert view.branch_mode == "separate" and view._branch_chip.name == "Cycles: separate (C – · D 1)"


@real
def test_the_experiment_view_notes_a_branch_outside_the_window(project, session_file) -> None:
    db_path, exp_id = project
    ev = _open(db_path, exp_id).experiment_view
    df = ev.catalog.get_experiment_timeseries(exp_id)
    top = float(np.nanmax(df[VOLTAGE_COL].to_numpy(dtype=float)))
    cycles = sorted({int(c) for c in df[CYCLE_COL].dropna() if c > 0})
    assert len(cycles) >= 2
    ev.branch_mode, ev.branch_charge, ev.branch_discharge = "separate", str(cycles[1]), str(cycles[0])
    ev.potential_window_low, ev.potential_window_high, ev.potential_window_scale = (
        round(top + 1.0, 2),
        None,
        "reference",
    )
    ev._rerender_active_plots()
    for key in ("profiles", "dqdv"):
        text = " ".join(ev._plot_note_lines(key))
        assert f"Cycle {cycles[0]} · discharge: no points inside the potential window ≥ {top + 1.0:.2f} V" in text, text
        assert f"Cycle {cycles[1]} · charge: no points inside the potential window" in text, text
    # Same for both: every branch is outside, one line per direction
    ev.branch_mode = "same"
    ev._rerender_active_plots()
    lines = ev._plot_note_lines("profiles")
    assert [ln for ln in lines if re.match(r"Cycles? [\d–, ]+ · (charge|discharge): no points inside", ln)], lines
