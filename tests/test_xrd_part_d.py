"""XRD Part D (2026-11-17): reference-peak area normalisation, heatmap colour options (clip, difference, noise gate, column mode)
and peak-window tracking, on synthetic data with known answers."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.heatmap import (
    colour_limits,
    column_normalise,
    difference_rows,
    noise_floor,
    noise_gate,
    normalise_rows,
)
from kabal.core.xrd.processing import ProcessingParams, normalise
from kabal.core.xrd.windows import (
    PeakWindow,
    parse_windows,
    reference_area,
    reference_warnings,
    window_area,
    window_metrics,
    windows_text,
)
from tests.xrd_fixtures import pseudo_voigt

GRID = np.arange(10.0, 50.0, 0.02)


def _pattern(ref_area: float, other_area: float, ref_pos: float = 30.0, ref_fwhm: float = 0.2, tilt: float = 0.0, eta: float = 0.0) -> np.ndarray:
    return (
        pseudo_voigt(GRID, ref_pos, ref_fwhm, eta, ref_area) + pseudo_voigt(GRID, 40.0, 0.2, eta, other_area) + 5.0 + tilt * (GRID - 10.0)
    )


def test_window_area_matches_the_true_area_above_a_tilted_baseline() -> None:
    y = _pattern(10.0, 0.0, tilt=0.05)
    a = window_area(GRID, y, 28.5, 31.5)
    # a pseudo-Voigt keeps a little of its area in the tails outside a ±1.5° window; the baseline is removed exactly
    assert a.area == pytest.approx(10.0, rel=0.02)
    assert a.sigma is None  # no counts given


def test_window_area_sigma_follows_counting_statistics() -> None:
    counts = np.full(GRID.shape, 100.0)
    a = window_area(GRID, np.full(GRID.shape, 100.0), 29.0, 31.0, counts)
    n = int(((GRID >= 29.0) & (GRID <= 31.0)).sum())
    assert a.sigma == pytest.approx(0.02 * np.sqrt(100.0 * n), rel=1e-9)


def test_reference_area_raises_when_there_is_no_peak() -> None:
    with pytest.raises(ValueError, match="No reference peak"):
        reference_area(GRID, np.full(GRID.shape, 5.0), 29.0, 31.0)


def test_reference_peak_normalisation_divides_by_the_window_area() -> None:
    y = _pattern(10.0, 4.0)
    out, factor = normalise(GRID, y, "ref_area", window=(28.5, 31.5))
    assert factor == pytest.approx(10.0, rel=0.02)
    assert np.trapezoid(out[(GRID >= 28.5) & (GRID <= 31.5)] - 0, GRID[(GRID >= 28.5) & (GRID <= 31.5)]) > 0
    with pytest.raises(ValueError, match="needs a 2θ window"):
        normalise(GRID, y, "ref_area")
    with pytest.raises(ValueError, match="2θ window"):
        ProcessingParams(normalise="ref_area").validate()
    ProcessingParams(normalise="ref_area", norm_window=[28.5, 31.5]).validate()  # a stored list is accepted and hashable
    hash(ProcessingParams(normalise="ref_area", norm_window=[28.5, 31.5]))


def test_ref_area_makes_the_internal_standard_equal_in_every_row() -> None:
    m = np.vstack([_pattern(10.0, 4.0), _pattern(20.0, 8.0), _pattern(5.0, 4.0)])
    res = normalise_rows(GRID, m, "ref_area", ref_window=(28.5, 31.5))
    areas = [window_area(GRID, r, 28.5, 31.5).area for r in res.matrix]
    np.testing.assert_allclose(areas, 1.0, rtol=1e-9)
    # the second phase relative to the standard: 4/10, 8/20, 4/5
    i40 = [window_area(GRID, r, 38.5, 41.5).area for r in res.matrix]
    np.testing.assert_allclose(i40, [0.4, 0.4, 0.8], rtol=0.03)
    assert "reference peak" in res.note
    with pytest.raises(ValueError, match="2θ window of the reference"):
        normalise_rows(GRID, m, "ref_area")


def test_reference_warnings_missing_shifted_broadened() -> None:
    w = PeakWindow("reference", 28.5, 31.5)
    pats = {
        "ok1": _pattern(10, 1), "ok2": _pattern(12, 1), "ok3": _pattern(9, 1),
        "gone": _pattern(0.0, 1), "shifted": _pattern(10, 1, ref_pos=30.9), "broad": _pattern(10, 1, ref_fwhm=0.5),
    }  # fmt: skip
    mets = [window_metrics(GRID, y, w) for y in pats.values()]
    out = reference_warnings(list(pats), mets, w)
    text = " | ".join(out)
    assert "gone: the reference peak" in text and "missing" in text
    assert "shifted: the reference peak is shifted" in text
    assert "broad: the reference peak is broadened" in text
    assert not any(s.startswith(("ok1", "ok2", "ok3")) for s in out)


def test_window_metrics_recovers_centre_and_fwhm() -> None:
    y = _pattern(10.0, 0.0, ref_pos=30.2, ref_fwhm=0.3, eta=0.5)
    m = window_metrics(GRID, y, PeakWindow("a", 29.0, 31.5))
    assert m.centre == pytest.approx(30.2, abs=0.01)
    assert m.fwhm == pytest.approx(0.3, abs=0.02)
    assert m.area == pytest.approx(10.0, rel=0.1)  # the Lorentzian tails beyond the window are not counted


def test_parse_windows_accepts_dashes_and_rejects_bad_lines() -> None:
    ws = parse_windows("LPSCl (220): 29.5–30.5\nV2S3 15.0 - 16,0\n\n")
    assert [(w.name, w.lo, w.hi) for w in ws] == [("LPSCl (220)", 29.5, 30.5), ("V2S3", 15.0, 16.0)]
    assert parse_windows(windows_text(ws)) == ws
    with pytest.raises(ValueError, match="Line 1"):
        parse_windows("not a window")
    with pytest.raises(ValueError, match="used twice"):
        parse_windows("a: 1-2\nA: 3-4")


def test_difference_rows_is_zero_for_the_reference_row() -> None:
    m = np.array([[1.0, 2.0], [3.0, 5.0]])
    d = difference_rows(m, 0)
    np.testing.assert_allclose(d, [[0.0, 0.0], [2.0, 3.0]])


def test_colour_limits_clip_and_symmetric() -> None:
    v = np.concatenate([np.linspace(0.0, 1.0, 1000), [1000.0]])  # one hot pixel
    lo, hi = colour_limits(v, 99.0)
    assert hi < 2.0 and lo == pytest.approx(0.0, abs=0.02)
    lo, hi = colour_limits(np.array([-2.0, 0.5, 1.0]), 100.0, symmetric=True)
    assert (lo, hi) == (-2.0, 2.0)
    assert colour_limits(np.array([np.nan]), 99.0) is None


def test_noise_floor_estimates_gaussian_sigma() -> None:
    rng = np.random.default_rng(1)
    m = rng.normal(0.0, 0.5, size=(6, 4000))
    assert noise_floor(m) == pytest.approx(0.5, rel=0.1)


def test_noise_gate_blacks_out_values_below_k_sigma() -> None:
    v = np.array([0.0, 0.5, 1.4, 1.6, 10.0])
    out = noise_gate(v, 0.5, 3.0)  # gate at 1.5
    assert np.isnan(out[:3]).all() and out[3:].tolist() == [1.6, 10.0]
    np.testing.assert_array_equal(noise_gate(v, None), v)  # no noise estimate: unchanged


def test_column_normalise_equalises_weak_and_strong_columns_and_masks_noise() -> None:
    # column 0: strong peak growing (1, 5, 10); column 1: weak peak (0.1, 0.5, 1); column 2: noise only (≤ 0.05)
    m = np.array([[1.0, 0.1, 0.05], [5.0, 0.5, 0.02], [10.0, 1.0, 0.01]])
    out, masked = column_normalise(m, noise=0.1, k=3.0)  # gate 0.3
    assert masked.tolist() == [False, False, True]
    np.testing.assert_allclose(out[:, 0], [0.1, 0.5, 1.0])
    np.testing.assert_allclose(out[:, 1], [0.1, 0.5, 1.0])  # the weak column is as bright as the strong one
    assert np.isnan(out[:, 2]).all()


def test_heatmap_figure_gate_column_and_difference() -> None:
    from kabal.ui import xrd_plots as xp

    rng = np.random.default_rng(3)
    grid = np.arange(10.0, 40.0, 0.05)
    rows = np.vstack(
        [pseudo_voigt(grid, 20.0, 0.2, 0.5, a) + pseudo_voigt(grid, 30.0, 0.2, 0.5, a / 10.0) + rng.normal(0.0, 0.002, grid.size)
         for a in (1.0, 2.0, 3.0)]
    )  # fmt: skip
    pots = [3.0, 2.0, 1.0]
    sigma = noise_floor(rows)
    fig = xp.build_potential_heatmap_figure(grid, rows, pots, None, "sqrt", noise=sigma, noise_k=3.0)
    z = np.asarray(fig.data[0].z, dtype=float)
    assert np.isnan(z).any() and fig.layout.plot_bgcolor == "#000000"  # gated values are gaps over a black background
    flat = z[~np.isnan(z)]
    assert flat.min() >= np.sqrt(3.0 * sigma) - 1e-9
    col = xp.build_potential_heatmap_figure(grid, rows, pots, None, "linear", noise=sigma, column_norm=True)
    zc = np.asarray(col.data[0].z, dtype=float)
    assert np.nanmax(zc) == pytest.approx(1.0) and (col.data[0].zmin, col.data[0].zmax) == (0.0, 1.0)
    i20, i30 = np.argmin(abs(grid - 20.0)), np.argmin(abs(grid - 30.0))
    order = np.argsort(pots)
    assert zc[order[-1], i20] == pytest.approx(1.0) and zc[order[-1], i30] == pytest.approx(1.0)  # weak peak equally bright
    assert np.isnan(zc[:, 0]).all()  # a noise-only column is black
    diff = xp.build_potential_heatmap_figure(grid, difference_rows(rows[np.argsort(pots)], 0), sorted(pots), None, mode="difference")
    assert diff.data[0].zmid == 0.0 and diff.data[0].zmin == -diff.data[0].zmax


# ------------------------------------------------------------------------------------------------------ integration (render layer)


def _project(tmp_path):
    from kabal.core.xrd.model import ParsedScan, Wavelength
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd_service import XrdService

    cu = Wavelength.from_radiation("Cu", "file")
    db = ProjectDatabase.create_new(tmp_path / "pd.batdb")
    cat = CatalogManager(db)
    svc = XrdService(cat)
    x = np.arange(10.0, 40.0, 0.02)
    ids = []
    # LPSCl standard at 30° (area 50 in the first scan, then the same ×gain), V2S3 at 16° growing (area 5, 10, 20)
    for i, (e, gain, a) in enumerate(zip((2.8, 2.2, 1.8), (1.0, 2.0, 0.5), (5.0, 10.0, 20.0), strict=True)):
        y = (pseudo_voigt(x, 30.0, 0.2, 0.0, 50.0) + pseudo_voigt(x, 16.0, 0.2, 0.0, a)) * gain * 100.0 + 50.0
        counts = np.random.default_rng(i).poisson(y).astype(float)
        s = svc.store.add_scan(
            ParsedScan(name=f"s{i}", two_theta=x, intensity=counts, wavelength=cu, format="ascii", source_filename=f"s{i}.xy", file_hash=f"x{i}"),
            potential_V=e,
        )
        ids.append(s.scan_id)
    return db, cat, svc, ids


def test_ref_area_normalisation_in_compare_figures_and_spec(tmp_path) -> None:
    from kabal.core import plotspec as ps
    from kabal.ui import xrd_reference_peak as rp
    from kabal.ui import xrd_render as xr

    _db, _cat, svc, ids = _project(tmp_path)
    sel = xr.scan_selection(svc, ids, None, ProcessingParams(), None, "ref_area", from_stored=True, norm_window=(29.0, 31.0))
    assert all(p.normalise == "ref_area" and p.norm_window == (29.0, 31.0) for p in sel.values())
    out = xr.figure_compare(svc, ids, sel, "2theta", None, False, False, "auto", [], "sticks")  # an overlay: no cascade offsets
    # the standard is equal in every pattern after dividing by its area (the gain cancels), so its peak height is equal
    heights = [max(np.asarray(t.y)[(np.asarray(t.x) > 29.5) & (np.asarray(t.x) < 30.5)]) for t in out.figure.data if t.x is not None and len(t.x) > 100]
    assert len(heights) == 3 and max(heights) == pytest.approx(min(heights), rel=0.1)  # Poisson noise
    from kabal.core.xrd.geometry import window_to_q

    assert rp.checks(svc, ids, sel, window_to_q(29.0, 31.0, "2theta", svc.store.require_scan(ids[0]).wavelength.ka1)) == []  # the window is in Q
    spec = xr.make_spec(svc, "xrd_cascade", ids, ProcessingParams(), {"normalise": "ref_area", "norm_window": [29.0, 31.0]},
                        {"scan_processing": {i: xr.processing_to_dict(p) for i, p in sel.items()}})  # fmt: skip
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    back = parsed.spec
    assert back.display["norm_window"] == [29.0, 31.0] and back.display["normalise"] == "ref_area"
    fig = xr.FigureOut(out.figure, [])
    rp.decorate(fig.figure, (29.0, 31.0))
    assert any(abs(s.x0 - 29.0) < 1e-9 and abs(s.x1 - 31.0) < 1e-9 for s in fig.figure.layout.shapes)


def test_missing_reference_peak_is_reported(tmp_path) -> None:
    from kabal.ui import xrd_reference_peak as rp
    from kabal.ui import xrd_render as xr

    _db, _cat, svc, ids = _project(tmp_path)
    sel = xr.scan_selection(svc, ids, None, ProcessingParams(), None, "scan", from_stored=True)
    notes = rp.checks(svc, ids, sel, (20.0, 22.0))  # no reflection there
    assert any("missing" in n for n in notes)


def test_window_tracking_figure_area_ratio_follows_the_growing_phase(tmp_path) -> None:
    from kabal.ui import xrd_render as xr

    _db, _cat, svc, ids = _project(tmp_path)
    wins = parse_windows("LPSCl: 29.0-31.0\nV2S3: 15.0-17.0")
    out = xr.figure_window_track(svc, ids, ProcessingParams(), wins, (29.0, 31.0), True, "potential", False, legacy_2theta=True)
    assert out.figure.data, out.notes
    v2s3_area = next(t for t in out.figure.data if t.name == "V2S3")
    ys = np.asarray(v2s3_area.y, dtype=float)
    xs = np.asarray(v2s3_area.x, dtype=float)
    # V2S3 area relative to the standard = 5/50, 10/50, 20/50 (the gains cancel), listed in the scan order (2.8 V, 2.2 V, 1.8 V)
    np.testing.assert_allclose(ys, [0.1, 0.2, 0.4], rtol=0.1)
    assert xs.tolist() == [2.8, 2.2, 1.8]
    assert out.figure.layout.yaxis.title.text.startswith("Area ÷ reference")
    # without the reference the raw areas show the gain
    raw = xr.figure_window_track(svc, ids, ProcessingParams(), wins, None, True, "potential", False, legacy_2theta=True)
    assert raw.figure.layout.yaxis.title.text.startswith("Area (deg")
    # a window text that cannot be read is reported, not silently skipped
    empty = xr.figure_window_track(svc, ids, ProcessingParams(), [], None, True, "potential", False)
    assert any("Type a peak window" in n for n in empty.notes)


def test_window_track_spec_round_trip_and_render(tmp_path) -> None:
    from kabal.core import plotspec as ps
    from kabal.ui import xrd_render as xr

    _db, cat, svc, ids = _project(tmp_path)
    spec = xr.make_spec(
        svc, "xrd_window_track", ids, ProcessingParams(), {"x_mode": "potential", "show_grid": False},
        {"windows": ["LPSCl: 29–31", "V2S3: 15–17"], "ref_window": [29.0, 31.0], "relative_to_ref": True},
    )  # fmt: skip
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    back = parsed.spec
    assert back.kind == "xrd_window_track" and back.analysis["windows"] == ["LPSCl: 29–31", "V2S3: 15–17"]
    from kabal.ui.panel_render import render_spec

    res = render_spec(back, cat)
    assert res.figure is not None and "XRD peak windows" in (res.title or "")


def test_heatmap_render_modes_through_the_service(tmp_path) -> None:
    from kabal.ui import xrd_render as xr

    _db, _cat, svc, ids = _project(tmp_path)
    base = {"normalise": "ref_area", "ref_window": [29.0, 31.0]}
    out = xr.figure_heatmap(svc, ids, ProcessingParams(), None, base, "sqrt")
    assert out.figure.data and any("reference peak" in n for n in out.notes)
    assert any("black" in n for n in out.notes)  # the noise gate is announced
    col = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {**base, "column_norm": True}, "linear")
    assert any("own maximum" in n for n in col.notes)
    d = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {**base, "mode": "difference", "ref_scan_id": ids[0], "column_norm": True}, "sqrt")
    z = np.asarray(d.figure.data[0].z, dtype=float)
    assert d.figure.data[0].zmid == 0.0 and np.isfinite(z).all()  # difference ignores the column mode and the gate
    missing = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {"normalise": "ref_area"}, "sqrt")
    assert any("window" in n for n in missing.notes)


def test_window_tracking_on_the_local_v2s3_files(tmp_path) -> None:
    """Smoke test on the user's own V2S3 / LPSCl scans (``tests/data/local_xrd``, never committed; skipped when absent). The windows are
    placed around the strongest reflections found in the data itself; every number printed (``-s``) is computed from the files."""
    from kabal.core.xrd.formats import parse_xrd_file
    from kabal.core.xrd.windows import window_area
    from kabal.ui import xrd_render as xr
    from tests.xrd_fixtures import LOCAL_XRD

    files = [LOCAL_XRD / n for n in ("PSD7004.xy", "PSD7002_V2S3-Mix.xy", "PSD7013_V2S3_reactivo.xy")]
    if not all(f.exists() for f in files):
        pytest.skip("local XRD files not present")
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd_service import XrdService

    cat = CatalogManager(ProjectDatabase.create_new(tmp_path / "local.batdb"))
    svc = XrdService(cat)
    ids, scans = [], []
    for i, f in enumerate(files):
        parsed = parse_xrd_file(f)
        scans.append(parsed)
        ids.append(svc.store.add_scan(parsed, potential_V=3.0 - i * 0.5).scan_id)
    # the strongest reflection of the first scan in 15-40° (the LPSCl-like pattern), and of the last (the V2S3 reagent)
    def strongest(p) -> float:
        m = (p.two_theta > 15) & (p.two_theta < 40)
        return float(p.two_theta[m][int(np.argmax(p.intensity[m]))])

    c1, c3 = strongest(scans[0]), strongest(scans[2])
    wins = parse_windows(f"First strongest: {c1 - 0.6:.2f}-{c1 + 0.6:.2f}\nLast strongest: {c3 - 0.6:.2f}-{c3 + 0.6:.2f}")
    out = xr.figure_window_track(svc, ids, ProcessingParams(baseline="snip"), wins, (wins[0].lo, wins[0].hi), True, "potential", False, legacy_2theta=True)
    assert out.figure.data, out.notes
    print("\nwindows:", windows_text(wins))
    for p in scans:
        print(p.name, [f"{window_area(p.two_theta, p.intensity, w.lo, w.hi).area:.4g}" for w in wins])
    for n in out.notes:
        print("note:", n.encode("ascii", "replace").decode())
