"""Phase 10 step 10.5b: the dQ/dV settings in the views - one value per project, shown and edited everywhere."""

from __future__ import annotations

import html
import os
from pathlib import Path

import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache, spec_capture
from kabal.ui.app import KabalApp
from tests.evolution_fixtures import create_evolution_experiment


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "app.batdb"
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


def _values(app: KabalApp) -> dict[str, tuple[float, float, int]]:
    exp, cmp_, side = app.experiment_view, app.compare_view, app.properties_sidebar
    return {
        "settings": app.dqdv_settings.values,
        "experiment": (exp.delta_v_mv, exp.smoothing_window_mv, exp.savgol_order),
        "experiment card": (
            exp._card_dqdv_fields.delta.value,
            exp._card_dqdv_fields.window.value,
            exp._card_dqdv_fields.order.value,
        ),
        "experiment expanded": (
            exp._exp_dqdv_fields.delta.value,
            exp._exp_dqdv_fields.window.value,
            exp._exp_dqdv_fields.order.value,
        ),
        "compare": (cmp_.delta_v_mv, cmp_.smoothing_window_mv, cmp_.savgol_order),
        "compare inputs": (cmp_._adv_delta_v_input.value, cmp_._adv_window_input.value, cmp_._adv_order_input.value),
        "properties": (side._dqdv_delta_v_input.value, side._dqdv_window_input.value, side._dqdv_order_input.value),
    }


def test_every_view_starts_with_the_default_and_shows_the_same_numbers(app: KabalApp) -> None:
    for where, values in _values(app).items():
        assert values == (1.0, 10.0, 3), where


def test_editing_in_any_view_updates_the_others_and_the_project(app: KabalApp) -> None:
    exp, cmp_, side = app.experiment_view, app.compare_view, app.properties_sidebar
    exp._card_dqdv_fields.delta.value = 2.5  # the Experiment card
    assert all(v[0] == 2.5 for v in _values(app).values())
    assert app.catalog.get_dqdv_settings() == (2.5, 10.0, 3)
    cmp_._adv_window_input.value = 25.0  # Compare's advanced input
    assert all(v[1] == 25.0 for v in _values(app).values())
    assert app.catalog.get_dqdv_settings() == (2.5, 25.0, 3)
    exp._exp_dqdv_fields.order.value = 4  # the expanded view
    assert all(v[2] == 4 for v in _values(app).values())
    side._dqdv_delta_v_input.value = 3.0  # the Properties panel
    assert all(v[0] == 3.0 for v in _values(app).values())
    assert app.catalog.get_dqdv_settings() == (3.0, 25.0, 4)


def test_a_card_edit_redraws_the_experiment_dqdv_with_the_new_grid(app: KabalApp) -> None:
    view = app.experiment_view

    def points() -> int:
        return max(len(t.x) for t in view._dqdv_pane.object.data if t.x is not None)

    before = points()
    view._card_dqdv_fields.delta.value = 2.0
    assert points() < before


def test_the_setting_survives_closing_and_reopening_the_project(app: KabalApp, tmp_path: Path) -> None:
    app.experiment_view._card_dqdv_fields.delta.value = 4.0
    app.db.close()
    again = KabalApp(initial_db_path=tmp_path / "app.batdb")
    try:
        for where, values in _values(again).items():
            assert values[0] == 4.0, where
    finally:
        again.db.close()


def test_a_refused_value_is_reported_and_the_fields_go_back(app: KabalApp) -> None:
    cmp_ = app.compare_view
    assert app.dqdv_settings.set(delta_v_mV=50.0) is False
    assert app.messages and "between 0.5 and 10" in app.messages[-1][1]
    for where, values in _values(app).items():
        assert values == (1.0, 10.0, 3), where
    assert app.catalog.get_dqdv_settings() == (1.0, 10.0, 3)
    assert (
        cmp_._adv_delta_v_input.end == 10.0 and cmp_._adv_delta_v_input.start == 0.5
    )  # the inputs enforce the same range
    side = app.properties_sidebar
    assert (side._dqdv_delta_v_input.start, side._dqdv_delta_v_input.end) == (0.5, 10.0)


def test_the_capture_writes_the_views_values_and_apply_is_its_inverse(app: KabalApp) -> None:
    exp, cmp_ = app.experiment_view, app.compare_view
    app.dqdv_settings.set(2.0, 20.0, 2)
    spec = exp.to_plot_spec("dqdv")
    assert (spec.analysis["delta_v_mV"], spec.analysis["smoothing_window_mV"], spec.analysis["savgol_order"]) == (
        2.0,
        20.0,
        2,
    )
    app.sidebar.set_comparison(["EXP-A", "EXP-B"])
    cmp_.set_selected_experiments(["EXP-A", "EXP-B"])
    assert cmp_.to_plot_spec("dqdv").analysis["delta_v_mV"] == 2.0
    # loading another panel's values: shown everywhere, capture -> apply -> capture is the identity, the project keeps its own
    other = ps.PlotSpec(
        **{
            **spec.__dict__,
            "analysis": {**spec.analysis, "delta_v_mV": 5.0, "smoothing_window_mV": 30.0, "savgol_order": 4},
        }
    )
    app.dqdv_settings.begin_session()
    spec_capture.apply_experiment(exp, other)
    assert exp.to_plot_spec("dqdv").analysis == other.analysis
    assert all(v == (5.0, 30.0, 4) for v in _values(app).values())
    assert app.catalog.get_dqdv_settings() == (2.0, 20.0, 2)  # the project default is untouched
    app.dqdv_settings.end_session()
    assert all(v == (2.0, 20.0, 2) for v in _values(app).values())


def test_applying_a_spec_without_a_session_still_never_saves_it(app: KabalApp) -> None:
    spec = app.experiment_view.to_plot_spec("dqdv")
    other = ps.PlotSpec(**{**spec.__dict__, "analysis": {**spec.analysis, "delta_v_mV": 7.0}})
    spec_capture.apply_experiment(app.experiment_view, other)  # the apply starts a session itself
    assert app.dqdv_settings.in_session and app.catalog.get_dqdv_settings() == (1.0, 10.0, 3)


def _dqdv_panel(app: KabalApp, **analysis: float) -> str:
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("Board")
    spec = ps.default_spec("dqdv", [ps.ExperimentRef("EXP-A", "Cell A")])
    spec = ps.PlotSpec(
        **{**spec.__dict__, "analysis": {**spec.analysis, **analysis}, "display": {**spec.display, "color_by": "cycle"}}
    )
    return store.add_panel(d.dashboard_id, spec).panel_id


def test_an_edit_session_never_rewrites_the_project_default(app: KabalApp) -> None:
    panel_id = _dqdv_panel(app, delta_v_mV=2.0, smoothing_window_mV=15.0)
    app.mode_switch.value = "Dashboard"
    app.dashboard_view.cards[panel_id].edit_btn.clicks += 1
    assert app.mode_switch.value == "Experiment"  # every single-experiment panel opens in the Experiment view now
    assert app.dqdv_settings.in_session and app.experiment_view.delta_v_mv == 2.0 and app.compare_view.delta_v_mv == 2.0
    banner = html.unescape(app._edit_banner_text.object)
    assert "the project's are" in banner and "this panel only" in banner
    app.experiment_view._exp_dqdv_fields.delta.value = 3.0  # changed during the edit: the session only
    assert app.catalog.get_dqdv_settings() == (1.0, 10.0, 3)
    app._edit_update_btn.clicks += 1  # Update panel: the spec gets the session's values
    saved = DashboardStore(app.catalog).get_panel(panel_id).load_spec().spec
    assert saved is not None and saved.analysis["delta_v_mV"] == 3.0 and saved.analysis["smoothing_window_mV"] == 15.0
    assert not app.dqdv_settings.in_session and app.catalog.get_dqdv_settings() == (1.0, 10.0, 3)
    for where, values in _values(app).items():
        assert values == (1.0, 10.0, 3), where  # the project values are back everywhere


def test_cancelling_an_edit_restores_the_project_values(app: KabalApp) -> None:
    panel_id = _dqdv_panel(app, delta_v_mV=6.0)
    app.mode_switch.value = "Dashboard"
    app.dashboard_view.cards[panel_id].edit_btn.clicks += 1
    assert app.experiment_view.delta_v_mv == 6.0
    app._edit_cancel_btn.clicks += 1
    assert not app.dqdv_settings.in_session
    for where, values in _values(app).items():
        assert values == (1.0, 10.0, 3), where
    assert (
        DashboardStore(app.catalog).get_panel(panel_id).load_spec().spec.analysis["delta_v_mV"] == 6.0
    )  # the panel itself is unchanged


def test_a_panel_with_the_project_values_gets_no_note(app: KabalApp) -> None:
    panel_id = _dqdv_panel(app)
    app.mode_switch.value = "Dashboard"
    app.dashboard_view.cards[panel_id].edit_btn.clicks += 1
    assert "the project's are" not in html.unescape(app._edit_banner_text.object)
