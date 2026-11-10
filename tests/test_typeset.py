"""Phase 8d review: sub- and superscripts in plot text (``core/typeset.py``)."""

from __future__ import annotations

import pytest

from kabal.core.typeset import MINUS, needs_typesetting, typeset


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Li2S", "Li<sub>2</sub>S"),
        ("V2S3", "V<sub>2</sub>S<sub>3</sub>"),
        ("TiS2", "TiS<sub>2</sub>"),
        ("1 M LiPF6 in EC", "1 M LiPF<sub>6</sub> in EC"),
        ("H2O", "H<sub>2</sub>O"),
        ("1-1M-V2S3-Li2S", "1-1M-V<sub>2</sub>S<sub>3</sub>-Li<sub>2</sub>S"),
        ("mAh g-1", f"mAh g<sup>{MINUS}1</sup>"),
        ("mAh cm-2", f"mAh cm<sup>{MINUS}2</sup>"),
        ("g^-1", f"g<sup>{MINUS}1</sup>"),
        ("Ω cm^2", "Ω cm<sup>2</sup>"),
        ("V^-1", f"V<sup>{MINUS}1</sup>"),
        ("Li+", "Li<sup>+</sup>"),
        ("Potential (V vs Li+/Li)", "Potential (V vs Li<sup>+</sup>/Li)"),
        ("Mg2+ ions", "Mg<sup>2+</sup> ions"),
    ],
)
def test_formulas_units_and_ions_are_typeset(text: str, expected: str) -> None:
    assert typeset(text) == expected


@pytest.mark.parametrize(
    "text",
    ["B21 · ZQ6", "B22 · XCL08", "Cyc_B24 C04", "T01", "CNF", "NMC811", "Li-In", "A-1", "Capacity (mAh·g⁻¹)", "Z' / Ω", "EXP-0001", "Cycle 12"],
)
def test_cell_names_and_unicode_text_are_left_alone(text: str) -> None:
    assert typeset(text) == text
    assert not needs_typesetting(text)


def test_backquotes_keep_a_formula_as_typed() -> None:
    out = typeset("`Li2S` and Li2S")
    assert out == "<span>Li2S</span> and Li<sub>2</sub>S"


@pytest.mark.parametrize("text", ["Li2S · mAh g-1", "`Li2S` stays", "Potential (V vs Li+/Li)", "dQ/dV (mAh·g<sup>−1</sup>·V-1)"])
def test_typeset_is_idempotent(text: str) -> None:
    once = typeset(text)
    assert typeset(once) == once


def test_existing_tags_are_not_typeset_again() -> None:
    assert typeset("x<sub>Li2S</sub> Li2S") == "x<sub>Li2S</sub> Li<sub>2</sub>S"


def test_non_text_passes_through() -> None:
    assert typeset("") == ""
    assert not needs_typesetting(None)
