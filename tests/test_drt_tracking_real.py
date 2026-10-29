"""Phase 9b.2: the tracking rule on the local real data (ZQ6 = 1-3M, T02 = 1-8M); counts match the design doc."""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.analysis.drt_tracking import track_series
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.eis_analysis import DRTOptions, EISAnalysisService, KKOptions
from kabal.storage.service import ImportService
from kabal.ui.drt_evolution import build_series
from kabal.ui.eis_labels import experiment_eis_labels

LOCAL_MPR_DIR = Path(__file__).parent / "data" / "local_mpr"

#: (spectra, {direction: (tracks linked, tracks with robust share >= 50 %, tracks not faded)}) from docs/phase_9b2_design.md
#: section 6.4 ("kept" = share >= 50 %; faded = single spectrum or share <= 50 %).
EXPECTED = {
    "1-3M V2S3 Li2S": (8, {"discharge": (12, 9, 7), "charge": (7, 5, 5)}),
    "1-8M V2S3 Li2S": (11, {"discharge": (11, 9, 7), "charge": (12, 6, 5)}),
}


@pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present")
@pytest.mark.parametrize("folder_name", list(EXPECTED))
def test_real_track_counts_match_the_design_doc(tmp_path: Path, folder_name: str, capsys) -> None:
    folder = LOCAL_MPR_DIR / folder_name
    if not folder.exists():
        pytest.skip(f"{folder_name} not present")
    db = ProjectDatabase.create_new(tmp_path / "tracks.batdb")
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files(
            [f for f in folder.rglob("*.*") if f.is_file()], skip_hash_duplicates=True, skip_format_duplicates=True
        )
        (eid,) = res.imported_experiment_ids
        exp = catalog.get_experiment(eid)
        specs = sorted(catalog.get_experiment_eis_spectra(eid), key=lambda s: s.time_s)
        labels = experiment_eis_labels(catalog, exp, specs)
        entries = EISAnalysisService(catalog).drt([s.spectrum_id for s in specs], KKOptions(), DRTOptions())
        assert len({round(e.result.lam, 12) for e in entries.values()}) == 1  # one lambda for all spectra
        n_expected, per_dir = EXPECTED[folder_name]
        assert len(specs) == n_expected
        out = track_series(build_series(specs, labels, entries))
        report = []
        for d, (linked, kept, not_faded) in per_dir.items():
            _series, tracks = out[d]
            got = (
                len(tracks),
                sum(1 for t in tracks if t.robust_share >= 0.5),
                sum(1 for t in tracks if not t.faded()),
            )
            assert got == (linked, kept, not_faded), (folder_name, d, got)
            near = [t for t in tracks if t.near_limit]
            # edge tracks: only the slowest charge track (tau ~ 3 s, within half a decade of the lowest measured
            # frequency) carries the flag; the fastest tracks (tau ~ 5e-7 s) do not
            assert [t.tau_range[0] > 1.0 for t in near] == [True] * len(near), (folder_name, d)
            assert len(near) == (1 if d == "charge" else 0), (folder_name, d, [t.tau_range for t in near])
            for t in tracks:
                report.append(
                    f"{folder_name} {d} T{t.track_id} n={t.n} tau={t.tau_range[0]:.2e}..{t.tau_range[1]:.2e} near_limit={t.near_limit}"
                )
        with capsys.disabled():
            print("\n" + "\n".join(report))
    finally:
        db.close()
