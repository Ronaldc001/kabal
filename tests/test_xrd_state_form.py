"""2026-11-20 (item 4): "State" and "Cycle" in the XRD scan properties form, one stored value shared with the scan's chips and the
Library's "Set state…" action."""

from __future__ import annotations

from kabal.core.xrd.evolution import state_of
from kabal.storage.xrd import XrdStore
from kabal.ui.app import KabalApp
from kabal.ui.library_actions import apply_state
from tests.test_xrd_ui import _by_name, app  # noqa: F401  (fixture)


def _open(a: KabalApp, name: str):
    ev = a.experiment_view
    ev.set_active_experiment("EXP-0001")
    sec = ev._xrd
    sec.scan_select.value = _by_name(a, name)
    sec.open_workspace()
    return sec.scan_view


def test_state_and_cycle_in_the_form_chips_and_library_share_one_value(app: KabalApp) -> None:  # noqa: F811
    sv = _open(app, "pristine")
    sid = sv.scan_id
    store = XrdStore(app.catalog)
    assert sv.p_state in sv.props_box.objects and sv.p_cycle in sv.props_box.objects
    # the form stores at once
    sv.p_state.value = "discharged"
    assert state_of(store.require_scan(sid).meta) == "discharged" and sv.state_chips.state_menu.name == "Discharged"
    sv.p_cycle.value = 3
    assert store.require_scan(sid).cycle == 3 and sv.state_chips.cycle_menu.name == "C3"
    # a chip pick moves the form
    sv._state_picked("charged")
    assert sv.p_state.value == "charged" and state_of(store.require_scan(sid).meta) == "charged"
    # the Library's "Set state…" moves both
    apply_state(app.catalog, [], [sid], "pristine")
    app._on_library_edited("1 scan updated")
    assert sv.p_state.value == "pristine" and sv.state_chips.state_menu.name == "Pristine"
    # unknown is amber
    sv.p_state.value = "unknown"
    assert sv.p_state.stylesheets and "#fef3c7" in sv.p_state.stylesheets[0]
