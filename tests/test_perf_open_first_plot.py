"""Phase 9d.1: perceived speed of opening an experiment (opt-in, real data, live server + Chromium).

Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_open_first_plot.py -m visual -s``. For each open of ZQ6 / T02 / XCL08
(and ZQ6 again) it prints, from the click:

* first plot visible: the first cycling plot (profile, dQ/dV, efficiency, retention) has been drawn by Plotly AND the busy
  overlay is gone (a plot drawn under the overlay is not visible to the user);
* EIS plot drawn: the Nyquist plot of the EIS card has been drawn;
* idle: the busy flag is off, nothing is drawing any more and the EIS plot is in (``visual_wait.idle`` plus the last draw).

Times come from ``performance.now()`` in the page (Plotly ``react`` / ``newPlot`` completion, body class changes).
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

import pytest
from playwright.sync_api import Page

from tests import visual_wait
from tests.perf_tools import fmt_table
from tests.test_perf_step0_browser import (  # noqa: F401
    LOCAL_MPR_DIR,
    enforce_test_timeout,
    perf_server,
)

pytestmark = [
    pytest.mark.visual,
    pytest.mark.timeout(400),
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="performance study: set KABAL_PERF=1"),
    pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present"),
]

_INIT_JS = """
(() => {
  window.__open = { draws: [], busy: [] };
  const isEis = (gd) => { let el = gd, hops = 0;
    while (el && hops++ < 80) { if (el.classList && el.classList.contains('kabal-eis-wrapper')) return true; el = el.parentElement || (el.getRootNode && el.getRootNode().host) || null; }
    return false; };
  const wrap = (P) => {
    if (!P || P.__kabalOpenWrapped) return;
    P.__kabalOpenWrapped = true;
    for (const fn of ['react', 'newPlot']) {
      const orig = P[fn];
      if (typeof orig !== 'function') continue;
      P[fn] = function (gd) {
        const rec = { eis: isEis(gd), end: null };
        window.__open.draws.push(rec);
        const r = orig.apply(this, arguments);
        const done = () => { rec.end = performance.now(); };
        if (r && r.then) r.then((x) => { done(); return x; }, (e) => { done(); throw e; }); else done();
        return r;
      };
    }
  };
  let _P;
  Object.defineProperty(window, 'Plotly', { configurable: true, get() { return _P; }, set(v) { _P = v; wrap(v); } });
  document.addEventListener('DOMContentLoaded', () => {
    let last = document.body.classList.contains('kabal-busy');
    new MutationObserver(() => {
      const now = document.body.classList.contains('kabal-busy');
      if (now !== last) { last = now; window.__open.busy.push([performance.now(), now]); }
    }).observe(document.body, { attributes: true, attributeFilter: ['class'] });
  });
})();
"""


class _BusyLog(logging.Handler):
    """Server-side busy blocks (label, seconds) in the order they ended."""

    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[tuple[str, float]] = []

    def emit(self, rec: logging.LogRecord) -> None:
        m = re.search(r"run_busy END(?: \(sync\))?: '(.*?)' \(duration=([0-9.]+)s\)", rec.getMessage())
        if m:
            self.blocks.append((m.group(1), float(m.group(2))))


def _measure(page: Page, click: Any) -> dict[str, float]:
    page.evaluate("() => { window.__open.draws.length = 0; window.__open.busy.length = 0; }")
    t_click = page.evaluate("() => performance.now()")
    click()
    visual_wait.idle(page, start_timeout_ms=3000, end_timeout_ms=120_000, settle_timeout_ms=30_000)
    data = page.evaluate("() => window.__open")
    draws = [d for d in data["draws"] if d["end"] is not None and d["end"] >= t_click]
    busy_on = [t for t, on in data["busy"] if on and t >= t_click]
    busy_off = [t for t, on in data["busy"] if not on and busy_on and t >= busy_on[0]]
    overlay_gone = busy_off[0] if busy_off else t_click
    cycling = [d["end"] for d in draws if not d["eis"]]
    eis = [d["end"] for d in draws if d["eis"]]
    first_plot_drawn = min(cycling) if cycling else float("nan")
    return {
        "first plot drawn": (first_plot_drawn - t_click) / 1000.0,
        "overlay gone": (overlay_gone - t_click) / 1000.0,
        "first plot visible": (max(first_plot_drawn, overlay_gone) - t_click) / 1000.0,
        "EIS plot drawn": ((min(eis) - t_click) / 1000.0) if eis else float("nan"),
        "idle": (max([d["end"] for d in draws] + [overlay_gone]) - t_click) / 1000.0,
    }


def test_open_first_plot_times(page: Page, perf_server: tuple[str, dict[str, str]], capsys: Any) -> None:  # noqa: F811
    url, _ids = perf_server
    page.set_default_timeout(120_000)
    page.set_default_navigation_timeout(120_000)
    page.set_viewport_size({"width": 1903, "height": 960})
    visual_wait.install(page)
    page.add_init_script(_INIT_JS)
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_selector(".kabal-exp-row")
    visual_wait.idle(page, start_timeout_ms=1000, end_timeout_ms=120_000, settle_timeout_ms=30_000)

    log = _BusyLog()
    busy_logger = logging.getLogger("kabal.ui.busy")
    busy_logger.addHandler(log)
    busy_logger.setLevel(logging.INFO)
    rows: list[tuple[str, ...]] = []
    blocks: list[str] = []
    for name in ("ZQ6", "T02", "XCL08", "ZQ6"):
        target = page.locator(f".kabal-exp-row:has-text('{name}') button").first
        log.blocks.clear()
        m = _measure(page, lambda t=target: t.click())
        blocks.append(f"{name}: " + ", ".join(f"{label} {sec:.2f}s" for label, sec in log.blocks))
        label = f"open {name}" + (" (again)" if name == "ZQ6" and rows and rows[-1][0] != "open ZQ6" else "")
        rows.append(
            (
                label,
                *(
                    f"{m[k]:6.2f}"
                    for k in ("first plot drawn", "overlay gone", "first plot visible", "EIS plot drawn", "idle")
                ),
            )
        )
    busy_logger.removeHandler(log)
    with capsys.disabled():
        print("\n".join(f"[perf] server blocks {b}" for b in blocks))
        print(
            "\n"
            + fmt_table(
                "experiment open, seconds from the click",
                rows,
                ("action", "first plot drawn", "overlay gone", "first plot visible", "EIS plot drawn", "idle"),
            )
        )
