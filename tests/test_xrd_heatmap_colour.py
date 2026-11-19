"""XRD Part 1 (2026-11-19): heatmap colour control. Manual saturation "Saturate above x % of max" with a "≥ x %" mark on the colour
bar, and the two-scale mode (two colour maps split at a threshold, marked on the bar). Synthetic matrices with known answers."""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd.heatmap import colour_range, scaled_level, two_scale_colorscale
from kabal.ui import xrd_plots as xp
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)


def test_scaled_level_follows_the_colour_scale() -> None:
    assert scaled_level(0.5, 4.0, "linear") == pytest.approx(2.0)
    assert scaled_level(0.25, 4.0, "sqrt") == pytest.approx(1.0)  # √(0.25·4)
    assert scaled_level(0.1, 100.0, "log") == pytest.approx(1.0)  # log10(10)
    assert scaled_level(0.5, 0.0, "linear") is None


def test_saturation_sets_the_top_and_the_split_lies_between() -> None:
    r = colour_range((0.0, 9.9), 10.0, "linear", saturate_pct=60.0)
    assert r is not None and r.zmax == pytest.approx(6.0) and r.saturated and r.split is None
    r = colour_range((0.0, 10.0), 10.0, "linear", colour_mode="two_scale", split_pct=20.0)
    assert r.split == pytest.approx(2.0) and r.split_fraction == pytest.approx(0.2) and not r.saturated
    r = colour_range((0.0, 10.0), 10.0, "linear", saturate_pct=40.0, colour_mode="two_scale", split_pct=20.0)
    assert r.zmax == pytest.approx(4.0) and r.split_fraction == pytest.approx(0.5)  # 2 of 0–4
    r = colour_range((0.0, 10.0), 10.0, "linear", colour_mode="two_scale", split_pct=99.9)
    assert r.split == pytest.approx(9.99)
    assert colour_range((0.0, 5.0), 10.0, "linear", colour_mode="two_scale", split_pct=80.0).split is None  # above the top: no split
    assert colour_range((0.0, 10.0), 10.0, "linear", saturate_pct=100.0).saturated is False  # 100 % = off


def test_two_scale_colorscale_is_monotonic_with_a_step_at_the_split() -> None:
    cs = two_scale_colorscale(0.3, ["#000000", "#00ff00"], ["#ff0000", "#ffffff"])
    pos = [p for p, _c in cs]
    assert pos[0] == 0.0 and pos[-1] == 1.0 and all(b >= a for a, b in itertools.pairwise(pos))
    assert cs[1] == [0.3, "#00ff00"] and cs[2] == [0.3, "#ff0000"]  # the low map ends and the high map starts at the split


def _hm(**kw: object):
    grid = np.linspace(10, 40, 301)
    rows = np.vstack([np.exp(-((grid - 25) ** 2) / 0.1) * h + 0.01 * np.exp(-((grid - 15) ** 2) / 0.1) for h in (1.0, 0.8, 0.5)])
    return xp.build_potential_heatmap_figure(grid, rows, [0.1, 0.5, 1.0], color_scale="linear", **kw)


def test_the_figure_marks_saturation_and_split_on_the_colour_bar() -> None:
    plain = _hm()
    assert not [a for a in plain.layout.annotations if a.name == "kabal-hm-saturation"]
    sat = _hm(saturate_pct=50.0)
    hm = sat.data[0]
    assert hm.zmax == pytest.approx(0.5, rel=1e-6)  # 50 % of the maximum (1.0)
    marks = [a for a in sat.layout.annotations if a.name == "kabal-hm-saturation"]
    assert len(marks) == 1 and marks[0].text == "≥ 50 %"
    two = _hm(colour_mode="two_scale", split_pct=20.0, saturate_pct=80.0)
    cs = two.data[0].colorscale
    assert isinstance(cs, tuple) and len(cs) == len(xp.VIRIDIS_STOPS) + len(xp.HIGH_STOPS)
    split_pos = cs[len(xp.VIRIDIS_STOPS) - 1][0]
    assert split_pos == pytest.approx((0.2 - two.data[0].zmin) / (0.8 - two.data[0].zmin), rel=1e-3)
    assert [s for s in two.layout.shapes if s.name == "kabal-hm-split"]
    label = [a for a in two.layout.annotations if a.name == "kabal-hm-split-label"]
    assert [a.text for a in label] == ["20 %"]
    # the label sits in the gap between the plot (ends at x = 1) and the moved colour bar, never over the plot
    assert two.data[0].colorbar.x == xp._CBAR_X_SPLIT and label[0].xanchor == "right" and 1.0 < label[0].x < xp._CBAR_X_SPLIT
    assert two.layout.margin.r >= 140
    diff = xp.build_potential_heatmap_figure(np.linspace(10, 40, 301), np.zeros((2, 301)) + [[0.0], [1.0]], [0.1, 0.5],
                                             mode="difference", saturate_pct=50.0, colour_mode="two_scale")  # fmt: skip
    assert not [a for a in diff.layout.annotations if (a.name or "").startswith("kabal-hm-")]  # never on the difference map


def test_compare_controls_go_into_the_plotspec_and_come_back(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    assert x.hm_saturate.visible and x.hm_colour_mode.visible and not x.hm_split.visible
    assert not x.hm_clip.disabled and "In effect: the clip percentile (99)" in x.hm_saturate_tip.object
    x.hm_saturate.value = 70.0
    assert x.hm_clip.disabled and "In effect: saturation at 70 % of the maximum" in x.hm_saturate_tip.object  # one top at a time
    x.hm_colour_mode.value = "two_scale"
    x._sync_boxes()
    assert x.hm_split.visible
    x.hm_split.value = 15.0
    spec = x.to_spec(with_provenance=False)
    h = spec.analysis["heatmap"]
    assert (h["saturate_pct"], h["colour_mode"], h["split_pct"]) == (70.0, "two_scale", 15.0)
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.hm_saturate.value, x.hm_colour_mode.value, x.hm_split.value = 100.0, "single", 20.0
    x.apply_spec(parsed.spec)  # a ☆ panel opened for edit brings its colour settings back
    assert (x.hm_saturate.value, x.hm_colour_mode.value, x.hm_split.value) == (70.0, "two_scale", 15.0)
    x.hm_mode.value = "difference"
    x._sync_boxes()
    assert not x.hm_saturate.visible and not x.hm_colour_mode.visible and not x.hm_split.visible
