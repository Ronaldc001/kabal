"""Phase 9d.1 step 4: the vectorised step-type lookup gives exactly the masks of the former per-row regex."""

from __future__ import annotations

import numpy as np
import pandas as pd

from kabal.core.analysis.filter import _compute_single_segment_mask, compute_active_current_mask
from kabal.core.model import CURRENT_COL, HALF_CYCLE_COL, STEP_TYPE_COL


def _reference_mask(seg: pd.DataFrame, relative_threshold: float, floor: float, exclude_cv: bool) -> np.ndarray:
    """The implementation before Phase 9d.1 (per-row regex through pandas string methods), copied as the oracle."""
    n = len(seg)
    if n == 0:
        return np.array([], dtype=bool)
    abs_curr = np.abs(seg[CURRENT_COL].to_numpy(dtype=float))
    max_i = float(np.max(abs_curr))
    if max_i < floor:
        return np.zeros(n, dtype=bool)
    candidate = abs_curr >= max(floor, 1e-3 * max_i)
    not_rest = None
    if STEP_TYPE_COL in seg.columns:
        st = seg[STEP_TYPE_COL].astype(str).str.lower()
        not_rest = ~st.str.contains("rest|ocv", regex=True).to_numpy()
        candidate = candidate & not_rest
    cand = abs_curr[candidate]
    ref_i = float(np.median(cand)) if len(cand) > 0 else max_i
    if ref_i < floor:
        return np.zeros(n, dtype=bool)
    active = abs_curr > relative_threshold * ref_i
    if not_rest is not None:
        active = active & not_rest
    if exclude_cv and STEP_TYPE_COL in seg.columns:
        st = seg[STEP_TYPE_COL].astype(str).str.lower()
        active = active & ~st.str.contains("cv", regex=True).to_numpy()
    return active


STEPS = [
    "CC_Charge",
    "cc_discharge",
    "Rest",
    "OCV",
    "CV_Charge",
    "constant voltage (CV)",
    "Relaxation",
    "Open Circuit Voltage",
    "",
    "Discharge 1",
    "REST period",
    "cc charge",
]


def _frame(seed: int, n: int = 600, with_steps: bool = True) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    cur = rng.normal(1e-3, 4e-4, n)
    cur[rng.random(n) < 0.15] = rng.normal(0, 1e-9)  # rest-like points
    data = {CURRENT_COL: cur, HALF_CYCLE_COL: np.repeat(np.arange(1, 7), n // 6)}
    if with_steps:
        data[STEP_TYPE_COL] = rng.choice(STEPS, n)
    return pd.DataFrame(data)


def test_single_segment_masks_equal_the_old_implementation() -> None:
    for seed in range(12):
        df = _frame(seed)
        for exclude_cv in (False, True):
            for rel in (0.01, 0.1):
                np.testing.assert_array_equal(
                    _compute_single_segment_mask(df, relative_threshold=rel, exclude_cv=exclude_cv),
                    _reference_mask(df, rel, 1e-12, exclude_cv),
                )


def test_multi_half_cycle_mask_equals_the_old_implementation_per_group() -> None:
    df = _frame(99)
    expected = np.zeros(len(df), dtype=bool)
    for _, g in df.groupby(HALF_CYCLE_COL, sort=False):
        expected[df.index.get_indexer(g.index)] = _reference_mask(g, 0.01, 1e-12, True)
    np.testing.assert_array_equal(compute_active_current_mask(df, exclude_cv=True), expected)


def test_without_step_type_and_with_unusual_dtypes() -> None:
    df = _frame(5, with_steps=False)
    np.testing.assert_array_equal(_compute_single_segment_mask(df), _reference_mask(df, 0.01, 1e-12, False))
    cat = _frame(6)
    cat[STEP_TYPE_COL] = cat[STEP_TYPE_COL].astype("category")
    np.testing.assert_array_equal(
        _compute_single_segment_mask(cat, exclude_cv=True), _reference_mask(cat, 0.01, 1e-12, True)
    )
    obj = _frame(7)
    obj[STEP_TYPE_COL] = obj[STEP_TYPE_COL].astype(object)
    np.testing.assert_array_equal(_compute_single_segment_mask(obj), _reference_mask(obj, 0.01, 1e-12, False))
