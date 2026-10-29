"""Phase 11.3 / 11.8 / 11.10: processed-pattern cache, potential at a scan, operando series and tracking, CSV exports."""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.peaks import fit_peaks
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")


def _scan(
    name: str, pos: float, stamp: str | None, seed: int = 0, peak: bool = True, wl: Wavelength | None = CU
) -> ParsedScan:
    peaks = [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)] if peak else [(47.3, 0.15, 0.5, 250.0)]
    x, y, _ = synthetic_pattern(peaks, (100.0, -0.5, 0.0), 20.0, 60.0, 0.02)
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(
        name=name, two_theta=x, intensity=counts, wavelength=wl or Wavelength(), format="ascii", source_filename=f"{name}.xy",
        file_hash=f"hash{seed}", acquired_at=stamp,
    )  # fmt: skip


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "svc.batdb")
    cat = CatalogManager(db)
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES ('cyc1', 'c', 'c.mpr', 'cycling', ?, 'user', '2026-01-01', '2026-01-01')",
        ['{"acquisition_started_on": "09/22/2026 17:36:55.466"}'],
    )
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A")
    cat.link_dataset_to_experiment("EXP-0001", "cyc1", sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    cat.store_timeseries(
        "cyc1",
        pd.DataFrame(
            {
                "time_s": t,
                "voltage_V": 3.0 + t / 7200.0,
                "current_A": 1e-3,
                "step_index": 1,
                "step_type": "cc_charge",
                "half_cycle": 1,
                "cycle": 1,
                "temperature_C": 25.0,
            }
        ),
    )
    yield db, cat, XrdService(cat)
    db.close()


def test_processed_pattern_is_cached_and_follows_the_parameters(project) -> None:
    _db, _cat, svc = project
    s = svc.store.add_scan(_scan("a", 28.4, None))
    p1 = svc.pattern(s.scan_id)
    assert svc.pattern(s.scan_id) is p1  # same parameters: cache hit
    svc.store.set_processing(s.scan_id, ProcessingParams(baseline="snip"))
    p2 = svc.pattern(s.scan_id)
    assert p2 is not p1 and p2.baseline is not None and p1.baseline is None
    explicit = svc.pattern(s.scan_id, ProcessingParams(normalise="max"))
    assert explicit.final.max() == pytest.approx(1.0)


def test_holder_background_uses_the_other_scan_and_a_deleted_holder_is_reported(project) -> None:
    _db, _cat, svc = project
    holder = svc.store.add_scan(_scan("holder", 28.4, None, seed=5, peak=False))
    s = svc.store.add_scan(_scan("sample", 28.4, None, seed=6))
    prm = ProcessingParams(background_scan_id=holder.scan_id, background_scale=1.0)
    res = svc.pattern(s.scan_id, prm)
    htt, hy, _ = svc.store.get_points(holder.scan_id)
    np.testing.assert_allclose(res.after_background, res.raw - np.interp(res.two_theta, htt, hy))
    svc.store.delete_scan(holder.scan_id)
    with pytest.raises(Exception, match="no longer exists"):
        svc.pattern(s.scan_id, prm)


def test_potential_stored_cycling_interpolated_and_the_reasons_it_is_missing(project) -> None:
    _db, _cat, svc = project
    st = svc.store
    a = st.add_scan(_scan("a", 28.4, "2026-09-22T18:36:55"), experiment_id="EXP-0001", scan_type="operando")
    info = svc.potential(a)
    # 1 h after the start: the synthetic voltage is 3.0 + t / 7200 = 3.5 V
    assert info.source == "cycling" and info.flagged and info.value_V == pytest.approx(3.5, abs=1e-3)
    assert "interpolated" in info.note and "clocks" in info.note
    u = st.update_scan(a.scan_id, potential_V=3.2, reference_electrode="Li/Li+")
    stored = svc.potential(u)
    assert stored.source == "stored" and stored.value_V == 3.2 and not stored.flagged and "Li/Li+" in stored.note
    before = st.add_scan(_scan("b", 28.4, "2026-09-22T10:00:00", seed=1), experiment_id="EXP-0001")
    assert "before the cycling data" in svc.potential(before).note and svc.potential(before).value_V is None
    after = st.add_scan(_scan("c", 28.4, "2026-09-23T10:00:00", seed=2), experiment_id="EXP-0001")
    assert "after the cycling data" in svc.potential(after).note
    free = st.add_scan(_scan("d", 28.4, "2026-09-22T18:00:00", seed=3))
    assert svc.potential(free).source == "none" and "no linked experiment" in svc.potential(free).note
    nostamp = st.add_scan(_scan("e", 28.4, None, seed=4), experiment_id="EXP-0001")
    assert "no timestamp" in svc.potential(nostamp).note


def test_operando_grid_and_tracking_of_a_moving_reflection(project) -> None:
    _db, _cat, svc = project
    positions = [28.40, 28.45, 28.52, 28.60, 28.68, 28.74]
    ids = []
    for i, p in enumerate(positions):
        stamp = f"2026-09-22T{17 + (40 + i * 10) // 60}:{(40 + i * 10) % 60:02d}:00"
        ids.append(svc.store.add_scan(_scan(f"s{i}", p, stamp, seed=10 + i), scan_type="operando").scan_id)
    grid, mat, series = svc.operando_grid(ids)
    assert mat.shape == (6, grid.size) and grid[0] == pytest.approx(20.0) and len(series) == 6
    assert series[0].time_s == 0.0 and series[-1].time_s == pytest.approx(50 * 60.0)
    res, _ = svc.track(ids, center=28.4)
    assert res.n_found == 6 and res.status == ["ok"] * 6
    np.testing.assert_allclose(res.position, positions, atol=0.02)
    d = 1.540598 / (2 * np.sin(np.radians(res.position) / 2))
    np.testing.assert_allclose(res.d, d, rtol=1e-9)
    assert np.all(res.area > 0) and np.nanmedian(res.fwhm) == pytest.approx(0.12, rel=0.15)


def test_tracking_reports_a_missing_reflection_and_respects_the_gate(project) -> None:
    _db, _cat, svc = project
    ids = [
        svc.store.add_scan(_scan("a", 28.4, None, seed=1)).scan_id,
        svc.store.add_scan(_scan("gone", 28.4, None, seed=2, peak=False)).scan_id,
        svc.store.add_scan(_scan("back", 28.42, None, seed=3)).scan_id,
    ]
    res, _ = svc.track(ids, center=28.4, window_deg=1.0, gate_deg=0.3, max_gap=2)
    assert res.status[0] == "ok" and res.status[1] != "ok" and np.isnan(res.position[1])
    assert res.status[2] == "ok" and res.position[2] == pytest.approx(28.42, abs=0.03)
    far = svc.store.add_scan(_scan("far", 29.5, None, seed=4)).scan_id  # moved 1.1 deg: outside the gate
    res2, _ = svc.track([ids[0], far], center=28.4, gate_deg=0.3)
    assert res2.status[1] != "ok" and np.isnan(res2.position[1])


def test_pattern_export_header_has_everything_and_data_round_trips(project) -> None:
    _db, _cat, svc = project
    s = svc.store.add_scan(
        _scan("exp", 28.4, "2026-09-22T17:40:00"), batch="B21", sample_name="V2S3", experiment_id="EXP-0001"
    )
    prm = ProcessingParams(baseline="poly", poly_order=2, smooth=True, smooth_window=9, normalise="max")
    svc.store.set_processing(s.scan_id, prm)
    text = svc.export_pattern_csv(s.scan_id)
    joined = "\n".join(ln for ln in text.splitlines() if ln.startswith("# "))
    assert s.file_hash in joined and "wavelength_Ka1_A: 1.540598" in joined and "wavelength_source: file" in joined
    assert (
        "baseline: polynomial order 2" in joined
        and "Savitzky-Golay window 9" in joined
        and "normalisation: max" in joined
    )
    assert "scan_id: XRD-0001" in joined and "batch: B21" in joined and "parser version" in joined
    assert prm.to_json() in joined
    df = pd.read_csv(io.StringIO(text), comment="#")
    res = svc.pattern(s.scan_id)
    np.testing.assert_allclose(df["final"], res.final, rtol=1e-8)
    np.testing.assert_allclose(df["two_theta_deg"], res.two_theta, rtol=1e-8)
    assert {"d_A", "Q_invA", "raw", "baseline", "corrected", "smoothed"} <= set(df.columns)


def test_export_without_wavelength_has_no_d_or_q_columns(project) -> None:
    _db, _cat, svc = project
    s = svc.store.add_scan(_scan("nowl", 28.4, None, wl=Wavelength()))
    text = svc.export_pattern_csv(s.scan_id)
    assert "radiation: unknown" in text
    df = pd.read_csv(io.StringIO(text), comment="#")
    assert "d_A" not in df.columns and "Q_invA" not in df.columns


def test_peak_table_export(project) -> None:
    _db, _cat, svc = project
    s = svc.store.add_scan(_scan("pk", 28.4, None))
    tt, y, _ = svc.store.get_points(s.scan_id)
    fits = fit_peaks(tt, y, [28.4, 47.3], window_deg=1.5, sigma=np.sqrt(np.maximum(y, 1)))
    text = svc.export_peaks_csv(s.scan_id, fits, "window 1.5 deg, mode window")
    assert "peak_fit: window 1.5 deg" in text and s.file_hash in text
    df = pd.read_csv(io.StringIO(text), comment="#")
    want = 1.540598 / (2 * np.sin(np.radians(df["position_2theta"].iloc[0] / 2)))
    assert len(df) == 2 and df["d_A"].iloc[0] == pytest.approx(want)


def test_large_patterns_are_decimated_for_display_but_calculations_and_exports_use_every_point(project) -> None:
    from kabal.ui import xrd_render as xr

    _db, _cat, svc = project
    x, y, _ = synthetic_pattern(
        [(28.4, 0.1, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 10.0, 90.0, 0.0016
    )  # 50 001 points
    counts = np.random.default_rng(5).poisson(y).astype(float)
    big = ParsedScan(
        name="big",
        two_theta=x,
        intensity=counts,
        wavelength=CU,
        format="ascii",
        source_filename="big.xy",
        file_hash="hbig",
    )
    s = svc.store.add_scan(big)
    assert s.n_points == x.size > 40000
    out = xr.figure_pattern(svc, s.scan_id, ProcessingParams(), show_peaks=True, peak_prominence=0.05)
    assert len(out.figure.data[0].x) <= 6000  # display: min/max per bin
    assert max(out.figure.data[0].y) == pytest.approx(counts.max())  # the strongest point survives the decimation
    assert [round(p.two_theta, 1) for p in out.peaks] == [28.4, 47.3]  # detection ran on every point
    text = svc.export_pattern_csv(s.scan_id)
    df = pd.read_csv(io.StringIO(text), comment="#")
    assert len(df) == x.size  # the export has every point
    fits = xr.fit_scan_peaks(svc, s.scan_id, ProcessingParams(baseline="snip"), 0.05, 0.3, 1.0, "window")[1]
    assert fits[0].n_points > 600  # the fit window holds hundreds of the full-resolution points
