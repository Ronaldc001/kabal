"""Visual (round 1123b): dQ/dV with separate cycle selection for the charge and discharge branches.

The Experiment view's dQ/dV card is opened in Analyze; in the Cycles card "Separate" is chosen, Discharge = 1 and Charge = 2. The plot
must then draw exactly two curves, the discharge branch of cycle 1 (dashed) and the charge branch of cycle 2 (solid), each with its own
legend entry, and the Direction card is hidden (the two fields decide the branches).

Saved images (``test-artifacts/``): ``dqdv_branches_separate.png`` (the whole Analyze view) and ``dqdv_branches_separate_plot.png``
(the plot); ``dqdv_branches_values.txt`` lists the values read from the Plotly figure in the browser.
"""

from __future__ import annotations

import re
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_overnight_a import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _project,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

PLOT = ".kabal-expanded-plot-area .js-plotly-plot"

#: the curves of the plot shown: legend names, and (cycle, direction, dash) of every drawn line read from its hover data
READ_FIGURE_JS = """
gd => ({
  legend: gd.data.filter(t => t.showlegend !== false && t.name).map(t => t.name),
  curves: gd.data.filter(t => t.customdata && t.customdata.length && t.customdata[0].length >= 4 && String(t.mode || '').includes('lines'))
                 .map(t => [String(t.customdata[0][1]), String(t.customdata[0][2]), (t.line && t.line.dash) || 'solid']),
  showlegend: gd.layout.showlegend !== false,
})
"""


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    srv, url = _serve(_project(tmp_path, "branches.batdb"))
    try:
        yield url
    finally:
        _stop(srv)


def _fill(page: Page, css: str, text: str) -> None:
    box = page.locator(f".{css} input").first
    box.fill(text)
    box.press("Enter")
    visual_wait.idle(page)


def _figure(page: Page) -> dict[str, Any]:
    return page.locator(PLOT).first.evaluate(READ_FIGURE_JS)


def test_visual_dqdv_separate_branches_discharge_1_and_charge_2(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    lines: list[str] = []
    _open_app(page, server)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    page.locator(".kabal-plot-card:has-text('dQ/dV') .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    page.locator(PLOT).first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    before = _figure(page)
    lines.append(f"same for both: {before}")
    assert {d for _c, d, _dash in before["curves"]} == {"charge", "discharge"}  # Direction Both: both branches of every cycle

    page.locator(".kabal-branch-mode .bk-btn", has_text="Separate").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-branch-charge input").first.wait_for(state="visible", timeout=10000)
    assert not page.locator(".kabal-sec-direction").first.is_visible()  # the two fields decide the branches
    _fill(page, "kabal-branch-discharge", "1")
    _fill(page, "kabal-branch-charge", "2")

    fig: dict[str, Any] = {}
    for _ in range(60):  # the redraw is a busy task: read until the two branches are the only curves
        fig = _figure(page)
        if sorted((c, d) for c, d, _dash in fig["curves"]) == [("1", "discharge"), ("2", "charge")]:
            break
        page.wait_for_timeout(250)
    visual_wait.idle(page)
    page.mouse.move(5, 5)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ARTIFACTS / "dqdv_branches_separate.png"))
    page.locator(PLOT).first.screenshot(path=str(ARTIFACTS / "dqdv_branches_separate_plot.png"))
    lines.append(f"separate (discharge 1, charge 2): {fig}")
    summary = re.sub(r"\s+", " ", page.locator(".kabal-sec-cycles").first.inner_text())
    lines.append(f"cycles card: {summary}")
    (ARTIFACTS / "dqdv_branches_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    assert sorted((c, d) for c, d, _dash in fig["curves"]) == [("1", "discharge"), ("2", "charge")]
    assert {(c, d): dash for c, d, dash in fig["curves"]} == {("1", "discharge"): "dash", ("2", "charge"): "solid"}
    assert fig["showlegend"] and sorted(fig["legend"]) == ["Cycle 1 · discharge", "Cycle 2 · charge"]
