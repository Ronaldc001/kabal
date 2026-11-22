"""2026-11-22: the XPS "Calibration check" (``core.xps.calibration_check``, ``XpsStore.calibration_check``, the collapsible table).

Synthetic samples with known answers: C 1s Gaussians of a known FWHM at a known energy, so the calibrated position is the reference
(284.8 eV) and the FWHM is the one written; one sample per flag (another method / reference line, a wide reference peak, another
pass energy), and a sample whose reference line is fitted (position and FWHM from the fit, not "(no fit)").
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.xps.calibration import Calibration
from kabal.core.xps.calibration_check import CheckRow, check_flags, half_max_width, measure_unfitted
from kabal.core.xps.fit import Component, FitModel
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xps.presets import make_preset
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from kabal.ui.app import KabalApp
from kabal.ui.xps_calibration_check import check_html
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import Region, axis, build_phi, gaussian

C1S_AT = 285.6  # as measured: the calibration moves it to 284.8 eV (ΔE = −0.8 eV)
CL_AT = 199.4


def add_sample(store: XpsStore, name: str, c1s_fwhm: float = 1.2, pe: float = 27.0, cl_pe: float | None = None) -> str:
    """One file: C 1s (one Gaussian of FWHM ``c1s_fwhm`` at :data:`C1S_AT`) and Cl 2p (a single Gaussian at :data:`CL_AT`, FWHM 1.0)."""
    be_c, be_cl = axis(296.0, -0.1, 201), axis(210.0, -0.1, 201)
    regions = [
        Region("C1s", 6, 296.0, -0.1, 200 + gaussian(be_c, C1S_AT, c1s_fwhm, 2e4), pass_energy=pe),
        Region("Cl2p", 17, 210.0, -0.1, 200 + gaussian(be_cl, CL_AT, 1.0, 2e4), pass_energy=cl_pe or pe),
    ]
    data = build_phi(regions, position_name=name)
    return store.add_acquisition(parse_phi_bytes(data, f"{name}.spe"), data, batch="B21", state="discharged", potential_V=0.5).acq_id


@pytest.fixture()
def store(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "calcheck.batdb")
    try:
        yield XpsStore(CatalogManager(db))
    finally:
        db.close()


def _c1s(store: XpsStore, aid: str) -> None:
    store.set_calibration(aid, Calibration("c1s", reference_eV=284.8))


def _cl_key(store: XpsStore, aid: str) -> str:
    return next(r.key for r in store.sample_regions(aid) if r.line == "Cl 2p")


def test_half_max_width_of_a_gaussian() -> None:
    be = axis(300.0, -0.05, 401)
    y = gaussian(be, 290.0, 1.5, 1000.0)
    assert half_max_width(be, y, 290.0) == pytest.approx(1.5, abs=0.02)
    pos, fwhm = measure_unfitted(be, y)
    assert pos == pytest.approx(290.0, abs=0.01) and fwhm == pytest.approx(1.5, abs=0.02)
    with pytest.raises(ValueError, match="half its height"):
        half_max_width(be, gaussian(be, 300.0, 3.0, 1000.0), 300.0)  # cut by the range


def test_one_flag_per_kind(store: XpsStore) -> None:
    same = [add_sample(store, f"B21_0{i}V_Dch_01") for i in range(1, 4)]
    wide = add_sample(store, "B21_wide_Dch_01", c1s_fwhm=1.8)
    pe55 = add_sample(store, "B21_pe55_Dch_01", pe=55.0)
    other = add_sample(store, "B21_cl_Dch_01")
    for aid in [*same, wide, pe55]:
        _c1s(store, aid)
    preset = make_preset("Cl 2p3/2 (LPSCl)", "Cl 2p", 198.6, "own measurement")
    store.set_calibration(other, preset.calibration(_cl_key(store, other)))
    rows, summary = store.calibration_check([*same, wide, pe55, other])
    by = {r.name: r for r in rows}
    for name in ("B21_01V_Dch_01", "B21_02V_Dch_01", "B21_03V_Dch_01"):
        r = by[name]
        assert r.flags == [] and r.method == "C 1s" and r.line == "C 1s" and r.source == "(no fit)"
        assert r.shift_eV == pytest.approx(284.8 - C1S_AT, abs=0.02)
        assert r.position_eV == pytest.approx(284.8, abs=0.02) and r.fwhm_eV == pytest.approx(1.2, abs=0.03)
        assert r.pass_energy_eV == 27.0 and r.filename == f"{name}.spe"
    assert [f.split(" (")[0] for f in by["B21_wide_Dch_01"].flags] == ["FWHM 50 % above the median"]
    assert by["B21_pe55_Dch_01"].flags == ["pass energy 55 eV, the majority is at 27 eV"]
    cl = by["B21_cl_Dch_01"]
    assert cl.method == "Cl 2p3/2 (LPSCl)" and cl.line == "Cl 2p" and cl.position_eV == pytest.approx(198.6, abs=0.02)
    assert cl.flags == ["method / reference differs from the majority (C 1s)"]
    # the spread compares the samples on the majority's line (C 1s); the Cl 2p sample is flagged instead
    assert summary["spread_line"] == "C 1s" and summary["spread_eV"] == pytest.approx(0.0, abs=0.03)
    assert summary["median_fwhm_eV"] == pytest.approx(1.2, abs=0.03)
    page = check_html(rows, summary)
    assert page.count("kabal-xps-calcheck-flagged") == 3 and "Spread of the calibrated positions on C 1s (max − min): 0.00 eV" in page
    assert "median FWHM: 1.20 eV" in page and "(no fit)" in page


def test_a_fitted_reference_gives_the_fit_values(store: XpsStore) -> None:
    aid = add_sample(store, "B21_fit_Dch_01")
    _c1s(store, aid)
    key = next(r.key for r in store.sample_regions(aid) if r.line == "C 1s")
    store.set_fit_model(aid, key, FitModel([Component("a", "C 1s #1", C1S_AT, 1.0, area=2e4)]))
    store.run_fit(aid, key)
    rows, _summary = store.calibration_check([aid])
    r = rows[0]
    assert r.source == "fit" and r.fwhm_eV == pytest.approx(1.2, abs=0.03)
    # the calibration measures the smoothed maximum, the fit the centre: both at 285.6 eV here, so the fit's centre lands on 284.8
    assert r.position_eV == pytest.approx(284.8, abs=0.02)


def test_uncalibrated_and_manual_samples_have_no_reference(store: XpsStore) -> None:
    a = add_sample(store, "B21_none_Dch_01")
    b = add_sample(store, "B21_man_Dch_01")
    c = add_sample(store, "B21_c_Dch_01")
    store.set_calibration(b, Calibration("manual", manual_shift_eV=-0.5))
    _c1s(store, c)
    rows, _ = store.calibration_check([a, b, c, c])  # each sample once
    by = {r.name: r for r in rows}
    assert len(rows) == 3
    assert by["B21_none_Dch_01"].line is None and by["B21_none_Dch_01"].problem == "no reference peak"
    assert by["B21_man_Dch_01"].shift_eV == -0.5 and by["B21_man_Dch_01"].flags == ["no reference line (manual shift)"]


def test_majority_ties_raise_no_method_flag() -> None:
    rows = [CheckRow("a", "a", "C 1s", ("c1s", 284.8), "C 1s", 0.0, 284.8, 1.0, 27.0),
            CheckRow("b", "b", "P", ("preset", "P", 198.6), "Cl 2p", 0.0, 198.6, 1.0, 55.0)]  # fmt: skip
    check_flags(rows)
    assert rows[0].flags == [] and rows[1].flags == []  # one against one: no majority to differ from


def test_the_table_in_compare_and_in_the_calibration_step(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    ids = [add_sample(store, f"B21_0{i}V_Dch_01") for i in range(1, 4)] + [add_sample(store, "B21_wide_Dch_01", c1s_fwhm=1.8)]
    for aid in ids:
        _c1s(store, aid)
    cv = app.compare_view
    xc = cv._xps
    cv.selected_xps_ids = list(ids)
    xc.plot_type = cv.active_one_plot_type = "XPS overlay"
    xc._synced_for = None
    xc.ensure_synced()
    assert not xc.cal_check.is_open and xc.cal_check.table.object == ""
    xc.cal_check.set_open(True)
    page = xc.cal_check.table.object
    assert page.count("kabal-xps-calcheck-row") == 4 and page.count("kabal-xps-calcheck-flagged") == 1 and "FWHM 50 %" in page
    # the sample view: the sample shown and the samples ticked in the Library
    app.experiment_view.ticked_xps = lambda: ids[:2]
    app._open_xps(ids[3])
    sec = app.experiment_view._xps
    sec.ticked = lambda: ids[:2]
    assert sec.cal_check.panel in sec.step_calibrate.objects
    sec.cal_check.set_open(True)
    rows = sec.cal_check.table.object
    assert rows.count("kabal-xps-calcheck-row") == 3 and rows.index("B21_wide_Dch_01") < rows.index("B21_01V_Dch_01")
