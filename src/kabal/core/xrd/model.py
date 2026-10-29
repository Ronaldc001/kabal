"""Data structures shared by the XRD modules: scan types, radiations, wavelengths and a parsed scan."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

SCAN_TYPES = ("reference", "pristine", "post-mortem", "ex-situ", "operando", "background")
#: Shown in the UI instead of the stored key; a ``background`` scan is the only kind offered as holder / capillary background
SCAN_TYPE_LABELS = {"background": "Background (holder/capillary)"}
BACKGROUND_TYPE = "background"
WAVELENGTH_SOURCES = ("file", "user", "none")
GEOMETRIES = ("unknown", "transmission", "reflection")


class WavelengthRequired(ValueError):
    """A calculation that needs the X-ray wavelength was asked for on a scan that has none."""


class XrdParseError(ValueError):
    """An XRD file that cannot be read (the message says what was found and what to do)."""


@dataclass(frozen=True)
class Radiation:
    """A tabulated anode: Kα1, Kα2 wavelengths (Å) and the Kα2/Kα1 intensity ratio used for Rachinger stripping."""

    name: str
    ka1: float
    ka2: float
    ratio: float = 0.5


#: Tabulated anodes (Å). The ratio is the usual 0.5 for every anode; the user can change it per scan.
RADIATIONS: dict[str, Radiation] = {
    "Cu": Radiation("Cu", 1.540598, 1.544390),
    "Mo": Radiation("Mo", 0.709300, 0.713590),
    "Co": Radiation("Co", 1.788965, 1.792850),
    "Cr": Radiation("Cr", 2.289700, 2.293606),
    "Fe": Radiation("Fe", 1.936042, 1.939980),
    "Ag": Radiation("Ag", 0.559421, 0.563813),
}

DEFAULT_KA2_KA1_RATIO = 0.5


def identify_radiation(ka1: float | None, tol: float = 0.002) -> str:
    """Name of the tabulated anode whose Kα1 is within ``tol`` Å of ``ka1`` ("custom" if none, "unknown" if no value)."""
    if ka1 is None:
        return "unknown"
    for rad in RADIATIONS.values():
        if abs(rad.ka1 - ka1) <= tol:
            return rad.name
    return "custom"


@dataclass(frozen=True)
class Wavelength:
    """The wavelengths of a scan and where they came from (``file`` / ``user`` / ``none``)."""

    ka1: float | None = None
    ka2: float | None = None
    ratio: float | None = None
    source: str = "none"
    ratio_source: str = "none"

    @property
    def known(self) -> bool:
        return self.ka1 is not None and self.ka1 > 0

    @property
    def radiation(self) -> str:
        return identify_radiation(self.ka1)

    @classmethod
    def from_radiation(cls, name: str, source: str = "user", ratio: float | None = None) -> Wavelength:
        rad = RADIATIONS[name]
        return cls(
            rad.ka1, rad.ka2, rad.ratio if ratio is None else ratio, source, "user" if ratio is not None else "default"
        )


def require_wavelength(wl: Wavelength | None, what: str = "this calculation") -> float:
    """Return λ(Kα1) or raise :class:`WavelengthRequired` with a message fit for the user."""
    if wl is None or not wl.known:
        raise WavelengthRequired(
            f"The X-ray wavelength of this scan is not known, so {what} is not available. "
            "Set the radiation (for example Cu or Mo) in the scan's properties."
        )
    assert wl.ka1 is not None
    return float(wl.ka1)


@dataclass
class ParsedScan:
    """What a reader returns: the pattern, the wavelengths found in the file and the metadata present in it."""

    name: str
    two_theta: np.ndarray
    intensity: np.ndarray
    esd: np.ndarray | None = None
    wavelength: Wavelength = field(default_factory=Wavelength)
    format: str = ""
    source_filename: str = ""
    file_hash: str = ""
    acquired_at: str | None = None  # ISO local time without zone (as written by the instrument)
    geometry: str = "unknown"  # transmission | reflection | unknown
    time_per_step_s: float | None = None
    comment: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def n_points(self) -> int:
        return int(self.two_theta.size)

    @property
    def step(self) -> float | None:
        if self.two_theta.size < 2:
            return None
        return float(np.median(np.diff(self.two_theta)))
