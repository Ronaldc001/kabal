"""Phase 11d (redesigned in the consolidation run): phase evolution from FITTED peaks - present / absent / overlapped phases on synthetic scans."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.evolution import (
    DETECTED,
    NO_DATA,
    NOT_DETECTED,
    OUT_OF_RANGE,
    OVERLAPPED,
    ScanInput,
    format_hkl,
    integrate_window,
    legs_from_potentials,
    normalise_series,
    strongest_reflection,
    track_phases,
)
from kabal.core.xrd.phases import StickPattern

CU_KA1 = 1.5406


def _gauss(x: np.ndarray, c: float, area: float, sigma: float = 0.08) -> np.ndarray:
    return area * np.exp(-0.5 * ((x - c) / sigma) ** 2) / (sigma * np.sqrt(2 * np.pi))


def test_integrated_area_recovers_a_known_peak_on_a_sloping_background() -> None:
    x = np.arange(20.0, 40.0, 0.02)
    y = 50.0 + 3.0 * (x - 20.0) + _gauss(x, 28.4, 120.0)
    assert integrate_window(x, y, 28.4, 1.0) == pytest.approx(
        120.0, rel=0.02
    )  # the straight background under the window is removed


def test_window_outside_the_data_is_nan() -> None:
    x = np.arange(20.0, 30.0, 0.02)
    assert np.isnan(integrate_window(x, np.ones_like(x), 29.8, 1.0))
    assert np.isnan(integrate_window(x, np.ones_like(x), 15.0, 1.0))


def test_strongest_reflection_and_range() -> None:
    st = StickPattern(
        "P",
        np.array([20.0, 28.4, 47.3]),
        np.array([4.4, 3.1, 1.9]),
        np.array([30.0, 100.0, 60.0]),
        ["100", "111", "220"],
        1.54,
        "cif",
    )
    r = strongest_reflection(st)
    assert r is not None and r.two_theta == 28.4 and r.hkl == "111" and r.d == 3.1
    r2 = strongest_reflection(st, (40.0, 60.0))
    assert r2 is not None and r2.two_theta == 47.3
    assert strongest_reflection(st, (60.0, 70.0)) is None


def test_normalisations() -> None:
    assert normalise_series([2.0, 4.0, 1.0], "max") == [0.5, 1.0, 0.25]
    assert normalise_series([2.0, 4.0, 1.0], "first") == [1.0, 2.0, 0.5]
    assert normalise_series([2.0, 4.0], "none") == [2.0, 4.0]
    out = normalise_series([float("nan"), 3.0, 6.0], "first")
    assert np.isnan(out[0]) and out[1:] == [1.0, 2.0]
    assert normalise_series([-1.0, 2.0, 4.0], "max") == [
        -0.25,
        0.5,
        1.0,
    ]  # the largest POSITIVE value, never the largest magnitude
    assert normalise_series([0.0, 0.0], "max") == [0.0, 0.0]  # nothing positive: left alone
    with pytest.raises(ValueError, match="Unknown"):
        normalise_series([1.0], "bogus")


def test_legs_follow_the_direction_of_the_potential_and_hkl_is_written_in_braces() -> None:
    assert legs_from_potentials([3.0, 3.5, 4.0, 3.6, 3.2]) == [
        "charge",
        "charge",
        "discharge",
        "discharge",
        "discharge",
    ]
    assert legs_from_potentials([3.0, float("nan"), 3.0]) == ["", "", ""]
    assert (
        format_hkl("1 0 4") == "{104}"
        and format_hkl("-1 1 0") == "{-1 1 0}"
        and format_hkl("11 0 2") == "{11 0 2}"
        and format_hkl("") == ""
    )


# ------------------------------------------------------------------------------------------------ fitted peaks, synthetic scans


def _counts(x: np.ndarray, peaks: list[tuple[float, float]], seed: int) -> np.ndarray:
    y = np.full_like(x, 50.0)
    for c, area in peaks:
        y = y + _gauss(x, c, area)
    return np.random.default_rng(seed).poisson(y).astype(float)


def _stick(name: str, tts: list[float], inten: list[float]) -> StickPattern:
    tt = np.asarray(tts)
    return StickPattern(
        name,
        tt,
        CU_KA1 / (2 * np.sin(np.radians(tt / 2))),
        np.asarray(inten, dtype=float),
        [f"{i + 1} 0 0" for i in range(len(tts))],
        CU_KA1,
        "cif",
    )


def _scan_input(peaks: list[tuple[float, float]], seed: int, sticks: list[StickPattern | None]) -> ScanInput:
    x = np.arange(20.0, 60.0, 0.02)
    y = _counts(x, peaks, seed)
    return ScanInput(x, y - 50.0, y - 50.0, y, sticks)


def test_a_phase_that_grows_is_followed_and_a_phase_that_is_absent_is_zero_never_negative() -> None:
    a, b, c = _stick("A", [28.44], [100.0]), _stick("B", [47.30], [100.0]), _stick("C", [40.00], [100.0])
    scans = [_scan_input([(28.44, 40.0 * (i + 1)), (47.30, 100.0)], i, [a, b, c]) for i in range(3)]
    sa, sb, sc = track_phases(scans, ["A", "B", "C"])
    assert [p.status for p in sa.points] == [DETECTED] * 3 and [p.status for p in sb.points] == [DETECTED] * 3
    ra = normalise_series([p.area for p in sa.points], "max")
    assert ra == pytest.approx([1 / 3, 2 / 3, 1.0], rel=0.1)
    assert [p.status for p in sc.points] == [NOT_DETECTED] * 3 and [p.area for p in sc.points] == [
        0.0
    ] * 3  # never a noise-derived area
    assert sa.reflection == "28.44° {100}"
    assert all(p.area_err > 0 for p in sa.points)


def test_two_phases_with_reflections_within_one_fwhm_are_flagged_overlapped_and_get_no_area() -> None:
    a, d = (
        _stick("A", [28.44], [100.0]),
        _stick("D", [28.52], [100.0]),
    )  # 0.08 deg apart: well inside the FWHM (~0.19 deg)
    scans = [_scan_input([(28.46, 120.0)], 7, [a, d])]
    sa, sd = track_phases(scans, ["A", "D"])
    assert sa.points[0].status == OVERLAPPED and sa.points[0].overlapped_with == "D" and np.isnan(sa.points[0].area)
    assert sd.points[0].status == OVERLAPPED and sd.points[0].overlapped_with == "A" and np.isnan(sd.points[0].area)
    alone = track_phases(
        [_scan_input([(28.46, 120.0)], 7, [a, None])], ["A", "D"]
    )  # the same peak with no second phase placed near it
    assert alone[0].points[0].status == DETECTED and alone[1].points[0].status == NO_DATA


# ------------------------------------------------------------------------------------------------------- through the service


def _service(tmp_path):
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd_service import XrdService

    db = ProjectDatabase.create_new(tmp_path / "e.batdb")
    return db, XrdService(CatalogManager(db))


def _add(
    svc,
    name: str,
    peaks: list[tuple[float, float]],
    seed: int,
    e: float,
    when: str | None = None,
    leg: str | None = None,
    x_max: float = 60.0,
) -> str:
    from kabal.core.xrd.model import ParsedScan, Wavelength

    x = np.arange(20.0, x_max, 0.02)
    parsed = ParsedScan(
        name=name,
        two_theta=x,
        intensity=_counts(x, peaks, seed),
        wavelength=Wavelength.from_radiation("Cu", "file"),
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"ev{seed}{name}",
        acquired_at=when,
        meta={"leg": leg} if leg else {},
    )
    return svc.store.add_scan(parsed, potential_V=e).scan_id


def _ref(svc, name: str, tt: float) -> str:
    from kabal.core.xrd.geometry import two_theta_to_d

    return svc.store.add_reference(
        name, "peaklist", f"d,I\n{float(two_theta_to_d(tt, CU_KA1)):.5f},100\n", f"{name}.csv", f"h{name}"
    ).ref_id


def _traces(fig, phase: str) -> dict[str, object]:
    """The traces of one phase by role: ``main`` (line + markers), ``nd`` (not detected), ``ov`` (overlapped), ``oor`` (out of range)."""
    out: dict[str, object] = {}
    for t in fig.data:
        name = t.name or ""
        if name != phase and not name.startswith(phase + " · "):
            continue
        role = "main"
        for suffix, r in (("(not detected)", "nd"), ("(overlapped)", "ov"), ("(out of range)", "oor")):
            if name.endswith(suffix):
                role = r
        out[role] = t
    return out


def test_the_phase_evolution_figure_has_error_bars_hollow_zeros_and_no_negative_values(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    ids = [_add(svc, f"s{i}", [(28.44, 40.0 * (i + 1)), (47.30, 100.0)], i, e) for i, e in enumerate((2.0, 3.0, 4.0))]
    a, b, c = _ref(svc, "Phase A", 28.44), _ref(svc, "Phase B", 47.30), _ref(svc, "Phase C", 40.0)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [a, b, c], 1.0, "max")
    ta, tc = _traces(out.figure, "Phase A"), _traces(out.figure, "Phase C")
    ya = [v for v in ta["main"].y if v is not None]
    assert ya == pytest.approx([1 / 3, 2 / 3, 1.0], rel=0.1)
    assert [v for v in ta["main"].x if v is not None] == pytest.approx([2.0, 3.0, 4.0])
    assert max(ya) == pytest.approx(1.0)  # normalised to the largest positive area
    assert list(tc["nd"].y) == [0.0, 0.0, 0.0] and all(
        s.endswith("-open") for s in tc["nd"].marker.symbol
    )  # hollow at 0
    assert all(v is None for v in tc["main"].y)  # no line through the zeros
    up, down = list(ta["main"].error_y.array), list(ta["main"].error_y.arrayminus)
    assert all(e > 0 for e, v in zip(up, ta["main"].y, strict=True) if v is not None)
    assert all(d <= v + 1e-12 for d, v in zip(down, ta["main"].y, strict=True) if v is not None)  # never below 0
    assert out.figure.layout.yaxis.title.text == "Relative area (largest of each phase = 1)"
    assert any("Hollow = not detected" in n for n in out.notes)
    db.close()


def test_ex_situ_scans_with_stored_potentials_have_an_unknown_state_and_no_line(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    ids = [_add(svc, f"s{i}", [(28.44, 60.0 + 20 * i)], i, e) for i, e in enumerate((3.0, 3.5, 4.0))]
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [_ref(svc, "Phase A", 28.44)], 1.0, "max")
    main = _traces(out.figure, "Phase A")["main"]
    pts = [(x, y, s) for x, y, s in zip(main.x, main.y, main.marker.symbol, strict=True) if y is not None]
    assert len(pts) == 3 and {s for _x, _y, s in pts} == {"circle"}  # "state unknown": never defaulted to charge
    ys = list(main.y)
    assert all(ys[i] is None or ys[i + 1] is None for i in range(len(ys) - 1))  # no segment joins two points
    db.close()


def test_the_phase_evolution_joins_the_points_in_the_order_of_measurement_within_a_branch(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    s0 = _add(svc, "s0", [(28.44, 120.0)], 1, 4.0, "2026-03-01T10:00:00", leg="discharge")
    s1 = _add(svc, "s1", [(28.44, 80.0)], 2, 2.0, "2026-03-01T11:00:00", leg="charge")
    s2 = _add(svc, "s2", [(28.44, 40.0)], 3, 3.0, "2026-03-01T12:00:00", leg="charge")
    a = _ref(svc, "Phase A", 28.44)
    out = xr.figure_phase_evolution(svc, [s2, s0, s1], ProcessingParams(), [a], 1.0, "max")  # not the order measured
    main = _traces(out.figure, "Phase A")["main"]
    assert [x for x in main.x if x is not None] == pytest.approx([4.0, 2.0, 3.0])  # measurement order, not sorted by E
    syms = [s for s, y in zip(main.marker.symbol, main.y, strict=True) if y is not None]
    assert syms == ["triangle-down", "triangle-up", "triangle-up"]  # the state comes from the scans' metadata
    ys = list(main.y)
    assert ys[1] is None  # the discharge point is not joined to the first charge point
    assert ys[2] is not None and ys[3] is not None  # the two charge points are
    db.close()


def test_two_phases_on_one_peak_are_flagged_in_the_figure(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    ids = [_add(svc, f"s{i}", [(28.46, 120.0)], i, 3.0 + i * 0.1) for i in range(2)]
    a, d = _ref(svc, "Phase A", 28.44), _ref(svc, "Phase D", 28.52)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [a, d], 1.0, "max")
    assert any("overlapped with Phase D" in n for n in out.notes)
    assert any("overlapped with Phase A" in n for n in out.notes)
    ta = _traces(out.figure, "Phase A")
    assert all(v is None for v in ta["main"].y)  # no area was assigned
    assert all(v < 0 for v in ta["ov"].y)  # the cross sits in the strip below 0, not at an area of 0
    db.close()


def test_a_reflection_outside_a_scans_range_is_marked_out_of_range_and_every_scan_has_a_marker(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    full = _add(svc, "full", [(47.30, 150.0)], 1, 3.0, "2026-03-01T10:00:00")
    short = _add(svc, "short", [], 2, 3.2, "2026-03-01T11:00:00", x_max=40.0)  # the scan stops before 47.3 deg
    full2 = _add(svc, "full2", [(47.30, 100.0)], 3, 3.4, "2026-03-01T12:00:00")
    ref = _ref(svc, "Phase A", 47.30)
    out = xr.figure_phase_evolution(svc, [full, short, full2], ProcessingParams(), [ref], 1.0, "max")
    t = _traces(out.figure, "Phase A")
    assert list(t["oor"].x) == pytest.approx([3.2]) and all(v < 0 for v in t["oor"].y)
    assert "outside the measured 2θ range" in t["oor"].text[0]
    assert len([v for v in t["main"].y if v is not None]) == 2  # the two scans that cover it
    assert any("outside the measured 2θ range" in n for n in out.notes)
    db.close()


def test_track_phases_picks_one_reflection_for_all_scans_and_reports_out_of_range_not_a_different_reflection() -> None:
    st_full = _stick("A", [28.44, 47.30], [30.0, 100.0])  # the strongest reflection is the one at 47.30
    x = np.arange(20.0, 40.0, 0.02)
    short_y = _counts(x, [], 3)  # a scan that stops at 40 deg: the reflection at 47.30 is out of range
    short = ScanInput(x, short_y - 50.0, short_y - 50.0, short_y, [_stick("A", [28.44], [30.0])])
    full = _scan_input([(28.44, 50.0), (47.30, 150.0)], 4, [st_full])
    sa = track_phases([full, short, full], ["A"])[0]
    assert sa.reflection == "47.30° {200}"  # the same reflection is followed in every scan
    assert [p.status for p in sa.points] == [DETECTED, OUT_OF_RANGE, DETECTED]


# --------------------------------------------------------------------- the figure: a fixture with every kind of point


def _fixture_lines():
    from kabal.ui import xrd_plots as xp

    nan = float("nan")
    # five scans. A: weak fit, detected, not detected, overlapped, out of range. B: detected, overlapped at the fourth scan
    a = xp.PhaseLine(
        "Phase A",
        "#1f77b4",
        "28.44° {100}",
        [0.02, 1.0, 0.0, nan, nan],
        [0.05, 0.1, 0.0, nan, nan],
        ["detected", "detected", "not_detected", "overlapped", "out_of_range"],
        ["", "", "", "Phase B", ""],
        [2.0, 100.0, 0.0, nan, nan],
        [5.0, 10.0, 0.0, nan, nan],
        ["", "", "", "", "reflection 28.44° is outside the measured 2θ range (20.0–25.0°)"],
    )
    b = xp.PhaseLine(
        "Phase B",
        "#d62728",
        "47.30° {200}",
        [0.5, 0.6, 0.7, nan, 0.4],
        [0.05, 0.05, 0.05, nan, 0.05],
        ["detected", "detected", "detected", "overlapped", "detected"],
        ["", "", "", "Phase A", ""],
        [50.0, 60.0, 70.0, nan, 40.0],
        [5.0, 5.0, 5.0, nan, 5.0],
        [""] * 5,
    )
    return [a, b]


def test_every_kind_of_point_is_drawn_for_every_scan_and_error_bars_stay_above_zero() -> None:
    from kabal.ui import xrd_plots as xp

    xs = [3.0, 3.2, 3.4, 3.6, 3.8]
    fig = xp.build_phase_evolution_figure(xs, "Potential (V)", _fixture_lines(), "Relative area", False, ["charge"] * 5)
    ta, tb = _traces(fig, "Phase A"), _traces(fig, "Phase B")
    main_x = [x for x, y in zip(ta["main"].x, ta["main"].y, strict=True) if y is not None]
    assert main_x == pytest.approx([3.0, 3.2]) and list(ta["nd"].x) == pytest.approx([3.4])
    assert list(ta["ov"].x) == pytest.approx([3.6]) and list(ta["oor"].x) == pytest.approx([3.8])
    assert list(ta["nd"].y) == [0.0] and ta["ov"].y[0] < 0 and ta["oor"].y[0] < ta["ov"].y[0]
    # weak fit: semi-transparent, error bar clipped at 0 (value 0.02, sigma 0.05), tooltip says why
    assert ta["main"].marker.opacity[0] == pytest.approx(0.4) and ta["main"].marker.opacity[1] == 1.0
    assert ta["main"].error_y.arrayminus[0] == pytest.approx(0.02) and ta["main"].error_y.array[0] == pytest.approx(
        0.05
    )
    assert "uncertainty ≥ value" in ta["main"].text[0] and "uncertainty ≥ value" not in ta["main"].text[1]
    # tooltip: the absolute fitted area with its uncertainty as well as the relative value
    assert "relative area 1 ± 0.1" in ta["main"].text[1] and "fitted area 100 ± 10 counts · °" in ta["main"].text[1]
    # B has a marker for every scan too (one overlapped)
    assert [x for x, y in zip(tb["main"].x, tb["main"].y, strict=True) if y is not None] == pytest.approx(
        [3.0, 3.2, 3.4, 3.8]
    )
    assert list(tb["ov"].x) == pytest.approx([3.6])
    keys = {t.name for t in fig.data if t.x == (None,)}
    expected = {
        "charge",
        "discharge",
        "state unknown",
        "weak fit (uncertainty ≥ value)",
        "not detected (hollow, at 0)",
        "overlapped (no area)",
        "out of range / no data",
    }
    assert expected <= keys  # the legend explains every marker
    assert fig.layout.yaxis.range[0] < 0 and min(fig.layout.yaxis.tickvals) == 0.0  # the axis only labels values from 0


def test_lines_join_only_neighbours_on_the_same_branch_and_never_run_through_a_gap() -> None:
    from kabal.ui import xrd_plots as xp

    xs = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    ln = xp.PhaseLine("P", "#000000", "", [0.5, 0.6, 0.7, 0.8, 0.9, 1.0], [0.01] * 6, ["detected"] * 6, [""] * 6)
    legs = ["charge", "charge", "discharge", "", "discharge", "discharge"]
    fig = xp.build_phase_evolution_figure(xs, "x", [ln], "y", False, legs)
    ys = list(_traces(fig, "P")["main"].y)
    # 0.5-0.6 joined (charge); 0.7 alone (its neighbour has an unknown state); 0.8 alone (unknown); 0.9-1.0 joined (discharge)
    assert ys == [0.5, 0.6, None, 0.7, None, 0.8, None, 0.9, 1.0, None]


def test_scan_states_map_to_branches_and_the_older_leg_key_still_counts() -> None:
    from kabal.core.xrd.evolution import STATES, leg_of_state, state_of

    assert STATES == ("charged", "discharged", "pristine", "unknown")
    assert [leg_of_state(s) for s in STATES] == ["charge", "discharge", "pristine", ""]
    assert state_of({"state": "charged"}) == "charged" and state_of({"state": "bogus"}) == "unknown"
    assert state_of(None) == "unknown" and state_of({}) == "unknown"
    assert state_of({"leg": "discharge"}) == "discharged" and state_of({"leg": "charge"}) == "charged"


def test_the_store_sets_the_state_of_several_scans_at_once_and_rejects_nonsense(tmp_path) -> None:
    from kabal.storage.xrd import XrdStoreError

    db, svc = _service(tmp_path)
    ids = [_add(svc, f"s{i}", [(28.44, 50.0)], i, 3.0, leg="charge" if i == 0 else None) for i in range(3)]
    assert svc.store.set_scan_state(ids[:2], "discharged") == 2
    assert [svc.store.require_scan(i).meta.get("state") for i in ids] == ["discharged", "discharged", None]
    assert "leg" not in svc.store.require_scan(ids[0]).meta  # the older key is replaced
    assert svc.store.set_scan_state(ids[:2], "discharged") == 0  # nothing to change
    assert svc.store.set_scan_state(ids, "unknown") == 2
    assert all("state" not in svc.store.require_scan(i).meta for i in ids)
    with pytest.raises(XrdStoreError, match="Unknown state"):
        svc.store.set_scan_state(ids, "half-charged")
    db.close()


def test_pristine_scans_are_squares_and_never_joined_by_a_line() -> None:
    from kabal.ui import xrd_plots as xp

    ln = xp.PhaseLine("P", "#000000", "", [0.5, 0.6, 0.7], [0.01] * 3, ["detected"] * 3, [""] * 3)
    fig = xp.build_phase_evolution_figure([1.0, 2.0, 3.0], "x", [ln], "y", False, ["pristine", "pristine", "charge"])
    main = _traces(fig, "P")["main"]
    assert [s for s, y in zip(main.marker.symbol, main.y, strict=True) if y is not None] == [
        "square",
        "square",
        "triangle-up",
    ]
    assert list(main.y) == [0.5, None, 0.6, None, 0.7, None]  # a start point is a marker, not a branch
