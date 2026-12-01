"""Round 1123f: "Clean plots" mode, phase-marker legend equal to the plotted marker, no trace above the frame at ×k, the phase legend
above the frame.

Written in round 1123f, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123f_tonight.txt``)."""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from kabal.core import figure_template as ft
from kabal.ui import clean_plots as cp
from kabal.ui import xrd_plots as xp
from kabal.ui.app_style import apply_line_styles
from kabal.ui.figure_style import apply_template

STYLES = {"A": ("#1f77b4", "circle"), "B": ("#d62728", "triangle-up")}


def _trace(i: int = 0, peaks: tuple[float, ...] = (30.0, 40.0, 50.0)) -> xp.Trace:
    tt = np.linspace(20.0, 60.0, 2001)
    y = 0.05 + sum(np.exp(-((tt - p) ** 2) / 0.01) for p in peaks)
    return xp.Trace(f"scan {i}", tt, y / y.max(), None)


def _marks_ambiguous_first() -> list[xp.PeakMark]:
    """Phase A: its FIRST peak is ambiguous (hollow), its others filled: the case where the legend used to show the hollow symbol."""
    a, b = STYLES["A"], STYLES["B"]
    return [
        xp.PeakMark(
            30.0, [("A", a[0], a[1], True), ("B", b[0], b[1], True)], "shared", ambiguous=True, keys=["A", "B"]
        ),
        xp.PeakMark(40.0, [("A", a[0], a[1], False)], "A", keys=["A"]),
        xp.PeakMark(50.0, [("B", b[0], b[1], False)], "B", keys=["B"]),
    ]


def _identify(fig) -> list:
    return [t for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta]


def _legend_entries(fig) -> dict[str, object]:
    return {t.name: t for t in _identify(fig) if t.showlegend}


# --------------------------------------------------------------------------------------------------------------- Clean plots


def test_the_css_hides_every_editing_chrome_and_nothing_that_takes_space() -> None:
    for sel in (".modebar-container", ".kabal-legend-mode", ".js-placeholder"):
        assert f".js-plotly-plot.kabal-clean {sel}" in cp.CLEAN_CSS
    assert "display: none" in cp.CLEAN_CSS
    for word in (
        "width",
        "height",
        "margin",
        "padding",
    ):  # the plot keeps its size: nothing in the plot area is resized
        assert word not in cp.CLEAN_CSS


def test_the_preference_the_toggle_the_bridge_and_the_legend_edit_suspension() -> None:
    changes: list[bool] = []
    clean = cp.CleanPlots(False, on_change=changes.append)
    assert not clean.on and not clean.bridge.active and clean.menu_item() == cp.MENU_OFF
    clean.toggle.value = True
    assert clean.on and clean.bridge.active and changes == [True] and clean.menu_item() == cp.MENU_ON
    clean.set_editing(True)  # a legend is being edited: its chrome comes back, the preference stays
    assert clean.on and not clean.active and not clean.bridge.active
    clean.set_editing(False)
    assert clean.bridge.active
    clean.bridge.shortcut = "key:1"  # Ctrl+Shift+L
    assert not clean.on and not clean.toggle.value and changes == [True, False]
    assert cp.is_menu_item(cp.MENU_ON) and cp.is_menu_item(cp.MENU_OFF) and not cp.is_menu_item("Open Project")


@pytest.fixture
def session_file(tmp_path: Path):
    path = tmp_path / "session.json"
    old = os.environ.get("KABAL_SESSION_FILE")
    os.environ["KABAL_SESSION_FILE"] = str(path)
    yield path
    if old is not None:
        os.environ["KABAL_SESSION_FILE"] = old
    else:
        os.environ.pop("KABAL_SESSION_FILE", None)


def test_the_app_menu_the_top_bar_and_the_restart(session_file: Path, tmp_path: Path) -> None:
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.session import load_session_state
    from kabal.ui.app import KabalApp

    db_path = tmp_path / "clean.batdb"
    ProjectDatabase.create_new(db_path).close()
    app = KabalApp(initial_db_path=db_path)
    items = list(app._project_menu.items)
    assert items.index(cp.MENU_OFF) == items.index("Open Project") + 1  # next to New / Open project
    assert app.clean_plots.toggle in list(app.template.header[0].objects)  # the top bar
    assert app.clean_plots.bridge in list(app.template.sidebar.objects)
    app._project_menu.clicked = cp.MENU_OFF
    assert app.clean_plots.on and cp.MENU_ON in app._project_menu.items
    assert load_session_state(session_file).get(cp.SESSION_KEY) is True
    app.legend_mode.on_editing(True)  # "✎ Edit legend" on a plot
    assert not app.clean_plots.active
    app.legend_mode.on_editing(False)
    assert app.clean_plots.active
    if app.db:
        app.db.close()
    again = KabalApp(initial_db_path=db_path)  # remembered across restarts
    assert again.clean_plots.on and again.clean_plots.toggle.value is True


# ------------------------------------------------------------------------------------------------- legend marker = plotted marker


def test_the_legend_shows_exactly_the_plotted_marker() -> None:
    tr = _trace()
    tr.marks = _marks_ambiguous_first()
    fig = xp.build_cascade_figure([tr], normalised=True)
    entries = _legend_entries(fig)
    # 1123h: hollow marks are weak ones, with their own "(weak)" entry drawing the hollow symbol
    assert set(entries) == {"A", "B", "A (weak)", "B (weak)"}
    for name, entry in entries.items():
        color, symbol = STYLES[name.removesuffix(" (weak)")]
        symbol = f"{symbol}-open" if name.endswith("(weak)") else symbol
        assert entry.marker.symbol == symbol  # exactly the symbol plotted for that entry
        assert entry.marker.color == color and entry.marker.size == xp.MARK_SIZE
        assert entry.marker.line.color == color and entry.marker.line.width == xp.MARK_EDGE
    for t in _identify(fig):  # every marker trace draws ONE symbol (the legend copies a trace's symbol)
        assert isinstance(t.marker.symbol, str)
    plotted = {(t.meta["kabal_identify"], t.marker.symbol) for t in _identify(fig)}
    # a trace's meta names its phase ("A"); 1123h: its legend entry may be the phase's weak marks, "A (weak)"
    assert {(n.removesuffix(" (weak)"), e.marker.symbol) for n, e in entries.items()} <= plotted


def test_only_hollow_markers_give_a_hollow_legend_entry() -> None:
    tr = _trace()
    a = STYLES["A"]
    tr.marks = [xp.PeakMark(30.0, [("A", a[0], a[1], True)], "A", ambiguous=True, keys=["A"])]
    fig = xp.build_cascade_figure([tr], normalised=True)
    assert set(_legend_entries(fig)) == {"A (weak)"} and _legend_entries(fig)["A (weak)"].marker.symbol == "circle-open"


def test_the_template_and_the_export_keep_the_phase_markers() -> None:
    tr = _trace()
    tr.marks = _marks_ambiguous_first()
    fig = xp.build_cascade_figure([tr], normalised=True)
    before = {(t.name, t.marker.symbol, t.marker.color, t.marker.size, t.mode) for t in _identify(fig)}
    tpl = replace(
        ft.SCREEN_BASELINE, lines=replace(ft.SCREEN_BASELINE.lines, marker_symbol="square", curve_mode="lines")
    )
    apply_line_styles(fig, tpl, {})  # the app's restyle with a template that sets every curve's symbol and mode
    assert {(t.name, t.marker.symbol, t.marker.color, t.marker.size, t.mode) for t in _identify(fig)} == before
    exported = apply_template(fig, tpl)  # the export
    assert {(t.name, t.marker.symbol, t.marker.color, t.mode) for t in _identify(exported)} == {
        (n, s, c, m) for n, s, c, _z, m in before
    }
    assert exported.layout.legend.y >= 1.0 and exported.layout.legend.yanchor == "bottom"  # still above the frame


# ------------------------------------------------------------------------------------------------------ nothing above the frame


def test_no_trace_point_above_the_frame_at_x20() -> None:
    traces = [_trace(i) for i in range(4)]
    traces[-1].marks = [xp.PeakMark(30.0, [("A", "#1f77b4", "circle", False)], "A", keys=["A"])]
    for clip in (False, True):
        fig = xp.build_cascade_figure(traces, normalised=True, y_scale=20, clip_next=clip)
        _lo, hi = fig.layout.yaxis.range
        one = xp.build_cascade_figure(traces, normalised=True)
        assert hi == pytest.approx(one.layout.yaxis.range[1])  # the frame of ×1
        for t in fig.data:
            ys = [y for y in (t.y if t.y is not None else []) if y is not None]  # t.y may be a numpy array
            assert not ys or max(ys) <= hi + 1e-9, t.name  # traces and markers
        marks = _identify(fig)
        assert marks and max(marks[0].y) == pytest.approx(hi)  # 1123h: the cut peak's marker ON the frame's top edge
        assert all(t.cliponaxis is False for t in marks)  # drawn, not clipped away


def test_no_pattern_point_above_the_frame_in_the_ordered_stack_at_x20() -> None:
    items = [xp.OrderedPattern(_trace(i), 0.5 * i, f"D {i}", tick=f"D {i}.00 V") for i in range(4)]
    items[-1].trace.marks = [xp.PeakMark(30.0, [("A", "#1f77b4", "circle", False)], "A", keys=["A"])]
    fig = xp.build_soc_ordered_figure(items, None, y_scale=20, side_labels=False)
    _lo, hi = fig.layout.yaxis.range
    for t in fig.data:
        ys = [y for y in (t.y if t.y is not None else []) if y is not None]  # t.y may be a numpy array
        assert not ys or max(ys) <= hi + 1e-9, t.name


# ---------------------------------------------------------------------------------------------------- legend above the frame


def test_the_phase_legend_defaults_above_the_frame() -> None:
    tr = _trace()
    tr.marks = _marks_ambiguous_first()
    for fig in (
        xp.build_cascade_figure([tr], normalised=True),
        xp.build_pattern_figure([tr], legend_position="auto"),
        xp.build_soc_ordered_figure([xp.OrderedPattern(tr, 0.5, "D 0")], None, side_labels=False),
    ):
        lg = fig.layout.legend
        assert fig.layout.showlegend is True
        assert (
            lg.orientation == "h" and lg.yanchor == "bottom" and lg.y >= 1.0 and lg.x == 0.0
        )  # above the frame, no width taken
        assert fig.layout.margin.r <= 40 or fig.layout.margin.r == 190  # nothing added at the right for the legend
