"""Phase 14f: XPS in Compare and the Dashboard, on synthetic files with known answers.

* "Align spectra": known offsets are aligned to zero; a spectrum without a peak in the window stays unshifted and is flagged;
  switching Align off gives back the calibrated traces;
* the overlay / stack across samples in reaction-path order, surface-only vs sputtered marked, the calibration-reference warning;
* the chemical-state shares by name across samples (bars, vs potential);
* the PlotSpec round trip, the Dashboard panel and the Compare view.
"""

from __future__ import annotations

import numpy as np
import pytest

import kabal.core.plotspec as ps
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.compare import align_shifts, normalise, peak_in_window, stack_offsets
from kabal.core.xps.fit import Component, FitModel
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.xps import XpsStore
from kabal.ui import xps_compare_render as xr
from kabal.ui.app import KabalApp
from tests.test_xps_profile import profile_bytes
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian


def _gauss(x: np.ndarray, c: float, h: float = 1000.0) -> np.ndarray:
    return 100.0 + gaussian(x, c, 1.0, h)


# ---------------------------------------------------------------------------------------------------------------- core


def test_align_shifts_bring_known_offsets_to_one_energy() -> None:
    x = np.linspace(155.0, 170.0, 301)
    centres = [161.5, 161.8, 161.1]
    spectra = [(x, _gauss(x, c)) for c in centres]
    res, target = align_shifts(spectra, (159.0, 164.0))
    assert target == pytest.approx(161.5, abs=0.02)  # the first sample's peak
    assert [r.shift_eV for r in res] == pytest.approx([0.0, -0.3, 0.4], abs=0.02)
    assert all(r.ok for r in res)
    res2, target2 = align_shifts(spectra, (159.0, 164.0), target_eV=162.0)
    assert target2 == 162.0 and [c + r.shift_eV for c, r in zip(centres, res2, strict=True)] == pytest.approx([162.0] * 3, abs=0.02)


def test_a_spectrum_without_a_peak_in_the_window_is_not_moved() -> None:
    x = np.linspace(155.0, 170.0, 301)
    flat = np.full(x.shape, 100.0) + 0.01 * x  # a rising flank, no maximum inside
    res, _t = align_shifts([(x, _gauss(x, 161.5)), (x, flat)], (159.0, 164.0))
    assert res[1].shift_eV == 0.0 and res[1].note == "no peak in window" and not res[1].ok
    assert peak_in_window(x, _gauss(x, 166.0), 159.0, 164.0) is None  # the maximum sits on the window edge


def test_normalise_and_stack() -> None:
    x = np.linspace(0.0, 10.0, 101)
    y = _gauss(x, 5.0) - 100.0
    assert normalise(x, y, "max")[0].max() == pytest.approx(1.0)
    yn, area = normalise(x, y, "area")
    assert np.trapezoid(yn, x) == pytest.approx(1.0, rel=1e-6) and area > 0
    assert normalise(x, y, "none")[1] == 1.0
    assert stack_offsets([2.0, 1.0, 4.0], 0.5) == [0.0, 2.0, 4.0]


# ---------------------------------------------------------------------------------------------------------------- samples


def _sample(store: XpsStore, name: str, s2p: float, c1s: float, state: str, pot: float | None) -> str:
    be_c, be_s = axis(296.0, -0.1, 201), axis(175.0, -0.1, 201)
    data = build_phi(
        [Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, c1s, 1.2, 2e4)),
         Region("S2p", 16, 175.0, -0.1, 500 + gaussian(be_s, s2p, 1.0, 6000) + gaussian(be_s, s2p + 1.18, 1.0, 3000))],
        position_name=name,
    )  # fmt: skip
    return store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B21", state=state, potential_V=pot).acq_id


@pytest.fixture()
def samples(app: KabalApp) -> tuple[XpsStore, list[str]]:  # noqa: F811
    store = XpsStore(app.catalog)
    ids = [
        _sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1),
        _sample(store, "B21_prist_01", 160.5, 282.0, "pristine", None),
        _sample(store, "B21_-013V_Dch_03", 160.2, 281.6, "discharged", -0.13),
    ]
    for i in ids:
        store.set_calibration(i, Calibration("c1s", reference_eV=284.8))
    return store, ids


def test_overlay_in_reaction_path_order_on_each_calibrated_axis(samples) -> None:
    store, ids = samples
    fig, notes = xr.figure_regions(store, {"samples": ids, "line": "S 2p", "show": "data", "normalise": "max"}, {}, stacked=False)
    names = [t.name for t in fig.data]
    assert [n.split(" · ")[0] for n in names] == ["B21_prist_01", "B21_-013V_Dch_03", "B21_21V_Ch_01"]  # pristine, discharge, charge
    assert not any("sputtered" in n for n in names)  # surface-only: solid lines, said in a note
    assert all(np.nanmax(t.y) == pytest.approx(1.0) for t in fig.data)
    # each on its own calibrated axis: prist S 2p 160.5 + (284.8 − 282.0) = 163.3 eV
    prist = fig.data[0]
    assert float(np.asarray(prist.x)[int(np.argmax(prist.y))]) == pytest.approx(163.3, abs=0.06)
    assert not any("different energy references" in (a.text or "") for a in fig.layout.annotations)
    assert notes == ["3 samples", "All spectra are surface-only (no sputtering)."]  # 2026-11-21: the count is a note (no title)


def test_align_spectra_is_reversible_and_shown_in_the_legend(samples) -> None:
    store, ids = samples
    base = {"samples": ids, "line": "S 2p", "show": "data", "normalise": "none"}
    off, _ = xr.figure_regions(store, base, {}, stacked=False)
    on, _ = xr.figure_regions(
        store, {**base, "align": {"mode": "peak", "window": [162.0, 164.5], "target": "first", "target_eV": None}}, {}, stacked=False
    )
    peaks = [float(np.asarray(t.x)[int(np.argmax(t.y))]) for t in on.data]
    assert max(peaks) - min(peaks) < 0.11  # every S 2p maximum on one energy (0.1 eV grid)
    assert all("align " in t.name for t in on.data) and "align +0.00 eV" in on.data[0].name
    assert any("Aligned on S 2p 162–164.5 eV" in (a.text or "") for a in on.layout.annotations)
    for a, b in zip(off.data, xr.figure_regions(store, base, {}, stacked=False)[0].data, strict=True):
        assert np.array_equal(np.asarray(a.x), np.asarray(b.x))  # Align off: the calibrated spectra again
    assert store.require(ids[0]).calibration.reference == "c1s"  # the calibration is untouched


def test_reference_warning_and_sputtered_mark(samples) -> None:
    store, ids = samples
    store.set_calibration(ids[0], Calibration())  # the charged sample: as measured
    data = profile_bytes(position="B21_05V_Dch_02")
    prof = store.add_acquisition(parse_phi_bytes(data, "p.pro"), data, batch="B21", state="discharged", potential_V=0.5).acq_id
    fig, notes = xr.figure_regions(store, {"samples": [*ids, prof], "line": "S 2p"}, {"offset": 0.3}, stacked=True)
    texts = " ".join(a.text or "" for a in fig.layout.annotations)
    assert "different energy references" in texts
    sput = [t for t in fig.data if "sputtered (cycle 0)" in t.name]
    assert len(sput) == 1 and sput[0].line.dash == "dash"
    assert any("dashed: a sputtered depth profile" in n for n in notes) and any("not calibrated" in n for n in notes)
    lifts = [float(np.nanmin(t.y)) for t in fig.data]
    assert lifts == sorted(lifts)  # stacked upwards in path order


def _named_fit(store: XpsStore, aid: str, a: float, b: float) -> None:
    key = next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")
    d = store.region_doublet(aid, key)
    comps = [Component("a", "S 2p #1", 160.0, 1.0, area=a).apply_doublet(d), Component("b", "S 2p #2", 162.0, 1.0, area=b).apply_doublet(d)]
    comps[0].state, comps[1].state = "Li2S", "PS4^3-"
    store.set_fit_model(store.require(aid).acq_id, key, FitModel(comps))
    store.run_fit(aid, key)


def test_shares_by_chemical_state_name_across_samples(samples) -> None:
    store, ids = samples
    _named_fit(store, ids[0], 6000.0, 3000.0)
    _named_fit(store, ids[2], 6000.0, 3000.0)
    fig, notes = xr.figure_shares(store, {"samples": ids, "line": "S 2p", "x_mode": "samples"}, {})
    assert {t.name for t in fig.data} == {"Li2S", "PS4^3-"} and all(t.type == "bar" for t in fig.data)
    li2s = next(t for t in fig.data if t.name == "Li2S")
    assert len(li2s.x) == 2 and all(0 < v <= 100 for v in li2s.y)
    # 2026-11-21: never silent: "N of M samples" and each skipped sample with why
    assert notes[0] == "2 of 3 samples" and "Skipped B21_prist_01: not fitted in its primary analysis (step ③)" in notes
    vs, _ = xr.figure_shares(store, {"samples": ids, "line": "S 2p", "x_mode": "potential"}, {})  # an older spec: Potential order
    li = next(t for t in vs.data if t.name == "Li2S")
    pots = {i: store.require(i).potential_V for i in ids}
    assert [pots[x] for x in li.x] == sorted(pots[x] for x in li.x) and vs.layout.xaxis.title.text == "Potential"


def test_spec_round_trip_and_dashboard_panel(samples, app: KabalApp) -> None:  # noqa: F811
    from kabal.ui import panel_render

    store, ids = samples
    spec = ps.PlotSpec(
        kind="xps_overlay", experiments=tuple(ps.ExperimentRef(i, store.require(i).name) for i in ids),
        analysis={"samples": ids, "line": "S 2p", "show": "data", "normalise": "max",
                  "align": {"mode": "peak", "window": [162.0, 164.5], "target": "first", "target_eV": None}},
        display={"show_grid": False},
    )  # fmt: skip
    back = ps.parse(ps.to_json(spec))
    assert back.ok and back.spec.analysis == {**spec.analysis, "snapshot": {}, "xps_analysis": "", "pass_energy": None} and back.spec.kind == "xps_overlay"  # no snapshot: follows the samples
    res = panel_render.render_spec(back.spec, app.catalog)
    assert res.figure is not None and len(res.figure.data) == 3 and res.title.startswith("XPS overlay · S 2p")
    assert "aligned" in res.subtitle
    store.delete_acquisition(ids[1])
    res2 = panel_render.render_spec(back.spec, app.catalog)
    assert len(res2.figure.data) == 2 and any("no longer exists" in n for n in res2.notes)


def test_the_compare_view_offers_xps(samples, app: KabalApp) -> None:  # noqa: F811
    from kabal.ui.xps_compare import XPS_BUTTON

    _store, ids = samples
    cv = app.compare_view
    cv.catalog = app.catalog
    assert XPS_BUTTON in cv._available_plot_buttons()
    cv._plot_buttons.value = XPS_BUTTON
    assert cv.active_one_plot_type == "XPS overlay" and cv._xps.box.visible
    x = cv._xps
    assert not x.samples.value and "No XPS sample ticked" in x.samples_note.object  # the samples are the Library ticks (2026-11-17)
    cv.set_selected_xps(ids)
    assert list(x.samples.value) == ids and x.line.value in ("S 2p", "C 1s")
    x.samples.value = ids
    x.norm.value = "Maximum = 1"
    fig = cv._one_plot_pane.object
    assert len(fig.data) == 3 and all(np.nanmax(t.y) == pytest.approx(1.0) for t in fig.data)
    x.align_lo.value, x.align_hi.value = "162", "164.5"
    x.align_on.value = True
    assert all("align " in t.name for t in cv._one_plot_pane.object.data if t.meta != "align-select-helper")
    spec = cv.to_plot_spec("xps_overlay")
    assert spec.kind == "xps_overlay" and spec.analysis["align"]["mode"] == "peak" and spec.analysis["normalise"] == "max"
    x.align_on.value = False
    notes = cv.apply_plot_spec(spec)
    assert notes == [] and x.align_on.value and x.norm.value == "Maximum = 1"
    cv._one_plot_selector.value = "XPS chemical states"
    assert cv.active_one_plot_type == "XPS chemical states" and x.shares_part.visible and not x._spectra_part.visible
    x.view.value = "Stacked"  # the view selector of the XPS controls
    assert cv.active_one_plot_type == "XPS stacked" and x.offset.visible
