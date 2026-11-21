"""Fit models seeded from the project's chemical-state library (2026-11-21, third round).

**Seed from chemical states** (step ③): for the region's line, one component per library row of that line that has a binding energy
(a doublet on a doublet line), centred at the library energy (a CALIBRATED energy, so the stored centre is ``be − shift``) and
bounded to ± ``window`` (default :data:`SEED_WINDOW_EV`), named after the row (name and chemical state), with the FWHM measured on the
data's highest peak (``core.xps.fit.measured_peak_fwhm``) and a start area from the data's height at the centre. For a doublet the
library energy is the low-BE partner's (2p3/2), as the component's centre. A row whose energy is outside the data is skipped and said.
The model is then fitted; components that end up not significant are flagged by the fit, never removed.

**Centre check**: a named component whose centre lies more than the window away from its library energy is flagged in amber
(``named P-S-P but centred 3.6 eV away from its library energy``), whatever made the model.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from kabal.core.xps.doublets import DoubletDefault
from kabal.core.xps.fit import DEFAULT_MIX, DEFAULT_SHAPE, Component, FitLimits, FitModel, measured_peak_fwhm
from kabal.core.xps.lineshapes import area_for_height
from kabal.core.xps.states import StateName

#: ± window (eV) of a seeded centre around its library energy (user's request of 2026-11-21; editable in step ③)
SEED_WINDOW_EV = 0.3
#: the largest window accepted (eV)
SEED_WINDOW_MAX_EV = 5.0


def _line_key(line: str) -> str:
    return line.split(" (")[0].strip().casefold()


def library_rows(line: str, rows: list[StateName]) -> list[StateName]:
    """The library rows of ``line`` that have a binding energy, in library order (the line compared without a ``(2)`` suffix)."""
    want = _line_key(line)
    return [r for r in rows if r.be_eV is not None and _line_key(r.line) == want]


@dataclass
class Seeded:
    """A seeded model and what was left out (``skipped``: one sentence per library row not used)."""

    model: FitModel
    skipped: list[str]


def seed_model(
    e: np.ndarray, y: np.ndarray, line: str, rows: list[StateName], shift_eV: float, doublet: DoubletDefault | None,
    window_eV: float = SEED_WINDOW_EV, limits: FitLimits | None = None,
) -> Seeded:  # fmt: skip
    """The components of :func:`library_rows` for the subtracted data ``(e, y)`` (as-measured axis, ascending) of one region of ``line``;
    ``shift_eV`` = the calibration shift (calibrated = measured + shift). See the module doc."""
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    w = abs(float(window_eV))
    if not (0 < w <= SEED_WINDOW_MAX_EV):
        raise ValueError(f"The window must be more than 0 and at most {SEED_WINDOW_MAX_EV:g} eV.")
    fwhm = measured_peak_fwhm(e, y, limits)
    comps: list[Component] = []
    skipped: list[str] = []
    lo, hi = (float(e.min()), float(e.max())) if e.size else (0.0, 0.0)
    for r in library_rows(line, rows):
        centre = float(r.be_eV) - shift_eV  # type: ignore[arg-type]
        if not lo <= centre <= hi:
            skipped.append(f"{r.name} ({r.be_eV:g} eV) lies outside the fitted range ({lo + shift_eV:.1f}–{hi + shift_eV:.1f} eV)")
            continue
        height = max(float(np.interp(centre, e, y)), 0.0) if e.size else 0.0
        area = area_for_height(DEFAULT_SHAPE, fwhm, DEFAULT_MIX, max(height, 1e-9))
        comp = Component(
            f"c{len(comps) + 1}", r.name, centre, fwhm, DEFAULT_MIX, area, state=r.name, center_min=centre - w, center_max=centre + w
        )
        if doublet is not None:
            comp = comp.apply_doublet(doublet)
            comp.area = area / (1.0 + comp.ratio) if comp.ratio > 0 else area  # the partner shares the height at the centre
        comps.append(comp)
    return Seeded(FitModel(comps), skipped)


def centre_warnings(model: FitModel, line: str, rows: list[StateName], shift_eV: float, window_eV: float = SEED_WINDOW_EV) -> list[str]:
    """One amber sentence per named component of ``line`` centred more than ``window_eV`` from its library energy (calibrated axis)."""
    lib = {r.name.casefold(): float(r.be_eV) for r in library_rows(line, rows)}  # type: ignore[arg-type]
    out = []
    for c in model.components:
        be = lib.get((c.state or "").casefold())
        if be is None:
            continue
        d = c.center + shift_eV - be
        if abs(d) > abs(window_eV) + 1e-9:
            out.append(f"{c.name}: named {c.state} but centred {abs(d):.1f} eV away from its library energy ({be:g} eV)")
    return out


__all__ = ["SEED_WINDOW_EV", "SEED_WINDOW_MAX_EV", "Seeded", "centre_warnings", "library_rows", "seed_model"]
