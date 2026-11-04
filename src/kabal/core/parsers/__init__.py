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

#: Version of the code that turns a raw file into stored data (parsers, unit handling, segmentation at import). Bump it
#: whenever a change makes the SAME file produce different stored data. Every dataset records the version that produced
#: it (``header_extra["parser_version"]``), so a dashboard panel can say "data updated" after such a fix is applied by
#: re-importing / reprocessing (``panel_render.experiment_stamps``).
PARSER_VERSION = "1"


def parse_file(
    file_path: str | Path,
    **kwargs: Any,
) -> tuple[pd.DataFrame, DatasetMetadata, list[str]]:
    """Detect format and parse an electrochemical data file into canonical form (stamped with ``PARSER_VERSION``)."""
    df, metadata, warnings = _dispatch(file_path, **kwargs)
    metadata.header_extra["parser_version"] = PARSER_VERSION
    return df, metadata, warnings


def _dispatch(
    file_path: str | Path,
    **kwargs: Any,
) -> tuple[pd.DataFrame, DatasetMetadata, list[str]]:
    fmt = detect_file_format(file_path)
    if fmt == "biologic_loop":
        raise ValueError("BioLogic loop index helper file (_LOOP.txt) cannot be parsed as a standalone dataset.")
    elif fmt == "biologic_mps":
        raise ValueError("EC-Lab settings file (.mps): read as the protocol of its data files, not as a dataset.")
    elif fmt == "biologic_log":
        raise ValueError("EC-Lab log file (.mpl): not needed by Kabal (the .mpr holds the same start time), not imported.")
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
    "PARSER_VERSION",
    "parse_biologic_loop",
    "parse_biologic_mpr",
    "parse_biologic_mpt",
    "parse_biologic_txt",
    "parse_file",
    "parse_maccor_txt",
    "validate_loop_indexes",
]
