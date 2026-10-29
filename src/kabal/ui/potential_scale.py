"""The scale potential axes are shown on: against each experiment's own reference electrode, or all against Li+/Li.

One app-wide display preference (the header toggle); the figure builders read it when they draw, and the app redraws the open view when
it changes. The conversion itself (known offsets) lives in ``kabal.core.reference_electrode``."""

from __future__ import annotations

from kabal.core.reference_electrode import SCALE_LABELS, SCALE_LI, SCALE_REFERENCE, SCALES

__all__ = ["SCALE_LABELS", "SCALE_LI", "SCALE_REFERENCE", "get_scale", "set_scale"]

_mode: str = SCALE_REFERENCE


def get_scale() -> str:
    """The chosen scale: ``reference`` (each experiment's own) or ``li`` (everything against Li+/Li)."""
    return _mode


def set_scale(mode: str) -> None:
    """Choose the scale (the figures drawn from now on use it)."""
    global _mode
    if mode not in SCALES:
        raise ValueError(f"Unknown potential scale '{mode}' (use one of {SCALES}).")
    _mode = mode
