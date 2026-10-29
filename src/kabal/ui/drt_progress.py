"""Running a DRT computation from the UI: progress on the busy overlay, watchdog reset per spectrum, Cancel (Phase 9d.1).

Both DRT cards (Experiment and Compare) call :func:`compute_drt_task` from their background task. It reports
"Computing DRT… 12 of 19 spectra" after each finished spectrum (this also restarts the 60 s busy watchdog, so a long
computation is never aborted while it advances) and stops after the current spectrum when the user presses Cancel.
Spectra finished before a cancel stay in the DRT cache.
"""

from __future__ import annotations

import html
import logging
from typing import Any

from kabal.storage.eis_analysis import DRTCancelled, DRTOptions, EISAnalysisService, KKOptions
from kabal.ui.busy import get_busy_controller

logger = logging.getLogger(__name__)


def progress_label(done: int, total: int, phase: str = "") -> str:
    """Overlay text for ``done`` of ``total`` spectra of the current pass (``phase`` "common λ" for the second pass)."""
    where = f"{phase}: " if phase else ""
    return f"Computing DRT… {where}{done} of {total} spectra"


def cancelled_message(exc: DRTCancelled) -> str:
    """Status text after a cancel (HTML-safe): what was kept and how to continue."""
    where = f" in the {html.escape(exc.phase)} pass" if exc.phase else ""
    return (
        f"Cancelled after {exc.done} of {exc.total} spectra{where}. Finished spectra are kept: "
        "click <b>&nbsp;Compute DRT&nbsp;</b> again to continue."
    )


def compute_drt_task(
    svc: EISAnalysisService, ids: list[str], kk_opts: KKOptions, d_opts: DRTOptions, *, log_name: str
) -> tuple[str, Any]:
    """Run ``svc.drt`` for ``ids`` inside a cancellable ``run_busy`` task.

    Returns ``("ok", entries)``, ``("cancelled", DRTCancelled)`` or ``("error", message)``.
    """
    ctl = get_busy_controller()

    def _progress(done: int, total: int, phase: str) -> None:
        ctl.report_progress(progress_label(done, total, phase))

    try:
        return "ok", svc.drt(
            ids, kk_opts, d_opts, compute=True, progress=_progress, should_cancel=lambda: ctl.cancel_requested
        )
    except DRTCancelled as exc:
        logger.info(
            "%s cancelled after %d of %d spectra (%s)", log_name, exc.done, exc.total, exc.phase or "first pass"
        )
        return "cancelled", exc
    except Exception as exc:
        logger.exception("%s failed", log_name)
        return "error", str(exc)
