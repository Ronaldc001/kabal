"""Spectrum filter of the EIS workspace and the compact card that follows Cycles / Direction (Phase 9b.3)."""

from __future__ import annotations

from pathlib import Path

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.experiment_view import ExperimentView
from tests.evolution_fixtures import create_evolution_experiment


def _setup(tmp_path: Path) -> tuple[ProjectDatabase, CatalogManager, ExperimentView, list]:
    db = ProjectDatabase.create_new(tmp_path / "filter.batdb")
    catalog = CatalogManager(db)
    specs = create_evolution_experiment(catalog, "EXP-F", "Cell F")
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-F")
    return db, catalog, view, specs


def _card_labels(view: ExperimentView) -> list[str]:
    return [t.name for t in view._eis_pane.object.data if t.mode == "lines+markers"]


def _ids(view: ExperimentView) -> list[str]:
    return [s.spectrum_id for s in view._chosen_eis_specs()]


def test_card_has_no_selector_and_follows_cycles_and_direction(tmp_path: Path) -> None:
    db, _, view, specs = _setup(tmp_path)
    try:
        assert not hasattr(view, "_card_eis_mode_btn")
        # Cycles All + Direction Both: every spectrum, Before cycling included
        assert len(_card_labels(view)) == 7
        assert view._card_eis_status.object == "7 spectra · incl. Before cycling · all cycles"
        view._direction_mode_btn.value = "Discharge"
        assert [s.spectrum_id for s in view._card_eis_specs()] == [
            specs[1].spectrum_id,
            specs[3].spectrum_id,
            specs[5].spectrum_id,
        ]
        assert view._card_eis_status.object == "3 spectra · after discharge · all cycles"
        view._cycle_mode_btn.value = "Pick..."
        view._pick_input.value = "1-2"
        labels = _card_labels(view)
        assert len(labels) == 2 and all("After discharge" in lbl for lbl in labels)
        assert view._card_eis_status.object == "2 spectra · after discharge · cycles 1–2"
        view._direction_mode_btn.value = "Charge"
        assert all("After charge" in lbl for lbl in _card_labels(view)) and len(_card_labels(view)) == 2
        view._direction_mode_btn.value = "Both"
        view._cycle_mode_btn.value = "One"
        view.current_single_cycle = 3
        view._rerender_active_plots()
        labels = _card_labels(view)
        assert sorted(labels) == sorted(
            f"{k} 3 · {v}" for k, v in (("After discharge", "0.90 V"), ("After charge", "2.00 V"))
        )
        assert view._card_eis_status.object == "2 spectra · after discharge and charge · cycle 3"
    finally:
        db.close()


def test_workspace_opens_initialised_from_the_card(tmp_path: Path) -> None:
    db, _, view, specs = _setup(tmp_path)
    ws = view._eis_ws
    try:
        view._direction_mode_btn.value = "Discharge"
        view._cycle_mode_btn.value = "Pick..."
        view._pick_input.value = "2-3"
        card_ids = [s.spectrum_id for s in view._card_eis_specs()]
        ws.open("Nyquist")
        assert (
            ws.filter_sel.value == "After discharge" and ws.mode_btn.value == "Pick..." and ws.pick_input.value == "2-3"
        )
        assert _ids(view) == card_ids == [specs[3].spectrum_id, specs[5].spectrum_id]
        # the workspace keeps its own finer controls: One / Pick inside the filter
        ws.mode_btn.value = "All"
        assert len(_ids(view)) == 3
        view.collapse_expanded_plot()
        # closed again: the card follows Cycles / Direction as before
        assert [s.spectrum_id for s in view._chosen_eis_specs()] == card_ids
    finally:
        db.close()


def test_first_open_keeps_the_saved_filter_when_the_card_is_at_defaults(tmp_path: Path) -> None:
    db, catalog, _view, _ = _setup(tmp_path)
    try:
        catalog.set_meta("eis_filter_mode", "After charge")
        view2 = ExperimentView(catalog=catalog)
        view2.set_active_experiment("EXP-F")
        view2._eis_ws.open("Nyquist")
        assert view2._eis_ws.filter_sel.value == "After charge" and len(_ids(view2)) == 3
    finally:
        db.close()


def test_filter_applies_to_every_tab_and_drt(tmp_path: Path) -> None:
    db, _, view, specs = _setup(tmp_path)
    ws, card = view._eis_ws, view._drt_card
    try:
        ws.open("Nyquist")
        assert len(_ids(view)) == 7
        ws.filter_sel.value = "After charge"
        expected = [specs[2].spectrum_id, specs[4].spectrum_id, specs[6].spectrum_id]
        assert _ids(view) == expected
        assert len([t for t in ws.pane.object.data if t.mode == "lines+markers"]) == 3  # Nyquist
        ws.select_tab("Bode")
        assert {t.name for t in ws.pane.object.data if t.name} <= {view._eis_derived_labels[i] for i in expected}
        ws.select_tab("KK")
        assert len([t for t in ws.pane.object.data if t.mode == "lines+markers"]) == 6  # 3 spectra x (Re, Im)
        ws.select_tab("DRT")
        assert [s.spectrum_id for s in card.shown_specs()] == expected
        assert ws.match_label.object == "3 spectra match"
        ws.filter_sel.value = "Before cycling"
        assert _ids(view) == [specs[0].spectrum_id] and ws.match_label.object == "1 spectrum matches"
        ws.filter_sel.value = "All"
        assert len(_ids(view)) == 7 and not ws.match_label.visible
    finally:
        db.close()


def test_potential_window_and_combination_with_selection_and_persistence(tmp_path: Path) -> None:
    db, catalog, view, specs = _setup(tmp_path)
    ws = view._eis_ws
    try:
        ws.open("Nyquist")
        ws.filter_sel.value = "Potential window"
        assert ws.window_target.visible and ws.window_tol.visible
        assert ws.match_label.object == "Enter the target E_dc (V)"
        ws.window_target.value = "2.0"
        ws.window_tol.value = "0.1"
        assert ws.match_label.object == "3 spectra match"  # the three after-charge spectra are at 2.00 V
        assert _ids(view) == [specs[2].spectrum_id, specs[4].spectrum_id, specs[6].spectrum_id]
        ws.window_target.value = "1.25"
        ws.window_tol.value = "0.4"  # 0.85 .. 1.65 V: discharge (0.9 V) and the before-cycling spectrum (1.6 V)
        assert ws.match_label.object == "4 spectra match"
        # filter first, then the selection: One #2 of the 4 filtered spectra
        ws.mode_btn.value = "One"
        view.eis_current_single_idx = 2
        view._render_eis_plot()
        assert _ids(view) == [specs[1].spectrum_id]
        ws.mode_btn.value = "Pick..."
        ws.pick_input.value = "3-4"
        assert _ids(view) == [specs[3].spectrum_id, specs[5].spectrum_id]
        ws.window_target.value = "9"
        assert ws.match_label.object == "0 spectra match" and _ids(view) == []
        ws.window_target.value = "1.25"
        # saved per project
        assert catalog.get_meta("eis_filter_mode") == "Potential window"
        assert (
            float(catalog.get_meta("eis_filter_target_V")) == 1.25
            and float(catalog.get_meta("eis_filter_tol_V")) == 0.4
        )
        view2 = ExperimentView(catalog=catalog)
        assert (
            view2.eis_filter.mode == "Potential window"
            and view2.eis_filter.target_V == 1.25
            and view2.eis_filter.tol_V == 0.4
        )
    finally:
        db.close()


def test_filter_is_loaded_when_the_project_is_attached_later(tmp_path: Path) -> None:
    """The app creates the view first and attaches the project afterwards: the saved filter must still be found."""
    db, catalog, _view, _ = _setup(tmp_path)
    try:
        catalog.set_meta("eis_filter_mode", "Potential window")
        catalog.set_meta("eis_filter_target_V", "1.25")
        catalog.set_meta("eis_filter_tol_V", "0.4")
        late = ExperimentView(catalog=None)
        assert late.eis_filter.mode == "All"
        late.set_catalog(catalog)
        assert (late.eis_filter.mode, late.eis_filter.target_V, late.eis_filter.tol_V) == (
            "Potential window",
            1.25,
            0.4,
        )
        late.set_catalog(None)
        assert late.eis_filter.mode == "All"
    finally:
        db.close()


def test_marker_preferences_are_loaded_when_the_project_is_attached_later(tmp_path: Path) -> None:
    """Saved frequency-marker defaults reach views built before the project is attached (Experiment and Compare)."""
    from kabal.ui.compare_view import CompareView

    db, catalog, _view, _ = _setup(tmp_path)
    try:
        catalog.set_meta("eis_freq_marker_mode", "Custom")
        catalog.set_meta("eis_freq_custom_list", "10 kHz, 100 Hz")
        catalog.set_meta("eis_freq_label_on", "All shown spectra")
        catalog.set_meta("eis_frequency_markers", "1 kHz, 1 Hz")
        late = ExperimentView(catalog=None)
        assert late.eis_freq_marker_mode == "None" and late.eis_freq_label_on == "First spectrum only"
        late.set_catalog(catalog)
        assert (
            late.eis_freq_marker_mode,
            late.eis_freq_custom_list,
            late.eis_freq_label_on,
            late.eis_freq_markers,
        ) == ("Custom", "10 kHz, 100 Hz", "All shown spectra", "1 kHz, 1 Hz")
        ws = late._eis_ws  # the workspace widgets show the loaded state
        assert ws.freq_mode_sel.value == "Custom" and ws.custom_freq_input.value == "10 kHz, 100 Hz"
        assert ws.freq_label_on_sel.value == "All shown spectra" and ws.custom_freq_input.visible
        late.set_catalog(None)  # another project without saved defaults: back to the defaults
        assert late.eis_freq_marker_mode == "None" and ws.freq_mode_sel.value == "None"

        cmp_view = CompareView(catalog=None)
        assert cmp_view.eis_freq_marker_mode == "None"
        cmp_view.catalog = catalog
        cmp_view.load_eis_preferences()
        assert (
            cmp_view.eis_freq_marker_mode,
            cmp_view.eis_freq_custom_list,
            cmp_view.eis_freq_label_on,
            cmp_view.eis_freq_markers,
        ) == ("Custom", "10 kHz, 100 Hz", "All shown spectra", "1 kHz, 1 Hz")
        assert (cmp_view._eis_opts.freq_mode_sel.value, cmp_view._eis_opts.custom_freq_input.value) == (
            "Custom",
            "10 kHz, 100 Hz",
        )  # the shared marker widgets
    finally:
        db.close()


def test_compare_spectra_filter_applies_to_every_compared_experiment(tmp_path: Path) -> None:
    """Compare has the workspace's Spectra filter (the same widgets); Cycles still selects within what the filter keeps."""
    from kabal.ui.compare_view import CompareView

    db = ProjectDatabase.create_new(tmp_path / "cmp_filter.batdb")
    catalog = CatalogManager(db)
    specs_a = create_evolution_experiment(catalog, "EXP-A", "Cell A")
    create_evolution_experiment(catalog, "EXP-B", "Cell B")
    view = CompareView(catalog=catalog)
    try:
        view.set_selected_experiments(["EXP-A", "EXP-B"])
        view._one_plot_selector.value = "Nyquist"

        def curves() -> list[str]:
            return [t.name for t in view._one_plot_pane.object.data if t.mode == "lines+markers"]

        assert len(curves()) == 14 and view._spectra_filter.box.visible and not view._spectra_filter.match_label.visible
        view._spectra_filter.filter_sel.value = "After charge"  # the widget a user changes
        assert view.eis_filter.mode == "After charge"
        assert len(curves()) == 6  # 3 per experiment
        assert view._spectra_filter.match_label.object == "6 spectra match" and view._spectra_filter.match_label.visible
        assert {e["spectrum_id"] for e in view._eis_overlay_entries()} >= {specs_a[2].spectrum_id}
        assert len(view._eis_overlay_entries()) == 6  # the DRT overlay follows the same filter
        view._spectra_filter.filter_sel.value = "Before cycling"
        assert len(curves()) == 2 and view._spectra_filter.match_label.object == "2 spectra match"
        view._spectra_filter.filter_sel.value = "Potential window"
        assert (
            view._spectra_filter.window_target.visible
            and view._spectra_filter.match_label.object == "Enter the target E_dc (V)"
        )
        view._spectra_filter.filter_sel.value = "All"
        assert len(curves()) == 14 and not view._spectra_filter.match_label.visible
        view._one_plot_selector.value = "Profile"
        assert not view._spectra_filter.box.visible  # cycling plots do not show it
    finally:
        db.close()
