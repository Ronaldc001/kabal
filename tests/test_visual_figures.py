"""Phase 8d step F1 visual tests: the style-template editor (an overlay since 2026-11-10) in a real browser at 1280 px.

Every claim is read from the DOM / the drawn SVG; screenshots go to ``test-artifacts/`` (figures_styles_kabal_screen_1280.png,
figures_styles_new_text_1280.png, figures_styles_lines_1280.png, figures_styles_size_1280.png, figures_styles_slide_1280.png).
"""

from __future__ import annotations

import _thread
import contextlib
import re
import socket
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import panel as pn
import pytest
from playwright.sync_api import Page

from kabal.core import figure_template as ft
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.evolution_fixtures import create_evolution_experiment
from tests.visual_wait import interrupt_limit as _interrupt_limit

pytestmark = [pytest.mark.visual]

ARTIFACTS = Path("test-artifacts")
SIZE = (1280, 800)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout(request: pytest.FixtureRequest) -> Generator[None, None, None]:
    timer = threading.Timer(_interrupt_limit(request), lambda: _thread.interrupt_main())  # after pytest-timeout (2026-12-01)
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


@pytest.fixture(autouse=True)
def configure_page(page: Page) -> None:
    page.set_default_timeout(10000)
    page.set_default_navigation_timeout(10000)
    visual_wait.install(page)


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    db_file = tmp_path / "figures.batdb"
    db = ProjectDatabase.create_new(db_file)
    create_evolution_experiment(CatalogManager(db), "EXP-A", "Cell A")
    db.set_meta("last_viewed_experiment_id", "EXP-A")
    db.close()
    port = _free_port()
    srv: Any = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        with contextlib.suppress(Exception):
            srv.stop()
            if hasattr(srv, "join"):
                srv.join(timeout=3.0)


def _open_figures(page: Page, url: str) -> None:
    page.set_viewport_size({"width": SIZE[0], "height": SIZE[1]})
    page.goto(url, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    visual_wait.idle(page, start_timeout_ms=1000)
    visual_wait.assert_viewport(page, *SIZE)
    page.locator(".kabal-style-tab-btn .bk-btn").first.click()  # the STYLE tab, then "Edit templates…" (review 2026-11-10)
    visual_wait.idle(page)
    page.locator(".kabal-style-edit-templates .bk-btn").first.click()
    page.wait_for_selector(".kabal-figures-view", timeout=10000)
    page.wait_for_selector(".kabal-figures-sample .js-plotly-plot", timeout=10000)
    visual_wait.idle(page)


def _shot(page: Page, name: str) -> Path:
    ARTIFACTS.mkdir(exist_ok=True)
    path = ARTIFACTS / name
    page.screenshot(path=str(path))
    return path


def _plots(page: Page) -> int:
    return page.locator(".kabal-figures-sample .js-plotly-plot").count()


def _xtitle_font_px(page: Page, plot: int = 0) -> float:
    style = page.locator(".kabal-figures-sample .js-plotly-plot").nth(plot).locator(".xtitle").first.get_attribute("style") or ""
    m = re.search(r"font-size:\s*([\d.]+)px", style)
    assert m, style
    return float(m.group(1))


def _button(page: Page, label: str) -> Any:
    return page.locator(f".kabal-figures-view button:text-is('{label}')").first


def _number(page: Page, label: str) -> Any:
    return page.locator(f".kabal-figures-view .bk-input-group:has-text('{label}') input").first


def _tab(page: Page, label: str) -> None:
    page.locator(f".kabal-figures-tabs .bk-tab:text-is('{label}')").first.click()
    visual_wait.idle(page)


def _list_labels(page: Page) -> list[str]:
    return [t.strip() for t in page.locator(".kabal-figures-list option").all_text_contents()]


def _commit(page: Page, label: str, value: str) -> None:
    box = _number(page, label)
    box.fill(value)
    box.press("Enter")
    visual_wait.idle(page)


def _box(page: Page, selector: str) -> dict[str, float]:
    b = page.locator(selector).first.bounding_box()
    assert b is not None, selector
    return b


def test_styles_area_opens_with_the_five_builtins_and_four_previews(page: Page, server: str) -> None:
    _open_figures(page, server)
    labels = page.locator(".kabal-mode-switcher button").all_text_contents()
    assert [x.strip() for x in labels] == ["Experiment", "Compare", "Dashboard"], labels  # the editor is an overlay, not a mode
    sheet = page.locator(".kabal-drawer-sheet-templates").first.bounding_box()
    assert sheet is not None and sheet["width"] >= 0.85 * SIZE[0], sheet  # a large overlay over the view
    assert _list_labels(page) == [
        "★ Kabal (screen)  · built in", "Single column (8.5 cm)  · built in", "Double column (17.5 cm)  · built in",
        "Slide 16:9  · built in", "Origin-like  · built in",
    ]  # fmt: skip
    assert _plots(page) == 4
    caption = page.locator(".kabal-figures-caption").first.inner_text()
    assert caption.startswith("Kabal (screen)") and "8.50 cm wide, 4:3" in caption and "shown at 84 % of real size" in caption
    # the drawn SVGs: axis titles are <text>, no raster images, the template's font
    prof = page.locator(".kabal-figures-sample .js-plotly-plot").first
    assert "Specific capacity" in (prof.locator(".xtitle").first.text_content() or "")
    assert prof.locator("image").count() == 0
    assert "Arial" in (prof.locator(".xtitle").first.get_attribute("style") or "")
    # nothing sticks out of the 1280 px page, and the three columns sit side by side without overlapping
    overflow = page.evaluate("() => document.scrollingElement.scrollWidth - document.scrollingElement.clientWidth")
    assert overflow <= 1, overflow
    left, middle, right = (_box(page, s) for s in (".kabal-figures-list", ".kabal-figures-name", ".kabal-figures-card"))
    assert left["x"] + left["width"] <= middle["x"] + 1 and middle["x"] + middle["width"] <= right["x"] + 1
    cards = page.locator(".kabal-figures-card")
    assert cards.count() == 4
    for i in range(4):
        b = cards.nth(i).bounding_box()
        assert b is not None and b["x"] + b["width"] <= SIZE[0] + 1, (i, b)
    # a built-in is read-only in the page
    assert page.locator(".kabal-figures-name input").first.is_disabled()
    assert _button(page, "Delete").is_disabled()
    _shot(page, "figures_styles_kabal_screen_1280.png")


def test_a_new_template_is_edited_and_the_preview_follows(page: Page, server: str) -> None:
    _open_figures(page, server)
    before = _xtitle_font_px(page)
    _button(page, "New").click()
    visual_wait.idle(page)
    assert _list_labels(page)[-1] == "New template"
    assert "Created" in page.locator(".kabal-figures-notice").first.inner_text()
    assert not page.locator(".kabal-figures-name input").first.is_disabled()
    _tab(page, "Text")
    _commit(page, "Axis title (pt)", "20")
    after = _xtitle_font_px(page)
    scale = 270 / ft.cm_to_px(8.5)
    assert before == pytest.approx(ft.pt_to_px(12) * scale, abs=0.1)
    assert after == pytest.approx(ft.pt_to_px(20) * scale, abs=0.1), (before, after)
    _shot(page, "figures_styles_new_text_1280.png")
    # an out-of-range value is refused with a message and the box goes back
    _commit(page, "Tick labels (pt)", "500")
    notice = page.locator(".kabal-figures-notice").first.inner_text()
    assert "Tick labels (pt)" in notice and "not changed" in notice, notice
    assert float(_number(page, "Tick labels (pt)").input_value()) == 10.5  # Kabal (screen) tick size since F2 (today's on-screen 14 px)
    _tab(page, "Lines & frame")
    _shot(page, "figures_styles_lines_1280.png")
    _tab(page, "Legend & size")
    page.locator(".kabal-figures-size select").first.select_option(label="Full slide — 33.87 cm")
    visual_wait.idle(page)
    readout = page.locator(".kabal-figures-readout").first.inner_text()
    assert re.search(r"33\.87 × 19\.05 cm · \d+ × \d+ px at 600 dpi", readout), readout
    _shot(page, "figures_styles_size_1280.png")


def test_builtin_slide_template_changes_the_shape_and_the_zoom_switches(page: Page, server: str) -> None:
    _open_figures(page, server)
    page.locator(".kabal-figures-list select").first.select_option(label="Slide 16:9  · built in")
    visual_wait.idle(page)
    caption = page.locator(".kabal-figures-caption").first.inner_text()
    assert caption.startswith("Slide 16:9") and "16:9" in caption and "33.87 cm wide" in caption, caption
    box = page.locator(".kabal-figures-sample .js-plotly-plot").first.bounding_box()
    assert box is not None and box["width"] / box["height"] == pytest.approx(16 / 9, abs=0.05), box
    assert page.locator(".kabal-figures-name input").first.is_disabled()
    _shot(page, "figures_styles_slide_1280.png")
    page.locator(".kabal-figures-view button:has-text('Real size')").first.click()
    visual_wait.idle(page)
    assert "100 % of real size" in page.locator(".kabal-figures-caption").first.inner_text()
    real = page.locator(".kabal-figures-sample .js-plotly-plot").first.bounding_box()
    assert real is not None and real["width"] == pytest.approx(ft.cm_to_px(33.87), abs=2), real
