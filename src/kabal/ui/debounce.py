"""Debounce of numeric inputs and the small inline "updating…" indicator (Phase 11c).

A number typed or stepped in an input fires a change for every keystroke; recomputing a pattern for each is wasteful and makes the
plot flicker. :class:`Debouncer` waits :data:`DELAY_S` (about 400 ms) after the *last* change, then runs the callback once. While a call is
pending or running the optional :class:`UpdatingBadge` is shown next to the plot (not the full-screen busy overlay).

In a Panel session the delayed call is handed back to the session's document (``add_next_tick_callback``), so widgets are only touched
from the session's own loop. Without a session (unit tests) a delay of ``0`` runs the callback synchronously.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

import panel as pn

logger = logging.getLogger(__name__)

#: Seconds to wait after the last change of a numeric input. Tests set it to 0 (synchronous).
DELAY_S = 0.4

BADGE_STYLE = "font-size:12px; color:#64748b; padding:2px 8px; background:#f1f5f9; border-radius:10px;"


class UpdatingBadge:
    """A small "updating…" pane: ``show`` / ``hide``; it takes no space while hidden."""

    def __init__(self, text: str = "updating…") -> None:
        self.pane = pn.pane.HTML(
            f"<span style='{BADGE_STYLE}'>{text}</span>", visible=False, margin=(0, 6), css_classes=["kabal-updating"],
            styles={"align-self": "center"},
        )  # fmt: skip

    @property
    def visible(self) -> bool:
        return bool(self.pane.visible)

    def show(self) -> None:
        self.pane.visible = True

    def hide(self) -> None:
        self.pane.visible = False


class Debouncer:
    """Run ``fn`` once, ``DELAY_S`` after the last :meth:`trigger`."""

    def __init__(self, fn: Callable[[], Any], badge: UpdatingBadge | None = None) -> None:
        self._fn = fn
        self._badge = badge
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()
        self.pending = False

    def trigger(self) -> None:
        if self._badge is not None:
            self._badge.show()
        if DELAY_S <= 0:
            self._run()
            return
        doc = pn.state.curdoc
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self.pending = True
            self._timer = threading.Timer(DELAY_S, self._fire, args=(doc,))
            self._timer.daemon = True
            self._timer.start()

    def flush(self) -> None:
        """Run a pending call now (used when a view is closed, and by tests)."""
        with self._lock:
            had = self.pending
            if self._timer is not None:
                self._timer.cancel()
            self._timer, self.pending = None, False
        if had:
            self._run()

    def cancel(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer, self.pending = None, False
        if self._badge is not None:
            self._badge.hide()

    def _fire(self, doc: Any) -> None:
        with self._lock:
            self._timer, self.pending = None, False
        if doc is not None:
            try:
                doc.add_next_tick_callback(self._run)
                return
            except Exception:  # noqa: BLE001 - a closed session: nothing to update any more
                logger.debug("Debounced update dropped: the session is gone")
                return
        self._run()

    def _run(self) -> None:
        try:
            self._fn()
        except Exception:
            logger.exception("Debounced update failed")
        finally:
            if self._badge is not None:
                self._badge.hide()


__all__ = ["DELAY_S", "Debouncer", "UpdatingBadge"]
