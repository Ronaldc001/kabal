"""One XPS sample = every PHI file of the same stage position (review of 2026-11-16, design section 17).

The PHI stores each acquisition of a sample in its own file: ``Ronal_01_120_14_B25_035V_Dch_01.spe`` holds the survey and C 1s,
``Ronal_01_151_14_B25_035V_Dch_01.spe`` the narrow regions of the same position. Kabal shows them as ONE sample entry whose regions
are the union of its files. Files belong to the same sample when their **batch and name** (the stage-position name, e.g.
``B21_-013V_Dch_01``) match, case and spacing ignored. Each region keeps its source file and pass energy; a line measured in more than
one file (or twice in one file) keeps every copy and the user chooses which one is used (default: the first in file order).

UI- and storage-independent: the store builds :class:`SampleRegion` rows and these functions order and group them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kabal.core.xps.lines import region_line

#: the order of the Library's region chips (user's list), then any other element alphabetically
ELEMENT_CHIP_ORDER = ("Survey", "C", "O", "S", "P", "Cl", "V", "Ti", "Li")
#: the two views of a sample entry that holds surface spectra and a depth profile (answer 1 of the 14e review)
SCOPE_SURFACE = "surface"
SCOPE_PROFILE = "profile"


def group_key(batch: str | None, name: str | None) -> tuple[str, str]:
    """The key two files must share to be one sample: batch and name, case and spacing ignored."""
    return (" ".join((batch or "").split()).casefold(), " ".join((name or "").split()).casefold())


def region_key(acq_id: str, region_index: int) -> str:
    """A region's identity inside a sample: ``XPS-0003:2`` (file id and the region's index in that file)."""
    return f"{acq_id}:{int(region_index)}"


def split_region_key(key: str) -> tuple[str, int]:
    acq_id, _, idx = str(key).rpartition(":")
    if not acq_id:
        raise ValueError(f"Not a region key: {key!r}")
    return acq_id, int(idx)


def file_number(source_filename: str | None, file_desc: str | None) -> str | None:
    """The instrument's file number: ``120`` in ``Ronal_01_120_14_B25_035V_Dch_01.spe`` when the header's ``FileDesc`` is
    ``Ronal_01`` (MultiPak names a file ``<FileDesc>_<number>``). ``None`` when the name does not start that way."""
    if not source_filename or not file_desc:
        return None
    m = re.match(re.escape(file_desc.strip()) + r"_(\d+)", source_filename.strip(), flags=re.IGNORECASE)
    return m.group(1) if m else None


@dataclass(frozen=True)
class SampleRegion:
    """One acquired region of one file of a sample."""

    key: str
    acq_id: str
    region_index: int
    name: str
    atomic_number: int | None
    n_points: int
    start_eV: float
    step_eV: float
    pass_energy_eV: float | None
    source: str  # short name of the file: its instrument number (``120``) or, without one, its id
    source_filename: str | None
    file_order: int  # position of the file in the sample (0 = first imported)

    @property
    def line(self) -> str:
        """``C 1s``, ``Survey``, ``Ti 2p`` ... (copies of a line share it)."""
        return region_line(self.name, self.atomic_number).label

    @property
    def element(self) -> str | None:
        return region_line(self.name, self.atomic_number).element

    @property
    def is_survey(self) -> bool:
        return region_line(self.name, self.atomic_number).survey

    @property
    def end_eV(self) -> float:
        """The last energy of the window as stored (``start + step × (n − 1)``; the step is negative in every file read)."""
        return self.start_eV + self.step_eV * (self.n_points - 1)

    @property
    def width_eV(self) -> float:
        return abs(self.step_eV) * (self.n_points - 1)

    @property
    def source_text(self) -> str:
        """``file 120 · PE 27 eV`` (what tells two copies of a line apart)."""
        pe = f" · PE {self.pass_energy_eV:g} eV" if self.pass_energy_eV else ""
        return f"file {self.source}{pe}"


def order_regions(regions: list[SampleRegion]) -> list[SampleRegion]:
    """The survey(s) first, then each line where it first appears (file order, then the order inside the file), its copies together."""
    acquired = sorted(regions, key=lambda r: (r.file_order, r.region_index))
    first: dict[str, int] = {}
    for i, r in enumerate(acquired):
        first.setdefault(r.line, i)
    return sorted(acquired, key=lambda r: (0 if r.is_survey else 1, first[r.line], r.file_order, r.region_index))


def line_groups(regions: list[SampleRegion]) -> dict[str, list[SampleRegion]]:
    """``{line: [copies in file order]}`` in display order (survey first, then the first appearance of each line)."""
    out: dict[str, list[SampleRegion]] = {}
    for r in order_regions(regions):
        out.setdefault(r.line, []).append(r)
    return out


def default_copy(copies: list[SampleRegion]) -> SampleRegion:
    """The copy of a line used when the user chose none (2026-11-22): the lowest pass energy (the best resolution), then file order. A
    copy without a pass energy comes after those that have one."""
    return min(copies, key=lambda c: (c.pass_energy_eV is None, c.pass_energy_eV or 0.0, c.file_order, c.region_index))


def chosen_regions(regions: list[SampleRegion], choice: dict[str, str] | None = None) -> dict[str, SampleRegion]:
    """``{line: the copy in use}``: the user's choice (``{line: region key}``, stored with the named analysis) when it still exists,
    else :func:`default_copy` (the lowest pass energy)."""
    choice = choice or {}
    out = {}
    for line, copies in line_groups(regions).items():
        picked = next((c for c in copies if c.key == choice.get(line)), None)
        out[line] = picked or default_copy(copies)
    return out


def same_pe(a: float | None, b: float | None) -> bool:
    """Two pass energies are the same (to 1 meV; ``None`` matches only ``None``)."""
    return (a is None and b is None) or (a is not None and b is not None and abs(float(a) - float(b)) < 1e-3)


def copy_at_pe(copies: list[SampleRegion], pe: float | None, in_use: SampleRegion | None = None) -> SampleRegion | None:
    """The copy of a line measured at pass energy ``pe``: the one in use when it has that PE, else the first in file order; None
    when the line was not measured at that PE."""
    if in_use is not None and same_pe(in_use.pass_energy_eV, pe):
        return in_use
    return next((c for c in sorted(copies, key=lambda c: (c.file_order, c.region_index)) if same_pe(c.pass_energy_eV, pe)), None)


def region_chips(lines: list[tuple[str, int | None]]) -> list[str]:
    """Library chips of a sample's regions ``[(name, atomic number), ...]``: ``Survey``, then the element symbols in the user's order
    (C · O · S · P · Cl · V · Ti · Li), then any other element alphabetically; each once."""
    survey = False
    elements: set[str] = set()
    for name, z in lines:
        rl = region_line(name, z)
        if rl.survey:
            survey = True
        elif rl.element:
            elements.add(rl.element)
    order = {e: i for i, e in enumerate(ELEMENT_CHIP_ORDER)}
    chips = sorted(elements, key=lambda e: (order.get(e, len(order)), e))
    return (["Survey"] if survey else []) + chips


def joint_window_suggested(region: SampleRegion, regions: list[SampleRegion]) -> bool:
    """An O 1s window clearly wider than the sample's other narrow windows (B21: 33 eV against 20 eV) may also hold V 2p: suggest
    treating it as ONE joint region (one background over the whole window). Only window widths are compared; no binding energy is
    assumed. The user confirms or undoes it."""
    if region.line != "O 1s":
        return False
    others = [r.width_eV for r in regions if not r.is_survey and r.key != region.key and r.width_eV > 0]
    if not others:
        return False
    others.sort()
    median = others[len(others) // 2]
    return region.width_eV >= 1.5 * median


__all__ = [
    "ELEMENT_CHIP_ORDER",
    "SCOPE_PROFILE",
    "SCOPE_SURFACE",
    "SampleRegion",
    "chosen_regions",
    "copy_at_pe",
    "default_copy",
    "file_number",
    "group_key",
    "joint_window_suggested",
    "line_groups",
    "order_regions",
    "region_chips",
    "region_key",
    "same_pe",
    "split_region_key",
]
