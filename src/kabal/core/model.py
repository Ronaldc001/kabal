"""Canonical data model, metadata structures, and constants for Kabal.

Per PRD Section 4.1 and Section 6:
- Internal units are strictly SI (seconds, volts, amperes, ampere-hours, watt-hours).
- Sign convention: positive current = charge (oxidation of working electrode),
  negative current = discharge (reduction of working electrode).
- Modules in core/ must never import Panel, DuckDB, or UI/storage libraries.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

# Canonical column names for time-series data
TIME_COL = "time_s"
VOLTAGE_COL = "voltage_V"
CURRENT_COL = "current_A"
STEP_INDEX_COL = "step_index"
STEP_TYPE_COL = "step_type"
HALF_CYCLE_COL = "half_cycle"
CYCLE_COL = "cycle"
CAPACITY_COL = "capacity_Ah"
ENERGY_COL = "energy_Wh"
C_RATE_COL = "c_rate"
TEMPERATURE_COL = "temperature_C"

# Canonical column names for EIS impedance data
FREQ_COL = "freq_Hz"
Z_RE_COL = "z_re_Ohm"
MINUS_Z_IM_COL = "minus_z_im_Ohm"
Z_IM_COL = "z_im_Ohm"
Z_MOD_COL = "z_mod_Ohm"
PHASE_COL = "phase_deg"
Z_WE_CE_RE_COL = "z_we_ce_re"
MINUS_Z_WE_CE_IM_COL = "minus_z_we_ce_im"

CANONICAL_COLUMNS: list[str] = [
    TIME_COL,
    VOLTAGE_COL,
    CURRENT_COL,
    STEP_INDEX_COL,
    STEP_TYPE_COL,
    HALF_CYCLE_COL,
    CYCLE_COL,
    CAPACITY_COL,
    ENERGY_COL,
    C_RATE_COL,
    TEMPERATURE_COL,
]

# Valid values for categorical fields
TECHNIQUES = {"cycling", "cv", "eis", "peis", "ocv", "unknown"}
INSTRUMENTS = {"biologic", "maccor", "generic", "unknown"}
MASS_TYPES = {"active", "composite"}
METADATA_SOURCES = {"file", "user", "inherited_from_sample", "none"}
FIRST_HALF_CYCLES = {"charge", "discharge"}
STEP_TYPES = {
    "cc_charge",
    "cc_discharge",
    "cv_charge",
    "cv_discharge",
    "rest",
    "other",
}


@dataclass
class DatasetMetadata:
    """Metadata record for an imported battery dataset."""

    dataset_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    sample_id: str | None = None
    technique: str = "unknown"  # cycling, cv, eis, ocv, unknown
    instrument: str = "unknown"  # biologic, maccor, generic
    source_filename: str = ""
    file_hash: str = ""  # SHA-256 hex digest
    import_date: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )
    cell_role: str = "active"  # "active" (default) or "control"

    # Mass & composite properties
    mass_type: str = "active"  # "active" or "composite"
    composite_mass_g: float | None = None
    active_fraction: float = 1.0  # Fraction of active material in composite (0-1)
    active_mass_g: float | None = None
    mass_source: str = "none"  # file, user, inherited_from_sample, none
    mass_confirmed: bool = False
    characteristic_mass_g: float | None = None
    characteristic_mass_source: str = "none"

    # Capacity & C-rate metadata
    theoretical_capacity_mAh_g: float | None = None
    theoretical_capacity_source: str = "none"
    theoretical_capacity_confirmed: bool = False

    nominal_capacity_mAh: float | None = None
    nominal_capacity_source: str = "none"
    nominal_capacity_confirmed: bool = False

    # Programmed steps and C-rate basis info
    # header_extra may contain:
    # - "steps": dict/list of programmed steps (Ns) with current_mode ("manual" / "c_rate")
    # - "c_rate_basis_mAh": float (effective capacity basis used)
    # - "c_rate_basis_source": str ("instrument", "theoretical_user", "hint_unconfirmed", etc.)
    header_extra: dict[str, Any] = field(default_factory=dict)

    # Geometry & cycling configuration
    area_cm2: float | None = None
    first_half_cycle: str = "charge"  # "charge" or "discharge"
    tags: list[str] = field(default_factory=list)
    notes: str = ""
    parser_warnings: list[str] = field(default_factory=list)
    eis_spectra: list[tuple[Any, Any]] | None = None


def compute_file_sha256(file_path: str | Path) -> str:
    """Compute SHA-256 hash of a file for duplicate detection."""
    sha = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            sha.update(chunk)
    return sha.hexdigest()


def compute_timeseries_fingerprint(
    time_s: Any,
    voltage_V: Any = None,
    current_A: Any = None,
    n_points: int = 100,
) -> str:
    """Compute deterministic SHA-256 fingerprint from the first N points of timeseries."""
    import numpy as np

    if isinstance(time_s, pd.DataFrame):
        df = time_s
        if df.empty or TIME_COL not in df.columns:
            return ""
        n = min(len(df), n_points)
        sub = df.iloc[:n]
        t = np.ascontiguousarray(sub[TIME_COL].to_numpy(), dtype=np.float64)
        v = (
            np.ascontiguousarray(sub[VOLTAGE_COL].to_numpy(), dtype=np.float32)
            if VOLTAGE_COL in sub.columns
            else np.zeros(n, dtype=np.float32)
        )
        i = (
            np.ascontiguousarray(sub[CURRENT_COL].to_numpy(), dtype=np.float32)
            if CURRENT_COL in sub.columns
            else np.zeros(n, dtype=np.float32)
        )
    else:
        if time_s is None or len(time_s) == 0:
            return ""
        n = min(len(time_s), n_points)
        t = np.ascontiguousarray(time_s[:n], dtype=np.float64)
        v = (
            np.ascontiguousarray(voltage_V[:n], dtype=np.float32)
            if voltage_V is not None
            else np.zeros(n, dtype=np.float32)
        )
        i = (
            np.ascontiguousarray(current_A[:n], dtype=np.float32)
            if current_A is not None
            else np.zeros(n, dtype=np.float32)
        )

    data_bytes = t.tobytes() + v.tobytes() + i.tobytes()
    return hashlib.sha256(data_bytes).hexdigest()


def create_empty_canonical_df() -> pd.DataFrame:
    """Create an empty DataFrame with the canonical schema and proper dtypes."""
    df = pd.DataFrame(
        {
            TIME_COL: pd.Series(dtype="float64"),
            VOLTAGE_COL: pd.Series(dtype="float64"),
            CURRENT_COL: pd.Series(dtype="float64"),
            STEP_INDEX_COL: pd.Series(dtype="int64"),
            STEP_TYPE_COL: pd.Series(
                dtype=pd.CategoricalDtype(categories=sorted(STEP_TYPES))
            ),
            HALF_CYCLE_COL: pd.Series(dtype="int64"),
            CYCLE_COL: pd.Series(dtype="int64"),
            CAPACITY_COL: pd.Series(dtype="float64"),
            ENERGY_COL: pd.Series(dtype="float64"),
            C_RATE_COL: pd.Series(dtype="float64"),
            TEMPERATURE_COL: pd.Series(dtype="float64"),
        }
    )
    return df


def check_theoretical_capacity_warning(
    max_capacity_Ah: float,
    active_mass_g: float | None,
    theoretical_capacity_mAh_g: float | None,
) -> str | None:
    """Check if specific capacity exceeds theoretical capacity by > 20% per PRD Section 10.

    Returns:
        Warning message string if threshold is exceeded, else None.
    """
    if active_mass_g is None or active_mass_g <= 0:
        return None
    if theoretical_capacity_mAh_g is None or theoretical_capacity_mAh_g <= 0:
        return None

    spec_cap_mAh_g = (max_capacity_Ah * 1000.0) / active_mass_g
    if spec_cap_mAh_g > 1.20 * theoretical_capacity_mAh_g:
        pct_excess = (
            (spec_cap_mAh_g - theoretical_capacity_mAh_g) / theoretical_capacity_mAh_g
        ) * 100.0
        return (
            f"Specific capacity exceeds theoretical by {pct_excess:.0f} % — "
            f"check mass, voltage window and reaction mechanism."
        )
    return None


@dataclass
class EISSpectrum:
    """Metadata and summary statistics for an individual EIS spectrum."""

    spectrum_id: str
    dataset_id: str
    spectrum_index: int
    cycle: int | None = None
    time_s: float | None = None
    e_dc_V: float | None = None
    i_dc_A: float | None = None
    point_count: int = 0
    freq_min_Hz: float | None = None
    freq_max_Hz: float | None = None


@dataclass
class EISPoint:
    """Single frequency-domain impedance point."""

    point_index: int
    freq_Hz: float
    z_re_Ohm: float
    minus_z_im_Ohm: float
    z_we_ce_re: float | None = None
    minus_z_we_ce_im: float | None = None

