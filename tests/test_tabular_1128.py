"""Round 1128, part 1: the plot source-data CSV holds plain numbers and plain headers (Origin and pandas read it)."""

from __future__ import annotations

import io

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import pytest

from kabal.core import tabular as tb
from kabal.ui import plot_export as pe


def _fig() -> go.Figure:
    x = np.array([0.0, 1.0, 2.0, np.nan, 4.0])
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=x, y=np.array([-0.0046, 0.1, 1 / 3, 2.0, np.float64(5.0)]), name="Li<sub>2</sub>P-P_2S_5"))
    fig.add_trace(go.Scatter(x=x[:3], y=np.array([1, 2, 3]), name="Fe^{3+}"))
    fig.update_layout(xaxis_title="Capacity (mAh g<sup>-1</sup>)", yaxis_title="Voltage (V)")
    return fig


def test_numpy_scalars_become_plain_numbers() -> None:
    assert tb.cell(np.float64(4.0)) == "4.0"
    assert tb.cell(np.float32(0.5)) == "0.5"
    assert tb.cell(np.int64(3)) == 3 and type(tb.cell(np.int64(3))) is int
    assert tb.cell(np.nan) == "" and tb.cell(float("inf")) == "" and tb.cell(None) == ""
    assert tb.cell(1 / 3) == repr(1 / 3)  # full precision


@pytest.mark.parametrize(
    ("raw", "plain"),
    [
        ("Li_2P-P_2S_5", "Li2P-P2S5"),
        ("Li<sub>2</sub>S", "Li2S"),
        ("Fe^{3+}", "Fe3+"),
        ("PS_4^{3-}", "PS43-"),
        ("mAh g<sup>-1</sup>", "mAh g-1"),
        ("two_theta_deg", "two_theta_deg"),
    ],
)
def test_headers_are_plain_text(raw: str, plain: str) -> None:
    assert tb.plain_header(raw) == plain


@pytest.mark.parametrize("layout", ["wide", "long"])
def test_source_csv_reads_with_pandas_defaults(layout: str) -> None:
    text = pe.source_csv(_fig(), layout).decode("utf-8-sig")
    assert "np." not in text and "_" not in text.splitlines()[0] and "^" not in text.splitlines()[0]
    df = pd.read_csv(io.StringIO(text))
    numeric = df.columns[1:] if layout == "long" else df.columns
    assert all(pd.api.types.is_float_dtype(df[c]) or pd.api.types.is_integer_dtype(df[c]) for c in numeric)
    if layout == "wide":
        assert "Li2P-P2S5 · Voltage (V)" in df.columns and "Fe3+ · Capacity (mAh g-1)" in df.columns
        assert df.iloc[3, 0] != df.iloc[3, 0]  # the NaN is an empty cell
        assert df.iloc[0, 1] == -0.0046


def test_metadata_lines_are_optional() -> None:
    off = pe.source_csv(_fig(), "wide", title="T").decode("utf-8-sig")
    on = pe.source_csv(_fig(), "wide", title="T", metadata=True).decode("utf-8-sig")
    assert not off.startswith("#") and on.startswith("# Kabal")


def test_origin_layout_has_three_header_rows() -> None:
    text = pe.source_csv(_fig(), "wide", origin=True).decode("utf-8-sig")
    rows = text.splitlines()
    assert rows[0].split(",")[0] == "Capacity" and rows[1].split(",")[0] == "mAh g-1" and rows[2].split(",")[0] == "Li2P-P2S5"
    df = pd.read_csv(io.StringIO(text), skiprows=[1, 2])  # the data rows are numbers after the three header rows
    assert len(df) == 5
