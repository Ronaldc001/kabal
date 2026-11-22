"""Round 1122e: the Templates card of step ③ and the target picker of "Apply this fit model".

* "This sample" (the default) applies a template to the region shown only;
* "Choose samples…": every sample with the line at the template's pass energy, pre-ticked from the Library ticks, Select all / none;
  a sample without the line at that PE is listed greyed with the reason;
* "Remove non-significant components and refit" is on in every new card;
* the Preview marks a sample whose active analysis is its ★ primary one (templates and "Apply this fit model");
* project FWHM limits of 0.5–1.5 eV: a component without its own bounds at FWHM 1.5 is "at limit".
"""

from __future__ import annotations

from kabal.core.xps.fit import Component, FitLimits, FitModel, components_at_limit
from kabal.storage.xps import XpsStore
from kabal.ui.app import KabalApp
from kabal.ui.xps_fit_step import status_parts
from kabal.ui.xps_fit_templates import CHOOSE, PRUNE_LABEL, THIS_SAMPLE, FitTemplateBox
from tests.test_xps_templates import LIB, _key, _s2p_sample
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)

TEMPLATE = "S 2p, 2 states"


def _series(app: KabalApp) -> tuple[XpsStore, list[str]]:  # noqa: F811
    """Four samples: three with S 2p at PE 27 eV (the first one seeded, fitted and saved as a template), one at PE 40 eV only."""
    store = XpsStore(app.catalog)
    store.save_state_names(LIB)
    ids = [_s2p_sample(store, "B21_prist_01"), _s2p_sample(store, "B21_050V_Dch_01"), _s2p_sample(store, "B21_21V_Ch_01", ps4=False),
           _s2p_sample(store, "B21_pe40_01", pe=40.0)]  # fmt: skip
    store.seed_states(ids[0], _key(store, ids[0]), 0.3)
    store.run_fit(ids[0], _key(store, ids[0]))
    store.save_fit_template(ids[0], _key(store, ids[0]), TEMPLATE)
    return store, ids


def _open(app: KabalApp, src: str, ticked: list[str]) -> object:  # noqa: F811
    app.experiment_view.ticked_xps = lambda: list(ticked)
    app._open_xps(src)
    sec = app.experiment_view._xps
    sec.select_region_label("S 2p")
    sec.steps.value = "③ Fit"
    sec._draw()
    return sec.fit_step


def _no_context() -> None:
    raise AssertionError("a new card does not read its context")


def test_prune_is_on_in_every_new_card() -> None:
    box = FitTemplateBox(_no_context)  # type: ignore[arg-type]
    assert box.prune.value is True and box.prune.name == PRUNE_LABEL
    assert box.target.value == THIS_SAMPLE and not box.checklist.panel.visible
    cmp = FitTemplateBox(_no_context, can_save=False)  # type: ignore[arg-type]
    assert cmp.target.value == CHOOSE and cmp.checklist.panel.visible and cmp.prune.value is True


def test_apply_template_to_this_sample_only(app: KabalApp) -> None:  # noqa: F811
    store, ids = _series(app)
    fs = _open(app, ids[1], ticked=ids)  # every sample ticked in the Library: "This sample" still means the one shown
    box = fs.templates
    assert box.prune.value and box.target.value == THIS_SAMPLE and box.select.value == TEMPLATE
    box.preview_btn.clicks += 1
    assert box.apply_btn.visible and box.apply_btn.name == "Apply to 1 sample" and "B21_050V_Dch_01" in box.table.object
    box.apply_btn.clicks += 1
    assert "applied and fitted in 1 sample" in box.table.object
    assert store.fit_model(ids[1], _key(store, ids[1])).components  # the sample shown is fitted
    assert not store.fit_model(ids[2], _key(store, ids[2])).components  # the other ticked samples are not touched


def test_choose_samples_checklist_pretick_select_all_none_and_greyed(app: KabalApp) -> None:  # noqa: F811
    _store, ids = _series(app)
    fs = _open(app, ids[0], ticked=[ids[0], ids[1], ids[3]])
    box = fs.templates
    box.target.value = CHOOSE
    assert box.checklist.panel.visible
    assert sorted(box.checklist.checks.options.values()) == sorted(ids[:3])  # the PE-40 sample is not in the list
    assert sorted(box.checklist.value) == sorted(ids[:2])  # pre-ticked from the Library ticks (the PE-40 tick is dropped)
    greyed = box.checklist.greyed.object
    assert "B21_pe40_01" in greyed and "only at PE 40 eV, not 27 eV" in greyed and "#9ca3af" in greyed
    box.checklist.all_btn.clicks += 1
    assert sorted(box.checklist.value) == sorted(ids[:3])
    box.checklist.none_btn.clicks += 1
    assert box.checklist.value == []
    box.preview_btn.clicks += 1
    assert "Tick at least one sample" in box.table.object and not box.apply_btn.visible
    box.checklist.checks.value = [ids[1], ids[2]]
    box.preview_btn.clicks += 1
    assert box.apply_btn.name == "Apply to 2 samples"
    box.select.param.trigger("value")  # the same template again: the user's ticks are kept
    assert sorted(box.checklist.value) == sorted([ids[1], ids[2]])
    # "Apply this fit model": the same checklist (the source itself left out), pre-ticked from the Library ticks
    tr = fs.transfer
    tr.refresh()
    assert sorted(tr.checklist.checks.options.values()) == sorted(ids[1:3]) and tr.checklist.value == [ids[1]]
    assert "B21_pe40_01" in tr.checklist.greyed.object


def test_preview_marks_the_primary_analysis(app: KabalApp) -> None:  # noqa: F811
    store, ids = _series(app)
    store.duplicate_analysis(ids[2], name="Second try")  # B21_21V_Ch_01: its active analysis is not the primary one
    fs = _open(app, ids[0], ticked=ids[:3])
    box = fs.templates
    box.target.value = CHOOSE
    box.preview_btn.clicks += 1
    t = box.table.object
    assert t.count("kabal-xps-target-primary") == 2  # B21_prist_01 and B21_050V_Dch_01 work in their ★ primary analysis
    assert "“Second try”" in t and "★ primary" in t
    tr = fs.transfer
    tr.refresh()
    tr.checklist.all_btn.clicks += 1
    tr.preview_btn.clicks += 1
    p = tr.table.object
    assert p.count("kabal-xps-target-primary") == 1 and "“Second try”" in p  # B21_050V_Dch_01 ★; B21_21V_Ch_01 not
    assert "primary analyses are not changed" not in p and "active analysis" in p
    assert "never into its ★ primary" not in tr.intro.object


def test_project_fwhm_max_of_1_5_flags_a_component_without_own_bounds() -> None:
    """A "P 2p #n" component (from Detect or + Add: no bounds of its own) at FWHM 1.5 with the project's Largest FWHM = 1.5."""
    m = FitModel([Component("c1", "P 2p #1", 132.0, fwhm=0.9, area=900.0), Component("c2", "P 2p #2", 133.3, fwhm=1.5, area=500.0),
                  Component("c3", "P 2p #3", 127.4, fwhm=1.5, area=300.0)])  # fmt: skip
    hits = components_at_limit(m, 120.0, 140.0, FitLimits(fwhm_min=0.5, fwhm_max=1.5))
    assert hits == {"c2": ["FWHM max"], "c3": ["FWHM max"]}
    assert status_parts(m, m.components[1], hits["c2"], False) == (["free"], ["FWHM at limit ⚠"])
    assert components_at_limit(m, 120.0, 140.0, FitLimits()) == {}  # the default 6 eV: 1.5 is not a limit
