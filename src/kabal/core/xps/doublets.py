"""Spin-orbit doublet defaults (design section 7.2): splitting, area ratio and FWHM policy per line.

The values are the ones of the design table (section 7.2), each from the user's brief; nothing here is typed from memory. They are
the factory defaults of the project's editable table (``app_meta`` key ``xps_line_defaults``, like the calibration presets): a project may change them once for all its
fits. ``splitting_min`` / ``splitting_max`` = ``None`` means the splitting is fixed; otherwise it is fitted inside those bounds
(V 2p and Ti 2p, design section 7.2). ``ratio`` = area of the high-BE partner / area of the low-BE one (2p1/2 : 2p3/2 = 1 : 2).
``fwhm_policy`` "separate" lets the high-BE partner be broader (Coster–Kronig broadening of Ti 2p1/2 and V 2p1/2), up to
``fwhm_ratio_max`` times the low-BE FWHM.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

FWHM_POLICIES = ("shared", "separate")


@dataclass(frozen=True)
class DoubletDefault:
    line: str
    splitting_eV: float
    splitting_min: float | None = None
    splitting_max: float | None = None
    ratio: float = 0.5
    fwhm_policy: str = "shared"
    #: upper bound of FWHM(high-BE partner) / FWHM(low-BE partner) when the policy is "separate" (proposal, 2026-11-16)
    fwhm_ratio_max: float = 2.0
    source: str = ""

    @property
    def fixed(self) -> bool:
        return self.splitting_min is None or self.splitting_max is None

    @property
    def search_offset_eV(self) -> float:
        """How far above the main peak its partner may lie (the largest splitting allowed)."""
        return self.splitting_eV if self.fixed else max(self.splitting_eV, float(self.splitting_max or 0.0))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> DoubletDefault:
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


def validate(d: DoubletDefault) -> str | None:
    """Why ``d`` cannot be used (a message for the user), or ``None``."""
    if not d.line.strip():
        return "The line needs a name (e.g. S 2p)."
    if not (d.splitting_eV > 0):
        return f"{d.line}: the splitting must be a positive number of eV."
    if (d.splitting_min is None) != (d.splitting_max is None):
        return f"{d.line}: give both bounds of the splitting, or neither (fixed)."
    if not d.fixed and not (0 < float(d.splitting_min) <= d.splitting_eV <= float(d.splitting_max)):  # type: ignore[arg-type]
        return f"{d.line}: the splitting must lie inside its bounds."
    if not (0 < d.ratio <= 1.5):
        return f"{d.line}: the area ratio (high-BE / low-BE partner) must be between 0 and 1.5."
    if d.fwhm_policy not in FWHM_POLICIES:
        return f"{d.line}: the FWHM policy is 'shared' or 'separate'."
    if not (d.fwhm_ratio_max >= 1.0):
        return f"{d.line}: the largest FWHM ratio must be at least 1."
    return None


_BRIEF = "user brief (design 7.2)"
#: factory defaults: design section 7.2. The start splittings of V 2p / Ti 2p are the middles of the user's ranges.
FACTORY_DEFAULTS: tuple[DoubletDefault, ...] = (
    DoubletDefault("S 2p", 1.18, source=_BRIEF),
    DoubletDefault("P 2p", 0.86, source=_BRIEF),
    DoubletDefault("Cl 2p", 1.6, source=_BRIEF),
    DoubletDefault("V 2p", 7.45, 7.3, 7.6, fwhm_policy="separate", source=_BRIEF + "; 7.3–7.6 eV"),
    DoubletDefault("Ti 2p", 5.9, 5.7, 6.1, fwhm_policy="separate", source=_BRIEF + "; 5.7–6.1 eV"),
)


def defaults_by_line(rows: tuple[DoubletDefault, ...] | list[DoubletDefault] = FACTORY_DEFAULTS) -> dict[str, DoubletDefault]:
    return {d.line: d for d in rows}


def doublet_for(line: str, rows: tuple[DoubletDefault, ...] | list[DoubletDefault] = FACTORY_DEFAULTS) -> DoubletDefault | None:
    """The doublet default of a region line (``S 2p``; a repeated label such as ``Ti 2p (2)`` uses ``Ti 2p``), or ``None`` (a singlet
    or a line nobody has entered)."""
    base = line.split(" (")[0].strip()
    return defaults_by_line(rows).get(base)


__all__ = ["FACTORY_DEFAULTS", "FWHM_POLICIES", "DoubletDefault", "defaults_by_line", "doublet_for", "validate"]
