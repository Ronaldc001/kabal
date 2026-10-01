"""Parser for BioLogic EC-Lab headerless ASCII export files (.txt).

Per PRD Section 7.1:
- Headerless tabular export with columns like Ewe/V, time/s, I/mA, mode.
- Internal units strictly SI (s, V, A, Ah, Wh).
- Extracts filename metadata hints if present.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from kabal.core.model import (
    CURRENT_COL,
    STEP_INDEX_COL,
    TIME_COL,
    VOLTAGE_COL,
    DatasetMetadata,
    compute_file_sha256,
)
from kabal.core.parsers.biologic_mpt import (
    _extract_c_rate_filename_hint,
    _extract_composite_mass_g,
)
from kabal.core.segmentation import segment_timeseries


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

    # Check filename metadata hints
    composite_mass_g = _extract_composite_mass_g([], path.name)
    fn_hint = _extract_c_rate_filename_hint(path.name)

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
    canonical_df, detected_first_dir = segment_timeseries(
        canonical_df,
        step_indices=step_indices,
        capacity_basis_Ah=capacity_basis_Ah,
        first_half_cycle=first_half_cycle_override,
    )

    header_extra: dict[str, any] = {
        "c_rate_basis_mAh": c_rate_basis_mAh,
        "c_rate_basis_source": c_rate_basis_source,
    }
    if fn_hint is not None:
        header_extra["filename_c_rate_hint"] = fn_hint
        active_current_mA = np.abs(current_A[np.abs(current_A) > 1e-9]) * 1e3
        if len(active_current_mA) > 0:
            header_extra["suggested_basis_mAh"] = float(np.mean(active_current_mA) / fn_hint)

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
