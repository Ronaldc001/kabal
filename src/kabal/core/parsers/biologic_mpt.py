"""Parser for BioLogic EC-Lab ASCII export files (.mpt).

Per PRD Section 7.2:
- Dynamic header detection using 'Nb header lines : N'.
- Metadata extraction (active mass, composite mass, battery capacity, electrode area, channel).
- Flexible column matching for time/s, Ewe/V, I/mA, ox/red, Ns, (Q-Qo)/mA.h, etc.
- Step programming info (Ns) parsed into header_extra["steps"] with current_mode ("manual" / "c_rate").
- Internal units strictly SI (s, V, A, Ah, Wh).
"""

from __future__ import annotations

import re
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
from kabal.core.segmentation import ec_lab_counter, segment_file


def _parse_float_with_comma_or_dot(val_str: str) -> float | None:
    """Parse a float string that might use comma or period as decimal separator."""
    try:
        cleaned = val_str.replace(" ", "").replace(",", ".")
        return float(cleaned)
    except (ValueError, AttributeError):
        return None


def _parse_programmed_steps(header_lines: list[str]) -> dict[int, dict[str, Any]]:
    """Parse EC-Lab programmed step table (Ns) from header lines using fixed-width columns."""
    steps: dict[int, dict[str, Any]] = {}

    ns_line_idx = None
    for i, line in enumerate(header_lines):
        if line.startswith(("Ns ", "Ns\t")) or (line.strip().startswith("Ns") and " " in line):
            ns_line_idx = i
            break

    if ns_line_idx is None:
        return steps

    ns_line = header_lines[ns_line_idx]
    col_width = 20
    # Number of columns after key column (index 0..19)
    num_cols = max(0, (len(ns_line.rstrip()) - col_width) // col_width)
    if num_cols == 0:
        tokens = ns_line.split()
        num_cols = max(0, len(tokens) - 1)

    table: dict[str, list[str]] = {}
    for line in header_lines[ns_line_idx:]:
        line_str = line.rstrip("\r\n")
        if not line_str.strip() or ("\t" in line_str and ("mode" in line_str or "time/s" in line_str)):
            break
        key = line_str[:col_width].strip()
        if not key:
            continue
        vals: list[str] = []
        for c in range(num_cols):
            start = col_width + c * col_width
            end = start + col_width
            chunk = line_str[start:end].strip() if len(line_str) >= start else ""
            vals.append(chunk)
        table[key] = vals

    apply_vals = table.get("Apply I/C", table.get("Apply", []))

    if "Ns" in table:
        for c, ns_str in enumerate(table["Ns"]):
            try:
                ns_val = int(ns_str)
            except ValueError:
                continue

            ctrl_type = table.get("ctrl_type", [""] * num_cols)[c] if c < len(table.get("ctrl_type", [])) else ""
            apply_val = apply_vals[c] if c < len(apply_vals) else ""
            ctrl_val_str = table.get("ctrl1_val", [""] * num_cols)[c] if c < len(table.get("ctrl1_val", [])) else ""
            ctrl_val_unit = (
                table.get("ctrl1_val_unit", [""] * num_cols)[c] if c < len(table.get("ctrl1_val_unit", [])) else ""
            )

            is_c_rate = "C" in apply_val
            current_mode = "c_rate" if is_c_rate else "manual"

            steps[ns_val] = {
                "step_index": ns_val,
                "ctrl_type": ctrl_type,
                "current_mode": current_mode,
                "apply_ic": apply_val,
                "ctrl_val": _parse_float_with_comma_or_dot(ctrl_val_str),
                "ctrl_unit": ctrl_val_unit,
            }

    return steps


def parse_biologic_mpt(
    file_path: str | Path,
    theoretical_capacity_mAh_g: float | None = None,
    active_mass_g_override: float | None = None,
    first_half_cycle_override: str | None = None,
) -> tuple[pd.DataFrame, DatasetMetadata, list[str]]:
    """Parse a BioLogic EC-Lab .mpt ASCII export into canonical model.

    Returns:
        timeseries_df: Canonical DataFrame with SI units and segmentation
        metadata: DatasetMetadata record
        warnings: List of parser warnings
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")

    warnings: list[str] = []

    # Read first 150 lines to locate header boundary
    encoding = "windows-1252"
    with open(path, "r", encoding=encoding, errors="replace") as f:
        pre_lines = [f.readline() for _ in range(150)]

    nb_headers = None
    for line in pre_lines[:15]:
        if "Nb header lines" in line:
            try:
                nb_headers = int(line.split(":")[-1].strip())
            except ValueError:
                pass
            break

    if nb_headers is None:
        raise ValueError(f"Could not determine header length in {path.name}")

    with open(path, "r", encoding=encoding, errors="replace") as f:
        header_lines = [f.readline() for _ in range(nb_headers)]

    # Extract metadata fields
    active_mass_g: float | None = None
    nominal_capacity_mAh: float | None = None
    area_cm2: float | None = None
    channel: int | None = None
    electrode_material = ""
    comments: list[str] = []
    started_str: str | None = None

    for line in header_lines:
        line_clean = line.strip()
        if "Mass of active material :" in line_clean or "Characteristic mass :" in line_clean:
            if active_mass_g is None:
                # E.g. "Mass of active material : 4.928 mg"
                parts = line_clean.split(":")[-1].strip().split()
                if parts:
                    val = _parse_float_with_comma_or_dot(parts[0])
                    unit = parts[1].lower() if len(parts) > 1 else "mg"
                    if val is not None:
                        active_mass_g = val * 1e-3 if unit == "mg" else val
        elif line_clean.startswith("Comments :"):
            comm = line_clean.split(":", 1)[-1].strip()
            if comm:
                comments.append(comm)
        elif "Battery capacity :" in line_clean:
            parts = line_clean.split(":")[-1].strip().split()
            if parts:
                nominal_capacity_mAh = _parse_float_with_comma_or_dot(parts[0])
        elif "Electrode surface area :" in line_clean:
            parts = line_clean.split(":")[-1].strip().split()
            if parts:
                area_cm2 = _parse_float_with_comma_or_dot(parts[0])
        elif "Run on channel :" in line_clean:
            m_chan = re.search(r"Run on channel\s*:\s*(\d+)", line_clean)
            if m_chan:
                channel = int(m_chan.group(1))
        elif "Acquisition started on :" in line_clean:
            started_str = line_clean.split(":", 1)[-1].strip()
        elif "Electrode material :" in line_clean:
            electrode_material = line_clean.split(":")[-1].strip()

    technique = "cycling"
    for hline in header_lines[:10]:
        l_up = hline.strip().upper()
        if "IMPEDANCE" in l_up or "PEIS" in l_up or "GEIS" in l_up:
            technique = "peis"
            break
        if "OPEN CIRCUIT" in l_up or "WAIT" in l_up:
            technique = "ocv"
            break

    # Per Simplification Rule:
    # Active mass is taken ONLY from dedicated instrument fields. Comments/filenames are never interpreted.
    composite_mass_g = None
    mass_type = "active"

    # User override takes precedence
    if active_mass_g_override is not None:
        active_mass_g = active_mass_g_override
        mass_source = "user"
        mass_confirmed = True
    elif active_mass_g is not None:
        mass_source = "file"
        mass_confirmed = False
    else:
        mass_source = "none"
        mass_confirmed = False

    # Programmed steps and current mode per step
    steps_dict = _parse_programmed_steps(header_lines)

    # Read numerical data
    df_raw = pd.read_csv(
        path,
        sep="\t",
        skiprows=nb_headers - 1,
        encoding=encoding,
        low_memory=False,
    )
    # Strip any whitespace from column headers
    df_raw.columns = [c.strip() for c in df_raw.columns]

    # Map to canonical columns
    # Time
    time_col = None
    for cand in ["time/s", "Time/s", "time"]:
        if cand in df_raw.columns:
            time_col = cand
            break
    if time_col is None:
        raise ValueError(f"No time column found in {path.name}")

    # Voltage
    volt_col = None
    for cand in ["Ewe/V", "<Ewe>/V", "Ewe"]:
        if cand in df_raw.columns:
            volt_col = cand
            break
    if volt_col is None:
        raise ValueError(f"No voltage column found in {path.name}")

    # Current
    curr_col = None
    for cand in ["I/mA", "<I>/mA", "I"]:
        if cand in df_raw.columns:
            curr_col = cand
            break
    if curr_col is None:
        raise ValueError(f"No current column found in {path.name}")

    time_s = df_raw[time_col].to_numpy(dtype=float)
    voltage_V = df_raw[volt_col].to_numpy(dtype=float)
    # Convert mA -> A
    current_A = df_raw[curr_col].to_numpy(dtype=float) * 1e-3

    # Step index / Ns
    step_indices = None
    if "Ns" in df_raw.columns:
        step_indices = df_raw["Ns"].to_numpy(dtype=int)

    # Instrument capacity for cross-checking:
    # Prefer '(Q-Qo)/mA.h' because it resets to 0 per step/half-cycle.
    instrument_capacity_Ah = None
    used_cumulative_cap = False
    for cand in ["(Q-Qo)/mA.h", "Capacity/mA.h", "Q discharge/mA.h", "Q charge/mA.h"]:
        if cand in df_raw.columns:
            instrument_capacity_Ah = np.abs(df_raw[cand].to_numpy(dtype=float)) * 1e-3
            if cand != "(Q-Qo)/mA.h":
                used_cumulative_cap = True
            break

    # Determine capacity basis for C-rate per user instruction:
    # 1. If step programmed with C/N ("c_rate" mode) -> instrument basis.
    # 2. If current set manually -> theoretical_capacity_mAh_g * active_mass_g.
    # 3. Filename hint ("0p05C") is recorded as an unconfirmed suggestion only.
    # 4. If no basis is available -> c_rate is NaN plus warning.
    capacity_basis_Ah: float | None = None
    c_rate_basis_mAh: float | None = None
    c_rate_basis_source = "none"

    if theoretical_capacity_mAh_g is not None and active_mass_g is not None:
        c_rate_basis_mAh = theoretical_capacity_mAh_g * active_mass_g
        capacity_basis_Ah = c_rate_basis_mAh * 1e-3
        c_rate_basis_source = "theoretical_user"
    elif nominal_capacity_mAh is not None and any(s.get("current_mode") == "c_rate" for s in steps_dict.values()):
        c_rate_basis_mAh = nominal_capacity_mAh
        capacity_basis_Ah = c_rate_basis_mAh * 1e-3
        c_rate_basis_source = "instrument"
    else:
        warnings.append("No confirmed theoretical capacity or C-rate basis available; c_rate set to NaN.")

    # Build canonical DataFrame
    canonical_df = pd.DataFrame(
        {
            TIME_COL: time_s,
            VOLTAGE_COL: voltage_V,
            CURRENT_COL: current_A,
        }
    )
    if step_indices is not None:
        canonical_df[STEP_INDEX_COL] = step_indices
    else:
        canonical_df[STEP_INDEX_COL] = 0

    # Run segmentation
    counter, counter_col = ec_lab_counter(df_raw)
    canonical_df, detected_first_dir, cycle_info = segment_file(
        canonical_df,
        counter,
        counter_col,
        capacity_basis_Ah=capacity_basis_Ah,
        first_half_cycle=first_half_cycle_override,
    )

    if instrument_capacity_Ah is not None:
        if used_cumulative_cap:
            from kabal.core.model import HALF_CYCLE_COL

            for hc in range(1, canonical_df[HALF_CYCLE_COL].max() + 1):
                idx = canonical_df[canonical_df[HALF_CYCLE_COL] == hc].index
                if len(idx) > 0:
                    instrument_capacity_Ah[idx] -= instrument_capacity_Ah[idx[0]]
        canonical_df["instrument_capacity_Ah"] = np.abs(instrument_capacity_Ah)

    # Check theoretical capacity warning per PRD Section 10
    if not canonical_df.empty:
        theo_warn = check_theoretical_capacity_warning(
            float(canonical_df[CAPACITY_COL].max()),
            active_mass_g,
            theoretical_capacity_mAh_g,
        )
        if theo_warn:
            warnings.append(theo_warn)

    # Build Metadata object with verbatim comment and filename
    header_extra: dict[str, Any] = {
        "channel": channel,
        "electrode_material": electrode_material,
        "steps": steps_dict,
        "c_rate_basis_mAh": c_rate_basis_mAh,
        "c_rate_basis_source": c_rate_basis_source,
        "comment": "\n".join(comments),
        "filename": path.name,
        "acquisition_started_on": started_str,
        "started": started_str,
        **cycle_info,
    }

    metadata = DatasetMetadata(
        name=path.stem,
        technique=technique,
        instrument="biologic",
        source_filename=path.name,
        file_hash=compute_file_sha256(path),
        mass_type=mass_type,
        composite_mass_g=composite_mass_g,
        active_mass_g=active_mass_g,
        mass_source=mass_source,
        mass_confirmed=mass_confirmed,
        theoretical_capacity_mAh_g=theoretical_capacity_mAh_g,
        theoretical_capacity_source="user" if theoretical_capacity_mAh_g is not None else "none",
        theoretical_capacity_confirmed=theoretical_capacity_mAh_g is not None,
        nominal_capacity_mAh=nominal_capacity_mAh,
        nominal_capacity_source="file" if nominal_capacity_mAh is not None else "none",
        nominal_capacity_confirmed=False,
        header_extra=header_extra,
        area_cm2=area_cm2,
        first_half_cycle=detected_first_dir,
        parser_warnings=warnings,
    )

    if technique == "peis" or "freq/Hz" in df_raw.columns:
        from kabal.core.parsers.biologic_peis import extract_biologic_eis_spectra

        metadata.eis_spectra = extract_biologic_eis_spectra(df_raw, dataset_id="")

    return canonical_df, metadata, warnings
