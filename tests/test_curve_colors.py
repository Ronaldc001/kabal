"""Curve colour helpers (core, pure)."""

from __future__ import annotations

from kabal.core import curve_colors as cc


def test_curve_key_prefers_the_legend_group_and_skips_style_keys() -> None:
    assert cc.curve_key("EXP-A", "Cell A") == "EXP-A"
    assert cc.curve_key("", "Cycle 3") == "Cycle 3"
    assert cc.curve_key(None, None) == ""
    assert cc.curve_key("__style_charge", "Charge") == ""  # a style key is not a curve


def test_clean_overrides_keeps_only_valid_colours() -> None:
    raw = {"a": "#abc", "b": "rgb(1, 2, 3)", "c": "nope", "": "#000000", "d": 5}
    assert cc.clean_overrides(raw) == {"a": "#AABBCC", "b": "#010203"}
    assert cc.clean_overrides("junk") == {} and cc.clean_overrides(None) == {}


def test_experiment_of_group_understands_the_builders_group_names() -> None:
    ids = ["id-1", "id-12"]
    assert cc.experiment_of_group("id-1", ids) == "id-1"
    assert cc.experiment_of_group("exp_id-12", ids) == "id-12"
    assert cc.experiment_of_group("id-12-discharge", ids) == "id-12"  # the longest id wins
    assert cc.experiment_of_group("id-1-charge", ids) == "id-1"
    assert cc.experiment_of_group("Cycle 3", ids) is None
    assert cc.experiment_of_group("id-13", ids) is None


def test_assignment_fills_the_lowest_free_index_and_never_moves_an_assigned_experiment() -> None:
    assert cc.assign_missing(["a", "b", "c"], {}, 8) == {"a": 0, "b": 1, "c": 2}
    assert cc.assign_missing(["a", "b", "c"], {"b": 0}, 8) == {"a": 1, "c": 2}
    assert cc.assign_missing(["a"], {"a": 5}, 8) == {}


def test_assignment_repeats_the_least_used_colour_when_the_palette_runs_out() -> None:
    got = cc.assign_missing(["a", "b", "c", "d", "e"], {}, 2)
    assert list(got.values()) == [0, 1, 0, 1, 0]
