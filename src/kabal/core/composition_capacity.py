"""Molar-ratio helper (Phase 12d): reference theoretical capacities from formulas, ``q = n·F / (3.6·M)`` in mAh/g.

REFERENCE ONLY. The helper never writes a value: the composition dictionary holds what the user typed (e.g. the group spreadsheet's
750.63 mAh/g per gram of CAM for every V2S3-based composition), and the helper only shows numbers to compare with it.

A molar ratio (``1-1M V2S3-Li2S`` = 1 : 1 molar) is turned into mass fractions with the molar masses; the mixture capacity per gram of
CAM is the mass-weighted sum of the components' capacities, each with its own number of electrons ``n`` (entered by the user).

Pure module: no Panel, no DuckDB.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

FARADAY_C_MOL = 96485.33212

#: standard atomic weights (g/mol, IUPAC conventional / abridged values)
ATOMIC_WEIGHTS: dict[str, float] = {
    "H": 1.008, "Li": 6.94, "B": 10.81, "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "Na": 22.990, "Mg": 24.305,
    "Al": 26.982, "Si": 28.085, "P": 30.974, "S": 32.06, "Cl": 35.45, "K": 39.098, "Ca": 40.078, "Ti": 47.867, "V": 50.9415,
    "Cr": 51.996, "Mn": 54.938, "Fe": 55.845, "Co": 58.933, "Ni": 58.693, "Cu": 63.546, "Zn": 65.38, "Ga": 69.723, "Ge": 72.630,
    "Se": 78.971, "Br": 79.904, "Y": 88.906, "Zr": 91.224, "Nb": 92.906, "Mo": 95.95, "Ag": 107.868, "In": 114.818, "Sn": 118.710,
    "Sb": 121.760, "Te": 127.60, "I": 126.904, "La": 138.905, "W": 183.84, "Bi": 208.980,
}  # fmt: skip

_TOKEN = re.compile(r"([A-Z][a-z]?)(\d*\.?\d*)|(\()|(\))(\d*\.?\d*)")


def molar_mass(formula: str) -> float:
    """Molar mass (g/mol) of a formula such as ``V2S3``, ``Li2S``, ``LiFePO4``, ``Li6PS5Cl`` or ``Ca(OH)2``.

    Raises ``ValueError`` for an unknown element or a malformed formula."""
    text = (formula or "").replace(" ", "")
    if not text:
        raise ValueError("Empty formula")
    stack: list[float] = [0.0]
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise ValueError(f"Cannot read the formula {formula!r} at {text[pos:]!r}")
        el, count, opening, _closing, group_count = m.groups()
        if el:
            if el not in ATOMIC_WEIGHTS:
                raise ValueError(f"Unknown element {el!r} in {formula!r}")
            stack[-1] += ATOMIC_WEIGHTS[el] * (float(count) if count else 1.0)
        elif opening:
            stack.append(0.0)
        else:
            if len(stack) < 2:
                raise ValueError(f"Unbalanced parentheses in {formula!r}")
            inner = stack.pop()
            stack[-1] += inner * (float(group_count) if group_count else 1.0)
        pos = m.end()
    if len(stack) != 1:
        raise ValueError(f"Unbalanced parentheses in {formula!r}")
    return stack[0]


def specific_capacity_mAh_g(n_electrons: float, molar_mass_g_mol: float) -> float:
    """``q = n·F / (3.6·M)`` in mAh/g."""
    if molar_mass_g_mol <= 0:
        raise ValueError("The molar mass must be positive")
    return n_electrons * FARADAY_C_MOL / (3.6 * molar_mass_g_mol)


@dataclass(frozen=True)
class Component:
    formula: str
    moles: float  # molar ratio part (1-1M → 1 and 1)
    n_electrons: float


@dataclass(frozen=True)
class ComponentResult:
    formula: str
    molar_mass: float
    mass_fraction: float
    n_electrons: float
    capacity_mAh_g: float  # of the pure component


@dataclass(frozen=True)
class MixResult:
    components: list[ComponentResult]
    capacity_mAh_g: float  # per gram of the whole mixture (CAM)

    def text(self) -> str:
        """One line per component plus the mixture, for the reference panel."""
        lines = [
            f"{c.formula}: M = {c.molar_mass:.2f} g/mol, {c.mass_fraction * 100:.1f} wt%, n = {c.n_electrons:g} → {c.capacity_mAh_g:.1f} mAh/g"
            for c in self.components
        ]
        lines.append(
            f"Mixture: {self.capacity_mAh_g:.1f} mAh/g per g of CAM (reference only, never written to the dictionary)"
        )
        return "\n".join(lines)


def mixture_capacity(components: list[Component]) -> MixResult:
    """Mass fractions from the molar ratio and the mass-weighted capacity per gram of the mixture."""
    if not components:
        raise ValueError("No components")
    masses = [molar_mass(c.formula) for c in components]
    weights = [c.moles * m for c, m in zip(components, masses, strict=True)]
    total = sum(weights)
    if total <= 0:
        raise ValueError("The molar ratio must have a positive part")
    results = [
        ComponentResult(c.formula, m, w / total, c.n_electrons, specific_capacity_mAh_g(c.n_electrons, m))
        for c, m, w in zip(components, masses, weights, strict=True)
    ]
    return MixResult(results, sum(r.mass_fraction * r.capacity_mAh_g for r in results))


def companion_mass(
    main_mass_g: float, main_formula: str, other_formula: str, moles_main: float = 1.0, moles_other: float = 1.0
) -> float:
    """Mass of the second component for a molar ratio (2 mg V2S3 at 1 : 1 molar → 0.464 mg Li2S)."""
    return main_mass_g * (moles_other * molar_mass(other_formula)) / (moles_main * molar_mass(main_formula))


_RATIO = re.compile(r"^(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)M$", re.IGNORECASE)


def ratio_from_composition(composition: str) -> tuple[list[str], list[float]] | None:
    """``1-3M V2S3-Li2S`` / ``V2S3-LI2S-1-3M`` → (``["V2S3", "Li2S"]``, ``[1, 3]``); ``V2S3 only`` → (``["V2S3"]``, ``[1]``).

    ``None`` when the composition does not look like formulas with a molar ratio (the helper then asks for the components)."""
    words = re.split(r"[\s_]+", (composition or "").strip())
    words = [w for w in words if w]
    if not words:
        return None
    ratio = None
    rest: list[str] = []
    for w in words:
        m = _RATIO.match(w)
        if m:
            ratio = [float(m.group(1)), float(m.group(2))]
        elif w.lower() == "only":
            continue
        else:
            rest.append(w)
    joined = "-".join(rest)
    m = re.match(r"^(.*?)-(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)M$", joined, re.IGNORECASE)
    if m and ratio is None:
        joined, ratio = m.group(1), [float(m.group(2)), float(m.group(3))]
    formulas = [_normalise_formula(f) for f in joined.split("-") if f]
    if not formulas:
        return None
    for f in formulas:
        try:
            molar_mass(f)
        except ValueError:
            return None
    if ratio is None:
        return (formulas, [1.0] * len(formulas)) if len(formulas) == 1 else None
    if len(formulas) != len(ratio):
        return None
    return formulas, ratio


def _normalise_formula(text: str) -> str:
    """``LI2S`` → ``Li2S`` (an upper-case spelling from a file name), keeping valid two-letter symbols."""
    if not text.isupper():
        try:
            molar_mass(text)
            return text
        except ValueError:
            pass
    out = ""
    i = 0
    up = text.upper()
    while i < len(up):
        ch = up[i]
        if ch.isalpha():
            two = ch + up[i + 1].lower() if i + 1 < len(up) and up[i + 1].isalpha() else ""
            if two and two in ATOMIC_WEIGHTS and ch not in ATOMIC_WEIGHTS:
                out += two
                i += 2
                continue
            if two and two in ATOMIC_WEIGHTS and ch in ATOMIC_WEIGHTS:
                # ambiguous (e.g. "LI" → Li, "SI" → Si vs S + I): prefer the two-letter element when the next char is not a valid start
                nxt = up[i + 2] if i + 2 < len(up) else ""
                if (
                    not nxt.isalpha()
                    or nxt in ATOMIC_WEIGHTS
                    or (nxt + (up[i + 3].lower() if i + 3 < len(up) else "")) in ATOMIC_WEIGHTS
                ):
                    out += two
                    i += 2
                    continue
            out += ch
            i += 1
        else:
            out += ch
            i += 1
    return out
