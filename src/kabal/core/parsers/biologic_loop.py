"""Parser and validator for BioLogic EC-Lab loop index helper files (_LOOP.txt).

Per PRD and Phase 4 requirements:
- Content-based detection: first line "VMP EXPERIMENT LOOP INDEXES".
- File content consists of row indices where experiment loops start.
- Does not create a standalone dataset; loop indices are attached to the matching
  measurement data file as metadata (header_extra["loop_start_rows"]).
- Validation checks if each loop start coincides with a half-cycle boundary found by
  segmentation (within a few rows). If not, produces a warning.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from kabal.core.model import HALF_CYCLE_COL


def parse_biologic_loop(file_path: str | Path) -> list[int]:
    """Parse a BioLogic _LOOP.txt file into a list of row indices.

    Args:
        file_path: Path to the loop index file.

    Returns:
        List of integer row indices where loops start.
    """
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Loop file not found: {file_path}")

    indices: list[int] = []
    encodings = ["utf-8", "windows-1252", "latin-1"]
    lines: list[str] = []

    for enc in encodings:
        try:
            with open(path, "r", encoding=enc) as f:
                lines = [line.strip() for line in f if line.strip()]
            break
        except UnicodeDecodeError:
            continue

    for line in lines:
        if line.startswith("VMP EXPERIMENT LOOP INDEXES"):
            continue
        try:
            idx = int(line)
            indices.append(idx)
        except ValueError:
            continue

    return indices


def validate_loop_indexes(
    df: pd.DataFrame,
    loop_start_rows: list[int],
    tolerance_rows: int = 5,
) -> list[str]:
    """Validate that loop indices coincide with half-cycle boundaries in segmented DataFrame.

    Args:
        df: Segmented DataFrame containing HALF_CYCLE_COL.
        loop_start_rows: List of data-row indices where loops begin.
        tolerance_rows: Maximum acceptable difference in row index (default: 5).

    Returns:
        List of warning messages for any mismatched loop starts.
    """
    warnings: list[str] = []
    if df.empty or HALF_CYCLE_COL not in df.columns or not loop_start_rows:
        return warnings

    # Identify row indices where half-cycle transitions occur
    hc_series = df[HALF_CYCLE_COL]
    boundary_mask = (hc_series != hc_series.shift(1))
    boundary_rows = set(df.index[boundary_mask].tolist())
    boundary_rows.add(0)

    for i, loop_row in enumerate(loop_start_rows, start=1):
        # Check if loop_row is within tolerance_rows of any boundary
        is_matched = any(abs(loop_row - b) <= tolerance_rows for b in boundary_rows)
        if not is_matched:
            warnings.append(f"Segmentation does not match EC-Lab loop indexes at loop {i}")

    return warnings
