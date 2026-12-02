"""Phase 9b.1 item 5: DRT overlay of the compared experiments (same spectrum rule, same lambda)."""

from __future__ import annotations

from pathlib import Path

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.compare_view import CompareView
from kabal.ui.plot_style import OKABE_ITO_PALETTE
from tests.test_eis_ui import _create_mock_eis_experiment


def _setup(tmp_path: Path):
    db = ProjectDatabase.create_new(tmp_path / "cmp_drt.batdb")
    catalog = CatalogManager(db)
    _create_mock_eis_experiment(catalog, "EXP-1", "Cell 1", n_spectra=2)
    _create_mock_eis_experiment(catalog, "EXP-2", "Cell 2", n_spectra=1)
    view = CompareView(catalog=catalog)
    view.set_selected_experiments(["EXP-1", "EXP-2"])
    return db, catalog, view


def test_drt_card_present_with_eis_and_absent_without(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "none.batdb")
    catalog = CatalogManager(db)
    catalog.create_experiment(experiment_id="EXP-9", name="Cycling only")
    view = CompareView(catalog=catalog)
    view.set_selected_experiments(["EXP-9"])
    assert "DRT" not in view._one_plot_selector.options  # no spectra: no DRT plot type
    db.close()

    db2, _, view2 = _setup(tmp_path)
    try:
        assert "DRT" in view2._one_plot_selector.options
        assert view2._drt_cmp.hint.visible and not view2._drt_cmp.pane.visible
        view2._one_plot_selector.value = "DRT"
        assert "Not computed" in view2._drt_cmp.status.object
    finally:
        db2.close()


def test_overlay_uses_same_spectrum_rule_and_per_experiment_colors(tmp_path: Path) -> None:
    db, _, view = _setup(tmp_path)
    try:
        sel = view._eis_overlay_entries()
        assert len(sel) == 3  # all spectra of both experiments
        assert {s["color"] for s in sel} == {OKABE_ITO_PALETTE[0], OKABE_ITO_PALETTE[1]}
        assert all(("Cell 1" in s["label"]) or ("Cell 2" in s["label"]) for s in sel)
        # same filter as the Nyquist overlay: cycle One -> one spectrum per experiment
        view.cycle_mode = "One"
        view.current_single_cycle = 1
        assert len(view._eis_overlay_entries()) == 2
    finally:
        db.close()


def test_compute_overlays_all_selected_with_one_lambda(tmp_path: Path) -> None:
    db, _, view = _setup(tmp_path)
    card = view._drt_cmp
    try:
        card.compute()
        assert card.pane.visible and "3 of 3 computed" in card.status.object
        fig = card.pane.object
        main = [t for t in fig.data if t.mode == "lines"]
        assert len(main) == 3
        assert {t.line.color for t in main} == {OKABE_ITO_PALETTE[0], OKABE_ITO_PALETTE[1]}
        lams = {round(e.result.lam, 12) for e in card.entries.values()}
        assert len(lams) == 1 and all(e.result.lambda_criterion == "manual" for e in card.entries.values())
        assert "median of 3 optima" in card.readout.object
        # peaks are off by default in the overlay, can be switched on
        assert not [t for t in fig.data if t.mode and "markers" in t.mode and t.hovertemplate]
        card.peaks_chk.value = True
        assert [t for t in card.pane.object.data if t.mode and "markers" in t.mode and t.hovertemplate]
    finally:
        db.close()


def test_cached_results_shown_after_refresh_and_manual_lambda(tmp_path: Path) -> None:
    db, _, view = _setup(tmp_path)
    card = view._drt_cmp
    try:
        card.compute()
        card.pane.object = None
        card.refresh()  # every spectrum cached -> drawn again without computing
        assert card.pane.object is not None and "cached" in card.status.object
        card.lambda_sel.value = "Manual"
        assert card.lambda_input.visible and not card.same_lambda_chk.visible
        card.lambda_input.value = "bad"
        card.compute()
        assert "Invalid" in card.status.object
        card.lambda_input.value = "1e-3"
        card.compute()
        assert "λ = 0.001 (Manual)" in card.readout.object
    finally:
        db.close()


def test_kk_exclusion_option_changes_input(tmp_path: Path) -> None:
    db, catalog, view = _setup(tmp_path)
    card = view._drt_cmp
    try:
        sid = card.selection[0]["spectrum_id"] if card.selection else view._eis_overlay_entries()[0]["spectrum_id"]
        catalog.con.execute(
            "UPDATE eis_points SET z_re_Ohm = z_re_Ohm * 1.5 WHERE spectrum_id = ? AND point_index = 10", [sid]
        )
        catalog.set_kk_threshold_pct(5.0)
        svc = card.service()
        svc.invalidate()
        card.mode_btn.value = "Any point"  # the outlier (point 10) is interior: "Only from the ends" keeps it
        card.exclude_chk.value = True
        assert card.threshold_input.value == "5.0" and card.kk_options().threshold_pct == 5.0
        card.compute()
        entry = card.entries[sid]
        assert entry.excluded_count >= 1 and entry.kk_threshold_pct == 5.0 and entry.kk_exclude_mode == "any"
    finally:
        db.close()


def test_one_plot_offers_nyquist_bode_and_drt_with_the_same_spectrum_rule(tmp_path: Path) -> None:
    db, _, view = _setup(tmp_path)
    try:
        assert list(view._one_plot_selector.options) == [
            "Profile",
            "dQ/dV",
            "Capacity & CE",
            "Retention",
            "Nyquist",
            "Bode",
            "DRT",
        ]
        view._one_plot_selector.value = "Nyquist"
        nyq = view._one_plot_pane.object
        nyq_names = [t.name for t in nyq.data if t.mode == "lines+markers"]
        view._one_plot_selector.value = "Bode"
        bode = view._one_plot_pane.object
        assert "yaxis2" in bode.layout  # |Z| and phase
        bode_names = {t.name for t in bode.data if t.name}
        assert set(nyq_names) <= bode_names and len(nyq_names) == 3  # same spectra, same labels
        # same cycle filter as Nyquist: cycle One -> one spectrum per experiment
        view.cycle_mode = "One"
        view.current_single_cycle = 1
        view._render_one_plot()
        assert len({t.name for t in view._one_plot_pane.object.data if t.name}) == 2
    finally:
        db.close()


def test_one_plot_drt_overlay_same_lambda_and_controls_move_with_the_plot_type(tmp_path: Path) -> None:
    db, _, view = _setup(tmp_path)
    card = view._drt_cmp
    try:
        view._one_plot_selector.value = "DRT"
        # not computed yet: a message, no curves; the controls are in the One-plot DRT card, not in the Dashboard card
        assert not [t for t in view._one_plot_pane.object.data]
        assert "Compute DRT" in view._one_plot_pane.object.layout.annotations[0].text
        assert view._one_drt_card.visible and card.where == "one"
        assert card.controls in list(card.one_controls_slot) and card.controls not in list(card.dash_controls_slot)
        card.compute()
        fig = view._one_plot_pane.object
        main = [t for t in fig.data if t.mode == "lines"]
        assert len(main) == 3 and {t.line.color for t in main} == {OKABE_ITO_PALETTE[0], OKABE_ITO_PALETTE[1]}
        assert fig is card.fig
        lams = {round(e.result.lam, 12) for e in card.entries.values()}
        assert len(lams) == 1 and "median of 3 optima" in card.readout.object  # one λ for every overlaid spectrum
        # switching the plot type hands the controls back to the Dashboard card
        view._one_plot_selector.value = "Nyquist"
        assert card.where == "dash" and not view._one_drt_card.visible
        assert card.controls in list(card.dash_controls_slot) and card.controls not in list(card.one_controls_slot)
    finally:
        db.close()
