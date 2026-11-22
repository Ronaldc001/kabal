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
* **Weights** (user's answer of 2026-11-16, B): counting noise grows with the intensity, so a fit may be weighted with
  σᵢ = s·√(mᵢ), mᵢ = the measured intensity (data BEFORE the background is removed, smoothed over 5 points, floored at 1 % of its
  maximum) and s scaled so the σᵢ match the measured point-to-point noise (``poisson_sigma``). Weighted, the fit minimises
  χ² = Σ (rᵢ/σᵢ)² and BIC = χ² + k ln n, which is the BIC of a model with known noise; χ²/(n − k) ≈ 1 means the residuals are at
  the noise level.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field, fields, replace

import numpy as np

from kabal.core.xps.background import moving_mean, noise_sigma
from kabal.core.xps.doublets import DoubletDefault
from kabal.core.xps.lineshapes import LA_DEFAULTS, LA_EXP_BOUNDS, LA_M_BOUNDS, SHAPES, area_for_height, profile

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
ENGINE_VERSION = "14c-3"
#: weighting: the smoothed intensity is floored at this share of its maximum before σ ∝ √intensity
WEIGHT_FLOOR_FRACTION = 0.01
WEIGHTING = "poisson-v1"

PARAM_LABELS = {
    "center": "centre", "fwhm": "FWHM", "mix": "% Lorentzian", "area": "area", "splitting": "splitting", "fwhm_ratio": "FWHM ratio",
    "la_alpha": "LA α", "la_beta": "LA β", "la_m": "LA m",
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
    #: where a fixed splitting comes from when it was taken from another fit (answer of 2026-11-17), e.g. "149 Ti 2p #1, 5.947 eV";
    #: ``None`` = the doublet table's value
    splitting_source: str | None = None
    #: the project's chemical-state name given to this component (``core/xps/states.py``); a label, not part of the fit
    state: str | None = None
    #: bounds of a free centre (eV, as-measured axis; ``None`` = the fit range): "Seed from chemical states" and "Apply this fit model"
    #: keep a centre within ± a window of its library / source energy (2026-11-21, third round)
    center_min: float | None = None
    center_max: float | None = None
    #: the LA line shape (``shape = "la"``, 2026-11-21, third round; ``core/xps/lineshapes.py``): α (high-BE side), β (low-BE side) and
    #: the Gaussian FWHM m (eV), each fitted or fixed
    la_alpha: float = LA_DEFAULTS[0]
    la_beta: float = LA_DEFAULTS[1]
    la_m: float = LA_DEFAULTS[2]
    fix_la_alpha: bool = False
    fix_la_beta: bool = False
    fix_la_m: bool = False
    #: bounds of a free FWHM for this component (eV; ``None`` = the project's limits) (round 1122c): Seed and fit templates set them
    #: to 0.5×–1.5× the measured main peak, never above 2.5 eV (:func:`default_fwhm_bounds`); ``fwhm_bounds_typed`` = the user typed
    #: them (a template then keeps the values instead of measuring each sample again)
    fwhm_min: float | None = None
    fwhm_max: float | None = None
    fwhm_bounds_typed: bool = False
    #: the core line of this component (round 1122f, mixed regions: a V 2p doublet measured inside the O 1s window); ``None`` = the
    #: region's line. Its doublet settings and its shares follow this line (:func:`component_line`, :meth:`apply_line`)
    line: str | None = None
    #: ``None`` = singlet or doublet as the component's line says (s: singlet; p/d/f: the doublet table's row); ``"singlet"`` /
    #: ``"doublet"`` = the user's override for a special case
    peak_kind: str | None = None
    #: round 1122g: the user set :attr:`line` by hand (the Line column); choosing a chemical state then no longer moves the component
    #: to that state's line
    line_by_hand: bool = False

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
            splitting_source=None,
            fwhm_ratio=1.0 if not separate else max(1.0, min(self.fwhm_ratio, d.fwhm_ratio_max)),
            fwhm_ratio_max=d.fwhm_ratio_max if separate else 1.0,
        )  # fmt: skip

    def apply_line(self, line: str | None, doublet: DoubletDefault | None, region_line: str = "") -> Component:
        """This component on ``line`` (``None`` or the region's line = the region's line), singlet or doublet as that line's doublet-
        table row ``doublet`` says (``None`` = a singlet line, or a line without a row), unless :attr:`peak_kind` overrides it."""
        same = line is None or not str(line).strip() or _line_key(line) == _line_key(region_line)
        out = replace(self, line=None if same else " ".join(str(line).split()))
        return out.apply_kind(doublet)

    def apply_kind(self, doublet: DoubletDefault | None) -> Component:
        """Singlet or doublet by :attr:`peak_kind` (``None`` = by the line's row ``doublet``). A doublet needs that row (its splitting,
        ratio and FWHM policy are never guessed)."""
        if self.peak_kind == "singlet":
            return self.apply_doublet(None)
        if self.peak_kind == "doublet" and doublet is None:
            raise FitError(no_doublet_message(self.name, self.line or ""))
        if self.doublet and doublet is not None and self.splitting_source is not None:
            return self  # a splitting taken from another fit stays
        return self.apply_doublet(doublet)

    def with_fixed_splitting(self, value: float, source: str) -> Component:
        """This doublet with its splitting fixed at ``value`` (eV), taken from another fit; ``source`` says which."""
        if not self.doublet:
            raise FitError(f"{self.name} is not a doublet.")
        if not (math.isfinite(value) and value > 0):
            raise FitError("The splitting must be a positive number of eV.")
        return replace(self, splitting=float(value), splitting_min=None, splitting_max=None, splitting_source=source)

    def peaks(self) -> list[tuple[float, float, float]]:
        """``(centre, fwhm, area)`` of each peak this component draws (two for a doublet)."""
        out = [(self.center, self.fwhm, self.area)]
        if self.doublet:
            out.append((self.center + self.splitting, self.fwhm * self.fwhm_ratio, self.area * self.ratio))
        return out

    @property
    def total_area(self) -> float:
        return self.area * (1.0 + self.ratio) if self.doublet else self.area


#: component fields added after fits were first stored, with their default: left out of the digest while they hold it
LATE_FIELD_DEFAULTS: dict[str, object] = {
    "splitting_source": None, "center_min": None, "center_max": None, "la_alpha": LA_DEFAULTS[0], "la_beta": LA_DEFAULTS[1],
    "la_m": LA_DEFAULTS[2], "fix_la_alpha": False, "fix_la_beta": False, "fix_la_m": False, "fwhm_min": None, "fwhm_max": None,
    "fwhm_bounds_typed": False, "line": None, "peak_kind": None, "line_by_hand": False,
}  # fmt: skip


def is_s_level(line: str) -> bool:
    """``O 1s``, ``Li 1s``, ``S 2s`` → True: an s level has no spin–orbit partner (always a singlet)."""
    parts = " ".join(str(line or "").split()).split(" ")
    return len(parts) >= 2 and parts[1][:1].isdigit() and parts[1].rstrip("/0123456789").endswith("s")


def no_doublet_message(name: str, line: str) -> str:
    """Why ``name`` on ``line`` cannot be a doublet (round 1122g, B e): an s level has no partner, and a p / d / f line needs its row in
    the doublet table; the message says what to do."""
    who = f"{name}: " if name else ""
    ln = line or "this line"
    if line and is_s_level(line):
        return (f"{who}{ln} is an s level: it has no spin–orbit partner, so a component on it is always a singlet. If this peak belongs "
                f"to another line measured in the same window (e.g. V 2p inside the O 1s window), set its Line to that line (Line column; "
                f"add the line under Lines in this region first).")
    return f"{who}no row for {ln} in the doublet table, so it cannot be a doublet: add the line there first (Doublet table…)."

#: the per-component override of singlet / doublet (round 1122f); ``None`` = as the component's line says
PEAK_KINDS = ("singlet", "doublet")


def _line_key(text: object) -> str:
    """A line compared as the region labels are: case, spaces and a ``(2)`` copy suffix ignored (``V 2p`` = ``v2p``)."""
    s = str(text or "").split(" (")[0]
    return "".join(s.split()).casefold()


def component_line(c: Component, region_line: str) -> str:
    """The line a component belongs to (round 1122f): its own :attr:`Component.line`, else the region's line (without a copy suffix)."""
    own = " ".join(str(c.line or "").split())
    return own if own else str(region_line or "").split(" (")[0].strip()

#: default FWHM bounds of a seeded / templated component: these multiples of the measured main peak's FWHM, the upper one never above
#: :data:`FWHM_AUTO_CEILING_EV` unless typed (user's rule, round 1122c)
FWHM_DEFAULT_LO_X = 0.5
FWHM_DEFAULT_HI_X = 1.5
FWHM_AUTO_CEILING_EV = 2.5


def default_fwhm_bounds(measured_eV: float, limits: FitLimits | None = None) -> tuple[float, float]:
    """``(min, max)`` FWHM of a seeded component: 0.5× and 1.5× the measured main-peak FWHM, the max never above 2.5 eV, both inside the
    project's limits (the min never under the project's smallest FWHM, the instrument resolution)."""
    lim = limits or FitLimits()
    m = float(measured_eV)
    lo = max(FWHM_DEFAULT_LO_X * m, lim.fwhm_min)
    hi = min(FWHM_DEFAULT_HI_X * m, FWHM_AUTO_CEILING_EV, lim.fwhm_max)
    if hi <= lo:
        hi = min(lo * 1.5, lim.fwhm_max) if lo * 1.5 > lo else lo + 0.1
    return round(lo, 4), round(hi, 4)


def fwhm_bounds(c: Component, limits: FitLimits | None = None) -> tuple[float, float]:
    """The bounds of a free FWHM: the component's own when set (and ordered), else the project's limits."""
    lim = limits or FitLimits()
    lo = c.fwhm_min if c.fwhm_min is not None else lim.fwhm_min
    hi = c.fwhm_max if c.fwhm_max is not None else lim.fwhm_max
    return (lo, hi) if hi > lo > 0 else (lim.fwhm_min, lim.fwhm_max)


def shared_fwhm_anchor(model: FitModel) -> str | None:
    """The component whose FWHM every other component of the region follows ("one shared FWHM for the region"), or ``None``."""
    comps = model.components
    if len(comps) < 2:
        return None
    anchors = [c for c in comps if c.fwhm_ref is None]
    if len(anchors) != 1:
        return None
    a = anchors[0]
    return a.cid if all(c.fwhm_ref == a.cid for c in comps if c.cid != a.cid) else None


def share_fwhm(model: FitModel, anchor: str | None = None) -> FitModel:
    """One FWHM for the whole region: every component follows ``anchor`` (default: the first component)."""
    if not model.components:
        return model
    a = model.by_id(anchor) if anchor else model.components[0]
    if a is None:
        raise FitError("That component no longer exists.")
    out = []
    for c in model.components:
        out.append(replace(c, fwhm_ref=None) if c.cid == a.cid else replace(c, fwhm_ref=a.cid, fwhm=a.fwhm))
    return FitModel(out)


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
        return hashlib.sha256(json.dumps({"components": self._digest_comps()}, sort_keys=True).encode()).hexdigest()[:16]

    def _digest_comps(self) -> list[dict]:
        """The components as the digest sees them: without the chemical-state name (a label), and without fields added later while
        they hold their default (:data:`LATE_FIELD_DEFAULTS`), so fits stored before those fields keep matching."""
        return [
            {k: v for k, v in c.to_dict().items() if k not in ("state", "line", "line_by_hand") and not (k in LATE_FIELD_DEFAULTS and v == LATE_FIELD_DEFAULTS[k])}
            for c in self.components
        ]

    def matches_digest(self, stored: object) -> bool:
        """``stored`` is this model's digest, or the digest a 14c-1 fit stored for the same components (before the names)."""
        if stored == self.digest():
            return True
        legacy = json.dumps({"components": self._digest_comps(), "engine": "14c-1"}, sort_keys=True).encode()
        return stored == hashlib.sha256(legacy).hexdigest()[:16]


# --------------------------------------------------------------------------------------------------------------- evaluation


def component_curve(c: Component, x: np.ndarray) -> np.ndarray:
    total = np.zeros_like(np.asarray(x, dtype=float))
    for center, fwhm, area in c.peaks():
        total = total + profile(c.shape, x, center, fwhm, c.mix, area, (c.la_alpha, c.la_beta, c.la_m))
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


def center_bounds(c: Component, lo: float, hi: float) -> tuple[float, float]:
    """The bounds of a free centre: the component's own (``center_min`` / ``center_max``) inside the fit range ``[lo, hi]``; the fit
    range when it has none or they leave no room inside it."""
    c_lo = max(lo, c.center_min) if c.center_min is not None else lo
    c_hi = min(hi, c.center_max) if c.center_max is not None else hi
    return (c_lo, c_hi) if c_hi > c_lo else (lo, hi)


def with_center_window(c: Component, window_eV: float | None) -> Component:
    """``c`` with its centre bounded to ± ``window_eV`` around its current centre (``None`` = unbounded)."""
    if window_eV is None:
        return replace(c, center_min=None, center_max=None)
    w = abs(float(window_eV))
    return replace(c, center_min=c.center - w, center_max=c.center + w)


def _free_params(model: FitModel, lo: float, hi: float, limits: FitLimits | None = None) -> list[_Free]:
    lim = limits or FitLimits()
    out: list[_Free] = []
    for c in model.components:
        if c.center_ref is None and not c.fix_center:
            c_lo, c_hi = center_bounds(c, lo, hi)
            out.append(_Free(c.cid, "center", c_lo, c_hi))
        if c.fwhm_ref is None and not c.fix_fwhm:
            out.append(_Free(c.cid, "fwhm", *fwhm_bounds(c, lim)))
        if not c.fix_mix:
            out.append(_Free(c.cid, "mix", 0.0, 100.0))
        if c.area_ref is None and not c.fix_area:
            out.append(_Free(c.cid, "area", 0.0, np.inf))
        if c.doublet and c.splitting_min is not None and c.splitting_max is not None and c.splitting_max > c.splitting_min:
            out.append(_Free(c.cid, "splitting", float(c.splitting_min), float(c.splitting_max)))
        if c.doublet and c.fwhm_ratio_max > 1.0:
            out.append(_Free(c.cid, "fwhm_ratio", 1.0, float(c.fwhm_ratio_max)))
        if c.shape == "la":
            if not c.fix_la_alpha:
                out.append(_Free(c.cid, "la_alpha", *LA_EXP_BOUNDS))
            if not c.fix_la_beta:
                out.append(_Free(c.cid, "la_beta", *LA_EXP_BOUNDS))
            if not c.fix_la_m:
                out.append(_Free(c.cid, "la_m", *LA_M_BOUNDS))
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
    #: a component where no peak stands out, fitted only to show its ΔBIC: never kept, never selectable (user's answer of
    #: 2026-11-17: the peak threshold is the gate, ΔBIC is information, an extra component comes only from Place peak)
    info_only: bool = False

    def to_dict(self) -> dict:
        return {
            "n": self.n, "bic": self.bic, "dbic": self.dbic, "kept": self.kept, "note": self.note, "info_only": self.info_only,
            "result": self.result.to_dict(),
        }  # fmt: skip


def poisson_sigma(y_raw: np.ndarray, floor_fraction: float = WEIGHT_FLOOR_FRACTION) -> np.ndarray:
    """σ of each point for counting (Poisson-like) noise on data in c/s, whose counts per point are unknown: σᵢ = s·√mᵢ with mᵢ the
    5-point mean of the measured intensity floored at ``floor_fraction`` of its maximum, and s from the robust scatter of the second
    differences normalised by √(6 mᵢ) (a second difference of independent points has variance σ²ᵢ₋₁ + 4σ²ᵢ + σ²ᵢ₊₁ ≈ 6 s² mᵢ)."""
    y = np.asarray(y_raw, dtype=float)
    m = moving_mean(y, 5)
    top = float(np.nanmax(np.abs(m))) if m.size else 0.0
    m = np.maximum(m, max(floor_fraction * top, 1e-12))
    if y.size < 3:
        return np.sqrt(m)
    d2 = (y[:-2] - 2.0 * y[1:-1] + y[2:]) / np.sqrt(6.0 * m[1:-1])
    s = float(np.median(np.abs(d2)) / 0.6745)
    if not (s > 0 and math.isfinite(s)):
        s = 1.0
    return s * np.sqrt(m)


def bic(rss: float, n: int, k: int, weighted: bool = False) -> float:
    """BIC of a least-squares fit: unweighted (Gaussian residuals of unknown variance) n ln(RSS / n) + k ln n; weighted (``rss`` is
    then χ² with known σ) χ² + k ln n."""
    if n <= 0 or not rss > 0:
        return float("nan")
    if weighted:
        return rss + k * math.log(n)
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
    e: np.ndarray,
    y: np.ndarray,
    model: FitModel,
    max_nfev: int = 4000,
    limits: FitLimits | None = None,
    sigma: np.ndarray | None = None,
) -> FitResult:
    """Fit ``model`` to the background-subtracted points ``(e, y)`` (any order; NaN points are dropped); a free FWHM stays inside
    ``limits`` (the project's, default 0.5–6 eV). With ``sigma`` (one σ per point, ``poisson_sigma``) the fit is weighted, and it is
    run twice: from ``model`` directly, and from the unweighted fit of ``model`` (the weighted problem has more local minima on
    the real spectra: 162 S 2p, 3 doublets, χ²/dof 4.28 from the start values and 1.60 through the unweighted fit); the lower χ²
    is kept."""
    direct = _fit_once(e, y, model, max_nfev, limits, sigma)
    if sigma is None:
        return direct
    plain = _fit_once(e, y, model, max_nfev, limits, None)
    if not plain.ok:
        return direct
    staged = _fit_once(e, y, plain.model, max_nfev, limits, sigma)
    if not direct.ok:
        return staged
    if staged.ok and staged.metrics.get("bic", math.inf) < direct.metrics.get("bic", math.inf):
        staged.message = direct.message if not staged.message else staged.message
        return staged
    return direct


def _fit_once(
    e: np.ndarray,
    y: np.ndarray,
    model: FitModel,
    max_nfev: int,
    limits: FitLimits | None,
    sigma: np.ndarray | None,
) -> FitResult:
    from scipy.optimize import least_squares

    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    w = None if sigma is None else np.asarray(sigma, dtype=float)
    keep = np.isfinite(e) & np.isfinite(y)
    if w is not None:
        if w.shape != e.shape:
            return FitResult(False, "One σ per point is needed for a weighted fit.", model)
        keep &= np.isfinite(w) & (w > 0)
    order = np.argsort(e[keep])
    e, y = e[keep][order], y[keep][order]
    if w is not None:
        w = w[keep][order]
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
        return _quality(fitted, free, e, y, None, "Nothing to fit: every value is fixed or linked.", w)
    if n <= p:
        return FitResult(False, f"{p} free values for {n} points: fix or link some values.", model, e=e, y=y)
    x0 = _start(model, free)
    lb = np.array([f.lo for f in free])
    ub = np.array([f.hi for f in free])

    inv = np.ones_like(y) if w is None else 1.0 / w

    def resid(x: np.ndarray) -> np.ndarray:
        return (envelope(_apply(model, free, x), e) - y) * inv

    try:
        res = least_squares(resid, x0, bounds=(lb, ub), method="trf", x_scale="jac", max_nfev=max_nfev)
    except (ValueError, np.linalg.LinAlgError) as exc:
        return FitResult(False, f"The fit failed: {exc}", model, e=e, y=y)
    fitted = _apply(model, free, res.x)
    note = "" if res.success else f" (the optimiser stopped: {res.message})"
    out = _quality(
        fitted, free, e, y, res, f"Fitted {len(model.components)} component{'s' if len(model.components) != 1 else ''}{note}.", w
    )
    out.warnings.extend(close_components(out.model, (limits or FitLimits()).fwhm_min))
    return out


def _quality(
    fitted: FitModel, free: list[_Free], e: np.ndarray, y: np.ndarray, res: object, message: str, w: np.ndarray | None = None
) -> FitResult:
    model_y = envelope(fitted, e)
    r = y - model_y
    n, p = e.size, len(free)
    rss = float(np.sum(r * r))
    chi2 = float(np.sum((r / w) ** 2)) if w is not None else rss
    tss = float(np.sum((y - y.mean()) ** 2))
    metrics = {
        "r2": 1.0 - rss / tss if tss > 0 else float("nan"),
        "rms": math.sqrt(rss / n),
        "noise": noise_sigma(y),
        "abbe": abbe(r if w is None else r / w),
        "n_points": float(n),
        "n_free": float(p),
        "bic": bic(chi2, n, p, weighted=w is not None),
        "weighted": 1.0 if w is not None else 0.0,
    }
    if w is not None and n > p:
        metrics["chi2_red"] = chi2 / (n - p)
    sigma: dict[str, float] = {}
    warnings: list[str] = []
    area_cov: list[list[float]] | None = None
    if res is not None and p and n > p:
        jac = np.asarray(res.jac, dtype=float)  # type: ignore[attr-defined]
        s2 = chi2 / (n - p)  # weighted: the covariance is scaled by χ²_red (as least-squares tools do by default)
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


#: a free value within this share of its bound's span counts as "at limit" (the area's test)
AT_LIMIT_FRACTION = 1e-3
#: round 1122d: a free centre or FWHM within this many eV of its bound counts as "at limit" (the user's 0.001 eV)
AT_LIMIT_EV = 1e-3


def components_at_limit(model: FitModel, lo_eV: float, hi_eV: float, limits: FitLimits | None = None) -> dict[str, list[str]]:
    """``{cid: ["centre min", "FWHM max", "area 0", ...]}``: the free values of each component that ended on a bound (centre window or
    fit range, FWHM bounds, area ≥ 0), for the amber "at limit" flag (round 1122c). Fixed and linked values are never at a limit."""
    out: dict[str, list[str]] = {}
    for c in model.components:
        hits: list[str] = []
        if c.center_ref is None and not c.fix_center:
            a, b = center_bounds(c, lo_eV, hi_eV)
            tol = AT_LIMIT_EV
            if c.center - a <= tol:
                hits.append("centre min")
            elif b - c.center <= tol:
                hits.append("centre max")
        if c.fwhm_ref is None and not c.fix_fwhm:
            a, b = fwhm_bounds(c, limits)
            tol = AT_LIMIT_EV
            if c.fwhm - a <= tol:
                hits.append("FWHM min")
            elif b - c.fwhm <= tol:
                hits.append("FWHM max")
        if c.area_ref is None and not c.fix_area and c.area <= AT_LIMIT_FRACTION * 0.1 * max(1.0, sum(abs(x.area) for x in model.components)):
            hits.append("area 0")
        if hits:
            out[c.cid] = hits
    return out


def component_label(c: Component) -> str:
    """How a component is named in link texts: its chemical-state name, else its name."""
    return c.state or c.name


def link_dependents(model: FitModel, cid: str) -> list[Component]:
    """The components whose centre, area or FWHM follows ``cid`` (a FWHM shared by the whole region is not counted: removing its
    anchor moves the group to its next member)."""
    shared = shared_fwhm_anchor(model) is not None
    return [
        c for c in model.components
        if c.cid != cid and (c.center_ref == cid or c.area_ref == cid or (c.fwhm_ref == cid and not shared))
    ]  # fmt: skip


def describe_links(model: FitModel, c: Component) -> dict[str, str]:
    """``{"centre": "→ PS4 3- +1.30 eV", "area": "→ PS4 3- ×0.50", "fwhm": "= PS4 3-"}``: the links of one component, in the words
    of the table and the hover (round 1122c). A locked centre is ``"locked"``; a free value is left out."""
    out: dict[str, str] = {}
    ref = model.by_id(c.center_ref) if c.center_ref else None
    if ref is not None:
        out["centre"] = f"→ {component_label(ref)} {c.center_offset:+.2f} eV"
    elif c.fix_center:
        out["centre"] = "locked"
    ref = model.by_id(c.area_ref) if c.area_ref else None
    if ref is not None:
        out["area"] = f"→ {component_label(ref)} ×{c.area_ratio:.3g}"
    if shared_fwhm_anchor(model) is not None:
        out["fwhm"] = "shared (region)"
    elif c.fwhm_ref and model.by_id(c.fwhm_ref) is not None:
        out["fwhm"] = f"= {component_label(model.by_id(c.fwhm_ref))}"  # type: ignore[arg-type]
    return out


def close_components(model: FitModel, min_separation_eV: float) -> list[str]:
    """A warning for every pair of components of the region whose centres are closer than ``min_separation_eV`` (the smallest FWHM
    allowed, 0.5 eV by default): two peaks that close cannot be told apart at this resolution (answer 4 of the 14e review). For
    doublets the 2p3/2 centres are compared (their partners follow at the same splitting)."""
    out = []
    comps = model.components
    for i, a in enumerate(comps):
        for b in comps[i + 1 :]:
            d = abs(a.center - b.center)
            if d < min_separation_eV:
                out.append(
                    f"{a.name} and {b.name} are {d:.2f} eV apart, closer than the smallest FWHM ({min_separation_eV:g} eV): "
                    "likely over-fitting (remove one, or fix their offset)."
                )
    return out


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


@dataclass(frozen=True)
class DetectSettings:
    """How a peak is found: it must rise above ``min_sigma`` noise σ and ``min_fraction`` of the highest point of the data smoothed
    over ``smooth`` points. ``WEAK`` lowers both and smooths more (the "Weak signal" option, user's request 2026-11-16 C)."""

    min_sigma: float = SUGGEST_MIN_SIGMA
    min_fraction: float = SUGGEST_MIN_FRACTION
    smooth: int = 5


NORMAL = DetectSettings()
WEAK = DetectSettings(min_sigma=3.0, min_fraction=0.01, smooth=9)
#: a doublet partner is recognised when a second maximum sits one splitting (± this, eV) above a first, no higher than it
PARTNER_TOLERANCE_EV = 0.3


def _sorted_finite(e: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    e = np.asarray(e, dtype=float)
    y = np.asarray(y, dtype=float)
    keep = np.isfinite(e) & np.isfinite(y)
    order = np.argsort(e[keep])
    return e[keep][order], y[keep][order]


def _seed_fwhm(width: float, limits: FitLimits | None) -> float:
    lim = limits or FitLimits()
    lo_w, hi_w = max(START_FWHM_MIN, lim.fwhm_min), min(START_FWHM_MAX, lim.fwhm_max)
    return min(max(width, lo_w), max(hi_w, lo_w))


def _next_name(line: str, taken: set[str], k: int) -> str:
    name = f"{line} #{k}"
    while name in taken:
        k += 1
        name = f"{line} #{k}"
    taken.add(name)
    return name


def find_peaks_seeds(
    e: np.ndarray,
    y: np.ndarray,
    doublet: DoubletDefault | None,
    settings: DetectSettings = NORMAL,
) -> list[tuple[float, float, float]]:
    """The peaks of the (background-subtracted) data as ``(centre, height, measured FWHM)``, highest first.

    A peak is a maximum of the smoothed data whose prominence rises above the threshold of ``settings``; its FWHM is measured at half
    its prominence (both sides). On a doublet line, a maximum that sits one splitting (within the table's bounds ± 0.3 eV) above
    another and is not higher than it is that peak's 2p1/2 partner: it is dropped, so the pair gives ONE doublet seed."""
    from scipy.signal import find_peaks, peak_widths

    e, y = _sorted_finite(e, y)
    if e.size < 5:
        return []
    s = moving_mean(y, settings.smooth)
    top = float(np.max(s))
    if not top > 0:
        return []
    floor = max(settings.min_sigma * noise_sigma(y), settings.min_fraction * top)
    idx, _props = find_peaks(s, prominence=floor)
    if idx.size == 0:
        return []
    step = float(np.median(np.diff(e)))
    widths = peak_widths(s, idx, rel_height=0.5)[0] * step
    peaks = [(float(e[i]), float(s[i]), float(w)) for i, w in zip(idx, widths, strict=True)]
    if doublet is not None:
        lo = (doublet.splitting_min if doublet.splitting_min is not None else doublet.splitting_eV) - PARTNER_TOLERANCE_EV
        hi = (doublet.splitting_max if doublet.splitting_max is not None else doublet.splitting_eV) + PARTNER_TOLERANCE_EV
        partners: set[int] = set()
        for i, (c1, h1, _w1) in enumerate(peaks):
            if i in partners:
                continue
            for j in range(i + 1, len(peaks)):
                c2, h2, _w2 = peaks[j]
                if j not in partners and lo <= c2 - c1 <= hi and h2 <= h1:
                    partners.add(j)
                    break
        peaks = [p for k, p in enumerate(peaks) if k not in partners]
    return sorted(peaks, key=lambda p: -p[1])


def seed_components(
    e: np.ndarray,
    y: np.ndarray,
    line: str,
    doublet: DoubletDefault | None,
    shape: str = DEFAULT_SHAPE,
    mix: float = DEFAULT_MIX,
    limits: FitLimits | None = None,
    settings: DetectSettings = NORMAL,
) -> list[Component]:
    """One start component per peak of ``find_peaks_seeds`` (a doublet on a doublet line), highest first, each with the FWHM measured
    on its own peak (bounded) and the area of that height."""
    out = []
    taken: set[str] = set()
    for k, (centre, height, width) in enumerate(find_peaks_seeds(e, y, doublet, settings), start=1):
        fwhm = _seed_fwhm(width, limits)
        comp = Component(f"c{k}", _next_name(line, taken, k), centre, fwhm, mix, area_for_height(shape, fwhm, mix, height), shape)
        out.append(comp.apply_doublet(doublet))
    return out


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
    settings: DetectSettings = NORMAL,
) -> list[Component]:
    """New components at the largest maxima of what the model does not explain yet (greedy: place one, subtract it, look again).

    A maximum counts when it rises above the threshold of ``settings``; ``force`` places one component at the largest maximum even
    below that (the "Add component" button). Doublet lines get doublets. The FWHM is measured on the residual peak (bounded)."""
    e, y = _sorted_finite(e, y)
    if e.size < 5:
        return []
    sigma = noise_sigma(y)
    floor = max(settings.min_sigma * sigma, settings.min_fraction * float(np.max(moving_mean(y, settings.smooth))))
    work = FitModel(list(model.components))
    new: list[Component] = []
    taken = {c.name for c in model.components}
    for _ in range(max_new):
        s = moving_mean(y - envelope(work, e), settings.smooth)
        i = int(np.argmax(s))
        h = float(s[i])
        if h <= 0 or (h < floor and not (force and not new)):
            break
        comp = _component_at(e, s, i, h, work, line, doublet, taken, len(model.components) + len(new) + 1, shape, mix, limits)
        new.append(comp)
        work.components.append(comp)
        if force and len(new) == 1 and h < floor:
            break
    return new


def _measured_width(e: np.ndarray, s: np.ndarray, i: int) -> float:
    """FWHM of the maximum ``i`` of ``s``: twice the narrower of the two half widths at half height (the other side may hold a
    neighbour or a doublet partner); ``START_FWHM_MAX`` when neither side drops to half."""
    half = s[i] / 2.0
    hw = []
    j = i
    while j > 0 and s[j] > half:
        j -= 1
    if j < i and s[j] <= half:
        x = e[j] + (half - s[j]) * (e[j + 1] - e[j]) / (s[j + 1] - s[j]) if s[j + 1] != s[j] else e[j]
        hw.append(float(e[i] - x))
    j = i
    while j < s.size - 1 and s[j] > half:
        j += 1
    if j > i and s[j] <= half:
        x = e[j - 1] + (half - s[j - 1]) * (e[j] - e[j - 1]) / (s[j] - s[j - 1]) if s[j] != s[j - 1] else e[j]
        hw.append(float(x - e[i]))
    return 2.0 * min(hw) if hw else START_FWHM_MAX


def _component_at(
    e: np.ndarray, s: np.ndarray, i: int, h: float, work: FitModel, line: str, doublet: DoubletDefault | None, taken: set[str],
    k: int, shape: str, mix: float, limits: FitLimits | None,
) -> Component:  # fmt: skip
    fwhm = _seed_fwhm(_measured_width(e, s, i), limits)
    cid = FitModel(work.components).next_id()
    comp = Component(cid, _next_name(line, taken, k), float(e[i]), fwhm, mix, area_for_height(shape, fwhm, mix, h), shape)
    return comp.apply_doublet(doublet)


def place_component(
    e: np.ndarray,
    y: np.ndarray,
    model: FitModel,
    at_eV: float,
    line: str,
    doublet: DoubletDefault | None,
    shape: str = DEFAULT_SHAPE,
    mix: float = DEFAULT_MIX,
    limits: FitLimits | None = None,
) -> Component:
    """"Place peak": a component (a doublet on a doublet line) whose 2p3/2 sits at ``at_eV`` (stored axis), with the height of what
    the model leaves unexplained there (or of the data when nothing is left) and the FWHM measured on that local peak."""
    e, y = _sorted_finite(e, y)
    if e.size < 5:
        raise FitError("The fit range holds fewer than 5 points.")
    if not (e[0] <= at_eV <= e[-1]):
        raise FitError(f"{at_eV:.2f} eV is outside the fit range ({e[0]:.2f}–{e[-1]:.2f} eV).")
    s = moving_mean(y - envelope(model, e), 5)
    i = int(np.argmin(np.abs(e - at_eV)))
    h = float(s[i])
    if not h > 0:
        s = moving_mean(y, 5)
        h = max(float(s[i]) * 0.5, 1e-9)
    taken = {c.name for c in model.components}
    comp = _component_at(e, s, i, h, model, line, doublet, taken, len(model.components) + 1, shape, mix, limits)
    comp.center = float(at_eV)
    return comp


def detect_and_fit(
    e: np.ndarray,
    y: np.ndarray,
    line: str,
    doublet: DoubletDefault | None,
    max_n: int = SUGGEST_MAX,
    shape: str = DEFAULT_SHAPE,
    mix: float = DEFAULT_MIX,
    limits: FitLimits | None = None,
    sigma: np.ndarray | None = None,
    settings: DetectSettings = NORMAL,
) -> FitResult:
    """"Detect peaks" (user's requests of 2026-11-16, B and C).

    1. Find every peak that stands out (``find_peaks_seeds``): FWHM measured on each, doublet partners merged into one doublet.
    2. Fit the k highest of them together, from their own start values, for k = 1, 2, …: the model with one more component is
       kept only when its BIC is lower (ΔBIC < 0).
    3. When the peaks are used up, add components where the residual still stands out (``suggest_components``), same rule.
    The first model that does not lower the BIC ends the search (it stays in ``candidates``), as do ``max_n`` and the lack of a
    further maximum; then one more component at the largest residual is fitted for comparison only (never kept).

    Weighted (``sigma``): the search itself runs unweighted (which components, from which start values), and each model is then
    refitted weighted from its unweighted fit; the weighted fit gives the values, the quality and the BIC that decides. (Searching
    with weighted fits lands in worse minima on the real spectra: 162 S 2p, 3 doublets, χ²/dof 4.28 against 1.60.)"""

    def trial_of(start: FitModel) -> tuple[FitResult, FitResult]:
        plain = _fit_once(e, y, start, 4000, limits, None)
        if sigma is None or not plain.ok:
            return plain, plain
        return plain, _fit_once(e, y, plain.model, 4000, limits, sigma)

    seeds = seed_components(e, y, line, doublet, shape, mix, limits, settings)
    model = FitModel()
    best: FitResult | None = None
    candidates: list[Candidate] = []
    stop = ""
    for k in range(1, max_n + 1):
        if k <= len(seeds):
            start = FitModel([replace(c) for c in seeds[:k]])
        else:
            new = suggest_components(e, y, model, line, doublet, max_new=1, shape=shape, mix=mix, limits=limits, settings=settings)
            if not new:
                stop = "no further peak stands out of the noise"
                if best is not None:
                    extra = suggest_components(
                        e, y, model, line, doublet, max_new=1, shape=shape, mix=mix, force=True, limits=limits, settings=settings
                    )
                    trial = trial_of(FitModel([*model.components, *extra]))[1] if extra else None
                    if trial is not None and trial.ok:
                        b = trial.metrics["bic"]
                        note = "no peak stands out of the noise there: ΔBIC for information only (add a component with Place peak)"
                        candidates.append(
                            Candidate(len(trial.model.components), b, b - best.metrics["bic"], False, trial, note, info_only=True)
                        )
                break
            start = FitModel([*model.components, *new])
        plain, trial = trial_of(start)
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
        best, model = trial, plain.model
    else:
        stop = f"at most {max_n} components"
    if best is None:
        return FitResult(False, "No peak stands out of the noise in the fit range: try Weak signal, or Place peak.", FitModel())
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
    "FWHM_AUTO_CEILING_EV",
    "FWHM_DEFAULT_HI_X",
    "FWHM_DEFAULT_LO_X",
    "FWHM_MAX_EV",
    "FWHM_MIN_EV",
    "LATE_FIELD_DEFAULTS",
    "NORMAL",
    "PEAK_KINDS",
    "WEAK",
    "Candidate",
    "Component",
    "DetectSettings",
    "FitError",
    "FitLimits",
    "FitModel",
    "FitResult",
    "abbe",
    "bic",
    "center_bounds",
    "close_components",
    "component_curve",
    "component_label",
    "component_line",
    "components_at_limit",
    "components_table",
    "default_fwhm_bounds",
    "describe_links",
    "detect_and_fit",
    "envelope",
    "find_peaks_seeds",
    "fit_region",
    "fwhm_bounds",
    "is_s_level",
    "link_dependents",
    "measured_peak_fwhm",
    "no_doublet_message",
    "place_component",
    "poisson_sigma",
    "seed_components",
    "share_fwhm",
    "shared_fwhm_anchor",
    "suggest_components",
    "transfer_names",
    "validate_model",
    "with_center_window",
]


def measured_peak_fwhm(e: np.ndarray, y: np.ndarray, limits: FitLimits | None = None) -> float:
    """The FWHM of the highest peak of ``y`` (smoothed over 5 points; the narrower half width doubled, so a doublet partner or a
    neighbour on one side does not widen it), inside the project's FWHM limits: the start width of seeded components."""
    e = np.asarray(e, dtype=float)
    s = moving_mean(np.asarray(y, dtype=float), 5)
    if s.size < 3:
        return _seed_fwhm(START_FWHM_MAX, limits)
    return _seed_fwhm(_measured_width(e, s, int(np.argmax(s))), limits)
