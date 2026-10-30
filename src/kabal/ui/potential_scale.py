"""The scale potential axes are shown on: against each experiment's own reference electrode, or all against Li+/Li.

Two levels. The **project default** is a display preference of the project (the Project ▾ menu, stored in the project). A plot can
**override** it for itself (the chip next to its axis title) and a saved plot spec states its own scale. The figure builders ask
:func:`get_scale`, which returns the override while one is active (:func:`override`, held in a ``ContextVar`` so a draw on a worker
thread started inside it keeps it) and the project default otherwise. The conversion itself (known offsets) lives in
``kabal.core.reference_electrode``."""

from __future__ import annotations

import contextlib
import contextvars
from collections.abc import Iterator

from kabal.core.reference_electrode import SCALE_LABELS, SCALE_LI, SCALE_REFERENCE, SCALES

__all__ = [
    "META_KEY",
    "SCALE_LABELS",
    "SCALE_LI",
    "SCALE_REFERENCE",
    "get_default",
    "get_scale",
    "override",
    "set_default",
    "set_scale",
]

#: ``app_meta`` key holding the project default.
META_KEY = "potential_scale"

_default: str = SCALE_REFERENCE
_override: contextvars.ContextVar[str | None] = contextvars.ContextVar("kabal_potential_scale_override", default=None)


def get_default() -> str:
    """The project default scale."""
    return _default


def get_scale() -> str:
    """The scale in force now: the active override (a plot's own choice or a spec's) else the project default."""
    return _override.get() or _default


def set_default(mode: str) -> None:
    """Choose the project default (the figures drawn from now on use it unless they override it)."""
    global _default
    if mode not in SCALES:
        raise ValueError(f"Unknown potential scale '{mode}' (use one of {SCALES}).")
    _default = mode


set_scale = set_default  # the name the first version used


@contextlib.contextmanager
def override(mode: str | None) -> Iterator[None]:
    """Draw with ``mode`` instead of the project default (``None`` keeps the default); worker threads started inside inherit it."""
    if mode is not None and mode not in SCALES:
        raise ValueError(f"Unknown potential scale '{mode}' (use one of {SCALES}).")
    token = _override.set(mode)
    try:
        yield
    finally:
        _override.reset(token)
