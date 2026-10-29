"""Phase 9d.1 step 2: the figure size log is DEBUG only and costs nothing otherwise."""

from __future__ import annotations

import logging

import plotly.graph_objects as go
import pytest

from kabal.logging import log_plotly_figure_metrics


class _Spy(go.Figure):
    serialised = 0

    def to_json(self, *a, **k):  # type: ignore[no-untyped-def]
        type(self).serialised += 1
        return super().to_json(*a, **k)


def test_no_serialisation_at_info_level(caplog: pytest.LogCaptureFixture) -> None:
    fig = _Spy(go.Scatter(x=[1, 2, 3], y=[1, 4, 9]))
    _Spy.serialised = 0
    with caplog.at_level(logging.INFO, logger="kabal.figure"):
        log_plotly_figure_metrics(fig, "test")
    assert _Spy.serialised == 0 and not [r for r in caplog.records if r.name == "kabal.figure"]


def test_debug_level_logs_size_and_points(caplog: pytest.LogCaptureFixture) -> None:
    fig = _Spy(go.Scatter(x=[1, 2, 3], y=[1, 4, 9]))
    _Spy.serialised = 0
    with caplog.at_level(logging.DEBUG, logger="kabal.figure"):
        log_plotly_figure_metrics(fig, "test")
    msgs = [r.getMessage() for r in caplog.records if r.name == "kabal.figure"]
    assert (
        _Spy.serialised == 1
        and len(msgs) == 1
        and "Plotly figure [test]" in msgs[0]
        and "1 traces, total 3 points" in msgs[0]
    )


def test_none_figure_is_ignored() -> None:
    log_plotly_figure_metrics(None, "nothing")
