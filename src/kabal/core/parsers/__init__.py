from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from kabal.core.detect import detect_file_format
from kabal.core.model import DatasetMetadata
from kabal.core.parsers.biologic_loop import parse_biologic_loop, validate_loop_indexes
from kabal.core.parsers.biologic_mpr import parse_biologic_mpr
from kabal.core.parsers.biologic_mpt import parse_biologic_mpt
from kabal.core.parsers.biologic_txt import parse_biologic_txt
from kabal.core.parsers.maccor_txt import parse_maccor_txt


def parse_file(
    file_path: str | Path,
    **kwargs: Any,
) -> tuple[pd.DataFrame, DatasetMetadata, list[str]]:
    """Detect format and parse an electrochemical data file into canonical form."""
    fmt = detect_file_format(file_path)
    if fmt == "biologic_loop":
        raise ValueError("BioLogic loop index helper file (_LOOP.txt) cannot be parsed as a standalone dataset.")
    elif fmt == "biologic_mpr":
        return parse_biologic_mpr(file_path, **kwargs)
    elif fmt == "biologic_mpt":
        return parse_biologic_mpt(file_path, **kwargs)
    elif fmt == "biologic_txt":
        return parse_biologic_txt(file_path, **kwargs)
    elif fmt == "maccor_txt":
        return parse_maccor_txt(file_path, **kwargs)
    else:
        raise ValueError(f"Unsupported file format '{fmt}' for file: {file_path}")


__all__ = [
    "parse_biologic_loop",
    "parse_biologic_mpr",
    "parse_biologic_mpt",
    "parse_biologic_txt",
    "parse_file",
    "parse_maccor_txt",
    "validate_loop_indexes",
]

