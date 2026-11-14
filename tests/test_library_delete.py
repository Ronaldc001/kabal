"""Phase 10f / 10g: delete one experiment from its Library row, selection mode, and the typed-"yes" confirmation of every delete."""

from __future__ import annotations

import hashlib
from pathlib import Path

import panel as pn
import pytest

from kabal.ui import delete_dialog
from kabal.ui.app import KabalApp
from tests.test_ui import _create_synthetic_mpt


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture
def imported(tmp_path: Path):
    """A project with three experiments imported from synthetic .mpt files on disk (channels 3, 4, 5)."""
    app = KabalApp(initial_db_path=tmp_path / "delete.batdb")
    src = tmp_path / "raw"
    src.mkdir()
    files = [_create_synthetic_mpt(src / f"B24_cell{c}_C0{c}.mpt", n_points=20, channel=c) for c in (3, 4, 5)]
    app.import_service.import_files(files)
    app.sidebar.rebuild_tree()
    exps = app.catalog.list_experiments()
    assert len(exps) == 3
    yield app, files, [e["experiment_id"] for e in exps]
    app.db.close()


def _count(app: KabalApp, sql: str, params: list | None = None) -> int:
    return app.catalog.con.execute(sql, params or []).fetchone()[0]


# ------------------------------------------------------------------------------------------------- the dialog (10f)


@pytest.mark.parametrize(
    ("typed", "ok"), [("yes", True), ("YES", True), ("  yes ", True), ("ye", False), ("yes!", False), ("no", False), ("", False)]
)
def test_is_confirmed(typed: str, ok: bool) -> None:
    assert delete_dialog.is_confirmed(typed) is ok


def test_delete_is_disabled_until_yes_is_typed() -> None:
    calls: list[str] = []
    dlg = delete_dialog.build_delete_dialog("Delete it?", "<p>x</p>", lambda: calls.append("go"), lambda: calls.append("cancel"))
    assert dlg.delete_button.disabled is True
    dlg.confirm_input.value_input = "ye"
    assert dlg.delete_button.disabled is True
    dlg.delete_button.clicks += 1  # a click that slips through while disabled does nothing
    assert calls == []
    dlg.confirm_input.value_input = "yes"
    assert dlg.delete_button.disabled is False
    dlg.confirm_input.value_input = "yess"
    assert dlg.delete_button.disabled is True
    dlg.confirm_input.value_input = "Yes"
    dlg.delete_button.clicks += 1
    assert calls == ["go"]
    text = " ".join(o.object for o in dlg.select(pn.pane.HTML))
    assert "cannot be undone" in text
    assert "the original raw files on disk are NOT deleted" in text


def test_every_row_has_a_trash_button_with_a_tooltip(imported) -> None:
    app, _files, ids = imported
    trash = [b for b in app.sidebar.tree_container.select(pn.widgets.Button) if "kabal-delete-exp-btn" in b.css_classes]
    assert len(trash) == len(ids)
    assert all(b.description == "Delete experiment" and b.icon == delete_dialog.TRASH_ICON_SVG for b in trash)
    batch = [b for b in app.sidebar.tree_container.select(pn.widgets.Button) if "kabal-delete-batch-btn" in b.css_classes]
    assert all(b.description == "Delete batch" for b in batch)


def test_trash_deletes_one_experiment_after_yes_and_keeps_the_raw_file(imported) -> None:
    app, files, ids = imported
    before = {f: _sha(f) for f in files}
    victim = ids[0]
    members = [m["dataset_id"] for m in app.catalog.get_experiment_members(victim)]
    assert members
    app.mode_switch.value = "Compare"
    app.sidebar.toggle_comparison(victim, True)
    app.sidebar.toggle_comparison(ids[1], True)

    trash = next(
        b for b in app.sidebar.tree_container.select(pn.widgets.Button)
        if "kabal-delete-exp-btn" in b.css_classes and b is app.sidebar._row_trash[victim]
    )  # fmt: skip
    trash.clicks += 1
    dlg = app._delete_dialog
    assert app._action_modal.visible is True
    body = " ".join(o.object for o in dlg.select(pn.pane.HTML))
    assert "1 experiment</b> will be deleted" in body
    assert "Imported files: 1" in body
    assert "NOT deleted" in body
    assert dlg.delete_button.disabled is True

    dlg.delete_button.clicks += 1  # not confirmed yet: nothing happens
    assert app.catalog.get_experiment(victim) is not None

    dlg.confirm_input.value_input = "yes"
    dlg.delete_button.clicks += 1
    assert app.catalog.get_experiment(victim) is None
    assert _count(app, "SELECT count(*) FROM experiments WHERE experiment_id = ?", [victim]) == 0
    assert _count(app, "SELECT count(*) FROM experiment_members WHERE experiment_id = ?", [victim]) == 0
    for ds in members:
        assert _count(app, "SELECT count(*) FROM datasets WHERE dataset_id = ?", [ds]) == 0
        assert _count(app, "SELECT count(*) FROM timeseries WHERE dataset_id = ?", [ds]) == 0
    assert len(app.catalog.list_experiments()) == 2  # the others stay
    assert {f: _sha(f) for f in files} == before  # the source files on disk are untouched
    assert all(f.exists() for f in files)
    assert app._action_modal.visible is False
    assert app.sidebar.compared_experiment_ids == [ids[1]]  # removed from the Compare selection silently
    assert victim not in app.sidebar._checkbox_map


def test_cancel_deletes_nothing(imported) -> None:
    app, _files, ids = imported
    app._confirm_delete_experiment(ids[0])
    app._delete_dialog.confirm_input.value_input = "yes"
    app._delete_dialog.cancel_button.clicks += 1
    assert app._action_modal.visible is False
    assert app.catalog.get_experiment(ids[0]) is not None


def test_batch_delete_uses_the_same_dialog(imported) -> None:
    app, files, ids = imported
    before = {f: _sha(f) for f in files}
    app.catalog.update_experiment(ids[0], batch="B77")
    app.catalog.update_experiment(ids[1], batch="B77")
    app._confirm_delete_batch("B77")
    dlg = app._delete_dialog
    body = " ".join(o.object for o in dlg.select(pn.pane.HTML))
    assert "2 experiments</b> will be deleted" in body and "B77" in body
    assert dlg.delete_button.disabled is True
    dlg.confirm_input.value_input = "yes"
    dlg.delete_button.clicks += 1
    assert app.catalog.get_experiment(ids[0]) is None and app.catalog.get_experiment(ids[1]) is None
    assert app.catalog.get_experiment(ids[2]) is not None
    assert {f: _sha(f) for f in files} == before


def test_batch_delete_unlinks_its_xrd_scans_like_an_experiment_delete(tmp_path: Path) -> None:
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd import XrdStore
    from tests.test_xrd_storage import _parsed

    db = ProjectDatabase.create_new(tmp_path / "b.batdb")
    try:
        cat = CatalogManager(db)
        cat.create_experiment(name="Cell A", experiment_id="EXP-A", batch="B12")
        store = XrdStore(cat)
        scan = store.add_scan(_parsed(), experiment_id="EXP-A", batch="B12")
        cat.delete_batch("B12", confirm=True)
        assert cat.get_experiment("EXP-A") is None
        kept = store.get_scan(scan.scan_id)
        assert kept is not None and kept.experiment_id is None  # the scan stays, no longer linked to a deleted experiment
    finally:
        db.close()


def test_deleting_the_open_experiment_closes_it(imported) -> None:
    app, _files, ids = imported
    app.sidebar.set_active_experiment(ids[0])
    app.experiment_view.set_active_experiment(ids[0])
    app._confirm_delete_experiment(ids[0])
    app._delete_dialog.confirm_input.value_input = "yes"
    app._delete_dialog.delete_button.clicks += 1
    assert app.experiment_view.active_experiment_id is None
    assert app.sidebar.active_experiment_id == ""


def test_summary_lists_names_techniques_and_files(imported) -> None:
    app, _files, ids = imported
    s = delete_dialog.summarize_experiments(app.catalog, ids[:2])
    assert s.count == 2
    assert s.n_files == 2
    assert s.techniques  # the synthetic files are cycling files
