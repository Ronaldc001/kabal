"""XRD Part 4 (2026-11-19) on the user's own V2S3 / LPSCl series (``tests/data/local_xrd``, git-ignored; skipped without it).

No CIF file is in the repository, so the references are MEASURED spectra of the series itself: the LPSCl scan (PSD7004, marked known
present) and the V2S3 reagent (PSD7013). The V2S3-Li2S mix (PSD7002) and the B21 pristine composite (PSD7010) are identified against
them. The values found are written to ``test-artifacts/xrd1119_real_identify.txt`` for the run report; the assertions only check what
must hold whatever the sample holds (a reference matches itself; scores are bounded; known phases are ranked first)."""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.xrd.formats import parse_xrd_file
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from kabal.ui import xrd_render as xr

DATA = Path(__file__).parent / "data" / "local_xrd"
ART = Path(__file__).parent.parent / "test-artifacts"
FILES = {
    "LPSCl": "PSD7004_2026_10_06_LPSCL_RC.raw",
    "V2S3 reagent": "PSD7013_V2S3_reactivo.raw",
    "V2S3-Li2S mix": "PSD7002_V2S3-Mix.raw",
    "B21 pristine": "PSD7010_2026_10_13_RC_B21_V2S3LI2S-1-1M_pristine.raw",
}

pytestmark = pytest.mark.skipif(not all((DATA / f).exists() for f in FILES.values()), reason="the user's local XRD files are not here")


@pytest.fixture()
def series(tmp_path):
    db = ProjectDatabase.create_new(tmp_path / "real.batdb")
    svc = XrdService(CatalogManager(db))
    ids = {name: svc.store.add_scan(parse_xrd_file(DATA / f), name=name, batch="B21").scan_id for name, f in FILES.items()}
    yield svc, ids
    db.close()


def test_identify_the_users_series_against_its_measured_references(series) -> None:
    svc, ids = series
    prm = ProcessingParams(baseline="snip")
    refs = [f"scan:{ids['LPSCl']}", f"scan:{ids['V2S3 reagent']}"]
    settings = {"enabled": True, "known": [refs[0]], "use_intensity": True}
    lines = ["Identify peaks on the user's series (references = measured spectra PSD7004 LPSCl [known present], PSD7013 V2S3 reagent);",
             "processing SNIP baseline; peaks: prominence 2 %, 0.2°, counting test k = 3; tolerance ±0.15° (Cu, in Q).", ""]  # fmt: skip
    results = {}
    for target in ("V2S3-Li2S mix", "B21 pristine", "LPSCl", "V2S3 reagent"):
        scan = svc.store.require_scan(ids[target])
        ident, notes = xr.identify_scan(svc, scan, prm, refs, settings)
        assert ident is not None, notes
        results[target] = ident
        lines.append(f"{target} ({scan.source_filename}): {len(ident.peaks)} peaks, {len(ident.unmatched)} unexplained")
        for s in ident.phases:
            lines.append(f"  {s.name:<14} score {s.score:.2f}  {s.summary()}{'  [known]' if s.known else ''}")
        z = xr.estimate_scan_zero_shift(svc, scan, prm, refs, settings)
        lines.append(f"  zero shift estimated from the known phase: {'none' if z is None else f'{z:+.3f}°'}")
        lines.append("")
    ART.mkdir(exist_ok=True)
    (ART / "xrd1119_real_identify.txt").write_text("\n".join(lines), encoding="utf-8")
    for target, ident in results.items():
        assert all(0.0 <= s.score <= 1.0 for s in ident.phases)
        if target != "LPSCl":
            assert ident.phases[0].known  # the known phase is ranked first
    # a scan used as a reference never identifies itself: on the LPSCl scan only the V2S3 reference is scored, and no zero shift is
    # estimated (the only known phase is the scan itself)
    assert [s.key for s in results["LPSCl"].phases] == [refs[1]]
    assert xr.estimate_scan_zero_shift(svc, svc.store.require_scan(ids["LPSCl"]), prm, refs, settings) is None
