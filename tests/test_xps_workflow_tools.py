"""2026-11-21 (third round): XPS workflow tools on synthetic files with known answers.

* This region: each copy of a line says what was done on it ("· ✓ fitted" / "· background"); Quantify names the copy it uses;
* Acquisition details (per file / region);
* Apply automatic Shirley to all regions;
* Seed from chemical states; Apply this fit model to ticked samples;
* the asymmetric line shape (LA).
"""

from __future__ import annotations

from kabal.core.xps.background import BackgroundSpec
from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.storage.xps import XpsStore
from kabal.ui.app import KabalApp
from tests.test_xps_chemical_states import _fit, _sample
from tests.test_xps_ui import _by_name, app  # noqa: F401  (the app fixture is used by name)
from tests.xps_fixtures import c1s_survey_spectrum

# ---------------------------------------------------------------------------------------------------------------- copies


def test_copy_status_says_fitted_background_or_nothing(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    aid = _sample(store, "B21_050V_Dch_01", "discharged", 0.50)
    s2p = next(r.key for r in store.sample_regions(aid) if r.line == "S 2p")
    c1s = next(r.key for r in store.sample_regions(aid) if r.line == "C 1s")
    assert store.copy_status(aid, s2p) == "" and store.copy_status(aid, c1s) == ""
    store.set_background(aid, c1s, BackgroundSpec())
    assert store.copy_status(aid, c1s) == "background"
    _fit(store, aid)
    assert store.copy_status(aid, s2p) == "fitted"
    store.set_background(aid, s2p, BackgroundSpec(method="linear"))  # the fit no longer matches its background
    assert store.copy_status(aid, s2p) == "fit outdated"


def test_this_region_marks_each_copy_and_quantify_names_the_copy_used(app: KabalApp) -> None:  # noqa: F811
    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    dup = store.add_acquisition(parse_phi_bytes(two, "Ronal_01_7_12_B25_prist_01.spe"), two, batch="B25")
    store.set_background(first, f"{dup.acq_id}:2", BackgroundSpec())
    app._open_xps(first)
    sec = app.experiment_view._xps
    sec.select_region_label("C 1s")
    assert list(sec.source_select.options) == [
        f"C 1s from file {first} · PE 27 eV", f"C 1s from file {dup.acq_id} · PE 27 eV · background",
    ]  # fmt: skip
    assert "Quantify uses the copy chosen" in sec.source_note.object
    q = {r["line"]: r for r in store.quantify(first)["lines"]}
    assert q["C 1s"]["copies"] == 2 and q["C 1s"]["copy"] == f"file {first} · PE 27 eV"
    sec.source_select.value = f"{dup.acq_id}:2"
    q = {r["line"]: r for r in store.quantify(first)["lines"]}
    assert q["C 1s"]["key"] == f"{dup.acq_id}:2" and q["C 1s"]["copy"] == f"file {dup.acq_id} · PE 27 eV"
    quant = sec.quant_step
    quant.refresh()
    assert f"C 1s from file {dup.acq_id} · PE 27 eV (of 2)" in quant.sample_note.object


# ---------------------------------------------------------------------------------------------------------------- acquisition details


def test_acquisition_details_one_row_per_file_and_region(app: KabalApp) -> None:  # noqa: F811
    from kabal.ui.xps_details import ADVICE

    store = XpsStore(app.catalog)
    first = _by_name(app, "B25_prist_01")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    dup = store.add_acquisition(parse_phi_bytes(two, "Ronal_01_7_12_B25_prist_01.spe"), two, batch="B25")
    rows = store.acquisition_details(first)
    regs = store.sample_regions(first)
    assert len(rows) == len(regs) and {r["key"] for r in rows} == {r.key for r in regs}
    c1s = [r for r in rows if r["line"] == "C 1s"]
    assert [r["file"] for r in c1s] == [first, dup.acq_id] and [r["in_use"] for r in c1s] == [True, False]
    for r in rows:
        reg = next(x for x in regs if x.key == r["key"])
        assert r["pass_energy"] == reg.pass_energy_eV and r["step"] == abs(reg.step_eV) and r["points"] == reg.n_points
        assert r["be_hi"] == max(reg.start_eV, reg.end_eV) and r["be_lo"] == min(reg.start_eV, reg.end_eV)
        assert r["time"] is None  # the PHI header has a date only
    app._open_xps(first)
    sec = app.experiment_view._xps
    assert not sec.details.is_open and sec.details.table.object == ""  # closed by default, built when opened
    sec.details.toggle.clicks += 1
    assert sec.details.is_open and sec.details.table.object.count("kabal-xps-details-row") == len(rows)
    assert ADVICE in sec.details.table.object and "not decoded" in sec.details.table.object
