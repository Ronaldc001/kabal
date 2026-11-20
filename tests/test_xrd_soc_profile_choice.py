"""2026-11-20: "Ex-situ XRD at selected states of charge": the help line, the cycling experiment the scans are linked to pre-selected
for the voltage profile, and a note when no scan is linked to one."""

from __future__ import annotations

from kabal.storage.xrd import XrdStore
from kabal.ui.app import KabalApp
from kabal.ui.xrd_compare import SOC_HELP
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)


def test_the_linked_cycling_experiment_is_pre_selected(app: KabalApp) -> None:  # noqa: F811
    # EXP-0001 holds the cycling data and the scans; EXP-0002 has cycling data but no scan
    cv = _to_compare(app, ["EXP-0002", "EXP-0001"])
    x = cv._xrd
    cv._one_plot_selector.value = "XRD vs state of charge"
    assert x._sec_soc.visible and SOC_HELP in x._sec_soc.body.objects[0].object
    assert list(x.prof_exp.options.values()) == ["EXP-0001", "EXP-0002"]  # the linked one first, though ticked second
    assert x.prof_exp.value == "EXP-0001"
    assert "(linked to the scans)" in next(k for k, v in x.prof_exp.options.items() if v == "EXP-0001")
    assert "Pre-selected" in x.prof_note.object and "linked to" in x.prof_note.object
    # a choice of the user is kept while it is offered, and the note says which experiment the scans are linked to
    x.prof_exp.value = "EXP-0002"
    x.sync_scans()
    assert x.prof_exp.value == "EXP-0002" and "The scans are linked to" in x.prof_note.object


def test_a_note_when_no_scan_is_linked_to_a_cycling_experiment(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    store = XrdStore(app.catalog)
    pristine = next(s for s in store.list_scans() if not s.experiment_id)
    cv._one_plot_selector.value = "XRD vs state of charge"
    x.scans.value = [pristine.scan_id]  # only the sample-only scan: linked to nothing
    assert x.prof_exp.value == "EXP-0001"  # still offered (a compared experiment with cycling data), not linked
    assert "None of the scans is linked to a cycling experiment" in x.prof_note.object and "#fef3c7" in x.prof_note.object
