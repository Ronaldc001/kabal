"""Rate steps of a cycling experiment, detected from the measured current (Phase 12a/12b, ``docs/phase_12_rate_capability_design.md``).

The technique name is never used: every half-cycle gets its median |I| over the points under current; half-cycles of one direction are
clustered on a log scale (two currents are the same rate when they agree within ``tolerance``, default ±5 %); a **rate step** is a
run of consecutive cycles with the same (charge cluster, discharge cluster). When the programmed protocol is known (EC-Lab ``.mps``,
``ProgrammedSegment``), a new technique that programs an explicit current starts a new step (techniques without a programmed current,
e.g. Modulo Bat in ``C / N`` mode, never split a run), the step is labelled with the programmed current, and a measured current that
differs from it by more than ``PROGRAMMED_TOLERANCE`` (5 %) is reported on the step.

Roles are suggestions (amber until the user confirms; review answers of 2026-11-04, section 15.6 of the design):

* ``formation``: the first step, when the next step repeats its current;
* ``recovery``: the first step after the highest-current step that **returns to the first step's current** (±5 %);
* ``post_rate``: any other step after the highest-current step (e.g. the start of long-term cycling at a lower current). It is shown
  separately and is never used for recovery or rate retention;
* ``rate`` otherwise. A protocol that starts at its highest current (descending rates) has no recovery and no post-rate step.

A step whose half-cycles pass almost no charge (median below ``NO_CAPACITY_SHARE`` of the largest step's, e.g. the 20 µA step of the
BCD series that hits the voltage limit within 3 points) is flagged ``no_capacity``: it is plotted as measured with hollow markers and
the note ``NO_CAPACITY_NOTE``.

1C is the theoretical capacity × active mass (:func:`resolve_one_c`): the experiment's own value typed by the user, else the
composition's capacity from the project's composition dictionary. The battery capacity stored in an EC-Lab file is never used
(it is an EC-Lab default the user never set). C-rates are written ``C/n`` below 1C and ``nC`` at or above it. Pure module.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.model import CURRENT_COL, CYCLE_COL, HALF_CYCLE_COL, STEP_TYPE_COL, TIME_COL, VOLTAGE_COL
from kabal.core.segmentation import detect_holds

DEFAULT_TOLERANCE = 0.05
PROGRAMMED_TOLERANCE = 0.05
REST_THRESHOLD_A = 1e-9
#: a step passes "no usable capacity" when its median half-cycle charge is below this share of the largest step's
NO_CAPACITY_SHARE = 0.02
#: ... AND its half-cycles reach a voltage limit within this many points (review answer 16.3-2); only the first condition: "low capacity"
NO_CAPACITY_MAX_POINTS = 5
#: a half-cycle "reaches the voltage limit" when it ends within this of the experiment's highest (charge) / lowest (discharge) voltage
VOLTAGE_LIMIT_TOL_V = 0.02
NO_CAPACITY_NOTE = "no usable capacity (voltage limit reached)"
LOW_CAPACITY_NOTE = "low capacity"

ROLE_RATE = "rate"
ROLE_RECOVERY = "recovery"
ROLE_FORMATION = "formation"
ROLE_POST_RATE = "post_rate"
#: how a role is written next to a step's label (``rate`` has no word)
ROLE_TEXT = {ROLE_RATE: "", ROLE_RECOVERY: "recovery", ROLE_FORMATION: "formation", ROLE_POST_RATE: "post-rate"}

#: The Cycles control (review answer 16.3-b: one control). With two or more rate steps it applies within each selected step.
CYCLE_MODES = ("all", "first", "last", "one", "pick")
#: How Compare matches steps across cells (review answer 16.3-4)
MATCH_BY = ("c_rate", "current")
#: "Colour by" of the profile / dQ/dV plots
RATE_COLOR_BY = ("cycle", "current")


@dataclass(frozen=True)
class ProgrammedSegment:
    """A programmed technique and the time it covers on the experiment's time axis (from an ``.mps`` and the member file)."""

    t_start_s: float
    t_end_s: float
    current_A: float | None  # |I| programmed (None: mode not converted, e.g. C/N)
    technique_index: int | None = None
    filename: str = ""


@dataclass
class RateStep:
    """One rate step: cycles ``start_cycle``..``end_cycle`` (global numbering) at one current."""

    index: int
    start_cycle: int
    end_cycle: int
    current_A: float
    charge_A: float | None
    discharge_A: float | None
    role: str = ROLE_RATE
    programmed_A: float | None = None
    technique_index: int | None = None
    filename: str = ""
    c_rate: float | None = None
    label: str = ""
    warnings: list[str] = field(default_factory=list)
    #: median charge passed per half-cycle (discharge when there is one), Ah; and the "no usable capacity" flag
    capacity_Ah: float | None = None
    no_capacity: bool = False
    #: below NO_CAPACITY_SHARE of the largest step, but its half-cycles do not stop at a voltage limit within a few points
    low_capacity: bool = False
    #: share of its half-cycles that end at a voltage limit within NO_CAPACITY_MAX_POINTS points (0..1)
    limit_share: float = 0.0
    #: share of the charge passed in potentiostatic holds (CV part of CC-CV, or a CA hold), per direction (0..1; 0 without holds)
    hold_share_charge: float = 0.0
    hold_share_discharge: float = 0.0
    #: the role was confirmed (or set) by the user through the experiment's rate settings (Phase 12e); a suggestion otherwise
    role_confirmed: bool = False

    @property
    def n_cycles(self) -> int:
        return self.end_cycle - self.start_cycle + 1

    @property
    def nominal_A(self) -> float:
        """The step's current for labels and matching: the programmed one when known, else the measured median."""
        return self.programmed_A or self.current_A

    @property
    def cycles(self) -> list[int]:
        return list(range(self.start_cycle, self.end_cycle + 1))


@dataclass(frozen=True)
class OneC:
    """The 1C basis of an experiment: ``capacity_Ah`` = ``theoretical_mAh_g`` × ``mass_g`` and where the capacity came from."""

    capacity_Ah: float | None
    theoretical_mAh_g: float | None
    mass_g: float | None
    source: str  # "typed" (a 1C typed in the plot options) | "user" (the experiment's own capacity) | "composition" (the dictionary) | "none"
    #: what one gram refers to (the dictionary entry's basis, e.g. "CAM" = V2S3 + Li2S without electrolyte or additives) and where
    #: the value comes from (e.g. "group spreadsheet"; "experiment" for a typed value)
    basis: str = ""
    detail: str = ""

    @property
    def known(self) -> bool:
        return self.capacity_Ah is not None and self.capacity_Ah > 0


# ------------------------------------------------------------------------------------------------------------------ formatting


def _round_sig_half_up(value: float, sig: int) -> float:
    """``value`` rounded to ``sig`` significant figures, halves away from zero (145 -> 150 at 2, 14.45 -> 14)."""
    from decimal import ROUND_HALF_UP, Decimal

    if value == 0 or not math.isfinite(value):
        return value
    d = Decimal(repr(value))
    exp = d.adjusted() - sig + 1
    return float(d.quantize(Decimal(1).scaleb(exp), rounding=ROUND_HALF_UP))


def format_current(current_A: float | None, sig: int = 3) -> str:
    """``2e-6`` -> ``2 µA``, ``1.5e-3`` -> ``1.5 mA`` (``sig`` significant figures, trailing zeros dropped); ``—`` when unknown."""
    if current_A is None or not math.isfinite(current_A) or current_A <= 0:
        return "—"
    current_A = _round_sig_half_up(current_A, sig)
    for factor, unit in ((1.0, "A"), (1e-3, "mA"), (1e-6, "µA"), (1e-9, "nA")):
        if current_A >= factor * 0.9995:
            value = current_A / factor
            break
    else:
        value, unit = current_A / 1e-12, "pA"
    text = f"{value:.{sig}g}"
    if "e" in text:
        text = f"{value:.0f}"
    return f"{text} {unit}"


def format_c_rate(c_rate: float | None) -> str:
    """The label of a rate, 2 significant figures (review answer 16.3-1): ``C/n`` below 1C with n = 1 / rate rounded to an integer, then
    to 2 significant figures, halves up (2 µA / 0.289 mA: n = 144.5 -> 145 -> ``C/150``; 1 µA: 289 -> ``C/290``); ``nC`` at or above 1C
    (``1C``, ``1.5C``, ``12C``). ``—`` when unknown. The exact value is :func:`format_c_rate_exact` (tooltips, the step table)."""
    if c_rate is None or not math.isfinite(c_rate) or c_rate <= 0:
        return "—"
    if c_rate < 1.0:
        n = math.floor(1.0 / c_rate + 0.5)
        if n <= 1:
            return "1C"
        return f"C/{int(_round_sig_half_up(float(n), 2))}"
    text = f"{_round_sig_half_up(c_rate, 2):g}"
    return f"{text}C"


def format_c_rate_exact(c_rate: float | None) -> str:
    """The exact rate: ``C/144.5`` (n to 4 significant figures) below 1C, ``1.234C`` above; ``—`` when unknown."""
    if c_rate is None or not math.isfinite(c_rate) or c_rate <= 0:
        return "—"
    if c_rate < 1.0:
        return f"C/{1.0 / c_rate:.4g}"
    return f"{c_rate:.4g}C"


#: How a current is written in labels, notes and legends (2026-11-19). ``auto`` is the original ``2 µA · C/150``; the others show one
#: quantity: the current, the C-rate as a fraction (``C/20``) or a decimal (``0.05C``), or the current density in mA cm⁻² (needs the
#: electrode area; it is NOT the areal capacity, mAh cm⁻²).
CURRENT_FORMATS = ("auto", "current", "c_fraction", "c_decimal", "density")
CURRENT_FORMAT_LABELS = {
    "auto": "Current · C-rate",
    "current": "Current (µA / mA)",
    "c_fraction": "C-rate fraction (C/20)",
    "c_decimal": "C-rate decimal (0.05C)",
    "density": "Current density (mA cm⁻²)",
}


def format_c_rate_decimal(c_rate: float | None) -> str:
    """``0.05C`` / ``1.5C``: the rate as a decimal number of C, 2 significant figures; ``—`` when unknown."""
    if c_rate is None or not math.isfinite(c_rate) or c_rate <= 0:
        return "—"
    text = f"{_round_sig_half_up(c_rate, 2):g}"
    if "e" in text:
        text = f"{c_rate:.6f}".rstrip("0").rstrip(".")
    return f"{text}C"


def format_current_density(current_A: float | None, area_cm2: float | None) -> str:
    """``0.2 mA cm⁻²`` (2 significant figures); ``—`` without a current or an electrode area."""
    if not current_A or not area_cm2 or area_cm2 <= 0 or not math.isfinite(current_A):
        return "—"
    value = abs(current_A) * 1000.0 / area_cm2
    text = f"{_round_sig_half_up(value, 2):g}"
    if "e" in text:
        text = f"{value:.6f}".rstrip("0").rstrip(".")
    return f"{text} mA cm⁻²"


C_RATE_FORMATS = ("c_fraction", "c_decimal")  #: the current formats that need 1C


def one_c_gap(one_c: OneC) -> str:
    """What a C-rate label is missing, or ``""`` when 1C is known: the composition's capacity in the dictionary (or a typed theoretical
    capacity) and / or the active mass (1C = theoretical capacity x active mass)."""
    if one_c.known:
        return ""
    need_capacity = not (one_c.theoretical_mAh_g and one_c.theoretical_mAh_g > 0)
    need_mass = not (one_c.mass_g and one_c.mass_g > 0)
    parts = []
    if need_capacity:
        parts.append("composition capacity in the dictionary")
    if need_mass:
        parts.append("active mass")
    return "needs " + " and ".join(parts) if parts else "needs a theoretical capacity and an active mass"


def one_c_source_text(one_c: OneC, composition: str | None = None) -> str:
    """Where 1C comes from, as the plot options say it: ``typed here`` / ``dictionary: <composition>`` / ``missing``
    (a theoretical capacity typed in the metadata editor: ``typed capacity``)."""
    if not one_c.known:
        return "missing"
    if one_c.source == "typed":
        return "typed here"
    if one_c.source == "composition":
        return f"dictionary: {composition}" if composition else "dictionary"
    return "typed capacity" if one_c.source == "user" else one_c.source


def one_c_text(one_c: OneC, composition: str | None = None) -> str:
    """``1C = 0.289 mA (dictionary: LFP)``; empty when 1C is unknown."""
    if not one_c.known or one_c.capacity_Ah is None:
        return ""
    return f"1C = {format_current(one_c.capacity_Ah)} ({one_c_source_text(one_c, composition)})"


def apply_typed_one_c(base: OneC, typed_mA: float | None) -> OneC:
    """The 1C of an experiment with the manual value on top: a typed 1C (mA, = mAh for one hour) wins over the capacity the
    dictionary or a typed theoretical capacity gives (``base``, :func:`resolve_one_c`); the other fields of ``base`` are kept."""
    value = _positive(typed_mA)
    if value is None:
        return base
    return OneC(value * 1e-3, base.theoretical_mAh_g, base.mass_g, "typed", base.basis, base.detail)


def rate_label(step: RateStep, fmt: str = "auto", area_cm2: float | None = None) -> str:
    """The label of a step in the chosen format. A format that cannot be written (no C-rate, no area) falls back to the current."""
    if fmt == "current":
        return step_current_text(step)
    if fmt == "c_fraction" and step.c_rate:
        return format_c_rate(step.c_rate)
    if fmt == "c_decimal" and step.c_rate:
        return format_c_rate_decimal(step.c_rate)
    if fmt == "density":
        text = format_current_density(step.nominal_A, area_cm2)
        if text != "—":
            return text
    return step_label(step) if fmt == "auto" else step_current_text(step)


def relabel_steps(steps: list[RateStep], fmt: str = "auto", area_cm2: float | None = None) -> list[RateStep]:
    """Copies of ``steps`` whose label is written in ``fmt`` (the cached steps are never changed); unchanged for ``auto``."""
    if fmt == "auto" or fmt not in CURRENT_FORMATS:
        return steps
    return [RateStep(**{**s.__dict__, "label": rate_label(s, fmt, area_cm2)}) for s in steps]


def step_current_text(step: RateStep) -> str:
    """The current a label shows: the programmed current (EC-Lab ``.mps``) when known, else the measured median rounded to 2 significant
    figures (``5.01 µA`` -> ``5 µA``); the exact measured value goes in the tooltip (:func:`step_tooltip`)."""
    if step.programmed_A:
        return format_current(step.programmed_A)
    return format_current(step.current_A, sig=2)


def step_label(step: RateStep) -> str:
    """``2 µA · C/150`` when the C-rate is known, else ``2 µA``."""
    current = step_current_text(step)
    if step.c_rate is not None and math.isfinite(step.c_rate) and step.c_rate > 0:
        return f"{current} · {format_c_rate(step.c_rate)}"
    return current


def current_note(steps: Sequence[RateStep], fmt: str = "auto", area_cm2: float | None = None) -> str:
    """The footer note in the chosen format (:data:`CURRENT_FORMATS`): ``auto`` is :func:`_current_note_auto`; any other format lists
    that one quantity per step (``Current: C/20``, ``Currents: 0.05C, 0.1C, 0.2C``), each once, in step order."""
    if fmt == "auto" or fmt not in CURRENT_FORMATS:
        return _current_note_auto(steps)
    texts: list[str] = []
    for st in steps:
        t = rate_label(st, fmt, area_cm2)
        if t != "—" and t not in texts:
            texts.append(t)
    if not texts:
        return ""
    return f"Current: {texts[0]}" if len(texts) == 1 else f"Currents: {', '.join(texts)}"


def _current_note_auto(steps: Sequence[RateStep]) -> str:
    """The muted footer note of the cycling plots: the current the plotted steps ran at (never drawn inside a plot).

    One current: ``Current: 2 µA · C/150`` (the C-rate only when 1C is known). Several steps: ``Currents: 2, 5, 10, 20 µA (C/150–C/14)``
    (the currents in step order, each once, written with one unit when they share it; the C-rate range from the slowest to the fastest
    step). Each current is the programmed one when known, else the measured median to 2 significant figures (:func:`step_current_text`).
    Empty when there is no step with a current."""
    texts: list[str] = []
    for st in steps:
        t = step_current_text(st)
        if t != "—" and t not in texts:
            texts.append(t)
    if not texts:
        return ""
    rates = [st.c_rate for st in steps if st.c_rate is not None and math.isfinite(st.c_rate) and st.c_rate > 0]
    if len(texts) == 1:
        first_rate = next((st.c_rate for st in steps if st.c_rate and step_current_text(st) == texts[0]), None)
        return f"Current: {texts[0]} · {format_c_rate(first_rate)}" if first_rate else f"Current: {texts[0]}"
    parts = [t.rsplit(" ", 1) for t in texts]
    if all(len(pt) == 2 for pt in parts) and len({pt[1] for pt in parts}) == 1:
        listed = ", ".join(pt[0] for pt in parts) + f" {parts[0][1]}"
    else:
        listed = ", ".join(texts)
    if rates:
        lo, hi = format_c_rate(min(rates)), format_c_rate(max(rates))
        listed += f" ({lo})" if lo == hi else f" ({lo}–{hi})"
    return f"Currents: {listed}"


def step_display_label(step: RateStep) -> str:
    """The label with its role: ``post-rate · 1 µA · C/290``, ``2 µA · C/150 · recovery``, ``2 µA · formation``, or the label."""
    label = step.label or step_label(step)
    if step.role == ROLE_POST_RATE:
        return f"post-rate · {label}"
    word = ROLE_TEXT.get(step.role, "")
    return f"{label} · {word}" if word else label


def step_tooltip(step: RateStep) -> str:
    """The exact values behind a label: programmed and measured currents, the exact C-rate and the cycles."""
    parts = []
    if step.programmed_A:
        parts.append(f"programmed {format_current(step.programmed_A, sig=4)}")
    parts.append(f"measured {format_current(step.current_A, sig=3)}")
    if step.c_rate:
        parts.append(format_c_rate_exact(step.c_rate))
    parts.append(f"cycles {step.start_cycle}–{step.end_cycle}")
    if step.no_capacity:
        parts.append(NO_CAPACITY_NOTE)
    elif step.low_capacity:
        parts.append(LOW_CAPACITY_NOTE)
    return " · ".join(parts)


# ------------------------------------------------------------------------------------------------------------------- detection


def hold_mask(df: pd.DataFrame) -> np.ndarray:
    """Hold points of a segmented frame: the stored ``cv_*`` step types, or (older imports without them) :func:`detect_holds` on read."""
    n = len(df)
    if n == 0 or HALF_CYCLE_COL not in df.columns:
        return np.zeros(n, dtype=bool)
    if STEP_TYPE_COL in df.columns:
        stored = df[STEP_TYPE_COL].astype(str).str.startswith("cv_").to_numpy()
        if stored.any():
            return stored
    if VOLTAGE_COL not in df.columns:
        return np.zeros(n, dtype=bool)
    return detect_holds(
        df[VOLTAGE_COL].to_numpy(dtype=float), df[CURRENT_COL].to_numpy(dtype=float), df[HALF_CYCLE_COL].to_numpy()
    )


#: a step whose holds carry more than this share of its charge gets an information note (design section 9)
HOLD_NOTE_SHARE = 0.20


def half_cycle_currents(df: pd.DataFrame) -> pd.DataFrame:
    """One row per half-cycle under current: ``half_cycle``, ``cycle``, ``direction`` (``charge`` / ``discharge``), ``current_A`` (median
    |I| of its constant-current points: hold points are left out), ``n_points``, ``t_start_s``, ``t_end_s``, ``q_Ah`` (charge passed,
    trapezoid on |I| over time, holds included) and ``q_hold_Ah`` (the part passed in holds). ``v_end`` is the voltage of its last point
    under current (NaN without a voltage column). Rest points (|I| <= 1 nA) are ignored."""
    cols = ["half_cycle", "cycle", "direction", "current_A", "n_points", "t_start_s", "t_end_s", "q_Ah", "v_end", "q_hold_Ah"]
    if df is None or df.empty or HALF_CYCLE_COL not in df.columns or CYCLE_COL not in df.columns:
        return pd.DataFrame(columns=cols)
    i = df[CURRENT_COL].to_numpy(dtype=float)
    active = (np.abs(i) > REST_THRESHOLD_A) & (df[HALF_CYCLE_COL].to_numpy() > 0)
    if not active.any():
        return pd.DataFrame(columns=cols)
    hcs = df[HALF_CYCLE_COL].to_numpy()[active]
    t = df[TIME_COL].to_numpy(dtype=float)[active]
    abs_i = np.abs(i[active])
    # trapezoid between consecutive points of the same half-cycle
    seg_q = np.zeros(len(t))
    if len(t) > 1:
        same = hcs[1:] == hcs[:-1]
        dq = 0.5 * (abs_i[1:] + abs_i[:-1]) * np.clip(np.diff(t), 0.0, None) / 3600.0
        seg_q[1:] = np.where(same, dq, 0.0)
    v = df[VOLTAGE_COL].to_numpy(dtype=float)[active] if VOLTAGE_COL in df.columns else np.full(len(t), np.nan)
    hold = hold_mask(df)[active]
    sub = pd.DataFrame(
        {"half_cycle": hcs, "cycle": df[CYCLE_COL].to_numpy()[active], "i": i[active], "abs_i": abs_i, "t": t, "q": seg_q, "v": v,
         "q_hold": np.where(hold, seg_q, 0.0), "abs_i_cc": np.where(hold, np.nan, abs_i)}
    )  # fmt: skip
    g = sub.groupby("half_cycle", sort=True)
    cc_median = g["abs_i_cc"].median()
    out = pd.DataFrame(
        {
            "cycle": g["cycle"].first(),
            "direction": np.where(g["i"].median() > 0, "charge", "discharge"),
            "current_A": cc_median.fillna(g["abs_i"].median()),
            "n_points": g.size(),
            "t_start_s": g["t"].min(),
            "t_end_s": g["t"].max(),
            "q_Ah": g["q"].sum(),
            "v_end": g["v"].last(),
            "q_hold_Ah": g["q_hold"].sum(),
        }
    ).reset_index()
    out = out[out["cycle"] > 0]
    return out[cols].reset_index(drop=True)


def cluster_currents(values: list[float], tolerance: float = DEFAULT_TOLERANCE) -> list[int]:
    """Cluster index of each value: sorted on a log scale, a gap larger than ``log(1 + tolerance)`` starts a new cluster. Clusters are
    numbered by increasing current."""
    if not values:
        return []
    order = np.argsort(values)
    logs = np.log(np.asarray(values, dtype=float)[order])
    gap = math.log(1.0 + tolerance)
    labels_sorted = np.zeros(len(values), dtype=int)
    for k in range(1, len(values)):
        labels_sorted[k] = labels_sorted[k - 1] + (1 if logs[k] - logs[k - 1] > gap else 0)
    out = np.empty(len(values), dtype=int)
    out[order] = labels_sorted
    return out.tolist()


def _segment_of(t_mid: float, segments: list[ProgrammedSegment]) -> int | None:
    for k, s in enumerate(segments):
        if s.t_start_s <= t_mid <= s.t_end_s:
            return k
    return None


def _forced_boundary(prev: int | None, cur: int | None, segments: list[ProgrammedSegment]) -> bool:
    """A new programmed technique starts a new step only when BOTH techniques program an explicit current (EC-Lab ``Set I/C = I``).

    Techniques without a converted current (Modulo Bat in ``C / N`` mode, the linked MB files of T02 / ZQ6) never split a run: there
    the measured current alone decides, so a constant-current experiment split over several techniques stays one step."""
    if prev is None or cur is None or prev == cur:
        return False
    return segments[prev].current_A is not None and segments[cur].current_A is not None


def detect_rate_steps(
    df: pd.DataFrame,
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    one_c_Ah: float | None = None,
    programmed: list[ProgrammedSegment] | None = None,
) -> list[RateStep]:
    """Rate steps of a segmented cycling time series (global ``cycle`` numbering). Empty list when there is no cycle under current.

    ``one_c_Ah``: capacity of 1C (theoretical capacity × active mass) for the C-rate labels; ``programmed``: the programmed techniques on the
    same time axis (a step never spans two of them)."""
    hc = half_cycle_currents(df)
    if hc.empty:
        return []
    segments = sorted(programmed or [], key=lambda s: s.t_start_s)
    for direction in ("charge", "discharge"):
        mask = hc["direction"] == direction
        hc.loc[mask, "cluster"] = cluster_currents(hc.loc[mask, "current_A"].tolist(), tolerance)

    # one key per cycle: (segment, charge cluster, discharge cluster); a missing half is None and matches its neighbours
    per_cycle: list[tuple[int, int | None, int | None, int | None, float, float | None, float | None]] = []
    for cycle, grp in hc.groupby("cycle", sort=True):
        ch = grp[grp["direction"] == "charge"]
        dis = grp[grp["direction"] == "discharge"]
        t_mid = float((grp["t_start_s"].min() + grp["t_end_s"].max()) / 2.0)
        seg = _segment_of(t_mid, segments) if segments else None
        per_cycle.append(
            (
                int(cycle),
                seg,
                int(ch["cluster"].iloc[0]) if len(ch) else None,
                int(dis["cluster"].iloc[0]) if len(dis) else None,
                float(grp["current_A"].median()),
                float(ch["current_A"].median()) if len(ch) else None,
                float(dis["current_A"].median()) if len(dis) else None,
            )
        )

    def same(a: int | None, b: int | None) -> bool:
        return a is None or b is None or a == b

    runs: list[list[tuple]] = []
    for row in per_cycle:
        if runs:
            last = runs[-1][-1]
            prev_ch = next((r[2] for r in reversed(runs[-1]) if r[2] is not None), None)
            prev_dis = next((r[3] for r in reversed(runs[-1]) if r[3] is not None), None)
            if not _forced_boundary(last[1], row[1], segments) and same(row[2], prev_ch) and same(row[3], prev_dis):
                runs[-1].append(row)
                continue
        runs.append([row])

    steps: list[RateStep] = []
    for k, run in enumerate(runs, start=1):
        ch_vals = [r[5] for r in run if r[5] is not None]
        dis_vals = [r[6] for r in run if r[6] is not None]
        all_vals = ch_vals + dis_vals
        current = float(np.median(all_vals)) if all_vals else float(np.median([r[4] for r in run]))
        step = RateStep(
            index=k,
            start_cycle=run[0][0],
            end_cycle=run[-1][0],
            current_A=current,
            charge_A=float(np.median(ch_vals)) if ch_vals else None,
            discharge_A=float(np.median(dis_vals)) if dis_vals else None,
        )
        in_step = hc[(hc["cycle"] >= step.start_cycle) & (hc["cycle"] <= step.end_cycle)]
        q_dis = in_step.loc[in_step["direction"] == "discharge", "q_Ah"]
        q_any = q_dis if len(q_dis) else in_step["q_Ah"]
        step.capacity_Ah = float(q_any.median()) if len(q_any) else None
        step.limit_share = _limit_share(in_step, hc)
        for direction in ("charge", "discharge"):
            part = in_step[in_step["direction"] == direction]
            total = float(part["q_Ah"].sum()) if len(part) else 0.0
            share = float(part["q_hold_Ah"].sum()) / total if total > 0 else 0.0
            setattr(step, f"hold_share_{direction}", share)
            if share > HOLD_NOTE_SHARE:
                step.warnings.append(f"{share * 100:.0f} % of the {direction} capacity comes from the CV hold.")
        seg_idx = run[0][1]
        if seg_idx is not None:
            seg = segments[seg_idx]
            step.programmed_A = seg.current_A
            step.technique_index = seg.technique_index
            step.filename = seg.filename
            if seg.current_A:
                dev = abs(current - seg.current_A) / seg.current_A
                if dev > PROGRAMMED_TOLERANCE:
                    step.warnings.append(
                        f"Measured current {format_current(current)} differs from the programmed "
                        f"{format_current(seg.current_A)} by {dev * 100:.1f} % (technique {seg.technique_index})."
                    )
        steps.append(step)

    _assign_roles(steps, tolerance)
    _flag_no_capacity(steps)
    for s in steps:
        if one_c_Ah and one_c_Ah > 0:
            s.c_rate = s.nominal_A / one_c_Ah  # A / Ah = 1/h
        s.label = step_label(s)
    return steps


def _assign_roles(steps: list[RateStep], tolerance: float) -> None:
    """Formation, recovery and post-rate suggestions (module docstring)."""
    if len(steps) < 2:
        return
    cur = [s.nominal_A for s in steps]
    gap = math.log(1.0 + tolerance)
    if abs(math.log(cur[1] / cur[0])) <= gap:
        steps[0].role = ROLE_FORMATION
    k_max = int(np.argmax(cur))
    if k_max == 0:
        return  # descending protocol: no step "after the highest current" to classify
    recovered = False
    for k in range(k_max + 1, len(steps)):
        if not recovered and abs(math.log(cur[k] / cur[0])) <= gap:
            steps[k].role = ROLE_RECOVERY
            recovered = True
        else:
            steps[k].role = ROLE_POST_RATE


def _limit_share(in_step: pd.DataFrame, hc: pd.DataFrame) -> float:
    """Share of a step's half-cycles that stop at a voltage limit within ``NO_CAPACITY_MAX_POINTS`` points: at most that many points under
    current, ending within ``VOLTAGE_LIMIT_TOL_V`` of the experiment's highest (charge) or lowest (discharge) end voltage."""
    if in_step.empty or in_step["v_end"].isna().all():
        return 0.0
    v_max = float(hc.loc[hc["direction"] == "charge", "v_end"].max()) if (hc["direction"] == "charge").any() else math.inf
    v_min = float(hc.loc[hc["direction"] == "discharge", "v_end"].min()) if (hc["direction"] == "discharge").any() else -math.inf
    at_limit = np.where(
        in_step["direction"] == "charge", in_step["v_end"] >= v_max - VOLTAGE_LIMIT_TOL_V, in_step["v_end"] <= v_min + VOLTAGE_LIMIT_TOL_V
    )
    quick = (in_step["n_points"].to_numpy() <= NO_CAPACITY_MAX_POINTS) & at_limit
    return float(np.mean(quick))


def _flag_no_capacity(steps: list[RateStep]) -> None:
    """With 2+ steps: a step whose median half-cycle charge is below ``NO_CAPACITY_SHARE`` of the largest step's is ``no_capacity`` when
    most of its half-cycles also stop at a voltage limit within ``NO_CAPACITY_MAX_POINTS`` points, else ``low_capacity``."""
    caps = [s.capacity_Ah for s in steps if s.capacity_Ah is not None and math.isfinite(s.capacity_Ah)]
    if len(steps) < 2 or not caps or max(caps) <= 0:
        return
    limit = NO_CAPACITY_SHARE * max(caps)
    for s in steps:
        small = s.capacity_Ah is not None and s.capacity_Ah < limit
        s.no_capacity = small and s.limit_share >= 0.5
        s.low_capacity = small and not s.no_capacity


def steps_to_blocks(steps: list[RateStep]) -> list:
    """The steps as ``CRateBlock`` objects (what the Capacity & CE figure draws: one block per step, label = step label)."""
    from kabal.core.analysis.efficiency import CRateBlock

    return [
        CRateBlock(
            start_cycle=s.start_cycle,
            end_cycle=s.end_cycle,
            c_rate_label=s.label,
            c_rate_numeric=s.c_rate,
            role=s.role,
            current_A=s.current_A,
            programmed_A=s.programmed_A,
            no_capacity=s.no_capacity,
            low_capacity=s.low_capacity,
        )
        for s in steps
    ]


def cycle_step_map(steps: Iterable[RateStep]) -> dict[int, RateStep]:
    """Global cycle number -> its step."""
    return {c: s for s in steps for c in s.cycles}


# ------------------------------------------------------------------------------------------------------------------------ 1C


#: the default basis of a dictionary capacity: per gram of the mass Kabal calls active mass (= CAM for a composite cathode)
DEFAULT_CAPACITY_BASIS = "CAM"


def _entry(value: Any) -> tuple[float | None, str, str]:
    """(mAh/g, basis, source) of a dictionary entry: a number, or ``{"mAh_g", "basis", "source"}``."""
    if isinstance(value, Mapping):
        return _positive(value.get("mAh_g")), str(value.get("basis") or DEFAULT_CAPACITY_BASIS), str(value.get("source") or "")
    return _positive(value), DEFAULT_CAPACITY_BASIS, ""


def resolve_one_c(exp: Mapping[str, Any] | None, composition_capacities: Mapping[str, Any] | None = None) -> OneC:
    """1C of an experiment = theoretical capacity × active mass (the basis of the specific capacity and of the utilization). **The one
    resolver**: the C-rates, the utilization, the step labels, the field status and the editor all read its result (the catalog puts it
    on every experiment as ``effective_theoretical_capacity_*``).

    Precedence (review answers 1, 2 and 5; confirmed 2026-11-05): the experiment's own theoretical capacity when the user typed it (any
    source except ``file``) > the composition's capacity in the project dictionary (``composition_capacities`` keyed by
    ``composition_key``; a number or ``{"mAh_g", "basis", "source"}``) > unknown. A value with source ``file`` (EC-Lab battery capacity ÷
    mass, e.g. 811.75 mAh/g for B11 · RC02) is never used, even when it was confirmed: it is an EC-Lab setting, not a capacity."""
    from kabal.core.filename_tokens import composition_key

    if not exp:
        return OneC(None, None, None, "none")
    mass = _positive(exp.get("active_mass_g"))
    theo = _positive(exp.get("theoretical_capacity_mAh_g"))
    source = str(exp.get("theoretical_capacity_source") or "none")
    if theo is not None and source != "file":
        return OneC(theo * mass * 1e-3 if mass else None, theo, mass, "user", DEFAULT_CAPACITY_BASIS, "experiment")
    comp = exp.get("composition")
    if comp and composition_capacities:
        q, basis, detail = _entry(composition_capacities.get(composition_key(str(comp))))
        if q is not None:
            return OneC(q * mass * 1e-3 if mass else None, q, mass, "composition", basis, detail)
    return OneC(None, None, mass, "none")


def _positive(value: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def parse_capacity_table(text: str) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """The composition dictionary's capacity field, one entry per line: ``composition = mAh/g [| basis] [| source]``, e.g.
    ``V2S3 only = 750.63 | CAM | group spreadsheet`` (``=`` or ``:``; ``mAh/g`` after the number allowed; decimal comma accepted; basis
    default ``CAM``). Returns ({composition: {"mAh_g", "basis", "source"}}, lines that could not be read). Empty lines are skipped."""
    entries: dict[str, dict[str, Any]] = {}
    bad: list[str] = []
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        head, *extra = [part.strip() for part in line.split("|")]
        sep = "=" if "=" in head else (":" if ":" in head else None)
        if sep is None:
            bad.append(line)
            continue
        name, _, value = head.rpartition(sep)
        value = value.strip().lower().removesuffix("mah/g").strip().replace(",", ".")
        try:
            q = float(value)
        except ValueError:
            bad.append(line)
            continue
        if not name.strip() or not math.isfinite(q) or q <= 0:
            bad.append(line)
            continue
        basis = extra[0].removeprefix("per gram of").strip() if extra and extra[0] else DEFAULT_CAPACITY_BASIS
        entries[name.strip()] = {"mAh_g": q, "basis": basis or DEFAULT_CAPACITY_BASIS, "source": extra[1] if len(extra) > 1 else ""}
    return entries, bad


def parse_capacity_lines(text: str) -> tuple[dict[str, float], list[str]]:
    """:func:`parse_capacity_table` with the values only ({composition: mAh/g}, bad lines)."""
    entries, bad = parse_capacity_table(text)
    return {k: v["mAh_g"] for k, v in entries.items()}, bad


def format_capacity_table(entries: Mapping[str, Mapping[str, Any]]) -> str:
    """The text of the dictionary field for stored entries ({key: {"display", "mAh_g", "basis", "source"}}), one line each."""
    lines = []
    for v in entries.values():
        tail = [str(v.get("basis") or DEFAULT_CAPACITY_BASIS)]
        if v.get("source"):
            tail.append(str(v["source"]))
        lines.append(f"{v.get('display')} = {float(v['mAh_g']):g} | " + " | ".join(tail))
    return "\n".join(lines)


def one_c_capacity_Ah(exp: Mapping[str, Any] | None, composition_capacities: Mapping[str, float] | None = None) -> float | None:
    """1C capacity of an experiment in Ah (:func:`resolve_one_c`), or None."""
    return resolve_one_c(exp, composition_capacities).capacity_Ah


# -------------------------------------------------------------------------------------------------------------- the selection


@dataclass(frozen=True)
class RateSelection:
    """The Current section and the Cycles control of a rate series.

    ``keys``: the chosen steps (:func:`step_key`; empty = all). ``cycle_mode`` / ``one`` / ``pick``: the Cycles control
    (``CYCLE_MODES``): First / Last / One **within each selected step** (First = first cycle of each step, One = the n-th cycle of each
    step) and only for profiles and dQ/dV; Pick… = the displayed cycle numbers (``2-16``), for every cycling plot (2026-11-19:
    capacity, CE and retention show the picked cycles of the selected steps, :func:`capacity_pick`)."""

    keys: tuple[str, ...] = ()
    cycle_mode: str = "all"
    pick: str = ""
    color_by: str = "cycle"  # RATE_COLOR_BY
    one: int = 1


def _sig3(value: float) -> str:
    return repr(float(f"{value:.3g}"))


def step_key(step: RateStep, match: str = "current") -> str:
    """Stable key of a step for the selection and saved panels: ``role:current`` (A, 3 significant figures; ``rate:2e-06``) or, matched by
    C-rate, ``role:c=rate`` (``rate:c=0.00692``). It survives re-detection and matches the same step in another experiment."""
    if match == "c_rate" and step.c_rate:
        return f"{step.role}:c={_sig3(step.c_rate)}"
    return f"{step.role}:{_sig3(step.nominal_A)}"


def parse_step_key(key: str) -> tuple[str, str, float] | None:
    """(role, ``current`` | ``c_rate``, value) of a key, or None."""
    role, _, rest = str(key).partition(":")
    kind = "current"
    if rest.startswith("c="):
        kind, rest = "c_rate", rest[2:]
    try:
        value = float(rest)
    except ValueError:
        return None
    return (role, kind, value) if value > 0 else None


def step_matches(step: RateStep, key: str, tolerance: float = DEFAULT_TOLERANCE) -> bool:
    """Same role and the same current (or C-rate, for a ``c=`` key) within ``tolerance``."""
    parsed = parse_step_key(key)
    if parsed is None:
        return False
    role, kind, value = parsed
    mine = step.c_rate if kind == "c_rate" else step.nominal_A
    if role != step.role or not mine:
        return False
    return abs(math.log(mine / value)) <= math.log(1.0 + tolerance)


def selected_steps(steps: Sequence[RateStep], keys: Sequence[str], tolerance: float = DEFAULT_TOLERANCE) -> list[RateStep]:
    """The steps a selection keeps (all of them for an empty selection)."""
    if not keys:
        return list(steps)
    return [s for s in steps if any(step_matches(s, k, tolerance) for k in keys)]


def _positions(pick: str, n: int) -> list[int]:
    from kabal.core.analysis.profiles import parse_cycle_spec

    try:
        return parse_cycle_spec(pick, list(range(1, n + 1))) if pick.strip() else list(range(1, n + 1))
    except (ValueError, TypeError):
        return list(range(1, n + 1))


def cycles_in(cycles: Sequence[int], mode: str, one: int = 1, pick: str = "") -> list[int]:
    """The cycles of one step (or of a whole experiment) kept by the Cycles control: ``first`` / ``last`` / ``one`` (the ``one``-th, none
    when the step is shorter) / ``pick`` (positions) / ``all``."""
    cyc = list(cycles)
    if mode == "first":
        return cyc[:1]
    if mode == "last":
        return cyc[-1:]
    if mode == "one":
        return [cyc[one - 1]] if 1 <= one <= len(cyc) else []
    if mode == "pick":
        return [cyc[p - 1] for p in _positions(pick, len(cyc)) if 1 <= p <= len(cyc)]
    return cyc


def step_cycles(steps: Sequence[RateStep], keys: Sequence[str], tolerance: float = DEFAULT_TOLERANCE) -> list[int] | None:
    """Every cycle of the selected steps (capacity, CE, retention), or None when nothing narrows (fewer than two steps, or all steps)."""
    if len(steps) < 2 or not keys:
        return None
    return [c for s in selected_steps(steps, keys, tolerance) for c in s.cycles]


def picked_cycles(pick: str, cycles: Sequence[int]) -> list[int] | None:
    """The cycles a Pick text keeps (2026-11-19): the numbers are the DISPLAYED cycle numbers (after "Treat cycle N as cycle 1"),
    never positions; ``first`` / ``last`` / ``every n`` refer to ``cycles``. None for an empty text (no restriction)."""
    from kabal.core.analysis.profiles import parse_cycle_spec

    if not str(pick or "").strip():
        return None
    try:
        return parse_cycle_spec(pick, sorted({int(c) for c in cycles}))
    except (ValueError, TypeError):
        return None


def selection_cycles(steps: Sequence[RateStep], sel: RateSelection, tolerance: float = DEFAULT_TOLERANCE) -> list[int] | None:
    """The cycles profiles and dQ/dV show for a rate series: First / Last / One within each selected step; Pick… keeps the picked
    cycle numbers of the selected steps (:func:`picked_cycles`). None = no restriction (fewer than two steps, or every step with all
    its cycles)."""
    if len(steps) < 2 or (not sel.keys and sel.cycle_mode == "all"):
        return None
    chosen = selected_steps(steps, sel.keys, tolerance)
    if sel.cycle_mode == "pick":
        keep = picked_cycles(sel.pick, [c for s in steps for c in s.cycles])
        mine = [c for s in chosen for c in s.cycles]
        return mine if keep is None else [c for c in mine if c in set(keep)]
    out: list[int] = []
    for s in chosen:
        out.extend(cycles_in(s.cycles, sel.cycle_mode, sel.one, sel.pick))
    return out


def capacity_pick(sel: RateSelection, cycles: Sequence[int]) -> set[int] | None:
    """The cycles Capacity & CE, CE and Retention keep (2026-11-19): only a Pick… text narrows them (displayed cycle numbers, ``cycles``
    = the experiment's cycles for ``first`` / ``last``); First / Last / One apply to profiles and dQ/dV only. None = every cycle."""
    if sel.cycle_mode != "pick":
        return None
    keep = picked_cycles(sel.pick, cycles)
    return None if keep is None else set(keep)


def longest_step(steps: Sequence[RateStep]) -> int:
    """Cycles of the longest step (the bound of *One* within each step); 0 without steps."""
    return max((s.n_cycles for s in steps), default=0)


def combine_cycle_filters(a: Sequence[int] | None, b: Sequence[int] | None) -> list[int] | None:
    """Intersection of two cycle filters (None = every cycle)."""
    if a is None:
        return None if b is None else list(b)
    if b is None:
        return list(a)
    keep = set(b)
    return [c for c in a if c in keep]


def match_basis(steps_per_experiment: Sequence[Sequence[RateStep]], preferred: str = "c_rate") -> str:
    """``c_rate`` when it is preferred and every step of every experiment has a C-rate (1C known for every cell), else ``current``."""
    if preferred == "c_rate" and steps_per_experiment and all(s.c_rate for steps in steps_per_experiment for s in steps):
        return "c_rate"
    return "current"


def step_options(
    steps_per_experiment: Sequence[Sequence[RateStep]], tolerance: float = DEFAULT_TOLERANCE, match: str = "current"
) -> list[tuple[str, str, str]]:
    """The chips of the Current section: (label, key, tooltip), one per distinct (role, current or C-rate ±tolerance) over the
    experiments, in order of first appearance. A label shows the current only when every cell that has the step runs the same one,
    and the C-rate only when they all agree on it; the tooltip lists the exact values per cell."""
    found: list[tuple[str, list[RateStep]]] = []
    for steps in steps_per_experiment:
        for s in steps:
            for key, group in found:
                if step_matches(s, key, tolerance):
                    group.append(s)
                    break
            else:
                found.append((step_key(s, match), [s]))
    out: list[tuple[str, str, str]] = []
    for key, group in found:
        first = group[0]
        currents = {step_current_text(g) for g in group}
        rates = {format_c_rate(g.c_rate) for g in group}
        parts = []
        if len(currents) == 1:
            parts.append(step_current_text(first))
        if len(rates) == 1 and first.c_rate:
            parts.append(format_c_rate(first.c_rate))
        if not parts:
            parts.append(format_c_rate(first.c_rate) if match == "c_rate" else step_current_text(first))
        plain = RateStep(**{**first.__dict__, "label": " · ".join(parts)})
        tooltip = " | ".join(step_tooltip(g) for g in group)
        out.append((step_display_label(plain), key, tooltip))
    return out


# ---------------------------------------------------------------------------------------------- per-experiment settings (12e)

#: the formation suggestion of step 1: an amber ``suggested`` until the user ``confirmed`` or ``rejected`` it (then step 1 is a rate step)
FORMATION_STATES = ("suggested", "confirmed", "rejected")
#: Retention on the Rate capability card: the step mean over the mean of the **first rate step** (``first_step``), or within each step,
#: its last over its first included cycle (``step_first_cycle``: the fade at each rate)
RETENTION_MODES = ("first_step", "step_first_cycle")


@dataclass(frozen=True)
class RateSettings:
    """What the user decided for one experiment's rate series (stored in ``experiments.rate_settings_json``, schema v15).

    ``formation``: ``FORMATION_STATES``. ``excluded_cycles``: cycles left out of the per-step mean ± sd (and of the step retention);
    ``exclude_first_per_step``: also leave out the first cycle of every step (it often differs after a current change)."""

    formation: str = "suggested"
    excluded_cycles: tuple[int, ...] = ()
    exclude_first_per_step: bool = False
    #: the reference cycle of the retention plot (2026-11-17, ``core.analysis.retention_ref``); ``None`` = the suggestion
    retention_ref_cycle: int | None = None
    #: the user confirmed it (a stored suggestion stays amber until then)
    retention_ref_confirmed: bool = False
    #: "Treat cycle N as cycle 1" (2026-11-17, ``core.analysis.cycle_origin``): 1 = the file's own numbering; N > 1 renumbers every
    #: cycling plot of the experiment and hides the earlier cycles
    first_cycle: int = 1
    first_cycle_confirmed: bool = False
    #: the 1C current in mA typed in the plot options (2026-11-19): this experiment's manual 1C, used by every plot of it; it wins over
    #: the composition dictionary (:func:`apply_typed_one_c`). ``None`` = none typed.
    one_c_mA: float | None = None
    #: the role the user chose for each member file (2026-11-30): ``((dataset_id, role), ...)`` sorted, role in
    #: ``core.linking.FILE_ROLES``; a file not listed follows the suggestion
    file_roles: tuple[tuple[str, str], ...] = ()
    #: where each member file's cycle numbers come from when the user overrode it (2026-12-01): ``((dataset_id, source), ...)`` sorted,
    #: source in ``core.segmentation.CYCLE_SOURCES``; a file not listed follows its automatic choice (EC-Lab's counter when it counts)
    cycle_sources: tuple[tuple[str, str], ...] = ()

    @property
    def is_default(self) -> bool:
        return self == RateSettings()

    # Cycle numbers stored here (``excluded_cycles``, ``retention_ref_cycle``) are the FILE's numbers, so they keep pointing at the
    # same physical cycle when "Treat cycle N as cycle 1" changes (2026-11-18). These convert to / from the numbering the plots show.
    @property
    def shift(self) -> int:
        """``first_cycle - 1``: how far the shown numbers lie below the file's."""
        return max(int(self.first_cycle) - 1, 0)

    def shown_excluded(self) -> tuple[int, ...]:
        """The excluded cycles in the shown numbering (cycles hidden by the renumbering drop out; cycle 0 stays)."""
        k = self.shift
        return tuple(c - k if c > 0 else c for c in self.excluded_cycles if c <= 0 or c - k >= 1)

    def shown_reference(self) -> int | None:
        """The stored retention reference in the shown numbering (``None`` when it is hidden by the renumbering)."""
        ref = self.retention_ref_cycle
        if ref is None or ref - self.shift < 1:
            return None
        return int(ref) - self.shift

    def file_cycle(self, shown: int) -> int:
        """The file's number of a cycle as shown."""
        return int(shown) + self.shift if shown > 0 else int(shown)

    def to_json(self) -> str:
        import json

        if self.is_default:
            return ""
        d: dict = {
            "formation": self.formation,
            "excluded_cycles": list(self.excluded_cycles),
            "exclude_first_per_step": self.exclude_first_per_step,
        }
        if self.retention_ref_cycle is not None:
            d.update(retention_ref_cycle=int(self.retention_ref_cycle), retention_ref_confirmed=bool(self.retention_ref_confirmed))
        if self.first_cycle > 1:
            d.update(first_cycle=int(self.first_cycle), first_cycle_confirmed=bool(self.first_cycle_confirmed))
        if self.one_c_mA is not None:
            d["one_c_mA"] = float(self.one_c_mA)
        if self.file_roles:
            d["file_roles"] = dict(self.file_roles)
        if self.cycle_sources:
            d["cycle_sources"] = dict(self.cycle_sources)
        return json.dumps(d, separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str | None) -> RateSettings:
        """The stored JSON (``''`` / unreadable / wrong types → the defaults for that field)."""
        import json

        if not text:
            return cls()
        try:
            d = json.loads(text)
        except (TypeError, ValueError):
            return cls()
        if not isinstance(d, dict):
            return cls()
        formation = d.get("formation") if d.get("formation") in FORMATION_STATES else "suggested"
        raw = d.get("excluded_cycles")
        cycles: tuple[int, ...] = ()
        if isinstance(raw, list):
            ok = {int(c) for c in raw if isinstance(c, (int, float)) and not isinstance(c, bool) and int(c) >= 0}
            cycles = tuple(sorted(ok))
        ref = d.get("retention_ref_cycle")
        ref_ok = isinstance(ref, int) and not isinstance(ref, bool) and ref >= 1
        first = d.get("first_cycle")
        first_ok = isinstance(first, int) and not isinstance(first, bool) and first > 1
        typed = _positive(d.get("one_c_mA")) if not isinstance(d.get("one_c_mA"), bool) else None
        raw_roles = d.get("file_roles")
        roles = (
            tuple(sorted((str(k), str(v)) for k, v in raw_roles.items() if v in ("rate", "long", "ignore")))
            if isinstance(raw_roles, dict)
            else ()
        )
        raw_sources = d.get("cycle_sources")
        sources = (
            tuple(sorted((str(k), str(v)) for k, v in raw_sources.items() if v in ("ec_lab", "kabal")))
            if isinstance(raw_sources, dict)
            else ()
        )
        return cls(one_c_mA=typed, file_roles=roles, cycle_sources=sources,
            formation=str(formation), excluded_cycles=cycles, exclude_first_per_step=d.get("exclude_first_per_step") is True,
            retention_ref_cycle=int(ref) if ref_ok else None, retention_ref_confirmed=ref_ok and d.get("retention_ref_confirmed") is True,
            first_cycle=int(first) if first_ok else 1, first_cycle_confirmed=first_ok and d.get("first_cycle_confirmed") is True,
        )  # fmt: skip


def parse_cycle_list(text: str) -> tuple[int, ...]:
    """``"3, 7-9"`` → ``(3, 7, 8, 9)`` (sorted, unique). Raises ``ValueError`` with a message for the user on anything else."""
    out: set[int] = set()
    for raw_part in (text or "").replace(";", ",").split(","):
        part = raw_part.strip()
        if not part:
            continue
        if "-" in part:
            a, _sep, b = part.partition("-")
            try:
                lo, hi = int(a.strip()), int(b.strip())
            except ValueError:
                raise ValueError(f"'{part}' is not a cycle range such as 7-9") from None
            if lo > hi:
                raise ValueError(f"'{part}': the range goes backwards")
            out.update(range(lo, hi + 1))
        else:
            try:
                n = int(part)
            except ValueError:
                raise ValueError(f"'{part}' is not a cycle number") from None
            out.add(n)
    return tuple(sorted(out))


def format_cycle_list(cycles: Iterable[int]) -> str:
    """``(3, 7, 8, 9)`` → ``"3, 7-9"``."""
    cyc = sorted({int(c) for c in cycles})
    parts: list[str] = []
    i = 0
    while i < len(cyc):
        j = i
        while j + 1 < len(cyc) and cyc[j + 1] == cyc[j] + 1:
            j += 1
        parts.append(str(cyc[i]) if i == j else f"{cyc[i]}-{cyc[j]}")
        i = j + 1
    return ", ".join(parts)


def apply_rate_settings(steps: list[RateStep], settings: RateSettings | None) -> list[RateStep]:
    """The detected steps with the user's decisions (in place; returns ``steps``): a confirmed formation suggestion is marked
    ``role_confirmed``; a rejected one makes step 1 a rate step (confirmed). A decision about a suggestion that is no longer made
    (e.g. after re-detection) is ignored."""
    if not settings or not steps:
        return steps
    first = steps[0]
    if first.role == ROLE_FORMATION:
        if settings.formation == "confirmed":
            first.role_confirmed = True
        elif settings.formation == "rejected":
            first.role = ROLE_RATE
            first.role_confirmed = True
            first.label = step_label(first)
    return steps


def excluded_summary_cycles(steps: Sequence[RateStep], settings: RateSettings | None) -> set[int]:
    """The cycles left out of the per-step means: the typed ones plus, when asked, the first cycle of every step."""
    if not settings:
        return set()
    out = set(settings.shown_excluded())  # stored in file numbers; the steps count the shown ones
    if settings.exclude_first_per_step:
        out.update(s.start_cycle for s in steps)
    return out


# ------------------------------------------------------------------------------------------------------------------- summary


@dataclass
class RateSummaryRow:
    """One point of the capacity-vs-rate summary: mean ± sample sd (n − 1; None for n = 1) of the step's capacity in display units."""

    step: RateStep
    values: list[float]
    mean: float | None
    sd: float | None
    retention_pct: float | None = None
    #: the cycles of this step left out of the mean (Phase 12e rate settings)
    excluded: list[int] = field(default_factory=list)

    @property
    def n(self) -> int:
        return len(self.values)


def rate_summary(
    steps: Sequence[RateStep],
    rows: Sequence[Any],
    *,
    direction: str = "discharge",
    exclude: Iterable[int] = (),
    retention_mode: str = "first_step",
) -> list[RateSummaryRow]:
    """Mean ± sd of the capacity per step from the cycle summary ``rows`` (``CycleSummaryRow``: ``cycle``, ``is_complete``,
    ``q_discharge_disp``, ``q_charge_disp``), complete cycles only, without the cycles in ``exclude``; ``direction`` ``discharge`` or
    ``charge``.

    ``retention_mode`` (``RETENTION_MODES``):

    * ``first_step``: the step mean over the mean of the **first rate step** in time order (role ``rate``; a no-capacity step is never
      the reference). For an ascending protocol this is the lowest-current rate step. Rate and recovery steps get a value; post-rate and
      formation steps none.
    * ``step_first_cycle``: within each step, its last included cycle over its first included cycle (needs two included cycles); every
      step with a usable capacity gets a value.
    """
    if retention_mode not in RETENTION_MODES:
        raise ValueError(f"Unknown retention mode {retention_mode!r}")
    attr = "q_charge_disp" if direction == "charge" else "q_discharge_disp"
    by_cycle = {r.cycle: r for r in rows if getattr(r, "is_complete", True)}
    skip = set(exclude)
    out: list[RateSummaryRow] = []
    for s in steps:
        vals = []
        excluded = []
        for c in s.cycles:
            if c in skip:
                excluded.append(c)
                continue
            r = by_cycle.get(c)
            v = getattr(r, attr, None) if r is not None else None
            if v is not None and math.isfinite(float(v)):
                vals.append(float(v))
        mean = float(np.mean(vals)) if vals else None
        sd = float(np.std(vals, ddof=1)) if len(vals) >= 2 else None
        out.append(RateSummaryRow(s, vals, mean, sd, excluded=excluded))
    if retention_mode == "step_first_cycle":
        for r in out:
            if len(r.values) >= 2 and r.values[0] > 0 and not r.step.no_capacity:
                r.retention_pct = r.values[-1] / r.values[0] * 100.0
        return out
    refs = [r for r in out if r.step.role == ROLE_RATE and not r.step.no_capacity and r.mean and r.mean > 0]
    if refs:
        ref = min(refs, key=lambda r: r.step.start_cycle)
        for r in out:
            if r.step.role in (ROLE_RATE, ROLE_RECOVERY) and r.mean is not None:
                r.retention_pct = r.mean / ref.mean * 100.0
    return out


def dominant_current_A(df: pd.DataFrame | None) -> float | None:
    """Median |I| of the points under current of one file (what the import dialog shows per member), or ``None``."""
    if df is None or df.empty or CURRENT_COL not in df.columns:
        return None
    i = np.abs(df[CURRENT_COL].to_numpy(dtype=float))
    i = i[i > REST_THRESHOLD_A]
    return float(np.median(i)) if len(i) else None


def is_rate_series(currents: list[float | None], tolerance: float = DEFAULT_TOLERANCE) -> bool:
    """True when the files of one proposed experiment run at two or more different currents (± ``tolerance``)."""
    vals = [c for c in currents if c]
    return len(vals) >= 2 and len(set(cluster_currents(vals, tolerance))) >= 2


__all__ = [
    "CURRENT_FORMATS",
    "CURRENT_FORMAT_LABELS",
    "CYCLE_MODES",
    "C_RATE_FORMATS",
    "DEFAULT_CAPACITY_BASIS",
    "DEFAULT_TOLERANCE",
    "LOW_CAPACITY_NOTE",
    "MATCH_BY",
    "NO_CAPACITY_NOTE",
    "NO_CAPACITY_SHARE",
    "PROGRAMMED_TOLERANCE",
    "RATE_COLOR_BY",
    "ROLE_FORMATION",
    "ROLE_POST_RATE",
    "ROLE_RATE",
    "ROLE_RECOVERY",
    "ROLE_TEXT",
    "OneC",
    "ProgrammedSegment",
    "RateSelection",
    "RateStep",
    "RateSummaryRow",
    "apply_typed_one_c",
    "cluster_currents",
    "combine_cycle_filters",
    "cycle_step_map",
    "cycles_in",
    "detect_rate_steps",
    "dominant_current_A",
    "format_c_rate",
    "format_c_rate_decimal",
    "format_c_rate_exact",
    "format_capacity_table",
    "format_current",
    "format_current_density",
    "half_cycle_currents",
    "is_rate_series",
    "longest_step",
    "match_basis",
    "one_c_capacity_Ah",
    "one_c_gap",
    "one_c_source_text",
    "one_c_text",
    "parse_capacity_lines",
    "parse_capacity_table",
    "parse_step_key",
    "rate_label",
    "rate_summary",
    "relabel_steps",
    "resolve_one_c",
    "selected_steps",
    "selection_cycles",
    "step_current_text",
    "step_cycles",
    "step_display_label",
    "step_key",
    "step_label",
    "step_matches",
    "step_options",
    "step_tooltip",
    "steps_to_blocks",
]
