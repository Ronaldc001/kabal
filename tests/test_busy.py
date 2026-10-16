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
    assert "timed out after 60 seconds" in error_cb.call_args[0][0]
