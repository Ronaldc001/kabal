"""Overnight round A (Phase 10 user feedback after 10.5): ☆ always asks, ☆ in expanded views, Edit opens the expanded view,
Expand / Present on dashboard panels, Compare as one plot area (expand layout, legend fits).

Screenshots go to ``test-artifacts/`` (a1_*.png ... a7_*.png); every claim is read from the DOM.
"""

from __future__ import annotations

import _thread
import contextlib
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
