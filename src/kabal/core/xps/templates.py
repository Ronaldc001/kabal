"""XPS fit templates and parsimonious fitting (round 1122c, part 3).

A **fit template** stores how one region was fitted, by chemical-state NAME so it can be used on other samples: the line, the states
(in order), the doublet settings, each state's line shape and constraints (centre window, FWHM bounds, FWHM lock, links by state
name, one shared FWHM) and the source's calibrated centre of each state (used only when the library has no energy for it). It is
saved in the project (``app_meta`` key ``xps_fit_templates``, like the doublet table and the chemical-state library).

**Apply template** (:func:`build_model` then :func:`fit_parsimonious`): every state is seeded in each sample at its library energy
(calibrated axis, so stored centre = energy − the sample's shift), within its window, the FWHM bounds measured on that sample's main
peak unless the user typed them, then fitted. With **Remove non-significant components and refit** the least significant component
(area below ``SIGNIFICANCE_SIGMA`` × its own σ, the existing rule) is dropped and the rest refitted, and so on; when every component
is significant, a component whose removal lowers the BIC is dropped too (ΔBIC < 0, the "Detect peaks" rule). Each dropped state is
reported as **not detected** with the upper bound of its area from the last constrained fit that held it: area + 2σ (area ≥ 0). The
last component is never dropped (it stays, flagged if not significant), so a fitted region keeps a model.

**Links** (round 1122c, follow-up): a state's centre may be free within its window, **locked** (the source's calibrated value, the
same on every sample) or **linked** to another state with a fixed offset ΔBE (``P2S7 4-`` = ``PS4 3-`` + 1.30 eV; for a doublet the
link is on the main peak, the partner follows through the splitting); its area may be ``k`` × another state's area (a doublet's own
partner ratio is untouched); its FWHM may equal another state's or be shared by the region. Every link is stored by state NAME.
When the anchor state is missing from a sample, or is dropped as not significant, the dependent falls back to its library energy ±
its window (:data:`FALLBACK_WINDOW_EV` when the template has none) and the notes say so. Parsimony never drops an anchor while one of
its dependents is still not significant: the dependents are judged first; when an anchor goes, its dependents are refitted unlinked.

**Mixed regions** (round 1122f): each state keeps its component's line (``TemplateState.line``, ``None`` = the template's line) and
its singlet / doublet override; the doublet settings are stored per line (``FitTemplate.doublets``), and on apply each state takes
its library energy from ITS line's entries (``library_by_line``).
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, fields, replace

import numpy as np

from kabal.core.xps.doublets import DoubletDefault
from kabal.core.xps.fit import (
    DEFAULT_MIX,
    DEFAULT_SHAPE,
    SIGNIFICANCE_SIGMA,
    Component,
    FitLimits,
    FitModel,
    FitResult,
    component_label,
    component_line,
    components_at_limit,
    default_fwhm_bounds,
    fit_region,
    link_dependents,
    measured_peak_fwhm,
    share_fwhm,
    shared_fwhm_anchor,
)
from kabal.core.xps.line_match import line_base
from kabal.core.xps.lineshapes import LA_DEFAULTS, area_for_height

TEMPLATE_NAME_MAX_LEN = 60
#: the fwhm_link value meaning "one FWHM shared by every component of the region"
SHARED = "__shared__"
#: upper bound of a not-detected state's area: area + this many σ (user's example, round 1122c)
BOUND_SIGMA = 2.0
#: at most this many components are dropped from one region (a guard; a template has a handful of states)
MAX_DROPS = 20
#: the window (± eV) of a linked state that falls back to its library energy when the template stored none (the Seed default)
FALLBACK_WINDOW_EV = 0.3


class TemplateError(ValueError):
    """A template that cannot be made or used (message for the user)."""


@dataclass
class TemplateState:
    """One state of a template: its name and how its component is made."""

    name: str
    be_eV: float | None = None  # the source's calibrated centre: used only when the library has no energy for this state
    shape: str = DEFAULT_SHAPE
    mix: float = DEFAULT_MIX
    fix_mix: bool = True
    la_alpha: float = LA_DEFAULTS[0]
    la_beta: float = LA_DEFAULTS[1]
    la_m: float = LA_DEFAULTS[2]
    fix_la_alpha: bool = False
    fix_la_beta: bool = False
    fix_la_m: bool = False
    window_eV: float | None = None  # centre within ± this of its energy (None = anywhere); a linked state's fallback window
    fix_center: bool = False  # locked: the centre is the source's calibrated value (be_eV) on every sample
    fwhm_min: float | None = None
    fwhm_max: float | None = None
    fwhm_typed: bool = False  # False: the bounds are measured on each sample's main peak
    fix_fwhm: bool = False
    fwhm_link: str | None = None  # another state's name, or SHARED
    center_link: str | None = None
    center_offset: float = 0.0
    area_link: str | None = None
    area_ratio: float = 1.0
    doublet: bool = False
    line: str | None = None  # round 1122f: the state's line when it is not the template's (a V 2p doublet in an O 1s window)
    peak_kind: str | None = None  # round 1122f: the component's singlet / doublet override

    @classmethod
    def from_dict(cls, d: dict) -> TemplateState:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class FitTemplate:
    """A saved fit template (see the module doc). ``doublet`` = the doublet settings of the source's doublets (``DoubletDefault``
    fields), ``None`` for a singlet line."""

    name: str
    line: str
    states: list[TemplateState] = field(default_factory=list)
    doublet: dict | None = None
    pass_energy_eV: float | None = None
    source: str = ""
    created: str = ""
    #: round 1122f: the doublet settings of each OTHER line of a mixed region (``{line: DoubletDefault fields}``)
    doublets: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    def state_line(self, st: TemplateState) -> str:
        """The line of one state: its own, else the template's."""
        return " ".join(str(st.line or "").split()) or self.line

    def doublet_of(self, line: str) -> DoubletDefault | None:
        """The stored doublet settings of ``line`` (the template's own line: :attr:`doublet`)."""
        if line_base(line) == line_base(self.line):
            return DoubletDefault.from_dict(self.doublet) if self.doublet else None
        d = next((v for k, v in self.doublets.items() if line_base(k) == line_base(line)), None)
        return DoubletDefault.from_dict(d) if isinstance(d, dict) else None

    @property
    def lines(self) -> list[str]:
        """The template's lines: its own first, then the other lines of its states."""
        out = [self.line]
        for st in self.states:
            ln = self.state_line(st)
            if line_base(ln) not in {line_base(x) for x in out}:
                out.append(ln)
        return out

    @classmethod
    def from_dict(cls, d: object) -> FitTemplate | None:
        if not isinstance(d, dict) or not isinstance(d.get("name"), str) or not isinstance(d.get("line"), str):
            return None
        try:
            states = [TemplateState.from_dict(s) for s in d.get("states") or [] if isinstance(s, dict)]
            pe = d.get("pass_energy_eV")
            dbls = d.get("doublets") if isinstance(d.get("doublets"), dict) else {}
            return cls(d["name"], d["line"], states, d.get("doublet") if isinstance(d.get("doublet"), dict) else None,
                       None if pe is None else float(pe), str(d.get("source") or ""), str(d.get("created") or ""),
                       {str(k): v for k, v in dbls.items() if isinstance(v, dict)})  # fmt: skip
        except (TypeError, ValueError):
            return None

    @property
    def state_names(self) -> list[str]:
        return [s.name for s in self.states]


def clean_template_name(text: object) -> str:
    return " ".join(str(text or "").split())


def validate_template_name(name: str, taken: list[str]) -> str | None:
    """Why ``name`` cannot be used for a new template, or ``None``."""
    n = clean_template_name(name)
    if not n:
        return "Give the template a name (e.g. P 2p, 4 states)."
    if len(n) > TEMPLATE_NAME_MAX_LEN:
        return f"The template name is too long (at most {TEMPLATE_NAME_MAX_LEN} characters)."
    if n.casefold() in {t.casefold() for t in taken}:
        return f"A template called '{n}' exists already: choose another name."
    return None


# ---------------------------------------------------------------------------------------------------------------- model -> template


def template_from_model(
    name: str, line: str, model: FitModel, shift_eV: float, pass_energy_eV: float | None = None, source: str = "", created: str = "",
) -> FitTemplate:  # fmt: skip
    """The template of one region's model. Every component must carry a chemical-state name (a template works by name), each name
    once. ``shift_eV`` = the calibration shift of the source (stored centre + shift = calibrated energy)."""
    comps = model.components
    if not comps:
        raise TemplateError("The region has no components to save: fit it first.")
    unnamed = [c.name for c in comps if not c.state]
    if unnamed:
        raise TemplateError("Give every component a chemical-state name first (a template works by name): " + ", ".join(unnamed) + ".")
    seen: set[str] = set()
    for c in comps:
        if c.state.casefold() in seen:  # type: ignore[union-attr]
            raise TemplateError(f"Two components are named {c.state}: a template needs each state once.")
        seen.add(c.state.casefold())  # type: ignore[union-attr]
    state_of = {c.cid: c.state for c in comps}
    shared = shared_fwhm_anchor(model) is not None
    states = []
    for c in comps:
        window = None  # kept for a linked / locked centre too: the window it falls back to without its anchor
        if c.center_min is not None and c.center_max is not None:
            window = round((c.center_max - c.center_min) / 2.0, 6)
        states.append(TemplateState(
            name=c.state or c.name, be_eV=round(c.center + shift_eV, 6), shape=c.shape, mix=c.mix, fix_mix=c.fix_mix,
            la_alpha=c.la_alpha, la_beta=c.la_beta, la_m=c.la_m, fix_la_alpha=c.fix_la_alpha, fix_la_beta=c.fix_la_beta,
            fix_la_m=c.fix_la_m, window_eV=window, fwhm_min=c.fwhm_min if c.fwhm_bounds_typed else None,
            fwhm_max=c.fwhm_max if c.fwhm_bounds_typed else None, fwhm_typed=c.fwhm_bounds_typed, fix_fwhm=c.fix_fwhm,
            fix_center=bool(c.fix_center and c.center_ref is None),
            fwhm_link=SHARED if shared else state_of.get(c.fwhm_ref or ""), center_link=state_of.get(c.center_ref or ""),
            center_offset=c.center_offset, area_link=state_of.get(c.area_ref or ""), area_ratio=c.area_ratio, doublet=c.doublet,
            line=None if line_base(component_line(c, line)) == line_base(line) else line_base(component_line(c, line)),
            peak_kind=c.peak_kind,
        ))  # fmt: skip

    def doublet_dict(ln: str) -> dict | None:
        dbl = next((c for c in comps if c.doublet and line_base(component_line(c, line)) == line_base(ln)), None)
        if dbl is None:
            return None
        return {
            "line": line_base(ln), "splitting_eV": dbl.splitting, "splitting_min": dbl.splitting_min, "splitting_max": dbl.splitting_max,
            "ratio": dbl.ratio, "fwhm_policy": "separate" if dbl.fwhm_ratio_max > 1.0 else "shared",
            "fwhm_ratio_max": max(dbl.fwhm_ratio_max, 1.0), "source": dbl.splitting_source or "",
        }  # fmt: skip

    others = sorted({st.line for st in states if st.line})
    doublets = {ln: d for ln in others if (d := doublet_dict(ln)) is not None}
    return FitTemplate(clean_template_name(name), line_base(line), states, doublet_dict(line), pass_energy_eV, source, created,
                       doublets)  # fmt: skip


# ---------------------------------------------------------------------------------------------------------------- template -> model


def build_model(
    template: FitTemplate, e: np.ndarray, y: np.ndarray, shift_eV: float, library_be: dict[str, float],
    limits: FitLimits | None = None, library_by_line: dict[str, dict[str, float]] | None = None,
    measured_eV: tuple[float, float] | None = None, left_out: list[dict] | None = None,
) -> tuple[FitModel, list[str]]:  # fmt: skip
    """The template's components for one sample's region: subtracted data ``(e, y)`` (as-measured axis), the sample's calibration
    shift, and ``library_be`` = ``{state name (casefold): library main-peak energy (calibrated)}`` of the region's line. Returns the
    model and notes (a state seeded from the template's own energy, a state outside the data, a link to a state left out).
    ``library_by_line`` (round 1122f) = the same for the template's other lines (``{line: {name: energy}}``).

    Round 1122g (B f): no state is left out silently. ``measured_eV`` = the as-measured range of the region's raw data; ``left_out``
    (when given) receives one ``{"state", "line", "kind", "reason"}`` per state that is not seeded, or seeded without its link:
    ``kind`` = ``not_measured`` (outside the measured BE range: a gap, never "not detected"), ``outside_range`` (measured, but outside the
    fit / background range), ``no_energy`` (no library or template energy) or ``anchor_missing`` (seeded at its library energy, its
    anchor is not in this fit)."""
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    if not template.states:
        raise TemplateError(f"The template '{template.name}' has no states.")
    measured = measured_peak_fwhm(e, y, limits)
    auto_lo, auto_hi = default_fwhm_bounds(measured, limits)
    lo, hi = (float(e.min()), float(e.max())) if e.size else (0.0, 0.0)
    m_lo, m_hi = (min(measured_eV), max(measured_eV)) if measured_eV is not None else (lo, hi)
    by_line = {line_base(k): v for k, v in (library_by_line or {}).items()}
    out: list[dict] = left_out if left_out is not None else []

    def leave(st: TemplateState, line: str, kind: str, reason: str) -> None:
        out.append({"state": st.name, "line": line, "kind": kind, "reason": reason})

    notes: list[str] = []
    comps: list[Component] = []
    cid_of: dict[str, str] = {}
    for st in template.states:
        st_line = template.state_line(st)
        own = line_base(st_line) == line_base(template.line)
        dbl = template.doublet_of(st_line)
        be = (library_be if own else by_line.get(line_base(st_line), {})).get(st.name.casefold())
        if be is None:
            if st.be_eV is None:
                notes.append(f"{st.name}: no library energy for {st_line} and none in the template; left out")
                leave(st, st_line, "no_energy", f"no library energy for {st_line} and none in the template")
                continue
            be = float(st.be_eV)
            notes.append(f"{st.name}: not in the library for {st_line}; the template's energy {be:g} eV is used")
        locked = bool(st.fix_center and not st.center_link and st.be_eV is not None)
        if locked:
            be = float(st.be_eV)  # type: ignore[arg-type]  # a locked centre keeps the source's calibrated value
        centre = be - shift_eV
        if not m_lo <= centre <= m_hi:
            reason = f"outside the measured BE range ({m_lo + shift_eV:.1f}–{m_hi + shift_eV:.1f} eV): not measured"
            notes.append(f"{st.name} ({be:g} eV): {reason}; left out")
            leave(st, st_line, "not_measured", reason)
            continue
        if not lo <= centre <= hi:
            reason = f"outside the fit/background range {lo + shift_eV:.1f}–{hi + shift_eV:.1f} eV"
            notes.append(f"{st.name} ({be:g} eV) lies {reason}; left out")
            leave(st, st_line, "outside_range", reason)
            continue
        f_lo, f_hi = (st.fwhm_min, st.fwhm_max) if st.fwhm_typed else (auto_lo, auto_hi)
        fwhm = min(max(measured, f_lo or measured), f_hi or measured)
        height = max(float(np.interp(centre, e, y)), 0.0) if e.size else 0.0
        area = area_for_height(st.shape if st.shape != "la" else DEFAULT_SHAPE, fwhm, st.mix, max(height, 1e-9))
        w = st.window_eV
        comp = Component(
            f"c{len(comps) + 1}", st.name, centre, fwhm, st.mix, area, shape=st.shape, fix_mix=st.fix_mix, fix_fwhm=st.fix_fwhm,
            state=st.name, center_min=None if w is None else centre - w, center_max=None if w is None else centre + w, fix_center=locked,
            la_alpha=st.la_alpha, la_beta=st.la_beta, la_m=st.la_m, fix_la_alpha=st.fix_la_alpha, fix_la_beta=st.fix_la_beta,
            fix_la_m=st.fix_la_m, fwhm_min=f_lo, fwhm_max=f_hi, fwhm_bounds_typed=st.fwhm_typed,
            line=None if own else st_line, peak_kind=st.peak_kind,
        )  # fmt: skip
        if st.doublet and dbl is not None:
            comp = comp.apply_doublet(dbl)
            if dbl.source:
                comp = replace(comp, splitting_source=dbl.source)
            comp.area = area / (1.0 + comp.ratio) if comp.ratio > 0 else area
        cid_of[st.name.casefold()] = comp.cid
        comps.append(comp)
    by_state = {st.name.casefold(): st for st in template.states}
    shared = any(st.fwhm_link == SHARED for st in template.states)
    for c in comps:
        st = by_state[(c.state or "").casefold()]
        if st.center_link:
            ref = cid_of.get(st.center_link.casefold())
            w = st.window_eV if st.window_eV is not None else FALLBACK_WINDOW_EV
            if c.center_min is None or c.center_max is None:  # the fallback window around its library energy
                c.center_min, c.center_max = c.center - w, c.center + w
            if ref is None:
                notes.append(f"{st.name}: its anchor {st.center_link} is not in this fit, so it is placed at its library energy "
                             f"{c.center + shift_eV:.2f} eV ± {w:g} eV instead of {st.center_link} {st.center_offset:+.2f} eV")  # fmt: skip
                leave(st, template.state_line(st), "anchor_missing",
                      f"anchor missing: {st.center_link} is not in this fit (seeded at its library energy, not linked)")
            else:
                c.center_ref, c.center_offset = ref, st.center_offset
                c.center = next(x for x in comps if x.cid == ref).center + st.center_offset
        if st.area_link:
            ref = cid_of.get(st.area_link.casefold())
            if ref is None:
                notes.append(f"{st.name}: its area followed {st.area_link}, which is left out; the area is free")
            else:
                c.area_ref, c.area_ratio = ref, st.area_ratio
                c.area = next(x for x in comps if x.cid == ref).area * st.area_ratio
        if st.fwhm_link and st.fwhm_link != SHARED:
            ref = cid_of.get(st.fwhm_link.casefold())
            if ref is None:
                notes.append(f"{st.name}: its FWHM followed {st.fwhm_link}, which is left out; the FWHM is free")
            else:
                c.fwhm_ref = ref
    model = FitModel(comps)
    if shared and len(comps) > 1:
        model = share_fwhm(model)
    return model, notes


# ---------------------------------------------------------------------------------------------------------------- parsimony


@dataclass
class DroppedState:
    """A state removed by the parsimony rule: its last fitted total area ± 1σ, the upper bound (area + 2σ) and why."""

    name: str
    area: float
    sigma: float | None
    bound: float
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TemplateFit:
    """The final fit, the states dropped (in the order dropped) and the components at a limit (``{name: ["FWHM max", ...]}``)."""

    result: FitResult
    dropped: list[DroppedState] = field(default_factory=list)
    at_limit: dict[str, list[str]] = field(default_factory=dict)
    first: FitResult | None = None
    notes: list[str] = field(default_factory=list)  # e.g. an anchor dropped: its dependents refitted unlinked


def total_area_sigma(res: FitResult, c: Component) -> float | None:
    """1σ of a component's TOTAL area (both partners of a doublet) from a fit, or ``None``."""
    s = res.sigma.get(f"{c.cid}.area")
    if s is None or not math.isfinite(s):
        return None
    return s * ((1.0 + c.ratio) if c.doublet else 1.0)


def remove_component(model: FitModel, cid: str) -> FitModel:
    """``model`` without component ``cid``; components linked to it take its current value as their own (a FWHM group moves to its
    next member, which becomes free). A centre that followed it goes back to the middle of its own window (its library energy, set
    by :func:`build_model`), free within it; without a window it keeps its current position, free."""
    gone = model.by_id(cid)
    if gone is None:
        return model
    out: list[Component] = []
    new_anchor: str | None = None
    for c in model.components:
        if c.cid == cid:
            continue
        d = replace(c)
        if d.fwhm_ref == cid:
            if new_anchor is None:
                new_anchor, d.fwhm_ref, d.fwhm = d.cid, None, gone.fwhm
            else:
                d.fwhm_ref = new_anchor
        if d.center_ref == cid:
            if d.center_min is not None and d.center_max is not None:
                d.center_ref, d.center = None, (d.center_min + d.center_max) / 2.0
            else:
                d.center_ref, d.center = None, gone.center + d.center_offset
        if d.area_ref == cid:
            d.area_ref, d.area = None, gone.area * d.area_ratio
        out.append(d)
    return FitModel(out)


def _significance(res: FitResult, c: Component) -> float:
    s = total_area_sigma(res, c)
    return c.total_area / s if s and s > 0 else math.inf


def _unlink_notes(model: FitModel, gone: Component) -> list[str]:
    """What happens to the components linked to ``gone`` when it is dropped (for the report)."""
    out = []
    for d in link_dependents(model, gone.cid):
        what = []
        if d.center_ref == gone.cid:
            if d.center_min is not None and d.center_max is not None:
                what.append(f"its centre is refitted at its library energy ± {(d.center_max - d.center_min) / 2:g} eV "
                            f"instead of {component_label(gone)} {d.center_offset:+.2f} eV")  # fmt: skip
            else:
                what.append(f"its centre is refitted free instead of {component_label(gone)} {d.center_offset:+.2f} eV")
        if d.area_ref == gone.cid:
            what.append(f"its area is free instead of ×{d.area_ratio:g} {component_label(gone)}")
        if d.fwhm_ref == gone.cid:
            what.append("its FWHM is free")
        out.append(f"{component_label(gone)} was dropped, so {component_label(d)} is unlinked: " + "; ".join(what))
    return out


def fit_parsimonious(
    e: np.ndarray, y: np.ndarray, model: FitModel, limits: FitLimits | None = None, sigma: np.ndarray | None = None,
    prune: bool = True,
) -> TemplateFit:  # fmt: skip
    """Fit ``model``; with ``prune``, drop the least significant component and refit until every component is significant, then drop
    any component whose removal lowers the BIC (see the module doc). The first fit is kept in ``first``."""
    res = fit_region(e, y, model, limits=limits, sigma=sigma)
    out = TemplateFit(res, first=res)
    if not res.ok:
        return out
    while prune and len(res.model.components) > 1 and len(out.dropped) < MAX_DROPS:
        comps = res.model.components
        weak = [c for c in comps if c.cid in res.not_significant]
        victim: Component | None = None
        reason = ""
        trial: FitResult | None = None
        weak_ids = {c.cid for c in weak}
        # never drop an anchor while one of its dependents is still not significant: the dependents are judged first
        weak = [c for c in weak if not any(d.cid in weak_ids for d in link_dependents(res.model, c.cid))]
        if weak:
            victim = min(weak, key=lambda c: _significance(res, c))
            s = total_area_sigma(res, victim)
            reason = (f"not significant (area {victim.total_area:.0f} < {SIGNIFICANCE_SIGMA:g}σ = {SIGNIFICANCE_SIGMA * s:.0f})"
                      if s is not None else "not significant")  # fmt: skip
        else:
            base = res.metrics.get("bic", math.inf)
            best_d = 0.0
            for c in comps:
                r2 = fit_region(e, y, remove_component(res.model, c.cid), limits=limits, sigma=sigma)
                d = r2.metrics.get("bic", math.inf) - base if r2.ok else math.inf
                if d < best_d:
                    best_d, victim, trial = d, c, r2
            if victim is None:
                break
            reason = f"the BIC is lower without it (ΔBIC {best_d:.1f})"
        s = total_area_sigma(res, victim)
        area = max(victim.total_area, 0.0)
        out.dropped.append(DroppedState(victim.state or victim.name, victim.total_area, s, area + BOUND_SIGMA * (s or 0.0), reason))
        out.notes.extend(_unlink_notes(res.model, victim))
        nxt = trial if trial is not None else fit_region(e, y, remove_component(res.model, victim.cid), limits=limits, sigma=sigma)
        if not nxt.ok:
            out.result = nxt
            return out
        res = nxt
    out.result = res
    lo, hi = (float(np.min(res.e)), float(np.max(res.e))) if res.e.size else (0.0, 0.0)
    names = {c.cid: c.state or c.name for c in res.model.components}
    out.at_limit = {names[cid]: hits for cid, hits in components_at_limit(res.model, lo, hi, limits).items()}
    return out


__all__ = [
    "BOUND_SIGMA",
    "FALLBACK_WINDOW_EV",
    "SHARED",
    "TEMPLATE_NAME_MAX_LEN",
    "DroppedState",
    "FitTemplate",
    "TemplateError",
    "TemplateFit",
    "TemplateState",
    "build_model",
    "clean_template_name",
    "fit_parsimonious",
    "remove_component",
    "template_from_model",
    "total_area_sigma",
    "validate_template_name",
]
