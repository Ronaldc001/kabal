"""Potential scale in the app: the project default lives in the Project ▾ menu (stored in the project); each plot with a potential axis has
a chip that overrides it for that plot only; saved specs state the scale."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from kabal.core import plotspec as ps
from kabal.core.reference_electrode import SCALE_LI, SCALE_REFERENCE
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import figure_cache
from kabal.ui import potential_scale as pscale
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _cycling


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    pscale.set_default(SCALE_REFERENCE)
    db_path = tmp_path / "chip.batdb"
    db = ProjectDatabase.create_new(db_path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6", reference_electrode="Li-In")
    cat.create_experiment(experiment_id="EXP-0002", name="Cell B", batch="B22", cell_id="XCL08", reference_electrode="Li+/Li")
    _cycling(cat, "EXP-0001", "D1")
    _cycling(cat, "EXP-0002", "D2")
    db.close()
    a = KabalApp(initial_db_path=db_path)
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    pscale.set_default(SCALE_REFERENCE)
    figure_cache.clear()


def _to_compare(app: KabalApp, exps: list[str]) -> Any:
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(exps)
    cv = app.compare_view
    cv.set_selected_experiments(exps)
    cv.refresh()
    return cv


def test_the_header_has_no_scale_toggle_and_the_project_menu_holds_the_default(app: KabalApp) -> None:
    assert not hasattr(app, "potential_scale_toggle")
    items = app._project_menu.items
    assert "Potential scale: vs reference" in " ".join(i for i in items if i) and "✓ Potential scale: vs reference" in items
    app._set_project_scale(SCALE_LI)
    assert pscale.get_default() == SCALE_LI and "✓ Potential scale: vs Li+/Li" in app._project_menu.items
    assert app.catalog.get_meta(pscale.META_KEY) == SCALE_LI  # stored in the project
    pscale.set_default(SCALE_REFERENCE)  # a new process: the project brings its default back
    app._init_project_state(app.active_project_path)
    assert pscale.get_default() == SCALE_LI


def test_the_compare_chip_names_the_scale_and_overrides_it_for_this_plot_only(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    chip = cv._scale_chip
    assert chip.visible and chip.name == "V vs Li-In ⇄" and cv.plot_scale is None
    chip.clicks += 1  # flip: this plot against Li+/Li
    assert cv.plot_scales == {"Profile": SCALE_LI} and pscale.get_default() == SCALE_REFERENCE
    cv.refresh()
    assert cv._one_plot_pane.object.layout.yaxis.title.text == "Voltage (V vs Li+/Li)" and chip.name == "V vs Li+/Li ⇄"
    cv._one_plot_selector.value = "Capacity & CE"  # a plot without a potential axis: no chip
    assert not chip.visible
    cv._one_plot_selector.value = "dQ/dV"  # another plot keeps its own (default) scale
    assert cv.plot_scale is None and cv._one_plot_pane.object.layout.xaxis.title.text == "Voltage (V vs Li-In)"


def test_a_captured_spec_states_the_scale_and_editing_it_restores_it(app: KabalApp) -> None:
    cv = _to_compare(app, ["EXP-0001"])
    assert cv.to_plot_spec("profile").potential_scale == SCALE_REFERENCE
    cv._scale_chip.clicks += 1
    spec = cv.to_plot_spec("profile")
    assert spec.potential_scale == SCALE_LI and spec.spec_version == ps.SPEC_VERSION
    assert cv.to_plot_spec("retention").potential_scale == SCALE_REFERENCE  # no potential axis: the value that does not matter
    cv.plot_scales.clear()
    cv.apply_plot_spec(spec)  # Edit of a dashboard panel: the panel brings its scale
    assert cv.plot_scales == {"Profile": SCALE_LI}


def test_the_experiment_cards_have_their_own_chips_and_capture_their_scale(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    ev.refresh()
    chips = ev._scale_chips
    assert set(chips) == {"profile", "dqdv"} and chips["profile"].visible and chips["profile"].name == "V vs Li-In ⇄"
    chips["profile"].clicks += 1
    assert ev.plot_scales == {"profile": SCALE_LI}
    ev.refresh()
    assert chips["profile"].name == "V vs Li+/Li ⇄" and chips["dqdv"].name == "V vs Li-In ⇄"  # the dQ/dV card is untouched
    assert ev.to_plot_spec("profile").potential_scale == SCALE_LI
    assert ev.to_plot_spec("dqdv").potential_scale == SCALE_REFERENCE
