"""Shared under-current and rest filtering for half-cycle battery analysis.

Per PRD Section 9 and Phase 8 specifications:
- Unifies rest/under-current filtering into ONE shared core function across
  Profiles, dQ/dV, and Efficiency.
- Relative to the half-cycle current: points are active when |I| > 1% of the
  half-cycle median |I| (|I| > 0.01 * median(|I|)).
- Uses instrument mode/state column ('step_type') when available:
  strictly marks rest and OCV steps as inactive.
- Exclude CV flag (for dQ/dV): constant-voltage steps are excluded where dQ/dV
  is mathematically undefined.
- Noise floor guard: if median(|I|) < 1e-12 A (pure rest), all points are inactive.
- Core analysis module: never imports Panel, DuckDB, or UI libraries.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from kabal.core.model import CURRENT_COL, HALF_CYCLE_COL, STEP_TYPE_COL


def _compute_single_segment_mask(
    df_segment: pd.DataFrame,
    relative_threshold: float = 0.01,
    floor_threshold_A: float = 1e-12,
    exclude_cv: bool = False,
) -> np.ndarray:
    """Compute active current boolean mask for a single continuous segment or half-cycle."""
    n = len(df_segment)
    if n == 0:
        return np.array([], dtype=bool)

    if CURRENT_COL not in df_segment.columns:
        return np.zeros(n, dtype=bool)

    curr_arr = df_segment[CURRENT_COL].to_numpy(dtype=float)
    abs_curr = np.abs(curr_arr)

    max_i = float(np.max(abs_curr)) if len(abs_curr) > 0 else 0.0
    if max_i < floor_threshold_A:
        return np.zeros(n, dtype=bool)

    # 1. Determine reference active current from clearly active points only.
    # In MB half-cycles rest points can outnumber points under current (>50-70%),
    # so a raw median across the whole segment would collapse toward rest noise.
    coarse_floor_A = max(floor_threshold_A, 1e-3 * max_i)
    candidate_mask = abs_curr >= coarse_floor_A

    # If instrument step_type is available, also refine candidates using non-rest points
    not_rest = None
    if STEP_TYPE_COL in df_segment.columns:
        st_series = df_segment[STEP_TYPE_COL].astype(str).str.lower()
        not_rest = ~st_series.str.contains("rest|ocv", regex=True).to_numpy()
        candidate_mask = candidate_mask & not_rest

    candidate_curr = abs_curr[candidate_mask]
    if len(candidate_curr) > 0:
        ref_i = float(np.median(candidate_curr))
    else:
        ref_i = max_i

    if ref_i < floor_threshold_A:
        return np.zeros(n, dtype=bool)

    # 2. Relative threshold: |I| > 1% of reference active current
    cutoff_A = relative_threshold * ref_i
    active_mask = abs_curr > cutoff_A

    # 3. Instrument state/mode column if available
    if not_rest is not None:
        active_mask = active_mask & not_rest

    if exclude_cv and STEP_TYPE_COL in df_segment.columns:
        st_series = df_segment[STEP_TYPE_COL].astype(str).str.lower()
        not_cv = ~st_series.str.contains("cv", regex=True).to_numpy()
        active_mask = active_mask & not_cv

    return active_mask


def compute_active_current_mask(
    df: pd.DataFrame,
    relative_threshold: float = 0.01,
    floor_threshold_A: float = 1e-12,
    exclude_cv: bool = False,
) -> np.ndarray:
    """Compute boolean mask of points under active current across a DataFrame or slice.

    If multiple half-cycles are present (via HALF_CYCLE_COL), computes the relative
    threshold independently per half-cycle to accurately accommodate multi-rate tests.

    Args:
        df: Timeseries DataFrame or half-cycle slice containing CURRENT_COL.
        relative_threshold: Fractional cutoff of median |I| (default 0.01 = 1%).
        floor_threshold_A: Noise floor below which current is considered zero (default 1e-12 A).
        exclude_cv: If True, also excludes CV steps (e.g. for dQ/dV).

    Returns:
        Boolean numpy array of length len(df).
    """
    n = len(df)
    if n == 0:
        return np.array([], dtype=bool)

    if HALF_CYCLE_COL in df.columns and df[HALF_CYCLE_COL].nunique() > 1:
        # Multi-half-cycle dataset: compute per half-cycle to handle C-rate transitions
        mask = np.zeros(n, dtype=bool)
        for _, group in df.groupby(HALF_CYCLE_COL, sort=False):
            locs = df.index.get_indexer(group.index)
            sub_mask = _compute_single_segment_mask(
                group,
                relative_threshold=relative_threshold,
                floor_threshold_A=floor_threshold_A,
                exclude_cv=exclude_cv,
            )
            mask[locs] = sub_mask
        return mask

    return _compute_single_segment_mask(
        df,
        relative_threshold=relative_threshold,
        floor_threshold_A=floor_threshold_A,
        exclude_cv=exclude_cv,
    )
