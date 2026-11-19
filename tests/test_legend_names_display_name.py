"""2026-11-19: the Display Name shows in legends and titles at once; "Legend names" (stored in the PlotSpec's look); the C-rate formats say
what 1C is missing. Pure logic: synthetic figures and metadata, no browser."""

from __future__ import annotations

import plotly.graph_objects as go

import kabal.core.plotspec as ps
from kabal.core.analysis.rate import OneC, one_c_gap, one_c_text
from kabal.core.linking import disambiguate_experiment_labels, display_name_override, format_base_experiment_label
from kabal.core.plot_look import clean_legend_names
from kabal.ui import app_style


def _exp(**kw: object) -> dict:
    base = {"experiment_id": "EXP-0001", "notebook_id": "", "batch": "B22", "cell_id": "ZQ6", "name": "", "base_name": "",
            "description": "1M", "start_date": "2025-03-01"}  # fmt: skip
    return {**base, **kw}


# ------------------------------------------------------------------------------------------------------ 1. Display Name


def _typed(**kw: object) -> dict:
    return _exp(name_source="user", name_confirmed=True, **kw)


def test_the_label_follows_the_display_name_and_returns_to_the_automatic_one() -> None:
    assert format_base_experiment_label(_exp()) == "B22 · ZQ6"
    assert format_base_experiment_label(_typed(name="B22 · ZQ6 · 1M · 2025-03-01")) == "B22 · ZQ6"  # the generated long name is no override
    assert format_base_experiment_label(_typed(name="My cell")) == "My cell"
    assert format_base_experiment_label(_typed(name="My cell, second try")) == "My cell, second try"  # a rename shows at once
    assert display_name_override(_typed(name="My cell")) == "My cell"
    assert display_name_override(_typed(name="")) == "" and display_name_override(_typed(name="EXP-0001")) == ""
    assert format_base_experiment_label(_exp(name="")) == "B22 · ZQ6"  # cleared: automatic again


def test_label_precedence_a_name_read_from_the_file_is_not_a_display_name() -> None:
    """The user's answer of 2026-11-19: per-plot legend name > display name typed or confirmed > Batch · Cell > file name."""
    from kabal.core.linking import file_read_name

    from_file = _exp(name="V2S3/1-8m", name_source="file")
    assert format_base_experiment_label(from_file) == "B22 · ZQ6" and display_name_override(from_file) == ""
    assert file_read_name(from_file) == "V2S3/1-8m"
    assert format_base_experiment_label(_exp(name="V2S3/1-8m")) == "B22 · ZQ6"  # no source at all (a bare metadata dict): not one either
    confirmed = _exp(name="V2S3/1-8m", name_source="file", name_confirmed=True)
    assert format_base_experiment_label(confirmed) == "V2S3/1-8m" and file_read_name(confirmed) == ""
    no_parts = _exp(name="V2S3/1-8m", name_source="file", batch=None, cell_id=None)
    assert format_base_experiment_label(no_parts) == "V2S3/1-8m"  # nothing else: the file name
    # the per-plot legend name wins over everything (applied by the plot's look)
    fig = go.Figure([go.Scatter(x=[1], y=[1], name=format_base_experiment_label(_typed(name="My cell")), legendgroup="EXP-0001")])
    out = app_style.styled_copy(fig, app_style.AppStyle(), None, app_style.PlotLook.of(legends={"EXP-0001": "Legend name"}))
    assert out.data[0].name == "Legend name"


def test_a_typed_name_with_a_separator_is_an_override_when_it_is_not_the_automatic_name() -> None:
    assert format_base_experiment_label(_typed(name="Run A · 1M electrolyte")) == "Run A · 1M electrolyte"


def test_two_experiments_with_the_same_display_name_are_still_told_apart() -> None:
    a, b = _typed(name="Same"), _typed(experiment_id="EXP-0002", name="Same", description="3M", start_date="2025-03-02")
    labels = disambiguate_experiment_labels([a, b])
    assert labels["EXP-0001"] != labels["EXP-0002"] and all(v.startswith("Same") for v in labels.values())


# ------------------------------------------------------------------------------------------------------ 2. Legend names


def _fig() -> go.Figure:
    return go.Figure([
        go.Scatter(x=[1, 2], y=[1, 2], name="B22 · ZQ6", legendgroup="B22 · ZQ6"),
        go.Scatter(x=[1, 2], y=[2, 3], name="B22 · ZQ7", legendgroup="B22 · ZQ7"),
    ])  # fmt: skip


def test_clean_legend_names_keeps_only_typed_text() -> None:
    assert clean_legend_names({"a": "  My  cell ", "b": "", "c": "   ", "": "x", "d": 3}) == {"a": "My cell"}
    assert clean_legend_names(None) == {} and clean_legend_names(["x"]) == {}


def test_legend_names_rename_only_the_named_curves() -> None:
    fig = _fig()
    look = app_style.PlotLook.of(legends={"B22 · ZQ6": "Control"})
    out = app_style.styled_copy(fig, app_style.AppStyle(), None, look)
    assert [t.name for t in out.data] == ["Control", "B22 · ZQ7"]  # the other keeps its display name
    assert [t.name for t in fig.data] == ["B22 · ZQ6", "B22 · ZQ7"]  # the figure as built is untouched
    assert [t.legendgroup for t in out.data] == ["B22 · ZQ6", "B22 · ZQ7"]  # the group (toggle together) stays


def test_legend_names_are_part_of_the_look_and_travel_in_the_plotspec() -> None:
    look = app_style.PlotLook.of(legends={"k": "Name"})
    assert not look.is_empty() and look.changes_drawing()
    assert look.spec_fields()["legend_names"] == {"k": "Name"}
    assert app_style.PlotLook.from_fields({"legend_names": {"k": "Name"}}).legends == {"k": "Name"}
    assert look.replace(colors={"k": "#112233"}).legends == {"k": "Name"}  # the other parts keep them
    spec = ps.PlotSpec(kind="capacity_ce", experiments=[ps.ExperimentRef("EXP-0001")], legend_names={"k": "Name"})
    again = ps.parse(ps.to_json(spec)).spec
    assert again is not None and again.legend_names == {"k": "Name"}
    plain = ps.PlotSpec(kind="capacity_ce", experiments=[ps.ExperimentRef("EXP-0001")])
    assert "legend_names" not in ps.to_dict(plain)  # a spec without names serialises as before
    assert ps.recipe_key(spec) == ps.recipe_key(plain)  # a name is look, not recipe


# ------------------------------------------------------------------------------------------------------ 3. 1C status


def test_one_c_gap_names_what_is_missing() -> None:
    assert one_c_gap(OneC(1e-3, 100.0, 0.01, "composition")) == ""
    assert one_c_gap(OneC(None, None, 0.01, "none")) == "needs composition capacity in the dictionary"
    assert one_c_gap(OneC(None, 100.0, None, "composition")) == "needs active mass"
    assert one_c_gap(OneC(None, None, None, "none")) == "needs composition capacity in the dictionary and active mass"


def test_one_c_text_shows_the_current_and_its_source() -> None:
    assert one_c_text(OneC(2.89e-4, 100.0, 0.00289, "composition")) == "1C = 289 µA (dictionary)"
    assert one_c_text(OneC(1e-3, 100.0, 0.01, "user")) == "1C = 1 mA (typed capacity)"
    assert one_c_text(OneC(None, None, None, "none")) == ""


def test_the_c_rate_formats_are_disabled_with_the_reason_and_the_1c_is_shown_when_known() -> None:
    from kabal.ui.expanded_panel import CyclingControls
    from tests.test_section_cards import _Host

    class Host(_Host):
        infos: list = []  # noqa: RUF012

        def one_c_infos(self) -> list:
            return self.infos

    host = Host()
    host.infos = [("B22 · ZQ6", OneC(None, None, 0.01, "none"))]
    c = CyclingControls(host, lambda _k: None, lambda *_a: None)
    sel = c.current_format_select
    assert sorted(sel.disabled_options) == ["c_decimal", "c_fraction"]
    assert "needs composition capacity in the dictionary" in sel.description
    host.infos = [("B22 · ZQ6", OneC(None, 100.0, None, "composition"))]
    c.sync_current_format()
    assert "needs active mass" in sel.description
    host.infos = [("B22 · ZQ6", OneC(2.89e-4, 100.0, 0.00289, "composition"))]
    c.sync_current_format()
    assert sel.disabled_options == []
    sel.value = "c_fraction"
    assert host.current_format == "c_fraction"
    host.infos = [("B22 · ZQ6", OneC(None, None, 0.01, "none"))]  # 1C lost while C/n is chosen: back to the original label, never a silent fallback
    c.sync_current_format()
    assert host.current_format == "auto" and sel.value == "auto"
