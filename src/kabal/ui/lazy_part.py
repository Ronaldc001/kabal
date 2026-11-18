"""Build a heavy part of a view only when it is first needed (user's request of 2026-11-18: the XPS / XRD cards of the Experiment view).

:class:`LazyPart` stands in for the real object. Any attribute read or write builds it first (once), so code that uses the part
needs no change; the places that must NOT build it (a refresh that runs for every experiment, the "has this experiment any data?"
test) use :attr:`built` and :meth:`set_experiment`:

* ``set_experiment(id)`` builds the part only when ``has_data(id)`` says the experiment has something to show; an already built part
  always gets the call (it has to hide its card again);
* ``getattr(part, "built")`` is false until the first real use.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

_OWN = frozenset({"_factory", "_has_data", "_on_build", "_real_obj", "_extra"})


class LazyPart:
    """A proxy that builds ``factory()`` on first use. ``extra`` are attributes that exist before the build (kept on the proxy)."""

    def __init__(
        self, factory: Callable[[], Any], has_data: Callable[[str | None], bool] | None = None,
        on_build: Callable[[Any], None] | None = None, extra: dict[str, Any] | None = None,
    ) -> None:
        object.__setattr__(self, "_factory", factory)
        object.__setattr__(self, "_has_data", has_data)
        object.__setattr__(self, "_on_build", on_build)
        object.__setattr__(self, "_real_obj", None)
        object.__setattr__(self, "_extra", dict(extra or {}))

    @property
    def built(self) -> bool:
        return self._real_obj is not None

    def real(self) -> Any:
        """The real object (built now when it is not yet)."""
        if self._real_obj is None:
            obj = self._factory()
            object.__setattr__(self, "_real_obj", obj)
            if self._on_build is not None:
                self._on_build(obj)
            logger.debug("Built the lazy part %s", type(obj).__name__)
        return self._real_obj

    def set_experiment(self, experiment_id: str | None) -> bool:
        """``set_experiment`` of the real part; an unbuilt part is not built for an experiment without data (returns False)."""
        if self._real_obj is None:
            has = self._has_data
            if has is None or not experiment_id or not has(experiment_id):
                return False
        return bool(self.real().set_experiment(experiment_id))

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name in _OWN:  # copy / pickle probes and the proxy's own state never build the part
            raise AttributeError(name)
        extra = self._extra
        if name in extra:
            return extra[name]
        return getattr(self.real(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _OWN:
            object.__setattr__(self, name, value)
        else:
            setattr(self.real(), name, value)


__all__ = ["LazyPart"]
