"""UI, styling, properties sidebar synchronization, and table tests for Efficiency & Cycle Summary view.

Per PRD Section 9.3 and Phase 7 Specifications:
1. Requirements banner: READY for nominal, BLOCKED without mass/area for specific/areal,
   READY when experiment-level metadata is provided.
2. Figure styling: View A (Capacity left axis, CE right axis with diamonds and 80-102% default),
   View B (Retention vs cycle), publication styling, Okabe-Ito colors, never red/green for charge/discharge.
3. Properties sidebar controls: View selector ("Capacity & CE" vs "Retention"),
   Retention basis ("Discharge capacity" vs "Charge capacity"),
   Retention reference cycle input and live label ("Plotting: Retention vs cycle N (discharge)"),
   CE autoscale toggle and min/max inputs, Rate bands toggle.
4. Rate capability: shaded bands labeled with C-rate when C-rate changes across cycles.
5. Cycle summary table and CSV download button.
6. Comparison overlay: multiple experiments plotted with Okabe-Ito colors.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kabal.core.analysis.efficiency import CRateBlock, CycleSummaryRow
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.efficiency_view import EfficiencyView
from kabal.ui.plot_style import build_efficiency_figure
from kabal.ui.properties_sidebar import PropertiesSidebar

DATA_DIR = Path(__file__).parent / "data"


def _make_dummy_cycle_summary(n_cycles: int = 5) -> tuple[list[CycleSummaryRow], list[CRateBlock]]:
    rows = []
    for c in range(1, n_cycles + 1):
        q_dis = 0.20 - 0.005 * (c - 1)
        q_ch = q_dis * 0.95
        rows.append(
            CycleSummaryRow(
                cycle=c,
                c_rate_label="C/20" if c <= 3 else "C/10",
                c_rate_numeric=0.05 if c <= 3 else 0.1,
                q_charge_Ah=q_ch / 1000.0,
                q_discharge_Ah=q_dis / 1000.0,
                q_charge_disp=q_ch,
                q_discharge_disp=q_dis,
                e_charge_Wh=(q_ch * 3.8) / 1000.0,
                e_discharge_Wh=(q_dis * 3.5) / 1000.0,
                e_charge_disp=q_ch * 3.8,
                e_discharge_disp=q_dis * 3.5,
                coulombic_efficiency_pct=95.0,
                energy_efficiency_pct=90.0,
                retention_pct=(q_dis / 0.20) * 100.0,
                is_complete=True,
                status="complete",
            )
        )
    blocks = [
        CRateBlock(start_cycle=1, end_cycle=3, c_rate_label="C/20", c_rate_numeric=0.05),
        CRateBlock(start_cycle=4, end_cycle=n_cycles, c_rate_label="C/10", c_rate_numeric=0.1),
    ]
    return rows, blocks


def test_build_efficiency_figure_view_a():
    """Verify View A (Capacity & CE) figure generation with dual axes, markers, and rate bands."""
    rows, blocks = _make_dummy_cycle_summary(n_cycles=5)
    datasets = [("EXP-0001", "Cell A", rows, blocks)]

    fig = build_efficiency_figure(
        datasets_summary=datasets,
        view_type="capacity_ce",
        mode="nominal",
        capacity_direction="Both",
        show_rate_bands=True,
        show_grid=False,
        ce_range=(80.0, 102.0),
    )

    # 1. Dual axis layout
    assert "yaxis" in fig.layout
    assert "yaxis2" in fig.layout
    assert tuple(fig.layout.yaxis2.range) == (80.0, 102.0)

    # 2. Traces: discharge (filled circle), charge (open circle), CE (diamond)
    assert len(fig.data) >= 3

    trace_dis = next(t for t in fig.data if t.marker.symbol == "circle")
    assert trace_dis is not None

    trace_chg = next(t for t in fig.data if t.marker.symbol == "circle-open")
    assert trace_chg is not None

    trace_ce = next(t for t in fig.data if t.marker.symbol == "diamond")
    assert trace_ce.yaxis == "y2"

    # Combined legend entries: style keys + experiment name
    legend_traces = [t for t in fig.data if t.showlegend]
    assert len(legend_traces) == 4
    legend_names = [t.name for t in legend_traces]
    assert "Discharge" in legend_names
    assert "Charge" in legend_names
    assert "CE" in legend_names
    assert "Cell A" in legend_names

    # 3. Colors: charge and discharge share same color (not red/green)
    assert trace_dis.marker.color == trace_chg.marker.line.color

    # 4. Rate bands shaded rectangles in layout
    assert len(fig.layout.shapes) >= 1
    assert len(fig.layout.annotations) >= 2


def test_build_efficiency_figure_view_b():
    """Verify View B (Retention) figure generation with single axis and reference line."""
    rows, blocks = _make_dummy_cycle_summary(n_cycles=5)
    datasets = [("EXP-0001", "Cell A", rows, blocks)]

    fig = build_efficiency_figure(
        datasets_summary=datasets,
        view_type="retention",
        reference_cycle=1,
        retention_basis="discharge",
        show_rate_bands=False,
    )

    # yaxis title reflects retention %
    assert "Retention" in fig.layout.yaxis.title.text
    # 100% horizontal line shape
    h_lines = [s for s in fig.layout.shapes if s.type == "line" and s.y0 == 100.0]
    assert len(h_lines) == 1


def test_properties_sidebar_efficiency_sync():
    """Verify PropertiesSidebar widgets synchronization and mode switching for Efficiency tab."""
    sidebar = PropertiesSidebar(catalog=None)
    sidebar.set_active_tab("Efficiency")

    assert sidebar._panel is not None
    # Verify title in sidebar
    assert sidebar.active_tab == "Efficiency"

    # 1. Switching to Retention view reveals retention controls and hides CE axis controls
    sidebar._eff_view_type_select.value = "Retention"
    assert sidebar._eff_retention_basis_select.visible is True
    assert sidebar._eff_retention_ref_cycle_input.visible is True
    assert sidebar._eff_retention_label_pane.visible is True
    assert sidebar._eff_ce_autoscale_check.visible is False
    assert sidebar._eff_ce_range_row.visible is False

    # 2. Modifying retention ref cycle updates live HTML label
    sidebar._eff_retention_ref_cycle_input.value = 2
    assert "Retention vs cycle 2 (discharge)" in sidebar._eff_retention_label_pane.object

    # Changing basis updates label
    sidebar._eff_retention_basis_select.value = "Charge capacity"
    assert "Retention vs cycle 2 (charge)" in sidebar._eff_retention_label_pane.object

    # 3. Switching back to Capacity & CE reveals CE controls
    sidebar._eff_view_type_select.value = "Capacity & CE"
    assert sidebar._eff_retention_basis_select.visible is False
    assert sidebar._eff_ce_autoscale_check.visible is True
    assert sidebar._eff_ce_range_row.visible is True

    # 4. Toggling autoscale hides min/max range row
    sidebar._eff_ce_autoscale_check.value = True
    assert sidebar._eff_ce_range_row.visible is False


def test_efficiency_view_requirements_and_table(tmp_path: Path):
    """Verify EfficiencyView requirements evaluation, plot rendering, and CSV download."""
    jj3_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    if not jj3_file.exists():
        pytest.skip("ZQ3 sample file not found.")

    db_path = tmp_path / "eff_view.batdb"
    db = ProjectDatabase.create_new(db_path, overwrite=True)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    service.import_files([jj3_file])
    exp = catalog.search_experiments()[0]
    exp_id = exp["experiment_id"]

    sidebar = PropertiesSidebar(catalog=catalog)
    eff_view = EfficiencyView(catalog=catalog)
    sidebar.set_efficiency_view(eff_view)
    sidebar.set_active_tab("Efficiency")
    sidebar.set_active_experiment(exp_id)
    eff_view.set_comparison_experiments([exp_id])

    # 1. Nominal mode: READY, table rendered
    assert eff_view.banner.check is not None
    assert eff_view.banner.check.status == "READY"
    assert eff_view._plot_pane.visible is True
    assert eff_view._table_card.visible is True
    assert eff_view._csv_download_btn.file is not None

    # Verify CSV file download content
    csv_content = eff_view._csv_download_btn.file.getvalue().decode("utf-8")
    assert "Cycle" in csv_content
    assert "CE (%)" in csv_content
    assert "94.73" in csv_content  # Cycle 1 CE

    # 2. Switch to Specific mode without mass -> BLOCKED
    eff_view.set_controls(capacity_mode="specific")
    assert eff_view.banner.check.status == "BLOCKED"
    assert eff_view._plot_pane.visible is False
    assert eff_view._table_card.visible is False

    # 3. Add active mass to experiment -> READY
    catalog.update_experiment(exp_id, active_mass_g=0.005, active_mass_confirmed=True)
    eff_view.refresh()
    assert eff_view.banner.check.status == "READY"
    assert eff_view._plot_pane.visible is True

    # 4. Switch to Areal mode without area -> BLOCKED
    eff_view.set_controls(capacity_mode="areal")
    assert eff_view.banner.check.status == "BLOCKED"
    assert eff_view._plot_pane.visible is False

    # 5. Add area to experiment -> READY
    catalog.update_experiment(exp_id, area_cm2=1.13)
    eff_view.refresh()
    assert eff_view.banner.check.status == "READY"
    assert eff_view._plot_pane.visible is True

    db.close()


def test_comparison_overlay_okabe_ito():
    """Verify multi-experiment comparison overlay in Efficiency figure."""
    rows_a, blocks_a = _make_dummy_cycle_summary(n_cycles=4)
    rows_b, blocks_b = _make_dummy_cycle_summary(n_cycles=4)

    datasets = [
        ("EXP-0001", "Experiment 1", rows_a, blocks_a),
        ("EXP-0002", "Experiment 2", rows_b, blocks_b),
    ]

    fig = build_efficiency_figure(
        datasets_summary=datasets,
        view_type="capacity_ce",
        mode="nominal",
        capacity_direction="Both",
        show_rate_bands=False,
    )

    # Traces for both experiments
    exp1_traces = [t for t in fig.data if t.legendgroup == "exp_EXP-0001"]
    exp2_traces = [t for t in fig.data if t.legendgroup == "exp_EXP-0002"]
    assert len(exp1_traces) == 3  # dis, chg, ce
    assert len(exp2_traces) == 3

    # Only 1 trace per experiment in legend
    assert len([t for t in exp1_traces if t.showlegend]) == 1
    assert len([t for t in exp2_traces if t.showlegend]) == 1

    # Different colors for different experiments (Okabe-Ito)
    assert exp1_traces[0].marker.color != exp2_traces[0].marker.color


def test_efficiency_direction_and_ce_toggles():
    """Verify capacity direction (Discharge, Charge, Both) and CE toggle controls."""
    rows, blocks = _make_dummy_cycle_summary(n_cycles=3)
    datasets = [("EXP-0001", "Cell A", rows, blocks)]

    # 1. Default Discharge: only discharge circle and CE diamond
    fig_dis = build_efficiency_figure(
        datasets_summary=datasets,
        capacity_direction="Discharge",
        show_ce=True,
    )
    symbols_dis = [t.marker.symbol for t in fig_dis.data]
    assert "circle" in symbols_dis
    assert "circle-open" not in symbols_dis
    assert "diamond" in symbols_dis
    leg_dis = [t.name for t in fig_dis.data if t.showlegend]
    assert "Discharge" in leg_dis
    assert "Charge" not in leg_dis
    assert "CE" in leg_dis

    # 2. Charge only: only open circle and CE diamond
    fig_chg = build_efficiency_figure(
        datasets_summary=datasets,
        capacity_direction="Charge",
        show_ce=True,
    )
    symbols_chg = [t.marker.symbol for t in fig_chg.data]
    assert "circle" not in symbols_chg
    assert "circle-open" in symbols_chg
    assert "diamond" in symbols_chg
    leg_chg = [t.name for t in fig_chg.data if t.showlegend]
    assert "Discharge" not in leg_chg
    assert "Charge" in leg_chg

    # 3. CE toggle OFF: no diamond, no secondary axis
    fig_no_ce = build_efficiency_figure(
        datasets_summary=datasets,
        capacity_direction="Discharge",
        show_ce=False,
    )
    symbols_no_ce = [t.marker.symbol for t in fig_no_ce.data]
    assert "diamond" not in symbols_no_ce
    assert "yaxis2" not in fig_no_ce.layout
    leg_no_ce = [t.name for t in fig_no_ce.data if t.showlegend]
    assert "CE" not in leg_no_ce


def test_efficiency_incomplete_cycles_toggle():
    """Verify incomplete cycles are hidden by default and shown with grey x marker when toggled."""
    rows, blocks = _make_dummy_cycle_summary(n_cycles=3)
    # Add incomplete 4th cycle
    rows.append(
        CycleSummaryRow(
            cycle=4,
            c_rate_label="C/10",
            c_rate_numeric=0.1,
            q_charge_Ah=0.00001,
            q_discharge_Ah=0.0001,
            q_charge_disp=0.01,
            q_discharge_disp=0.10,
            e_charge_Wh=0.00003,
            e_discharge_Wh=0.0003,
            e_charge_disp=0.03,
            e_discharge_disp=0.30,
            coulombic_efficiency_pct=None,
            energy_efficiency_pct=None,
            retention_pct=50.0,
            is_complete=False,
            status="incomplete",
        )
    )
    datasets = [("EXP-0001", "Cell A", rows, blocks)]

    # 1. Default: show_incomplete_cycles=False -> Cycle 4 excluded
    fig_hidden = build_efficiency_figure(
        datasets_summary=datasets,
        capacity_direction="Discharge",
        show_incomplete_cycles=False,
    )
    all_x_vals = []
    for t in fig_hidden.data:
        if t.x is not None:
            all_x_vals.extend(list(t.x))
    assert 4 not in all_x_vals
    assert not any(t.marker.symbol == "x" for t in fig_hidden.data)

    # 2. Toggled ON: show_incomplete_cycles=True -> Cycle 4 plotted with x marker in grey
    fig_shown = build_efficiency_figure(
        datasets_summary=datasets,
        capacity_direction="Discharge",
        show_incomplete_cycles=True,
    )
    inc_trace = next((t for t in fig_shown.data if t.marker.symbol == "x" and t.x[0] is not None), None)
    assert inc_trace is not None
    assert 4 in list(inc_trace.x)
    assert inc_trace.marker.color == "#94a3b8"
    assert "Incomplete" in [t.name for t in fig_shown.data if t.showlegend]


def test_efficiency_view_excludes_invalid_experiment_in_specific_mode(tmp_path: Path):
    """Verify Bug 1 fix: Excluded experiments (no active mass in specific mode) are not plotted."""
    jj3_file = DATA_DIR / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ3.txt"
    if not jj3_file.exists():
        pytest.skip("ZQ3 sample file not found.")

    jj4_file = tmp_path / "2026-09-23_PRJ_B25_TiS2only_Cyc_0p05C_ZQ4.txt"
    jj4_file.write_bytes(jj3_file.read_bytes())

    db_path = tmp_path / "eff_exclude.batdb"
    db = ProjectDatabase.create_new(db_path, overwrite=True)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    res = service.import_files([jj3_file, jj4_file])
    assert len(res.imported_files) == 2

    exps = catalog.search_experiments()
    assert len(exps) == 2
    exp1_id = exps[0]["experiment_id"]
    exp2_id = exps[1]["experiment_id"]

    catalog.update_experiment(exp1_id, name="Exp 1 (With Mass)", active_mass_g=0.005, active_mass_confirmed=True)
    catalog.update_experiment(exp2_id, name="Exp 2 (No Mass)", active_mass_g=None, active_mass_confirmed=False)

    eff_view = EfficiencyView(catalog=catalog)
    eff_view.set_comparison_experiments([exp1_id, exp2_id])

    # In specific mode:
    eff_view.set_controls(capacity_mode="specific")
    eff_view.refresh()

    # Warning banner indicates excluded experiment
    assert eff_view.banner.check is not None
    assert (
        "excluded: Exp 2 (No Mass)" in eff_view.banner.check.message
        or "excluded: B25 · ZQ4" in eff_view.banner.check.message
    )

    # Plot is visible and ONLY contains Exp 1 traces
    assert eff_view._plot_pane.visible is True
    plot_fig = eff_view._plot_pane.object
    assert plot_fig is not None
    exp1_traces = [t for t in plot_fig.data if t.legendgroup == f"exp_{exp1_id}"]
    exp2_traces = [t for t in plot_fig.data if t.legendgroup == f"exp_{exp2_id}"]
    assert len(exp1_traces) > 0
    assert len(exp2_traces) == 0  # Completely excluded from plot!

    db.close()


def test_no_duplicate_banner_in_canvas_layout():
    """Verify Bug 4 fix: Warning banner appears once inside each tab view, not duplicated in canvas_layout."""
    from kabal.ui.app import KabalApp
    from kabal.ui.banners import RequirementsBanner

    app = KabalApp()
    # In the responsive 3-pane layout, canvas_layout is child index 1 of main_layout Row
    canvas = app.main_layout[1] if len(app.main_layout) > 1 else app.main_layout[0]
    # Check that no RequirementsBanner panel is in canvas
    assert not any(isinstance(c, RequirementsBanner) for c in canvas)
    # Check canvas has active view panel (no duplicate banner)
    content_children = [
        c
        for c in canvas
        if not (
            getattr(c, "css_classes", None)
            and ("kabal-busy-overlay-pane" in c.css_classes or "kabal-edit-banner" in c.css_classes)
        )
    ]
    assert len(content_children) == 1
