"""Phase 9b.3: cascade offset, normalisation, tau crop, curve labels and heatmap colour limits."""

from __future__ import annotations

import math

import numpy as np
import plotly.graph_objects as go
import pytest

from kabal.core.analysis.drt import DRTPeak
from kabal.core.analysis.drt_display import (
    CurveLimits,
    cascade_offset,
    clipped_note,
    heatmap_color_limit,
    log10_window,
    parse_tau_range,
    robust_peak_gamma,
    scale_z,
    valid_tau_mask,
)
from kabal.core.analysis.drt_tracking import EvoGroup, SeriesSpectrum, classify_label
from kabal.ui.drt_evolution_plots import build_cascade_figure, build_heatmap_figure, cascade_step

TAU = np.logspace(-7, 2, 300)
F_MIN, F_MAX = 0.1, 1e5  # measured range: valid tau 5.0e-6 s ... 0.5 s (half a decade from each limit)
LIM = CurveLimits(F_MIN, F_MAX)


def _bump(centre: float, height: float, width: float = 0.15) -> np.ndarray:
    return height * np.exp(-((np.log10(TAU) - math.log10(centre)) ** 2) / (2 * width**2))


def _spec(sid: str, label: str, t: float, main: float, spike: float = 0.0, e: float = 1.0) -> SeriesSpectrum:
    kind, cyc = classify_label(label)
    gamma = _bump(1e-2, main) + _bump(2e-7, spike, 0.3)  # the spike sits at 1/(2 pi tau) = 0.8 MHz: beyond f_max
    peaks = [DRTPeak("P1", 1e-2, 1 / (2 * math.pi * 1e-2), main, False, True)]
    return SeriesSpectrum(sid, label, kind, cyc, t, e, peaks, TAU, gamma, F_MIN, F_MAX)


def _group(spike: float = 0.0, eid: str = "E1", name: str = "Exp", scale: float = 1.0) -> EvoGroup:
    spectra = [_spec("b", "Before cycling", 0, 4.0 * scale, spike)]
    for n in (1, 2, 3):
        spectra.append(_spec(f"d{n}", f"After discharge {n}", 100 * n, (5.0 + n) * scale, spike))
        spectra.append(_spec(f"c{n}", f"After charge {n}", 100 * n + 50, (9.0 - n) * scale, spike))
    return EvoGroup(eid, name, spectra)


# ---------------------------------------------------------------------------------------------- core helpers


def test_valid_band_is_half_a_decade_inside_the_measured_range() -> None:
    m = valid_tau_mask(TAU, F_MIN, F_MAX)
    f_c = 1.0 / (2 * math.pi * TAU)
    assert np.all(f_c[m] <= F_MAX / 10**0.5 + 1e-9) and np.all(f_c[m] >= F_MIN * 10**0.5 - 1e-9)
    assert not m[0] and not m[-1] and m[len(m) // 2]
    assert valid_tau_mask(TAU, None, None).all()  # unknown range: everything valid


def test_cascade_offset_ignores_the_near_limit_spike() -> None:
    plain = [(TAU, _bump(1e-2, 10.0), LIM)]
    spiky = [(TAU, _bump(1e-2, 10.0) + _bump(2e-7, 5000.0, 0.3), LIM)]
    assert math.isclose(cascade_offset(spiky, False), cascade_offset(plain, False), rel_tol=1e-9)
    assert math.isclose(cascade_offset(plain, False), 6.0, rel_tol=1e-3)  # 0.6 x 10
    # the spike is what a naive maximum would have used
    assert float(np.max(spiky[0][1])) > 1000.0
    assert cascade_offset(spiky, True) == 0.6  # normalised curves peak at 1
    assert cascade_offset([], False) == 1.0


def test_robust_peak_respects_the_tau_window() -> None:
    g = _bump(1e-2, 10.0) + _bump(1.0e-3, 30.0)
    assert math.isclose(robust_peak_gamma(TAU, g, F_MIN, F_MAX), 30.0, rel_tol=2e-3)
    assert math.isclose(robust_peak_gamma(TAU, g, F_MIN, F_MAX, tau_min=5e-3), 10.0, rel_tol=2e-2)


def test_heatmap_color_limit_is_the_99th_percentile_outside_near_limit_bands() -> None:
    flat = np.ones_like(TAU)
    spike = flat.copy()
    spike[:20] = 1000.0  # inside the near-limit band (tau below 5e-6 s)
    assert not valid_tau_mask(TAU, F_MIN, F_MAX)[:20].any()
    limit = heatmap_color_limit([(TAU, spike, LIM)])
    assert math.isclose(limit, 1.0)
    assert heatmap_color_limit([(TAU, spike, CurveLimits(None, None))]) > 1.0  # without the band the spike counts
    # a real feature inside the band sets the limit as the 99th percentile
    g = np.concatenate([np.ones(98), np.full(2, 40.0)])
    t = np.logspace(-4, -1, 100)
    assert math.isclose(heatmap_color_limit([(t, g, LIM)]), float(np.percentile(g, 99.0)))


def test_heatmap_color_limit_normalised_and_cropped() -> None:
    g = _bump(1e-2, 8.0) + _bump(2e-7, 900.0, 0.3)
    lim = heatmap_color_limit([(TAU, g, LIM)], normalize=True)
    assert 0.0 < lim <= 1.0 + 1e-9  # divided by the robust maximum (8), the spike does not matter
    wide = heatmap_color_limit([(TAU, g, LIM)])
    cropped = heatmap_color_limit([(TAU, g, LIM)], tau_min=1e-1, tau_max=0.5)
    assert cropped < wide


def test_scale_z_linear_sqrt_log_and_clipping() -> None:
    z = np.array([[0.0, 1.0, 4.0], [9.0, 16.0, np.nan]])
    lin = scale_z(z, 9.0, "linear")
    assert lin.clipped_cells == 1 and np.nanmax(lin.z) == 9.0 and (lin.zmin, lin.zmax) == (0.0, 9.0)
    assert lin.ticktext[0] == "0" and lin.ticktext[-1] == "9"
    sq = scale_z(z, 9.0, "sqrt")
    assert math.isclose(sq.zmax, 3.0) and math.isclose(float(np.nanmax(sq.z)), 3.0)
    assert math.isclose(sq.tickvals[-1], 3.0) and sq.ticktext[-1] == "9"  # ticks are written in gamma units
    lg = scale_z(np.array([1e-6, 0.5, 9.0, 50.0]), 10.0, "log")
    assert math.isclose(lg.zmax, 1.0) and math.isclose(lg.zmin, -2.0)  # three decades below the limit
    assert lg.z[0] == lg.zmin and lg.clipped_cells == 1 and lg.ticktext[-1] == "10"
    with pytest.raises(ValueError):
        scale_z(z, 9.0, "cubic")
    assert clipped_note(12.3) == "▲ clipped above 12.3 Ω" and clipped_note(1.0, "") == "▲ clipped above 1"


def test_parse_tau_range_and_window() -> None:
    assert parse_tau_range("", "") == (None, None, "")
    assert parse_tau_range("1e-4", " 0,5 ") == (1e-4, 0.5, "")
    assert parse_tau_range("abc", "1")[2].startswith("Invalid") and parse_tau_range("abc", "1")[:2] == (None, None)
    assert "must be below" in parse_tau_range("1", "0.1")[2]
    assert "positive" in parse_tau_range("-1", "")[2]
    assert log10_window([1e-6, 1e2], None, None) == (-6.0, 2.0)
    assert log10_window([1e-6, 1e2], 1e-3, 1.0) == (-3.0, 0.0)
    assert log10_window([1e-6, 1e2], 1e5, None) == (-6.0, 2.0)  # a crop that excludes the data shows the full range


# ---------------------------------------------------------------------------------------------- cascade figure


def test_cascade_offset_in_the_figure_ignores_the_near_limit_spike() -> None:
    clean, spiky = _group(0.0), _group(5000.0)
    step_clean = cascade_step([clean], None)
    assert math.isclose(step_clean, 0.6 * 8.0, rel_tol=2e-3)  # largest main bump (charge 1: 8)
    assert math.isclose(cascade_step([spiky], None), step_clean, rel_tol=1e-9)
    fig = build_cascade_figure([spiky])
    assert math.isclose(fig.layout.meta["offset"], step_clean, rel_tol=1e-9)
    assert cascade_step([spiky], 3.0) == 3.0  # an explicit value always wins


def test_cascade_normalize_each_curve() -> None:
    g = _group(2000.0)
    fig = build_cascade_figure([g], normalize=True)
    assert fig.layout.meta["normalized"] and math.isclose(fig.layout.meta["offset"], 0.6)
    valid = valid_tau_mask(TAU, F_MIN, F_MAX)
    curves = [t for t in fig.data if t.mode == "lines" and t.name in {s.label for s in g.spectra}]
    assert len(curves) == len(g.spectra)
    for k, t in enumerate(curves):  # ordered by time: the first is the earliest at the bottom
        assert math.isclose(float(np.max(np.asarray(t.y)[valid] - k * 0.6)), 1.0, rel_tol=1e-9)
    assert fig.layout.yaxis.title.text.startswith("γ / γ")


def test_cascade_tau_range_crop_sets_the_axis() -> None:
    fig = build_cascade_figure([_group()], tau_min=1e-4, tau_max=1.0)
    lo, hi = fig.layout.xaxis.range
    assert lo < -4.0 < -3.9 and 0.0 < hi < 0.1
    assert list(fig.layout.meta["tau_window"]) == [1e-4, 1.0]
    full = build_cascade_figure([_group()])
    assert full.layout.xaxis.range[0] < -6.9


def test_cascade_labels_are_outside_the_plot_area_and_colour_matched() -> None:
    g = _group()
    fig = build_cascade_figure([g])
    labels = {s.label for s in g.spectra}
    anns = [a for a in fig.layout.annotations if a.text in labels]
    assert len(anns) == len(g.spectra)
    for a in anns:
        assert (
            a.xref == "x domain" and a.x == 1.0 and a.xanchor == "left" and a.xshift > 0
        )  # right of the axis, outside
        assert a.bgcolor is None  # no white box over curves any more
    colors = {t.name: t.line.color for t in fig.data if t.mode == "lines" and t.name in labels}
    assert all(a.font.color == colors[a.text] for a in anns)
    assert fig.layout.margin.r >= 150


def test_cascade_two_groups_keep_their_labels_in_their_own_panel() -> None:
    fig = build_cascade_figure([_group(eid="A", name="A"), _group(eid="B", name="B")])
    refs = sorted({a.xref for a in fig.layout.annotations if a.text.startswith(("After", "Before"))})
    assert refs == ["x domain", "x2 domain"]


# ---------------------------------------------------------------------------------------------- heatmap figure


def test_heatmap_default_is_sqrt_with_a_robust_limit_and_says_when_it_clips() -> None:
    g = _group(5000.0)
    fig = build_heatmap_figure([g])
    meta = fig.layout.meta
    hms = [t for t in fig.data if isinstance(t, go.Heatmap)]
    assert meta["color_scale"] == "sqrt" and len(hms) == 2
    limit = meta["color_limit"]
    assert limit < 20.0  # the 5000 Ohm spike in the near-limit band did not set the scale (main bumps are 4-8 Ohm)
    assert math.isclose(hms[0].zmax, math.sqrt(limit)) and hms[0].zmax == hms[1].zmax
    assert meta["clipped_cells"] > 0 and meta["clip_note"] == f"▲ clipped above {limit:.3g} Ω"
    assert any(a.text == meta["clip_note"] for a in fig.layout.annotations)
    assert hms[0].colorbar.ticktext[-1] == f"{limit:.2g}"
    assert max(np.nanmax(np.asarray(h.z, dtype=float)) for h in hms) <= hms[0].zmax + 1e-12  # saturated, never above


@pytest.mark.parametrize("scale", ["linear", "sqrt", "log"])
def test_heatmap_scales(scale: str) -> None:
    fig = build_heatmap_figure([_group(300.0)], color_scale=scale)
    hm = next(t for t in fig.data if isinstance(t, go.Heatmap))
    limit = fig.layout.meta["color_limit"]
    if scale == "linear":
        assert (hm.zmin, hm.zmax) == (0.0, limit)
    elif scale == "sqrt":
        assert math.isclose(hm.zmax, math.sqrt(limit))
    else:
        assert math.isclose(hm.zmax, math.log10(limit)) and math.isclose(hm.zmin, math.log10(limit) - 3.0)
    assert len(hm.colorbar.tickvals) == len(hm.colorbar.ticktext) >= 2


def test_heatmap_normalize_per_spectrum() -> None:
    g = _group(0.0)
    fig = build_heatmap_figure([g], normalize=True, color_scale="linear")
    meta = fig.layout.meta
    assert meta["normalized"] and 0.0 < meta["color_limit"] <= 1.0 + 1e-9
    hms = [t for t in fig.data if isinstance(t, go.Heatmap)]
    valid = valid_tau_mask(TAU, F_MIN, F_MAX)
    for hm in hms:  # every column peaks at ~1 (own robust maximum), whatever its absolute size
        z = np.asarray(hm.z, dtype=float)
        grid_tau = 10.0 ** np.asarray(hm.y, dtype=float)
        rows = (grid_tau >= TAU[valid].min()) & (grid_tau <= TAU[valid].max())
        assert np.all(np.nanmax(z[rows], axis=0) <= meta["color_limit"] + 1e-9)
    assert hms[0].colorbar.title.text.startswith("γ / γ")


def test_heatmap_tau_crop_sets_the_y_axes() -> None:
    fig = build_heatmap_figure([_group()], tau_min=1e-4, tau_max=1.0)
    lo, hi = fig.layout.yaxis.range
    assert math.isclose(lo, -4.0) and math.isclose(hi, 0.0)
    sec = [ax for n, ax in fig.layout.to_plotly_json().items() if n.startswith("yaxis") and ax.get("overlaying")]
    L = math.log10(2 * math.pi)
    assert sec and all(abs(ax["range"][0] - (4.0 - L)) < 1e-9 and abs(ax["range"][1] - (0.0 - L)) < 1e-9 for ax in sec)


def test_heatmap_compare_panels_share_one_colour_scale() -> None:
    a, b = _group(eid="A", name="A", scale=1.0), _group(eid="B", name="B", scale=3.0)
    fig = build_heatmap_figure([a, b])
    hms = [t for t in fig.data if isinstance(t, go.Heatmap)]
    assert len(hms) == 4  # two experiments x discharge / charge
    assert len({(h.zmin, h.zmax) for h in hms}) == 1
    # the limit is set by both experiments together, not by each: it is larger than the one of experiment A alone
    assert fig.layout.meta["color_limit"] > build_heatmap_figure([a]).layout.meta["color_limit"]
    assert sum(1 for h in hms if h.showscale) == 1  # one colour bar


def test_panel_spacing_follows_the_measured_plot_width() -> None:
    groups = [_group(eid="A", name="A"), _group(eid="B", name="B")]
    narrow = build_cascade_figure(groups, plot_width_px=500.0)
    wide = build_cascade_figure(groups, plot_width_px=1500.0)
    unknown = build_cascade_figure(groups)

    def gap(fig) -> float:
        return fig.layout.xaxis2.domain[0] - fig.layout.xaxis.domain[1]

    label_px = narrow.layout.meta["label_px"]
    assert narrow.layout.meta["measured_width"] and not unknown.layout.meta["measured_width"]
    assert math.isclose(gap(narrow) * 500.0, label_px + 14, rel_tol=0.02) or gap(narrow) == 0.34 * 1.0
    assert math.isclose(gap(wide) * 1500.0, label_px + 14, rel_tol=0.02)  # the same pixel gap on a wide plot ...
    assert gap(wide) < gap(narrow)  # ... which is a smaller share of it
    hm_narrow = build_heatmap_figure(groups, plot_width_px=500.0)
    hm_wide = build_heatmap_figure(groups, plot_width_px=1500.0)
    assert (
        hm_wide.layout.xaxis2.domain[0] - hm_wide.layout.xaxis.domain[1]
        < hm_narrow.layout.xaxis2.domain[0] - hm_narrow.layout.xaxis.domain[1]
    )
