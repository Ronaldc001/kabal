"""Phase 10 step 10.6: Nyquist, Bode and Lin-KK panels (spectra selection, KK options, the ☆ of the EIS card and workspace)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache, panel_render, spec_capture
from kabal.ui.add_to_dashboard import DashboardHooks
from kabal.ui.eis_render import select_spectra
from kabal.ui.experiment_view import ExperimentView
from tests.evolution_fixtures import create_evolution_experiment


@pytest.fixture()
def project(tmp_path: Path):
    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "eis_dash.batdb")
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.05)
    yield catalog
    db.close()
    figure_cache.clear()


def _view(catalog: CatalogManager) -> ExperimentView:
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-A")
    return view


def _curves(fig: Any) -> list[tuple[str, list[float], list[float], tuple[Any, ...]]]:
    """What a figure draws: name, x, y and the marker symbols of every data trace."""
    out = []
    for t in fig.data:
        if t.x is None or len(t.x) == 0:
            continue
        symbols = tuple(t.marker.symbol) if t.marker is not None and isinstance(t.marker.symbol, (list, tuple)) else (t.marker.symbol if t.marker is not None else None,)
        out.append((str(t.name), [float(v) for v in t.x], [float(v) for v in t.y], symbols))
    return out


# ------------------------------------------------------------------------------------------------------------ capture


def test_card_capture_follows_cycles_and_direction_and_the_kk_options(project) -> None:
    view = _view(project)
    view._kk_panel.opts = type(view._kk_panel.opts)(threshold_pct=2.5, exclude_flagged=True, c0_mode="auto", fit_type="complex", c=0.8)
    view.eis_normalize_area = True
    view.eis_max_z_re = 120.0
    view.eis_freq_marker_mode = "Every decade"
    view.cycle_mode, view.pick_cycle_spec, view.direction_mode = "Pick...", "1, 2", "Discharge"
    spec = view.to_plot_spec("nyquist")
    assert spec.kind == "nyquist" and spec.experiment_ids == ["EXP-A"] and spec.spectra is not None and spec.spectra.by == "cycles"
    assert (spec.cycles.mode, spec.cycles.pick, spec.direction) == ("pick", "1, 2", "discharge")
    assert spec.analysis["kk"] == {"threshold_pct": 2.5, "exclude_flagged": True, "c0_mode": "auto", "c": 0.8, "fit_type": "complex"}
    assert spec.display["normalize_area"] is True and spec.display["max_z_re"] == 120.0 and spec.display["frequency_markers"]["mode"] == "every_decade"
    assert ps.parse(ps.to_json(spec)).ok and spec.provenance["experiments"]["EXP-A"]["data_stamp"]


def test_workspace_capture_uses_the_filter_and_the_selection_not_the_cycles(project) -> None:
    view = _view(project)
    view.cycle_mode, view.direction_mode = "One", "Charge"  # must not leak into a workspace recipe
    view.eis_filter = type(view.eis_filter)(mode="After discharge")
    view.eis_spectrum_mode, view.eis_current_single_idx = "One", 2
    spec = view.to_plot_spec("bode", source="workspace")
    sp = spec.spectra
    assert sp is not None and sp.by == "filter" and sp.filter.mode == "after_discharge" and (sp.select.mode, sp.select.one) == ("one", 2)
    assert spec.cycles == ps.CycleSelection() and spec.direction == "both"
    view.eis_filter = type(view.eis_filter)(mode="Potential window", target_V=2.1, tol_V=0.05)
    view.eis_spectrum_mode, view.eis_pick_spec = "Pick...", "1-3"
    spec = view.to_plot_spec("kk", source="workspace")
    assert spec.spectra.filter.mode == "potential_window" and spec.spectra.filter.target_V == 2.1 and spec.spectra.select.pick == "1-3"


def test_the_drt_kinds_and_an_experiment_without_spectra_are_refused_with_a_reason(project, tmp_path: Path) -> None:
    view = _view(project)
    with pytest.raises(spec_capture.SpecCaptureError, match="cannot be added"):
        view.to_plot_spec("drt_overlay", source="workspace")
    project.create_experiment(experiment_id="EXP-NONE", name="No EIS")
    view.set_active_experiment("EXP-NONE", refresh=False)
    view.eis_spectra = []
    with pytest.raises(spec_capture.SpecCaptureError, match="no EIS spectra"):
        view.to_plot_spec("nyquist")


# ------------------------------------------------------------------------------------------------------------ selection


def _specs_and_labels(catalog: CatalogManager, eid: str = "EXP-A"):
    from kabal.ui.eis_labels import experiment_eis_labels

    exp = catalog.get_experiment(eid)
    specs = catalog.get_experiment_eis_spectra(eid)
    return specs, experiment_eis_labels(catalog, exp, specs)


def _spec(kind: str = "nyquist", ids: list[str] | None = None, **fields: Any) -> ps.PlotSpec:
    base = ps.default_spec(kind, [ps.ExperimentRef(i, i) for i in (ids or ["EXP-A"])])
    return ps.PlotSpec(**{**base.__dict__, **fields})


def test_the_filter_rule_filters_first_then_picks_by_position(project) -> None:
    specs, labels = _specs_and_labels(project)
    assert len(specs) == 7
    after_dis = select_spectra(_spec(spectra=ps.SpectraSpec(by="filter", filter=ps.SpectrumFilterSpec("after_discharge"))), specs, labels, None)
    assert after_dis and all(labels[s.spectrum_id].startswith("After discharge") for s in after_dis)
    one = select_spectra(
        _spec(spectra=ps.SpectraSpec(by="filter", filter=ps.SpectrumFilterSpec("after_discharge"), select=ps.SpectrumSelect("one", 2))), specs, labels, None
    )
    assert one == [after_dis[1]]
    pick = select_spectra(
        _spec(spectra=ps.SpectraSpec(by="filter", filter=ps.SpectrumFilterSpec("after_discharge"), select=ps.SpectrumSelect("pick", 1, "1, 3"))), specs, labels, None
    )
    assert pick == [after_dis[0], after_dis[2]]
    before = select_spectra(_spec(spectra=ps.SpectraSpec(by="filter", filter=ps.SpectrumFilterSpec("before_cycling"))), specs, labels, None)
    assert len(before) == 1 and labels[before[0].spectrum_id].startswith("Before cycling")


def test_the_cycles_rule_is_the_cards_rule(project) -> None:
    from kabal.core.analysis.eis_select import card_spectra

    specs, labels = _specs_and_labels(project)
    for cycles, direction in ((None, "both"), ([1, 2], "discharge"), ([3], "charge"), ([1], "both")):
        spec = _spec(direction=direction)
        assert select_spectra(spec, specs, labels, cycles) == card_spectra(specs, labels, cycles, direction.capitalize()), (cycles, direction)


# ------------------------------------------------------------------------------------------------------------ rendering


def test_the_nyquist_panel_draws_what_the_card_draws(project) -> None:
    view = _view(project)
    view.refresh()
    expected = view._eis_pane.object
    assert expected is not None
    result = panel_render.render_spec(view.to_plot_spec("nyquist"), project, is_dashboard=False)
    assert result.message is None and result.figure is not None, result.message
    assert _curves(result.figure) == _curves(expected)
    assert result.figure.layout.yaxis.scaleanchor == expected.layout.yaxis.scaleanchor


def test_kk_options_reach_the_figure_like_the_card(project) -> None:
    view = _view(project)
    view.refresh()
    loose = _curves(panel_render.render_spec(view.to_plot_spec("nyquist"), project, is_dashboard=False).figure)
    view._kk_panel.opts = type(view._kk_panel.opts)(threshold_pct=0.0001, exclude_flagged=True)
    view.refresh()
    strict_card = _curves(view._eis_pane.object)
    strict_panel = _curves(panel_render.render_spec(view.to_plot_spec("nyquist"), project, is_dashboard=False).figure)
    assert strict_panel == strict_card
    assert sum(len(c[1]) for c in strict_panel) < sum(len(c[1]) for c in loose)  # excluding the flagged points removes some


def test_bode_and_kk_panels_draw_one_curve_per_spectrum(project) -> None:
    specs, _labels = _specs_and_labels(project)
    sel = ps.SpectraSpec(by="filter", filter=ps.SpectrumFilterSpec("after_discharge"))
    for kind in ("bode", "kk"):
        result = panel_render.render_spec(_spec(kind, spectra=sel), project, is_dashboard=False)
        assert result.message is None and result.figure is not None, (kind, result.message)
        names = {t.name for t in result.figure.data if t.name}
        assert 3 <= len(names) <= len(specs)
    bode = panel_render.render_spec(_spec("bode", spectra=sel), project).figure
    assert "yaxis2" in bode.layout  # |Z| and phase


def test_several_experiments_get_one_colour_each_and_prefixed_labels(project) -> None:
    sel = ps.SpectraSpec(by="filter", filter=ps.SpectrumFilterSpec("after_discharge"), select=ps.SpectrumSelect("one", 1))
    result = panel_render.render_spec(_spec("nyquist", ids=["EXP-A", "EXP-B"], spectra=sel), project, is_dashboard=False)
    assert result.figure is not None
    names = [t.name for t in result.figure.data if t.name and t.mode == "lines+markers"]
    assert len(names) == 2 and names[0].startswith("Cell A") and names[1].startswith("Cell B")
    colors = {t.line.color for t in result.figure.data if t.name in names}
    assert len(colors) == 2


def test_messages_instead_of_exceptions(project) -> None:
    project.create_experiment(experiment_id="EXP-NONE", name="No EIS")
    assert "no EIS spectra" in (panel_render.render_spec(_spec(ids=["EXP-NONE"]), project).message or "")
    empty = ps.SpectraSpec(by="filter", filter=ps.SpectrumFilterSpec("potential_window", 9.9, 0.001))
    result = panel_render.render_spec(_spec(spectra=empty), project)
    assert result.figure is not None or "No spectra match" in (result.message or "")  # a window without a target keeps everything
    gone = panel_render.render_spec(_spec(ids=["EXP-GONE"]), project)
    assert "no longer exist" in (gone.message or "")


def test_the_stars_of_the_card_and_the_workspace(project) -> None:
    view = _view(project)
    view.dashboard_hooks = DashboardHooks(add=lambda _factory: None, names_with=lambda _spec: [])
    view.refresh()
    view._render_eis_plot()
    assert view._eis_star in view._star_buttons and not view._eis_star.widget.disabled
    assert view._eis_star.widget.description == "Add to dashboard"
    ws = view._eis_ws
    assert ws.star in view._star_buttons
    for tab, kind in (("Nyquist", "nyquist"), ("Bode", "bode"), ("KK", "kk")):
        ws.tab = tab
        ws.star.refresh()
        assert not ws.star.widget.disabled
        assert ws.star._factory(False).kind == kind
    ws.tab = "DRT"
    ws.star.refresh()
    assert ws.star.widget.disabled and "cannot be added" in ws.star.widget.description  # DRT: the next step


# ------------------------------------------------------------------------------------------------------------ the app


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import os

    from kabal.ui.app import KabalApp

    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "eis_app.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    db.set_meta("last_viewed_experiment_id", "EXP-A")
    db.close()
    app = KabalApp(initial_db_path=db_path)
    for level in ("info", "warning", "error", "success"):
        monkeypatch.setattr(app, f"notify_{level}", lambda m, _l=level: None)
    yield app
    if app.db:
        app.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def test_add_the_eis_card_to_a_dashboard_and_see_it_there(app) -> None:
    from kabal.storage.dashboards import DashboardStore

    view = app.experiment_view
    view._render_eis_plot()
    assert not view._eis_star.widget.disabled
    view._eis_star.widget.clicks += 1
    dialog = app._add_dialog
    assert "Nyquist · Cell A" in dialog.what.object
    dialog.new_name.value = "EIS board"
    dialog.add_btn.clicks += 1
    store = DashboardStore(app.catalog)
    (dash,) = store.list_dashboards()
    (panel,) = store.list_panels(dash.dashboard_id)
    assert panel.kind == "nyquist"
    assert view._eis_star.widget.name == "★"  # the card now knows its recipe is in a dashboard
    app.mode_switch.value = "Dashboard"
    card = app.dashboard_view.cards[panel.panel_id]
    assert card.plot.visible and card.plot.object is not None
    assert card.edit_btn.disabled
