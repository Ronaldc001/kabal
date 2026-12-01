"""Visual (round 1123c): the XRD Compare cascade in Reaction path order with "Vertical scale ×" = 5, on the user's own patterns
(``tests/data/local_xrd``, git-ignored; skipped without them; the states and potentials are typed by the fixture of
``test_visual_xrd_1120_labels``, not read from the files).

Checks read from the Plotly figure in the browser: every trace has a y label (the scan with no state reads "? V2S3 reagent"), the
bottom trace stays above the axis, no "×5" in the axis title by default (1123i: only with "Show vertical scale factor"), and the spacing does not change with the
factor. Screenshots: ``test-artifacts/xrd1123c_cascade_x1.png`` and ``xrd1123c_cascade_x5.png``; values in
``xrd1123c_stack_scale_values.txt``."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_1120_labels import TYPED, _to_compare, real_server  # noqa: F401  (fixture)

pytestmark = [pytest.mark.visual]

READ_JS = r"""gd => {
  const y = gd.layout.yaxis || {};
  const lines = gd.data.filter(t => String(t.mode || '').includes('lines'));
  return {range: y.range || null, tickvals: y.tickvals || null, ticktext: y.ticktext || null,
          bottom_min: lines.length ? Math.min(...lines[0].y) : null,
          title: (y.title && y.title.text) || '',
          notes: (((y.title && y.title.text) || '').match(/(?:^|\s)(×[0-9.]+)$/) || []).slice(1)};  // 1123i: only when shown
}"""


def _figure(page: Page) -> dict:
    return page.locator(".kabal-one-plot .js-plotly-plot").first.evaluate(READ_JS)


def _scale(page: Page, value: str) -> None:
    box = page.locator(".kabal-xrd-yscale input").first
    box.fill(value)
    box.press("Enter")
    visual_wait.idle(page)
    page.wait_for_timeout(700)  # the numeric fields are debounced
    visual_wait.idle(page)


def test_visual_cascade_vertical_scale_labels_and_padding(page: Page, real_server: str) -> None:  # noqa: F811
    lines = [TYPED]
    _to_compare(page, real_server, "Cascade")
    if page.locator(".kabal-xrd-scan-order select").first.input_value() != "Reaction path":
        page.locator(".kabal-xrd-scan-order select").first.select_option(label="Reaction path")
        visual_wait.idle(page)
    one = _figure(page)
    lines.append(f"x1: {json.dumps(one, ensure_ascii=False)}")
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123c_cascade_x1.png"))
    texts = [re.sub("<[^>]+>", "", t) for t in one["ticktext"]]
    assert len(texts) == 4 and all(texts) and "? V2S3 reagent" in texts, one
    assert one["bottom_min"] > one["range"][0], one  # the bottom trace is above the axis
    assert not one["notes"]

    visual_wait.open_section(page, "kabal-xrd-cmp-sec-display")  # "Vertical scale ×" is in Display, closed by default
    page.locator(".kabal-xrd-yscale input").first.wait_for(state="visible", timeout=10000)
    _scale(page, "5")
    page.wait_for_timeout(800)
    visual_wait.idle(page)
    five = _figure(page)
    lines.append(f"x5 (production default: no factor in the title): {json.dumps(five, ensure_ascii=False)}")
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123c_cascade_x5.png"))
    assert "×" not in five["title"] and not five["notes"], five  # 1123i: no ×k in the axis title by default
    page.locator(".kabal-xrd-show-scale input").first.check()
    visual_wait.idle(page)
    shown = {}
    for _ in range(40):
        shown = _figure(page)
        if shown["notes"]:
            break
        page.wait_for_timeout(250)
    lines.append(f"x5 with Show vertical scale factor: {json.dumps(shown, ensure_ascii=False)}")
    page.locator(".kabal-one-plot").first.screenshot(path=str(ARTIFACTS / "xrd1123i_cascade_x5_factor_shown.png"))
    (ARTIFACTS / "xrd1123c_stack_scale_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    assert shown["notes"] == ["×5"] and shown["title"].endswith(" ×5"), shown
    assert five["tickvals"] == pytest.approx(one["tickvals"]), (one, five)  # the spacing does not change
    assert five["bottom_min"] > five["range"][0], five
