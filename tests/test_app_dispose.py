"""KabalApp.dispose (round 1123a): a disposed app is released, so a long test run (or a server with many sessions) does not keep every
app alive. Before, no app was ever freed: Panel's link registry (``js_on_click`` of the dialogs' buttons) and the module-level busy
controller held them (about 50 MB each)."""

from __future__ import annotations

import gc
import weakref
from pathlib import Path

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import busy as busy_module
from kabal.ui.app import KabalApp
from tests.evolution_fixtures import create_evolution_experiment


def _project(tmp_path: Path) -> Path:
    db_path = tmp_path / "dispose.batdb"
    db = ProjectDatabase.create_new(db_path)
    create_evolution_experiment(CatalogManager(db), "EXP-A", "Cell A")
    db.set_meta("last_viewed_experiment_id", "EXP-A")
    db.close()
    return db_path


def test_a_disposed_app_is_released(tmp_path: Path, dispose_apps: list) -> None:
    app = KabalApp(initial_db_path=_project(tmp_path))
    assert busy_module._GLOBAL_CONTROLLER is app.busy
    ref = weakref.ref(app)
    app.dispose()
    app.dispose()  # twice is harmless
    assert busy_module._GLOBAL_CONTROLLER is None
    dispose_apps.clear()  # the conftest's list of the apps this test created (it disposes them after the test)
    del app
    gc.collect()
    assert ref() is None, "a disposed KabalApp is still referenced"


def test_the_busy_controller_holds_its_error_callback_weakly() -> None:
    controller = busy_module.BusyController()

    class Owner:
        def notify(self, msg: str) -> None:
            pass

    owner = Owner()
    controller.on_error_notification = owner.notify
    assert controller.on_error_notification is not None
    ref = weakref.ref(owner)
    del owner
    gc.collect()
    assert ref() is None and controller.on_error_notification is None
    plain: list[str] = []
    controller.on_error_notification = plain.append  # a plain callable is kept
    assert controller.on_error_notification is not None
