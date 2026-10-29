"""Half-cycle EIS labels on the local real data (ZQ6, T02, T01): label vs. E_dc sanity check."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.eis_labels import experiment_eis_labels

LOCAL_MPR_DIR = Path(__file__).parent / "data" / "local_mpr"


@pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present")
@pytest.mark.parametrize("folder_name", ["1-3M V2S3 Li2S", "1-8M V2S3 Li2S"])
def test_label_table_matches_edc(tmp_path: Path, folder_name: str, capsys):
    """After-discharge spectra sit at lower E_dc than after-charge spectra (discharge-first protocol)."""
    folder = LOCAL_MPR_DIR / folder_name
    if not folder.exists():
        pytest.skip(f"{folder_name} not present")
    db = ProjectDatabase.create_new(tmp_path / "labels.batdb")
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    res = service.import_files(
        [f for f in folder.rglob("*.*") if f.is_file()], skip_hash_duplicates=True, skip_format_duplicates=True
    )
    assert res.imported_experiment_ids

    rows: list[str] = []
    for eid in res.imported_experiment_ids:
        exp = catalog.get_experiment(eid)
        specs = catalog.get_experiment_eis_spectra(eid)
        labels = experiment_eis_labels(catalog, exp, specs)
        after_dis, after_chg = [], []
        for s in specs:
            lab = labels[s.spectrum_id]
            src = (catalog.get_dataset(s.dataset_id) or {}).get("source_filename")
            rows.append(f"{exp.get('name')} | {src} #{s.spectrum_index} | t={s.time_s:.0f} | {lab}")
            if s.e_dc_V is None:
                continue
            if lab.startswith("After discharge"):
                after_dis.append(s.e_dc_V)
            elif lab.startswith("After charge"):
                after_chg.append(s.e_dc_V)
        if after_dis and after_chg:
            assert np.median(after_dis) < np.median(after_chg), f"labels look swapped for {exp.get('name')}"
    with capsys.disabled():
        print("\n" + "\n".join(rows))
