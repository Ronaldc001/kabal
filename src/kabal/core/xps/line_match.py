"""Matching the chemical-state library to a region's line (round 1122c, part 1).

The library text is kept as the user typed it (``P 2p3/2``, ``P 2p 3/2``, ``P2p3/2``, ``p 2p``, ``P 2p``); only the MATCHING is
normalised: case, spaces, underscores / braces (``2p_{3/2}``) and a spin-orbit suffix are ignored, so all of these match the region
line ``P 2p``. A region label's copy suffix (``C 1s (2)``) is ignored too; a PHI region name with a bare trailing digit (``V 2p3``) is
read as that sub-level (3/2) for matching only.

**Spin-orbit** (p, d, f lines): the main peak of a doublet is the higher-j level (2p3/2, 3d5/2, 4f7/2); its partner is the lower-j one
(2p1/2, 3d3/2, 4f5/2). Per chemical-state name (case-insensitive):

* a main-level entry gives the doublet's main-peak energy (the component's centre);
* an untagged entry (``P 2p``) is taken as the main peak, and the seed note says so;
* a partner-level entry with the same name is that doublet's partner, never a separate component: when the main entry exists too, the
  centre stays on the main one and the implied splitting (partner − main) is shown next to the doublet table's, with an amber warning
  when they differ by more than :data:`SPLITTING_WARN_EV`; a lone partner entry seeds the doublet at its energy minus the table's
  splitting, and says so (without a table splitting it cannot, and is left out with a sentence).

**Energy fallback** (never silent): when no entry matches the line, :func:`energy_candidates` lists the entries of the SAME element whose
energy lies in the region's (calibrated) range; the UI asks before using them. Another element's entries are never used.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from kabal.core.xps.states import StateName

#: implied (library) and table splittings differing by more than this are flagged in amber (eV; user's rule, 2026-11-22)
SPLITTING_WARN_EV = 0.1

_COPY = re.compile(r"\s*\(\d+\)\s*$")
_STRIP = re.compile(r"[\s_{}\[\]]+")
_LINE = re.compile(r"^(?P<el>[a-z]{1,2})(?P<n>\d)(?P<l>[spdfg])(?:(?P<j>\d)(?:/2)?)?$")
_ELEMENT = re.compile(r"^\s*([A-Za-z][a-z]?)(?![a-z])")
#: twice the main-peak j of each orbital (p3/2, d5/2, f7/2, g9/2); an s line has no spin-orbit partner
MAIN_J2 = {"p": 3, "d": 5, "f": 7, "g": 9}


@dataclass(frozen=True)
class LineKey:
    """A parsed line: element (``P``), shell (2), orbital letter (``p``) and twice j (3 for 3/2; ``None`` = untagged)."""

    element: str
    n: int
    orbital: str
    j2: int | None = None

    @property
    def base(self) -> str:
        """The line without its sub-level, as the region labels write it: ``P 2p``."""
        return f"{self.element} {self.n}{self.orbital}"

    @property
    def spin_orbit(self) -> bool:
        return self.orbital in MAIN_J2

    @property
    def main_j2(self) -> int | None:
        return MAIN_J2.get(self.orbital)

    @property
    def level(self) -> str:
        """``main``, ``partner``, ``untagged`` or ``other`` (a sub-level that does not exist for this orbital)."""
        if self.j2 is None or not self.spin_orbit:
            return "untagged" if self.j2 is None else "other"
        if self.j2 == self.main_j2:
            return "main"
        if self.j2 == (self.main_j2 or 0) - 2:
            return "partner"
        return "other"

    def sublevel(self, j2: int) -> str:
        return f"{self.n}{self.orbital}{j2}/2"


def parse_line(text: object) -> LineKey | None:
    """The line of a region label or a library entry, or ``None`` when it is not a line (``Survey``, free text)."""
    s = _COPY.sub("", str(text or "")).casefold()
    s = _STRIP.sub("", s)
    m = _LINE.match(s)
    if not m:
        return None
    el = m.group("el")
    j = m.group("j")
    return LineKey(el[0].upper() + el[1:], int(m.group("n")), m.group("l"), int(j) if j else None)


def line_base(text: object) -> str:
    """The normalised line (``P 2p``) of ``text``, or the text itself cleaned (spaces collapsed, copy suffix removed, case folded)
    when it is not a line; for comparing two line texts."""
    k = parse_line(text)
    if k is not None:
        return k.base
    return " ".join(_COPY.sub("", str(text or "")).split()).casefold()


def same_line(a: object, b: object) -> bool:
    """``a`` and ``b`` name the same line (case, spaces, spin-orbit suffix and copy suffix ignored)."""
    return line_base(a) == line_base(b)


def element_of(text: object) -> str | None:
    """The element symbol a line text starts with (case-insensitive, returned capitalised), or ``None``."""
    k = parse_line(text)
    if k is not None:
        return k.element
    m = _ELEMENT.match(str(text or ""))
    if not m:
        return None
    el = m.group(1)
    return el[0].upper() + el[1:].lower()


@dataclass(frozen=True)
class SeedState:
    """One chemical state to seed: the name (as typed), the main-peak energy (calibrated axis), the source(s), where the energy came
    from (``main`` / ``untagged`` / ``partner`` / ``energy``), the partner entry's energy and the implied splitting when known."""

    name: str
    be_eV: float
    source: str
    origin: str = "main"
    partner_be_eV: float | None = None
    implied_splitting_eV: float | None = None
    library_line: str = ""


@dataclass
class LibraryMatch:
    """What the library gives for one line: the states (one per name), notes (said in the Seed note) and amber warnings."""

    line: str
    states: list[SeedState] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def names(self) -> list[str]:
        return [s.name for s in self.states]

    def chosen(self, names: list[str] | set[str] | None) -> LibraryMatch:
        """Only the states named in ``names`` (case-insensitive); all when ``None``."""
        if names is None:
            return self
        want = {n.casefold() for n in names}
        return LibraryMatch(self.line, [s for s in self.states if s.name.casefold() in want], list(self.notes), list(self.warnings))


def _table_check(name: str, implied: float, splitting: float | None, s_min: float | None, s_max: float | None) -> str | None:
    if splitting is None:
        return None
    if s_min is not None and s_max is not None:
        if s_min - SPLITTING_WARN_EV <= implied <= s_max + SPLITTING_WARN_EV:
            return None
        return (f"{name}: the library's partner entry implies a splitting of {implied:.2f} eV, outside the doublet table's "
                f"{s_min:g}–{s_max:g} eV")  # fmt: skip
    if abs(implied - splitting) <= SPLITTING_WARN_EV + 1e-9:
        return None
    return (f"{name}: the library's partner entry implies a splitting of {implied:.2f} eV; the doublet table has {splitting:g} eV "
            f"(differ by {abs(implied - splitting):.2f} eV > {SPLITTING_WARN_EV:g} eV)")  # fmt: skip


def match_library(
    line: str, rows: list[StateName], splitting_eV: float | None = None, splitting_min: float | None = None,
    splitting_max: float | None = None,
) -> LibraryMatch:  # fmt: skip
    """The chemical states of ``line`` (a region label) in the library ``rows`` (only rows with an energy), one per name, in library
    order; ``splitting_eV`` (and the bounds of a fitted splitting) = the doublet table's, for partner entries. See the module doc."""
    region = parse_line(line)
    base = region.base if region is not None else line_base(line)
    out = LibraryMatch(base)
    groups: dict[str, list[tuple[StateName, LineKey | None]]] = {}
    for r in rows:
        if r.be_eV is None:
            continue
        k = parse_line(r.line)
        if region is not None:
            if k is None or k.base != region.base:
                continue
        elif line_base(r.line) != base:
            continue
        groups.setdefault(r.name.casefold(), []).append((r, k))
    untagged: list[str] = []
    for items in groups.values():
        levels: dict[str, list[StateName]] = {}
        for r, k in items:
            levels.setdefault(k.level if k is not None else "untagged", []).append(r)
        name = items[0][0].name
        mains, plain, partners = levels.get("main", []), levels.get("untagged", []), levels.get("partner", [])
        for r in levels.get("other", []):
            out.notes.append(f"{r.name} ({r.line}): not a sub-level of {base}; left out")
        main = mains[0] if mains else (plain[0] if plain else None)
        extra = (mains[1:] + plain) if mains else plain[1:]
        for r in extra:
            out.notes.append(f"{r.name} ({r.line}, {r.be_eV:g} eV): a second main-peak entry of the same name; "
                             f"{main.line} ({main.be_eV:g} eV) is used")  # type: ignore[union-attr]  # fmt: skip
        partner = partners[0] if partners else None
        for r in partners[1:]:
            out.notes.append(f"{r.name} ({r.line}, {r.be_eV:g} eV): a second partner entry of the same name; ignored")
        if main is not None:
            origin = "main" if mains else "untagged"
            if origin == "untagged" and region is not None and region.spin_orbit:
                untagged.append(main.name)
            implied = None
            if partner is not None:
                implied = float(partner.be_eV) - float(main.be_eV)  # type: ignore[arg-type]
                sub_m = region.sublevel(region.main_j2) if region is not None and region.main_j2 else "main peak"
                sub_p = region.sublevel(region.main_j2 - 2) if region is not None and region.main_j2 else "partner"
                table = f"doublet table {splitting_eV:g} eV" if splitting_eV is not None else "no doublet in the table"
                out.notes.append(f"{name}: centred on its {sub_m} entry ({main.be_eV:g} eV); its {sub_p} entry ({partner.be_eV:g} eV) "
                                 f"is the partner, implied splitting {implied:.2f} eV ({table})")  # fmt: skip
                warn = _table_check(name, implied, splitting_eV, splitting_min, splitting_max)
                if warn:
                    out.warnings.append(warn)
            src = main.source if partner is None or partner.source == main.source else f"{main.source}; {partner.source}"
            out.states.append(SeedState(name, float(main.be_eV), src, origin,  # type: ignore[arg-type]
                                        None if partner is None else float(partner.be_eV), implied, main.line))  # type: ignore[arg-type]  # fmt: skip
        elif partner is not None:
            sub_p = region.sublevel(region.main_j2 - 2) if region is not None and region.main_j2 else "partner"
            sub_m = region.sublevel(region.main_j2) if region is not None and region.main_j2 else "main peak"
            if splitting_eV is None:
                out.notes.append(f"{name}: only a {sub_p} entry ({partner.be_eV:g} eV) and no doublet for {base} in the doublet table; "
                                 "left out")  # fmt: skip
                continue
            be = float(partner.be_eV) - float(splitting_eV)  # type: ignore[arg-type]
            out.notes.append(f"{name}: only a {sub_p} entry ({partner.be_eV:g} eV); the doublet is seeded with its {sub_m} at "
                             f"{partner.be_eV:g} − {splitting_eV:g} = {be:.2f} eV")  # fmt: skip
            out.states.append(SeedState(name, be, partner.source, "partner", float(partner.be_eV), None, partner.line))  # type: ignore[arg-type]
    if untagged:
        sub_m = region.sublevel(region.main_j2) if region is not None and region.main_j2 else "main peak"
        out.notes.insert(0, f"Entries without a sub-level are taken as the main peak ({sub_m}): {', '.join(untagged)}")
    return out


def energy_candidates(line: str, rows: list[StateName], lo_eV: float, hi_eV: float) -> list[StateName]:
    """The library entries of the SAME element as ``line`` (never another element's) that do not match the line by name but whose
    energy lies in ``[lo_eV, hi_eV]`` (the region's calibrated range): what the energy fallback offers."""
    el = element_of(line)
    if el is None:
        return []
    lo, hi = min(lo_eV, hi_eV), max(lo_eV, hi_eV)
    return [
        r for r in rows
        if r.be_eV is not None and element_of(r.line) == el and not same_line(r.line, line) and lo <= float(r.be_eV) <= hi
    ]  # fmt: skip


def match_by_energy(line: str, rows: list[StateName]) -> LibraryMatch:
    """The energy fallback the user accepted: each of ``rows`` (from :func:`energy_candidates`) seeds a state at its own energy,
    one per name (the first row of a name)."""
    out = LibraryMatch(line_base(line))
    seen: set[str] = set()
    for r in rows:
        if r.be_eV is None or r.name.casefold() in seen:
            continue
        seen.add(r.name.casefold())
        out.states.append(SeedState(r.name, float(r.be_eV), r.source, "energy", library_line=r.line))
    if out.states:
        out.notes.append("Matched by energy (you chose it): " + ", ".join(f"{s.name} ({s.library_line}, {s.be_eV:g} eV)"
                                                                          for s in out.states))  # fmt: skip
    return out


def closest_library_lines(line: str, rows: list[StateName], n: int = 3) -> list[str]:
    """The library's line texts closest to ``line`` (as typed, once each), for the "no entry" message."""
    texts: list[str] = []
    for r in rows:
        if r.line and r.line not in texts:
            texts.append(r.line)
    if not texts:
        return []
    want = line_base(line).casefold()
    scored = difflib.get_close_matches(want, [t.casefold() for t in texts], n=n, cutoff=0.0)
    by_fold = {t.casefold(): t for t in texts}
    return [by_fold[s] for s in scored]


def no_match_message(line: str, rows: list[StateName]) -> str:
    """Why nothing was seeded: the line looked for and the closest library lines."""
    base = line_base(line) if parse_line(line) is not None else (line or "this line")
    near = closest_library_lines(line, [r for r in rows if r.be_eV is not None])
    tail = (" Closest library lines: " + ", ".join(f"'{t}'" for t in near) + ".") if near else " The library has no entry with an energy."
    return (f"The chemical-state library has no {base} entry with a binding energy (looked for line '{base}', ignoring case, spaces "
            f"and a spin-orbit suffix such as 3/2 or 1/2).{tail} Add them in Chemical states… (name, line, energy and its source).")  # fmt: skip


__all__ = [
    "MAIN_J2",
    "SPLITTING_WARN_EV",
    "LibraryMatch",
    "LineKey",
    "SeedState",
    "closest_library_lines",
    "element_of",
    "energy_candidates",
    "line_base",
    "match_by_energy",
    "match_library",
    "no_match_message",
    "parse_line",
    "same_line",
]
