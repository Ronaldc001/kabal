"""XPS peak fitting (Phase 14c; design section 7): components, doublets, links, fit quality.

Own layer on ``scipy.optimize.least_squares`` (design 7.5, option A; no new dependency). Everything works on the background-subtracted
data of one region inside the background range, on the AS-MEASURED axis (a calibration moves the components with the data, as it
moves the background range).

* A **component** is one peak (GL(m) or pseudo-Voigt, ``core/xps/lineshapes.py``) with centre, FWHM, % Lorentzian (``mix``) and
  area. Each of them may be free, fixed, or **linked** to another component: centre = other centre + a fixed offset; FWHM = other
  FWHM; area = other area × a fixed ratio.
* A **doublet** component owns both spin-orbit partners: the high-BE partner (2p1/2) sits at centre + splitting with area = ratio ×
  area (2 : 1 → 0.5), the same shape, and an FWHM = FWHM × ``fwhm_ratio``. The splitting is fixed, or fitted inside its bounds
  (V 2p, Ti 2p); ``fwhm_ratio`` is 1 (shared FWHM) or fitted in [1, ``fwhm_ratio_max``] (separate policy: the broader Ti 2p1/2).
  The defaults come from the project's doublet table (``core/xps/doublets.py``).
* **Quality** (design 7.4): residuals, R², the RMS residual next to the noise of the data, the Abbe criterion (≈ 1 for random
  residuals, towards 0 when they have structure), parameter 1σ from the Jacobian, correlations |ρ| > 0.95, parameters at a bound, and
  components below 3σ of their own area ("not significant"). The fit is unweighted (c/s × time is not known), so no χ² is shown.
* **BIC** (Bayesian information criterion, Gaussian residuals of unknown variance): BIC = n ln(RSS / n) + k ln n with n points and k
  free values. "Detect peaks" adds a component only when the BIC goes down (ΔBIC < 0; user's answer of 2026-11-16, replacing the
  "RMS down by 10 %" rule) and keeps every model it tried, so the user can pick another one.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field, fields, replace

import numpy as np

from kabal.core.xps.background import moving_mean, noise_sigma
from kabal.core.xps.doublets import DoubletDefault
from kabal.core.xps.lineshapes import SHAPES, area_for_height, profile

#: FWHM bounds of a free component, eV: the project's defaults (user's answer of 2026-11-16: below 0.5 eV is under the instrument
#: resolution at 27 eV pass energy, so unphysical; editable per project, ``FitLimits``)
FWHM_MIN_EV = 0.5
FWHM_MAX_EV = 6.0
#: the largest FWHM limit accepted, eV
FWHM_LIMIT_CEILING_EV = 20.0
#: default shape: GL(30) (design section 14)
DEFAULT_SHAPE = "gl"
DEFAULT_MIX = 30.0
#: correlation warning and significance (design 7.3 / 7.4)
CORRELATION_WARN = 0.95
SIGNIFICANCE_SIGMA = 3.0
#: start positions: a residual maximum counts as a peak above this many noise σ AND this share of the highest peak (proposal)
SUGGEST_MIN_SIGMA = 5.0
SUGGEST_MIN_FRACTION = 0.02
SUGGEST_MAX = 4
#: start FWHM limits, eV
START_FWHM_MIN = 0.5
START_FWHM_MAX = 3.0
ENGINE_VERSION = "14c-2"

PARAM_LABELS = {
    "center": "centre", "fwhm": "FWHM", "mix": "% Lorentzian", "area": "area", "splitting": "splitting", "fwhm_ratio": "FWHM ratio",
}  # fmt: skip


class FitError(ValueError):
    """A model that cannot be fitted (the message is for the user)."""


@dataclass(frozen=True)
class FitLimits:
    """The project's bounds on a free FWHM (eV); a fit records the limits it used."""

    fwhm_min: float = FWHM_MIN_EV
    fwhm_max: float = FWHM_MAX_EV

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: object) -> FitLimits:
        if not isinstance(d, dict):
            return cls()
        try:
            out = cls(float(d.get("fwhm_min", FWHM_MIN_EV)), float(d.get("fwhm_max", FWHM_MAX_EV)))
        except (TypeError, ValueError):
            return cls()
        return out if out.validate() is None else cls()

    def validate(self) -> str | None:
        """Why these limits cannot be used, or ``None``."""
        lo, hi = self.fwhm_min, self.fwhm_max
        if not (math.isfinite(lo) and math.isfinite(hi)) or lo <= 0:
            return "The smallest FWHM must be a positive number of eV."
        if hi <= lo:
            return "The largest FWHM must be above the smallest."
        if hi > FWHM_LIMIT_CEILING_EV:
            return f"The largest FWHM can be at most {FWHM_LIMIT_CEILING_EV:g} eV."
        return None


@dataclass
class Component:
    """One fit component (a single peak, or a doublet when ``doublet``). Energies in eV on the as-measured axis."""

    cid: str
    name: str
    center: float
    fwhm: float = 1.0
    mix: float = DEFAULT_MIX
    area: float = 0.0
    shape: str = DEFAULT_SHAPE
    fix_center: bool = False
    fix_fwhm: bool = False
    fix_mix: bool = True
    fix_area: bool = False
    center_ref: str | None = None
    center_offset: float = 0.0
    fwhm_ref: str | None = None
    area_ref: str | None = None
    area_ratio: float = 1.0
    doublet: bool = False
    splitting: float = 0.0
    splitting_min: float | None = None
    splitting_max: float | None = None
    ratio: float = 0.5
    fwhm_ratio: float = 1.0
    fwhm_ratio_max: float = 1.0
    #: the project's chemical-state name given to this component (``core/xps/states.py``); a label, not part of the fit
    state: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> Component:
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})

    def apply_doublet(self, d: DoubletDefault | None) -> Component:
        """This component as a doublet with the table's values (``None`` = a single peak)."""
        if d is None:
            return replace(self, doublet=False)
        separate = d.fwhm_policy == "separate"
        return replace(
            self, doublet=True, splitting=d.splitting_eV, splitting_min=d.splitting_min, splitting_max=d.splitting_max, ratio=d.ratio,
            fwhm_ratio=1.0 if not separate else max(1.0, min(self.fwhm_ratio, d.fwhm_ratio_max)),
            fwhm_ratio_max=d.fwhm_ratio_max if separate else 1.0,
        )  # fmt: skip

    def peaks(self) -> list[tuple[float, float, float]]:
        """``(centre, fwhm, area)`` of each peak this component draws (two for a doublet)."""
        out = [(self.center, self.fwhm, self.area)]
        if self.doublet:
            out.append((self.center + self.splitting, self.fwhm * self.fwhm_ratio, self.area * self.ratio))
        return out

    @property
    def total_area(self) -> float:
        return self.area * (1.0 + self.ratio) if self.doublet else self.area


@dataclass
class FitModel:
    """The components of one region; ``lo_eV`` / ``hi_eV`` = the fit range (the background range)."""

    components: list[Component] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"components": [c.to_dict() for c in self.components], "engine": ENGINE_VERSION}

    @classmethod
    def from_dict(cls, d: object) -> FitModel:
        if not isinstance(d, dict):
            return cls()
        comps = []
        for c in d.get("components") or []:
            try:
                comps.append(Component.from_dict(c))
            except TypeError:
                continue
        return cls(comps)

    def by_id(self, cid: str) -> Component | None:
        return next((c for c in self.components if c.cid == cid), None)

    def next_id(self) -> str:
        used = {c.cid for c in self.components}
        k = 1
        while f"c{k}" in used:
            k += 1
        return f"c{k}"

    def digest(self) -> str:
        """Fingerprint of what the fit depends on (the chemical-state names are labels and do not count)."""
        comps = [{k: v for k, v in c.to_dict().items() if k != "state"} for c in self.components]
        return hashlib.sha256(json.dumps({"components": comps}, sort_keys=True).encode()).hexdigest()[:16]

    def matches_digest(self, stored: object) -> bool:
        """``stored`` is this model's digest, or the digest a 14c-1 fit stored for the same components (before the names)."""
        if stored == self.digest():
            return True
        comps = [{k: v for k, v in c.to_dict().items() if k != "state"} for c in self.components]
        legacy = json.dumps({"components": comps, "engine": "14c-1"}, sort_keys=True).encode()
        return stored == hashlib.sha256(legacy).hexdigest()[:16]


# --------------------------------------------------------------------------------------------------------------- evaluation


def component_curve(c: Component, x: np.ndarray) -> np.ndarray:
    total = np.zeros_like(np.asarray(x, dtype=float))
    for center, fwhm, area in c.peaks():
        total = total + profile(c.shape, x, center, fwhm, c.mix, area)
    return total


def envelope(model: FitModel, x: np.ndarray) -> np.ndarray:
    total = np.zeros_like(np.asarray(x, dtype=float))
    for c in model.components:
        total = total + component_curve(c, x)
    return total


# --------------------------------------------------------------------------------------------------------------- parameter map


@dataclass(frozen=True)
class _Free:
    cid: str
    name: str  # center / fwhm / mix / area / splitting / fwhm_ratio
    lo: float
    hi: float


def validate_model(model: FitModel) -> str | None:
    """Why the model cannot be fitted, or ``None``."""
    if not model.components:
        return "Add a component first."
    ids = [c.cid for c in model.components]
    if len(set(ids)) != len(ids):
        return "Two components share an id."
    for c in model.components:
        if c.shape not in SHAPES:
            return f"{c.name}: unknown shape '{c.shape}'."
        if not (c.fwhm > 0 and math.isfinite(c.fwhm)) or not math.isfinite(c.center):
            return f"{c.name}: the centre and a positive FWHM are needed."
        for attr, label in (("center_ref", "centre"), ("fwhm_ref", "FWHM"), ("area_ref", "area")):
            ref = getattr(c, attr)
            if ref is None:
                continue
            other = model.by_id(ref)
            if other is None:
                return f"{c.name}: its {label} is linked to a component that no longer exists."
            if other.cid == c.cid:
                return f"{c.name}: a {label} cannot be linked to itself."
            if getattr(other, attr) is not None:
                return f"{c.name}: its {label} is linked to {other.name}, whose {label} is itself linked; link to a free component."
        if c.area_ref is not None and not (c.area_ratio > 0):
            return f"{c.name}: the area ratio must be positive."
        if c.doublet and not (c.splitting > 0):
            return f"{c.name}: the doublet needs a positive splitting."
    return None


def _free_params(model: FitModel, lo: float, hi: float, limits: FitLimits | None = None) -> list[_Free]:
    lim = limits or FitLimits()
    out: list[_Free] = []
    for c in model.components:
        if c.center_ref is None and not c.fix_center:
            out.append(_Free(c.cid, "center", lo, hi))
        if c.fwhm_ref is None and not c.fix_fwhm:
            out.append(_Free(c.cid, "fwhm", lim.fwhm_min, lim.fwhm_max))
        if not c.fix_mix:
            out.append(_Free(c.cid, "mix", 0.0, 100.0))
        if c.area_ref is None and not c.fix_area:
            out.append(_Free(c.cid, "area", 0.0, np.inf))
        if c.doublet and c.splitting_min is not None and c.splitting_max is not None and c.splitting_max > c.splitting_min:
            out.append(_Free(c.cid, "splitting", float(c.splitting_min), float(c.splitting_max)))
        if c.doublet and c.fwhm_ratio_max > 1.0:
            out.append(_Free(c.cid, "fwhm_ratio", 1.0, float(c.fwhm_ratio_max)))
    return out


def _apply(model: FitModel, free: list[_Free], x: np.ndarray) -> FitModel:
    """The model with the free values ``x``, then the links resolved (links point at components whose value is not linked)."""
    comps = {c.cid: replace(c) for c in model.components}
    for p, v in zip(free, x, strict=True):
        setattr(comps[p.cid], p.name, float(v))
    for c in comps.values():
        if c.center_ref is not None:
            c.center = comps[c.center_ref].center + c.center_offset
        if c.fwhm_ref is not None:
            c.fwhm = comps[c.fwhm_ref].fwhm
        if c.area_ref is not None:
            c.area = comps[c.area_ref].area * c.area_ratio
    return FitModel([comps[c.cid] for c in model.components])


def _start(model: FitModel, free: list[_Free]) -> np.ndarray:
    x0 = []
    for p in free:
        v = float(getattr(model.by_id(p.cid), p.name))
        lo, hi = p.lo, p.hi
        span = (hi - lo) if math.isfinite(hi) else max(abs(v), 1.0)
        eps = 1e-6 * span
        v = min(max(v, lo + eps), hi - eps if math.isfinite(hi) else v)
        x0.append(v)
    return np.asarray(x0, dtype=float)


# --------------------------------------------------------------------------------------------------------------- the fit


@dataclass
class FitResult:
    """A fitted model with its quality. ``sigma`` maps ``"cid.param"`` to 1σ (free and linked values); ``e`` / ``y`` = the fitted
    points (subtracted data inside the range, ascending)."""

    ok: bool
    message: str
    model: FitModel
    sigma: dict[str, float] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    not_significant: list[str] = field(default_factory=list)
    e: np.ndarray = field(default_factory=lambda: np.zeros(0))
    y: np.ndarray = field(default_factory=lambda: np.zeros(0))
    #: "Detect peaks": every model it tried (``Candidate``), in the order tried
    candidates: list[Candidate] = field(default_factory=list)
    #: covariance of the components' TOTAL areas (both partners of a doublet), in component order; ``None`` when not estimated
    area_cov: list[list[float]] | None = None

    @property
    def residuals(self) -> np.ndarray:
        return self.y - envelope(self.model, self.e)

    def to_dict(self) -> dict:
        """What is stored with the sample (the points are not: they are recomputed from the stored data)."""
        return {
            "ok": self.ok, "message": self.message, "model": self.model.to_dict(), "sigma": self.sigma, "metrics": self.metrics,
            "warnings": self.warnings, "not_significant": self.not_significant, "area_cov": self.area_cov,
        }  # fmt: skip


@dataclass
class Candidate:
    """One model tried by "Detect peaks": ``n`` components, its BIC, ΔBIC against the model with one component less (``None`` for
    the first), whether the rule kept it, and a note (why it was not kept)."""

    n: int
    bic: float
    dbic: float | None
    kept: bool
    result: FitResult
    note: str = ""

    def to_dict(self) -> dict:
        return {
            "n": self.n, "bic": self.bic, "dbic": self.dbic, "kept": self.kept, "note": self.note, "result": self.result.to_dict(),
        }  # fmt: skip


def bic(rss: float, n: int, k: int) -> float:
    """BIC of a least-squares fit with Gaussian residuals of unknown variance: n ln(RSS / n) + k ln n."""
    if n <= 0 or not rss > 0:
        return float("nan")
    return n * math.log(rss / n) + k * math.log(n)


def abbe(residuals: np.ndarray) -> float:
    """Abbe criterion: Σ(r[i+1] − r[i])² / (2 Σ(r − r̄)²); ≈ 1 for random residuals, towards 0 for structured ones."""
    r = np.asarray(residuals, dtype=float)
    den = 2.0 * float(np.sum((r - r.mean()) ** 2))
    return float(np.sum(np.diff(r) ** 2) / den) if den > 0 else float("nan")


def _label(model: FitModel, cid: str, name: str) -> str:
    c = model.by_id(cid)
    return f"{PARAM_LABELS.get(name, name)} of {c.name if c else cid}"


def fit_region(
    e: np.ndarray, y: np.ndarray, model: FitModel, max_nfev: int = 4000, limits: FitLimits | None = None
) -> FitResult:
    """Fit ``model`` to the background-subtracted points ``(e, y)`` (any order; NaN points are dropped); a free FWHM stays inside
    ``limits`` (the project's, default 0.5–6 eV)."""
    from scipy.optimize import least_squares

    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    keep = np.isfinite(e) & np.isfinite(y)
    order = np.argsort(e[keep])
    e, y = e[keep][order], y[keep][order]
    why = validate_model(model)
    if why:
        return FitResult(False, why, model, e=e, y=y)
    if e.size < 5:
        return FitResult(False, "The fit range holds fewer than 5 points.", model, e=e, y=y)
    lo, hi = float(e[0]), float(e[-1])
    free = _free_params(model, lo, hi, limits)
    n, p = e.size, len(free)
    if p == 0:
        fitted = _apply(model, free, np.zeros(0))
        return _quality(fitted, free, e, y, None, "Nothing to fit: every value is fixed or linked.")
    if n <= p:
        return FitResult(False, f"{p} free values for {n} points: fix or link some values.", model, e=e, y=y)
    x0 = _start(model, free)
    lb = np.array([f.lo for f in free])
    ub = np.array([f.hi for f in free])

    def resid(x: np.ndarray) -> np.ndarray:
        return envelope(_apply(model, free, x), e) - y

    try:
        res = least_squares(resid, x0, bounds=(lb, ub), method="trf", x_scale="jac", max_nfev=max_nfev)
    except (ValueError, np.linalg.LinAlgError) as exc:
        return FitResult(False, f"The fit failed: {exc}", model, e=e, y=y)
    fitted = _apply(model, free, res.x)
    note = "" if res.success else f" (the optimiser stopped: {res.message})"
    out = _quality(fitted, free, e, y, res, f"Fitted {len(model.components)} component{'s' if len(model.components) != 1 else ''}{note}.")
    return out


def _quality(fitted: FitModel, free: list[_Free], e: np.ndarray, y: np.ndarray, res: object, message: str) -> FitResult:
    model_y = envelope(fitted, e)
    r = y - model_y
    n, p = e.size, len(free)
    rss = float(np.sum(r * r))
    tss = float(np.sum((y - y.mean()) ** 2))
    metrics = {
        "r2": 1.0 - rss / tss if tss > 0 else float("nan"),
        "rms": math.sqrt(rss / n),
        "noise": noise_sigma(y),
        "abbe": abbe(r),
        "n_points": float(n),
        "n_free": float(p),
        "bic": bic(rss, n, p),
    }
    sigma: dict[str, float] = {}
    warnings: list[str] = []
    area_cov: list[list[float]] | None = None
    if res is not None and p and n > p:
        jac = np.asarray(res.jac, dtype=float)  # type: ignore[attr-defined]
        s2 = rss / (n - p)
        try:
            cov = np.linalg.pinv(jac.T @ jac) * s2
        except np.linalg.LinAlgError:
            cov = None
        if cov is not None:
            area_cov = _total_area_cov(fitted, free, cov)
            sd = np.sqrt(np.clip(np.diag(cov), 0.0, None))
            for f, s in zip(free, sd, strict=True):
                sigma[f"{f.cid}.{f.name}"] = float(s)
            with np.errstate(invalid="ignore", divide="ignore"):
                corr = cov / np.outer(sd, sd)
            for i in range(p):
                for j in range(i + 1, p):
                    rho = corr[i, j]
                    if np.isfinite(rho) and abs(rho) > CORRELATION_WARN:
                        warnings.append(
                            f"{_label(fitted, free[i].cid, free[i].name)} and {_label(fitted, free[j].cid, free[j].name)} are correlated "
                            f"(ρ = {rho:+.2f}): one may be fixed or linked."
                        )
        x = np.asarray(res.x, dtype=float)  # type: ignore[attr-defined]
        for f, v in zip(free, x, strict=True):
            span = (f.hi - f.lo) if math.isfinite(f.hi) else max(abs(v), 1.0)
            at_lo = abs(v - f.lo) <= 1e-4 * span
            at_hi = math.isfinite(f.hi) and abs(f.hi - v) <= 1e-4 * span
            if f.name == "area" and at_lo:
                warnings.append(f"{_label(fitted, f.cid, f.name)} went to 0: the component may not be needed.")
            elif at_lo or at_hi:
                bound = f.lo if at_lo else f.hi
                warnings.append(f"{_label(fitted, f.cid, f.name)} is at its bound ({bound:g}).")
    # linked values: 1σ of what they follow
    for c in fitted.components:
        if c.center_ref is not None and f"{c.center_ref}.center" in sigma:
            sigma[f"{c.cid}.center"] = sigma[f"{c.center_ref}.center"]
        if c.fwhm_ref is not None and f"{c.fwhm_ref}.fwhm" in sigma:
            sigma[f"{c.cid}.fwhm"] = sigma[f"{c.fwhm_ref}.fwhm"]
        if c.area_ref is not None and f"{c.area_ref}.area" in sigma:
            sigma[f"{c.cid}.area"] = sigma[f"{c.area_ref}.area"] * c.area_ratio
    not_significant = []
    for c in fitted.components:
        s = sigma.get(f"{c.cid}.area")
        if s is not None and s > 0 and c.area < SIGNIFICANCE_SIGMA * s:
            not_significant.append(c.cid)
            warnings.append(f"{c.name}: area below {SIGNIFICANCE_SIGMA:g}σ of itself (not significant).")
    return FitResult(True, message, fitted, sigma, metrics, warnings, not_significant, e, y, area_cov=area_cov)


def _total_area_cov(fitted: FitModel, free: list[_Free], cov: np.ndarray) -> list[list[float]]:
    """Covariance of the components' total areas: G · cov · Gᵀ, with G = ∂(total area) / ∂(free value). A total area depends on
    its own free area (× (1 + ratio) for a doublet) or, when linked, on the area it follows (× the link ratio); fixed areas add 0."""
    comps = fitted.components
    g = np.zeros((len(comps), len(free)))
    for j, f in enumerate(free):
        if f.name != "area":
            continue
        for i, c in enumerate(comps):
            factor = (1.0 + c.ratio) if c.doublet else 1.0
            if c.cid == f.cid and c.area_ref is None:
                g[i, j] = factor
            elif c.area_ref == f.cid:
                g[i, j] = factor * c.area_ratio
    return (g @ cov @ g.T).tolist()


# --------------------------------------------------------------------------------------------------------------- start values


def _width_at_half(e: np.ndarray, s: np.ndarray, i: int) -> float:
    """2 × the half width at half maximum on the low-BE side of the maximum ``i`` (the high-BE side may hold a doublet partner)."""
    half = s[i] / 2.0
    j = i
    while j > 0 and s[j] > half:
        j -= 1
    if j == i or s[j] > half:
        return START_FWHM_MAX
    # linear interpolation of the crossing
    x = e[j] + (half - s[j]) * (e[j + 1] - e[j]) / (s[j + 1] - s[j]) if s[j + 1] != s[j] else e[j]
    return 2.0 * float(e[i] - x)


def suggest_components(
    e: np.ndarray,
    y: np.ndarray,
    model: FitModel,
    line: str,
    doublet: DoubletDefault | None,
    max_new: int = SUGGEST_MAX,
    shape: str = DEFAULT_SHAPE,
    mix: float = DEFAULT_MIX,
    force: bool = False,
    limits: FitLimits | None = None,
) -> list[Component]:
    """New components at the largest maxima of what the model does not explain yet (greedy: place one, subtract it, look again).

    A maximum counts when it rises above ``SUGGEST_MIN_SIGMA`` noise σ and ``SUGGEST_MIN_FRACTION`` of the highest point; ``force``
    places one component at the largest maximum even below that (the "Add component" button). Doublet lines get doublets.
    """
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    keep = np.isfinite(e) & np.isfinite(y)
    order = np.argsort(e[keep])
    e, y = e[keep][order], y[keep][order]
    if e.size < 5:
        return []
    sigma = noise_sigma(y)
    floor = max(SUGGEST_MIN_SIGMA * sigma, SUGGEST_MIN_FRACTION * float(np.max(moving_mean(y, 5))))
    work = FitModel(list(model.components))
    new: list[Component] = []
    taken = {c.name for c in model.components}
    for _ in range(max_new):
        s = moving_mean(y - envelope(work, e), 5)
        i = int(np.argmax(s))
        h = float(s[i])
        if h <= 0 or (h < floor and not (force and not new)):
            break
        lim = limits or FitLimits()
        lo_w, hi_w = max(START_FWHM_MIN, lim.fwhm_min), min(START_FWHM_MAX, lim.fwhm_max)
        fwhm = min(max(_width_at_half(e, s, i), lo_w), max(hi_w, lo_w))
        k = len(model.components) + len(new) + 1
        name = f"{line} #{k}"
        while name in taken:
            k += 1
            name = f"{line} #{k}"
        taken.add(name)
        cid = FitModel(work.components).next_id()
        comp = Component(cid, name, float(e[i]), fwhm, mix, area_for_height(shape, fwhm, mix, h), shape).apply_doublet(doublet)
        new.append(comp)
        work.components.append(comp)
        if force and len(new) == 1 and h < floor:
            break
    return new


def detect_and_fit(
    e: np.ndarray,
    y: np.ndarray,
    line: str,
    doublet: DoubletDefault | None,
    max_n: int = SUGGEST_MAX,
    shape: str = DEFAULT_SHAPE,
    mix: float = DEFAULT_MIX,
    limits: FitLimits | None = None,
) -> FitResult:
    """"Detect peaks": put one component at the largest unexplained maximum (one that stands out, ``suggest_components``), fit, and
    repeat. The model with one more component is kept only when its BIC is lower (ΔBIC < 0); the first model that does not lower it
    ends the search (it stays in ``candidates`` for the user to compare), as do the lack of a further maximum and ``max_n``. When
    no further maximum stands out, one more component is still placed at the largest residual and fitted, for comparison only: it
    is never kept (its ΔBIC is shown; the user may pick it)."""
    model = FitModel()
    best: FitResult | None = None
    candidates: list[Candidate] = []
    stop = ""
    for _ in range(max_n):
        new = suggest_components(e, y, model, line, doublet, max_new=1, shape=shape, mix=mix, limits=limits)
        if not new:
            stop = "no further peak stands out of the noise"
            if best is not None:
                extra = suggest_components(e, y, model, line, doublet, max_new=1, shape=shape, mix=mix, force=True, limits=limits)
                trial = fit_region(e, y, FitModel([*model.components, *extra]), limits=limits) if extra else None
                if trial is not None and trial.ok:
                    b = trial.metrics["bic"]
                    note = "no peak stands out of the noise there (tried for comparison only)"
                    candidates.append(Candidate(len(trial.model.components), b, b - best.metrics["bic"], False, trial, note))
            break
        trial = fit_region(e, y, FitModel([*model.components, *new]), limits=limits)
        if not trial.ok:
            stop = trial.message
            break
        b = trial.metrics["bic"]
        d = None if best is None else b - best.metrics["bic"]
        kept = d is None or (math.isfinite(d) and d < 0)
        candidates.append(Candidate(len(trial.model.components), b, d, kept, trial, "" if kept else "does not lower the BIC"))
        if not kept:
            stop = f"one more component does not lower the BIC (ΔBIC {d:+.1f})"
            break
        best, model = trial, trial.model
    else:
        stop = f"at most {max_n} components"
    if best is None:
        return FitResult(False, "No peak stands out of the noise in the fit range: add a component by hand.", FitModel())
    n = len(best.model.components)
    best.message = f"Detected and fitted {n} component{'s' if n != 1 else ''} (stopped: {stop})."
    best.candidates = candidates
    return best


#: re-running "Detect peaks": a new component within this distance of an old one takes over its names (eV; user's answer 2026-11-16)
NAME_MATCH_EV = 0.3


def _is_default_name(name: str, line: str) -> bool:
    head, _, num = name.rpartition(" #")
    return head == line and num.isdigit()


def transfer_names(old: list[Component], new: list[Component], line: str, tol: float = NAME_MATCH_EV) -> int:
    """Give the new components the names of the old ones they replace: each old component goes to the nearest new one within
    ``tol`` eV (closest pairs first, one to one; both lists on the same axis). Its chemical-state name always moves; its component
    name moves when the user typed it (not the default ``S 2p #2``) and no new component has it. Returns how many got names."""
    pairs = sorted(
        ((abs(n.center - o.center), i, j) for i, o in enumerate(old) for j, n in enumerate(new) if abs(n.center - o.center) <= tol),
    )
    used_old: set[int] = set()
    used_new: set[int] = set()
    moved = 0
    for _d, i, j in pairs:
        if i in used_old or j in used_new:
            continue
        used_old.add(i)
        used_new.add(j)
        o, n = old[i], new[j]
        if o.state:
            n.state = o.state
        if not _is_default_name(o.name, line) and o.name not in {c.name for c in new}:
            n.name = o.name
        if o.state or not _is_default_name(o.name, line):
            moved += 1
    return moved


def components_table(result: FitResult) -> list[dict]:
    """Rows for the UI and the report: one per component (doublets: both partners' centres and the total area)."""
    rows = []
    for c in result.model.components:
        s = result.sigma
        row = {
            "cid": c.cid, "name": c.name, "center": c.center, "center_sigma": s.get(f"{c.cid}.center"), "fwhm": c.fwhm,
            "fwhm_sigma": s.get(f"{c.cid}.fwhm"), "mix": c.mix, "area": c.total_area,
            "area_sigma": None if s.get(f"{c.cid}.area") is None else s[f"{c.cid}.area"] * ((1.0 + c.ratio) if c.doublet else 1.0),
            "doublet": c.doublet,
            "partner_center": c.center + c.splitting if c.doublet else None, "splitting": c.splitting if c.doublet else None,
            "fwhm_ratio": c.fwhm_ratio if c.doublet else None, "significant": c.cid not in result.not_significant,
        }  # fmt: skip
        rows.append(row)
    return rows


__all__ = [
    "DEFAULT_MIX",
    "DEFAULT_SHAPE",
    "ENGINE_VERSION",
    "FWHM_MAX_EV",
    "FWHM_MIN_EV",
    "Candidate",
    "Component",
    "FitError",
    "FitLimits",
    "FitModel",
    "FitResult",
    "abbe",
    "bic",
    "component_curve",
    "components_table",
    "detect_and_fit",
    "envelope",
    "fit_region",
    "suggest_components",
    "transfer_names",
    "validate_model",
]
