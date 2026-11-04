"""Rate steps of a cycling experiment, detected from the measured current (Phase 12a, ``docs/phase_12_rate_capability_design.md``).

The technique name is never used: every half-cycle gets its median |I| over the points under current; half-cycles of one direction are
clustered on a log scale (two currents are the same rate when they agree within ``tolerance``, default ±5 %); a **rate step** is a
run of consecutive cycles with the same (charge cluster, discharge cluster). When the programmed protocol is known (EC-Lab ``.mps``,
``ProgrammedSegment``), a new technique that programs an explicit current starts a new step (techniques without a programmed current,
e.g. Modulo Bat in ``C / N`` mode, never split a run), the step is labelled with the programmed current, and a measured current that
differs from it by more than ``PROGRAMMED_TOLERANCE`` (5 %) is reported on the step.

Roles are suggestions (amber until the user confirms, Phase 12b+):

* ``recovery``: a step after the highest-current step whose current is at or below the lowest current used before it;
* ``formation``: the first step, when the next step repeats its current (the only case in which a leading low-rate block is not simply
  the first rate of the series);
* ``rate`` otherwise.

The C-rate uses the same basis as the specific capacity (theoretical capacity × active mass; answer 1 of the design review); without
it a step is labelled by its current. Pure module: numpy / pandas only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from kabal.core.model import CURRENT_COL, CYCLE_COL, HALF_CYCLE_COL, TIME_COL

DEFAULT_TOLERANCE = 0.05
PROGRAMMED_TOLERANCE = 0.05
REST_THRESHOLD_A = 1e-9

ROLE_RATE = "rate"
ROLE_RECOVERY = "recovery"
ROLE_FORMATION = "formation"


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

    @property
    def n_cycles(self) -> int:
        return self.end_cycle - self.start_cycle + 1


def format_current(current_A: float | None) -> str:
    """``2e-6`` -> ``2 µA``, ``1.5e-3`` -> ``1.5 mA`` (3 significant figures, trailing zeros dropped); ``—`` when unknown."""
    if current_A is None or not math.isfinite(current_A) or current_A <= 0:
        return "—"
    for factor, unit in ((1.0, "A"), (1e-3, "mA"), (1e-6, "µA"), (1e-9, "nA")):
        if current_A >= factor * 0.9995:
            value = current_A / factor
            break
    else:
        value, unit = current_A / 1e-12, "pA"
    text = f"{value:.3g}"
    if "e" in text:
        text = f"{value:.0f}"
    return f"{text} {unit}"


def half_cycle_currents(df: pd.DataFrame) -> pd.DataFrame:
    """One row per half-cycle under current: ``half_cycle``, ``cycle``, ``direction`` (``charge`` / ``discharge``), ``current_A`` (median
    |I| of its points under current), ``n_points``, ``t_start_s``, ``t_end_s``. Rest points (|I| <= 1 nA) are ignored."""
    cols = ["half_cycle", "cycle", "direction", "current_A", "n_points", "t_start_s", "t_end_s"]
    if df is None or df.empty or HALF_CYCLE_COL not in df.columns or CYCLE_COL not in df.columns:
        return pd.DataFrame(columns=cols)
    i = df[CURRENT_COL].to_numpy(dtype=float)
    active = (np.abs(i) > REST_THRESHOLD_A) & (df[HALF_CYCLE_COL].to_numpy() > 0)
    if not active.any():
        return pd.DataFrame(columns=cols)
    sub = pd.DataFrame(
        {
            "half_cycle": df[HALF_CYCLE_COL].to_numpy()[active],
            "cycle": df[CYCLE_COL].to_numpy()[active],
            "i": i[active],
            "t": df[TIME_COL].to_numpy(dtype=float)[active],
        }
    )
    sub["abs_i"] = sub["i"].abs()
    g = sub.groupby("half_cycle", sort=True)
    out = pd.DataFrame(
        {
            "cycle": g["cycle"].first(),
            "direction": np.where(g["i"].median() > 0, "charge", "discharge"),
            "current_A": g["abs_i"].median(),
            "n_points": g.size(),
            "t_start_s": g["t"].min(),
            "t_end_s": g["t"].max(),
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
    labels: dict[str, list[int]] = {}
    for direction in ("charge", "discharge"):
        mask = hc["direction"] == direction
        labels[direction] = cluster_currents(hc.loc[mask, "current_A"].tolist(), tolerance)
        hc.loc[mask, "cluster"] = labels[direction]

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
    for s in steps:
        basis = s.programmed_A if s.programmed_A else s.current_A
        if one_c_Ah and one_c_Ah > 0:
            s.c_rate = basis / one_c_Ah  # A / Ah = 1/h
        s.label = step_label(s)
    return steps


def _assign_roles(steps: list[RateStep], tolerance: float) -> None:
    if len(steps) < 2:
        return
    cur = [s.programmed_A or s.current_A for s in steps]
    k_max = int(np.argmax(cur))
    for k in range(k_max + 1, len(steps)):
        if cur[k] <= min(cur[:k_max + 1]) * (1.0 + tolerance):
            steps[k].role = ROLE_RECOVERY
    if abs(math.log(cur[1] / cur[0])) <= math.log(1.0 + tolerance):
        steps[0].role = ROLE_FORMATION


def step_label(step: RateStep) -> str:
    """``C/20 · 2 µA`` when the C-rate is known, else ``2 µA`` (the programmed current when known, else the measured one)."""
    from kabal.core.analysis.efficiency import format_c_rate_label

    current = format_current(step.programmed_A or step.current_A)
    if step.c_rate is not None and math.isfinite(step.c_rate) and step.c_rate > 0:
        return f"{format_c_rate_label(step.c_rate)} · {current}"
    return current


__all__ = [
    "DEFAULT_TOLERANCE",
    "PROGRAMMED_TOLERANCE",
    "ROLE_FORMATION",
    "ROLE_RATE",
    "ROLE_RECOVERY",
    "ProgrammedSegment",
    "RateStep",
    "cluster_currents",
    "detect_rate_steps",
    "format_current",
    "half_cycle_currents",
    "step_label",
]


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
        )
        for s in steps
    ]


def one_c_capacity_Ah(exp: dict | None) -> float | None:
    """1C capacity of an experiment in Ah: theoretical capacity (mAh/g) × active mass (g), the basis of the specific capacity; else None."""
    if not exp:
        return None
    theo = exp.get("theoretical_capacity_mAh_g")
    mass = exp.get("active_mass_g")
    try:
        if theo and mass and float(theo) > 0 and float(mass) > 0:
            return float(theo) * float(mass) * 1e-3
    except (TypeError, ValueError):
        return None
    return None


__all__ += ["one_c_capacity_Ah", "steps_to_blocks"]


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


__all__ += ["dominant_current_A", "is_rate_series"]
