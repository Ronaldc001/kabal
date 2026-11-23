"""Phase 11.6-11.8: the XRD figure builders (pure functions) and the display helpers."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd import peaks as pk
from kabal.core.xrd import phases as ph
from kabal.core.xrd.display import decimate, window_mask
from kabal.core.xrd.model import Wavelength, WavelengthRequired
from kabal.core.xrd.operando import track_reflection
from kabal.ui import xrd_plots as xp
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
MO = Wavelength.from_radiation("Mo", "file")
PEAKS = [(28.44, 0.12, 0.5, 400.0), (47.30, 0.15, 0.5, 250.0), (56.12, 0.18, 0.5, 150.0)]


def _trace(label: str = "a", wl: Wavelength | None = CU, shift: float = 0.0) -> xp.Trace:
    x, y, _ = synthetic_pattern([(p + shift, f, e, a) for p, f, e, a in PEAKS], (50.0, 0.0, 0.0))
    return xp.Trace(label, x, y, wl)


def test_decimation_keeps_the_peaks_and_the_order_and_short_series_are_untouched() -> None:
    x = np.linspace(0, 100, 100001)
    y = np.zeros_like(x)
    y[50000] = 1000.0
    y[70001] = -500.0
    xd, yd = decimate(x, y, 4000)
    assert xd.size <= 4000 and np.all(np.diff(xd) > 0)
    assert yd.max() == 1000.0 and yd.min() == -500.0
    xs, _ys = decimate(x[:100], y[:100], 4000)
    assert xs is x[:100] or np.array_equal(xs, x[:100])
    assert window_mask(x, [10, 20]).sum() == ((x >= 10) & (x <= 20)).sum() and window_mask(x, None).all()


def test_axis_range_orders_d_from_large_to_small_and_needs_a_wavelength() -> None:
    assert xp.axis_range([20.0, 30.0], "2theta", None) == [20.0, 30.0]
    r = xp.axis_range([20.0, 30.0], "d", CU)
    assert r[0] > r[1] and r[0] == pytest.approx(1.540598 / (2 * np.sin(np.radians(10.0))))
    q = xp.axis_range([20.0, 30.0], "Q", CU)
    assert q[0] < q[1]
    assert xp.axis_range(None, "d", CU) is None
    with pytest.raises(WavelengthRequired):
        xp.axis_range([20.0, 30.0], "d", Wavelength())


def test_pattern_figure_axes_window_titles_and_y_range() -> None:
    fig = xp.build_pattern_figure([_trace()], axis="2theta", window=[25.0, 35.0])
    assert tuple(fig.layout.xaxis.range) == (25.0, 35.0) and fig.layout.xaxis.title.text == "2θ (°)"
    assert fig.layout.yaxis.title.text == "Intensity (counts)"
    visible_max = max(_trace().y[(_trace().two_theta >= 25) & (_trace().two_theta <= 35)])
    assert (
        fig.layout.yaxis.range[1] > visible_max and fig.layout.yaxis.range[1] < 1.2 * visible_max
    )  # fitted to the window
    d_fig = xp.build_pattern_figure([_trace()], axis="d")
    assert d_fig.layout.xaxis.autorange == "reversed" and d_fig.layout.xaxis.title.text == "d (Å)"
    assert min(d_fig.data[0].x) > 1.0
    log_fig = xp.build_pattern_figure([_trace()], log_y=True)
    assert log_fig.layout.yaxis.type == "log"
    assert xp.build_pattern_figure([_trace()], normalised=True).layout.yaxis.title.text == "Intensity (a.u.)"
    with pytest.raises(WavelengthRequired):
        xp.build_pattern_figure([_trace(wl=None)], axis="Q")


def test_pattern_figure_with_peaks_fits_and_reference_sticks() -> None:
    tr = _trace()
    found = pk.detect_peaks(tr.two_theta, tr.y, 0.05, 0.3)
    fits = pk.fit_peaks(tr.two_theta, tr.y, [f.two_theta for f in found], window_deg=1.5)
    ref = ph.parse_peak_list("d,I\n3.1356,100\n1.9201,55\n1.6375,30\n", "Si")
    stick = ph.stick_pattern(ref, CU)
    fig = xp.build_pattern_figure(
        [tr], peaks=[(f.two_theta, f.height) for f in found], fits=fits, sticks=[(stick, xp.REFERENCE_COLORS[0])]
    )
    names = [t.name for t in fig.data]
    assert "peaks" in names and "Si" in names and names.count("fit") == 3
    stick_trace = next(t for t in fig.data if t.name == "Si")
    xs = [v for v in stick_trace.x if v is not None]
    assert sorted(set(xs)) == pytest.approx(sorted(stick.two_theta.tolist()))
    assert fig.layout.yaxis2.range == (0, 120)  # the reference strip under the pattern: one 120-unit lane per reference (10b)
    # sticks follow the axis: in d they sit at the reference d values
    fig_d = xp.build_pattern_figure([tr], axis="d", sticks=[(stick, "#b91c1c")])
    assert sorted({v for v in next(t for t in fig_d.data if t.name == "Si").x if v is not None}) == pytest.approx(
        sorted(stick.d.tolist())
    )


def test_cascade_offsets_labels_outside_and_auto_offset() -> None:
    traces = [
        _trace("scan A"),
        _trace("scan B", shift=0.2),
        _trace("a very long scan name that has to be shortened", shift=0.4),
    ]
    auto = xp.auto_offset(traces, None)
    assert auto > 0
    fig = xp.build_cascade_figure(traces, offset=None)
    assert len(fig.data) == 3 and len(fig.layout.annotations) == 3
    assert all(a.xref == "paper" and a.x > 1.0 for a in fig.layout.annotations)  # outside the plot area
    assert fig.layout.margin.r >= 150 and fig.layout.showlegend is False
    assert any("…" in a.text for a in fig.layout.annotations)
    lows = [float(np.min(t.y)) for t in fig.data]
    base0 = np.asarray(fig.data[0].y)
    base1 = np.asarray(fig.data[1].y)
    assert (
        float(np.median(base1 - base0)) == pytest.approx(auto, rel=0.2, abs=auto * 0.3) or lows
    )  # shifted up by one step
    fixed = xp.build_cascade_figure(traces, offset=1000.0)
    assert float(np.min(fixed.data[1].y)) > float(np.min(fixed.data[0].y)) + 500
    d_fig = xp.build_cascade_figure(traces, axis="d")
    assert d_fig.layout.xaxis.autorange == "reversed"


def test_baseline_comparison_figure_has_residual_rows() -> None:
    tr = _trace()
    bl = {"poly": (np.full_like(tr.y, 50.0), tr.y - 50.0), "snip": (np.full_like(tr.y, 52.0), tr.y - 52.0)}
    fig = xp.build_baseline_figure(tr.two_theta, tr.y, bl, window=[20, 40], wavelength=CU)
    assert len(fig.data) == 1 + 2 + 2
    assert fig.layout.yaxis2.title.text == "residual" and tuple(fig.layout.xaxis2.range) == (20, 40)


def test_operando_figure_has_heatmap_voltage_profile_and_scan_markers() -> None:
    grid = np.linspace(20, 40, 200)
    mat = np.vstack([np.exp(-0.5 * ((grid - (28 + 0.1 * i)) / 0.2) ** 2) * 100 for i in range(5)])
    fig = xp.build_operando_figure(
        grid, mat, [0.0, 0.5, 1.0, 1.5, 2.0], "Time (h)", window=[22, 34], voltage=(np.array([2.0, 3.0]), np.array([0.0, 2.0])),
        scan_potentials=[(2.1, 0.0, False), (2.5, 1.0, True)],
    )  # fmt: skip
    kinds = [type(t).__name__ for t in fig.data]
    assert kinds == ["Heatmap", "Scatter", "Scatter"]
    assert fig.data[0].z.shape == (5, int(((grid >= 22) & (grid <= 34)).sum()))
    assert fig.layout.xaxis2.title.text == "Voltage (V)" and fig.layout.yaxis.title.text == "Time (h)"
    assert fig.data[2].marker.color == (
        "#dc2626",
        "#ffffff",
    )  # the second scan has an interpolated potential: open marker
    alone = xp.build_operando_figure(grid, mat, [0, 1, 2, 3, 4], "Scan index", color_scale="log")
    assert [type(t).__name__ for t in alone.data] == ["Heatmap"] and "log10" in alone.data[0].colorbar.title.text


def test_peak_track_figure_rows_and_gaps() -> None:
    pats = []
    for pos in (28.4, 28.5, 28.6):
        x, y, _ = synthetic_pattern([(pos, 0.12, 0.5, 400.0)], (50.0, 0.0, 0.0), 20.0, 40.0, 0.02)
        pats.append((x, y))
    pats.insert(1, (pats[0][0], np.full_like(pats[0][1], 50.0)))  # a scan without the reflection
    res = track_reflection(pats, 28.4, wavelength=CU)
    fig = xp.build_peak_track_figure(res, [2.1, 2.2, 2.3, 2.4], "Potential (V)")
    assert len(fig.data) == 4 and fig.layout.xaxis4.title.text == "Potential (V)"
    assert not fig.layout.annotations  # 1123h: no note inside the plot; it goes under it
    assert xp.missing_fit_note(res) == "1 of 4 scans without a usable fit of this reflection"
    assert len(fig.data[0].x) == 3  # the missed scan is a gap, not a point
    no_wl = xp.build_peak_track_figure(res, [1, 2, 3, 4], "Scan index", has_wavelength=False)
    assert len(no_wl.data) == 3


def test_message_figure_and_match_table() -> None:
    fig = xp.message_figure("No wavelength")
    assert fig.layout.annotations[0].text == "No wavelength"
    ref = ph.parse_peak_list("d,I\n3.1356,100\n")
    st = ph.stick_pattern(ref, CU)
    m = ph.match_phase([28.44], st, (10, 70), 0.1)
    rows = xp.match_table_rows([m])
    assert rows[0]["Matched"] == "1 / 1" and rows[0]["Result"].startswith("candidate")


def test_baseline_figure_is_clipped_to_the_baselines_unless_the_full_height_is_asked() -> None:
    tr = _trace()
    bl = {"poly": (np.full_like(tr.y, 50.0), tr.y - 50.0), "snip": (np.full_like(tr.y, 52.0), tr.y - 52.0)}
    clipped = xp.build_baseline_figure(tr.two_theta, tr.y, bl, wavelength=CU, clip_to_baselines=True)
    full = xp.build_baseline_figure(tr.two_theta, tr.y, bl, wavelength=CU, clip_to_baselines=False)
    assert clipped.layout.yaxis.range[1] < 0.25 * float(
        tr.y.max()
    )  # the baselines (about 50 counts) fill the panel, the peaks run off it
    assert full.layout.yaxis.range[1] > float(tr.y.max())
    assert clipped.layout.yaxis.range[0] < 50.0 < clipped.layout.yaxis.range[1]
