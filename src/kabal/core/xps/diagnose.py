"""XPS "Diagnose residual" (round 1124 night; design in ``docs/xps_model_search_design.md`` section 1).

Advisory only: every candidate fix is fitted on a COPY of the current model; nothing here stores anything. The UI applies an option
only when the user presses Apply.

* :func:`residual_features`: where the weighted residual z = r / σ (σ = the counting noise of each point, the ±2σ band of the residual
  strip), smoothed over :data:`SMOOTH_POINTS` points, stays beyond ±:data:`RUN_SIGMA` over at least the minimum peak width; runs
  closer than :data:`MERGE_WIDTHS` × that width form one feature, whose shape is a positive bump (missing intensity), an excess, an S
  (position mismatch) or a W / M (width or line-shape mismatch).
* :func:`diagnose`: the candidate fixes (a: a library component, b: free FWHM, c: LA line shape, d: wider centre window, e: another
  background), each fitted weighted as Fit does, ranked by ΔBIC against the current model refitted from its own values. Options that
  fail, do not lower the BIC, or whose new / changed component is not significant or ends at a limit are left out (with the reason).
  Background options change the data, so they are never ranked by ΔBIC (listed after the model fixes).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from itertools import pairwise

import numpy as np

from kabal.core.xps.background import BackgroundSpec, moving_mean
from kabal.core.xps.doublets import DoubletDefault
from kabal.core.xps.fit import (
    Component,
    FitLimits,
    FitModel,
    FitResult,
    component_curve,
    component_line,
    components_at_limit,
    default_fwhm_bounds,
    envelope,
    fit_region,
)
from kabal.core.xps.line_match import element_of, match_library, same_line
from kabal.core.xps.lineshapes import LA_M_BOUNDS, area_for_height
from kabal.core.xps.states import StateName

#: a run: the smoothed weighted residual beyond ± this many σ
RUN_SIGMA = 2.0
#: points of the moving mean applied to z before the runs are looked for
SMOOTH_POINTS = 3
#: runs closer than this many minimum widths form one feature
MERGE_WIDTHS = 2.0
#: fix a: a library state is tried when its energy lies within ± this of a feature (eV)
LIBRARY_WINDOW_EV = 1.0
#: fix a: the new component's centre stays within ± this of its library energy (eV; the seed window)
ADD_CENTRE_WINDOW_EV = 0.3
#: fix d: the nearest component's centre may move within ± this of where it is (eV)
CENTRE_WIDEN_EV = 0.6
#: a component is "under" a feature when it gives at least this share of the model at the feature's centre
UNDER_SHARE = 0.2
#: options within this ΔBIC of the best are "equally supported by the data"
EQUAL_DBIC = 2.0
#: a run at least this many times higher (|z|) than every run of the other sign makes the feature a bump / an excess
DOMINANT_X = 2.5
#: an option is proposed only when it lowers the BIC by at least this much (positive evidence; ΔBIC ≈ 0 = no change)
MIN_GAIN_DBIC = 2.0
#: points of a mini residual preview
PREVIEW_POINTS = 120

FEATURE_WORDS = {
    "bump": "positive bump: the model misses intensity here",
    "excess": "negative dip: the model puts too much intensity here",
    "s_shape": "S shape: a position mismatch",
    "w_shape": "W / M shape: a width or line-shape mismatch",
}


@dataclass(frozen=True)
class Run:
    """A stretch where the smoothed z stays beyond ±2: its range (eV, as-measured axis), sign (+1 / −1) and largest |z|."""

    lo_eV: float
    hi_eV: float
    sign: int
    z_max: float
    at_eV: float


@dataclass(frozen=True)
class Feature:
    """A structured part of the residual: range and centre (as-measured axis), shape (:data:`FEATURE_WORDS`), largest |z|."""

    lo_eV: float
    hi_eV: float
    center_eV: float
    kind: str
    z_max: float
    signs: tuple[int, ...]

    def describe(self, shift_eV: float = 0.0) -> str:
        """``"286.4 eV (285.9–286.9 eV): positive bump: the model misses intensity here (up to 6.3σ)"`` on the axis shown."""
        return (f"{self.center_eV + shift_eV:.2f} eV ({self.lo_eV + shift_eV:.2f}–{self.hi_eV + shift_eV:.2f} eV): "
                f"{FEATURE_WORDS.get(self.kind, self.kind)} (up to {self.z_max:.1f}σ)")  # fmt: skip


@dataclass
class Option:
    """One candidate fix. ``kind`` = ``add`` / ``fwhm`` / ``la`` / ``centre`` / ``background``; ``affected`` = the ids of the new or
    changed components; ``rejected`` = why it is not proposed ("" = proposed); ``preview`` = ``(x, z)`` of its weighted residual."""

    kind: str
    label: str
    model: FitModel
    affected: list[str] = field(default_factory=list)
    background: BackgroundSpec | None = None
    result: FitResult | None = None
    bic: float = math.nan
    dbic: float | None = None
    chi2_red: float = math.nan
    abbe: float = math.nan
    cleared: bool = False
    equal: bool = False
    rejected: str = ""
    preview: tuple[list[float], list[float]] = field(default_factory=lambda: ([], []))
    sigma: np.ndarray | None = None
    #: the feature(s) this fix was made for: "structure gone" is judged there (a background option: every feature)
    targets: list[Feature] = field(default_factory=list)

    @property
    def proposed(self) -> bool:
        return not self.rejected


@dataclass
class AltData:
    """Fix e: the data under another background (``spec``): its points and σ (ascending, as-measured axis) and a label."""

    label: str
    spec: BackgroundSpec
    e: np.ndarray
    y: np.ndarray
    sigma: np.ndarray
    #: why this background cannot be computed ("" = it can): the option is then listed as left out with this reason
    error: str = ""


@dataclass
class Diagnosis:
    """What :func:`diagnose` found: the features, the proposed options (model fixes ranked by ΔBIC, then the background options),
    the options left out, the baseline (the current model refitted) and a message."""

    ok: bool
    message: str
    features: list[Feature] = field(default_factory=list)
    options: list[Option] = field(default_factory=list)
    left_out: list[Option] = field(default_factory=list)
    base: FitResult | None = None
    base_preview: tuple[list[float], list[float]] = field(default_factory=lambda: ([], []))
    model_digest: str = ""


# ------------------------------------------------------------------------------------------------------------- residual features


def _segments(mask: np.ndarray) -> list[tuple[int, int]]:
    """``[(first, last), ...]`` index ranges where ``mask`` is True."""
    out: list[tuple[int, int]] = []
    start = None
    for i, m in enumerate(mask):
        if m and start is None:
            start = i
        elif not m and start is not None:
            out.append((start, i - 1))
            start = None
    if start is not None:
        out.append((start, len(mask) - 1))
    return out


def structured_runs(e: np.ndarray, r: np.ndarray, sigma: np.ndarray, min_width_eV: float) -> list[Run]:
    """The runs of the smoothed z = r / σ beyond ±:data:`RUN_SIGMA` that span at least ``min_width_eV`` (``e`` ascending), by
    energy."""
    e = np.asarray(e, dtype=float)
    if e.size < SMOOTH_POINTS + 2:
        return []
    z = moving_mean(np.asarray(r, dtype=float) / np.asarray(sigma, dtype=float), SMOOTH_POINTS)
    step = float(np.median(np.diff(e))) if e.size > 1 else 0.0
    out = []
    for sign, mask in ((1, z > RUN_SIGMA), (-1, z < -RUN_SIGMA)):
        for a, b in _segments(mask):
            if e[b] - e[a] + step < min_width_eV - 1e-9:
                continue
            seg = np.abs(z[a : b + 1])
            k = a + int(np.argmax(seg))
            out.append(Run(float(e[a]), float(e[b]), sign, float(seg.max()), float(e[k])))
    return sorted(out, key=lambda q: q.lo_eV)


def residual_features(e: np.ndarray, r: np.ndarray, sigma: np.ndarray, min_width_eV: float) -> list[Feature]:
    """The structured parts of the residual (module doc), by energy."""
    runs = structured_runs(e, r, sigma, min_width_eV)
    groups: list[list[Run]] = []
    for q in runs:
        if groups and q.lo_eV - groups[-1][-1].hi_eV <= MERGE_WIDTHS * min_width_eV:
            groups[-1].append(q)
        else:
            groups.append([q])
    out = []
    for g in groups:
        signs = tuple(q.sign for q in g)
        # adjacent runs of the same sign (a dip split by one noisy point) count once
        merged: list[int] = []
        for s in signs:
            if not merged or merged[-1] != s:
                merged.append(s)
        lo, hi = g[0].lo_eV, g[-1].hi_eV
        top = max(g, key=lambda q: q.z_max)
        others = [q.z_max for q in g if q.sign != top.sign]
        if len(merged) == 1 or (others and top.z_max >= DOMINANT_X * max(others)):
            # one sign, or one run that dwarfs the others (the side dips of a broadened neighbour): a bump / an excess
            kind = "bump" if top.sign > 0 else "excess"
            centre = top.at_eV
        elif len(merged) == 2:
            kind = "s_shape"
            centre = 0.5 * (lo + hi)
        else:
            kind = "w_shape"
            middle = [q for q in g if q.sign == merged[1]]
            centre = max(middle, key=lambda q: q.z_max).at_eV if middle else 0.5 * (lo + hi)
        out.append(Feature(lo, hi, centre, kind, top.z_max, tuple(merged)))
    return out


def _cleared(e: np.ndarray, r: np.ndarray, sigma: np.ndarray, min_width_eV: float, features: list[Feature]) -> bool:
    """No run beyond ±2σ left over any of ``features`` (each widened by one minimum width)."""
    runs = structured_runs(e, r, sigma, min_width_eV)
    for f in features:
        lo, hi = f.lo_eV - min_width_eV, f.hi_eV + min_width_eV
        if any(q.hi_eV >= lo and q.lo_eV <= hi for q in runs):
            return False
    return True


def _preview(e: np.ndarray, r: np.ndarray, sigma: np.ndarray) -> tuple[list[float], list[float]]:
    """``(x, z)`` of the weighted residual, at most :data:`PREVIEW_POINTS` points (block means)."""
    z = np.asarray(r, dtype=float) / np.asarray(sigma, dtype=float)
    e = np.asarray(e, dtype=float)
    if e.size <= PREVIEW_POINTS:
        return e.tolist(), z.tolist()
    edges = np.linspace(0, e.size, PREVIEW_POINTS + 1).astype(int)
    xs = [float(e[a:b].mean()) for a, b in pairwise(edges) if b > a]
    zs = [float(z[a:b].mean()) for a, b in pairwise(edges) if b > a]
    return xs, zs


# ------------------------------------------------------------------------------------------------------------- candidate fixes


def under_feature(model: FitModel, f: Feature) -> list[str]:
    """The components that give at least :data:`UNDER_SHARE` of the model at the feature's centre, else the nearest one (by its
    peaks' centres)."""
    x = np.array([f.center_eV])
    total = float(envelope(model, x)[0])
    out = []
    if total > 0:
        out = [c.cid for c in model.components if float(component_curve(c, x)[0]) >= UNDER_SHARE * total]
    if not out and model.components:
        near = min(model.components, key=lambda c: min(abs(p[0] - f.center_eV) for p in c.peaks()))
        out = [near.cid]
    return out


def _anchor(model: FitModel, cid: str, attr: str) -> str:
    """The component whose value ``cid`` follows through ``attr`` (``fwhm_ref`` / ``center_ref``), or ``cid`` itself."""
    c = model.by_id(cid)
    ref = getattr(c, attr) if c is not None else None
    return ref if ref and model.by_id(ref) is not None else cid


def _copy(model: FitModel) -> FitModel:
    return FitModel([replace(c) for c in model.components])


def _names(model: FitModel, cids: list[str]) -> str:
    return ", ".join((model.by_id(c).state or model.by_id(c).name) for c in cids if model.by_id(c) is not None)  # type: ignore[union-attr]


def _fwhm_option(model: FitModel, cids: list[str]) -> Option:
    m = _copy(model)
    targets = sorted({_anchor(model, c, "fwhm_ref") for c in cids})
    for cid in targets:
        c = m.by_id(cid)
        c.fwhm_min = c.fwhm_max = None  # type: ignore[union-attr]
        c.fwhm_bounds_typed = False  # type: ignore[union-attr]
        c.fix_fwhm = False  # type: ignore[union-attr]
    return Option("fwhm", f"Free the FWHM of {_names(model, targets)} (the project's limits)", m, targets)


def _la_option(model: FitModel, cids: list[str]) -> Option:
    m = _copy(model)
    for cid in cids:
        c = m.by_id(cid)
        assert c is not None
        if c.shape != "la":
            c.la_alpha, c.la_beta = 1.0, 1.0
            c.la_m = float(min(max(0.6 * c.fwhm, LA_M_BOUNDS[0]), LA_M_BOUNDS[1]))
            c.fwhm = max(0.6 * c.fwhm, 0.1)
        c.shape = "la"
        c.fix_la_alpha = c.fix_la_beta = c.fix_la_m = False
        if c.fwhm_ref is None:
            c.fwhm_min = c.fwhm_max = None
            c.fix_fwhm = False
    return Option("la", f"LA (asymmetric) line shape for {_names(model, cids)}", m, list(cids))


def _centre_option(model: FitModel, f: Feature) -> Option | None:
    if not model.components:
        return None
    near = min(model.components, key=lambda c: min(abs(p[0] - f.center_eV) for p in c.peaks()))
    cid = _anchor(model, near.cid, "center_ref")
    m = _copy(model)
    c = m.by_id(cid)
    assert c is not None
    c.fix_center = False
    c.center_min, c.center_max = c.center - CENTRE_WIDEN_EV, c.center + CENTRE_WIDEN_EV
    return Option("centre", f"Let the centre of {_names(model, [cid])} move within ± {CENTRE_WIDEN_EV:g} eV", m, [cid])


def _add_options(
    model: FitModel, f: Feature, e: np.ndarray, r: np.ndarray, lines: list[str], rows: list[StateName], shift_eV: float,
    doublets: dict[str, DoubletDefault | None], elements: set[str] | None, region_line: str, limits: FitLimits,
) -> list[Option]:  # fmt: skip
    """Fix a: one option per library state of the region's lines (and the ticked elements) within ± :data:`LIBRARY_WINDOW_EV` of
    the feature that is not in the model yet."""
    out: list[Option] = []
    lo, hi = float(e[0]), float(e[-1])
    near = min(model.components, key=lambda c: abs(c.center - f.center_eV)) if model.components else None
    s = moving_mean(r, 5)
    for line in lines:
        el = element_of(line)
        if elements is not None and (el is None or el not in elements):
            continue
        d = doublets.get(line)
        lib = match_library(line, rows, *((d.splitting_eV, d.splitting_min, d.splitting_max) if d else (None, None, None)))
        for st in lib.states:
            centre = st.be_eV - shift_eV
            if abs(centre - f.center_eV) > LIBRARY_WINDOW_EV or not lo <= centre <= hi:
                continue
            if any((c.state or "").casefold() == st.name.casefold() and same_line(component_line(c, region_line), line)
                   for c in model.components):  # fmt: skip
                continue  # already in the model
            fw0 = near.fwhm if near is not None else 1.0
            f_lo, f_hi = default_fwhm_bounds(fw0, limits)
            fw = min(max(fw0, f_lo), f_hi)
            shape = near.shape if near is not None and near.shape in ("gl", "pv") else "gl"
            mix = near.mix if near is not None else 30.0
            height = max(float(np.interp(centre, e, s)), 1e-9)
            m = _copy(model)
            cid = m.next_id()
            comp = Component(
                cid, st.name, centre, fw, mix, area_for_height(shape, fw, mix, height), shape, state=st.name,
                center_min=centre - ADD_CENTRE_WINDOW_EV, center_max=centre + ADD_CENTRE_WINDOW_EV, fwhm_min=f_lo, fwhm_max=f_hi,
                line=None if same_line(line, region_line) else line,
            )  # fmt: skip
            if d is not None:
                comp = comp.apply_doublet(d)
                comp.area = comp.area / (1.0 + comp.ratio) if comp.ratio > 0 else comp.area
            m.components.append(comp)
            out.append(Option("add", f"Add {st.name} ({line}, {st.be_eV:g} eV)", m, [cid]))
    return out


# ------------------------------------------------------------------------------------------------------------- the diagnosis


def _sorted(e: np.ndarray, y: np.ndarray, sigma: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    s = np.asarray(sigma, dtype=float)
    keep = np.isfinite(e) & np.isfinite(y) & np.isfinite(s) & (s > 0)
    order = np.argsort(e[keep])
    return e[keep][order], y[keep][order], s[keep][order]


def _evaluate(opt: Option, e: np.ndarray, y: np.ndarray, sigma: np.ndarray, limits: FitLimits, min_w: float,
              features: list[Feature], base_bic: float | None) -> None:  # fmt: skip
    """Fit the option and fill its numbers; ``base_bic`` ``None`` = a background option (other data: no ΔBIC)."""
    res = fit_region(e, y, opt.model, limits=limits, sigma=sigma)
    opt.result = res
    opt.sigma = sigma
    if not res.ok:
        opt.rejected = f"the fit failed ({res.message})"
        return
    r = res.residuals
    opt.bic = float(res.metrics.get("bic", math.nan))
    opt.chi2_red = float(res.metrics.get("chi2_red", math.nan))
    opt.abbe = float(res.metrics.get("abbe", math.nan))
    opt.cleared = _cleared(res.e, r, sigma, min_w, features)
    opt.preview = _preview(res.e, r, sigma)
    if base_bic is not None:
        opt.dbic = opt.bic - base_bic
        if not (math.isfinite(opt.dbic) and opt.dbic <= -MIN_GAIN_DBIC):
            opt.rejected = f"no better than now (ΔBIC {opt.dbic:+.1f})"
            return
    weak = [c for c in opt.affected if c in res.not_significant]
    if weak:
        opt.rejected = f"{_names(res.model, weak)} not significant (area below 3σ)"
        return
    hits = components_at_limit(res.model, float(res.e[0]), float(res.e[-1]), limits)
    at = {c: hits[c] for c in opt.affected if c in hits}
    if at:
        opt.rejected = "; ".join(f"{_names(res.model, [c])} at a limit ({', '.join(v)})" for c, v in at.items())


def diagnose(
    e: np.ndarray, y: np.ndarray, sigma: np.ndarray, model: FitModel, *, region_line: str, lines: list[str] | None = None,
    rows: list[StateName] | None = None, doublets: dict[str, DoubletDefault | None] | None = None, elements: set[str] | None = None,
    shift_eV: float = 0.0, limits: FitLimits | None = None, alt_data: list[AltData] | None = None,
) -> Diagnosis:  # fmt: skip
    """Diagnose the residual of ``model`` (the current fit's components) on the subtracted points ``(e, y)`` with their σ (module
    doc). ``lines`` = the lines of the region (its own first), ``rows`` = the chemical-state library, ``doublets`` = the doublet-table
    row of each line, ``elements`` = the elements whose states fix a may add (``None`` = the elements already in the model),
    ``shift_eV`` = the calibration shift (library energies are calibrated), ``alt_data`` = the data under other backgrounds (fix e)."""
    lim = limits or FitLimits()
    min_w = lim.fwhm_min
    lines = list(lines or [region_line])
    rows = list(rows or [])
    doublets = dict(doublets or {})
    e, y, sigma = _sorted(e, y, sigma)
    if not model.components:
        return Diagnosis(False, "No components to diagnose: fit the region first.")
    base = fit_region(e, y, model, limits=lim, sigma=sigma)
    if not base.ok:
        return Diagnosis(False, f"The current model could not be refitted: {base.message}")
    r0 = base.residuals
    features = residual_features(base.e, r0, sigma, min_w)
    diag = Diagnosis(True, "", features, base=base, base_preview=_preview(base.e, r0, sigma), model_digest=model.digest())
    if not features:
        diag.message = (f"No structured residual: the residual never stays beyond ±{RUN_SIGMA:g}σ of the counting noise over "
                        f"{min_w:g} eV or more. Nothing to fix.")  # fmt: skip
        return diag
    if elements is None:
        elements = {el for c in base.model.components if (el := element_of(component_line(c, region_line)))}
    fitted = base.model
    options: list[Option] = []
    seen: dict[tuple[str, tuple[str, ...], str], Option] = {}

    def keep(opt: Option | None, f: Feature) -> None:
        if opt is None:
            return
        key = (opt.kind, tuple(sorted(opt.affected)), opt.label if opt.kind == "add" else "")
        if key in seen:  # the same fix for another feature: it targets both
            seen[key].targets.append(f)
            return
        opt.targets = [f]
        seen[key] = opt
        options.append(opt)

    for f in features:
        for opt in _add_options(fitted, f, base.e, r0, lines, rows, shift_eV, doublets, elements, region_line, lim):
            keep(opt, f)
        under = under_feature(fitted, f)
        keep(_fwhm_option(fitted, under), f)
        keep(_la_option(fitted, under), f)
        keep(_centre_option(fitted, f), f)
    for opt in options:
        _evaluate(opt, base.e, y, sigma, lim, min_w, opt.targets, float(base.metrics["bic"]))
    model_opts = sorted((o for o in options if o.proposed), key=lambda o: o.bic)
    if len(model_opts) >= 2:
        best = model_opts[0].bic
        group = [o for o in model_opts if o.bic - best < EQUAL_DBIC]
        if len(group) >= 2:
            for o in group:
                o.equal = True
    bg_opts: list[Option] = []
    base_chi = float(base.metrics.get("chi2_red", math.nan))
    for alt in alt_data or []:
        opt = Option("background", alt.label, _copy(fitted), [], background=alt.spec, targets=list(features))
        if alt.error:
            opt.rejected = f"the background cannot be computed ({alt.error})"
            bg_opts.append(opt)
            continue
        ae, ay, asig = _sorted(alt.e, alt.y, alt.sigma)
        _evaluate(opt, ae, ay, asig, lim, min_w, features, None)
        if opt.proposed and not (opt.chi2_red < base_chi):
            opt.rejected = f"χ²/dof not lower than now ({opt.chi2_red:.2f} vs {base_chi:.2f})"
        bg_opts.append(opt)
    diag.options = model_opts + [o for o in bg_opts if o.proposed]
    diag.left_out = [o for o in options if not o.proposed] + [o for o in bg_opts if not o.proposed]
    if not diag.options:
        diag.message = "No fix tried improves the fit enough to be proposed (see the options left out)."
    return diag


__all__ = [
    "CENTRE_WIDEN_EV", "EQUAL_DBIC", "FEATURE_WORDS", "LIBRARY_WINDOW_EV", "RUN_SIGMA", "AltData", "Diagnosis", "Feature", "Option", "Run",
    "diagnose", "residual_features", "structured_runs", "under_feature",
]  # fmt: skip
