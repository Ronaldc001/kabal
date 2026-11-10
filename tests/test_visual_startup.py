"""Visual startup smoke test: launch the app exactly like ``uv run kabal`` (the installed ``kabal`` script, in its own process), load the
page, open an experiment so the Plotly panes are rendered, and fail on any server error.

Why: on 2026-11-10 ``uv run kabal`` failed with ``AttributeError: PlotlyPlot.curve_colors property descriptor does not exist`` (a custom
param of the F2 ``StyledPlotly`` pane was synced to the Bokeh model) while the in-process visual tests did not show it. This test reads
what the server process itself prints and logs.

The session file and the app-data folder point at ``tmp_path``, so the user's own session and logs are never read or written.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.test_visual_xrd import (  # noqa: F401  (autouse fixtures are re-exported so they apply here)
    ARTIFACTS,
    _project,
    configure_page,
    enforce_test_timeout,
)

pytestmark = [pytest.mark.visual]

ERROR_MARKERS = ("Traceback (most recent call last)", "AttributeError", " ERROR ", "ERROR:", "Exception in callback")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _kabal_command(port: int) -> list[str]:
    exe = shutil.which("kabal", path=str(Path(sys.executable).parent))
    base = [exe] if exe else [sys.executable, "-m", "kabal.cli"]
    return [*base, "--no-browser", "--port", str(port)]


def _server_errors(text: str) -> list[str]:
    return [line for line in text.splitlines() if any(m in line for m in ERROR_MARKERS)]


def test_visual_app_starts_like_uv_run_kabal_without_server_errors(page: Page, tmp_path: Path) -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    db_file = _project(tmp_path, "startup.batdb")
    session = tmp_path / "session_state.json"
    session.write_text(json.dumps({"last_project_path": str(db_file)}), encoding="utf-8", newline="\n")
    appdata = tmp_path / "appdata"
    appdata.mkdir()
    env = {
        **os.environ, "KABAL_SESSION_FILE": str(session), "LOCALAPPDATA": str(appdata), "KABAL_LOG_DIR": str(appdata / "logs"),
        "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
    }  # fmt: skip
    port = _free_port()
    out_file = tmp_path / "server_output.txt"
    page_errors: list[str] = []
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    with open(out_file, "w", encoding="utf-8") as out:
        proc = subprocess.Popen(_kabal_command(port), stdout=out, stderr=subprocess.STDOUT, env=env, cwd=str(tmp_path))
    browser_failure: BaseException | None = None
    try:
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            assert proc.poll() is None, f"the app exited with {proc.returncode}:\n{out_file.read_text(encoding='utf-8', errors='replace')}"
            with socket.socket() as sock:
                sock.settimeout(0.5)
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.2)
        else:
            raise AssertionError("the app did not accept connections within 30 s")
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"http://localhost:{port}", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_selector(".kabal-exp-row", timeout=30000)
        visual_wait.idle(page, start_timeout_ms=1000)
        page.locator(".kabal-exp-row").first.locator("button").first.click()  # the Experiment view: its plots are StyledPlotly panes
        page.locator(".js-plotly-plot").first.wait_for(state="visible", timeout=20000)
        visual_wait.idle(page)
        page.wait_for_timeout(1000)  # let late server callbacks print
        page.screenshot(path=str(ARTIFACTS / "startup_smoke.png"), full_page=False)
    except Exception as exc:  # noqa: BLE001  (re-raised below, after the server output is checked) a broken page usually means a server error: report that first (below)
        browser_failure = exc
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    output = out_file.read_text(encoding="utf-8", errors="replace")
    logs = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in appdata.rglob("*.log"))
    errors = _server_errors(output) + _server_errors(logs)
    assert not errors, "server errors:\n" + "\n".join(errors) + "\n\nfull output:\n" + output[-4000:]
    assert not page_errors, f"browser page errors: {page_errors}"
    if browser_failure is not None:
        raise AssertionError(f"the page did not load (no server error was printed):\n{output[-4000:]}") from browser_failure
