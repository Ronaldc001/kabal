"""The overlay drawer (ui/drawer.py): open / close, Esc and backdrop requests, linked drawers, and where the app mounts it."""

from __future__ import annotations

import os
from pathlib import Path

import panel as pn

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.drawer import DRAWER_MAX_VW, DRAWER_WIDTH_PX, SHEET_CSS, Drawer, link


def test_open_close_and_the_close_request_from_the_browser() -> None:
    closed: list[str] = []
    d = Drawer("Title", pn.pane.HTML("body"), key="t", on_close=lambda: closed.append("x"))
    assert not d.is_open and not d.layer.visible
    d.open()
    assert d.is_open and d.keys.open
    d.keys.close_request += 1  # what Esc or a backdrop click sends
    assert not d.is_open and not d.keys.open and closed == ["x"]
    d.close()  # closing a closed drawer does nothing
    assert closed == ["x"]
    d.open()
    d.close_btn.clicks += 1  # ✕
    assert not d.is_open and closed == ["x", "x"]


def test_linked_drawers_are_mutually_exclusive() -> None:
    a, b = Drawer("A", pn.pane.HTML("a"), key="a"), Drawer("B", pn.pane.HTML("b"), key="b")
    link(a, b)
    a.open()
    b.open()
    assert b.is_open and not a.is_open


def test_the_sheet_is_420_px_at_most_90_vw_with_its_own_scroll() -> None:
    assert DRAWER_WIDTH_PX == 420 and DRAWER_MAX_VW == 90
    for rule in ("width: 420px", "max-width: 90vw", "overflow-y: auto", "box-shadow"):
        assert rule in SHEET_CSS, rule


def test_the_app_mounts_the_drawers_outside_the_main_row(tmp_path: Path) -> None:
    """Nothing that opens or closes sits beside the canvas: the main row keeps library, canvas and the (hidden) properties panel."""
    from kabal.ui.app import KabalApp

    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "d.batdb"
    db = ProjectDatabase.create_new(db_path)
    CatalogManager(db).create_experiment(experiment_id="EXP-0001", name="Cell", batch="B01", cell_id="C1")
    db.close()
    app = KabalApp(initial_db_path=db_path)
    try:
        assert app._side_sheet.layer not in app.main_layout.objects
        assert app.sidebar.action_bar.drawer.layer not in app.main_layout.objects
        mains = list(app.template.main)
        assert app._side_sheet.layer in mains and app.sidebar.action_bar.drawer.layer in mains
        app._open_edit_side_sheet()
        assert app._side_sheet.visible
        app.sidebar.action_bar._toggle("batch")  # opening the Library drawer closes the Edit Experiment Info drawer
        assert app.sidebar.action_bar.drawer.is_open and not app._side_sheet.visible
    finally:
        if app.db:
            app.db.close()
        os.environ.pop("KABAL_SESSION_FILE", None)


def test_a_non_modal_drawer_has_no_backdrop_and_a_subtitle() -> None:
    from kabal.ui.drawer import LAYER_CSS, NONMODAL_LAYER_CSS

    d = Drawer("T", pn.pane.HTML("b"), key="nm", modal=False)
    assert NONMODAL_LAYER_CSS in d.layer.stylesheets and LAYER_CSS not in d.layer.stylesheets
    assert "inset: 0" not in NONMODAL_LAYER_CSS and "width: 420px" in NONMODAL_LAYER_CSS and "rgba" not in NONMODAL_LAYER_CSS
    assert not d.subtitle.visible
    d.set_subtitle("Applies to 3 selected")
    assert d.subtitle.visible and "Applies to 3 selected" in d.subtitle.object
    d.open()
    d.keys.close_request += 1  # Esc still closes it
    assert not d.is_open
    assert Drawer("M", pn.pane.HTML("b"), key="m").modal  # Edit Experiment Info keeps the default: modal


def test_the_page_template_mounts_drawers_outside_main_in_an_inline_styled_slot() -> None:
    """Review round 6: as extra roots in <main> the drawers' wrappers took 2/3 of the width whenever the browser used a kabal.css cached
    from before round 5 (the rule that collapsed them was only in that file). They now go to a fixed zero-size slot outside <main>."""
    import kabal.ui
    from kabal.ui.drawer import DRAWER_TAG

    assert DRAWER_TAG in Drawer("T", pn.pane.HTML("b"), key="tag").layer.tags
    html = (Path(kabal.ui.__file__).parent / "kabal.html").read_text(encoding="utf-8")
    main_block = html.split('<main id="kabal-main"')[1].split("</main>")[0]
    assert f'"{DRAWER_TAG}" not in root.tags' in main_block
    slot = html.split('<div id="kabal-drawer-slot"')[1].split("</div>")[0]
    assert "position: fixed" in slot and "width: 0" in slot and "height: 0" in slot
    # Phase 8d review 2026-11-10: the slot stacks with the fullscreen expanded / Analyze views (10000) and after <main>, so the STYLE
    # tab and the drawers show over an expanded plot; dialogs (10001) and the busy overlay (10002) stay above
    assert "z-index: 10000" in slot
    assert html.index('<main id="kabal-main"') < html.index('<div id="kabal-drawer-slot"')
    assert f'"{DRAWER_TAG}" in root.tags' in slot
    css = (Path(kabal.ui.__file__).parent / "kabal.css").read_text(encoding="utf-8")
    assert "kabal-drawer" not in css  # the layout no longer depends on a rule in the external stylesheet


def test_the_stylesheet_url_carries_a_content_hash() -> None:
    """A changed kabal.css is a new URL, so a browser cannot keep an old copy under a newer page."""
    from kabal.ui.template import KabalTemplate, stylesheet_version

    url = KabalTemplate().resolve_resources()["css"]["base_kabal.css"]
    assert url.endswith(f"kabal.css?v={stylesheet_version()}"), url
    assert len(stylesheet_version()) == 12


def test_the_form_styles_stay_inside_the_editor(tmp_path: Path) -> None:
    """The Edit form styles are per-component stylesheets on the editor's own widgets: nothing in the main row carries them."""
    from kabal.ui.app import KabalApp
    from kabal.ui.metadata_editor import CONFIRM_CSS, FIELD_BOX_CSS, FORM_HEADING_CSS, FORM_HELP_CSS

    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    db_path = tmp_path / "d.batdb"
    db = ProjectDatabase.create_new(db_path)
    CatalogManager(db).create_experiment(experiment_id="EXP-0001", name="Cell", batch="B01", cell_id="C1")
    db.close()
    app = KabalApp(initial_db_path=db_path)
    try:
        app._open_edit_side_sheet()
        app._close_edit_side_sheet()
        form_css = {CONFIRM_CSS, FIELD_BOX_CSS, FORM_HEADING_CSS, FORM_HELP_CSS}
        leaked = [type(o).__name__ for o in app.main_layout.select() if form_css.intersection(getattr(o, "stylesheets", []) or [])]
        assert not leaked, leaked
    finally:
        if app.db:
            app.db.close()
        os.environ.pop("KABAL_SESSION_FILE", None)
