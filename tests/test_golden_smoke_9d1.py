"""Golden snapshot of the small smoke-test data (XCL08 03_MB + ZQ3), Compare Dashboard and One plot figures.

Written to find out whether a performance step changed what the Compare view draws for this data (the legend test of
the visual suite runs on it). Same mechanism as ``test_golden_9d1.py``; needs only the tracked files of ``tests/data``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests.golden_9d1 import canon, check, figure_canon

D = Path(__file__).parent / "data"
SES = D / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
ZQ3 = D / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"

pytestmark = [pytest.mark.skipif(not (SES.exists() and ZQ3.exists()), reason="smoke data not present")]


def test_golden_smoke_compare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KABAL_SESSION_FILE", str(tmp_path / "s.json"))
    db_path = tmp_path / "smoke.batdb"
    db = ProjectDatabase.create_new(db_path)
    ImportService(db).import_files([SES, ZQ3])
    db.close()
    app = KabalApp(initial_db_path=db_path)
    try:
        ids = [e["experiment_id"] for e in app.catalog.list_experiments()]
        app.mode_switch.value = "Compare"
        for eid in ids:
            app.sidebar._checkbox_map[eid].value = True
        view = app.compare_view
        out = {
            "ids": ids,
            "dash": {k: figure_canon(getattr(view, f"_dash_{k}_pane").object) for k in ("profile", "dqdv", "efficiency", "retention")},
            "summaries": canon([(n, df) for n, df in view._last_cycle_summaries]),
        }
        view.set_layout_mode("One plot")
        for kind in ("Profile", "dQ/dV", "Capacity & CE", "Retention"):
            view._one_plot_selector.value = kind
            out[f"one_{kind}"] = figure_canon(view._one_plot_pane.object)
        out["efficiency_traces"] = [t.name for t in view._dash_efficiency_pane.object.data] if view._dash_efficiency_pane.object else None
        check("smoke_compare", out)
    finally:
        if app.db:
            app.db.close()
        os.environ.pop("KABAL_SESSION_FILE", None)
