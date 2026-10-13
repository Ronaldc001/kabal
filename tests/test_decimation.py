"""Unit tests for min-max decimation of voltage profile traces.

Per requirements:
- Voltage profile traces only (dQ/dV traces are already <= 1,441 points; leave them).
- Min-max decimation per trace to ~2,000 points, preserving first/last points and the
  voltage extremes of each half-cycle.
- Display only: cycle tables, capacities, dQ/dV computation and all exports use full data.
- Tests: decimated trace keeps min/max voltage and endpoints identical to the full trace;
  capacities from full data unchanged vs XCL08 reference values.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.analysis.efficiency import compute_cycle_summary
from kabal.core.analysis.profiles import min_max_decimate, prepare_profile_series
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService

DATA_DIR = Path(__file__).parent / "data"


def test_min_max_decimate_preserves_endpoints_and_voltage_extremes():
    """Verify min-max decimation strictly preserves endpoints and min/max voltage."""
    # Synthetic half-cycle with 10,000 points
    n = 10000
    np.random.seed(42)
    # Capacity monotonically increasing from 0 to 5 mAh
    q = np.linspace(0.0, 5.0, n)
    # Voltage curve with characteristic peaks and drops, including extreme min and max
    v = 3.8 - 0.5 * (q / 5.0) + 0.1 * np.sin(q * 10)
    # Set explicit global min and max at arbitrary interior positions
    min_idx = 3456
    max_idx = 7891
    v[min_idx] = 1.850  # Global minimum
    v[max_idx] = 4.350  # Global maximum

    dec_q, dec_v = min_max_decimate(q, v, max_points=2000)

    # 1. Output size is ~2,000 points (<= 2004)
    assert len(dec_q) <= 2004
    assert len(dec_q) >= 1990

    # 2. Endpoints strictly preserved
    assert dec_q[0] == q[0]
    assert dec_v[0] == v[0]
    assert dec_q[-1] == q[-1]
    assert dec_v[-1] == v[-1]

    # 3. Voltage extremes strictly identical to full trace
    assert np.min(dec_v) == np.min(v)
    assert np.max(dec_v) == np.max(v)
    assert np.min(dec_v) == pytest.approx(1.850)
    assert np.max(dec_v) == pytest.approx(4.350)

    # 4. Decimated capacities remain monotonically increasing (no loops)
    assert np.all(np.diff(dec_q) >= 0)


def test_min_max_decimate_small_trace_untouched():
    """Verify traces already under max_points are returned untouched."""
    q = np.linspace(0.0, 1.0, 500)
    v = np.linspace(4.2, 2.5, 500)
    dec_q, dec_v = min_max_decimate(q, v, max_points=2000)
    assert len(dec_q) == 500
    np.testing.assert_array_equal(dec_q, q)
    np.testing.assert_array_equal(dec_v, v)


def test_prepare_profile_series_display_decimation_vs_full_export(tmp_path: Path):
    """Verify prepare_profile_series decimates for display (~2000 pts) and uses full data when requested (None)."""
    db_path = tmp_path / "test_decimate.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)

    ses_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    service.import_files([ses_file])

    catalog = CatalogManager(db)
    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp = exps[0]
    target_ds_id = exp.get("merged_dataset_id") or exp["members"][0]["dataset_id"]
    df = catalog.get_timeseries(target_ds_id)

    # 1. Display mode (max_points_per_trace=1000 downsamples XCL08 cycle 1 from 1853 pts)
    display_traces = prepare_profile_series(
        df=df,
        exp_metadata=exp,
        mode="nominal",
        cycle_filter=[1],
        max_points_per_trace=1000,
    )
    assert len(display_traces) >= 1
    d_trace = display_traces[0]
    assert len(d_trace.voltage_V) <= 1004

    # 2. Export mode (max_points_per_trace=None)
    export_traces = prepare_profile_series(
        df=df,
        exp_metadata=exp,
        mode="nominal",
        cycle_filter=[1],
        max_points_per_trace=None,
    )
    assert len(export_traces) >= 1
    e_trace = export_traces[0]
    assert len(e_trace.voltage_V) == d_trace.raw_point_count
    assert len(e_trace.voltage_V) > len(d_trace.voltage_V)

    # 3. Both display and export traces retain identical endpoints and voltage extremes
    assert d_trace.voltage_V[0] == e_trace.voltage_V[0]
    assert d_trace.voltage_V[-1] == e_trace.voltage_V[-1]
    assert np.min(d_trace.voltage_V) == np.min(e_trace.voltage_V)
    assert np.max(d_trace.voltage_V) == np.max(e_trace.voltage_V)

    # 4. Computed capacity from full data unchanged vs XCL08 reference value (0.23755 mAh)
    _, rows = compute_cycle_summary(df, first_half_cycle="discharge")
    assert len(rows) >= 1
    c1 = next(r for r in rows if r.cycle == 1)
    assert c1.q_discharge_disp == pytest.approx(0.23755, rel=0.005)
    assert d_trace.raw_max_capacity == pytest.approx(0.23755, rel=0.005)

    db.close()


def test_prepare_profile_series_decimates_large_trace_to_2000_points(tmp_path: Path):
    """Verify traces with >2000 points decimate to ~2000 points by default."""
    db_path = tmp_path / "test_decimate_large.batdb"
    db = ProjectDatabase.create_new(db_path)
    service = ImportService(db)

    tis2_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    service.import_files([tis2_file])

    catalog = CatalogManager(db)
    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp = exps[0]
    target_ds_id = exp.get("merged_dataset_id") or exp["members"][0]["dataset_id"]
    df = catalog.get_timeseries(target_ds_id)

    # Default display max_points_per_trace is 2000
    display_traces = prepare_profile_series(
        df=df,
        exp_metadata=exp,
        mode="nominal",
        cycle_filter=[1],
        max_points_per_trace=2000,
    )
    assert len(display_traces) >= 1
    d_trace = display_traces[0]
    assert len(d_trace.voltage_V) <= 2004
    assert len(d_trace.voltage_V) >= 1990

    export_traces = prepare_profile_series(
        df=df,
        exp_metadata=exp,
        mode="nominal",
        cycle_filter=[1],
        max_points_per_trace=None,
    )
    assert len(export_traces) >= 1
    e_trace = export_traces[0]
    assert len(e_trace.voltage_V) > 6000
    assert len(e_trace.voltage_V) == d_trace.raw_point_count

    # Extremes and endpoints match
    assert d_trace.voltage_V[0] == e_trace.voltage_V[0]
    assert d_trace.voltage_V[-1] == e_trace.voltage_V[-1]
    assert np.min(d_trace.voltage_V) == np.min(e_trace.voltage_V)
    assert np.max(d_trace.voltage_V) == np.max(e_trace.voltage_V)

    db.close()
