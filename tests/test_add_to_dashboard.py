"""Phase 10 step 10.5: the ☆ button, the "Add to dashboard" dialog and the Edit -> Update panel round trip."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache
from kabal.ui.add_to_dashboard import ADD_NEW, UPDATE_PREFIX
from kabal.ui.app import KabalApp
from kabal.ui.style import STAR_LABEL_ADD, STAR_LABEL_IN
from tests.evolution_fixtures import create_evolution_experiment

IDS = ["EXP-A", "EXP-B"]


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "star.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.05)
    db.set_meta("last_viewed_experiment_id", "EXP-A")
    db.close()
    app = KabalApp(initial_db_path=db_path)
    app.messages = []  # type: ignore[attr-defined]
    for level in ("info", "warning", "error", "success"):
        monkeypatch.setattr(app, f"notify_{level}", lambda m, _l=level: app.messages.append((_l, m)))  # type: ignore[attr-defined]
    yield app
    if app.db:
        app.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _store(app: KabalApp) -> DashboardStore:
    return DashboardStore(app.catalog)


def _click(widget: Any) -> None:
    widget.clicks += 1


def _stars(view: Any) -> list[Any]:
    """The stars of the four cycling plot cards (the expanded view and the EIS card / workspace have their own, tested apart)."""
    own = [
        getattr(view, "_expanded_star", None),
        getattr(view, "_eis_star", None),
        getattr(getattr(view, "_eis_ws", None), "star", None),
    ]
    return [s for s in view._star_buttons if s not in own]


# ---------------------------------------------------------------------------------------------------------------- stars


def test_experiment_cards_have_a_star_each_and_it_is_enabled_with_an_open_experiment(app: KabalApp) -> None:
    view = app.experiment_view
    # four cycling cards + the Rate capability card (Phase 12e)
    assert len(_stars(view)) == 5 and app.experiment_view.active_experiment_id == "EXP-A"
    view.refresh()
    cycling, rate = _stars(view)[:4], _stars(view)[4]
    assert [s.widget.name for s in cycling] == [STAR_LABEL_ADD] * 4
    assert all(not s.widget.disabled and s.widget.description == "Add to dashboard" for s in cycling)
    # EXP-A runs at one current: its Rate capability card is hidden and the star says why it cannot be used
    assert rate.widget.disabled and "not a rate series" in rate.widget.description


def test_star_is_disabled_with_a_reason_when_nothing_can_be_captured(app: KabalApp) -> None:
    app.experiment_view.set_active_experiment(None, refresh=False)
    app.experiment_view.refresh_stars()
    star = _stars(app.experiment_view)[0].widget
    assert star.disabled and "Open an experiment" in star.description
    compare_star = app.compare_view._one_star.widget
    assert (
        compare_star.disabled and "Select at least one experiment" in compare_star.description
    )  # nothing selected in Compare


def test_compare_one_plot_has_a_star_that_follows_the_plot_type(app: KabalApp) -> None:
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(IDS)
    app.compare_view.set_selected_experiments(IDS)
    app.compare_view.refresh()
    view = app.compare_view
    assert view._one_star.widget.visible and not view._one_star.widget.disabled
    assert not hasattr(view, "_dashboard_container")  # no four-plot layout any more: the One plot's star is the one
    view._one_plot_selector.value = "dQ/dV"
    assert view._one_star.widget.visible
    spec = view.to_plot_spec(spec_kind := "dqdv")
    assert spec.kind == spec_kind and spec.experiment_ids == IDS


# ------------------------------------------------------------------------------------------------------------- dialog


def _type(dialog: Any, text: str) -> None:
    """Type ``text`` in the dashboard combobox without pressing Enter (the Add button then takes what is shown)."""
    dialog.combo.text = text


def _enter(dialog: Any, text: str) -> None:
    """Type ``text`` and press Enter (or click an entry of the list)."""
    dialog.combo.text = text
    dialog.combo.committed = [dialog.combo.committed[0] + 1, text]


def _open_dialog_from_experiment_star(app: KabalApp, index: int = 0) -> Any:
    star = _stars(app.experiment_view)[index]
    _click(star.widget)
    assert app._action_modal.visible
    return app._add_dialog


def test_star_opens_the_dialog_with_a_new_dashboard_when_none_exist(app: KabalApp) -> None:
    dialog = _open_dialog_from_experiment_star(app)
    assert list(dialog.combo.options) == [] and dialog.combo.text == "" and dialog.combo.visible
    assert "Voltage profile · Cell A" in dialog.what.object and "all cycles · both · mAh" in dialog.what.object
    dialog.add_btn.clicks += 1  # no name
    assert "Enter or choose a dashboard name" in dialog.error.object and _store(app).list_dashboards() == []
    _type(dialog, "V2S3 cathodes")
    dialog.panel_title.value = "  My   profile "
    dialog.size.value = "2×1"
    dialog.add_btn.clicks += 1
    dash = _store(app).list_dashboards()
    assert [d.name for d in dash] == ["V2S3 cathodes"]
    (panel,) = _store(app).list_panels(dash[0].dashboard_id)
    assert (panel.kind, panel.title, panel.w, panel.h) == ("profile", "My profile", 2, 1)
    spec = panel.load_spec().spec
    assert (
        spec is not None
        and spec.experiment_ids == ["EXP-A"]
        and spec.display["color_by"] == "cycle"
        and spec.provenance["experiments"]["EXP-A"]
    )
    assert (
        "Added to" in dialog.what.object
        and "V2S3 cathodes" in dialog.what.object
        and dialog.open_btn.visible
        and dialog.close_btn.visible
    )
    assert not dialog.add_btn.visible and not dialog.combo.visible
    assert _store(app).get_last_dashboard_id() == dash[0].dashboard_id


def test_the_star_turns_into_a_filled_star_and_lists_the_dashboard(app: KabalApp) -> None:
    dialog = _open_dialog_from_experiment_star(app, 0)
    _type(dialog, "Board")
    dialog.add_btn.clicks += 1
    stars = _stars(app.experiment_view)
    assert stars[0].widget.name == STAR_LABEL_IN and "Board" in stars[0].widget.description
    assert [s.widget.name for s in stars[1:]] == [STAR_LABEL_ADD] * 4  # only the profile card's recipe is in a dashboard
    # a different option of the same plot is a different recipe
    app.experiment_view.show_grid = True
    app.experiment_view.refresh_stars()
    assert stars[0].widget.name == STAR_LABEL_ADD
    app.experiment_view.show_grid = False
    app.experiment_view.refresh_stars()
    assert stars[0].widget.name == STAR_LABEL_IN


def test_adding_to_an_existing_dashboard_with_its_columns_and_sizes(app: KabalApp) -> None:
    store = _store(app)
    two = store.create_dashboard("Two columns")
    three = store.create_dashboard("Three columns", columns=3)
    dialog = _open_dialog_from_experiment_star(app, 1)
    assert list(dialog.combo.options) == ["Two columns  (0 panels)", "Three columns  (0 panels)"]
    _enter(dialog, "Two columns")
    assert dialog.size.options == ["1×1", "2×1", "2×2"]
    _enter(dialog, "Three columns")
    assert "3×1" in dialog.size.options
    dialog.size.value = "3×1"
    _enter(dialog, "Two columns")  # a size the dashboard cannot take falls back
    assert dialog.size.value == "1×1"
    _enter(dialog, "Three columns")
    dialog.size.value = "3×2"
    dialog.add_btn.clicks += 1
    (panel,) = store.list_panels(three.dashboard_id)
    assert (panel.kind, panel.w, panel.h) == ("dqdv", 3, 2)
    assert store.list_panels(two.dashboard_id) == []


def test_the_same_plot_can_be_added_twice(app: KabalApp) -> None:
    store = _store(app)
    d = store.create_dashboard("Board")
    for _ in range(2):
        dialog = _open_dialog_from_experiment_star(app, 0)
        if dialog.mode.visible:  # the second time: the plot is in Board already, "Add as new panel" must be chosen
            dialog.mode.value = ADD_NEW
        _enter(dialog, "Board")
        dialog.add_btn.clicks += 1
        app._close_action_modal()
    assert len(store.list_panels(d.dashboard_id)) == 2


def test_a_plot_already_in_a_dashboard_offers_update_existing_panel_by_default(app: KabalApp) -> None:
    store = _store(app)
    d = store.create_dashboard("Board", columns=3)
    dialog = _open_dialog_from_experiment_star(app, 0)
    assert not dialog.mode.visible and dialog.add_btn.name == "Add panel"
    _enter(dialog, "Board")
    dialog.panel_title.value = "Mine"
    dialog.size.value = "2×1"
    dialog.add_btn.clicks += 1
    app._close_action_modal()
    (panel,) = store.list_panels(d.dashboard_id)
    # the look changed (a curve colour), the recipe did not: ★ stays, and ☆ now offers to update that panel
    from kabal.ui import app_style

    app_style.set_view_curve_colors("experiment", "profile", {"Cycle 1": "#123456"})
    dialog = _open_dialog_from_experiment_star(app, 0)
    assert dialog.mode.visible and list(dialog.mode.options) == ["Update existing panel in Board · Mine", ADD_NEW]
    assert dialog.mode.value.startswith(UPDATE_PREFIX) and dialog.add_btn.name == "Update panel"
    assert not dialog.combo.visible and not dialog.size.visible and not dialog.panel_title.visible
    dialog.add_btn.clicks += 1
    (updated,) = store.list_panels(d.dashboard_id)
    assert updated.panel_id == panel.panel_id and (updated.title, updated.w, updated.h) == ("Mine", 2, 1)
    assert updated.load_spec().spec.curve_colors == {"Cycle 1": "#123456"}
    assert "Updated the panel in" in dialog.what.object and dialog.open_btn.visible
    app._close_action_modal()
    # "Add as new panel" shows the dashboard, title and size again
    dialog = _open_dialog_from_experiment_star(app, 0)
    dialog.mode.value = ADD_NEW
    assert dialog.combo.visible and dialog.size.visible and dialog.add_btn.name == "Add panel"
    app_style.clear_view_looks()


def test_open_dashboard_shortcut_switches_to_the_dashboard_view(app: KabalApp) -> None:
    dialog = _open_dialog_from_experiment_star(app)
    _type(dialog, "Shortcut")
    dialog.add_btn.clicks += 1
    dialog.open_btn.clicks += 1
    assert app.mode_switch.value == "Dashboard" and not app._action_modal.visible
    view = app.dashboard_view
    assert view.store.get_dashboard(view.active_id).name == "Shortcut" and len(view.cards) == 1
    assert next(iter(view.cards.values())).plot.visible


def test_dialog_names_a_capture_problem_instead_of_failing(app: KabalApp) -> None:
    app.experiment_view.set_active_experiment(None, refresh=False)
    app._open_add_to_dashboard(lambda with_prov: app.experiment_view.to_plot_spec("profile", with_prov))
    dialog = app._add_dialog
    assert "Open an experiment" in dialog.error.object and dialog.add_btn.disabled


def test_adding_from_compare_keeps_the_experiment_order_and_options(app: KabalApp) -> None:
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(["EXP-B", "EXP-A"])
    app.compare_view.set_selected_experiments(["EXP-B", "EXP-A"])
    app.compare_view.delta_v_mv = 3.0
    app.compare_view.refresh()
    app.compare_view._one_plot_selector.value = "dQ/dV"
    star = app.compare_view._one_star
    _click(star.widget)
    dialog = app._add_dialog
    assert "dQ/dV · Cell B, Cell A" in dialog.what.object
    _type(dialog, "From Compare")
    dialog.add_btn.clicks += 1
    (panel,) = _store(app).list_panels(_store(app).list_dashboards()[0].dashboard_id)
    spec = panel.load_spec().spec
    assert (
        spec is not None
        and spec.experiment_ids == ["EXP-B", "EXP-A"]
        and spec.analysis["delta_v_mV"] == 3.0
        and spec.display["color_by"] == "experiment"
    )


# ------------------------------------------------------------------------------------------------- Edit -> Update panel


def _panel_from_experiment(app: KabalApp, **state: Any) -> str:
    """Add a profile panel captured from the Experiment view (with ``state`` set on it) and return its id."""
    for key, value in state.items():
        setattr(app.experiment_view, key, value)
    dialog = _open_dialog_from_experiment_star(app, 0)
    _type(dialog, "Board")
    dialog.panel_title.value = "My panel"
    dialog.add_btn.clicks += 1
    app._close_action_modal()
    return _store(app).list_panels(_store(app).list_dashboards()[0].dashboard_id)[0].panel_id


def test_edit_opens_the_experiment_view_with_the_spec_and_update_writes_it_back(app: KabalApp) -> None:
    panel_id = _panel_from_experiment(app, cycle_mode="Pick...", pick_cycle_spec="1, 2", capacity_mode="specific")
    app.mode_switch.value = "Dashboard"
    card = app.dashboard_view.cards[panel_id]
    assert not card.edit_btn.disabled
    figure_before = card.plot.object
    _click(card.edit_btn)

    assert app.mode_switch.value == "Experiment" and app.experiment_view._expanded_edit_box.visible
    assert (
        "Editing panel" in app._edit_banner_text.object
        and "My panel" in app._edit_banner_text.object
        and "Board" in app._edit_banner_text.object
    )
    view = app.experiment_view
    assert (view.cycle_mode, view.pick_cycle_spec, view.capacity_mode) == ("Pick...", "1, 2", "specific")
    assert view._pick_input.value == "1, 2" and view._unit_mode_btn.value == "mAh/g"
    assert app._canvas_container.objects[0] is app._edit_banner

    view._pick_input.value = "3"  # the user changes the plot with the view's own controls
    _click(app._edit_update_btn)
    assert app.mode_switch.value == "Dashboard" and not app._edit_banner.visible and app._edit_session is None
    spec = _store(app).get_panel(panel_id).load_spec().spec  # type: ignore[union-attr]
    assert spec is not None and spec.cycles.pick == "3" and spec.capacity_mode == "specific"
    assert _store(app).get_panel(panel_id).title == "My panel"  # type: ignore[union-attr]
    assert ("info", "Panel updated.") in app.messages
    updated = app.dashboard_view.cards[panel_id]
    assert (
        updated.plot.visible
        and updated.plot.object is not None
        and updated.plot.object.to_json() != figure_before.to_json()
    )
    assert "cycles 3" in updated.subtitle_pane.object


def test_edit_without_changes_keeps_the_recipe_and_refreshes_the_stamps(app: KabalApp) -> None:
    panel_id = _panel_from_experiment(app, cycle_mode="One", current_single_cycle=2)
    before = _store(app).get_panel(panel_id).spec_json  # type: ignore[union-attr]
    app.mode_switch.value = "Dashboard"
    _click(app.dashboard_view.cards[panel_id].edit_btn)
    assert (
        app.experiment_view.cycle_mode == "One"
        and app.experiment_view.current_single_cycle == 2
        and app.experiment_view._stepper_box.visible
    )
    _click(app._edit_update_btn)
    after = _store(app).get_panel(panel_id).spec_json  # type: ignore[union-attr]
    assert ps.recipe_key(ps.parse(after).spec) == ps.recipe_key(ps.parse(before).spec)  # type: ignore[arg-type]


def test_cancel_returns_to_the_dashboard_without_changing_the_panel(app: KabalApp) -> None:
    panel_id = _panel_from_experiment(app)
    before = _store(app).get_panel(panel_id).spec_json  # type: ignore[union-attr]
    app.mode_switch.value = "Dashboard"
    _click(app.dashboard_view.cards[panel_id].edit_btn)
    app.experiment_view.direction_mode = "Charge"  # a change that is thrown away
    _click(app._edit_cancel_btn)
    assert app.mode_switch.value == "Dashboard" and not app._edit_banner.visible and app._edit_session is None
    assert _store(app).get_panel(panel_id).spec_json == before  # type: ignore[union-attr]


def test_leaving_for_the_dashboard_by_the_mode_switch_ends_the_edit(app: KabalApp) -> None:
    panel_id = _panel_from_experiment(app)
    app.mode_switch.value = "Dashboard"
    _click(app.dashboard_view.cards[panel_id].edit_btn)
    assert app.experiment_view._expanded_edit_box.visible
    app.mode_switch.value = "Dashboard"
    assert not app.experiment_view._expanded_edit_box.visible and app._edit_session is None


def test_a_compare_panel_that_the_experiment_view_cannot_show_opens_in_compare(app: KabalApp) -> None:
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(["EXP-B", "EXP-A"])
    app.compare_view.set_selected_experiments(["EXP-B", "EXP-A"])
    app.compare_view.cycle_mode, app.compare_view.pick_cycle_spec, app.compare_view.direction_mode = (
        "Pick...",
        "1, 2",
        "Both",
    )
    app.compare_view.refresh()
    star = app.compare_view._one_star  # the One plot shows the Profile
    _click(star.widget)
    _type(app._add_dialog, "Compare board")
    app._add_dialog.add_btn.clicks += 1
    app._close_action_modal()
    panel_id = _store(app).list_panels(_store(app).list_dashboards()[0].dashboard_id)[0].panel_id

    app.mode_switch.value = "Dashboard"
    _click(app.dashboard_view.cards[panel_id].edit_btn)
    assert app.mode_switch.value == "Compare" and app.compare_view._expanded_chrome.edit_box.visible
    assert "Opened in Compare: it compares several experiments" in app._edit_banner_text.object
    view = app.compare_view
    assert (
        view.layout_mode == "One plot"
        and view.active_one_plot_type == "Profile"
        and view.selected_experiment_ids == ["EXP-B", "EXP-A"]
    )
    assert (view.cycle_mode, view.pick_cycle_spec, view.direction_mode) == (
        "Pick...",
        "1, 2",
        "Both",
    ) and view._one_plot_selector.value == "Profile"
    view.show_grid = True
    _click(app._edit_update_btn)
    spec = _store(app).get_panel(panel_id).load_spec().spec  # type: ignore[union-attr]
    assert (
        app.mode_switch.value == "Dashboard"
        and spec is not None
        and spec.display["show_grid"] is True
        and spec.experiment_ids == ["EXP-B", "EXP-A"]
    )


def test_a_single_experiment_panel_with_options_the_experiment_view_lacks_opens_in_compare(app: KabalApp) -> None:
    store = _store(app)
    d = store.create_dashboard("D")
    spec = ps.default_spec("dqdv", [ps.ExperimentRef("EXP-A", "Cell A")])
    spec = ps.PlotSpec(
        **{**spec.__dict__, "direction": "discharge"}
    )  # colour by experiment: the Experiment cards colour by cycle
    panel = store.add_panel(d.dashboard_id, spec)
    app.mode_switch.value = "Dashboard"
    _click(app.dashboard_view.cards[panel.panel_id].edit_btn)
    assert app.mode_switch.value == "Compare"
    assert (
        "Opened in Compare:" in app._edit_banner_text.object and "colours by experiment" in app._edit_banner_text.object
    )
    assert app.compare_view._adv_delta_v_input.value == 1.0


def test_edit_problems_are_messages(app: KabalApp) -> None:
    store = _store(app)
    d = store.create_dashboard("D")
    gone = store.add_panel(d.dashboard_id, ps.default_spec("profile", [ps.ExperimentRef("EXP-GONE", "x")]))
    broken = store.add_panel(d.dashboard_id, ps.default_spec("profile", ["EXP-A"]))
    store._con.execute("UPDATE dashboard_panels SET spec_json = '{broken' WHERE panel_id = ?", [broken.panel_id])
    nyquist = store.add_panel(d.dashboard_id, ps.default_spec("nyquist", ["EXP-A"]))
    app.mode_switch.value = "Dashboard"
    cards = app.dashboard_view.cards
    assert cards[nyquist.panel_id].edit_btn.disabled  # EIS kinds: not yet
    _click(cards[gone.panel_id].edit_btn)
    assert (
        app.messages[-1][0] == "error"
        and "no longer exist" in app.messages[-1][1]
        and app.mode_switch.value == "Dashboard"
    )
    _click(cards[broken.panel_id].edit_btn)
    assert app.messages[-1][0] == "error" and "cannot be edited" in app.messages[-1][1]
    assert (
        app._edit_session is None
        and not app.compare_view._expanded_chrome.edit_box.visible
        and not app._edit_banner.visible
    )


def test_edit_banner_is_hidden_by_default_and_sits_above_every_view(app: KabalApp) -> None:
    assert not app._edit_banner.visible
    for mode, view in (
        ("Compare", app.compare_view),
        ("Experiment", app.experiment_view),
        ("Dashboard", app.dashboard_view),
    ):
        app.mode_switch.value = mode
        assert app._canvas_container.objects == [app._edit_banner, view.panel()]


def test_expanded_view_has_its_own_star_for_the_expanded_plot(app: KabalApp) -> None:
    view = app.experiment_view
    star = view._expanded_star
    assert star in view._star_buttons and star not in _stars(view)
    view.expand_plot_for_edit("dqdv")
    assert view.expanded_plot_key == "dqdv" and not star.widget.disabled and star.widget.name == STAR_LABEL_ADD
    assert view.to_plot_spec(view._expanded_spec_kind()).kind == "dqdv"
    dialog = _open_dialog_from_experiment_star(
        app, 0
    )  # any star opens the dialog; the expanded one captures the expanded plot
    app._close_action_modal()
    _click(star.widget)
    assert app._action_modal.visible and "dQ/dV · Cell A" in app._add_dialog.what.object
    app._close_action_modal()
    view.collapse_expanded_quiet()
    assert view.expanded_plot_key is None
    assert dialog is app._add_dialog


# ------------------------------------------------------------------------------------------------ the combobox (create / select / duplicate / empty)


def test_combobox_choice_helpers() -> None:
    from kabal.ui.add_to_dashboard import (
        clean_name,
        create_option,
        find_dashboard,
        parse_create_option,
    )

    names = {"D1": "Cathodes", "D2": "Anodes  2"}
    assert clean_name("  a   b ") == "a b" and clean_name(None) == ""
    assert (
        create_option(" New  one ") == '+ Create "New one"' and parse_create_option('+ Create "New one"') == "New one"
    )
    assert (
        parse_create_option("Cathodes") is None
        and parse_create_option('+ Create ""') is None
        and parse_create_option(None) is None
    )
    assert (
        find_dashboard("cathodes", names) == "D1"
        and find_dashboard(" ANODES 2 ", names) == "D2"
        and find_dashboard("x", names) is None
    )
    assert find_dashboard("", names) is None


def test_combobox_defaults_to_the_last_dashboard_used(app: KabalApp) -> None:
    store = _store(app)
    store.create_dashboard("First")
    second = store.create_dashboard("Second")
    store.set_last_dashboard_id(second.dashboard_id)
    dialog = _open_dialog_from_experiment_star(app)
    assert (
        dialog.combo.text == "Second  (0 panels)"
        and dialog.combo.text == "Second  (0 panels)"
        and list(dialog.combo.options) == ["First  (0 panels)", "Second  (0 panels)"]
    )
    dialog.add_btn.clicks += 1
    assert [p.kind for p in store.list_panels(second.dashboard_id)] == ["profile"]


def test_combobox_typing_offers_create_and_enter_creates_and_selects(app: KabalApp) -> None:
    store = _store(app)
    store.create_dashboard("Cathodes")
    dialog = _open_dialog_from_experiment_star(app)
    assert list(dialog.combo.options) == [
        "Cathodes  (0 panels)"
    ]  # the ``+ Create "<typed>"`` entry is added in the browser (visual test)
    _enter(dialog, '+ Create "Anodes"')  # a click on the create entry only chooses the name ...
    assert [d.name for d in store.list_dashboards()] == ["Cathodes"]
    assert dialog.combo.text == "Anodes" and "will be created" in dialog.note.object
    dialog.add_btn.clicks += 1  # ... the dashboard is created by Add panel
    assert [d.name for d in store.list_dashboards()] == ["Cathodes", "Anodes"]
    (anodes,) = [d for d in store.list_dashboards() if d.name == "Anodes"]
    assert len(store.list_panels(anodes.dashboard_id)) == 1


def test_combobox_cancel_after_choosing_a_new_name_leaves_no_trace(app: KabalApp) -> None:
    store = _store(app)
    store.create_dashboard("Cathodes")
    dialog = _open_dialog_from_experiment_star(app)
    _enter(dialog, '+ Create "Anodes"')
    dialog.cancel_btn.clicks += 1
    assert [d.name for d in store.list_dashboards()] == ["Cathodes"]
    assert (
        store.get_last_dashboard_id() is None
        or store.get_last_dashboard_id() == store.list_dashboards()[0].dashboard_id
    )


def test_combobox_a_failed_add_does_not_leave_the_new_dashboard(app: KabalApp, monkeypatch: pytest.MonkeyPatch) -> None:
    from kabal.storage.dashboards import DashboardStore

    store = _store(app)
    dialog = _open_dialog_from_experiment_star(app)
    _enter(dialog, "Fresh")

    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(DashboardStore, "add_panel", boom)
    dialog.add_btn.clicks += 1
    assert "disk full" in dialog.error.object and store.list_dashboards() == []


def test_combobox_enter_on_free_text_chooses_it_and_add_creates_it(app: KabalApp) -> None:
    store = _store(app)
    dialog = _open_dialog_from_experiment_star(app)
    _enter(dialog, "  Fresh   board ")
    assert store.list_dashboards() == [] and dialog.combo.text == "Fresh board"
    dialog.add_btn.clicks += 1
    assert [d.name for d in store.list_dashboards()] == ["Fresh board"]


def test_combobox_a_case_insensitive_match_selects_instead_of_duplicating(app: KabalApp) -> None:
    store = _store(app)
    existing = store.create_dashboard("Cathodes")
    dialog = _open_dialog_from_experiment_star(app)
    _enter(dialog, "CATHODES")
    assert [d.name for d in store.list_dashboards()] == ["Cathodes"] and dialog.combo.text == "Cathodes  (0 panels)"
    _enter(dialog, '+ Create "cathodes"')
    assert len(store.list_dashboards()) == 1
    _type(dialog, "caTHodes")  # typed, then Add without Enter: still no duplicate
    dialog.add_btn.clicks += 1
    assert len(store.list_dashboards()) == 1 and len(store.list_panels(existing.dashboard_id)) == 1


def test_combobox_rejects_an_empty_name_inline(app: KabalApp) -> None:
    store = _store(app)
    store.create_dashboard("Cathodes")
    dialog = _open_dialog_from_experiment_star(app)
    _type(dialog, "   ")  # the user cleared the field
    dialog.add_btn.clicks += 1
    assert "Enter or choose a dashboard name" in dialog.error.object
    assert [d.name for d in store.list_dashboards()] == ["Cathodes"] and store.list_panels(
        store.list_dashboards()[0].dashboard_id
    ) == []
    assert dialog.add_btn.visible  # still open
    _enter(dialog, "")
    assert "Enter or choose a dashboard name" in dialog.error.object and len(store.list_dashboards()) == 1


def test_menu_entries_full_list_filter_and_last_entry() -> None:
    from kabal.ui.dashboard_combo import NEW_ENTRY, menu_entries

    labels = ["Board 1  (2 panels)", "Board 2  (1 panel)", "Anodes  (0 panels)"]
    everything = [("existing", label) for label in labels]
    # opened by a click: the FULL list whatever the field holds, and "+ New dashboard…" always last
    assert menu_entries("", labels, filtering=False) == [*everything, ("new", NEW_ENTRY)]
    assert menu_entries("Board 1  (2 panels)", labels, filtering=False) == [*everything, ("new", NEW_ENTRY)]
    # typing filters (case-insensitive, anywhere in the entry); a partial text that names no dashboard offers to create it
    assert menu_entries("boa", labels, filtering=True) == [
        ("existing", labels[0]),
        ("existing", labels[1]),
        ("create", '+ Create "boa"'),
    ]
    assert menu_entries("  Fresh   one ", labels, filtering=True) == [
        ("create", '+ Create "Fresh one"')
    ]  # matches nothing
    # an existing name (any case, with or without its "(N panels)") offers no create entry
    assert menu_entries("board 1", labels, filtering=True) == [("existing", labels[0]), ("new", NEW_ENTRY)]
    assert menu_entries("Board 2  (1 panel)", labels, filtering=True) == [("existing", labels[1]), ("new", NEW_ENTRY)]
    assert menu_entries("", [], filtering=False) == [("new", NEW_ENTRY)]  # no dashboards yet


def test_combobox_new_dashboard_entry_clears_the_choice(app: KabalApp) -> None:
    store = _store(app)
    store.create_dashboard("Cathodes")
    dialog = _open_dialog_from_experiment_star(app)
    assert dialog.combo.text == "Cathodes  (0 panels)"
    _enter(dialog, "+ New dashboard…")
    assert dialog.combo.text == "" and not dialog.error.object  # waiting for a name, nothing created, no error yet
    dialog.add_btn.clicks += 1
    assert "Enter or choose a dashboard name" in dialog.error.object and len(store.list_dashboards()) == 1
    _type(dialog, "Anodes")
    dialog.add_btn.clicks += 1
    assert [d.name for d in store.list_dashboards()] == ["Cathodes", "Anodes"]
