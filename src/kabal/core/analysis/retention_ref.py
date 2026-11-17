"""The reference cycle of the relative cycling plots (capacity retention), per experiment (user's request of 2026-11-17).

A first cycle that is only partial (an interrupted or formation half cycle) makes every later cycle look like thousands of per cent.
So each experiment has its own reference cycle:

* **stored**: chosen (and confirmed) by the user, kept with the experiment;
* **suggested**: when nothing is stored and cycle 1 is *partial* — its capacity (on the retention basis) below
  :data:`PARTIAL_FRACTION` of the median capacity of the experiment's cycles — the first cycle that is not partial ("first full
  cycle"). Shown amber until the user confirms it; nothing is stored silently;
* otherwise the first cycle with a capacity (cycle 1 as before).

Both thresholds are editable per project (:func:`get_thresholds`). Retention above :data:`HIGH_RETENTION_PCT` triggers the warning "check the reference cycle". Pure functions on the cycle summary
rows (``core.analysis.efficiency.CycleSummaryRow``); no I/O.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

#: a cycle whose capacity is below this fraction of the median is "partial" (proposal; documented, to be reviewed)
PARTIAL_FRACTION = 0.5
#: retention above this (%) is suspicious: the reference cycle is probably partial
HIGH_RETENTION_PCT = 110.0


def _q(row: Any, basis: str) -> float:
    v = row.q_charge_Ah if basis == "charge" else row.q_discharge_Ah
    return float(v) if v is not None and math.isfinite(v) else 0.0


@dataclass(frozen=True)
class Suggestion:
    """The suggested reference cycle and why (``partial_first``: cycle 1 is partial)."""

    cycle: int | None
    partial_first: bool
    reason: str


def suggest_reference(rows: list[Any], basis: str = "discharge", partial_fraction: float = PARTIAL_FRACTION) -> Suggestion:
    """The first full cycle when the first cycle is partial (capacity below ``partial_fraction`` of the median, 50 % by default),
    else the first cycle with a capacity."""
    caps = [(int(r.cycle), _q(r, basis)) for r in rows if _q(r, basis) > 1e-12]
    if not caps:
        return Suggestion(None, False, "no cycle has a capacity")
    caps.sort()
    values = sorted(q for _c, q in caps)
    n = len(values)
    median = values[n // 2] if n % 2 else 0.5 * (values[n // 2 - 1] + values[n // 2])
    first_cycle, first_q = caps[0]
    if n < 3 or first_q >= partial_fraction * median:
        return Suggestion(first_cycle, False, f"cycle {first_cycle} is a full cycle")
    full = next((c for c, q in caps if q >= partial_fraction * median), first_cycle)
    return Suggestion(
        full, True,
        f"cycle {first_cycle} is partial ({first_q / median * 100:.0f} % of the median capacity): first full cycle {full}",
    )  # fmt: skip


PARTIAL_META_KEY = "retention_partial_pct"
HIGH_META_KEY = "retention_high_pct"


def get_thresholds(catalog: Any) -> tuple[float, float]:
    """The project's ``(partial %, high retention %)`` (user's request of 2026-11-17: editable; defaults 50 and 110).

    Values that are missing, not numbers or out of range (partial 1-99, high 100-1000) give the defaults.
    """
    out = [PARTIAL_FRACTION * 100.0, HIGH_RETENTION_PCT]
    if getattr(catalog, "get_meta", None) is not None:
        for i, (key, lo, hi) in enumerate(((PARTIAL_META_KEY, 1.0, 99.0), (HIGH_META_KEY, 100.0, 1000.0))):
            try:
                v = float(catalog.get_meta(key))
            except (TypeError, ValueError):
                continue
            if math.isfinite(v) and lo <= v <= hi:
                out[i] = v
    return out[0], out[1]


def set_thresholds(catalog: Any, partial_pct: float, high_pct: float) -> None:
    """Store the thresholds in the project. Raises ``ValueError`` when out of range (partial 1-99 %, high 100-1000 %)."""
    if not (1.0 <= partial_pct <= 99.0):
        raise ValueError("The partial-cycle threshold must be between 1 and 99 %.")
    if not (100.0 <= high_pct <= 1000.0):
        raise ValueError("The high-retention threshold must be between 100 and 1000 %.")
    catalog.set_meta(PARTIAL_META_KEY, repr(float(partial_pct)))
    catalog.set_meta(HIGH_META_KEY, repr(float(high_pct)))


def apply_reference(rows: list[Any], reference_cycle: int, basis: str = "discharge") -> tuple[list[Any], int | None]:
    """Copies of ``rows`` with ``retention_pct`` against ``reference_cycle`` (the first cycle when it has no capacity) and the cycle
    used. The input rows are never changed (they may be cached)."""
    ref = next((r for r in rows if int(r.cycle) == int(reference_cycle) and _q(r, basis) > 1e-9), None)
    if ref is None:
        ref = next((r for r in sorted(rows, key=lambda r: r.cycle) if _q(r, basis) > 1e-9), None)
    if ref is None:
        return [replace(r, retention_pct=None) for r in rows], None
    q_ref = _q(ref, basis)
    out = [replace(r, retention_pct=(_q(r, basis) / q_ref * 100.0) if _q(r, basis) > 1e-9 else None) for r in rows]
    return out, int(ref.cycle)


def high_retention(rows: list[Any], threshold: float = HIGH_RETENTION_PCT) -> float | None:
    """The largest retention above ``threshold`` (%), or ``None``."""
    vals = [r.retention_pct for r in rows if r.retention_pct is not None and math.isfinite(r.retention_pct)]
    top = max(vals) if vals else None
    return top if (top is not None and top > threshold) else None


__all__ = [
    "HIGH_RETENTION_PCT", "PARTIAL_FRACTION", "Suggestion", "apply_reference", "get_thresholds", "high_retention", "set_thresholds",
    "suggest_reference",
]
