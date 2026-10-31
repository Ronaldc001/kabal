"""Composition, C-rate, state and cycle read from file names (Phase 11g): the user's own names, normalised matching, no false positives."""

from __future__ import annotations

import pytest

from kabal.core.filename_tokens import (
    DEFAULT_TERMS,
    composition_key,
    learn_terms,
    match_composition,
    normalise_composition,
    parse_c_rate,
    parse_composition,
    parse_cycle,
    parse_formula,
    parse_material,
    parse_name_tokens,
    parse_state,
    set_known_terms,
)
from kabal.core.linking import extract_filename_metadata
from kabal.core.xrd.filename import parse_xrd_filename

XRD_NAME = "2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V"
CYCLING_NAMES = ["1-3M_V2S3-Li2S_0p05C", "V2S3-LI2S-1-8M_Cyc_0p05C"]


def test_composition_of_the_xrd_name_splits_adjacent_formulas() -> None:
    assert parse_composition(XRD_NAME) == "1-1M V2S3-Li2S"  # V2S3Li2S -> V2S3-Li2S, the ratio first
    assert parse_composition(XRD_NAME + ".raw") == "1-1M V2S3-Li2S"


def test_composition_of_the_cycling_names() -> None:
    assert parse_composition(CYCLING_NAMES[0]) == "1-3M V2S3-Li2S"
    assert parse_composition(CYCLING_NAMES[1]) == "1-8M V2S3-Li2S"  # LI2S read case-insensitively from element symbols


def test_free_words_in_front_are_the_description() -> None:
    m = parse_material("2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C")
    assert (m.composition, m.description) == ("1-1M V2S3-Li2S", "CTRL for")
    real = parse_material("2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr")
    assert (real.composition, real.description) == ("1-1M V2S3-Li2S", "CTRL for")


@pytest.mark.parametrize(
    ("name", "composition"),
    [
        ("2026_09_01_B22_ZQ6_1-3M_TiS2-Li2S_0p05C", "1-3M TiS2-Li2S"),
        ("2026_09_01_B22_V2S3_only_0p05C", "V2S3 only"),
        ("2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt", "TiS2 only"),
        ("2026_09_01_B22_LFP_0p1C_ZQ3", "LFP"),
        ("2026_10_06_LPSCL_RC", "LPSCl"),  # a dictionary term, written in the dictionary's spelling
        ("2026_10_05_V2S3-Li2S_1-1M_MIX_RC", "1-1M V2S3-Li2S"),
        ("2026_09_01_B22_ZQ6_1-3M_V2S3-Li2S_0p05C_02_GCPL_C04.mpr", "1-3M V2S3-Li2S"),
        ("2026_09_01_JM_B22_V2S3-Li2S_1-8M_0p1C", "1-8M V2S3-Li2S"),
        ("x_B01_Li6PS5Cl_y", "Li6PS5Cl"),  # one formula, never split
        ("x_B01_LiFePO4", "LiFePO4"),
        ("PSD7002_V2S3-Mix", "V2S3"),  # the composition ends inside the word
        ("PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine", "1-1M V2S3-Li2S"),
    ],
)
def test_generic_compositions(name: str, composition: str) -> None:
    assert parse_composition(name) == composition


@pytest.mark.parametrize("name", ["2026_09_01_B22_ZQ6_0p1C", "2026_10_13_RC_B21_Dischargeat_-0p13V", "2026_10_13_RC_B21", "plain"])
def test_a_name_with_no_material_has_no_composition(name: str) -> None:
    m = parse_material(name)
    assert m.composition == "" and not m.detected


@pytest.mark.parametrize(
    ("token", "formula"),
    [("V2S3", "V2S3"), ("TiS2", "TiS2"), ("Li2S", "Li2S"), ("LI2S", "Li2S"), ("Li6PS5Cl", "Li6PS5Cl"), ("LiFePO4", "LiFePO4")],
)
def test_formulas_are_built_from_element_symbols_with_a_digit(token: str, formula: str) -> None:
    assert parse_formula(token) == formula


@pytest.mark.parametrize("token", ["RC", "Cyc", "CNF", "XCL08", "ZQ6", "PSD7010", "0p05C", "5p00mg", "Composite", "Xx2", "Li02S"])
def test_these_are_not_formulas(token: str) -> None:
    assert parse_formula(token) is None


def test_the_dictionary_is_editable_and_learns_unknown_terms() -> None:
    try:
        assert parse_composition("2026_09_01_B22_LNMO_0p1C") is None  # unknown abbreviation: not detected
        assert learn_terms("1-1M LNMO-Li2S") == ["LNMO"]  # a ratio, a formula and a known term are not learned
        set_known_terms([*DEFAULT_TERMS, "LNMO"])
        assert parse_composition("2026_09_01_B22_LNMO_0p1C") == "LNMO"
        assert parse_composition("2026_09_01_B22_lnmo-Li2S_0p1C") == "LNMO-Li2S"  # the dictionary's spelling
        assert learn_terms("1-1M LNMO-Li2S") == []
    finally:
        set_known_terms(DEFAULT_TERMS)


def test_normalised_spelling() -> None:
    assert normalise_composition("V2S3Li2S_1-1M") == "1-1M V2S3-Li2S"
    assert normalise_composition("  my   own text ") == "my own text"  # not understood: kept as typed


@pytest.mark.parametrize(
    "a, b",
    [
        ("V2S3Li2S_1-1M", "V2S3-LI2S_1-1M"),
        ("V2S3Li2S_1-1M", "v2s3-li2s 1-1m"),
        ("V2S3-Li2S_1-1M", "V2S3LI2S-1-1M"),
    ],
)
def test_spellings_of_one_composition_match(a: str, b: str) -> None:
    assert composition_key(a) == composition_key(b)
    assert match_composition(b, ["Other", a]) == a


def test_different_compositions_do_not_match() -> None:
    assert composition_key("V2S3-Li2S_1-1M") != composition_key("V2S3-Li2S_1-3M")
    assert match_composition("V2S3-Li2S_1-8M", ["V2S3-Li2S_1-3M"]) is None
    assert match_composition("", ["x"]) is None


def test_c_rate_token() -> None:
    assert parse_c_rate(CYCLING_NAMES[0]) == (0.05, "0p05C")
    assert parse_c_rate(CYCLING_NAMES[1]) == (0.05, "0p05C")
    assert parse_c_rate("a_1C_b") == (1.0, "1C")
    assert parse_c_rate("a_0.1C.mpr") == (0.1, "0.1C")
    assert parse_c_rate(XRD_NAME) is None
    assert parse_c_rate("a_C1_b") is None  # a cycle, not a rate


def test_state_words_are_case_insensitive_and_tolerate_suffixes() -> None:
    assert parse_state(XRD_NAME) == "discharged"
    for name, want in [
        ("x_Chargeat_1p6V", "charged"),
        ("x_charged", "charged"),
        ("x_CHARGE_2p0V", "charged"),
        ("x_discharged", "discharged"),
        ("x_Discharge", "discharged"),
        ("x_pristine", "pristine"),
        ("x_Pristine_B21", "pristine"),
        ("x_OCV", "pristine"),
    ]:
        assert parse_state(name) == want, name


def test_no_state_word_stays_unknown() -> None:
    assert parse_state("2026_10_13_RC_B21_V2S3Li2S_1-1M_1p6V") is None
    assert parse_state("PSD7002_V2S3-Mix") is None


def test_cycle_token_is_not_a_c_rate() -> None:
    assert parse_cycle("x_C1_y") == 1
    assert parse_cycle("x_C2_Charge_1p6V") == 2
    assert parse_cycle("x_cycle3") == 3
    assert parse_cycle(CYCLING_NAMES[0]) is None
    assert parse_cycle(XRD_NAME) is None


def test_cycle_token_is_not_taken_as_the_cell_of_an_xrd_file() -> None:
    tok = parse_xrd_filename("2026_10_13_RC_B21_ZQ6_V2S3Li2S_1-1M_C2_Chargeat_1p6V")
    assert tok.cell_id == "ZQ6" and tok.batch == "B21" and tok.cycle == 2
    assert parse_xrd_filename("2026_10_13_RC_B21_V2S3Li2S_1-1M_C1_Dischargeat_-0p13V").cell_id is None


def test_xrd_tokens_carry_the_new_fields() -> None:
    tok = parse_xrd_filename(XRD_NAME)
    assert (tok.batch, tok.composition, tok.state, tok.cycle, tok.potential_V) == ("B21", "1-1M V2S3-Li2S", "discharged", None, -0.13)
    assert parse_name_tokens(XRD_NAME).composition == "1-1M V2S3-Li2S"


def test_cycling_filename_metadata_gets_composition_and_rate() -> None:
    for name, comp in zip(CYCLING_NAMES, ["1-3M V2S3-Li2S", "1-8M V2S3-Li2S"], strict=True):
        meta = extract_filename_metadata(name + ".mpr")
        assert meta["composition"] == comp and meta["c_rate"] == 0.05
    meta = extract_filename_metadata("2026_09_01_B22_ZQ6_1-3M_V2S3-Li2S_0p05C_02_GCPL_C04.mpr")
    assert (meta["batch"], meta["composition"], meta["c_rate"], meta["channel"]) == ("B22", "1-3M V2S3-Li2S", 0.05, 4)
