"""Review 2026-11-14: Compare's series editor ("Series…" in Plot Options, or the ✎ icon next to the legend title): one row per series (experiment × current,
never per cycle), grouped by experiment under display names; base colour, line and marker stored in the plot's look -> PlotSpec;
the cycles of a series are a light -> dark gradient of the series' base colour unless "Shade cycles" is off.

Review 2026-11-15: the editor and the Style panel's curve list are ONE table (``ui/series_table.SeriesTable``); labels never show
markup; the swatch of a series is its base colour (the currents of one experiment go light -> dark), never its first cycle's shade."""

from __future__ import annotations

import panel as pn
import pytest

from kabal.core import plot_look as pl
from kabal.ui import app_style
from kabal.ui.app import KabalApp
from tests.test_style_panel import _clean_style, app  # noqa: F401 - the fixtures


def _compare(app: KabalApp, plot: str = "Profile") -> None:  # noqa: F811
    app.sidebar.set_comparison(["EXP-0001", "EXP-0002"])
    app.mode_switch.value = "Compare"
    cv = app.compare_view
    if cv.active_one_plot_type != plot:
        cv._one_plot_selector.value = plot
    cv.refresh()


def _data(fig, key):
    return [t for t in fig.data if isinstance(t.meta, dict) and t.meta.get("kabal_key") == key and "kabal_cycle" in t.meta]


@pytest.mark.parametrize("plot", ["Profile", "dQ/dV", "Capacity & CE", "Retention"])
def test_one_row_per_series_grouped_by_experiment(app: KabalApp, plot: str) -> None:  # noqa: F811
    _compare(app, plot)
    cv = app.compare_view
    assert cv._series_btn.visible is not False and cv._color_by_box.visible
    cv._series_btn.clicks += 1
    ed = cv.series_editor
    assert ed.drawer.is_open
    # two experiments with one current and two cycles each: ONE row each, never one per cycle
    assert len(ed.rows) == 2, list(ed.rows)
    heads = [h.object for h in ed.table.body.select(pn.pane.HTML) if "kabal-series-group" in str(h.object)]
    assert len(heads) == 2 and not any("EXP-" in h.split(">", 1)[1] for h in heads)  # display names, not ids
    assert "B21 · ZQ6" in heads[0] and "B22 · XCL08" in heads[1]  # a name read from the file is not a display name (2026-11-19)


def test_colour_line_marker_go_into_the_look_and_the_plotspec(app: KabalApp) -> None:  # noqa: F811
    _compare(app, "Profile")
    cv = app.compare_view
    cv.series_editor.open()
    key, row = next(iter(cv.series_editor.rows.items()))
    row["colour"].value = "#123456"
    row["line"].value = "Dot"
    row["marker"].value = "Square"
    look = app_style.view_look("compare", "profile")
    assert look.colors == {key: "#123456"}
    assert look.styles == {key: {"dash": "dot", "dash_discharge": "dot", "mode": "lines+markers", "symbol": "square"}}
    spec = cv.to_plot_spec("profile", with_provenance=False)
    assert spec.curve_colors == {key: "#123456"} and spec.curve_styles[key]["symbol"] == "square"

    styled = app_style.styled_copy(cv._one_plot_pane.object, app_style.active_style(), None, look)
    mine = _data(styled, key)
    n = mine[0].meta["kabal_cycle"][1]
    assert n == 2  # two cycles: two shades of the chosen colour, lightest first
    by_cycle = {int(t.customdata[0][1]): t for t in mine}
    assert by_cycle[1].line.color.upper() == pl.shades("#123456", 2)[0].upper()
    assert by_cycle[2].line.color.upper() == pl.shades("#123456", 2)[1].upper()
    assert all(t.line.dash == "dot" and t.marker.symbol == "square" and "markers" in t.mode for t in mine)
    other = next(k for k in cv.series_editor.rows if k != key)
    assert all(t.line.dash != "dot" for t in _data(styled, other))  # the other series is untouched

    cv.series_editor.reset_all.clicks += 1  # Reset this plot: back to the plot's own colours and styles
    assert app_style.view_look("compare", "profile").is_empty()
    row = cv.series_editor.rows[key]
    assert row["line"].value == "As built" and row["marker"].value == "As built"


def test_series_button_opens_the_editor(app: KabalApp) -> None:  # noqa: F811
    """2026-11-21 (second round): no ✎ icon beside the legend (it duplicated "✎ Edit legend"); "Series…" opens the editor."""
    _compare(app, "Profile")
    cv = app.compare_view
    assert not hasattr(cv, "_legend_edit")
    cv._series_btn.clicks += 1
    ed = cv.series_editor
    assert ed.drawer.is_open
    assert not [k for k, r in ed.rows.items() if "kabal-series-focus" in r["panel"].css_classes]
    ed.drawer.close()
    app.mode_switch.value = "Experiment"
    cv.series_editor.open()
    app.mode_switch.value = "Dashboard"
    assert not cv.series_editor.drawer.is_open  # it styles the Compare plot only


def _colours(fig, key):
    return {int(t.customdata[0][1]): t.line.color.upper() for t in _data(fig, key)}


def test_shade_cycles_on_by_default_off_draws_the_base_colour(app: KabalApp) -> None:  # noqa: F811
    _compare(app, "Profile")
    cv = app.compare_view
    ed = cv.series_editor
    ed.open()
    assert ed.shade.visible and ed.shade.value is True  # two cycles per series: shaded by default
    key, row = next(iter(ed.rows.items()))
    built = cv._one_plot_pane.object
    base = row["colour"].value.upper()
    shaded = _colours(app_style.styled_copy(built, app_style.active_style(), None, app_style.view_look("compare", "profile")), key)
    assert shaded[1] != shaded[2] and shaded[2] == pl.shades(base, 2)[1].upper()

    ed.shade.value = False
    look = app_style.view_look("compare", "profile")
    assert look.styles == {pl.ALL_CURVES: {pl.SHADE_CYCLES: False}}
    spec = cv.to_plot_spec("profile", with_provenance=False)
    assert spec.curve_styles == {"*": {"shade_cycles": False}}  # stored in the PlotSpec
    flat = _colours(app_style.styled_copy(built, app_style.active_style(), None, look), key)
    assert flat == {1: base, 2: base}  # every cycle in the series' base colour

    row["colour"].value = "#123456"  # a picked colour is used as is for every cycle
    flat = _colours(app_style.styled_copy(built, app_style.active_style(), None, app_style.view_look("compare", "profile")), key)
    assert flat == {1: "#123456", 2: "#123456"}

    ed.refresh()  # the checkbox follows the stored look
    assert ed.shade.value is False
    ed.reset_all.clicks += 1  # Reset this plot also brings the gradient back
    assert ed.shade.value is True and app_style.view_look("compare", "profile").is_empty()


def test_shade_cycles_is_hidden_when_no_series_has_two_cycles(app: KabalApp) -> None:  # noqa: F811
    _compare(app, "Capacity & CE")
    ed = app.compare_view.series_editor
    ed.open()
    assert ed.rows and not ed.shade.visible


def test_shade_flag_is_a_clean_line_style_field() -> None:
    assert pl.clean_line_style({"shade_cycles": False}) == {"shade_cycles": False}
    assert pl.clean_line_style({"shade_cycles": "no"}) == {}
    assert pl.line_style_text({"shade_cycles": False}) == "cycles not shaded"


# ---------------------------------------------------------------------------------------------------------- review 2026-11-15


def _multi_current_figure():
    """Cell A and B, two currents each (1 µA cycles 1-2, 5 µA cycles 3-4), coloured experiment × current."""
    from kabal.ui import compare_colors
    from kabal.ui.plot_style import build_profile_figure
    from tests.test_compare_colors import INFO, STEPS, _trace

    traces = [_trace(e, c, d) for e in ("A", "B") for c in (1, 2, 3, 4) for d in ("charge", "discharge")]
    fig = build_profile_figure(traces=traces, is_single_exp=False, comparison_info=INFO)
    return compare_colors.recolour(fig, "profile", "experiment_current", STEPS, order=["A", "B"], names={"A": "Cell A", "B": "Cell B"})


def _luminance(hex_colour: str) -> float:
    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_the_currents_of_one_experiment_go_light_to_dark_in_the_table() -> None:
    """The bug: every current of an experiment showed its first cycle's shade (nearly white), so they all looked alike."""
    from kabal.ui import series_table as st

    fig = _multi_current_figure()
    model = st.build_model(fig, app_style.PlotLook(), app_style.curve_entries(fig))
    groups = {g.key: g for g in model.groups}
    assert set(groups) == {"A", "B"} and all(g.colour for g in groups.values())  # a header swatch each: the experiment's colour
    for g in groups.values():
        rows = [r for r in g.rows if "post-rate" not in r.label]
        assert [r.label for r in rows] == ["1 µA", "5 µA"]
        lum = [_luminance(r.colour) for r in rows]
        assert lum[0] > lum[1] + 30, (g.key, [r.colour for r in rows])  # light -> dark, clearly apart
        assert len({r.colour for r in rows}) == len(rows)
        # the swatch is the series' base colour, not the shade of its first cycle
        first = next(t for t in fig.data if isinstance(t.meta, dict) and t.meta.get("kabal_key") == rows[0].key and "kabal_cycle" in t.meta)
        assert rows[0].colour.upper() == first.meta["kabal_series"].upper() != first.line.color.upper()
    assert model.shade_visible  # two cycles per current


def test_a_picked_experiment_colour_reshades_its_currents_in_the_table() -> None:
    from kabal.ui import series_table as st

    fig = _multi_current_figure()
    look = app_style.PlotLook.of({"A": "#123456"})
    model = st.build_model(fig, look, app_style.curve_entries(fig))
    a = next(g for g in model.groups if g.key == "A")
    assert a.colour == "#123456"
    assert [r.colour.upper() for r in a.rows if "post" not in r.label] == [c.upper() for c in pl.shades("#123456", 2)]


def test_labels_never_show_markup() -> None:
    import plotly.graph_objects as go

    from kabal.ui.plot_style import format_plot_legend_name

    name = "PROJA-3_100Dips10G_PelletSE_1M_rate"
    wrapped = format_plot_legend_name(name)
    assert "<br>" in wrapped
    assert app_style.plain_text(wrapped) == name
    assert app_style.plain_text("Cell&nbsp;A<br>2 µA") == "Cell A 2 µA"
    assert app_style.plain_text("B21 · <br>ZQ6") == "B21 · ZQ6"
    fig = go.Figure(go.Scatter(x=[1, 2], y=[1, 2], name=wrapped, legendgroup="exp_A"))
    (entry,) = app_style.curve_entries(fig)
    assert "<" not in entry.label and entry.label == name


def test_an_experiment_legend_entry_is_not_listed_again_above_the_groups() -> None:
    """The duplicate experiment-level colour bars: the builder's legend entry of an experiment (keyed by its group) is its header swatch."""
    import plotly.graph_objects as go

    from kabal.ui import series_table as st

    fig = go.Figure([
        go.Scatter(x=[None], y=[None], name="Cell A", legendgroup="A", line={"color": "#0072B2"}),
        go.Scatter(x=[1, 2], y=[1, 2], legendgroup="A", line={"color": "#9EC9E2"},
                   meta={"kabal_key": "A@1 µA", "kabal_group": "A", "kabal_label": "1 µA", "kabal_group_label": "Cell A",
                         "kabal_shade": [0, 2], "kabal_base": "#0072B2"}),
        go.Scatter(x=[1, 2], y=[2, 3], legendgroup="A", line={"color": "#00476E"},
                   meta={"kabal_key": "A@5 µA", "kabal_group": "A", "kabal_label": "5 µA", "kabal_group_label": "Cell A",
                         "kabal_shade": [1, 2], "kabal_base": "#0072B2"}),
    ])  # fmt: skip
    model = st.build_model(fig, app_style.PlotLook(), app_style.curve_entries(fig))
    assert [g.key for g in model.groups] == ["A"]
    assert [r.key for r in model.groups[0].rows] == ["A@1 µA", "A@5 µA"]
    assert model.groups[0].colour == "#0072b2"


def test_the_style_panel_and_the_series_editor_use_one_table(app: KabalApp) -> None:  # noqa: F811
    from kabal.ui.series_table import SeriesTable

    _compare(app, "Profile")
    cv = app.compare_view
    cv.series_editor.open()
    sp = app.style_panel
    sp.open()
    sp.curves_btn.clicks += 1
    sp.plot_select.value = "profile"
    assert isinstance(sp.table, SeriesTable) and isinstance(cv.series_editor.table, SeriesTable)
    assert list(sp.table.rows) == list(cv.series_editor.rows)  # the same series, in the same order
    key = next(iter(sp.table.rows))
    sp.table.rows[key]["line"].value = "Dot"  # a change in one shows in the other
    cv.series_editor.refresh()
    assert cv.series_editor.rows[key]["line"].value == "Dot"
    assert sp.table.shade.visible and cv.series_editor.shade.visible
    sp.table.reset.clicks += 1
    assert app_style.view_look("compare", "profile").is_empty()
    app_style.clear_view_looks()
