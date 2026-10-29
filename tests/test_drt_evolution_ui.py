"""Phase 9b.2: the evolution views inside the DRT tab (Experiment view), driven through the real DRTCard."""

from __future__ import annotations

import time
from pathlib import Path

import plotly.graph_objects as go
import pytest

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.experiment_view import ExperimentView
from tests.evolution_fixtures import create_evolution_experiment


@pytest.fixture()
def evo(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "evo.batdb")
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-E", "Cell E")
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-E")
    view._eis_ws.open("DRT")
    card = view._drt_card
    t0 = time.time()
    card.compute()
    computed_in = time.time() - t0
    assert len(card.entries) == 7
    yield db, catalog, view, card, computed_in
    db.close()


def test_labels_of_the_synthetic_protocol(evo) -> None:
    _db, _cat, view, _card, _t = evo
    labels = [view._eis_derived_labels[s.spectrum_id] for s in view.eis_spectra]
    prefixes = [lbl.split(" · ")[0] for lbl in labels]
    assert prefixes == ["Before cycling", "After discharge 1", "After charge 1", "After discharge 2", "After charge 2",
                        "After discharge 3", "After charge 3"]  # fmt: skip


def test_default_view_is_overlay_and_unchanged(evo) -> None:
    _db, _cat, _view, card, _t = evo
    assert card.evo.view == "Overlay" and card.evo.is_overlay
    fig = card.pane.object
    assert len([t for t in fig.data if t.mode == "lines" and t.name]) >= 7
    assert not card.same_lambda_chk.disabled


def test_cascade_view(evo) -> None:
    _db, _cat, _view, card, _t = evo
    card.evo.view_sel.value = "Cascade"
    fig: go.Figure = card.pane.object
    labels = [
        a.text for a in fig.layout.annotations if a.text and (a.text.startswith("After") or a.text.startswith("Before"))
    ]
    assert len(labels) == 7
    ys = [a.y for a in fig.layout.annotations if a.text in labels]
    assert ys == sorted(ys) and ys[0] == 0.0  # earliest (Before cycling) at the bottom
    assert card.evo.section_cascade.visible and "earliest at the bottom" in card.evo.note.object
    card.evo.offset_input.value = 3.0
    ys2 = sorted(a.y for a in card.pane.object.layout.annotations if a.text in labels)
    assert ys2[1] == 3.0 and ys2[2] == 6.0
    assert not card.same_lambda_chk.disabled  # recommended, not required


def test_heatmap_view_forces_same_lambda_and_draws_discrete_columns(evo) -> None:
    _db, _cat, _view, card, _t = evo
    card.same_lambda_chk.value = False
    card.evo.view_sel.value = "Heatmap"
    assert card.same_lambda_chk.value is True and card.same_lambda_chk.disabled
    assert card.evo.lambda_note.visible and "same λ" in card.evo.lambda_note.object
    lams = {round(e.result.lam, 12) for e in card.entries.values()}
    assert len(lams) == 1  # one λ for every spectrum
    fig: go.Figure = card.pane.object
    hms = [t for t in fig.data if isinstance(t, go.Heatmap)]
    assert len(hms) == 2
    assert list(hms[0].x) == [0.0, 1.0, 2.0, 3.0] and list(hms[1].x) == [0.0, 1.0, 2.0, 3.0]  # Before + 3 per direction
    assert (
        "nothing is interpolated between spectra" in card.evo.note.object.lower()
        or "Nothing is interpolated" in card.evo.note.object
    )
    assert "by order, not by value" in card.evo.note.object
    card.evo.true_spacing_chk.value = True
    assert "by order" not in card.evo.note.object
    card.evo.x_sel.value = "E_dc"  # identical E_dc values: columns would collide, so they are drawn by order
    hms2 = [t for t in card.pane.object.data if isinstance(t, go.Heatmap)]
    assert list(hms2[0].x) == [0.0, 1.0, 2.0, 3.0] and "drawn by order" in card.evo.note.object
    card.evo.x_sel.value = "Time"
    hms3 = [t for t in card.pane.object.data if isinstance(t, go.Heatmap)]
    assert list(hms3[0].x) == pytest.approx([50 / 3600, 1010 / 3600, 3010 / 3600, 5010 / 3600])
    assert "drawn by order" not in card.evo.note.object
    card.evo.view_sel.value = "Overlay"
    assert not card.same_lambda_chk.disabled


def test_tracking_view_tracks_names_and_persistence(evo) -> None:
    _db, catalog, _view, card, _t = evo
    card.evo.view_sel.value = "Peak tracking"
    assert card.same_lambda_chk.disabled and card.same_lambda_chk.value
    gt = card.evo.last_gts[0]
    series_d, tracks_d, _ = gt.by_direction["discharge"]
    series_c, tracks_c, _ = gt.by_direction["charge"]
    assert len(series_d) == 3 and len(series_c) == 3
    assert tracks_d and tracks_c
    assert len(card.evo.track_box.objects) == len(tracks_d) + len(tracks_c)
    # the slow (drifting) peak is followed through the three discharge spectra
    assert any(t.n == 3 for t in tracks_d)
    # rename the slowest discharge track: stored per experiment, direction-agnostic, applied to charge too
    slow = max(tracks_d, key=lambda t: t.median_log10_tau)
    idx = [t.track_id for t in tracks_d].index(slow.track_id)
    card.evo.track_box.objects[idx].value = "SE bulk"
    stored = catalog.get_drt_track_names("EXP-E")
    assert [n.name for n in stored] == ["SE bulk"] and stored[0].direction == "both"
    names = card.evo.display_names()
    assert "SE bulk" in names["discharge"] and "SE bulk" in names["charge"]
    # the figure legend shows the name; other experiments are unaffected
    legend = [t.name for t in card.pane.object.data if t.showlegend and t.name]
    assert any(n.startswith("SE bulk") for n in legend)
    # "include Before cycling as cycle 0" adds one spectrum to each series
    card.evo.before_chk.value = True
    assert len(card.evo.last_gts[0].by_direction["discharge"][0]) == 4
    assert card.evo.last_gts[0].by_direction["discharge"][0][0].cycle == 0
    card.evo.before_chk.value = False
    # clearing the name removes the stored band; reset clears all
    card.evo.track_box.objects[idx].value = ""
    assert catalog.get_drt_track_names("EXP-E") == []
    card.evo.track_box.objects[idx].value = "again"
    card.evo.reset_names_btn.clicks += 1
    assert catalog.get_drt_track_names("EXP-E") == []
    # exports enabled and named for the experiment
    assert not card.evo.tracks_btn.disabled and card.evo.tracks_btn.filename.endswith("_tracks.csv")
    assert card.evo.tracks_zip_btn.filename.endswith("_tracks_per_track.zip")
    text = card.evo.tracks_btn.callback().read().decode()
    assert text.startswith("# Kabal DRT peak tracks export") and "lambda_used:" in text
    assert "lambda_found_inside_search_range:" in text


def test_names_survive_a_new_view_and_another_experiment_is_untouched(evo, tmp_path: Path) -> None:
    db, catalog, _view, card, _t = evo
    create_evolution_experiment(catalog, "EXP-F", "Cell F")
    card.evo.view_sel.value = "Peak tracking"
    tracks = card.evo.last_gts[0].by_direction["discharge"][1]
    slow = max(tracks, key=lambda t: t.median_log10_tau)
    card.evo.track_box.objects[[t.track_id for t in tracks].index(slow.track_id)].value = "CEI"
    view2 = ExperimentView(catalog=catalog)
    view2.set_active_experiment("EXP-E")
    view2._eis_ws.open("DRT")
    card2 = view2._drt_card
    card2.compute()
    card2.evo.view_sel.value = "Peak tracking"
    assert "CEI" in card2.evo.display_names()["discharge"]
    view3 = ExperimentView(catalog=catalog)
    view3.set_active_experiment("EXP-F")
    assert catalog.get_drt_track_names("EXP-F") == []
    del db


def test_tracking_with_one_spectrum_per_direction_says_so(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "one.batdb")
    catalog = CatalogManager(db)
    specs = create_evolution_experiment(catalog, "EXP-G", "Cell G")
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-G")
    view._eis_ws.open("DRT")
    card = view._drt_card
    view._set_eis_mode("One")
    view._set_eis_pick(specs[1].spectrum_id) if hasattr(view, "_set_eis_pick") else None
    card.compute()
    card.evo.view_sel.value = "Peak tracking"
    ann = card.pane.object.layout.annotations
    assert ann and "at least two spectra" in ann[0].text
    db.close()


def test_cascade_controls_normalize_and_tau_crop(evo) -> None:
    _db, _cat, _view, card, _t = evo
    ev = card.evo
    ev.view_sel.value = "Cascade"
    assert ev.tau_row.visible and ev.normalize_chk.visible
    auto = card.pane.object.layout.meta["offset"]
    ev.normalize_chk.value = True
    fig = card.pane.object
    assert (
        fig.layout.meta["normalized"]
        and fig.layout.meta["offset"] == 0.6
        and "divided by its own maximum" in ev.note.object
    )
    ev.normalize_chk.value = False
    ev.tau_min_input.value = "1e-5"
    ev.tau_max_input.value = "1"
    fig = card.pane.object
    assert list(fig.layout.meta["tau_window"]) == [1e-5, 1.0]
    assert -5.2 < fig.layout.xaxis.range[0] and fig.layout.xaxis.range[1] < 0.2
    assert auto > 0
    ev.tau_min_input.value = "abc"  # invalid bound: full range, and the note says why
    assert list(card.pane.object.layout.meta["tau_window"]) == [None, None] and "Invalid" in ev.note.object
    ev.tau_min_input.value = ""
    ev.tau_max_input.value = ""
    ev.view_sel.value = "Heatmap"
    assert ev.tau_row.visible  # shared by Cascade and Heatmap
    ev.view_sel.value = "Peak tracking"
    assert not ev.tau_row.visible


def test_heatmap_controls_scale_normalize_and_note(evo) -> None:
    _db, _cat, _view, card, _t = evo
    ev = card.evo
    ev.view_sel.value = "Heatmap"
    assert ev.color_sel.value == "sqrt" and list(ev.color_sel.options) == ["linear", "sqrt", "log"]
    meta = card.pane.object.layout.meta
    assert meta["color_scale"] == "sqrt" and meta["color_limit"] > 0
    if meta["clip_note"]:
        assert meta["clip_note"] in ev.note.object
    assert "One colour scale for both panels" in ev.scale_note.object
    ev.color_sel.value = "log"
    hm = next(t for t in card.pane.object.data if isinstance(t, go.Heatmap))
    assert card.pane.object.layout.meta["color_scale"] == "log" and hm.zmax > hm.zmin
    ev.normalize_spec_chk.value = True
    meta = card.pane.object.layout.meta
    assert meta["normalized"] and meta["color_limit"] <= 1.0 + 1e-9


def test_heatmap_csv_export_button(evo) -> None:
    import io
    import zipfile

    _db, _cat, _view, card, _t = evo
    ev = card.evo
    assert ev.heatmap_btn.disabled  # nothing to export in the overlay
    ev.view_sel.value = "Heatmap"
    assert not ev.heatmap_btn.disabled and ev.heatmap_btn.filename.endswith("_heatmap.zip")
    with zipfile.ZipFile(io.BytesIO(ev.heatmap_btn.callback().getvalue())) as zf:
        names = sorted(zf.namelist())
        assert [n.rsplit("_heatmap_", 1)[1] for n in names] == ["charge.csv", "discharge.csv"]
        text = zf.read(next(n for n in names if n.endswith("discharge.csv"))).decode()
    header = next(ln for ln in text.splitlines() if ln.startswith("log10_tau")).split(",")
    assert (
        header[:3] == ["log10_tau", "tau_s", "f_c_Hz"] and len(header) == 3 + 4
    )  # Before cycling + 3 discharge spectra
    assert "# experiment: EXP-E" in text and any(ln.startswith("# lambda_used") for ln in text.splitlines())
    # the export is the data (gamma in Ohm), not the display scaling: normalising the view does not change it
    raw_before = text
    ev.normalize_spec_chk.value = True
    with zipfile.ZipFile(io.BytesIO(ev.heatmap_btn.callback().getvalue())) as zf:
        assert zf.read(next(n for n in zf.namelist() if n.endswith("discharge.csv"))).decode() == raw_before
    ev.view_sel.value = "Cascade"
    assert ev.heatmap_btn.disabled
