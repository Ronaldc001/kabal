"""XPS Compare, 2026-11-17: the Align window defaults to the dominant peaks and is order-agnostic; "Calibrate all ticked samples" sets
real stored calibrations from a preset or C 1s, previews them, skips samples without the line and can be undone per sample."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.calibrate_many import c1s_source, preset_source
from kabal.core.xps.calibration import Calibration
from kabal.core.xps.compare import align_shifts, default_window, dominant_peak
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from tests.test_xps_compare import _gauss, _sample
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian


def test_dominant_peak_and_default_window_cover_all_spectra() -> None:
    x = np.linspace(155.0, 175.0, 401)
    spectra = [(x, _gauss(x, c)) for c in (161.0, 163.2, 160.4)]
    assert dominant_peak(x, spectra[0][1]) == pytest.approx(161.0, abs=0.02)
    lo, hi = default_window(spectra)
    assert lo == pytest.approx(160.4 - 2.0, abs=0.03) and hi == pytest.approx(163.2 + 2.0, abs=0.03)
    # every spectrum has its peak inside the default window
    res, _t = align_shifts(spectra, (lo, hi))
    assert all(r.ok for r in res)
    assert default_window([(x, np.linspace(0.0, 1.0, x.size))]) is None  # a ramp has no peak


def test_the_align_window_is_order_agnostic() -> None:
    x = np.linspace(155.0, 170.0, 301)
    spectra = [(x, _gauss(x, 161.5)), (x, _gauss(x, 161.8))]
    a, _ = align_shifts(spectra, (159.0, 164.0))
    b, _ = align_shifts(spectra, (164.0, 159.0))
    assert [r.shift_eV for r in a] == [r.shift_eV for r in b] and all(r.ok for r in b)


@pytest.fixture()
def project(app: KabalApp):  # noqa: F811
    store = XpsStore(app.catalog)
    ids = [
        _sample(store, "B21_21V_Ch_01", 161.0, 282.5, "charged", 2.1),
        _sample(store, "B21_prist_01", 160.5, 282.0, "pristine", None),
    ]
    be_c = axis(296.0, -0.1, 201)
    data = build_phi([Region("C1s", 6, 296.0, -0.1, 1000 + gaussian(be_c, 282.0, 1.2, 2e4))], position_name="B21_noS")
    only_c = store.add_acquisition(parse_phi_bytes(data, "noS.spe"), data, batch="B21", state="charged", potential_V=2.0).acq_id
    return store, ids, only_c


def test_plan_measures_each_peak_and_skips_samples_without_the_line(project) -> None:
    store, ids, only_c = project
    store.save_preset("S 2p3/2 (test)", "S 2p", 161.6, "typed for this test")
    preset = store.list_presets()[0]
    rows = store.plan_calibration([*ids, only_c], preset_source(preset))
    by_name = {r.name: r for r in rows}
    assert by_name["B21_21V_Ch_01"].ok and by_name["B21_21V_Ch_01"].measured_eV == pytest.approx(161.0, abs=0.05)
    assert by_name["B21_21V_Ch_01"].shift_eV == pytest.approx(161.6 - by_name["B21_21V_Ch_01"].measured_eV)
    assert by_name["B21_prist_01"].shift_eV == pytest.approx(161.6 - 160.5, abs=0.05)
    assert not by_name["B21_noS"].ok and "no S 2p region" in by_name["B21_noS"].reason
    assert all(store.require(i).calibration.reference == "none" for i in ids)  # a plan stores nothing
    done = store.apply_calibration_plan(rows)
    assert sorted(done) == sorted(ids)  # the skipped sample is untouched
    cal = store.require(ids[0]).calibration
    assert cal.reference == "preset" and cal.preset_line == "S 2p" and cal.reference_eV == 161.6
    assert store.require(only_c).calibration.reference == "none"
    # the stored calibration moves the sample's S 2p peak onto the reference (the real thing, used by every later step)
    assert store.region_calibration(ids[0], store.sample_regions(ids[0])[0].key).ok


def test_c1s_source_and_undo_per_sample(project) -> None:
    store, ids, only_c = project
    rows = store.plan_calibration([*ids, only_c], c1s_source(284.8))
    assert all(r.ok for r in rows) and rows[0].shift_eV == pytest.approx(284.8 - 282.5, abs=0.05)
    store.apply_calibration_plan(rows)
    assert store.require(ids[0]).calibration == Calibration("c1s", reference_eV=284.8)
    assert store.previous_calibration(ids[0]) == Calibration()  # it had none
    store.undo_calibration(ids[0])
    assert store.require(ids[0]).calibration.reference == "none"
    assert store.require(ids[1]).calibration.reference == "c1s"  # the other sample keeps its calibration
    store.undo_calibration(ids[0])  # a second undo redoes it
    assert store.require(ids[0]).calibration.reference == "c1s"
    # a sample whose calibration was never changed has nothing to undo
    store.set_calibration(ids[1], Calibration("c1s", reference_eV=284.8))  # same as before: not a change
    fresh = _sample(store, "B21_fresh", 160.0, 281.0, "charged", 2.0)
    assert store.previous_calibration(fresh) is None
    with pytest.raises(XpsStoreError, match="no earlier calibration"):
        store.undo_calibration(fresh)


def _spectra(cv):
    """The spectrum traces of the Compare plot (without the invisible helper that makes a dragged window possible)."""
    return [t for t in cv._one_plot_pane.object.data if t.meta != "align-select-helper"]


def _compare_xps(app: KabalApp, ids: list[str]):  # noqa: F811
    from kabal.ui.xps_compare import XPS_BUTTON

    cv = app.compare_view
    cv.catalog = app.catalog
    cv._plot_buttons.value = XPS_BUTTON
    cv.set_selected_xps(ids)
    return cv, cv._xps


def test_align_starts_around_the_strongest_peaks_and_accepts_any_order(project, app: KabalApp) -> None:  # noqa: F811
    _store, ids, _only_c = project
    cv, x = _compare_xps(app, ids)
    assert x.line.value == "S 2p"
    x.align_on.value = True
    lo, hi = float(x.align_lo.value), float(x.align_hi.value)
    assert lo == pytest.approx(160.5 - 2.0, abs=0.1) and hi == pytest.approx(161.0 + 2.0, abs=0.1)  # lowest .. highest 2p3/2 +- 2 eV
    assert x._auto_window and all("align " in t.name and "not aligned" not in t.name for t in _spectra(cv))
    shapes = cv._one_plot_pane.object.layout.shapes
    assert any(abs(sh.x0 - lo) < 1e-6 and abs(sh.x1 - hi) < 1e-6 for sh in shapes)  # the window is drawn on the plot
    # typed reversed: shown low -> high, and kept (no longer the automatic one)
    x.align_lo.value, x.align_hi.value = "163", "159"
    assert (x.align_lo.value, x.align_hi.value) == ("159", "163") and not x._auto_window
    assert x.analysis()["align"]["window"] == [159.0, 163.0]
    # a window with no peak in it: said next to the window, not only in the legend
    x.align_lo.value, x.align_hi.value = "170", "172"
    fig = cv._one_plot_pane.object
    notes = [a.text for a in fig.layout.annotations]
    assert any("No peak in this window" in t for t in notes) and fig.layout.dragmode == "select"


def test_dragging_a_window_sets_the_align_window(project, app: KabalApp) -> None:  # noqa: F811
    _store, ids, _only_c = project
    cv, x = _compare_xps(app, ids)
    x.align_on.value = True
    cv.refresh()
    cv._one_plot_pane.selected_data = {"points": [], "range": {"x": [164.2, 158.6]}}
    assert (x.align_lo.value, x.align_hi.value) == ("158.60", "164.20") and not x._auto_window


def test_calibrate_all_ticked_samples_flow(project, app: KabalApp) -> None:  # noqa: F811
    store, ids, only_c = project
    store.save_preset("S 2p3/2 (test)", "S 2p", 161.6, "typed for this test")
    cv, x = _compare_xps(app, [*ids, only_c])
    x._fill_cal_sources(store)
    assert "C 1s (adventitious carbon)" in x.cal_source.options and any("S 2p3/2 (test)" in k for k in x.cal_source.options)
    x.cal_source.value = next(v for k, v in x.cal_source.options.items() if "S 2p3/2" in k)
    x.cal_preview_btn.clicks += 1
    table = x.cal_table.object
    assert "Peak eV" in table and "B21_21V_Ch_01" in table and "Skipped" in table and "B21_noS" in table and "no S 2p region" in table
    assert x.cal_apply_btn.visible and x.cal_apply_btn.name == "Apply to 2 samples"
    assert all(store.require(i).calibration.reference == "none" for i in ids)  # a preview changes nothing
    x.cal_apply_btn.clicks += 1
    assert all(store.require(i).calibration.reference == "preset" for i in ids)
    assert store.require(only_c).calibration.reference == "none"
    assert "Calibrated 2 samples" in x.cal_table.object and not x.cal_apply_btn.visible
    # the figure now uses the stored calibration: the S 2p peaks of both samples sit at 161.6 eV
    for t in _spectra(cv):
        xs, ys = np.asarray(t.x), np.asarray(t.y)
        assert xs[np.argmax(ys)] == pytest.approx(161.6, abs=0.15)
    store.undo_calibration(ids[0])  # per sample (its calibration chip)
    assert store.require(ids[0]).calibration.reference == "none" and store.require(ids[1]).calibration.reference == "preset"


def test_the_calibration_chip_popover_undoes_the_last_calibration(app: KabalApp) -> None:  # noqa: F811
    from tests.test_xps_ui import _by_name

    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    assert not sec.cal_undo.visible  # nothing was changed yet
    sec.ref_select.value = "c1s"
    assert sec.cal_undo.visible and "none (as measured)" in sec.cal_undo.description
    sec.cal_undo.clicks += 1
    assert XpsStore(app.catalog).require(aid).calibration.reference == "none"
    assert sec.ref_select.value == "none" and "none" in sec.cal_chip.name.lower()


def test_internal_peak_source_measures_each_samples_own_region_and_skips_the_others(project) -> None:
    # 2026-11-21: "Internal peak" in Calibrate all ticked samples: a region present in the samples + the typed BE
    from kabal.core.xps.calibrate_many import internal_source

    store, ids, only_c = project
    rows = store.plan_calibration([*ids, only_c], internal_source("S 2p", 161.5))
    by_name = {r.name: r for r in rows}
    assert by_name["B21_21V_Ch_01"].ok and by_name["B21_21V_Ch_01"].shift_eV == pytest.approx(161.5 - 161.0, abs=0.05)
    assert by_name["B21_prist_01"].shift_eV == pytest.approx(161.5 - 160.5, abs=0.05)
    assert not by_name["B21_noS"].ok and "no S 2p region" in by_name["B21_noS"].reason
    store.apply_calibration_plan(rows)
    for i in ids:
        cal = store.require(i).calibration
        own = next(r.key for r in store.sample_regions(i) if r.line == "S 2p")
        assert cal.reference == "internal" and cal.reference_eV == 161.5 and cal.region_key == own  # each sample's own S 2p region
    assert store.require(only_c).calibration.reference == "none"


def test_compare_offers_c1s_every_preset_and_an_internal_peak(project, app: KabalApp) -> None:  # noqa: F811
    from kabal.core.xps.calibrate_many import INTERNAL_SOURCE_ID

    store, ids, only_c = project
    _cv, x = _compare_xps(app, [*ids, only_c])
    x._fill_cal_sources(store)
    assert list(x.cal_source.options) == ["C 1s (adventitious carbon)", "Internal peak"]
    assert "No calibration preset saved yet" in x.cal_presets_note.object
    # a preset saved in the Experiment view is offered at the next preview, without reopening Compare
    store.save_preset("Cl 2p3/2 (LPSCl)", "Cl 2p", 198.8, "typed for this test")
    x.cal_preview_btn.clicks += 1
    assert any(k.startswith("Cl 2p3/2 (LPSCl)") for k in x.cal_source.options) and not x.cal_presets_note.object
    x.cal_source.value = INTERNAL_SOURCE_ID
    assert x.cal_internal_line.visible and x.cal_internal_ev.visible and not x.cal_c1s_ev.visible
    labels = dict(x.cal_internal_line.options)
    assert labels.get("C 1s (all 3 samples)") == "C 1s" and labels.get("S 2p (2 of 3 samples)") == "S 2p"
    x.cal_internal_line.value = "S 2p"
    x.cal_preview_btn.clicks += 1
    assert "Type the binding energy of the S 2p reference peak" in x.cal_table.object
    x.cal_internal_ev.value = "161.5"
    x.cal_preview_btn.clicks += 1
    table = x.cal_table.object
    assert "Peak of S 2p to 161.5 eV" in table and "Skipped" in table and "B21_noS (no S 2p region)" in table
    assert x.cal_apply_btn.name == "Apply to 2 samples"
    x.cal_apply_btn.clicks += 1
    assert all(store.require(i).calibration.reference == "internal" for i in ids)
    assert "internal peak S 2p → 161.5 eV" in x.cal_table.object and "Not changed: B21_noS" in x.cal_table.object
