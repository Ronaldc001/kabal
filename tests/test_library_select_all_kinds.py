"""2026-11-20: every Library row is tickable in selection mode (sample-only XRD scans and XPS sample entries too), and in Compare.
The select-all box and the group boxes include them; the delete dialog lists them and the delete removes them."""

from __future__ import annotations

from pathlib import Path

import panel as pn
import pytest

from kabal.core.xps.formats_phi import parse_phi_bytes
from kabal.core.xrd.model import ParsedScan, Wavelength
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.xps import XpsStore
from kabal.storage.xrd import XrdStore
from kabal.ui.app import KabalApp
from kabal.ui.tick_all_box import ALL
from tests.xps_fixtures import c1s_survey_spectrum
from tests.xrd_fixtures import synthetic_pattern


def build_project(path: Path) -> Path:
    """An experiment, a sample-only XRD scan and a two-file XPS sample entry, all in batch B25."""
    db = ProjectDatabase.create_new(path)
    cat = CatalogManager(db)
    cat.create_experiment(experiment_id="EXP-0001", batch="B25", cell_id="ZQ6")
    x, y, _ = synthetic_pattern()
    parsed = ParsedScan(name="pristine reagent", two_theta=x, intensity=y, wavelength=Wavelength.from_radiation("Cu", "file"),
                        format="ascii", source_filename="p.xy", file_hash="kinds1")  # fmt: skip
    XrdStore(cat).add_scan(parsed, batch="B25", scan_type="reference")
    store = XpsStore(cat)
    one = c1s_survey_spectrum(282.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    store.add_acquisition(parse_phi_bytes(one, "a.spe"), one, batch="B25")
    two = c1s_survey_spectrum(283.0).replace(b"DefectPosName: B25_035V_Dch_01", b"DefectPosName: B25_prist_01")
    store.add_acquisition(parse_phi_bytes(two, "a2.spe"), two, batch="B25")  # the same sample: one entry, two files
    db.close()
    return path


@pytest.fixture()
def app(tmp_path: Path):
    a = KabalApp(initial_db_path=build_project(tmp_path / "kinds.batdb"))
    yield a
    if a.db is not None:
        a.db.close()


def _ids(app: KabalApp) -> tuple[str, str]:
    scan = XrdStore(app.catalog).list_scans()[0].scan_id
    entry = next(a.acq_id for a in XpsStore(app.catalog).list_acquisitions() if a.is_entry)
    return scan, entry


def test_scan_and_xps_rows_are_tickable_in_compare_and_in_selection_mode(app: KabalApp) -> None:
    sb = app.sidebar
    scan, entry = _ids(app)
    app.mode_switch.value = "Compare"
    sb.rebuild_tree()
    assert sb._scan_checkbox_map[scan].visible and sb._xps_checkbox_map[entry].visible  # Compare can show XRD and XPS
    sb.set_select_mode(True)
    assert set(sb._delete_scan_checkbox_map) == {scan} and set(sb._delete_xps_checkbox_map) == {entry}
    assert not sb._scan_checkbox_map[scan].visible  # the Compare tick gives way to the selection tick
    sb._delete_scan_checkbox_map[scan].value = True
    sb._delete_xps_checkbox_map[entry].value = True
    assert sb.delete_selected_scans == [scan] and sb.delete_selected_xps == [entry]
    assert "2 selected" in sb.selection_count.object and not sb.selection_delete_btn.disabled
    # the select-all box covers every kind of row
    assert sb.tick_all.state != ALL
    sb._tick_all_clicked(None, sb.tick_all.state)
    assert sb.delete_selected_ids == ["EXP-0001"] and sb.delete_selected_scans == [scan] and sb.delete_selected_xps == [entry]
    assert "3 selected" in sb.selection_count.object
    sb._tick_all_clicked(None, ALL)
    assert sb.delete_selection_count() == 0
    # the group box (batch B25) too
    for g in sb._groups:
        if scan in g["scan"]:
            sb._tick_all_clicked(g, "none")
    assert sb.delete_selected_scans == [scan] and sb.delete_selected_xps == [entry]
    sb.set_select_mode(False)
    assert sb.delete_selection_count() == 0


def test_the_dialog_lists_every_kind_and_the_delete_removes_them(app: KabalApp) -> None:
    sb = app.sidebar
    scan, entry = _ids(app)
    sb.set_select_mode(True)
    sb.toggle_delete_selection("EXP-0001", True)
    sb.toggle_delete_item("scan", scan, True)
    sb.toggle_delete_item("xps", entry, True)
    sb._request_delete_selected()
    dlg = app._delete_dialog
    text = " ".join(str(o.object) for o in dlg.select(pn.pane.HTML))
    assert "1 experiment" in text and "1 XRD scan" in text and "pristine reagent" in text and "1 XPS sample" in text
    assert "2 imported files" in text and "Delete 3 items?" in text
    dlg.confirm_input.value_input = "yes"
    dlg.delete_button.clicks += 1
    assert app.catalog.get_experiment("EXP-0001") is None
    assert XrdStore(app.catalog).get_scan(scan) is None and XpsStore(app.catalog).get(entry) is None
    assert sb.select_mode is False
