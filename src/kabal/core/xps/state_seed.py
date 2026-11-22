"""Fit models seeded from the project's chemical-state library (2026-11-21, third round; matching reworked in round 1122c).

**Seed from chemical states** (step ③): for the region's line, one component per chemical state of that line in the library
(``core.xps.line_match.match_library``: case, spaces and a spin-orbit suffix ignored, so ``P 2p3/2``, ``P2p 3/2`` and ``p 2p`` all match
``P 2p``; a 1/2 entry of the same name is the doublet's partner, not a component), a doublet on a doublet line, centred at the
library's main-peak energy (a CALIBRATED energy, so the stored centre is ``be − shift``) and bounded to ± ``window`` (default
:data:`SEED_WINDOW_EV`), named after the state, with the FWHM measured on the data's highest peak
(``core.xps.fit.measured_peak_fwhm``) and bounded to 0.5×–1.5× that width, never above 2.5 eV (``default_fwhm_bounds``), and a start area from the data's height at the centre. A state whose energy is outside the data
is skipped and said. ``chosen`` limits the seed to the states the user ticked ("Choose chemical states"). The model is then fitted;
components that end up not significant are flagged by the fit, never removed (fit templates may remove them: ``core.xps.templates``).

**Apply this fit model to ticked samples** (:func:`transfer_model`): one sample's components, constraints and names copied to the
same region of other samples, each centre at the same calibrated energy and bounded to ± the window, then refitted, so a series uses
one consistent model.

**Centre check**: a named component whose centre lies more than the window away from its library energy is flagged in amber
(``named P-S-P but centred 3.6 eV away from its library energy``), whatever made the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from kabal.core.xps.doublets import DoubletDefault
from kabal.core.xps.fit import (
    DEFAULT_MIX,
    DEFAULT_SHAPE,
    Component,
    FitLimits,
    FitModel,
    default_fwhm_bounds,
    measured_peak_fwhm,
)
from kabal.core.xps.line_match import LibraryMatch, match_library, same_line
from kabal.core.xps.lineshapes import area_for_height
from kabal.core.xps.states import StateName

#: ± window (eV) of a seeded centre around its library energy (user's request of 2026-11-21; editable in step ③)
SEED_WINDOW_EV = 0.3
#: the largest window accepted (eV)
SEED_WINDOW_MAX_EV = 5.0


def _splitting(doublet: DoubletDefault | None) -> tuple[float | None, float | None, float | None]:
    if doublet is None:
        return None, None, None
    return doublet.splitting_eV, doublet.splitting_min, doublet.splitting_max


def library_match(line: str, rows: list[StateName], doublet: DoubletDefault | None = None) -> LibraryMatch:
    """The chemical states of ``line`` in the library (``core.xps.line_match.match_library``), with the doublet table's splitting
    for partner entries."""
    return match_library(line, rows, *_splitting(doublet))


def library_rows(line: str, rows: list[StateName]) -> list[StateName]:
    """The library rows of ``line`` that have a binding energy, in library order (lines compared as ``core.xps.line_match``
    normalises them: case, spaces, a spin-orbit suffix and a ``(2)`` copy suffix ignored)."""
    return [r for r in rows if r.be_eV is not None and same_line(r.line, line)]


@dataclass
class Seeded:
    """A seeded model and what was left out (``skipped``: one sentence per state not used); ``notes`` = how the library was read
    (untagged = main peak, partner entries, energy fallback), ``warnings`` = amber sentences (implied vs table splitting)."""

    model: FitModel
    skipped: list[str]
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def seed_model(
    e: np.ndarray, y: np.ndarray, line: str, rows: list[StateName], shift_eV: float, doublet: DoubletDefault | None,
    window_eV: float = SEED_WINDOW_EV, limits: FitLimits | None = None, match: LibraryMatch | None = None,
    chosen: list[str] | None = None,
) -> Seeded:  # fmt: skip
    """The components of the library's states of ``line`` (:func:`library_match`, or ``match`` when given: the energy fallback) for
    the subtracted data ``(e, y)`` (as-measured axis, ascending) of one region of ``line``; ``shift_eV`` = the calibration shift
    (calibrated = measured + shift); ``chosen`` = the state names to seed (all when ``None``). See the module doc."""
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    w = abs(float(window_eV))
    if not (0 < w <= SEED_WINDOW_MAX_EV):
        raise ValueError(f"The window must be more than 0 and at most {SEED_WINDOW_MAX_EV:g} eV.")
    lib = (match if match is not None else library_match(line, rows, doublet)).chosen(chosen)
    fwhm = measured_peak_fwhm(e, y, limits)
    f_lo, f_hi = default_fwhm_bounds(fwhm, limits)  # round 1122c: 0.5×–1.5× the measured main peak, never above 2.5 eV
    fwhm = min(max(fwhm, f_lo), f_hi)
    comps: list[Component] = []
    skipped: list[str] = []
    lo, hi = (float(e.min()), float(e.max())) if e.size else (0.0, 0.0)
    for st in lib.states:
        centre = st.be_eV - shift_eV
        if not lo <= centre <= hi:
            skipped.append(f"{st.name} ({st.be_eV:g} eV) lies outside the fitted range ({lo + shift_eV:.1f}–{hi + shift_eV:.1f} eV)")
            continue
        height = max(float(np.interp(centre, e, y)), 0.0) if e.size else 0.0
        area = area_for_height(DEFAULT_SHAPE, fwhm, DEFAULT_MIX, max(height, 1e-9))
        comp = Component(
            f"c{len(comps) + 1}", st.name, centre, fwhm, DEFAULT_MIX, area, state=st.name, center_min=centre - w, center_max=centre + w,
            fwhm_min=f_lo, fwhm_max=f_hi,
        )
        if doublet is not None:
            comp = comp.apply_doublet(doublet)
            comp.area = area / (1.0 + comp.ratio) if comp.ratio > 0 else area  # the partner shares the height at the centre
        comps.append(comp)
    return Seeded(FitModel(comps), skipped, list(lib.notes), list(lib.warnings))


def centre_warnings(
    model: FitModel, line: str, rows: list[StateName], shift_eV: float, window_eV: float = SEED_WINDOW_EV,
    doublet: DoubletDefault | None = None,
) -> list[str]:  # fmt: skip
    """One amber sentence per named component of ``line`` centred more than ``window_eV`` from its library energy (calibrated axis;
    the main-peak energy :func:`library_match` gives)."""
    lib = {s.name.casefold(): s.be_eV for s in library_match(line, rows, doublet).states}
    out = []
    for c in model.components:
        be = lib.get((c.state or "").casefold())
        if be is None:
            continue
        d = c.center + shift_eV - be
        if abs(d) > abs(window_eV) + 1e-9:
            out.append(f"{c.name}: named {c.state} but centred {abs(d):.1f} eV away from its library energy ({be:g} eV)")
    return out


# ---------------------------------------------------------------------------------------------------------- one model for a series


def transfer_model(
    source: FitModel, source_shift_eV: float, e: np.ndarray, y: np.ndarray, target_shift_eV: float, window_eV: float = SEED_WINDOW_EV,
) -> FitModel:  # fmt: skip
    """"Apply this fit model to ticked samples" (2026-11-21, third round): the components of ``source`` (one sample's region) for the
    same region of another sample whose subtracted data are ``(e, y)``. Components, constraints (fixed values, links, doublet rules,
    shape) and names are copied; each centre keeps its CALIBRATED energy (stored centre = source centre + source shift − target shift)
    and a free centre is bounded to ± ``window_eV`` around it; the areas start scaled by the ratio of the target's integrated area to
    the source model's total area (the area ratios between components are kept as the start)."""
    w = abs(float(window_eV))
    if not (0 < w <= SEED_WINDOW_MAX_EV):
        raise ValueError(f"The window must be more than 0 and at most {SEED_WINDOW_MAX_EV:g} eV.")
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    total = sum(c.total_area for c in source.components)
    measured = float(np.trapezoid(np.clip(y, 0.0, None), e)) if e.size > 1 else 0.0
    scale = measured / total if total > 0 and measured > 0 else 1.0
    out = []
    for c in source.components:
        d = Component.from_dict(c.to_dict())
        d.center = c.center + source_shift_eV - target_shift_eV
        d.area = c.area * scale
        if d.center_ref is None and not d.fix_center:
            d.center_min, d.center_max = d.center - w, d.center + w
        else:
            d.center_min = d.center_max = None
        out.append(d)
    return FitModel(out)


__all__ = [
    "SEED_WINDOW_EV", "SEED_WINDOW_MAX_EV", "Seeded", "centre_warnings", "library_match", "library_rows", "seed_model",
    "transfer_model",
]  # fmt: skip
