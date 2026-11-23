"""Round 1123g: noise-based peak detection for "Identify peaks", cross-scan tracking of weak peaks, the "×k" note next to the axis title.

Written in round 1123g, NOT run in that round (run tonight from ``test-artifacts/logs/2026-11-23/1123g_tonight.txt``)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd import peaks as pk
from kabal.core.xrd.identify import CU_KA1, IdentifySettings, ObservedPeak, PhaseInput, identify
from kabal.core.xrd.semiquant import peak_areas, phase_signals, with_weak_peaks
from kabal.core.xrd.tracking import ScanPattern, track_weak_peaks
from kabal.ui import xrd_plots as xp
from kabal.ui import xrd_render as xr
from kabal.ui.app_style import apply_plot_text

TT = np.round(np.arange(20.0, 34.0, 0.01), 4)
SIGMA = 1.0


def _gauss(center: float, height: float, fwhm: float = 0.12) -> np.ndarray:
    return height * np.exp(-4.0 * np.log(2.0) * ((TT - center) / fwhm) ** 2)


def _pattern(peaks: list[tuple[float, float]], seed: int = 0, background: float = 20.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    y = background + SIGMA * rng.standard_normal(TT.size)
    for c, h in peaks:
        y = y + _gauss(c, h)
    return y


def _near(found: list, center: float, tol: float = 0.05) -> bool:
    return any(abs(p.two_theta - center) <= tol for p in found)


# ---------------------------------------------------------------------------------------------------------------- detection


def test_local_noise_estimates_the_noise_sigma_whatever_the_peaks() -> None:
    y = _pattern([(24.0, 5000.0), (25.0, 30.0)], seed=1)
    sigma = pk.local_noise(TT, y)
    assert np.median(sigma) == pytest.approx(SIGMA, rel=0.25)
    assert sigma.min() > 0


def test_a_small_peak_next_to_a_huge_one_is_detected_by_the_noise_rule() -> None:
    """The diagnosis: the old rule needed a prominence of 2 % of the scan's range, so a 20σ peak beside a 5000σ one was lost in a scan
    with a huge reflection and found in a scan without it."""
    small = [(23.1, 20.0), (24.3, 15.0)]
    with_huge = _pattern([*small, (26.0, 5000.0)], seed=2)
    without = _pattern(small, seed=3)
    old_a = pk.detect_peaks(TT, with_huge, pk.DEFAULT_PROMINENCE, pk.DEFAULT_MIN_DISTANCE)
    old_b = pk.detect_peaks(TT, without, pk.DEFAULT_PROMINENCE, pk.DEFAULT_MIN_DISTANCE)
    assert not _near(old_a, 23.1) and _near(old_b, 23.1)  # the inconsistency the user saw
    for y in (with_huge, without):
        new = pk.detect_peaks_noise(TT, y)
        assert _near(new, 23.1) and _near(new, 24.3), [round(p.two_theta, 2) for p in new]
        assert all(p.significance >= pk.DEFAULT_SENSITIVITY for p in new)
    assert _near(pk.detect_peaks_noise(TT, with_huge), 26.0)


def test_the_sensitivity_changes_the_count_and_the_min_width_drops_spikes() -> None:
    y = _pattern([(22.0, 4.0), (24.0, 9.0), (26.0, 20.0), (28.0, 40.0)], seed=4)  # 1123h: significance = prominence / (√2 σ)
    counts = {n: len(pk.detect_peaks_noise(TT, y, sensitivity=n)) for n in (2.0, 4.0, 10.0)}
    assert counts[2.0] >= counts[4.0] > counts[10.0] >= 1
    strict = pk.detect_peaks_noise(TT, y, sensitivity=10.0)
    assert _near(strict, 26.0) and _near(strict, 28.0) and not _near(strict, 24.0) and not _near(strict, 22.0)
    spiky = y.copy()
    spiky[np.argmin(np.abs(TT - 31.0))] += 60.0  # one point: a spike, not a reflection
    assert not _near(pk.detect_peaks_noise(TT, spiky, min_width_deg=0.05), 31.0)
    assert _near(pk.detect_peaks_noise(TT, spiky, min_width_deg=0.0), 31.0)  # without a min width the smoothed spike passes
    narrow = y + _gauss(31.0, 30.0, fwhm=0.07)  # 7 points at half maximum
    assert _near(pk.detect_peaks_noise(TT, narrow, min_width_deg=0.05), 31.0)
    assert not _near(pk.detect_peaks_noise(TT, narrow, min_width_deg=0.15), 31.0)


def test_detection_settings_defaults_and_clamp() -> None:
    assert xr.detection_settings(None) == (pk.DEFAULT_SENSITIVITY, pk.DEFAULT_MIN_WIDTH_DEG)
    assert xr.detection_settings({"sensitivity": 50, "min_width_deg": 0.1}) == (10.0, 0.1)
    assert xr.detection_settings({"sensitivity": 1})[0] == 2.0


# --------------------------------------------------------------------------------------------------------- cross-scan tracking

REFL = (25.0, 30.0)  # the phase's two reflections (2θ for Cu Kα1)


def _phase() -> PhaseInput:
    tt = np.array(REFL)
    d = CU_KA1 / (2.0 * np.sin(np.radians(tt / 2.0)))
    return PhaseInput("REF-A", "Alpha", tt, d, np.array([100.0, 80.0]), ["111", "200"])


def _series() -> tuple[dict, dict, dict]:
    """Four scans: 25° strong in all; 30° strong (12σ) in three, weak (3σ) in the fourth (below the 4σ detection)."""
    settings = IdentifySettings(threshold=0.3, k_strongest=2)
    idents, pats, raw = {}, {}, {}
    for i, h30 in enumerate((12.0, 12.0, 12.0, 3.5)):  # 1123h: 3.5 σ ≈ 2.5 in prominence / (√2 σ)
        y = _pattern([(25.0, 40.0), (30.0, h30)], seed=10 + i)
        found = pk.detect_peaks_noise(TT, y)
        ident = identify(
            [ObservedPeak(p.two_theta, p.height) for p in found], [_phase()], CU_KA1, (20.0, 34.0), settings
        )
        sid = f"S{i + 1}"
        idents[sid], pats[sid], raw[sid] = ident, ScanPattern(TT, y, CU_KA1), (y, found)
    return idents, pats, raw


def test_a_reflection_seen_in_most_scans_is_tracked_as_weak_in_the_others() -> None:
    idents, pats, _raw = _series()
    assert not any(
        abs(m.two_theta_obs - 30.0) < 0.15 for s in idents["S4"].phases for m in s.matches
    )  # not detected at 4σ
    weak = track_weak_peaks(idents, pats, 0.15)
    assert weak["S1"] == weak["S2"] == weak["S3"] == []
    assert len(weak["S4"]) == 1
    w = weak["S4"][0]
    assert (
        w.key == "REF-A"
        and abs(w.two_theta - 30.0) < 0.15
        and 2.0 <= w.significance < 4.0
        and (w.found_in, w.n_scans) == (3, 4)
    )
    assert w.hover() == f"weak: {w.significance:.1f}σ, tracked from 3 of 4 scans"


def test_a_reflection_seen_in_fewer_than_half_is_not_tracked() -> None:
    idents, pats, _raw = _series()
    two = {k: idents[k] for k in ("S1", "S4")}
    pats2 = {k: pats[k] for k in ("S1", "S4")}
    assert len(track_weak_peaks(two, pats2, 0.15)["S4"]) == 1  # 1 of 2 = half: tracked
    assert track_weak_peaks(idents, pats, 0.15, min_fraction=0.9)["S4"] == []  # 3 of 4 < 90 %


def test_weak_peaks_are_drawn_hollow_with_the_legend_key() -> None:
    idents, pats, _raw = _series()
    weak = track_weak_peaks(idents, pats, 0.15)["S4"]
    styles = {"REF-A": ("#1f77b4", "circle")}
    marks = xr.identification_marks(idents["S4"], styles, show_unknown=False) + xr.weak_marks(weak, styles)
    tr = xp.Trace("S4", TT, pats["S4"].y, None)
    tr.marks = marks
    fig = xp.build_cascade_figure([tr], normalised=False)
    ident_traces = [t for t in fig.data if isinstance(t.meta, dict) and t.meta.get("kabal_identify") == "Alpha"]
    hollow = [t for t in ident_traces if t.marker.symbol == "circle-open"]
    filled = [t for t in ident_traces if t.marker.symbol == "circle"]
    assert (
        hollow
        and filled
        and "weak:" in hollow[0].hovertext[0]
        and "tracked from 3 of 4 scans" in hollow[0].hovertext[0]
    )
    assert not (fig.layout.legend.title and fig.layout.legend.title.text)  # 1123h: no explanatory text in the legend
    listed = {t.name: t.marker.symbol for t in fig.data if isinstance(t.meta, dict) and "kabal_identify" in t.meta and t.showlegend}
    assert listed == {"Alpha": "circle", "Alpha (weak)": "circle-open"}  # the weak markers have their own entry
    assert xr.weak_marks(weak, styles, {"REF-A"}) == []  # a hidden phase draws no weak mark either


def test_weak_peaks_are_left_out_of_the_semi_quantification_unless_included() -> None:
    idents, pats, raw = _series()
    y4, found4 = raw["S4"]
    areas = peak_areas(TT, y4 - 20.0, [p.two_theta for p in found4], [p.fwhm_estimate for p in found4], y4)
    default = phase_signals(idents["S4"], areas)
    weak = track_weak_peaks(idents, pats, 0.15)["S4"]
    w_areas = peak_areas(TT, y4 - 20.0, [w.two_theta for w in weak], [xr.WEAK_FWHM_DEG] * len(weak), y4)
    included = with_weak_peaks(default, [(w.key, w.name, a) for w, a in zip(weak, w_areas, strict=True)])
    a0, a1 = default.get("REF-A"), included.get("REF-A")
    assert a0 is not None and a1 is not None and a1.area > a0.area
    assert len(a1.peaks) == len(a0.peaks) + 1 and any("Weak" in n for n in included.notes)


def test_the_render_layer_tracks_and_includes_weak_peaks_only_when_asked() -> None:
    idents, _pats, raw = _series()
    styles = {"REF-A": ("#1f77b4", "circle")}
    for include in (False, True):
        out = {sid: (sid, ident) for sid, ident in idents.items()}
        by_scan, patterns, signals = {}, {}, {}
        for sid, (y, found) in raw.items():
            tr = xp.Trace(sid, TT, y, None)
            tr.marks = xr.identification_marks(idents[sid], styles, show_unknown=False)
            by_scan[sid] = (tr, SimpleNamespace(has_wavelength=True, wavelength=SimpleNamespace(ka1=CU_KA1)))
            patterns[sid] = SimpleNamespace(two_theta=TT, final=y, corrected=y - 20.0, raw=y)
            areas = peak_areas(TT, y - 20.0, [p.two_theta for p in found], [p.fwhm_estimate for p in found], y)
            signals[sid] = phase_signals(idents[sid], areas)
        before = signals["S4"].get("REF-A").area
        xr._track_weak(out, by_scan, patterns, {"tolerance_deg": 0.15}, styles, set(), signals if include else None, [])
        assert len(out["S4"][1].weak) == 1  # stored on the identification (the live count, the hover)
        assert any(mk.phases and mk.phases[0][3] for mk in by_scan["S4"][0].marks)  # a hollow mark on the trace
        after = signals["S4"].get("REF-A").area
        assert (after > before) is include


def test_settings_travel_in_the_plotspec() -> None:
    raw = {"spec_version": ps.SPEC_VERSION, "kind": "xrd_cascade", "experiments": [{"id": "S1"}],
           "analysis": {"identify": {"enabled": True, "sensitivity": 6.5, "min_width_deg": 0.1, "track": False, "include_weak": True}}}  # fmt: skip
    got = ps.parse(json.dumps(raw))
    assert got.ok, got.issues
    ident = got.spec.analysis["identify"]
    assert (ident["sensitivity"], ident["min_width_deg"], ident["track"], ident["include_weak"]) == (
        6.5,
        0.1,
        False,
        True,
    )
    assert ps.parse(ps.to_json(got.spec)).spec == got.spec
    old = ps.parse(json.dumps({"spec_version": ps.SPEC_VERSION, "kind": "xrd_soc", "experiments": [{"id": "S1"}]}))
    o = old.spec.analysis["identify"]
    assert (o["sensitivity"], o["min_width_deg"], o["track"], o["include_weak"]) == (4.0, 0.05, True, False)


def test_the_controls_count_and_save() -> None:
    from kabal.ui.xrd_identify import IdentifyControls, counts_html

    c = IdentifyControls(lambda: None)
    assert (
        c.sensitivity.value == 4.0
        and c.min_width.value == 0.05
        and c.track.value is True
        and c.include_weak.value is False
    )
    c.sensitivity.value, c.include_weak.value = 7.0, True
    s = c.settings()
    assert s["sensitivity"] == 7.0 and s["include_weak"] is True and s["track"] is True
    c.apply({"enabled": True})
    assert c.sensitivity.value == 4.0 and c.include_weak.value is False
    idents, pats, _raw = _series()
    idents["S4"].weak = track_weak_peaks(idents, pats, 0.15)["S4"]
    text = counts_html({sid: (sid, ident) for sid, ident in idents.items()})
    assert f"S1 {len(idents['S1'].peaks)}" in text and "(+1 weak)" in text


# -------------------------------------------------------------------------------------------------------------- the ×k note


def test_the_scale_note_is_next_to_the_axis_title_never_over_the_legend() -> None:
    tr = xp.Trace("s", TT, _pattern([(25.0, 40.0)]), None)
    tr.marks = [xp.PeakMark(25.0, [("Alpha", "#1f77b4", "circle", False)], "A", keys=["REF-A"])]
    default = xp.build_cascade_figure([tr], y_scale=5, y_ticks=[("D 0.50 V", False)], y_title="Reaction path", side_labels=False)
    assert default.layout.yaxis.title.text == "Reaction path"  # 1123i: no scale note in a production figure by default
    fig = xp.build_cascade_figure(
        [tr], y_scale=5, y_ticks=[("D 0.50 V", False)], y_title="Reaction path", side_labels=False, show_scale=True
    )
    assert not [a for a in fig.layout.annotations if a.name == xp.SCALE_NOTE]  # never an annotation on the legend or data
    assert fig.layout.yaxis.title.text == "Reaction path ×5"  # only in the axis title, when asked for
    assert fig.layout.legend.y >= 1.0 and fig.layout.legend.yanchor == "bottom"  # the legend above the frame
    untitled = xp.build_cascade_figure(
        [tr], y_scale=5, y_ticks=[("D 0.50 V", False)], y_title="", side_labels=False, show_scale=True
    )
    assert untitled.layout.yaxis.title.text == "×5"
    apply_plot_text(fig, {"axis_titles": {"y": "Path"}})  # a typed title keeps the factor
    assert fig.layout.yaxis.title.text == "Path ×5"
