"""Unit tests for BusyController and run_busy.

Verifies:
- Busy indicator lifecycle: start, end, overlay toggling.
- Exception safety: busy flag cleared and overlay hidden even on failure.
- Anti-flicker behavior: tasks faster than delay_ms do not display overlay.
- Latest-wins concurrency: triggers arriving while busy are queued with latest overwriting earlier ones.
- Watchdog timer: hung tasks (> 60s) are forcefully cleared with error notification.
"""

from __future__ import annotations

import time
from collections.abc import Generator
from typing import Any
from unittest.mock import MagicMock

import pytest

from kabal.ui.busy import BusyController, set_busy_controller


@pytest.fixture(autouse=True)
def restore_global_busy_controller() -> Generator[None, None, None]:
    try:
        yield
    finally:
        set_busy_controller(BusyController(force_async=False))


def test_busy_controller_lifecycle() -> None:
    controller = BusyController(force_async=True)
    set_busy_controller(controller)

    executed = False

    def task() -> str:
        nonlocal executed
        time.sleep(0.05)
        executed = True
        return "result_ok"

    done_val = None

    def on_done(val: Any) -> None:
        nonlocal done_val
        done_val = val

    accepted = controller.run_busy(task, on_done=on_done, label="Testing…", delay_ms=10)
    assert accepted is True
    assert controller.is_busy is True

    # Wait for task completion
    t0 = time.time()
    while controller.is_busy:
        if time.time() - t0 > 3.0:
            raise TimeoutError("Task took too long to complete")
        time.sleep(0.02)

    assert executed is True
    assert done_val == "result_ok"
    assert controller.is_busy is False
    assert controller.bridge.busy is False


def test_busy_controller_exception_safety() -> None:
    controller = BusyController(force_async=True)

    def bad_task() -> None:
        time.sleep(0.02)
        raise RuntimeError("Task failed")

    accepted = controller.run_busy(bad_task, label="Failing task…", delay_ms=10)
    assert accepted is True

    t0 = time.time()
    while controller.is_busy:
        if time.time() - t0 > 3.0:
            raise TimeoutError("Task took too long to complete")
        time.sleep(0.02)

    # Busy flag must be cleared even when task raises
    assert controller.is_busy is False
    assert controller.bridge.busy is False


def test_busy_controller_anti_flicker() -> None:
    controller = BusyController(force_async=True)

    def fast_task() -> None:
        time.sleep(0.01)

    accepted = controller.run_busy(fast_task, label="Fast task…", delay_ms=150)
    assert accepted is True

    t0 = time.time()
    while controller.is_busy:
        if time.time() - t0 > 3.0:
            raise TimeoutError("Task took too long to complete")
        time.sleep(0.01)

    # Since task finished in 10ms (< 150ms), bridge.busy should never have become True
    assert controller.bridge.busy is False
    assert controller.is_busy is False


def test_busy_controller_latest_wins() -> None:
    controller = BusyController(force_async=True)

    task1_finish = False
    task1_running = False

    def task1() -> None:
        nonlocal task1_running
        task1_running = True
        while not task1_finish:
            time.sleep(0.01)

    task2_ran = False

    def task2() -> None:
        nonlocal task2_ran
        task2_ran = True

    task3_ran = False

    def task3() -> None:
        nonlocal task3_ran
        task3_ran = True

    # 1. Start task 1
    assert controller.run_busy(task1, label="Task 1", delay_ms=10) is True
    while not task1_running:
        time.sleep(0.01)
    assert controller.is_busy is True

    # 2. Trigger task 2 while busy -> should be queued
    assert controller.run_busy(task2, label="Task 2", delay_ms=10) is False

    # 3. Trigger task 3 while busy -> should overwrite task 2 (latest wins)
    assert controller.run_busy(task3, label="Task 3", delay_ms=10) is False

    # 4. Release task 1
    task1_finish = True

    # 5. Wait for task 3 to run and complete
    t0 = time.time()
    while controller.is_busy or not task3_ran:
        if time.time() - t0 > 3.0:
            raise TimeoutError("Latest wins task failed to execute")
        time.sleep(0.02)

    assert task2_ran is False, "Task 2 should have been overwritten by Task 3"
    assert task3_ran is True, "Task 3 (latest) should have been executed"
    assert controller.is_busy is False


def test_busy_controller_sync_mode() -> None:
    controller = BusyController(force_async=False)
    executed = False

    def task() -> str:
        nonlocal executed
        executed = True
        return "sync_ok"

    done_val = None

    def on_done(val: Any) -> None:
        nonlocal done_val
        done_val = val

    accepted = controller.run_busy(task, on_done=on_done, label="Sync task…")
    assert accepted is True
    assert executed is True
    assert done_val == "sync_ok"
    assert controller.is_busy is False


def test_busy_controller_watchdog_timeout() -> None:
    controller = BusyController(force_async=True)
    error_cb = MagicMock()
    controller.on_error_notification = error_cb

    # Simulate hung state
    controller._is_busy = True
    controller._current_label = "Hung task"
    controller._busy_since = time.time() - 65.0
    controller.bridge.busy = True

    # Fire watchdog
    controller._on_watchdog_timeout()

    assert controller.is_busy is False
    assert controller.bridge.busy is False
    assert error_cb.called is True
    assert "made no progress for 60 seconds" in error_cb.call_args[0][0]


def _wait_idle(controller: BusyController, limit_s: float = 6.0) -> None:
    t0 = time.time()
    while controller.is_busy:
        if time.time() - t0 > limit_s:
            raise TimeoutError("busy task did not finish")
        time.sleep(0.02)


def test_watchdog_does_not_abort_a_task_that_keeps_reporting_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    """A task much longer than the watchdog limit survives while each step reports progress (limit shortened to 0.4 s)."""
    monkeypatch.setattr("kabal.ui.busy.WATCHDOG_S", 0.4)
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    error_cb = MagicMock()
    controller.on_error_notification = error_cb
    done: list[Any] = []

    def task() -> str:
        for k in range(1, 9):  # 8 steps x 0.15 s = 1.2 s: three times the limit
            time.sleep(0.15)
            controller.report_progress(f"Computing DRT… {k} of 8 spectra")
        return "finished"

    controller.run_busy(task, on_done=done.append, label="Computing DRT…", delay_ms=10)
    _wait_idle(controller)
    assert done == ["finished"]
    assert error_cb.called is False
    assert controller.bridge.busy is False


def test_watchdog_still_aborts_a_task_without_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("kabal.ui.busy.WATCHDOG_S", 0.3)
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    error_cb = MagicMock()
    controller.on_error_notification = error_cb

    def task() -> None:
        time.sleep(0.8)  # no report_progress

    controller.run_busy(task, label="Silent task…", delay_ms=10)
    t0 = time.time()
    while not error_cb.called and time.time() - t0 < 3.0:
        time.sleep(0.02)
    assert error_cb.called is True and "made no progress" in error_cb.call_args[0][0]


def test_report_progress_updates_the_overlay_label() -> None:
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    seen: list[str] = []

    def task() -> None:
        controller.report_progress("Computing DRT… 12 of 19 spectra")
        seen.append(controller.current_label)

    controller.run_busy(task, label="Computing DRT…", delay_ms=10)
    _wait_idle(controller)
    assert seen == ["Computing DRT… 12 of 19 spectra"]
    controller.report_progress("ignored when idle")  # not busy: no effect, no error
    assert controller.current_label == ""


def test_cancel_request_reaches_a_cancellable_task_and_is_cleared_for_the_next() -> None:
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    steps: list[int] = []
    started = []

    def task() -> str:
        started.append(1)
        for k in range(100):
            if controller.cancel_requested:
                return "cancelled"
            steps.append(k)
            time.sleep(0.02)
        return "complete"

    results: list[Any] = []
    controller.run_busy(task, on_done=results.append, label="Computing DRT…", delay_ms=10, cancellable=True)
    while not steps:
        time.sleep(0.01)
    controller.request_cancel()
    assert "cancelling" in controller.current_label
    _wait_idle(controller)
    assert results == ["cancelled"] and len(steps) < 100
    assert controller.bridge.cancellable is False

    # next task starts with a clean flag
    controller.run_busy(
        lambda: controller.cancel_requested, on_done=results.append, label="Next…", delay_ms=10, cancellable=True
    )
    _wait_idle(controller)
    assert results[-1] is False


def test_cancel_is_ignored_for_a_task_that_is_not_cancellable() -> None:
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    seen: list[bool] = []

    def task() -> None:
        time.sleep(0.1)
        seen.append(controller.cancel_requested)

    controller.run_busy(task, label="Plain task…", delay_ms=10)
    controller.request_cancel()
    _wait_idle(controller)
    assert seen == [False]


def test_run_after_busy_runs_inline_without_a_session() -> None:
    controller = BusyController(force_async=False)
    set_busy_controller(controller)
    order: list[str] = []
    deferred = []

    def task() -> None:
        order.append("task start")
        deferred.append(
            controller.run_after_busy(
                lambda: order.append("follow-up"), "Later…", on_defer=lambda: order.append("placeholder")
            )
        )
        order.append("task end")

    controller.run_busy(task, label="Main…")
    assert deferred == [False]
    assert order == ["task start", "follow-up", "task end"]  # same order as before: no placeholder, nothing deferred


def test_run_after_busy_defers_until_the_busy_task_ended() -> None:
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    order: list[str] = []
    overlay_at_followup: list[bool] = []
    working_at_followup: list[bool] = []

    def follow_up() -> None:
        order.append("follow-up")
        overlay_at_followup.append(controller.bridge.busy)
        working_at_followup.append(controller.bridge.working)

    def task() -> str:
        order.append("task start")
        assert controller.run_after_busy(follow_up, "Later…", on_defer=lambda: order.append("placeholder")) is True
        order.append("task end")
        return "main result"

    results: list[Any] = []
    controller.run_busy(task, on_done=results.append, label="Main…", delay_ms=10)
    _wait_idle(controller)
    t0 = time.time()
    while "follow-up" not in order and time.time() - t0 < 5.0:
        time.sleep(0.02)
    _wait_idle(controller)
    assert order == ["task start", "placeholder", "task end", "follow-up"]
    assert results == ["main result"]
    assert overlay_at_followup == [False]  # the overlay of the main task was already hidden
    assert working_at_followup == [True]  # but waiting scripts can see that more work is running
    t0 = time.time()
    while controller.bridge.working and time.time() - t0 < 3.0:
        time.sleep(0.02)
    assert controller.bridge.working is False


def test_run_after_busy_outside_a_task_runs_inline() -> None:
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    ran: list[int] = []
    assert controller.run_after_busy(lambda: ran.append(1), "x") is False
    assert ran == [1]


def test_run_when_idle_is_never_replaced_by_a_later_busy_task() -> None:
    """2026-11-23: a request that waits in the run-when-idle slot survives "latest wins" (a second quick Library tick was replaced by
    the Compare load of the first); it runs once nothing else is queued, after the queued task; one request per key (the latest)."""
    controller = BusyController(force_async=True)
    release = False
    started = False
    order: list[str] = []

    def first() -> None:
        nonlocal started
        started = True
        while not release:
            time.sleep(0.01)
        order.append("first")

    assert controller.run_busy(first, label="first", delay_ms=10) is True
    while not started:
        time.sleep(0.01)
    assert controller.run_when_idle("ticks", lambda: order.append("tick A"), "tick") is False
    assert controller.run_when_idle("ticks", lambda: order.append("tick B"), "tick") is False  # same key: replaces A
    assert controller.run_busy(lambda: order.append("load"), label="load", delay_ms=10) is False  # queued busy task
    release = True
    t0 = time.time()
    while controller.is_busy or "tick B" not in order:
        if time.time() - t0 > 3.0:
            raise TimeoutError(f"the run-when-idle task did not run: {order}")
        time.sleep(0.02)
    assert order == ["first", "load", "tick B"]
    # not busy: it runs at once
    assert controller.run_when_idle("ticks", lambda: order.append("now"), "tick") is True
    t0 = time.time()
    while controller.is_busy or "now" not in order:
        if time.time() - t0 > 3.0:
            raise TimeoutError(f"the run-when-idle task did not run: {order}")
        time.sleep(0.02)


def test_run_when_idle_runs_inline_without_a_session() -> None:
    controller = BusyController()
    ran: list[int] = []
    controller.run_when_idle("k", lambda: ran.append(1), "x")
    assert ran == [1]
