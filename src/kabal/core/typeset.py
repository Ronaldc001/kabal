"""Sub- and superscripts in plot text (Phase 8d, design section 6): ``Li2S`` -> Li₂S, ``mAh g-1`` -> mAh g⁻¹, ``Li+`` -> Li⁺.

Pure logic (no Plotly, Panel or DuckDB). :func:`typeset` turns plain text typed by a user or written by a builder into the HTML-like
tags Plotly renders natively (``<sub>`` / ``<sup>``). They stay SVG ``<text>`` / ``<tspan>`` in an export (editable in PowerPoint),
unlike MathJax, and do not depend on a font having the Unicode sub/superscript glyphs. A minus in an exponent is the real U+2212.

The rules are conservative, so that a cell name is never mangled:

* **Chemical formulas**: a token made only of element symbols with counts, with **at least two elements** and no count starting
  with 0, e.g. ``Li2S``, ``V2S3``, ``TiS2``, ``LiPF6``, ``H2O``. ``ZQ6``, ``XCL08``, ``B21``, ``C04``, ``T01`` are left alone (not two
  elements, or a leading zero). A token written between backquotes (```Li2S```) is kept as typed (shown without the backquotes).
* **Unit exponents**: ``g-1``, ``cm-2``, ``s-1`` (``g kg mg cm m mm µm nm L mL s h min mol``) and ``g^-1``, ``cm^2``, ``V^-1``, ``Ω^2``.
* **Ion charges**: ``Li+``, ``Na+``, ``K+``, ``Mg2+``, ``Zn2+``, ``Ca2+``, ``Al3+`` (before ``/``, a space, ``)``, ``,`` or the end).

Text that already holds ``<sub>`` / ``<sup>`` (a builder's own typesetting) is changed only outside the tags, and :func:`typeset` is
idempotent: typesetting its own output changes nothing.
"""

from __future__ import annotations

import re
from functools import lru_cache

MINUS = "−"

#: the element symbols (IUPAC)
ELEMENTS = frozenset(
    ["H", "He", "Li", "Be", "B", "C", "N", "O", "F", "Ne", "Na", "Mg", "Al", "Si", "P", "S", "Cl", "Ar", "K", "Ca", "Sc", "Ti", "V", "Cr", "Mn", "Fe", "Co", "Ni", "Cu", "Zn", "Ga", "Ge", "As", "Se", "Br", "Kr", "Rb", "Sr", "Y", "Zr", "Nb", "Mo", "Tc", "Ru", "Rh", "Pd", "Ag", "Cd", "In", "Sn", "Sb", "Te", "I", "Xe", "Cs", "Ba", "La", "Ce", "Pr", "Nd", "Pm", "Sm", "Eu", "Gd", "Tb", "Dy", "Ho", "Er", "Tm", "Yb", "Lu", "Hf", "Ta", "W", "Re", "Os", "Ir", "Pt", "Au", "Hg", "Tl", "Pb", "Bi", "Po", "At", "Rn", "Fr", "Ra", "Ac", "Th", "Pa", "U", "Np", "Pu", "Am", "Cm", "Bk", "Cf", "Es", "Fm", "Md", "No", "Lr"]
)
_ELEMENT_RE = re.compile(r"([A-Z][a-z]?)(\d*)")
#: a formula-like token: letters and digits only, starting with a capital, holding a digit, delimited by non-word characters
_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Za-z0-9]*\d[A-Za-z0-9]*)(?![A-Za-z0-9_])")
#: units whose negative exponent may be written ``g-1``; V, A, W (also cell names such as ``A-1``) take only ``V^-1``
_UNITS = "(?:kg|mg|g|cm|mm|µm|μm|nm|mL|m|L|s|h|min|mol)"
_UNITS_CARET = "(?:kg|mg|g|cm|mm|µm|μm|nm|mL|m|L|s|h|min|mol|V|A|W|Ω)"
_BEFORE = r"(?<![A-Za-z0-9\-])"
_EXPONENT_RE = re.compile(_BEFORE + "(" + _UNITS + r")-(\d{1,2})(?![\w.])")
_EXPONENT_CARET_RE = re.compile(_BEFORE + "(" + _UNITS_CARET + r")\^(-?)(\d{1,2})(?![\w.])")
_ION_RE = re.compile(r"(?<![A-Za-z])(Li|Na|K|Mg|Ca|Zn|Al)(\d?)\+(?=$|[\s/),;:])")
#: stretches never typeset: existing sub/superscripts, a kept-as-typed ``<span>`` and any other tag
_TAG_RE = re.compile(r"(<sub>.*?</sub>|<sup>.*?</sup>|<span[^>]*>.*?</span>|<[^>]+>)", re.DOTALL)
_LITERAL_RE = re.compile(r"`([^`]*)`")
_SLOT_RE = re.compile("\x00" + r"(\d+)" + "\x00")


def _formula(token: str) -> str | None:
    """``token`` with its counts as subscripts when it is a chemical formula (see the module docstring), else None."""
    parts = _ELEMENT_RE.findall(token)
    if "".join(sym + count for sym, count in parts) != token:
        return None
    if len(parts) < 2 or any(sym not in ELEMENTS for sym, _c in parts):
        return None
    if not any(count for _s, count in parts) or any(count.startswith("0") for _s, count in parts):
        return None
    return "".join(sym + (f"<sub>{count}</sub>" if count and count != "1" else count) for sym, count in parts)


def _plain(text: str) -> str:
    """Typeset a stretch of text that holds no tags."""
    text = _ION_RE.sub(lambda m: f"{m.group(1)}<sup>{m.group(2)}+</sup>", text)
    text = _EXPONENT_RE.sub(lambda m: f"{m.group(1)}<sup>{MINUS}{m.group(2)}</sup>", text)
    text = _EXPONENT_CARET_RE.sub(lambda m: f"{m.group(1)}<sup>{MINUS if m.group(2) else ''}{m.group(3)}</sup>", text)
    # formulas last, and only in the stretches between the tags just written
    pieces = _TAG_RE.split(text)
    return "".join(p if _TAG_RE.fullmatch(p) else _TOKEN_RE.sub(lambda m: _formula(m.group(1)) or m.group(1), p) for p in pieces)


@lru_cache(maxsize=4096)
def typeset(text: str) -> str:
    """``text`` with chemical formulas, unit exponents and ion charges as Plotly ``<sub>`` / ``<sup>`` (see the module docstring)."""
    if not text or not isinstance(text, str):
        return text
    literals: list[str] = []

    def keep(m: re.Match[str]) -> str:
        literals.append(m.group(1))
        return f"\x00{len(literals) - 1}\x00"

    work = _LITERAL_RE.sub(keep, text)  # backquoted literals first (kept as typed), then the existing tags
    pieces = _TAG_RE.split(work)
    out = "".join(p if _TAG_RE.fullmatch(p) else _plain(p) for p in pieces)
    if literals:  # a literal becomes a plain <span>: protected from typesetting the next time too (idempotent)
        out = _SLOT_RE.sub(lambda m: f"<span>{literals[int(m.group(1))]}</span>", out)
    return out


def needs_typesetting(text: object) -> bool:
    """True when :func:`typeset` would change ``text`` (a cheap test before copying a figure)."""
    return isinstance(text, str) and bool(text) and typeset(text) != text
