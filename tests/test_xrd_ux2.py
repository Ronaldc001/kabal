"""Phase 11e UX round 2 (non-visual): the smoothing constraint and that smoothing changes the pattern."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.processing import ProcessingParams, smooth_savgol
from kabal.ui.xrd_widgets import ProcessingControls


def test_smoothing_order_must_be_at_most_window_minus_two() -> None:
    ProcessingParams(smooth=True, smooth_window=11, smooth_order=9).validate()
    with pytest.raises(ValueError):
        ProcessingParams(smooth=True, smooth_window=11, smooth_order=10).validate()
    with pytest.raises(ValueError):
        ProcessingParams(smooth=True, smooth_window=5, smooth_order=4).validate()


def test_window_and_order_change_the_smoothed_pattern() -> None:
    rng = np.random.default_rng(0)
    y = np.sin(np.linspace(0, 6, 400)) * 100 + rng.normal(0, 10, 400)
    a, b, c = smooth_savgol(y, 11, 3), smooth_savgol(y, 31, 3), smooth_savgol(y, 11, 9)
    assert not np.allclose(a, b) and not np.allclose(a, c)
    assert np.std(np.diff(b)) < np.std(np.diff(a)) < np.std(np.diff(y))


def test_controls_clamp_the_order_and_report_changed_params() -> None:
    got: list[ProcessingParams] = []
    pc = ProcessingControls(on_change=got.append)
    pc.smooth.value = True
    pc.smooth_window.value = 7
    pc.smooth_order.value = 8
    assert pc.smooth_order.value == 5
    assert "limited" in pc.smooth_hint.object
    pc._debounce.cancel()
    pc._apply()
    assert got and got[-1].smooth_window == 7 and got[-1].smooth_order == 5
