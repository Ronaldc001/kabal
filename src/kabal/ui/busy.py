"""Busy indicator and input blocking controller for Kabal UI.

Per specifications:
- Full viewport overlay in light DOM (<div id="kabal-busy">) controlled via body.kabal-busy.
- JS bridge (BusyBridge) drives body.kabal-busy and sets label text in light DOM.
- Heavy work runs off the event loop (thread), UI updates applied on main thread (_safe_execute).
- Overlay hidden in finally (even on exception).
- Actions faster than ~150 ms do not show the overlay (avoids flicker).
- Watchdog timer: if busy > 60 s without progress, clears busy state, logs error, and notifies user. A long task that
  reports progress (``report_progress``, e.g. one DRT spectrum finished) restarts the 60 s, so it is never aborted while
  it keeps advancing.
- Deferred follow-up work (``run_after_busy``): part of a task that is not needed to show the main result (e.g. the EIS card
  after the cycling plots) runs right AFTER the busy task ends, so the overlay is gone and the user sees the main result
  sooner. It runs as a second, overlay-free (``DEFERRED_OVERLAY_DELAY_MS``) task; ``body.kabal-working`` stays on from the
  registration until nothing more is going to run, so tests and scripts can wait for the complete result.
- Determinate progress: ``report_progress(label, fraction)`` also moves a bar under the label (imports: "Importing k/N · file").
  Without a fraction the overlay shows the spinner only.
- Cancellable tasks (``run_busy(..., cancellable=True)``): the overlay shows a Cancel button; the task polls
  ``cancel_requested`` between its units of work and stops after the current one.
- Latest wins: if a trigger arrives while busy, the latest request is queued and executed once the current task ends.
- Run when idle (``run_when_idle(key, ...)``, 2026-11-23): work that must not be lost to "latest wins" (the Library ticks of Compare:
  a second quick tick, queued, was replaced by the Compare load of the first) waits in its own slot per ``key`` (a later request with
  the same key replaces it: the task reads the current state when it runs) and runs once nothing else is queued.
- Detailed logging of start, end, and rejections/queueing with elapsed durations.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
import weakref
from collections.abc import Callable
from typing import Any, ClassVar

import panel as pn
import param

logger = logging.getLogger(__name__)

_GLOBAL_CONTROLLER: BusyController | None = None

#: Seconds a busy task may run without reporting progress before the watchdog clears the busy state.
WATCHDOG_S = 60.0

#: A deferred follow-up shows the overlay only if it runs longer than this (it is meant to run in the background).
DEFERRED_OVERLAY_DELAY_MS = 8000

#: A task whose overlay waits at least this long runs "in the background": it sets ``body.kabal-working`` while it runs.
BACKGROUND_DELAY_MS = 1000


def _safe_execute(
    callback: Callable[[], None],
    doc: Any = None,
    loop: Any = None,
) -> None:
    """Execute callback on Bokeh/Panel event loop if called from worker thread, else synchronously."""
    try:
        # Determine target doc and loop
        target_doc = doc
        if target_doc is None:
            target_doc = getattr(pn.state, "curdoc", None)
        if target_doc is None and _GLOBAL_CONTROLLER is not None:
            target_doc = _GLOBAL_CONTROLLER.active_doc

        target_loop = loop
        if target_loop is None and _GLOBAL_CONTROLLER is not None:
            target_loop = _GLOBAL_CONTROLLER.active_loop

        # If current thread is the session loop thread, execute directly
        current_async_loop = None
        try:
            import asyncio

            current_async_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_async_loop = None

        if target_loop is not None:
            loop_async = getattr(target_loop, "asyncio_loop", None)
            if loop_async is not None and loop_async is current_async_loop:
                callback()
                return

        # If explicit doc with active session context is provided or found
        if target_doc is not None and getattr(target_doc, "session_context", None) is not None:
            target_doc.add_next_tick_callback(callback)
            return

        # Try pn.state.execute
        if hasattr(pn.state, "execute"):
            curdoc = getattr(pn.state, "curdoc", None)
            if curdoc is not None and getattr(curdoc, "session_context", None) is not None:
                pn.state.execute(callback)
                return

        # Try tornado IOLoop ONLY if the loop is currently running
        if target_loop is not None:
            async_loop = getattr(target_loop, "asyncio_loop", None)
            if async_loop is not None and async_loop.is_running():
                target_loop.add_callback(callback)
                return

        # Fallback to direct execution
        callback()
    except Exception:
        logger.exception("Error executing callback on event loop, falling back to direct execution")
        try:
            callback()
        except Exception:
            logger.exception("Fallback callback execution failed")


class BusyBridge(pn.reactive.ReactiveHTML):
    """Client-side JS bridge to toggle light DOM #kabal-busy overlay."""

    busy = param.Boolean(default=False)
    label = param.String(default="")
    cancellable = param.Boolean(default=False)
    cancel_clicks = param.Integer(default=0)
    working = param.Boolean(default=False)  # deferred follow-up work pending or running (no overlay)
    progress = param.Number(default=-1.0)  # 0..1 = progress bar under the label; negative = no bar
    #: bumped when a mode switch (Experiment / Compare / Dashboard) has done its server work: the render guard of kabal.html waits for it
    render_done = param.Integer(default=0)

    _template = """<div id="kabal-busy-bridge" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "busy": """
            if (data.busy) {
            const cancelBtn = document.getElementById('kabal-busy-cancel');
            if (cancelBtn && !cancelBtn.__kabalWired) {
                cancelBtn.__kabalWired = true;
                cancelBtn.addEventListener('click', () => {
                    cancelBtn.disabled = true;
                    data.cancel_clicks = (data.cancel_clicks || 0) + 1;
                });
            }
                document.body.classList.add('kabal-busy');
                window.__kabal_overlay_shown_count = (window.__kabal_overlay_shown_count || 0) + 1;
                window.__kabal_last_busy_label = data.label;
                const el = document.getElementById('kabal-busy-label');
                if (el && data.label) {
                    el.textContent = data.label;
                }
            } else {
                document.body.classList.remove('kabal-busy');
                window.__kabal_overlay_hidden_count = (window.__kabal_overlay_hidden_count || 0) + 1;
                if (window.triggerPlotResize) {
                    [50, 150, 300, 500].forEach(function(d) {
                        setTimeout(window.triggerPlotResize, d);
                    });
                }
            }
        """,
        "working": """
            document.body.classList.toggle('kabal-working', !!data.working);
        """,
        "progress": """
            const bar = document.getElementById('kabal-busy-bar');
            const fill = document.getElementById('kabal-busy-bar-fill');
            const on = data.progress >= 0;
            document.body.classList.toggle('kabal-busy-progress', on);
            if (fill) fill.style.width = on ? (Math.min(1, data.progress) * 100).toFixed(1) + '%' : '0%';
            if (bar) bar.setAttribute('aria-valuenow', on ? String(Math.round(Math.min(1, data.progress) * 100)) : '');
        """,
        "cancellable": """
            document.body.classList.toggle('kabal-busy-cancellable', !!data.cancellable);
            const cb = document.getElementById('kabal-busy-cancel');
            if (cb) cb.disabled = false;
        """,
        "render_done": """
            if (window.kabalRenderGuardDone) window.kabalRenderGuardDone();
        """,
        "label": """
            const el = document.getElementById('kabal-busy-label');
            if (el) {
                el.textContent = data.label || 'Loading…';
            }
        """,
        "render": """
            if (data.busy) {
            const cancelBtn = document.getElementById('kabal-busy-cancel');
            if (cancelBtn && !cancelBtn.__kabalWired) {
                cancelBtn.__kabalWired = true;
                cancelBtn.addEventListener('click', () => {
                    cancelBtn.disabled = true;
                    data.cancel_clicks = (data.cancel_clicks || 0) + 1;
                });
            }
                document.body.classList.add('kabal-busy');
                window.__kabal_overlay_shown_count = (window.__kabal_overlay_shown_count || 0) + 1;
                window.__kabal_last_busy_label = data.label;
                const el = document.getElementById('kabal-busy-label');
                if (el && data.label) {
                    el.textContent = data.label;
                }
            } else {
                document.body.classList.remove('kabal-busy');
                window.__kabal_overlay_hidden_count = (window.__kabal_overlay_hidden_count || 0) + 1;
                if (window.triggerPlotResize) {
                    [50, 150, 300, 500].forEach(function(d) {
                        setTimeout(window.triggerPlotResize, d);
                    });
                }
            }
        """,
    }


class BusyController:
    """Coordinates heavy task execution off the event loop with input blocking and busy overlay."""

    def __init__(self, force_async: bool = False) -> None:
        self.force_async: bool = force_async
        self._is_busy: bool = False
        self._busy_since: float | None = None
        self._current_label: str = ""
        self._lock = threading.RLock()
        self._timer: threading.Timer | None = None
        self._watchdog_timer: threading.Timer | None = None
        self._pending_task: tuple[Callable[[], Any], Callable[[Any], None] | None, str, int] | None = None
        self._cancellable: bool = False
        self._async_running: bool = False
        self._after_busy: list[tuple[Callable[[], Any], str]] = []
        self._when_idle: dict[str, tuple[Callable[[], Any], str]] = {}  # run_when_idle: one slot per key, never dropped
        self._pending_cancellable: bool = False
        self._progress: float = -1.0  # last reported fraction of the running task; negative = none
        self._cancel_event = threading.Event()
        self.bridge = BusyBridge()
        self.bridge.param.watch(lambda _e: self.request_cancel(), "cancel_clicks")
        self._on_error_ref: Callable[[], Callable[[str], None] | None] = lambda: None
        self.active_doc: Any = getattr(pn.state, "curdoc", None)
        self.active_loop: Any = None
        try:
            import tornado.ioloop

            self.active_loop = tornado.ioloop.IOLoop.current()
        except (ImportError, RuntimeError, AttributeError):
            self.active_loop = None

    @property
    def on_error_notification(self) -> Callable[[str], None] | None:
        """Called with a message when a task is aborted by the watchdog (the app's ``notify_error``)."""
        return self._on_error_ref()

    @on_error_notification.setter
    def on_error_notification(self, fn: Callable[[str], None] | None) -> None:
        # A bound method is held weakly (2026-11-23): the module-level controller (``get_busy_controller``) otherwise kept the last
        # app alive through its ``notify_error``, and with it every plot of that app.
        if fn is not None and hasattr(fn, "__self__") and hasattr(fn, "__func__"):
            self._on_error_ref = weakref.WeakMethod(fn)  # type: ignore[assignment]
        else:
            self._on_error_ref = lambda fn=fn: fn

    def dispose(self) -> None:
        """Stop the timers and drop every queued task and callback (the app that owns this controller is closing)."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._cancel_watchdog()
            self._pending_task = None
            self._after_busy = []
            self._when_idle = {}
        self.on_error_notification = None

    @property
    def overlay_pane(self) -> BusyBridge:
        """Alias for bridge to maintain backward compatibility."""
        return self.bridge

    @property
    def is_busy(self) -> bool:
        """True if a task is currently executing."""
        with self._lock:
            return self._is_busy

    @property
    def current_label(self) -> str:
        """Current label displayed on the overlay, or empty string."""
        with self._lock:
            return self._current_label

    @property
    def cancel_requested(self) -> bool:
        """True once the user asked to cancel the running task (it should stop after its current unit of work)."""
        return self._cancel_event.is_set()

    def request_cancel(self) -> None:
        """Ask the running cancellable task to stop after its current unit of work (Cancel button, or code)."""
        with self._lock:
            if not (self._is_busy and self._cancellable) or self._cancel_event.is_set():
                return
            self._cancel_event.set()
            label = f"{self._current_label} — cancelling after the current step…"
            self._current_label = label
        logger.info("run_busy CANCEL requested")
        _safe_execute(lambda: setattr(self.bridge, "label", label))

    def report_progress(self, label: str, fraction: float | None = None) -> None:
        """Show ``label`` on the overlay and restart the watchdog: a task that keeps reporting progress is not aborted.

        ``fraction`` (0..1) also moves the progress bar under the label; without it the bar is left as it is (hidden unless an earlier
        call gave a fraction). Call from the worker thread of a ``run_busy`` task (e.g. after each finished spectrum, or when each file of
        an import starts). Ignored when not busy.
        """
        with self._lock:
            if not self._is_busy:
                return
            if self._cancel_event.is_set():
                label = f"{label} — cancelling after the current step…"
            self._current_label = label
            if fraction is not None:
                self._progress = min(1.0, max(0.0, float(fraction)))
            progress = self._progress
            self._start_watchdog()

        def _apply() -> None:
            self.bridge.param.update(label=label, progress=progress)

        _safe_execute(_apply)

    def show_overlay(self, label: str) -> None:
        """Display the busy overlay with label via the client-side bridge."""
        with self._lock:
            self._current_label = label
            cancellable = self._cancellable
            progress = self._progress
        self.bridge.label = label
        self.bridge.cancellable = cancellable
        self.bridge.progress = progress
        self.bridge.busy = True

    def hide_overlay(self) -> None:
        """Hide the busy overlay via the client-side bridge."""
        self.bridge.busy = False
        self.bridge.label = ""
        self.bridge.cancellable = False
        self.bridge.progress = -1.0
        with self._lock:
            self._current_label = ""
            self._progress = -1.0

    def _start_watchdog(self) -> None:
        """(Re)start the watchdog timer (``WATCHDOG_S``) that recovers from hung tasks."""
        if self._watchdog_timer is not None:
            self._watchdog_timer.cancel()
        self._watchdog_timer = threading.Timer(WATCHDOG_S, self._on_watchdog_timeout)
        self._watchdog_timer.daemon = True
        self._watchdog_timer.start()

    def _cancel_watchdog(self) -> None:
        """Cancel running watchdog timer."""
        if self._watchdog_timer is not None:
            self._watchdog_timer.cancel()
            self._watchdog_timer = None

    def _on_watchdog_timeout(self) -> None:
        """Watchdog callback triggered when a busy task exceeds 60 seconds."""
        label = ""
        elapsed = WATCHDOG_S
        with self._lock:
            if not self._is_busy:
                return
            label = self._current_label
            if self._busy_since:
                elapsed = time.time() - self._busy_since
            logger.error(
                "run_busy WATCHDOG TIMEOUT: '%s' ran for %.3fs (no progress for %.0fs). Force clearing busy state.",
                label,
                elapsed,
                WATCHDOG_S,
            )
            self._is_busy = False
            self._async_running = False
            self._after_busy = []
            self._busy_since = None
            self._current_label = ""
            self._pending_task = None
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

        def _clear_ui() -> None:
            self.bridge.working = False
            self.hide_overlay()
            notify = self.on_error_notification
            if notify:
                notify(
                    f"Task '{label}' made no progress for {WATCHDOG_S:g} seconds and was cancelled."
                )

        _safe_execute(_clear_ui)

    def run_when_idle(self, key: str, task: Callable[[], Any], label: str) -> bool:
        """Run ``task`` as a busy task now (returns True), or, while busy, once nothing else is queued (returns False).

        Unlike a queued ``run_busy`` the request is never replaced by a different task ("latest wins"); a later request with the same
        ``key`` replaces this one, so ``task`` should read the current state when it runs (it then covers every request it replaced)."""
        with self._lock:
            if self._is_busy:
                self._when_idle[key] = (task, label)
                logger.info("run_when_idle QUEUED: '%s' (key %s) while busy with '%s'", label, key, self._current_label)
                return False
        return self.run_busy(task, label=label)

    def _take_when_idle(self) -> list[tuple[Callable[[], Any], str]]:
        """The run-when-idle tasks, emptied (call under the lock once nothing else is queued)."""
        items = list(self._when_idle.values())
        self._when_idle = {}
        return items

    def _start_when_idle(self, items: list[tuple[Callable[[], Any], str]]) -> None:
        def _runner() -> None:
            for fn, name in items:
                try:
                    fn()
                except Exception:
                    logger.exception("Error in run-when-idle task '%s'", name)

        self.run_busy(_runner, label=items[-1][1])

    def run_after_busy(self, task: Callable[[], Any], label: str, on_defer: Callable[[], None] | None = None) -> bool:
        """Run ``task`` once the current busy task has ended (returns True), or right now when there is none (False).

        Call from inside a ``run_busy`` task for work that is not needed to show its main result. ``on_defer`` is called
        (in the calling thread) only when the work really is deferred, e.g. to show a lightweight placeholder. In
        synchronous mode (no session: unit tests) the task simply runs inline, so results are identical.
        """
        with self._lock:
            defer = self._is_busy and self._async_running
            if defer:
                self._after_busy.append((task, label))
        if not defer:
            task()
            return False
        if on_defer is not None:
            on_defer()
        _safe_execute(lambda: setattr(self.bridge, "working", True))
        return True

    def _start_deferred(self, items: list[tuple[Callable[[], Any], str]]) -> None:
        """Run the deferred follow-ups of a finished busy task as one overlay-free task (called on the event loop)."""

        def _runner() -> None:
            for fn, name in items:
                try:
                    fn()
                except Exception:
                    logger.exception("Error in deferred task '%s'", name)

        self.run_busy(_runner, label=items[-1][1], delay_ms=DEFERRED_OVERLAY_DELAY_MS)

    def run_busy(
        self,
        task: Callable[[], Any],
        on_done: Callable[[Any], None] | None = None,
        label: str = "Loading…",
        delay_ms: int = 150,
        cancellable: bool = False,
    ) -> bool:
        """Run heavy task off the event loop, showing overlay if it exceeds delay_ms.

        Args:
            task: Heavy callable executed in a background worker thread. May return
                a value to pass to on_done, or a callable to execute on the main thread.
            on_done: Optional callback run on the main thread with task's return value.
            label: Text to display in the spinner overlay (e.g. 'Computing dQ/dV…').
            delay_ms: Milliseconds to wait before showing visual overlay (default 150 ms).
            cancellable: Show a Cancel button; the task polls ``cancel_requested`` and reports ``report_progress``.

        Returns:
            True if task was accepted and started immediately, False if queued under latest wins.
        """
        now = time.time()
        with self._lock:
            if self._is_busy:
                elapsed = (now - self._busy_since) if self._busy_since else 0.0
                logger.info(
                    "run_busy REJECTION/QUEUED: '%s' arriving while busy with '%s' (flag set for %.3fs) -> applying latest wins",
                    label,
                    self._current_label,
                    elapsed,
                )
                self._pending_task = (task, on_done, label, delay_ms)
                self._pending_cancellable = cancellable
                return False

            self._cancellable = cancellable
            self._cancel_event.clear()
            self._progress = -1.0
            self._is_busy = True
            self._busy_since = now
            self._current_label = label
            self._start_watchdog()

        logger.info("run_busy START: '%s' (thread=%s)", label, threading.current_thread().name)

        # Capture curdoc and tornado loop from current calling thread, falling back to active session doc/loop
        curdoc = getattr(pn.state, "curdoc", None)
        loop = None
        try:
            import tornado.ioloop

            loop = tornado.ioloop.IOLoop.current()
        except (ImportError, RuntimeError, AttributeError):
            loop = None

        with self._lock:
            if curdoc is not None:
                self.active_doc = curdoc
            doc = curdoc or self.active_doc

            if loop is not None:
                self.active_loop = loop
            else:
                loop = self.active_loop

        # In synchronous unit tests (no server doc attached and force_async=False),
        # execute synchronously to prevent test race conditions.
        if doc is None and not self.force_async:
            self._cancel_watchdog()
            logger.info("run_busy START (sync): '%s' (thread=%s)", label, threading.current_thread().name)
            result = None
            exc: Exception | None = None
            task_start = time.time()
            try:
                result = task()
            except Exception as e:
                logger.exception("Error during sync busy task '%s'", label)
                exc = e
            finally:
                with self._lock:
                    self._is_busy = False
                    self._busy_since = None
                    self._current_label = ""
                    self._cancel_watchdog()
                    next_task = self._pending_task
                    next_cancellable = self._pending_cancellable
                    self._pending_task = None
                    self._pending_cancellable = False
                    idle = self._take_when_idle() if next_task is None else []
                duration = time.time() - task_start
                logger.info("run_busy END (sync): '%s' (duration=%.3fs)", label, duration)

                if exc is None:
                    if on_done is not None:
                        on_done(result)
                    elif callable(result):
                        result()
                elif exc is not None:
                    raise exc

                if next_task is not None:
                    p_task, p_on_done, p_label, p_delay = next_task
                    self.run_busy(
                        p_task, on_done=p_on_done, label=p_label, delay_ms=p_delay, cancellable=next_cancellable
                    )
                if idle:
                    self._start_when_idle(idle)
            return True

        with self._lock:
            self._async_running = True
        if delay_ms >= BACKGROUND_DELAY_MS:
            # a task that runs without the overlay (a Compare load, a deferred follow-up) still marks the page as working, so a script or
            # test that waits for the complete result (``body:not(.kabal-working)``) does not read the page while it runs (2026-11-23:
            # a plot chosen during a Compare load was queued behind it while the page looked idle); cleared when nothing more runs
            _safe_execute(lambda: setattr(self.bridge, "working", True), doc=doc, loop=loop)

        def _delayed_show() -> None:
            with self._lock:
                if not self._is_busy:
                    return
                shown = self._current_label or label
            _safe_execute(lambda: self.show_overlay(shown), doc=doc, loop=loop)

        if delay_ms > 0:
            self._timer = threading.Timer(delay_ms / 1000.0, _delayed_show)
            self._timer.daemon = True
            self._timer.start()
        else:
            _delayed_show()

        def _worker() -> None:
            result = None
            exc: Exception | None = None
            task_start = time.time()
            try:
                result = task()
            except Exception as e:
                logger.exception("Error during busy task '%s'", label)
                exc = e
            finally:
                with self._lock:
                    if self._timer is not None:
                        self._timer.cancel()
                        self._timer = None

                def _finalize() -> None:
                    next_task = None
                    try:
                        if exc is None:
                            if on_done is not None:
                                on_done(result)
                            elif callable(result):
                                result()
                    except Exception:
                        logger.exception("Error executing on_done for '%s'", label)
                    finally:
                        self.hide_overlay()
                        duration = time.time() - task_start
                        with self._lock:
                            self._is_busy = False
                            self._async_running = False
                            self._busy_since = None
                            self._current_label = ""
                            self._cancel_watchdog()
                            next_task = self._pending_task
                            next_cancellable = self._pending_cancellable
                            self._pending_task = None
                            self._pending_cancellable = False
                            deferred = self._after_busy
                            self._after_busy = []
                            idle = self._take_when_idle() if next_task is None and not deferred else []
                        logger.info("run_busy END: '%s' (duration=%.3fs)", label, duration)
                        if next_task is None and not deferred and not idle:
                            self.bridge.working = False  # nothing more is going to run

                        if next_task is not None:
                            p_task, p_on_done, p_label, p_delay = next_task
                            logger.info("run_busy executing queued task (latest wins): '%s'", p_label)
                            self.run_busy(
                                p_task, on_done=p_on_done, label=p_label, delay_ms=p_delay, cancellable=next_cancellable
                            )
                        if deferred:
                            self._start_deferred(deferred)
                        if idle:
                            self._start_when_idle(idle)

                _safe_execute(_finalize, doc=doc, loop=loop)

        run_ctx = contextvars.copy_context()  # the worker keeps context values set by the caller (for example a plot's potential scale)
        thread = threading.Thread(target=lambda: run_ctx.run(_worker), daemon=True, name=f"kabal-busy-{label}")
        thread.start()
        return True


def get_busy_controller() -> BusyController:
    """Get the active global BusyController instance."""
    global _GLOBAL_CONTROLLER
    if _GLOBAL_CONTROLLER is None:
        _GLOBAL_CONTROLLER = BusyController()
    return _GLOBAL_CONTROLLER


def set_busy_controller(controller: BusyController | None) -> None:
    """Set the active global BusyController instance (``None``: none; the next ``get_busy_controller`` makes a fresh one)."""
    global _GLOBAL_CONTROLLER
    _GLOBAL_CONTROLLER = controller


def run_busy(
    task: Callable[[], Any],
    on_done: Callable[[Any], None] | None = None,
    label: str = "Loading…",
    delay_ms: int = 150,
    cancellable: bool = False,
) -> bool:
    """Convenience helper delegating to the active BusyController."""
    return get_busy_controller().run_busy(
        task, on_done=on_done, label=label, delay_ms=delay_ms, cancellable=cancellable
    )
