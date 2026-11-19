"""Efficiency and cycle summary analysis.

Per PRD Section 9.3 and Phase 7 Specifications:
- Per-cycle summary table: cycle, c_rate, Q_charge, Q_discharge, E_charge, E_discharge,
  CE, EE, retention.
- Points under current: uses only points with |I| > rest_threshold_A and non-rest steps.
- Energies computed from ∫|V·I|dt (trapezoidal integration).
- Coulombic efficiency depends on first_half_cycle:
  - Discharge-first: CE = Q_charge / Q_discharge (same cycle)
  - Charge-first: CE = Q_discharge / Q_charge (same cycle)
- Energy efficiency: same logic with energies (E_charge / E_discharge or E_discharge / E_charge).
- Incomplete cycles get CE = NaN, EE = NaN, and are marked.
- Capacity retention: Q_n / Q_ref * 100 %, reference cycle user-selectable (default: cycle 1).
  Retention basis selectable: "discharge" (default) or "charge".
- C-rate fraction formatting: C/20, C/10, C/5, 1C, 2C, etc.
- C-rate block detection for rate capability shading.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from kabal.core.analysis.filter import compute_active_current_mask
from kabal.core.analysis.memo import LRUMemo, frame_fingerprint
from kabal.core.analysis.potential_window import NO_WINDOW, PotentialWindow, interval_fractions, window_of
from kabal.core.model import (
    C_RATE_COL,
    CURRENT_COL,
    CYCLE_COL,
    HALF_CYCLE_COL,
    STEP_TYPE_COL,
    TIME_COL,
    VOLTAGE_COL,
)


@dataclass
class CycleSummaryRow:
    """Per-cycle computed metrics."""

    cycle: int
    c_rate_label: str
    c_rate_numeric: float | None
    q_charge_Ah: float
    q_discharge_Ah: float
    q_charge_disp: float  # in display units (mAh, mAh/g, or mAh/cm²)
    q_discharge_disp: float
    e_charge_Wh: float
    e_discharge_Wh: float
    e_charge_disp: float  # in display units (mWh, mWh/g, or mWh/cm²)
    e_discharge_disp: float
    coulombic_efficiency_pct: float | None
    energy_efficiency_pct: float | None
    retention_pct: float | None
    is_complete: bool
    status: str  # "complete", "incomplete_charge", "incomplete_discharge", "empty"


@dataclass
class CRateBlock:
    """Contiguous block of cycles with the same C-rate."""

    start_cycle: int
    end_cycle: int
    c_rate_label: str
    c_rate_numeric: float | None
    #: Phase 12a (blocks from detected current steps, ``core.analysis.rate``): ``rate`` / ``recovery`` / ``formation`` and the currents
    role: str = "rate"
    current_A: float | None = None
    programmed_A: float | None = None
    #: Phase 12b: the step passes almost no charge (``core.analysis.rate.NO_CAPACITY_NOTE``): hollow markers and a note
    no_capacity: bool = False
    #: Phase 12b round 2: small capacity without the quick voltage-limit stop ("low capacity" note, normal markers)
    low_capacity: bool = False


def format_c_rate_label(c_rate: float | None) -> str:
    """Format floating-point C-rate into nearest standard common fraction label.

    Examples:
    - 0.05 -> "C/20"
    - 0.10 -> "C/10"
    - 0.20 -> "C/5"
    - 0.50 -> "C/2"
    - 1.0  -> "1C"
    - 2.0  -> "2C"
    """
    if c_rate is None or math.isnan(c_rate) or c_rate <= 0:
        return "—"

    # Known standard denominators
    common_denominators = [100, 50, 40, 30, 25, 20, 15, 10, 8, 5, 4, 3, 2]
    for d in common_denominators:
        target = 1.0 / d
        if abs(c_rate - target) / target < 0.08:
            return f"C/{d}"

    # Known standard multipliers
    for m in [1, 2, 3, 4, 5, 10, 20]:
        if abs(c_rate - m) / m < 0.08:
            return f"{m}C"

    if c_rate >= 1.0:
        return f"{c_rate:.2f}C"
    inv = round(1.0 / c_rate)
    return f"C/{inv}" if inv > 1 else f"{c_rate:.2f}C"


def detect_c_rate_blocks(rows: list[CycleSummaryRow]) -> list[CRateBlock]:
    """Identify contiguous blocks of cycles that share the same C-rate label."""
    if not rows:
        return []

    blocks: list[CRateBlock] = []
    cur_label = rows[0].c_rate_label
    cur_num = rows[0].c_rate_numeric
    start_cyc = rows[0].cycle
    end_cyc = rows[0].cycle

    for r in rows[1:]:
        if r.c_rate_label == cur_label:
            end_cyc = r.cycle
        else:
            blocks.append(
                CRateBlock(
                    start_cycle=start_cyc,
                    end_cycle=end_cyc,
                    c_rate_label=cur_label,
                    c_rate_numeric=cur_num,
                )
            )
            cur_label = r.c_rate_label
            cur_num = r.c_rate_numeric
            start_cyc = r.cycle
            end_cyc = r.cycle

    blocks.append(
        CRateBlock(
            start_cycle=start_cyc,
            end_cycle=end_cyc,
            c_rate_label=cur_label,
            c_rate_numeric=cur_num,
        )
    )
    return blocks


def _integrate_active_segment(
    time_s: np.ndarray,
    voltage_V: np.ndarray,
    current_A: np.ndarray,
    window: PotentialWindow = NO_WINDOW,
) -> tuple[float, float]:
    """Compute capacity (Ah) and energy (Wh) from trapezoidal integration over active points. With a potential ``window`` every
    interval counts only for the share of it spent inside the window (``core.analysis.potential_window``)."""
    if len(time_s) < 2:
        return 0.0, 0.0

    dt = np.diff(time_s)
    # Avoid negative or abnormal backwards dt if segmented across jumps
    dt = np.clip(dt, 0.0, None)
    if window.active:
        dt = dt * interval_fractions(voltage_V, window)

    # |I| trapezoid for capacity
    i_abs = np.abs(current_A)
    i_mid = 0.5 * (i_abs[1:] + i_abs[:-1])
    q_Ah = float(np.sum(i_mid * dt) / 3600.0)

    # |V * I| trapezoid for energy: ∫|V·I|dt
    p_abs = np.abs(voltage_V * current_A)
    p_mid = 0.5 * (p_abs[1:] + p_abs[:-1])
    e_Wh = float(np.sum(p_mid * dt) / 3600.0)

    return q_Ah, e_Wh


def compute_cycle_summary(
    df: pd.DataFrame,
    first_half_cycle: str = "discharge",
    mode: str = "nominal",
    active_mass_g: float | None = None,
    area_cm2: float | None = None,
    reference_mass_g: float | None = None,
    reference_cycle: int = 1,
    retention_basis: str = "discharge",
    rest_threshold_A: float = 1e-9,
    capacity_mode: str | None = None,
    potential_window: PotentialWindow | tuple[float | None, float | None] | None = None,
) -> tuple[pd.DataFrame, list[CycleSummaryRow]]:
    """Compute per-cycle capacity, energy, efficiencies and retention.

    Parameters:
    - df: timeseries DataFrame with canonical columns
    - first_half_cycle: "discharge" or "charge" (determines CE and EE definition)
    - mode: "nominal", "specific", or "areal"
    - active_mass_g: electrode active mass in grams (for specific mode)
    - area_cm2: electrode area in cm² (for areal mode)
    - reference_mass_g: user-selected reference mass for control cells in specific mode
    - reference_cycle: reference cycle for capacity retention (default: 1)
    - retention_basis: "discharge" (default) or "charge"
    - rest_threshold_A: current cutoff under which points are treated as rest
    - capacity_mode: alias for mode
    - potential_window: (low, high) in the data's volts (None = open end); only the charge passed inside it counts

    Returns:
    - DataFrame ready for display / export
    - List of CycleSummaryRow objects
    """
    eff_mode = capacity_mode or mode
    window = window_of(potential_window)
    if df.empty or CYCLE_COL not in df.columns:
        return pd.DataFrame(), []

    # Unit divisor setup
    scale_factor = 1000.0  # Ah -> mAh, Wh -> mWh
    unit_label_q = "mAh"
    unit_label_e = "mWh"

    if eff_mode == "specific":
        divisor = reference_mass_g if reference_mass_g is not None else active_mass_g
        if divisor is None or divisor <= 0:
            raise ValueError("Active mass (g) is required to compute specific capacity (mAh/g).")
        scale_factor = 1000.0 / divisor
        unit_label_q = "mAh/g"
        unit_label_e = "mWh/g"
    elif eff_mode == "areal":
        if area_cm2 is None or area_cm2 <= 0:
            raise ValueError("Electrode area (cm²) is required to compute areal capacity (mAh/cm²).")
        scale_factor = 1000.0 / area_cm2
        unit_label_q = "mAh/cm²"
        unit_label_e = "mWh/cm²"

    # Filter points under current via shared core filter
    active_mask = compute_active_current_mask(df, exclude_cv=False)
    df_active = df[active_mask]
    all_cycles = sorted(c for c in df[CYCLE_COL].dropna().unique() if int(c) >= 1)
    if not all_cycles:
        return pd.DataFrame(), []

    first_dir = first_half_cycle.lower().strip() if first_half_cycle else "discharge"
    if first_dir not in ("charge", "discharge"):
        first_dir = "discharge"

    rows: list[CycleSummaryRow] = []

    for cyc in all_cycles:
        cyc_int = int(cyc)
        sub_cyc = df_active[df_active[CYCLE_COL] == cyc_int]

        # Classify charge and discharge points
        if sub_cyc.empty:
            rows.append(
                CycleSummaryRow(
                    cycle=cyc_int,
                    c_rate_label="—",
                    c_rate_numeric=None,
                    q_charge_Ah=0.0,
                    q_discharge_Ah=0.0,
                    q_charge_disp=0.0,
                    q_discharge_disp=0.0,
                    e_charge_Wh=0.0,
                    e_discharge_Wh=0.0,
                    e_charge_disp=0.0,
                    e_discharge_disp=0.0,
                    coulombic_efficiency_pct=None,
                    energy_efficiency_pct=None,
                    retention_pct=None,
                    is_complete=False,
                    status="empty",
                )
            )
            continue

        ch_mask = np.zeros(len(sub_cyc), dtype=bool)
        dis_mask = np.zeros(len(sub_cyc), dtype=bool)

        if STEP_TYPE_COL in sub_cyc.columns:
            st_sub = sub_cyc[STEP_TYPE_COL].astype(str).str.lower()
            ch_mask = st_sub.str.contains("charge").to_numpy() & (~st_sub.str.contains("discharge").to_numpy())
            dis_mask = st_sub.str.contains("discharge").to_numpy()
        else:
            c_vals = sub_cyc[CURRENT_COL].to_numpy(dtype=float)
            ch_mask = c_vals > rest_threshold_A
            dis_mask = c_vals < -rest_threshold_A

        # Separate half-cycles / steps within charge and discharge
        q_ch_Ah, e_ch_Wh = 0.0, 0.0
        q_dis_Ah, e_dis_Wh = 0.0, 0.0

        if np.any(ch_mask):
            ch_df = sub_cyc[ch_mask]
            # Integrate per half-cycle to avoid integrating across gaps
            if HALF_CYCLE_COL in ch_df.columns:
                for _, h_df in ch_df.groupby(HALF_CYCLE_COL):
                    q_h, e_h = _integrate_active_segment(
                        h_df[TIME_COL].to_numpy(dtype=float),
                        h_df[VOLTAGE_COL].to_numpy(dtype=float),
                        h_df[CURRENT_COL].to_numpy(dtype=float),
                        window,
                    )
                    q_ch_Ah += q_h
                    e_ch_Wh += e_h
            else:
                q_ch_Ah, e_ch_Wh = _integrate_active_segment(
                    ch_df[TIME_COL].to_numpy(dtype=float),
                    ch_df[VOLTAGE_COL].to_numpy(dtype=float),
                    ch_df[CURRENT_COL].to_numpy(dtype=float),
                    window,
                )

        if np.any(dis_mask):
            dis_df = sub_cyc[dis_mask]
            if HALF_CYCLE_COL in dis_df.columns:
                for _, h_df in dis_df.groupby(HALF_CYCLE_COL):
                    q_h, e_h = _integrate_active_segment(
                        h_df[TIME_COL].to_numpy(dtype=float),
                        h_df[VOLTAGE_COL].to_numpy(dtype=float),
                        h_df[CURRENT_COL].to_numpy(dtype=float),
                        window,
                    )
                    q_dis_Ah += q_h
                    e_dis_Wh += e_h
            else:
                q_dis_Ah, e_dis_Wh = _integrate_active_segment(
                    dis_df[TIME_COL].to_numpy(dtype=float),
                    dis_df[VOLTAGE_COL].to_numpy(dtype=float),
                    dis_df[CURRENT_COL].to_numpy(dtype=float),
                    window,
                )

        # C-rate: median of active points in cycle
        c_rate_numeric: float | None = None
        if C_RATE_COL in sub_cyc.columns:
            valid_cr = sub_cyc[C_RATE_COL].dropna().to_numpy(dtype=float)
            valid_cr = valid_cr[valid_cr > 0]
            if len(valid_cr) > 0:
                c_rate_numeric = float(np.median(valid_cr))

        c_rate_label = format_c_rate_label(c_rate_numeric)

        # Incomplete check
        has_ch = q_ch_Ah > 1e-9
        has_dis = q_dis_Ah > 1e-9
        is_complete = bool(has_ch and has_dis)

        ce_pct: float | None = None
        ee_pct: float | None = None

        if is_complete:
            if first_dir == "discharge":
                # Starts with discharge: CE = Q_charge / Q_discharge
                ce_pct = (q_ch_Ah / q_dis_Ah) * 100.0 if q_dis_Ah > 0 else None
                ee_pct = (e_ch_Wh / e_dis_Wh) * 100.0 if e_dis_Wh > 0 else None
            else:
                # Starts with charge: CE = Q_discharge / Q_charge
                ce_pct = (q_dis_Ah / q_ch_Ah) * 100.0 if q_ch_Ah > 0 else None
                ee_pct = (e_dis_Wh / e_ch_Wh) * 100.0 if e_ch_Wh > 0 else None

        if not is_complete:
            if not has_ch and has_dis:
                status = "incomplete_charge"
            elif has_ch and not has_dis:
                status = "incomplete_discharge"
            else:
                status = "empty"
        else:
            status = "complete"

        q_ch_disp = q_ch_Ah * scale_factor
        q_dis_disp = q_dis_Ah * scale_factor
        e_ch_disp = e_ch_Wh * scale_factor
        e_dis_disp = e_dis_Wh * scale_factor

        rows.append(
            CycleSummaryRow(
                cycle=cyc_int,
                c_rate_label=c_rate_label,
                c_rate_numeric=c_rate_numeric,
                q_charge_Ah=q_ch_Ah,
                q_discharge_Ah=q_dis_Ah,
                q_charge_disp=q_ch_disp,
                q_discharge_disp=q_dis_disp,
                e_charge_Wh=e_ch_Wh,
                e_discharge_Wh=e_dis_Wh,
                e_charge_disp=e_ch_disp,
                e_discharge_disp=e_dis_disp,
                coulombic_efficiency_pct=ce_pct,
                energy_efficiency_pct=ee_pct,
                retention_pct=None,  # filled in second pass
                is_complete=is_complete,
                status=status,
            )
        )

    # Second pass: Compute Capacity Retention
    ref_row = next((r for r in rows if r.cycle == reference_cycle), None)
    if ref_row is None and rows:
        ref_row = rows[0]

    ref_q: float | None = None
    if ref_row is not None:
        if retention_basis == "charge":
            ref_q = ref_row.q_charge_Ah if ref_row.q_charge_Ah > 1e-9 else None
        else:
            ref_q = ref_row.q_discharge_Ah if ref_row.q_discharge_Ah > 1e-9 else None

    for r in rows:
        curr_q = r.q_charge_Ah if retention_basis == "charge" else r.q_discharge_Ah
        if ref_q is not None and ref_q > 0 and curr_q > 1e-9:
            r.retention_pct = (curr_q / ref_q) * 100.0
        else:
            r.retention_pct = None

    # Construct DataFrame
    table_records = []
    for r in rows:
        ce_str = f"{r.coulombic_efficiency_pct:.2f} %" if r.coulombic_efficiency_pct is not None else "NaN"
        ee_str = f"{r.energy_efficiency_pct:.2f} %" if r.energy_efficiency_pct is not None else "NaN"
        ret_str = f"{r.retention_pct:.2f} %" if r.retention_pct is not None else "NaN"

        q_ch_val = round(r.q_charge_disp, 4) if r.q_charge_Ah > 1e-9 else (np.nan if not r.is_complete else 0.0)
        q_dis_val = round(r.q_discharge_disp, 4) if r.q_discharge_Ah > 1e-9 else (np.nan if not r.is_complete else 0.0)
        e_ch_val = round(r.e_charge_disp, 4) if r.e_charge_Wh > 1e-9 else (np.nan if not r.is_complete else 0.0)
        e_dis_val = round(r.e_discharge_disp, 4) if r.e_discharge_Wh > 1e-9 else (np.nan if not r.is_complete else 0.0)

        status_label = "Complete"
        if r.status == "incomplete_charge":
            status_label = "Incomplete (missing charge)"
        elif r.status == "incomplete_discharge":
            status_label = "Incomplete (missing discharge)"
        elif r.status == "empty":
            status_label = "No active current"

        table_records.append(
            {
                "Cycle": r.cycle,
                "C-rate": r.c_rate_label,
                f"Q_charge ({unit_label_q})": q_ch_val,
                f"Q_discharge ({unit_label_q})": q_dis_val,
                f"E_charge ({unit_label_e})": e_ch_val,
                f"E_discharge ({unit_label_e})": e_dis_val,
                "CE (%)": ce_str,
                "EE (%)": ee_str,
                "Retention (%)": ret_str,
                "Status": status_label,
            }
        )

    summary_df = pd.DataFrame(table_records)
    return summary_df, rows


#: The columns ``compute_cycle_summary`` reads; the cache key is the exact content of these.
_SUMMARY_COLUMNS = (CYCLE_COL, STEP_TYPE_COL, CURRENT_COL, HALF_CYCLE_COL, TIME_COL, VOLTAGE_COL, C_RATE_COL)
_SUMMARY_MEMO = LRUMemo(48)


def compute_cycle_summary_cached(
    df: pd.DataFrame,
    first_half_cycle: str = "discharge",
    mode: str = "nominal",
    active_mass_g: float | None = None,
    area_cm2: float | None = None,
    reference_mass_g: float | None = None,
    reference_cycle: int = 1,
    retention_basis: str = "discharge",
    rest_threshold_A: float = 1e-9,
    capacity_mode: str | None = None,
    potential_window: PotentialWindow | tuple[float | None, float | None] | None = None,
) -> tuple[pd.DataFrame, list[CycleSummaryRow]]:
    """``compute_cycle_summary`` with an exact cache: the same data and parameters are computed once.

    The key is the SHA of the columns the function reads plus every parameter, so changed data (re-import, merge
    rebuild) or changed metadata (mass, area, first half-cycle) can never hit an old entry. Callers get their own copy.
    Errors (for example a missing active mass) are raised every time and never cached.
    """
    key = (
        frame_fingerprint(df, _SUMMARY_COLUMNS), first_half_cycle, mode, active_mass_g, area_cm2, reference_mass_g,
        reference_cycle, retention_basis, rest_threshold_A, capacity_mode, window_of(potential_window).key(),
    )  # fmt: skip
    return _SUMMARY_MEMO.get_or_compute(
        key,
        lambda: compute_cycle_summary(
            df, first_half_cycle, mode, active_mass_g, area_cm2, reference_mass_g, reference_cycle, retention_basis,
            rest_threshold_A, capacity_mode, window_of(potential_window),
        ),
    )  # fmt: skip
