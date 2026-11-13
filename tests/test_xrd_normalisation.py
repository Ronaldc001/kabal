"""Phase 10a: the display normalisation reaches every XRD pattern view (overlay, cascade, vs state of charge, difference) and the
Experiment card. Regression for "Normalisation in Compare has no effect": the vs-state-of-charge view rescaled every pattern to the
same height on its own (which cancels any normalisation), and the difference view divided un-normalised patterns by their maximum."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.storage.xrd_service import XrdService
from kabal.ui import figure_cache
from kabal.ui import xrd_render as xr
from kabal.ui.app import KabalApp
from tests.xrd_fixtures import synthetic_pattern

CU = Wavelength.from_radiation("Cu", "file")
#: (name, potential, intensity scale): the counts of the scans differ by a known factor (different counting times)
SCANS = [("low", 3.0, 1.0), ("high", 3.5, 3.0), ("mid", 4.0, 2.0)]


def _scan(name: str, scale: float, seed: int) -> ParsedScan:
    x, y, _ = synthetic_pattern(
        [(28.4, 0.12, 0.5, 400.0), (47.3, 0.15, 0.5, 250.0)], (100.0, -0.5, 0.0), 20.0, 60.0, 0.02
    )
    counts = np.random.default_rng(seed).poisson(y * scale).astype(float)
    return ParsedScan(
        name=name,
        two_theta=x,
        intensity=counts,
        wavelength=CU,
        format="ascii",
        source_filename=f"{name}.xy",
        file_hash=f"n{seed}",
    )


def _project(path: Path) -> None:
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", name="Cell A", batch="B21", cell_id="ZQ6")
    cat.con.execute(
        "INSERT INTO datasets (dataset_id, name, source_filename, technique, header_extra_json, tags, created_at, updated_at) "
        "VALUES ('D1', 'c', 'c.mpr', 'cycling', '{}', 'user', '2026-01-01', '2026-01-01')"
    )
    cat.link_dataset_to_experiment("EXP-0001", "D1", sequence_order=1)
    t = np.arange(0, 7201, 60.0)
    cat.store_timeseries(
        "D1",
        pd.DataFrame({"time_s": t, "voltage_V": 3.0 + t / 7200.0, "current_A": 1e-3, "capacity_Ah": 1e-3 * t / 3600.0, "step_index": 1,
                      "step_type": "cc_charge", "half_cycle": 1, "cycle": 1, "temperature_C": 25.0}),
    )  # fmt: skip
    store = XrdStore(cat)
    for i, (name, e, scale) in enumerate(SCANS):
        store.add_scan(_scan(name, scale, i + 1), experiment_id="EXP-0001", potential_V=e, batch="B21")
    db.close()


@pytest.fixture()
def svc(tmp_path: Path):
    _project(tmp_path / "n.batdb")
    db = ProjectDatabase.open(tmp_path / "n.batdb")
    s = XrdService(CatalogManager(db))
    yield s, [sc.scan_id for sc in sorted(s.store.list_scans(), key=lambda sc: [n for n, *_ in SCANS].index(sc.name))]
    db.close()


@pytest.fixture()
def app(tmp_path: Path):
    figure_cache.clear()
    os.environ["KABAL_SESSION_FILE"] = str(tmp_path / "session.json")
    _project(tmp_path / "ui.batdb")
    a = KabalApp(initial_db_path=tmp_path / "ui.batdb")
    yield a
    if a.db:
        a.db.close()
    os.environ.pop("KABAL_SESSION_FILE", None)
    figure_cache.clear()


def _sel(svc: XrdService, ids: list[str], norm: str) -> dict[str, ProcessingParams]:
    return xr.scan_selection(svc, ids, None, ProcessingParams(), None, norm, from_stored=True)


def _lines(fig) -> list:
    return [t for t in fig.data if t.mode == "lines"]


def test_overlay_every_trace_follows_the_chosen_normalisation(svc) -> None:
    s, ids = svc
    peak = [float(np.max(_lines(xr.figure_compare(s, ids, _sel(s, ids, "max")).figure)[i].y)) for i in range(3)]
    assert np.allclose(peak, 1.0)
    for tr in _lines(xr.figure_compare(s, ids, _sel(s, ids, "area")).figure):
        assert np.trapezoid(np.asarray(tr.y, dtype=float), np.asarray(tr.x, dtype=float)) == pytest.approx(
            1.0, rel=1e-3
        )
    counts = [float(np.max(t.y)) for t in _lines(xr.figure_compare(s, ids, _sel(s, ids, "none")).figure)]
    assert counts[1] / counts[0] == pytest.approx(3.0, rel=0.1)  # the counts as measured: "high" is about 3x "low"


def test_cascade_every_trace_follows_the_chosen_normalisation(svc) -> None:
    s, ids = svc
    # the hover data of a cascade trace is the pattern before the offset
    peak = [float(np.max(t.customdata)) for t in _lines(xr.figure_cascade(s, ids, _sel(s, ids, "max")).figure)]
    assert np.allclose(peak, 1.0)
    counts = [float(np.max(t.customdata)) for t in _lines(xr.figure_cascade(s, ids, _sel(s, ids, "none")).figure)]
    assert counts[1] / counts[0] == pytest.approx(3.0, rel=0.1)


def _soc_heights(fig) -> list[float]:
    """Visible height (99.5th - 5th percentile, in volts) of each pattern of a vs-state-of-charge figure, in the order of potential."""
    return [float(np.percentile(t.y, 99.5) - np.percentile(t.y, 5)) for t in _lines(fig)]


def test_state_of_charge_keeps_the_relative_intensities_of_the_normalisation(svc) -> None:
    """The bug: every pattern was rescaled to the same height, so Maximum, Area and None all looked the same."""
    s, ids = svc
    none = _soc_heights(xr.figure_soc(s, ids, _sel(s, ids, "none")).figure)
    mx = _soc_heights(xr.figure_soc(s, ids, _sel(s, ids, "max")).figure)
    assert none[1] / none[0] == pytest.approx(3.0, rel=0.1) and none[2] / none[0] == pytest.approx(2.0, rel=0.1)
    assert mx[1] / mx[0] == pytest.approx(1.0, rel=0.05) and mx[2] / mx[0] == pytest.approx(1.0, rel=0.05)
    assert max(none) == pytest.approx(max(mx), rel=1e-6)  # the tallest pattern keeps the same height in volts


def test_difference_without_normalisation_is_in_counts(svc) -> None:
    s, ids = svc
    none = xr.figure_diff(s, ids, _sel(s, ids, "none"), ids[0])
    assert max(float(np.nanmax(t.y)) for t in _lines(none.figure)) > 100.0
    assert not any("not normalised the same way" in n for n in none.notes)
    mx = xr.figure_diff(s, ids, _sel(s, ids, "max"), ids[0])
    assert max(float(np.nanmax(t.y)) for t in _lines(mx.figure)) <= 1.0 + 1e-9


def test_changing_the_normalisation_resets_a_kept_zoom(svc) -> None:
    s, ids = svc
    for fn in (xr.figure_compare, xr.figure_cascade, xr.figure_soc):
        a, b = fn(s, ids, _sel(s, ids, "max")).figure, fn(s, ids, _sel(s, ids, "none")).figure
        assert a.layout.uirevision != b.layout.uirevision, fn.__name__


def _ui_max(app: KabalApp) -> list[float]:
    fig = app.compare_view._one_plot_pane.object
    return [float(np.max(t.customdata if t.customdata is not None else t.y)) for t in _lines(fig)]


def test_the_compare_controls_reach_the_plotted_curves(app: KabalApp) -> None:
    app.mode_switch.value = "Compare"
    app.sidebar.set_comparison(["EXP-0001"])
    cv = app.compare_view
    cv.set_selected_experiments(["EXP-0001"])
    cv.refresh()
    for kind in ("XRD overlay", "XRD cascade"):
        cv._one_plot_selector.value = kind
        cv._xrd.norm.value = "max"
        assert np.allclose(_ui_max(app), 1.0), kind
        cv._xrd.norm.value = "none"
        assert min(_ui_max(app)) > 100.0, kind
    cv._one_plot_selector.value = "XRD vs state of charge"
    cv._xrd.norm.value = "none"
    none = _soc_heights(cv._one_plot_pane.object)
    cv._xrd.norm.value = "max"
    assert _soc_heights(cv._one_plot_pane.object) != pytest.approx(none, rel=0.05)


def test_the_experiment_card_cascade_uses_each_scans_own_processing(app: KabalApp) -> None:
    """The card's cascade used to draw every scan as measured (only divided by its maximum), whatever its active processing."""
    store = XrdStore(app.catalog)
    low = next(sc.scan_id for sc in store.list_scans() if sc.name == "low")
    store.set_processing(low, ProcessingParams(baseline="snip"))
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    card = ev._xrd
    card.scan_select.value = "__all__"
    sel = card._cascade_selection([sc.scan_id for sc in card.scans])
    assert sel[low].baseline == "snip" and all(p.normalise == "max" for p in sel.values())
    spec = card._card_spec(True)
    assert spec.display["normalise"] == "max" and spec.analysis["scan_processing"][low]["baseline"] == "snip"
    # with the baseline removed the background is near zero: the 5th percentile of the "low" trace is far below the raw one
    trace = next(t for t in _lines(card.card_plot.object) if "low" in t.name)
    assert float(np.percentile(trace.customdata, 5)) < 0.05


def test_the_experiment_card_has_the_compare_normalisation_and_the_star_keeps_it(app: KabalApp) -> None:
    """Phase 10a: "Normalise patterns to" on the card (default Maximum, same choices as Compare); the ☆ panel stores and replays it."""
    from kabal.ui.panel_render import RenderResult

    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    card = ev._xrd
    assert card.norm_select.options == xr.NORMALISE_CHOICES and card.norm_select.value == "max"
    card.scan_select.value = "__all__"
    assert np.allclose([float(np.max(t.customdata)) for t in _lines(card.card_plot.object)], 1.0)
    card.norm_select.value = "none"
    counts = [float(np.max(t.customdata)) for t in _lines(card.card_plot.object)]
    assert min(counts) > 100.0  # counts as measured
    spec = card._card_spec(True)
    assert spec.display["normalise"] == "none"
    res = RenderResult(kind=spec.kind)
    xr.render_xrd_spec(spec, app.catalog, res)
    assert [float(np.max(t.customdata)) for t in _lines(res.figure)] == pytest.approx(counts)
    # one scan: the card's choice applies to that scan as well, and its ☆ keeps it
    low = next(sc.scan_id for sc in card.scans if sc.name == "low")
    card.scan_select.value = low
    card.norm_select.value = "max"
    assert max(float(np.max(t.y)) for t in _lines(card.card_plot.object)) == pytest.approx(1.0)
    one = card._card_spec(True)
    res = RenderResult(kind=one.kind)
    xr.render_xrd_spec(one, app.catalog, res)
    assert max(float(np.max(t.y)) for t in _lines(res.figure)) == pytest.approx(1.0)


# ------------------------------------------------------------------------------------------- counts per second (10a)


def _set_times(s: XrdService, ids: list[str], times: list[float | None]) -> None:
    for sid, t in zip(ids, times, strict=True):
        s.store.update_scan(sid, time_per_step_s=t)


def test_core_counts_per_second_divides_by_the_counting_time() -> None:
    from kabal.core.xrd.processing import normalise, process

    tt, y = np.linspace(10, 20, 11), np.full(11, 300.0)
    out, f = normalise(tt, y, "cps", None, 3.0)
    assert f == 3.0 and np.allclose(out, 100.0)
    with pytest.raises(ValueError, match="counting time"):
        normalise(tt, y, "cps", None, None)  # never a silent rescale
    res = process(tt, y, ProcessingParams(normalise="cps"), None, None, 2.0)
    assert np.allclose(res.final, 150.0) and res.norm_factor == 2.0


def test_the_store_validates_the_counting_time(svc) -> None:
    from kabal.storage.xrd import XrdStoreError

    s, ids = svc
    assert s.store.update_scan(ids[0], time_per_step_s=480).time_per_step_s == 480.0
    assert s.store.update_scan(ids[0], time_per_step_s=None).time_per_step_s is None
    for bad in (0, -1, float("nan"), "abc"):
        with pytest.raises(XrdStoreError):
            s.store.update_scan(ids[0], time_per_step_s=bad)


def test_counts_per_second_puts_scans_of_different_counting_times_on_one_scale(svc) -> None:
    s, ids = svc
    _set_times(s, ids, [1.0, 3.0, 2.0])  # the fixture's counts scale 1 : 3 : 2, as if counted 1, 3 and 2 s per point
    s.clear_cache()
    for fn in (xr.figure_compare, xr.figure_cascade):
        out = fn(s, ids, _sel(s, ids, "cps"))
        peaks = [float(np.max(t.customdata if t.customdata is not None else t.y)) for t in _lines(out.figure)]
        assert peaks[1] / peaks[0] == pytest.approx(1.0, rel=0.1) and peaks[2] / peaks[0] == pytest.approx(1.0, rel=0.1)
        assert "counts/s" in out.figure.layout.yaxis.title.text, fn.__name__
        assert not any("different times" in n for n in out.notes)


def test_none_with_different_counting_times_shows_a_warning(svc) -> None:
    s, ids = svc
    _set_times(s, ids, [1.0, 3.0, 3.0])
    for fn in (xr.figure_compare, xr.figure_cascade, xr.figure_soc):
        out = fn(s, ids, _sel(s, ids, "none"))
        assert any("different times per point" in n and "1 s: low" in n for n in out.notes), fn.__name__
        assert not any("different times" in n for n in fn(s, ids, _sel(s, ids, "max")).notes)
    assert any("different times" in n for n in xr.figure_diff(s, ids[1:], _sel(s, ids, "none"), ids[0]).notes)
    _set_times(s, ids, [3.0, 3.0, None])  # the same time (one unknown): nothing to warn about
    assert not any("different times" in n for n in xr.figure_compare(s, ids, _sel(s, ids, "none")).notes)


def test_cps_is_reported_not_silently_skipped_when_a_time_is_missing(svc) -> None:
    s, ids = svc
    _set_times(s, ids, [1.0, None, 2.0])
    out = xr.figure_compare(s, ids, _sel(s, ids, "cps"))
    assert out.figure is None or not _lines(out.figure)
    assert any("counting time of scan 'high'" in n for n in out.notes)


def test_the_cps_option_is_disabled_until_every_scan_has_a_counting_time(app: KabalApp) -> None:
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    card = ev._xrd
    card.scan_select.value = "__all__"
    assert card.norm_select.disabled_options == ["cps"] and "counting time" in card.norm_select.description
    store = XrdStore(app.catalog)
    for sc in store.list_scans():
        store.update_scan(sc.scan_id, time_per_step_s=2.0)
    card.render_card()
    assert card.norm_select.disabled_options == [] and "missing" not in card.norm_select.description
    card.norm_select.value = "cps"
    assert card._card_spec(True).display["normalise"] == "cps"


def test_library_set_counting_time_and_the_scan_properties(app: KabalApp) -> None:
    from kabal.ui import library_actions as la

    assert la.MENU_KEYS["Set counting time…"] == "count_time"
    store = XrdStore(app.catalog)
    assert la.apply_count_time(app.catalog, ["EXP-0001"], [], 5.0) == 3
    assert {sc.time_per_step_s for sc in store.list_scans()} == {5.0}
    # the scan's properties show and save the field; blank = unknown
    ev = app.experiment_view
    ev.set_active_experiment("EXP-0001")
    view = ev._xrd.scan_view
    sid = store.list_scans()[0].scan_id
    view.show_scan(sid)
    assert view.p_count.value == 5.0
    assert view.proc.normalise.disabled_options == []
    view.p_count.value = None
    view._save_properties()
    assert store.require_scan(sid).time_per_step_s is None
    view.show_scan(sid)
    assert view.proc.normalise.disabled_options == ["cps"]
