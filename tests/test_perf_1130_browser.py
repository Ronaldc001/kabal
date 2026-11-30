"""2026-11-30 performance study in the browser (measurement only; opt-in, live server + Chromium, the local real data).

Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_1130_browser.py -m visual -s``. Same project as ``test_perf_1130.py``. For each
action it prints the total time from the click until the app is idle again, the server's ``run_busy`` time, the websocket traffic, the
UI callbacks on the event loop (time run and time waited), the Plotly work in the page (calls, seconds, points) and the longest browser
task (``test_perf_step0_browser._Meter``). Nothing is asserted about speed.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Generator
from typing import Any

import panel as pn
import pytest
from playwright.sync_api import Page

from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.test_perf_1130 import MIXED, MPR, XPS, XRD, build_project
from tests.test_perf_step0_browser import _INIT_JS, _detail, _Meter
from tests.test_visual_drt import _free_port

LIMIT_S = 500.0
pytestmark = [
    pytest.mark.visual,
    pytest.mark.timeout(LIMIT_S),  # opt-in measurement study
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="performance study: set KABAL_PERF=1"),
    pytest.mark.skipif(
        not (MPR.exists() and MIXED.exists() and XRD.exists() and XPS.exists()), reason="the local real data is not here"
    ),
]


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[str, dict[str, str]], None, None]:
    root = tmp_path_factory.mktemp("perf1130b")
    os.environ["KABAL_SESSION_FILE"] = str(root / "session.json")  # never touch the real session file
    db_file, ids = build_project(root)
    port = _free_port()
    srv = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True, allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    try:
        yield f"http://127.0.0.1:{port}", ids
    finally:
        with contextlib.suppress(Exception):
            srv.stop()
            if hasattr(srv, "join"):
                srv.join(timeout=3.0)
        os.environ.pop("KABAL_SESSION_FILE", None)


class _Meter1130(_Meter):
    """``_Meter`` plus "last update s": from the click to the last thing that changed the page (the last websocket frame, the end of
    the last server busy block or the end of the last Plotly draw), free of the fixed waits of ``idle``."""

    def action(self, label: str, fn: Any) -> None:
        t_wall = time.time()
        page_t0 = self.page.evaluate("() => performance.now()")
        super().action(label, fn)
        t_end = time.time()
        perf = self.page.evaluate("() => window.__perf")
        ends = [f[0] - t_wall for f in self.frames if t_wall <= f[0] <= t_end]
        ends += [b[0] - t_wall for b in self.busy if t_wall <= b[0] <= t_end]
        ends += [(p["t0"] + p["ms"] - page_t0) / 1000.0 for p in perf["plotly"] if p["ms"] is not None]
        self.rows[-1] = (self.rows[-1][0], f"{max(ends, default=0.0):6.2f}", *self.rows[-1][1:])

    def report(self, title: str) -> str:
        from tests.perf_tools import fmt_table

        return fmt_table(
            title, self.rows,
            ("action", "last update s", "total s", "server busy s", "ws frames", "ws KB", "UI cb exec s", "UI cb wait s", "plotly calls",
             "plotly s", "points", "longest task s"),
        )  # fmt: skip


def run_browser_flows(page: Page, url: str, sink: list[str]) -> None:
    """Run the flows; the timing table and the details go to ``sink`` (also when a step fails)."""
    page.set_default_timeout(120_000)
    page.set_default_navigation_timeout(120_000)
    page.set_viewport_size({"width": 1903, "height": 960})
    page.add_init_script(_INIT_JS)
    meter = _Meter1130(page)
    details: list[str] = []

    def act(label: str, fn: Any) -> None:
        meter.action(label, fn)
        details.append(_detail(meter))

    def row(text: str, kind: str = "kabal-exp-row") -> Any:
        return page.locator(f".{kind}:has-text('{text}')").first

    def tick(text: str, kind: str = "kabal-exp-row") -> Any:
        return lambda: row(text, kind).locator("input[type='checkbox']").first.check()

    def mode(name: str) -> Any:
        return lambda: page.locator(f".kabal-mode-switcher button:has-text('{name}')").first.click()

    try:
        act("load the app", lambda: (page.goto(url, wait_until="domcontentloaded"), page.wait_for_selector(".kabal-exp-row")))
        act("open the mixed experiment", lambda: row("PROJA").locator("button").first.click())
        act("open ZQ6", lambda: row("ZQ6").locator("button").first.click())
        act("Experiment -> Compare (empty)", mode("Compare"))
        act("Compare: add ZQ6 (cycling)", tick("ZQ6"))
        act("Compare -> Experiment", mode("Experiment"))
        act("Experiment -> Compare (ZQ6)", mode("Compare"))
        act("Compare: add T02 (cycling)", tick("T02"))
        # XRD / XPS: one entry is ticked and its plot chosen first (the plot button appears with it); then a second one is added
        act("Compare: first XRD scan (plot not chosen)", tick("scan 1", "kabal-xrd-row"))
        act("Compare: choose the XRD plot", lambda: visual_wait.compare_plot(page, "XRD"))
        act("Compare: add XRD scan", tick("scan 0", "kabal-xrd-row"))
        act("Compare: first XPS sample", tick("xps 1", "kabal-xps-row"))
        act("Compare: choose the XPS plot", lambda: visual_wait.compare_plot(page, "XPS"))
        act("Compare: add XPS sample", tick("xps 0", "kabal-xps-row"))
        act("Compare -> Experiment (2)", mode("Experiment"))
        act("Experiment -> Compare (2)", mode("Compare"))
    finally:
        meter.close()
        sink.append(meter.report("browser flows (2026-11-30 study)"))
        sink.extend(details)


def test_browser_flows_1130(page: Page, server: tuple[str, dict[str, str]], capsys: Any) -> None:
    url, _ids = server
    out: list[str] = []
    try:
        run_browser_flows(page, url, out)
    finally:
        with capsys.disabled():
            print("\n" + "\n".join(out))
