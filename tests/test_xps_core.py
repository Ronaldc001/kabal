"""Phase 14a: PHI reader on synthetic byte-level files, detection by content, XPS file-name tokens, region labels, calibration."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest

from kabal.core.techniques import filter_options, tag_labels, technique_keys
from kabal.core.xps.calibration import (
    DEFAULT_C1S_EV,
    Calibration,
    apply_shift,
    compute_shift,
    measure_peak,
)
from kabal.core.xps.detect import detect_xps_format, phi_file_type
from kabal.core.xps.filename import (
    check_sign_hint,
    parse_xps_name,
    parse_xps_potential,
    tokens_for_file,
    xps_state_word,
)
from kabal.core.xps.formats_phi import parse_phi_bytes, parse_phi_file
from kabal.core.xps.lines import region_labels, region_line
from kabal.core.xps.model import STATES, XpsParseError
from tests.xps_fixtures import Region, axis, build_phi, c1s_survey_spectrum, gaussian

# ------------------------------------------------------------------------------------------------------------- reader


def test_spectrum_round_trip() -> None:
    data = c1s_survey_spectrum(282.0, s2p_centre=160.0)
    x = parse_phi_bytes(data, "a.spe")
    assert x.file_type == "SPECTRUM" and x.file_format == "phi-spe" and x.n_cycles == 1
    assert [r.name for r in x.regions] == ["Su1s", "C1s", "S2p"]
    su, c1s, _s2p = x.regions
    assert su.is_survey and su.n_points == 1376 and su.pass_energy_eV == 224.0
    assert c1s.atomic_number == 6 and c1s.intensity.shape == (1, 201)
    assert c1s.binding_energy[0] == pytest.approx(296.0) and c1s.binding_energy[-1] == pytest.approx(276.0)
    # float32 storage: the values come back to float32 precision, first value = highest binding energy
    expected = (1000.0 + gaussian(axis(296.0, -0.1, 201), 282.0, 1.2, 2e4)).astype(np.float32)
    np.testing.assert_array_equal(c1s.intensity[0], expected.astype(float))
    assert x.position_name == "B25_035V_Dch_01" and x.position_id == 14
    assert x.acquired_date == "2026-11-09" and x.photon_energy_eV == pytest.approx(1486.6)
    assert x.work_function_eV == pytest.approx(4.382) and x.analyser_angle_deg == pytest.approx(45.0)
    assert x.header["Channel Info"] == ["1 1 1.165", "2 1 1.112"]  # repeated keys keep every value
    assert len(x.file_hash) == 64


def test_depth_profile_cycles_and_tables() -> None:
    n_cyc = 3
    be = axis(175.0, -0.1, 201)
    y = np.stack([500 + gaussian(be, 161.5, 1.0, 4000 * (1 - 0.1 * c)) for c in range(n_cyc)])
    c = np.stack([800 + gaussian(axis(296.0, -0.1, 201), 284.8, 1.2, 3000 * (1 - 0.3 * k)) for k in range(n_cyc)])
    times = np.array([[90, 180, 270], [90, 180, 270]], dtype=float)
    areas = np.array([[10, 9, 8], [5, 4, 3]], dtype=float)
    data = build_phi(
        [Region("C1s", 6, 296.0, -0.1, c, 55.0), Region("S2p", 16, 175.0, -0.1, y, 55.0)],
        file_type="DEPTHPRO",
        tables={"s": times, "c/s * eV": areas},
    )
    x = parse_phi_bytes(data, "p.pro")
    assert x.is_depth_profile and x.file_format == "phi-pro" and x.n_cycles == n_cyc
    assert x.regions[1].intensity.shape == (3, 201)
    np.testing.assert_allclose(x.regions[1].intensity[2], y[2].astype(np.float32))
    np.testing.assert_array_equal(x.tables["s"], times)
    np.testing.assert_array_equal(x.tables["c/s * eV"], areas)
    assert x.sputter_mode == "Alternating"


def _corrupt(data: bytes, pos: int, value: int) -> bytes:
    b = bytearray(data)
    struct.pack_into("<i", b, pos, value)
    return bytes(b)


def _desc_pos(data: bytes, k: int) -> int:
    return data.index(b"EOFH\r\n") + 6 + 16 + 96 * k


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d[:-4], "outside the file"),
        (lambda d: d + b"\x00\x00\x00\x00", "file has"),
        (lambda d: _corrupt(d, _desc_pos(d, 1) + 20, 199), "the header says 201 points"),
        (lambda d: _corrupt(d, _desc_pos(d, 1) + 76, 800), "data bytes"),
        (lambda d: _corrupt(d, _desc_pos(d, 1), 5), "numbered 5"),
        (lambda d: _corrupt(d, d.index(b"EOFH\r\n") + 6 + 12, 32), "block header"),
        (lambda d: d.replace(b"c/s", b"cps", 1), "intensity unit"),
        (lambda d: d.replace(b"f4", b"f8", 1), "float32"),
        (lambda d: d.replace(b"NoSpectralReg: 2", b"NoSpectralReg: 3"), "announces 3 regions"),
        (lambda d: d.replace(b"FileType: SPECTRUM", b"FileType: LINESCAN"), "LINESCAN"),
        (lambda d: d.replace(b"EOFH\r\n", b"XXXX\r\n"), "EOFH"),
        (lambda d: d.replace(b"SOFH", b"SOFX", 1), "Not a PHI"),
        (lambda d: d.replace(b"276.0000 296.0000", b"275.0000 296.0000", 1), "does not end at 275"),
    ],
)
def test_every_consistency_check_rejects_a_corrupted_file(mutate, message) -> None:
    good = c1s_survey_spectrum()
    parse_phi_bytes(good)  # the unmodified file reads
    with pytest.raises(XpsParseError, match=message):
        parse_phi_bytes(mutate(good))


def test_detection_by_content_not_extension(tmp_path: Path) -> None:
    for name in ("a.spe", "b.txt", "c.pro", "noext"):
        p = tmp_path / name
        p.write_bytes(c1s_survey_spectrum())
        assert detect_xps_format(p) == "phi"
        assert phi_file_type(p) == "SPECTRUM"
    other = tmp_path / "x.spe"
    other.write_text("time/s\tEwe/V\n0\t1\n", encoding="utf-8")
    assert detect_xps_format(other) is None
    assert detect_xps_format(tmp_path / "missing.spe") is None
    assert parse_phi_file(tmp_path / "a.spe").source_filename == "a.spe"
    with pytest.raises(XpsParseError, match="Cannot read"):
        parse_phi_file(tmp_path / "missing.spe")


# ------------------------------------------------------------------------------------------------------------- names


@pytest.mark.parametrize(
    ("token", "volts"),
    [("035V", 0.35), ("21V", 2.1), ("-013V", -0.13), ("013V", 0.13), ("05V", 0.5), ("3V", 3.0), ("2p1V", 2.1), ("+21V", 2.1)],
)
def test_xps_potential_has_an_implicit_decimal_after_the_first_digit(token, volts) -> None:
    assert parse_xps_potential(token) == pytest.approx(volts)


@pytest.mark.parametrize("token", ["V", "35", "B25", "035v", "0x5V", "Dch"])
def test_not_a_potential(token) -> None:
    assert parse_xps_potential(token) is None


def test_state_abbreviations_and_known_words() -> None:
    assert xps_state_word("prist") == "pristine"
    assert xps_state_word("Dch") == "discharged" and xps_state_word("DCH") == "discharged"
    assert xps_state_word("Ch") == "charged"
    assert xps_state_word("Dischargeat") == "discharged" and xps_state_word("OCV") == "pristine"
    assert xps_state_word("01") is None and xps_state_word("Cl") is None


def test_position_names_of_the_users_files() -> None:
    t = parse_xps_name("B25_035V_Dch_01")
    assert (t.batch, t.potential_V, t.potential_token, t.state) == ("B25", pytest.approx(0.35), "035V", "discharged")
    t = parse_xps_name("B21_21V_Ch_01")
    assert (t.batch, t.potential_V, t.state) == ("B21", pytest.approx(2.1), "charged")
    t = parse_xps_name("B21_-013V_Dch_03")
    assert (t.potential_V, t.state) == (pytest.approx(-0.13), "discharged")
    t = parse_xps_name("B25_prist_01")
    assert (t.batch, t.potential_V, t.state) == ("B25", None, "pristine")
    # the file name gives the same tokens when the header has no position name
    t = tokens_for_file("Ronal_01_172_19_B21_-013V_Dch_03.spe", None)
    assert (t.batch, t.potential_V, t.state) == ("B21", pytest.approx(-0.13), "discharged")
    assert tokens_for_file("whatever.spe", "B25_05V_Dch_01").potential_V == pytest.approx(0.5)


def test_check_sign_hint() -> None:
    assert check_sign_hint("discharged", 0.13)  # "013V" with the minus missing
    assert not check_sign_hint("discharged", 0.35)  # 035V is a real discharged potential
    assert not check_sign_hint("discharged", -0.13)
    assert not check_sign_hint("charged", 0.13)
    assert not check_sign_hint("discharged", None)
    assert not check_sign_hint("discharged", 0.0)


def test_states_are_the_xrd_words() -> None:
    from kabal.core.xrd.evolution import STATES as XRD_STATES

    assert set(STATES) == set(XRD_STATES)


# ------------------------------------------------------------------------------------------------------------- labels


def test_region_labels() -> None:
    assert region_line("S2p").label == "S 2p" and region_line("S2p").element == "S"
    assert region_line("Su1s", 111).survey and region_line("Su1s", 111).label == "Survey"
    assert region_line("V2p3", 23).label == "V 2p3"
    assert region_line("Cl2p").element == "Cl"
    assert region_line("weird name").label == "weird name"
    assert region_labels(["Su1s", "Ti2p", "C1s", "Ti2p", "Ti2p"], [111, 22, 6, 22, 22]) == [
        "Survey", "Ti 2p (1)", "C 1s", "Ti 2p (2)", "Ti 2p (3)",
    ]  # fmt: skip


# ------------------------------------------------------------------------------------------------------------- calibration


def _regions_and_data(data: bytes):
    x = parse_phi_bytes(data)
    regs = [(r.index, r.name, r.atomic_number) for r in x.regions]
    return regs, {r.index: (r.binding_energy, r.intensity[0]) for r in x.regions}


def test_measure_peak_recovers_a_synthetic_centre_between_grid_points() -> None:
    be = axis(296.0, -0.1, 201)
    y = 1000 + gaussian(be, 283.37, 1.2, 2e4)
    assert measure_peak(be, y) == pytest.approx(283.37, abs=0.01)
    assert measure_peak(be, y, 290.0, 280.0) == pytest.approx(283.37, abs=0.01)  # window bounds in any order
    with pytest.raises(ValueError, match="edge"):
        measure_peak(be, y, 290.0, 285.0)  # no peak inside: the maximum is the window edge
    with pytest.raises(ValueError, match="fewer than 3"):
        measure_peak(be, y, 283.0, 283.05)


def test_c1s_calibration_moves_every_region_by_the_same_shift() -> None:
    regs, data = _regions_and_data(c1s_survey_spectrum(282.0, s2p_centre=159.5))
    res = compute_shift(Calibration("c1s"), regs, data)
    assert res.ok and res.measured_eV == pytest.approx(282.0, abs=0.01)
    assert res.shift_eV == pytest.approx(DEFAULT_C1S_EV - 282.0, abs=0.01)
    s2p_be, s2p_y = data[3]
    # every region moves by the same shift (the S 2p maximum is pulled a little by its 1/2 partner, so compare with itself)
    assert measure_peak(apply_shift(s2p_be, res.shift_eV), s2p_y) == pytest.approx(measure_peak(s2p_be, s2p_y) + res.shift_eV, abs=1e-9)
    res2 = compute_shift(Calibration("c1s", reference_eV=285.0), regs, data)
    assert res2.shift_eV == pytest.approx(3.0, abs=0.01)


def test_internal_reference_needs_a_region_and_a_value() -> None:
    regs, data = _regions_and_data(c1s_survey_spectrum(282.0, s2p_centre=159.5))
    assert not compute_shift(Calibration("internal"), regs, data).ok
    assert "enter the binding energy" in compute_shift(Calibration("internal", region_index=3), regs, data).message
    res = compute_shift(Calibration("internal", reference_eV=161.6, region_index=3, window_lo_eV=158.0, window_hi_eV=160.5), regs, data)
    assert res.ok and res.measured_eV == pytest.approx(159.5, abs=0.02) and res.shift_eV == pytest.approx(2.1, abs=0.02)
    assert "S 2p" in res.message


def test_none_manual_and_missing_c1s() -> None:
    regs, data = _regions_and_data(c1s_survey_spectrum())
    assert compute_shift(Calibration(), regs, data).shift_eV == 0.0
    assert compute_shift(Calibration("manual", manual_shift_eV=1.25), regs, data).shift_eV == 1.25
    assert not compute_shift(Calibration("manual"), regs, data).ok
    no_c = [(1, "Su1s", 111)]
    res = compute_shift(Calibration("c1s"), no_c, {1: data[1]})
    assert not res.ok and "no C 1s region" in res.message


def test_calibration_json_round_trip_and_bad_json() -> None:
    cal = Calibration("internal", 161.6, 3, 158.0, 160.5, None)
    assert Calibration.from_json(cal.to_json()) == cal
    assert Calibration.from_json("not json") == Calibration()
    assert Calibration.from_json('{"reference": "bogus"}') == Calibration()
    assert Calibration.from_json(None) == Calibration()


# ------------------------------------------------------------------------------------------------------------- techniques


def test_xps_technique_tag_and_filter() -> None:
    assert technique_keys(["cycling"], has_xps=True) == ["cycling", "xps"]
    assert tag_labels(["xps"]) == ["XPS"]
    assert filter_options({"xps": {"xps"}}) == {"XPS": "xps"}


# ------------------------------------------------------------------------------------------------------------- answers 11-14


def test_sputter_info_shows_the_ion_source_as_the_header_gives_it() -> None:
    from kabal.core.xps.profile import MONATOMIC_AR_NOTE, profile_note, sputter_info

    header = {
        "SputterMode": "Alternating",
        "DepthCalDef": "1 Layer1 1 0.0000 0.0000 Ar+ 6.00 1.50 4 '2kV2x2_1myA' 2.000 120 5.00 0 0 1666 1202 125 2.0 2.0 0.30 -0.25 0.00 4.50 Ar",
    }
    info = sputter_info(header)
    assert info.source_text == "Ar+ '2kV2x2_1myA'" and info.is_monatomic_ar and info.mode == "Alternating"
    assert profile_note(info) == MONATOMIC_AR_NOTE
    assert "Monatomic Ar+ sputtering" in MONATOMIC_AR_NOTE and "unsputtered sample of the same state" in MONATOMIC_AR_NOTE
    other = sputter_info({"DepthCalDef": "1 L 1 0 0 C60+ 1.0 1.0 2 'x' 1"})
    assert other.source_text == "C60+ 'x'" and profile_note(other) is None
    assert sputter_info({}).source_text is None


def test_sample_kind_cycle_times_and_unverified_ticks() -> None:
    from kabal.core.xps.profile import SPUTTERED, SURFACE_ONLY, cycle_tick_labels, cycle_times, sample_kind

    assert sample_kind("DEPTHPRO", "Alternating") == SPUTTERED
    assert sample_kind("DEPTHPRO", "NoSputter") == SURFACE_ONLY
    assert sample_kind("SPECTRUM", None) == SURFACE_ONLY
    same = {"s": [[90.0, 180.0], [90.0, 180.0]]}
    assert cycle_times(same, "Alternating") == [90.0, 180.0]
    assert cycle_times(same, "NoSputter") is None  # the values of a NoSputter series look like elapsed times
    assert cycle_times({"s": [[1.0, 2.0], [3.0, 4.0]]}, "Alternating") is None  # regions disagree: not one time per cycle
    assert cycle_tick_labels(2, [90.0, 180.0]) == ["0 · 90 s (unverified)", "1 · 180 s (unverified)"]
    assert cycle_tick_labels(3, None) == ["0", "1", "2"]
    assert cycle_tick_labels(3, [90.0]) == ["0", "1", "2"]


def test_check_sign_threshold_is_a_parameter() -> None:
    assert check_sign_hint("discharged", 0.13)  # default 0.2 V
    assert not check_sign_hint("discharged", 0.13, below_V=0.1)
    assert check_sign_hint("discharged", 0.35, below_V=0.5)


def test_the_trailing_1_of_pro_names_is_ignored() -> None:
    t = tokens_for_file("Ronal_01_163_17_B21_05V_Dch_02_1.pro", None)
    assert (t.batch, t.potential_V, t.state) == ("B21", pytest.approx(0.5), "discharged")
    assert tokens_for_file("Ronal_01_163_17_B21_05V_Dch_02_1.pro", "B21_05V_Dch_02") == parse_xps_name("B21_05V_Dch_02")


# ------------------------------------------------------------------------------------------------------------- presets


def test_preset_validation_and_line_normalisation() -> None:
    from kabal.core.xps.presets import PresetError, make_preset, normalise_line

    assert normalise_line("Cl2p") == "Cl 2p" and normalise_line(" cl 2p ") == "Cl 2p" and normalise_line("S 2p") == "S 2p"
    for bad in ("Clx", "2p", "", "Cl 2p3/2"):
        with pytest.raises(PresetError):
            normalise_line(bad)
    p = make_preset(" Cl 2p3/2  (LPSCl) ", "Cl2p", 199.0, "own measurement")
    assert (p.name, p.line, p.reference_eV, p.source) == ("Cl 2p3/2 (LPSCl)", "Cl 2p", 199.0, "own measurement")
    with pytest.raises(PresetError, match="source"):
        make_preset("x", "Cl 2p", 199.0, "  ")
    with pytest.raises(PresetError, match="binding energy"):
        make_preset("x", "Cl 2p", None, "s")
    with pytest.raises(PresetError, match="between"):
        make_preset("x", "Cl 2p", 2000.0, "s")
    with pytest.raises(PresetError, match="name"):
        make_preset("", "Cl 2p", 199.0, "s")


def test_preset_calibration_matches_its_line_and_names_its_source() -> None:
    from kabal.core.xps.presets import make_preset, matching_region, presets_from_json, presets_to_json

    regs, data = _regions_and_data(c1s_survey_spectrum(282.0, s2p_centre=159.5))
    preset = make_preset("S 2p3/2 (test)", "S 2p", 161.6, "synthetic test value")
    idx = matching_region(preset, regs)
    assert idx == 3
    assert matching_region(make_preset("Ti", "Ti 2p", 458.0, "s"), regs) is None
    cal = preset.calibration(idx)
    res = compute_shift(cal, regs, data)
    internal = compute_shift(Calibration("internal", reference_eV=161.6, region_index=3), regs, data)
    assert res.ok and res.shift_eV == pytest.approx(internal.shift_eV)
    assert "S 2p3/2 (test)" in res.message and "synthetic test value" in res.message
    assert cal.label == "preset “S 2p3/2 (test)” (S 2p = 161.6 eV; source: synthetic test value)"
    assert Calibration.from_json(cal.to_json()) == cal  # the snapshot round-trips
    assert "choose a preset" in compute_shift(Calibration("preset"), regs, data).message
    # titanium measured three times per cycle: the first Ti 2p region is matched
    assert matching_region(make_preset("Ti", "Ti 2p", 458.0, "s"), [(1, "Su1s", 111), (2, "Ti2p", 22), (3, "C1s", 6), (4, "Ti2p", 22)]) == 2
    stored = presets_to_json([preset]).replace('"source": "synthetic test value"', '"source": ""')
    assert presets_from_json(stored) == []  # an entry that no longer validates is dropped, never guessed
    assert presets_from_json(presets_to_json([preset])) == [preset]


def test_mixed_references_warning() -> None:
    from kabal.core.xps.calibration import mixed_references_warning
    from kabal.core.xps.presets import make_preset

    p = make_preset("Cl 2p3/2 (LPSCl)", "Cl 2p", 199.0, "own")
    same = {"A": p.calibration(5), "B": p.calibration(4)}  # same preset, different region numbers: the same reference
    assert mixed_references_warning(same) is None
    mixed = {"A": p.calibration(5), "B": Calibration("c1s"), "C": Calibration("c1s", reference_eV=284.8)}
    msg = mixed_references_warning(mixed)
    assert msg is not None and "different energy references" in msg and "Cl 2p3/2 (LPSCl)" in msg and "B, C" in msg
