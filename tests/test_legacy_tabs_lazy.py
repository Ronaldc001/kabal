"""Phase 9d.1 step 1: the legacy tabs (Data, Profiles, dQ/dV, Efficiency) are built when shown, not on every open."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp

DATA_DIR = Path(__file__).parent / "data"


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("KABAL_SESSION_FILE", str(tmp_path / "session.json"))
    db_path = tmp_path / "lazy.batdb"
    db = ProjectDatabase.create_new(db_path)
    ImportService(db).import_files([DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"])
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()


def test_opening_an_experiment_does_not_build_the_hidden_tabs(app: KabalApp) -> None:
    eid = app.catalog.list_experiments()[0]["experiment_id"]
    assert not app._legacy_tabs_shown()  # the canvas shows the Experiment or the Compare view
    with (
        patch.object(app.profiles_view, "set_comparison_experiments") as prof,
        patch.object(app.dqdv_view, "set_comparison_experiments") as dq,
        patch.object(app.efficiency_view, "set_comparison_experiments") as eff,
        patch.object(app, "_update_data_tab") as data,
    ):
        app.sidebar.set_active_experiment(eid)
        app._on_item_inspected(eid, "experiment")
        assert not (prof.called or dq.called or eff.called or data.called)
        assert app.experiment_view._profiles_pane.object is not None  # the visible Experiment view is built
        # showing a legacy tab applies the latest pending request, once
        app._flush_legacy()
        prof.assert_called_once_with([eid])
        dq.assert_called_once_with([eid])
        eff.assert_called_once_with([eid])
        assert data.call_count == 1
        app._flush_legacy()
        assert data.call_count == 1 and prof.call_count == 1  # nothing pending any more


def test_switching_to_a_legacy_tab_flushes_the_pending_update(app: KabalApp) -> None:
    eid = app.catalog.list_experiments()[0]["experiment_id"]
    app.sidebar.set_active_experiment(eid)
    app._on_item_inspected(eid, "experiment")
    with patch.object(app, "_update_data_tab") as data:
        app.main_tabs.active = 4  # Data
        assert data.called


def test_pending_data_request_keeps_the_latest_dataset_including_none(app: KabalApp) -> None:
    with patch.object(app, "_update_data_tab") as data:
        app._legacy_update(data_dataset_id="ds-a")
        app._legacy_update(data_dataset_id=None)  # "nothing selected" is a request too
        app._flush_legacy()
        data.assert_called_once_with(None)
