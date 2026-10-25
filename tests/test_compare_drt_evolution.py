"""Phase 9b.2: Cascade / Heatmap / Peak tracking for several experiments in Compare "One plot" (DRT plot type)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import plotly.graph_objects as go
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.compare_view import CompareView
from kabal.ui.plot_style import OKABE_ITO_PALETTE
from tests.evolution_fixtures import create_evolution_experiment


@pytest.fixture()
def cmp_view(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "cmp_evo.batdb")
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A", drift=0.08)
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.15, r_scale=1.3)
    view = CompareView(catalog=catalog)
    view.set_selected_experiments(["EXP-A", "EXP-B"])
    view._one_plot_selector.value = "DRT"
    card = view._drt_cmp
    card.compute()
    assert len(card.entries) == 14
    yield db, catalog, view, card
    db.close()


def test_overlay_entries_carry_experiment_and_label_details(cmp_view) -> None:
    _db, _cat, view, _card = cmp_view
    sel = view._eis_overlay_entries()
    assert {s["experiment_id"] for s in sel} == {"EXP-A", "EXP-B"}
    assert all(s["spec_desc"].split(" · ")[0] in {"Before cycling"} or s["spec_desc"].startswith("After") for s in sel)
    assert all(s["label"].startswith(s["experiment_name"]) for s in sel)  # two experiments: the name prefixes the label


def test_view_selector_is_in_the_one_plot_and_default_is_overlay(cmp_view) -> None:
    _db, _cat, view, card = cmp_view
    assert card.where == "one" and card.evo.controls.visible and card.evo.is_overlay
    assert view._one_plot_pane.object is card.fig
    view._one_plot_selector.value = "Nyquist"  # another plot type: the DRT controls are handed back
    assert card.where == "dash" and card.evo.is_overlay


def test_cascade_one_panel_per_experiment(cmp_view) -> None:
    _db, _cat, view, card = cmp_view
    card.evo.view_sel.value = "Cascade"
    fig: go.Figure = view._one_plot_pane.object
    labels = [a.text for a in fig.layout.annotations if a.text and ("After" in a.text or "Before" in a.text)]
    assert len(labels) == 14 and not any("Cell" in t for t in labels)  # the panel title names the experiment
    titles = [a.text for a in fig.layout.annotations if a.text in ("Cell A", "Cell B")]
    assert titles == ["Cell A", "Cell B"]  # one panel per experiment
    colors = {t.line.color for t in fig.data if t.mode == "lines" and t.line.color != "#d1d5db"}
    assert all(c.startswith("#") for c in colors) and len(colors) > 2  # experiment colours, lighter for earlier cycles


def test_heatmap_grid_two_directions_by_two_experiments_shared_scale(cmp_view) -> None:
    _db, _cat, view, card = cmp_view
    card.same_lambda_chk.value = False
    card.evo.view_sel.value = "Heatmap"
    assert card.same_lambda_chk.value and card.same_lambda_chk.disabled
    assert len({round(e.result.lam, 12) for e in card.entries.values()}) == 1  # one λ for all experiments
    fig: go.Figure = view._one_plot_pane.object
    hms = [t for t in fig.data if isinstance(t, go.Heatmap)]
    assert len(hms) == 4
    assert len({(h.zmin, h.zmax) for h in hms}) == 1 and hms[0].zmax > 0  # ONE colour scale for all four panels
    assert not hasattr(card.evo, "shared_scale_chk")  # no per-panel option any more ...
    assert "all panels of all experiments" in card.evo.scale_note.object  # ... and the UI says so
    assert fig.layout.meta["color_scale"] == "sqrt" and fig.layout.meta["color_limit"] > 0


def test_tracking_match_by_name_and_per_experiment(cmp_view) -> None:
    _db, catalog, view, card = cmp_view
    card.evo.view_sel.value = "Peak tracking"
    # no names yet: the by-name mode says so and counts the unnamed tracks
    fig = view._one_plot_pane.object
    assert "No named tracks" in fig.layout.annotations[0].text
    assert "unnamed" in card.evo.note.object or "No named" in card.evo.note.object
    # per experiment: both experiments drawn, auto-named
    card.evo.match_sel.value = "Per experiment"
    per = view._one_plot_pane.object
    assert [t for t in per.data if t.mode == "markers+text"]
    titles = [a.text for a in per.layout.annotations]
    assert any("Cell A" in t for t in titles) and any("Cell B" in t for t in titles)
    # name the slowest track of each experiment (stored per experiment), then match by name
    for eid, band_center in (("EXP-A", None), ("EXP-B", None)):
        gt = next(g for g in card.evo.last_gts if g.group.experiment_id == eid)
        tracks = gt.by_direction["discharge"][1]
        slow = max(tracks, key=lambda t: t.median_log10_tau)
        catalog.set_drt_track_name(eid, slow.median_log10_tau, "SE bulk" if eid == "EXP-A" else " se BULK ")
        del band_center
    card.evo.match_sel.value = "Match by name"
    fig = view._one_plot_pane.object
    assert any(a.text == "<b>SE bulk</b>" for a in fig.layout.annotations)  # case-insensitive, trimmed match
    names = {t.name for t in fig.data if t.name}
    assert {"Cell A · discharge", "Cell B · discharge", "Cell A · charge", "Cell B · charge"} <= names
    colors = {t.marker.line.color for t in fig.data if t.name and t.name.startswith("Cell")}
    assert colors == {OKABE_ITO_PALETTE[0], OKABE_ITO_PALETTE[1]}  # one colour per experiment
    assert "unnamed tracks are not matched" in card.evo.note.object
    assert card.evo.tracks_btn.filename.endswith(".zip")  # two experiments: one csv each
    with zipfile.ZipFile(card.evo.tracks_btn.callback()) as zf:
        assert len(zf.namelist()) == 2
        assert all(zf.read(n).decode().startswith("# Kabal DRT peak tracks export") for n in zf.namelist())
    # names are untouched by Compare
    assert [n.name for n in catalog.get_drt_track_names("EXP-B")] == ["se BULK"]


def test_heatmap_csv_export_one_file_per_experiment_and_direction(cmp_view) -> None:
    import io
    import zipfile

    _db, _cat, _view, card = cmp_view
    card.evo.view_sel.value = "Heatmap"
    assert not card.evo.heatmap_btn.disabled
    with zipfile.ZipFile(io.BytesIO(card.evo.heatmap_btn.callback().getvalue())) as zf:
        names = sorted(zf.namelist())
    assert len(names) == 4 and sum("Cell_A" in n for n in names) == 2 and sum("Cell_B" in n for n in names) == 2, names


def test_stale_figure_never_replaces_a_newer_one(cmp_view) -> None:
    """A figure built for the previous view (width change) must not overwrite the view the user switched to meanwhile."""
    _db, _cat, view, card = cmp_view
    card.evo.view_sel.value = "Cascade"
    stale = card.evo_fig
    assert stale is not None
    card.evo.view_sel.value = "Heatmap"
    current = view._one_plot_pane.object
    assert any(isinstance(t, go.Heatmap) for t in current.data)
    view._show_one_plot_figure(stale)  # a late width-change redraw of the Cascade
    assert view._one_plot_pane.object is current
    card.set_plot_width(640.0)  # the width-change path itself: rebuilds the Heatmap, not the Cascade
    assert card.evo.plot_width_px == 640.0
    assert any(isinstance(t, go.Heatmap) for t in view._one_plot_pane.object.data)
