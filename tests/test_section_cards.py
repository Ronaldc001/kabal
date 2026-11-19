"""UX round 3 (non-visual): the collapsible-card pattern on the cycling, EIS, DRT and Compare side panels.

One shared component (``ui/section_card.py``): ▸ / ▾ title, a one-line summary while collapsed, the open state remembered per session,
one relevant card open by default."""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.compare_view import CompareView
from kabal.ui.expanded_panel import CyclingControls
from kabal.ui.section_card import SectionCard


class _Host:
    """The state the cycling controls read and write (see ``CyclingHost``)."""

    cycle_mode = "All"
    current_single_cycle = 1
    max_available_cycle = 5
    pick_cycle_spec = ""
    direction_mode = "Discharge"
    capacity_mode = "nominal"
    show_grid = False
    show_dqdv_peaks = False
    dqdv_peak_prominence = 0.05
    dqdv_max_peaks = 3
    show_ce = True
    ce_autoscale = False
    ce_range_min = 80.0
    ce_range_max = 102.0
    show_incomplete_cycles = False
    show_earlier_cycles = False
    connect_steps = False
    current_format = "auto"
    retention_ref_cycle = 1
    retention_basis = "discharge"
    delta_v_mv = 1.0
    smoothing_window_mv = 11.0
    savgol_order = 3
    min_available_cycle = 1
    rate_selected_keys: list[str] = []  # noqa: RUF012 - Phase 12b Current section (no steps: hidden)
    rate_match_by = "c_rate"
    rate_color_by = "cycle"

    def controls_locked(self) -> bool:
        return False


def test_cycling_controls_are_cards_with_cycles_open_and_a_summary_for_the_rest() -> None:
    c = CyclingControls(_Host(), lambda _k: None, lambda *_a: None)
    cards = [s for s in c.box.objects if isinstance(s, SectionCard)]
    assert len(cards) == len(c.box.objects) == 9  # every section of the panel is a card (Current: Phase 12b)
    assert c.cycles_section.is_open and not any(s.is_open for s in cards if s is not c.cycles_section)
    c.direction_section.refresh_summary()
    assert "Discharge" in c.direction_section.summary_pane.object
    c.units_section.refresh_summary()
    assert "mAh" in c.units_section.summary_pane.object
    c.set_kind("capacity_ce")
    assert c.headers() == ["Cycles", "Direction", "Units", "Plot Options", "Capacity & CE"]
    c.ce_box.refresh_summary()
    assert "CE" in c.ce_box.summary_pane.object


def test_a_card_remembers_its_state_and_the_summary_follows_the_values() -> None:
    host = _Host()
    c = CyclingControls(host, lambda _k: None, lambda *_a: None)
    c.cycles_section.toggle(False)
    assert "All cycles" in c.cycles_section.summary_pane.object
    c.cycle_mode_btn.value = "One"
    assert "Cycle 1 of 5" in c.cycles_section.summary_pane.object
    again = CyclingControls(
        _Host(), lambda _k: None, lambda *_a: None
    )  # another panel of the same session: same remembered state
    assert not again.cycles_section.is_open


@pytest.fixture()
def compare(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "cards.batdb")
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    view = CompareView(catalog=cat)
    yield view
    db.close()


def test_compare_plot_card_starts_open_and_folds_after_every_choice_even_the_same_one(compare: CompareView) -> None:
    card = compare._plot_card
    assert card.is_open and card.title == "Plot: Profile"  # open on the first visit
    compare._plot_buttons.value = "dQ/dV"  # the user chooses another plot
    assert compare.active_one_plot_type == "dQ/dV"
    assert not card.is_open and card.title == "Plot: dQ/dV"
    assert "Shape 4:3" in card.summary_pane.object
    card.toggle(True)
    compare._plot_click.same_click += 1  # the browser saw a click on the button that was already selected
    assert not card.is_open
    exp = compare._experiments_card
    assert exp.title == "Experiments (0)" and not exp.is_open


def test_compare_eis_options_start_folded_so_one_card_is_open(compare: CompareView) -> None:
    assert not compare._eis_opts.nyquist_box.is_open and not compare._eis_opts.bode_box.is_open
    assert compare._cycling.cycles_section.is_open
    assert compare._spectra_filter.box.title == "Spectra" and not compare._spectra_filter.box.is_open
