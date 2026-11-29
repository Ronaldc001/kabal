"""Round 1128, part 3: CIF import of multi-block files, explicit symmetry operations, origin-choice suffixes, mixed occupancy,
oxidation-state symbols and the structure's temperature.

The structures are synthetic (a tetragonal P4_2/nmc cell with a Ge/P mixed site, no data of a real compound is quoted); the
reference is the same structure written as a single block with the symmetry operations spelled out (made by gemmi from the group,
not by the reader under test).
"""

from __future__ import annotations

import gemmi
import numpy as np
import pytest

from kabal.core.xrd import cif as cifmod
from kabal.core.xrd import phases as ph
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService, cif_temperature_text

pytestmark = pytest.mark.skipif(not ph.cif_available(), reason="optional gemmi not installed")

CELL = """_cell_length_a 8.7
_cell_length_b 8.7
_cell_length_c 12.6
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
"""
#: type symbols with oxidation states; Ge and P share the 2a site (0.5 / 0.5 occupancy)
ATOMS = """loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
_atom_site_U_iso_or_equiv
Li1 Li+ 0.25 0.0 0.1 1.0 0.02
Ge1 Ge4+ 0.0 0.0 0.0 0.5 0.01
P1 P5+ 0.0 0.0 0.0 0.5 0.01
S1 S2- 0.25 0.55 0.2 1.0 0.015
"""
PUBLICATION = """data_publication_text
_publ_section_title 'A made-up paper'
_journal_name_full 'Journal of Nothing'
"""


def _ops(group: str) -> str:
    sg = gemmi.find_spacegroup_by_name(group)
    rows = "\n".join(f"'{op.triplet()}'" for op in sg.operations())
    return f"loop_\n_symmetry_equiv_pos_as_xyz\n{rows}\n"


def single_block(extra: str = "") -> str:
    """The reference: one block, the symmetry operations spelled out."""
    return f"data_struct\n_chemical_formula_sum 'Li Ge0.5 P0.5 S'\n{extra}{CELL}{_ops('P42/nmc:1')}{ATOMS}"


def two_blocks(symmetry: str, extra: str = "") -> str:
    return PUBLICATION + f"\ndata_100k_20li\n_chemical_formula_sum 'Li Ge0.5 P0.5 S'\n{extra}{CELL}{symmetry}{ATOMS}"


def _same_reflections(a: ph.ReferencePeaks, b: ph.ReferencePeaks) -> None:
    assert len(a.d) == len(b.d) > 10
    np.testing.assert_allclose(a.d, b.d, rtol=1e-9)
    np.testing.assert_allclose(a.intensity, b.intensity, rtol=1e-9, atol=1e-9)


def test_two_block_cif_matches_the_single_block_structure() -> None:
    ref = ph.reference_from_cif(single_block(), "single")
    two = ph.reference_from_cif(two_blocks(_ops("P42/nmc:1")), "two")
    _same_reflections(ref, two)


def test_the_structure_block_is_found_and_listed_with_its_formula() -> None:
    found = cifmod.structures_in(two_blocks(_ops("P42/nmc:1")))
    assert [s.block for s in found] == ["100k_20li"]  # the publication block has no atom sites
    assert found[0].label == "100k_20li · Li Ge0.5 P0.5 S"
    assert found[0].symmetry_source == "operations in the file"


@pytest.mark.parametrize("symbol", ["P4_2/nmc:1", "P 42/n m c :1", "P4_2/nmc :1"])
def test_hermann_mauguin_symbol_with_underscore_and_origin_choice(symbol: str) -> None:
    text = two_blocks("", f"_space_group_name_H-M_alt '{symbol}'\n")
    st = cifmod.structures_in(text)[0]
    assert "space group symbol" in st.symmetry_source and len(st.operations) == 16
    _same_reflections(ph.reference_from_cif(single_block(), "ops"), ph.reference_from_cif(text, "symbol"))


def test_origin_choice_two_differs_from_choice_one() -> None:
    one = ph.reference_from_cif(two_blocks("", "_space_group_name_H-M_alt 'P4_2/nmc:1'\n"), "1")
    two = ph.reference_from_cif(two_blocks("", "_space_group_name_H-M_alt 'P4_2/nmc:2'\n"), "2")
    assert len(one.d) != len(two.d) or not np.allclose(one.intensity[: len(two.d)], two.intensity[: len(one.d)])


def test_rhombohedral_settings_resolve() -> None:
    for suffix in ("H", "R"):
        assert cifmod.space_group_candidates(f"R-3m:{suffix}")[-1] == "R-3m"
        assert gemmi.find_spacegroup_by_name(cifmod.space_group_candidates(f"R-3m:{suffix}")[0]) is not None


def test_symmetry_from_the_it_number_when_the_symbol_is_unreadable() -> None:
    text = two_blocks("", "_space_group_name_H-M_alt 'nonsense'\n_space_group_IT_number 137\n")
    st = cifmod.structures_in(text)[0]
    assert st.symmetry_source.startswith("space group number 137")


def test_mixed_occupancy_keeps_both_species_on_the_site() -> None:
    st = cifmod.structures_in(single_block())[0]
    _frac, occ, _b, elems = cifmod.expand_sites(st)
    assert elems.count("Ge") == elems.count("P") == 2  # the 2a site: two positions per cell, one atom row each
    assert sorted(set(occ[[i for i, e in enumerate(elems) if e in ("Ge", "P")]])) == [0.5]
    pure = single_block().replace("Ge1 Ge4+ 0.0 0.0 0.0 0.5", "Ge1 Ge4+ 0.0 0.0 0.0 1.0").replace("P1 P5+ 0.0 0.0 0.0 0.5 0.01\n", "")
    mixed, alone = ph.reference_from_cif(single_block(), "m"), ph.reference_from_cif(pure, "p")
    first = min(len(mixed.d), len(alone.d))
    assert not np.allclose(mixed.intensity[:first], alone.intensity[:first])  # the P half changes the intensities


def test_oxidation_state_symbols_give_the_neutral_element() -> None:
    plain = single_block().replace("Li+", "Li").replace("Ge4+", "Ge").replace("P5+", "P").replace("S2-", "S")
    _same_reflections(ph.reference_from_cif(single_block(), "ions"), ph.reference_from_cif(plain, "neutral"))


def test_temperature_is_read_and_far_from_room_temperature_is_noted() -> None:
    cold = two_blocks(_ops("P42/nmc:1"), "_diffrn_ambient_temperature 100(2)\n")
    assert cifmod.structures_in(cold)[0].temperature_K == 100.0
    assert ph.reference_from_cif(cold, "c").temperature_K == 100.0
    assert cif_temperature_text(cold) == "T = 100 K"
    assert cifmod.temperature_note(100.0) == "100 K" and cifmod.temperature_note(293.0) == "" and cifmod.temperature_note(None) == ""
    assert cif_temperature_text(single_block()) == ""
    fallback = two_blocks(_ops("P42/nmc:1"), "_cell_measurement_temperature 450\n")
    assert cifmod.structures_in(fallback)[0].temperature_K == 450.0


def test_errors_name_the_real_cause() -> None:
    with pytest.raises(ph.PhaseInputError, match=r"no atom sites.*'publication_text'"):
        ph.reference_from_cif(PUBLICATION, "x")
    with pytest.raises(ph.PhaseInputError, match="expected block header"):
        ph.reference_from_cif("this is not a cif", "x")
    with pytest.raises(ph.PhaseInputError, match="no valid unit cell"):
        ph.reference_from_cif("data_a\n" + ATOMS + _ops("P42/nmc:1"), "x")
    with pytest.raises(ph.PhaseInputError, match=r"no symmetry operations.*'weird'"):
        ph.reference_from_cif(two_blocks("", "_space_group_name_H-M_alt 'weird'\n"), "x")
    bad = single_block().replace("0.25 0.0 0.1 1.0 0.02", "? 0.0 0.1 1.0 0.02")
    with pytest.raises(ph.PhaseInputError, match=r"'Li1'.*fractional coordinates"):
        ph.reference_from_cif(bad, "x")


def test_several_structures_ask_which_one_and_the_library_keeps_the_chosen_block(tmp_path) -> None:
    second = two_blocks(_ops("P42/nmc:1")) + "\ndata_300k\n_chemical_formula_sum 'Li Ge P S'\n" + CELL.replace("8.7", "8.8") + _ops("P42/nmc:1") + ATOMS
    found = cifmod.structures_in(second)
    assert [s.block for s in found] == ["100k_20li", "300k"]
    db = ProjectDatabase.create_new(tmp_path / "p.batdb")
    try:
        svc = XrdService(CatalogManager(db))
        added, errors = svc.add_reference_files([("two.cif", second.encode())])
        assert not added and len(errors) == 1 and "2 structures" in errors[0][1]
        assert [name for name, _label in svc.pending_blocks["two.cif"]] == ["100k_20li", "300k"]
        added, errors = svc.add_reference_files([("two.cif", second.encode())], block="300k")
        assert added == ["two"] and not errors
        stored = svc.store.list_references()[0]
        assert [s.block for s in cifmod.structures_in(stored.content)] == ["300k"]
        np.testing.assert_allclose(svc.reference(stored.ref_id).d, ph.reference_from_cif(second, "x", block="300k").d, rtol=1e-12)
    finally:
        db.close()


def test_reflection_labels_are_canonical() -> None:
    """Round 1128 part 0: a merged reflection is labelled by its canonical member (no negative indices when a positive equivalent
    exists, larger index first), never by whichever sign the intensity sort met first."""
    cubic = """data_nacl
_cell_length_a 5.64
_cell_length_b 5.64
_cell_length_c 5.64
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_symmetry_space_group_name_H-M 'F m -3 m'
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
Na1 Na 0 0 0
Cl1 Cl 0.5 0.5 0.5
"""
    ref = ph.reference_from_cif(cubic, d_min=1.0)
    assert ref.hkl, "no reflections"
    assert all("-" not in h for h in ref.hkl), ref.hkl
    assert {"1 1 1", "2 0 0", "2 2 0"} <= set(ref.hkl)
    for h in ref.hkl:  # cubic: the label is sorted largest-first
        v = [int(x) for x in h.split()]
        assert v == sorted(v, reverse=True), h
