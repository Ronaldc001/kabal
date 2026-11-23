"""Phase 11b: Compare figures for XRD - cascade with reference sticks, ex-situ XRD at selected states of charge (profile alignment),
heatmap vs potential (required normalisation, visible note), and their dashboard round trip."""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardStore
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd_service import XrdService
from kabal.ui import xrd_render as xr
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
POTENTIALS = [3.0, 3.5, 4.0]


def _scan(name: str, pos: float, seed: int) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(pos, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y).astype(float)
    return ParsedScan(
        name=name,
        two_theta=x,
        intensity=counts,
        wavelength=CU,
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"h{seed}",
    )


@pytest.fixture
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "cmp.batdb")
    cat = CatalogManager(db)
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES ('cyc1', 'c', 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')"
    )
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.link_dataset_to_experiment("EXP-0001", "cyc1", sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    cat.store_timeseries(
        "cyc1",
        pd.DataFrame(
            {
                "time_s": t,
                "voltage_V": 3.0 + t / 7200.0,
                "current_A": 1e-3,
                "capacity_Ah": 1e-3 * t / 3600.0,
                "step_index": 1,
                "step_type": "cc_charge",
                "half_cycle": 1,
                "cycle": 1,
                "temperature_C": 25.0,
            }
        ),
    )
    svc = XrdService(cat)
    ids = []
    for i, (e, pos) in enumerate(zip(POTENTIALS, (28.40, 28.55, 28.70), strict=True)):
        s = svc.store.add_scan(_scan(f"scan{i + 1}", pos, i + 1), experiment_id="EXP-0001", potential_V=e)
        ids.append(s.scan_id)
    text = "d,I\n3.1356,100\n1.9201,55\n"
    ref = svc.store.add_reference(
        "Si list", "peaklist", text, "si.csv", hashlib.sha256(text.encode()).hexdigest()
    ).ref_id
    yield db, cat, svc, ids, ref
    db.close()


PROFILE = {"experiment_id": "EXP-0001", "cycle": 1, "direction": "charge"}


def test_cascade_draws_reference_sticks_below_the_patterns_in_the_phase_colour(project) -> None:
    _db, _cat, svc, ids, ref = project
    base = xr.figure_cascade(svc, ids, ProcessingParams(normalise="max"), "2theta")
    out = xr.figure_cascade(svc, ids, ProcessingParams(normalise="max"), "2theta", references=[ref])
    assert len(out.figure.data) == len(base.figure.data) + 1
    stick = out.figure.data[-1]
    assert stick.name == "Si list" and stick.line.color == xr.xp.REFERENCE_COLORS[0]
    ys = [v for v in stick.y if v is not None]
    pattern_floor = min(float(np.min(tr.y)) for tr in out.figure.data[:3])
    assert max(ys) < pattern_floor  # the whole band is under the lowest pattern
    assert any(
        a.text == "Si list" and a.xref == "x domain" and 0.0 <= a.x < 0.1 and a.xanchor == "left" for a in out.figure.layout.annotations
    )  # 1123e: the label is inside the frame, left-aligned above its sticks
    # a missing library entry is a note, not an error
    gone = xr.figure_cascade(svc, ids, ProcessingParams(), "2theta", references=["REF-gone"])
    assert any("no longer in the library" in n for n in gone.notes) and len(gone.figure.data) == 3


def test_state_of_charge_markers_sit_at_the_potential_of_each_scan_aligned_with_its_pattern(project) -> None:
    _db, _cat, svc, ids, _ref = project
    out = xr.figure_soc(svc, ids, ProcessingParams(normalise="max"), "2theta", None, PROFILE)
    fig = out.figure
    markers = next(t for t in fig.data if t.name == "scan potentials")
    assert list(markers.y) == pytest.approx(POTENTIALS)  # marker E equals scan E
    # each marker x is the capacity of the profile at that voltage: 1 mA for 2 h from 3 to 4 V = (E - 3 V) * 2 mAh in this synthetic charge
    assert list(markers.x) == pytest.approx([(e - 3.0) * 2.0 for e in POTENTIALS], abs=0.02)
    patterns = [t for t in fig.data if t.name in ("scan1", "scan2", "scan3")]
    assert len(patterns) == 3
    for tr, e in zip(patterns, POTENTIALS, strict=True):
        y = np.asarray(tr.y, dtype=float)
        assert np.percentile(y, 5) == pytest.approx(e, abs=0.03)  # the pattern's baseline is at the scan's potential
        assert y.max() > e + 0.05  # and it rises above it
    # the profile and the patterns share the vertical axis (volts)
    assert fig.layout.yaxis2.matches == "y" or fig.layout.yaxis.title.text == "Potential (V)"
    assert out.axis == "2theta" and not [n for n in out.notes if "overlap" in n]
    assert next(a.text for a in fig.layout.annotations).startswith("1 · scan1")


def test_state_of_charge_without_a_profile_and_with_missing_potentials(project) -> None:
    _db, _cat, svc, ids, _ref = project
    no_profile = xr.figure_soc(svc, ids, ProcessingParams(normalise="max"), "2theta", None, None)
    assert any("No voltage profile chosen" in n for n in no_profile.notes) and not any(
        t.name == "scan potentials" for t in no_profile.figure.data
    )
    svc.store.update_scan(ids[1], potential_V=None)
    out = xr.figure_soc(svc, ids, ProcessingParams(normalise="max"), "2theta", None, PROFILE)
    assert any("scan2: no potential" in n for n in out.notes)
    assert len(next(t for t in out.figure.data if t.name == "scan potentials").y) == 2
    wrong_cycle = xr.figure_soc(svc, ids, ProcessingParams(normalise="max"), "2theta", None, {**PROFILE, "cycle": 9})
    assert any("cycle 9" in n for n in wrong_cycle.notes)
    outside = xr.figure_soc(
        svc, ids, ProcessingParams(normalise="max"), "2theta", None, {**PROFILE, "direction": "discharge"}
    )
    assert any("no discharge data" in n for n in outside.notes)


def test_scans_with_nearly_equal_potentials_overlap_and_the_user_is_told(project) -> None:
    _db, _cat, svc, ids, _ref = project
    svc.store.update_scan(ids[1], potential_V=3.001)
    out = xr.figure_soc(svc, ids, ProcessingParams(normalise="max"), "2theta", None, PROFILE)
    assert any("overlap" in n for n in out.notes)


def test_heatmap_requires_a_normalisation_and_says_intensities_are_relative(project) -> None:
    _db, _cat, svc, ids, _ref = project
    out = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {"normalise": "area"})
    hm = out.figure.data[0]
    assert type(hm).__name__ == "Heatmap" and list(hm.y) == pytest.approx(POTENTIALS) and np.asarray(hm.z).shape[0] == 3
    assert any("Intensities are relative" in n for n in out.notes)
    assert any(
        "Intensities are relative" in a.text for a in out.figure.layout.annotations
    )  # visible in the figure itself
    assert "relative intensity" in hm.colorbar.title.text
    # rows are normalised to equal area (to within the sqrt colour transform): compare the linear one
    lin = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {"normalise": "area"}, color_scale="linear")
    z = np.asarray(lin.figure.data[0].z)
    grid = np.asarray(lin.figure.data[0].x)
    np.testing.assert_allclose(np.trapezoid(z, grid, axis=1), 1.0, rtol=1e-6)
    # an invalid method is reported, never silently replaced
    bad = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {"normalise": "none"})
    assert bad.figure.data == () and any("Choose how to normalise" in n for n in bad.notes)
    pk = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {"normalise": "peak", "ref_two_theta": 47.3})
    assert any("47.3" in n for n in pk.notes)


def test_heatmap_leaves_out_scans_without_potential(project) -> None:
    _db, _cat, svc, ids, _ref = project
    svc.store.update_scan(ids[0], potential_V=None)
    out = xr.figure_heatmap(svc, ids, ProcessingParams(), None, {"normalise": "max"})
    assert list(out.figure.data[0].y) == pytest.approx(POTENTIALS[1:]) and any(
        "scan1: no potential" in n for n in out.notes
    )


def test_dashboard_round_trip_of_the_new_kinds(project) -> None:
    _db, cat, svc, ids, ref = project
    store = DashboardStore(cat)
    d = store.create_dashboard("XRD vs SOC")
    soc = xr.make_spec(
        svc, "xrd_soc", ids, ProcessingParams(normalise="max"), {"references": [ref]}, {"profile": PROFILE}
    )
    heat = xr.make_spec(
        svc,
        "xrd_heatmap",
        ids,
        ProcessingParams(),
        {"color_scale": "linear"},
        {"heatmap": {"normalise": "peak", "ref_two_theta": 47.3, "range": None}},
    )
    casc = xr.make_spec(svc, "xrd_cascade", ids, ProcessingParams(normalise="max"), {"references": [ref]})
    for spec in (soc, heat, casc):
        store.add_panel(d.dashboard_id, spec, w=2, h=1)
    panels = store.list_panels(d.dashboard_id)
    assert [p.kind for p in panels] == ["xrd_soc", "xrd_heatmap", "xrd_cascade"]
    loaded = panels[0].load_spec().spec
    assert loaded is not None and loaded.analysis["profile"] == PROFILE and loaded.display["references"] == [ref]
    from kabal.ui.panel_render import render_spec

    def render_panel(p, catalog):
        return render_spec(p.load_spec().spec, catalog)

    for p in panels:
        res = render_panel(p, cat)
        assert res.figure is not None and not res.message, (p.kind, res.message)
    assert any("Intensities are relative" in n for n in render_panel(panels[1], cat).notes)
    assert any(t.name == "scan potentials" for t in render_panel(panels[0], cat).figure.data)
    with pytest.raises(ValueError, match="cannot be saved"):
        xr.make_spec(svc, "xrd_heatmap", ids, ProcessingParams(), {}, {"heatmap": {"normalise": "none"}})


# ---------------------------------------------------------------------------------------------------- Phase 11c: per-scan processing


def test_scan_selection_uses_the_panel_then_the_stored_then_the_fallback_processing(project) -> None:
    _db, _cat, svc, ids, _ref = project
    stored = ProcessingParams(baseline="snip", snip_iterations=33)
    svc.store.set_processing(ids[0], stored)
    fallback = ProcessingParams(baseline="poly")
    panel = {ids[1]: xr.processing_to_dict(ProcessingParams(baseline="arpls"))}
    live = xr.scan_selection(svc, ids, None, fallback, [ids[2]], "scan", from_stored=True)
    assert (
        live[ids[0]] == stored and live[ids[1]] == ProcessingParams() and live[ids[2]] == ProcessingParams()
    )  # raw: as measured
    old = xr.scan_selection(
        svc, ids, None, fallback, None, "scan"
    )  # a spec made before Phase 11c: one setting for every scan
    assert all(v == fallback for v in old.values())
    cap = xr.scan_selection(svc, ids, panel, fallback, None, "scan")
    assert cap[ids[1]].baseline == "arpls" and cap[ids[0]] == fallback
    normed = xr.scan_selection(svc, ids, panel, fallback, [ids[2]], "max")
    assert all(v.normalise == "max" for v in normed.values()) and normed[ids[1]].baseline == "arpls"


def test_difference_of_a_scan_with_itself_is_zero_and_of_a_shifted_one_is_the_shift(project) -> None:
    _db, _cat, svc, ids, _ref = project
    out = xr.figure_diff(
        svc,
        [ids[0], ids[1]],
        {ids[0]: ProcessingParams(), ids[1]: ProcessingParams()},
        ids[0],
        "2theta",
        None,
        None,
        False,
    )
    # one stacked pair per scan: the reference and the scan overlaid on top, their difference below
    assert [t.name for t in out.figure.data] == ["scan1", "scan2", "scan2 − scan1"]
    y = np.asarray(out.figure.data[2].y, dtype=float)
    assert (
        np.isfinite(y).all() and np.abs(y).max() > 0.01
    )  # two different patterns do differ (put on one scale: relative units)
    # the reference itself is never drawn; a scan against itself (listed twice) leaves nothing to draw
    only = xr.figure_diff(svc, [ids[0]], ProcessingParams(), ids[0])
    assert "at least one scan besides" in only.notes[0]
    none = xr.figure_diff(svc, [ids[0], ids[1]], ProcessingParams(), None)
    assert "Choose the reference scan" in none.notes[0]
    # same data on both sides: exactly zero
    svc.store.add_scan(
        _scan("scan1b", 28.40, 1), experiment_id="EXP-0001", potential_V=3.1
    )  # same seed and position as scan1
    twin = next(s.scan_id for s in svc.store.list_scans() if s.name == "scan1b")
    z = xr.figure_diff(svc, [ids[0], twin], ProcessingParams(), ids[0])
    assert np.allclose(np.asarray(z.figure.data[2].y, dtype=float), 0.0)


def test_difference_aligns_a_shifted_scan_warns_about_a_different_sample_and_smooths(project) -> None:
    _db, _cat, svc, ids, _ref = project
    # scan1 (28.40) and scan3 (28.70) differ by a peak shift: aligned, the main peak no longer leaves a derivative-shaped residual
    plain = xr.figure_diff(
        svc, [ids[0], ids[2]], ProcessingParams(normalise="max"), ids[0], "2theta", None, None, False
    )
    aligned = xr.figure_diff(
        svc, [ids[0], ids[2]], ProcessingParams(normalise="max"), ids[0], "2theta", None, None, False, True, 0
    )
    d_plain, d_aligned = (np.nanmax(np.abs(np.asarray(o.figure.data[2].y, dtype=float))) for o in (plain, aligned))
    assert d_aligned < 0.6 * d_plain
    assert any("Δ2θ = " in (a.text or "") for a in aligned.figure.layout.annotations)  # the shift is part of the label
    assert not any("Δ2θ" in (a.text or "") for a in plain.figure.layout.annotations)
    labels = [a for a in aligned.figure.layout.annotations if "Δ2θ" in (a.text or "")]
    assert labels and all(
        a.font.size == 12 and "<sub>" not in a.text for a in labels
    )  # normal annotation size, not subscript
    assert not any("different samples" in n for n in plain.notes)  # the scans share an experiment
    # a scan of another experiment is a different sample
    svc.store.add_scan(_scan("other", 28.40, 9), potential_V=3.1)
    other = next(s.scan_id for s in svc.store.list_scans() if s.name == "other")
    warn = xr.figure_diff(svc, [ids[0], other], ProcessingParams(normalise="max"), ids[0])
    assert any("different samples" in n for n in warn.notes)
    # smoothing touches the difference only
    smooth = xr.figure_diff(
        svc, [ids[0], ids[1]], ProcessingParams(normalise="max"), ids[0], "2theta", None, None, False, False, 21
    )
    raw = xr.figure_diff(svc, [ids[0], ids[1]], ProcessingParams(normalise="max"), ids[0])
    assert np.nanstd(np.diff(np.asarray(smooth.figure.data[2].y, dtype=float))) < np.nanstd(
        np.diff(np.asarray(raw.figure.data[2].y, dtype=float))
    )
    assert list(smooth.figure.data[1].y) == list(raw.figure.data[1].y)
    # layout: per scan an overlay row and a difference row with the zero line, the difference rows share one symmetric scale
    assert len(raw.figure.layout.shapes) >= 1 and any(s.y0 == 0 and s.y1 == 0 for s in raw.figure.layout.shapes)
    lo, hi = raw.figure.layout.yaxis2.range
    assert lo == pytest.approx(-hi)


def test_the_heatmap_rows_follow_the_potential_not_the_order_of_the_scans(project) -> None:
    _db, _cat, svc, ids, _ref = project
    out = xr.figure_heatmap(svc, list(reversed(ids)), ProcessingParams(), None, {"normalise": "area"})
    assert list(out.figure.data[0].y) == pytest.approx(sorted(POTENTIALS))


def test_reflection_tracking_is_joined_in_the_order_of_the_potential(project) -> None:
    _db, _cat, svc, ids, _ref = project
    out = xr.figure_peak_track(
        svc, list(reversed(ids)), ProcessingParams(baseline="snip"), 28.55, 1.0, 0.3, 2, "potential"
    )
    assert list(out.figure.data[0].x) == pytest.approx(sorted(POTENTIALS))
    assert [t.name for t in out.figure.data][:2] == ["Position 2θ (°)", "d (Å)"] and len(
        out.figure.data
    ) == 4  # position, d, FWHM, area


def test_a_comparison_spec_keeps_the_processing_of_each_scan_and_validates_the_map(project) -> None:
    _db, _cat, svc, ids, _ref = project
    sel = {ids[0]: ProcessingParams(baseline="snip"), ids[1]: ProcessingParams(), ids[2]: ProcessingParams()}
    spec = xr.make_spec(
        svc, "xrd_cascade", ids, ProcessingParams(), {"normalise": "max"},
        {"raw_scans": [ids[2]], "scan_processing": {k: xr.processing_to_dict(v) for k, v in sel.items()}},
    )  # fmt: skip
    assert spec.analysis["raw_scans"] == [ids[2]] and spec.analysis["scan_processing"][ids[0]]["baseline"] == "snip"
    import kabal.core.plotspec as ps

    again = ps.parse(ps.to_json(spec))
    assert again.ok and again.spec is not None and again.spec.analysis == spec.analysis
    bad = ps.to_dict(spec)
    bad["analysis"]["scan_processing"][ids[0]]["baseline"] = "nonsense"
    result = ps.parse(__import__("json").dumps(bad))
    assert any("baseline" in i.path and i.level == "error" for i in result.issues)
    # the subtitle says each scan keeps its processing
    assert "each scan as processed" in xr.auto_subtitle(spec) and "1 raw" in xr.auto_subtitle(spec)


def test_vs_state_of_charge_honours_the_sticks_pattern_toggle_of_a_measured_reference(project) -> None:
    _db, _cat, svc, ids, _ref = project
    measured = "scan:" + ids[0]
    sel = {i: ProcessingParams(normalise="max") for i in ids}
    sticks = xr.figure_soc(svc, ids, sel, "2theta", None, PROFILE, [measured], False, "sticks")
    pattern = xr.figure_soc(svc, ids, sel, "2theta", None, PROFILE, [measured], False, "pattern")
    # 1123e: the reference is named by the scan's display name ("measured pattern" is in the hover), its traces carry kabal_ref
    refs = lambda o: [t for t in o.figure.data if isinstance(t.meta, dict) and t.meta.get("kabal_ref")]
    assert [t.name for t in refs(sticks)] == ["scan1"] and [t.name for t in refs(pattern)] == ["scan1"]
    stick_trace, pattern_trace = refs(sticks)[0], refs(pattern)[0]
    assert len(pattern_trace.x) > 10 * len(stick_trace.x)  # a whole scaled pattern, not a handful of reflections
    assert "scan1.xy" in pattern_trace.hovertemplate and "<b>scan1</b>" in pattern_trace.hovertemplate  # 1123i: compact hover
    assert any((a.text or "") == "scan1" and str(a.name).startswith("kabal-phase-label") for a in pattern.figure.layout.annotations)
    assert not any("(measured)" in (t.name or "") for t in [*sticks.figure.data, *pattern.figure.data])


def test_a_measured_reference_follows_the_data_version_chosen_for_that_scan(project) -> None:
    _db, _cat, svc, ids, _ref = project
    measured = "scan:" + ids[0]
    raw_sel = {i: ProcessingParams() for i in ids}  # the counts as measured
    proc_sel = {i: ProcessingParams(baseline="snip", smooth=True, normalise="max") for i in ids}
    assert xr.ref_params(svc, measured, raw_sel) == ProcessingParams()
    assert xr.ref_params(svc, measured, proc_sel).baseline == "snip"
    assert xr.ref_params(svc, measured, ProcessingParams()) is None and xr.ref_params(svc, measured, None) is None
    assert xr.ref_params(svc, "some-library-id", proc_sel) is None
