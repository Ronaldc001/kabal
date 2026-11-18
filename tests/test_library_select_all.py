"""2026-11-18: a tri-state "select all / none" box in the Library header and in each group header. It acts on the Compare ticks in
Compare mode and on the delete ticks in selection mode, only on the rows that are shown (search, filters, collapsed groups)."""

from __future__ import annotations

import panel as pn

from kabal.ui import tick_all_box as tri
from tests.test_library_delete import imported  # noqa: F401 - the fixture


def _all_box(sb):
    return sb.tick_all


def _group_boxes(sb):
    return [g["box"] for g in sb._groups]


def test_the_box_is_hidden_in_experiment_mode_and_shows_in_compare_and_in_selection_mode(imported) -> None:  # noqa: F811
    app, _files, _ids = imported
    sb = app.sidebar
    app.mode_switch.value = "Experiment"
    assert _all_box(sb).visible is False and all(not b.visible for b in _group_boxes(sb))
    sb.set_select_mode(True)  # selection mode shows it in Experiment mode too
    assert _all_box(sb).visible is True and all(b.visible for b in _group_boxes(sb))
    sb.set_select_mode(False)
    assert _all_box(sb).visible is False
    app.mode_switch.value = "Compare"
    assert _all_box(sb).visible is True and all(b.visible for b in _group_boxes(sb))
    assert _all_box(sb).state == tri.NONE


def test_compare_ticks_follow_the_box_with_a_partial_state(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    box = _all_box(sb)
    box.button.clicks += 1  # empty -> select all
    assert sorted(sb.compared_experiment_ids) == sorted(ids) and box.state == tri.ALL
    assert all(c.value for c in sb._checkbox_map.values())
    assert sb.selected_dataset_ids  # the views are told once
    sb.toggle_comparison(ids[0], False)
    assert box.state == tri.PART and box.button.name == "–"
    box.button.clicks += 1  # partial -> select all
    assert sorted(sb.compared_experiment_ids) == sorted(ids) and box.state == tri.ALL and box.button.name == "✓"
    box.button.clicks += 1  # ticked -> select none
    assert sb.compared_experiment_ids == [] and box.state == tri.NONE
    assert all(g.state == tri.NONE for g in _group_boxes(sb))


def test_a_group_box_acts_on_its_own_group_and_the_library_box_follows(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    # the three experiments are in one batch group; a second group is made by giving one experiment another batch
    app.catalog.update_experiment(ids[2], batch="B25")
    sb.rebuild_tree()
    groups = sb._groups
    assert len(groups) == 2
    first = groups[0]
    first["box"].button.clicks += 1
    assert set(first["exp"]) <= set(sb.compared_experiment_ids)
    assert first["box"].state == tri.ALL
    assert _all_box(sb).state == tri.PART
    assert not set(groups[1]["exp"]) & set(sb.compared_experiment_ids)
    first["box"].button.clicks += 1
    assert not set(first["exp"]) & set(sb.compared_experiment_ids)


def test_only_the_rows_shown_are_selected(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    # the search hides rows: they are not drawn and the box leaves them alone
    sb.search_input.value = "cell3"
    shown = list(sb._checkbox_map)
    assert 0 < len(shown) < len(ids)
    _all_box(sb).button.clicks += 1
    assert sorted(sb.compared_experiment_ids) == sorted(shown)
    sb.search_input.value = ""
    assert _all_box(sb).state == tri.PART  # the hidden rows come back unticked
    # a collapsed group's rows are not shown: the Library box leaves them alone, its own box still works
    sb.clear_comparison()
    sb.rebuild_tree()
    group = sb._groups[0]
    group["rows_box"].visible = False
    sb._refresh_tick_boxes()
    _all_box(sb).button.clicks += 1
    assert sb.compared_experiment_ids == []  # nothing else was shown
    group["box"].button.clicks += 1
    assert sorted(sb.compared_experiment_ids) == sorted(group["exp"])


def test_selection_mode_ticks_are_the_delete_ticks_and_the_modal_shows_the_count(imported) -> None:  # noqa: F811
    app, _files, ids = imported
    sb = app.sidebar
    app.mode_switch.value = "Compare"
    sb.toggle_comparison(ids[0], True)
    sb.set_select_mode(True)
    box = _all_box(sb)
    assert box.state == tri.NONE  # the Compare tick of ids[0] is not a delete tick
    box.button.clicks += 1
    assert sorted(sb.delete_selected_ids) == sorted(ids) and box.state == tri.ALL
    assert "3 selected" in sb.selection_count.object and sb.selection_delete_btn.disabled is False
    assert sb.compared_experiment_ids == [ids[0]]  # the Compare ticks are untouched
    sb._delete_checkbox_map[ids[1]].value = False
    assert box.state == tri.PART
    sb.selection_delete_btn.clicks += 1  # the confirmation still asks for "yes" and states the count
    texts = " ".join(str(o.object) for o in app._action_modal.select(pn.pane.HTML)) + " " + " ".join(
        str(o.object) for o in app._action_modal.select(pn.pane.Markdown)
    )
    assert app._action_modal.visible and "2 experiments" in texts
    assert app.catalog.get_experiment(ids[1]) is not None and app.catalog.get_experiment(ids[0]) is not None  # nothing deleted yet
    box.button.clicks += 1  # partial -> all again, then none
    box.button.clicks += 1
    assert sb.delete_selected_ids == [] and box.state == tri.NONE
