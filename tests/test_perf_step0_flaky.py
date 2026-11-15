"""Phase 9d, Step 0: does the intermittent legend test correlate with the slow paths? (measurement only; opt-in)

Runs the body of ``test_visual_smoke_auto_legend_placement`` several times on the module's smoke app and records, at the
moment of every overlap check, whether the app is still busy on the server (``run_busy`` block in flight), whether the
page shows the busy flag, how long ago the last server block ended and how long ago Plotly last drew. A failing run is
reported with that state. Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_step0_flaky.py -m visual -s``.
"""

from __future__ import annotations

import _thread
import logging
import os
import re
import threading
import time
from collections.abc import Generator
from typing import Any

import pytest
from playwright.sync_api import Page

from tests.perf_tools import fmt_table
from tests.test_visual_smoke_experiment_compare import (  # noqa: F401  (fixtures used by name)
    app_server,
    mock_dialog_layer,
    test_visual_smoke_auto_legend_placement,
)

N_RUNS = int(os.environ.get("KABAL_PERF_RUNS", "8"))
LIMIT_S = 500.0

pytestmark = [
    pytest.mark.visual,
    pytest.mark.timeout(LIMIT_S),  # opt-in measurement study: longer than the 60 s of regular tests
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="performance study: set KABAL_PERF=1"),
]

_INIT_JS = """
(() => {
  window.__perf = { lastDraw: 0, inflight: 0 };
  const wrap = (P) => {
    if (!P || P.__kabalWrapped) return;
    P.__kabalWrapped = true;
    for (const fn of ['react', 'newPlot']) {
      const orig = P[fn];
      if (typeof orig !== 'function') continue;
      P[fn] = function () {
        window.__perf.inflight++;
        const done = () => { window.__perf.inflight--; window.__perf.lastDraw = performance.now(); };
        const r = orig.apply(this, arguments);
        if (r && r.then) r.then((x) => { done(); return x; }, (e) => { done(); throw e; }); else done();
        return r;
      };
    }
  };
  let _P;
  Object.defineProperty(window, 'Plotly', { configurable: true, get() { return _P; }, set(v) { _P = v; wrap(v); } });
})();
"""


@pytest.fixture(autouse=True)
def enforce_test_timeout() -> Generator[None, None, None]:
    timer = threading.Timer(LIMIT_S, lambda: _thread.interrupt_main())
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


class _ServerBusy(logging.Handler):
    """Tracks the ``run_busy`` blocks of the server: how many are in flight and when the last one ended."""

    def __init__(self) -> None:
        super().__init__()
        self.in_flight = 0
        self.last_end = 0.0
        self.blocks: list[tuple[float, float, str]] = []

    def emit(self, rec: logging.LogRecord) -> None:
        msg = rec.getMessage()
        if "run_busy START" in msg:
            self.in_flight += 1
        elif "run_busy END" in msg:
            self.in_flight = max(0, self.in_flight - 1)
            self.last_end = rec.created
            m = re.search(r"'(.*?)' \(duration=([0-9.]+)s\)", msg)
            if m:
                self.blocks.append((rec.created, float(m.group(2)), m.group(1)))


def test_legend_test_vs_slow_paths(page: Page, app_server: str, capsys: Any) -> None:  # noqa: F811
    handler = _ServerBusy()
    lg = logging.getLogger("kabal.ui.busy")
    lg.addHandler(handler)
    lg.setLevel(logging.INFO)
    rows: list[tuple[str, ...]] = []
    details: list[str] = []
    try:
        for run in range(1, N_RUNS + 1):
            pg = page.context.new_page()
            pg.set_default_timeout(10000)
            pg.set_default_navigation_timeout(10000)
            pg.add_init_script(_INIT_JS)
            checks: list[tuple[str, ...]] = []
            orig_evaluate = pg.evaluate

            def traced(
                script: str, *a: Any, _orig: Any = orig_evaluate, _pg: Page = pg, _checks: list = checks, **k: Any
            ) -> Any:
                if "queryAllDeep" in script:
                    st = _pg.evaluate(
                        "() => ({ busy: document.body.classList.contains('kabal-busy'), inflight: window.__perf.inflight, age: performance.now() - window.__perf.lastDraw })"
                    )
                    now = time.time()
                    _checks.append((
                        f"server in flight={handler.in_flight}", f"page busy={st['busy']}", f"plotly in flight={st['inflight']}",
                        f"last plotly draw {st['age'] / 1000:.2f}s ago", f"last server block ended {now - handler.last_end:.2f}s ago",
                    ))  # fmt: skip
                return _orig(script, *a, **k)

            pg.evaluate = traced  # type: ignore[method-assign]
            t0 = time.perf_counter()
            result, message = "pass", ""
            try:
                test_visual_smoke_auto_legend_placement(pg, app_server)
            except AssertionError as exc:
                result, message = "FAIL", str(exc).split("\n")[0][:160]
            except Exception as exc:  # noqa: BLE001
                result, message = "ERROR", f"{type(exc).__name__}: {str(exc)[:120]}"
            wall = time.perf_counter() - t0
            pg.close()
            last = checks[-1] if checks else ("-",) * 5
            rows.append((str(run), result, f"{wall:5.1f}", str(len(checks)), last[0], last[1], last[3], last[4]))
            if result != "pass":
                details.append(
                    f"[perf] run {run} {result}: {message}\n[perf]   state at each check: "
                    + " | ".join("; ".join(c) for c in checks)
                )
        slow = sorted(handler.blocks, key=lambda b: -b[1])[:6]
        details.append("[perf] slowest server blocks over all runs: " + ", ".join(f"{n} {d:.2f}s" for _t, d, n in slow))
    finally:
        lg.removeHandler(handler)
        with capsys.disabled():
            print(
                "\n"
                + fmt_table(
                    f"legend test x{N_RUNS} on the smoke app (state at the LAST overlap check of each run)",
                    rows,
                    ("run", "result", "wall s", "checks", "server", "page", "last plotly draw", "last server block"),
                )
            )
            print("\n".join(details))
