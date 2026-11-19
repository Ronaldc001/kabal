"""The potential window of the cycling plots (2026-11-19): only what happens while the potential is inside ``[low, high]`` counts.

* The **capacity of a half-cycle** is the charge passed while the potential is inside the window: every sampling interval contributes
  the share of it that lies inside the window, the potential taken as linear between two samples (:func:`interval_fractions`). CE,
  retention and the rate summaries are computed from those capacities.
* **Profiles** keep only the points inside the window, on a capacity axis that counts only the charge inside it
  (:func:`windowed_profile`); **dQ/dV** is computed from the points inside the window only.

The window is given in the potential of the data (against the experiment's own reference electrode); a window typed on the
"vs Li+/Li" scale is moved onto it first (:func:`to_data_scale`). Either end may be ``None`` (open). Pure functions, no I/O.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

#: the note every windowed CE carries: the charge outside the window is not counted on either side
CE_WINDOW_NOTE = "CE inside a potential window can differ from 100 % without any real loss: the charge passed outside the window is not counted."


@dataclass(frozen=True)
class PotentialWindow:
    """``[low, high]`` in volts; ``None`` = open on that side. ``active`` is False for a window open on both sides."""

    low: float | None = None
    high: float | None = None

    def __post_init__(self) -> None:
        for v in (self.low, self.high):
            if v is not None and not math.isfinite(float(v)):
                raise ValueError("A potential window end must be a finite number.")
        if self.low is not None and self.high is not None and float(self.low) >= float(self.high):
            raise ValueError(f"The potential window is empty: from {self.low:g} V is not below to {self.high:g} V.")

    @property
    def active(self) -> bool:
        return self.low is not None or self.high is not None

    def key(self) -> tuple[float | None, float | None] | None:
        """A hashable form (cache keys); ``None`` when the window is not active."""
        return (self.low, self.high) if self.active else None

    def shifted(self, offset_V: float) -> PotentialWindow:
        """The same window with ``offset_V`` added to both ends."""
        if not offset_V:
            return self
        return PotentialWindow(
            None if self.low is None else float(self.low) + offset_V, None if self.high is None else float(self.high) + offset_V
        )

    def contains(self, voltage_V: np.ndarray) -> np.ndarray:
        """Mask of the points inside the window (ends included)."""
        v = np.asarray(voltage_V, dtype=float)
        mask = np.isfinite(v)
        if self.low is not None:
            mask &= v >= float(self.low)
        if self.high is not None:
            mask &= v <= float(self.high)
        return mask

    def text(self, scale_label: str = "") -> str:
        """``"1.00–2.00 V vs Li-In"``, ``"≥ 1.00 V"`` or ``"≤ 2.00 V"`` (empty when not active)."""
        if not self.active:
            return ""
        unit = f" V vs {scale_label}" if scale_label else " V"
        if self.low is not None and self.high is not None:
            return f"{self.low:.2f}–{self.high:.2f}{unit}"
        if self.low is not None:
            return f"≥ {self.low:.2f}{unit}"
        return f"≤ {self.high:.2f}{unit}"


NO_WINDOW = PotentialWindow()


def window_of(value: tuple[float | None, float | None] | PotentialWindow | None) -> PotentialWindow:
    """A window from a ``(low, high)`` pair (``None`` or an open pair = no window)."""
    if isinstance(value, PotentialWindow):
        return value
    if not value:
        return NO_WINDOW
    low, high = value
    return PotentialWindow(None if low is None else float(low), None if high is None else float(high))


def to_data_scale(window: PotentialWindow, shown_offset_V: float) -> PotentialWindow:
    """The window in the data's potential when it was typed on a scale ``shown_offset_V`` above it (``E_shown = E_data + offset``)."""
    return window.shifted(-float(shown_offset_V))


def interval_fractions(voltage_V: np.ndarray, window: PotentialWindow) -> np.ndarray:
    """For the ``n - 1`` intervals between ``n`` samples: the share of each interval spent inside the window, the potential taken
    as linear between the two samples (a flat interval counts fully inside or fully outside)."""
    v = np.asarray(voltage_V, dtype=float)
    if len(v) < 2:
        return np.zeros(0)
    if not window.active:
        return np.ones(len(v) - 1)
    a, b = v[:-1], v[1:]
    lo_v, hi_v = np.minimum(a, b), np.maximum(a, b)
    w_lo = -np.inf if window.low is None else float(window.low)
    w_hi = np.inf if window.high is None else float(window.high)
    span = hi_v - lo_v
    overlap = np.clip(np.minimum(hi_v, w_hi) - np.maximum(lo_v, w_lo), 0.0, None)
    flat = span <= 1e-15
    with np.errstate(invalid="ignore", divide="ignore"):
        frac = np.where(flat, ((a >= w_lo) & (a <= w_hi)).astype(float), overlap / np.where(flat, 1.0, span))
    frac[~np.isfinite(frac)] = 0.0
    return np.clip(frac, 0.0, 1.0)


def windowed_profile(capacity: np.ndarray, voltage_V: np.ndarray, window: PotentialWindow) -> tuple[np.ndarray, np.ndarray]:
    """(capacity counted inside the window, mask of the points inside the window) of one half-cycle.

    The returned capacity has one value per input point: the charge passed inside the window up to that point (from 0), so the
    profile drawn from the masked points starts at 0 where the potential enters the window and ends at the windowed capacity."""
    q = np.asarray(capacity, dtype=float)
    v = np.asarray(voltage_V, dtype=float)
    if not window.active or len(q) == 0:
        return q, np.ones(len(q), dtype=bool)
    dq = np.abs(np.diff(q)) * interval_fractions(v, window)
    q_win = np.concatenate(([0.0], np.cumsum(dq)))
    return q_win, window.contains(v)


__all__ = [
    "CE_WINDOW_NOTE",
    "NO_WINDOW",
    "PotentialWindow",
    "interval_fractions",
    "to_data_scale",
    "window_of",
    "windowed_profile",
]
