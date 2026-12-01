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
import math
import struct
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
from kabal.core.segmentation import ec_lab_counter, segment_file
from kabal.core.techniques import technique_from_tag

logger = logging.getLogger(__name__)

# Register known modern EC-Lab column IDs not present in standard galvani
EXTRA_VMP_COLUMN_TYPES: dict[int, tuple[str, str]] = {
    115: ("Energy ce charge/W.h", "<f8"),
    116: ("Energy ce discharge/W.h", "<f8"),
    176: ("Re(Zwe-ce)/Ohm", "<f4"),
    177: ("-Im(Zwe-ce)/Ohm", "<f4"),
    182: ("step time/s", "<f8"),
    185: ("unknown_185", "<f4"),
    215: ("<Ece>/V", "<f4"),
    219: ("THD Ece/%", "<f4"),
    222: ("NSD Ece/%", "<f4"),
    225: ("NSR Ece/%", "<f4"),
    242: ("|Ece h2|/V", "<f4"),
    243: ("|Ece h3|/V", "<f4"),
    244: ("|Ece h4|/V", "<f4"),
    245: ("|Ece h5|/V", "<f4"),
    246: ("|Ece h6|/V", "<f4"),
    247: ("|Ece h7|/V", "<f4"),
}

for col_id, mapping in EXTRA_VMP_COLUMN_TYPES.items():
    if col_id not in bl.VMPdata_colID_dtype_map:
        bl.VMPdata_colID_dtype_map[col_id] = mapping

_orig_vmp_dtype_from_colIDs = bl.VMPdata_dtype_from_colIDs


def _contextual_vmp_dtype_from_colIDs(colIDs: list[int]) -> tuple[np.dtype, dict]:
    """Dynamically context-switch ambiguous column IDs (174, 175) based on technique column presence."""
    is_eis = 32 in colIDs or 33 in colIDs or 34 in colIDs
    old_174 = bl.VMPdata_colID_dtype_map.get(174)
    old_175 = bl.VMPdata_colID_dtype_map.get(175)
    try:
        if is_eis:
            bl.VMPdata_colID_dtype_map[174] = ("Phase(Zwe-ce)/deg", "<f4")
            bl.VMPdata_colID_dtype_map[175] = ("|Zwe-ce|/Ohm", "<f4")
        else:
            bl.VMPdata_colID_dtype_map[174] = ("<Ewe>/V", "<f4")
            bl.VMPdata_colID_dtype_map[175] = ("<Ece>/V", "<f4")
        return _orig_vmp_dtype_from_colIDs(colIDs)
    finally:
        if old_174 is not None:
            bl.VMPdata_colID_dtype_map[174] = old_174
        if old_175 is not None:
            bl.VMPdata_colID_dtype_map[175] = old_175


bl.VMPdata_dtype_from_colIDs = _contextual_vmp_dtype_from_colIDs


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


def _extract_vmp_settings_from_stream(
    fileobj: Any,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Extract and validate VMP settings from an open binary file stream."""
    warnings: list[str] = []

    magic = fileobj.read(len(bl.MPR_MAGIC))
    if magic != bl.MPR_MAGIC:
        return None, [f"Invalid .mpr file magic: {magic!r}"]

    vmp_set = None
    for mod in bl.read_VMP_modules(fileobj):
        sn = mod.get("shortname", b"").strip()
        if sn == b"VMP Set":
            vmp_set = mod
            break

    if not vmp_set:
        return None, ["No VMP Set module found in .mpr"]

    ver = vmp_set.get("version")
    if ver != 0:
        msg = f"Unsupported VMP Set module version {ver}. Extraction supported for version 0."
        logger.warning(msg)
        return None, [msg]

    raw = vmp_set.get("data", b"")
    if len(raw) < 650:
        msg = f"VMP Set payload too short: {len(raw)} bytes (minimum 650 required)"
        logger.warning(msg)
        return None, [msg]

    # Structural alignment checks
    # 1. Comments length prefix at offset 7
    comm_len = raw[7]
    if comm_len > 500 or 8 + comm_len > len(raw):
        msg = "Structural alignment failed: invalid comments length prefix at offset 7"
        logger.warning(msg)
        return None, [msg]
    comm_str = raw[8 : 8 + comm_len].decode("latin-1", errors="replace").strip()

    # 2. Electrode material length prefix at offset 286
    mat_len = raw[286]
    if mat_len > 128 or 287 + mat_len > len(raw):
        msg = "Structural alignment failed: invalid material length prefix at offset 286"
        logger.warning(msg)
        return None, [msg]
    mat_str = raw[287 : 287 + mat_len].decode("latin-1", errors="replace").strip()
    if not all(c.isprintable() or c in "\r\n\t " for c in mat_str):
        msg = "Structural alignment failed: non-printable material string at offset 287"
        logger.warning(msg)
        return None, [msg]

    # 3. Reference electrode length prefix at offset 533
    ref_len = raw[533]
    if ref_len > 64 or 534 + ref_len > len(raw):
        msg = "Structural alignment failed: invalid reference electrode length prefix at offset 533"
        logger.warning(msg)
        return None, [msg]
    ref_str = raw[534 : 534 + ref_len].decode("latin-1", errors="replace").strip()
    if not all(c.isprintable() or c in "\r\n\t " for c in ref_str):
        msg = "Structural alignment failed: non-printable reference electrode string at offset 534"
        logger.warning(msg)
        return None, [msg]

    # Unpack binary numeric values
    act_mg = struct.unpack_from("<f", raw, 263)[0]
    char_mg = struct.unpack_from("<f", raw, 588)[0]
    area = struct.unpack_from("<f", raw, 529)[0]
    cap = struct.unpack_from("<f", raw, 604)[0]

    # Plausibility checks
    # Mass: 0.01 - 5000 mg
    act_g = None
    if math.isnan(act_mg) or math.isinf(act_mg) or act_mg <= 0:
        warnings.append("Active mass is non-positive or NaN")
    elif not (0.01 <= act_mg <= 5000.0):
        warnings.append(f"Active mass {act_mg} mg outside plausibility range [0.01, 5000] mg")
    else:
        act_g = act_mg * 1e-3

    char_g = None
    if math.isnan(char_mg) or math.isinf(char_mg) or char_mg <= 0:
        warnings.append("Characteristic mass is non-positive or NaN")
    elif not (0.01 <= char_mg <= 5000.0):
        warnings.append(f"Characteristic mass {char_mg} mg outside plausibility range [0.01, 5000] mg")
    else:
        char_g = char_mg * 1e-3

    area_val = None
    if math.isnan(area) or math.isinf(area) or area <= 0:
        warnings.append("Electrode area is non-positive or NaN")
    elif not (0.01 <= area <= 100.0):
        warnings.append(f"Electrode area {area} cm2 outside plausibility range [0.01, 100] cm2")
    else:
        area_val = float(area)

    cap_val = None
    if math.isnan(cap) or math.isinf(cap) or cap <= 0:
        warnings.append("Battery capacity is non-positive or NaN")
    elif not (0.0001 <= cap <= 10000.0):
        warnings.append(f"Battery capacity {cap} mAh outside plausibility range [0.0001, 10000] mAh")
    else:
        cap_val = float(cap)

    # Discrepancy check between active mass and characteristic mass
    if act_g is not None and char_g is not None:
        rel_diff = abs(act_mg - char_mg) / max(act_mg, char_mg)
        if rel_diff > 0.001:
            warnings.append(f"File masses differ: active {act_mg:.4g} mg vs characteristic {char_mg:.4g} mg")

    res = {
        "active_mass_g": act_g,
        "active_mass_mg": float(act_mg) if act_g is not None else None,
        "characteristic_mass_g": char_g,
        "characteristic_mass_mg": float(char_mg) if char_g is not None else None,
        "area_cm2": area_val,
        "battery_capacity_mAh": cap_val,
        "electrode_material": mat_str,
        "reference_electrode": ref_str,
        "comment": comm_str,
    }
    return res, warnings


def extract_mpr_vmp_settings(
    file_or_path: str | Path | Any,
) -> tuple[dict[str, Any] | None, list[str]]:
    """Extract metadata from the EC-Lab .mpr VMP settings module ('VMP Set   ').

    Supported and verified for VMP Set module version 0 (observed in EC-Lab v11.71).
    Validates structural alignment of text fields and applies plausibility bounds:
    - Mass: 0.01 - 5000 mg
    - Area: 0.01 - 100 cm²
    - Battery capacity: 0.0001 - 10000 mAh
    Rejects NaN/inf/<=0. Refuses unsupported versions cleanly without guessing.

    Returns:
        (extracted_dict, warnings)
    """
    if isinstance(file_or_path, (str, Path)):
        p = Path(file_or_path)
        if not p.is_file():
            return None, [f"File not found: {file_or_path}"]
        with open(p, "rb") as fileobj:
            return _extract_vmp_settings_from_stream(fileobj)
    else:
        return _extract_vmp_settings_from_stream(file_or_path)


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

    # 1. Extract metadata from VMP settings module
    extracted, mpr_meta_warnings = extract_mpr_vmp_settings(path)
    warnings.extend(mpr_meta_warnings)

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

    # Metadata extraction
    composite_mass_g = None

    if active_mass_g_override is not None:
        active_mass_g = active_mass_g_override
        mass_source = "user"
        mass_confirmed = True
    elif extracted and extracted.get("active_mass_g") is not None:
        active_mass_g = extracted["active_mass_g"]
        mass_source = "file"
        mass_confirmed = False
    else:
        active_mass_g = None
        mass_source = "none"
        mass_confirmed = False
        warnings.append("Binary .mpr does not contain active mass metadata.")

    characteristic_mass_g = extracted.get("characteristic_mass_g") if extracted else None
    characteristic_mass_source = "file" if characteristic_mass_g is not None else "none"

    area_cm2 = extracted.get("area_cm2") if extracted else None

    nominal_capacity_mAh = extracted.get("battery_capacity_mAh") if extracted else None
    nominal_capacity_source = "file" if nominal_capacity_mAh is not None else "none"
    nominal_capacity_confirmed = False

    # Theoretical capacity: only a value the user gives. The EC-Lab battery capacity (``nominal_capacity_mAh``, source "file") is kept as
    # file information and never becomes a theoretical capacity or a C-rate basis: in the user's files it is an EC-Lab default they never
    # set (Phase 12 review answer 1, 2026-11-04; 1C = theoretical capacity of the composition × active mass).
    if theoretical_capacity_mAh_g is not None:
        theo_cap = theoretical_capacity_mAh_g
        theo_source = "user"
        theo_confirmed = True
    else:
        theo_cap = None
        theo_source = "none"
        theo_confirmed = False

    # C-rate capacity basis
    capacity_basis_Ah: float | None = None
    c_rate_basis_mAh: float | None = None
    c_rate_basis_source = "none"

    if theo_cap is not None and active_mass_g is not None:
        c_rate_basis_mAh = theo_cap * active_mass_g
        capacity_basis_Ah = c_rate_basis_mAh * 1e-3
        c_rate_basis_source = "theoretical_user"
    else:
        warnings.append("No theoretical capacity given; c_rate set to NaN until 1C is known (theoretical capacity × active mass).")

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

    # Run segmentation: EC-Lab's half-cycle counter when it counts, else Kabal's detection (2026-12-01)
    counter, counter_col = ec_lab_counter(rec_data)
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
            theo_cap,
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
        **cycle_info,
    }
    if extracted:
        header_extra["battery_capacity_mAh"] = extracted.get("battery_capacity_mAh")
        header_extra["characteristic_mass_g"] = characteristic_mass_g
        header_extra["characteristic_mass_mg"] = extracted.get("characteristic_mass_mg")
        header_extra["active_mass_mg"] = extracted.get("active_mass_mg")
        header_extra["electrode_material"] = extracted.get("electrode_material")
        header_extra["reference_electrode"] = extracted.get("reference_electrode")
        if extracted.get("comment"):
            header_extra["comment"] = extracted.get("comment")

    from kabal.core.linking import extract_filename_metadata

    fn_meta = extract_filename_metadata(path.name)
    fn_tech = fn_meta.get("technique")
    if "freq/Hz" in field_names:
        # content first: a frequency column is an impedance file whatever its name says (e.g. ``_PEISFINAL`` without a step number)
        detected_technique = "peis"
    elif fn_tech:
        detected_technique = technique_from_tag(fn_tech) or fn_tech.lower()
    elif np.any(np.abs(current_A) > 1e-9):
        detected_technique = "cycling"
    elif len(current_A) > 0:
        detected_technique = "ocv"
    else:
        detected_technique = "unknown"

    metadata = DatasetMetadata(
        name=path.stem,
        technique=detected_technique,
        instrument="biologic",
        source_filename=path.name,
        file_hash=compute_file_sha256(path),
        mass_type="active",
        composite_mass_g=composite_mass_g,
        active_mass_g=active_mass_g,
        mass_source=mass_source,
        mass_confirmed=mass_confirmed,
        characteristic_mass_g=characteristic_mass_g,
        characteristic_mass_source=characteristic_mass_source,
        area_cm2=area_cm2,
        nominal_capacity_mAh=nominal_capacity_mAh,
        nominal_capacity_source=nominal_capacity_source,
        nominal_capacity_confirmed=nominal_capacity_confirmed,
        theoretical_capacity_mAh_g=theo_cap,
        theoretical_capacity_source=theo_source,
        theoretical_capacity_confirmed=theo_confirmed,
        header_extra=header_extra,
        first_half_cycle=detected_first_dir,
        parser_warnings=warnings,
    )

    if detected_technique == "peis" or "freq/Hz" in field_names:
        from kabal.core.parsers.biologic_peis import extract_biologic_eis_spectra

        metadata.eis_spectra = extract_biologic_eis_spectra(rec_data, dataset_id="")

    return canonical_df, metadata, warnings
