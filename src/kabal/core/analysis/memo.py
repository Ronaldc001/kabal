"""Small exact memoisation helpers for analysis results (Phase 9d.1).

A result is reused only when the *inputs it actually reads* are bit-identical: ``frame_fingerprint`` hashes the bytes of
the chosen columns of a DataFrame, so a cached result can never be returned for data that changed (re-import, merge
rebuild, Compact, an edited experiment all give different bytes or different parameters). Pure numpy / pandas, no UI or
storage imports.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable, Sequence
from typing import Any

import numpy as np
import pandas as pd


def frame_fingerprint(df: pd.DataFrame, columns: Sequence[str]) -> str:
    """SHA-based fingerprint of the row count and the exact contents of ``columns`` (absent columns are marked absent)."""
    h = hashlib.blake2b(digest_size=16)
    h.update(str(len(df)).encode())
    for name in columns:
        h.update(b"\x00" + name.encode())
        if name not in df.columns:
            h.update(b"-")
            continue
        col = df[name]
        h.update(str(col.dtype).encode())
        arr = col.to_numpy()
        if arr.dtype.kind in "biufmM":
            h.update(np.ascontiguousarray(arr).tobytes())
        else:  # strings / objects: the distinct values and, per row, which one
            codes, uniques = pd.factorize(col, use_na_sentinel=False)
            h.update(np.ascontiguousarray(codes).tobytes())
            h.update("\x1f".join(repr(u) for u in uniques).encode())
    return h.hexdigest()


def meta_fingerprint(obj: Any) -> str:
    """Fingerprint of a metadata dictionary (any edit of any field changes it)."""
    return hashlib.blake2b(json.dumps(obj, sort_keys=True, default=str).encode(), digest_size=16).hexdigest()


class LRUMemo:
    """Thread-safe least-recently-used cache of results; hits and misses are counted (tests, diagnostics)."""

    def __init__(self, maxsize: int = 64) -> None:
        self.maxsize = maxsize
        self._data: OrderedDict[Hashable, Any] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get_or_compute(
        self, key: Hashable, compute: Callable[[], Any], clone: Callable[[Any], Any] = copy.deepcopy
    ) -> Any:
        """The cached value for ``key`` (a copy made with ``clone``), computing and storing it on the first request."""
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return clone(self._data[key])
        value = compute()
        with self._lock:
            self.misses += 1
            self._data[key] = clone(value)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)
        return value

    def peek(self, key: Hashable) -> Any | None:
        """The stored value (not a copy) or None; counts a hit and refreshes the entry when present."""
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return self._data[key]
            return None

    def put(self, key: Hashable, value: Any) -> None:
        """Store ``value`` (the object itself) under ``key``; counts a miss."""
        with self._lock:
            self.misses += 1
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.maxsize:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        return len(self._data)
