"""Detection pipeline for file format and electrochemical technique.

Per PRD Section 7.1:
- Format detection must be based on content signatures (column names, header structure,
  magic bytes), never on file extension alone.
- Technique detection analyzes header markers and time-series column signatures.
"""

from __future__ import annotations

import re
from pathlib import Path

from kabal.core.filename_tokens import split_ec_lab_suffix
from kabal.core.techniques import technique_from_tag

BIOLOGIC_MPR_MAGIC = b"BIO-LOGIC MODULAR FILE"


def detect_file_format(file_path: str | Path) -> str:
    """Detect instrument and file format based on content signatures.

    Returns one of:
    - 'biologic_mpr': BioLogic binary format
    - 'biologic_mpt': BioLogic EC-Lab ASCII export with header
    - 'biologic_txt': BioLogic headerless ASCII export
    - 'maccor_txt': Maccor text export
    - 'generic': Other tabular CSV/TXT
    - 'unknown': Unrecognized format
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")

    # Check for binary BioLogic (.mpr)
    with open(path, "rb") as f:
        head_bytes = f.read(64)
        if head_bytes.startswith(BIOLOGIC_MPR_MAGIC):
            return "biologic_mpr"

    # Read text lines for signature inspection
    text_content = ""
    for enc in ["utf-8", "windows-1252", "latin-1"]:
        try:
            with open(path, "r", encoding=enc) as f:
                text_content = "".join(f.readline() for _ in range(40))
            break
        except UnicodeDecodeError:
            continue

    if not text_content:
        return "unknown"

    lines = [line.strip() for line in text_content.splitlines() if line.strip()]
    if not lines:
        return "unknown"

    # BioLogic Loop index helper file: starts with 'VMP EXPERIMENT LOOP INDEXES'
    if lines and lines[0].startswith("VMP EXPERIMENT LOOP INDEXES"):
        return "biologic_loop"
    # BioLogic settings (.mps, the programmed protocol) and log (.mpl) helper files (Phase 12a): never a dataset of their own
    if lines[0].upper().startswith("EC-LAB SETTING FILE"):
        return "biologic_mps"
    if lines[0].upper().startswith("EC-LAB LOG FILE"):
        return "biologic_log"

    # BioLogic MPT: contains 'EC-Lab ASCII FILE' or 'Nb header lines'
    if any("EC-Lab ASCII FILE" in line or "Nb header lines" in line for line in lines[:10]):
        return "biologic_mpt"

    # Maccor TXT: header keys like Tester Maccor, Procedure, or Maccor column structure
    maccor_keywords = ["Tester\tMaccor", "Tester Maccor", "Procedure\t", "Rec\tTime\tVoltage\tCurrent"]
    if any(any(kw in line for kw in maccor_keywords) for line in lines[:20]):
        return "maccor_txt"
    if any(line.startswith("Rec\t") and "Voltage" in line and "Current" in line for line in lines[:25]):
        return "maccor_txt"

    # BioLogic headerless TXT: column names on first line like Ewe/V, time/s, I/mA
    first_line_cols = [c.strip() for c in lines[0].split("\t")]
    biologic_cols = {"Ewe/V", "time/s", "I/mA", "<I>/mA", "mode", "ox/red"}
    if len(set(first_line_cols) & biologic_cols) >= 2:
        return "biologic_txt"

    # Check comma or semicolon delimited BioLogic cols as well
    first_line_csv_cols = [c.strip() for c in re.split(r"[,;]", lines[0])]
    if len(set(first_line_csv_cols) & biologic_cols) >= 2:
        return "biologic_txt"

    return "generic"


def companion_export_of(file_path: str | Path, all_paths: list[str | Path]) -> str | None:
    """The name of the ``.mpr`` this text file is a partial EC-Lab export of, or ``None`` (Phase 12a).

    A text file that no parser accepts (format ``generic``) and that sits next to an ``.mpr`` of the same stem in the same import is a
    column subset EC-Lab exported from it (e.g. ``cycle number`` + ``Q discharge/mA.h``, or ``Re(Z)/Ohm`` ``-Im(Z)/Ohm`` ``freq/Hz`` as
    read in tests/data/rate_bcd): the .mpr holds the full data, so the text file is reported, not imported and not counted as failed."""
    path = Path(file_path)
    if path.suffix.lower() == ".mpr":
        return None
    for other in all_paths:
        o = Path(other)
        if o.suffix.lower() == ".mpr" and o.stem == path.stem and o.parent == path.parent:
            return o.name
    return None


def detect_technique(
    file_path: str | Path,
    detected_format: str | None = None,
    column_names: list[str] | None = None,
) -> str:
    """Detect electrochemical technique (cycling, cv, eis, ocv, unknown).

    Inspects file content, headers, column names, and filename cues.
    """
    path = Path(file_path)
    filename_lower = path.name.lower()

    if detected_format is None:
        detected_format = detect_file_format(file_path)

    # 1. Check for EIS by column names
    if column_names:
        cols_lower = [c.lower() for c in column_names]
        if any("freq" in c for c in cols_lower) or any("z/ohm" in c for c in cols_lower):
            return "eis"

    # 2. Check technique from header text if text file
    if detected_format in ("biologic_mpt", "maccor_txt"):
        for enc in ["utf-8", "windows-1252", "latin-1"]:
            try:
                with open(path, "r", encoding=enc) as f:
                    header_sample = "".join(f.readline() for _ in range(50)).lower()
                if "impedance spectroscopy" in header_sample or "peis" in header_sample or "geis" in header_sample:
                    return "eis"
                if "cyclic voltammetry" in header_sample or "\ncv\n" in header_sample:
                    return "cv"
                if "open circuit voltage" in header_sample:
                    return "ocv"
                if (
                    "modulo bat" in header_sample
                    or "gcpl" in header_sample
                    or "cycling" in header_sample
                    or "battery capacity determination" in header_sample
                ):
                    return "cycling"
                break
            except UnicodeDecodeError:
                pass

    # 3. EC-Lab suffix with a known technique tag (shared table, Phase 12a): _01_BCD, __03_MB_C04, _PEISFINAL
    tag = split_ec_lab_suffix(path.stem).technique
    stored = technique_from_tag(tag)
    if stored is not None:
        return "eis" if stored == "peis" else stored

    # 4. Check filename indicators (e.g. EC-Lab linked technique naming: __01_OCV_, __02_PEIS_, __03_MB_)
    if (
        re.search(r"__\d+_(peis|geis|eis)[\._]", filename_lower)
        or "_peis_" in filename_lower
        or "_eis_" in filename_lower
    ):
        return "eis"
    if re.search(r"__\d+_ocv[\._]", filename_lower) or "_ocv_" in filename_lower:
        return "ocv"
    if re.search(r"__\d+_cv[\._]", filename_lower) or "_cv_" in filename_lower:
        return "cv"
    if (
        re.search(r"__\d+_(mb|gcpl|cyc)[\._]", filename_lower)
        or "_mb_" in filename_lower
        or "cyc" in filename_lower
        or "cycling" in filename_lower
    ):
        return "cycling"

    return "unknown"
