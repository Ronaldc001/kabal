"""Review of 2026-11-16 (E): survey peak identification from the shipped, cited core-level table, and the user's chemical-state
library (names with optional line, energy and source) that suggests names for fitted components. No energy is typed in these tests:
the table values are read from the shipped file, the library values are made-up test numbers."""

from __future__ import annotations

import math

import numpy as np
import pytest

from kabal.core.xps.identify import (
    DATA_FILE,
    NIST_XPS_URL,
    core_levels,
    find_survey_peaks,
    identify_peaks,
)
from kabal.core.xps.states import StateName, suggest_states, unique_names, validate_state_names


def _table() -> dict[tuple[str, str], float]:
    out = {}
    for line in DATA_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith(("#", "Z,")):
            continue
        _z, el, _lv, orb, e = line.split(",")
        out[(el, orb)] = float(e)
    return out


def test_the_table_is_cited_and_shipped_unchanged() -> None:
    head = DATA_FILE.read_text(encoding="utf-8").splitlines()[:6]
    text = " ".join(head)
    assert "Elam" in text and "10.1016/S0969-806X(01)00227-4" in text and "CC0" in text and "XrayDB" in text
    assert (DATA_FILE.parent / "README.md").exists() and NIST_XPS_URL == "https://srdata.nist.gov/xps/"
    tab = _table()
    assert len({el for el, _o in tab}) == 90  # Li (3) to U (92)


def test_core_levels_merge_close_spin_orbit_partners_only() -> None:
    tab = _table()
    levels = {c.label: c.energy_eV for c in core_levels()}
    s2p = (tab[("S", "2p1/2")] + tab[("S", "2p3/2")]) / 2.0
    if abs(tab[("S", "2p1/2")] - tab[("S", "2p3/2")]) <= 2.0:
        assert levels["S 2p"] == pytest.approx(s2p)
    assert levels["Ti 2p3/2"] == tab[("Ti", "2p3/2")] and "Ti 2p" not in levels  # partners farther apart than 2 eV stay apart
    assert all(20.0 <= e < 1486.6 for e in levels.values())


def test_a_peak_inside_a_measured_region_takes_its_line_others_are_candidates() -> None:
    tab = _table()
    s = tab[("S", "2p3/2")]
    peaks = [(s - 1.0, 100.0), (999.0, 50.0), (s + 60.0, 30.0)]
    found = identify_peaks(peaks, {"S"}, regions=[("S 2p", s - 6.0, s + 6.0)])
    assert found[0].region_line == "S 2p" and found[0].label == "S 2p" and "in your S 2p region" in found[0].hover
    assert found[1].label == "?" or found[1].label.endswith("?")
    assert found[2].region_line is None
    # an element of the sample is ranked first among the candidates
    other = identify_peaks([(s, 10.0)], {"S"})[0]
    assert other.candidates[0][0].element == "S" and other.label == other.candidates[0][0].label + "?"
    foreign = identify_peaks([(s, 10.0)], set())[0]
    assert foreign.label == "?" and foreign.candidates  # never an exotic label drawn as a fact


def test_find_survey_peaks_on_a_synthetic_survey() -> None:
    be = np.arange(1100.0, -0.1, -0.8)
    y = 2000.0 + 0.5 * be + 40000.0 * np.exp(-0.5 * ((be - 285.0) / 1.0) ** 2) + 9000.0 * np.exp(-0.5 * ((be - 531.0) / 1.2) ** 2)
    y = y + np.random.default_rng(3).normal(0.0, 40.0, be.size)
    peaks = find_survey_peaks(be, y)
    assert [round(p[0]) for p in peaks[:2]] == [285, 531] or [round(p[0]) for p in peaks[:2]] == [284, 531]


def test_library_rows_need_line_and_source_with_an_energy_and_suggest_names() -> None:
    lib = [
        StateName("A-test", line="S 2p", be_eV=160.0, source="test value"),
        StateName("B-test", line="S 2p", be_eV=161.2, source="test value"),
        StateName("A-test", line="Li 1s", be_eV=55.0, source="test value"),  # same name, another line: allowed
        StateName("named only"),
    ]
    assert validate_state_names(lib) is None and unique_names(lib) == ["A-test", "B-test", "named only"]
    assert "which line" in validate_state_names([StateName("x", be_eV=160.0, source="s")])
    assert "comes from" in validate_state_names([StateName("x", line="S 2p", be_eV=160.0)])
    assert "positive" in validate_state_names([StateName("x", line="S 2p", be_eV=-1.0, source="s")])
    assert "twice" in validate_state_names([StateName("x", line="S 2p"), StateName("X", line="s 2p")])
    sug = suggest_states("S 2p", 160.3, lib)
    assert [s.name for s in sug] == ["A-test"] and sug[0].delta_eV == pytest.approx(0.3)
    assert [s.name for s in suggest_states("S 2p (2)", 160.9, lib)] == ["B-test"]  # a copy's suffix is ignored; A-test is 0.9 eV away
    assert suggest_states("Ti 2p", 160.0, lib) == [] and math.isclose(suggest_states("S 2p", 161.6, lib)[0].delta_eV, 0.4)
    assert StateName.from_dict(lib[0].to_dict()) == lib[0] and StateName.from_dict({"name": "y", "be_eV": "bad"}).be_eV is None


def test_every_measured_line_is_labelled_even_below_the_threshold() -> None:
    from kabal.core.xps.identify import label_measured_lines

    be = np.arange(300.0, 150.0, -0.5)
    y = 1000.0 + 50.0 * np.exp(-0.5 * ((be - 200.0) / 1.0) ** 2) + 9000.0 * np.exp(-0.5 * ((be - 285.0) / 1.0) ** 2)
    regions = [("C 1s", 276.0, 296.0), ("Cl 2p", 193.0, 213.0), ("Cl 2p", 190.0, 210.0)]  # two copies of Cl 2p
    found = identify_peaks([(285.0, 9000.0)], {"C", "Cl"}, regions=regions)
    every = label_measured_lines(found, be, y, regions, {"C", "Cl"})
    cl = [p for p in every if p.region_line == "Cl 2p"]
    assert len(every) == 2 and len(cl) == 1 and cl[0].below_threshold and cl[0].energy_eV == pytest.approx(200.0, abs=0.6)
    assert "below the detection threshold" in cl[0].hover and cl[0].label == "Cl 2p"


def test_high_binding_energy_peaks_are_auger_question_marks_without_a_table() -> None:
    """Answer of 2026-11-17 (B): no citable Auger table can be shipped (data/README.md), so a peak above 900 eV that no region
    explains is "Auger?" with its kinetic energy for Al Kα, never a named line."""
    from kabal.core.xps.identify import AUGER_BE_EV

    p = identify_peaks([(974.4, 100.0)], set())[0]
    assert AUGER_BE_EV == 900.0 and p.label == "Auger?" and "kinetic energy 512.2 eV" in p.hover and "no citable Auger table" in p.hover
    below = identify_peaks([(850.0, 100.0)], set())[0]
    assert below.label == "?" and "Auger" not in below.hover
    inside = identify_peaks([(974.4, 100.0)], set(), regions=[("X 1s", 960.0, 990.0)])[0]
    assert inside.label == "X 1s"
    assert "Auger lines: no table shipped" in (DATA_FILE.parent / "README.md").read_text(encoding="utf-8")


def test_hover_lists_regions_and_library_then_element_levels_then_auger() -> None:
    import time

    from kabal.core.xps.identify import hover_candidates

    tab = _table()
    s = tab[("S", "2p3/2")]
    lib = [("Li2S-test", "S 2p", s - 2.0, "test value")]
    texts = hover_candidates(np.array([s - 2.1, s + 30.0, 980.0]), [("S 2p", s - 10, s + 10)], lib, {"S"})
    first = texts[0].split("<br>")
    assert first[0] == "in your S 2p region" and first[1].startswith("library: Li2S-test (S 2p,") and "Δ -0.10 eV" in first[1]
    assert first[2].startswith("element-level candidate (± several eV): S 2p")  # the measured element first
    assert "library" not in texts[1] and "in your" not in texts[1]
    assert texts[2].split("<br>")[-1].startswith("Auger? (kinetic energy 506.6 eV")
    t0 = time.perf_counter()
    assert len(hover_candidates(np.linspace(0.0, 1100.0, 1376), [], lib, {"S"})) == 1376  # a survey
    assert time.perf_counter() - t0 < 2.0
