"""Parser for Maccor ASCII text export files (.txt).

Per PRD Section 7.4:
- Tab-delimited metadata header (Name, Channel, Tester, Procedure, SCap, C Rate, procedure limits, Comment).
- Comments and filenames are stored verbatim in header_extra["comment"] and header_extra["filename"]
  and are NEVER interpreted: no mass, composite mass, C-rate or any other value is extracted from them.
- Active mass: no dedicated instrument field exists in Maccor export -> mass_source = "none",
  field is RED unless sample provides it.
- Maccor "C Rate" (e.g. 0.001914 -> 1.914 mAh) is the instrument's C-rate basis; used for c_rate
  and stored as c_rate_basis_mAh with source "instrument". Never mixed with any other capacity field.
- Maccor header field "SCap" (0.002000): meaning is unconfirmed; stored in header_extra["SCap"]
  with an "unconfirmed" note, not used for mass or capacity.
- Table structure with optional units row ([h], [V], [A]) detected and stripped.
- Turnaround detection (when State column is absent):
  - Primary signal: voltage reaching procedure limits (Ch. max V, DisCh. min V) within tolerance + IR jump.
  - Fallback signal: peak/valley detection (local extremum) + IR jump.
  - When fallback or voltage-based sign inference is used, adds parser warning:
    "Charge/discharge inferred from voltage; re-export with State column for reliable results."
- Internal units strictly SI (s, V, A, Ah, Wh).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from kabal.core.model import (
    CAPACITY_COL,
    CURRENT_COL,
    STEP_INDEX_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
    check_theoretical_capacity_warning,
    compute_file_sha256,
)
from kabal.core.parsers.biologic_mpt import _parse_float_with_comma_or_dot
from kabal.core.segmentation import segment_timeseries


def detect_maccor_turnarounds(
    voltage: np.ndarray,
    current: np.ndarray,
    ch_max_v: float | None = None,
    disch_min_v: float | None = None,
    tol: float = 0.02,
    ir_jump_min: float = 0.005,
    min_pts_between_reversals: int = 50,
) -> tuple[np.ndarray, list[str]]:
    """Infer current sign and turnaround points from voltage profile when State column is absent.

    Per PRD Section 7.4:
    - Primary signal: voltage reaching procedure limits read from the header (Ch. max V, DisCh. min V,
      within small tolerance), plus the IR jump at reversal.
    - Fallback: peak/valley detection (local extremum) plus IR jump at reversal.
    - Adds warning: 'Charge/discharge inferred from voltage; re-export with State column for reliable results.'

    Returns:
        signed_current: 1D numpy array with signed current (+ charge, - discharge, 0 rest).
        warnings: List containing warning about inferred charge/discharge.
    """
    n = len(voltage)
    signed_current = np.zeros(n, dtype=float)
    if n == 0:
        return signed_current, []

    warnings = [
        "Charge/discharge inferred from voltage; re-export with State column for reliable results."
    ]

    i_abs = np.abs(current)
    max_i = float(np.max(i_abs))
    if max_i == 0:
        return signed_current, warnings

    rest_threshold = 0.05 * max_i
    active_mask = i_abs > rest_threshold
    active_indices = np.where(active_mask)[0]

    if len(active_indices) == 0:
        return signed_current, warnings

    # Determine initial direction from the first active segment points
    lookahead = min(30, len(active_indices) - 1)
    dv_init = voltage[active_indices[lookahead]] - voltage[active_indices[0]]
    curr_state = "charge" if dv_init > 0 else "discharge"

    last_rev_active_k = 0

    for k in range(len(active_indices)):
        idx = active_indices[k]
        idx_prev = active_indices[k - 1] if k > 0 else idx

        # If there is a rest gap between active indices, re-evaluate direction
        if idx - idx_prev > 1:
            look = min(k + 30, len(active_indices) - 1)
            dv_gap = voltage[active_indices[look]] - voltage[idx]
            curr_state = "charge" if dv_gap > 0 else "discharge"
            last_rev_active_k = k

        dv = voltage[idx] - voltage[idx_prev] if k > 0 else 0.0

        if curr_state == "discharge":
            # Looking for reversal from discharge to charge (dv > 0)
            reached_limit = (
                disch_min_v is not None
                and voltage[idx_prev] <= disch_min_v + tol
                and dv > ir_jump_min
            )
            local_valley = (
                dv > ir_jump_min
                and (k - last_rev_active_k >= min_pts_between_reversals)
                and (voltage[idx] > voltage[idx_prev])
            )
            if reached_limit or local_valley:
                curr_state = "charge"
                last_rev_active_k = k

        elif curr_state == "charge":
            # Looking for reversal from charge to discharge (dv < 0)
            reached_limit = (
                ch_max_v is not None
                and voltage[idx_prev] >= ch_max_v - tol
                and dv < -ir_jump_min
            )
            local_peak = (
                dv < -ir_jump_min
                and (k - last_rev_active_k >= min_pts_between_reversals)
                and (voltage[idx] < voltage[idx_prev])
            )
            if reached_limit or local_peak:
                curr_state = "discharge"
                last_rev_active_k = k

        signed_current[idx] = i_abs[idx] if curr_state == "charge" else -i_abs[idx]

    return signed_current, warnings


def parse_maccor_txt(
    file_path: str | Path,
    theoretical_capacity_mAh_g: float | None = None,
    active_mass_g_override: float | None = None,
    first_half_cycle_override: str | None = None,
) -> tuple[pd.DataFrame, DatasetMetadata, list[str]]:
    """Parse a Maccor ASCII text export file (.txt) into canonical model.

    Returns:
        timeseries_df: Canonical DataFrame with SI units and segmentation.
        metadata: DatasetMetadata record.
        warnings: List of parser warnings.
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")

    warnings: list[str] = []

    # Detect encoding
    encoding = "utf-8"
    for enc in ["utf-8", "windows-1252", "latin-1"]:
        try:
            with open(path, "r", encoding=enc) as f:
                for _ in range(50):
                    f.readline()
            encoding = enc
            break
        except UnicodeDecodeError:
            continue

    # Read header key-values and locate data table
    header_kv: dict[str, str] = {}
    table_header_line_idx: int | None = None

    with open(path, "r", encoding=encoding, errors="replace") as f:
        for line_idx, line in enumerate(f):
            line_str = line.strip()
            if not line_str:
                continue

            parts = [p.strip() for p in line.split("\t")]
            # Check if this line is the table column header
            lower_parts = [p.lower() for p in parts if p]
            if any(p in lower_parts for p in ["rec", "rec#", "testtime", "voltage", "current"]):
                table_header_line_idx = line_idx
                break

            # Parse metadata line
            if len(parts) >= 2:
                key = parts[0].rstrip(":")
                val = parts[1]
                header_kv[key] = val
            elif ":" in parts[0]:
                k, v = parts[0].split(":", 1)
                header_kv[k.strip()] = v.strip()

    if table_header_line_idx is None:
        raise ValueError(f"Could not find data table header in Maccor file {path.name}")

    # Read table with pandas
    df_raw = pd.read_csv(
        path,
        sep="\t",
        skiprows=table_header_line_idx,
        encoding=encoding,
        low_memory=False,
    )

    # Drop all-empty / trailing unnamed columns
    df_raw = df_raw.dropna(how="all", axis=1)
    df_raw.columns = [str(c).strip() for c in df_raw.columns]

    # Detect if row 0 is a units row (e.g. [h], [V], [A])
    time_unit = "h"
    volt_unit = "V"
    curr_unit = "A"

    first_row_vals = [str(x) for x in df_raw.iloc[0].tolist()]
    has_units_row = any("[" in v and "]" in v for v in first_row_vals)

    if has_units_row:
        units_row = df_raw.iloc[0].to_dict()
        df_raw = df_raw.iloc[1:].copy()
        for col_name, unit_val in units_row.items():
            u_clean = str(unit_val).strip("[] \t").lower()
            c_clean = str(col_name).lower()
            if "time" in c_clean:
                time_unit = u_clean
            elif "volt" in c_clean or c_clean == "ewe/v":
                volt_unit = u_clean
            elif "curr" in c_clean or "amp" in c_clean or c_clean == "i":
                curr_unit = u_clean

    # Column mapping
    time_col = None
    volt_col = None
    curr_col = None
    state_col = None
    step_col = None
    cycle_col = None
    amp_hr_col = None

    for col in df_raw.columns:
        c_low = col.lower()
        if c_low in ["time", "testtime", "test time", "time/s"]:
            time_col = col
        elif c_low in ["voltage", "volts", "v", "ewe/v"]:
            volt_col = col
        elif c_low in ["current", "amps", "i", "i/ma"]:
            curr_col = col
        elif c_low in ["state", "status"]:
            state_col = col
        elif c_low in ["step", "step#"]:
            step_col = col
        elif c_low in ["cycle", "cycle#", "cyc"]:
            cycle_col = col
        elif c_low in ["amp-hr", "capacity", "cap"]:
            amp_hr_col = col

    if time_col is None or volt_col is None or curr_col is None:
        raise ValueError(
            f"Missing required columns in Maccor export {path.name}: "
            f"found time={time_col}, voltage={volt_col}, current={curr_col}"
        )

    # Convert numeric columns
    raw_time = pd.to_numeric(df_raw[time_col], errors="coerce").to_numpy(dtype=float)
    raw_volt = pd.to_numeric(df_raw[volt_col], errors="coerce").to_numpy(dtype=float)
    raw_curr = pd.to_numeric(df_raw[curr_col], errors="coerce").to_numpy(dtype=float)

    # Convert time to SI seconds
    if time_unit in ["h", "hr", "hours", "hour"]:
        time_s = raw_time * 3600.0
    elif time_unit in ["ms", "msec"]:
        time_s = raw_time * 1e-3
    elif time_unit in ["min", "m", "minute"]:
        time_s = raw_time * 60.0
    else:
        time_s = raw_time

    # Convert voltage to V
    if volt_unit in ["mv"]:
        voltage_V = raw_volt * 1e-3
    else:
        voltage_V = raw_volt

    # Convert current to A
    if curr_unit in ["ma"]:
        current_A_mag = raw_curr * 1e-3
    elif curr_unit in ["ua", "µa"]:
        current_A_mag = raw_curr * 1e-6
    else:
        current_A_mag = raw_curr

    # Parse procedure limits from header
    ch_max_v: float | None = None
    disch_min_v: float | None = None
    if "Ch. max. V" in header_kv:
        ch_max_v = _parse_float_with_comma_or_dot(header_kv["Ch. max. V"].replace("V", ""))
    if "DisCh. min. V" in header_kv:
        disch_min_v = _parse_float_with_comma_or_dot(header_kv["DisCh. min. V"].replace("V", ""))

    # Turnaround detection and current sign assignment
    if state_col is not None:
        states = df_raw[state_col].astype(str).str.strip().str.upper()
        signed_current_A = np.zeros_like(current_A_mag)
        charge_mask = states.str.startswith("C")
        discharge_mask = states.str.startswith("D")
        signed_current_A[charge_mask] = np.abs(current_A_mag[charge_mask])
        signed_current_A[discharge_mask] = -np.abs(current_A_mag[discharge_mask])
    else:
        signed_current_A, turnaround_warnings = detect_maccor_turnarounds(
            voltage=voltage_V,
            current=current_A_mag,
            ch_max_v=ch_max_v,
            disch_min_v=disch_min_v,
        )
        warnings.extend(turnaround_warnings)

    # C-rate basis from Maccor header "C Rate"
    capacity_basis_Ah: float | None = None
    c_rate_basis_mAh: float | None = None
    c_rate_basis_source = "none"

    if "C Rate" in header_kv:
        c_rate_ah = _parse_float_with_comma_or_dot(header_kv["C Rate"])
        if c_rate_ah is not None and c_rate_ah > 0:
            c_rate_basis_mAh = c_rate_ah * 1000.0
            c_rate_basis_source = "instrument"
            capacity_basis_Ah = c_rate_ah
    elif theoretical_capacity_mAh_g is not None and active_mass_g_override is not None:
        c_rate_basis_mAh = theoretical_capacity_mAh_g * active_mass_g_override
        c_rate_basis_source = "theoretical_user"
        capacity_basis_Ah = c_rate_basis_mAh * 1e-3
    else:
        warnings.append(
            "No confirmed C-rate basis or theoretical capacity available; c_rate set to NaN."
        )

    # Active mass: Simplification Rule -> dedicated fields only.
    # No dedicated mass field exists in Maccor header.
    active_mass_g: float | None = None
    mass_source = "none"
    mass_confirmed = False

    if active_mass_g_override is not None:
        active_mass_g = active_mass_g_override
        mass_source = "user"
        mass_confirmed = True
    else:
        warnings.append("Active mass not found in dedicated file field; mass_source set to none.")

    # SCap handling: unconfirmed field per instruction 6
    scap_dict: dict[str, Any] | None = None
    if "SCap" in header_kv:
        scap_val = _parse_float_with_comma_or_dot(header_kv["SCap"])
        scap_dict = {
            "value": scap_val,
            "note": "unconfirmed: may be nominal capacity in Ah (2 mAh) or active mass in grams (2 mg)",
        }

    # Step indices if present
    step_indices: np.ndarray | None = None
    if step_col is not None:
        step_indices = pd.to_numeric(df_raw[step_col], errors="coerce").fillna(0).to_numpy(dtype=int)

    # Build canonical DataFrame
    canonical_df = pd.DataFrame(
        {
            TIME_COL: time_s,
            VOLTAGE_COL: voltage_V,
            CURRENT_COL: signed_current_A,
            STEP_INDEX_COL: step_indices if step_indices is not None else 1,
        }
    )

    if amp_hr_col is not None:
        canonical_df["instrument_capacity_Ah"] = pd.to_numeric(
            df_raw[amp_hr_col], errors="coerce"
        ).abs().to_numpy(dtype=float)

    if cycle_col is not None:
        canonical_df["instrument_cycle"] = pd.to_numeric(
            df_raw[cycle_col], errors="coerce"
        ).fillna(0).to_numpy(dtype=int)

    # Run segmentation pipeline
    canonical_df, detected_first_dir = segment_timeseries(
        canonical_df,
        step_indices=step_indices,
        capacity_basis_Ah=capacity_basis_Ah,
        first_half_cycle=first_half_cycle_override,
    )

    # Check theoretical capacity warning per PRD Section 10
    if not canonical_df.empty:
        theo_warn = check_theoretical_capacity_warning(
            float(canonical_df[CAPACITY_COL].max()),
            active_mass_g,
            theoretical_capacity_mAh_g,
        )
        if theo_warn:
            warnings.append(theo_warn)

    # Store header extra
    header_extra: dict[str, Any] = {
        "tester": header_kv.get("Tester"),
        "procedure": header_kv.get("Procedure"),
        "description": header_kv.get("Description"),
        "started": header_kv.get("Started"),
        "channel": header_kv.get("Channel"),
        "comment": header_kv.get("Comment", ""),
        "filename": path.name,
        "c_rate_basis_mAh": c_rate_basis_mAh,
        "c_rate_basis_source": c_rate_basis_source,
        "ch_max_v": ch_max_v,
        "disch_min_v": disch_min_v,
    }
    if scap_dict is not None:
        header_extra["SCap"] = scap_dict
    if "Ch. max. I" in header_kv:
        header_extra["ch_max_i"] = _parse_float_with_comma_or_dot(header_kv["Ch. max. I"].replace("A", ""))
    if "DisCh. max. I" in header_kv:
        header_extra["disch_max_i"] = _parse_float_with_comma_or_dot(header_kv["DisCh. max. I"].replace("A", ""))

    dataset_name = header_kv.get("Name", path.stem)

    metadata = DatasetMetadata(
        name=dataset_name,
        technique="cycling",
        instrument="maccor",
        source_filename=path.name,
        file_hash=compute_file_sha256(path),
        mass_type="active",
        composite_mass_g=None,
        active_fraction=1.0,
        active_mass_g=active_mass_g,
        mass_source=mass_source,
        mass_confirmed=mass_confirmed,
        theoretical_capacity_mAh_g=theoretical_capacity_mAh_g,
        theoretical_capacity_source="user" if theoretical_capacity_mAh_g is not None else "none",
        theoretical_capacity_confirmed=theoretical_capacity_mAh_g is not None,
        nominal_capacity_mAh=None,
        nominal_capacity_source="none",
        nominal_capacity_confirmed=False,
        header_extra=header_extra,
        area_cm2=None,
        first_half_cycle=detected_first_dir,
        parser_warnings=warnings,
    )

    return canonical_df, metadata, warnings
