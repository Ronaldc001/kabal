"""Phase 11.6-11.9: shared figure functions of the XRD views and the dashboard renderer (no browser)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core import plotspec as ps
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from kabal.ui import panel_render
from kabal.ui import xrd_render as xr
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
MO = Wavelength.from_radiation("Mo", "file")


def _scan(name: str, pos: float, stamp: str | None, seed: int = 0, wl: Wavelength | None = CU) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(name=name, two_theta=x, intensity=counts, wavelength=wl if wl is not None else Wavelength(), format="ascii",
                      source_filename=f"{name}.xy", file_hash=f"h{seed}", acquired_at=stamp)  # fmt: skip


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "r.batdb")
    cat = CatalogManager(db)
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES ('cyc1', 'c', 'c.mpr', 'cycling', ?, 'user', '2026-01-01', '2026-01-01')",
        ['{"acquisition_started_on": "09/22/2026 17:36:55.466"}'],
    )
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A")
    cat.link_dataset_to_experiment("EXP-0001", "cyc1", sequence_order=1)
    t = np.arange(0, 10801, 60.0)
    cat.store_timeseries("cyc1", pd.DataFrame({"time_s": t, "voltage_V": 2.0 + t / 10800.0, "current_A": 1e-3, "step_index": 1,
                                               "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}))  # fmt: skip
    svc = XrdService(cat)
    ids = []
    for i, pos in enumerate([28.40, 28.50, 28.60, 28.70]):
        stamp = f"2026-09-22T{17 + (40 + i * 20) // 60}:{(40 + i * 20) % 60:02d}:00"
        s = svc.store.add_scan(
            _scan(f"s{i}", pos, stamp, seed=i), batch="B21", scan_type="operando", experiment_id="EXP-0001"
        )
        ids.append(s.scan_id)
    yield db, cat, svc, ids
    db.close()


def test_pattern_figure_axis_peaks_and_notes(project) -> None:
    _db, _cat, svc, ids = project
    out = xr.figure_pattern(
        svc, ids[0], ProcessingParams(), "d", [20.0, 40.0], show_peaks=True, peak_prominence=0.05, peak_min_distance=0.3
    )
    assert out.axis == "d" and [round(p.two_theta, 1) for p in out.peaks] == [28.4, 47.3]
    names = [t.name for t in out.figure.data]
    assert names.count("peaks") == 1
    # the window is in 2θ whatever the axis: [20, 40] degrees -> d from about 4.44 to 2.25 Å
    assert out.figure.layout.xaxis.range[0] == pytest.approx(1.540598 / (2 * np.sin(np.radians(10.0))))


def test_scan_without_a_wavelength_gets_a_message_for_d_and_works_in_2theta(project) -> None:
    _db, _cat, svc, _ids = project
    s = svc.store.add_scan(_scan("nowl", 28.4, None, seed=9, wl=Wavelength()))
    msg = xr.figure_pattern(svc, s.scan_id, ProcessingParams(), "d")
    assert msg.figure.layout.annotations[0].text.startswith("The d axis needs the X-ray wavelength") and msg.notes
    ok = xr.figure_pattern(svc, s.scan_id, ProcessingParams(), "2theta", references=["REF-none"])
    assert ok.figure.data and any("wavelength" in n for n in ok.notes)  # references need λ: noted, pattern still drawn
    k = xr.figure_pattern(svc, s.scan_id, ProcessingParams(strip_ka2=True))
    assert "Kα2" in k.notes[0]  # the calculation that needs λ is refused with a message, not an exception


def test_reference_sticks_come_from_the_library(project) -> None:
    _db, _cat, svc, ids = project
    ref = svc.store.add_reference("Si list", "peaklist", "d,I\n3.1356,100\n1.9201,55\n")
    out = xr.figure_pattern(svc, ids[0], ProcessingParams(), references=[ref.ref_id])
    assert "Si list" in [t.name for t in out.figure.data]
    gone = xr.figure_pattern(svc, ids[0], ProcessingParams(), references=["REF-gone"])
    assert any("could not be drawn" in n for n in gone.notes) and gone.figure.data


def test_baseline_figure_and_peak_fits(project) -> None:
    _db, _cat, svc, ids = project
    cands = {"poly": ProcessingParams(baseline="poly"), "snip": ProcessingParams(baseline="snip")}
    out = xr.figure_baseline(svc, ids[0], ProcessingParams(baseline="arpls"), cands, window=[20, 40])
    assert len(out.figure.data) == 1 + 2 + 2
    found, fits = xr.fit_scan_peaks(svc, ids[0], ProcessingParams(baseline="snip"), 0.05, 0.3, 1.5, "window")
    assert len(found) == 2 and len(fits) == 2 and all(f.converged for f in fits)
    assert fits[0].position == pytest.approx(28.4, abs=0.02) and fits[0].area == pytest.approx(400.0, rel=0.1)
    fig = xr.figure_peaks(svc, ids[0], ProcessingParams(baseline="snip"), 0.05, 0.3, 1.5, "window")
    assert [t.name for t in fig.figure.data].count("fit") == 2 and len(fig.fits) == 2


def test_compare_forces_d_for_mixed_wavelengths_and_leaves_out_unknown_ones(project) -> None:
    _db, _cat, svc, ids = project
    mo = svc.store.add_scan(_scan("mo", 12.9, None, seed=7, wl=MO))
    nowl = svc.store.add_scan(_scan("nowl", 28.4, None, seed=8, wl=Wavelength()))
    same = xr.figure_compare(svc, ids[:2], ProcessingParams())
    assert same.axis == "2theta" and len(same.figure.data) == 2 and not same.notes
    mixed = xr.figure_compare(svc, [ids[0], mo.scan_id], ProcessingParams())
    assert (
        mixed.axis == "d"
        and mixed.figure.layout.xaxis.title.text == "d (Å)"
        and any("different" in n for n in mixed.notes)
    )
    partial = xr.figure_compare(svc, [ids[0], nowl.scan_id], ProcessingParams())
    assert len(partial.figure.data) == 1 and any("Left out" in n for n in partial.notes)
    none = xr.figure_cascade(svc, [], ProcessingParams())
    assert none.figure.layout.annotations[0].text == "Choose at least one scan."
    cas = xr.figure_cascade(svc, ids, ProcessingParams(normalise="max"), offset=0.5)
    assert (
        len(cas.figure.data) == 4
        and len(cas.figure.layout.annotations) == 4
        and cas.figure.layout.yaxis.title.text.endswith("offset")
    )


def test_operando_figure_potentials_voltage_profile_and_index_fallback(project) -> None:
    _db, _cat, svc, ids = project
    out = xr.figure_operando(svc, ids, ProcessingParams(baseline="snip"), window=[22, 34])
    kinds = [type(t).__name__ for t in out.figure.data]
    assert kinds == ["Heatmap", "Scatter", "Scatter"]  # heatmap, cell voltage, scan potentials
    assert out.figure.layout.yaxis.title.text == "Time (h)"
    ys = list(out.figure.data[0].y)
    assert ys[0] == 0.0 and ys[-1] == pytest.approx(1.0)  # 20 min steps, 3 intervals
    scan_markers = out.figure.data[2]
    assert (
        len(scan_markers.x) == 4
        and all(isinstance(v, float) for v in scan_markers.x)
        and any("interpolated" in n for n in out.notes)
    )
    # first scan at 17:40, experiment started 17:36:55 -> 3 min into the cycling: 2.0 + 185 s / 10800 s
    assert scan_markers.x[0] == pytest.approx(2.0 + 185.0 / 10800.0, abs=2e-3)
    idx = xr.figure_operando(svc, ids, ProcessingParams(), y_mode="index", show_voltage=True)
    assert idx.figure.layout.yaxis.title.text == "Scan index"
    one = xr.figure_operando(svc, ids[:1], ProcessingParams())
    assert "at least two" in one.notes[0]
    mo = svc.store.add_scan(_scan("mo", 12.9, None, seed=7, wl=MO))
    mixed = xr.figure_operando(svc, [ids[0], mo.scan_id], ProcessingParams())
    assert "same wavelength" in mixed.notes[0]


def test_peak_track_figure_x_modes(project) -> None:
    _db, _cat, svc, ids = project
    pot = xr.figure_peak_track(svc, ids, ProcessingParams(), 28.4, x_mode="potential")
    assert len(pot.figure.data) == 4 and pot.figure.layout.xaxis4.title.text == "Potential (V)"
    assert list(pot.figure.data[0].x) == sorted(pot.figure.data[0].x)
    np.testing.assert_allclose(pot.figure.data[0].y, [28.40, 28.50, 28.60, 28.70], atol=0.03)
    t = xr.figure_peak_track(svc, ids, ProcessingParams(), 28.4, x_mode="time")
    assert t.figure.layout.xaxis4.title.text == "Time (h)"
    free = [svc.store.add_scan(_scan(f"f{i}", 28.4 + 0.1 * i, None, seed=20 + i)).scan_id for i in range(2)]
    nopot = xr.figure_peak_track(svc, free, ProcessingParams(), 28.4, x_mode="potential")
    assert "None of the scans has a potential" in nopot.notes[0]


def test_specs_round_trip_and_render_like_the_view(project) -> None:
    _db, cat, svc, ids = project
    prm = ProcessingParams(baseline="snip", normalise="max")
    disp = {"axis": "d", "window": [20.0, 40.0], "show_peaks": True, "peak_prominence": 0.05, "show_grid": True}
    spec = xr.make_spec(svc, "xrd_pattern", ids[:1], prm, disp)
    assert (
        spec.display["axis"] == "d"
        and spec.analysis["processing"]["baseline"] == "snip"
        and spec.experiments[0].name == "s0"
    )
    assert "XRD-0001" in spec.provenance["experiments"] and spec.provenance["xrd_processing_version"]
    again = ps.parse(ps.to_json(spec)).spec
    assert again is not None and ps.to_dict(again) == ps.to_dict(spec)
    res = panel_render.render_spec(spec, cat)
    assert (
        res.figure is not None
        and res.title == "XRD pattern · s0"
        and "d · window 20–40°" in res.subtitle
        and not res.badges
    )
    view = xr.figure_pattern(svc, ids[0], prm, "d", [20.0, 40.0], show_peaks=True, peak_prominence=0.05, show_grid=True)
    assert [t.name for t in res.figure.data] == [t.name for t in view.figure.data]
    np.testing.assert_array_equal(res.figure.data[0].y, view.figure.data[0].y)  # the panel draws what the view draws
    for kind, extra in {
        "xrd_compare": None, "xrd_cascade": None, "xrd_operando": None,
        "xrd_peak_track": {"tracking": {"center": 28.4, "window_deg": 1.0, "gate_deg": 0.3, "max_gap": 2}},
    }.items():  # fmt: skip
        s = xr.make_spec(svc, kind, ids, ProcessingParams(), {}, extra)
        r = panel_render.render_spec(s, cat)
        assert r.figure is not None and r.message is None and r.title.startswith(xr.KIND_LABELS[kind]), kind
    with pytest.raises(ValueError, match="at least one scan"):
        xr.make_spec(svc, "xrd_compare", [], ProcessingParams(), {})
    with pytest.raises(ValueError, match="not an XRD"):
        xr.make_spec(svc, "profile", ids, ProcessingParams(), {})


def test_panel_badges_after_a_wavelength_change_and_when_scans_are_deleted(project) -> None:
    _db, cat, svc, ids = project
    spec = xr.make_spec(svc, "xrd_compare", ids[:2], ProcessingParams(), {})
    assert panel_render.render_spec(spec, cat).badges == []
    svc.store.set_wavelength([ids[0]], Wavelength.from_radiation("Mo"))
    badges = panel_render.render_spec(spec, cat).badges
    assert [b.code for b in badges] == ["metadata_changed"]
    svc.store.delete_scan(ids[1])
    r = panel_render.render_spec(spec, cat)
    assert any("no longer exists" in n for n in r.notes) and r.figure is not None
    svc.store.delete_scan(ids[0])
    gone = panel_render.render_spec(spec, cat)
    assert gone.figure is None and gone.message == "The scans of this plot no longer exist."


def test_xrd_panels_live_in_a_dashboard(project) -> None:
    _db, cat, svc, ids = project
    store = DashboardStore(cat)
    d = store.create_dashboard("XRD")
    store.add_panel(d.dashboard_id, xr.make_spec(svc, "xrd_operando", ids, ProcessingParams(), {}), w=2, h=2)
    rec = store.list_panels(d.dashboard_id)[0]
    assert rec.kind == "xrd_operando"
    res = panel_render.render_record(rec.spec_json, cat, title=rec.title)
    assert res.figure is not None and res.title.startswith("XRD operando")
