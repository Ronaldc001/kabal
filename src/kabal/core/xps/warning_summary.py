"""Step ③ messages by severity (round 1124).

A fit and a library seed can say many things: a peak at its bound or not significant, a calibration missing, a centre far from its
library energy — and, as plain information, how a library entry was read (a partner entry gives the splitting, an entry without a
sub-level is taken as the main peak, a name that does not match the library's spelling). The first kind is a **problem** and stays
in view; the second is a **note** and is folded away. Repeated messages are merged (``text (×3)``).

A message is a note only when it matches one of ``NOTE_PATTERNS`` (cosmetic, nothing to act on); anything unknown stays a problem, so a
new warning is never hidden by accident.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

#: messages that only explain how the library was read (case ignored)
NOTE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"library'?s partner entry",
        r"partner entry",
        r"entries without a sub-level",
        r"second (main-peak|partner) entry",
        r"not a sub-level of",
        r"\bleft out\b",
        r"does not match the library",
        r"not (in|found in) (the|your) (chemical-state )?(library|list)",
        r"differs? (from the library )?only in (case|spelling)",
        r"spelled? differently",
        r"is centred on its .* entry",
    )
)


def is_note(text: str) -> bool:
    """``True`` for a cosmetic message (see the module doc)."""
    return any(p.search(text) for p in NOTE_PATTERNS)


def _key(text: str) -> str:
    return " ".join(text.casefold().split()).rstrip(".")


def dedupe(texts: list[str]) -> list[str]:
    """The messages once each in first-seen order; a message that came ``n > 1`` times reads ``"text (×n)"``."""
    order: list[str] = []
    count: dict[str, int] = {}
    first: dict[str, str] = {}
    for t in texts:
        k = _key(t)
        if not k:
            continue
        if k not in count:
            order.append(k)
            first[k] = " ".join(t.split())
            count[k] = 0
        count[k] += 1
    return [first[k] if count[k] == 1 else f"{first[k].rstrip('.')} (×{count[k]})" for k in order]


@dataclass
class Summary:
    """``problems``: shown; ``notes``: folded under "Notes (n)"."""

    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def n_problems(self) -> int:
        return len(self.problems)

    @property
    def n_notes(self) -> int:
        return len(self.notes)


def summarize(texts: list[str]) -> Summary:
    """Split ``texts`` into problems and notes and merge the repeats of each."""
    return Summary(dedupe([t for t in texts if not is_note(t)]), dedupe([t for t in texts if is_note(t)]))


__all__ = ["NOTE_PATTERNS", "Summary", "dedupe", "is_note", "summarize"]
