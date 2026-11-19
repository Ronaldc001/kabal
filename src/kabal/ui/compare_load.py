"""Loading the Compare selection (2026-11-19): one recompute per selection change, cancellable, with a question above a threshold.

* Every selection change (one row, a group's or the Library's select-all box, a chip ✕) asks for ONE load; changes that arrive within
  the debounce delay (``ui/debounce.DELAY_S``) are merged, so ticking rows quickly or 20 rows at once computes once.
* "Select none" is instant: the plot is cleared, nothing is computed, and a running load is aborted.
* A load is cancellable: it runs as a busy task WITHOUT the full-screen overlay (the Library stays usable), with an inline
  "Loading k/N experiments… Cancel" line in Compare. A new selection change aborts it at once: the token (``gen``) changes and the
  data preparation stops before the next experiment (``LoadCancelled``).
* More than :data:`DEFAULT_THRESHOLD` experiments (editable, stored in the project as :data:`META_KEY`): Compare first asks
  "Load N experiments? This may take a while." and loads on Load.

The owner (``CompareView``) provides ``selected_experiment_ids``, ``catalog``, ``_detect_max_available_cycle()``, ``refresh()`` and
``_clear_all_plots()``; it reads ``checkpoint`` (None outside a load) and passes it to ``cycling_render.prepare_cycling_data``.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.ui import debounce
from kabal.ui.busy import _safe_execute, get_busy_controller

logger = logging.getLogger(__name__)

META_KEY = "compare_confirm_threshold"
DEFAULT_THRESHOLD = 10
#: the busy overlay of a Compare load is never shown (the inline line says it is loading; the Library stays usable)
NO_OVERLAY_MS = 10**9

_LINE = "font-size:13px; color:#1f3a5f; padding:4px 10px; background:#eff6ff; border:1px solid #bfdbfe; border-radius:8px;"
_SMALL_BTN = ".bk-btn { height: 28px !important; padding: 0 12px !important; font-size: 12.5px !important; }"


class LoadCancelled(Exception):
    """A Compare load stopped because the selection changed or Cancel was pressed."""


class CompareLoader:
    """The load of the Compare selection; see the module docstring."""

    def __init__(self, view: Any) -> None:
        self.view = view
        self.gen = 0  #: changes on every selection change: a running load with an older token stops
        self.loads = 0  #: loads that started computing (tests: one per selection change)
        self.cancelled = 0  #: loads that stopped early
        self.running = False
        self.confirmed_n = 0  #: the number of experiments the user agreed to load (asked again only above it)
        self.asking = False  #: "Load N experiments?" is shown: nothing is computed until Load
        self._lock = threading.Lock()
        self._debouncer = debounce.Debouncer(self._start)

        self.status = pn.pane.HTML("", margin=0, css_classes=["kabal-compare-loading-text"])
        self.cancel_btn = pn.widgets.Button(
            name="Cancel", margin=(0, 0, 0, 8), css_classes=["kabal-compare-loading-cancel"], stylesheets=[_SMALL_BTN],
        )  # fmt: skip
        self.cancel_btn.on_click(lambda _e: self.abort("Cancel pressed"))
        self.status_row = pn.Row(
            self.status, self.cancel_btn, visible=False, margin=(0, 0, 4, 0), css_classes=["kabal-compare-loading"],
            styles={"align-items": "center"},
        )  # fmt: skip

        self.ask_text = pn.pane.HTML("", margin=0, css_classes=["kabal-compare-ask-text"])
        self.load_btn = pn.widgets.Button(
            name="Load", button_type="primary", margin=(0, 8, 0, 0), css_classes=["kabal-compare-ask-load"], stylesheets=[_SMALL_BTN],
        )  # fmt: skip
        self.skip_btn = pn.widgets.Button(name="Not now", margin=(0, 8, 0, 0), css_classes=["kabal-compare-ask-skip"], stylesheets=[_SMALL_BTN])
        self.threshold_input = pn.widgets.IntInput(
            name="Ask above (experiments)", value=DEFAULT_THRESHOLD, start=1, end=1000, width=150, margin=(0, 0, 0, 8),
            css_classes=["kabal-compare-ask-threshold"],
        )  # fmt: skip
        self.load_btn.on_click(lambda _e: self.confirm())
        self.skip_btn.on_click(lambda _e: self._hide_ask())
        self.threshold_input.param.watch(lambda e: self.set_threshold(int(e.new or DEFAULT_THRESHOLD)), "value")
        self.ask_box = pn.Column(
            self.ask_text,
            pn.Row(self.load_btn, self.skip_btn, self.threshold_input, margin=(6, 0, 0, 0), styles={"align-items": "end"}),
            visible=False, margin=(0, 0, 8, 0), css_classes=["kabal-compare-ask"],
            styles={"background": "#fffbeb", "border": "1px solid #fde68a", "border-radius": "8px", "padding": "10px 12px"},
        )  # fmt: skip

    # ---- the threshold (stored in the project)

    def threshold(self) -> int:
        catalog = getattr(self.view, "catalog", None)
        try:
            raw = catalog.get_meta(META_KEY) if catalog is not None else None
            n = int(raw) if raw not in (None, "") else DEFAULT_THRESHOLD
        except (TypeError, ValueError):
            logger.warning("Compare confirm threshold not readable: %r", raw)
            n = DEFAULT_THRESHOLD
        return max(1, n)

    def set_threshold(self, n: int) -> None:
        n = max(1, int(n))
        catalog = getattr(self.view, "catalog", None)
        if catalog is not None and n != self.threshold():
            try:
                catalog.set_meta(META_KEY, str(n))
            except Exception:  # never let a preference break Compare; logged
                logger.exception("Could not store the Compare confirm threshold")

    # ---- requests

    @property
    def checkpoint(self) -> Callable[[int, int], None] | None:
        """Called by the data preparation before each experiment during a load (None outside one)."""
        return getattr(self, "_checkpoint", None)

    def request(self) -> None:
        """The selection changed: abort what runs, then clear (none), ask (above the threshold) or load once (debounced)."""
        with self._lock:
            self.gen += 1
        self._debouncer.cancel()
        n = len(self.view.selected_experiment_ids)
        if n == 0:  # "select none": instant, nothing to compute
            self._hide_ask()
            self.confirmed_n = 0
            self.view._detect_max_available_cycle()
            self.view.refresh()
            return
        if n > self.threshold() and n > self.confirmed_n:
            _safe_execute(self.view._clear_all_plots)  # nothing stale under the question: the plot is drawn after Load
            self._show_ask(n)
            return
        self._hide_ask()
        if pn.state.curdoc is None:  # no session (tests, scripts): load now, in this thread (a timer thread would race the caller)
            self._start()
            return
        self._debouncer.trigger()

    def confirm(self) -> None:
        """Load pressed: load the current selection now (and do not ask again for this many experiments)."""
        self.confirmed_n = len(self.view.selected_experiment_ids)
        self._hide_ask()
        self._debouncer.cancel()
        self._start()

    def abort(self, why: str = "selection changed") -> None:
        """Stop a running or pending load at once (a new selection change, or Cancel)."""
        with self._lock:
            self.gen += 1
        self._debouncer.cancel()
        logger.info("Compare load aborted: %s", why)

    # ---- the load

    def _check(self, gen: int, k: int, n: int) -> None:
        if gen != self.gen or (self.running and get_busy_controller().cancel_requested):
            raise LoadCancelled
        text = f"Loading {k + 1}/{n} experiments…"
        get_busy_controller().report_progress(text, (k + 1) / max(1, n))  # restarts the watchdog: a long load is never aborted by it
        self._set_status(text)

    def _start(self) -> None:
        gen = self.gen
        n = len(self.view.selected_experiment_ids)
        if pn.state.curdoc is None:  # no session (tests, scripts): run here
            self._run(gen)
            return
        get_busy_controller().run_busy(
            lambda: self._run(gen), label=f"Loading {n} experiments…", delay_ms=NO_OVERLAY_MS, cancellable=True
        )

    def _run(self, gen: int) -> None:
        if gen != self.gen:  # superseded while waiting
            return
        n = len(self.view.selected_experiment_ids)
        self.running = True
        self.loads += 1
        self._checkpoint = lambda k, total, g=gen: self._check(g, k, total)
        self._set_status(f"Loading {n} experiments…", show=True)
        logger.info("Compare load %d: %d experiments", self.loads, n)
        try:
            self.view._detect_max_available_cycle()
            self.view.refresh()
        except LoadCancelled:
            self.cancelled += 1
            logger.info("Compare load stopped before the end (the selection changed or Cancel was pressed)")
        finally:
            self._checkpoint = None
            self.running = False
            self._set_status("", show=False)

    # ---- widgets

    def _set_status(self, text: str, show: bool | None = None) -> None:
        def _apply() -> None:
            if text:
                self.status.object = f"<span style='{_LINE}'>{text}</span>"
            if show is not None:
                self.status_row.visible = show

        _safe_execute(_apply)

    def _show_ask(self, n: int) -> None:
        def _apply() -> None:
            self.ask_text.object = (
                f"<div style='font-size:13.5px; color:#92400e;'><b>Load {n} experiments?</b> This may take a while.</div>"
            )
            if self.threshold_input.value != self.threshold():
                self.threshold_input.value = self.threshold()
            self.ask_box.visible = True

        self.asking = True
        _safe_execute(_apply)

    def _hide_ask(self) -> None:
        self.asking = False
        _safe_execute(lambda: setattr(self.ask_box, "visible", False))


__all__ = ["DEFAULT_THRESHOLD", "META_KEY", "CompareLoader", "LoadCancelled"]
