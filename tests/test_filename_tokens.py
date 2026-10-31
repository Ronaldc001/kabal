"""Composition, C-rate, state and cycle read from file names (Phase 11g): the user's own names, normalised matching, no false positives."""

from __future__ import annotations

import pytest

from kabal.core.filename_tokens import (
    composition_key,
    match_composition,
    parse_c_rate,
    parse_composition,
    parse_cycle,
    parse_name_tokens,
    parse_state,
)
from kabal.core.linking import extract_filename_metadata
from kabal.core.xrd.filename import parse_xrd_filename

XRD_NAME = "2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V"
CYCLING_NAMES = ["1-3M_V2S3-Li2S_0p05C", "V2S3-LI2S-1-8M_Cyc_0p05C"]


def test_composition_of_the_xrd_name_is_the_text_between_the_batch_and_the_state() -> None:
    assert parse_composition(XRD_NAME) == "V2S3Li2S_1-1M"
    assert parse_composition(XRD_NAME + ".raw") == "V2S3Li2S_1-1M"


def test_composition_of_the_cycling_names() -> None:
    assert parse_composition(CYCLING_NAMES[0]) == "1-3M_V2S3-Li2S"
    assert parse_composition(CYCLING_NAMES[1]) == "V2S3-LI2S-1-8M"


def test_composition_of_older_names_and_names_without_any() -> None:
    assert parse_composition("2026_10_05_V2S3-Li2S_1-1M_MIX_RC") == "V2S3-Li2S_1-1M"
    assert parse_composition("2026_10_06_LPSCL_RC") == "LPSCL"
    assert parse_composition("2026_10_13_RC_B21_Dischargeat_-0p13V") is None
    assert parse_composition("2026_10_13_RC_B21") is None


def test_composition_skips_batch_cell_and_initials_before_it() -> None:
    assert parse_composition("2026_09_01_B22_ZQ6_1-3M_V2S3-Li2S_0p05C_02_GCPL_C04.mpr") == "1-3M_V2S3-Li2S"
    assert parse_composition("2026_09_01_JM_B22_V2S3-Li2S_1-8M_0p1C") == "V2S3-Li2S_1-8M"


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
    assert (tok.batch, tok.composition, tok.state, tok.cycle, tok.potential_V) == ("B21", "V2S3Li2S_1-1M", "discharged", None, -0.13)
    assert parse_name_tokens(XRD_NAME).composition == "V2S3Li2S_1-1M"


def test_cycling_filename_metadata_gets_composition_and_rate() -> None:
    for name, comp in zip(CYCLING_NAMES, ["1-3M_V2S3-Li2S", "V2S3-LI2S-1-8M"], strict=True):
        meta = extract_filename_metadata(name + ".mpr")
        assert meta["composition"] == comp and meta["c_rate"] == 0.05
    meta = extract_filename_metadata("2026_09_01_B22_ZQ6_1-3M_V2S3-Li2S_0p05C_02_GCPL_C04.mpr")
    assert (meta["batch"], meta["composition"], meta["c_rate"], meta["channel"]) == ("B22", "1-3M_V2S3-Li2S", 0.05, 4)
