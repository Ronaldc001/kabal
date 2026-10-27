"""Phase 11d: phase evolution maths (integrated area of a phase's strongest reflection)."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xrd.evolution import integrate_window, normalise_series, strongest_reflection
from kabal.core.xrd.phases import StickPattern


def _gauss(x: np.ndarray, c: float, area: float, sigma: float = 0.08) -> np.ndarray:
    return area * np.exp(-0.5 * ((x - c) / sigma) ** 2) / (sigma * np.sqrt(2 * np.pi))


def test_integrated_area_recovers_a_known_peak_on_a_sloping_background() -> None:
    x = np.arange(20.0, 40.0, 0.02)
    y = 50.0 + 3.0 * (x - 20.0) + _gauss(x, 28.4, 120.0)
    assert integrate_window(x, y, 28.4, 1.0) == pytest.approx(120.0, rel=0.02)  # the straight background under the window is removed


def test_window_outside_the_data_is_nan() -> None:
    x = np.arange(20.0, 30.0, 0.02)
    assert np.isnan(integrate_window(x, np.ones_like(x), 29.8, 1.0))
    assert np.isnan(integrate_window(x, np.ones_like(x), 15.0, 1.0))


def test_strongest_reflection_and_range() -> None:
    st = StickPattern("P", np.array([20.0, 28.4, 47.3]), np.array([4.4, 3.1, 1.9]), np.array([30.0, 100.0, 60.0]), ["100", "111", "220"], 1.54, "cif")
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
    with pytest.raises(ValueError, match="Unknown"):
        normalise_series([1.0], "bogus")


def test_phase_evolution_figure_follows_the_growth_of_a_phase_against_potential() -> None:
    """Synthetic series: a phase whose strongest reflection grows with the potential and another that stays constant."""
    import tempfile
    from pathlib import Path

    from kabal.core.xrd.model import ParsedScan, Wavelength
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd_service import XrdService
    from kabal.ui import xrd_render as xr

    with tempfile.TemporaryDirectory() as tmp:
        db = ProjectDatabase.create_new(Path(tmp) / "e.batdb")
        svc = XrdService(CatalogManager(db))
        cu = Wavelength.from_radiation("Cu", "file")
        x = np.arange(20.0, 60.0, 0.02)
        ids = []
        for i, e in enumerate((2.0, 3.0, 4.0)):
            y = 50.0 + _gauss(x, 28.4, 40.0 * (i + 1)) + _gauss(x, 47.3, 100.0)
            parsed = ParsedScan(name=f"s{i}", two_theta=x, intensity=y, wavelength=cu, format="ascii", source_filename=f"s{i}.xy", file_hash=f"ev{i}")
            ids.append(svc.store.add_scan(parsed, potential_V=e).scan_id)
        # two peak-list phases: d = 3.1356 A -> 28.44 deg (Cu Ka1) and d = 1.9201 A -> 47.30 deg
        a = svc.store.add_reference("Phase A", "peaklist", "d,I\n3.1356,100\n", "a.csv", "ha").ref_id
        b = svc.store.add_reference("Phase B", "peaklist", "d,I\n1.9201,100\n", "b.csv", "hb").ref_id
        out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [a, b], 1.0, "first")
        assert len(out.figure.data) == 2
        ya, yb = (list(t.y) for t in out.figure.data)
        assert ya == pytest.approx([1.0, 2.0, 3.0], rel=0.05)  # phase A grows 1 : 2 : 3
        assert yb == pytest.approx([1.0, 1.0, 1.0], rel=0.05)  # phase B does not change
        assert list(out.figure.data[0].x) == [2.0, 3.0, 4.0]
        assert out.figure.layout.yaxis.title.text == "Relative area (first scan = 1)"
        assert any("±0.5°" in n for n in out.notes)
        db.close()
