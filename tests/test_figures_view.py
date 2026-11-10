"""Phase 8d step F1: the style-template editor (an overlay since the review of 2026-11-10) without a browser: list, editor, validation, preview, default, import / export, session."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from kabal.core import figure_template as ft
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.figure_templates import FigureTemplateStore
from kabal.ui import figure_cache
from kabal.ui.app import KabalApp
from kabal.ui.figures_view import FIT_WIDE_PX, FIT_WIDTH_PX, FiguresView


@pytest.fixture()
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "figs.batdb")
    catalog = CatalogManager(db)
    yield db, catalog
    db.close()


@pytest.fixture()
def view(project) -> FiguresView:
    _db, catalog = project
    v = FiguresView()
    v.set_catalog(catalog)
    v.refresh()
    return v


def _widget(view: FiguresView, group: str, name: str) -> Any:
    for spec, widget in view._fields:
        if (spec.group, spec.name) == (group, name):
            return widget
    raise AssertionError(f"no widget for {group}.{name}")


def _select(view: FiguresView, template_id: str) -> None:
    view.list_select.value = template_id


def _list_ids(view: FiguresView) -> list[str]:
    return list(view.list_select.options.values())


def _labels(view: FiguresView) -> list[str]:
    return list(view.list_select.options)


def _notice_text(view: FiguresView) -> str:
    return html.unescape(view.notice.object or "")


# ------------------------------------------------------------------------------------------------------------ opening


def test_without_a_project_the_view_shows_a_message_and_no_editor() -> None:
    v = FiguresView()
    v.refresh()
    assert v.no_project.visible and not v.body.visible


def test_a_new_project_lists_the_five_builtins_and_selects_kabal_screen(view: FiguresView) -> None:
    assert view.body.visible and not view.no_project.visible
    assert _list_ids(view) == [t.id for t in ft.BUILTIN_TEMPLATES]
    assert view.list_select.value == ft.DEFAULT_TEMPLATE_ID and view.current is not None and view.current.name == "Kabal (screen)"
    labels = _labels(view)
    assert labels[0] == "★ Kabal (screen)  · built in" and "Slide 16:9  · built in" in labels  # the project default is starred


def test_a_builtin_is_read_only_everywhere(view: FiguresView) -> None:
    assert view.name_input.disabled and view.font_select.disabled and view.fallback_input.disabled
    assert all(w.disabled for _s, w in view._fields)
    assert all(p.disabled for p in view._pickers) and view.seq_range.disabled
    assert view.delete_btn.disabled and not view.dup_btn.disabled
    assert "read-only" in view.state_pane.object
    _widget(view, "sizes", "tick").value = 30.0  # a stray event must not change anything
    assert view.current == ft.BUILTIN_TEMPLATES[0] and view.store.project_templates() == []


def test_the_editor_shows_the_values_of_the_selected_template(view: FiguresView) -> None:
    _select(view, "builtin:slide-16x9")
    assert _widget(view, "sizes", "axis_title").value == 18.0 and _widget(view, "lines", "width_pt").value == 3.0
    assert _widget(view, "figure", "aspect").value == "16:9" and _widget(view, "export", "dpi").value == 300
    assert view.size_select.value == "Full slide"
    assert "33.87 × 19.05 cm · 4000 × 2250 px at 300 dpi" in view.readout.object
    _select(view, "builtin:origin-like")
    assert [p.value.upper() for p in view._pickers] == list(ft.ORIGIN_CLASSIC)


# ------------------------------------------------------------------------------------------------------------ preview


def test_the_preview_draws_the_four_sample_plots_with_the_selected_template(view: FiguresView) -> None:
    assert len(view.cards) == 4
    panes = [p for _h, p in view.cards]
    assert all(p.object is not None for p in panes)
    assert [h.object.count("Voltage profile") + h.object.count("Nyquist") + h.object.count("XRD") + h.object.count("Rate") for h, _p in view.cards] == [1, 1, 1, 1]
    scale = FIT_WIDTH_PX / ft.cm_to_px(8.5)
    fig = panes[0].object
    assert fig.layout.xaxis.tickfont.size == pytest.approx(ft.pt_to_px(10.5) * scale, abs=0.01)
    assert panes[0].width == fig.layout.width and panes[0].height == fig.layout.height
    assert "shown at 84 % of real size" in view.caption.object


def test_real_size_shows_the_figure_at_its_physical_size(view: FiguresView) -> None:
    view.zoom.value = "real"
    fig = view.cards[0][1].object
    assert fig.layout.width == 321 and "100 % of real size" in view.caption.object
    assert fig.layout.xaxis.tickfont.size == pytest.approx(ft.pt_to_px(10.5), abs=0.01)


def test_selecting_another_template_redraws_with_its_look(view: FiguresView) -> None:
    before = view.cards[0][1].object
    _select(view, "builtin:origin-like")
    after = view.cards[3][1].object
    assert after.data[1].line.color == "#FF0000" and before is not after
    _select(view, "builtin:slide-16x9")
    wide = view.cards[0][1]
    assert wide.width == FIT_WIDE_PX and wide.height == round(FIT_WIDE_PX * 9 / 16)  # a slide is shown one per row, large enough to read
    assert "shown at 44 % of real size" in view.caption.object


# ------------------------------------------------------------------------------------------------------------ creating


def test_new_creates_a_copy_of_kabal_screen_and_selects_it(view: FiguresView) -> None:
    view._on_new()
    assert view.current is not None and view.current.name == "New template" and not view.current.is_builtin
    assert view.list_select.value == view.current.id and _list_ids(view)[-1] == view.current.id and len(_list_ids(view)) == 6
    assert _labels(view)[-1] == "New template"  # the project's own templates follow the five built-ins
    assert not view.name_input.disabled and not view.delete_btn.disabled
    assert "Created 'New template'" in _notice_text(view)
    view._on_new()
    assert view.current.name == "New template (2)"


def test_duplicate_makes_an_editable_copy_of_a_builtin(view: FiguresView) -> None:
    _select(view, "builtin:double-column")
    view._on_duplicate()
    assert view.current is not None and view.current.name == "Double column (17.5 cm) (copy)"
    assert view.current.figure.width_cm == 17.5 and view.current.based_on == "builtin:double-column"
    assert not _widget(view, "sizes", "tick").disabled


# ------------------------------------------------------------------------------------------------------------ editing


def test_editing_a_value_saves_it_and_redraws_the_preview(view: FiguresView, project) -> None:
    view._on_new()
    tpl_id = view.current.id
    _widget(view, "sizes", "axis_title").value = 20.0
    stored = FigureTemplateStore(project[1]).get(tpl_id)
    assert stored is not None and stored.sizes.axis_title == 20.0 and view.current.sizes.axis_title == 20.0
    scale = FIT_WIDTH_PX / ft.cm_to_px(8.5)
    assert view.cards[0][1].object.layout.xaxis.title.font.size == pytest.approx(ft.pt_to_px(20) * scale, abs=0.01)


def test_an_invalid_value_is_refused_with_a_message_and_the_editor_goes_back(view: FiguresView, project) -> None:
    view._on_new()
    tick = _widget(view, "sizes", "tick")
    tick.value = 500.0
    assert "Tick labels (pt)" in _notice_text(view) and "outside" in _notice_text(view) and "not changed" in _notice_text(view)
    assert tick.value == 10.5 and view.current.sizes.tick == 10.5
    stored = FigureTemplateStore(project[1]).get(view.current.id)
    assert stored.sizes.tick == 10.5
    tick.value = None  # a cleared box is ignored, not saved as 0
    assert view.current.sizes.tick == 10.5


def test_choice_bool_and_colour_widgets_edit_their_setting(view: FiguresView) -> None:
    view._on_new()
    _widget(view, "frame", "mode").value = "left_bottom"
    _widget(view, "ticks", "direction").value = "out"
    _widget(view, "ticks", "minor").value = False
    _widget(view, "grid", "show").value = True
    _widget(view, "grid", "colour").value = "#aabbcc"
    _widget(view, "legend", "position").value = "outside_right"
    cur = view.current
    assert (cur.frame.mode, cur.ticks.direction, cur.ticks.minor, cur.grid.show, cur.grid.colour, cur.legend.position) == (
        "left_bottom", "out", False, True, "#AABBCC", "outside_right",
    )  # fmt: skip
    fig = view.cards[1][1].object
    assert fig.layout.xaxis.mirror is False and fig.layout.xaxis.ticks == "outside" and fig.layout.xaxis.showgrid is True


def test_rename_saves_and_refuses_a_taken_name(view: FiguresView) -> None:
    view._on_new()
    view.name_input.value = "Thesis figures"
    assert view.current.name == "Thesis figures" and "Renamed to 'Thesis figures'" in _notice_text(view)
    assert "Thesis figures" in _labels(view)
    view.name_input.value = "slide 16:9"  # a built-in's name
    assert "already exists" in _notice_text(view) and view.name_input.value == "Thesis figures" and view.current.name == "Thesis figures"


def test_fonts_the_installed_list_a_typed_name_and_the_not_installed_note(view: FiguresView) -> None:
    view._on_new()
    assert view.font_select.value == "Arial" and view.font_note.object == ""
    view.font_custom.value = "Fancy Missing Font"
    assert view.current.font.family == "Fancy Missing Font"
    assert "not installed on this PC" in view.font_note.object and "Fancy Missing Font" in view.font_select.options
    assert view.cards[0][1].object.layout.font.family.startswith('"Fancy Missing Font", Helvetica')
    view.fallback_input.value = "Calibri, sans-serif"
    assert view.current.font.fallback == "Calibri, sans-serif"
    view.fallback_input.value = ""
    assert "Fallback fonts" in _notice_text(view) and view.fallback_input.value == "Calibri, sans-serif"


# ------------------------------------------------------------------------------------------------------------ palette


def test_palette_add_remove_paste_and_named(view: FiguresView) -> None:
    view._on_new()
    assert len(view._pickers) == 8
    view._on_add_color()
    assert len(view.current.palette.categorical) == 9 and len(view._pickers) == 9
    view._on_remove_color()
    view._on_remove_color()
    assert len(view.current.palette.categorical) == 7
    view.paste_input.value = "#112233, 445566 rgb(7, 8, 9)"
    view._on_paste()
    assert view.current.palette.categorical == ("#112233", "#445566", "#070809") and view.paste_input.value == ""
    view.paste_input.value = "#112233, banana"
    view._on_paste()
    assert "Not a colour: banana" in _notice_text(view) and view.current.palette.categorical[0] == "#112233"
    view.palette_choice.value = "Origin classic"
    assert view.current.palette.categorical == ft.ORIGIN_CLASSIC and view.palette_choice.value == "—"
    assert view.palette_strip.object.count("<span") == 8


def test_a_colour_picker_edits_one_series_colour(view: FiguresView) -> None:
    view._on_new()
    view._pickers[1].value = "#123456"
    assert view.current.palette.categorical[1] == "#123456"
    assert view.cards[3][1].object.data[1].line.color == "#123456"


def test_the_palette_cannot_shrink_below_one_colour_or_grow_past_sixteen(view: FiguresView) -> None:
    view._on_new()
    for _ in range(20):
        view._on_add_color()
    assert len(view.current.palette.categorical) == 16 and "more than 16" in _notice_text(view)
    for _ in range(20):
        view._on_remove_color()
    assert len(view.current.palette.categorical) == 1


def test_sequential_ramp_range_and_reverse(view: FiguresView) -> None:
    view._on_new()
    first = view.seq_strip.object
    view._on_seq_range(SimpleNamespace(new=(0.0, 0.5)))
    assert (view.current.palette.seq_lo, view.current.palette.seq_hi) == (0.0, 0.5) and view.seq_strip.object != first
    view._on_seq_range(SimpleNamespace(new=(0.7, 0.7)))
    assert "needs a start below its end" in _notice_text(view) and view.current.palette.seq_hi == 0.5
    _widget(view, "palette", "seq_reverse").value = True
    assert view.current.palette.seq_reverse is True
    _widget(view, "palette", "sequential").value = "plasma"
    assert view.current.palette.sequential == "plasma"


# ------------------------------------------------------------------------------------------------------------ size


def test_size_choice_sets_width_and_shape_and_the_readout_follows(view: FiguresView) -> None:
    view._on_new()
    view.size_select.value = "Half slide"
    assert view.current.figure.width_cm == ft.SIZE_CHOICES[3][1] and view.current.figure.aspect == "4:3"
    assert view.size_select.value == "Half slide"
    view.size_select.value = "Double column"
    assert view.current.figure.width_cm == 17.5 and "17.50 × 13.12 cm" in view.readout.object and "4134 ×" in view.readout.object
    _widget(view, "figure", "width_cm").value = 12.0
    assert view.size_select.value == "Custom" and view.current.size_label == "Custom"
    _widget(view, "export", "dpi").value = 300
    assert "at 300 dpi" in view.readout.object and "1417 ×" in view.readout.object


def test_a_png_over_20_megapixels_warns_and_suggests_300_dpi(view: FiguresView) -> None:
    view._on_new()
    view.size_select.value = "Full slide"
    _widget(view, "export", "dpi").value = 600
    assert "kabal-figures-size-warning" in view.readout.object and "Use 300 dpi" in view.readout.object
    _widget(view, "export", "dpi").value = 300
    assert "kabal-figures-size-warning" not in view.readout.object
    view.size_select.value = "Single column"
    _widget(view, "export", "dpi").value = 600
    assert "kabal-figures-size-warning" not in view.readout.object


def test_width_outside_the_allowed_range_is_refused(view: FiguresView) -> None:
    view._on_new()
    _widget(view, "figure", "width_cm").value = 0.5
    assert "Width (cm)" in _notice_text(view) and view.current.figure.width_cm == 8.5


# ------------------------------------------------------------------------------------------------------------ delete / default


def test_delete_needs_a_second_click_and_resets_the_selection(view: FiguresView) -> None:
    view._on_new()
    doomed = view.current.id
    view._on_delete()
    assert view.delete_btn.name == "Confirm delete" and view.store.get(doomed) is not None
    assert "Confirm delete" in _notice_text(view)
    view._on_delete()
    assert view.store.get(doomed) is None and view.current.id == ft.DEFAULT_TEMPLATE_ID and view.delete_btn.name == "Delete"
    assert len(_list_ids(view)) == 5


def test_selecting_another_template_cancels_a_pending_delete(view: FiguresView) -> None:
    view._on_new()
    keep = view.current.id
    view._on_delete()
    _select(view, "builtin:origin-like")
    assert view.delete_btn.name == "Delete"
    _select(view, keep)
    view._on_delete()
    assert view.store.get(keep) is not None  # first click again only arms it


def test_set_project_default_stars_it_and_survives_a_refresh(view: FiguresView) -> None:
    _select(view, "builtin:origin-like")
    view._on_default()
    assert view.store.default_id() == "builtin:origin-like" and "★ Origin-like  · built in" in _labels(view)
    assert "★ Project default" in view.state_pane.object and "is now the project default" in _notice_text(view)
    view.refresh()
    assert view.list_select.value == "builtin:origin-like"


def test_deleting_the_default_template_returns_to_kabal_screen(view: FiguresView) -> None:
    view._on_new()
    view._on_default()
    view._on_delete()
    view._on_delete()
    assert view.store.default_id() == ft.DEFAULT_TEMPLATE_ID and "default is Kabal (screen) again" in _notice_text(view)


# ------------------------------------------------------------------------------------------------------------ import / export


def test_export_selected_gives_a_readable_json_file(view: FiguresView) -> None:
    _select(view, "builtin:single-column")
    data = view._export_selected().read().decode("utf-8")
    pack = json.loads(data)
    assert pack[ft.PACK_KEY] == 1 and pack["templates"][0]["name"] == "Single column (8.5 cm)"
    assert view.export_btn.filename == "single-column-8-5-cm.kabal-template.json"


def test_export_all_needs_project_templates(view: FiguresView) -> None:
    assert view._export_all().read() == b"" and "no templates of its own" in _notice_text(view)
    view._on_new()
    assert b"New template" in view._export_all().read()


def test_import_adds_the_templates_and_reports_notes(view: FiguresView) -> None:
    d = ft.BUILTIN_TEMPLATES[1].to_dict()
    d.update(id="tpl-aaaa0001", name="From a colleague", origin="project")
    d["sizes"]["tick"] = 999
    view.import_input.value = json.dumps(d).encode("utf-8")
    assert view.current.name == "From a colleague" and view.current.sizes.tick == ft.Sizes().tick
    assert "Imported 1 template" in _notice_text(view) and "1 note" in _notice_text(view)


def test_import_of_garbage_is_reported_and_changes_nothing(view: FiguresView) -> None:
    view.import_input.value = b"not json at all"
    assert "not valid JSON" in _notice_text(view) and view.store.project_templates() == []
    view.import_input.value = b"\xff\xfe\x00"
    assert "not UTF-8" in _notice_text(view)


# ------------------------------------------------------------------------------------------------------------ in the app


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "fig_app.batdb"
    ProjectDatabase.create_new(db_path).close()
    app = KabalApp(initial_db_path=db_path)
    yield app
    if app.db:
        app.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def test_there_is_no_figures_mode_the_editor_is_an_overlay_over_the_view(app: KabalApp) -> None:
    """Review 2026-11-10: the template editor opens from the Style panel as a large overlay; the view under it does not change."""
    assert list(app.mode_switch.options) == ["Experiment", "Compare", "Dashboard"]
    overlay = app.templates_overlay
    assert not overlay.is_open and overlay.modal and overlay.key == "templates"
    canvas_before = list(app._canvas_container.objects)
    app.style_panel.open()
    app.style_panel.edit_btn.clicks += 1
    assert overlay.is_open and not app.style_panel.drawer.is_open  # one drawer at a time
    assert app.figures_view.body.visible and app.figures_view.current is not None
    assert app.figures_view.current.name == "Kabal (screen)"
    assert app.mode_switch.value == "Experiment" and app._canvas_container.objects == canvas_before
    assert not app.sidebar.is_collapsed  # the library is not touched
    overlay.close()  # ✕ / Esc
    assert not overlay.is_open and app.style_panel.drawer.is_open  # back where the user was: the Style panel
    assert app.mode_switch.value == "Experiment" and app._canvas_container.objects == canvas_before


def test_the_editor_opens_on_the_template_previewed_in_the_style_panel(app: KabalApp) -> None:
    app.style.preview_template("builtin:origin-like")
    app.style_panel.edit_btn.clicks += 1
    assert app.figures_view.current is not None and app.figures_view.current.id == "builtin:origin-like"
    app.templates_overlay.close()
    app.style.reset_working_changes()


def test_switching_the_view_closes_the_editor(app: KabalApp) -> None:
    app.open_template_editor()
    assert app.templates_overlay.is_open
    app.mode_switch.value = "Dashboard"
    assert not app.templates_overlay.is_open


def test_the_project_default_and_templates_belong_to_the_project(app: KabalApp, tmp_path: Path) -> None:
    app.open_template_editor()
    v = app.figures_view
    v._on_new()
    v.name_input.value = "Lab style"
    v._on_default()
    path = app.active_project_path
    assert path is not None
    app.db.close()
    app.db = None
    db2 = ProjectDatabase.open(path)
    try:
        store = FigureTemplateStore(CatalogManager(db2))
        assert [t.name for t in store.project_templates()] == ["Lab style"] and store.default_template().name == "Lab style"
    finally:
        db2.close()
    app.db = ProjectDatabase.open(path)  # so the fixture can close it


def test_an_old_session_saved_in_the_figures_mode_opens_experiment(app: KabalApp, tmp_path: Path) -> None:
    app.mode_switch.value = "Compare"
    app._restore_session_state({"mode": "figures", "last_project_path": str(app.active_project_path)})
    assert app.mode_switch.value == "Experiment"
