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


@pytest.mark.parametrize(
    ("window", "order", "expected"),
    [
        (11, 3, (11, 3)), (12, 3, (13, 3)), (10, 3, (11, 3)), (4, 3, (5, 3)), (3, 3, (5, 3)), (1, 1, (5, 1)), (-7, 2, (5, 2)),
        (0, 3, (5, 3)), (302, 3, (301, 3)), (5, 9, (5, 3)), (7, 0, (7, 1)), (21, 15, (21, 9)), (None, None, (11, 3)),
    ],
)  # fmt: skip
def test_valid_smoothing_rounds_to_the_nearest_usable_pair(window, order, expected) -> None:
    from kabal.ui.xrd_widgets import valid_smoothing

    w, o = valid_smoothing(window, order)
    assert (w, o) == expected
    assert w % 2 == 1 and 5 <= w <= 301 and 1 <= o <= w - 2
    ProcessingParams(smooth=True, smooth_window=w, smooth_order=o).validate()


def test_the_window_field_steps_by_2_from_5_and_the_order_stops_at_window_minus_2() -> None:
    pc = ProcessingControls(on_change=lambda _p: None)
    assert (pc.smooth_window.start, pc.smooth_window.step, pc.smooth_window.end) == (5, 2, 301)
    assert pc.smooth_order.end == 9
    pc.smooth.value = True
    pc.smooth_window.value = 5
    assert pc.smooth_order.end == 3 and pc.smooth_order.value == 3
    pc.smooth_window.value = 14  # typed by hand: shown as the value used
    assert pc.smooth_window.value == 15 and "window 14 → 15" in pc.smooth_hint.object


def test_a_stored_window_below_5_is_shown_as_the_nearest_usable_one() -> None:
    pc = ProcessingControls(on_change=lambda _p: None)
    pc.set_params(ProcessingParams(smooth=True, smooth_window=3, smooth_order=1))
    assert pc.smooth_window.value == 5 and pc.smooth_order.value == 1
    assert pc.smooth_hint.visible and "3/1" in pc.smooth_hint.object


def test_every_numeric_field_is_clamped_not_rejected() -> None:
    got: list[ProcessingParams] = []
    pc = ProcessingControls(on_change=got.append)
    pc.baseline.value = "poly"
    pc.poly_order.value = 14  # each hint tells what the last edit corrected
    assert pc.poly_order.value == 10 and "polynomial order 14 → 10" in pc.hints["baseline"].object
    pc.bg_scale.value = -1.0
    assert "background scale -1 → 0" in pc.hints["instrument"].object
    pc.ka2_ratio.value = 1.5
    assert "Kα2/Kα1 ratio 1.5 → 1" in pc.hints["instrument"].object
    pc._debounce.cancel()
    pc._apply()
    p = got[-1]
    assert (p.poly_order, p.background_scale, p.ka2_ratio) == (10, 0.0, 1.0)
    assert (pc.poly_order.value, pc.bg_scale.value, pc.ka2_ratio.value) == (10, 0.0, 1.0)


def test_xrd_only_summary_shows_sample_info_not_cycling_fields() -> None:
    from types import SimpleNamespace

    from kabal.ui.experiment_view import ExperimentView

    scans = [
        SimpleNamespace(scan_type="pristine", radiation="Cu", acquired_at="2026-10-05T15:49:00"),
        SimpleNamespace(scan_type="post-mortem", radiation="Cu", acquired_at="2026-10-07T10:00:00"),
    ]
    html_text = ExperimentView._xrd_summary_html({"batch": "B21"}, scans)
    for needle in ("B21", "XRD scans", "Cu", "2026-10-05 – 2026-10-07", "Pristine"):
        assert needle in html_text
    assert "Missing mass" not in html_text and "Active mass" not in html_text


def test_cycling_eis_and_drt_specs_get_a_recipe_for_the_info_button() -> None:
    from kabal.core import plotspec as ps
    from kabal.ui.panel_render import spec_recipe_html

    for kind in ("profile", "nyquist", "drt_overlay"):
        spec = ps.PlotSpec(
            kind=kind,
            experiments=(ps.ExperimentRef(id="EXP-1", name="x"),),
            provenance={"app_version": "9.9", "engine": "e"},
        )
        text = spec_recipe_html(spec)
        assert "Plot" in text and "Kabal: 9.9" in text and "Engine: e" in text, (kind, text)
