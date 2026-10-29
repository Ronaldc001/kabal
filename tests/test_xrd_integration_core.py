"""Phase 11b core: XRD files recognised by CONTENT, filename tokens with the "p" decimal convention, counting-statistics peak test."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.detect import detect_file_format
from kabal.core.xrd import peaks as pk
from kabal.core.xrd.detect import detect_xrd_format
from kabal.core.xrd.filename import match_experiments, parse_potential_token, parse_xrd_filename
from kabal.core.xrd.formats import parse_xrd_file
from tests.xrd_fixtures import build_stoe_raw, synthetic_pattern, write_ascii_xy

XRDML = """<?xml version="1.0" encoding="UTF-8"?>
<xrdMeasurements xmlns="http://www.xrdml.com/XRDMeasurement/1.5">
 <xrdMeasurement><scan><dataPoints>
  <positions axis="2Theta" unit="deg"><startPosition>10.0</startPosition><endPosition>10.4</endPosition></positions>
  <counts unit="counts">10 20 30 40 50</counts></dataPoints></scan></xrdMeasurement></xrdMeasurements>"""


# ---------------------------------------------------------------------------------------------------- detection by content


def test_stoe_raw_is_recognised_whatever_the_extension(tmp_path: Path) -> None:
    _x, y, _ = synthetic_pattern()
    data = build_stoe_raw(np.round(y))
    for name in ("a.raw", "a.dat", "a.bin", "a"):
        f = tmp_path / name
        f.write_bytes(data)
        assert detect_xrd_format(f) == "stoe_raw", name
    assert parse_xrd_file(tmp_path / "a.dat").format == "stoe_raw"


def test_a_raw_file_of_another_instrument_is_not_xrd(tmp_path: Path) -> None:
    f = tmp_path / "other.raw"
    f.write_bytes(b"RAW2\x00\x00" + bytes(2000))
    assert detect_xrd_format(f) is None


def test_ascii_pattern_is_recognised_whatever_the_extension(tmp_path: Path) -> None:
    x, y, _ = synthetic_pattern(end=20.0)
    for name in ("p.xy", "p.dat", "p.xye", "p.txt", "p.raw"):  # a text file called .raw is still an ASCII pattern
        write_ascii_xy(tmp_path / name, x, np.round(y))
        assert detect_xrd_format(tmp_path / name) == "ascii", name


def test_xrdml_by_xml_root(tmp_path: Path) -> None:
    f = tmp_path / "s.txt"
    f.write_text(XRDML, encoding="utf-8")
    assert detect_xrd_format(f) == "xrdml"
    g = tmp_path / "other.xml"
    g.write_text('<?xml version="1.0"?><root><a>1</a></root>', encoding="utf-8")
    assert detect_xrd_format(g) is None


def test_electrochemistry_files_are_never_claimed(tmp_path: Path) -> None:
    mpt = tmp_path / "x.mpt"
    mpt.write_text(
        "EC-Lab ASCII FILE\nNb header lines : 3\n"
        + "\n".join(f"{i * 0.5:.2f}\t{3.0 + i * 0.001:.4f}" for i in range(60)),
        encoding="utf-8",
    )
    assert detect_xrd_format(mpt) is None
    # a headerless two-column time / voltage table sampled every second is not a diffraction pattern (step > 1 deg)
    ts = tmp_path / "ts.txt"
    ts.write_text("\n".join(f"{i * 5.0:.1f} {3.0 + i * 0.001:.4f}" for i in range(60)), encoding="utf-8")
    assert detect_xrd_format(ts) is None
    # four columns
    four = tmp_path / "four.txt"
    four.write_text("\n".join(f"{10 + i * 0.01:.2f} 1 2 3" for i in range(60)), encoding="utf-8")
    assert detect_xrd_format(four) is None
    csv = tmp_path / "c.csv"
    csv.write_text("time/s,Ewe/V\n" + "\n".join(f"{i * 0.01:.2f},{3.0:.2f}" for i in range(60)), encoding="utf-8")
    assert detect_xrd_format(csv) is None
    assert detect_file_format(mpt) == "biologic_mpt"  # the electrochemistry detector is unchanged


def test_irregular_or_decreasing_two_theta_is_not_a_pattern(tmp_path: Path) -> None:
    f = tmp_path / "irregular.txt"
    f.write_text(
        "\n".join(
            f"{v:.3f} {10 + i}"
            for i, v in enumerate(np.cumsum(np.r_[10, np.random.default_rng(1).uniform(0.001, 0.5, 60)]))
        ),
        encoding="utf-8",
    )
    assert detect_xrd_format(f) is None
    g = tmp_path / "down.txt"
    g.write_text("\n".join(f"{70 - i * 0.015:.3f} {10 + i}" for i in range(60)), encoding="utf-8")
    assert detect_xrd_format(g) is None


# ---------------------------------------------------------------------------------------------------- filename tokens


@pytest.mark.parametrize(
    ("text", "volts"),
    [
        ("2p4V", 2.4),
        ("LI-3p05V", 3.05),
        ("B22_ZQ6_4p0V_first", 4.0),
        ("sample_3V.xy", 3.0),
        ("x_0p5V", 0.5),
        ("a_2.4V", 2.4),
    ],
)
def test_potential_uses_the_p_decimal_convention(text: str, volts: float) -> None:
    got = parse_potential_token(text)
    assert got is not None and got[0] == pytest.approx(volts)


@pytest.mark.parametrize(
    ("text", "volts", "token"),
    [
        ("PSD7010_B21_ZQ6_Dischargeat_-0p13V", -0.13, "-0p13V"),  # the sign is part of the potential (A1)
        ("PSD7010_B21_ZQ6_Dischargeat_m0p13V", -0.13, "m0p13V"),
        ("B21_ZQ6_Chargeat_-2p5V_x", -2.5, "-2p5V"),
        ("LI-3p05V", 3.05, "3p05V"),  # a "-" glued to letters is a separator, not a sign
        ("B22_Li-2p4V_first", 2.4, "2p4V"),
        ("x_+1p2V", 1.2, "+1p2V"),
    ],
)
def test_signed_potentials_keep_their_sign(text: str, volts: float, token: str) -> None:
    got = parse_potential_token(text)
    assert got is not None and got[0] == pytest.approx(volts) and got[1] == token
    assert parse_xrd_filename(text + ".raw").potential_V == pytest.approx(volts)


@pytest.mark.parametrize(
    "text", ["Item0p1V", "V2S3_pristine", "PSD7004_LPSCL_RC", "1M_electrolyte", "2p4Volt", "B22_V3"]
)
def test_no_potential_where_there_is_none(text: str) -> None:
    assert parse_potential_token(text) is None


def test_filename_tokens() -> None:
    t = parse_xrd_filename("PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw")
    assert (t.batch, t.cell_id, t.date, t.potential_V) == ("B21", None, "2026-10-13", None)
    t2 = parse_xrd_filename("2026-10-06_B22_ZQ6_LI-3p05V.xy")
    assert (t2.batch, t2.cell_id, t2.date) == ("B22", "ZQ6", "2026-10-06")
    assert t2.potential_V == pytest.approx(3.05) and t2.potential_token == "3p05V"
    t3 = parse_xrd_filename("b22_ses08_2p4V.dat")
    assert (
        t3.batch == "B22" and t3.potential_V == pytest.approx(2.4) and t3.cell_id is None
    )  # lower-case cell tokens are not read
    t4 = parse_xrd_filename("20261006_B24_XCL08_2p4V.xy")
    assert (t4.batch, t4.cell_id, t4.date) == ("B24", "XCL08", "2026-10-06")


def test_only_batch_and_cell_are_matched_to_an_experiment() -> None:
    exps = [
        {"experiment_id": "EXP-1", "batch": "B22", "cell_id": "ZQ6"},
        {"experiment_id": "EXP-2", "batch": "B22", "cell_id": "ZQ6"},  # same batch and cell (rule 18): ambiguous
        {"experiment_id": "EXP-3", "batch": "B22", "cell_id": "XCL08"},
    ]
    t = parse_xrd_filename("x_B22_ZQ6_2p4V.xy")
    assert match_experiments(t, exps) == ["EXP-1", "EXP-2"]
    assert match_experiments(parse_xrd_filename("x_B22_XCL08_2p4V.xy"), exps) == ["EXP-3"]
    assert match_experiments(parse_xrd_filename("x_B22.xy"), exps) == []  # a batch alone identifies nothing


# ---------------------------------------------------------------------------------------------------- counting statistics


def test_poisson_test_removes_noise_bumps_and_reports_counts() -> None:
    rng = np.random.default_rng(7)
    x = np.arange(10.0, 40.0, 0.02)
    true = 100.0 + 400.0 * np.exp(-0.5 * ((x - 25.0) / 0.05) ** 2)
    raw = rng.poisson(true).astype(float)
    # a loose prominence and no noise floor would keep many noise bumps: the Poisson test must drop the weak ones
    found = pk.detect_peaks(x, raw, prominence_rel=0.005, min_distance_deg=0.1, noise_sigmas=0.0)
    res = pk.poisson_filter(found, raw - 100.0, raw, k=3.0)
    assert res.n_before == len(found) > 1
    assert res.n_after < res.n_before
    assert any(abs(p.two_theta - 25.0) < 0.1 for p in res.kept)
    for p in res.kept:
        assert (raw - 100.0)[p.index] > 3.0 * np.sqrt(raw[p.index])
    assert pk.poisson_filter(found, raw - 100.0, raw, k=None).n_after == len(found)
    # a larger k keeps fewer peaks
    assert pk.poisson_filter(found, raw - 100.0, raw, k=10.0).n_after <= res.n_after


def test_technique_filter_options_come_from_the_techniques_present() -> None:
    from kabal.core.techniques import filter_options

    assert filter_options({}) == {}
    assert filter_options({"cycling": {"cycling"}, "xrd": {"xrd"}}) == {"GCPL/MB": "cycling", "XRD": "xrd"}
    inv = {"xrd": {"xrd"}, "ocv": {"ocv"}, "eis": {"peis"}, "cycling": {"cycling", "mb"}, "cv": {"cv"}}
    assert list(filter_options(inv).items()) == [
        ("GCPL/MB", "cycling"),
        ("PEIS", "eis"),
        ("CV", "cv"),
        ("OCV", "ocv"),
        ("XRD", "xrd"),
    ]
    assert filter_options({"eis": {"geis"}}) == {"GEIS": "eis"} and filter_options({"eis": {"peis", "geis"}}) == {
        "EIS": "eis"
    }
