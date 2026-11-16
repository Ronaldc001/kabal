"""Calibration presets of a project (Phase 14a, user's request of 2026-11-15).

A preset is a named energy reference the USER defines once for the project: an element line (``Cl 2p``), the reference binding
energy of the peak used and a source / citation (``Cl 2p3/2 (LPSCl)``, 199.x eV, "own measurement 2026-…" or a paper). The app ships
no preset and never fills in a value: every number comes from the user, with its source. A calibration made from a preset keeps a
snapshot of it (``Calibration.preset_*``), so editing or deleting a preset later never changes a calibration already made.
"""

from __future__ import annotations

import json
import math
import secrets
from dataclasses import asdict, dataclass

from kabal.core.xps.calibration import Calibration
from kabal.core.xps.lines import region_line

MAX_BE_EV = 1500.0
NAME_MAX = 80


class PresetError(ValueError):
    """An invalid preset (message for the user)."""


@dataclass(frozen=True)
class CalibrationPreset:
    preset_id: str
    name: str  # e.g. "Cl 2p3/2 (LPSCl)"
    line: str  # element line the peak belongs to, normalised: "Cl 2p"
    reference_eV: float
    source: str  # citation / where the value comes from (required)

    def calibration(self, region: int | str | None) -> Calibration:
        """A calibration that uses this preset (a snapshot) on ``region``: a sample's region key (``XPS-0003:6``) or a file's index."""
        key = region if isinstance(region, str) else None
        index = region if isinstance(region, int) else None
        return Calibration(
            reference="preset", reference_eV=self.reference_eV, region_index=index, region_key=key, preset_id=self.preset_id,
            preset_name=self.name, preset_line=self.line, preset_source=self.source,
        )  # fmt: skip


def normalise_line(text: str) -> str:
    """``Cl2p`` / ``cl 2p`` / ``Cl 2p`` -> ``Cl 2p``; raises :class:`PresetError` when it is not an element line."""
    compact = "".join((text or "").split())
    if compact[:1].islower():
        compact = compact[:1].upper() + compact[1:]
    line = region_line(compact)
    if line.element is None or line.orbital is None or line.label != f"{line.element} {line.orbital}":
        raise PresetError(f"'{text}' is not an element line such as 'Cl 2p' or 'S 2p'.")
    return line.label


def make_preset(name: str, line: str, reference_eV: float | None, source: str, preset_id: str | None = None) -> CalibrationPreset:
    """A validated preset. Every field is required: the value and its source come from the user."""
    clean_name = " ".join((name or "").split())
    if not clean_name:
        raise PresetError("Give the preset a name, e.g. 'Cl 2p3/2 (LPSCl)'.")
    if len(clean_name) > NAME_MAX:
        raise PresetError(f"The name is too long (at most {NAME_MAX} characters).")
    if reference_eV is None:
        raise PresetError("Enter the reference binding energy (eV).")
    try:
        value = float(reference_eV)
    except (TypeError, ValueError) as e:
        raise PresetError("The reference binding energy must be a number of eV.") from e
    if not math.isfinite(value) or not 0.0 < value < MAX_BE_EV:
        raise PresetError(f"The reference binding energy must be between 0 and {MAX_BE_EV:g} eV.")
    clean_source = " ".join((source or "").split())
    if not clean_source:
        raise PresetError("Enter the source of the value (a citation, or 'own measurement …').")
    return CalibrationPreset(preset_id or f"P-{secrets.token_hex(4)}", clean_name, normalise_line(line), value, clean_source)


def matching_region(preset: CalibrationPreset, regions: list[tuple[object, str, int | None]]) -> object | None:
    """The first region (index) of an acquisition whose line is the preset's (``Cl 2p`` matches ``Cl2p``), else ``None``."""
    for index, name, z in regions:
        line = region_line(name, z)
        if line.element and line.orbital and f"{line.element} {line.orbital}" == preset.line:
            return index
    return None


def presets_to_json(presets: list[CalibrationPreset]) -> str:
    return json.dumps([asdict(p) for p in presets])


def presets_from_json(text: str | None) -> list[CalibrationPreset]:
    """Stored presets; entries that no longer validate are dropped (never guessed)."""
    try:
        raw = json.loads(text) if text else []
    except ValueError:
        return []
    out = []
    for d in raw if isinstance(raw, list) else []:
        if not isinstance(d, dict):
            continue
        try:
            out.append(make_preset(d.get("name", ""), d.get("line", ""), d.get("reference_eV"), d.get("source", ""), d.get("preset_id")))
        except PresetError:
            continue
    return out


__all__ = [
    "CalibrationPreset",
    "PresetError",
    "make_preset",
    "matching_region",
    "normalise_line",
    "presets_from_json",
    "presets_to_json",
]
