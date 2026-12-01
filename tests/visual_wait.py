"""Shared waiting helper of the visual tests (Phase 9d.1 step 8).

The old pattern ``page.wait_for_timeout(300)`` + ``wait_for_selector("body:not(.kabal-busy)")`` has a race: the busy flag
appears a moment *after* the click (the request goes to the server first) and drops between queued server blocks
("latest wins"), so a check could run while a redraw was still on its way. Measured on the legend test: at the last
overlap check of every run a server block was in flight and the page still showed the busy flag.

``idle`` waits for the busy flag to START (tolerating actions that never become busy), then to END, then until Plotly has
drawn nothing for a quiet period (the probe below counts ``Plotly.react`` / ``newPlot`` calls still in flight and the
time of the last draw), and finally re-checks that the app did not become busy again meanwhile. Deferred follow-up work of a busy task (the EIS
card after the cycling plots) keeps ``body.kabal-working`` on and is waited for as well.
"""

from __future__ import annotations

import contextlib
import time

from playwright.sync_api import Page

#: Installed before the first navigation: counts Plotly draws in flight and remembers when the last one finished.
PROBE_JS = """
(() => {
  window.__kabalDraw = { inflight: 0, last: 0, count: 0 };
  const wrap = (P) => {
    if (!P || P.__kabalWaitWrapped) return;
    P.__kabalWaitWrapped = true;
    for (const fn of ['react', 'newPlot']) {
      const orig = P[fn];
      if (typeof orig !== 'function') continue;
      P[fn] = function () {
        const d = window.__kabalDraw;
        d.inflight++; d.count++;
        const done = () => { d.inflight--; d.last = performance.now(); };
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

_STATE_JS = """() => ({
  busy: document.body.classList.contains('kabal-busy') || document.body.classList.contains('kabal-rendering'),
  working: document.body.classList.contains('kabal-working'),
  inflight: window.__kabalDraw ? window.__kabalDraw.inflight : 0,
  quiet: window.__kabalDraw ? performance.now() - window.__kabalDraw.last : 1e9,
})"""


def install(page: Page) -> None:
    """Install the Plotly probe; call before the first ``page.goto`` of the page (idempotent per page)."""
    if getattr(page, "_kabal_probe_installed", False):
        return
    page.add_init_script(PROBE_JS)
    page._kabal_probe_installed = True  # type: ignore[attr-defined]


def idle(
    page: Page,
    start_timeout_ms: int = 2500,
    end_timeout_ms: int = 60_000,
    quiet_ms: int = 400,
    settle_timeout_ms: int = 10_000,
) -> None:
    """Wait until the app has started and finished the work of the last action and the plots have stopped redrawing."""
    with contextlib.suppress(Exception):  # an action may never become busy (cached, or too short to catch)
        page.wait_for_selector("body.kabal-busy", state="attached", timeout=start_timeout_ms)
    page.wait_for_selector("body:not(.kabal-busy)", timeout=end_timeout_ms)
    deadline = time.monotonic() + settle_timeout_ms / 1000.0
    stable = 0
    while time.monotonic() < deadline:
        st = page.evaluate(_STATE_JS)
        if not st["busy"] and not st["working"] and st["inflight"] == 0 and st["quiet"] >= quiet_ms:
            stable += 1
            if stable >= 2:  # two consecutive quiet readings: not between two queued blocks
                return
        else:
            stable = 0
            if st["busy"]:  # the next queued block started: wait for it as well
                page.wait_for_selector("body:not(.kabal-busy)", timeout=end_timeout_ms)
            elif st["working"]:  # deferred follow-up work (e.g. the EIS card after the cycling plots)
                page.wait_for_selector("body:not(.kabal-working)", timeout=end_timeout_ms)
        page.wait_for_timeout(120)


#: the XRD plot types are views inside the XRD controls (the "XRD" button opens them)
XRD_VIEW_OF = {
    "XRD cascade": "Cascade",
    "XRD overlay": "Overlay",
    "XRD vs state of charge": "vs state of charge",
    "XRD heatmap vs potential": "Heatmap vs potential",
    "XRD difference": "Difference",
    "XRD phase evolution": "Phase evolution",
    "XRD operando": "Operando",
}


def assert_viewport(page: Page, width: int, height: int) -> None:
    """The browser window really has the size the test asked for (read from the page, not assumed)."""
    got = page.evaluate("[window.innerWidth, window.innerHeight]")
    assert list(got) == [width, height], f"viewport is {got}, the test asked for {[width, height]}"


def open_plot_card(page: Page) -> None:
    """The plot-type card of the Compare side panel folds up after a choice: open it if it is folded."""
    card = page.locator(".kabal-compare-plot-card").first
    card.wait_for(state="attached", timeout=10000)
    if not card.locator(".kabal-xrd-section-body").first.is_visible():
        card.locator(".kabal-xrd-section-toggle button").first.click()
        idle(page, start_timeout_ms=300)


def close_plot_card(page: Page) -> None:
    """Fold the plot-type card if it is open (it folds by itself only when the choice changes the plot)."""
    idle(page, start_timeout_ms=500)
    page.wait_for_timeout(400)  # a click on the selected button folds the card after a round trip to the server
    card = page.locator(".kabal-compare-plot-card").first
    if card.locator(".kabal-xrd-section-body").first.is_visible():
        card.locator(".kabal-xrd-section-toggle button").first.click()
        idle(page, start_timeout_ms=300)


def compare_plot(page: Page, label: str) -> None:
    """Choose the plot of the Compare side panel: one of its plot buttons (an XRD type: the XRD button, then the view selector)."""
    open_plot_card(page)
    buttons = page.locator(".kabal-compare-plot-buttons")
    if label in XRD_VIEW_OF:
        buttons.get_by_text("XRD", exact=True).first.click()
        page.locator(".kabal-xrd-view-select select").first.select_option(label=XRD_VIEW_OF[label])
    else:
        buttons.get_by_text(label, exact=True).first.click()


def open_experiments(page: Page) -> None:
    """Expand the collapsible "Experiments (N)" row of the Compare-only section (chips and placeholder live under it)."""
    toggle = page.locator(".kabal-compare-experiments-toggle button").first
    toggle.wait_for(state="visible", timeout=10000)
    if "▸" in toggle.inner_text():
        toggle.click()
        page.locator(".kabal-compare-top-bar").first.wait_for(state="visible", timeout=10000)


def open_section(page: Page, css: str) -> None:
    """Open a collapsible XRD control section (class ``css``) if it is collapsed."""
    sec = page.locator(f".{css}").first
    if not sec.locator(".kabal-xrd-section-body").first.is_visible():
        sec.locator(".kabal-xrd-section-toggle button").first.click()
        idle(page, start_timeout_ms=300)


def interrupt_limit(request: object, default: float = 60.0, margin: float = 15.0) -> float:
    """Seconds after which a test's last-resort ``interrupt_main`` timer fires (2026-12-01): never before pytest-timeout.

    The visual files' autouse timers raised KeyboardInterrupt at a fixed 60 s, also in tests with a longer ``timeout`` marker or run
    with a longer ``-o timeout``; the interrupt landed inside a Playwright call and the browser context's teardown (``tracing.stop``)
    then spun with the GIL held, so nothing could stop the file before the runner's 30-minute deadline. pytest-timeout ends a stuck
    test cleanly (stacks dumped, process exit), so the interrupt now waits for it: the test's marker, else ``--timeout``, else the ini
    ``timeout``, plus ``margin``; at least ``default``."""
    node = getattr(request, "node", None)
    config = getattr(request, "config", None)
    marker = node.get_closest_marker("timeout") if node is not None else None
    value = None
    if marker is not None and marker.args:
        value = marker.args[0]
    if value is None and config is not None:
        value = config.getoption("timeout", None)
        if value is None:
            try:
                value = config.getini("timeout")
            except (ValueError, KeyError):
                value = None
    try:
        seconds = float(value) if value not in (None, "") else 0.0
    except (TypeError, ValueError):
        seconds = 0.0
    return max(default, seconds + margin) if seconds > 0 else default
