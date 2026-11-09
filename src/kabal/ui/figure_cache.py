"""Cache of built Plotly figures (Phase 9d.1).

Building a figure (Plotly validates every property of every trace) is most of what is left of opening an experiment. A
figure is reused only when everything it was built from is identical: the key holds the SHA of the data columns, the SHA
of the experiment metadata, the view options (cycles, direction, units, plot options) and the engine version, so a
metadata edit, a re-import, a merge rebuild or Compact (all change data or metadata) can never return an old figure.
A Plotly pane writes the browser's relayout events (zoom ranges, size) back into the Python figure it shows, so a cached
figure is never handed out itself: every request gets a copy (about 12 ms for 40k points) and the stored one stays as built.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

import plotly
import plotly.graph_objects as go

from kabal.core.analysis.memo import LRUMemo

try:
    from importlib.metadata import version as _version

    _APP_VERSION = _version("kabal")
except Exception:  # noqa: BLE001
    _APP_VERSION = "dev"

#: Bump when a figure builder changes its output: old entries must not be reused. App and plotly versions are in every key too.
FIGURE_BUILDER_REVISION = "1"
ENGINE_VERSION = f"{_APP_VERSION}|plotly-{plotly.__version__}|figures-{FIGURE_BUILDER_REVISION}"

#: A few dozen figures (each can weigh several MB as Python objects).
FIGURES = LRUMemo(24)


def _fresh(value: Any) -> Any:
    """``value`` with every figure in it (directly or in a tuple) replaced by a copy; other objects are shared."""
    if isinstance(value, go.Figure):
        clone = go.Figure(value)  # keeps numpy arrays as arrays (deepcopy turns them into dicts: another JSON encoding)
        for key, section in value.layout.to_plotly_json().items():
            if (
                section == {} and key not in clone.layout.to_plotly_json()
            ):  # explicit empty sections (title, legend) are dropped by the copy
                clone.update_layout({key: None})
        return clone
    if isinstance(value, tuple):
        return tuple(_fresh(v) for v in value)
    return value


def fresh_copy(fig: go.Figure) -> go.Figure:
    """An independent copy of a figure that keeps what the cache keeps (numpy arrays, explicit empty layout sections)."""
    return _fresh(fig)


def cached(kind: str, key_parts: tuple[Any, ...], build: Callable[[], Any]) -> Any:
    """The figure (or tuple of figures / series) stored for ``kind`` + ``key_parts``, building it on the first request.

    Nothing is stored when ``build`` returns None, and exceptions propagate (a failed build is never cached).
    """
    if os.environ.get("KABAL_FIGURE_CACHE") == "off":  # diagnostics: compare behaviour with and without the cache
        return build()
    key = (kind, ENGINE_VERSION, *key_parts)
    hit = FIGURES.peek(key)
    if hit is not None:
        return _fresh(hit)
    value = build()
    if value is not None:
        FIGURES.put(key, value)
        return _fresh(value)
    return value


def clear() -> None:
    """Drop every cached figure (project closed, tests)."""
    FIGURES.clear()
