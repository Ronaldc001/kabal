"""Phase 11d (redesigned in the consolidation run): phase evolution from FITTED peaks - present / absent / overlapped phases on synthetic scans."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.evolution import (
    DETECTED,
    NO_DATA,
    NOT_DETECTED,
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


def _add(svc, name: str, peaks: list[tuple[float, float]], seed: int, e: float, when: str | None = None) -> str:
    from kabal.core.xrd.model import ParsedScan, Wavelength

    x = np.arange(20.0, 60.0, 0.02)
    parsed = ParsedScan(
        name=name,
        two_theta=x,
        intensity=_counts(x, peaks, seed),
        wavelength=Wavelength.from_radiation("Cu", "file"),
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"ev{seed}{name}",
        acquired_at=when,
    )
    return svc.store.add_scan(parsed, potential_V=e).scan_id


def _ref(svc, name: str, tt: float) -> str:
    from kabal.core.xrd.geometry import two_theta_to_d

    return svc.store.add_reference(
        name, "peaklist", f"d,I\n{float(two_theta_to_d(tt, CU_KA1)):.5f},100\n", f"{name}.csv", f"h{name}"
    ).ref_id


def test_the_phase_evolution_figure_has_error_bars_hollow_zeros_and_no_negative_values(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    ids = [_add(svc, f"s{i}", [(28.44, 40.0 * (i + 1)), (47.30, 100.0)], i, e) for i, e in enumerate((2.0, 3.0, 4.0))]
    a, b, c = _ref(svc, "Phase A", 28.44), _ref(svc, "Phase B", 47.30), _ref(svc, "Phase C", 40.0)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [a, b, c], 1.0, "max")
    named = {t.name.split(" · ")[0]: t for t in out.figure.data if t.name and t.name.startswith("Phase")}
    assert list(named) == ["Phase A", "Phase B", "Phase C"]
    ya = list(named["Phase A"].y)
    assert ya == pytest.approx([1 / 3, 2 / 3, 1.0], rel=0.1) and list(named["Phase A"].x) == pytest.approx(
        [2.0, 3.0, 4.0]
    )
    assert max(ya) == pytest.approx(1.0)  # normalised to the largest positive area
    assert list(named["Phase C"].y) == [0.0, 0.0, 0.0]  # absent: hollow markers at 0
    assert all(s.endswith("-open") for s in named["Phase C"].marker.symbol) and not any(
        s.endswith("-open") for s in named["Phase A"].marker.symbol
    )
    assert min(v for t in named.values() for v in t.y if v is not None) >= 0.0
    assert (
        all(e > 0 for e in named["Phase A"].error_y.array)
        and out.figure.layout.yaxis.title.text == "Relative area (largest of each phase = 1)"
    )
    assert any("Hollow = not detected" in n for n in out.notes)
    db.close()


def test_the_phase_evolution_joins_the_points_in_the_order_of_measurement_and_marks_the_legs(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    s0 = _add(svc, "s0", [(28.44, 120.0)], 1, 4.0, "2026-03-01T10:00:00")
    s1 = _add(svc, "s1", [(28.44, 80.0)], 2, 2.0, "2026-03-01T11:00:00")
    s2 = _add(svc, "s2", [(28.44, 40.0)], 3, 3.0, "2026-03-01T12:00:00")
    a = _ref(svc, "Phase A", 28.44)
    out = xr.figure_phase_evolution(
        svc, [s2, s0, s1], ProcessingParams(), [a], 1.0, "max"
    )  # chosen in another order than measured
    tr = next(t for t in out.figure.data if t.name and t.name.startswith("Phase A"))
    assert list(tr.x) == pytest.approx([4.0, 2.0, 3.0])  # measurement order, not sorted by E
    assert list(tr.marker.symbol) == ["triangle-down", "triangle-up", "triangle-up"]  # discharge, charge, charge
    db.close()


def test_two_phases_on_one_peak_are_flagged_in_the_figure(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, svc = _service(tmp_path)
    ids = [_add(svc, f"s{i}", [(28.46, 120.0)], i, 3.0 + i * 0.1) for i in range(2)]
    a, d = _ref(svc, "Phase A", 28.44), _ref(svc, "Phase D", 28.52)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [a, d], 1.0, "max")
    assert any("overlapped with Phase D" in n for n in out.notes) and any(
        "overlapped with Phase A" in n for n in out.notes
    )
    line_a = next(t for t in out.figure.data if t.name and t.name.startswith("Phase A") and t.mode == "lines+markers")
    assert all(v is None for v in line_a.y)  # no area was assigned
    db.close()


def test_a_measured_reference_uses_the_chosen_data_version_and_the_peak_settings_of_the_peaks_tab(tmp_path) -> None:
    from kabal.core.xrd.model import ParsedScan, Wavelength
    from kabal.core.xrd.processing import ProcessingParams

    db, svc = _service(tmp_path)
    x = np.arange(20.0, 60.0, 0.02)
    y = _counts(x, [(28.44, 200.0), (33.0, 1.5)], 5)  # a strong peak and a bump at noise level
    sid = svc.store.add_scan(
        ParsedScan(
            name="ref",
            two_theta=x,
            intensity=y,
            wavelength=Wavelength.from_radiation("Cu", "file"),
            format="ascii",
            source_filename="r.xy",
            file_hash="mr",
        ),
        potential_V=3.0,
    ).scan_id
    assert (
        len(svc.measured_peaks(sid).d) == 1
    )  # the Peaks tab defaults (2 % prominence, counting test): the bump is not a reference reflection
    assert len(svc.measured_peaks(sid, ProcessingParams()).d) >= 1  # the counts as measured
    assert svc.reference("scan:" + sid, ProcessingParams(baseline="snip")) is not svc.reference(
        "scan:" + sid
    )  # a data version of its own
    db.close()
