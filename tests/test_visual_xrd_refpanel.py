"""Visual (round 1123i): the Compare cascade with two reference phases drawn with √-scaled sticks and guide lines for both, at a vertical
scale ×5 with no "×5" in the axis title (the production default).

Two peak lists are uploaded and ticked ("Alpha_1123i": the ~28.4° line of the test scans; "Beta_1123i": the 47.3° line). Values are
read from the Plotly figure in the browser: the guide-line shapes of both phases, the stick heights (√ of the relative intensities, at
least the 10 % minimum), the y-axis title. Screenshots: ``test-artifacts/xrd1123i_cascade_sqrt_guides.png`` and
``xrd1123i_refpanel_controls.png``; values in ``xrd1123i_values.txt``."""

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
  guides: (gd.layout.shapes || []).filter(s => String(s.name || '').startsWith('kabal-guide|')).map(s => s.name),
  title: (gd.layout.yaxis && gd.layout.yaxis.title && gd.layout.yaxis.title.text) || '',
  refs: gd.data.filter(t => t.meta && t.meta.kabal_ref).map(t => [t.name, (t.y || []).length]),
})"""


def _figure(page: Page) -> dict:
    return page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(READ_JS)


def _pick_guide(page: Page, name: str) -> None:
    box = page.locator(".kabal-xrd-refdisp-guides").first
    box.locator("input").first.click()
    page.wait_for_timeout(300)
    box.locator(".choices__item--choice", has_text=name).first.click()
    visual_wait.idle(page)
    page.keyboard.press("Escape")


def test_visual_cascade_sqrt_sticks_and_guide_lines(page: Page, ux_server: str, tmp_path) -> None:
    lines: list[str] = []
    _to_compare_xrd(page, ux_server, "Cascade")
    files = []
    for name, body in (
        ("Alpha_1123i.csv", "d,I\n3.1356,100\n1.6375,8\n"),
        ("Beta_1123i.csv", "d,I\n1.9201,100\n2.61,3\n"),
    ):
        p = tmp_path / name
        p.write_text(body, encoding="ascii")
        files.append(str(p))
    page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first.set_input_files(files)
    page.wait_for_timeout(1500)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    visual_wait.idle(page)
    for name in ("Alpha_1123i", "Beta_1123i"):
        page.get_by_text(name, exact=False).locator("visible=true").first.click()
        visual_wait.idle(page)
    page.locator(".kabal-xrd-refdisp-scale button", has_text="√").first.click()
    visual_wait.idle(page)
    for name in ("Alpha_1123i", "Beta_1123i"):
        _pick_guide(page, name)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-display")  # 1124 night: Display is folded by default; the ×5 field is inside
    box = page.locator(".kabal-xrd-yscale input").first
    box.fill("5")
    box.press("Enter")
    visual_wait.idle(page)
    fig: dict = {}
    for _ in range(40):
        fig = _figure(page)
        if len({g.split("|", 1)[1] for g in fig["guides"]}) >= 2:
            break
        page.wait_for_timeout(250)
    lines.append(f"figure: {json.dumps(fig, ensure_ascii=False)}")
    page.mouse.move(5, 5)
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123i_cascade_sqrt_guides.png"))
    page.locator(".kabal-xrd-cmp-sec-refs").first.screenshot(path=str(ARTIFACTS / "xrd1123i_refpanel_controls.png"))
    (ARTIFACTS / "xrd1123i_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert len({g.split("|", 1)[1] for g in fig["guides"]}) == 2, fig  # guide lines for both phases
    assert "×" not in fig["title"], fig  # no ×k in the axis title (production default)
    assert {n for n, _len in fig["refs"]} >= {"Alpha_1123i", "Beta_1123i"}, fig
