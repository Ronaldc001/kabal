"""Phase 9b.1 item 4: DRT card in the Experiment view (compute, cache, selection, lambda, expand)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from kabal.core.analysis import engine
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.ui.drt_card import drt_params_html
from kabal.ui.experiment_view import ExperimentView
from tests.test_eis_ui import _create_mock_eis_experiment


def _setup(tmp_path: Path, n_spectra: int = 2, outlier: bool = False):
    db = ProjectDatabase.create_new(tmp_path / "drt_ui.batdb")
    catalog = CatalogManager(db)
    _, spectra = _create_mock_eis_experiment(catalog, "EXP-D", "Cell D", n_spectra=n_spectra)
    if outlier:
        catalog.con.execute(
            "UPDATE eis_points SET z_re_Ohm = z_re_Ohm * 1.5 WHERE spectrum_id = ? AND point_index = 10",
            [spectra[0].spectrum_id],
        )
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-D")
    return db, catalog, view, spectra


@pytest.fixture()
def count_runs(monkeypatch: pytest.MonkeyPatch):
    calls: list[int] = []
    real = engine.run_drt

    def spy(*a, **k):
        calls.append(1)
        return real(*a, **k)

    from kabal.storage import eis_analysis

    monkeypatch.setattr(eis_analysis.engine, "run_drt", spy)
    return calls


def test_top_axis_ticks_are_fc_of_the_tau_coordinate() -> None:
    import math

    from kabal.ui.eis_analysis_plots import _fc_ticks, _short_hz

    ticks = _fc_ticks([-7.6, 0.7])  # ~8 decades: one tick per decade
    assert ticks and all(label in {"100k", "10k", "1k", "100", "10", "1", "100m", "1M", "10M"} for _, label in ticks)
    mult = {"M": 1e6, "k": 1e3, "m": 1e-3}
    for tau, label in ticks:
        f = float(label[:-1]) * mult[label[-1]] if label[-1] in mult else float(label)
        assert 1.0 / (2 * math.pi * tau) == pytest.approx(f, rel=1e-9)
    assert [lbl for _, lbl in _fc_ticks([-4.0, -3.0])][::-1] == ["200", "500", "1k"]  # narrow: 1-2-5 per decade
    assert [_short_hz(f) for f in (2e6, 5e3, 20.0, 0.1)] == ["2M", "5k", "20", "100m"]


def test_card_hidden_without_spectra_and_visible_with(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "none.batdb")
    catalog = CatalogManager(db)
    catalog.create_experiment(experiment_id="EXP-1", name="Cell 1")
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-1")
    assert view._drt_card.card.visible is False
    db.close()

    db2, _, view2, _ = _setup(tmp_path)
    try:
        assert view2._drt_card.card.visible is True
        assert view2._drt_card.card in list(view2._grid_row_eis)
    finally:
        db2.close()


def test_not_computed_state_then_one_click_compute(tmp_path: Path, count_runs) -> None:
    db, _, view, _ = _setup(tmp_path)
    card = view._drt_card
    try:
        assert card.hint.visible and not card.pane.visible
        assert "Not computed" in card.status.object
        assert card.mode_btn.value == "All" and card.lambda_sel.value == "GCV"
        assert card.same_lambda_chk.value and card.same_lambda_chk.visible  # >1 spectra shown, default ON
        assert card.same_lambda_tip.visible and "median" in card.same_lambda_tip.value

        card.compute_btn.clicks += 1  # one click, defaults only
        assert card.pane.visible and not card.hint.visible
        fig = card.pane.object
        assert "2 of 2 computed" in card.status.object
        assert "median of 2 optima" in card.readout.object  # same lambda default
        assert fig.layout.yaxis.title.text == "γ (Ω)" and "τ (s)" in fig.layout.xaxis.title.text
        assert fig.layout.xaxis2.title.text.startswith("f<sub>c</sub>") and fig.layout.xaxis2.side == "top"
        # per spectrum: main curve + 2 sensitivity curves (+ peaks) ; plus the invisible top-axis trace
        solid = [t for t in fig.data if t.mode == "lines" and t.line.dash != "dash"]
        dashed = [t for t in fig.data if t.mode == "lines" and t.line.dash == "dash"]
        assert len(solid) == 2 and len(dashed) == 4
        peak_traces = [t for t in fig.data if t.mode and "markers" in t.mode and t.hovertemplate]
        assert peak_traces and all("τ =" in t.hovertemplate and "R =" in t.hovertemplate for t in peak_traces)
        assert all("f<sub>c</sub>" in t.hovertemplate for t in peak_traces)
        assert len(count_runs) == 4  # 2 own searches + 2 recomputes at the common lambda
        rows = card.peak_rows()
        assert rows and {r["peak"] for r in rows} >= {"P1"}
        lams = {round(e.result.lam, 12) for e in card.entries.values()}
        assert len(lams) == 1
    finally:
        db.close()


def test_cache_hit_on_new_view_does_not_recompute(tmp_path: Path, count_runs) -> None:
    db, catalog, view, _ = _setup(tmp_path, n_spectra=1)
    try:
        view._drt_card.compute()
        n_first = len(count_runs)
        assert n_first >= 1 and view._drt_card.pane.visible
        view2 = ExperimentView(catalog=catalog)
        view2.set_active_experiment("EXP-D")
        assert view2._drt_card.pane.visible and "cached" in view2._drt_card.status.object
        assert len(count_runs) == n_first  # shown from the cache, nothing recomputed
        view2._drt_card.compute()
        assert len(count_runs) == n_first
    finally:
        db.close()


def test_manual_lambda_and_invalid_input(tmp_path: Path) -> None:
    db, _, view, _ = _setup(tmp_path, n_spectra=1)
    card = view._drt_card
    try:
        card.lambda_sel.value = "Manual"
        assert card.lambda_input.visible and not card.same_lambda_chk.visible
        card.lambda_input.value = "oops"
        card.compute()
        assert "Invalid" in card.status.object and not card.pane.visible
        card.lambda_input.value = "1e-3"
        card.compute()
        assert card.pane.visible and "λ = 0.001 (Manual)" in card.readout.object
        card.lambda_input.value = "-1"
        card.compute()
        assert "Invalid" in card.status.object
    finally:
        db.close()


def test_selection_modes_and_stepper(tmp_path: Path) -> None:
    db, _, view, spectra = _setup(tmp_path, n_spectra=3)
    card = view._drt_card
    try:
        assert len(card.shown_specs()) == 3
        card.mode_btn.value = "One"
        assert card.stepper_box.visible and [s.spectrum_id for s in card.shown_specs()] == [spectra[0].spectrum_id]
        assert not card.same_lambda_chk.visible  # a single spectrum: nothing to share
        card._step(1)
        assert [s.spectrum_id for s in card.shown_specs()] == [spectra[1].spectrum_id]
        assert "2 of 3" in card.stepper_label.object
        card.mode_btn.value = "Pick..."
        card.pick_input.value = "1, 3"
        assert [s.spectrum_id for s in card.shown_specs()] == [spectra[0].spectrum_id, spectra[2].spectrum_id]
        # physical labels are those of the EIS card
        assert card.label_of(spectra[0]) == view._eis_derived_labels[spectra[0].spectrum_id]
    finally:
        db.close()


def test_kk_exclusion_changes_the_drt_input_and_cache_key(tmp_path: Path, count_runs) -> None:
    db, _, view, spectra = _setup(tmp_path, n_spectra=1, outlier=True)
    card = view._drt_card
    try:
        view._kk_panel.threshold_btn.value = "5 %"
        card.compute()
        entry = card.entries[spectra[0].spectrum_id]
        assert entry.excluded_count == 0 and entry.result.n_points == 51
        n = len(count_runs)
        view._kk_panel.exclude_chk.value = True  # DRT input changes -> not cached any more
        assert card.hint.visible and "Not computed" in card.status.object
        card.compute()
        entry2 = card.entries[spectra[0].spectrum_id]
        assert entry2.excluded_count >= 1 and entry2.result.n_points == 51 - entry2.excluded_count
        assert entry2.kk_threshold_pct == 5.0 and len(count_runs) > n
        # toggling back finds the first result in the cache again
        view._kk_panel.exclude_chk.value = False
        assert card.pane.visible and card.entries[spectra[0].spectrum_id].excluded_count == 0
    finally:
        db.close()


def test_expand_shows_criterion_curve_and_parameters(tmp_path: Path) -> None:
    db, _, view, spectra = _setup(tmp_path, n_spectra=2)
    card = view._drt_card
    try:
        card.compute()
        view._expand_plot("drt", "Distribution of Relaxation Times (DRT)")
        assert view.expanded_plot_key == "drt" and card.exp_box.visible
        assert not view._exp_cycling_box.visible and not view._exp_eis_box.visible
        assert view._expanded_plot_pane.object is card.pane.object
        crit = card.exp_criterion_pane.object
        assert crit is not None and len(crit.data) == 2  # curve + marked lambda in use
        assert crit.data[1].x[0] == pytest.approx(card.entries[spectra[0].spectrum_id].result.lam)
        html = card.exp_params.object
        for needle in ("λ in use", "R∞", "L0", "Series C0", "Engine", "τ = 1/(2π f", "Peaks"):
            assert needle in html
        card.exp_spectrum_sel.value = spectra[1].spectrum_id
        assert card.exp_criterion_pane.object.data[1].x[0] == pytest.approx(
            card.entries[spectra[1].spectrum_id].result.lam
        )
        view.collapse_expanded_plot()
        assert view.expanded_plot_key is None
    finally:
        db.close()


def test_params_table_reports_near_limit_and_exclusion(tmp_path: Path) -> None:
    db, _, view, spectra = _setup(tmp_path, n_spectra=1, outlier=True)
    card = view._drt_card
    try:
        view._kk_panel.threshold_btn.value = "5 %"
        view._kk_panel.exclude_chk.value = True
        card.compute()
        entry = card.entries[spectra[0].spectrum_id]
        txt = drt_params_html(entry, "label")
        assert f"excluded {entry.excluded_count} of 51 points" in txt and "5 %" in txt
    finally:
        db.close()


def test_criterion_figure_marks_own_minimum_and_lambda_in_use() -> None:
    from kabal.ui.eis_analysis_plots import build_criterion_figure

    f = np.logspace(-1, 6, 41)
    w = 2 * np.pi * f
    z = 10.0 + 50.0 / (1 + 1j * w * 0.01)
    rng = np.random.default_rng(5)
    zr = z.real * (1 + rng.normal(0, 0.003, len(f)))
    zi = z.imag * (1 + rng.normal(0, 0.003, len(f)))
    res = engine.run_drt(f, zr, zi, c0_mode="off", lambda_mode="gcv", sensitivity=False)
    k = int(np.argmin(res.criterion_values))
    own = float(res.lambda_grid[k])
    assert own == pytest.approx(res.lam)

    fig = build_criterion_figure(res, res.lam, "own")
    assert [t.name for t in fig.data] == [res.lambda_criterion.upper(), "λ in use"]
    assert fig.data[1].x[0] == pytest.approx(own)
    assert fig.data[1].y[0] == pytest.approx(float(res.criterion_values[k]), rel=1e-6)  # on the curve minimum

    common = own * 30.0  # a common lambda that is NOT this spectrum's minimum
    fig2 = build_criterion_figure(res, common, "common")
    names = [t.name for t in fig2.data]
    assert names[-2:] == ["own optimum", "λ in use"]
    own_tr = fig2.data[names.index("own optimum")]
    assert own_tr.x[0] == pytest.approx(own) and own_tr.y[0] == pytest.approx(float(res.criterion_values[k]), rel=1e-6)
    assert fig2.data[-1].x[0] == pytest.approx(common)
    assert "in use" in fig2.layout.title.text and "common" in fig2.layout.title.text