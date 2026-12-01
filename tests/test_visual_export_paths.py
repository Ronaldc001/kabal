"""Visual: export quality without a browser on the server (2026-11-19; GitHub Codespaces before the browser is installed).

* The plot's camera button downloads a PNG at the active template's size and dpi (not the plot's size on screen).
* ⤓ Export with no Chrome / Edge / Chromium on the server: PNG and SVG are made in the user's browser (``Plotly.toImage``) at the
  template's size and dpi and downloaded directly; the dialog says which path was used; TIFF / PDF are unavailable.
The "no server browser" case is simulated in-process (the test server runs in this process). Saved: ``test-artifacts/
export_paths_dialog.png``, ``export_paths_browser.png`` / ``.svg``, ``export_paths_camera.png``; values in ``export_paths_values.txt``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.core import figure_template as ft
from kabal.core.png_dpi import png_pixel_size
from kabal.ui import export_browser as eb
from tests import visual_wait
from tests.test_visual_export_f3 import _open_experiment, server  # noqa: F401  (the synthetic project and its server)
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]
VALUES = ARTIFACTS / "export_paths_values.txt"


def _log(lines: list[str]) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    with VALUES.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def test_visual_camera_button_saves_the_plot_as_on_screen_at_4x(page: Page, server: str) -> None:  # noqa: F811
    """1123k (the user's request): the Plotly camera button saves the plot as on screen (width / height null), PNG, scale 4; the
    template's size and dpi belong to the ⤓ Export dialog. This test still expected the earlier template-size camera (2026-12-01)."""
    _open_experiment(page, server)
    plot = page.locator(".kabal-plot-card .js-plotly-plot").first
    plot.hover()
    btn = page.locator(".kabal-plot-card .modebar-btn[data-title^='Download']").first
    btn.wait_for(state="visible", timeout=10000)
    with page.expect_download(timeout=30000) as dl:
        btn.click()
    data = Path(dl.value.path()).read_bytes()
    (ARTIFACTS / "export_paths_camera.png").write_bytes(data)
    size = png_pixel_size(data)
    shown = plot.bounding_box()
    _log([f"camera: {dl.value.suggested_filename} {size} px (plot on screen {shown['width']:.0f} x {shown['height']:.0f} px)"])
    assert size[0] == pytest.approx(4 * shown["width"], abs=8), (size, shown)  # as on screen, 4x
    assert size[1] == pytest.approx(4 * shown["height"], abs=8), (size, shown)


def test_visual_export_without_a_server_browser_makes_png_and_svg_in_the_browser(
    page: Page, server: str, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setattr(eb, "server_browser", lambda: None)  # as on a server without Chrome / Edge / Chromium
    _open_experiment(page, server)
    page.locator(".kabal-export-btn .bk-btn").first.click()
    page.locator(".kabal-export-dialog").first.wait_for(state="visible", timeout=10000)
    visual_wait.idle(page)
    page.wait_for_timeout(300)
    text = " ".join(_deep_text(page, ".kabal-export-dialog").split())
    assert "No Chrome, Edge or Chromium" in text, text
    assert page.locator(".kabal-export-tiff .bk-btn").first.is_disabled() and page.locator(".kabal-export-pdf .bk-btn").first.is_disabled()
    page.screenshot(path=str(ARTIFACTS / "export_paths_dialog.png"))
    lines = [f"dialog: {text}"]

    with page.expect_download(timeout=30000) as dl:
        page.locator(".kabal-export-browser-png .bk-btn").first.click()
    png = Path(dl.value.path()).read_bytes()
    (ARTIFACTS / "export_paths_browser.png").write_bytes(png)
    want_w = ft.export_pixels(ft.SCREEN_BASELINE.figure.width_cm, ft.SCREEN_BASELINE.export.dpi)
    size = png_pixel_size(png)
    for _ in range(50):
        status = " ".join(_deep_text(page, ".kabal-export-status").split())
        if "browser" in status:
            break
        page.wait_for_timeout(100)
    lines.append(f"browser PNG: {dl.value.suggested_filename} {size} px (expected {want_w} px wide); status: {status}")
    assert dl.value.suggested_filename.endswith(".png") and size[0] == pytest.approx(want_w, abs=3), size
    assert "made in your browser" in status

    with page.expect_download(timeout=30000) as dl:
        page.locator(".kabal-export-browser-svg .bk-btn").first.click()
    svg = Path(dl.value.path()).read_text(encoding="utf-8")
    (ARTIFACTS / "export_paths_browser.svg").write_text(svg, encoding="utf-8")
    svg_w = float(re.search(r'<svg[^>]*\swidth="([\d.]+)', svg).group(1))
    lines.append(f"browser SVG: {dl.value.suggested_filename} width {svg_w} px (8.5 cm at 96 dpi = {ft.cm_to_px(8.5):.2f}); <text> {svg.count('<text')}")
    assert svg_w == round(ft.cm_to_px(ft.SCREEN_BASELINE.figure.width_cm)) and svg.count("<text") > 5
    _log(lines)
