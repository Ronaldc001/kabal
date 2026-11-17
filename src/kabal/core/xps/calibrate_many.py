"""Calibrate several samples with one reference (design 17.23, user's request of 2026-11-17).

A **source** is the reference to use: the adventitious carbon ``C 1s`` (a typed binding energy, 284.8 eV by default) or one of the
project's calibration presets (a line, the user's binding energy and its citation). For each ticked sample the line's peak is found
in the sample's own region (the calibration's own method, ``core.xps.calibration.measure_peak``) and the sample's stored
calibration is set so that the peak sits at the reference. Unlike "Align spectra" (a display choice of one comparison) this is a
real calibration: backgrounds, fits and quantification use it.

Pure data classes and helpers; the measurement itself is ``XpsStore.plan_calibration`` (it needs the stored regions).
"""

from __future__ import annotations

from dataclasses import dataclass

from kabal.core.xps.calibration import DEFAULT_C1S_EV, Calibration
from kabal.core.xps.presets import CalibrationPreset

C1S_SOURCE_ID = "__c1s__"


@dataclass(frozen=True)
class CalibrationSource:
    """The reference of a batch calibration: ``kind`` ``c1s`` or ``preset``; ``line`` is the element line whose peak is measured."""

    kind: str
    line: str
    reference_eV: float
    label: str
    preset: CalibrationPreset | None = None

    def calibration(self, region_key: str | None) -> Calibration:
        """The calibration to store for one sample whose copy of the line is ``region_key``."""
        if self.kind == "preset" and self.preset is not None:
            return self.preset.calibration(region_key)
        return Calibration("c1s", reference_eV=self.reference_eV)


def c1s_source(reference_eV: float = DEFAULT_C1S_EV) -> CalibrationSource:
    return CalibrationSource("c1s", "C 1s", float(reference_eV), f"C 1s (adventitious carbon) → {float(reference_eV):g} eV")


def preset_source(preset: CalibrationPreset) -> CalibrationSource:
    return CalibrationSource("preset", preset.line, float(preset.reference_eV), f"{preset.name} → {preset.reference_eV:g} eV", preset)


@dataclass(frozen=True)
class PlanRow:
    """What the calibration would do to one sample. ``ok`` rows carry the measured peak, the shift and the calibration to store;
    the others say why the sample is skipped."""

    acq_id: str
    name: str
    ok: bool
    measured_eV: float | None = None
    shift_eV: float | None = None
    current: str = ""  # the calibration the sample has now (text)
    reason: str = ""
    calibration: Calibration | None = None


__all__ = ["C1S_SOURCE_ID", "CalibrationSource", "PlanRow", "c1s_source", "preset_source"]
