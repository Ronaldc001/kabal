"""Phase 12b views on the user's real rate files (``tests/data/rate_bcd/``, git-ignored): the Current section of the Experiment view and of
Compare, colour by current, the Rate capability card and the saved selection (PlotSpec). Skipped when the files are absent.

1C comes from the composition dictionary (LFP = 170 mAh/g, the user's value) × the 2.0 mg read from the file name.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui import panel_render, spec_capture
from kabal.ui.compare_view import CompareView
from kabal.ui.experiment_view import ExperimentView

DATA = Path(__file__).parent / "data" / "rate_bcd"
ROOT = "26062026_PROJA-3_100Dips10G_PelletSE_LI-2p00_2p0mgLFP"

pytestmark = pytest.mark.skipif(not (DATA / f"{ROOT}.mps").is_file(), reason="real rate files not in tests/data/rate_bcd/")

EXPECTED_CHIPS = ["All", "2 µA · C/170", "5 µA · C/68", "10 µA · C/34", "20 µA · C/17", "post-rate · 1 µA · C/340"]


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory):
    db = ProjectDatabase.create_new(tmp_path_factory.mktemp("rate_views") / "rate.batdb")
    try:
        catalog = CatalogManager(db)
        res = ImportService(db, catalog).import_files(sorted(p for p in DATA.iterdir() if p.is_file()), skip_format_duplicates=True)
        for exp_id in res.imported_experiment_ids:
            catalog.rebuild_experiment_merged_dataset(exp_id)
        catalog.set_composition_capacities({"LFP": 170.0})
        yield catalog, res.imported_experiment_ids[0]
    finally:
        db.close()


def _view(catalog: CatalogManager, exp_id: str) -> ExperimentView:
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment(exp_id)
    return view


def _cycles_of(fig) -> set[int]:
    out: set[int] = set()
    for t in fig.data:
        cd = t.customdata
        if cd is not None and len(cd):
            out.add(int(float(cd[0][1])))
    return out


def test_current_bar_offers_the_steps_and_narrows_every_plot(project) -> None:
    catalog, exp_id = project
    view = _view(catalog, exp_id)
    bar = view._current_bar
    assert bar.box.visible
    assert list(bar.chips.options) == EXPECTED_CHIPS
    assert bar.chips.value == ["__all__"]
    assert view._grid_row_rate.visible
    # 2026-12-01: Cycles = All draws 20 of the 31 cycles by default (both ends of every step kept); Show all draws every cycle
    profile_default = _cycles_of(view._profiles_pane.object)
    assert len(profile_default) == 20 and {1, 7, 8, 13, 14, 19, 20, 25, 26, 31} <= profile_default
    view._toggle_show_all_cycles()
    profile_all = _cycles_of(view._profiles_pane.object)
    assert profile_all == set(range(1, 32))

    # one Cycles control (review b): All | First | Last | One | Pick…, within each selected step for a rate series
    assert list(view._cycle_mode_btn.options) == ["All", "First", "Last", "One", "Pick..."]
    assert view.max_available_cycle == 7 and view.cycles_within_steps  # One counts the cycles inside a step (longest: 7)

    # choose 5 µA and the post-rate step, last cycle of each
    keys = [bar.chips.options["5 µA · C/68"], bar.chips.options["post-rate · 1 µA · C/340"]]
    bar.chips.value = keys
    view._cycle_mode_btn.value = "Last"
    assert view.rate_selected_keys == keys and view.cycle_mode == "Last"
    assert _cycles_of(view._profiles_pane.object) == {13, 31}
    # bug a: capacity / CE / retention are never thinned: every cycle of the two steps, one band label per step
    for pane in (view._efficiency_pane, view._retention_pane):
        fig = pane.object
        xs = {int(x) for t in fig.data if t.x is not None for x in t.x if x is not None}
        assert xs == set(range(8, 14)) | set(range(26, 32)), xs
        labels = [a.text for a in fig.layout.annotations if (a.name or "").startswith("rate-step-") and not a.name.endswith("-note")]
        assert len(labels) == 2 and "post-rate" not in labels[1]  # the role is in the hover, not in the label
    # One: the 2nd cycle of each chosen step
    view._cycle_mode_btn.value = "One"
    view.current_single_cycle = 2
    view._rerender_active_plots()
    assert _cycles_of(view._profiles_pane.object) == {9, 27}
    # the side panel mirrors the bar once it is shown (2026-12-01: its chips are set when a plot is expanded, not on every open)
    view._flush_expanded_rate_options()
    assert view._cycling.current.chips.value == keys

    # "All" again: every cycle
    bar.chips.value = [*keys, "__all__"]
    assert bar.chips.value == ["__all__"] and view.rate_selected_keys == []


def test_colour_by_current_gives_one_legend_line_per_step(project) -> None:
    catalog, exp_id = project
    view = _view(catalog, exp_id)
    view._current_bar.color_by.value = "Current"
    fig = view._profiles_pane.object
    legend = [t.name for t in fig.data if t.showlegend]
    assert legend == EXPECTED_CHIPS[1:]
    lines = {t.name: t.line for t in fig.data if t.showlegend}
    assert len({ln.color for ln in lines.values()}) == 5 and lines["post-rate · 1 µA · C/340"].dash == "dash"
    assert lines["post-rate · 1 µA · C/340"].color == "#8a8f98"
    assert not any(getattr(t.marker, "colorbar", None) and t.marker.showscale for t in fig.data)  # no cycle colour bar
    spec = spec_capture.experiment_spec(view, "profile")
    assert spec.display["color_by"] == "current"
    rendered = panel_render.render_spec(spec, catalog, is_dashboard=False).figure
    assert [t.name for t in rendered.data if t.showlegend] == EXPECTED_CHIPS[1:]


def test_rate_card_summary_and_step_table(project) -> None:
    catalog, exp_id = project
    view = _view(catalog, exp_id)
    fig = view._rate_pane.object
    assert fig is not None and fig.layout.xaxis.type == "log"
    assert list(fig.layout.xaxis.ticktext) == ["C/340", "C/170", "C/68", "C/34", "C/17"]
    assert any(t.name == "Post-rate (not in retention)" and t.x[0] is not None for t in fig.data)
    assert any((a.name or "") == "no-capacity-4" for a in fig.layout.annotations)
    table = view._rate_table.object
    assert table.count("kabal-rate-step-row") == 5
    assert "no usable capacity (voltage limit reached)" in table
    assert "not used" in table  # the post-rate row's retention
    assert "C/170<div" in table and "measured 5 µA" in table  # exact C-rate and measured current under the rounded labels (C/170 exactly at 2.0 mg)


def test_saved_selection_renders_as_saved(project) -> None:
    catalog, exp_id = project
    view = _view(catalog, exp_id)
    key = view._current_bar.chips.options["10 µA · C/34"]
    view._current_bar.chips.value = [key]
    spec = spec_capture.experiment_spec(view, "capacity_ce")
    assert spec.analysis["rate"] == {"steps": [key], "match_by": "c_rate", "cycles_per_step": "all", "pick": "", "current_format": "auto"}
    back = ps.parse(ps.to_json(spec)).spec
    fig = panel_render.render_spec(back, catalog, is_dashboard=False).figure
    xs = {int(x) for t in fig.data if t.x is not None for x in t.x if x is not None}
    assert xs == set(range(14, 20))  # the 10 µA step: cycles 14-19
    # loading the spec into a fresh view restores the chips
    other = _view(catalog, exp_id)
    spec_capture.apply_experiment(other, back)
    assert other.rate_selected_keys == [key] and other._current_bar.chips.value == [key]


def test_compare_lists_the_union_of_the_steps(project) -> None:
    catalog, exp_id = project
    view = CompareView(catalog=catalog)
    view.set_selected_experiments([exp_id])
    view.refresh()
    chips = view._cycling.current
    assert list(chips.chips.options) == EXPECTED_CHIPS
    assert view._cycling.current_section.visible
    assert not chips.color_row.visible  # Compare colours by experiment
    assert chips.match_row.visible and view._rate_basis() == "c_rate"  # 1C known (LFP 170 mAh/g): matched by C-rate
    assert chips.chips.options["2 µA · C/170"].startswith("rate:c=")
    chips.chips.value = [chips.chips.options["2 µA · C/170"]]
    spec = spec_capture.compare_spec(view, "capacity_ce")
    assert spec.analysis["rate"]["steps"] == [chips.chips.options["2 µA · C/170"]]
