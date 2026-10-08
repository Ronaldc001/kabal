"""Parser for BioLogic EC-Lab binary files (.mpr).

Per PRD Section 7.3:
- Read with galvani.
- Modern EC-Lab column ID extensions registered at runtime.
- If unknown column IDs prevent parsing, surfaces:
  "Cannot decode .mpr format for this file. Please export as .mpt from EC-Lab."
- Internal units strictly SI (s, V, A, Ah, Wh).
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

import galvani
import galvani.BioLogic as bl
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
from kabal.core.segmentation import segment_timeseries

logger = logging.getLogger(__name__)

# Register known modern EC-Lab column IDs not present in standard galvani
EXTRA_VMP_COLUMN_TYPES: dict[int, tuple[str, str]] = {
    115: ("Energy ce charge/W.h", "<f8"),
    116: ("Energy ce discharge/W.h", "<f8"),
    182: ("step time/s", "<f8"),
    185: ("unknown_185", "<f4"),
    215: ("<Ece>/V", "<f4"),
}

for col_id, mapping in EXTRA_VMP_COLUMN_TYPES.items():
    if col_id not in bl.VMPdata_colID_dtype_map:
        bl.VMPdata_colID_dtype_map[col_id] = mapping


def _robust_parse_biologic_date(date_text: Any) -> date:
    """Parse BioLogic date from various formats used by EC-Lab files."""
    if isinstance(date_text, bytes):
        date_string = date_text.decode("ascii", errors="replace")
    else:
        date_string = str(date_text)
    date_string = date_string.strip("\x00 \t\r\n")
    date_formats = [
        "%m/%d/%y",
        "%m-%d-%y",
        "%m.%d.%y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d.%m.%y",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%Y.%m.%d",
        "%d/%m/%Y",
        "%m/%d/%Y",
    ]
    for fmt in date_formats:
        try:
            tm = time.strptime(date_string, fmt)
            return date(tm.tm_year, tm.tm_mon, tm.tm_mday)
        except ValueError:
            continue
    raise ValueError(f"Could not parse BioLogic date {date_string!r} with supported formats")


bl.parse_BioLogic_date = _robust_parse_biologic_date

_orig_mpr_init = bl.MPRfile.__init__


def _safe_mpr_init(self: Any, file_or_path: Any) -> None:
    try:
        _orig_mpr_init(self, file_or_path)
    except ValueError as e:
        if "Date mismatch" in str(e):
            logger.warning("BioLogic .mpr date mismatch ignored during module init: %s", e)
        else:
            raise


bl.MPRfile.__init__ = _safe_mpr_init


def parse_biologic_mpr(
    file_path: str | Path,
    theoretical_capacity_mAh_g: float | None = None,
    active_mass_g_override: float | None = None,
    first_half_cycle_override: str | None = None,
) -> tuple[pd.DataFrame, DatasetMetadata, list[str]]:
    """Parse a BioLogic .mpr binary file into canonical model.

    Returns:
        timeseries_df: Canonical DataFrame with SI units and segmentation
        metadata: DatasetMetadata record
        warnings: List of parser warnings
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")

    warnings: list[str] = []

    try:
        mpr = galvani.MPRfile(str(path))
    except Exception as e:
        error_msg = (
            f"Cannot decode .mpr format for {path.name}: This .mpr version is not supported yet. "
            "Please export as .mpt from EC-Lab."
        )
        raise ValueError(error_msg) from e

    rec_data = mpr.data
    field_names = rec_data.dtype.names or ()

    # Map time
    time_col = None
    for cand in ["time/s", "time"]:
        if cand in field_names:
            time_col = cand
            break
    if time_col is None:
        raise ValueError(f"No time column found in .mpr {path.name}")

    # Map voltage
    volt_col = None
    for cand in ["Ewe/V", "<Ewe>/V", "Ewe"]:
        if cand in field_names:
            volt_col = cand
            break
    if volt_col is None:
        raise ValueError(f"No voltage column found in .mpr {path.name}")

    # Map current
    curr_col = None
    for cand in ["I/mA", "<I>/mA", "I"]:
        if cand in field_names:
            curr_col = cand
            break

    time_s = np.asarray(rec_data[time_col], dtype=float)
    voltage_V = np.asarray(rec_data[volt_col], dtype=float)
    if curr_col is not None:
        current_A = np.asarray(rec_data[curr_col], dtype=float) * 1e-3
    else:
        # E.g. OCV files where no current column was saved
        current_A = np.zeros_like(time_s)

    # Step index (Ns)
    step_indices = None
    if "Ns" in field_names:
        step_indices = np.asarray(rec_data["Ns"], dtype=int)

    # Instrument capacity
    instrument_capacity_Ah = None
    for cand in ["Capacity/mA.h", "(Q-Qo)/mA.h", "Q discharge/mA.h", "Q charge/mA.h"]:
        if cand in field_names:
            instrument_capacity_Ah = np.abs(np.asarray(rec_data[cand], dtype=float)) * 1e-3
            break

    # Metadata extraction (Simplification Rule: active mass only from dedicated fields, none here)
    composite_mass_g = None

    active_mass_g = active_mass_g_override
    mass_source = "user" if active_mass_g is not None else "none"
    mass_confirmed = active_mass_g is not None

    if active_mass_g is None:
        warnings.append("Binary .mpr does not contain active mass metadata.")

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
    if instrument_capacity_Ah is not None:
        canonical_df["instrument_capacity_Ah"] = instrument_capacity_Ah

    # Run segmentation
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

    raw_timestamp = getattr(mpr, "timestamp", None)
    raw_startdate = getattr(mpr, "startdate", None)

    start_date_iso: str | None = None
    if raw_timestamp is not None:
        if isinstance(raw_timestamp, datetime):
            start_date_iso = raw_timestamp.isoformat()
        else:
            start_date_iso = str(raw_timestamp)
    elif raw_startdate is not None:
        if isinstance(raw_startdate, (date, datetime)):
            start_date_iso = raw_startdate.isoformat()
        else:
            start_date_iso = str(raw_startdate)

    if start_date_iso is None:
        logger.warning(
            "Could not extract acquisition start date from .mpr settings or log module for %s",
            path.name,
        )

    header_extra: dict[str, Any] = {
        "timestamp": raw_timestamp,
        "startdate": start_date_iso,
        "started": start_date_iso,
        "acquisition_started_on": start_date_iso,
        "c_rate_basis_mAh": c_rate_basis_mAh,
        "c_rate_basis_source": c_rate_basis_source,
        "filename": path.name,
    }

    metadata = DatasetMetadata(
        name=path.stem,
        technique="cycling" if np.any(np.abs(current_A) > 1e-9) else "ocv",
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
