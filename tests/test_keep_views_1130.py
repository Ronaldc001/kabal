"""2026-11-30 performance round: a view whose inputs did not change is shown as it is when the mode switch comes back to it (no
rebuild); a write to the project, a new experiment or another default potential scale rebuilds it. Session bookkeeping is no change."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase


def test_revision_counts_project_writes_not_bookkeeping(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "r.batdb")
    try:
        cat = CatalogManager(db)
        r0 = cat.revision
        cat.con.execute("SELECT 1").fetchone()
        db.set_meta("last_viewed_experiment_id", "EXP-1")
        cat.set_meta("compare_selection", "{}")
        assert cat.revision == r0  # reads and session bookkeeping
        cat.create_experiment(experiment_id="EXP-1", name="a")
        r1 = cat.revision
        assert r1 > r0
        cat.update_experiment("EXP-1", notes="x")
        assert cat.revision > r1
        r2 = cat.revision
        cat.set_meta("potential_scale_default", "li")  # a project setting is a change
        assert cat.revision > r2
    finally:
        db.close()


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("KABAL_SESSION_FILE", str(tmp_path / "session.json"))
    from kabal.ui.app import KabalApp

    db_file = tmp_path / "k.batdb"
    db = ProjectDatabase.create_new(db_file)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-1", name="one")
    cat.create_experiment(experiment_id="EXP-2", name="two")
    db.close()
    a = KabalApp(initial_db_path=db_file)
    yield a
    if a.db is not None:
        a.db.close()


def _count(monkeypatch: pytest.MonkeyPatch, obj: Any) -> list[int]:
    calls: list[int] = []
    orig = obj.refresh

    def counted() -> None:
        calls.append(1)
        orig()

    monkeypatch.setattr(obj, "refresh", counted)
    return calls


def test_switching_back_shows_the_kept_views(app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    app.sidebar.set_active_experiment("EXP-1")
    app._on_item_inspected("EXP-1", "experiment")
    app.mode_switch.value = "Compare"
    app.mode_switch.value = "Experiment"
    exp_calls = _count(monkeypatch, app.experiment_view)
    cmp_calls = _count(monkeypatch, app.compare_view)
    for _ in range(2):
        app.mode_switch.value = "Compare"
        app.mode_switch.value = "Experiment"
    assert exp_calls == [] and cmp_calls == []  # nothing changed: both views are shown as they are
    assert app.experiment_view.panel() in app._canvas_container

    app.mode_switch.value = "Compare"
    app.catalog.update_experiment("EXP-1", notes="edited while in Compare")
    app.mode_switch.value = "Experiment"
    assert exp_calls == [1]  # a write to the project: rebuilt once
    app.mode_switch.value = "Compare"
    assert cmp_calls == [1]
    app.mode_switch.value = "Experiment"
    assert exp_calls == [1]


def test_another_experiment_is_rebuilt(app: Any) -> None:
    app.sidebar.set_active_experiment("EXP-1")
    app._on_item_inspected("EXP-1", "experiment")
    assert app.experiment_view.is_current()
    app.experiment_view.active_experiment_id = "EXP-2"
    assert not app.experiment_view.is_current()


def test_experiment_reads_are_memoised_until_the_next_write(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "m.batdb")
    try:
        cat = CatalogManager(db)
        cat.create_experiment(experiment_id="EXP-1", name="a")
        first = cat.get_experiment("EXP-1")
        assert first is not None
        first["name"] = "changed by a caller"  # a caller's change never reaches the memo
        first["members"].append({"dataset_id": "x"})
        again = cat.get_experiment("EXP-1")
        assert again is not None and again["name"] == "a" and again["members"] == []
        cat.update_experiment("EXP-1", name="b")  # a write is seen at once
        after = cat.get_experiment("EXP-1")
        assert after is not None and after["name"] == "b"
        assert cat.get_experiment("EXP-404") is None
    finally:
        db.close()
