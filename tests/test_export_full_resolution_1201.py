"""2026-12-01: data exports at full resolution. Profile figures keep every point (only the copy sent to the browser is thinned), and the
source-data CSV writes every point by default; "As displayed (thinned)" writes the screen's points. Images keep the displayed figure."""

from __future__ import annotations

import csv
import io

import numpy as np
import pandas as pd
import pytest

from kabal.core.analysis.profiles import prepare_profile_series
from kabal.core.model import CURRENT_COL, STEP_INDEX_COL, TIME_COL, VOLTAGE_COL
from kabal.core.segmentation import segment_timeseries
from kabal.ui.app_style import DISPLAY_POINT_BUDGET, display_budget
from kabal.ui.plot_export import displayed_copy, source_csv
from kabal.ui.plot_style import build_profile_figure

N_HALF = 30_000  # points per half-cycle: one long trace, far above the old 2,000-point cap and the display budget


@pytest.fixture(scope="module")
def frame() -> pd.DataFrame:
    n = 2 * N_HALF
    t = np.arange(n, dtype=float)
    i = np.where(t < N_HALF, 1e-4, -1e-4)
    v = np.where(t < N_HALF, 3.0 + t / N_HALF, 4.0 - (t - N_HALF) / N_HALF) + 0.001 * np.sin(t / 7.0)
    df = pd.DataFrame({TIME_COL: t, VOLTAGE_COL: v, CURRENT_COL: i, STEP_INDEX_COL: 0})
    seg, _first = segment_timeseries(df, first_half_cycle="charge")
    return seg


def _rows(data: bytes, curve: str) -> int:
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig")))
    next(reader)  # the column names
    return sum(1 for r in reader if r and r[0].startswith(curve))


def test_profile_traces_keep_every_point(frame: pd.DataFrame) -> None:
    traces = prepare_profile_series(frame, {"experiment_id": "E1", "name": "cell"})
    assert [len(t.voltage_V) for t in traces] == [N_HALF, N_HALF]
    assert all(t.raw_point_count == N_HALF for t in traces)


def test_exported_rows_equal_the_source_data(frame: pd.DataFrame) -> None:
    traces = prepare_profile_series(frame, {"experiment_id": "E1", "name": "cell"})
    fig = build_profile_figure(traces)
    full = source_csv(fig, "long")
    names = [t.name for t in fig.data if t.x is not None and len(t.x)]
    assert len(names) == 2
    assert _rows(full, "cell") == 2 * N_HALF  # every point of both half-cycles: the source data's row count
    # the screen gets fewer points, and "As displayed" writes those
    sent = display_budget([t.to_plotly_json() for t in fig.data])
    assert sum(len(t["x"]) for t in sent) <= DISPLAY_POINT_BUDGET + 4 * 300
    shown = source_csv(fig, "long", resolution="displayed")
    assert _rows(shown, "cell") == sum(len(t["x"]) for t in sent) < 2 * N_HALF
    assert len(displayed_copy(fig).data) == len(fig.data)


def test_unknown_resolution_is_refused(frame: pd.DataFrame) -> None:
    fig = build_profile_figure(prepare_profile_series(frame, {"experiment_id": "E1", "name": "cell"}))
    with pytest.raises(ValueError):
        source_csv(fig, resolution="half")
