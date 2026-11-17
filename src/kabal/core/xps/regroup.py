"""Regroup XPS entries (user's request of 2026-11-17): a depth profile and the surface spectra of one sample imported as separate entries
(before they were grouped on import) are merged into ONE entry. Pure planning, no storage, no Panel.

Two entries belong together when their batch and name match (:func:`kabal.core.xps.samples.group_key`, case and spacing ignored), the
same rule the import uses. The entry with the lowest id stays; the others become files of it. A group is merged only when the entries do
not contradict each other on the sample's own values (experiment link, state, potential, composition): a contradiction is reported and
the group is left alone, never decided silently.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from kabal.core.xps.samples import group_key

#: the sample values that must agree (or be empty on one side) for two entries to be one sample
CHECKED_FIELDS = ("experiment_id", "state", "potential_V", "composition")


@dataclass(frozen=True)
class RegroupItem:
    """What the plan needs of one sample entry."""

    acq_id: str
    batch: str | None
    name: str
    experiment_id: str | None = None
    state: str | None = None
    potential_V: float | None = None
    composition: str | None = None


@dataclass(frozen=True)
class RegroupStep:
    """Merge ``absorbed`` into ``target``; ``fill`` = values the target lacks and takes from the absorbed entries."""

    target: str
    absorbed: tuple[str, ...]
    name: str
    fill: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RegroupSkip:
    """A group that was left alone and why."""

    ids: tuple[str, ...]
    name: str
    reason: str


@dataclass(frozen=True)
class RegroupPlan:
    steps: list[RegroupStep]
    skipped: list[RegroupSkip]

    @property
    def n_merged(self) -> int:
        return sum(len(s.absorbed) for s in self.steps)

    def summary(self) -> str:
        """``2 entries will be merged into 1 (B25_035V_Dch_01)``-style lines for the confirmation."""
        lines = [f"{s.name}: {', '.join((s.target, *s.absorbed))} → one entry ({s.target})" for s in self.steps]
        lines += [f"{k.name}: left alone ({k.reason})" for k in self.skipped]
        return "\n".join(lines)


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) < 1e-9
        except (TypeError, ValueError):
            return False
    if isinstance(a, str) and isinstance(b, str):
        return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()
    return a == b


def plan_regroup(items: Iterable[RegroupItem]) -> RegroupPlan:
    """The merges that bring entries sharing a batch and name into one, and the groups left alone (contradicting values)."""
    groups: dict[tuple[str, str], list[RegroupItem]] = {}
    for it in sorted(items, key=lambda i: i.acq_id):
        if not (it.name or "").strip():
            continue
        groups.setdefault(group_key(it.batch, it.name), []).append(it)
    steps: list[RegroupStep] = []
    skipped: list[RegroupSkip] = []
    for members in groups.values():
        if len(members) < 2:
            continue
        target, rest = members[0], members[1:]
        fill: dict[str, Any] = {}
        clash: str | None = None
        for f in CHECKED_FIELDS:
            known = [getattr(m, f) for m in members if getattr(m, f) not in (None, "")]
            if any(not _same(known[0], v) for v in known[1:]):
                clash = f"different {f.replace('_V', '').replace('_', ' ')}: " + " vs ".join(str(v) for v in dict.fromkeys(known))
                break
            if known and getattr(target, f) in (None, ""):
                fill[f] = known[0]
        ids = tuple(m.acq_id for m in members)
        if clash is not None:
            skipped.append(RegroupSkip(ids, target.name, clash))
        else:
            steps.append(RegroupStep(target.acq_id, tuple(m.acq_id for m in rest), target.name, fill))
    return RegroupPlan(steps, skipped)


__all__ = ["CHECKED_FIELDS", "RegroupItem", "RegroupPlan", "RegroupSkip", "RegroupStep", "plan_regroup"]
