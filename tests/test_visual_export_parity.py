"""Visual (round 1124 night): the Plotly camera button against the screen, one plot of each family.

For each plot: a screenshot of the plot as shown (``<name>_screen.png``) and the PNG the camera button downloads (``<name>_camera.png``,
4× the on-screen size since round 1123k) go to ``test-artifacts/export_parity/``. ``parity_values.txt`` gets one line per plot: the
on-screen size, the camera options, the PNG size, and two numbers measured with Pillow after the camera PNG is scaled down to the
screen size: the mean absolute difference of the pixels (0–255) and the share of pixels that differ by more than 40 in some channel.
The pairs are then compared by eye for the report. The checks here are only that the camera exists and saves a PNG of 4× the size.

Families: cycling (Experiment card), dQ/dV Separate (Analyze), XPS fit (step ③), XPS chemical states (Compare), XRD cascade ×5 with
√-scaled sticks (Compare), EIS DRT (workspace tab).
"""

# ruff: noqa: F811  (fixtures imported from the other visual test files)

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from playwright.sync_api import Locator, Page

from tests import visual_wait
from tests.test_visual_dqdv_branches import PLOT as DQDV_PLOT
from tests.test_visual_dqdv_branches import _fill
from tests.test_visual_dqdv_branches import server as dqdv_server  # noqa: F401
from tests.test_visual_drt import _compute_drt, _open_experiment, _open_ws, _ws_plot, drt_server  # noqa: F401
from tests.test_visual_overnight_a import _open_app
from tests.test_visual_xps import _until
from tests.test_visual_xps_1122c import _to_fit
from tests.test_visual_xps_1122g import g_server  # noqa: F401
from tests.test_visual_xps_chemical_states import _open_states, states_server  # noqa: F401
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _deep_text,
    configure_page,
    enforce_test_timeout,
)
from tests.test_visual_xrd_1119 import _to_compare_xrd
from tests.test_visual_xrd_refpanel import _pick_guide
from tests.test_visual_xrd_ux import ux_server  # noqa: F401

pytestmark = [pytest.mark.visual]

OUT = ARTIFACTS / "export_parity"
VALUES = OUT / "parity_values.txt"


def _png_size(data: bytes) -> tuple[int, int]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", data[16:24])


def _compare(screen: Path, camera: Path) -> tuple[float, float]:
    from PIL import Image, ImageChops

    a = Image.open(screen).convert("RGB")
    b = Image.open(camera).convert("RGB").resize(a.size, Image.Resampling.LANCZOS)
    diff = ImageChops.difference(a, b)
    px = list(diff.getdata())
    mean = sum(sum(p) for p in px) / (3 * len(px))
    share = sum(1 for p in px if max(p) > 40) / len(px)
    return mean, share


def _camera_pair(page: Page, plot: Locator, name: str) -> None:
    """Screenshot ``plot`` and save what its camera button downloads; append the numbers to ``parity_values.txt``."""
    OUT.mkdir(parents=True, exist_ok=True)
    plot.wait_for(state="visible", timeout=20000)
    plot.scroll_into_view_if_needed()
    visual_wait.idle(page)
    page.wait_for_timeout(500)
    size = plot.evaluate("gd => [gd._fullLayout.width, gd._fullLayout.height]")
    cfg = plot.evaluate("gd => gd._context.toImageButtonOptions || null")
    page.mouse.move(2, 2)
    page.wait_for_timeout(300)
    screen = OUT / f"{name}_screen.png"
    plot.screenshot(path=str(screen))
    plot.hover()
    page.wait_for_timeout(500)
    has = plot.evaluate("gd => [...gd.querySelectorAll('.modebar-btn')].some(b => /png/i.test(b.getAttribute('data-title') || ''))")
    if not has:
        with VALUES.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(f"{name}: no camera button in the mode bar (on screen {size})\n")
        pytest.fail(f"{name}: no camera button")
    with page.expect_download(timeout=60000) as info:
        plot.evaluate("gd => [...gd.querySelectorAll('.modebar-btn')].find(b => /png/i.test(b.getAttribute('data-title') || '')).click()")
    download = info.value
    camera = OUT / f"{name}_camera.png"
    download.save_as(str(camera))
    w, h = _png_size(camera.read_bytes())
    mean, share = _compare(screen, camera)
    with VALUES.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(f"{name}: on screen {size[0]} x {size[1]}; camera {cfg}; file {download.suggested_filename} {w} x {h}; "
                 f"mean |diff| {mean:.2f}; pixels differing > 40: {100 * share:.2f} %\n")  # fmt: skip
    assert (w, h) == (4 * round(size[0]), 4 * round(size[1])), (name, size, w, h)


def test_parity_cycling(page: Page, dqdv_server: str) -> None:
    _open_app(page, dqdv_server)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    _camera_pair(page, page.locator(".kabal-plot-card .js-plotly-plot").first, "cycling")


def test_parity_dqdv_separate(page: Page, dqdv_server: str) -> None:
    _open_app(page, dqdv_server)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=20000)
    visual_wait.idle(page)
    page.locator(".kabal-plot-card:has-text('dQ/dV') .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    page.locator(".kabal-branch-mode .bk-btn", has_text="Separate").first.click()
    visual_wait.idle(page)
    _fill(page, "kabal-branch-discharge", "1")
    _fill(page, "kabal-branch-charge", "2")
    page.wait_for_timeout(1000)
    _camera_pair(page, page.locator(DQDV_PLOT).first, "dqdv_separate")


def test_parity_xps_fit(page: Page, g_server: str) -> None:
    _to_fit(page, g_server, "B23_mixed_01", "O 1s")
    _until(page, lambda: "V5+" in _deep_text(page, ".kabal-xps-fit-table"), tries=100)
    _camera_pair(page, page.locator(".kabal-xps-card .js-plotly-plot").first, "xps_fit")


def test_parity_xps_chemical_states(page: Page, states_server: str) -> None:
    _open_states(page, states_server)
    _camera_pair(page, page.locator(".kabal-one-plot .js-plotly-plot").first, "xps_chemical_states")


def test_parity_xrd_cascade_x5_sqrt_sticks(page: Page, ux_server: str, tmp_path: Path) -> None:
    _to_compare_xrd(page, ux_server, "Cascade")
    files = []
    for name, body in (("Alpha_1124.csv", "d,I\n3.1356,100\n1.6375,8\n"), ("Beta_1124.csv", "d,I\n1.9201,100\n2.61,3\n")):
        p = tmp_path / name
        p.write_text(body, encoding="ascii")
        files.append(str(p))
    page.locator(".kabal-xrd-cmp-ref-file input[type=file]").first.set_input_files(files)
    page.wait_for_timeout(1500)
    visual_wait.idle(page)
    page.locator(".kabal-xrd-cmp-ref-add button").first.click()
    visual_wait.idle(page)
    for name in ("Alpha_1124", "Beta_1124"):
        page.get_by_text(name, exact=False).locator("visible=true").first.click()
        visual_wait.idle(page)
    page.locator(".kabal-xrd-refdisp-scale button", has_text="√").first.click()
    visual_wait.idle(page)
    for name in ("Alpha_1124", "Beta_1124"):
        _pick_guide(page, name)
    visual_wait.open_section(page, "kabal-xrd-cmp-sec-display")  # Display is folded by default
    box = page.locator(".kabal-xrd-yscale input:visible").first
    box.wait_for(state="visible", timeout=15000)
    box.fill("5")
    box.press("Enter")
    visual_wait.idle(page)
    page.wait_for_timeout(1000)
    _camera_pair(page, page.locator(".kabal-one-plot .js-plotly-plot").first, "xrd_cascade_x5_sqrt")


def test_parity_eis_drt(page: Page, drt_server: str) -> None:
    page.set_viewport_size({"width": 1700, "height": 1500})
    _open_experiment(page, drt_server)
    _open_ws(page, "drt")
    _compute_drt(page)
    _camera_pair(page, _ws_plot(page), "eis_drt")
