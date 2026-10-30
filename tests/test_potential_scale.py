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
    same, label, note = _apply_potential_scale(traces, "Li-In")
    assert label == "Li-In" and same is traces and not note  # vs reference: nothing is copied or shifted
    pscale.set_scale(SCALE_LI)
    moved, label, note = _apply_potential_scale(traces, "Li-In")
    assert label == "Li+/Li" and list(moved[0].voltage_V) == pytest.approx([0.12, 0.62])
    assert moved[0].peaks[0].voltage_V == pytest.approx(0.42)  # the peaks move with the curve
    assert list(traces[0].voltage_V) == pytest.approx([-0.5, 0.0])  # the input is untouched
    none, label, note = _apply_potential_scale(traces, "")  # no reference stated: no conversion, no scale named, a note says why
    assert none is traces and label == "" and "none stated" in note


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


# ---------------------------------------------------------------------------------- per-plot override, mixed references, specs


def _trace_of(exp: str, v: list[float]) -> ProfileTraceData:
    t = _profile_trace(v)
    t.experiment_id = exp
    return t


def test_the_override_beats_the_project_default_and_is_undone_after_the_block() -> None:
    assert pscale.get_default() == SCALE_REFERENCE
    with pscale.override(SCALE_LI):
        assert pscale.get_scale() == SCALE_LI and pscale.get_default() == SCALE_REFERENCE
        with pscale.override(None):  # None keeps what is in force... as the default
            assert pscale.get_scale() == SCALE_REFERENCE
        assert pscale.get_scale() == SCALE_LI
    assert pscale.get_scale() == SCALE_REFERENCE
    with pytest.raises(ValueError), pscale.override("bogus"):
        pass


def test_a_worker_thread_started_inside_run_busy_keeps_the_override() -> None:
    import contextvars
    import threading

    seen: list[str] = []
    with pscale.override(SCALE_LI):
        ctx = contextvars.copy_context()  # what run_busy does for its worker
        t = threading.Thread(target=lambda: ctx.run(lambda: seen.append(pscale.get_scale())))
        t.start()
        t.join()
    assert seen == [SCALE_LI]


def test_mixed_references_are_converted_each_with_its_own_offset_against_lithium() -> None:
    from kabal.ui.plot_style import build_profile_figure

    refs = {"A": "Li-In", "B": "Li+/Li"}
    traces = [_trace_of("A", [0.0, 0.5]), _trace_of("B", [3.0, 3.5])]
    fig = build_profile_figure(traces, reference_electrode="", experiment_references=refs)
    assert fig.layout.yaxis.title.text == "Voltage (V vs mixed references)"  # against the references: different ones
    with pscale.override(SCALE_LI):
        fig = build_profile_figure(traces, reference_electrode="", experiment_references=refs)
    assert fig.layout.yaxis.title.text == "Voltage (V vs Li+/Li)"
    ys = sorted((list(t.y) for t in fig.data if t.y is not None and len(t.y) == 2), key=lambda y: y[0])
    assert ys[0] == pytest.approx([0.62, 1.12]) and ys[1] == pytest.approx([3.0, 3.5])  # Li-In shifted, Li+/Li kept
    assert not [a for a in fig.layout.annotations if "Shown vs reference" in (a.text or "")]


def test_an_unknown_reference_among_the_experiments_keeps_the_reference_scale_and_says_so() -> None:
    from kabal.ui.plot_style import build_profile_figure

    refs = {"A": "Li-In", "B": "Ag/AgCl"}  # Ag/AgCl has no known offset
    traces = [_trace_of("A", [0.0, 0.5]), _trace_of("B", [0.1, 0.4])]
    with pscale.override(SCALE_LI):
        fig = build_profile_figure(traces, reference_electrode="", experiment_references=refs)
    assert fig.layout.yaxis.title.text == "Voltage (V vs mixed references)"
    notes = [a.text for a in fig.layout.annotations if "Shown vs reference" in (a.text or "")]
    assert len(notes) == 1 and "Ag/AgCl" in notes[0]
    ys = sorted((list(t.y) for t in fig.data if t.y is not None and len(t.y) == 2), key=lambda y: y[0])
    assert ys[0] == pytest.approx([0.0, 0.5]) and ys[1] == pytest.approx([0.1, 0.4])  # nothing converted


def test_a_panel_renders_on_the_scale_stored_in_its_spec_whatever_the_project_default(tmp_path) -> None:
    from dataclasses import replace

    import pandas as pd

    from kabal.core import plotspec as ps
    from kabal.storage.catalog import CatalogManager
    from kabal.storage.database import ProjectDatabase
    from kabal.ui import figure_cache, panel_render

    figure_cache.clear()
    db = ProjectDatabase.create_new(tmp_path / "p.batdb")
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-1", name="a", batch="B1", reference_electrode="Li-In")
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES ('d1', 'd1', 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')"
    )
    cat.link_dataset_to_experiment("EXP-1", "d1", sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    cat.store_timeseries("d1", pd.DataFrame({"time_s": t, "voltage_V": -0.5 + t / 7200.0, "current_A": 1e-3,
        "capacity_Ah": 1e-3 * t / 3600.0, "step_index": 1, "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}))  # fmt: skip
    base = ps.default_spec("profile", ["EXP-1"])
    ref = panel_render.render_spec(replace(base, potential_scale="reference"), cat)
    li = panel_render.render_spec(replace(base, potential_scale="li"), cat)
    assert ref.figure is not None and li.figure is not None
    assert ref.figure.layout.yaxis.title.text == "Voltage (V vs Li-In)"
    assert li.figure.layout.yaxis.title.text == "Voltage (V vs Li+/Li)"
    curve = lambda fig: next(np.asarray(t.y, dtype=float) for t in fig.data if t.y is not None and len(t.y) > 5)
    assert float(np.min(curve(li.figure))) == pytest.approx(float(np.min(curve(ref.figure))) + 0.62)
    pscale.set_default(SCALE_LI)  # the project default does not change a saved panel
    again = panel_render.render_spec(replace(base, potential_scale="reference"), cat)
    assert again.figure.layout.yaxis.title.text == "Voltage (V vs Li-In)"
    assert "Potential scale: vs Li+/Li" in panel_render.spec_recipe_html(replace(base, potential_scale="li"))  # the ⓘ says so
    assert "Potential scale" not in panel_render.spec_recipe_html(ps.default_spec("retention", ["EXP-1"]))
    db.close()
