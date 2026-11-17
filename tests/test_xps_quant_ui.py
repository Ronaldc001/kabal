"""Phase 14d (non-visual): step ④ Quantify of the XPS card: shares of the region by chemical-state name, the sample's lines with
atomic % only once sensitivity factors are entered, the chemical states of the sample, and the project's RSF table."""

from __future__ import annotations

import pandas as pd
import pytest

from kabal.core.xps.quant import SensitivityFactor
from kabal.core.xps.states import StateName
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui.app import KabalApp
from kabal.ui.xps_quant_step import CONTROL_HELP, SAMPLE_COLUMNS
from kabal.ui.xps_section import STEPS
from tests.test_xps_ui import _by_name, app  # noqa: F401  (the app fixture is used by name)


def _fitted_and_named(app: KabalApp):  # noqa: F811
    aid = _by_name(app, "B25_prist_01")
    app._open_xps(aid)
    sec = app.experiment_view._xps
    store = XpsStore(app.catalog)
    store.save_state_names([StateName("Li2S")])
    sec.select_region_label("S 2p")
    sec.continue_as_measured()
    sec.steps.value = STEPS[2]
    sec.fit_step.detect_btn.clicks += 1
    sec.fit_step.on_table_edit("State", 0, "Li2S")
    return aid, sec, store


def test_quantify_shows_shares_and_waits_for_sensitivity_factors(app: KabalApp) -> None:  # noqa: F811
    _aid, sec, _store = _fitted_and_named(app)
    sec.steps.value = STEPS[3]
    qs = sec.quant_step
    assert sec.step_panel.objects == [qs.panel] and "Coming in step" not in sec.step_help.object
    names = [d.name for d in sec.plot.object.data]
    assert "Envelope" in names and names[-1] == "Residual" and "Expected noise ±2σ" in names  # the fit the shares come from
    region = qs.region_table.value
    assert list(region["Chemical state"]) == ["Li2S"] and region.iloc[0]["Share (%)"] == "100.0"
    assert "Shares of this region (S 2p)" in qs.region_title.object and qs.region_note.object == ""
    sample = qs.sample_table.value
    assert list(sample.columns) == SAMPLE_COLUMNS and set(sample["Line"]) == {"C 1s", "S 2p"}  # the survey is left out
    assert set(sample["Atomic %"]) == {"—"} and "No atomic %: no sensitivity factor entered yet" in qs.sample_note.object
    assert "assumes none" in qs.sample_note.object
    s_row = sample[sample["Line"] == "S 2p"].iloc[0]
    assert s_row["Fit"] == "current" and float(s_row["Area (c/s·eV)"]) > 0
    assert sample[sample["Line"] == "C 1s"].iloc[0]["Fit"] == "not fitted (step ③ Fit)"
    species = qs.species_table.value
    assert list(species["Chemical state"]) == ["Li2S"] and species.iloc[0]["Atomic %"] == "—"
    texts = " ".join(str(getattr(o, "object", "") or "") for o in qs.panel)
    assert all(CONTROL_HELP[k].split(":")[0] in texts for k in ("rsf", "region", "sample", "species"))  # one help sentence each


def test_atomic_percent_from_the_rsf_table(app: KabalApp) -> None:  # noqa: F811
    aid, sec, store = _fitted_and_named(app)
    sec.steps.value = STEPS[3]
    qs = sec.quant_step
    qs.rsf_btn.clicks += 1
    assert qs.rsf_popover.visible and list(qs.rsf_table.value["Line"]) == ["C 1s", "S 2p"]  # the sample's lines, RSF empty
    qs.rsf_table.value = pd.DataFrame([["S 2p", "0.5", "test value"], ["C 1s", "", ""]], columns=["Line", "RSF", "Source"], dtype=object)
    qs.rsf_save.clicks += 1
    assert store.list_sensitivity_factors() == [SensitivityFactor("S 2p", 0.5, "test value")]
    q = store.quantify(aid)
    assert q["atomic_lines"] == [] and q["lines_without_rsf"] == ["C 1s"]  # every line needs one (design section 8)
    assert "No atomic %: no sensitivity factor for C 1s." in qs.sample_note.object
    store.save_sensitivity_factors([SensitivityFactor("S 2p", 0.5, "test value"), SensitivityFactor("C 1s", 0.25, "test value")])
    sec._draw()
    q = store.quantify(aid)
    by = {r["line"]: r for r in q["lines"]}
    amount = {k: by[k]["area"] / f for k, f in (("S 2p", 0.5), ("C 1s", 0.25))}
    expected = 100.0 * amount["S 2p"] / sum(amount.values())
    assert by["S 2p"]["atomic_pct"] == pytest.approx(expected) and by["C 1s"]["atomic_pct"] == pytest.approx(100.0 - expected)
    sample = qs.sample_table.value
    assert sample[sample["Line"] == "S 2p"].iloc[0]["Atomic %"] == f"{expected:.1f}" and "No atomic %" not in qs.sample_note.object
    assert "Q5" in qs.sample_note.object
    sp = q["species"][0]
    assert sp["state"] == "Li2S" and sp["atomic_pct"] == pytest.approx(expected)  # one component: the whole line
    qs.rsf_table.value = pd.DataFrame([["S 2p", "abc", "x"]], columns=["Line", "RSF", "Source"], dtype=object)
    with pytest.raises(XpsStoreError, match="as a number"):
        qs.save_rsf_table()
    with pytest.raises(XpsStoreError, match="comes from"):
        store.save_sensitivity_factors([SensitivityFactor("S 2p", 0.5, "")])


def test_shares_of_an_outdated_fit_are_flagged(app: KabalApp) -> None:  # noqa: F811
    _aid, sec, _store = _fitted_and_named(app)
    sec.fit_step.on_table_edit("FWHM (eV)", 0, "2.0")
    sec.steps.value = STEPS[3]  # ④ is locked while ③ is outdated: the card stays on ③ and says why
    assert sec.steps.value == STEPS[2] and "outdated" in sec.step_status.object
    qs = sec.quant_step
    qs.refresh()
    assert "outdated: the components changed" in qs.region_note.object and "press Fit" in qs.region_note.object
    sample = qs.sample_table.value
    assert sample[sample["Line"] == "S 2p"].iloc[0]["Fit"] == "outdated: the components changed"


def test_atomic_percent_is_refused_across_pass_energies(app: KabalApp, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    from dataclasses import replace

    aid, _sec, store = _fitted_and_named(app)
    store.save_sensitivity_factors([SensitivityFactor("S 2p", 0.5, "test value"), SensitivityFactor("C 1s", 0.25, "test value")])
    assert store.quantify(aid)["atomic_blocked"] is None
    regions = store.sample_regions(aid)
    assert {r.line: r.pass_energy_eV for r in regions}["S 2p"] != 55.0
    changed = [replace(r, pass_energy_eV=55.0) if r.line == "C 1s" else r for r in regions]  # as file 120's C 1s at 55 eV
    monkeypatch.setattr(store, "sample_regions", lambda _e, _scope=None: changed)
    q = store.quantify(aid)
    assert q["atomic_lines"] == [] and "different pass energies" in q["atomic_blocked"] and "55" in q["atomic_blocked"]


def test_a_line_can_be_left_out_of_atomic_percent(app: KabalApp) -> None:  # noqa: F811
    aid, sec, store = _fitted_and_named(app)
    sec.steps.value = STEPS[3]
    qs = sec.quant_step
    store.save_sensitivity_factors([SensitivityFactor("S 2p", 0.5, "test value")])  # C 1s has none
    sec._draw()
    assert "no sensitivity factor for C 1s" in qs.sample_note.object
    sample = qs.sample_table.value
    assert sample.columns[0] == "Include" and bool(sample.iloc[list(sample["Line"]).index("C 1s")]["Include"])
    qs.on_sample_edit("Include", list(sample["Line"]).index("C 1s"), False)  # the tick of C 1s
    q = store.quantify(aid)
    assert store.excluded_lines(aid) == ["C 1s"] and q["excluded_lines"] == ["C 1s"] and q["atomic_blocked"] is None
    by = {r["line"]: r for r in q["lines"]}
    assert by["S 2p"]["atomic_pct"] == pytest.approx(100.0) and by["C 1s"]["atomic_pct"] is None
    note = qs.sample_note.object
    assert "over the included lines (S 2p)" in note and "left out: C 1s" in note and "Q5" in note and "No ± 1σ" in note
    assert not bool(qs.sample_table.value.iloc[list(qs.sample_table.value["Line"]).index("C 1s")]["Include"])
    store.set_line_included(aid, "C 1s", True)
    assert store.excluded_lines(aid) == [] and store.quantify(aid)["atomic_blocked"] == "no sensitivity factor for C 1s"
    with pytest.raises(XpsStoreError, match="not a line"):
        store.set_line_included(aid, "Ti 2p", False)
    store.set_line_included(aid, "C 1s", False)
    store.set_line_included(aid, "S 2p", False)
    assert "every line is excluded" in store.quantify(aid)["atomic_blocked"]
