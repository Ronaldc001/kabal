"""Phase 8d F2 without a browser: curve colours through spec capture and the dashboard, the Style panel and its controller wiring."""

from __future__ import annotations

import os
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import panel as pn
import pytest

from kabal.core import figure_template as ft
from kabal.core import plot_look as pl
from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.storage.figure_templates import FigureTemplateStore
from kabal.ui import app_style, figure_cache
from kabal.ui.app import KabalApp
from kabal.ui.app_style import AppStyle
from kabal.ui.style_panel import (
    DEFAULT_GRADIENT_START,
    GRADIENT_AS_BUILT,
    GRADIENT_CUSTOM,
    STYLE_DRAWER_WIDTH_PX,
    TEMPLATE_OWN_PALETTE,
)


def _cycling(cat: CatalogManager, exp_id: str, ds: str) -> None:
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES (?, ?, 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')", [ds, ds],
    )  # fmt: skip
    cat.link_dataset_to_experiment(exp_id, ds, sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    rows = []
    for cycle in (1, 2):  # one charge and one discharge per cycle
        for half, (step, sign) in enumerate((("cc_charge", 1.0), ("cc_discharge", -1.0)), start=1):
            rows.append(pd.DataFrame({
                "time_s": t + (cycle - 1) * 2 * 7260 + (half - 1) * 7260, "voltage_V": 3.0 + sign * t / 14400.0 + (0.0 if sign > 0 else 0.5),
                "current_A": sign * 1e-3, "capacity_Ah": 1e-3 * t / 3600.0, "step_index": 2 * (cycle - 1) + half, "step_type": step,
                "half_cycle": 2 * (cycle - 1) + half, "cycle": cycle, "temperature_C": 25.0,
            }))  # fmt: skip
    cat.store_timeseries(ds, pd.concat(rows, ignore_index=True))


@pytest.fixture(autouse=True)
def _clean_style() -> Generator[None, None, None]:
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_curve_colors()
    yield
    app_style.set_active_style(AppStyle(), refresh=False)
    app_style.clear_view_curve_colors()


@pytest.fixture()
def app(tmp_path: Path) -> Generator[KabalApp, None, None]:
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "style.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-0002", name="Cell B", batch="B22", cell_id="XCL08")
    _cycling(cat, "EXP-0001", "D1")
    _cycling(cat, "EXP-0002", "D2")
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _open_experiment(app: KabalApp, eid: str = "EXP-0001") -> None:
    app.mode_switch.value = "Experiment"
    app.experiment_view.set_active_experiment(eid)
    app.experiment_view.refresh()


def _profile_panel(app: KabalApp, colors: dict[str, str] | None = None) -> tuple[str, str]:
    _open_experiment(app)
    spec = app.experiment_view.to_plot_spec("profile")
    store = DashboardStore(app.catalog)
    d = store.create_dashboard("Board")
    panel = store.add_panel(d.dashboard_id, replace(spec, curve_colors=colors or {}), w=1, h=1)
    return d.dashboard_id, panel.panel_id


# ---------------------------------------------------------------------------------------------------------- capture and edit


def test_a_captured_spec_carries_the_views_curve_colours_and_the_recipe_key_ignores_them(app: KabalApp) -> None:
    _open_experiment(app)
    plain = app.experiment_view.to_plot_spec("profile")
    assert plain.curve_colors == {}
    app_style.set_view_curve_colors("experiment", "profile", {"Cycle 1": "#ff0000"})
    spec = app.experiment_view.to_plot_spec("profile")
    assert spec.curve_colors == {"Cycle 1": "#FF0000"}
    assert app.experiment_view.to_plot_spec("dqdv").curve_colors == {}  # colours belong to one plot kind
    assert ps.recipe_key(spec) == ps.recipe_key(plain)  # the ★ lookup does not change
    assert ps.parse(ps.to_json(spec)).spec.curve_colors == {"Cycle 1": "#FF0000"}  # stored with the panel


def test_compare_capture_uses_the_colours_of_the_one_plot_type(app: KabalApp) -> None:
    app.sidebar.set_comparison(["EXP-0001", "EXP-0002"])
    app.mode_switch.value = "Compare"
    cv = app.compare_view
    assert cv._one_plot_pane.effective_kind == "profile"
    app_style.set_view_curve_colors("compare", "profile", {"EXP-0002": "#00AA00"})
    assert cv.to_plot_spec("profile").curve_colors == {"EXP-0002": "#00AA00"}
    cv.active_one_plot_type = "Retention"
    assert cv._one_plot_pane.effective_kind == "retention" and cv._one_plot_pane.overrides() == {}


def test_editing_a_panel_shows_its_colours_and_gives_the_views_own_back(app: KabalApp) -> None:
    _dash, pid = _profile_panel(app, {"Cycle 2": "#112233"})
    app_style.set_view_curve_colors("experiment", "profile", {"Cycle 1": "#AABBCC"})  # the view's own, before the edit
    app._begin_edit_panel(pid)
    assert app._edit_session is not None and app.mode_switch.value == "Experiment"
    assert app_style.view_curve_colors("experiment", "profile") == {"Cycle 2": "#112233"}
    app_style.set_view_curve_colors("experiment", "profile", {"Cycle 2": "#445566"})  # changed while editing
    app._update_edited_panel()
    assert DashboardStore(app.catalog).get_panel(pid).load_spec().spec.curve_colors == {"Cycle 2": "#445566"}
    assert app_style.view_curve_colors("experiment", "profile") == {"Cycle 1": "#AABBCC"}


def test_a_new_project_forgets_the_session_colours(app: KabalApp) -> None:
    app_style.set_view_curve_colors("experiment", "profile", {"Cycle 1": "#AABBCC"})
    app.style.set_catalog(app.catalog)
    assert app_style.view_curve_colors("experiment", "profile") == {}


# ---------------------------------------------------------------------------------------------------------- the dashboard


def test_a_dashboard_panel_draws_with_its_stored_colours_and_the_style_panel_changes_them(app: KabalApp) -> None:
    _dash, pid = _profile_panel(app, {"Cycle 1": "#123456"})
    app.mode_switch.value = "Dashboard"
    card = app.dashboard_view.cards[pid]
    assert card.plot.overrides() == {"Cycle 1": "#123456"}
    shown = card.plot._to_figure(card.plot.object)
    assert {t.line.color for t in shown.data if app_style.trace_key(t) == "Cycle 1"} == {"#123456"}
    sp = app.style_panel
    assert sp.group == "dashboard"
    sp.open()
    sp._toggle_curves()
    assert [p.key for p in sp._plots] == [pid]
    assert sp.gradient_box.visible and not sp.curve_rows.visible and not sp.table.rows  # coloured by cycle: the gradient first
    assert sp.curves_reset.visible  # the table is folded: its reset stays
    sp._toggle_customise()
    assert sp.curve_rows.visible and not sp.curves_reset.visible
    row = next(r for g in sp.table.model.groups for r in g.rows if r.key == "Cycle 1")
    assert row.edited and row.colour == "#123456"  # a stored colour is shown
    sp._curve_changed("Cycle 2", "#abcdef")
    stored = DashboardStore(app.catalog).get_panel(pid).load_spec().spec.curve_colors
    assert stored == {"Cycle 1": "#123456", "Cycle 2": "#ABCDEF"}
    assert card.plot.overrides() == stored
    sp.table.reset.clicks += 1  # Reset this plot
    assert DashboardStore(app.catalog).get_panel(pid).load_spec().spec.curve_colors == {}


# ---------------------------------------------------------------------------------------------------------- the Style panel


def test_the_style_panel_lists_the_experiment_plots_and_recolours_a_curve(app: KabalApp) -> None:
    _open_experiment(app)
    sp = app.style_panel
    sp.open()
    sp._toggle_curves()
    kinds = [p.key for p in sp._plots]
    assert "profile" in kinds and "capacity_ce" in kinds
    sp.plot_select.value = "profile"
    sp._toggle_customise()
    keys = list(sp.table.rows)
    assert keys[:2] == ["Cycle 1", "Cycle 2"]
    sp._curve_changed("Cycle 2", "#FF00FF")
    assert app_style.view_curve_colors("experiment", "profile") == {"Cycle 2": "#FF00FF"}
    pane = app.experiment_view._profiles_pane
    shown = pane._to_figure(pane.object)
    assert {t.line.color for t in shown.data if app_style.trace_key(t) == "Cycle 2"} == {"#FF00FF"}


def test_font_palette_template_and_consistent_colours_drive_the_controller(app: KabalApp) -> None:
    sp, c = app.style_panel, app.style
    assert sp.template_select.value == ft.DEFAULT_TEMPLATE_ID and sp.palette_select.value == TEMPLATE_OWN_PALETTE
    assert sp.save_btn.disabled and sp.discard_btn.disabled  # nothing changed yet
    sp.font_plus.clicks += 1
    assert c.font_delta_pt == 0.5 and "+0.5 pt" in sp.font_value.object
    assert app_style.active_style().font_delta_pt == 0.5
    sp.palette_select.value = "Origin classic"
    assert app_style.active_style().template.palette.categorical == ft.NAMED_PALETTES["Origin classic"]
    assert not sp.save_btn.disabled and not sp.discard_btn.disabled
    sp.discard_btn.clicks += 1
    assert c.font_delta_pt == 0.0 and c.palette_name is None and sp.palette_select.value == TEMPLATE_OWN_PALETTE
    single = next(t.id for t in ft.BUILTIN_TEMPLATES if t.name.startswith("Single column"))
    sp.template_select.value = single  # a preview: the plots use it, the project default stays
    assert app_style.active_style().template.id == single and FigureTemplateStore(app.catalog).default_id() == ft.DEFAULT_TEMPLATE_ID
    assert sp.default_btn.visible and "Previewing" in sp.status.object
    sp.default_btn.clicks += 1
    assert FigureTemplateStore(app.catalog).default_id() == single and app_style.active_style().template.id == single
    assert not sp.default_btn.visible and sp.template_select.value == single
    sp.consistent.value = True
    assert c.consistent_colors and app.catalog.get_meta("figure_consistent_colors") == "1"
    assert set(app_style.active_style().experiment_colors) == {"EXP-0001", "EXP-0002"}


def test_save_as_new_template_stores_the_working_look_as_the_default(app: KabalApp) -> None:
    sp = app.style_panel
    sp.font_plus.clicks += 1
    sp.font_plus.clicks += 1
    sp.save_btn.clicks += 1
    assert "Type a name" in sp.status.object  # no name: nothing saved
    sp.save_name.value = "My talk"
    sp.save_btn.clicks += 1
    store = FigureTemplateStore(app.catalog)
    tpl = store.get(store.default_id())
    assert tpl.name == "My talk" and tpl.sizes.tick == ft.SCREEN_BASELINE.sizes.tick + 1.0
    assert app.style.font_delta_pt == 0.0  # the step is now part of the template
    assert "My talk" in sp.status.object and any("My talk" in label for label in sp.template_select.options)


def test_edit_templates_opens_the_editor_overlay_on_the_default(app: KabalApp) -> None:
    sp = app.style_panel
    assert sp.edit_btn.name == "Edit templates…"
    sp.edit_btn.clicks += 1
    assert app.templates_overlay.is_open and app.mode_switch.value == "Experiment"
    assert app.figures_view.current is not None and app.figures_view.current.id == ft.DEFAULT_TEMPLATE_ID
    assert sp.group == "experiment" and sp.tab.visible  # the view (and its STYLE tab) stays under the overlay
    app.templates_overlay.close()


def test_the_tab_toggles_a_narrow_non_modal_drawer(app: KabalApp) -> None:
    sp = app.style_panel
    assert sp.tab.visible and not sp.drawer.is_open and not sp.drawer.modal
    sp.tab_btn.clicks += 1
    assert sp.drawer.is_open
    sp.tab_btn.clicks += 1
    assert not sp.drawer.is_open
    assert any(f"width: {STYLE_DRAWER_WIDTH_PX}px" in css for css in sp.drawer.sheet.stylesheets)


# ---------------------------------------------------------------------------------------------------------- cycle gradient (review round)


def test_a_cycle_coloured_plot_offers_a_gradient_that_travels_with_the_star(app: KabalApp) -> None:
    _open_experiment(app)
    sp = app.style_panel
    sp.open()
    sp._toggle_curves()
    sp.plot_select.value = "profile"
    assert sp.gradient_box.visible and sp.gradient_select.value == GRADIENT_AS_BUILT
    sp.gradient_select.value = "Plasma"
    assert app_style.view_look("experiment", "profile").gradient == {"map": "plasma"}
    sp.gradient_select.value = GRADIENT_CUSTOM
    assert sp.gradient_ends.visible
    sp.gradient_end.value = "#00ff00"
    assert app_style.view_look("experiment", "profile").gradient == {"start": DEFAULT_GRADIENT_START, "end": "#00FF00"}
    pane = app.experiment_view._profiles_pane
    shown = pane._to_figure(pane.object)
    assert {t.line.color for t in shown.data if app_style.trace_key(t) == "Cycle 2"} == {"#00FF00"}  # the last of two cycles
    spec = app.experiment_view.to_plot_spec("profile")
    assert spec.curve_gradient == {"start": DEFAULT_GRADIENT_START, "end": "#00FF00"}
    sp.plot_select.value = "capacity_ce"
    assert not sp.gradient_box.visible  # not coloured by cycle: one colour per curve
    sp.plot_select.value = "profile"
    sp.curves_reset.clicks += 1
    assert app_style.view_look("experiment", "profile").is_empty()


def test_a_dashboard_panels_gradient_is_stored_in_its_spec(app: KabalApp) -> None:
    _dash, pid = _profile_panel(app)
    app.mode_switch.value = "Dashboard"
    sp = app.style_panel
    sp.open()
    sp._toggle_curves()
    sp.gradient_select.value = "Cividis"
    stored = DashboardStore(app.catalog).get_panel(pid).load_spec().spec
    assert stored.curve_gradient == {"map": "cividis"}
    assert app.dashboard_view.cards[pid].plot.curve_gradient == {"map": "cividis"}


# ---------------------------------------------------------------------------------------------------------- Compare colour modes (review round)


def test_compare_colour_by_current_renders_is_captured_and_comes_back(app: KabalApp) -> None:
    app.sidebar.set_comparison(["EXP-0001", "EXP-0002"])
    app.mode_switch.value = "Compare"
    cv = app.compare_view
    assert cv._color_by_box.visible and cv._color_by_btn.value == "Experiment"
    cv._color_by_btn.value = "Exp. × current"
    assert cv.compare_color_by == "experiment_current"
    fig = cv._one_plot_pane.object
    titles = [t.legendgrouptitle.text for t in fig.data if t.showlegend and t.legendgrouptitle.text]
    assert len(titles) == 2  # the legend is grouped by experiment
    spec = cv.to_plot_spec("profile")
    assert spec.display["color_by"] == "experiment_current"
    cv._color_by_btn.value = "Experiment"
    cv.apply_plot_spec(spec)
    assert cv.compare_color_by == "experiment_current" and cv._color_by_btn.value == "Exp. × current"
    # review 2026-11-10: each plot keeps its own colour mode, chosen in its own Plot Options
    assert cv._color_by_box in cv._cycling.options_section.body.objects
    assert cv._color_by_box not in cv._plot_card.body.objects
    cv.active_one_plot_type = "Retention"
    cv._update_advanced_settings_visibility()
    assert cv.compare_color_by == "experiment" and cv._color_by_btn.value == "Experiment"
    assert cv.to_plot_spec("retention").display["color_by"] == "experiment"
    cv.active_one_plot_type = "Profile"
    cv._update_advanced_settings_visibility()
    assert cv.compare_color_by == "experiment_current" and cv._color_by_btn.value == "Exp. × current"


def test_compare_curve_list_is_grouped_by_experiment_then_current_with_display_names(app: KabalApp) -> None:
    """Review 2026-11-10: "B21 · T01 → 2 µA ■ 5 µA ■": every (experiment, current) colour can be set by hand; ids only in tooltips."""
    app.sidebar.set_comparison(["EXP-0001", "EXP-0002"])
    app.mode_switch.value = "Compare"
    cv = app.compare_view
    cv._color_by_btn.value = "Exp. × current"
    sp = app.style_panel
    sp.open()
    sp.curves_btn.clicks += 1
    sp.plot_select.value = "profile"
    pickers = [w for w in sp.curve_rows.select(pn.widgets.ColorPicker)]
    names = [p.name for p in pickers]
    assert pickers and not any("EXP-" in n for n in names), names
    heads = [h.object for h in sp.curve_rows.select(pn.pane.HTML) if "kabal-series-group" in str(h.object)]
    entries = app_style.curve_entries(cv._one_plot_pane.object)
    groups = {e.group_label for e in entries if e.group}
    assert len(heads) == len(groups) >= 2 and all("EXP-" not in h.split(">", 1)[1] for h in heads)
    assert all(e.group and "@" in e.key for e in entries)
    # one (experiment, current) colour set by hand: only that curve changes
    target = next(p for p in pickers if getattr(p, "curve_key", "").count("@"))
    target.value = "#123456"
    look = app_style.view_look("compare", "profile")
    assert look.colors == {target.curve_key: "#123456"}
    styled = app_style.styled_copy(cv._one_plot_pane.object, app_style.active_style(), None, look)
    # review 2026-11-14: the colour is the series' base; its cycles are a light -> dark gradient of it
    mine = [t for t in styled.data if app_style.trace_key(t) == target.curve_key and isinstance(t.meta, dict) and "kabal_cycle" in t.meta]
    assert mine
    n = mine[0].meta["kabal_cycle"][1]
    allowed = set(pl.shades("#123456", n)) if n > 1 else {"#123456"}
    assert {t.line.color.upper() for t in mine} <= {c.upper() for c in allowed}
    others = {t.line.color.upper() for t in styled.data if app_style.trace_key(t) not in ("", target.curve_key) and t.line is not None and t.line.color}
    assert not (others & {c.upper() for c in allowed})  # no other series took it
    app_style.clear_view_looks()


def test_line_styles_for_the_whole_plot_and_one_curve(app: KabalApp) -> None:
    _open_experiment(app)
    sp = app.style_panel
    sp.open()
    sp.curves_btn.clicks += 1
    sp.plot_select.value = "profile"
    assert sp.lines_box.visible and sp.line_target.value == "*"
    sp.line_mode.value = "Line + markers"
    sp.line_symbol.value = "Square"
    sp.line_marker.value = 8.0
    look = app_style.view_look("experiment", "profile")
    assert look.styles == {"*": {"mode": "lines+markers", "symbol": "square", "marker_pt": 8.0}}
    fig = app_style.styled_copy(app.experiment_view._profiles_pane.object, app_style.active_style(), None, look)
    curves = [t for t in fig.data if app_style.trace_key(t)]
    assert curves and all(t.mode == "lines+markers" and t.marker.symbol == "square" for t in curves)
    assert "Square" in sp.line_summary.object.replace("square", "Square")
    # one curve: its own dash wins over the whole plot's
    key = next(v for k, v in sp.line_target.options.items() if v != "*")
    sp.line_target.value = key
    sp.line_dash.value = "Dot"
    look = app_style.view_look("experiment", "profile")
    assert look.styles[key] == {"dash": "dot"} and look.styles["*"]["mode"] == "lines+markers"
    fig = app_style.styled_copy(app.experiment_view._profiles_pane.object, app_style.active_style(), None, look)
    own = [t for t in fig.data if app_style.trace_key(t) == key]
    assert own and all(t.line.dash == "dot" for t in own)  # charge and discharge halves of that cycle
    others = [t for t in fig.data if app_style.trace_key(t) not in ("", key)]
    assert {t.line.dash for t in others if app_style.trace_direction(t) == "discharge"} == {"dash"}  # as built
    sp.lines_reset.clicks += 1
    assert app_style.view_look("experiment", "profile").styles == {}
    app_style.clear_view_looks()


def test_a_dropped_style_panel_releases_its_figure_listener() -> None:
    """The global listener list must not keep a Style panel (and so its whole app) alive."""
    import gc

    from kabal.ui.style_controller import StyleController
    from kabal.ui.style_panel import StylePanel

    gc.collect()
    before = len(app_style._live_listeners())
    panel = StylePanel(StyleController())
    assert len(app_style._live_listeners()) == before + 1
    del panel
    gc.collect()
    assert len(app_style._live_listeners()) == before
