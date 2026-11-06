"""Import progress (2026-11-06): the service reports every file, the busy controller carries a label and a fraction to the overlay's bar,
and the watchdog does not abort an import that keeps reporting.

The browser side (overlay visible while the import runs, "Importing k/N · file", bar moving, gone afterwards) is in
``tests/test_visual_import_busy.py``.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui import busy as busy_mod
from kabal.ui.busy import BusyController

DATA = Path("tests/data")
STEM = "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__"
FILES = [DATA / f"{STEM}01_OCV_C04.mpr", DATA / f"{STEM}02_PEIS_C04.mpr", DATA / f"{STEM}03_MB_C04.mpr"]
needs_files = pytest.mark.skipif(not all(f.is_file() for f in FILES), reason="sample .mpr files not present")


# ------------------------------------------------------------------------------------------------------------------ the controller


def test_report_progress_carries_the_label_and_a_clamped_fraction() -> None:
    ctl = BusyController()
    seen: list[tuple[str, float]] = []

    def task() -> None:
        ctl.report_progress("Importing 1/2 · a.mpr", 0.25)
        seen.append((ctl.bridge.label, ctl.bridge.progress))
        ctl.report_progress("Importing 2/2 · b.mpr")  # no fraction: the bar stays where it was
        seen.append((ctl.bridge.label, ctl.bridge.progress))
        ctl.report_progress("Saving", 7.0)  # clamped
        seen.append((ctl.bridge.label, ctl.bridge.progress))

    ctl.run_busy(task, label="Importing…")
    assert seen == [("Importing 1/2 · a.mpr", 0.25), ("Importing 2/2 · b.mpr", 0.25), ("Saving", 1.0)]


def test_a_task_without_progress_has_no_bar_and_progress_outside_a_task_is_ignored() -> None:
    ctl = BusyController()
    ctl.report_progress("nobody is listening", 0.5)  # not busy: ignored
    assert ctl.bridge.progress == -1.0 and ctl.bridge.label == ""
    bars: list[float] = []
    ctl.run_busy(lambda: bars.append(ctl.bridge.progress), label="Loading…")
    assert bars == [-1.0]
    # a fraction from an earlier task does not leak into the next one
    ctl.run_busy(lambda: ctl.report_progress("a", 0.9), label="first")
    later: list[float] = []
    ctl.run_busy(lambda: (ctl.report_progress("b"), later.append(ctl.bridge.progress)), label="second")
    assert later == [-1.0]


def test_hiding_the_overlay_removes_the_bar() -> None:
    ctl = BusyController()
    ctl._is_busy = True  # as inside a running task
    ctl.report_progress("x", 0.5)
    assert ctl.bridge.progress == 0.5
    ctl.hide_overlay()
    assert ctl.bridge.progress == -1.0 and ctl.bridge.label == "" and not ctl.bridge.busy


def test_the_watchdog_does_not_abort_an_import_that_keeps_reporting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(busy_mod, "WATCHDOG_S", 0.4)
    ctl = BusyController(force_async=True)
    errors: list[str] = []
    ctl.on_error_notification = errors.append
    done = []

    def task() -> None:
        for k in range(1, 6):  # 5 files of 0.2 s: 1 s in all, far more than the 0.4 s watchdog
            time.sleep(0.2)
            ctl.report_progress(f"Importing {k}/5 · f{k}.mpr", k / 5)
        done.append(True)

    ctl.run_busy(task, label="Importing 1/5 · f1.mpr", delay_ms=0)
    deadline = time.monotonic() + 5
    while not done and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.3)
    assert done and errors == []  # never cancelled: each file restarted the watchdog


def test_a_task_that_reports_nothing_is_still_cleared_by_the_watchdog(monkeypatch: pytest.MonkeyPatch) -> None:
    """The other side of the same rule: without progress a hung task is cleared (so progress is what keeps an import alive)."""
    monkeypatch.setattr(busy_mod, "WATCHDOG_S", 0.3)
    ctl = BusyController(force_async=True)
    errors: list[str] = []
    ctl.on_error_notification = errors.append
    ctl.run_busy(lambda: time.sleep(0.9), label="Importing…", delay_ms=0)
    deadline = time.monotonic() + 5
    while not errors and time.monotonic() < deadline:
        time.sleep(0.05)
    assert errors and "made no progress" in errors[0]


# ---------------------------------------------------------------------------------------------------------------------- the service


@needs_files
def test_the_service_reports_every_file_then_every_dataset_it_stores(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "p.batdb")
    try:
        events: list[tuple[str, int, int, str]] = []
        res = ImportService(db).import_files(FILES, progress=lambda *a: events.append(a))
        assert not res.failed_files
        reads = [e for e in events if e[0] == "read"]
        stores = [e for e in events if e[0] == "store"]
        assert reads == [("read", k, 3, f.name) for k, f in enumerate(FILES, start=1)]
        assert [e[1:3] for e in stores] == [(1, 3), (2, 3), (3, 3)]
        assert events.index(stores[0]) > events.index(reads[-1])  # reading comes before storing
    finally:
        db.close()


@needs_files
def test_a_failing_progress_callback_never_fails_the_import(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "p.batdb")
    try:

        def boom(*_a: object) -> None:
            raise RuntimeError("display broke")

        res = ImportService(db).import_files(FILES, progress=boom)
        assert not res.failed_files and len(res.imported_files) == 3
    finally:
        db.close()
