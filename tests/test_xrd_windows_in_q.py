"""2026-11-18: the reference window and the peak windows are stored in Q (Å⁻¹), so they mean the same reflection for every radiation.
Each scan converts them with its own wavelength; the controls show and accept them in 2θ, Q or d; an old 2θ setting is migrated."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.xrd.geometry import q_to_two_theta, two_theta_to_q, window_from_q, window_to_q
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.windows import PeakWindow, parse_windows, windows_from_q, windows_text, windows_to_q
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.storage.xrd_service import XrdService
from kabal.ui import xrd_render as xr
from tests.xrd_fixtures import synthetic_pattern

CU = 1.5406
MO = 0.7093


def test_a_window_survives_the_trip_through_q_in_every_axis() -> None:
    for axis, lo, hi in (("2theta", 28.0, 29.2), ("Q", 1.9, 2.1), ("d", 3.0, 3.2)):
        q = window_to_q(lo, hi, axis, CU)
        back = window_from_q(q[0], q[1], axis, CU)
        assert back == pytest.approx((lo, hi), abs=1e-9)
    # d runs the other way: the Q window is still from < to
    q = window_to_q(3.0, 3.2, "d", CU)
    assert q[0] < q[1] and q == pytest.approx((2 * np.pi / 3.2, 2 * np.pi / 3.0))
    # the same Q window is a different 2θ window for Cu and Mo, and the same reflection
    qw = window_to_q(28.0, 29.2, "2theta", CU)
    mo = window_from_q(qw[0], qw[1], "2theta", MO)
    assert mo is not None and mo[0] < 14.0 and two_theta_to_q(mo[0], MO) == pytest.approx(qw[0])
    assert window_from_q(*qw, "2theta", 0.1) is not None and window_from_q(30.0, 31.0, "2theta", CU) is None  # beyond 180° 2θ
    with pytest.raises(ValueError):
        window_to_q(0.0, 1.0, "d", CU)


def test_peak_windows_round_trip_as_text_and_keep_their_names() -> None:
    typed = parse_windows("LPSCl (220): 29.5-30.5\nV2S3: 15.0-16.0")
    stored = windows_to_q(typed, "2theta", CU)
    assert [w.name for w in stored] == ["LPSCl (220)", "V2S3"] and all(w.hi > w.lo for w in stored)
    assert windows_text(windows_from_q(stored, "2theta", CU)) == "LPSCl (220): 29.5–30.5\nV2S3: 15–16"
    in_d = windows_from_q(stored, "d", CU)
    assert in_d[0].lo < in_d[0].hi and in_d[0].lo < 2.98 < in_d[0].hi


def _two_radiation_project(path: Path) -> tuple[ProjectDatabase, XrdStore]:
    db = ProjectDatabase.create_new(path)
    store = XrdStore(CatalogManager(db))
    q0 = float(two_theta_to_q(28.4, CU))
    for name, lam, sc in (("cu", CU, 1.0), ("mo", MO, 2.0)):
        centre = float(q_to_two_theta(q0, lam))
        x, y, _ = synthetic_pattern([(centre, 0.12, 0.5, 400.0 * sc)], (100.0, -0.5, 0.0), 5.0, 40.0, 0.02)
        store.add_scan(
            ParsedScan(name=name, two_theta=x, intensity=np.asarray(y, dtype=float), wavelength=Wavelength(ka1=lam, ka2=lam, ratio=0.5, source="user"),
                       format="ascii", source_filename=f"{name}.xy", file_hash=name),
            experiment_id=None, potential_V=3.0 if name == "cu" else 3.5, batch="B1",
        )  # fmt: skip
    return db, store


def test_each_scan_converts_the_reference_window_with_its_own_wavelength(tmp_path: Path) -> None:
    db, store = _two_radiation_project(tmp_path / "q.batdb")
    try:
        scans = {s.name: s for s in store.list_scans()}
        q = window_to_q(27.4, 29.4, "2theta", CU)
        cu_w, mo_w = xr.window_for_scan(scans["cu"], q), xr.window_for_scan(scans["mo"], q)
        assert cu_w == pytest.approx((27.4, 29.4), abs=1e-6) and mo_w is not None and mo_w[1] < 15.0
        # the normalisation: both scans hold the same reflection (the Mo one is twice as strong), so the factors differ by 2 and
        # each pattern is divided by the area measured in ITS window
        svc = XrdService(store.catalog)
        ids = [scans["cu"].scan_id, scans["mo"].scan_id]
        sel = xr.scan_selection(svc, ids, None, xr.ProcessingParams(), None, "ref_area", from_stored=True, norm_window_q=q)
        assert sel[ids[0]].norm_window == pytest.approx(cu_w) and sel[ids[1]].norm_window == pytest.approx(mo_w)
        series = svc.series(ids, sel)
        heights = [float(np.nanmax(p.pattern.final)) for p in series]
        assert heights[0] == pytest.approx(heights[1], rel=0.35)  # each divided by its own peak area: the same scale
    finally:
        db.close()


def test_an_old_2theta_setting_is_migrated_to_q_once(tmp_path: Path) -> None:
    db, store = _two_radiation_project(tmp_path / "m.batdb")
    try:
        store._set_meta("xrd_reference_window", "[28.0, 29.2]")
        store._set_meta("xrd_peak_windows", "Main: 28–29.2")
        lam = store._default_wavelength_A()
        assert lam == pytest.approx(CU)  # the first scan with a wavelength
        q = store.reference_window_q()
        assert q == pytest.approx(window_to_q(28.0, 29.2, "2theta", lam), abs=1e-6)
        assert store._meta("xrd_reference_window") is None and store._meta("xrd_peak_windows") is None
        assert windows_text(windows_from_q(parse_windows(store.peak_windows_q_text()), "2theta", lam)) == "Main: 28–29.2"
        assert store.reference_window_q() == q  # idempotent
        store.set_reference_window_q(None, None)
        assert store.reference_window_q() is None
    finally:
        db.close()


def test_a_legacy_2theta_window_track_spec_still_renders(tmp_path: Path) -> None:
    db, store = _two_radiation_project(tmp_path / "l.batdb")
    try:
        svc = XrdService(store.catalog)
        ids = [s.scan_id for s in store.list_scans()]
        legacy = xr.figure_window_track(svc, ids, xr.ProcessingParams(), [PeakWindow("Main", 27.4, 29.4)], None, False, "index", False, "2theta", legacy_2theta=True)
        assert legacy.figure.data and legacy.notes
        q = window_to_q(27.4, 29.4, "2theta", CU)
        new = xr.figure_window_track(svc, ids, xr.ProcessingParams(), [PeakWindow("Main", *q)], None, False, "index", False, "Q")
        assert new.figure.data
        # in Q both scans find the same reflection (mixed radiation), so the fitted centres agree
        centres = [np.asarray(t.y, dtype=float) for t in new.figure.data if t.yaxis == "y2"]
        assert centres and np.nanmax(np.abs(centres[0][0] - centres[0][1])) < 0.05
    finally:
        db.close()
