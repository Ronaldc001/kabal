"""Tokens read from a file name that are shared by XRD and electrochemistry files: composition, C-rate, state and cycle.

GEMINI.md rule 18 used to forbid interpreting the varying part of a file name. The user's file naming (Phase 11g) is now a convention
that Kabal reads, with these safeguards: every value is only a *suggestion*, shown amber until the user confirms it; the free text is kept
verbatim (the composition is never split into fields); and nothing here touches ``core`` calculations.

Names this is written for (all read in the user's message of 2026-10-31, not from files)::

    XRD:     2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V   = date, initials, batch, composition, state, potential
    Cycling: 1-3M_V2S3-Li2S_0p05C       V2S3-LI2S-1-8M_Cyc_0p05C   = composition (+ C-rate)

* composition: the text from the first token after the date / batch / cell / initials up to the first stop token (a state word, a
  potential, a C-rate, a cycle, ``Cyc``, ``MIX``, initials). Returned verbatim.
* C-rate: a token ``0p05C`` -> 0.05, ``1C`` -> 1.0 (digits, optional ``p`` decimal, a capital C).
* state: ``Charge`` / ``Discharge`` / ``Pristine`` / ``OCV`` words, case-insensitive, with suffixes tolerated (``Dischargeat``, ``Chargeat``,
  ``charged``). OCV is a rest state before cycling and is read as ``pristine``.
* cycle: ``C1`` / ``C2`` / ``cycle2``; never confused with a C-rate (``0p05C``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

_DATE = re.compile(r"(?<!\d)(20\d{2})[_-]?(\d{1,2})[_-]?(\d{1,2})(?!\d)")
_TOKEN = re.compile(r"[^-_\s]+")
_SEPARATORS = re.compile(r"[-_\s]+")
_BATCH = re.compile(r"^[Bb]\d+$")
_CELL = re.compile(r"^[A-Z]{1,4}\d+$")
_INITIALS = re.compile(r"^[A-Z]{2,3}$")
_POTENTIAL_TOKEN = re.compile(r"^[-+m]?\d+(?:[p.]\d+)?V$")
_C_RATE = re.compile(r"^(?P<whole>\d+)(?:[p.](?P<frac>\d+))?C$")
_CYCLE = re.compile(r"^(?:C|cycle|Cycle|CYCLE)(?P<n>\d{1,3})$")
_EXTENSION = re.compile(r"\.(?:raw|xy|xye|dat|txt|csv|mpr|mpt|xrdml|xlsx?|asc|ras|brml|dta)$", re.IGNORECASE)
_EC_LAB_SUFFIX = re.compile(r"_{1,2}\d+_[A-Za-z0-9]+_C\d+$")

#: Words that end the composition without meaning anything else (the operator's initials, "mixture", "reagent", the cycling label).
_STOP_WORDS = frozenset({"RC", "MIX", "REACTIVO", "CYC", "CYCLE", "CYCLING"})

STATES = ("charged", "discharged", "pristine")


def state_word(token: str) -> str | None:
    """The state a single token names (``charged`` / ``discharged`` / ``pristine``), or ``None``. Case-insensitive; suffixes such as the
    ``at`` of ``Dischargeat`` are tolerated. OCV counts as ``pristine`` (a rest state before cycling)."""
    low = token.casefold()
    if low.startswith("discharg"):
        return "discharged"
    if low.startswith("charg"):
        return "charged"
    if low.startswith("pristin") or low == "ocv":
        return "pristine"
    return None


def is_cycle_token(token: str) -> bool:
    """``C1`` / ``C2`` / ``cycle2`` (a capital C followed by digits only; ``0p05C`` is a C-rate and never a cycle)."""
    return _CYCLE.match(token) is not None


def is_c_rate_token(token: str) -> bool:
    return _C_RATE.match(token) is not None


def _stem(name: str) -> str:
    stem = _EXTENSION.sub("", name.strip())
    stem = stem.removesuffix("_LOOP")
    return _EC_LAB_SUFFIX.sub("", stem)


def parse_c_rate(name: str) -> tuple[float, str] | None:
    """``(rate in C, matched token)`` of the first C-rate token (``0p05C`` -> 0.05), or ``None``."""
    for m in _TOKEN.finditer(_stem(name)):
        c = _C_RATE.match(m.group())
        if c:
            whole, frac = c.group("whole"), c.group("frac")
            value = float(f"{whole}.{frac}") if frac is not None else float(whole)
            if value > 0:
                return value, m.group()
    return None


def parse_state(name: str) -> str | None:
    """The first state word of a file name (``charged`` / ``discharged`` / ``pristine``), or ``None`` (the state stays unknown)."""
    for m in _TOKEN.finditer(_stem(name)):
        state = state_word(m.group())
        if state:
            return state
    return None


def parse_cycle(name: str) -> int | None:
    """The cycle token of a file name (``C2`` -> 2, ``cycle3`` -> 3), or ``None``. A C-rate such as ``0p05C`` is not a cycle."""
    for m in _TOKEN.finditer(_stem(name)):
        c = _CYCLE.match(m.group())
        if c and int(c.group("n")) >= 1:
            return int(c.group("n"))
    return None


def _is_stop(token: str) -> bool:
    return (
        token.upper() in _STOP_WORDS
        or state_word(token) is not None
        or is_cycle_token(token)
        or is_c_rate_token(token)
        or _POTENTIAL_TOKEN.match(token) is not None
    )


def parse_composition(name: str) -> str | None:
    """The composition text of a file name, as written (``2026_10_13_RC_B21_V2S3Li2S_1-1M_Dischargeat_-0p13V`` -> ``V2S3Li2S_1-1M``).

    It starts at the first token after the date that is not the operator's initials (2-3 capitals), a batch token (``B21``) or a cell
    token (``ZQ6``), and runs up to the token before the first stop token (state word, potential, C-rate, cycle, ``Cyc``, ``MIX``,
    initials). With no date the whole name is searched. The text is never split into fields. ``None`` when nothing is left."""
    stem = _stem(name)
    m = _DATE.search(stem)
    rest = stem[m.end() :] if m else stem
    tokens = list(_TOKEN.finditer(rest))
    start = 0
    after_batch = False
    for k, tk in enumerate(tokens):  # text before the batch token (date leftovers, "Cyc", initials) is never the composition
        if _BATCH.match(tk.group()):
            start, after_batch = k + 1, True
            break
    while start < len(tokens):
        t = tokens[start].group()
        # right after the batch the text is the composition as written (CTRL_...); without a batch, leading initials (RC) are skipped
        if (not after_batch and (_BATCH.match(t) or _CELL.match(t) or (_INITIALS.match(t) and t.upper() not in {"LI"}))) or (
            after_batch and _CELL.match(t) and start + 1 < len(tokens) and start == k + 1
        ):
            start += 1
            continue
        break
    end = start
    last = len(tokens) - 1
    while end < len(tokens) and not _is_stop(tokens[end].group()) and not (end == last and end > start and _CELL.match(tokens[end].group())):
        end += 1  # a cell token that ends the name (..._XCL08) is the cell, not part of the composition
    if end <= start:
        return None
    return rest[tokens[start].start() : tokens[end - 1].end()] or None


def composition_key(text: str | None) -> str:
    """The key two spellings of one composition share: case-insensitive, ``-`` / ``_`` / spaces ignored
    (``V2S3Li2S_1-1M`` and ``V2S3-LI2S_1-1M`` give ``v2s3li2s11m``)."""
    return _SEPARATORS.sub("", (text or "").casefold())


def match_composition(text: str, existing: Iterable[str]) -> str | None:
    """The existing composition that equals ``text`` after normalisation (the first in the given order), else ``None``."""
    key = composition_key(text)
    if not key:
        return None
    return next((c for c in existing if composition_key(c) == key), None)


@dataclass(frozen=True)
class NameTokens:
    """Everything the shared parser reads from one file name (``None`` = not found)."""

    composition: str | None = None
    c_rate: float | None = None
    state: str | None = None
    cycle: int | None = None


def parse_name_tokens(name: str) -> NameTokens:
    rate = parse_c_rate(name)
    return NameTokens(parse_composition(name), rate[0] if rate else None, parse_state(name), parse_cycle(name))


__all__ = [
    "STATES",
    "NameTokens",
    "composition_key",
    "is_c_rate_token",
    "is_cycle_token",
    "match_composition",
    "parse_c_rate",
    "parse_composition",
    "parse_cycle",
    "parse_name_tokens",
    "parse_state",
    "state_word",
]
