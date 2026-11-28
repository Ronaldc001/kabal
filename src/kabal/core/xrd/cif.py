"""Crystal structures read from CIF text (round 1128, part 3), without ``gemmi.make_small_structure_from_block``.

Why not gemmi's small-structure reader: it needs the first block to hold the structure and a space-group symbol it can resolve.
Real files from journals have a publication block first and the structure(s) in later blocks (``data_publication_text``,
``data_100k_20li``), write the symbol as ``P4_2/nmc:1``, and put two atoms (Ge and P) on one site. Here:

- every data block is looked at; the ones with atom sites are the *structures* (:func:`structures_in`), the caller picks one;
- the symmetry operations come from the file (``_symmetry_equiv_pos_as_xyz`` / ``_space_group_symop_operation_xyz``) and only
  when it has none from the Hermann–Mauguin symbol (underscores, spaces and origin-choice suffixes ``:1`` ``:2`` ``:H`` ``:R`` accepted)
  or the International Tables number;
- every atom-site row is its own species and occupancy, so a mixed site (Ge 0.5 / P 0.5 at one position) is two rows; an
  oxidation-state symbol (``Li+``, ``S2-``) is the element's neutral atom (the X-ray form factors used are the neutral ones);
- the structure's temperature (``_diffrn_ambient_temperature``, then ``_cell_measurement_temperature``) is kept for the hover.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

#: a structure measured this far from room temperature (K) gets a soft note in the phase list
ROOM_TEMPERATURE_K = 298.0
FAR_FROM_ROOM_K = 50.0


class CifError(ValueError):
    """A CIF that cannot be turned into a structure; the message names the real cause."""


@dataclass
class CifSite:
    """One ``_atom_site`` row."""

    label: str
    element: str
    frac: tuple[float, float, float]
    occupancy: float = 1.0
    b_iso: float = 0.0  # Å², from U_iso (8π²U) or B_iso; 0 when the file gives none


@dataclass
class CifStructure:
    block: str
    formula: str
    cell: tuple[float, float, float, float, float, float]  # a b c (Å), α β γ (deg)
    sites: list[CifSite]
    operations: list[str] = field(default_factory=list)  # symmetry operations as 'x,y,z' triplets (always at least the identity)
    space_group: str = ""
    temperature_K: float | None = None
    symmetry_source: str = ""  # "operations in the file" | "space group symbol 'P 42/n m c :1'" | "space group number 137"

    @property
    def label(self) -> str:
        """``name · formula`` for a list of structures."""
        return f"{self.block} · {self.formula}" if self.formula else self.block


def temperature_note(temperature_K: float | None) -> str:
    """``"100 K"`` when a structure was measured far from room temperature (|T − 298 K| > 50 K), else an empty text."""
    if temperature_K is None or not math.isfinite(temperature_K) or abs(temperature_K - ROOM_TEMPERATURE_K) <= FAR_FROM_ROOM_K:
        return ""
    return f"{temperature_K:g} K"


# ------------------------------------------------------------------------------------------------------------------ reading


def _gemmi() -> object:
    import gemmi

    return gemmi


def _number(text: str) -> float:
    """``'0.5'``, ``'9.8553(4)'`` (esd dropped), ``'1/3'`` -> float; NaN for ``?`` / ``.`` / nothing."""
    t = (text or "").strip().strip("'\"")
    if not t or t in ("?", "."):
        return math.nan
    m = re.match(r"^([+-]?\d+)\s*/\s*(\d+)$", t)
    if m:
        return int(m.group(1)) / int(m.group(2))
    m = re.match(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)(?:\(\d+\))?$", t)
    return float(m.group(1)) if m else math.nan


def _text(block: object, tag: str) -> str:
    vals = block.find_values(tag)  # type: ignore[attr-defined]
    if not len(vals):
        return ""
    v = str(vals[0]).strip()
    if v[:1] in "'\"" and v[-1:] == v[:1] and len(v) >= 2:
        v = v[1:-1]
    return "" if v in ("?", ".") else v.strip()


def _element(symbol: str, label: str) -> str:
    """The element of a type symbol (``Li+``, ``S2-``, ``O2``) or, without one, of the atom label (``Ge1``)."""
    for text in (symbol, label):
        m = re.match(r"^\s*([A-Za-z]{1,2})", text or "")
        if not m:
            continue
        word = m.group(1)
        for cand in (word.capitalize(), word[:1].upper()):
            if cand in _ELEMENTS or cand == "D":
                return cand
    raise CifError(f"Atom site '{label}' has no element I can read (type symbol '{symbol}').")


@lru_cache(maxsize=1)
def _element_names() -> frozenset[str]:
    gemmi = _gemmi()
    return frozenset(gemmi.Element(z).name for z in range(1, 99))  # type: ignore[attr-defined]


class _Elements:
    def __contains__(self, item: object) -> bool:
        return item in _element_names()


_ELEMENTS = _Elements()

_SG_SUFFIX = re.compile(r"\s*:\s*([12HRhr]|[12]\w?)\s*$")


def space_group_candidates(symbol: str) -> list[str]:
    """Spellings of a Hermann–Mauguin symbol to try: as written, without underscores (``P4_2/nmc`` -> ``P42/nmc``), with the origin /
    setting suffix kept (``:1`` ``:2`` ``:H`` ``:R``) and without it."""
    s = (symbol or "").strip().strip("'\"")
    if not s:
        return []
    plain = s.replace("_", "")
    base = _SG_SUFFIX.sub("", plain)
    out = [s, plain, base]
    return list(dict.fromkeys(c for c in out if c))


def _operations_from_group(symbol: str, number: int | None) -> tuple[list[str], str]:
    gemmi = _gemmi()
    for cand in space_group_candidates(symbol):
        sg = _find_group(gemmi, cand)
        if sg is None:
            continue
        note = ""
        if not _SG_SUFFIX.search(cand) and sg.ext == "1" and _find_group(gemmi, f"{cand}:2") is not None:
            # two origin choices and the symbol names none: choice 2 (origin at the centre of symmetry) is what CIFs without a
            # suffix mean (silicon 'F d -3 m' with Si at 1/8, 1/8, 1/8); a file that means choice 1 writes ':1'
            sg, note = _find_group(gemmi, f"{cand}:2"), "; origin choice 2 assumed, the symbol has no suffix"
        return [op.triplet() for op in sg.operations()], f"space group symbol '{symbol}' ({sg.xhm()}{note})"
    if number:
        sg = gemmi.find_spacegroup_by_number(int(number))  # type: ignore[attr-defined]
        if sg is not None:
            return [op.triplet() for op in sg.operations()], f"space group number {number} ({sg.xhm()})"
    return [], ""


def _find_group(gemmi: object, name: str) -> object | None:
    try:
        return gemmi.find_spacegroup_by_name(name)  # type: ignore[attr-defined]
    except (ValueError, RuntimeError):  # the name table raising on an odd string is not an error of the file
        return None


def _read_block(block: object) -> CifStructure | None:
    """The structure of one data block, or ``None`` when the block has no atom sites. Raises :class:`CifError` for a block that has
    atom sites but cannot be used."""
    name = str(block.name)  # type: ignore[attr-defined]
    table = block.find("_atom_site_", ["label", "?type_symbol", "fract_x", "fract_y", "fract_z", "?occupancy", "?U_iso_or_equiv", "?B_iso_or_equiv"])  # type: ignore[attr-defined]
    if not len(table):
        return None
    cell = tuple(_number(_text(block, f"_cell_{t}")) for t in ("length_a", "length_b", "length_c", "angle_alpha", "angle_beta", "angle_gamma"))
    if any(not math.isfinite(v) for v in cell[:3]) or not all(v > 0 for v in cell[:3]):
        raise CifError(f"Block '{name}' has atom sites but no valid unit cell (_cell_length_a/b/c).")
    angles = tuple(v if math.isfinite(v) and v > 0 else 90.0 for v in cell[3:])
    cell = (*cell[:3], *angles)

    sites: list[CifSite] = []
    for row in table:
        label = row[0]
        xyz = [_number(row[i]) for i in (2, 3, 4)]
        if any(not math.isfinite(v) for v in xyz):
            raise CifError(f"Atom site '{label}' in block '{name}' has no fractional coordinates (_atom_site_fract_x/y/z).")
        occ = _number(row[5]) if row.has(5) else math.nan
        u = _number(row[6]) if row.has(6) else math.nan
        b = _number(row[7]) if row.has(7) else math.nan
        b_iso = b if math.isfinite(b) else (8.0 * math.pi**2 * u if math.isfinite(u) else 0.0)
        sites.append(CifSite(label, _element(row[1] if row.has(1) else "", label), (xyz[0], xyz[1], xyz[2]), occ if math.isfinite(occ) else 1.0, b_iso))

    ops: list[str] = []
    for tag in ("_space_group_symop_operation_xyz", "_symmetry_equiv_pos_as_xyz"):
        vals = block.find_values(tag)  # type: ignore[attr-defined]
        if len(vals):
            ops = [str(v).strip().strip("'\"") for v in vals]
            break
    sg_name = ""
    for tag in ("_space_group_name_H-M_alt", "_symmetry_space_group_name_H-M", "_space_group_name_Hall"):
        sg_name = _text(block, tag)
        if sg_name:
            break
    source = "operations in the file"
    if not ops:
        number = _number(_text(block, "_space_group_IT_number") or _text(block, "_symmetry_Int_Tables_number"))
        ops, source = _operations_from_group(sg_name, int(number) if math.isfinite(number) else None)
        if not ops:
            what = f"the space group symbol '{sg_name}'" if sg_name else "any space group"
            raise CifError(
                f"Block '{name}' has atom sites but no symmetry operations I can use: the file lists none and I could not resolve {what}."
            )
    temp = math.nan
    for tag in ("_diffrn_ambient_temperature", "_cell_measurement_temperature"):
        temp = _number(_text(block, tag))
        if math.isfinite(temp):
            break
    return CifStructure(
        name, _text(block, "_chemical_formula_sum"), cell, sites, ops, sg_name, temp if math.isfinite(temp) else None, source  # type: ignore[arg-type]
    )


def structures_in(cif_text: str) -> list[CifStructure]:
    """Every data block of the file that holds a structure (atom sites), in file order.

    Raises :class:`CifError` when the text is not a CIF, has no data block, or no block has atom sites (the message lists the blocks)."""
    gemmi = _gemmi()
    try:
        doc = gemmi.cif.read_string(cif_text)  # type: ignore[attr-defined]
    except Exception as exc:
        raise CifError(f"The text is not a readable CIF: {exc}") from exc
    if not len(doc):
        raise CifError("The CIF has no data block (no line starting with 'data_').")
    out: list[CifStructure] = []
    errors: list[str] = []
    for block in doc:
        try:
            st = _read_block(block)
        except CifError as exc:
            errors.append(str(exc))
            continue
        if st is not None:
            out.append(st)
    if out:
        return out
    if errors:
        raise CifError(errors[0])
    names = ", ".join(f"'{b.name}'" for b in doc)
    raise CifError(f"The CIF has no atom sites (no _atom_site_fract_x/y/z loop) in any of its {len(doc)} data block(s): {names}.")


def choose_structure(structures: list[CifStructure], block: str | None = None) -> CifStructure:
    """The structure called ``block``, or the only / first one when none is named."""
    if block:
        for st in structures:
            if st.block == block:
                return st
        raise CifError(f"The CIF has no structure in a block called '{block}'.")
    return structures[0]


def single_block_text(cif_text: str, block: str) -> str:
    """The CIF text of one data block alone (what a library entry stores once the user picked one of several structures)."""
    gemmi = _gemmi()
    doc = gemmi.cif.read_string(cif_text)  # type: ignore[attr-defined]
    out = gemmi.cif.Document()  # type: ignore[attr-defined]
    for b in doc:
        if b.name == block:
            out.add_copied_block(b)
            return out.as_string()
    raise CifError(f"The CIF has no data block called '{block}'.")


# ------------------------------------------------------------------------------------------------------------------ expansion


def _op_matrix(triplet: str) -> tuple[np.ndarray, np.ndarray]:
    gemmi = _gemmi()
    try:
        op = gemmi.Op(triplet)  # type: ignore[attr-defined]
    except Exception as exc:
        raise CifError(f"The symmetry operation '{triplet}' cannot be read.") from exc
    return np.array(op.rot, dtype=float) / gemmi.Op.DEN, np.array(op.tran, dtype=float) / gemmi.Op.DEN  # type: ignore[attr-defined]


def expand_sites(st: CifStructure, tol: float = 1e-3) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """``(fractional coordinates, occupancies, B_iso, elements)`` of every atom in the unit cell: each atom-site row is carried
    through all symmetry operations and the copies that fall on the same position (within ``tol``) are kept once. Rows are never
    merged with each other, so two species on one site stay two atoms, each with its own occupancy."""
    mats = [_op_matrix(t) for t in dict.fromkeys(st.operations or ["x,y,z"])]
    frac: list[np.ndarray] = []
    occ: list[float] = []
    biso: list[float] = []
    elems: list[str] = []
    for s in st.sites:
        p0 = np.array(s.frac, dtype=float)
        seen: list[np.ndarray] = []
        for rot, tran in mats:
            p = (rot @ p0 + tran) % 1.0
            if any(np.all(np.abs(((p - q) + 0.5) % 1.0 - 0.5) < tol) for q in seen):
                continue
            seen.append(p)
        for p in seen:
            frac.append(p)
            occ.append(s.occupancy)
            biso.append(s.b_iso)
            elems.append(s.element)
    return np.array(frac), np.array(occ, dtype=float), np.array(biso, dtype=float), elems


__all__ = [
    "CifError", "CifSite", "CifStructure", "choose_structure", "expand_sites", "single_block_text", "space_group_candidates",
    "structures_in", "temperature_note",
]  # fmt: skip
