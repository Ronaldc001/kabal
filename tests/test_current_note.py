"""The current as a muted note in the footer of the cycling plots (2026-11-06): ``Current: 2 µA · C/150`` /
``Currents: 2, 5, 10, 20 µA (C/150–C/14)``. Never inside a plot. Experiment cards and Analyze, Compare (one line per cell), dashboard panels.

Wording on synthetic steps with known answers; the views on the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; those tests are
skipped when absent). 1C = LFP 170 mAh/g (composition dictionary) × 2.0 mg (the mass in the file name).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.analysis.rate import RateStep, current_note

UA = 1e-6


def _step(index: int, current_A: float, *, programmed: float | None = None, c_rate: float | None = None) -> RateStep:
    return RateStep(index=index, start_cycle=index, end_cycle=index, current_A=current_A, charge_A=current_A, discharge_A=current_A,
                    programmed_A=programmed, c_rate=c_rate)  # fmt: skip


# ------------------------------------------------------------------------------------------------------------------------ wording


def test_one_current_with_and_without_1c() -> None:
    assert current_note([_step(1, 2.003 * UA, programmed=2 * UA, c_rate=2 / 289.0)]) == "Current: 2 µA · C/150"  # 1 / (2 / 289) = 144.5 -> 2 significant figures, half up
    assert current_note([_step(1, 2 * UA, programmed=2 * UA)]) == "Current: 2 µA"  # 1C unknown: no C-rate


def test_several_steps_list_the_currents_once_with_one_unit_and_the_c_rate_range() -> None:
    steps = [_step(1, 2 * UA, programmed=2 * UA, c_rate=1 / 150), _step(2, 5 * UA, programmed=5 * UA, c_rate=1 / 58),
             _step(3, 10 * UA, programmed=10 * UA, c_rate=1 / 29), _step(4, 20 * UA, programmed=20 * UA, c_rate=1 / 14)]  # fmt: skip
    assert current_note(steps) == "Currents: 2, 5, 10, 20 µA (C/150–C/14)"
    # a recovery step at the first current does not repeat it; the order is the step order
    again = [*steps, _step(5, 2 * UA, programmed=2 * UA, c_rate=1 / 150)]
    assert current_note(again) == "Currents: 2, 5, 10, 20 µA (C/150–C/14)"


def test_mixed_units_are_written_in_full_and_a_single_c_rate_is_not_a_range() -> None:
    steps = [_step(1, 500 * UA, programmed=500 * UA, c_rate=0.5), _step(2, 1.5e-3, programmed=1.5e-3, c_rate=0.5)]
    assert current_note(steps) == "Currents: 500 µA, 1.5 mA (C/2)"
    assert current_note([_step(1, 2 * UA, programmed=2 * UA), _step(2, 5 * UA, programmed=5 * UA)]) == "Currents: 2, 5 µA"


def test_programmed_current_when_known_else_the_measured_median_to_two_figures() -> None:
    # programmed 5 µA wins over the measured 5.012 µA; without a protocol the measured median is rounded to 2 significant figures
    assert current_note([_step(1, 5.012 * UA, programmed=5 * UA)]) == "Current: 5 µA"
    assert current_note([_step(1, 5.012 * UA)]) == "Current: 5 µA"
    assert current_note([_step(1, 4.96 * UA)]) == "Current: 5 µA"
    assert current_note([_step(1, 12.4 * UA)]) == "Current: 12 µA"


def test_no_step_no_note() -> None:
    assert current_note([]) == ""
    assert current_note([_step(1, 0.0)]) == ""


# -------------------------------------------------------------------------------------------------------------- real rate cell

DATA = Path(__file__).parent / "data" / "rate_bcd"
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"
real = pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/")
XCL08 = Path("tests/data") / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr"

ALL_STEPS = "Currents: 2, 5, 10, 20, 1 µA (C/340–C/17)"  # step order: the post-rate step (1 µA) is the last one


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory):
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.service import ImportService

    if not (DATA / f"{ROOT}.mps").is_file():
        pytest.skip("real rate files not in tests/data/rate_bcd/")
    db = ProjectDatabase.create_new(tmp_path_factory.mktemp("current_note") / "note.batdb")
    try:
        catalog = CatalogManager(db)
        files = sorted(p for p in DATA.iterdir() if p.is_file())
        res = ImportService(db, catalog).import_files(files, skip_format_duplicates=True)
        rate_id = res.imported_experiment_ids[0]
        other_id = None
        if XCL08.is_file():
            res2 = ImportService(db, catalog).import_files([XCL08], skip_format_duplicates=True)
            other_id = res2.imported_experiment_ids[0] if res2.imported_experiment_ids else None
        for exp_id in [rate_id, *([other_id] if other_id else [])]:
            catalog.rebuild_experiment_merged_dataset(exp_id)
        catalog.set_composition_capacities({"LFP": 170.0})
        yield catalog, rate_id, other_id
    finally:
        db.close()


def _lines(view) -> dict[str, str]:
    import re

    return {k: re.sub(r"<[^>]+>", "", str(p.object)) for k, p in view._card_current_lines.items()}


@real
def test_experiment_cards_and_analyze_name_the_current_in_the_footer(project) -> None:
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    assert set(view._card_current_lines) == {"profiles", "dqdv", "efficiency", "retention"}  # not on the Rate capability card
    assert _lines(view) == dict.fromkeys(view._card_current_lines, ALL_STEPS)
    # the note is a line of the footer, never part of a figure
    for fig in (view._profiles_pane.object, view._dqdv_pane.object, view._efficiency_pane.object, view._retention_pane.object):
        assert "Current" not in str(fig.to_json())
    # one step selected: its own current and C-rate
    chips = view._current_bar.chips
    chips.value = [chips.options["5 µA · C/68"]]
    assert set(_lines(view).values()) == {"Current: 5 µA · C/68"}
    chips.value = [chips.options["2 µA · C/170"], chips.options["5 µA · C/68"], chips.options["10 µA · C/34"], chips.options["20 µA · C/17"]]
    assert set(_lines(view).values()) == {"Currents: 2, 5, 10, 20 µA (C/170–C/17)"}
    # the Analyze view of a card shows the same note under its plot; the rate card has none
    view._expand_plot("profiles", "Voltage profile")
    assert view._expanded_current_note.visible and "Currents: 2, 5, 10, 20 µA (C/170–C/17)" in view._expanded_current_note.object
    view.collapse_expanded_plot()
    assert not view._expanded_current_note.visible
    view._expand_plot("rate", "Rate capability")
    assert not view._expanded_current_note.visible
    view.collapse_expanded_plot()


@real
def test_the_current_label_format_selector_changes_the_note_and_the_earlier_cycles_box_the_host(project) -> None:
    """2026-11-19: Plot Options > Current label format (all cycling plots, notes and legends) and "Show earlier cycles" (off by default)."""
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    sel = view._cycling.current_format_select
    assert sel.value == "auto" and view.current_format == "auto" and view.show_earlier_cycles is False
    assert "density" not in sel.options.values() or catalog.get_experiment(rate_id).get("area_cm2")  # needs the electrode area
    sel.value = "c_fraction"
    assert view.current_format == "c_fraction"
    assert set(_lines(view).values()) == {"Currents: C/170, C/68, C/34, C/17, C/340"}
    sel.value = "c_decimal"
    assert set(_lines(view).values()) == {"Currents: 0.0059C, 0.015C, 0.029C, 0.059C, 0.0029C"}  # 1 / (C/170) = 0.0059 ... 2 significant figures (active mass 2.0 mg in the file name)
    sel.value = "current"
    assert set(_lines(view).values()) == {"Currents: 2 µA, 5 µA, 10 µA, 20 µA, 1 µA"}
    view._cycling.earlier_chk.value = True
    assert view.show_earlier_cycles is True and view._cycling.ret_earlier_chk.value is True  # the two boxes stay together


@real
def test_compare_has_one_line_per_cell(project) -> None:
    from kabal.ui.compare_view import CompareView

    catalog, rate_id, other_id = project
    if other_id is None:
        pytest.skip("second sample file not present")
    view = CompareView(catalog=catalog)
    view.set_selected_experiments([rate_id])
    view.refresh()
    assert view._current_note_lines == [ALL_STEPS]  # one cell: the bare line
    assert view._current_note_pane.visible and "kabal-current-note" in view._current_note_pane.object
    view.set_selected_experiments([rate_id, other_id])
    view.refresh()
    lines = view._current_note_lines
    assert len(lines) == 2 and lines[0].endswith(ALL_STEPS) and " — " in lines[0]
    assert lines[1].split(" — ", 1)[1].startswith("Current: ")  # the other cell runs at one current
    assert lines[0].split(" — ", 1)[0] != lines[1].split(" — ", 1)[0]  # named by cell
    view.set_selected_experiments([rate_id])
    view.refresh()
    view.active_one_plot_type = "Nyquist"
    view._update_current_note()
    assert not view._current_note_pane.visible  # EIS plots have no current note


@real
def test_dashboard_panels_carry_the_note_too(project) -> None:
    from kabal.core import plotspec as ps
    from kabal.ui import panel_render
    from kabal.ui.dashboard_view import _footnotes_html

    catalog, rate_id, _other = project
    for kind in ("profile", "dqdv", "capacity_ce", "retention"):
        spec = ps.default_spec(kind, [rate_id])
        res = panel_render.render_spec(spec, catalog)
        assert res.figure is not None and res.footnotes[0] == ALL_STEPS, (kind, res.footnotes, res.message)
        if kind == "retention":  # 2026-11-17: the reference cycle of each experiment follows (and > 110 % is a warning)
            assert len(res.footnotes) == 2 and "retention vs cycle 1" in res.footnotes[1]
            assert all("check the reference cycle" in n for n in res.notes)
        elif kind in ("profile", "dqdv"):  # 2026-12-01: Cycles = All draws 20 of the cell's 31 cycles by default, and says so
            assert res.footnotes == [ALL_STEPS, "showing 20 of 31 cycles · Show all in the Cycles options."] and res.notes == []
        else:
            assert res.footnotes == [ALL_STEPS] and res.notes == []  # it is information, not a warning
    # a saved Current selection is what the note names
    spec = ps.default_spec("capacity_ce", [rate_id])
    keys = ps.to_dict(spec)["analysis"]["rate"]
    assert keys["steps"] == []
    html_text = _footnotes_html(res.footnotes)
    assert "kabal-dash-footnote" in html_text and "#5b5e64" in html_text  # muted, not the amber of a warning
    # the Rate capability panel is about every current: no footnote
    assert panel_render.render_spec(ps.default_spec("rate_summary", [rate_id]), catalog).footnotes == []
