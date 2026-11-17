"""Import a heavy scientific module on first USE instead of at import time (performance, 2026-11-17).

``import scipy.signal`` alone costs about 2.3 s (it pulls scipy.stats, interpolate, optimize ...) and the app imported it at start
through ``core/plotspec`` → ``core/analysis/dqdv``, whether or not a dQ/dV curve was ever drawn. A module that only needs a few scipy
functions inside its calculations uses these proxies at the top of the file (``savgol_filter = lazy_func("scipy.signal",
"savgol_filter")``): the call looks the same, the import happens on the first call.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any


class LazyModule:
    """A module imported when one of its attributes is first read."""

    def __init__(self, name: str) -> None:
        self._name = name
        self._module: Any = None

    def __getattr__(self, attr: str) -> Any:
        if self._module is None:
            self._module = importlib.import_module(self._name)
        return getattr(self._module, attr)

    def __repr__(self) -> str:
        return f"<lazy module {self._name}>"


def lazy_module(name: str) -> Any:
    """``name`` as a module object that imports itself on first attribute access."""
    return LazyModule(name)


def lazy_func(module: str, attr: str) -> Callable[..., Any]:
    """``module.attr`` as a function that imports the module on its first call."""
    cache: list[Callable[..., Any]] = []

    def call(*args: Any, **kwargs: Any) -> Any:
        if not cache:
            cache.append(getattr(importlib.import_module(module), attr))
        return cache[0](*args, **kwargs)

    call.__name__ = attr
    call.__qualname__ = attr
    call.__doc__ = f"Lazy proxy of {module}.{attr}."
    return call


__all__ = ["LazyModule", "lazy_func", "lazy_module"]
