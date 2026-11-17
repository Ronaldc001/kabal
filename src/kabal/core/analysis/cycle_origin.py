""""Treat cycle N as cycle 1" (user's request of 2026-11-17): a per-experiment renumbering of the cycles.

A first cycle that is only a partial (formation, interrupted, or rest-then-charge) half cycle makes every later cycle look odd in the
capacity, efficiency and retention plots. The user can say that cycle N of the file is cycle 1 of the experiment: every cycling plot
(profiles, dQ/dV, capacity and CE, retention, rate capability) then numbers the cycles from there. Earlier cycles are **hidden**.

* the frame keeps the file's number in ``cycle_original`` (for tooltips and exports); ``cycle`` becomes ``original - (N - 1)``;
* rows with ``cycle <= 0`` (rests before cycling) are left as they are;
* the shift is ``N - 1``, a constant per experiment, so every number shown maps back by adding it: ``file cycle = cycle + N - 1``;
* a suggestion (amber until confirmed) is made when cycle 1 is partial (``retention_ref.suggest_reference``);
* stored with the experiment (``RateSettings.first_cycle``) and, for a dashboard panel, in the PlotSpec (``analysis.cycle_origins``).

Pure functions on frames and summary rows; no I/O.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

CYCLE_COL = "cycle"
ORIGINAL_COL = "cycle_original"


def shift_of(first_cycle: int | None) -> int:
    """``N - 1``: how far the numbers move (0 for N = 1 or nothing set)."""
    return max(int(first_cycle or 1) - 1, 0)


def renumber(df: pd.DataFrame | None, first_cycle: int | None) -> pd.DataFrame | None:
    """``df`` with cycle ``first_cycle`` renumbered to 1 and the earlier cycles removed (a new frame; ``df`` is not changed). ``cycle_original``
    holds the file's numbers. ``first_cycle`` of 1 / ``None`` (or a frame without cycles) returns ``df`` itself."""
    k = shift_of(first_cycle)
    if df is None or k == 0 or df.empty or CYCLE_COL not in df.columns:
        return df
    cyc = df[CYCLE_COL]
    keep = (cyc >= int(first_cycle)) | (cyc <= 0) | cyc.isna()  # type: ignore[operator]
    out = df.loc[keep].copy()
    out[ORIGINAL_COL] = out[CYCLE_COL]
    moved = out[CYCLE_COL] > 0
    out.loc[moved, CYCLE_COL] = out.loc[moved, CYCLE_COL] - k
    return out


def hidden_cycles(df: pd.DataFrame | None, first_cycle: int | None) -> list[int]:
    """The file cycles that renumbering hides (those from 1 to ``first_cycle - 1`` that the frame holds)."""
    if df is None or df.empty or CYCLE_COL not in df.columns or shift_of(first_cycle) == 0:
        return []
    cyc = df[CYCLE_COL].dropna()
    return sorted({int(c) for c in cyc if 0 < c < int(first_cycle)})  # type: ignore[arg-type]


def original_cycle(cycle: int, first_cycle: int | None) -> int:
    """The file's number of a cycle shown as ``cycle``."""
    return int(cycle) + shift_of(first_cycle) if cycle > 0 else int(cycle)


def tooltip_line(first_cycle: int | None) -> str:
    """The extra hover line of a renumbered experiment (empty when nothing is renumbered)."""
    k = shift_of(first_cycle)
    return f"File cycle = cycle + {k}" if k else ""


def suggest_first_cycle(rows: list[Any], basis: str = "discharge", partial_fraction: float = 0.5) -> tuple[int | None, str]:
    """``(cycle, why)``: the first full cycle when cycle 1 is partial (capacity below ``partial_fraction`` of the median), else
    ``(None, "")``. ``rows`` are the cycle summary rows of the experiment as the file numbers them."""
    from kabal.core.analysis.retention_ref import suggest_reference

    sug = suggest_reference(rows, basis, partial_fraction)
    if sug.partial_first and sug.cycle and sug.cycle > 1:
        return int(sug.cycle), sug.reason
    return None, ""


__all__ = [
    "ORIGINAL_COL", "hidden_cycles", "original_cycle", "renumber", "shift_of", "suggest_first_cycle", "tooltip_line",
]
