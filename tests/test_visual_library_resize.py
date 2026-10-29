"""The Library panel has a draggable right border: the width changes, plots reflow after the drag, the width is remembered.

Claims come from the DOM and the Plotly figure of the running app; the screenshot goes to ``test-artifacts/library_resized.png``."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page

from tests import test_visual_xrd_ux as _ux
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _no_page_scroll,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_consolidation import _open_xrd_compare

ux_server = _ux.ux_server  # the fixture, re-exported so it applies here

pytestmark = [pytest.mark.visual]

_PANEL = ".kabal-lib-expanded"
_PLOT = ".kabal-compare-main-container .js-plotly-plot"
_PLOT_SIZE = """gd => ({box: gd.getBoundingClientRect().width, layout: gd._fullLayout ? gd._fullLayout.width : null})"""


def _panel_width(page: Page) -> float:
    return float(page.locator(_PANEL).first.bounding_box()["width"])


def _plot_size(page: Page) -> dict:
    return dict(page.locator(_PLOT).first.evaluate(_PLOT_SIZE))


def _drag_border_by(page: Page, dx: float) -> None:
    handle = page.locator(".kabal-lib-resizer")
    handle.wait_for(state="visible", timeout=10000)
    box = handle.bounding_box()
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx / 2, y, steps=4)
    page.mouse.move(x + dx, y, steps=4)
    page.mouse.up()


def _label_width(page: Page) -> float:
    return float(page.locator(".kabal-exp-row").first.bounding_box()["width"])


def test_visual_library_border_resizes_the_panel_reflows_plots_and_is_remembered(page: Page, ux_server: str) -> None:
    _open_xrd_compare(page, ux_server)
    w0, plot0, label0 = _panel_width(page), _plot_size(page), _label_width(page)
    _drag_border_by(page, 120)
    visual_wait.idle(page)
    page.wait_for_timeout(700)  # the plots are re-laid out a moment after the drag ends
    w1, plot1, label1 = _panel_width(page), _plot_size(page), _label_width(page)
    assert abs((w1 - w0) - 120) <= 3, (w0, w1)
    assert label1 > label0 + 60, (label0, label1)  # a long name has more room: no fixed truncation width
    assert abs(plot1["layout"] - plot1["box"]) <= 4, (plot0, plot1)  # the figure was laid out again for its box
    # limits: never narrower than 220 px, never wider than half the window
    _drag_border_by(page, 4000)
    visual_wait.idle(page)
    page.wait_for_timeout(700)
    half = page.evaluate("window.innerWidth") / 2
    assert abs(_panel_width(page) - half) <= 2, (_panel_width(page), half)
    plot2 = _plot_size(page)
    assert plot2["box"] < plot0["box"] - 40, (
        plot0,
        plot2,
    )  # at half the window the plot area is narrower than the plot was...
    assert abs(plot2["layout"] - plot2["box"]) <= 4, plot2  # ...and Plotly has re-laid the figure out for the new size
    page.screenshot(path=str(ARTIFACTS / "library_resized.png"), full_page=True)
    _drag_border_by(page, -4000)
    assert abs(_panel_width(page) - 220) <= 2, _panel_width(page)
    _drag_border_by(page, 320 - _panel_width(page))  # back to a width we can recognise
    saved = _panel_width(page)
    # remembered between reloads
    page.reload()
    page.wait_for_selector(_PANEL, timeout=15000)
    visual_wait.idle(page)
    assert abs(_panel_width(page) - saved) <= 3, (saved, _panel_width(page))
    _no_page_scroll(page)
