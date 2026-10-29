"""Spectrum filter and compact-card selection (Phase 9b.3)."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kabal.core.analysis.eis_select import (
    SpectrumFilter,
    card_spectra,
    card_status_text,
    compress_positions,
    filter_spectra,
    format_cycles,
    in_potential_window,
    match_text,
    select_from_filtered,
    workspace_init_from_card,
)


@dataclass
class Spec:
    spectrum_id: str
    e_dc_V: float | None


# Before cycling, then discharge / charge of cycles 1-3
LABELS = {
    "s0": "Before cycling · 3.00 V",
    "d1": "After discharge 1 · 1.50 V",
    "c1": "After charge 1 · 3.50 V",
    "d2": "After discharge 2 · 1.52 V",
    "c2": "After charge 2 · 3.48 V",
    "d3": "After discharge 3 · 1.55 V",
    "c3": "After charge 3 · 3.47 V",
}
SPECS = [
    Spec("s0", 3.00),
    Spec("d1", 1.50),
    Spec("c1", 3.50),
    Spec("d2", 1.52),
    Spec("c2", 3.48),
    Spec("d3", 1.55),
    Spec("c3", 3.47),
]


def ids(specs) -> list[str]:
    return [s.spectrum_id for s in specs]


def test_filter_modes() -> None:
    assert ids(filter_spectra(SPECS, LABELS, SpectrumFilter("All"))) == list(LABELS)
    assert ids(filter_spectra(SPECS, LABELS, SpectrumFilter("Before cycling"))) == ["s0"]
    assert ids(filter_spectra(SPECS, LABELS, SpectrumFilter("After discharge"))) == ["d1", "d2", "d3"]
    assert ids(filter_spectra(SPECS, LABELS, SpectrumFilter("After charge"))) == ["c1", "c2", "c3"]


def test_unknown_filter_rejected() -> None:
    with pytest.raises(ValueError):
        SpectrumFilter("Nonsense")


def test_potential_window_inclusive_limits_and_missing_potential() -> None:
    assert in_potential_window(1.55, 1.50, 0.05)  # upper limit included
    assert in_potential_window(1.45, 1.50, 0.05)  # lower limit included
    assert not in_potential_window(1.56, 1.50, 0.05)
    assert not in_potential_window(None, 1.50, 0.05)
    flt = SpectrumFilter("Potential window", target_V=1.52, tol_V=0.03)
    got = filter_spectra(SPECS, LABELS, flt)
    assert ids(got) == ["d1", "d2", "d3"]
    assert match_text(len(got)) == "3 spectra match"
    assert match_text(1) == "1 spectrum matches"
    spectra_without_e = [Spec("a", None), Spec("b", 1.5)]
    assert ids(filter_spectra(spectra_without_e, {}, SpectrumFilter("Potential window", 1.5, 0.01))) == ["b"]


def test_potential_window_without_target_keeps_all() -> None:
    assert len(filter_spectra(SPECS, LABELS, SpectrumFilter("Potential window"))) == len(SPECS)


def test_filter_first_then_selection() -> None:
    discharge = filter_spectra(SPECS, LABELS, SpectrumFilter("After discharge"))
    # positions refer to the FILTERED list: One #2 is the second discharge spectrum, Pick 2-3 the last two
    assert ids(select_from_filtered(discharge, "One", 2, "")) == ["d2"]
    assert ids(select_from_filtered(discharge, "Pick...", 1, "2-3")) == ["d2", "d3"]
    assert ids(select_from_filtered(discharge, "All", 1, "")) == ["d1", "d2", "d3"]
    # One index beyond the filtered list is clamped; empty pick shows the first five; bad pick falls back to the first
    assert ids(select_from_filtered(discharge, "One", 9, "")) == ["d3"]
    assert ids(select_from_filtered(SPECS, "Pick...", 1, "")) == ids(SPECS[:5])
    assert ids(select_from_filtered(discharge, "Pick...", 1, "9")) == ["d1"]
    assert select_from_filtered([], "All", 1, "") == []


def test_filter_combined_with_potential_window_and_pick() -> None:
    windowed = filter_spectra(SPECS, LABELS, SpectrumFilter("Potential window", 3.49, 0.02))
    assert ids(windowed) == ["c1", "c2", "c3"]  # 3.50, 3.48, 3.47
    assert ids(select_from_filtered(windowed, "Pick...", 1, "1, 3")) == ["c1", "c3"]


def test_card_follows_cycles_and_direction() -> None:
    # Cycles All + Both: everything incl. Before cycling
    assert ids(card_spectra(SPECS, LABELS, None, "Both")) == list(LABELS)
    # Cycles All + Discharge / Charge: only that direction (Before cycling has none)
    assert ids(card_spectra(SPECS, LABELS, None, "Discharge")) == ["d1", "d2", "d3"]
    assert ids(card_spectra(SPECS, LABELS, None, "Charge")) == ["c1", "c2", "c3"]
    # One cycle / Pick cycles: spectra adjacent to those cycles
    assert ids(card_spectra(SPECS, LABELS, [2], "Both")) == ["d2", "c2"]
    assert ids(card_spectra(SPECS, LABELS, [2], "Discharge")) == ["d2"]
    assert ids(card_spectra(SPECS, LABELS, [1, 2, 3], "Discharge")) == ["d1", "d2", "d3"]
    assert ids(card_spectra(SPECS, LABELS, [1, 3], "Charge")) == ["c1", "c3"]
    assert card_spectra(SPECS, LABELS, [9], "Both") == []


def test_card_status_text() -> None:
    assert card_status_text(3, [1, 2, 3], "Discharge") == "3 spectra · after discharge · cycles 1–3"
    assert card_status_text(1, [2], "Charge") == "1 spectrum · after charge · cycle 2"
    assert card_status_text(7, None, "Both") == "7 spectra · incl. Before cycling · all cycles"
    assert card_status_text(4, [1, 2], "Both") == "4 spectra · after discharge and charge · cycles 1–2"
    assert format_cycles([1, 3, 7]) == "cycles 1, 3, 7"


def test_workspace_initialised_from_card() -> None:
    assert workspace_init_from_card(SPECS, LABELS, None, "Both") == ("All", "All", "")
    assert workspace_init_from_card(SPECS, LABELS, None, "Discharge") == ("After discharge", "All", "")
    mode, sel, pick = workspace_init_from_card(SPECS, LABELS, [1, 2], "Charge")
    assert (mode, sel, pick) == ("After charge", "Pick...", "1-2")
    # the initialised workspace shows exactly the card's spectra
    shown = select_from_filtered(filter_spectra(SPECS, LABELS, SpectrumFilter(mode)), sel, 1, pick)
    assert ids(shown) == ids(card_spectra(SPECS, LABELS, [1, 2], "Charge"))
    # Both: positions in the unfiltered list (Before cycling is position 1)
    mode, sel, pick = workspace_init_from_card(SPECS, LABELS, [2], "Both")
    assert (mode, sel, pick) == ("All", "Pick...", "4-5")
    assert workspace_init_from_card(SPECS, LABELS, [9], "Both") == ("All", "All", "")


def test_compress_positions() -> None:
    assert compress_positions([5, 1, 2, 3]) == "1-3, 5"
    assert compress_positions([2]) == "2"
