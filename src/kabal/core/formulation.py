"""Electrode formulation in wt% (Phase 12, schema v14): any number of components, each with a name, a role and a weight percentage.

Roles: CAM, conductive additive, binder, solid electrolyte, other. Examples: a sulfide composite ``CAM (V2S3-based) 30 % · CNF 10 % ·
LPSCl 60 %``; a liquid-cell cathode ``CAM (LFP) 90 % · carbon black 5 % · PVDF 5 %`` (no solid electrolyte); two additives; two CAMs.

A batch has a default formulation; an experiment may override it. The CAM fraction (the sum of every CAM-role component) links the
active mass (= the CAM mass used for 1C) to the composite mass: ``composite = CAM / cam_fraction``. A derived mass is never stored;
a CAM mass derived from a stored composite mass is used as the amber active mass until one is typed or confirmed (a stored active
mass always wins; ``storage.catalog._apply_formulation``). When both masses are stored and disagree by more than 2 % the experiment
is flagged.

Reusable templates (project-level) hold a name and the components; applying one copies its components into a batch or an experiment
(and remembers the template name). A formulation that Kabal applied for the user (not typed or applied by them) is an amber
suggestion (``confirmed=False``) until confirmed.

The first v14 build stored three fixed fields (``cam_pct``, ``additive_name/pct``, ``electrolyte_name/pct``); ``from_json`` still reads
that form and ``to_json`` writes the component list (see ``storage.schema.normalise_formulation_json``).

Pure module: no Panel, no DuckDB.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field

#: relative disagreement between the stored composite mass and CAM mass / CAM fraction above which the experiment is flagged
MASS_MISMATCH_TOL = 0.02
#: the percentages must add up to 100 within this many points (rounding in a lab notebook)
SUM_TOL_PCT = 0.5

CAM = "CAM"
ADDITIVE = "conductive additive"
BINDER = "binder"
ELECTROLYTE = "solid electrolyte"
OTHER = "other"
#: the roles a component can have, in display order
ROLES: tuple[str, ...] = (CAM, ADDITIVE, BINDER, ELECTROLYTE, OTHER)
_ROLE_ALIASES = {
    "cam": CAM, "active": CAM, "active material": CAM, "cathode active material": CAM,
    "conductive additive": ADDITIVE, "additive": ADDITIVE, "carbon": ADDITIVE, "conductive": ADDITIVE,
    "binder": BINDER,
    "solid electrolyte": ELECTROLYTE, "se": ELECTROLYTE, "electrolyte": ELECTROLYTE,
    "other": OTHER,
}  # fmt: skip


def normalise_role(role: object) -> str:
    """A role as one of ``ROLES`` (unknown text → ``other``)."""
    return _ROLE_ALIASES.get(str(role or "").strip().casefold(), OTHER)


@dataclass(frozen=True)
class Component:
    """One component: free-text name (``V2S3-based``, ``CNF``, ``LPSCl``, ``PVDF``), a role from ``ROLES`` and its wt% (``None`` = not given)."""

    name: str = ""
    role: str = OTHER
    pct: float | None = None

    @property
    def is_empty(self) -> bool:
        return not self.name and self.pct is None

    def label(self) -> str:
        """``CAM (V2S3-based) 30 %``, ``CNF 10 %``; a missing percentage shows as ``?``."""
        pct = "?" if self.pct is None else f"{_pct(self.pct)} %"
        if self.role == CAM:
            return f"CAM ({self.name}) {pct}" if self.name else f"CAM {pct}"
        return f"{self.name or self.role} {pct}"

    def to_dict(self) -> dict[str, object]:
        return {"name": self.name, "role": self.role, "pct": self.pct}


@dataclass(frozen=True)
class Formulation:
    """An electrode formulation: the components in wt%, the template it came from (``""`` if typed) and whether it is confirmed."""

    components: tuple[Component, ...] = ()
    template: str = ""
    confirmed: bool = True
    #: free note on where an unconfirmed formulation came from (shown in the amber hint), e.g. "template applied by Kabal"
    source: str = field(default="", compare=False)

    @classmethod
    def of(cls, components: Iterable[Component | tuple], template: str = "", confirmed: bool = True, source: str = "") -> Formulation:
        """Build from components or ``(name, role, pct)`` tuples; empty rows are dropped and roles normalised."""
        out = []
        for c in components:
            comp = c if isinstance(c, Component) else Component(*c)
            comp = Component(name=" ".join(str(comp.name or "").split()), role=normalise_role(comp.role), pct=_num(comp.pct))
            if not comp.is_empty:
                out.append(comp)
        return cls(components=tuple(out), template=template.strip(), confirmed=confirmed, source=source)

    @property
    def is_empty(self) -> bool:
        return not self.components

    @property
    def cam_fraction(self) -> float | None:
        """Sum of the CAM-role percentages / 100, in (0, 1]; ``None`` without a CAM component, with a CAM percentage missing, or
        outside (0, 100]."""
        cams = [c.pct for c in self.components if c.role == CAM]
        if not cams or any(p is None for p in cams):
            return None
        total = float(sum(cams))  # type: ignore[arg-type]
        if not (0.0 < total <= 100.0):
            return None
        return total / 100.0

    @property
    def cam_pct(self) -> float | None:
        frac = self.cam_fraction
        return None if frac is None else frac * 100.0

    def total_pct(self) -> float | None:
        parts = [c.pct for c in self.components if c.pct is not None]
        return float(sum(parts)) if parts else None

    def problems(self) -> list[str]:
        """Amber warnings to show next to the formulation (empty when it is fine)."""
        if self.is_empty:
            return []
        out: list[str] = []
        for c in self.components:
            if c.pct is None:
                out.append(f"{c.name or c.role} has no percentage")
            elif not (0.0 <= c.pct <= 100.0):
                out.append(f"{c.name or c.role} {c.pct:g} % is outside 0–100 %")
        total = self.total_pct()
        if total is not None and abs(total - 100.0) > SUM_TOL_PCT:
            out.append(f"the percentages add up to {_pct(total)} %, not 100 %")
        if not any(c.role == CAM for c in self.components):
            out.append("no component has the CAM role: the CAM mass cannot be derived")
        return out

    def label(self) -> str:
        """``CAM (V2S3-based) 30 % · CNF 10 % · LPSCl 60 %`` (components in the order given)."""
        return " · ".join(c.label() for c in self.components)

    def group_key(self) -> str:
        """The Library group / filter value: the label, or ``""`` for no formulation (confirmation and template are not part of it)."""
        return "" if self.is_empty else self.label()

    def same_components(self, other: Formulation) -> bool:
        return self.components == other.components

    def with_confirmed(self, confirmed: bool = True) -> Formulation:
        return Formulation(self.components, self.template, confirmed, "" if confirmed else self.source)

    def to_dict(self) -> dict[str, object]:
        d: dict[str, object] = {"components": [c.to_dict() for c in self.components]}
        if self.template:
            d["template"] = self.template
        if not self.confirmed:
            d["confirmed"] = False
            if self.source:
                d["source"] = self.source
        return d

    def to_json(self) -> str:
        return "" if self.is_empty else json.dumps(self.to_dict(), ensure_ascii=False)


def _pct(p: float | None) -> str:
    if p is None:
        return "?"
    return f"{p:.2f}".rstrip("0").rstrip(".")


def _num(v: object) -> float | None:
    if v is None or v == "":
        return None
    try:
        f = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def is_legacy(d: object) -> bool:
    """The first v14 build's three fixed fields (``cam_pct``, ``additive_*``, ``electrolyte_*``) instead of a component list."""
    return isinstance(d, dict) and "components" not in d and any(
        k in d for k in ("cam_pct", "additive_name", "additive_pct", "electrolyte_name", "electrolyte_pct")
    )


def from_dict(d: object) -> Formulation:
    """A stored dict (component list, or the first v14 build's fixed fields) → ``Formulation``; anything else → empty."""
    if not isinstance(d, dict):
        return Formulation()
    if is_legacy(d):
        comps = [
            ("", CAM, d.get("cam_pct")),
            (str(d.get("additive_name") or "").strip(), ADDITIVE, d.get("additive_pct")),
            (str(d.get("electrolyte_name") or "").strip(), ELECTROLYTE, d.get("electrolyte_pct")),
        ]
        return Formulation.of([c for c in comps if c[0] or _num(c[2]) is not None])
    raw = d.get("components")
    if not isinstance(raw, list):
        return Formulation()
    comps = [Component(str(c.get("name") or ""), str(c.get("role") or ""), c.get("pct")) for c in raw if isinstance(c, dict)]
    return Formulation.of(comps, template=str(d.get("template") or ""), confirmed=d.get("confirmed", True) is not False,
                          source=str(d.get("source") or ""))  # fmt: skip


def from_json(text: str | None) -> Formulation:
    """The stored JSON (``''`` / unreadable → an empty formulation)."""
    if not text:
        return Formulation()
    try:
        d = json.loads(text)
    except (TypeError, ValueError):
        return Formulation()
    return from_dict(d)


def effective(own_json: str | None, batch_json: str | None) -> tuple[Formulation, bool]:
    """(formulation, inherited): the experiment's own formulation, else its batch's."""
    own = from_json(own_json)
    if not own.is_empty:
        return own, False
    inherited = from_json(batch_json)
    return inherited, not inherited.is_empty


# ------------------------------------------------------------------------------------------------------------------------ templates


def templates_from_json(text: str | None) -> dict[str, Formulation]:
    """``{template name: Formulation}`` from the project metadata (unreadable → empty). The formulation carries its own name."""
    if not text:
        return {}
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return {}
    out: dict[str, Formulation] = {}
    if isinstance(data, dict):
        for name, d in data.items():
            f = from_dict(d)
            key = " ".join(str(name).split())
            if key and not f.is_empty:
                out[key] = Formulation(f.components, template=key)
    return out


def templates_to_json(templates: dict[str, Formulation]) -> str:
    data = {
        " ".join(name.split()): {"components": [c.to_dict() for c in f.components]}
        for name, f in templates.items()
        if name.strip() and not f.is_empty
    }
    return json.dumps(data, ensure_ascii=False)


def apply_template(template: Formulation, name: str, confirmed: bool = True, source: str = "") -> Formulation:
    """A copy of the template's components carrying its name (what a batch or experiment stores)."""
    return Formulation(template.components, template=name, confirmed=confirmed, source=source if not confirmed else "")


# --------------------------------------------------------------------------------------------------------------------------- masses


@dataclass(frozen=True)
class MassCheck:
    """Masses implied by a formulation. Derived values are never stored (a derived CAM mass is the amber active mass)."""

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
