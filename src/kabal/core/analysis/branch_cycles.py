"""Separate cycle selection for the charge and the discharge branches (round 1123b).

The Cycles control of the profile (V–Q) and dQ/dV plots picks cycles; both half-cycles of every picked cycle are drawn ("Same for
both", the default and the only behaviour before 1123b). "Separate" gives each branch its own pick: the charge branches of the cycles
in ``charge``, the discharge branches of the cycles in ``discharge`` (one or more numbers and ranges, as the Pick field: ``1, 3-5``).

The numbers are the DISPLAYED cycle numbers (after "Treat cycle N as cycle 1"): the frame passed in is already renumbered, so they
are read against its own cycles, exactly like ``rate.picked_cycles``. A picked cycle that has no half-cycle of that direction (an
incomplete last cycle) is skipped and named in a note: "Cycle 51 has no discharge branch".

Pure logic: no Panel, DuckDB or Plotly.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import pandas as pd

from kabal.core.model import CYCLE_COL, HALF_CYCLE_COL

#: PlotSpec ``analysis.branches.mode`` values; "same" = both branches of the Cycles control's cycles (specs saved before 1123b)
BRANCH_MODES = ("same", "separate")
BRANCHES = ("charge", "discharge")
#: the view's labels of the two modes
MODE_LABELS = {"same": "Same for both", "separate": "Separate"}


@dataclass(frozen=True)
class BranchSelection:
    """The cycle pick of each branch. ``charge`` / ``discharge`` are pick texts; an empty text draws no branch of that direction."""

    mode: str = "same"
    charge: str = ""
    discharge: str = ""

    @property
    def separate(self) -> bool:
        return self.mode == "separate"

    def text(self, branch: str) -> str:
        return str(self.charge if branch == "charge" else self.discharge)


def selection_of(raw: Any) -> BranchSelection:
    """A :class:`BranchSelection` from a spec's ``analysis.branches`` dict (missing / unknown = "Same for both")."""
    if isinstance(raw, BranchSelection):
        return raw
    if not isinstance(raw, Mapping):
        return BranchSelection()
    mode = str(raw.get("mode") or "same")
    return BranchSelection(
        mode if mode in BRANCH_MODES else "same",
        str(raw.get("charge") or "").strip(),
        str(raw.get("discharge") or "").strip(),
    )


def to_dict(sel: BranchSelection) -> dict[str, str]:
    """The spec's ``analysis.branches`` group."""
    return {"mode": sel.mode, "charge": sel.charge, "discharge": sel.discharge}


def parse_pick(text: str, cycles: Sequence[int]) -> list[int]:
    """The cycles of one branch's pick text among ``cycles`` (displayed numbers); an empty text picks nothing (never "all")."""
    from kabal.core.analysis.profiles import parse_cycle_spec

    if not str(text or "").strip():
        return []
    try:
        return parse_cycle_spec(str(text), sorted({int(c) for c in cycles}))
    except (ValueError, TypeError):
        return []


def branch_cycles(
    sel: BranchSelection, cycles: Sequence[int], within: Iterable[int] | None = None
) -> dict[str, list[int]]:
    """``{"charge": [...], "discharge": [...]}``: the cycles picked for each branch among ``cycles``. ``within`` (the cycles of the
    selected rate steps, None = no restriction) narrows both picks, as the Current section narrows the Cycles control."""
    keep = None if within is None else {int(c) for c in within}
    out: dict[str, list[int]] = {}
    for branch in BRANCHES:
        picked = parse_pick(sel.text(branch), cycles)
        out[branch] = [c for c in picked if keep is None or c in keep]
    return out


def union(by_branch: Mapping[str, Sequence[int]]) -> list[int]:
    """Every cycle any branch picks (what is prepared before the branches are chosen)."""
    return sorted({int(c) for cycles in by_branch.values() for c in cycles})


def wanted(direction: str, cycle: int, by_branch: Mapping[str, Sequence[int]]) -> bool:
    """True when the ``direction`` branch of ``cycle`` is picked."""
    return int(cycle) in set(by_branch.get(direction) or ())


def select_traces(traces: Sequence[Any], by_branch: Mapping[str, Sequence[int]]) -> list[Any]:
    """The half-cycle traces (anything with ``cycle`` and ``direction``: profile or dQ/dV) whose branch is picked, in their order."""
    return [t for t in traces if wanted(str(t.direction), int(t.cycle), by_branch)]


def _direction(sub: pd.DataFrame) -> str:
    from kabal.core.analysis.profiles import _segment_direction

    return _segment_direction(sub)


def branch_presence(df: pd.DataFrame | None) -> dict[str, set[int]]:
    """``{"charge": {cycles}, "discharge": {cycles}}``: the cycles (as numbered in ``df``) that have a half-cycle of each direction.
    Half-cycle 0 (the initial rest) and half-cycles of no direction are skipped."""
    out: dict[str, set[int]] = {b: set() for b in BRANCHES}
    if df is None or df.empty or HALF_CYCLE_COL not in df.columns or CYCLE_COL not in df.columns:
        return out
    for hc_idx, sub in df.groupby(HALF_CYCLE_COL, sort=True):
        if hc_idx == 0 or sub.empty:
            continue
        direction = _direction(sub)
        if direction not in out:
            continue
        try:
            cycle = int(sub[CYCLE_COL].iloc[0])
        except (TypeError, ValueError):
            continue
        out[direction].add(cycle)
    return out


def missing_branch_notes(
    by_branch: Mapping[str, Sequence[int]], presence: Mapping[str, set[int]], name: str = ""
) -> list[str]:
    """One note per picked cycle without that branch: "Cycle 51 has no discharge branch" (``name``: the experiment's display name,
    put first when several experiments are plotted: "B21 · ZQ6: Cycle 51 has no discharge branch")."""
    prefix = f"{name}: " if name else ""
    notes: list[str] = []
    for branch in BRANCHES:
        have = presence.get(branch) or set()
        for cycle in by_branch.get(branch) or ():
            if int(cycle) not in have:
                notes.append(f"{prefix}Cycle {int(cycle)} has no {branch} branch")
    return notes


def branch_label(cycle: int, direction: str) -> str:
    """The legend name of one branch: "Cycle 1 · discharge"."""
    return f"Cycle {int(cycle)} · {direction}"


def summary(sel: BranchSelection) -> str:
    """The one-line summary of the Cycles card in Separate mode: "Charge 2 · Discharge 1"."""
    return f"Charge {sel.charge or '–'} · Discharge {sel.discharge or '–'}"
