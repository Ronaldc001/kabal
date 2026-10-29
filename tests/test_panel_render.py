"""Phase 10 step 10.3: the panel renderer builds the same cycling figures as the Compare Dashboard / One plot."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui import cycling_render, figure_cache, panel_render
from kabal.ui.compare_view import CompareView
from tests.evolution_fixtures import create_evolution_experiment

IDS = ["EXP-A", "EXP-B"]


@pytest.fixture()
def project(tmp_path: Path):
    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "panels.batdb")
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.05)
    yield catalog
    db.close()
    figure_cache.clear()


def _spec(kind: str, ids: list[str] = IDS, **fields: Any) -> ps.PlotSpec:
    spec = ps.default_spec(kind, [ps.ExperimentRef(i, i) for i in ids])
    analysis = {**spec.analysis, **fields.pop("analysis", {})}
    display = {**spec.display, **fields.pop("display", {})}
    fields.setdefault("direction", "discharge")  # the Compare view starts at Discharge (a bare spec says "both")
    return ps.PlotSpec(**{**spec.__dict__, "analysis": analysis, "display": display, **fields})


def _compare_figures(catalog: CatalogManager, **state: Any) -> dict[str, Any]:
    """The four figures the Compare One plot shows for ``state`` (attributes of the view), one per plot type."""
    view = CompareView(catalog=catalog)
    for key, value in state.items():
        setattr(view, key, value)
    view.set_selected_experiments(list(IDS))
    figures = {}
    for kind, label in (
        ("profile", "Profile"),
        ("dqdv", "dQ/dV"),
        ("capacity_ce", "Capacity & CE"),
        ("retention", "Retention"),
    ):
        view._one_plot_selector.value = label
        view.refresh()
        figures[kind] = view._one_plot_pane.object
    return figures


def _same(a: Any, b: Any) -> bool:
    return a is not None and b is not None and a.to_json() == b.to_json()


CASES = {
    "defaults": ({}, {}),
    "pick specific both": (
        {"cycle_mode": "Pick...", "pick_cycle_spec": "1, 3", "capacity_mode": "specific", "direction_mode": "Both"},
        {"cycles": ps.CycleSelection("pick", 1, "1, 3"), "capacity_mode": "specific", "direction": "both"},
    ),
    "one cycle charge areal": (
        {"cycle_mode": "One", "current_single_cycle": 2, "capacity_mode": "areal", "direction_mode": "Charge"},
        {"cycles": ps.CycleSelection("one", 2, ""), "capacity_mode": "areal", "direction": "charge"},
    ),
}


@pytest.mark.parametrize("case", list(CASES))
@pytest.mark.parametrize("kind", ps.CYCLING_KINDS)
def test_panel_figure_equals_the_compare_one_plot_figure(project, case: str, kind: str) -> None:
    state, spec_fields = CASES[case]
    expected = _compare_figures(project, **state)[kind]
    got = panel_render.render_spec(_spec(kind, **spec_fields), project, is_dashboard=False)
    assert got.message is None and got.figure is not None, got.message
    assert _same(got.figure, expected), f"{kind} / {case}: the panel figure differs from the Compare One plot figure"


def test_option_fields_reach_the_figures_like_the_compare_controls(project) -> None:
    state = {"delta_v_mv": 4.0, "smoothing_window_mv": 20.0, "show_dqdv_peaks": True, "peak_prominence": 0.1, "dqdv_max_peaks": 2,
             "show_grid": True, "show_ce": False, "ce_autoscale": True, "show_incomplete_cycles": True,
             "retention_ref_cycle": 2, "retention_basis": "charge"}  # fmt: skip
    expected = _compare_figures(project, **state)
    dq = _spec("dqdv", analysis={"delta_v_mV": 4.0, "smoothing_window_mV": 20.0, "peak_prominence": 0.1, "max_peaks": 2},
               display={"show_peaks": True, "show_grid": True})  # fmt: skip
    cap = _spec(
        "capacity_ce",
        display={"show_ce": False, "ce_autoscale": True, "show_incomplete_cycles": True, "show_grid": True},
    )
    ret = _spec("retention", analysis={"reference_cycle": 2, "retention_basis": "charge"},
                display={"show_incomplete_cycles": True, "show_grid": True})  # fmt: skip
    prof = _spec("profile", display={"show_grid": True})
    for kind, spec in (("dqdv", dq), ("capacity_ce", cap), ("retention", ret), ("profile", prof)):
        got = panel_render.render_spec(spec, project, is_dashboard=False)
        assert _same(got.figure, expected[kind]), kind
    # and the options really change the output (the comparison above is not vacuous)
    plain = panel_render.render_spec(_spec("dqdv"), project).figure
    assert plain is not None and plain.to_json() != panel_render.render_spec(dq, project).figure.to_json()  # type: ignore[union-attr]


def test_a_panel_prepares_only_the_part_it_plots(project, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"profile": 0, "dqdv": 0, "summary": 0}
    for name, attr in (
        ("profile", "prepare_profile_series"),
        ("dqdv", "prepare_dqdv_series"),
        ("summary", "compute_cycle_summary_cached"),
    ):
        orig = getattr(cycling_render, attr)

        def spy(*a: Any, _o=orig, _n=name, **k: Any) -> Any:
            calls[_n] += 1
            return _o(*a, **k)

        monkeypatch.setattr(cycling_render, attr, spy)
    panel_render.render_spec(_spec("profile"), project)
    assert calls == {"profile": 2, "dqdv": 0, "summary": 0}  # one call per experiment
    figure_cache.clear()
    calls.update(profile=0)
    panel_render.render_spec(_spec("retention"), project)
    assert calls == {"profile": 0, "dqdv": 0, "summary": 2}


def test_same_spec_twice_is_a_cache_hit_and_returns_copies(project) -> None:
    first = panel_render.render_spec(_spec("dqdv"), project).figure
    hits = figure_cache.FIGURES.hits
    second = panel_render.render_spec(_spec("dqdv"), project).figure
    assert figure_cache.FIGURES.hits > hits and first is not second and first.to_json() == second.to_json()  # type: ignore[union-attr]
    second.update_layout(xaxis_range=[0, 1])  # a pane relayout must not reach the cache
    third = panel_render.render_spec(_spec("dqdv"), project).figure
    assert third.to_json() == first.to_json()  # type: ignore[union-attr]


def test_missing_experiments_are_skipped_with_a_note(project) -> None:
    res = panel_render.render_spec(_spec("profile", ["EXP-A", "EXP-GONE"]), project)
    assert res.figure is not None and any("EXP-GONE" in n and "no longer exists" in n for n in res.notes)
    none = panel_render.render_spec(_spec("profile", ["EXP-GONE"]), project)
    assert (
        none.figure is None
        and "no longer exist" in (none.message or "")
        and any(i.code == "all_experiments_missing" for i in none.issues)
    )


def test_experiment_order_changes_the_figure_like_compare(project) -> None:
    a = panel_render.render_spec(_spec("profile", ["EXP-A", "EXP-B"]), project).figure
    b = panel_render.render_spec(_spec("profile", ["EXP-B", "EXP-A"]), project).figure
    assert a is not None and b is not None and a.to_json() != b.to_json()  # colours follow the order


def test_excluded_experiment_is_listed_not_plotted_with_zero(project) -> None:
    project.update_experiment("EXP-B", active_mass_g=None)
    res = panel_render.render_spec(_spec("capacity_ce", capacity_mode="specific"), project)
    assert res.figure is not None and any("Cell B" in n and "missing active mass" in n for n in res.excluded)
    assert any(n.startswith("Excluded from specific display") for n in res.notes)


def test_no_data_selection_gives_a_message_not_an_empty_figure(project) -> None:
    res = panel_render.render_spec(_spec("profile", cycles=ps.CycleSelection("one", 99, "")), project)
    assert res.figure is None and res.message == "No data to plot for this selection."
    # the cycle summary does not depend on the cycle selection (as in Compare), so retention still draws
    assert (
        panel_render.render_spec(_spec("retention", cycles=ps.CycleSelection("one", 99, "")), project).figure
        is not None
    )


def test_unreadable_and_unsupported_specs_never_raise(project) -> None:
    bad = panel_render.render_record("{broken", project)
    assert bad.figure is None and "not valid JSON" in (bad.message or "")
    newer = panel_render.render_record(
        '{"spec_version": 99, "kind": "profile", "experiments": [{"id": "EXP-A"}]}', project
    )
    assert newer.figure is None and "newer Kabal" in (newer.message or "") and newer.kind == "profile"
    unknown = panel_render.render_record(
        '{"spec_version": 1, "kind": "polar", "experiments": [{"id": "EXP-A"}]}', project
    )
    assert unknown.figure is None and "unsupported plot type" in (unknown.message or "")
    drt = panel_render.render_spec(
        ps.default_spec("drt_cascade", ["EXP-A"]), project
    )  # cascade / heatmap / peak tracking follow
    assert drt.figure is None and "not available in dashboards yet" in (drt.message or "")


def test_render_record_applies_the_title_column(project) -> None:
    spec = _spec("profile")
    res = panel_render.render_record(ps.to_json(spec), project, title="From the column")
    assert res.spec is not None and res.spec.title == "From the column" and res.figure is not None


# ------------------------------------------------------------------------------------------------------------- badges


def _saved(project: CatalogManager, kind: str = "profile") -> ps.PlotSpec:
    spec = _spec(kind)
    prov = panel_render.current_provenance(project, spec.experiment_ids)
    return ps.PlotSpec(**{**spec.__dict__, "provenance": prov})


def test_no_badge_when_nothing_changed(project) -> None:
    assert panel_render.render_spec(_saved(project), project).badges == []


def test_provenance_block_has_versions_and_a_stamp_per_experiment(project) -> None:
    prov = panel_render.current_provenance(project, IDS)
    assert prov["engine"] == "native" and prov["engine_version"] == panel_render.ENGINE_VERSION
    assert set(prov["experiments"]) == set(IDS) and all(
        len(v["data_stamp"]) == 24 and len(v["meta_stamp"]) == 24 for v in prov["experiments"].values()
    )


def test_data_updated_badge_after_a_file_is_replaced(project) -> None:
    spec = _saved(project)
    project.con.execute("UPDATE datasets SET file_hash = 'new-hash' WHERE dataset_id = 'cyc_EXP-A'")
    badges = {b.code: b for b in panel_render.render_spec(spec, project).badges}
    assert (
        set(badges) == {"data_updated"}
        and "EXP-A" in badges["data_updated"].detail
        and "EXP-B" not in badges["data_updated"].detail
    )


def test_metadata_badge_for_mass_but_not_for_a_name_or_note(project) -> None:
    spec = _saved(project)
    project.update_experiment("EXP-B", notes="just a note", name="Renamed")
    assert panel_render.render_spec(spec, project).badges == []
    project.update_experiment("EXP-B", active_mass_g=0.007)
    badges = panel_render.render_spec(spec, project).badges
    assert [b.code for b in badges] == ["metadata_changed"] and "EXP-B" in badges[0].detail


def test_engine_badge_only_for_eis_kinds(project, monkeypatch: pytest.MonkeyPatch) -> None:
    saved_cycling = _saved(project)
    monkeypatch.setattr(panel_render, "ENGINE_VERSION", "9.9")
    assert panel_render.render_spec(saved_cycling, project).badges == []  # the EIS engine does not matter for a profile
    nyq = ps.default_spec("nyquist", IDS)
    monkeypatch.undo()
    nyq = ps.PlotSpec(**{**nyq.__dict__, "provenance": panel_render.current_provenance(project, IDS)})
    monkeypatch.setattr(panel_render, "ENGINE_VERSION", "9.9")
    res = panel_render.render_spec(nyq, project)
    assert [b.text for b in res.badges] == ["recomputed with engine v9.9"]


def test_experiment_stamps_skip_missing_experiments(project) -> None:
    assert set(panel_render.experiment_stamps(project, ["EXP-A", "EXP-GONE"])) == {"EXP-A"}


# ------------------------------------------------------------------- data stamp: parser version and stored data


SAMPLE = Path(__file__).parent / "data" / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"


def test_parse_file_stamps_the_parser_version(monkeypatch: pytest.MonkeyPatch) -> None:
    from kabal.core import parsers

    _df, meta, _warn = parsers.parse_file(SAMPLE)
    assert meta.header_extra["parser_version"] == parsers.PARSER_VERSION
    monkeypatch.setattr(parsers, "PARSER_VERSION", "99")
    assert parsers.parse_file(SAMPLE)[1].header_extra["parser_version"] == "99"


@pytest.fixture()
def imported(tmp_path: Path):
    from kabal.storage.service import ImportService

    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "imported.batdb")
    catalog = CatalogManager(db)
    res = ImportService(db, catalog).import_files([SAMPLE])
    eid = res.imported_experiment_ids[0]
    ds_ids = [m["dataset_id"] for m in catalog.get_experiment_members(eid)]
    yield catalog, eid, ds_ids
    db.close()
    figure_cache.clear()


def _saved_for(catalog: CatalogManager, eid: str) -> ps.PlotSpec:
    spec = ps.default_spec("profile", [ps.ExperimentRef(eid, eid)])
    return ps.PlotSpec(**{**spec.__dict__, "provenance": panel_render.current_provenance(catalog, [eid])})


def test_import_records_the_parser_version_and_a_parser_fix_raises_the_data_updated_badge(
    imported, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    from kabal.core import parsers

    catalog, eid, ds_ids = imported
    stored = {json.loads(catalog.get_dataset(d)["header_extra_json"]).get("parser_version") for d in ds_ids}
    assert stored == {parsers.PARSER_VERSION}
    spec = _saved_for(catalog, eid)
    assert panel_render.render_spec(spec, catalog).badges == []

    # reprocessing the same file with the same parser: the data is the same, no badge
    catalog.reprocess_dataset(ds_ids[0], new_file_path=SAMPLE)
    assert panel_render.render_spec(spec, catalog).badges == []

    # a parser fix (new version) applied to the same file: the stored version changes -> "data updated"
    monkeypatch.setattr(parsers, "PARSER_VERSION", "2")
    catalog.reprocess_dataset(ds_ids[0], new_file_path=SAMPLE)
    badges = panel_render.render_spec(spec, catalog).badges
    assert [b.code for b in badges] == ["data_updated"] and eid in badges[0].detail
    # accepting the new stamps clears the badge
    accepted = ps.PlotSpec(**{**spec.__dict__, "provenance": panel_render.current_provenance(catalog, [eid])})
    assert panel_render.render_spec(accepted, catalog).badges == []


def test_the_data_stamp_follows_the_version_alone_when_the_numbers_are_unchanged(imported) -> None:
    catalog, eid, ds_ids = imported
    before = panel_render.experiment_stamps(catalog, [eid])[eid][0]
    ds = catalog.get_dataset(ds_ids[0])
    import json

    extra = json.loads(ds["header_extra_json"])
    extra["parser_version"] = "0.9-older"
    catalog.con.execute(
        "UPDATE datasets SET header_extra_json = ? WHERE dataset_id = ?", [json.dumps(extra), ds_ids[0]]
    )
    assert (
        panel_render.experiment_stamps(catalog, [eid])[eid][0] != before
    )  # same file, same rows, another parser version


def test_a_dataset_imported_before_versions_were_recorded_is_stable_until_reprocessed(imported) -> None:
    import json

    catalog, eid, ds_ids = imported
    for d in ds_ids:  # simulate an old project: no parser_version key
        extra = json.loads(catalog.get_dataset(d)["header_extra_json"])
        extra.pop("parser_version", None)
        catalog.con.execute("UPDATE datasets SET header_extra_json = ? WHERE dataset_id = ?", [json.dumps(extra), d])
    spec = _saved_for(catalog, eid)
    assert panel_render.render_spec(spec, catalog).badges == []
    catalog.reprocess_dataset(ds_ids[0], new_file_path=SAMPLE)  # now it records the version: one "data updated"
    assert [b.code for b in panel_render.render_spec(spec, catalog).badges] == ["data_updated"]


def test_changed_stored_numbers_raise_the_badge_but_renaming_does_not(imported) -> None:
    catalog, eid, ds_ids = imported
    spec = _saved_for(catalog, eid)
    catalog.update_dataset_metadata(ds_ids[0], name="Renamed dataset", notes="a note")
    catalog.update_experiment(eid, notes="x")
    assert panel_render.render_spec(spec, catalog).badges == []
    catalog.con.execute("UPDATE timeseries SET voltage_V = voltage_V + 0.001 WHERE dataset_id = ?", [ds_ids[0]])
    assert [b.code for b in panel_render.render_spec(spec, catalog).badges] == ["data_updated"]


def test_color_by_cycle_gives_the_single_experiment_look_with_a_colour_bar(project) -> None:
    by_cycle = _spec("profile", ["EXP-A"], display={"color_by": "cycle"})
    by_experiment = _spec("profile", ["EXP-A"])
    a = panel_render.render_spec(by_cycle, project).figure
    b = panel_render.render_spec(by_experiment, project).figure
    assert a is not None and b is not None and a.to_json() != b.to_json()

    def has_colorbar(fig) -> bool:
        return any(
            getattr(getattr(t, "marker", None), "colorbar", None) is not None and t.marker.colorbar.to_plotly_json()
            for t in fig.data
        )

    assert has_colorbar(a) and not has_colorbar(b)  # one experiment coloured by cycle gets the colour bar
    dq = panel_render.render_spec(_spec("dqdv", ["EXP-A"], display={"color_by": "cycle"}), project).figure
    assert dq is not None
