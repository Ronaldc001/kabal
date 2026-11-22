"""XPS quantification (Phase 14d; design section 8): component fractions within a region, atomic % with the user's sensitivity factors.

* **Fractions by chemical state** (inside one region): the fitted total areas (both partners of a doublet) of the components that carry
  the same chemical-state name (``core/xps/states.py``) are added; share = that sum / the sum of every component of the region. A
  component without a name is its own group, labelled by the component name. The 1σ comes from the covariance of the fitted areas
  (delta method), so two strongly correlated components give a large uncertainty on each share, as they should.
* **Atomic %** (between the lines of one sample) only when the user has entered a relative sensitivity factor (RSF) for the line: the
  amount of a line is its area / RSF, and atomic % = amount / the sum over the lines that have an RSF. The area of a line is the
  integral of its data minus its background over the background range (independent of the fit). No RSF is ever assumed by the app
  (the user types each with its source); lines without one are left out and said so.
* A chemical state's atomic % = the line's atomic % × the state's share of that line (when the line has a current fit).
* **Mixed regions** (round 1122f): each component carries its line (``Component.line``, default the region's line). Shares are taken
  within each line, never across lines: the V 2p components of an O 1s window add up to 100 % of V 2p, the O 1s ones to 100 % of
  O 1s (:func:`state_shares` with ``line``; :func:`line_split` gives each line's part of the fitted total).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

import numpy as np

from kabal.core.xps.fit import Component, component_line


@dataclass(frozen=True)
class StateShare:
    """One chemical state of a region: its components, summed area and share (fraction 0–1) with 1σ (``None`` when not estimated).
    ``named`` False = a component without a chemical-state name (``state`` is then the component's name)."""

    state: str
    named: bool
    components: tuple[str, ...]
    area: float
    fraction: float
    sigma: float | None
    line: str = ""  # the line these components belong to (round 1122f); the shares add up to 1 within it

    def to_dict(self) -> dict:
        return {**asdict(self), "components": list(self.components)}


def lines_of(components: list[Component], region_line: str = "") -> list[str]:
    """The lines of a region's components, in order of first appearance (``region_line`` for a component without its own)."""
    out: list[str] = []
    for c in components:
        ln = component_line(c, region_line)
        if ln not in out:
            out.append(ln)
    return out


def on_line(components: list[Component], line: str, region_line: str = "") -> list[int]:
    """The indices of the components of ``line`` (lines compared without case and spaces)."""
    key = "".join(str(line or "").split()).casefold()
    return [i for i, c in enumerate(components) if "".join(component_line(c, region_line).split()).casefold() == key]


def line_split(components: list[Component], region_line: str = "") -> dict[str, float]:
    """``{line: fraction of the fitted total area}`` of a region's components (round 1122f): how a mixed window's measured area is
    shared between its lines in Quantify. Empty without a positive total."""
    total = float(sum(c.total_area for c in components))
    if not total > 0:
        return {}
    return {ln: float(sum(components[i].total_area for i in on_line(components, ln, region_line))) / total
            for ln in lines_of(components, region_line)}  # fmt: skip


def _area_cov(components: list[Component], area_cov: object, area_sigma: dict[str, float] | None) -> np.ndarray | None:
    """The covariance of the components' total areas: ``area_cov`` when it fits, else the diagonal of ``area_sigma``, else None."""
    cov = None
    if area_cov is not None:
        try:
            m = np.asarray(area_cov, dtype=float)
            cov = m if m.shape == (len(components), len(components)) and np.all(np.isfinite(m)) else None
        except (TypeError, ValueError):
            cov = None
    if cov is None and area_sigma:
        sd = [area_sigma.get(c.cid) for c in components]
        if all(s is not None and math.isfinite(s) for s in sd):
            cov = np.diag(np.square(np.asarray(sd, dtype=float)))
    return cov


def _state_groups(components: list[Component]) -> tuple[dict[str, list[int]], dict[str, bool]]:
    """``({label: component indices}, {label: named})``: the components grouped by chemical-state name (an unnamed component is its own
    group, labelled by its name)."""
    groups: dict[str, list[int]] = {}
    named: dict[str, bool] = {}
    for i, c in enumerate(components):
        label = c.state or c.name
        if label in groups and named[label] != bool(c.state):  # a component named like a chemical state: keep them apart
            label = f"{c.name} (no chemical state)"
        groups.setdefault(label, []).append(i)
        named[label] = bool(c.state)
    return groups, named


def state_shares(
    components: list[Component], area_cov: object = None, area_sigma: dict[str, float] | None = None, region_line: str = "",
    line: str | None = None,
) -> list[StateShare]:  # fmt: skip
    """The shares of each chemical state in one fitted region (order: first appearance in the component list).

    ``area_cov`` = covariance of the components' total areas (``FitResult.area_cov``); without it, the per-component 1σ of
    ``area_sigma`` (``{cid: σ of the total area}``) is used as if the areas were independent; without either, no 1σ.

    Round 1122f: the shares are taken within each line of the region (``region_line`` = the line of a component without its own);
    ``line`` = only that line's states, else every line's (each adding up to 1 within its line)."""
    if not components:
        return []
    cov_all = _area_cov(components, area_cov, area_sigma)
    lines = [line] if line is not None else lines_of(components, region_line)
    out: list[StateShare] = []
    for ln in lines:
        idx = on_line(components, ln, region_line)
        if not idx:
            continue
        sub = [components[i] for i in idx]
        cov = None if cov_all is None else cov_all[np.ix_(idx, idx)]
        out.extend(replace(s, line=component_line(sub[0], region_line)) for s in _shares_one_line(sub, cov))
    return out


def _shares_one_line(components: list[Component], cov: np.ndarray | None) -> list[StateShare]:
    """:func:`state_shares` of components that all belong to one line."""
    areas = np.array([c.total_area for c in components], dtype=float)
    total = float(areas.sum())
    if not components or not total > 0:
        return []
    groups, named = _state_groups(components)
    out = []
    for label, idx in groups.items():
        s = float(areas[idx].sum())
        frac = s / total
        sigma = None
        if cov is not None:
            grad = np.full(len(components), -s / total**2)
            grad[idx] += 1.0 / total
            sigma = math.sqrt(max(float(grad @ cov @ grad), 0.0))
        out.append(StateShare(label, named[label], tuple(components[i].name for i in idx), s, frac, sigma))
    return out


@dataclass(frozen=True)
class StateRatio:
    """One chemical state of a region relative to a reference (2026-11-21): its summed area ÷ the reference area, with 1σ (None when not
    estimated)."""

    state: str
    named: bool
    value: float
    sigma: float | None


def state_ratios(
    components: list[Component], reference: str | float, area_cov: object = None, area_sigma: dict[str, float] | None = None,
    region_line: str = "", line: str | None = None,
) -> list[StateRatio]:
    """Each chemical state's summed area ÷ a reference area (XPS Compare "Relative to a component or line", 2026-11-21).

    ``reference`` = a chemical-state label of the same region (its summed area; the 1σ then takes the covariance of both sums, delta
    method; the reference itself is 1 ± 0), or a number (the area of another line, taken without uncertainty: only the fitted area's
    1σ is propagated). Empty when the reference state is missing or the reference area is not positive. ``line`` (round 1122f) = only
    the components of that line (``region_line`` for a component without its own)."""
    if not components:
        return []
    cov = _area_cov(components, area_cov, area_sigma)
    if line is not None:
        idx = on_line(components, line, region_line)
        components = [components[i] for i in idx]
        cov = None if cov is None else cov[np.ix_(idx, idx)]
        if not components:
            return []
    areas = np.array([c.total_area for c in components], dtype=float)
    groups, named = _state_groups(components)
    if isinstance(reference, str):
        ref_idx = groups.get(reference)
        if not ref_idx:
            return []
        ref = float(areas[ref_idx].sum())
    else:
        ref_idx, ref = [], float(reference)
    if not (math.isfinite(ref) and ref > 0):
        return []
    out = []
    for label, idx in groups.items():
        s = float(areas[idx].sum())
        sigma = None
        if label == reference:
            value, sigma = 1.0, 0.0
        else:
            value = s / ref
            if cov is not None:
                grad = np.zeros(len(components))
                grad[idx] += 1.0 / ref
                grad[ref_idx] -= s / ref**2
                sigma = math.sqrt(max(float(grad @ cov @ grad), 0.0))
        out.append(StateRatio(label, named[label], value, sigma))
    return out


def integrated_area(e: np.ndarray, y: np.ndarray) -> float:
    """Trapezoid integral of ``y`` over ``e`` (any order), in c/s·eV for c/s data."""
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    keep = np.isfinite(e) & np.isfinite(y)
    order = np.argsort(e[keep])
    e, y = e[keep][order], y[keep][order]
    if e.size < 2:
        return float("nan")
    return float(np.sum(0.5 * (y[1:] + y[:-1]) * np.diff(e)))


@dataclass(frozen=True)
class SensitivityFactor:
    """A relative sensitivity factor the user entered for a line (``S 2p``), with where it comes from."""

    line: str
    rsf: float
    source: str

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: object) -> SensitivityFactor | None:
        if not isinstance(d, dict):
            return None
        try:
            return cls(str(d["line"]), float(d["rsf"]), str(d.get("source") or ""))
        except (KeyError, TypeError, ValueError):
            return None


def validate_sensitivity_factors(rows: list[SensitivityFactor]) -> str | None:
    """Why the RSF table cannot be saved, or ``None``: a line name, a positive finite RSF and a source for each row; lines unique."""
    seen: set[str] = set()
    for r in rows:
        line = " ".join(r.line.split())
        if not line:
            return "Each sensitivity factor needs its line (e.g. S 2p)."
        if not (math.isfinite(r.rsf) and r.rsf > 0):
            return f"{line}: the sensitivity factor must be a positive number."
        if not r.source.strip():
            return f"{line}: say where the sensitivity factor comes from (Source)."
        if line.casefold() in seen:
            return f"{line} is in the table twice."
        seen.add(line.casefold())
    return None


def atomic_percent(amounts: dict[str, tuple[float, float]]) -> dict[str, float]:
    """``{line: (area, rsf)}`` → ``{line: atomic %}`` = (area / rsf) / Σ(area / rsf) × 100, over the lines given (all must have a
    positive area and RSF; others should be left out by the caller). Empty when nothing is left."""
    amt = {k: a / r for k, (a, r) in amounts.items() if math.isfinite(a) and a > 0 and math.isfinite(r) and r > 0}
    total = sum(amt.values())
    return {k: 100.0 * v / total for k, v in amt.items()} if total > 0 else {}


__all__ = [
    "SensitivityFactor",
    "StateShare",
    "atomic_percent",
    "integrated_area",
    "line_split",
    "lines_of",
    "on_line",
    "state_shares",
    "validate_sensitivity_factors",
]
