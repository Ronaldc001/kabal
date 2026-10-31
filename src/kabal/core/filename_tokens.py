"""Tokens read from a file name that are shared by XRD and electrochemistry files: composition, C-rate, state and cycle.

GEMINI.md rule 18 used to forbid interpreting the varying part of a file name. The user's file naming (Phase 11g) is now a convention
that Kabal reads, with these safeguards: every value is only a *suggestion*, shown amber until the user confirms it, and nothing here
touches ``core`` calculations.

* composition (generic, Phase 11g.5): chemical formulas built from element symbols (with a digit), abbreviations from the project
  dictionary (``LFP``, ``NMC``, ``LPSCl`` ... plus what the user taught it), joined by ``-`` into a composite, with an optional ratio
  (``1-1M``) or ``only``. Free words in front of it are the description. See :func:`parse_material`.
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
_POTENTIAL_TOKEN = re.compile(r"^[-+m]?\d+(?:[p.]\d+)?V$")
_C_RATE = re.compile(r"^(?P<whole>\d+)(?:[p.](?P<frac>\d+))?C$")
_CYCLE = re.compile(r"^(?:C|cycle|Cycle|CYCLE)(?P<n>\d{1,3})$")
_EXTENSION = re.compile(r"\.(?:raw|xy|xye|dat|txt|csv|mpr|mpt|xrdml|xlsx?|asc|ras|brml|dta)$", re.IGNORECASE)
_EC_LAB_SUFFIX = re.compile(r"_{1,2}\d+_[A-Za-z0-9]+_C\d+$")

#: Words that are never composition nor description (the operator's initials, "mixture", "reagent", the cycling label).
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


# ------------------------------------------------------------------------------------------------ composition (generic)

#: Element symbols of the periodic table (1-118). A chemical formula is built only from these.
ELEMENTS = frozenset(
    ["H", "He", "Li", "Be", "B", "C", "N", "O", "F", "Ne", "Na", "Mg", "Al", "Si", "P", "S", "Cl", "Ar", "K", "Ca", "Sc", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu", "Zn", "Ga", "Ge", "As", "Se", "Br", "Kr", "Rb", "Sr", "Y", "Zr", "Nb", "Mo", "Tc", "Ru", "Rh", "Pd", "Ag", "Cd", "In", "Sn", "Sb", "Te", "I", "Xe", "Cs", "Ba", "La", "Ce", "Pr", "Nd", "Pm", "Sm", "Eu", "Gd", "Tb", "Dy", "Ho", "Er", "Tm", "Yb", "Lu", "Hf", "Ta", "W", "Re", "Os", "Ir", "Pt", "Au", "Hg", "Tl", "Pb", "Bi", "Po", "At", "Rn", "Fr", "Ra", "Ac", "Th", "Pa", "U", "Np", "Pu", "Am", "Cm", "Bk", "Cf", "Es", "Fm", "Md", "No", "Lr", "Rf", "Db", "Sg", "Bh", "Hs", "Mt", "Ds", "Rg", "Cn", "Nh", "Fl", "Mc", "Lv", "Ts", "Og"]
)
_ELEMENTS_CI = {e.casefold(): e for e in ELEMENTS}
#: Abbreviations every new project starts with; each project keeps its own, user-editable copy (``set_known_terms``) and learns new ones.
DEFAULT_TERMS = ("LFP", "NMC", "NCM", "LCO", "LTO", "LPSCl", "LGPS", "LPS")
_known: dict[str, str] = {t.casefold(): t for t in DEFAULT_TERMS}
_RATIO = re.compile(r"\d+(?:-\d+)+M?", re.IGNORECASE)
_ONLY = "only"
#: Elements that usually start the second compound of a composite written without a dash (``V2S3Li2S`` = ``V2S3`` + ``Li2S``).
_SPLIT_BEFORE = ("Li", "Na", "K", "Mg")


def set_known_terms(terms: Iterable[str]) -> None:
    """The project's abbreviations and learned terms: recognised as composition parts and written in this spelling."""
    global _known
    _known = {t.strip().casefold(): t.strip() for t in terms if t and t.strip()}


def known_terms() -> list[str]:
    return sorted(_known.values(), key=str.casefold)


def _units(token: str, case_insensitive: bool) -> list[tuple[str, str]] | None:
    """``[(element, count), ...]`` covering the whole token, or ``None``. A count never starts with 0."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(token)
    while i < n:
        sym = None
        for size in (2, 1):  # a two-letter symbol first (Li before L)
            cand = token[i : i + size]
            if len(cand) != size:
                continue
            hit = _ELEMENTS_CI.get(cand.casefold()) if case_insensitive else (cand if cand in ELEMENTS else None)
            if hit is not None:
                sym = hit
                i += size
                break
        if sym is None:
            return None
        j = i
        while j < n and token[j].isdigit():
            j += 1
        count = token[i:j]
        if count.startswith("0"):
            return None
        out.append((sym, count))
        i = j
    return out


def parse_formula(token: str) -> str | None:
    """``token`` as a chemical formula in its proper case (``LI2S`` -> ``Li2S``), or ``None``.

    A formula uses only element symbols and contains at least one digit (``V2S3``, ``TiS2``, ``Li6PS5Cl``, ``LiFePO4``); ``RC``, ``Cyc`` and ``CNF``
    are not formulas. An all-capital token shaped like a cell id (``XCL08``, ``ZQ6``) is not read case-insensitively."""
    if not token or not token[0].isalpha() or not any(c.isdigit() for c in token):
        return None
    units = _units(token, False)
    if units is None and not _CELL.match(token):
        units = _units(token, True)
    if not units:
        return None
    return "".join(e + c for e, c in units)


def _split_concatenated(formula: str) -> list[str]:
    """``V2S3Li2S`` -> ``[V2S3, Li2S]``: adjacent formulas written without a dash are separated where a known term ends, or before an alkali /
    Mg symbol that follows a counted element (both parts must be formulas with a digit). ``Li6PS5Cl`` and ``LiFePO4`` stay whole."""
    for k in range(1, len(formula)):
        left, right = formula[:k], formula[k:]
        if left.casefold() in _known and parse_formula(right):
            return [_known[left.casefold()], *_split_concatenated(right)]
    for sym in _SPLIT_BEFORE:
        k = formula.find(sym, 1)
        while k > 0:
            left, right = formula[:k], formula[k:]
            end = k + len(sym)
            next_is_lower = end < len(formula) and formula[end].islower()
            if left[-1].isdigit() and not next_is_lower and parse_formula(left) and parse_formula(right):
                return [left, *_split_concatenated(right)]
            k = formula.find(sym, k + 1)
    return [formula]


@dataclass(frozen=True)
class Material:
    """What a file name says about the sample: ``composition`` (``1-1M V2S3-Li2S``; empty when nothing was detected) and ``description``, the free
    words in front of it (``CTRL for``)."""

    composition: str = ""
    description: str = ""

    @property
    def detected(self) -> bool:
        return bool(self.composition)


def _component(part: str) -> tuple[str, str] | None:
    """``("material", text)`` for a formula or a known term, ``("material+only", text)`` for ``TiS2only``, ``("only", "only")``, else ``None``."""
    if part.casefold() == _ONLY:
        return "only", _ONLY
    if part.casefold() in _known:
        return "material", _known[part.casefold()]
    f = parse_formula(part)
    if f:
        return "material", f
    if part.casefold().endswith(_ONLY) and len(part) > len(_ONLY):
        head = _component(part[: -len(_ONLY)])
        if head and head[0] == "material":
            return "material+only", head[1]
    return None


def _word_parts(word: str) -> list[tuple[str, str] | None]:
    """The parts of one ``_``-separated word, left to right: a ratio (``1-1M``) is one part; anything else is split on ``-``."""
    out: list[tuple[str, str] | None] = []
    i = 0
    while i < len(word):
        m = _RATIO.match(word, i)
        if m and (m.end() == len(word) or word[m.end()] == "-"):
            text = m.group()
            out.append(("ratio", text[:-1] + "M" if text[-1] in "mM" else text))
            i = m.end() + 1
            continue
        j = word.find("-", i)
        j = len(word) if j < 0 else j
        part = word[i:j]
        if part:
            out.append(_component(part))
        i = j + 1
    return out


def _describe(words: list[str]) -> str:
    """Free words as plain text: an all-capital word with a vowel becomes lower case (CONTROL -> control), an acronym without one stays (CNF)."""
    return " ".join(w.lower() if w.isupper() and len(w) > 1 and any(v in w for v in "AEIOU") else w for w in words)


def parse_material(name: str) -> Material:
    """Composition and description of a file name, generic (not tied to one material).

    * a **formula** is built only from element symbols and contains a digit (``V2S3``, ``TiS2``, ``Li6PS5Cl``); a **known term** comes from the
      project dictionary (``LFP``, ``NMC``, ``LPSCl`` ... and what the user taught it);
    * a **composite** joins them with ``-`` (``V2S3-Li2S``); adjacent formulas written without a dash are split (``V2S3Li2S`` -> ``V2S3-Li2S``);
    * an optional **modifier**: a ratio ``1-1M`` / ``1-3M`` or the word ``only``;
    * the search starts after the batch token (else after the date); free words in front of the composition (``CTRL_FOR``) are the
      description; the composition ends at the first word that is not part of it.

    Written ``<ratio> <composite> [only]``: ``1-1M V2S3-Li2S``, ``TiS2 only``. Nothing found: an empty composition."""
    stem = _stem(name)
    m = _DATE.search(stem)
    words = [w for w in re.split(r"[_\s]+", stem[m.end() :] if m else stem) if w]
    start = next((k + 1 for k, w in enumerate(words) if _BATCH.match(w)), 0)
    ratios: list[str] = []
    materials: list[str] = []
    only = False
    free: list[str] = []
    started = False
    for w in words[start:]:
        if started and _is_stop(w):
            break  # a state word, potential, C-rate or cycle token (C2 is a cycle here, not carbon) ends the composition
        if not started and (_is_stop(w) or _CELL.match(w) or _BATCH.match(w) or w.isdigit()):
            continue  # initials-like stop words (RC, Cyc), cell ids and date leftovers are neither composition nor description
        parts = _word_parts(w)
        taken = 0
        for part in parts:
            if part is None:
                break
            kind, text = part
            if kind == "ratio":
                ratios.append(text)
            elif kind == "only":
                if not materials:
                    break
                only = True
            else:
                materials.extend(_split_concatenated(text))
                only = only or kind == "material+only"
            taken += 1
        if taken:
            started = True
            if taken < len(parts):
                break  # V2S3-Mix: the composition ends inside this word
            continue
        if started:
            break
        free.append(w)
    if not materials:
        return Material("", "")
    composition = " ".join(x for x in (" ".join(ratios), "-".join(materials), _ONLY if only else "") if x)
    return Material(composition, _describe(free))


def parse_composition(name: str) -> str | None:
    """The composition of a file name (see :func:`parse_material`), or ``None`` when none is detected."""
    return parse_material(name).composition or None


def normalise_composition(text: str | None) -> str:
    """A composition typed or stored in any spelling, written the canonical way (``V2S3Li2S_1-1M`` -> ``1-1M V2S3-Li2S``); text the parser does not
    fully understand is returned trimmed, as typed."""
    raw = " ".join((text or "").split())
    if not raw:
        return ""
    mat = parse_material("B0_" + re.sub(r"\s+", "_", raw))  # a stand-in batch token: the whole text is searched
    if not mat.composition or mat.description:
        return raw
    return mat.composition if _covers(raw, mat.composition) else raw


def _covers(raw: str, canonical: str) -> bool:
    """Every letter-or-digit character of ``raw`` is accounted for by ``canonical`` (nothing of the typed text was dropped)."""

    def chars(t: str) -> str:
        return "".join(sorted(c for c in t.casefold() if c.isalnum()))

    return chars(raw) == chars(canonical)


def composition_key(text: str | None) -> str:
    """The key two spellings of one composition share: the canonical form, case-insensitive, ``-`` / ``_`` / spaces ignored (``V2S3Li2S_1-1M``,
    ``V2S3-LI2S_1-1M`` and ``1-1M V2S3-Li2S`` give one key)."""
    return _SEPARATORS.sub("", normalise_composition(text).casefold())


def match_composition(text: str, existing: Iterable[str]) -> str | None:
    """The existing composition that equals ``text`` after normalisation (the first in the given order), else ``None``."""
    key = composition_key(text)
    if not key:
        return None
    return next((c for c in existing if composition_key(c) == key), None)


def learn_terms(composition: str | None) -> list[str]:
    """The parts of a composition the user confirmed or typed that the parser does not know yet (not a ratio, ``only``, a formula or a known
    term). Adding them to the project dictionary makes them recognised next time."""
    out: list[str] = []
    for part in re.split(r"[\s_]+|-(?![0-9])", composition or ""):
        part = part.strip("-")
        if not part or _RATIO.fullmatch(part) or part.isdigit() or part.casefold() == _ONLY:
            continue
        if part.casefold() in _known or parse_formula(part):
            continue
        if any(c.isalpha() for c in part) and part not in out:
            out.append(part)
    return out


@dataclass(frozen=True)
class NameTokens:
    """Everything the shared parser reads from one file name (``None`` = not found)."""

    composition: str | None = None
    c_rate: float | None = None
    state: str | None = None
    cycle: int | None = None
    description: str = ""


def parse_name_tokens(name: str) -> NameTokens:
    rate = parse_c_rate(name)
    mat = parse_material(name)
    return NameTokens(mat.composition or None, rate[0] if rate else None, parse_state(name), parse_cycle(name), mat.description)


__all__ = [
    "DEFAULT_TERMS",
    "ELEMENTS",
    "STATES",
    "Material",
    "NameTokens",
    "composition_key",
    "is_c_rate_token",
    "is_cycle_token",
    "known_terms",
    "learn_terms",
    "match_composition",
    "normalise_composition",
    "parse_c_rate",
    "parse_composition",
    "parse_cycle",
    "parse_formula",
    "parse_material",
    "parse_name_tokens",
    "parse_state",
    "set_known_terms",
    "state_word",
]
