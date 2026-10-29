"""Phase 9d.1: DRT computation shows progress, is not aborted by the busy watchdog while it advances, and can be cancelled.

A slowed engine stub (a short sleep per spectrum) stands in for the real 1-1.4 s per spectrum, and the watchdog limit is
shortened, so the "longer than 60 s" cases run in about a second.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis import engine
from kabal.core.model import DatasetMetadata, EISSpectrum
from kabal.storage import eis_analysis
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.eis_analysis import DRTCancelled, DRTOptions, EISAnalysisService, KKOptions
from kabal.ui.busy import BusyController, set_busy_controller
from kabal.ui.drt_progress import cancelled_message, compute_drt_task, progress_label

F = np.logspace(-1, 5, 31)
N_SPECTRA = 6
STEP_S = 0.12  # stands in for the 1-1.4 s of a real spectrum


def _points(tau: float, r: float) -> pd.DataFrame:
    z = 10.0 + r / (1 + 1j * 2 * np.pi * F * tau)
    return pd.DataFrame(
        {
            "point_index": range(len(F)),
            "freq_Hz": F,
            "z_re_Ohm": z.real,
            "minus_z_im_Ohm": -z.imag,
            "z_we_ce_re": z.real,
            "minus_z_we_ce_im": -z.imag,
        }
    )


@pytest.fixture(autouse=True)
def restore_global_busy_controller() -> Generator[None, None, None]:
    """The tests install asynchronous controllers; later tests expect the default synchronous one."""
    try:
        yield
    finally:
        set_busy_controller(BusyController(force_async=False))


@pytest.fixture()
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = ProjectDatabase.create_new(tmp_path / "drtp.batdb")
    catalog = CatalogManager(db)
    catalog.create_dataset(DatasetMetadata(dataset_id="ds", name="PEIS", technique="peis", instrument="biologic"))
    for i in range(N_SPECTRA):
        spec = EISSpectrum(
            spectrum_id=f"ds_{i}", dataset_id="ds", spectrum_index=i, cycle=1, time_s=float(i),
            e_dc_V=3.0, i_dc_A=0.0, point_count=len(F), freq_min_Hz=float(F.min()), freq_max_Hz=float(F.max()),
        )  # fmt: skip
        catalog.save_eis_spectrum(spec, _points(0.002 * (i + 1), 40.0 + i))
    real = engine.run_drt
    calls: list[int] = []

    def slow(*a: Any, **k: Any) -> Any:
        time.sleep(STEP_S)
        calls.append(1)
        return real(*a, **k)

    monkeypatch.setattr(eis_analysis.engine, "run_drt", slow)
    svc = EISAnalysisService(catalog)
    svc.engine_calls = calls  # type: ignore[attr-defined]
    yield svc
    db.close()


IDS = [f"ds_{i}" for i in range(N_SPECTRA)]
KK = KKOptions(c0_mode="off")


def test_progress_counts_spectra_per_pass(service) -> None:
    seen: list[tuple[int, int, str]] = []
    out = service.drt(
        IDS, KK, DRTOptions(lambda_mode="gcvtol", same_lambda=True), progress=lambda d, t, p: seen.append((d, t, p))
    )
    assert len(out) == N_SPECTRA
    assert seen[:N_SPECTRA] == [(k, N_SPECTRA, "") for k in range(1, N_SPECTRA + 1)]  # lambda search pass
    assert seen[N_SPECTRA:] == [(k, N_SPECTRA, "common λ") for k in range(1, N_SPECTRA + 1)]  # shared-lambda pass


def test_progress_single_pass_for_manual_lambda_and_cached_spectra_count_too(service) -> None:
    opts = DRTOptions(lambda_mode="manual", lam=1e-3)
    seen: list[tuple[int, int, str]] = []
    service.drt(IDS, KK, opts, progress=lambda d, t, p: seen.append((d, t, p)))
    assert seen == [(k, N_SPECTRA, "") for k in range(1, N_SPECTRA + 1)]
    n_calls = len(service.engine_calls)
    seen.clear()
    service.drt(
        IDS, KK, opts, progress=lambda d, t, p: seen.append((d, t, p))
    )  # all cached: no engine call, still reported
    assert len(service.engine_calls) == n_calls and len(seen) == N_SPECTRA


def test_cancel_stops_after_the_current_spectrum_and_keeps_the_finished_ones(service) -> None:
    opts = DRTOptions(lambda_mode="manual", lam=1e-3)
    done: list[int] = []

    def progress(d: int, _t: int, _p: str) -> None:
        done.append(d)

    with pytest.raises(DRTCancelled) as info:
        service.drt(IDS, KK, opts, progress=progress, should_cancel=lambda: len(done) >= 3)
    assert (info.value.done, info.value.total) == (3, N_SPECTRA)
    assert len(service.engine_calls) == 3  # the 4th spectrum was never started
    cached = service.drt(IDS, KK, opts, compute=False)
    assert sorted(cached) == IDS[:3]  # the three finished spectra are in the cache
    calls_before = len(service.engine_calls)
    full = service.drt(IDS, KK, opts)  # continuing computes only the missing ones
    assert sorted(full) == IDS and len(service.engine_calls) - calls_before == N_SPECTRA - 3


def test_cancel_during_the_common_lambda_pass_reports_the_phase(service) -> None:
    opts = DRTOptions(lambda_mode="gcvtol", same_lambda=True)
    count = {"n": 0}

    def progress(_d: int, _t: int, _p: str) -> None:
        count["n"] += 1

    with pytest.raises(DRTCancelled) as info:
        service.drt(IDS, KK, opts, progress=progress, should_cancel=lambda: count["n"] >= N_SPECTRA + 2)
    assert info.value.phase == "common λ" and (info.value.done, info.value.total) == (2, N_SPECTRA)
    assert "common λ" in cancelled_message(info.value) and "2 of 6 spectra" in cancelled_message(info.value)


def test_labels() -> None:
    assert progress_label(12, 19) == "Computing DRT… 12 of 19 spectra"
    assert progress_label(3, 19, "common λ") == "Computing DRT… common λ: 3 of 19 spectra"


def _run(controller: BusyController, task: Callable[[], Any], done: list[Any], limit_s: float = 15.0) -> None:
    controller.run_busy(task, on_done=done.append, label="Computing DRT…", delay_ms=10, cancellable=True)
    t0 = time.time()
    while controller.is_busy and time.time() - t0 < limit_s:
        time.sleep(0.02)
    assert not controller.is_busy


def test_computation_longer_than_the_watchdog_limit_is_not_aborted_and_shows_progress(
    service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """12 engine runs of 0.12 s = about 1.4 s against a 0.5 s watchdog limit: survives because each spectrum reports progress."""
    monkeypatch.setattr("kabal.ui.busy.WATCHDOG_S", 0.5)
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    error_cb = MagicMock()
    controller.on_error_notification = error_cb
    labels: list[str] = []
    orig = controller.report_progress
    monkeypatch.setattr(controller, "report_progress", lambda text: (labels.append(text), orig(text))[1])
    done: list[Any] = []
    t0 = time.time()
    _run(controller, lambda: compute_drt_task(service, IDS, KK, DRTOptions(), log_name="test"), done)
    assert time.time() - t0 > 0.5 * 2  # really longer than twice the limit
    assert error_cb.called is False
    kind, entries = done[0]
    assert kind == "ok" and len(entries) == N_SPECTRA
    assert labels[0] == "Computing DRT… 1 of 6 spectra" and "Computing DRT… common λ: 6 of 6 spectra" in labels


def test_watchdog_aborts_a_silent_stall_of_the_same_length(service, monkeypatch: pytest.MonkeyPatch) -> None:
    """Control: the same duration with no progress reports is cleared by the watchdog."""
    monkeypatch.setattr("kabal.ui.busy.WATCHDOG_S", 0.3)
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    error_cb = MagicMock()
    controller.on_error_notification = error_cb
    controller.run_busy(lambda: time.sleep(1.0), label="Computing DRT…", delay_ms=10, cancellable=True)
    t0 = time.time()
    while not error_cb.called and time.time() - t0 < 3.0:
        time.sleep(0.02)
    assert error_cb.called is True


def test_cancel_through_the_busy_controller_keeps_finished_spectra(service) -> None:
    controller = BusyController(force_async=True)
    set_busy_controller(controller)
    done: list[Any] = []
    opts = DRTOptions(lambda_mode="manual", lam=1e-3)

    def task() -> Any:
        return compute_drt_task(service, IDS, KK, opts, log_name="test")

    controller.run_busy(task, on_done=done.append, label="Computing DRT…", delay_ms=10, cancellable=True)
    while len(service.engine_calls) < 2:
        time.sleep(0.01)
    controller.request_cancel()  # what the overlay's Cancel button does
    t0 = time.time()
    while controller.is_busy and time.time() - t0 < 10.0:
        time.sleep(0.02)
    kind, payload = done[0]
    assert kind == "cancelled" and isinstance(payload, DRTCancelled)
    assert 2 <= payload.done < N_SPECTRA
    assert len(service.drt(IDS, KK, opts, compute=False)) == payload.done  # all finished ones stayed cached
