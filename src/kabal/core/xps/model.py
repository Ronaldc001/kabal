"""Data classes of a parsed XPS file (Phase 14a). Energies in eV (binding energy as stored), intensities in counts per second."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


class XpsParseError(ValueError):
    """A file that is not a readable XPS file, or fails a consistency check of the reader (message for the user)."""


#: The file types of a PHI MultiPak header (``FileType``) that this reader decodes.
PHI_SPECTRUM = "SPECTRUM"
PHI_DEPTH_PROFILE = "DEPTHPRO"

#: States of a sample: the same words as XRD (``core.xrd.evolution.STATES``, checked by a test), so Compare can treat both alike.
STATES = ("charged", "discharged", "pristine", "unknown")
STATE_LABELS = {"charged": "Charged", "discharged": "Discharged", "pristine": "Pristine", "unknown": "Unknown"}


@dataclass(frozen=True)
class ParsedRegion:
    """One acquired region (``SpectralRegDef`` row + its binary data).

    ``intensity`` has shape ``(n_cycles, n_points)``: one row per cycle (a single spectrum has one cycle). ``raw_fields`` holds the
    header values whose meaning is not verified (kept, never used in a calculation; design section 1.2).
    """

    index: int
    name: str
    atomic_number: int
    n_points: int
    step_eV: float
    start_eV: float
    end_eV: float
    pass_energy_eV: float
    intensity: np.ndarray
    raw_fields: dict[str, Any] = field(default_factory=dict)

    @property
    def n_cycles(self) -> int:
        return int(self.intensity.shape[0])

    @property
    def binding_energy(self) -> np.ndarray:
        """The energy axis as stored: ``start + step * i`` (decreasing binding energy for every file read so far)."""
        return self.start_eV + self.step_eV * np.arange(self.n_points, dtype=float)

    @property
    def is_survey(self) -> bool:
        from kabal.core.xps.lines import is_survey

        return is_survey(self.name, self.atomic_number)


@dataclass(frozen=True)
class ParsedXps:
    """A whole PHI file: header, regions and (for a depth profile) the per-cycle tables."""

    source_filename: str
    file_hash: str
    file_format: str  # "phi-spe" | "phi-pro"
    file_type: str  # header FileType: SPECTRUM | DEPTHPRO
    header: dict[str, Any]
    regions: tuple[ParsedRegion, ...]
    n_cycles: int
    #: descriptor tables of a ``.pro`` keyed by their unit text (``"s"``, ``"c/s * eV"``), shape ``(n_regions, n_cycles)``
    tables: dict[str, np.ndarray] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    # ---- header values (strings as read; ``None`` when absent)

    def header_text(self, key: str) -> str | None:
        v = self.header.get(key)
        if isinstance(v, list):
            v = v[0] if v else None
        return None if v is None else str(v).strip()

    @property
    def position_name(self) -> str | None:
        return self.header_text("DefectPosName") or None

    @property
    def position_id(self) -> int | None:
        return _int(self.header_text("DefectPosID"))

    @property
    def position_comment(self) -> str | None:
        return self.header_text("DefectPosComment") or None

    @property
    def acquired_date(self) -> str | None:
        """``FileDate: 2026 11 9`` -> ``2026-11-09`` (the header has a date only, no time of day)."""
        raw = self.header_text("FileDate")
        if not raw:
            return None
        parts = raw.split()
        if len(parts) != 3:
            return None
        try:
            y, m, d = (int(p) for p in parts)
        except ValueError:
            return None
        return f"{y:04d}-{m:02d}-{d:02d}"

    @property
    def source_label(self) -> str | None:
        return self.header_text("XraySource")

    @property
    def photon_energy_eV(self) -> float | None:
        """The number in ``XraySource: Al 1486.6 mono``."""
        raw = self.source_label or ""
        for tok in raw.split():
            try:
                return float(tok)
            except ValueError:
                continue
        return None

    @property
    def work_function_eV(self) -> float | None:
        return _first_float(self.header_text("AnalyserWorkFcn"))

    @property
    def analyser_angle_deg(self) -> float | None:
        return _first_float(self.header_text("SourceAnalyserAngle"))

    @property
    def sputter_mode(self) -> str | None:
        return self.header_text("SputterMode")

    @property
    def is_depth_profile(self) -> bool:
        return self.file_type == PHI_DEPTH_PROFILE


def _int(text: str | None) -> int | None:
    try:
        return int(str(text).strip()) if text not in (None, "") else None
    except ValueError:
        return None


def _first_float(text: str | None) -> float | None:
    for tok in (text or "").split():
        try:
            return float(tok)
        except ValueError:
            continue
    return None


__all__ = [
    "PHI_DEPTH_PROFILE",
    "PHI_SPECTRUM",
    "STATES",
    "STATE_LABELS",
    "ParsedRegion",
    "ParsedXps",
    "XpsParseError",
]
