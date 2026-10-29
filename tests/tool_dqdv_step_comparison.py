"""Tool (not collected by default; skipped without tests/data/local_mpr): dQ/dV peaks of the real ZQ6 and T02 at delta V = 1 mV and 2 mV (Compare settings otherwise).

Run with ``uv run pytest tests/tool_dqdv_step_comparison.py -s``; the markdown table goes to the file named by KABAL_DQDV_OUT.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kabal.core.analysis.dqdv import prepare_dqdv_series
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from tests.golden_9d1 import LOCAL_MPR_DIR

FOLDERS = {"ZQ6": "1-3M V2S3 Li2S", "T02": "1-8M V2S3 Li2S"}

pytestmark = [pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr not present")]


def test_dqdv_1_vs_2_mv(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "cmp.batdb")
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    ids = {}
    for name, folder in FOLDERS.items():
        files = [f for f in (LOCAL_MPR_DIR / folder).rglob("*.*") if f.is_file()]
        ids[name] = service.import_files(
            files, skip_hash_duplicates=True, skip_format_duplicates=True
        ).imported_experiment_ids[0]
    lines: list[str] = []
    for name, eid in ids.items():
        exp = catalog.get_experiment(eid)
        df = catalog.get_experiment_timeseries(eid)
        by_delta = {}
        for delta_mv in (1.0, 2.0):
            traces = prepare_dqdv_series(
                df,
                exp,
                mode="nominal",
                delta_V_V=delta_mv * 1e-3,
                smoothing_window_mV=10.0,
                savgol_order=3,
                find_peaks_enabled=True,
                peak_prominence=0.05,
                max_peaks_per_trace=3,
            )
            by_delta[delta_mv] = {(t.cycle, t.direction): t for t in traces}
        matched, unmatched = [], 0
        for key in sorted(set(by_delta[1.0]) & set(by_delta[2.0])):
            p1, p2 = by_delta[1.0][key].peaks, by_delta[2.0][key].peaks
            used = set()
            for a in p1:
                cands = [
                    (abs(a.voltage_V - b.voltage_V), j)
                    for j, b in enumerate(p2)
                    if j not in used and abs(a.voltage_V - b.voltage_V) <= 0.02
                ]
                if cands:
                    _, j = min(cands)
                    used.add(j)
                    matched.append((abs(a.voltage_V - p2[j].voltage_V), abs(a.height - p2[j].height) / abs(a.height)))
                else:
                    unmatched += 1
            unmatched += len(p2) - len(used)
        lines.append(f"### {name} ({exp.get('name')})\n")
        n_peaks = sum(len(t.peaks) for t in by_delta[1.0].values())
        lines.append(
            f"Matching peaks of the same trace within 20 mV: {len(matched)} pairs; largest position difference {max(d for d, _ in matched) * 1000:.1f} mV; "
            f"largest relative height difference {max(h for _, h in matched) * 100:.2f} %; peaks without a partner (either side): {unmatched}; "
            f"peaks at 1 mV: {n_peaks}.\n"
        )
        lines.append("| cycle | half-cycle | peaks at 1 mV: V (height mAh/V) | peaks at 2 mV: V (height mAh/V) |")
        lines.append("|---|---|---|---|")
        keys = sorted(set(by_delta[1.0]) | set(by_delta[2.0]))
        for key in keys:
            cells = []
            for delta_mv in (1.0, 2.0):
                t = by_delta[delta_mv].get(key)
                cells.append(
                    "; ".join(f"{p.voltage_V:.4f} V ({p.height:.4g})" for p in t.peaks)
                    if t is not None and t.peaks
                    else ("no peak" if t is not None else "no trace")
                )
            lines.append(f"| {key[0]} | {key[1]} | {cells[0]} | {cells[1]} |")
        lines.append("")
    text = "\n".join(lines)
    out = os.environ.get("KABAL_DQDV_OUT")
    if out:
        Path(out).write_text(text, encoding="utf-8")
    print(text)
    db.close()
