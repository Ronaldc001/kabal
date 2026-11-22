"""The core lines inside one narrow region (round 1122f, mixed regions).

A region is measured for one line (its label, e.g. ``O 1s``), but its window may hold another one: V 2p (2p3/2 near 517 eV, 2p1/2
near 524 eV) lies inside an O 1s window of 507–540 eV. Each fit component then carries its own line (``Component.line``), and its
doublet settings and its shares follow that line.

**Automatic list** (:func:`lines_in_window`): the region's own line first, then every core level of the shipped table
(``core.xps.identify.core_levels``, the Elam 2002 energies) whose energy lies in the window AND whose line is one the project knows
for this sample: a line of the chemical-state library or another measured region of the sample (``known``). Without that filter a
30 eV window lists every element of the periodic table with a level there. The user edits the list in step ③; the stored list wins.
"""

from __future__ import annotations

from kabal.core.xps.identify import AL_KA_EV, core_levels
from kabal.core.xps.line_match import line_base, parse_line


def _base(text: object) -> str:
    """``V 2p`` for ``V 2p3/2`` / ``v2p``; another text cleaned (copy suffix removed, spaces collapsed)."""
    k = parse_line(text)
    return k.base if k is not None else " ".join(str(text or "").split(" (")[0].split())


def lines_in_window(region_line: str, lo_eV: float, hi_eV: float, known: list[str] | None, photon_eV: float = AL_KA_EV) -> list[str]:
    """The lines of a region whose binding-energy window is ``[lo_eV, hi_eV]`` (see the module doc): the region's line first, then
    the table's levels in the window whose line is in ``known`` (``None``: every level of the table, round 1122g's "Add line"), by
    energy, each once."""
    lo, hi = min(lo_eV, hi_eV), max(lo_eV, hi_eV)
    own = _base(region_line)
    want = {line_base(k) for k in known or [] if str(k or "").strip()}
    out = [own] if own else []
    for lv in core_levels(photon_eV):
        if not lo <= lv.energy_eV <= hi:
            continue
        b = _base(lv.label)
        if (known is None or line_base(b) in want) and line_base(b) not in {line_base(x) for x in out}:
            out.append(b)
    return out


def parse_lines(text: str) -> list[str]:
    """The lines typed in "Lines in this region" (comma or semicolon separated), each cleaned and once (``V2p`` -> ``V 2p``)."""
    out: list[str] = []
    for part in str(text or "").replace(";", ",").split(","):
        b = _base(part)
        if b and line_base(b) not in {line_base(x) for x in out}:
            out.append(b)
    return out


__all__ = ["lines_in_window", "parse_lines"]
