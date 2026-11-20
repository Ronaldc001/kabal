"""Phase 10g, redesigned in the review of 2026-11-14: the Library's selection mode (the header's Select icon button, selection ticks
instead of the Compare ticks, a floating "N selected · Delete · Cancel" bar, Esc / Cancel leave it, the typed-"yes" dialog)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import panel as pn

from tests.test_library_delete import imported  # noqa: F401 - the fixture


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _count_text(sb) -> str:
    return sb.selection_count.object


def test_select_swaps_the_ticks_and_restores_compare_unchanged(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    sb.toggle_comparison(ids[0], True)
    sb.toggle_comparison(ids[2], True)
    assert sb.selection_bar.visible is False
    assert "kabal-on" not in sb.select_btn.css_classes
    assert sb.select_btn.description.startswith("Select to delete")  # a trash icon since 2026-11-20
    assert "M19 6v14" in sb.select_btn.icon  # Lucide trash-2

    sb.select_btn.clicks += 1
    assert sb.select_mode is True
    assert "kabal-on" in sb.select_btn.css_classes
    assert sb.selection_keys.active is True
    assert all(not c.visible for c in sb._checkbox_map.values())  # the Compare ticks are hidden
    assert all(c.visible and c.value is False for c in sb._delete_checkbox_map.values())  # the selection ticks show
    assert all(not b.visible for b in sb._row_trash.values())
    assert sb.selection_bar.visible is True
    assert "0 selected" in _count_text(sb) and sb.selection_delete_btn.disabled is True
    assert sb.action_bar.panel.visible is False

    sb._delete_checkbox_map[ids[1]].value = True
    sb._delete_checkbox_map[ids[2]].value = True
    assert sb.delete_selected_ids == [ids[1], ids[2]]
    assert "2 selected" in _count_text(sb) and sb.selection_delete_btn.disabled is False
    assert sb.compared_experiment_ids == [ids[0], ids[2]]  # untouched by the selection ticks

    sb.selection_cancel_btn.clicks += 1  # Cancel leaves selection mode
    assert sb.select_mode is False
    assert sb.delete_selected_ids == []
    assert sb.selection_bar.visible is False
    assert sb.compared_experiment_ids == [ids[0], ids[2]]
    assert {e: c.value for e, c in sb._checkbox_map.items()} == {ids[0]: True, ids[1]: False, ids[2]: True}
    assert all(c.visible for c in sb._checkbox_map.values())
    assert all(b.visible for b in sb._row_trash.values())
    assert sb.action_bar.panel.visible is True

    sb.set_select_mode(True)  # the selection starts empty again
    assert all(c.value is False for c in sb._delete_checkbox_map.values())


def test_escape_leaves_selection_mode(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    sb.set_select_mode(True)
    sb.toggle_delete_selection(ids[0], True)
    sb.selection_keys.esc_count += 1  # what the page's Esc listener does
    assert sb.select_mode is False
    assert sb.delete_selected_ids == []
    assert sb.selection_keys.active is False


def test_bar_delete_needs_yes_deletes_only_the_ticked_and_ends_selection(imported) -> None:  # noqa: F811
    app, files, ids = imported
    before = {f: _sha(f) for f in files}
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    sb.toggle_comparison(ids[0], True)
    sb.toggle_comparison(ids[1], True)
    sb.set_select_mode(True)
    sb._delete_checkbox_map[ids[0]].value = True
    sb._delete_checkbox_map[ids[2]].value = True
    sb.selection_delete_btn.clicks += 1

    dlg = app._delete_dialog
    body = " ".join(o.object for o in dlg.select(pn.pane.HTML))
    assert "2 experiments</b> will be deleted" in body
    assert "NOT deleted" in body
    assert dlg.delete_button.name == "Delete 2 experiments"
    assert dlg.delete_button.disabled is True
    dlg.confirm_input.value_input = "no"
    dlg.delete_button.clicks += 1
    assert len(app.catalog.list_experiments()) == 3
    assert sb.select_mode is True  # nothing deleted: still selecting

    dlg.confirm_input.value_input = "yes"
    dlg.delete_button.clicks += 1
    assert [e["experiment_id"] for e in app.catalog.list_experiments()] == [ids[1]]
    assert {f: _sha(f) for f in files} == before
    assert sb.select_mode is False  # the delete ends selection mode
    assert sb.delete_selected_ids == []
    assert sb.compared_experiment_ids == [ids[1]]  # the deleted ones leave the Compare selection, silently
    assert sb._checkbox_map[ids[1]].value is True and sb._checkbox_map[ids[1]].visible


def test_selection_mode_survives_collapsing_the_library(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    sb.set_select_mode(True)
    sb.toggle_delete_selection(ids[0], True)
    sb.set_collapsed(True)
    sb.set_collapsed(False)
    assert sb.select_mode is True
    assert "kabal-on" in sb.select_btn.css_classes
    assert sb.selection_bar.visible is True
    assert "1 selected" in _count_text(sb)
