"""Global pytest configuration and fixtures for Kabal.

Ensures that tests NEVER write to logs/kabal.log in the workspace root.
All logging during test sessions is routed to a pytest temporary directory.
"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from kabal.logging import set_active_log_dir, setup_logging

#: The real measurement files are never in git (history rewritten 2026-12-11). A PC that has them also has the git-ignored
#: alias table (``tools/link_local_data.py``); without it, a test that fails because it reaches for tests/data is skipped.
LOCAL_DATA_DIR = Path(__file__).parent / "data"
LOCAL_DATA_MARKER = LOCAL_DATA_DIR / "local_aliases.toml"
_DATA_HINTS = ("tests/data", "tests\\data", "local_mpr", "local_xrd", "local_mixed", "rate_bcd", "_golden_local")


def local_data_present() -> bool:
    """True on a PC that has the real data (its alias table exists)."""
    return LOCAL_DATA_MARKER.is_file()


def _needs_local_data(excinfo: pytest.ExceptionInfo[BaseException]) -> bool:
    """Whether a failure comes from real data that is not in this checkout."""
    if isinstance(excinfo.value, FileNotFoundError):
        return True
    text = str(excinfo.getrepr(style="long", showlocals=False))
    return any(h in text for h in _DATA_HINTS)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Generator[None, None, None]:
    """Skip, instead of fail, a test that needs the local real data when this checkout has none."""
    outcome = yield
    report = outcome.get_result()
    if report.failed and call.excinfo is not None and not local_data_present() and _needs_local_data(call.excinfo):
        report.outcome = "skipped"
        report.longrepr = (str(item.path), item.location[1] or 0, "Skipped: needs the local real data in tests/data/ (not in git)")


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


#: the scopes of the fixtures being set up right now (``pytest_fixture_setup``): an app built inside a module / session fixture is
#: that fixture's to release, not the test's (``dispose_apps``)
_FIXTURE_SCOPES: list[str] = []


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef: pytest.FixtureDef, request: pytest.FixtureRequest) -> Generator[None, None, None]:
    _FIXTURE_SCOPES.append(fixturedef.scope)
    try:
        yield
    finally:
        _FIXTURE_SCOPES.pop()


@pytest.fixture(autouse=True)
def dispose_apps(monkeypatch: pytest.MonkeyPatch) -> Generator[list, None, None]:
    """Every KabalApp a test creates (in its own fixture, in the test, or in a Panel server it starts) is disposed after the test
    (round 1123a): ``KabalApp.dispose`` stops its timers and busy controller, closes its database and empties its plot panes. Before,
    no app was ever released (47 apps alive after 139 tests, about 50 MB each). Autouse fixtures of this file are torn down after a
    test module's own fixtures, so the app fixtures' teardown (closing the database, ...) has run when this one disposes the app.

    ``KABAL_NO_LEAK_FIX=1`` turns it off (to measure the "before")."""
    import contextlib
    import os

    created: list = []
    if os.environ.get("KABAL_NO_LEAK_FIX") == "1":
        yield created
        return
    from kabal.ui import app as app_mod

    original = app_mod.KabalApp.__init__

    def tracking_init(self, *args, **kwargs):
        if all(scope == "function" for scope in _FIXTURE_SCOPES):  # not built by a module / session fixture (it releases its own)
            created.append(self)
        original(self, *args, **kwargs)

    monkeypatch.setattr(app_mod.KabalApp, "__init__", tracking_init)
    yield created
    for app in created:
        with contextlib.suppress(Exception):
            app.dispose()
    created.clear()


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

    from kabal.ui import figure_cache
    from tests import visual_memory

    fix = os.environ.get("KABAL_NO_LEAK_FIX") != "1"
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
        # the apps the test created are disposed by ``dispose_apps`` (torn down after this fixture)
        with contextlib.suppress(Exception):
            figure_cache.clear()
        with contextlib.suppress(Exception):
            pn.state.clear_caches()
        gc.collect()
    visual_memory.record(request.node.nodeid, "end")
