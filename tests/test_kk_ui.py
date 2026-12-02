"""Phase 9b.1 item 3: KK view, options panel, exclusion and hollow flagged points in the EIS card."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.analysis import lin_kk
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.experiment_view import ExperimentView
from kabal.ui.kk_panel import c0_evidence_text, kk_summary_html
from tests.test_eis_ui import _create_mock_eis_experiment


def _setup(tmp_path: Path, n_spectra: int = 2, outlier: bool = True):
    db = ProjectDatabase.create_new(tmp_path / "kk_ui.batdb")
    catalog = CatalogManager(db)
    _, spectra = _create_mock_eis_experiment(catalog, "EXP-KK", "Cell KK", n_spectra=n_spectra)
    if outlier:
        # break Kramers-Kronig consistency at point 10 of the first spectrum only
        catalog.con.execute(
            "UPDATE eis_points SET z_re_Ohm = z_re_Ohm * 1.5 WHERE spectrum_id = ? AND point_index = 10",
            [spectra[0].spectrum_id],
        )
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-KK")
    return db, catalog, view, spectra


def _marker_symbols(fig, trace_idx: int = 0):
    sym = fig.data[trace_idx].marker.symbol
    return list(sym) if sym is not None and not isinstance(sym, str) else []


def test_c0_evidence_text_auto_and_forced() -> None:
    off = c0_evidence_text({"mode": "auto", "resolved": False, "phase_ratio": 0.12, "tail_rising": True})
    assert off.startswith("Off") and "0.12" in off and "shape gates failed" in off
    on = c0_evidence_text(
        {
            "mode": "auto",
            "resolved": True,
            "phase_ratio": 2.56,
            "tail_rising": True,
            "fit_gain": 0.9,
            "cap_term_rel": 0.8,
        }
    )
    assert on.startswith("On") and "fit gain = 0.90" in on and f"{lin_kk.CAP_MIN_GAIN:g}" in on
    assert c0_evidence_text({"mode": "on", "resolved": True}) == "On (set by user)"
    assert c0_evidence_text({"mode": "off", "resolved": False}) == "Off (set by user)"


def test_kk_summary_text() -> None:
    rows = [
        {"label": "A", "n_pass": 48, "n_total": 51, "m": 20, "mu": 0.87},
        {"label": "B", "error": "boom"},
    ]
    txt = kk_summary_html(rows, 1.0, excluded=True)
    assert "48 of 51 points pass" in txt and "Lin-KK failed" in txt and "excluded" in txt


def test_kk_view_shows_residuals_and_summary(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path)
    try:
        ws = view._eis_ws
        ws.open("KK")
        fig = ws.pane.object
        assert view.eis_tab == "KK" and ws.section_kk.visible
        assert fig.layout.yaxis.title.text == "Re residual (%)" and fig.layout.yaxis2.title.text == "Im residual (%)"
        # two spectra x (Re, Im) traces
        assert len([t for t in fig.data if t.mode == "lines+markers"]) == 4
        thr_lines = [s for s in fig.layout.shapes if s.line.dash == "dash"]
        assert len(thr_lines) == 4  # +-threshold on both subplots
        assert view._kk_summary_pane.visible
        assert "points pass in total" in view._kk_summary_pane.object
        assert "of 51 points pass" in view._kk_summary_pane.object
        # the outlier of spectrum 1 is hollow in the KK view
        assert "circle-open" in _marker_symbols(fig, 0)
        ws.select_tab("Nyquist")
        assert not ws.section_kk.visible  # the summary lives in the KK section, hidden on the other tabs
        assert view._eis_pane.object.layout.yaxis.scaleanchor == "x"  # the card is always Nyquist
    finally:
        db.close()


def test_threshold_choices_custom_and_persistence(tmp_path: Path) -> None:
    db, catalog, view, _ = _setup(tmp_path)
    try:
        panel = view._kk_panel
        assert panel.opts.threshold_pct == 1.0
        panel.threshold_btn.value = "0.5 %"
        assert panel.opts.threshold_pct == 0.5 and catalog.get_kk_threshold_pct() == 0.5
        panel.threshold_btn.value = "Custom"
        panel.custom_input.value = "3"
        assert panel.opts.threshold_pct == 3.0 and catalog.get_kk_threshold_pct() == 3.0
        panel.custom_input.value = "abc"  # invalid: surfaced, not silent, options unchanged
        assert panel.error.visible and panel.opts.threshold_pct == 3.0
        # a new view on the same project picks the saved threshold up
        view2 = ExperimentView(catalog=catalog)
        view2.set_active_experiment("EXP-KK")
        assert view2._kk_panel.opts.threshold_pct == 3.0 and view2._kk_panel.threshold_btn.value == "Custom"
    finally:
        db.close()


def test_flagged_points_hollow_then_excluded(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path)
    try:
        # 5 %: the clean single-RC mock fits to ~1.4 % max (M=9), so only the injected outlier is flagged
        view._kk_panel.threshold_btn.value = "5 %"
        fig = view._eis_pane.object  # Nyquist, not excluded
        syms = _marker_symbols(fig, 0)
        n_hollow = syms.count("circle-open")
        assert n_hollow >= 1 and len(syms) == 51
        assert _marker_symbols(fig, 1) == []  # clean spectrum: plain filled markers
        # 2026-12-02: excluded points stay in the plots, drawn hollow; the outlier (point 10) is interior, so the default
        # "Only from the ends" keeps it (filled), "Any point" excludes it (hollow)
        view._kk_panel.exclude_chk.value = True
        assert view._kk_panel.mode_row.visible and view._kk_panel.opts.exclude_mode == "ends"
        fig2 = view._eis_pane.object
        assert len(fig2.data[0].x) == 51 and _marker_symbols(fig2, 0).count("circle-open") == 0
        assert view._kk_panel.count_pane.visible and "excluded 0 of 51" in view._kk_panel.count_pane.object
        view._kk_panel.mode_btn.value = "Any point"
        fig3 = view._eis_pane.object
        assert len(fig3.data[0].x) == 51 and _marker_symbols(fig3, 0).count("circle-open") == n_hollow
        assert _marker_symbols(fig3, 1) == [] and len(fig3.data[1].x) == 51
        assert f"excluded {n_hollow} of 51" in view._kk_panel.count_pane.object
        assert "excluded" in view._kk_summary_pane.object or not view._kk_summary_pane.visible
        view._eis_ws.open("Bode")
        bode = view._eis_ws.pane.object.data[0]
        assert len(bode.x) == 51 and list(bode.marker.symbol).count("circle-open") == n_hollow  # Bode too
        view._eis_ws.select_tab("KK")
        kk_fig = view._eis_ws.pane.object
        assert list(kk_fig.data[0].marker.symbol).count("circle-open") == n_hollow  # and the KK residuals
        view._kk_panel.exclude_chk.value = False
        assert len(view._eis_pane.object.data[0].x) == 51
    finally:
        db.close()


def test_c0_selector_and_evidence(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path, outlier=False)
    try:
        view._eis_ws.open("KK")
        ev = view._kk_panel.evidence.object
        assert "Series C0 decision" in ev and "phase ratio" in ev  # Auto shows why
        view._kk_panel.c0_btn.value = "On"
        assert view._kk_panel.opts.c0_mode == "on"
        assert "On (set by user)" in view._kk_panel.evidence.object
        view._kk_panel.c0_btn.value = "Off"
        assert "Off (set by user)" in view._kk_panel.evidence.object
        view._kk_panel.fit_sel.value = "imag (stricter)"
        assert view._kk_panel.opts.fit_type == "imag"
        view._kk_panel.c_input.value = "0.75"
        assert view._kk_panel.opts.c == pytest.approx(0.75)
        view._kk_panel.c_input.value = "1.5"  # invalid
        assert view._kk_panel.error.visible and view._kk_panel.opts.c == pytest.approx(0.75)
        assert np.isfinite(view._eis_ws.pane.object.layout.yaxis.range[0])
    finally:
        db.close()


def test_workspace_sections_hold_the_controls(tmp_path: Path) -> None:
    """Shared controls, the per-tab sections and the KK options live in the workspace side panel."""
    db, _, view, _ = _setup(tmp_path, outlier=False)
    try:
        ws = view._eis_ws
        shared = list(ws.shared_box.select())
        for widget in (
            ws.mode_btn,
            ws.pick_input,
            ws.area_chk,
            view._kk_panel.threshold_btn,
            view._kk_panel.exclude_chk,
        ):
            assert widget in shared
        nyq = list(ws.section_nyquist.select())
        for widget in (
            ws.equal_axes_chk,
            ws.exclude_neg_chk,
            ws.max_z_input,
            ws.freq_mode_sel,
            ws.freq_label_on_sel,
            ws.save_markers_btn,
        ):
            assert widget in nyq
        kk = list(ws.section_kk.select())
        for widget in (view._kk_panel.fit_sel, view._kk_panel.c_input, view._kk_panel.c0_btn, view._kk_summary_pane):
            assert widget in kk
        drt = list(ws.section_drt.select())
        for widget in (
            view._drt_card.compute_btn,
            view._drt_card.lambda_sel,
            view._drt_card.same_lambda_chk,
            view._drt_card.sens_chk,
            view._drt_card.peaks_chk,
            view._drt_card.exp_spectrum_sel,
        ):
            assert widget in drt
        # only the section of the active tab is visible
        for tab in ("Nyquist", "Bode", "KK", "DRT"):
            ws.open(tab)
            assert [name for name, box in ws.sections.items() if box.visible] == [tab]
    finally:
        db.close()
