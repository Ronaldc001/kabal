"""2026-12-01: where cycle numbers come from. EC-Lab's own counter (``half cycle``, or ``cycle number`` = half cycle // 2) when the file
has one that counts, else Kabal's detection; per-file override in Edit → Files; tiny half-cycles flagged, never merged; a missing step
index never splits every point; a sub-second time gap is no boundary.

Synthetic data with known answers, plus the user's real files when they are present (``tests/data/local_mixed``, ``rate_bcd``,
``local_mpr``; git-ignored)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.linking import group_datasets_into_experiments
from kabal.core.model import (
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_INDEX_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
)
from kabal.core.segmentation import (
    CYCLE_SOURCE_EC_LAB,
    CYCLE_SOURCE_KABAL,
    MIN_TIME_GAP_S,
    align_counter,
    clean_step_indices,
    compute_half_cycles,
    counter_counts,
    counter_from_bounds,
    n_cycles_of,
    segment_file,
    tiny_half_cycles,
)
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase

DATA = Path(__file__).parent / "data"
MIXED = DATA / "local_mixed"
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"


def _short_half_cycles(n_cycles: int) -> tuple[pd.DataFrame, np.ndarray]:
    """The shape of the real ``_07_BCD``: 3 points per half-cycle (step start, 0.45 s later, 0.0002 s later), charge first, and EC-Lab's
    counter written one point late on each charge (the first charge point carries the previous discharge's number)."""
    t, i, c = [], [], []
    now = 0.0
    for k in range(n_cycles):
        for sign, hc in ((+1, 2 * k), (-1, 2 * k + 1)):
            for j, dt in enumerate((0.0006, 0.45, 0.0002)):
                now += dt
                t.append(now)
                i.append(sign * 2e-5)
                c.append(hc - 1 if (sign > 0 and j == 0 and k > 0) else hc)
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: 3.0 + 0.5 * np.sign(i), CURRENT_COL: i, STEP_INDEX_COL: 0})
    return df, np.asarray(c)


def test_ec_lab_counter_lag_is_moved_back_to_the_reversal() -> None:
    df, counter = _short_half_cycles(3)
    aligned = align_counter(counter, df[CURRENT_COL].to_numpy())
    assert aligned.tolist() == [0, 0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4, 5, 5, 5]
    assert counter_from_bounds(len(aligned), np.flatnonzero(np.diff(aligned)) + 1).tolist() == aligned.tolist()


def test_short_half_cycles_by_both_sources() -> None:
    """Before 2026-12-01 Kabal split each 3-point half-cycle at its 0.45 s gap (12 cycles for 6). Both sources now give 6, and the
    3-point half-cycles are flagged as tiny, not merged."""
    df, counter = _short_half_cycles(6)
    seg, first, info = segment_file(df, counter, "half cycle")
    assert first == "charge"
    assert info["cycle_source_auto"] == CYCLE_SOURCE_EC_LAB
    assert info["n_cycles_ec_lab"] == 6 and info["n_cycles_kabal"] == 6 and n_cycles_of(seg) == 6
    assert seg[HALF_CYCLE_COL].nunique() == 12
    assert info["tiny_half_cycles"] == 12 and len(tiny_half_cycles(seg)) == 12
    # every half-cycle holds only points of one sign (the lagging point went to its own half-cycle)
    signs = seg.groupby(HALF_CYCLE_COL)[CURRENT_COL].agg(lambda s: len(set(np.sign(s))))
    assert (signs == 1).all()


def test_time_gap_needs_a_minimum_duration() -> None:
    """A same-direction gap splits a half-cycle only above MIN_TIME_GAP_S (and 10 × the median interval)."""
    t = np.concatenate([np.arange(0, 10, 0.001), 10.5 + np.arange(0, 10, 0.001)])  # 0.5 s gap: no split
    i = np.full(len(t), 1e-5)
    hc, _d, _f = compute_half_cycles(t, i)
    assert set(hc.tolist()) == {1}
    t2 = np.concatenate([np.arange(0, 10, 1.0), 10 + 2 * MIN_TIME_GAP_S + np.arange(0, 10, 1.0)])
    hc2, _d, _f = compute_half_cycles(t2, np.full(len(t2), 1e-5))
    assert set(hc2.tolist()) == {1, 2}


def test_missing_step_index_never_splits_every_point() -> None:
    """The latent bug: a file stored without a step column reads back as NaN; NaN != NaN made every point its own half-cycle."""
    t = np.arange(200, dtype=float)
    i = np.where(t < 100, 1e-5, -1e-5)
    steps = np.full(200, np.nan)
    hc, _d, _f = compute_half_cycles(t, i, step_indices=steps)
    assert sorted(set(hc.tolist())) == [1, 2]
    assert clean_step_indices([1, None, float("nan"), 2]).tolist() == [1, -1, -1, 2]
    assert clean_step_indices(pd.array([1, pd.NA], dtype="Int64")).tolist() == [1, -1]


def test_a_constant_counter_is_not_used() -> None:
    """An MB technique run in a loop writes every loop with half cycle 0: the counter carries no boundaries, Kabal detects them."""
    t = np.arange(400, dtype=float) * 5.0
    i = np.where((t // 250) % 2 == 0, -1e-4, 0.0)  # four discharges separated by rests
    steps = np.where(i != 0, 1, 2)
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: 2.0, CURRENT_COL: i, STEP_INDEX_COL: steps})
    assert not counter_counts(np.zeros(400))
    seg, _first, info = segment_file(df, np.zeros(400), "half cycle")
    assert info["cycle_source_auto"] == CYCLE_SOURCE_KABAL and info["cycle_counter_note"] == "constant"
    assert seg.loc[seg[HALF_CYCLE_COL] > 0, HALF_CYCLE_COL].nunique() == 4


# ---------------------------------------------------------------------------------------------------------------------------------
# stored experiments: per-file source and override


def _file_where_sources_differ(name: str) -> tuple[pd.DataFrame, DatasetMetadata]:
    """One charge interrupted by a 2-hour pause, then one discharge. EC-Lab's counter: one charge half-cycle (0) and one discharge (1)
    = 1 cycle. Kabal: the pause splits the charge (two charges) = 2 cycles."""
    t = np.concatenate([np.arange(0, 100.0), 7300 + np.arange(0, 100.0), 7400 + np.arange(0, 100.0)])
    i = np.concatenate([np.full(200, 1e-5), np.full(100, -1e-5)])
    counter = np.concatenate([np.zeros(200), np.ones(100)])
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: 3.0, CURRENT_COL: i, STEP_INDEX_COL: 0})
    seg, first, info = segment_file(df, counter, "half cycle")
    meta = DatasetMetadata(name=name, source_filename=name, technique="cycling", first_half_cycle=first)
    meta.header_extra.update(info, started=datetime(2026, 7, 1).isoformat())  # noqa: DTZ001 - EC-Lab headers carry no time zone
    return seg, meta


def _store(cat: CatalogManager, items: list[tuple[pd.DataFrame, DatasetMetadata]]) -> tuple[str, dict[str, str]]:
    group = group_datasets_into_experiments(items)[0]
    exp_id = "EXP-0001"
    cat.create_experiment(experiment_id=exp_id, name="cellS", base_name=group.base_name)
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
    db = ProjectDatabase.create_new(tmp_path / "src.batdb")
    try:
        yield CatalogManager(db)
    finally:
        db.close()


def _cycles(df: pd.DataFrame) -> int:
    return int(df.loc[df[HALF_CYCLE_COL] > 0, CYCLE_COL].nunique())


def test_single_file_override_resegments(catalog: CatalogManager) -> None:
    exp_id, ids = _store(catalog, [_file_where_sources_differ("cellS_01_BCD.mpr")])
    ds = ids["cellS_01_BCD.mpr"]
    info = catalog.cycling_file_infos(exp_id)[0]
    assert (info.cycle_source, info.n_cycles_ec_lab, info.n_cycles_kabal, info.n_cycles) == (CYCLE_SOURCE_EC_LAB, 1, 2, 1)
    assert _cycles(catalog.get_experiment_timeseries(exp_id)) == 1
    catalog.set_cycle_source(exp_id, ds, CYCLE_SOURCE_KABAL)
    assert catalog.cycle_sources(exp_id) == {ds: CYCLE_SOURCE_KABAL}
    assert _cycles(catalog.get_experiment_timeseries(exp_id)) == 2
    assert catalog.cycling_file_infos(exp_id)[0].n_cycles == 2
    catalog.set_cycle_source(exp_id, ds, "auto")
    assert catalog.cycle_sources(exp_id) == {}
    assert _cycles(catalog.get_experiment_timeseries(exp_id)) == 1
    with pytest.raises(ValueError):
        catalog.set_cycle_source(exp_id, ds, "guess")


def test_two_files_each_keep_their_own_boundaries(catalog: CatalogManager) -> None:
    a = _file_where_sources_differ("cellS_01_BCD.mpr")
    b_df, b_meta = _file_where_sources_differ("cellS_03_BCD.mpr")
    b_df = b_df.copy()
    b_df[TIME_COL] += 20_000.0
    exp_id, ids = _store(catalog, [a, (b_df, b_meta)])
    assert _cycles(catalog.get_experiment_timeseries(exp_id)) == 2  # one EC-Lab cycle per file
    catalog.set_cycle_source(exp_id, ids["cellS_03_BCD.mpr"], CYCLE_SOURCE_KABAL)
    assert _cycles(catalog.get_experiment_timeseries(exp_id)) == 3  # 1 + 2


def test_files_list_shows_the_source_and_its_override(catalog: CatalogManager) -> None:
    import panel as pn

    from kabal.ui.metadata_editor import MetadataEditor

    exp_id, ids = _store(catalog, [_file_where_sources_differ("cellS_01_BCD.mpr")])
    ed = MetadataEditor(catalog=catalog)
    ed.set_selection(exp_id, "experiment")
    selects = [o for o in ed.panel().select(pn.widgets.Select) if "kabal-cycle-source" in (o.css_classes or [])]
    assert len(selects) == 1
    sel = selects[0]
    assert set(sel.options) == {"Auto: EC-Lab cycle number (1 cycle)", "EC-Lab cycle number (1 cycle)", "Detected by Kabal (2 cycles)"}
    assert sel.value == "auto" and not sel.disabled
    assert any("kabal-cycle-source-differs" in str(o.object) for o in ed.panel().select(pn.pane.HTML))
    sel.value = CYCLE_SOURCE_KABAL
    assert catalog.cycle_sources(exp_id) == {ids["cellS_01_BCD.mpr"]: CYCLE_SOURCE_KABAL}


# ---------------------------------------------------------------------------------------------------------------------------------
# the user's real files (skipped when absent)


@pytest.mark.skipif(not (MIXED / f"{ROOT}_07_BCD.mpr").is_file(), reason="real files not in tests/data/local_mixed/")
def test_real_07_bcd_is_six_cycles_by_both_sources() -> None:
    from kabal.core.parsers.biologic_mpr import parse_biologic_mpr

    df, meta, _w = parse_biologic_mpr(MIXED / f"{ROOT}_07_BCD.mpr")
    hx = meta.header_extra
    assert hx["cycle_source_auto"] == CYCLE_SOURCE_EC_LAB and hx["cycle_counter_column"] == "half cycle"
    assert hx["n_cycles_ec_lab"] == 6 and hx["n_cycles_kabal"] == 6 and n_cycles_of(df) == 6
    assert hx["tiny_half_cycles"] == 12  # 3 points per half-cycle: flagged, kept


@pytest.mark.skipif(not MIXED.is_dir(), reason="real files not in tests/data/local_mixed/")
def test_real_mixed_experiment_counts(tmp_path: Path) -> None:
    from kabal.storage.service import ImportService

    db = ProjectDatabase.create_new(tmp_path / "mixed.batdb")
    try:
        cat = CatalogManager(db)
        res = ImportService(db, cat).import_files(sorted(MIXED.glob("*.mpr")), skip_hash_duplicates=True, skip_format_duplicates=True)
        exp_id = res.imported_experiment_ids[0]
        cat.rebuild_experiment_merged_dataset(exp_id)
        infos = {f.filename.removeprefix(ROOT): f for f in cat.cycling_file_infos(exp_id)}
        expected = {"_01_BCD.mpr": 7, "_03_BCD.mpr": 6, "_05_BCD.mpr": 6, "_05_BCD-2.mpr": 52, "_07_BCD.mpr": 6, "_09_BCD.mpr": 6}
        assert {k: (v.n_cycles_ec_lab, v.n_cycles_kabal, v.cycle_source) for k, v in infos.items()} == {
            k: (n, n, CYCLE_SOURCE_EC_LAB) for k, n in expected.items()
        }
        assert _cycles(cat.get_experiment_timeseries(exp_id)) == sum(expected.values())  # 83
    finally:
        db.close()
