"""Phase 10g: Delete mode in the Library (red ticks, "Delete selected (N)", the typed-"yes" dialog; Compare ticks come back)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import panel as pn

from tests.test_library_delete import imported  # noqa: F401 - the fixture


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_delete_mode_swaps_the_ticks_and_restores_compare_unchanged(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    sb.toggle_comparison(ids[0], True)
    sb.toggle_comparison(ids[2], True)
    assert sb.delete_bar.visible is False

    sb.delete_mode_toggle.value = True
    assert sb.delete_mode is True
    assert all(not c.visible for c in sb._checkbox_map.values())  # the blue Compare ticks are hidden
    assert all(c.visible and c.value is False for c in sb._delete_checkbox_map.values())  # the red delete ticks show
    assert all(not b.visible for b in sb._row_trash.values())
    assert sb.delete_bar.visible is True
    assert sb.delete_selected_btn.name == "Delete selected (0)" and sb.delete_selected_btn.disabled is True
    assert sb.action_bar.panel.visible is False

    sb._delete_checkbox_map[ids[1]].value = True
    sb._delete_checkbox_map[ids[2]].value = True
    assert sb.delete_selected_ids == [ids[1], ids[2]]
    assert sb.delete_selected_btn.name == "Delete selected (2)" and sb.delete_selected_btn.disabled is False
    assert sb.compared_experiment_ids == [ids[0], ids[2]]  # untouched by the delete ticks

    sb.delete_mode_toggle.value = False
    assert sb.delete_mode is False
    assert sb.delete_selected_ids == []
    assert sb.delete_bar.visible is False
    assert sb.compared_experiment_ids == [ids[0], ids[2]]
    assert {e: c.value for e, c in sb._checkbox_map.items()} == {ids[0]: True, ids[1]: False, ids[2]: True}
    assert all(c.visible for c in sb._checkbox_map.values())
    assert all(not c.visible for c in sb._delete_checkbox_map.values())
    assert all(b.visible for b in sb._row_trash.values())
    assert sb.action_bar.panel.visible is True

    sb.delete_mode_toggle.value = True  # the delete ticks start empty again
    assert all(c.value is False for c in sb._delete_checkbox_map.values())


def test_delete_selected_needs_yes_and_deletes_only_the_ticked(imported) -> None:  # noqa: F811
    app, files, ids = imported
    before = {f: _sha(f) for f in files}
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    sb.toggle_comparison(ids[0], True)
    sb.toggle_comparison(ids[1], True)
    sb.set_delete_mode(True)
    sb._delete_checkbox_map[ids[0]].value = True
    sb._delete_checkbox_map[ids[2]].value = True
    sb.delete_selected_btn.clicks += 1

    dlg = app._delete_dialog
    body = " ".join(o.object for o in dlg.select(pn.pane.HTML))
    assert "2 experiments</b> will be deleted" in body
    assert "NOT deleted" in body
    assert dlg.delete_button.name == "Delete 2 experiments"
    assert dlg.delete_button.disabled is True
    dlg.confirm_input.value_input = "no"
    dlg.delete_button.clicks += 1
    assert len(app.catalog.list_experiments()) == 3

    dlg.confirm_input.value_input = "yes"
    dlg.delete_button.clicks += 1
    assert [e["experiment_id"] for e in app.catalog.list_experiments()] == [ids[1]]
    assert {f: _sha(f) for f in files} == before
    assert sb.delete_selected_ids == []  # the deleted ones leave the delete ticks
    assert sb.delete_selected_btn.disabled is True
    assert sb.compared_experiment_ids == [ids[1]]  # and the Compare selection, silently

    sb.set_delete_mode(False)
    assert sb._checkbox_map[ids[1]].value is True


def test_delete_mode_survives_collapsing_the_library(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    sb.set_delete_mode(True)
    sb.toggle_delete_selection(ids[0], True)
    sb.set_collapsed(True)
    sb.set_collapsed(False)
    assert sb.delete_mode_toggle.value is True
    assert sb.delete_bar.visible is True
    assert sb.delete_selected_btn.name == "Delete selected (1)"
