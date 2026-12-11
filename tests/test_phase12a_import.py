"""Phase 12a import pieces on synthetic inputs: EC-Lab settings (.mps), the shared technique table, file-name tokens (EC-Lab suffix without
channel, DDMMYYYY dates, ``2p0mgLFP`` mass), ISO start times, step-order chaining of member times, and declining a proposed series."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest

from kabal.core.detect import companion_export_of, detect_file_format, detect_technique
from kabal.core.filename_tokens import parse_filename_date, parse_mass_token, parse_state, split_ec_lab_suffix
from kabal.core.linking import (
    extract_filename_metadata,
    group_datasets_into_experiments,
    parse_datetime_flexible,
    sequential_time_offsets,
    split_groups,
)
from kabal.core.model import CURRENT_COL, TIME_COL, VOLTAGE_COL, DatasetMetadata
from kabal.core.parsers.biologic_mps import (
    attach_protocols,
    match_technique_index,
    parse_biologic_mps,
    programmed_current_A,
    programmed_step,
)
from kabal.core.segmentation import segment_timeseries
from kabal.core.techniques import CYCLING_TECHNIQUES, is_cycling, normalize_technique, technique_from_tag

MU = "\xb5"  # µ as EC-Lab writes it (Windows-1252 byte 0xB5)


def _mps_text(decimal: str = ".") -> str:
    def n(x: str) -> str:
        return x.replace(".", decimal)

    def row(label: str, value: str) -> str:
        return f"{label:<20}{value:<20}\r\n"

    def bcd(is1: str, unit: str) -> str:
        return (
            "Battery Capacity Determination\r\n" + row("Set I/C", "I") + row("Is1", n(is1)) + row("unit Is1", unit)
            + row("I1 sign", "> 0") + row("EM1 (V)", n("4.000")) + row("Set I/C", "I") + row("Is2", n("-" + is1))
            + row("unit Is2", unit)
        )  # fmt: skip

    return (
        "EC-LAB SETTING FILE\r\n\r\nNumber of linked techniques : 4\r\n\r\nDevice : VMP-300\r\n\r\n"
        "Technique : 1\r\n" + bcd("2.000", f"{MU}A") + "\r\n"
        "Technique : 2\r\nLoop\r\n" + row("goto Ne", "1") + row("nt times", "6") + "\r\n"
        "Technique : 3\r\n" + bcd("1.500", "mA") + "\r\n"
        "Technique : 4\r\nLoop\r\n" + row("goto Ne", "3") + row("nt times", "5") + "\r\n"
    )


@pytest.mark.parametrize("decimal", [".", ","])
def test_mps_programmed_currents_units_decimal_and_loops(tmp_path: Path, decimal: str) -> None:
    p = tmp_path / "cell.mps"
    p.write_bytes(_mps_text(decimal).encode("cp1252"))
    assert detect_file_format(p) == "biologic_mps"
    proto = parse_biologic_mps(p)
    assert [t.index for t in proto.techniques] == [1, 2, 3, 4]
    assert [t.name for t in proto.techniques] == ["Battery Capacity Determination", "Loop", "Battery Capacity Determination", "Loop"]
    assert not proto.warnings
    s1 = programmed_step(proto, 1)
    assert s1["first_A"] == pytest.approx(2e-6) and s1["second_A"] == pytest.approx(-2e-6)
    assert s1["loop_repeats"] == 6 and s1["executions"] == 7
    s3 = programmed_step(proto, 3)
    assert programmed_current_A(s3) == pytest.approx(1.5e-3)
    assert s3["executions"] == 6
    assert programmed_step(proto, 99) is None


def test_mps_rejects_other_files_and_attach_matches_root_and_step(tmp_path: Path) -> None:
    bad = tmp_path / "x.mps"
    bad.write_text("not a settings file\n")
    with pytest.raises(ValueError):
        parse_biologic_mps(bad)
    p = tmp_path / "26062026_cell_2p0mgLFP.mps"
    p.write_bytes(_mps_text().encode("cp1252"))
    proto = parse_biologic_mps(p)
    assert match_technique_index(proto, "26062026_cell_2p0mgLFP_03_BCD.mpr") == 3
    assert match_technique_index(proto, "26062026_cell_2p0mgLFP_03_BCD_LOOP.txt") == 3
    assert match_technique_index(proto, "other_cell_03_BCD.mpr") is None
    df = pd.DataFrame({TIME_COL: [10.0, 20.0, 30.0]})
    meta = DatasetMetadata(name="m", source_filename="26062026_cell_2p0mgLFP_03_BCD.mpr")
    other = DatasetMetadata(name="o", source_filename="unrelated.mpr")
    assert attach_protocols([(df, meta), (df, other)], [proto]) == []
    step = meta.header_extra["ec_lab_protocol"]
    assert step["technique_index"] == 3 and step["t_start_s"] == 10.0 and step["t_end_s"] == 30.0
    assert "ec_lab_protocol" not in other.header_extra
    meta5 = DatasetMetadata(name="m5", source_filename="26062026_cell_2p0mgLFP_05_BCD.mpr")
    assert attach_protocols([(df, meta5)], [proto]) == ["26062026_cell_2p0mgLFP_05_BCD.mpr: technique 5 is not in 26062026_cell_2p0mgLFP.mps"]


def test_one_technique_table() -> None:
    for tag in ("BCD", "bcd", "GCPL", "GCPL2", "GCPL7", "MB", "CP"):
        assert technique_from_tag(tag) == "cycling", tag
    assert technique_from_tag("PEIS") == "peis" and technique_from_tag("OCV") == "ocv" and technique_from_tag("XYZ") is None
    assert {"bcd", "gcpl3", "mb", "cycling"} <= set(CYCLING_TECHNIQUES)
    assert is_cycling("BCD") and is_cycling("gcpl5") and not is_cycling("peis")
    assert normalize_technique("bcd") == "cycling"


def test_ec_lab_suffix_with_and_without_channel() -> None:
    s = split_ec_lab_suffix("root_part_01_BCD")
    assert (s.user_stem, s.sequence_index, s.technique, s.channel) == ("root_part", 1, "BCD", None)
    s = split_ec_lab_suffix("root__03_MB_C04")
    assert (s.user_stem, s.sequence_index, s.technique, s.channel) == ("root", 3, "MB", 4)
    s = split_ec_lab_suffix("root_PEISFINAL")
    assert (s.user_stem, s.sequence_index, s.technique) == ("root", None, "PEIS")
    s = split_ec_lab_suffix("root_09_BCD_LOOP")
    assert (s.user_stem, s.sequence_index) == ("root", 9)
    # a user word is never taken for a technique without the channel
    assert split_ec_lab_suffix("cell_02_Pellet").user_stem == "cell_02_Pellet"
    # a trailing _OCV of an XRD name stays the pristine state
    assert parse_state("x_OCV") == "pristine"


def test_filename_dates_and_sanity() -> None:
    assert parse_filename_date("26062026_cell_01_BCD.mpr") == date(2026, 6, 26)
    assert parse_filename_date("2026_9_22_Cyc_B24_x_XCL08__03_MB_C04.mpr") == date(2026, 9, 22)
    assert parse_filename_date("20260922_x.mpr") == date(2026, 9, 22)
    assert parse_filename_date("32132026_x.mpr") is None  # day 32, month 13: not a date
    assert parse_filename_date("cell_without_date.mpr") is None


def test_mass_token_and_description_fallback() -> None:
    m = parse_mass_token("26062026_cell_LI-2p00_2p0mgLFP_01_BCD.mpr")
    assert m is not None and m.mass_g == pytest.approx(2.0e-3) and m.material == "LFP" and m.token == "2p0mgLFP"
    assert parse_mass_token("x_5p00mg-Composite_XCL08.mpr") is None  # bare mg: what it is the mass of is not written
    assert parse_mass_token("x_0p001mgLFP.mpr") is None  # below 0.01 mg
    fn = extract_filename_metadata("26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP_05_BCD.mpr")
    assert fn["base_name"] == "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"
    assert fn["sequence_index"] == 5 and fn["technique"] == "BCD" and fn["channel"] is None
    assert fn["description"] == "PROJA-3_100Dips10G_PelletSE_LI-2p00"
    assert fn["active_mass_g"] == pytest.approx(2.0e-3) and fn["composition"] == "LFP"
    assert fn["filename_date"] == date(2026, 6, 26)
    # a name WITH batch and cell keeps the Phase 11g description rule and reads no mass
    fn2 = extract_filename_metadata("2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr")
    assert fn2["active_mass_g"] is None and fn2["cell_id"] == "XCL08"


def test_iso_start_times_with_fractional_seconds_are_parsed() -> None:
    assert parse_datetime_flexible("2026-07-12T10:59:36.717000") == datetime(2026, 7, 12, 10, 59, 36, 717000, tzinfo=UTC)
    assert parse_datetime_flexible("2026-09-22") == datetime(2026, 9, 22, tzinfo=UTC)


def test_sequential_offsets_chain_only_restarted_members() -> None:
    # step 3 restarted its clock at 0 (no time of day to place it): moved after step 1
    offsets, moved = sequential_time_offsets([(1, 0.0, 100.0, 0.0), (3, 0.0, 50.0, 0.0)])
    assert moved and offsets == [0.0, 100.0]
    # continuous linked protocol: untouched
    offsets, moved = sequential_time_offsets([(1, 0.0, 100.0, 0.0), (3, 100.5, 150.0, 0.0)])
    assert not moved and offsets == [0.0, 0.0]
    # interleaved linked-technique split (one file of discharges, one of charges): never moved
    offsets, moved = sequential_time_offsets([(3, 10.0, 900.0, 0.0), (5, 60.0, 950.0, 0.0)])
    assert not moved
    # a member without a step number: nothing is chained
    assert sequential_time_offsets([(1, 0.0, 10.0, 0.0), (None, 0.0, 5.0, 0.0)]) == ([0.0, 0.0], False)


def _cc_file(name: str, current: float, t0: float, started: str | None) -> tuple[pd.DataFrame, DatasetMetadata]:
    t, i = [], []
    now = t0
    for sign in (+1, -1, +1, -1):
        for _ in range(20):
            t.append(now)
            i.append(sign * current)
            now += 10.0
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: [3.0] * len(t), CURRENT_COL: i})
    seg, first = segment_timeseries(df, first_half_cycle="charge")
    meta = DatasetMetadata(name=name, source_filename=name, technique="cycling", first_half_cycle=first)
    if started:
        meta.header_extra["started"] = started
    return seg, meta


def test_linked_bcd_files_form_one_experiment_and_can_be_split() -> None:
    root = "26062026_cellX_2p0mgLFP"
    items = [
        _cc_file(f"{root}_01_BCD.mpr", 2e-6, 0.0, "2026-07-12T10:59:36.717000"),
        _cc_file(f"{root}_03_BCD.mpr", 5e-6, 800.0, "2026-07-12T10:59:36.717000"),
        _cc_file(f"{root}_05_BCD.mpr", 1e-6, 1600.0, "2026-07-12T10:59:36.717000"),
    ]
    groups = group_datasets_into_experiments(items)
    assert len(groups) == 1
    g = groups[0]
    assert [m.sequence_index for m in sorted(g.members, key=lambda m: m.sequence_index)] == [1, 3, 5]
    assert g.start_date == "2026-07-12" and g.start_date_source == "file"
    assert g.active_mass_g == pytest.approx(2.0e-3) and g.active_mass_source == "filename" and not g.active_mass_confirmed
    assert g.composition == "LFP" and g.description == "cellX"
    assert "cellX" in g.name and "2026-07-12" in g.name
    split = split_groups(groups, {g.base_name})
    assert len(split) == 3 and all(len(s.members) == 1 for s in split)
    assert split_groups(groups, {"another root"}) == groups


def test_filename_date_is_the_fallback_and_is_checked_against_acquisition() -> None:
    root = "26062026_cellY_2p0mgLFP"
    g = group_datasets_into_experiments([_cc_file(f"{root}_01_BCD.mpr", 2e-6, 0.0, None)])[0]
    assert g.start_date == "2026-06-26" and g.start_date_source == "filename"
    g = group_datasets_into_experiments([_cc_file(f"{root}_01_BCD.mpr", 2e-6, 0.0, "2026-06-01T08:00:00")])[0]
    assert g.start_date == "2026-06-01"
    assert any("is after the acquisition start" in w for w in g.conflict_warnings)


def test_companion_exports_and_helper_formats(tmp_path: Path) -> None:
    mpr = tmp_path / "cell_01_BCD.mpr"
    mpr.write_bytes(b"BIO-LOGIC MODULAR FILE\x00")
    txt = tmp_path / "cell_01_BCD.txt"
    txt.write_text("cycle number\tQ discharge/mA.h\t\n0\t0\n")
    lonely = tmp_path / "other.txt"
    lonely.write_text("a\tb\n1\t2\n")
    assert companion_export_of(txt, [mpr, txt]) == "cell_01_BCD.mpr"
    assert companion_export_of(lonely, [mpr, lonely]) is None
    assert companion_export_of(mpr, [mpr, txt]) is None
    log = tmp_path / "cell_01_BCD.mpl"
    log.write_text("EC-Lab LOG FILE\n\nBattery Capacity Determination\n")
    assert detect_file_format(log) == "biologic_log"
    assert detect_technique(tmp_path / "cell_01_BCD.mpr", detected_format="biologic_mpr") == "cycling"
