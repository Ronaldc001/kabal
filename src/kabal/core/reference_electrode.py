"""Reference electrodes and the potential scale: known offsets against Li+/Li and the conversion of potentials between scales.

A potential is always stated against some reference electrode (``Li-In``, ``Li+/Li``, ...). ``E(vs Li+/Li) = E(vs reference) + offset``.
The offsets known to Kabal are in :data:`KNOWN_OFFSETS_V`; a reference that is not in the table has no offset (``None``): its
potentials cannot be converted and are left on their own scale. Pure functions: no Panel, DuckDB or storage imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Name of the lithium scale (the common one all known references convert to).
LI_SCALE = "Li+/Li"
#: ``E(vs Li+/Li) = E(vs reference) + offset`` in volts. Li-In (an In-Li alloy counter/reference electrode) is +0.62 V.
KNOWN_OFFSETS_V: dict[str, float] = {LI_SCALE: 0.0, "Li-In": 0.62}

#: How a potential axis is shown: against each experiment's own reference, or all converted to Li+/Li.
SCALE_REFERENCE = "reference"
SCALE_LI = "li"
SCALES = (SCALE_REFERENCE, SCALE_LI)
SCALE_LABELS = {SCALE_REFERENCE: "vs reference", SCALE_LI: "vs Li+/Li"}

_ALIASES = {
    "li+/li": LI_SCALE,
    "li/li+": LI_SCALE,
    "li": LI_SCALE,
    "limetal": LI_SCALE,
    "li-in": "Li-In",
    "liin": "Li-In",
    "li/in": "Li-In",
    "in-li": "Li-In",
    "inli": "Li-In",
    "in/li": "Li-In",
}


#: Offsets of the references the user defined with "Other…" (loaded from the project; the process holds one project at a time).
_CUSTOM_OFFSETS_V: dict[str, float] = {}


def set_custom_offsets(offsets: dict[str, float]) -> None:
    """Replace the user-defined offsets (``name -> volts vs Li+/Li``); a name that Kabal knows keeps its known offset."""
    _CUSTOM_OFFSETS_V.clear()
    _CUSTOM_OFFSETS_V.update({str(k).strip(): float(v) for k, v in offsets.items() if str(k).strip()})


def choice_label(name: str) -> str:
    """The dropdown text of a reference: ``"Li-In (+0.62 V vs Li+/Li)"``; the bare name when its offset is not known."""
    off = offset_vs_li(name)
    ref = canonical(name)
    if off is None or ref == LI_SCALE:
        return ref
    return f"{ref} ({off:+.2f} V vs {LI_SCALE})"


def canonical(name: str | None) -> str:
    """The name Kabal knows a reference by (``"Li–In"`` -> ``"Li-In"``), else the text as given (stripped). Empty for ``None`` / blank."""
    text = (name or "").strip()
    if not text:
        return ""
    key = re.sub(r"[\s_]+", "", text.replace("–", "-").replace("—", "-").replace("−", "-")).lower()
    return _ALIASES.get(key, text)


def offset_vs_li(name: str | None) -> float | None:
    """Volts to add to a potential measured against ``name`` to express it against Li+/Li; ``None`` when the reference is unknown."""
    ref = canonical(name)
    if ref in KNOWN_OFFSETS_V:
        return KNOWN_OFFSETS_V[ref]
    return _CUSTOM_OFFSETS_V.get(ref)


def to_li(value_V: float, name: str | None) -> float | None:
    """``value_V`` (against ``name``) against Li+/Li, or ``None`` when the offset of ``name`` is unknown."""
    off = offset_vs_li(name)
    return None if off is None else float(value_V) + off


@dataclass(frozen=True)
class ScaleShift:
    """What to do to the potentials of one reference to show them on the chosen scale."""

    offset_V: float  #: added to the potentials
    label: str  #: the scale they are on afterwards ("" when no reference is stated)
    converted: (
        bool  #: the offset is a real conversion (False for "vs reference", or an unknown reference left as it is)
    )
    warning: str = ""  #: why a conversion was asked for but not possible


def shift_for(name: str | None, scale: str) -> ScaleShift:
    """The shift that puts potentials measured against ``name`` on ``scale`` (``SCALE_REFERENCE`` keeps them, ``SCALE_LI`` converts)."""
    ref = canonical(name)
    if scale not in SCALES:
        raise ValueError(f"Unknown potential scale '{scale}' (use one of {SCALES}).")
    if scale == SCALE_REFERENCE:
        return ScaleShift(0.0, ref, False)
    off = offset_vs_li(ref)
    if off is None:
        why = (
            f"the offset of the reference '{ref}' to Li+/Li is not known" if ref else "no reference electrode is stated"
        )
        return ScaleShift(0.0, ref, False, why + "; its potentials are left as they are")
    return ScaleShift(off, LI_SCALE, ref != LI_SCALE)


def axis_title(base: str, label: str) -> str:
    """``"Potential (V)"`` + ``"Li-In"`` -> ``"Potential (V vs Li-In)"``; the scale is always named when there is one.

    ``base`` is the title with a ``(V)`` unit, e.g. ``"Voltage (V)"``; with no label the title is returned unchanged."""
    if not label:
        return base
    if "(V)" in base:
        return base.replace("(V)", f"(V vs {label})")
    return f"{base} (V vs {label})"


def common_label(labels: list[str]) -> str:
    """The one scale label shared by every potential shown (blank labels are ignored); ``"mixed references"`` when they differ."""
    uniq = {lb for lb in labels if lb}
    if not uniq:
        return ""
    return next(iter(uniq)) if len(uniq) == 1 else "mixed references"
