"""Step ③ "Diagnose residual" in the card (round 1124 night; ``ui/xps_diagnose.py``): the button beside Fit quality, the ranked list in
the side panel, nothing stored until Apply, Apply replaces the fit, Undo puts it back, the list goes away when the fit changes."""

from __future__ import annotations

from dataclasses import replace

import pytest

from kabal.storage.xps import XpsStore
from kabal.ui.app import KabalApp
from kabal.ui.xps_diagnose import option_line, preview_svg
from tests.test_xps_fit_ui import _to_fit
from tests.test_xps_ui import app  # noqa: F401  (the app fixture is used by name)


def _narrow_fit(app: KabalApp):  # noqa: F811
    """The fixture's S 2p (one doublet, FWHM 1.0 eV) fitted with its FWHM locked at 0.6 eV: a W-shaped residual."""
    aid, sec, fs = _to_fit(app)
    store = XpsStore(app.catalog)
    key = sec.current_region
    fs.detect_btn.clicks += 1
    model = store.fit_model(aid, key)
    model.components = [replace(c, fwhm=0.6, fix_fwhm=True) for c in model.components]
    store.set_fit_model(aid, key, model)
    fs.fit_btn.clicks += 1
    return aid, key, sec, fs, store


def test_button_sits_beside_fit_quality_and_needs_a_current_fit(app: KabalApp) -> None:  # noqa: F811
    _aid, _sec, fs = _to_fit(app)
    assert fs.diagnose.button in fs.quality_row.select()
    assert fs.quality in fs.quality_row.objects
    assert fs.diagnose.button.disabled  # no fit yet
    fs.detect_btn.clicks += 1
    assert not fs.diagnose.button.disabled
    fs.on_table_edit("Centre (eV)", 0, "159.0")  # outdated
    assert fs.diagnose.button.disabled


def test_diagnose_lists_options_and_changes_nothing_until_apply(app: KabalApp) -> None:  # noqa: F811
    aid, key, _sec, fs, store = _narrow_fit(app)
    before = store.fit_snapshot(aid, key)
    fs.diagnose.button.clicks += 1
    d = fs.diagnose.diag
    assert d is not None and d.ok and d.features
    assert fs.diagnose.box.visible and "Structured residual" in fs.diagnose.features.object
    assert store.fit_snapshot(aid, key) == before  # nothing stored by diagnosing
    kinds = [o.kind for o in d.options]
    assert "fwhm" in kinds, [(o.label, o.dbic, o.rejected) for o in d.options + d.left_out]
    assert len(fs.diagnose._apply_buttons) == len(d.options)
    # each option row: its label, its numbers, a preview without text
    assert all(o.dbic is None or o.dbic <= -2 for o in d.options)
    svg = preview_svg(*d.options[0].preview)
    assert "<svg" in svg and "<text" not in svg and "<polyline" in svg
    assert "χ²/dof" in option_line(d.options[0])


def test_apply_replaces_the_fit_and_undo_puts_it_back(app: KabalApp) -> None:  # noqa: F811
    aid, key, _sec, fs, store = _narrow_fit(app)
    before = store.fit_snapshot(aid, key)
    fs.diagnose.button.clicks += 1
    d = fs.diagnose.diag
    i = next(k for k, o in enumerate(d.options) if o.kind == "fwhm")
    opt = d.options[i]
    fs.diagnose._apply_buttons[i].clicks += 1
    model, result, why = store.fit_status(aid, key)
    assert result is not None and why is None
    assert model.digest() == opt.result.model.digest()
    assert not model.components[0].fix_fwhm and model.components[0].fwhm == pytest.approx(1.0, abs=0.1)
    assert not fs.diagnose.box.visible  # the list belonged to the old fit
    assert fs.diagnose.applied.visible and "Applied" in fs.diagnose.applied_text.object
    fs.diagnose.undo_btn.clicks += 1
    assert store.fit_snapshot(aid, key) == before
    assert not fs.diagnose.applied.visible


def test_list_goes_away_when_the_fit_changes(app: KabalApp) -> None:  # noqa: F811
    _aid, _key, _sec, fs, _store = _narrow_fit(app)
    fs.diagnose.button.clicks += 1
    assert fs.diagnose.box.visible
    fs.on_table_edit("Centre (eV)", 0, "159.3")
    assert not fs.diagnose.box.visible and fs.diagnose.diag is None


def test_background_option_apply_and_undo_restore_the_background(app: KabalApp) -> None:  # noqa: F811
    aid, key, _sec, fs, store = _narrow_fit(app)
    auto = store.background_result(aid, key)
    # a typed Shirley range (0.4 eV inside the automatic one): "Shirley over the range detected again" is then an option
    store.set_background(aid, key, replace(store.background_spec(aid, key), lo_eV=auto.lo_eV + 0.4, hi_eV=auto.hi_eV - 0.4))
    fs.fit_btn.clicks += 1
    spec_before = store.background_spec(aid, key)
    fs.diagnose.button.clicks += 1
    d = fs.diagnose.diag
    bg = [o for o in d.options + d.left_out if o.kind == "background"]
    labels = [o.label for o in bg]
    assert any("detected again" in s for s in labels) and any("Tougaard" in s for s in labels)
    assert all(o.dbic is None for o in bg)  # never ranked by ΔBIC
    assert all(o.rejected for o in bg if o not in d.options)  # a background left out always says why
    o = next(o for o in bg if "detected again" in o.label)
    assert o.result is not None and o.result.ok
    snap = store.diagnosis_snapshot(aid, key)
    store.apply_diagnosis(aid, key, o)
    assert store.background_spec(aid, key).method == o.background.method
    store.restore_diagnosis(aid, key, snap)
    assert store.background_spec(aid, key) == spec_before
    assert store.fit_snapshot(aid, key) == snap["fit"]
