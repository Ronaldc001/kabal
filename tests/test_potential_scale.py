"""The potential scale toggle: XRD potential axes and the cycling voltage axis are shown vs the reference or vs Li+/Li, and say so."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
import pytest

from kabal.core.analysis.profiles import ProfileTraceData
from kabal.core.reference_electrode import SCALE_LI, SCALE_REFERENCE
from kabal.ui import potential_scale as pscale

CU_KA1 = 1.5406


@pytest.fixture(autouse=True)
def _reset_scale() -> Iterator[None]:
    pscale.set_scale(SCALE_REFERENCE)
    yield
    pscale.set_scale(SCALE_REFERENCE)


def test_the_scale_state_validates_and_defaults_to_the_reference() -> None:
    assert pscale.get_scale() == SCALE_REFERENCE
    pscale.set_scale(SCALE_LI)
    assert pscale.get_scale() == SCALE_LI
    with pytest.raises(ValueError, match="Unknown potential scale"):
        pscale.set_scale("bogus")


def _profile_trace(v: list[float]) -> ProfileTraceData:
    return ProfileTraceData(
        experiment_id="EXP-0001",
        display_name="a",
        cycle=1,
        half_cycle=1,
        direction="discharge",
        voltage_V=np.asarray(v, dtype=float),
        capacity_display=np.linspace(0.0, 1.0, len(v)),
        raw_max_capacity=1.0,
        raw_point_count=len(v),
        mode="nominal",
    )


def test_the_cycling_voltage_axis_names_the_scale_and_converts_li_in_to_lithium() -> None:
    from kabal.ui.plot_style import build_profile_figure

    volts = [-0.6, -0.3, 0.0, 0.5]
    fig = build_profile_figure([_profile_trace(volts)], reference_electrode="Li-In")
    assert fig.layout.yaxis.title.text == "Voltage (V vs Li-In)"
    assert list(fig.data[0].y) == pytest.approx(volts)
    pscale.set_scale(SCALE_LI)
    fig = build_profile_figure([_profile_trace(volts)], reference_electrode="Li-In")
    assert fig.layout.yaxis.title.text == "Voltage (V vs Li+/Li)"
    assert list(fig.data[0].y) == pytest.approx([v + 0.62 for v in volts])
    # an unknown reference is left as it is and still named; no reference: no scale to name
    fig = build_profile_figure([_profile_trace(volts)], reference_electrode="Ag/AgCl")
    assert fig.layout.yaxis.title.text == "Voltage (V vs Ag/AgCl)" and list(fig.data[0].y) == pytest.approx(volts)
    assert build_profile_figure([_profile_trace(volts)]).layout.yaxis.title.text == "Voltage (V)"


def test_the_dqdv_axis_converts_the_voltage_and_its_peaks() -> None:
    from dataclasses import dataclass

    from kabal.ui.plot_style import _apply_potential_scale

    @dataclass
    class Peak:
        voltage_V: float

    @dataclass
    class Trace:
        voltage_V: np.ndarray
        peaks: list[Peak]

    traces = [Trace(np.array([-0.5, 0.0]), [Peak(-0.2)])]
    same, label = _apply_potential_scale(traces, "Li-In")
    assert label == "Li-In" and same is traces  # vs reference: nothing is copied or shifted
    pscale.set_scale(SCALE_LI)
    moved, label = _apply_potential_scale(traces, "Li-In")
    assert label == "Li+/Li" and list(moved[0].voltage_V) == pytest.approx([0.12, 0.62])
    assert moved[0].peaks[0].voltage_V == pytest.approx(0.42)  # the peaks move with the curve
    assert list(traces[0].voltage_V) == pytest.approx([-0.5, 0.0])  # the input is untouched
    assert _apply_potential_scale(traces, "") == (traces, "")  # no common reference: no conversion, no scale named


def _service(tmp_path):
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.storage.xrd_service import XrdService

    db = ProjectDatabase.create_new(tmp_path / "ps.batdb")
    cat = CatalogManager(db)
    return db, cat, XrdService(cat)


def _scan(svc, name: str, e: float, seed: int, exp: str, when: str) -> str:
    from kabal.core.xrd.model import ParsedScan, Wavelength

    x = np.arange(20.0, 60.0, 0.02)
    y = np.random.default_rng(seed).poisson(50.0 + 300.0 * np.exp(-0.5 * ((x - 28.44) / 0.08) ** 2)).astype(float)
    parsed = ParsedScan(
        name=name, two_theta=x, intensity=y, wavelength=Wavelength.from_radiation("Cu", "file"), format="ascii",
        source_filename=f"{name}.xy", file_hash=f"ps{seed}{name}", acquired_at=when,
    )  # fmt: skip
    return svc.store.add_scan(parsed, potential_V=e, experiment_id=exp).scan_id


def test_xrd_potential_axes_follow_the_scale_and_the_batch_reference(tmp_path) -> None:
    from kabal.core.xrd.processing import ProcessingParams
    from kabal.ui import xrd_render as xr

    db, cat, svc = _service(tmp_path)
    cat.create_experiment(experiment_id="EXP-0001", name="a", batch="V2S3")
    cat.set_batch_reference_electrode("V2S3", "Li-In")  # the batch default, inherited by the experiment
    pots = [-0.4, -0.13, 0.3]
    ids = [_scan(svc, f"s{i}", e, i, "EXP-0001", f"2026-03-01T1{i}:00:00") for i, e in enumerate(pots)]
    ref = svc.store.add_reference("Si", "peaklist", "d,I\n3.1355,100\n", "si.csv", "hsi").ref_id

    def _x(fig_out):
        tr = next(t for t in fig_out.figure.data if t.name and t.name.startswith("Si") and t.mode == "lines+markers")
        return sorted(x for x in tr.x if x is not None), fig_out.figure.layout.xaxis.title.text

    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [ref], 1.0, "max")
    xs, title = _x(out)
    assert title == "Potential (V vs Li-In)" and xs == pytest.approx(
        sorted(pots)
    )  # inherited from the batch, named, not converted
    pscale.set_scale(SCALE_LI)
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [ref], 1.0, "max")
    xs, title = _x(out)
    assert title == "Potential (V vs Li+/Li)" and xs == pytest.approx(sorted(e + 0.62 for e in pots))
    # the heatmap and the track use the same scale and say so
    hm = xr.figure_heatmap(svc, ids, ProcessingParams())
    assert hm.figure.layout.yaxis.title.text == "Potential (V vs Li+/Li)"
    tk = xr.figure_peak_track(svc, ids, ProcessingParams(), 28.44)
    assert tk.figure.layout.xaxis4.title.text == "Potential (V vs Li+/Li)"
    # an experiment that states Li+/Li itself is not shifted; an unknown reference is left alone with a note
    cat.update_experiment("EXP-0001", reference_electrode="Ag/AgCl")
    out = xr.figure_phase_evolution(svc, ids, ProcessingParams(), [ref], 1.0, "max")
    xs, title = _x(out)
    assert title == "Potential (V vs Ag/AgCl)" and xs == pytest.approx(sorted(pots))
    assert any("not known" in n for n in out.notes)
    db.close()
