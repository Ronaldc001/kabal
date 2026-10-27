"""Filename tokens of an XRD scan: batch, cell, date and a potential written with the "p" decimal convention (Phase 11b).

Only these tokens are read; the rest of the name (concentration, composition, state, ...) stays free text and is never interpreted
(GEMINI.md rule 18). Every value is a *suggestion* shown amber until the user confirms it.

* batch: a token ``B\\d+`` (``B21``)
* cell: the last token ``[A-Z]{1,4}\\d+`` that is not the batch and not the first token (the first token of an instrument file name
  is usually its scan counter, e.g. ``PSD7010``)
* date: ``2026_10_06`` / ``2026-10-06`` / ``20261006``
* potential: ``2p4V`` -> 2.4 V, ``LI-3p05V`` -> 3.05 V, ``4V`` -> 4.0 V (the unit is a capital V after the number)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

_POTENTIAL = re.compile(r"(?<![0-9A-Za-z])(\d+)(?:[p.](\d+))?V(?![A-Za-z0-9])")
_DATE = re.compile(r"(?<!\d)(20\d{2})[_-]?(\d{2})[_-]?(\d{2})(?!\d)")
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


def parse_potential_token(text: str) -> tuple[float, str] | None:
    """``(volts, matched text)`` of the first potential in ``text`` using the "p" decimal convention, or ``None``."""
    m = _POTENTIAL.search(text)
    if not m:
        return None
    whole, frac = m.group(1), m.group(2)
    return float(f"{whole}.{frac}") if frac is not None else float(whole), m.group(0)


def parse_xrd_filename(filename: str) -> XrdFilenameTokens:
    stem = Path(filename).stem
    tokens = [t for t in re.split(r"[_\s]+", stem) if t]
    batch = next((t.upper() for t in tokens if _BATCH.match(t)), None)
    cell = None
    for idx in range(len(tokens) - 1, 0, -1):
        tok = tokens[idx]
        if _CELL.match(tok) and not _BATCH.match(tok):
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
    return XrdFilenameTokens(batch, cell, when, pot[0] if pot else None, pot[1] if pot else None)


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


__all__ = ["XrdFilenameTokens", "match_experiments", "parse_potential_token", "parse_xrd_filename"]
