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


def _setup(tmp_path: Path, n_spectra: int = 2, outlier: bool = False, drt_tab: bool = True):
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
    if drt_tab:
        view._eis_ws.open("DRT")  # the DRT plot is shown in the workspace DRT tab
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


def test_eis_card_hidden_without_spectra_and_no_drt_card_in_grid(tmp_path: Path) -> None:
    db = ProjectDatabase.create_new(tmp_path / "none.batdb")
    catalog = CatalogManager(db)
    catalog.create_experiment(experiment_id="EXP-1", name="Cell 1")
    view = ExperimentView(catalog=catalog)
    view.set_active_experiment("EXP-1")
    assert view._eis_card.visible is False and view._grid_row_eis.visible is False
    db.close()

    db2, _, view2, _ = _setup(tmp_path, drt_tab=False)
    try:
        assert view2._eis_card.visible is True
        assert list(view2._grid_row_eis) == [view2._eis_card]  # the separate DRT card is gone from the grid
    finally:
        db2.close()


def test_not_computed_state_then_one_click_compute(tmp_path: Path, count_runs) -> None:
    db, _, view, _ = _setup(tmp_path)
    card = view._drt_card
    try:
        assert card.hint.visible and not card.pane.visible
        assert "Not computed" in card.status.object
        assert view._eis_drt_status_btn.name == "DRT: not computed"
        assert view.eis_spectrum_mode == "All" and card.lambda_sel.value == "GCV + tol"
        assert card.same_lambda_chk.value and card.same_lambda_chk.visible  # >1 spectra shown, default ON
        assert card.same_lambda_tip.visible and "median" in card.same_lambda_tip.value

        card.compute_btn.clicks += 1  # one click, defaults only
        assert card.pane.visible and not card.hint.visible
        assert view._eis_drt_status_btn.name == "DRT: computed (cached)"
        fig = card.pane.object
        assert "2 of 2 computed" in card.status.object
        assert "median of 2 optima" in card.readout.object  # same lambda default
        assert fig.layout.yaxis.title.text == "γ (Ω)" and "τ (s)" in fig.layout.xaxis.title.text
        assert fig.layout.xaxis2.title.text.startswith("f<sub>c</sub>") and fig.layout.xaxis2.side == "top"
        # several spectra shown: main curves only, no sensitivity curves (they clutter the plot)
        solid = [t for t in fig.data if t.mode == "lines" and t.line.color != "#6b7280"]
        grey = [t for t in fig.data if t.mode == "lines" and t.line.color == "#6b7280"]
        assert len(solid) == 2 and len(grey) == 0
        assert card.sens_chk.disabled
        assert [t.name for t in solid if t.showlegend is not False] == [t.name for t in solid]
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
        assert view2._eis_drt_status_btn.name == "DRT: computed (cached)"  # known on the normal card, before any expand
        view2._eis_ws.open("DRT")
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
    """The DRT follows the view's EIS selection; the card and the workspace show the same state."""
    db, _, view, spectra = _setup(tmp_path, n_spectra=3)
    card, ws = view._drt_card, view._eis_ws
    try:
        assert len(card.shown_specs()) == 3
        ws.open("DRT")
        ws.mode_btn.value = "One"  # the selection lives in the workspace
        assert ws.stepper_box.visible
        assert [s.spectrum_id for s in card.shown_specs()] == [spectra[0].spectrum_id]
        assert not card.same_lambda_chk.visible  # a single spectrum: nothing to share
        ws.next_btn.clicks += 1
        assert [s.spectrum_id for s in card.shown_specs()] == [spectra[1].spectrum_id]
        assert "2 of 3" in ws.stepper_label.object
        ws.mode_btn.value = "Pick..."
        ws.pick_input.value = "1, 3"
        assert view.eis_spectrum_mode == "Pick..." and view.eis_pick_spec == "1, 3"
        assert [s.spectrum_id for s in card.shown_specs()] == [spectra[0].spectrum_id, spectra[2].spectrum_id]
        # physical labels are those of the EIS plots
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
        view._kk_panel.mode_btn.value = "Any point"  # the outlier (point 10) is interior: "Only from the ends" keeps it
        view._kk_panel.exclude_chk.value = True  # DRT input changes -> marked outdated (2026-12-02), not recomputed
        assert len(count_runs) == n and not card.entries and card.hint.visible
        assert "outdated" in card.status.object and card.status_text() == "outdated"
        card.compute()
        assert card.pane.visible and not card.hint.visible and "outdated" not in card.status.object
        entry2 = card.entries[spectra[0].spectrum_id]
        assert entry2.excluded_count >= 1 and entry2.result.n_points == 51 - entry2.excluded_count
        assert entry2.kk_threshold_pct == 5.0 and len(count_runs) > n
        # toggling back finds the first result in the cache again
        view._kk_panel.exclude_chk.value = False
        assert card.pane.visible and card.entries[spectra[0].spectrum_id].excluded_count == 0
    finally:
        db.close()


def test_workspace_drt_tab_shows_criterion_curve_and_parameters(tmp_path: Path) -> None:
    db, _, view, spectra = _setup(tmp_path, n_spectra=2, drt_tab=False)
    card, ws = view._drt_card, view._eis_ws
    try:
        card.compute()
        ws.open("DRT")
        assert view.expanded_plot_key == "eis" and ws.is_open_on("DRT")
        assert [name for name, box in ws.sections.items() if box.visible] == ["DRT"]
        assert card.pane.visible and not ws.pane.visible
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
        assert view.expanded_plot_key is None and not ws.is_open
    finally:
        db.close()


def test_params_table_reports_near_limit_and_exclusion(tmp_path: Path) -> None:
    db, _, view, spectra = _setup(tmp_path, n_spectra=1, outlier=True)
    card = view._drt_card
    try:
        view._kk_panel.threshold_btn.value = "5 %"
        view._kk_panel.mode_btn.value = "Any point"
        view._kk_panel.exclude_chk.value = True
        card.compute()
        entry = card.entries[spectra[0].spectrum_id]
        txt = drt_params_html(entry, "label")
        assert f"excluded {entry.excluded_count} of 51 points" in txt and "5 %" in txt and "any point" in txt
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


def test_criterion_figure_gcv_tolerance_marks_minimum_and_threshold() -> None:
    from kabal.core.analysis.drt import GCV_TOLERANCE
    from kabal.ui.eis_analysis_plots import build_criterion_figure

    f = np.logspace(-1, 6, 41)
    w = 2 * np.pi * f
    z = 10.0 + 50.0 / (1 + 1j * w * 0.01)
    rng = np.random.default_rng(5)
    res = engine.run_drt(
        f, z.real * (1 + rng.normal(0, 0.003, len(f))), z.imag * (1 + rng.normal(0, 0.003, len(f))),
        c0_mode="off", lambda_mode="gcvtol", sensitivity=False,
    )  # fmt: skip
    vals = np.asarray(res.criterion_values)
    k = int(np.argmin(vals))
    assert res.lambda_criterion == "gcvtol" and res.lam >= float(res.lambda_grid[k])
    fig = build_criterion_figure(res, res.lam, "tol")
    names = [t.name for t in fig.data]
    assert "λ in use" in names
    if res.lam > float(res.lambda_grid[k]):
        assert fig.data[names.index("GCV minimum")].x[0] == pytest.approx(float(res.lambda_grid[k]))
        assert "common" not in fig.layout.title.text
    assert fig.layout.shapes[0].y0 == pytest.approx(float(vals[k]) * (1 + GCV_TOLERANCE))


def test_kk_controls_are_one_shared_state_across_tabs(tmp_path: Path, count_runs) -> None:
    db, catalog, view, spectra = _setup(tmp_path, n_spectra=1, outlier=True)
    card, panel, ws = view._drt_card, view._kk_panel, view._eis_ws
    try:
        # the threshold / exclusion widgets are the shared section of the workspace (one set of widgets, one state)
        assert panel.threshold_btn in list(ws.shared_box.select()) and panel.exclude_chk in list(ws.shared_box.select())
        assert panel.threshold_btn.value == "1 %" and not panel.exclude_chk.value
        panel.threshold_btn.value = "5 %"
        assert panel.opts.threshold_pct == 5.0 and catalog.get_kk_threshold_pct() == 5.0

        # "N of M points used" (DRT tab) and the normal-card status line follow
        assert "51 of 51 points used" in card.kk_used.object and "KK-flagged, not excluded" in card.kk_used.object
        assert "(5 %)" in view._eis_kk_status_btn.name and view._eis_kk_status_btn.name.startswith("KK: ")
        card.compute()
        n_runs = len(count_runs)
        assert card._has_computed and n_runs >= 1

        # excluding: the DRT is marked outdated, then recomputed on request (new input hash)
        panel.mode_btn.value = "Any point"
        panel.exclude_chk.value = True
        assert panel.opts.exclude_flagged and panel.opts.exclude_mode == "any"
        assert "outdated" in card.status.object and len(count_runs) == n_runs
        card.compute()
        entry = card.entries[spectra[0].spectrum_id]
        assert entry.excluded_count >= 1 and len(count_runs) > n_runs
        assert f"{51 - entry.excluded_count} of 51 points used" in card.kk_used.object
        n_runs = len(count_runs)

        # back to the previous input: cache hit, nothing recomputed
        panel.exclude_chk.value = False
        assert card.entries[spectra[0].spectrum_id].excluded_count == 0
        assert len(count_runs) == n_runs

        # link: the DRT tab points to the KK tab
        assert ws.tab == "DRT"
        card.kk_link.clicks += 1
        assert ws.tab == "KK" and view.eis_tab == "KK" and ws.section_kk.visible
    finally:
        db.close()


def test_drt_tab_follows_selection_and_kk_tab_shows_residuals(tmp_path: Path) -> None:
    db, _, view, spectra = _setup(tmp_path, n_spectra=3)
    card, ws = view._drt_card, view._eis_ws
    try:
        card.compute()
        assert len(card.entries) == 3 and len(card.pane.object.data) > 3
        ws.select_tab("KK")
        kk_fig = ws.pane.object
        assert kk_fig.layout.yaxis.title.text == "Re residual (%)"
        assert len([t for t in kk_fig.data if t.mode == "lines+markers"]) == 6  # 3 spectra x (Re, Im)
        ws.select_tab("DRT")
        assert card.pane.visible and not ws.pane.visible

        # the shared selection drives the DRT (All / One / Pick); in the DRT tab changing it computes (cache first)
        ws.mode_btn.value = "One"
        assert [s.spectrum_id for s in card.shown_specs()] == [spectra[0].spectrum_id]
        assert set(card.entries) == {spectra[0].spectrum_id}  # computed for the one shown
        fig = card.pane.object
        names = [t.name for t in fig.data if t.mode == "lines" and t.showlegend is not False]
        assert len(names) == 3 - 2 + 2  # the one spectrum + the two grey sensitivity entries
        assert names.count(card.label_of(spectra[0])) == 1
        ws.select_tab("KK")
        assert len([t for t in ws.pane.object.data if t.mode == "lines+markers"]) == 2
        ws.select_tab("DRT")
        ws.mode_btn.value = "Pick..."
        ws.pick_input.value = "2, 3"
        assert view.eis_pick_spec == "2, 3" and ws.pick_input.visible
        assert set(card.entries) == {spectra[1].spectrum_id, spectra[2].spectrum_id}
        ws.next_btn.clicks += 1  # stepper only matters in One mode; must not break
        view.collapse_expanded_plot()
        assert not ws.is_open
    finally:
        db.close()


def test_drt_ranges_come_from_the_shown_spectra_only() -> None:
    from kabal.ui.eis_analysis_plots import build_drt_figure

    tau = np.logspace(-6, 0, 50)
    small = {"label": "small", "tau": tau, "gamma": np.exp(-((np.log10(tau) + 3) ** 2)), "peaks": []}
    big = {"label": "big", "tau": tau * 1e-2, "gamma": 40.0 * np.exp(-((np.log10(tau * 1e-2) + 3) ** 2)), "peaks": []}
    only_small = build_drt_figure([small], show_sensitivity=False)
    both = build_drt_figure([small, big], show_sensitivity=False)
    assert only_small.layout.yaxis.range[1] < 2.0 < both.layout.yaxis.range[1]
    assert only_small.layout.xaxis.range[0] > both.layout.xaxis.range[0]
    assert [t.name for t in only_small.data if t.showlegend is not False and t.name] == ["small"]


def test_unstable_peaks_are_faded_and_labelled_in_hover() -> None:
    from kabal.core.analysis.drt import DRTPeak
    from kabal.ui.eis_analysis_plots import build_drt_figure, peak_hover

    tau = np.logspace(-6, 0, 200)
    gam = np.exp(-(np.log10(tau / 1e-4) ** 2) / 0.05) + np.exp(-(np.log10(tau / 1e-2) ** 2) / 0.05)
    peaks = [
        DRTPeak("P1", 1e-4, 1591.5, 1.0, False, robust=True),
        DRTPeak("P2", 1e-2, 15.9, 1.0, False, robust=False),
    ]
    fig = build_drt_figure(
        [{"label": "A", "tau": tau, "gamma": gam, "peaks": peaks, "color": "#0072B2"}], show_sensitivity=False
    )
    pk = [
        t
        for t in fig.data
        if t.mode in ("markers", "markers+text") and t.x is not None and len(t.x) == 1 and t.y[0] is not None
    ]
    by_x = {float(t.x[0]): t for t in pk}
    assert by_x[1e-4].opacity == 1.0 and by_x[1e-4].text == ("P1",)
    assert by_x[1e-2].opacity < 0.5 and by_x[1e-2].text is None
    assert "unstable" in peak_hover(peaks[1]) and "unstable" not in peak_hover(peaks[0])


def test_sensitivity_curves_only_for_a_single_spectrum() -> None:
    from kabal.ui.eis_analysis_plots import SENSITIVITY_COLOR, build_drt_figure

    tau = np.logspace(-6, 0, 50)
    gam = np.exp(-((np.log10(tau) + 3) ** 2))

    def item(name: str) -> dict:
        return {"label": name, "tau": tau, "gamma": gam, "gamma_div10": gam * 3, "gamma_x10": gam * 0.5, "peaks": []}

    def n_sens(fig) -> int:
        return sum(1 for t in fig.data if t.line is not None and t.line.color == SENSITIVITY_COLOR)

    one = build_drt_figure([item("A")], show_sensitivity=True)
    assert n_sens(one) == 2
    # one legend entry per sensitivity kind, neutral grey, with the smoothing wording
    legend_grey = [
        t.name for t in one.data if t.line is not None and t.line.color == SENSITIVITY_COLOR and t.showlegend
    ]
    assert sorted(legend_grey) == ["λ/10 (less smoothing)", "λ×10 (more smoothing)"]
    fig = build_drt_figure([item("A"), item("B")], show_sensitivity=True)
    assert n_sens(fig) == 0
    assert fig.layout.yaxis.range[1] < 1.2 * float(gam.max()) * 1.2  # y range not blown up by the x3 curve


def test_expanded_lambda_in_use_reads_from_one_state(tmp_path: Path) -> None:
    """Side panel and criterion plot title show the same λ in use (common λ case included)."""
    import html as html_mod

    from kabal.ui.eis_analysis_plots import lambda_in_use_text

    db, _, view, spectra = _setup(tmp_path, n_spectra=2)
    card = view._drt_card
    try:
        card.compute()
        view._expand_plot("drt", "Distribution of Relaxation Times (DRT)")
        for spec in spectra:
            card.exp_spectrum_sel.value = spec.spectrum_id
            entry = card.entries[spec.spectrum_id]
            text = lambda_in_use_text(entry.result, entry.search)
            assert html_mod.escape(text) in card.exp_params.object
            assert text in card.exp_criterion_pane.object.layout.title.text
            if entry.result.lambda_criterion == "manual" and entry.search is not None:
                assert "common" in text and f"{entry.result.lam:.2g}" in text
        # a manual λ is described the same way in both places
        card.lambda_sel.value = "Manual"
        card.lambda_input.value = "1e-07"
        card.compute()
        entry = card.entries[spectra[0].spectrum_id]
        assert "1e-07" in lambda_in_use_text(entry.result, entry.search) and "Manual" in lambda_in_use_text(
            entry.result, entry.search
        )
        assert html_mod.escape(lambda_in_use_text(entry.result, entry.search)) in card.exp_params.object
    finally:
        db.close()


def test_lambda_not_found_is_visible_in_view_hover_and_csv(tmp_path: Path) -> None:
    import dataclasses

    from kabal.storage.eis_analysis import DRTEntry
    from kabal.storage.eis_export import NOT_FOUND_STATUS, drt_csv
    from kabal.ui.eis_analysis_plots import NOT_FOUND_NOTE

    db, _, view, spectra = _setup(tmp_path, n_spectra=1)
    card = view._drt_card
    try:
        card.compute()
        sid = spectra[0].spectrum_id
        assert card.not_found_labels == [] and NOT_FOUND_NOTE not in card.readout.object
        entry = card.entries[sid]
        bad = dataclasses.replace(entry.result, lambda_found=False)
        entry = DRTEntry(bad, bad, entry.excluded_count, entry.n_total, entry.kk_threshold_pct, entry.params)
        card.entries = {sid: entry}
        card._redraw()
        assert NOT_FOUND_NOTE in card.readout.object and len(card.not_found_labels) == 1
        hovers = [r["hover"] for r in card.peak_rows()]
        assert hovers and all("no interior optimum" in h for h in hovers)
        assert "Warning" in drt_params_html(entry, "label") and NOT_FOUND_NOTE in drt_params_html(entry, "label")
        text = drt_csv(
            entry,
            label="x",
            spectrum_id=sid,
            source_filename="f.mpr",
            source_sha256="ab" * 32,
            kk_opts=view._kk_panel.opts,
        )
        assert "# lambda_found_inside_search_range: false" in text
        assert f"# lambda_criterion_status: {NOT_FOUND_STATUS}" in text
        assert "WARNING: lambda criterion not found" in text
    finally:
        db.close()
