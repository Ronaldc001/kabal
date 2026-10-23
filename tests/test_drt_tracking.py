"""Phase 9b.2: DRT peak tracking, track names and the heatmap grid (synthetic spectra with known moving peaks)."""

from __future__ import annotations

import numpy as np

from kabal.core.analysis.drt import DRTPeak
from kabal.core.analysis.drt_tracking import (
    BOTH,
    SeriesSpectrum,
    TrackName,
    assign_names,
    classify_label,
    display_name,
    heatmap_grid,
    link_tracks,
    split_series,
    track_series,
)


def pk(tau: float, r: float = 10.0, robust: bool | None = True, near_limit: bool = False) -> DRTPeak:
    return DRTPeak("P", tau, 1.0 / (2.0 * np.pi * tau), r, near_limit, robust)


def decade(x: float, d: float) -> float:
    return x * 10.0**d


def test_classify_label():
    assert classify_label("Before cycling · 1.62 V") == ("before", 0)
    assert classify_label("After discharge 3 · -0.54 V") == ("discharge", 3)
    assert classify_label("After charge 12") == ("charge", 12)
    assert classify_label("B22 · ZQ6: After charge 2 · 1.98 V") == ("charge", 2)
    assert classify_label("Spectrum #4") == ("other", -1)


def test_drifting_peak_is_followed_and_far_peak_is_new():
    """A peak that drifts 0.2 decade per spectrum stays one track; a jump of 0.6 decade starts a new one."""
    series = [[pk(1e-2)], [pk(decade(1e-2, 0.2))], [pk(decade(1e-2, 0.4))], [pk(decade(1e-2, 1.0))]]
    tracks = link_tracks(series)
    assert len(tracks) == 2
    long, short = sorted(tracks, key=lambda t: -t.n)
    assert long.positions == [0, 1, 2] and short.positions == [3]
    assert short.single


def test_two_stable_peaks_two_tracks_ids_by_tau():
    series = [[pk(1e-1), pk(1e-3)], [pk(1.1e-1), pk(1.1e-3)], [pk(1.2e-1), pk(0.9e-3)]]
    tracks = link_tracks(series)
    assert [t.track_id for t in tracks] == [1, 2]
    assert tracks[0].median_log10_tau < tracks[1].median_log10_tau
    assert all(t.n == 3 for t in tracks)
    assert all(not t.faded() for t in tracks)


def test_peak_appears_and_disappears():
    """A slow peak is present in all spectra, a fast one only in spectra 1-2 (appears at 1, disappears after 2)."""
    series = [[pk(1e-1)], [pk(1e-1), pk(1e-4)], [pk(1e-1), pk(1e-4)], [pk(1e-1)], [pk(1e-1)]]
    tracks = link_tracks(series)
    slow = next(t for t in tracks if t.n == 5)
    fast = next(t for t in tracks if t.n == 2)
    assert slow.positions == [0, 1, 2, 3, 4]
    assert fast.positions == [1, 2] and fast.gaps == []


def test_gap_of_one_is_bridged_gap_of_two_is_not():
    """Missing in one spectrum: same track (gap recorded). Missing in two consecutive spectra: a new track."""
    one_missing = link_tracks([[pk(1e-2)], [], [pk(1.05e-2)]])
    assert len(one_missing) == 1 and one_missing[0].positions == [0, 2] and one_missing[0].gaps == [1]
    two_missing = link_tracks([[pk(1e-2)], [], [], [pk(1.05e-2)]])
    assert len(two_missing) == 2 and all(t.single for t in two_missing)
    # the gap tolerance is a parameter
    assert len(link_tracks([[pk(1e-2)], [], [], [pk(1.05e-2)]], max_gap=2)) == 1


def test_split_one_track_continues_the_closer_peak():
    """One peak splits into two inside the gate: the closer continues the track, the other starts a new one."""
    series = [[pk(1e-2)], [pk(decade(1e-2, 0.05)), pk(decade(1e-2, 0.2))]]
    tracks = link_tracks(series)
    assert len(tracks) == 2
    cont = next(t for t in tracks if t.n == 2)
    assert abs(np.log10(cont.members[1].tau_s / 1e-2) - 0.05) < 1e-9


def test_gate_is_measured_from_the_last_position():
    """Steps of 0.2 decade accumulate to 0.8 decade in total and are still one track."""
    series = [[pk(decade(1e-3, 0.2 * i))] for i in range(5)]
    assert len(link_tracks(series)) == 1
    assert len(link_tracks(series, gate=0.15)) == 5


def test_faded_rules():
    """Single-spectrum tracks and tracks with a robust share up to 50 % (borderline included) are faded."""
    series = [
        [pk(1e-1, robust=True), pk(1e-3, robust=True), pk(1e-5, robust=False), pk(1e-7, robust=True)],
        [pk(1e-1, robust=True), pk(1e-3, robust=False), pk(1e-5, robust=False)],
        [pk(1e-1, robust=True), pk(1e-3, robust=True), pk(1e-5, robust=True)],
    ]
    by_tau = {round(t.median_log10_tau): t for t in link_tracks(series)}
    assert not by_tau[-1].faded()  # 3/3 robust
    assert not by_tau[-3].faded()  # 2/3 robust > 50 %
    assert by_tau[-5].faded()  # 1/3 robust
    assert by_tau[-7].single and by_tau[-7].faded()
    border = link_tracks([[pk(1e-2, robust=True)], [pk(1e-2, robust=False)]])[0]
    assert border.robust_share == 0.5 and border.faded()
    assert not border.faded(fade_share=0.4)


def test_near_limit_is_carried_to_the_track():
    t = link_tracks([[pk(1e-6, near_limit=True)], [pk(1.1e-6, near_limit=False)]])[0]
    assert t.near_limit
    assert not link_tracks([[pk(1e-2)], [pk(1e-2)]])[0].near_limit


def test_deterministic_and_empty_spectra():
    series = [[pk(1e-1), pk(1e-3)], [], [pk(1e-1)]]
    a = [(t.track_id, t.positions) for t in link_tracks(series)]
    b = [(t.track_id, t.positions) for t in link_tracks(series)]
    assert a == b
    assert link_tracks([]) == [] and link_tracks([[], []]) == []


def _spec(sid: str, label: str, t: float, peaks: list[DRTPeak]) -> SeriesSpectrum:
    kind, cyc = classify_label(label)
    return SeriesSpectrum(sid, label, kind, cyc, t, None, peaks)


def test_split_series_and_before_as_cycle_zero():
    specs = [
        _spec("c1", "After charge 1", 300, [pk(1e-1)]),
        _spec("d1", "After discharge 1", 200, [pk(1e-1)]),
        _spec("b", "Before cycling", 100, [pk(1.2e-1)]),
        _spec("d2", "After discharge 2", 400, [pk(1e-1)]),
    ]
    plain = split_series(specs)
    assert [s.spectrum_id for s in plain["discharge"]] == ["d1", "d2"]
    assert [s.spectrum_id for s in plain["charge"]] == ["c1"]
    with_before = split_series(specs, include_before=True)
    assert [s.spectrum_id for s in with_before["discharge"]] == ["b", "d1", "d2"]
    assert [s.spectrum_id for s in with_before["charge"]] == ["b", "c1"]
    out = track_series(specs, include_before=True)
    series, tracks = out["discharge"]
    assert series[0].cycle == 0
    assert len(tracks) == 1 and tracks[0].n == 3


def test_names_direction_agnostic_and_restricted():
    d = link_tracks([[pk(1e-1)], [pk(1e-1)]])
    c = link_tracks([[pk(1.3e-1), pk(1e-5)], [pk(1.3e-1), pk(1e-5)]])
    names = [TrackName(np.log10(1.1e-1), "SE bulk")]
    assert display_name(d[0], assign_names(d, "discharge", names)) == "SE bulk"
    a_c = assign_names(c, "charge", names)
    slow = next(t for t in c if t.median_log10_tau > -2)
    fast = next(t for t in c if t.median_log10_tau < -2)
    assert display_name(slow, a_c) == "SE bulk" and display_name(fast, a_c) == fast.name_key
    only_dis = [TrackName(np.log10(1.1e-1), "SE bulk", direction="discharge")]
    assert display_name(slow, assign_names(c, "charge", only_dis)) == slow.name_key
    assert BOTH == "both"


def test_name_goes_to_the_nearest_track_only():
    tracks = link_tracks([[pk(1e-2), pk(decade(1e-2, 0.3))]] * 2)
    band = TrackName(np.log10(1.05e-2), "X")
    assigned = assign_names(tracks, "discharge", [band])
    assert len(assigned) == 1
    (tid,) = assigned
    assert next(t for t in tracks if t.track_id == tid).tau_range[0] == 1e-2
    assert assign_names(tracks, "discharge", [TrackName(-9.0, "far")]) == {}
    assert assign_names(tracks, "discharge", [TrackName(-2.0, "  ")]) == {}


def test_heatmap_grid_blank_outside_range_and_no_interpolation_between_spectra():
    tau1 = np.logspace(-6, 0, 50)
    tau2 = np.logspace(-4, 1, 50)
    g1 = np.full(50, 2.0)
    g2 = np.full(50, 5.0)
    grid, z = heatmap_grid([(tau1, g1), (tau2, g2)], n_grid=121)
    assert grid[0] == -6.0 and abs(grid[-1] - 1.0) < 1e-12 and z.shape == (121, 2)
    assert np.all(np.isnan(z[grid < -4.001, 1])) and np.all(np.isnan(z[grid > 0.001, 0]))
    assert np.allclose(z[(grid > -3.9) & (grid < -0.1), 0], 2.0)
    assert np.allclose(z[(grid > -3.9) & (grid < -0.1), 1], 5.0)  # columns keep their own values: no blending
    assert heatmap_grid([])[1].shape == (0, 0)
