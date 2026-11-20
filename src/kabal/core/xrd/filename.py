"""Filename tokens of an XRD scan: batch, cell, date and a potential written with the "p" decimal convention (Phase 11b).

Every value is a *suggestion* shown amber until the user confirms it. The composition is kept as free text (never split into fields);
composition, state and cycle come from ``core/filename_tokens.py`` (Phase 11g, which replaces the old "free text, never read" rule).

* batch: a token ``B\\d+`` (``B21``)
* cell: the last token ``[A-Z]{1,4}\\d+`` that is not the batch and not the first token (the first token of an instrument file name
  is usually its scan counter, e.g. ``PSD7010``)
* date: ``2026_10_06`` / ``2026-10-06`` / ``20261006``
* composition / state / cycle: see ``core/filename_tokens.py`` (``V2S3Li2S_1-1M``, ``Dischargeat`` -> discharged, ``C2`` -> cycle 2)
* potential: ``2p4V`` -> 2.4 V, ``LI-3p05V`` -> 3.05 V, ``4V`` -> 4.0 V (the unit is a capital V after the number); a sign that starts
  a token is kept: ``_-0p13V`` / ``_m0p13V`` -> -0.13 V
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from kabal.core.filename_tokens import (
    is_cycle_token,
    parse_c_rate,
    parse_cycle,
    parse_material,
    parse_state,
)

#: the unit may follow a space (``1.65 V``, the user's names of 2026-11-20); it is never glued to letters or digits after it
_POTENTIAL = re.compile(r"(?P<sign>[-+]|m)?(?P<whole>\d+)(?:[p.](?P<frac>\d+))?\s?V(?![A-Za-z0-9])")
_DATE = re.compile(r"(?<!\d)(20\d{2})[_-]?(\d{1,2})[_-]?(\d{1,2})(?!\d)")
_BATCH = re.compile(r"^[Bb]\d+$")
_CELL = re.compile(r"^[A-Z]{1,4}\d+$")


@dataclass(frozen=True)
class XrdFilenameTokens:
    """What could be read from a file name (``None`` = not found). ``potential_token`` is the text it was read from."""

    batch: str | None = None
    cell_id: str | None = None
    date: str | None = None  # ISO yyyy-mm-dd
    potential_V: float | None = None
    potential_token: str | None = None
    composition: str | None = None
    description: str = ""  # free words in front of the composition (stored as the scan's notes)
    state: str | None = None  # charged | discharged | pristine
    cycle: int | None = None  # None = not in the name (the default cycle is 1)
    c_rate: float | None = None


def parse_potential_token(text: str) -> tuple[float, str] | None:
    """``(volts, matched text)`` of the first potential in ``text`` using the "p" decimal convention, or ``None``.

    The value may be signed: ``-0p13V`` and ``m0p13V`` are -0.13 V. A "-" (or "m") counts as a sign only when it starts a token, i.e. it is
    not glued to the letters or digits before it, so ``LI-3p05V`` is +3.05 V (the "-" there is a separator).
    """
    for m in _POTENTIAL.finditer(text):
        sign, start = m.group("sign"), m.start()
        before = text[start - 1] if start > 0 else ""
        if sign and before.isalnum():
            if sign == "m":
                continue  # "m" inside a word ("Item0p1V"): the digits are glued to letters
            sign, start = None, m.start("whole")  # "LI-3p05V": the "-" is a separator
        elif not sign and before.isalnum():
            continue
        whole, frac = m.group("whole"), m.group("frac")
        value = float(f"{whole}.{frac}") if frac is not None else float(whole)
        if sign in ("-", "m"):
            value = -value
        return value, text[start : m.end()]
    return None


def parse_xrd_filename(filename: str) -> XrdFilenameTokens:
    stem = Path(filename).stem
    tokens = [t for t in re.split(r"[_\s-]+", stem) if t]
    batch = next((t.upper() for t in tokens if _BATCH.match(t)), None)
    cell = None
    for idx in range(len(tokens) - 1, 0, -1):
        tok = tokens[idx]
        if _CELL.match(tok) and not _BATCH.match(tok) and not is_cycle_token(tok):
            cell = tok
            break
    when = None
    m = _DATE.search(stem)
    if m:
        try:
            when = date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            when = None
    pot = parse_potential_token(stem)
    rate = parse_c_rate(stem)
    material = parse_material(stem)
    return XrdFilenameTokens(
        batch, cell, when, pot[0] if pot else None, pot[1] if pot else None,
        composition=material.composition or None, description=material.description, state=parse_state(stem), cycle=parse_cycle(stem),
        c_rate=rate[0] if rate else None,
    )  # fmt: skip


_BATCH_SEPARATORS = re.compile(r"[-_\s]+")


def batch_key(name: str | None) -> str:
    """The key two spellings of one batch share: case-insensitive, ``-`` / ``_`` / spaces ignored.

    ``V2S3LI2S-1-1M``, ``V2S3-LI2S_1-1M`` and ``V2S3-Li2S_1-1M`` all give ``v2s3li2s11m``."""
    return _BATCH_SEPARATORS.sub("", (name or "").casefold())


def match_batch(name: str, existing: Iterable[str]) -> str | None:
    """The existing batch that is the same as ``name`` after normalisation (the first in the given order), else ``None``."""
    key = batch_key(name)
    if not key:
        return None
    return next((b for b in existing if batch_key(b) == key), None)


def batch_state(
    stored: str | None, token: dict[str, Any] | None, filename: str | None, existing: Iterable[str] = ()
) -> tuple[str, str]:
    """``(batch, state)`` shown for a scan. ``stored`` is its batch, ``token`` the ``filename_tokens["batch"]`` record (``value`` /
    ``confirmed`` / ``kind``), ``filename`` its source file name.

    ``manual`` = typed, assigned or confirmed by the user (always wins); ``filename`` = read from a B<number> token (amber until
    confirmed); ``none``. A scan without a stored batch shows the B<number> token of its name, if any. The batch is never guessed from
    the composition text."""
    batch = (stored or "").strip()
    if batch:
        if isinstance(token, dict) and not token.get("confirmed", True):
            return batch, str(token.get("kind") or "filename")
        return batch, "manual"
    if not filename:
        return "", "none"
    tok = parse_xrd_filename(filename)
    if tok.batch:
        return tok.batch, "filename"
    return "", "none"


def match_experiments(tokens: XrdFilenameTokens, experiments: list[dict[str, Any]]) -> list[str]:
    """Ids of the experiments whose batch AND cell equal the tokens (case-insensitive). Both tokens are needed: a batch alone does not
    identify an experiment. One id = a proposal, several = ambiguous (the user chooses), none = no proposal."""
    if not tokens.batch or not tokens.cell_id:
        return []
    out = []
    for exp in experiments:
        b = str(exp.get("batch") or "").strip().casefold()
        c = str(exp.get("cell_id") or "").strip().casefold()
        if b == tokens.batch.casefold() and c == tokens.cell_id.casefold():
            out.append(str(exp["experiment_id"]))
    return out


__all__ = [
    "XrdFilenameTokens",
    "batch_key",
    "batch_state",
    "match_batch",
    "match_experiments",
    "parse_potential_token",
    "parse_xrd_filename",
]
