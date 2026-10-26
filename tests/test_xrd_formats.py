"""Phase 11.1: XRD file readers (STOE .raw, generic ASCII, .xrdml) and the wavelength rule."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.xrd.formats import (
    parse_ascii,
    parse_stoe_raw,
    parse_xrd_file,
    parse_xrdml,
    sniff_xrd_format,
)
from kabal.core.xrd.model import (
    Wavelength,
    WavelengthRequired,
    XrdParseError,
    identify_radiation,
    require_wavelength,
)
from tests.xrd_fixtures import LOCAL_XRD, build_stoe_raw, synthetic_pattern


def test_synthetic_stoe_raw_round_trip(tmp_path: Path) -> None:
    x, y, _ = synthetic_pattern()
    counts = np.round(y)
    f = tmp_path / "a.raw"
    f.write_bytes(build_stoe_raw(counts, name="SCAN_A", comment="first heat"))
    scan = parse_xrd_file(f)
    assert scan.format == "stoe_raw"
    np.testing.assert_array_equal(scan.intensity, counts)
    np.testing.assert_allclose(scan.two_theta, x, atol=1e-9)
    assert scan.name == "SCAN_A" and scan.comment == "first heat"
    assert scan.acquired_at == "2026-10-05T15:49:00"
    assert scan.wavelength.source == "file" and scan.wavelength.radiation == "Cu"
    assert scan.wavelength.ratio is None  # the third header value is unverified and not used
    assert len(scan.file_hash) == 64 and scan.source_filename == "a.raw"


def test_stoe_raw_errors_name_the_problem(tmp_path: Path) -> None:
    bad = tmp_path / "x.raw"
    bad.write_bytes(b"NOT A STOE FILE" + bytes(100))
    with pytest.raises(XrdParseError, match="not a supported XRD file"):
        parse_xrd_file(bad)
    short = tmp_path / "short.raw"
    short.write_bytes(b"RAW_1.06Powdat" + bytes(500))
    with pytest.raises(XrdParseError, match="too short"):
        parse_stoe_raw(short)
    data = bytearray(build_stoe_raw(np.arange(100.0)))
    trunc = tmp_path / "trunc.raw"
    trunc.write_bytes(bytes(data[: 2560 + 40]))
    with pytest.raises(XrdParseError, match="fewer than"):
        parse_stoe_raw(trunc)


def test_ascii_two_and_three_columns_comments_and_wavelength(tmp_path: Path) -> None:
    f = tmp_path / "p.xye"
    f.write_text("# Cu Kalpha1 scan\n# wavelength = 1.5406\n10.0 5 2.2\n10.1 6 2.4\n10.2 7 2.6\n", encoding="utf-8")
    s = parse_ascii(f)
    assert s.esd is not None and s.esd.tolist() == [2.2, 2.4, 2.6]
    assert s.wavelength.ka1 == pytest.approx(1.5406) and s.wavelength.source == "file"
    g = tmp_path / "q.xy"
    g.write_text("10;5\n10,1;6\n", encoding="utf-8")
    with pytest.raises(XrdParseError):
        parse_ascii(g)  # fewer than 3 points
    h = tmp_path / "semi.csv"
    h.write_text("10,0;5\n10,5;6\n11,0;7\n", encoding="utf-8")
    s2 = parse_ascii(h)
    np.testing.assert_allclose(s2.two_theta, [10.0, 10.5, 11.0])
    assert not s2.wavelength.known and s2.warnings


def test_ascii_rejects_non_monotonic_and_garbage_lines(tmp_path: Path) -> None:
    f = tmp_path / "bad.xy"
    f.write_text("10 1\n9 2\n11 3\n", encoding="ascii")
    with pytest.raises(XrdParseError, match="strictly increasing"):
        parse_xrd_file(f)
    g = tmp_path / "bad2.xy"
    g.write_text("10 1\n11 2\n12 3\nabc def\n", encoding="ascii")
    with pytest.raises(XrdParseError, match="not understood"):
        parse_xrd_file(g)


XRDML = """<?xml version="1.0" encoding="UTF-8"?>
<xrdMeasurements xmlns="http://www.xrdml.com/XRDMeasurement/1.5">
 <xrdMeasurement measurementType="Scan" status="Completed">
  <usedWavelength intended="Cu(1.54060)">
   <kAlpha1 unit="Angstrom">1.540598</kAlpha1><kAlpha2 unit="Angstrom">1.544426</kAlpha2>
   <ratioKAlpha2KAlpha1>0.5</ratioKAlpha2KAlpha1>
  </usedWavelength>
  <sample><id>SiTest</id></sample>
  <scan appendNumber="0" mode="Continuous" scanAxis="Gonio">
   <header><startTimeStamp>2026-10-05T15:49:00+02:00</startTimeStamp></header>
   <dataPoints>
    <positions axis="2Theta" unit="deg"><startPosition>10.0</startPosition><endPosition>10.4</endPosition></positions>
    <commonCountingTime unit="seconds">2.5</commonCountingTime>
    <counts unit="counts">10 20 30 40 50</counts>
   </dataPoints>
  </scan>
 </xrdMeasurement>
</xrdMeasurements>
"""


def test_xrdml(tmp_path: Path) -> None:
    f = tmp_path / "s.xrdml"
    f.write_text(XRDML, encoding="utf-8")
    assert sniff_xrd_format(f) == "xrdml"
    s = parse_xrdml(f)
    np.testing.assert_allclose(s.two_theta, [10.0, 10.1, 10.2, 10.3, 10.4])
    assert s.intensity.tolist() == [10, 20, 30, 40, 50]
    assert s.wavelength.ka1 == pytest.approx(1.540598) and s.wavelength.ratio == 0.5 and s.wavelength.source == "file"
    assert s.time_per_step_s == 2.5 and s.acquired_at == "2026-10-05T15:49:00"


def test_wavelength_rule_and_radiation_names() -> None:
    with pytest.raises(WavelengthRequired, match="wavelength"):
        require_wavelength(Wavelength(), "the d axis")
    assert require_wavelength(Wavelength.from_radiation("Mo")) == pytest.approx(0.7093)
    assert identify_radiation(1.5406) == "Cu" and identify_radiation(0.7093) == "Mo"
    assert identify_radiation(1.2) == "custom" and identify_radiation(None) == "unknown"


# ---- validation against the user's real files (git-ignored; skipped where absent) ----------------------------------------

PAIRS = [
    ("PSD7002_V2S3-Mix.raw", "PSD7002_V2S3-Mix.xy"),
    ("PSD7004_2026_10_06_LPSCL_RC.raw", "PSD7004.xy"),
    ("PSD7013_V2S3_reactivo.raw", "PSD7013_V2S3_reactivo.xy"),
]


@pytest.mark.parametrize(("raw_name", "xy_name"), PAIRS)
def test_real_raw_equals_ascii_export_point_by_point(raw_name: str, xy_name: str) -> None:
    raw, xy = LOCAL_XRD / raw_name, LOCAL_XRD / xy_name
    if not (raw.is_file() and xy.is_file()):
        pytest.skip("local XRD files not present")
    a = parse_xrd_file(raw)
    b = parse_xrd_file(xy)
    assert a.n_points == b.n_points == 4000
    np.testing.assert_allclose(a.two_theta, b.two_theta, atol=5e-7, rtol=0)  # 2θ: ASCII has 3 decimals
    np.testing.assert_array_equal(a.intensity, b.intensity)
    assert a.wavelength.ka1 == pytest.approx(1.540598, abs=1e-6)


def test_real_raw_without_ascii_twin_reads_with_the_same_layout() -> None:
    f = LOCAL_XRD / "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw"
    if not f.is_file():
        pytest.skip("local XRD file not present")
    s = parse_xrd_file(f)
    assert s.n_points == 4000 and s.two_theta[0] == pytest.approx(10.0) and s.two_theta[-1] == pytest.approx(69.985)
    assert s.name.endswith("pristine") and s.acquired_at == "2026-10-13T14:58:00"
