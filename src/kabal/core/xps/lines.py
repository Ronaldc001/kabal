"""Region names of PHI files -> labels (``S2p`` -> ``S 2p``, ``Su1s`` -> ``Survey``) (Phase 14a).

The name is the one typed in MultiPak; the atomic number of the region table is the second source (111 = survey in every file
read). Nothing else is inferred from a name: ``V2p3`` stays ``V 2p3`` (the trailing digit is shown, not interpreted).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

SURVEY_ATOMIC_NUMBER = 111
_NAME = re.compile(r"^(?P<el>[A-Z][a-z]?)(?P<n>\d)(?P<l>[spdf])(?P<rest>\w*)$")


@dataclass(frozen=True)
class RegionLine:
    """``element`` (symbol, or ``None`` for a survey or an unreadable name) and ``label`` for the UI."""

    element: str | None
    orbital: str | None  # "2p", "1s", ...
    label: str
    survey: bool


def is_survey(name: str, atomic_number: int | None = None) -> bool:
    return atomic_number == SURVEY_ATOMIC_NUMBER or name.strip().casefold() in {"su1s", "survey"}


def region_line(name: str, atomic_number: int | None = None) -> RegionLine:
    """Label of a region (``S2p`` -> ``S 2p``; ``Su1s`` -> ``Survey``; an unknown name is shown as it is)."""
    clean = name.strip()
    if is_survey(clean, atomic_number):
        return RegionLine(None, None, "Survey", True)
    m = _NAME.match(clean)
    if not m:
        return RegionLine(None, None, clean or "(unnamed region)", False)
    orbital = f"{m.group('n')}{m.group('l')}"
    rest = m.group("rest")
    return RegionLine(m.group("el"), orbital, f"{m.group('el')} {orbital}{rest}", False)


def region_labels(names: list[str], atomic_numbers: list[int | None] | None = None) -> list[str]:
    """Labels of a list of regions; a label that repeats (Ti 2p measured three times per cycle) gets ``(2)``, ``(3)``."""
    zs = atomic_numbers or [None] * len(names)
    base = [region_line(n, z).label for n, z in zip(names, zs, strict=True)]
    seen: dict[str, int] = {}
    out = []
    for lbl in base:
        seen[lbl] = seen.get(lbl, 0) + 1
        out.append(lbl if base.count(lbl) == 1 else f"{lbl} ({seen[lbl]})")
    return out


__all__ = ["SURVEY_ATOMIC_NUMBER", "RegionLine", "is_survey", "region_labels", "region_line"]
