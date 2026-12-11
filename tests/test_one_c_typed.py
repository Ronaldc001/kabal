"""2026-11-19: the "1C = [ ] mA" field of the plot options: a typed 1C is the EXPERIMENT's manual 1C (every plot uses it); typed >
composition dictionary (capacity x active mass) > missing; the source is shown; Compare has one row per experiment.
The views run on the user's real rate cell (``tests/data/rate_bcd/``, git-ignored; skipped when absent). 1C = LFP 170 mAh/g x 2.0 mg."""

from __future__ import annotations

import re

import pytest

from kabal.core.analysis.rate import OneC, RateSettings, apply_typed_one_c, one_c_source_text
from kabal.ui.one_c_controls import parse_one_c
from tests.test_current_note import ALL_STEPS, project, real  # noqa: F401  (the real-cell fixture)


def test_precedence_typed_over_dictionary_and_the_other_fields_stay() -> None:
    base = OneC(2.89e-4, 170.0, 0.0017, "composition", "CAM", "sheet")
    typed = apply_typed_one_c(base, 0.5)
    assert typed.source == "typed" and typed.capacity_Ah == pytest.approx(5e-4) and typed.theoretical_mAh_g == 170.0
    assert apply_typed_one_c(base, None) is base and apply_typed_one_c(base, 0.0) is base and apply_typed_one_c(base, float("nan")) is base
    missing = apply_typed_one_c(OneC(None, None, None, "none"), 0.3)
    assert missing.known and missing.source == "typed"  # a typed 1C needs neither a dictionary entry nor a mass


def test_the_source_is_written_as_the_field_says_it() -> None:
    assert one_c_source_text(OneC(1e-3, None, None, "typed")) == "typed here"
    assert one_c_source_text(OneC(1e-3, 1.0, 1.0, "composition"), "LFP") == "dictionary: LFP"
    assert one_c_source_text(OneC(None, None, None, "none")) == "missing"


def test_parse_one_c() -> None:
    assert parse_one_c("") == (None, True) and parse_one_c(" 0,289 ") == (0.289, True)
    assert parse_one_c("abc")[1] is False and parse_one_c("-1")[1] is False and parse_one_c("0")[1] is False


def test_rate_settings_round_trip_the_typed_1c() -> None:
    s = RateSettings(one_c_mA=0.289)
    assert not s.is_default and RateSettings.from_json(s.to_json()).one_c_mA == 0.289
    assert RateSettings().to_json() == "" and RateSettings.from_json('{"one_c_mA": -3}').one_c_mA is None
    assert RateSettings.from_json('{"one_c_mA": true}').one_c_mA is None


def _lines(view) -> set[str]:
    return {re.sub(r"<[^>]+>", "", str(p.object)) for p in view._card_current_lines.values()}


@real
def test_typing_a_1c_changes_every_plot_of_the_experiment_and_clearing_returns_to_the_dictionary(project) -> None:  # noqa: F811
    from kabal.ui.experiment_view import ExperimentView

    catalog, rate_id, _other = project
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(rate_id)
    # the "1C = … mA" field is in the side panel of an expanded plot; since 2026-12-01 that panel is filled when it opens (not on
    # every experiment open), so the plot is expanded first, as the user does
    view.expand_plot_for_edit("profiles")
    ctl = view._cycling.one_c
    row = ctl.rows[rate_id]
    assert row["input"].value == "" and "dictionary: LFP" in row["source"].object  # 170 mAh/g x 2.0 mg from the dictionary
    assert _lines(view) == {ALL_STEPS}
    row["input"].value = "0.5"
    assert catalog.one_c_basis(catalog.get_experiment(rate_id)).source == "typed"
    assert "typed here" in row["source"].object and not row["reset"].disabled
    assert _lines(view) != {ALL_STEPS}  # the C-rates of the note follow the typed 1C
    # the same value is the experiment's: a fresh view and the stored settings see it
    assert catalog.rate_settings(rate_id).one_c_mA == pytest.approx(0.5)
    row["reset"].clicks += 1
    assert catalog.rate_settings(rate_id).one_c_mA is None and "dictionary: LFP" in row["source"].object
    assert _lines(view) == {ALL_STEPS}
    row["input"].value = "abc"  # not a number: nothing stored, the error is shown
    assert catalog.rate_settings(rate_id).one_c_mA is None and "not a positive number" in ctl.note.object


@real
def test_compare_has_one_row_per_experiment(project) -> None:  # noqa: F811
    from kabal.ui.compare_view import CompareView

    catalog, rate_id, other_id = project
    if other_id is None:
        pytest.skip("second sample file not present")
    view = CompareView(catalog=catalog)
    view.set_selected_experiments([rate_id, other_id])
    ctl = view._cycling.one_c
    assert set(ctl.rows) == {rate_id, other_id} and ctl.card.visible and not ctl.single.visible
    assert "missing" in ctl.rows[other_id]["source"].object  # no dictionary entry and no typed value for the second cell
