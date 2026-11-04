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

from kabal.core.analysis.rate import ROLE_RECOVERY, detect_rate_steps, steps_to_blocks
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
    assert exp["active_mass_g"] == pytest.approx(1.7e-3)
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
    assert steps[-1].role == ROLE_RECOVERY
    assert all(s.role == "rate" for s in steps[:-1])
    # consecutive cycle ranges: the step separators of the Capacity card
    blocks = steps_to_blocks(steps)
    assert all(b.start_cycle == a.end_cycle + 1 for a, b in pairwise(blocks))
