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


#: the direction of the reaction path (2026-11-20): "auto" = from the linked cycling experiment's first half-cycle, else discharge first
PATH_DIRECTIONS = ("auto", "discharge_first", "charge_first")
PATH_DIRECTION_LABELS = {"Auto": "auto", "Pristine → Discharge → Charge": "discharge_first", "Pristine → Charge → Discharge": "charge_first"}


def path_order(
    states: Sequence[str], cycles: Sequence[int], potentials: Sequence[float | None], direction: str = "discharge_first"
) -> list[int]:
    """Indices of the scans in reaction-path order (see the module doc). ``direction = "charge_first"`` (2026-11-20): per cycle the
    charge scans by INcreasing potential first, then the discharge scans by DEcreasing potential."""
    charge_first = direction == "charge_first"

    def key(i: int) -> tuple[float, ...]:
        state, cycle, e = states[i], max(1, int(cycles[i] or 1)), potentials[i]
        has_e = e is not None and math.isfinite(e)  # NaN is "no potential"
        if state == "pristine":
            return (0, 0, 0, 0, i)
        if state == "discharged":
            return (1, cycle, 1 if charge_first else 0, -float(e) if has_e else float("inf"), i)  # type: ignore[arg-type]
        if state == "charged":
            return (1, cycle, 0 if charge_first else 1, float(e) if has_e else float("inf"), i)  # type: ignore[arg-type]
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
        out.append(f"{letter} {pot}" if pot else letter)  # 2026-11-19: pristine shows its potential too ("P 1.65")
    return out


def potential_labels(states: Sequence[str], cycles: Sequence[int], potentials: Sequence[float | None]) -> list[str]:
    """The y-axis tick of each scan in "Potential labels" mode (2026-11-20), in the order given: ``Pristine``, ``D 0.50 V``,
    ``C 1.65 V``, ``? 0.50 V`` (state unknown; ``?`` alone without a potential). More than one cycle: ``D1 0.50 V``, ``C2 1.65 V``."""
    short = path_labels(states, cycles, potentials)
    out = []
    for state, e, lab in zip(states, potentials, short, strict=True):
        if state == "pristine":
            out.append("Pristine")
            continue
        letter = lab.split(" ", 1)[0]
        pot = format_potential(e)
        out.append(f"{letter} {pot} V" if pot else letter)
    return out


def potential_only_labels(states: Sequence[str], potentials: Sequence[float | None]) -> list[str]:
    """"Potential only" labels (2026-11-20): ``0.50 V``, ``−0.40 V``; a scan without a potential shows its state word (``Pristine``,
    ``Discharged``, ``Charged``) or ``?``."""
    words = {"pristine": "Pristine", "discharged": "Discharged", "charged": "Charged"}
    out = []
    for state, e in zip(states, potentials, strict=True):
        pot = format_potential(e)
        out.append(f"{pot} V" if pot else words.get(state, "?"))
    return out


def fit_label(text: str, max_chars: int = 16) -> str:
    """``text`` cut to ``max_chars`` characters with a final "…" when it is longer (whitespace at the cut is dropped)."""
    text = " ".join(str(text or "").split())
    if max_chars < 2 or len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


#: the y-axis labels of the cascade, the ordered "vs state of charge" and the heatmap (2026-11-20; stored in the PlotSpec)
Y_LABEL_MODES = ("potential", "intensity", "name")
Y_LABEL_LABELS = {"Potential labels": "potential", "Relative intensity": "intensity", "Sample name": "name"}
#: what a row / trace label says (2026-11-20, second round; stored in the PlotSpec): "D −0.40 V" | "−0.40 V" | the scan's name | the
#: file name it was read from (without the extension; the scan's name when there is none)
LABEL_TEXTS = ("state_potential", "potential", "display_name", "full_name")
LABEL_TEXT_LABELS = {"State + potential": "state_potential", "Potential only": "potential", "Display name": "display_name", "Full name": "full_name"}
#: a label longer than this is cut with "…" (full text on hover): about 20 % of the width of a plot in the Compare card at 1280 px
#: (≈ 560 px) at the 11-px tick font (≈ 7 px per character)
LABEL_MAX_CHARS = 16


#: the order of the scans in "vs state of charge", the cascade and the heatmap (2026-11-19); "potential" is the default
SCAN_ORDERS = ("potential", "path", "acquisition")
SCAN_ORDER_LABELS = {"Potential": "potential", "Reaction path": "path", "Acquisition order": "acquisition"}


def scan_order(
    mode: str,
    states: Sequence[str],
    cycles: Sequence[int],
    potentials: Sequence[float | None],
    times: Sequence[float | None],
    direction: str = "discharge_first",
) -> list[int]:
    """Indices of the scans in the chosen order.

    * ``potential``: increasing potential; scans without one last (in the given order).
    * ``path``: the reaction path (:func:`path_order`): pristine → discharge (potential falling) → charge (rising), per cycle; unknown
      state last.
    * ``acquisition``: by acquisition time (``times``, any increasing number such as a POSIX time); scans without one last.
    Ties keep the given order."""
    n = len(states)

    def finite(v: float | None) -> bool:
        return v is not None and math.isfinite(v)

    if mode == "path":
        return path_order(states, cycles, potentials, direction)
    if mode == "acquisition":
        return sorted(range(n), key=lambda i: (0, float(times[i]), i) if finite(times[i]) else (1, 0.0, i))  # type: ignore[arg-type]
    if mode == "potential":
        return sorted(range(n), key=lambda i: (0, float(potentials[i]), i) if finite(potentials[i]) else (1, 0.0, i))  # type: ignore[arg-type]
    raise ValueError(f"Unknown scan order {mode!r}: choose one of {', '.join(SCAN_ORDERS)}.")


def state_missing(state: str | None) -> bool:
    """A scan whose state (pristine / discharged / charged) is not known: its path label is shown amber."""
    return (state or "unknown") not in ("pristine", "discharged", "charged")


def resolve_direction(choice: str, first_half_cycles: Sequence[str | None]) -> tuple[str, bool, str]:
    """``(direction, fallback, note)`` of the reaction path. ``choice`` = auto / discharge_first / charge_first; ``first_half_cycles`` =
    the direction (``charge`` / ``discharge`` / None) of the first half-cycle of each linked cycling experiment. Auto takes their common
    direction; with none, or when they disagree, it falls back to discharge first (``fallback`` = True: shown amber)."""
    if choice in ("discharge_first", "charge_first"):
        return choice, False, ""
    known = {d for d in first_half_cycles if d in ("charge", "discharge")}
    if len(known) == 1:
        d = next(iter(known))
        first = "charge_first" if d == "charge" else "discharge_first"
        return first, False, f"Auto: {d} first, from the first half-cycle of the linked cycling data."
    if len(known) > 1:
        return "discharge_first", True, "Auto: the linked experiments start in different directions; discharge first is assumed."
    return "discharge_first", True, "Auto: no linked cycling data; discharge first is assumed."


__all__ = [
    "BRANCH_LETTER",
    "LABEL_MAX_CHARS",
    "LABEL_TEXTS",
    "LABEL_TEXT_LABELS",
    "PATH_DIRECTIONS",
    "PATH_DIRECTION_LABELS",
    "SCAN_ORDERS",
    "SCAN_ORDER_LABELS",
    "Y_LABEL_LABELS",
    "Y_LABEL_MODES",
    "fit_label",
    "format_potential",
    "path_labels",
    "path_order",
    "potential_labels",
    "potential_only_labels",
    "resolve_direction",
    "scan_order",
    "state_missing",
]  # fmt: skip
