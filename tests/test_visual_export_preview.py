"""2026-11-20 at 1280 px: the Export dialog's live preview at the preset's aspect, its controls in points, and an SVG export that carries
the sizes the preview shows. Claims are read from the DOM and the downloaded file; screenshots go to ``test-artifacts/export_preview_*.png``
and the values read to ``export_preview_values.txt``."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_export_f3 import server  # noqa: F401  (fixture: a project with two rate series)
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]


def _preview(page: Page) -> dict:
    box = page.locator(".kabal-export-preview").first.evaluate("b => { const r = b.getBoundingClientRect(); return [r.width, r.height]; }")
    gd = page.locator(".kabal-export-preview .js-plotly-plot").first.evaluate(  # Playwright pierces the shadow roots
        """gd => { const fl = gd._fullLayout;
                   return {fig_w: fl.width, fig_h: fl.height, tick: fl.xaxis.tickfont.size, title: fl.xaxis.title.font.size,
                           shown_w: gd.getBoundingClientRect().width}; }"""
    )
    return {"box_w": box[0], "box_h": box[1], **gd}


def _set_float(page: Page, css: str, value: float) -> None:
    box = page.locator(f"{css} input").first
    box.fill(str(value))
    box.press("Enter")
    visual_wait.idle(page)
    page.wait_for_timeout(400)
    visual_wait.idle(page)


def test_visual_export_dialog_preview(page: Page, server: str, tmp_path: Path) -> None:
    lines: list[str] = []
    _open_app(page, server, (1280, 900))
    ARTIFACTS.mkdir(exist_ok=True)
    page.locator(".kabal-exp-row").first.locator("button").first.click()
    visual_wait.idle(page)
    page.locator(".kabal-canvas-container .js-plotly-plot").first.wait_for(state="visible", timeout=20000)
    visual_wait.idle(page)
    page.locator(".kabal-export-btn .bk-btn").first.click()
    page.locator(".kabal-export-preview .js-plotly-plot").first.wait_for(state="visible", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    for size, aspect in (("Single column", 4 / 3), ("Full slide", 16 / 9), ("Half slide", 4 / 3)):
        page.locator(".kabal-export-size select").first.select_option(label=size)
        visual_wait.idle(page)
        p = _preview(page)
        for _ in range(25):  # the new figure is drawn after the box is resized: wait (at most 5 s) for its aspect
            if abs(p["fig_w"] / p["fig_h"] - aspect) < 0.01:
                break
            page.wait_for_timeout(200)
            p = _preview(page)
        lines.append(f"{size}: {p}")
        assert abs(p["box_w"] / p["box_h"] - aspect) < 0.03, (size, p)
        assert abs(p["fig_w"] / p["fig_h"] - aspect) < 0.01, (size, p)  # the figure itself at the preset's real size and aspect
        assert p["shown_w"] <= p["box_w"] + 1, (size, p)  # scaled down into the box, not cut
        right = page.locator(".kabal-export-preview").first.evaluate("b => b.getBoundingClientRect().right")
        dialog_right = page.locator(".kabal-export-dialog").first.evaluate("d => d.getBoundingClientRect().right")
        assert right <= dialog_right, (size, right, dialog_right)  # the whole preview is inside the dialog
        page.locator(".kabal-export-dialog").first.screenshot(path=str(ARTIFACTS / f"export_preview_{size.replace(' ', '_').lower()}.png"))
    page.locator(".kabal-export-size select").first.select_option(label="Full slide")
    visual_wait.idle(page)
    before = _preview(page)
    _set_float(page, ".kabal-export-pt-tick", 18)
    _set_float(page, ".kabal-export-pt-axis_title", 20)
    after = _preview(page)
    lines.append(f"Full slide, tick 18 pt, axis titles 20 pt: before {before} after {after}")
    assert after["tick"] == pytest.approx(18 * 96 / 72, abs=0.01) and after["title"] == pytest.approx(20 * 96 / 72, abs=0.01), after
    page.locator(".kabal-export-dialog").first.screenshot(path=str(ARTIFACTS / "export_preview_full_slide_18pt.png"))
    page.screenshot(path=str(ARTIFACTS / "export_preview_page_1280.png"))
    with page.expect_download(timeout=30000) as dl:
        page.locator(".kabal-export-svg .bk-btn").first.click()
    svg = Path(dl.value.path()).read_text(encoding="utf-8")
    sizes = sorted({float(v) for v in re.findall(r"font-size:\s*([\d.]+)px", svg)})
    width = float(re.search(r'<svg[^>]*\swidth="([\d.]+)', svg).group(1))
    lines.append(f"SVG: width {width} px, font sizes {sizes}")
    assert width == pytest.approx(after["fig_w"], abs=1)
    assert any(abs(s - 24.0) < 0.01 for s in sizes) and any(abs(s - 26.667) < 0.01 for s in sizes), sizes  # 18 pt and 20 pt
    (ARTIFACTS / "export_preview_values.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
