"""Phase 9d, Step 0: browser-side timing of the real flows (measurement only; opt-in, needs the local real data).

Run with ``KABAL_PERF=1 uv run pytest tests/test_perf_step0_browser.py -m visual -s``. For each user action it prints the
total time until the app is idle again, the time the server spent in ``run_busy`` blocks (from the log), the websocket
traffic (frames and KB) and the Plotly work in the page (``Plotly.react`` / ``newPlot`` calls: duration, traces, points),
plus the longest browser task. Nothing is asserted about speed.
"""

from __future__ import annotations

import _thread
import contextlib
import logging
import os
import re
import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

import panel as pn
import pytest
from playwright.sync_api import Page

import kabal.ui.busy as busy_mod
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.app import KabalApp
from tests import visual_wait
from tests.perf_tools import Spans, fmt_table
from tests.test_visual_drt import _free_port, configure_page_timeouts  # noqa: F401

LOCAL_MPR_DIR = Path(__file__).parent / "data" / "local_mpr"
DATA_DIR = Path(__file__).parent / "data"
LIMIT_S = 400.0

pytestmark = [
    pytest.mark.visual,
    pytest.mark.timeout(LIMIT_S),  # opt-in measurement study: longer than the 60 s of regular tests
    pytest.mark.skipif(os.environ.get("KABAL_PERF") != "1", reason="performance study: set KABAL_PERF=1"),
    pytest.mark.skipif(not LOCAL_MPR_DIR.exists(), reason="local_mpr folder not present"),
]

_INIT_JS = """
(() => {
  window.__perf = { plotly: [], longtasks: [] };
  try {
    new PerformanceObserver((list) => { for (const e of list.getEntries()) window.__perf.longtasks.push([e.startTime, e.duration]); })
      .observe({ entryTypes: ['longtask'] });
  } catch (e) {}
  const countPoints = (data) => { let n = 0; for (const t of (data || [])) { const v = t.x || t.z; if (v && v.length !== undefined) n += (t.type === 'heatmap' && v.length && t.z ? t.z.length * (t.z[0] ? t.z[0].length : 0) : v.length); } return n; };
  const wrap = (P) => {
    if (!P || P.__kabalWrapped) return;
    P.__kabalWrapped = true;
    for (const fn of ['react', 'newPlot']) {
      const orig = P[fn];
      if (typeof orig !== 'function') continue;
      P[fn] = function (gd, data, layout, config) {
        const t0 = performance.now();
        const rec = { fn, t0, ms: null, traces: (data || []).length, points: countPoints(data) };
        window.__perf.plotly.push(rec);
        const r = orig.apply(this, arguments);
        if (r && r.then) r.then((x) => { rec.ms = performance.now() - t0; return x; }); else rec.ms = performance.now() - t0;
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


@pytest.fixture(scope="module")
def perf_server(tmp_path_factory: pytest.TempPathFactory) -> Generator[tuple[str, dict[str, str]], None, None]:
    root = tmp_path_factory.mktemp("perfbrowser")
    os.environ["KABAL_SESSION_FILE"] = str(root / "session.json")  # never touch the real session file
    db_file = root / "perf.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)
    ids: dict[str, str] = {}
    for name, folder in (("ZQ6", "1-3M V2S3 Li2S"), ("T02", "1-8M V2S3 Li2S"), ("XCL08", "")):
        if name == "XCL08":
            files = sorted(f for f in DATA_DIR.glob("*XCL08*") if f.is_file())
        else:
            files = [f for f in (LOCAL_MPR_DIR / folder).rglob("*.*") if f.is_file()]
        if not files:
            pytest.skip(f"{name} not present")
        res = service.import_files(files, skip_hash_duplicates=True, skip_format_duplicates=True)
        assert len(res.imported_experiment_ids) == 1
        ids[name] = res.imported_experiment_ids[0]
    db.close()
    port = _free_port()
    server = pn.serve(
        lambda: KabalApp(initial_db_path=db_file).template,
        port=port, show=False, threaded=True,
        allow_websocket_origin=[f"127.0.0.1:{port}", f"localhost:{port}"],
    )  # fmt: skip
    time.sleep(1.0)
    try:
        yield f"http://127.0.0.1:{port}", ids
    finally:
        with contextlib.suppress(Exception):
            server.stop()
            if hasattr(server, "join"):
                server.join(timeout=3.0)
        os.environ.pop("KABAL_SESSION_FILE", None)


class _UiTiming:
    """Times every ``_safe_execute`` callback (the UI updates, run on the event-loop thread) and how long each waited."""

    MODULES = ("experiment_view", "compare_view", "compare_drt", "drt_card", "drt_evolution", "eis_workspace")

    def __init__(self) -> None:
        self.exec_s: list[tuple[float, str, float]] = []  # (time, label, seconds)
        self.wait_s: list[tuple[float, float]] = []
        self._undo: list[Any] = []

    def install(self) -> None:
        import importlib

        orig_busy = busy_mod._safe_execute

        def make(orig: Any) -> Any:
            def wrapped(callback: Any, *a: Any, **k: Any) -> Any:
                t_sched = time.perf_counter()
                label = getattr(callback, "__qualname__", "callback").replace("<locals>.", "")

                def timed() -> None:
                    t0 = time.perf_counter()
                    self.wait_s.append((time.time(), t0 - t_sched))
                    try:
                        callback()
                    finally:
                        self.exec_s.append((time.time(), label, time.perf_counter() - t0))

                return orig(timed, *a, **k)

            return wrapped

        for name in self.MODULES:
            mod = importlib.import_module(f"kabal.ui.{name}")
            orig = mod._safe_execute
            mod._safe_execute = make(orig)
            self._undo.append((mod, orig))
        del orig_busy

    def restore(self) -> None:
        for mod, orig in self._undo:
            mod._safe_execute = orig
        self._undo.clear()

    def window(self, t0: float, t1: float) -> tuple[float, float, int]:
        ex = [e for e in self.exec_s if t0 <= e[0] <= t1]
        wt = [w for w in self.wait_s if t0 <= w[0] <= t1]
        return sum(e[2] for e in ex), sum(w[1] for w in wt), len(ex)


class _Meter:
    """Collects websocket traffic and server busy blocks; ``action`` measures one user action."""

    def __init__(self, page: Page) -> None:
        self.page = page
        self.frames: list[tuple[float, int]] = []
        self.busy: list[tuple[float, float, str]] = []  # (end time, duration s, label)
        self.rows: list[tuple[str, ...]] = []

        class _H(logging.Handler):
            def emit(h, rec: logging.LogRecord) -> None:
                m = re.search(r"run_busy END(?: \(sync\))?: '(.*?)' \(duration=([0-9.]+)s\)", rec.getMessage())
                if m:
                    self.busy.append((rec.created, float(m.group(2)), m.group(1)))

        self.ui = _UiTiming()
        self.ui.install()
        self.spans = Spans()
        from kabal.storage.catalog import CatalogManager as _Cat
        from kabal.ui.experiment_view import ExperimentView

        self.spans.time_db(_Cat)
        for n in (
            "get_timeseries",
            "get_experiment_timeseries",
            "get_experiment_eis_spectra",
            "get_eis_points",
            "get_experiment",
            "get_experiment_members",
            "get_dataset",
        ):
            self.spans.wrap(_Cat, n, f"catalog.{n}")
        for n in (
            "refresh",
            "_render_all_plots",
            "_rerender_active_plots",
            "_render_eis_plot",
            "_compute_first_discharge_capacity",
            "_render_summary_card",
        ):
            self.spans.wrap(ExperimentView, n, f"ExperimentView.{n}")
        from kabal.ui.compare_view import CompareView

        for n in ("refresh", "_render_dashboard", "_render_one_plot"):  # only those that still exist
            if hasattr(CompareView, n):
                self.spans.wrap(CompareView, n, f"CompareView.{n}")
        self._h = _H()
        logging.getLogger("kabal.ui.busy").addHandler(self._h)
        logging.getLogger("kabal.ui.busy").setLevel(logging.INFO)
        page.on(
            "websocket",
            lambda ws: ws.on(
                "framereceived",
                lambda p: self.frames.append((time.time(), len(p if isinstance(p, (bytes, str)) else str(p)))),
            ),
        )

    def close(self) -> None:
        logging.getLogger("kabal.ui.busy").removeHandler(self._h)
        self.ui.restore()
        self.spans.restore()

    def idle(self, timeout_ms: int = 120_000) -> None:
        # the busy class appears a moment after the click (the request goes to the server first): wait for it to start,
        # tolerating actions that never become busy, then for it to end, then let the browser finish drawing
        with contextlib.suppress(Exception):
            self.page.wait_for_selector("body.kabal-busy", state="attached", timeout=2500)
        self.page.wait_for_selector("body:not(.kabal-busy)", timeout=timeout_ms)
        self.page.wait_for_timeout(500)

    def action(self, label: str, fn: Any) -> None:
        self.page.evaluate(
            "() => { if (window.__perf) { window.__perf.plotly.length = 0; window.__perf.longtasks.length = 0; } }"
        )
        self.spans.clear()
        t_wall = time.time()
        t0 = time.perf_counter()
        fn()
        self.idle()
        total = time.perf_counter() - t0
        perf = self.page.evaluate("() => window.__perf")
        t_end = time.time()
        busy = [b for b in self.busy if t_wall <= b[0] <= t_end]
        frames = [f for f in self.frames if t_wall <= f[0] <= t_end]
        plotly = [p for p in perf["plotly"] if p["ms"] is not None]
        longest = max((d for _s, d in perf["longtasks"]), default=0.0)
        server_busy = sum(b[1] for b in busy)
        ui_exec, ui_wait, ui_n = self.ui.window(t_wall, t_end)
        self.rows.append((
            label, f"{total:6.2f}", f"{server_busy:6.2f}", f"{len(frames)}", f"{sum(n for _t, n in frames) / 1024:8.0f}",
            f"{ui_exec:6.2f}", f"{ui_wait:6.2f}",
            f"{len(plotly)}", f"{sum(p['ms'] for p in plotly) / 1000:6.2f}", f"{sum(p['points'] for p in plotly):7d}", f"{longest / 1000:5.2f}",
        ))  # fmt: skip
        self.detail = (label, busy, plotly, (ui_exec, ui_wait, ui_n), self.spans.span_rows(), self.spans.db_total_ms())

    def report(self, title: str) -> str:
        return fmt_table(
            title, self.rows,
            ("action", "total s", "server busy s", "ws frames", "ws KB", "UI cb exec s", "UI cb wait s", "plotly calls", "plotly s", "points", "longest task s"),
        )  # fmt: skip


def test_browser_flows(page: Page, perf_server: tuple[str, dict[str, str]], capsys: Any) -> None:
    url, _ids = perf_server
    page.set_default_timeout(120_000)
    page.set_default_navigation_timeout(120_000)
    page.set_viewport_size({"width": 1903, "height": 960})
    page.add_init_script(_INIT_JS)
    meter = _Meter(page)
    details: list[str] = []
    try:

        def load() -> None:
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_selector(".kabal-exp-row")

        meter.action("load the app (empty canvas)", load)

        def open_exp(label: str) -> None:
            rows = page.locator(".kabal-exp-row")
            names = {"ZQ6": "ZQ6", "T02": "T02", "XCL08": "XCL08"}
            target = page.locator(f".kabal-exp-row:has-text('{names[label]}') button").first
            if rows.count() and target.count():
                meter.action(f"open experiment {label}", lambda: target.click())
            else:
                raise AssertionError(f"no library row for {label}")

        for lab in ("ZQ6", "T02", "XCL08", "ZQ6"):  # the last one is ZQ6 again (server caches warm)
            open_exp(lab)
            details.append(_detail(meter))

        meter.action(
            "switch to Compare",
            lambda: page.locator(
                ".kabal-mode-switcher button:has-text('Compare'), button:has-text('Compare')"
            ).first.click(),
        )
        details.append(_detail(meter))
        for lab in ("ZQ6", "T02", "XCL08"):
            box = page.locator(f".kabal-exp-row:has-text('{lab}') input[type='checkbox']").first
            meter.action(f"Compare: tick {lab}", lambda b=box: b.check())
            details.append(_detail(meter))
        meter.action("Compare: plot type dQ/dV", lambda: visual_wait.compare_plot(page, "dQ/dV"))
        details.append(_detail(meter))
        meter.action("Compare: back to Profile", lambda: visual_wait.compare_plot(page, "Profile"))
        details.append(_detail(meter))
    finally:
        meter.close()
        with capsys.disabled():
            print("\n" + meter.report("browser flows (real ZQ6 / T02 / XCL08)"))
            print("\n".join(details))


def _detail(meter: _Meter) -> str:
    label, busy, plotly, ui, spans, db_ms = meter.detail
    b = ", ".join(f"{name} {d:.2f}s" for _t, d, name in busy) or "-"
    p = (
        ", ".join(
            f"{x['fn']}[{x['traces']}tr/{x['points']}pt]={x['ms'] / 1000:.2f}s"
            for x in sorted(plotly, key=lambda r: -r["ms"])[:6]
        )
        or "-"
    )
    sp = "; ".join(f"{k} {t.strip()} ms x{n}" for k, t, n in spans[:8]) or "-"
    return (
        f"[perf] detail {label}: server blocks: {b}\n"
        f"[perf]   UI callbacks on the loop: exec {ui[0]:.2f} s in {ui[2]} calls, waited {ui[1]:.2f} s in total; DuckDB {db_ms:.0f} ms\n"
        f"[perf]   spans: {sp}\n[perf]   slowest plotly calls: {p}"
    )
