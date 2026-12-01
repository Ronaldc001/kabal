"""Visual (round 1123d): two reference phases identified on the Compare cascade, both drawn.

Two peak lists are uploaded and ticked: "Alpha_1123d" (the ~28.4° line of the test scans) and "Beta_1123d" (their 47.3° line).
"Identify peaks" on: the figure must carry markers of BOTH phases (before 1123d only one was drawn when the other's score fell under the
threshold), one legend entry per phase, no "?" by default in Compare; hiding Alpha with its toggle leaves Beta. Values are read from the
Plotly figure in the browser; screenshots: ``test-artifacts/xrd1123d_two_phases_cascade.png`` (the plot),
``xrd1123d_identify_controls.png`` (the toggles) and ``xrd1123d_alpha_hidden.png``; values in ``xrd1123d_values.txt``."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_1119 import _to_compare_xrd
from tests.test_visual_xrd_ux import ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]

READ_JS = """gd => ({
  marks: gd.data.filter(t => t.meta && t.meta.kabal_identify).map(t => [t.meta.kabal_identify, (t.x || []).length, t.showlegend !== false]),
  showlegend: gd.layout.showlegend === true,
})"""


def _figure(page: Page) -> dict:
    return page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(READ_JS)


def test_visual_two_phases_on_the_cascade(page: Page, ux_server: str, tmp_path) -> None:
    lines: list[str] = []
    _to_compare_xrd(page, ux_server, "Cascade")
    files = []
    for name, body in (
        ("Alpha_1123d.csv", "d,I\n3.1356,100\n1.6375,30\n"),
        ("Beta_1123d.csv", "d,I\n1.9201,100\n4.05,40\n"),
    ):
        p = tmp_path / name
        p.write_text(body, encoding="ascii")
        files.append(str(p))
    page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first.set_input_files(files)
    page.wait_for_timeout(1500)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    visual_wait.idle(page)
    for name in ("Alpha_1123d", "Beta_1123d"):
        page.get_by_text(name, exact=False).locator("visible=true").first.click()
        visual_wait.idle(page)
    toggle = page.locator(".kabal-xrd-id-toggle input").first
    toggle.scroll_into_view_if_needed()
    toggle.check()
    visual_wait.idle(page)
    fig: dict = {}
    for _ in range(40):
        fig = _figure(page)
        if {m[0] for m in fig["marks"]} >= {"Alpha_1123d", "Beta_1123d"}:
            break
        page.wait_for_timeout(250)
    lines.append(f"both shown: {json.dumps(fig)}")
    page.mouse.move(5, 5)
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123d_two_phases_cascade.png"))
    page.locator(".kabal-xrd-id-phase-toggles").first.scroll_into_view_if_needed()
    # round 1128: Identify peaks lives under the plot (the side-panel section is gone)
    page.locator(".kabal-xrd-cmp-below").first.screenshot(path=str(ARTIFACTS / "xrd1123d_identify_controls.png"))
    names = {m[0] for m in fig["marks"]}
    assert {"Alpha_1123d", "Beta_1123d"} <= names, fig
    assert "?" not in names, fig  # "Show unidentified peaks (?)" is off by default in Compare
    listed = [m[0] for m in fig["marks"] if m[2]]
    assert sorted(listed) == ["Alpha_1123d", "Beta_1123d"] and fig["showlegend"], fig  # one legend entry per phase

    page.locator(".kabal-xrd-id-phase-toggle").filter(has_text="Alpha_1123d").locator("input").first.uncheck()
    visual_wait.idle(page)
    hidden: dict = {}
    for _ in range(40):
        hidden = _figure(page)
        if "Alpha_1123d" not in {m[0] for m in hidden["marks"]}:
            break
        page.wait_for_timeout(250)
    lines.append(f"Alpha hidden: {json.dumps(hidden)}")
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123d_alpha_hidden.png"))
    (ARTIFACTS / "xrd1123d_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert {m[0] for m in hidden["marks"]} == {"Beta_1123d"}, hidden
