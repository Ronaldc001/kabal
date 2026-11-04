"""Import dialog (Phase 12a) on the user's real rate files (``tests/data/rate_bcd/``, git-ignored): the rate-series confirmation.

The dialog shows one proposed experiment with a *Rate series* block (one row per BCD file: step, programmed current from the .mps,
measured current, cycles), counts the .mps / .mpl / partial .txt exports as EC-Lab helper files (not failures), and imports either one
assembled experiment (default) or one experiment per file when the user unticks *Assemble*. Skipped when the files are absent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.import_dialog import ImportDialog

DATA = Path(__file__).parent / "data" / "rate_bcd"
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"

pytestmark = pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/")


def _dialog(tmp_path: Path) -> tuple[ImportDialog, CatalogManager, Any, list]:
    db = ProjectDatabase.create_new(tmp_path / "dlg.batdb")
    catalog = CatalogManager(db)
    finished: list = []
    dlg = ImportDialog(catalog=catalog, import_service=ImportService(db, catalog), on_import_finished=lambda r, t: finished.append(r))
    dlg.open_for_files(sorted(p for p in DATA.iterdir() if p.is_file()))
    return dlg, catalog, db, finished


def _html_of(obj: Any) -> str:
    out = []
    for o in getattr(obj, "objects", []) or []:
        out.append(_html_of(o))
    if hasattr(obj, "object") and isinstance(obj.object, str):
        out.append(obj.object)
    return "\n".join(out)


def test_dialog_proposes_one_rate_series_and_counts_helper_files(tmp_path: Path) -> None:
    dlg, _catalog, db, _finished = _dialog(tmp_path)
    try:
        assert dlg._failed_items == []
        assert len(dlg._groups) == 1
        helpers = {p.name for p, _ in dlg._helper_items}
        assert f"{ROOT}.mps" in helpers and f"{ROOT}_01_BCD.txt" in helpers and f"{ROOT}_09_BCD.mpl" in helpers
        assert f"{len(helpers)} EC-Lab helper files" in dlg._summary_line
        grp = dlg._groups[0]
        members = sorted(grp.members, key=lambda m: (m.sequence_index if m.sequence_index is not None else 999))
        section = dlg._rate_series_section(grp, members)
        assert section is not None
        text = _html_of(section)
        assert "Rate series: 5 files at different currents" in text
        assert text.count("✓ matches") == 5
        assert f"Programmed currents from {ROOT}.mps" in text
        assert "Order: EC-Lab step number (NN)." in text
        for row in ("01 BCD", "03 BCD", "05 BCD", "07 BCD", "09 BCD"):
            assert row in text
    finally:
        db.close()


def test_declining_the_series_imports_one_experiment_per_file(tmp_path: Path) -> None:
    dlg, catalog, db, finished = _dialog(tmp_path)
    try:
        grp = dlg._groups[0]
        members = sorted(grp.members, key=lambda m: (m.sequence_index if m.sequence_index is not None else 999))
        section = dlg._rate_series_section(grp, members)
        box = section.objects[-1]
        box.value = False  # the user unticks "Assemble these 5 files into one experiment"
        assert dlg._split_series == {grp.base_name}
        dlg._ingest_worker()
        assert finished and not finished[0].failed_files
        assert len(catalog.list_experiments()) == 6  # five BCD files and the PEIS, each on its own
    finally:
        db.close()


def test_confirming_the_series_imports_one_experiment(tmp_path: Path) -> None:
    dlg, catalog, db, finished = _dialog(tmp_path)
    try:
        dlg._ingest_worker()
        assert finished and not finished[0].failed_files
        exps = catalog.list_experiments()
        assert len(exps) == 1
        members = catalog.get_experiment_members(exps[0]["experiment_id"])
        assert sorted(m["technique"] for m in members) == ["cycling"] * 5 + ["peis"]
    finally:
        db.close()
