"""Parser for BioLogic EC-Lab headerless ASCII export files (.txt).

Per PRD Section 7.1:
- Headerless tabular export with columns like Ewe/V, time/s, I/mA, mode.
- Internal units strictly SI (s, V, A, Ah, Wh).
- Extracts filename metadata hints if present.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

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


def parse_biologic_txt(
    file_path: str | Path,
    theoretical_capacity_mAh_g: float | None = None,
    active_mass_g_override: float | None = None,
    first_half_cycle_override: str | None = None,
) -> tuple[pd.DataFrame, DatasetMetadata, list[str]]:
    """Parse a BioLogic headerless ASCII export into canonical model.

    Returns:
        timeseries_df: Canonical DataFrame with SI units and segmentation
        metadata: DatasetMetadata record
        warnings: List of parser warnings
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")

    warnings: list[str] = []

    # Sniff delimiter from first line (default tab)
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        first_line = f.readline()
    delimiter = "\t" if "\t" in first_line else (";" if ";" in first_line else ",")

    # Read data table
    df_raw = pd.read_csv(path, sep=delimiter)
    df_raw.columns = [c.strip() for c in df_raw.columns]

    time_col = None
    for cand in ["time/s", "Time/s", "time"]:
        if cand in df_raw.columns:
            time_col = cand
            break
    if time_col is None:
        raise ValueError(f"No time column found in {path.name}")

    volt_col = None
    for cand in ["Ewe/V", "<Ewe>/V", "Ewe"]:
        if cand in df_raw.columns:
            volt_col = cand
            break
    if volt_col is None:
        raise ValueError(f"No voltage column found in {path.name}")

    curr_col = None
    for cand in ["I/mA", "<I>/mA", "I"]:
        if cand in df_raw.columns:
            curr_col = cand
            break
    if curr_col is None:
        raise ValueError(f"No current column found in {path.name}")

    time_s = df_raw[time_col].to_numpy(dtype=float)
    voltage_V = df_raw[volt_col].to_numpy(dtype=float)
    current_A = df_raw[curr_col].to_numpy(dtype=float) * 1e-3

    step_indices = None
    if "mode" in df_raw.columns:
        step_indices = df_raw["mode"].to_numpy(dtype=int)

    # Check metadata (Simplification Rule: active mass only from dedicated fields, none here)
    composite_mass_g = None

    active_mass_g = active_mass_g_override
    mass_source = "user" if active_mass_g is not None else "none"
    mass_confirmed = active_mass_g is not None

    if active_mass_g is None:
        warnings.append("Headerless export contains no mass metadata.")

    # C-rate capacity basis
    capacity_basis_Ah: float | None = None
    c_rate_basis_mAh: float | None = None
    c_rate_basis_source = "none"

    if theoretical_capacity_mAh_g is not None and active_mass_g is not None:
        c_rate_basis_mAh = theoretical_capacity_mAh_g * active_mass_g
        capacity_basis_Ah = c_rate_basis_mAh * 1e-3
        c_rate_basis_source = "theoretical_user"
    else:
        warnings.append("No confirmed theoretical capacity or C-rate basis available; c_rate set to NaN.")

    # Build canonical DataFrame
    canonical_df = pd.DataFrame(
        {
            TIME_COL: time_s,
            VOLTAGE_COL: voltage_V,
            CURRENT_COL: current_A,
            STEP_INDEX_COL: step_indices if step_indices is not None else 0,
        }
    )

    # Run segmentation
    counter, counter_col = ec_lab_counter(df_raw)
    canonical_df, detected_first_dir, cycle_info = segment_file(
        canonical_df,
        counter,
        counter_col,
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

    header_extra: dict[str, Any] = {
        "c_rate_basis_mAh": c_rate_basis_mAh,
        "c_rate_basis_source": c_rate_basis_source,
        "filename": path.name,
        **cycle_info,
    }

    metadata = DatasetMetadata(
        name=path.stem,
        technique="cycling",
        instrument="biologic",
        source_filename=path.name,
        file_hash=compute_file_sha256(path),
        mass_type="active",
        composite_mass_g=composite_mass_g,
        active_mass_g=active_mass_g,
        mass_source=mass_source,
        mass_confirmed=mass_confirmed,
        theoretical_capacity_mAh_g=theoretical_capacity_mAh_g,
        theoretical_capacity_source="user" if theoretical_capacity_mAh_g is not None else "none",
        theoretical_capacity_confirmed=theoretical_capacity_mAh_g is not None,
        header_extra=header_extra,
        first_half_cycle=detected_first_dir,
        parser_warnings=warnings,
    )

    return canonical_df, metadata, warnings
