"""Phase 9d.1 step 3: the cycle summary cache returns the identical result and never a stale one."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.efficiency import (
    _SUMMARY_MEMO,
    compute_cycle_summary,
    compute_cycle_summary_cached,
)
from kabal.core.analysis.memo import LRUMemo, frame_fingerprint


def _reset() -> None:
    _SUMMARY_MEMO.clear()
    _SUMMARY_MEMO.hits = _SUMMARY_MEMO.misses = 0


def _df(scale: float = 1.0, n_cycles: int = 3) -> pd.DataFrame:
    rows = []
    t = 0.0
    hc = 0
    for cyc in range(1, n_cycles + 1):
        for sign, step in ((-1.0, "cc_discharge"), (1.0, "cc_charge")):
            hc += 1
            for k in range(30):
                t += 10.0
                rows.append({"time_s": t, "voltage_V": 3.0 + sign * 0.01 * k, "current_A": sign * 1e-3 * scale, "step_type": step,
                             "half_cycle": hc, "cycle": cyc, "capacity_Ah": 0.0, "energy_Wh": 0.0, "c_rate": 0.1})  # fmt: skip
    return pd.DataFrame(rows)


def _same(a: tuple, b: tuple) -> None:
    pd.testing.assert_frame_equal(a[0], b[0])
    assert a[1] == b[1]


def test_cached_equals_uncached_and_hits_the_second_time() -> None:
    _reset()
    df = _df()
    ref = compute_cycle_summary(df, first_half_cycle="discharge", mode="nominal")
    h0, m0 = _SUMMARY_MEMO.hits, _SUMMARY_MEMO.misses
    first = compute_cycle_summary_cached(df, first_half_cycle="discharge", mode="nominal")
    second = compute_cycle_summary_cached(
        df.copy(), first_half_cycle="discharge", mode="nominal"
    )  # an equal frame, another object
    _same(ref, first)
    _same(ref, second)
    assert (_SUMMARY_MEMO.misses - m0, _SUMMARY_MEMO.hits - h0) == (1, 1)


def test_changed_data_or_parameters_never_hit_an_old_entry() -> None:
    _reset()
    df = _df()
    a = compute_cycle_summary_cached(df, mode="nominal")
    bigger = _df(scale=2.0)  # different current: different capacity
    b = compute_cycle_summary_cached(bigger, mode="nominal")
    assert not a[0].equals(b[0]) and _SUMMARY_MEMO.hits == 0
    _same(b, compute_cycle_summary(bigger, mode="nominal"))
    fewer = _df(n_cycles=2)  # a slice / re-import with fewer cycles
    assert len(compute_cycle_summary_cached(fewer, mode="nominal")[1]) == 2
    c = compute_cycle_summary_cached(df, mode="specific", active_mass_g=0.002)  # metadata (mass) is part of the key
    d = compute_cycle_summary_cached(df, mode="specific", active_mass_g=0.004)
    assert not c[0].equals(d[0])
    e = compute_cycle_summary_cached(df, mode="nominal", first_half_cycle="charge")
    assert _SUMMARY_MEMO.hits == 0 and e is not None


def test_one_changed_value_changes_the_fingerprint() -> None:
    df = _df()
    cols = ["time_s", "voltage_V", "current_A", "step_type", "half_cycle", "cycle"]
    f0 = frame_fingerprint(df, cols)
    assert frame_fingerprint(df.copy(), cols) == f0
    df2 = df.copy()
    df2.loc[17, "voltage_V"] += 1e-9
    df3 = df.copy()
    df3.loc[5, "step_type"] = "rest"
    assert (
        len({f0, frame_fingerprint(df2, cols), frame_fingerprint(df3, cols), frame_fingerprint(df.iloc[:-1], cols)})
        == 4
    )
    assert frame_fingerprint(df, [*cols, "missing"]) != f0


def test_callers_get_their_own_copy_and_errors_are_not_cached() -> None:
    _reset()
    df = _df()
    a = compute_cycle_summary_cached(df, mode="nominal")
    a[0].iloc[0, 0] = -1  # mutating a returned frame must not poison the cache
    a[1].clear()
    b = compute_cycle_summary_cached(df, mode="nominal")
    _same(b, compute_cycle_summary(df, mode="nominal"))
    for _ in range(2):
        with pytest.raises(ValueError):
            compute_cycle_summary_cached(df, mode="specific", active_mass_g=None)
    assert np.isfinite(float(b[0].select_dtypes("number").iloc[0, 0]))


def test_lru_evicts_the_oldest() -> None:
    memo = LRUMemo(2)
    for k in "abc":
        memo.get_or_compute(k, lambda k=k: k)
    assert len(memo) == 2 and memo.misses == 3
    memo.get_or_compute("a", lambda: "a2")  # evicted: computed again
    assert memo.misses == 4
