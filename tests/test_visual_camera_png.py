"""Visual (round 1123k): the Plotly camera button saves the plot as shown on screen, as a PNG at 4× its on-screen size.

An XRD cascade (Compare) is opened; the camera ("Download plot as a png") of its mode bar is clicked and the download is read: its pixel
size must be 4 × the plot's on-screen size (``gd._fullLayout.width`` × ``height``), its file name the plot's own. The PNG is saved to
``test-artifacts/camera_cascade.png`` next to a screenshot of the plot on screen (``camera_cascade_screen.png``) to compare by eye;
values in ``camera_values.txt``."""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import struct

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


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", data[16:24])


def test_visual_the_camera_saves_the_plot_as_on_screen_at_4x(page: Page, ux_server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    _to_compare_xrd(page, ux_server, "Cascade")
    visual_wait.idle(page)
    plot = page.locator(".kabal-one-plot .js-plotly-plot").first
    plot.wait_for(state="visible", timeout=20000)
    size = plot.evaluate("gd => [gd._fullLayout.width, gd._fullLayout.height]")
    cfg = plot.evaluate("gd => gd._context.toImageButtonOptions")
    page.mouse.move(5, 5)
    plot.screenshot(path=str(ARTIFACTS / "camera_cascade_screen.png"))
    plot.hover()
    page.wait_for_timeout(500)
    titles = plot.evaluate("gd => [...gd.querySelectorAll('.modebar-btn')].map(b => b.getAttribute('data-title'))")
    (ARTIFACTS / "camera_titles.txt").write_text(repr(titles), encoding="utf-8")
    assert any("png" in (t or "").lower() for t in titles), titles
    with page.expect_download(timeout=60000) as info:
        plot.evaluate(
            "gd => [...gd.querySelectorAll('.modebar-btn')].find(b => /png/i.test(b.getAttribute('data-title') || '')).click()"
        )
    download = info.value
    target = ARTIFACTS / "camera_cascade.png"
    download.save_as(str(target))
    w, h = _png_size(target.read_bytes())
    (ARTIFACTS / "camera_values.txt").write_text(
        f"on screen {size[0]} x {size[1]}; config {cfg}; downloaded {download.suggested_filename} {w} x {h}\n",
        encoding="utf-8",
        newline="\n",
    )
    assert cfg["format"] == "png" and cfg["scale"] == 4 and cfg["width"] is None and cfg["height"] is None, cfg
    assert (w, h) == (4 * round(size[0]), 4 * round(size[1])), (size, w, h)
    assert download.suggested_filename.endswith(".png")
