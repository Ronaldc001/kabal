"""Phase 9b.2: figures and exports of the DRT evolution views on synthetic spectra with known moving peaks."""

from __future__ import annotations

import io
import zipfile

import numpy as np
import plotly.graph_objects as go

from kabal.core.analysis.drt import DRTPeak
from kabal.core.analysis.drt_tracking import (
    EvoGroup,
    GroupTracks,
    SeriesSpectrum,
    TrackName,
    assign_names,
    classify_label,
    heatmap_grid,
    track_series,
)
from kabal.storage.eis_export import build_tracks_export, heatmap_csv, tracks_csv
from kabal.ui.drt_evolution_plots import (
    build_cascade_figure,
    build_heatmap_figure,
    build_tracking_by_name_figure,
    build_tracking_figure,
    heatmap_x,
    message_figure,
)

TAU = np.logspace(-6, 1, 200)


def _curve(centres: list[tuple[float, float]], tau: np.ndarray = TAU) -> np.ndarray:
    g = np.zeros_like(tau)
    for c, h in centres:
        g += h * np.exp(-((np.log10(tau) - np.log10(c)) ** 2) / (2 * 0.15**2))
    return g


def _spec(
    sid: str, label: str, t: float, e: float | None, peaks_def: list[tuple[float, float, bool]], tau: np.ndarray = TAU
) -> SeriesSpectrum:
    kind, cyc = classify_label(label)
    peaks = [DRTPeak(f"P{i}", c, 1 / (2 * np.pi * c), h, False, ok) for i, (c, h, ok) in enumerate(peaks_def, 1)]
    return SeriesSpectrum(sid, label, kind, cyc, t, e, peaks, tau, _curve([(c, h) for c, h, _ in peaks_def], tau))


def _group(name: str = "Exp", eid: str = "EXP-1", shift: float = 1.0, color: str | None = None) -> EvoGroup:
    """Known moving peaks: a slow one drifting up with cycle, a fast one that exists only in discharge 2-3."""
    spectra = [_spec("b", "Before cycling · 1.6 V", 100, 1.6, [(1e-1, 5, True)])]
    for n in (1, 2, 3, 4):
        slow = (1e-1 * shift * (1 + 0.1 * n), 10 + n, True)
        fast = [(1e-4, 3, True)] if n in (2, 3) else []
        spectra.append(_spec(f"d{n}", f"After discharge {n} · -0.5 V", 200 * n, -0.5, [slow, *fast]))
        spectra.append(_spec(f"c{n}", f"After charge {n} · 2.0 V", 200 * n + 100, 2.0, [(slow[0], 20 - n, True)]))
    return EvoGroup(eid, name, spectra, color)


def test_cascade_orders_earliest_at_the_bottom_and_labels_curves():
    g = _group()
    fig = build_cascade_figure([g], offset=None, show_peaks=True)
    texts = [
        a.text
        for a in fig.layout.annotations
        if a.text and "After" in a.text or (a.text and a.text.startswith("Before"))
    ]
    assert len(texts) == len(g.spectra)
    ys = {a.text: a.y for a in fig.layout.annotations if a.text in {s.label for s in g.spectra}}
    ordered = sorted(g.spectra, key=lambda s: s.time_s)
    assert [ys[s.label] for s in ordered] == sorted(ys.values())  # strictly increasing: earliest at the bottom
    assert ys[ordered[0].label] == 0.0 and ys[ordered[1].label] > 0.0
    fig2 = build_cascade_figure([g], offset=7.0)
    ys2 = {a.text: a.y for a in fig2.layout.annotations if a.text in ys}
    assert ys2[ordered[1].label] == 7.0 and ys2[ordered[2].label] == 14.0


def test_cascade_without_curves_says_so():
    fig = build_cascade_figure([EvoGroup("e", "e", [])])
    assert fig.layout.annotations[0].text.startswith("Compute the DRT")


def test_heatmap_ordinal_columns_two_panels_and_before_column():
    fig = build_heatmap_figure([_group()], x_mode="Cycle", true_spacing=False)
    hms = [t for t in fig.data if isinstance(t, go.Heatmap)]
    assert len(hms) == 2  # discharge over charge
    dis, chg = hms
    assert list(dis.x) == [0.0, 1.0, 2.0, 3.0, 4.0] and list(chg.x) == [0.0, 1.0, 2.0, 3.0, 4.0]  # Before + 4 spectra
    assert dis.zsmooth is False or dis.zsmooth == "" or not dis.zsmooth
    assert np.asarray(dis.z).shape[1] == 5
    titles = [a.text for a in fig.layout.annotations]
    assert any("discharge" in t for t in titles) and any("charge" in t for t in titles)
    # the shared colour scale: same zmax in both panels
    assert dis.zmax == chg.zmax and dis.zmin == 0.0


def test_heatmap_true_spacing_uses_real_values_and_blank_outside_range():
    g = _group()
    narrow = np.logspace(-4, 0, 80)
    g.spectra[1] = _spec("d1", "After discharge 1 · -0.5 V", 200, -0.5, [(1e-1, 11, True)], tau=narrow)
    fig = build_heatmap_figure([g], x_mode="Time", true_spacing=True)
    dis = next(t for t in fig.data if isinstance(t, go.Heatmap))
    z = np.asarray(dis.z, dtype=float)
    assert np.isnan(z).any()  # the narrow spectrum is blank outside its own tau range
    col = list(dis.x).index(200 / 3600.0)
    assert np.isnan(z[0, col]) and not np.isnan(z[len(z) // 2, col])
    assert list(fig.layout.meta["ordinal_fallback"]) == []
    _ordered, xs, texts = heatmap_x(g.spectra, "Time", True)
    assert xs == sorted(xs) and texts[0] == f"{xs[0]:.3g}"
    _o, xs_ord, tx = heatmap_x(g.spectra, "Cycle", False)
    assert xs_ord == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0][: len(xs_ord)] and tx[0] == "Before"


def test_heatmap_true_spacing_falls_back_to_order_when_x_values_repeat():
    """Identical E_dc values would put several columns at one x: that panel is drawn by order and says so."""
    fig = build_heatmap_figure([_group()], x_mode="E_dc", true_spacing=True)
    dis, chg = [t for t in fig.data if isinstance(t, go.Heatmap)]
    assert list(dis.x) == [0.0, 1.0, 2.0, 3.0, 4.0] and list(chg.x) == [0.0, 1.0, 2.0, 3.0, 4.0]
    assert list(fig.layout.meta["ordinal_fallback"]) == ["discharge", "charge"]


def test_heatmap_fc_axis_runs_opposite_to_tau():
    """f_c = 1/(2 pi tau): the right axis is reversed, so the largest tau (top) shows the smallest f_c."""
    fig = build_heatmap_figure([_group()])
    prim = fig.layout.yaxis
    sec = [ax for name, ax in fig.layout.to_plotly_json().items() if name.startswith("yaxis") and ax.get("overlaying")]
    assert sec, "no f_c axis"
    lo, hi = prim.range
    L = np.log10(2 * np.pi)
    for ax in sec:
        assert ax["range"][0] > ax["range"][1]
        assert abs(ax["range"][0] - (-lo - L)) < 1e-9 and abs(ax["range"][1] - (-hi - L)) < 1e-9


def test_heatmap_sqrt_scale_has_actual_value_ticks():
    fig = build_heatmap_figure([_group()], color_scale="sqrt")
    hm = next(t for t in fig.data if isinstance(t, go.Heatmap))
    assert hm.colorbar.ticktext[0] == "0" and len(hm.colorbar.tickvals) == 5


def _tracked(g: EvoGroup, names: list[TrackName] | None = None, include_before: bool = False) -> GroupTracks:
    gt = GroupTracks(g)
    for d, (series, tracks) in track_series(g.spectra, include_before).items():
        gt.by_direction[d] = (series, tracks, assign_names(tracks, d, names or []))
    return gt


def test_tracking_known_tracks_appear_disappear_and_fade():
    gt = _tracked(_group())
    series, tracks, _ = gt.by_direction["discharge"]
    assert len(series) == 4
    slow = next(t for t in tracks if t.n == 4)
    fast = next(t for t in tracks if t.n == 2)
    assert fast.positions == [1, 2] and slow.positions == [0, 1, 2, 3]
    assert not slow.faded() and not fast.faded()
    # with Before cycling as cycle 0 the series gets one more spectrum and the slow track one more member
    gt0 = _tracked(_group(), include_before=True)
    s0, t0, _ = gt0.by_direction["discharge"]
    assert s0[0].cycle == 0 and next(t for t in t0 if t.n == 5).positions == [0, 1, 2, 3, 4]


def test_tracking_figure_faded_tracks_are_drawn_faded_not_hidden():
    g = _group()
    g.spectra.append(_spec("d5", "After discharge 5 · -0.5 V", 1100, -0.5, [(2.5e-1, 9, False)]))  # single, not robust
    fig = build_tracking_figure([_tracked(g)])
    marks = [t for t in fig.data if t.mode == "markers+text"]
    assert any(t.opacity == 0.3 and "(faded)" in t.name for t in marks)
    assert any(t.opacity == 1.0 for t in marks)
    legend = [t.name for t in marks if t.showlegend]
    assert len(legend) == len(set(legend)) and legend  # one legend entry per track


def test_tracking_needs_two_spectra_message():
    g = EvoGroup("e", "e", [_spec("d1", "After discharge 1", 1, 0.0, [(1e-2, 1, True)])])
    fig = build_tracking_figure([GroupTracks(g)])
    assert "Peak tracking needs" in fig.layout.annotations[0].text


def test_near_limit_exclamation_marker():
    g = _group()
    g.spectra[1].peaks[0].near_limit = True
    fig = build_tracking_figure([_tracked(g)])
    assert any(t.text is not None and "!" in list(t.text) for t in fig.data if t.mode == "markers+text")


def test_names_shared_across_directions_and_matched_across_experiments():
    g1, g2 = _group("A", "E1", color="#0072B2"), _group("B", "E2", shift=1.15, color="#D55E00")
    band = lambda e: [TrackName(np.log10(1.3e-1 * e), "SE bulk")]
    gts = [_tracked(g1, band(1.0)), _tracked(g2, band(1.15))]
    for gt in gts:
        for d in ("discharge", "charge"):
            _s, _tracks, assigned = gt.by_direction[d]
            assert any(a.name == "SE bulk" for a in assigned.values()), (gt.group.name, d)
    fig, unnamed = build_tracking_by_name_figure(gts)
    assert unnamed > 0  # the fast track is unnamed and is not matched
    series_names = {t.name for t in fig.data if t.name}
    assert {"A · discharge", "A · charge", "B · discharge", "B · charge"} <= series_names
    assert any(a.text == "<b>SE bulk</b>" for a in fig.layout.annotations)
    none_named, n = build_tracking_by_name_figure([_tracked(g1)])
    assert n > 0 and "No named tracks" in none_named.layout.annotations[0].text


def test_message_figure():
    assert message_figure("x").layout.annotations[0].text == "x"


def test_tracks_csv_header_rows_and_per_track_zip():
    g = _group("My exp", "EXP-9")
    g.meta = ["lambda_used: 1e-07"]
    gt = _tracked(g, [TrackName(np.log10(1.3e-1), "SE bulk")])
    params = {"gate": 0.25, "max_gap": 1, "fade_share": 0.5, "include_before": False}
    text = tracks_csv(gt, params)
    lines = text.splitlines()
    assert lines[0] == "# Kabal DRT peak tracks export"
    assert "# link_gate_decades: 0.25" in lines and "# lambda_used: 1e-07" in lines
    header = next(i for i, ln in enumerate(lines) if ln.startswith("experiment,"))
    rows = [ln for ln in lines[header + 1 :]]
    assert all(len(r.split(",")) == 14 for r in rows)
    assert any(",SE bulk," in r for r in rows)
    # one row per (track, spectrum): the fast track has 2 rows, the slow tracks 4 (discharge) and 4 (charge)
    assert sum(1 for r in rows if r.split(",")[1] == "discharge") == 4 + 2
    bridged = [r for r in rows if r.endswith(",yes")]
    assert bridged == []  # no gaps in this series
    name, data = build_tracks_export([gt], params, per_track=False, stem="kabal_x")
    assert name == "kabal_x_tracks.csv" and data.startswith(b"# Kabal DRT")
    zname, zdata = build_tracks_export([gt], params, per_track=True, stem="kabal_x")
    assert zname.endswith(".zip")
    with zipfile.ZipFile(io.BytesIO(zdata)) as zf:
        names = zf.namelist()
        n_tracks = sum(len(t) for (_s, t, _a) in gt.by_direction.values())
        assert len(names) == n_tracks and any("SE_bulk" in n for n in names)
        one = zf.read(names[0]).decode()
        assert "# track:" in one


def test_gap_is_marked_in_the_csv():
    spectra = [
        _spec("d1", "After discharge 1", 1, 0.0, [(1e-2, 5, True)]),
        _spec("d2", "After discharge 2", 2, 0.0, []),
        _spec("d3", "After discharge 3", 3, 0.0, [(1.1e-2, 5, True)]),
    ]
    gt = _tracked(EvoGroup("e", "E", spectra))
    rows = tracks_csv(gt, {}).splitlines()
    data = [r for r in rows if r.startswith("E,discharge")]
    assert len(data) == 2 and data[0].endswith(",no") and data[1].endswith(",yes")


def test_heatmap_csv_matrix():
    g = _group()
    sel = [s for s in g.spectra if s.kind == "discharge"]
    grid, z = heatmap_grid([(s.tau, s.gamma) for s in sel], n_grid=50)
    text = heatmap_csv("discharge", sel, grid, z, ["lambda_used: 1e-07"])
    lines = text.splitlines()
    head = next(i for i, ln in enumerate(lines) if ln.startswith("log10_tau,"))
    assert len(lines) - head - 1 == 50
    assert lines[head].split(",")[3:] == [s.label for s in sel]
    assert "# lambda_used: 1e-07" in lines
