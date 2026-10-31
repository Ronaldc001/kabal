"""The reaction path of an ex-situ XRD series: pristine, then per cycle the discharge branch (potential falling) and the charge branch
(potential rising). Pure functions; no UI, no storage (Phase 11g).

The order: ``pristine`` first; then for cycle 1, 2, ... the ``discharged`` scans by DEcreasing potential followed by the ``charged`` scans by
INcreasing potential; scans whose state is ``unknown`` go last in the order they were given (they are not part of the path). A scan without
a potential is placed after those that have one on its branch. Ties keep the given order.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

_MINUS = "−"
BRANCH_LETTER = {"pristine": "P", "discharged": "D", "charged": "C", "unknown": "?"}


def path_order(states: Sequence[str], cycles: Sequence[int], potentials: Sequence[float | None]) -> list[int]:
    """Indices of the scans in reaction-path order (see the module doc)."""

    def key(i: int) -> tuple[float, ...]:
        state, cycle, e = states[i], max(1, int(cycles[i] or 1)), potentials[i]
        has_e = e is not None and math.isfinite(e)  # NaN is "no potential"
        if state == "pristine":
            return (0, 0, 0, 0, i)
        if state == "discharged":
            return (1, cycle, 0, -float(e) if has_e else float("inf"), i)  # type: ignore[arg-type]
        if state == "charged":
            return (1, cycle, 1, float(e) if has_e else float("inf"), i)  # type: ignore[arg-type]
        return (2, 0, 0, 0, i)

    return sorted(range(len(states)), key=key)


def format_potential(e: float | None) -> str:
    """``-0.13`` -> ``−0.13`` (a real minus sign), ``1.6`` -> ``1.60``; empty when there is no potential."""
    if e is None or not math.isfinite(e):
        return ""
    text = f"{abs(e):.2f}"
    return f"{_MINUS}{text}" if e < 0 and float(text) != 0 else text


def path_labels(states: Sequence[str], cycles: Sequence[int], potentials: Sequence[float | None]) -> list[str]:
    """One label per scan, in the order given: ``P`` (pristine), ``D −0.13`` (discharge), ``C 1.60`` (charge), ``? 0.50`` (state unknown).

    When the series spans more than one cycle the cycle number follows the letter: ``D1 −0.13``, ``C2 1.60``."""
    multi = len({max(1, int(c or 1)) for c, s in zip(cycles, states, strict=True) if s in ("discharged", "charged")}) > 1
    out = []
    for state, cycle, e in zip(states, cycles, potentials, strict=True):
        letter = BRANCH_LETTER.get(state, "?")
        if multi and state in ("discharged", "charged"):
            letter += str(max(1, int(cycle or 1)))
        pot = format_potential(e)
        out.append(letter if state == "pristine" or not pot else f"{letter} {pot}")
    return out


__all__ = ["BRANCH_LETTER", "format_potential", "path_labels", "path_order"]
