"""Golden test of Phase 12a on the user's real rate-capability files (``tests/data/rate_bcd/``, git-ignored, never committed).

One cell, one EC-Lab linked protocol: ``…_2p0mgLFP_{01,03,05,07,09}_BCD.mpr`` (one current each) + ``…_PEISFINAL.mpr``, the shared
protocol ``…_2p0mgLFP.mps``, ``_LOOP.txt`` / ``.txt`` exports and ``.mpl`` logs. Expected: ONE experiment holding the five BCD files and the
final PEIS, continuous cycle numbering, five rate steps in NN order whose currents and cycle counts match the programmed protocol.

The expected currents and cycle counts are read from the .mps in the test (not typed in), so the test checks the import against the
protocol the instrument ran. Skipped when the folder is absent.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest

from kabal.core.analysis.efficiency import compute_cycle_summary_cached
from kabal.core.analysis.rate import (
    ROLE_POST_RATE,
    ROLE_RATE,
    detect_rate_steps,
    format_c_rate,
    format_current,
    rate_summary,
    step_display_label,
    steps_to_blocks,
)
from kabal.core.parsers.biologic_mps import parse_biologic_mps, programmed_current_A, programmed_step
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService

DATA = Path(__file__).parent / "data" / "rate_bcd"
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"
BCD_STEPS = (1, 3, 5, 7, 9)

pytestmark = pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/")


@pytest.fixture(scope="module")
def imported(tmp_path_factory: pytest.TempPathFactory):
    db = ProjectDatabase.create_new(tmp_path_factory.mktemp("rate") / "rate.batdb")
    try:
        catalog = CatalogManager(db)
        service = ImportService(db, catalog)
        files = sorted(p for p in DATA.iterdir() if p.is_file())
        res = service.import_files(files, skip_format_duplicates=True)
        for exp_id in res.imported_experiment_ids:
            catalog.rebuild_experiment_merged_dataset(exp_id)
        yield catalog, res
    finally:
        db.close()


@pytest.fixture(scope="module")
def protocol():
    return parse_biologic_mps(DATA / f"{ROOT}.mps")


def test_one_experiment_with_the_five_bcd_files_and_the_final_peis(imported) -> None:
    catalog, res = imported
    assert res.failed_files == []
    assert len(res.imported_experiment_ids) == 1
    exp_id = res.imported_experiment_ids[0]
    members = catalog.get_experiment_members(exp_id)
    bcd = [m for m in members if m["technique"] == "cycling"]
    assert [m["source_filename"] for m in bcd] == [f"{ROOT}_{n:02d}_BCD.mpr" for n in BCD_STEPS]
    assert [m["sequence_order"] for m in bcd] == list(BCD_STEPS)
    peis = [m for m in members if m["technique"] == "peis"]
    assert [m["source_filename"] for m in peis] == [f"{ROOT}_PEISFINAL.mpr"]
    # helper files are reported, not failed and not datasets
    helpers = {name for name, _ in res.helper_files}
    assert f"{ROOT}.mps" in helpers and f"{ROOT}_01_BCD.txt" in helpers and f"{ROOT}_01_BCD.mpl" in helpers


def test_experiment_metadata_suggestions(imported) -> None:
    catalog, res = imported
    exp = catalog.get_experiment(res.imported_experiment_ids[0])
    assert exp["start_date"] == "2026-07-12"  # acquisition start in the .mpr (the file-name date 26062026 is earlier: no warning)
    assert exp["active_mass_g"] == pytest.approx(2.0e-3)  # the mass in the file name
    assert exp["active_mass_source"] == "filename" and not exp["active_mass_confirmed"]
    assert exp["composition"] == "LFP" and not exp["composition_confirmed"]
    assert exp["description"] == "PROJA-3_100Dips10G_PelletSE_LI-2p00"
    assert exp["name"] != "Unnamed Experiment"


def test_continuous_cycles_and_five_steps_matching_the_protocol(imported, protocol) -> None:
    catalog, res = imported
    exp_id = res.imported_experiment_ids[0]
    ts = catalog.get_experiment_timeseries(exp_id)
    expected = {n: programmed_step(protocol, n) for n in BCD_STEPS}
    n_total = sum(expected[n]["executions"] for n in BCD_STEPS)
    assert sorted(ts["cycle"][ts["cycle"] > 0].unique().tolist()) == list(range(1, n_total + 1))
    assert ts["time_s"].is_monotonic_increasing

    steps = detect_rate_steps(ts, programmed=catalog.experiment_programmed_segments(exp_id))
    assert [s.technique_index for s in steps] == list(BCD_STEPS)
    assert [s.n_cycles for s in steps] == [expected[n]["executions"] for n in BCD_STEPS]
    for s in steps:
        prog = programmed_current_A(expected[s.technique_index])
        assert s.programmed_A == pytest.approx(prog)
        assert s.current_A == pytest.approx(prog, rel=0.05), s  # measured within 5 % of the programmed current
        assert not s.warnings
    # review answer 2: 1 µA after 2 … 20 µA does not return to the FIRST current (2 µA): post-rate, and there is no recovery step
    assert [s.role for s in steps] == [ROLE_RATE] * 4 + [ROLE_POST_RATE]
    # consecutive cycle ranges: the step separators of the Capacity card
    blocks = steps_to_blocks(steps)
    assert all(b.start_cycle == a.end_cycle + 1 for a, b in pairwise(blocks))


LFP_MAH_G = 170.0  # the user's value for LFP (review answer 5, 2026-11-04)


def test_c_rates_from_the_composition_dictionary_and_the_summary(imported, protocol) -> None:
    """Phase 12b: 1C = LFP 170 mAh/g (composition dictionary) × 2.0 mg (file name); labels "current · C/n"; the 20 µA step has no usable capacity;
    the summary's retention is against the lowest-current rate step and the post-rate step has none."""
    catalog, res = imported
    exp_id = res.imported_experiment_ids[0]
    catalog.set_composition_capacities({"LFP": LFP_MAH_G})
    try:
        exp = catalog.get_experiment(exp_id)
        basis = catalog.one_c_basis(exp)
        assert basis.source == "composition"
        assert basis.capacity_Ah == pytest.approx(LFP_MAH_G * 2.0e-3 * 1e-3)
        ts = catalog.get_experiment_timeseries(exp_id)
        steps = detect_rate_steps(ts, one_c_Ah=basis.capacity_Ah, programmed=catalog.experiment_programmed_segments(exp_id))
        expected = [
            f"{format_current(programmed_current_A(programmed_step(protocol, n)))} · "
            f"{format_c_rate(programmed_current_A(programmed_step(protocol, n)) / basis.capacity_Ah)}"
            for n in BCD_STEPS
        ]
        assert [s.label for s in steps] == expected
        assert steps[0].label == "2 µA · C/170"  # 2 µA / 0.34 mA = C/170 (2 significant figures)
        assert step_display_label(steps[-1]) == expected[-1].join(["post-rate · ", ""])
        # the c_rate column follows the same basis (never the file's battery capacity)
        first = ts[(ts["cycle"] == 1) & (ts["current_A"].abs() > 1e-9)]["c_rate"].dropna()
        assert float(first.median()) == pytest.approx(2e-6 / basis.capacity_Ah, rel=0.05)
        # 20 µA (technique 07): every half-cycle hits a voltage limit within a few points -> no usable capacity
        assert [s.no_capacity for s in steps] == [False, False, False, True, False]  # < 2 % AND limit within <= 5 points
        assert not any(s.low_capacity for s in steps)
        assert steps[3].limit_share >= 0.5
        _df, rows = compute_cycle_summary_cached(
            ts, first_half_cycle=exp.get("first_half_cycle") or "discharge", mode="specific", active_mass_g=exp.get("active_mass_g"),
            area_cm2=exp.get("area_cm2"),
        )
        summary = rate_summary(steps, rows)
        assert [r.n for r in summary] == [s.n_cycles for s in steps]
        assert summary[0].retention_pct == pytest.approx(100.0)  # 2 µA is the lowest-current RATE step
        assert all(r.retention_pct is not None for r in summary[:4])
        assert summary[-1].retention_pct is None  # post-rate: shown, never used for retention
    finally:
        catalog.set_composition_capacities({})
