"""Chemical-state names and the project's chemical-state library (user's answers of 2026-11-16).

The project keeps a list the USER fills in: a name as it should be shown (``PS4^3-``, ``Li2S``, ``polysulfide``, ``Ti–S``, ``Ti–O`` ...)
and, optionally, the line it belongs to, a reference binding energy and where that value comes from (a citation). No energy is built
in: the app never types one. A fit component (a single peak or a doublet) can carry a name; quantification (14d) and Compare /
Dashboard (14f) follow a species across samples by it. A row with a line and an energy is used only to SUGGEST a name for a fitted
component whose centre (calibrated axis) is close to it; the user decides.

The same name may appear on several rows (one per line, e.g. ``Li2S`` for S 2p and for Li 1s); a (name, line) pair is unique and
nothing else is: two entries of one line may share an energy (O 1s 530 eV for a V-O lattice and for a TiO2 lattice O). Round 1124: an
optional ``group`` (an element or a phase: V, Ti, CEI, electrolyte ...) sorts the entries in the editor and the seed checklist.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass

STATE_NAME_MAX_LEN = 60
#: a library energy suggests its name for a component whose centre is within this distance (eV, calibrated axis; proposal)
SUGGEST_TOLERANCE_EV = 0.5


@dataclass(frozen=True)
class StateName:
    """One row of the project's chemical-state library: a name, optionally its line, a reference binding energy (eV) with its source,
    and a free note."""

    name: str
    note: str = ""
    line: str = ""
    be_eV: float | None = None
    source: str = ""
    group: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: object) -> StateName | None:
        if isinstance(d, str):
            return cls(d)
        if not isinstance(d, dict) or not isinstance(d.get("name"), str):
            return None
        be = d.get("be_eV")
        try:
            be_f = None if be in (None, "") else float(be)
        except (TypeError, ValueError):
            be_f = None
        return cls(d["name"], str(d.get("note") or ""), str(d.get("line") or ""), be_f, str(d.get("source") or ""),
                   str(d.get("group") or ""))  # fmt: skip


_LATEX_WRAP = re.compile(r"\\(?:text|mathrm|mathit|textrm|rm|ce)\s*\{([^{}]*)\}")
_LATEX_SUB = re.compile(r"_\{([^{}]*)\}|_([0-9A-Za-z+-])")
_LATEX_SUP = re.compile(r"\^\{([^{}]*)\}")


def strip_latex(text: object) -> tuple[str, bool]:
    r"""A name pasted as LaTeX (``$\text{TiO}_2$``, ``$\mathrm{PS_4^{3-}}$``) as plain text the app typesets itself (``TiO2``,
    ``PS4^3-``), and whether anything was changed. Text without ``$`` or a backslash is returned as it is."""
    s = str(text or "")
    if "$" not in s and "\\" not in s:
        return s, False
    out = s.replace("$", "")
    out = _LATEX_SUP.sub(lambda m: "^" + m.group(1), out)
    out = _LATEX_SUB.sub(lambda m: m.group(1) if m.group(1) is not None else m.group(2), out)
    for _ in range(3):  # nested wrappers
        out = _LATEX_WRAP.sub(r"\1", out)
    out = out.replace("{", "").replace("}", "").replace("\\", "")
    return out, out != s


def clean_state_name(text: object) -> str:
    """The name as stored: LaTeX pasted into it removed (``strip_latex``), surrounding spaces removed and inner runs of spaces made
    one (the other characters are kept as typed)."""
    return " ".join(strip_latex(text)[0].split())


def validate_state_names(rows: list[StateName]) -> str | None:
    """Why the library cannot be saved, or ``None``: every name non-empty and at most ``STATE_NAME_MAX_LEN`` characters; a (name,
    line) pair once; an energy needs its line and its source, and must be a positive number."""
    seen: set[tuple[str, str]] = set()
    for r in rows:
        name = clean_state_name(r.name)
        if not name:
            return "A chemical-state name cannot be empty."
        if len(name) > STATE_NAME_MAX_LEN:
            return f"'{name[:20]}…' is too long (at most {STATE_NAME_MAX_LEN} characters)."
        key = (name.casefold(), clean_state_name(r.line).casefold())
        if key in seen:
            return f"'{name}'" + (f" for {r.line}" if r.line else "") + " is in the list twice."
        seen.add(key)
        if r.be_eV is not None:
            if not (math.isfinite(r.be_eV) and r.be_eV > 0):
                return f"{name}: the binding energy must be a positive number of eV."
            if not clean_state_name(r.line):
                return f"{name}: fill in the Line column: say which line the {r.be_eV:g} eV belongs to (e.g. O 1s). Two entries of one line may share an energy."
            if not clean_state_name(r.source):
                return f"{name}: say where the {r.be_eV:g} eV comes from (Source: a paper, a reference sample, NIST SRD 20 …)."
    return None


def unique_names(rows: list[StateName]) -> list[str]:
    """The names of the library, once each, in list order."""
    out: list[str] = []
    for r in rows:
        if r.name not in out:
            out.append(r.name)
    return out


@dataclass(frozen=True)
class StateSuggestion:
    name: str
    be_eV: float
    source: str
    delta_eV: float  # component centre − library energy


def suggest_states(
    line: str, centre_eV: float, rows: list[StateName], tolerance_eV: float = SUGGEST_TOLERANCE_EV, splitting_eV: float | None = None,
) -> list[StateSuggestion]:  # fmt: skip
    """Library states of ``line`` whose main-peak energy is within ``tolerance_eV`` of ``centre_eV`` (both on the calibrated axis; a
    component's centre is its main peak), closest first. Lines are matched as ``core.xps.line_match`` normalises them (case, spaces,
    a spin-orbit suffix and a ``(2)`` copy suffix ignored); a partner (1/2) entry counts through its main peak (``splitting_eV``)."""
    from kabal.core.xps.line_match import match_library  # line_match imports this module

    out = [
        StateSuggestion(s.name, s.be_eV, s.source, centre_eV - s.be_eV)
        for s in match_library(line, rows, splitting_eV).states
        if abs(centre_eV - s.be_eV) <= tolerance_eV
    ]
    return sorted(out, key=lambda s: abs(s.delta_eV))


__all__ = [
    "STATE_NAME_MAX_LEN",
    "SUGGEST_TOLERANCE_EV",
    "StateName",
    "StateSuggestion",
    "clean_state_name",
    "strip_latex",
    "suggest_states",
    "unique_names",
    "validate_state_names",
]
