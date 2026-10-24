"""Panel sizes of a dashboard grid (Phase 10): width x height in cells, offered per number of columns."""

from __future__ import annotations

SIZE_LABELS = {(1, 1): "1×1", (2, 1): "2×1", (2, 2): "2×2", (3, 1): "3×1", (3, 2): "3×2"}


def size_options(columns: int) -> list[str]:
    """Panel sizes offered on a dashboard of ``columns`` columns."""
    return [label for (w, _h), label in SIZE_LABELS.items() if w <= columns]
