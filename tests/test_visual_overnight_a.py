"""Overnight round A (Phase 10 user feedback after 10.5): ☆ always asks, ☆ in expanded views, Edit opens the expanded view,
Expand / Present on dashboard panels, Compare as one plot area (expand layout, legend fits).

Screenshots go to ``test-artifacts/`` (a1_*.png ... a7_*.png); every claim is read from the DOM.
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

from kabal.core import plotspec as ps
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.evolution_fixtures import create_evolution_experiment

pytestmark = [pytest.mark.visual]

ARTIFACTS = Path("test-artifacts")
IDS = ["EXP-A", "EXP-B"]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    timer = threading.Timer(60.0, lambda: _thread.interrupt_main())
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


def _serve(db_file: Path) -> tuple[Any, str]:
    port = _free_port()
    server = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    return server, f"http://127.0.0.1:{port}"


def _stop(server: Any) -> None:
    with contextlib.suppress(Exception):
        server.stop()
        if hasattr(server, "join"):
            server.join(timeout=3.0)


def _project(tmp_path: Path, name: str, *, dashboards: int = 0) -> Path:
    db_file = tmp_path / name
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B", drift=0.05)
    db.set_meta("last_viewed_experiment_id", "EXP-A")
    store = DashboardStore(catalog)
    for i in range(dashboards):
        d = store.create_dashboard(f"Board {i + 1}")
        spec = ps.default_spec("profile", [ps.ExperimentRef("EXP-A", "EXP-A")])
        store.add_panel(d.dashboard_id, ps.PlotSpec(**{**spec.__dict__, "direction": "discharge"}))
        store.set_last_dashboard_id(d.dashboard_id)
    db.close()
    return db_file


@pytest.fixture()
def server_two_boards(tmp_path: Path) -> Generator[str, None, None]:
    server, url = _serve(_project(tmp_path, "two.batdb", dashboards=2))
    try:
        yield url
    finally:
        _stop(server)


@pytest.fixture()
def server_empty(tmp_path: Path) -> Generator[str, None, None]:
    server, url = _serve(_project(tmp_path, "empty.batdb"))
    try:
        yield url
    finally:
        _stop(server)


def _open_app(page: Page, url: str, size: tuple[int, int] = (1903, 960)) -> None:
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(url, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_selector(".kabal-exp-row", timeout=10000)
    visual_wait.idle(page, start_timeout_ms=1000)


def _deep_text(page: Page, selector: str) -> str:
    return str(
        page.locator(selector).first.evaluate(
            """el => { let t = ''; const walk = (n) => { if (n.nodeType === 3) { t += n.textContent + ' '; return; }
                if (n.shadowRoot) n.shadowRoot.childNodes.forEach(walk); n.childNodes.forEach(walk); }; walk(el); return t; }"""
        )
    )


def _panel_counts(db_file_dir: Path) -> list[int]:
    db = ProjectDatabase.open(next(db_file_dir.glob("*.batdb")))
    try:
        store = DashboardStore(CatalogManager(db))
        return [d.panel_count for d in store.list_dashboards()]
    finally:
        db.close()


def _star(page: Page, card_title: str) -> Any:
    return page.locator(f".kabal-plot-card:has-text('{card_title}') .kabal-star-btn button").first


def test_visual_a1_star_always_opens_the_dialog(page: Page, server_two_boards: str, tmp_path: Path) -> None:
    _open_app(page, server_two_boards)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    ARTIFACTS.mkdir(exist_ok=True)
    before = _panel_counts(tmp_path)
    for card in ("Voltage profile", "dQ/dV", "Voltage profile"):
        _star(page, card).click()
        page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
        assert "Adding" in _deep_text(page, ".kabal-add-dash-what")
        assert page.locator(".kabal-add-dash-choice input").count() == 3  # two dashboards + "New dashboard"
        assert _panel_counts(tmp_path) == before  # nothing was added by the click alone
        page.screenshot(path=str(ARTIFACTS / "a1_star_dialog.png"))
        page.locator(".kabal-add-dash-cancel button").first.click()
        page.wait_for_selector(".kabal-add-dash-dialog", state="hidden")
        visual_wait.idle(page)
    assert _panel_counts(tmp_path) == before


def _overlay_on_top(page: Page, selector: str) -> bool:
    """True when the element at the centre of ``selector`` is inside it (nothing, e.g. the full-screen view, covers it)."""
    return bool(
        page.locator(selector).first.evaluate(
            """el => { const r = el.getBoundingClientRect(); const x = r.x + r.width / 2, y = r.y + r.height / 2;
                let t = document.elementFromPoint(x, y);
                while (t && t.shadowRoot) { const inner = t.shadowRoot.elementFromPoint(x, y); if (!inner || inner === t) break; t = inner; }
                while (t) { if (t === el) return true; t = t.parentNode || t.host; } return false; }"""
        )
    )


def test_visual_a2_a3_star_in_expanded_view_and_edit_opens_the_expanded_view(page: Page, server_empty: str) -> None:
    _open_app(page, server_empty)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    visual_wait.idle(page)
    ARTIFACTS.mkdir(exist_ok=True)

    # A2: the expanded Experiment view has its own star, and its dialog is shown above the full-screen view
    page.locator(".kabal-plot-card:has-text('Voltage profile') .kabal-expand-btn button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    star = page.locator(".kabal-expanded-side-panel .kabal-star-btn button").first
    assert star.is_visible() and star.inner_text().strip() == "☆"
    page.screenshot(path=str(ARTIFACTS / "a2_expanded_star.png"))
    star.click()
    page.wait_for_selector(".kabal-add-dash-dialog", state="visible")
    page.screenshot(path=str(ARTIFACTS / "a2_expanded_star_dialog.png"))
    assert _overlay_on_top(page, ".kabal-add-dash-dialog"), "the dialog is hidden behind the full-screen view"
    assert "Voltage profile · Cell A" in _deep_text(page, ".kabal-add-dash-what")
    page.screenshot(path=str(ARTIFACTS / "a2_expanded_star_dialog.png"))
    page.locator(".kabal-add-dash-new-name input").first.fill("From expanded")
    page.locator(".kabal-add-dash-title input").first.fill("Expanded profile")
    page.locator(".kabal-add-dash-ok button").first.click()
    page.wait_for_selector(".kabal-add-dash-done", state="visible")
    page.locator(".kabal-add-dash-open button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 1)
    assert "Expanded profile" in _deep_text(page, ".kabal-dash-panel >> nth=0")

    # A3: Edit opens the expanded view of the card (side panel with controls), with Update panel / Cancel in it
    page.locator(".kabal-dash-edit button").first.click()
    page.wait_for_selector(".kabal-fullscreen-overlay", state="visible", timeout=15000)
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-expanded-edit-box", state="visible")
    assert "Editing panel" in _deep_text(page, ".kabal-expanded-edit-box") and "Expanded profile" in _deep_text(page, ".kabal-expanded-edit-box")
    assert "Voltage profile" in _deep_text(page, ".kabal-expanded-side-panel")
    assert page.locator(".kabal-expanded-plot-area .js-plotly-plot").count() == 1
    assert _overlay_on_top(page, ".kabal-expanded-edit-update")
    page.screenshot(path=str(ARTIFACTS / "a3_edit_expanded.png"))
    page.locator(".kabal-expanded-side-panel button:has-text('One')").first.click()  # Cycles: One, in the expanded controls
    visual_wait.idle(page)
    page.locator(".kabal-expanded-edit-update button").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 1)
    assert "cycle 1" in _deep_text(page, ".kabal-dash-panel >> nth=0")
    assert page.locator(".kabal-fullscreen-overlay:visible").count() == 0

    # back in Experiment: the cards page (no expanded leftovers) and the star of the saved recipe is filled
    page.locator(".kabal-mode-switcher button:has-text('Experiment')").first.click()
    visual_wait.idle(page)
    page.wait_for_selector(".kabal-plot-card .js-plotly-plot", timeout=15000)
    assert page.locator(".kabal-fullscreen-overlay:visible").count() == 0


def _wait_plots(page: Page, n: int, timeout_s: float = 20.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if page.locator(".kabal-dash-panel .js-plotly-plot").count() >= n:
            visual_wait.idle(page)
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"fewer than {n} dashboard plots drawn")


@pytest.fixture()
def server_grid(tmp_path: Path) -> Generator[str, None, None]:
    db_file = _project(tmp_path, "grid.batdb")
    db = ProjectDatabase.open(db_file)
    store = DashboardStore(CatalogManager(db))
    d = store.create_dashboard("Slides", columns=2)
    for kind in ("profile", "dqdv", "capacity_ce", "retention"):
        spec = ps.default_spec(kind, [ps.ExperimentRef(i, i) for i in IDS])
        store.add_panel(d.dashboard_id, ps.PlotSpec(**{**spec.__dict__, "direction": "discharge"}))
    store.set_last_dashboard_id(d.dashboard_id)
    db.close()
    server, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(server)


def _counter(page: Page) -> str:
    found = re.search(r"\d+ / \d+", _deep_text(page, ".kabal-dash-overlay-counter"))
    return found.group(0) if found else ""


def _wait_counter(page: Page, text: str) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if _counter(page) == text:
            visual_wait.idle(page)
            return
        page.wait_for_timeout(100)
    raise AssertionError(f"counter is {_counter(page)!r}, wanted {text!r}")


def _overlay_visible(page: Page) -> bool:
    return page.locator(".kabal-dash-overlay").count() > 0 and page.locator(".kabal-dash-overlay").first.is_visible()


def test_visual_a4_panel_expand(page: Page, server_grid: str) -> None:
    _open_app(page, server_grid)
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 4)
    ARTIFACTS.mkdir(exist_ok=True)
    assert not _overlay_visible(page)

    # Expand: one panel full screen, ‹ / › and the arrow keys move between panels, Esc closes
    page.locator(".kabal-dash-panel >> nth=1 >> .kabal-dash-expand button").first.click()
    page.wait_for_selector(".kabal-dash-overlay", state="visible", timeout=15000)
    _wait_counter(page, "2 / 4")
    page.wait_for_selector(".kabal-dash-overlay-plot .js-plotly-plot", timeout=15000)
    assert "dQ/dV" in _deep_text(page, ".kabal-dash-overlay-title")
    box = page.locator(".kabal-dash-overlay-plot").first.bounding_box()
    vp = page.viewport_size
    assert box and vp and box["width"] > vp["width"] * 0.45 and box["y"] >= 0 and box["y"] + box["height"] <= vp["height"] + 1
    page.screenshot(path=str(ARTIFACTS / "a4_expand.png"))
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "3 / 4")
    page.locator(".kabal-dash-overlay-prev button").first.click()
    _wait_counter(page, "2 / 4")
    page.keyboard.press("Escape")
    page.wait_for_selector(".kabal-dash-overlay", state="hidden", timeout=10000)
    assert not _overlay_visible(page)



def test_visual_a4_present_one_panel_per_screen(page: Page, server_grid: str) -> None:
    _open_app(page, server_grid)
    page.locator(".kabal-mode-switcher button:has-text('Dashboard')").first.click()
    page.wait_for_selector(".kabal-dashboard-view", timeout=10000)
    visual_wait.idle(page)
    _wait_plots(page, 4)
    ARTIFACTS.mkdir(exist_ok=True)
    # Present: browser full screen, one panel per screen, arrows move, Esc leaves both
    page.locator(".kabal-dash-present-btn").first.click()
    page.wait_for_selector(".kabal-dash-overlay", state="visible", timeout=15000)
    _wait_counter(page, "1 / 4")
    page.wait_for_selector(".kabal-dash-overlay-plot .js-plotly-plot", timeout=15000)
    assert page.evaluate("document.fullscreenElement !== null"), "the browser did not enter full screen"
    assert "Voltage profile" in _deep_text(page, ".kabal-dash-overlay-title")
    page.screenshot(path=str(ARTIFACTS / "a4_present_1.png"))
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "2 / 4")
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "3 / 4")  # a key pressed while the next panel is still drawing is ignored: wait for each
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "4 / 4")
    assert "Retention" in _deep_text(page, ".kabal-dash-overlay-title")
    page.screenshot(path=str(ARTIFACTS / "a4_present_4.png"))
    page.keyboard.press("ArrowRight")
    _wait_counter(page, "1 / 4")  # wraps around
    page.keyboard.press("ArrowLeft")
    _wait_counter(page, "4 / 4")
    page.keyboard.press("Escape")
    page.wait_for_selector(".kabal-dash-overlay", state="hidden", timeout=10000)
    page.wait_for_function("document.fullscreenElement === null", timeout=5000)
    assert not _overlay_visible(page)
