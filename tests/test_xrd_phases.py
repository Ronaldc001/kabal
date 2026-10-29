"""Phase 11.5: reference stick patterns (CIF through gemmi, peak lists) and candidate matching."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd import phases as ph
from kabal.core.xrd.model import Wavelength, WavelengthRequired

CU = Wavelength.from_radiation("Cu", "file")
MO = Wavelength.from_radiation("Mo", "file")

SI_CIF = """data_Si
_cell_length_a 5.43102
_cell_length_b 5.43102
_cell_length_c 5.43102
_cell_angle_alpha 90
_cell_angle_beta 90
_cell_angle_gamma 90
_space_group_name_H-M_alt 'F d -3 m'
_space_group_IT_number 227
loop_
_atom_site_label
_atom_site_type_symbol
_atom_site_fract_x
_atom_site_fract_y
_atom_site_fract_z
_atom_site_occupancy
_atom_site_U_iso_or_equiv
Si1 Si 0.125 0.125 0.125 1.0 0.0065
"""

needs_gemmi = pytest.mark.skipif(not ph.cif_available(), reason="optional gemmi not installed")


@needs_gemmi
def test_silicon_stick_pattern_positions_extinctions_and_rough_intensities() -> None:
    ref = ph.reference_from_cif(SI_CIF, "Si")
    st = ph.stick_pattern(ref, CU, (5.0, 90.0))
    strong = {
        tuple(int(v) for v in h.split()): (tt, i) for h, tt, i in zip(st.hkl, st.two_theta, st.intensity, strict=True)
    }
    # positions from d = a / sqrt(h2+k2+l2) and Bragg's law with Cu Ka1 (independent of the structure factor code)
    for hkl, want in {
        (1, 1, 1): 28.44,
        (2, 2, 0): 47.30,
        (3, 1, 1): 56.12,
        (4, 0, 0): 69.13,
        (3, 3, 1): 76.38,
        (4, 2, 2): 88.03,
    }.items():
        got = min((v for k, v in strong.items() if sorted(map(abs, k)) == sorted(hkl)), key=lambda v: abs(v[0] - want))
        assert got[0] == pytest.approx(want, abs=0.01), hkl
    # symmetry: 200 and 222 are systematically absent in the diamond structure, 111 is the strongest line
    assert not any(abs(tt - 32.95) < 0.05 for tt in st.two_theta)  # (200) would be at 32.95 deg
    assert not any(abs(tt - 58.9) < 0.05 for tt in st.two_theta)  # (222) at 58.9 deg
    i111 = st.intensity[np.argmin(np.abs(st.two_theta - 28.44))]
    assert i111 == pytest.approx(100.0)
    i220 = st.intensity[np.argmin(np.abs(st.two_theta - 47.30))]
    i311 = st.intensity[np.argmin(np.abs(st.two_theta - 56.12))]
    # published powder pattern of silicon: 220 ~ 55, 311 ~ 30 (relative to 111 = 100); a loose check of the F and LP code
    assert 40.0 < i220 < 70.0 and 20.0 < i311 < 40.0


@needs_gemmi
def test_the_same_reference_at_mo_moves_to_smaller_angles() -> None:
    ref = ph.reference_from_cif(SI_CIF, "Si")
    cu = ph.stick_pattern(ref, CU)
    mo = ph.stick_pattern(ref, MO)
    d111 = 5.43102 / np.sqrt(3.0)
    assert mo.two_theta[np.argmin(np.abs(mo.d - d111))] == pytest.approx(12.99, abs=0.01)
    assert cu.two_theta[np.argmin(np.abs(cu.d - d111))] == pytest.approx(28.44, abs=0.01)
    with pytest.raises(WavelengthRequired):
        ph.stick_pattern(ref, Wavelength())


@needs_gemmi
def test_bad_cif_messages() -> None:
    with pytest.raises(ph.PhaseInputError):
        ph.reference_from_cif("this is not a cif")
    with pytest.raises(ph.PhaseInputError):
        ph.reference_from_cif("data_x\n_cell_length_a 5\n")


def test_peak_list_parsing_variants() -> None:
    r = ph.parse_peak_list("d,I\n3.1356,100\n1.9201,55\n1.6375,30\n", "Si list")
    assert r.d.tolist() == [3.1356, 1.9201, 1.6375] and r.intensity.max() == 100.0 and r.source == "peaklist"
    r2 = ph.parse_peak_list("# comment\n2.0\n3.0\n")
    assert r2.d.tolist() == [3.0, 2.0] and set(r2.intensity.tolist()) == {100.0}
    r3 = ph.parse_peak_list("intensity;d\n50;2,5\n100;3,5\n")
    assert r3.d.tolist() == [3.5, 2.5] and r3.intensity.tolist() == [100.0, 50.0]
    for bad in ("", "d,I\n", "d,I\nx,1\n", "d,I\n-1,5\n"):
        with pytest.raises(ph.PhaseInputError):
            ph.parse_peak_list(bad)
    assert "3.135600" in ph.peak_list_to_text(r)


def _stick(d_list: list[float], inten: list[float], wl: Wavelength = CU) -> ph.StickPattern:
    ref = ph.parse_peak_list("\n".join(f"{d},{i}" for d, i in zip(d_list, inten, strict=True)))
    return ph.stick_pattern(ref, wl, (5.0, 90.0))


def test_matching_score_on_synthetic_data_and_candidate_wording() -> None:
    d_a = [3.1356, 1.9201, 1.6375, 1.3577]  # phase A: four strong lines
    stick_a = _stick(d_a, [100, 55, 30, 6])
    tt_a = [float(x) for x in stick_a.two_theta]
    observed = [
        tt_a[0] + 0.02,
        tt_a[1] - 0.03,
        tt_a[2] + 0.05,
        40.0,
    ]  # three of A (shifted a little) + an unrelated line
    m = ph.match_phase(observed, stick_a, (10.0, 70.0), tolerance=0.1)
    # 1.3577 A is at 69.1 deg (in range) but weak (6 %) -> not "strong"
    assert (m.n_strong, m.n_matched) == (3, 3) and m.score == pytest.approx(1.0)
    assert m.label.startswith("candidate") and "identified" not in m.label
    assert m.explained_fraction == pytest.approx(3 / 4)
    # a different phase explains less
    stick_b = _stick([2.5, 2.0, 1.5], [100, 80, 60])
    mb = ph.match_phase(observed, stick_b, (10.0, 70.0), tolerance=0.1)
    assert mb.score == 0.0 and mb.label.startswith("no match")
    ranked = ph.rank_candidates([mb, m])
    assert ranked[0].name == m.name
    # a tight tolerance rejects the shifted lines; the d tolerance mode agrees on a generous value
    tight = ph.match_phase(observed, stick_a, (10.0, 70.0), tolerance=0.01)
    assert tight.n_matched < 3
    in_d = ph.match_phase(observed, stick_a, (10.0, 70.0), tolerance=0.02, tolerance_mode="d")
    assert in_d.n_matched == 3


def test_one_observed_peak_matches_only_one_reference_line_and_range_limits() -> None:
    stick = _stick([3.0, 2.99], [100, 100])  # two reference lines 0.04 deg apart
    m = ph.match_phase([29.8], stick, (10.0, 70.0), tolerance=0.2)
    assert m.n_strong == 2 and m.n_matched == 1
    out = ph.match_phase([29.8], stick, (40.0, 70.0), tolerance=0.2)
    assert out.n_strong == 0 and "no strong reference peak" in out.label
    with pytest.raises(ValueError):
        ph.match_phase([29.8], stick, (10, 70), tolerance=0.0)
