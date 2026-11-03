"""Visual: a page whose websocket never opens shows "Not connected to Kabal: reload the page" after 5 s; a normal page never does.

The never-connecting page is simulated by replacing ``WebSocket`` before any page script runs with one that never opens (what the
19:42:55 page of review round 4 did on its own). Screenshot: ``test-artifacts/noconnect_banner.png``."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from playwright.sync_api import Page

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

DEAD_SOCKET = """
(() => {
  class DeadSocket extends EventTarget {
    constructor(url) { super(); this.url = url; this.readyState = 0; this.binaryType = 'blob'; }
    send() {}
    close() { this.readyState = 3; }
  }
  DeadSocket.CONNECTING = 0; DeadSocket.OPEN = 1; DeadSocket.CLOSING = 2; DeadSocket.CLOSED = 3;
  window.WebSocket = DeadSocket;
})();
"""


@pytest.fixture()
def server(tmp_path: Path) -> Generator[str, None, None]:
    db = ProjectDatabase.create_new(tmp_path / "c.batdb")
    CatalogManager(db).create_experiment(experiment_id="EXP-0001", name="Cell", batch="B01", cell_id="CON1")
    db.close()
    srv, url = _serve(tmp_path / "c.batdb")
    try:
        yield url
    finally:
        _stop(srv)


def _banner_visible(page: Page) -> bool:
    return bool(
        page.evaluate("() => { const b = document.getElementById('kabal-noconnect-banner'); return !!b && getComputedStyle(b).display !== 'none'; }")
    )


def test_visual_a_page_that_never_connects_says_so_after_5_s(page: Page, server: str) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    page.add_init_script(DEAD_SOCKET)
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(server, wait_until="domcontentloaded", timeout=10000)
    page.wait_for_timeout(3500)
    assert not _banner_visible(page)  # not before 5 s
    for _ in range(40):
        if _banner_visible(page):
            break
        page.wait_for_timeout(100)
    assert _banner_visible(page), "no banner 5 s after load without a connection"
    text = page.locator("#kabal-noconnect-banner").inner_text()
    assert "Not connected to Kabal: reload the page" in text and "Reload" in text, text
    assert page.evaluate("() => window.kabalWsOpened") is False
    page.screenshot(path=str(ARTIFACTS / "noconnect_banner.png"))


def test_visual_a_connected_page_never_shows_the_banner(page: Page, server: str) -> None:
    _open_app(page, server, (1280, 720))
    assert page.evaluate("() => window.kabalWsOpened") is True
    page.wait_for_timeout(5500)  # past the 5 s mark
    assert not _banner_visible(page)
