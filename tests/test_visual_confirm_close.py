"""Visual: closing the Kabal window asks first (the browser's own generic beforeunload dialog), and a reload the app asks for itself does not.

* Closing: ``page.close(run_before_unload=True)`` is what the window's X does. A dismissed dialog keeps the page open; an accepted one closes it.
* The Reload button of the "Not connected to Kabal" banner (a page whose websocket never opens; simulated here with a WebSocket that never
  opens) reloads without asking, and the new page asks again when it is closed.

Browsers show a beforeunload dialog only after the page has had a click or a key press, so the tests click first (like a user would).
"""

from __future__ import annotations

import time
from collections.abc import Generator
from pathlib import Path

import panel as pn
import pytest
from playwright.sync_api import Dialog, Page
from playwright.sync_api import Error as PlaywrightError

from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    _free_port,
    _open_app,
    _serve,
    _stop,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

XCL08 = Path("tests/data/2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpr")

#: a WebSocket that never opens: the page loads, Panel never connects, the "Not connected" banner appears after 300 ms
NEVER_OPENS = (
    "window.kabalNoConnectDelayMs = 300;"
    "window.WebSocket = class { constructor() { this.readyState = 0; } addEventListener() {} removeEventListener() {} send() {} close() {} };"
)


@pytest.fixture
def server(tmp_path: Path) -> Generator[str, None, None]:
    if not XCL08.is_file():
        pytest.skip("sample .mpr file not present")
    db_file = tmp_path / "close.batdb"
    db = ProjectDatabase.create_new(db_file)
    try:
        assert not ImportService(db).import_files([XCL08]).failed_files
    finally:
        db.close()
    srv, url = _serve(db_file)
    try:
        yield url
    finally:
        _stop(srv)


@pytest.fixture
def expiring_server(tmp_path: Path) -> Generator[str, None, None]:
    """A server that destroys a session nobody connected to after 300 ms (the default is 15 s, checked every 17 s).

    The "Not connected" test loads pages whose websocket never opens, so their sessions are never used. Left to the default, those
    sessions outlive the test and are cleaned up later, while a following test of another file is running: in a run of
    ``test_visual_confirm_close`` + ``test_visual_experiment_layout`` the layout case right after lost the Escape key of its drawer
    (reproduced 4 times in 4; found 2026-11-07). Expiring them here, with their server still running, leaves nothing behind."""
    if not XCL08.is_file():
        pytest.skip("sample .mpr file not present")
    db_file = tmp_path / "close.batdb"
    db = ProjectDatabase.create_new(db_file)
    try:
        assert not ImportService(db).import_files([XCL08]).failed_files
    finally:
        db.close()
    port = _free_port()
    srv = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port,
        show=False,
        threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
        check_unused_sessions_milliseconds=200,
        unused_session_lifetime_milliseconds=300,
    )
    time.sleep(1.0)
    try:
        yield f"http://127.0.0.1:{port}"
        time.sleep(1.5)  # the unused sessions of the test expire and are destroyed while the server still runs
    finally:
        _stop(srv)


class Dialogs:
    """Records the dialogs of a page and answers them (``accept`` False = stay on the page, True = leave)."""

    def __init__(self, page: Page) -> None:
        self.seen: list[tuple[str, str]] = []
        self.accept = False
        page.on("dialog", self._on)

    def _on(self, dialog: Dialog) -> None:
        self.seen.append((dialog.type, dialog.message))
        dialog.accept() if self.accept else dialog.dismiss()


def _wait(page: Page, cond, timeout_s: float = 10.0) -> bool:
    """Poll ``cond`` while the Playwright event loop runs (a plain sleep would never deliver the dialog events)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if cond():
            return True
        try:
            page.wait_for_timeout(100)
        except PlaywrightError:  # the page closed under us: that is the answer cond() gives next
            break
    return cond()


def test_visual_closing_the_window_asks_first(page: Page, server: str) -> None:
    dialogs = Dialogs(page)
    _open_app(page, server, (1400, 900))
    page.locator(".kabal-exp-row").first.locator("button").first.click()  # a click: the page now has user activation
    visual_wait.idle(page)

    page.close(run_before_unload=True)  # what the window's X does
    assert _wait(page, lambda: len(dialogs.seen) >= 1), "closing the window did not ask"
    assert dialogs.seen[0][0] == "beforeunload", dialogs.seen
    assert not page.is_closed()  # "Stay": the window is still there

    dialogs.accept = True  # "Leave"
    page.close(run_before_unload=True)
    assert _wait(page, page.is_closed), "the window did not close after leaving"
    assert [t for t, _m in dialogs.seen].count("beforeunload") == 2


def test_visual_the_reload_button_of_the_not_connected_banner_does_not_ask(page: Page, expiring_server: str) -> None:
    dialogs = Dialogs(page)
    page.add_init_script(NEVER_OPENS)
    page.goto(expiring_server, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_selector("#kabal-noconnect-banner", state="visible", timeout=10000)
    page.evaluate("() => { window.__before_reload = true; }")  # gone after a real reload
    page.mouse.click(300, 400)  # activation, like a user clicking the page before pressing Reload
    with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
        page.locator("#kabal-noconnect-reload").click()
    assert dialogs.seen == [], f"the app's own reload asked: {dialogs.seen}"
    assert page.evaluate("() => window.__before_reload === undefined"), "the page did not reload"
    page.wait_for_selector("#kabal-noconnect-banner", state="visible", timeout=10000)

    # the page after the reload asks again when it is closed
    page.mouse.click(300, 400)
    page.close(run_before_unload=True)
    assert _wait(page, lambda: len(dialogs.seen) >= 1), "the reloaded page did not ask when closed"
    assert dialogs.seen[0][0] == "beforeunload"
    dialogs.accept = True
    page.close(run_before_unload=True)
    assert _wait(page, page.is_closed)


def test_visual_the_reconnect_button_after_an_idle_disconnect_reloads_without_asking(page: Page, server: str) -> None:
    dialogs = Dialogs(page)
    _open_app(page, server, (1400, 900))
    page.locator(".kabal-exp-row").first.locator("button").first.click()  # activation, like a user at the keyboard
    visual_wait.idle(page)
    assert page.locator("#kabal-disconnect-banner").count() == 0 or not page.locator("#kabal-disconnect-banner").is_visible()
    page.evaluate("() => { window.__before_reconnect = true; window.kabalSockets.forEach(s => s.close()); }")  # the server dropped the session
    page.wait_for_selector("#kabal-disconnect-banner", state="visible", timeout=10000)
    assert "disconnected" in page.locator("#kabal-disconnect-banner").inner_text()
    with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
        page.locator("#kabal-reconnect-btn").click()
    assert dialogs.seen == [], f"Reconnect asked before reloading: {dialogs.seen}"
    assert page.evaluate("() => window.__before_reconnect === undefined"), "the page did not reload"
    page.wait_for_selector(".kabal-exp-row", timeout=30000)  # a working session again
