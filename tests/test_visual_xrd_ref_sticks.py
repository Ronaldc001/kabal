"""Visual (round 1123e): the reference sticks of the Compare cascade, shown and hidden.

A peak list ("Si_1123e") is uploaded and ticked. Shown: its sticks lie under the patterns with the name inside the frame (left-aligned,
small) and no right margin kept for it. "Reference sticks: Hide": no sticks, no lane name. Values are read from the Plotly figure in the
browser; screenshots ``test-artifacts/xrd1123e_sticks_shown.png`` and ``xrd1123e_sticks_hidden.png``; values in ``xrd1123e_values.txt``."""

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
  refs: gd.data.filter(t => t.meta && t.meta.kabal_ref).map(t => t.name),
  lanes: (gd.layout.annotations || []).filter(a => String(a.name || '').startsWith('kabal-phase-label'))
                                       .map(a => ({text: a.text, xref: a.xref, x: a.x, xanchor: a.xanchor})),
  margin_r: gd._fullLayout.margin.r,
  names: gd.data.map(t => t.name || ''),
})"""


def _figure(page: Page) -> dict:
    return page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(READ_JS)


def test_visual_reference_sticks_shown_and_hidden(page: Page, ux_server: str, tmp_path) -> None:
    lines: list[str] = []
    _to_compare_xrd(page, ux_server, "Cascade")
    p = tmp_path / "Si_1123e.csv"
    p.write_text("d,I\n3.1356,100\n1.9201,55\n1.6375,30\n", encoding="ascii")
    page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first.set_input_files([str(p)])
    page.wait_for_timeout(1500)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    visual_wait.idle(page)
    page.get_by_text("Si_1123e", exact=False).locator("visible=true").first.click()
    visual_wait.idle(page)
    shown: dict = {}
    for _ in range(40):
        shown = _figure(page)
        if shown["refs"]:
            break
        page.wait_for_timeout(250)
    lines.append(f"shown: {json.dumps(shown, ensure_ascii=False)}")
    page.mouse.move(5, 5)
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123e_sticks_shown.png"))
    assert shown["refs"] == ["Si_1123e"], shown
    assert (
        len(shown["lanes"]) == 1 and shown["lanes"][0]["xref"] == "x domain" and shown["lanes"][0]["xanchor"] == "left"
    ), shown
    assert shown["lanes"][0]["x"] < 0.05, shown  # inside the frame, at the left
    assert not [n for n in shown["names"] if "(measured)" in n or "(CIF)" in n], shown

    page.locator(".kabal-xrd-sticks button", has_text="Hide").first.click()
    visual_wait.idle(page)
    hidden: dict = {}
    for _ in range(40):
        hidden = _figure(page)
        if not hidden["refs"]:
            break
        page.wait_for_timeout(250)
    lines.append(f"hidden: {json.dumps(hidden, ensure_ascii=False)}")
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123e_sticks_hidden.png"))
    (ARTIFACTS / "xrd1123e_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert not hidden["refs"] and not hidden["lanes"], hidden
    assert hidden["margin_r"] <= shown["margin_r"], (shown, hidden)  # no margin was kept for the lane name
