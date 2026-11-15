"""File-name tokens of XPS files (Phase 14a; the user's convention of 2026-11-15, design section 0 item 3).

The names are typed at the instrument as the stage-position name (``DefectPosName: B25_035V_Dch_01``, also inside the file name
``Ronal_01_149_12_B25_prist_01.spe``). Read from it, every value an AMBER suggestion until the user confirms it (GEMINI.md rule 18):

* batch: a token ``B\\d+`` (``B25``);
* potential, **XPS convention**: digits followed by a capital ``V``, with an **implicit decimal after the first digit**:
  ``035V`` = 0.35 V, ``21V`` = 2.1 V, ``-013V`` = -0.13 V, ``05V`` = 0.5 V, ``3V`` = 3 V. The "p" decimal of the XRD names
  (``2p1V``) is unambiguous and also accepted. A leading ``-`` is a minus sign;
* state: ``prist`` = pristine, ``Dch`` = discharged, ``Ch`` = charged (case-insensitive), plus the words the XRD parser knows
  (``Discharge``, ``charged``, ``pristine``, ``OCV``);
* composition: the same free-text rule as every other file (``core.filename_tokens.parse_material``); none in the files seen.

Nothing else of the name is interpreted (the trailing ``_01`` / ``_1`` and the file counter are kept only as text in the name).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from kabal.core.filename_tokens import parse_material, state_word

#: A discharged sample whose potential is positive and below this value gets the amber "check sign" hint (default; approved by the
#: user, design Q14, and editable per project: ``storage.xps.XpsStore.check_sign_threshold``).
CHECK_SIGN_BELOW_V = 0.2
CHECK_SIGN_MAX_V = 5.0

_BATCH = re.compile(r"^[Bb]\d+$")
_POTENTIAL = re.compile(r"^(?P<sign>[-+])?(?P<digits>\d+)(?:p(?P<frac>\d+))?V$")
_STATE_ABBREVIATIONS = {"prist": "pristine", "dch": "discharged", "ch": "charged"}


@dataclass(frozen=True)
class XpsFilenameTokens:
    """What could be read (``None`` = not found); ``source`` is the text the tokens were read from."""

    batch: str | None = None
    potential_V: float | None = None
    potential_token: str | None = None
    state: str | None = None  # charged | discharged | pristine
    composition: str | None = None
    source: str = ""

    @property
    def has_tokens(self) -> bool:
        return any(v is not None for v in (self.batch, self.potential_V, self.state, self.composition))


def parse_xps_potential(token: str) -> float | None:
    """Volts of one potential token in the XPS convention (``035V`` -> 0.35, ``-013V`` -> -0.13, ``2p1V`` -> 2.1), else ``None``."""
    m = _POTENTIAL.match(token.strip())
    if not m:
        return None
    digits, frac = m.group("digits"), m.group("frac")
    if frac is not None:
        value = float(f"{digits}.{frac}")
    elif len(digits) == 1:
        value = float(digits)
    else:
        value = float(f"{digits[0]}.{digits[1:]}")
    return -value if m.group("sign") == "-" else value


def xps_state_word(token: str) -> str | None:
    """``prist`` / ``Dch`` / ``Ch`` and the XRD state words -> ``pristine`` / ``discharged`` / ``charged``, else ``None``."""
    return _STATE_ABBREVIATIONS.get(token.strip().casefold()) or state_word(token)


def parse_xps_name(text: str) -> XpsFilenameTokens:
    """Tokens of a position name (``B25_035V_Dch_01``) or of a file name (the extension is dropped)."""
    stem = Path(text).stem if Path(text).suffix.lower() in {".spe", ".pro"} else text
    tokens = [t for t in re.split(r"[_\s]+", stem) if t]
    batch = next((t.upper() for t in tokens if _BATCH.match(t)), None)
    pot, pot_token, state = None, None, None
    for t in tokens:
        if pot is None:
            v = parse_xps_potential(t)
            if v is not None:
                pot, pot_token = v, t
                continue
        if state is None:
            state = xps_state_word(t)
    material = parse_material(stem)
    return XpsFilenameTokens(
        batch=batch, potential_V=pot, potential_token=pot_token, state=state, composition=material.composition or None, source=stem
    )


def tokens_for_file(filename: str, position_name: str | None) -> XpsFilenameTokens:
    """The tokens of a PHI file: from its stage-position name when the header has one (what the user typed), else from its file name."""
    if position_name and position_name.strip():
        return parse_xps_name(position_name.strip())
    return parse_xps_name(filename)


def check_sign_hint(state: str | None, potential_V: float | None, below_V: float = CHECK_SIGN_BELOW_V) -> bool:
    """True when a discharged sample has a positive potential below ``below_V`` (the project's editable threshold, default 0.2 V):
    the minus may be missing from the name (``013V``)."""
    return state == "discharged" and potential_V is not None and 0.0 < potential_V < below_V


__all__ = [
    "CHECK_SIGN_BELOW_V",
    "CHECK_SIGN_MAX_V",
    "XpsFilenameTokens",
    "check_sign_hint",
    "parse_xps_name",
    "parse_xps_potential",
    "tokens_for_file",
    "xps_state_word",
]
