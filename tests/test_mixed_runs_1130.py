"""2026-11-30: an experiment that combines a BCD rate test with a long-cycling file from an earlier run (``..._05_BCD`` and
``..._05_BCD-2``) showed thousands of cycles. Synthetic files with known answers: the old merge (rows sorted by their own time) over-counts,
the run-aware merge gives the real count; the copy marker keeps the file in its series as a separate file; the file role is stored and
used; an implausible count is capped."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.rate import RateSettings
from kabal.core.cycle_check import (
    CAPPED_CYCLES,
    FileInfo,
    capped_cycles,
    check_cycle_count,
    near_identical,
    suggest_file_roles,
)
from kabal.core.filename_tokens import split_ec_lab_suffix
from kabal.core.linking import (
    MemberSpan,
    extract_filename_metadata,
    group_datasets_into_experiments,
    merge_experiment_cycling,
    merge_layout,
)
from kabal.core.model import (
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_INDEX_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.parsers.biologic_mps import match_technique_index
from kabal.core.segmentation import segment_timeseries
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase

ROOT = "26062026_cellZ_PelletSE_2p0mgLFP"
LONG_START = datetime(2026, 6, 27, 19, 27, 56)  # noqa: DTZ001 - EC-Lab headers carry no time zone
LONG_CYCLES = 50
RATE_CYCLES = 4  # per rate file
RATE_CURRENTS = (2e-6, 5e-6, 10e-6)


def _cycling(name: str, current: float, n_cycles: int, t0: float, dt: float, started: datetime) -> tuple[pd.DataFrame, DatasetMetadata]:
    """``n_cycles`` charge/discharge cycles at ±``current`` from ``t0`` (own time axis), 20 points per half-cycle every ``dt`` s."""
    t, i = [], []
    now = t0
    for _c in range(n_cycles):
        for sign in (+1, -1):
            for _ in range(20):
                t.append(now)
                i.append(sign * current)
                now += dt
    v = 3.0 + 0.3 * np.sign(i)
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: v, CURRENT_COL: i, STEP_INDEX_COL: 0})  # as the real .mpr files: one step index
    seg, first = segment_timeseries(df, first_half_cycle="charge")
    meta = DatasetMetadata(name=name, source_filename=name, technique="cycling", first_half_cycle=first)
    meta.header_extra["started"] = started.isoformat()
    return seg, meta


def _files() -> list[tuple[pd.DataFrame, DatasetMetadata]]:
    """A long-cycling file (step 05 of an earlier run: its own time starts at 4634 s) and a three-step rate test that starts when it
    ends; the rate test's own time axis (0 .. 24 000 s) overlaps the long file's (4634 .. 24 634 s)."""
    long_df, long_meta = _cycling(f"{ROOT}_05_BCD-2.mpr", 1e-6, LONG_CYCLES, 4634.0, 10.0, LONG_START)
    rate_start = LONG_START + timedelta(seconds=25_000)
    out = [(long_df, long_meta)]
    t0 = 0.0
    for k, cur in enumerate(RATE_CURRENTS):
        df, meta = _cycling(f"{ROOT}_{2 * k + 1:02d}_BCD.mpr", cur, RATE_CYCLES, t0, 50.0, rate_start)
        t0 = float(df[TIME_COL].iloc[-1]) + 50.0
        out.append((df, meta))
    return out


def _n_cycles(df: pd.DataFrame) -> int:
    return int(df.loc[df[HALF_CYCLE_COL] > 0, CYCLE_COL].nunique())


EXPECTED = LONG_CYCLES + RATE_CYCLES * len(RATE_CURRENTS)


def test_copy_marker_keeps_the_step_and_joins_the_series() -> None:
    s = split_ec_lab_suffix(f"{ROOT}_05_BCD-2")
    assert (s.user_stem, s.sequence_index, s.technique, s.copy_tag) == (ROOT, 5, "BCD", "-2")
    assert split_ec_lab_suffix(f"{ROOT}_05_BCD (2)").copy_tag == "(2)"
    # a "-2" that does not follow an EC-Lab suffix is part of the name (LI-2p00, a cell called x-2)
    assert split_ec_lab_suffix("cell_LI-2").user_stem == "cell_LI-2"
    assert split_ec_lab_suffix(f"{ROOT}_05_BCD").copy_tag == ""
    assert extract_filename_metadata(f"{ROOT}_05_BCD-2.mpr")["base_name"] == extract_filename_metadata(f"{ROOT}_05_BCD.mpr")["base_name"]


def test_a_renamed_copy_never_takes_the_series_protocol() -> None:
    class _P:
        filename = f"{ROOT}.mps"
        techniques: tuple = ()

    assert match_technique_index(_P(), f"{ROOT}_05_BCD.mpr") == 5  # type: ignore[arg-type]
    assert match_technique_index(_P(), f"{ROOT}_05_BCD-2.mpr") is None  # type: ignore[arg-type]


def test_near_identical_names_are_flagged_and_kept_apart() -> None:
    names = [f"{ROOT}_05_BCD.mpr", f"{ROOT}_05_BCD-2.mpr", f"{ROOT}_03_BCD.mpr"]
    flagged = near_identical(names)
    assert set(flagged) == {names[0], names[1]}
    assert flagged[names[1]] == [names[0]]
    groups = group_datasets_into_experiments(_files())
    assert len(groups) == 1
    members = groups[0].members
    assert len(members) == 4 and not any(m.is_duplicate for m in members)  # kept as separate files


def _old_merge(items: list[tuple[pd.DataFrame, DatasetMetadata]]) -> pd.DataFrame:
    """The merge before 2026-11-30: every row sorted by its own file time (a file whose time does not restart at 0 is never moved)."""
    df = pd.concat([d[[TIME_COL, VOLTAGE_COL, CURRENT_COL]] for d, _m in items], ignore_index=True)
    df = df.sort_values(TIME_COL, kind="stable").reset_index(drop=True)
    seg, _ = segment_timeseries(df, first_half_cycle="charge")
    return seg


def test_old_merge_over_counts_and_the_run_aware_merge_does_not() -> None:
    items = _files()
    assert sum(int(d[CYCLE_COL].max()) for d, _m in items) == EXPECTED
    old = _n_cycles(_old_merge(items))
    assert old > 4 * EXPECTED, old  # the bug: rows of the two runs interleave
    group = group_datasets_into_experiments(items)[0]
    merged = merge_experiment_cycling(group)
    assert merged is not None
    df = merged[0]
    assert _n_cycles(df) == EXPECTED
    assert df[TIME_COL].is_monotonic_increasing
    # the long-cycling run comes first (it started earlier), then the rate steps
    first_rate_row = int(np.argmax(np.abs(df[CURRENT_COL].to_numpy()) > 1.5e-6))
    assert int(df[CYCLE_COL].iloc[first_rate_row]) == LONG_CYCLES + 1


def test_merge_layout_keeps_one_run_as_it_was() -> None:
    t = LONG_START
    # the MB split: two files of ONE run whose times interleave are never moved
    spans = [MemberSpan("a", 3, t, 0.0, 100.0), MemberSpan("b", 3, t, 5.0, 105.0)]
    lay = merge_layout(spans)
    assert lay.offsets == {"a": 0.0, "b": 0.0} and lay.rank == {"a": 0, "b": 0} and not lay.notes
    # two runs that do not overlap keep their times
    spans = [MemberSpan("a", 1, t, 0.0, 100.0), MemberSpan("b", 2, t + timedelta(hours=1), 200.0, 300.0)]
    lay = merge_layout(spans)
    assert lay.offsets == {"a": 0.0, "b": 0.0} and lay.rank == {"a": 0, "b": 1}
    # two runs that overlap go on the absolute clock
    spans = [MemberSpan("rate", 1, t + timedelta(seconds=1000), 0.0, 500.0), MemberSpan("long", 5, t, 100.0, 900.0)]
    lay = merge_layout(spans)
    assert lay.offsets == {"rate": 1000.0, "long": 0.0}
    assert lay.rank == {"long": 0, "rate": 1} and lay.notes


def test_roles_are_suggested_from_the_runs_not_the_names() -> None:
    a, b = LONG_START, LONG_START + timedelta(days=15)
    infos = [FileInfo("L", "x_05_BCD-2.mpr", a, 50), FileInfo("1", "x_01_BCD.mpr", b, 4), FileInfo("3", "x_03_BCD.mpr", b, 4)]
    assert suggest_file_roles(infos) == {"L": "long", "1": "rate", "3": "rate"}
    # the same names from one run: all rate steps (the name alone decides nothing)
    one_run = [FileInfo(f.key, f.filename, b, f.n_cycles) for f in infos]
    assert set(suggest_file_roles(one_run).values()) == {"rate"}


def test_file_roles_round_trip_in_the_rate_settings() -> None:
    s = RateSettings(file_roles=(("ds1", "long"), ("ds2", "ignore")))
    back = RateSettings.from_json(s.to_json())
    assert back.file_roles == (("ds1", "long"), ("ds2", "ignore"))
    assert RateSettings.from_json('{"file_roles": {"ds1": "bogus"}}').file_roles == ()


def _store(cat: CatalogManager, items: list[tuple[pd.DataFrame, DatasetMetadata]]) -> tuple[str, dict[str, str]]:
    """Store the files as one experiment the way ``ImportService.import_files`` does (no time offsets: none restarts at 0)."""
    group = group_datasets_into_experiments(items)[0]
    exp_id = "EXP-0001"
    cat.create_experiment(experiment_id=exp_id, name="cellZ", base_name=group.base_name)
    ids: dict[str, str] = {}
    for m in group.members:
        cat.create_dataset(m.metadata, is_merged=False)
        cat.link_dataset_to_experiment(exp_id, m.dataset_id, sequence_order=m.sequence_index)
        cat.store_timeseries(m.dataset_id, m.df)
        ids[m.metadata.source_filename] = m.dataset_id
    cat.update_experiment(exp_id, merged_dataset_id=f"{exp_id}_merged")
    return exp_id, ids


@pytest.fixture
def catalog(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "mixed.batdb")
    try:
        yield CatalogManager(db)
    finally:
        db.close()


def test_stored_experiment_counts_and_role_override(catalog: CatalogManager) -> None:
    exp_id, ids = _store(catalog, _files())
    df = catalog.get_experiment_timeseries(exp_id)
    assert _n_cycles(df) == EXPECTED
    assert not catalog.cycle_check(exp_id, df).implausible
    infos = {f.filename: f for f in catalog.cycling_file_infos(exp_id)}
    assert infos[f"{ROOT}_05_BCD-2.mpr"].n_cycles == LONG_CYCLES
    assert suggest_file_roles(list(infos.values()))[ids[f"{ROOT}_05_BCD-2.mpr"]] == "long"

    long_id = ids[f"{ROOT}_05_BCD-2.mpr"]
    catalog.set_file_role(exp_id, long_id, "ignore")  # stored with the experiment, the merged series is rebuilt
    assert catalog.file_roles(exp_id) == {long_id: "ignore"}
    assert _n_cycles(catalog.get_experiment_timeseries(exp_id)) == RATE_CYCLES * len(RATE_CURRENTS)
    catalog.set_file_role(exp_id, long_id, "long")
    assert catalog.rate_settings(exp_id).file_roles == ((long_id, "long"),)
    df = catalog.get_experiment_timeseries(exp_id)
    assert _n_cycles(df) == EXPECTED
    assert float(np.abs(df[CURRENT_COL].to_numpy()[np.abs(df[CURRENT_COL].to_numpy()) > 0][0])) == pytest.approx(1e-6)
    catalog.set_file_role(exp_id, long_id, "auto")
    assert catalog.file_roles(exp_id) == {}


def test_cycle_count_check_and_cap() -> None:
    assert check_cycle_count(83, [52, 7, 6, 6, 12, 6]).implausible is False
    c = check_cycle_count(6900, [52, 7, 6, 6, 12, 6])
    assert c.implausible and "more than 1000" in c.reason
    assert check_cycle_count(500, [52, 37]).implausible  # > 5x the files' own cycles
    assert check_cycle_count(1200, []).implausible
    cs = capped_cycles(list(range(1, 6901)))
    assert len(cs) == CAPPED_CYCLES and cs[0] == 1 and cs[-1] == 6900
    assert capped_cycles([3, 1, 2]) == [1, 2, 3]


def test_the_cap_prevents_thousands_of_traces(catalog: CatalogManager) -> None:
    """An implausible experiment (1500 cycles in one file) draws only CAPPED_CYCLES cycles with Cycles = All, and says so."""
    from kabal.ui.cycling_render import CyclingInputs, plot_note_lines, prepare_cycling_data

    df, meta = _cycling(f"{ROOT}_01_BCD.mpr", 1e-6, 1500, 0.0, 1.0, LONG_START)
    df = df.groupby(HALF_CYCLE_COL, group_keys=False).head(4)  # few points per half-cycle: a small but long file
    exp_id, _ids = _store(catalog, [(df.reset_index(drop=True), meta)])
    data = prepare_cycling_data(catalog, [exp_id], CyclingInputs(direction="Both", parts=("profile",)))
    assert 0 < len({t.cycle for t in data.profile_traces}) <= CAPPED_CYCLES
    assert len(data.profile_traces) <= 2 * CAPPED_CYCLES
    assert any("showing 20 of 1500 cycles" in line for line in plot_note_lines(data, "profile"))
    # a picked cycle is still drawn
    picked = prepare_cycling_data(catalog, [exp_id], CyclingInputs(direction="Both", parts=("profile",), cycle_filter=(777,)))
    assert {t.cycle for t in picked.profile_traces} == {777}


def test_files_list_offers_the_role_and_flags_near_identical_names(catalog: CatalogManager) -> None:
    import panel as pn

    from kabal.ui.metadata_editor import MetadataEditor

    exp_id, ids = _store(catalog, _files())
    ed = MetadataEditor(catalog=catalog)
    ed.set_selection(exp_id, "experiment")
    selects = [o for o in ed.panel().select(pn.widgets.Select) if "kabal-file-role" in (o.css_classes or [])]
    assert len(selects) == 4
    labels = {lab for s in selects for lab in s.options}
    assert "Suggested: Long cycling — source of the first current" in labels
    assert "Rate step (current 2 µA)" in labels and "Ignore" in labels
    flags = [o for o in ed.panel().select(pn.pane.HTML) if "kabal-near-identical" in str(o.object)]
    assert len(flags) == 2  # ..._05_BCD and ..._05_BCD-2
    long_id = ids[f"{ROOT}_05_BCD-2.mpr"]
    sel = next(s for s in selects if "Suggested: Long cycling — source of the first current" in s.options)
    sel.value = "ignore"
    assert catalog.file_roles(exp_id) == {long_id: "ignore"}
