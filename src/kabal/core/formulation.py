"""Electrode formulation in wt% (Phase 12, schema v14): CAM, a conductive additive and a solid electrolyte.

A batch has a default formulation; an experiment may override it. The CAM fraction links the active mass (CAM = Kabal's active mass)
to the composite mass (CAM + additive + solid electrolyte): ``composite = CAM / cam_fraction``. A derived mass is shown, never stored
or used in a calculation by itself; when both masses are stored and disagree by more than 2 % the experiment is flagged.

Pure module: no Panel, no DuckDB.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass

#: relative disagreement between the stored composite mass and CAM mass / CAM fraction above which the experiment is flagged
MASS_MISMATCH_TOL = 0.02
#: the three percentages must add up to 100 within this many points (rounding in a lab notebook)
SUM_TOL_PCT = 0.5


@dataclass(frozen=True)
class Formulation:
    """Electrode formulation in wt%. Percentages are ``None`` when not given; names are free text (``CNF``, ``LPSCl``)."""

    cam_pct: float | None = None
    additive_name: str = ""
    additive_pct: float | None = None
    electrolyte_name: str = ""
    electrolyte_pct: float | None = None

    @property
    def is_empty(self) -> bool:
        return (
            self.cam_pct is None
            and self.additive_pct is None
            and self.electrolyte_pct is None
            and not (self.additive_name or self.electrolyte_name)
        )

    @property
    def cam_fraction(self) -> float | None:
        """CAM mass fraction (0–1], or ``None`` when the CAM percentage is missing or not in (0, 100]."""
        if self.cam_pct is None or not (0.0 < self.cam_pct <= 100.0):
            return None
        return self.cam_pct / 100.0

    def total_pct(self) -> float | None:
        parts = [p for p in (self.cam_pct, self.additive_pct, self.electrolyte_pct) if p is not None]
        return sum(parts) if parts else None

    def problems(self) -> list[str]:
        """Inconsistencies to show next to the formulation (empty when it is fine)."""
        out: list[str] = []
        for label, p in (("CAM", self.cam_pct), (self.additive_name or "additive", self.additive_pct),
                         (self.electrolyte_name or "solid electrolyte", self.electrolyte_pct)):  # fmt: skip
            if p is not None and not (0.0 <= p <= 100.0):
                out.append(f"{label} {p:g} % is outside 0–100 %")
        total = self.total_pct()
        complete = None not in (self.cam_pct, self.additive_pct, self.electrolyte_pct)
        if total is not None and (total > 100.0 + SUM_TOL_PCT or (complete and abs(total - 100.0) > SUM_TOL_PCT)):
            out.append(f"the percentages add up to {total:g} %, not 100 %")
        return out

    def label(self) -> str:
        """``CAM 30 % · CNF 10 % · LPSCl 60 %`` (parts that are not given are left out)."""
        parts = []
        if self.cam_pct is not None:
            parts.append(f"CAM {_pct(self.cam_pct)} %")
        if self.additive_pct is not None or self.additive_name:
            parts.append(f"{self.additive_name or 'additive'} {_pct(self.additive_pct)} %".replace(" None %", " ?"))
        if self.electrolyte_pct is not None or self.electrolyte_name:
            parts.append(f"{self.electrolyte_name or 'SE'} {_pct(self.electrolyte_pct)} %".replace(" None %", " ?"))
        return " · ".join(parts)

    def group_key(self) -> str:
        """The Library group / filter value: the label, or ``""`` for no formulation."""
        return "" if self.is_empty else self.label()

    def to_json(self) -> str:
        return "" if self.is_empty else json.dumps(asdict(self), sort_keys=True)


def _pct(p: float | None) -> str:
    if p is None:
        return "None"
    return f"{p:.2f}".rstrip("0").rstrip(".")


def _num(v: object) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def from_json(text: str | None) -> Formulation:
    """The stored JSON (``''`` / unreadable → an empty formulation)."""
    if not text:
        return Formulation()
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return Formulation()
    if not isinstance(d, dict):
        return Formulation()
    return Formulation(
        cam_pct=_num(d.get("cam_pct")),
        additive_name=str(d.get("additive_name") or "").strip(),
        additive_pct=_num(d.get("additive_pct")),
        electrolyte_name=str(d.get("electrolyte_name") or "").strip(),
        electrolyte_pct=_num(d.get("electrolyte_pct")),
    )


def effective(own_json: str | None, batch_json: str | None) -> tuple[Formulation, bool]:
    """(formulation, inherited): the experiment's own formulation, else its batch's."""
    own = from_json(own_json)
    if not own.is_empty:
        return own, False
    inherited = from_json(batch_json)
    return inherited, not inherited.is_empty


@dataclass(frozen=True)
class MassCheck:
    """Masses implied by a formulation. Derived values are for display only."""

    derived_composite_g: float | None = None  # CAM mass / CAM fraction (only when the composite mass is not stored)
    derived_active_g: float | None = None  # composite × CAM fraction (only when the active mass is not stored)
    expected_composite_g: float | None = None  # CAM mass / CAM fraction when both are stored
    mismatch: float | None = None  # |composite − expected| / expected, when both are stored

    @property
    def disagrees(self) -> bool:
        return self.mismatch is not None and self.mismatch > MASS_MISMATCH_TOL


def check_masses(active_g: float | None, composite_g: float | None, f: Formulation) -> MassCheck:
    """Derive the missing mass from the other one, or compare both (relative difference on the composite mass)."""
    frac = f.cam_fraction
    a = active_g if active_g and active_g > 0 else None
    c = composite_g if composite_g and composite_g > 0 else None
    if frac is None or (a is None and c is None):
        return MassCheck()
    if a is not None and c is None:
        return MassCheck(derived_composite_g=a / frac)
    if c is not None and a is None:
        return MassCheck(derived_active_g=c * frac)
    expected = a / frac  # type: ignore[operator]
    return MassCheck(expected_composite_g=expected, mismatch=abs(c - expected) / expected)  # type: ignore[operator]


def mismatch_message(active_g: float, composite_g: float, f: Formulation, check: MassCheck) -> str:
    """One sentence for the header / the editor when the two stored masses disagree."""
    return (
        f"Masses disagree with the formulation: active {active_g * 1e3:.3f} mg / CAM {_pct(f.cam_pct)} % = "
        f"{(check.expected_composite_g or 0) * 1e3:.2f} mg composite, stored {composite_g * 1e3:.2f} mg "
        f"({(check.mismatch or 0) * 100:.1f} % apart, more than {MASS_MISMATCH_TOL * 100:.0f} %)"
    )
