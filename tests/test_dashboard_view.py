"""Phase 10 step 10.4: the Dashboard view (third mode), picker, grid, sizes, dialogs, empty states, session."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache
from kabal.ui.app import KabalApp
from kabal.ui.dashboard_view import FIRST_SCREEN_CELLS, SIZE_LABELS, DashboardView, size_options
from tests.evolution_fixtures import create_evolution_experiment

IDS = ["EXP-A", "EXP-B"]


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "dash_view.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.05)
    db.close()
    app = KabalApp(initial_db_path=db_path)
    yield app
    if app.db:
        app.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _spec(kind: str = "profile", ids: list[str] = IDS) -> ps.PlotSpec:
    spec = ps.default_spec(kind, [ps.ExperimentRef(i, i) for i in ids])
    return ps.PlotSpec(**{**spec.__dict__, "direction": "discharge"})


def _go_dashboard(app: KabalApp) -> DashboardView:
    app.mode_switch.value = "Dashboard"
    return app.dashboard_view


# ------------------------------------------------------------------------------------------------------------ mode switch


def test_mode_switch_has_three_modes_and_shows_the_dashboard(app: KabalApp) -> None:
    assert list(app.mode_switch.options) == ["Experiment", "Compare", "Dashboard", "Figures"]
    view = _go_dashboard(app)
    assert app._canvas_container.objects == [app._edit_banner, view.panel()]
    app.mode_switch.value = "Experiment"
    assert app._canvas_container.objects == [app._edit_banner, app.experiment_view.panel()]
    app.mode_switch.value = "Compare"
    assert app._canvas_container.objects == [app._edit_banner, app.compare_view.panel()]


def test_dashboard_mode_collapses_the_library_and_gives_it_back(app: KabalApp) -> None:
    assert not app.sidebar.is_collapsed
    _go_dashboard(app)
    assert app.sidebar.is_collapsed and app.properties_sidebar.panel().visible is False
    app.mode_switch.value = "Compare"
    assert not app.sidebar.is_collapsed


def test_a_library_the_user_had_collapsed_stays_collapsed(app: KabalApp) -> None:
    app.sidebar.set_collapsed(True)
    _go_dashboard(app)
    app.mode_switch.value = "Experiment"
    assert app.sidebar.is_collapsed


def test_comparison_selection_survives_a_visit_to_the_dashboard(app: KabalApp) -> None:
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(IDS)
    app.mode_switch.value = "Dashboard"
    app.mode_switch.value = "Compare"
    assert sorted(app.sidebar.selected_comparison_experiment_ids) == sorted(IDS)


def test_session_remembers_the_dashboard_mode(app: KabalApp, tmp_path: Path) -> None:
    _go_dashboard(app)
    from kabal.storage.session import load_session_state

    saved = load_session_state()  # (opening another app writes its own state, so read it first)
    assert saved["mode"] == "dashboard"
    app2 = KabalApp(initial_db_path=app.active_project_path)
    try:
        app2._restore_session_state(saved)
        assert app2.mode_switch.value == "Dashboard"
    finally:
        if app2.db:
            app2.db.close()


# ----------------------------------------------------------------------------------------------------------- empty states


def test_empty_states(app: KabalApp) -> None:
    view = _go_dashboard(app)
    assert view.empty_pane.visible and "No dashboards yet" in view.empty_pane.object and view.empty_new_btn.visible
    assert "Add panels with ☆ in Experiment or Compare" in view.empty_pane.object
    assert not view.grid.visible and view.picker.options == {}
    assert view.rename_btn.disabled and view.delete_btn.disabled and view.duplicate_btn.disabled
    view.store.create_dashboard("Empty one")
    view.refresh()
    assert view.empty_pane.visible and "is empty" in view.empty_pane.object and not view.empty_new_btn.visible
    assert "Add panels with ☆ in Experiment or Compare." in view.empty_pane.object
    assert not view.rename_btn.disabled and list(view.picker.options) == ["Empty one"]
    assert "0 panels · 2 columns" in view.summary.object


def test_no_project_open_message(tmp_path: Path) -> None:
    view = DashboardView(catalog=None)
    view.refresh()
    assert view.empty_pane.visible and "No project open" in view.empty_pane.object and view.new_btn.disabled


# ----------------------------------------------------------------------------------------------------------- grid and cards


def _fill(view: DashboardView, sizes: list[tuple[int, int]], columns: int = 2, kinds: list[str] | None = None) -> str:
    d = view.store.create_dashboard("Grid", columns=columns)
    kinds = kinds or ["profile"] * len(sizes)
    for (w, h), kind in zip(sizes, kinds, strict=True):
        view.store.add_panel(d.dashboard_id, _spec(kind), w=w, h=h)
    view.active_id = d.dashboard_id
    return d.dashboard_id


def test_grid_shows_cards_in_order_with_sizes_and_rendered_figures(app: KabalApp) -> None:
    view = _go_dashboard(app)
    _fill(view, [(1, 1), (2, 1), (2, 2)], kinds=["profile", "dqdv", "capacity_ce"])
    view.refresh()
    cards = list(view.cards.values())
    assert [c.record.kind for c in cards] == ["profile", "dqdv", "capacity_ce"]
    assert view.grid.objects == [c.card for c in cards] and view.grid.visible and not view.empty_pane.visible
    assert [c.card.styles["grid-column"] for c in cards] == ["span 1", "span 2", "span 2"]
    assert [c.wrapper.styles["aspect-ratio"] for c in cards] == ["4 / 3", "8 / 3", "8 / 6"]
    assert [c.size_sel.value for c in cards] == ["1×1", "2×1", "2×2"]
    for c in cards:  # sync mode: everything rendered inline
        assert c.plot.visible and c.plot.object is not None and not c.skeleton.visible and not c.message.visible
    assert "repeat(2" in view.grid.stylesheets[0]
    assert "3 panels · 2 columns" in view.summary.object
    assert "Voltage profile · Cell A, Cell B" in cards[0].title_pane.object
    assert "all cycles · discharge · mAh" in cards[0].subtitle_pane.object


def test_first_screen_cells_constant_and_size_options() -> None:
    assert FIRST_SCREEN_CELLS == 4
    assert size_options(2) == ["1×1", "2×1", "2×2"] and size_options(3) == ["1×1", "2×1", "2×2", "3×1", "3×2"]
    assert set(SIZE_LABELS.values()) == {"1×1", "2×1", "2×2", "3×1", "3×2"}


def test_changing_a_size_updates_the_store_and_the_layout_without_rerendering(
    app: KabalApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    view = _go_dashboard(app)
    _fill(view, [(1, 1), (1, 1)])
    view.refresh()
    first = next(iter(view.cards.values()))
    figure_before = first.plot.object
    calls: list[Any] = []
    monkeypatch.setattr("kabal.ui.dashboard_view.panel_render.render_record", lambda *a, **k: calls.append(1))
    first.size_sel.value = "2×2"
    rec = view.store.get_panel(first.record.panel_id)
    assert (
        (rec.w, rec.h) == (2, 2)
        and first.card.styles["grid-column"] == "span 2"
        and first.wrapper.styles["aspect-ratio"] == "8 / 6"
    )
    assert calls == [] and first.plot.object is figure_before  # layout only: the figure is not rebuilt


def test_columns_toggle_narrows_wide_panels_and_reflows(app: KabalApp) -> None:
    view = _go_dashboard(app)
    _fill(view, [(3, 1), (1, 1)], columns=3)
    view.refresh()
    assert "repeat(3" in view.grid.stylesheets[0] and view.columns_btn.value == "3"
    view.columns_btn.value = "2"
    assert "repeat(2" in view.grid.stylesheets[0] and [c.record.w for c in view.cards.values()] == [2, 1]
    assert view.store.get_dashboard(view.active_id).columns == 2
    assert "3×1" not in next(iter(view.cards.values())).size_sel.options


def test_message_cards_for_missing_experiments_unreadable_and_unsupported(app: KabalApp) -> None:
    view = _go_dashboard(app)
    d = view.store.create_dashboard("Odd")
    view.active_id = d.dashboard_id
    view.store.add_panel(d.dashboard_id, _spec("profile", ["EXP-GONE"]))
    bad = view.store.add_panel(d.dashboard_id, _spec("profile"))
    view.store._con.execute("UPDATE dashboard_panels SET spec_json = '{broken' WHERE panel_id = ?", [bad.panel_id])
    view.store.add_panel(d.dashboard_id, ps.default_spec("drt_cascade", ["EXP-A"]))
    view.refresh()
    gone, broken, nyq = list(view.cards.values())
    assert gone.message.visible and "no longer exist" in gone.message.object
    assert broken.message.visible and "not valid JSON" in broken.message.object
    assert nyq.message.visible and "not available in dashboards yet" in nyq.message.object


def test_badges_and_notes_show_in_the_footer(app: KabalApp) -> None:
    from kabal.ui import panel_render

    view = _go_dashboard(app)
    d = view.store.create_dashboard("Badges")
    view.active_id = d.dashboard_id
    spec = _spec("profile", ["EXP-A", "EXP-GONE"])
    spec = ps.PlotSpec(**{**spec.__dict__, "provenance": panel_render.current_provenance(app.catalog, ["EXP-A"])})
    app.catalog.con.execute("UPDATE datasets SET file_hash = 'changed' WHERE dataset_id = 'cyc_EXP-A'")
    view.store.add_panel(d.dashboard_id, spec)
    view.refresh()
    footer = next(iter(view.cards.values())).footer.object
    assert (
        "kabal-dash-badge" in footer
        and "data updated" in footer
        and "EXP-GONE" in footer
        and "no longer exists" in footer
    )


def test_panels_beyond_the_first_screen_are_deferred_in_a_live_session(app: KabalApp) -> None:
    """With an asynchronous controller the first screen renders at once and the rest in the deferred follow-up."""
    import time

    from kabal.ui.busy import BusyController, set_busy_controller

    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    try:
        view = DashboardView(catalog=app.catalog)
        d = view.store.create_dashboard("Deferred")
        for _ in range(6):
            view.store.add_panel(d.dashboard_id, _spec("profile"), w=1, h=1)
        view.active_id = d.dashboard_id
        controller.run_busy(view.refresh, label="Rendering dashboard…", delay_ms=10)
        t0 = time.time()
        while controller.is_busy and time.time() - t0 < 20:
            time.sleep(0.02)
        t0 = time.time()
        cards = list(view.cards.values())
        while any(not c.plot.visible for c in cards) and time.time() - t0 < 30:
            time.sleep(0.05)
        assert len(cards) == 6 and all(c.plot.visible for c in cards)
    finally:
        set_busy_controller(BusyController(force_async=False))


# -------------------------------------------------------------------------------------------------------------- dialogs


def test_new_rename_delete_dialogs_and_errors(app: KabalApp) -> None:
    view = _go_dashboard(app)
    view.new_btn.clicks += 1
    assert view.dialog.visible and view.dialog_ok.name == "Create" and view.dialog_columns.visible
    view.dialog_ok.clicks += 1  # empty name
    assert view.dialog.visible and "Enter a name" in view.dialog_error.object
    view.dialog_input.value = "V2S3 cathodes"
    view.dialog_columns.value = "3"
    view.dialog_ok.clicks += 1
    assert not view.dialog.visible and list(view.picker.options) == ["V2S3 cathodes"]
    assert view.store.get_dashboard(view.active_id).columns == 3 and view.columns_btn.value == "3"

    view.new_btn.clicks += 1
    view.dialog_input.value = "v2s3 CATHODES"
    view.dialog_ok.clicks += 1
    assert view.dialog.visible and "already exists" in view.dialog_error.object  # unique ignoring case
    view.dialog_cancel.clicks += 1
    assert not view.dialog.visible and len(view.store.list_dashboards()) == 1

    view.rename_btn.clicks += 1
    assert view.dialog_input.value == "V2S3 cathodes" and not view.dialog_columns.visible
    view.dialog_input.value = "Renamed"
    view.dialog_ok.clicks += 1
    assert list(view.picker.options) == ["Renamed"]

    view.store.add_panel(view.active_id, _spec())
    view.delete_btn.clicks += 1
    assert (
        "Delete" in view.dialog_title.object
        and "1 panel(s) are removed" in view.dialog_title.object
        and not view.dialog_input.visible
    )
    view.dialog_ok.clicks += 1
    assert (
        view.store.list_dashboards() == [] and view.empty_pane.visible and "No dashboards yet" in view.empty_pane.object
    )


def test_duplicate_button_copies_the_dashboard_with_its_panels(app: KabalApp) -> None:
    view = _go_dashboard(app)
    _fill(view, [(1, 1), (2, 1)])
    view.refresh()
    view.duplicate_btn.clicks += 1
    assert [d.name for d in view.store.list_dashboards()] == ["Grid", "Grid (copy)"]
    assert view.picker.value == view.active_id == view.store.list_dashboards()[1].dashboard_id and len(view.cards) == 2


def test_picker_switches_dashboards_and_the_last_one_is_remembered(app: KabalApp) -> None:
    view = _go_dashboard(app)
    a = view.store.create_dashboard("A")
    b = view.store.create_dashboard("B")
    view.store.add_panel(b.dashboard_id, _spec())
    view.refresh()
    assert view.active_id == a.dashboard_id and len(view.cards) == 0
    view.picker.value = b.dashboard_id
    assert view.active_id == b.dashboard_id and len(view.cards) == 1
    app.mode_switch.value = "Experiment"
    app.mode_switch.value = "Dashboard"
    assert view.active_id == b.dashboard_id  # remembered in the project (app_meta)
    view.store.delete_dashboard(b.dashboard_id)
    view.refresh()
    assert view.active_id == a.dashboard_id


def test_many_panels_show_the_soft_limit_warning(app: KabalApp) -> None:
    view = _go_dashboard(app)
    d = view.store.create_dashboard("Big")
    for _ in range(13):
        view.store.add_panel(d.dashboard_id, _spec("retention"))
    view.active_id = d.dashboard_id
    view.refresh()
    assert "kabal-dash-warning" in view.summary.object and "13 panels" in view.summary.object
