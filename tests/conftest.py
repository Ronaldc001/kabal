"""Global pytest configuration and fixtures for Kabal.

Ensures that tests NEVER write to logs/kabal.log in the workspace root.
All logging during test sessions is routed to a pytest temporary directory.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from kabal.logging import set_active_log_dir, setup_logging


@pytest.fixture(autouse=True, scope="session")
def configure_test_logging(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Ensure all tests log to a temporary directory, never to logs/kabal.log."""
    test_log_dir = tmp_path_factory.mktemp("kabal_test_logs")
    set_active_log_dir(test_log_dir)
    setup_logging(test_log_dir)
    return test_log_dir


@pytest.fixture(autouse=True, scope="session")
def cleanup_panel_servers() -> Generator[None, None, None]:
    """Session-level teardown that stops any remaining Panel/Bokeh servers."""
    yield
    import contextlib

    with contextlib.suppress(Exception):
        import panel as pn

        if hasattr(pn.state, "_servers"):
            for server_entry in list(pn.state._servers.values()):
                with contextlib.suppress(Exception):
                    server = server_entry[0] if isinstance(server_entry, tuple) else server_entry
                    if hasattr(server, "stop"):
                        server.stop()
                    if hasattr(server, "join"):
                        server.join(timeout=2.0)
            pn.state._servers.clear()


@pytest.fixture(autouse=True)
def isolate_session_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Ensure tests never read from or write to the user's real session_state.json."""
    sess_file = tmp_path / "kabal_session_state.json"
    monkeypatch.setenv("KABAL_SESSION_FILE", str(sess_file))
    return sess_file


@pytest.fixture(autouse=True)
def synchronous_debounce(monkeypatch: pytest.MonkeyPatch) -> None:
    """Numeric inputs are debounced ~400 ms in the app; tests run the change at once (a test of the debounce sets its own delay)."""
    from kabal.ui import debounce

    monkeypatch.setattr(debounce, "DELAY_S", 0.0)


@pytest.fixture(autouse=True)
def fresh_section_cards(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The open / closed state of the collapsible side-panel cards lives for the session: every test starts from the defaults."""
    from kabal.ui import section_card

    section_card._SECTION_OPEN.clear()
    if getattr(
        request.module, "CARDS_OPEN", False
    ):  # a test module of another feature opts in (test-only environment variable)
        monkeypatch.setenv(section_card.FORCE_OPEN_ENV, "1")
    else:
        monkeypatch.delenv(section_card.FORCE_OPEN_ENV, raising=False)


@pytest.fixture(autouse=True)
def visual_isolation(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    """Visual tests leave nothing behind (review round 3, step 4): after each test the Panel servers it started are stopped, the project database of
    every KabalApp it created is closed, the figure cache is emptied and garbage is collected. The browser is the session browser of
    pytest-playwright; its context and page are closed by pytest-playwright after each test.

    ``KABAL_MEM_REPORT=<file.csv>`` records the memory at the start and the end of every visual test (``tests/visual_memory.py``);
    ``KABAL_NO_LEAK_FIX=1`` turns the cleanup off (to measure the "before")."""
    if request.node.get_closest_marker("visual") is None:
        yield
        return
    import contextlib
    import gc
    import os

    import panel as pn

    from kabal.ui import app as app_mod
    from kabal.ui import figure_cache
    from tests import visual_memory

    fix = os.environ.get("KABAL_NO_LEAK_FIX") != "1"
    created: list = []
    if fix:
        original = app_mod.KabalApp.__init__

        def tracking_init(self, *args, **kwargs):
            created.append(self)
            original(self, *args, **kwargs)

        monkeypatch.setattr(app_mod.KabalApp, "__init__", tracking_init)
    before = set(getattr(pn.state, "_servers", {}) or {})
    visual_memory.record(request.node.nodeid, "start")
    yield
    if fix:
        servers = getattr(pn.state, "_servers", {}) or {}
        for key in [k for k in list(servers) if k not in before]:
            entry = servers.get(key)
            server = entry[0] if isinstance(entry, tuple) else entry
            with contextlib.suppress(Exception):
                server.stop()
                if hasattr(server, "join"):
                    server.join(timeout=2.0)
            servers.pop(key, None)
        for app in created:
            db = getattr(app, "db", None)
            if db is not None:
                with contextlib.suppress(Exception):
                    db.close()
        created.clear()
        with contextlib.suppress(Exception):
            figure_cache.clear()
        with contextlib.suppress(Exception):
            pn.state.clear_caches()
        gc.collect()
    visual_memory.record(request.node.nodeid, "end")
