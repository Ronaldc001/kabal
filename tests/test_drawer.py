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
