"""Review 2026-11-14: Compare's series editor ("Series…" in Plot Options, or a legend click): one row per series (experiment × current,
never per cycle), grouped by experiment under display names; base colour, line and marker stored in the plot's look -> PlotSpec;
the cycles of a series are a light -> dark gradient of the series' base colour."""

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
    heads = [h.object for h in ed.rows_box.select(pn.pane.HTML) if "kabal-series-group" in str(h.object)]
    assert len(heads) == 2 and not any("EXP-" in h.split(">", 1)[1] for h in heads)  # display names, not ids
    assert "B21 · ZQ6" in heads[0] and "B22 · XCL08" in heads[1]


def test_colour_line_marker_go_into_the_look_and_the_plotspec(app: KabalApp) -> None:  # noqa: F811
    _compare(app, "Profile")
    cv = app.compare_view
    cv.series_editor.open()
    key, row = next(iter(cv.series_editor.rows.items()))
    row.colour.value = "#123456"
    row.line.value = "Dot"
    row.marker.value = "Square"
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

    row.reset.clicks += 1  # ↺: back to the plot's own colour and style
    look = app_style.view_look("compare", "profile")
    assert key not in look.colors and key not in look.styles
    assert row.line.value == "As built" and row.marker.value == "As built"


def test_legend_click_opens_the_editor_at_that_series(app: KabalApp) -> None:  # noqa: F811
    _compare(app, "Profile")
    cv = app.compare_view
    assert cv._legend_click.active is True
    key = next(iter(app_style.curve_keys(cv._one_plot_pane.object)))
    cv._legend_click.clicked_key = key
    cv._legend_click.clicks += 1
    ed = cv.series_editor
    assert ed.drawer.is_open
    focused = [k for k, r in ed.rows.items() if "kabal-series-focus" in r.panel.css_classes]
    assert focused == [key]
    ed.drawer.close()
    app.mode_switch.value = "Experiment"
    cv.series_editor.open()
    app.mode_switch.value = "Dashboard"
    assert not cv.series_editor.drawer.is_open  # it styles the Compare plot only
