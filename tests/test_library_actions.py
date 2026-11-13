"""Library multi-select action bar: visibility follows the checked items; batch, reference electrode and scan state are applied to all of them."""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core import reference_electrode as rel
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xrd import XrdStore
from kabal.ui import library_actions as la
from kabal.ui.catalog_sidebar import CatalogSidebar
from tests.test_xrd_compare import _scan


@pytest.fixture()
def project(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "bar.batdb")
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-1", name="A", batch="B21", cell_id="ZQ6")
    cat.create_experiment(experiment_id="EXP-2", name="B", batch="B22", cell_id="XCL08")
    store = XrdStore(cat)
    on_exp = store.add_scan(_scan("s1", 28.4, 1), experiment_id="EXP-1")
    free1 = store.add_scan(_scan("f1", 28.5, 2), scan_type="ex-situ")
    free2 = store.add_scan(_scan("f2", 28.6, 3), scan_type="ex-situ")
    yield cat, store, on_exp.scan_id, free1.scan_id, free2.scan_id
    rel.set_custom_offsets({})
    db.close()


def test_the_bar_is_hidden_until_something_is_checked_and_counts_the_selection(project) -> None:
    cat, _store, _on, free1, _free2 = project
    sb = CatalogSidebar(catalog=cat)
    sb.set_checkboxes_visible(True)  # Compare mode: the action bar acts on the ticks shown (Phase 10e)
    bar = sb.action_bar
    assert not bar.panel.visible
    sb.toggle_comparison("EXP-1", True)
    assert bar.panel.visible and "1 selected" in bar.count.object
    sb.toggle_scan_comparison(free1, True)
    assert "2 selected" in bar.count.object
    sb.clear_comparison()
    assert not bar.panel.visible


def test_assign_batch_sets_experiments_and_sample_only_scans(project) -> None:
    cat, store, _on, free1, free2 = project
    n = la.apply_batch(cat, ["EXP-1", "EXP-2"], [free1, free2], "B07")
    assert n == 4
    assert cat.get_experiment("EXP-1")["batch"] == "B07" and cat.get_experiment("EXP-2")["batch"] == "B07"
    assert store.require_scan(free1).batch == "B07" and store.require_scan(free2).batch == "B07"
    la.apply_batch(cat, [], [free1], "")  # blank clears
    assert not store.require_scan(free1).batch


def test_reference_electrode_for_experiments_and_scans_with_an_offset_defined_by_other(project) -> None:
    cat, store, _on, free1, _free2 = project
    la.apply_reference(cat, ["EXP-1"], [free1], "Li-In")
    assert cat.get_experiment("EXP-1")["reference_electrode"] == "Li-In"
    assert store.require_scan(free1).reference_electrode == "Li-In"
    cat.set_reference_offset("Zn", -0.76)  # "Other…" with an offset
    assert rel.offset_vs_li("Zn") == pytest.approx(-0.76) and cat.reference_offsets() == {"Zn": -0.76}
    rel.set_custom_offsets({})
    cat.load_reference_offsets()  # what opening the project does
    assert rel.offset_vs_li("Zn") == pytest.approx(-0.76)
    with pytest.raises(ValueError):
        cat.set_reference_offset("Li-In", 0.1)  # a known reference keeps its fixed offset
    la.apply_reference(cat, ["EXP-1"], [], "")  # clearing makes the experiment inherit the batch default again
    assert cat.get_experiment("EXP-1")["reference_electrode"] in ("", None)


def test_state_applies_to_the_checked_scans_and_the_scans_of_checked_experiments(project) -> None:
    cat, store, on_exp, free1, free2 = project
    assert set(la.scans_for_state(cat, ["EXP-1"], [free1])) == {on_exp, free1}
    assert la.apply_state(cat, ["EXP-1"], [free1], "charged") == 2
    assert store.require_scan(on_exp).meta["state"] == "charged" and store.require_scan(free1).meta["state"] == "charged"
    assert "state" not in store.require_scan(free2).meta
    assert la.apply_state(cat, ["EXP-1"], [free1], "unknown") == 2


def test_apply_from_the_bar_regroups_and_reports(project) -> None:
    cat, store, _on, free1, _free2 = project
    sb = CatalogSidebar(catalog=cat)
    sb.set_checkboxes_visible(True)
    messages: list[str] = []
    sb.on_library_edited = messages.append
    sb.toggle_scan_comparison(free1, True)
    bar = sb.action_bar
    bar.menu.clicked = "Assign batch…"  # the Actions ▾ menu item
    assert bar._batch_editor.visible and not bar._ref_editor.visible
    bar.batch_input.value = "B24"
    bar._apply("batch")
    assert store.require_scan(free1).batch == "B24"
    assert messages == ["Batch set on 1 item"] and not bar._batch_editor.visible


def test_the_bulk_drawer_is_non_modal_and_its_header_follows_the_selection_live(project) -> None:
    """Review round 6: no backdrop over the Library; ticking or unticking while it is open updates "Applies to N selected"."""
    cat, _store, _on, free1, free2 = project
    sb = CatalogSidebar(catalog=cat)
    sb.set_checkboxes_visible(True)
    bar = sb.action_bar
    assert not bar.drawer.modal and "kabal-drawer-nonmodal" in bar.drawer.layer.css_classes
    sb.toggle_scan_comparison(free1, True)
    bar.menu.clicked = "Set state…"
    assert bar.drawer.is_open and "Applies to 1 selected" in bar.drawer.subtitle.object
    sb.toggle_scan_comparison(free2, True)  # the selection stays editable while the drawer is open
    assert bar.drawer.is_open and "Applies to 2 selected" in bar.drawer.subtitle.object
    assert "2 XRD scans" in bar.state_note.object
    sb.toggle_scan_comparison(free2, False)
    assert "Applies to 1 selected" in bar.drawer.subtitle.object
    sb.toggle_scan_comparison(free1, False)  # nothing left: the drawer closes
    assert not bar.drawer.is_open
