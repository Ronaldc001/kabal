"""UI and export tests for Profiles view, styling, requirements, and properties controls.

Per Phase 5 Requirements & Adjustments:
1. Requirements banner: BLOCKED without mass/area, INFO for control cells, WARNING for unconfirmed.
2. Single experiment: truncated viridis colorbar with charge=solid, discharge=dashed.
3. Multi-experiment overlay: Okabe-Ito palette, legendgroup, style key.
4. Hover tooltip: display name, cycle, direction, capacity, voltage.
5. Export figure: ALWAYS uses go.Scatter (100% vector SVG without raster <image>).
6. Presets: 1 column (8.5 cm), 2 columns (17.8 cm). Fixed point sizes at physical size.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import plotly.graph_objects as go
import pytest

from kabal.core.analysis.profiles import ProfileTraceData
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase
from kabal.storage.service import ImportService
from kabal.ui.plot_style import (
    VIRIDIS_TRUNCATED,
    build_profile_figure,
)
from kabal.ui.profiles_view import ProfilesView
from kabal.ui.properties_sidebar import PropertiesSidebar

DATA_DIR = Path(__file__).parent / "data"


def _make_dummy_traces(exp_id: str = "EXP-0001", n_cycles: int = 2) -> list[ProfileTraceData]:
    traces = []
    for c in range(1, n_cycles + 1):
        # Discharge
        traces.append(
            ProfileTraceData(
                experiment_id=exp_id,
                display_name=f"Cell {exp_id}",
                cycle=c,
                half_cycle=2 * c - 1,
                direction="discharge",
                voltage_V=np.linspace(3.8, 2.0, 20),
                capacity_display=np.linspace(0.0, 1.0, 20),
                raw_max_capacity=1.0,
                raw_point_count=20,
                mode="nominal",
            )
        )
        # Charge
        traces.append(
            ProfileTraceData(
                experiment_id=exp_id,
                display_name=f"Cell {exp_id}",
                cycle=c,
                half_cycle=2 * c,
                direction="charge",
                voltage_V=np.linspace(2.0, 3.8, 20),
                capacity_display=np.linspace(0.0, 0.95, 20),
                raw_max_capacity=0.95,
                raw_point_count=20,
                mode="nominal",
            )
        )
    return traces


def test_build_profile_figure_single_experiment_colorbar():
    """Verify single experiment uses truncated viridis colorbar and hides individual legend items."""
    traces = _make_dummy_traces("EXP-0001", n_cycles=3)
    fig = build_profile_figure(traces, is_single_exp=True)

    # Traces have showlegend=False
    data_traces = [t for t in fig.data if t.x is not None and len(t.x) > 0 and t.x[0] is not None]
    assert all(t.showlegend is False for t in data_traces)

    # Has colorbar trace
    cb_traces = [t for t in fig.data if getattr(t, "marker", None) and getattr(t.marker, "showscale", False)]
    assert len(cb_traces) == 1
    assert cb_traces[0].marker.cmin == 1
    assert cb_traces[0].marker.cmax == 3

    cb_obj = cb_traces[0].marker.colorbar
    assert cb_obj.title.text == "Cycle"
    assert cb_obj.title.side == "top"
    assert cb_obj.len == 0.80
    assert fig.layout.margin.t >= 30

    # Viridis truncated: verify max color in palette is not pale yellow (e.g. not #fde725)
    last_col = VIRIDIS_TRUNCATED[-1].lower()
    assert last_col != "#fde725"
    assert len(VIRIDIS_TRUNCATED) == 230


def test_build_profile_figure_multi_experiment_overlay():
    """Verify multi-experiment overlay uses Okabe-Ito colors, legendgroup, and style key."""
    traces_1 = _make_dummy_traces("EXP-0001", n_cycles=2)
    traces_2 = _make_dummy_traces("EXP-0002", n_cycles=2)
    fig = build_profile_figure(traces_1 + traces_2, is_single_exp=False)

    # Verify legend entries: style items + one entry per experiment
    legend_traces = [t for t in fig.data if getattr(t, "showlegend", False)]
    exp_legend_traces = [t for t in legend_traces if not str(getattr(t, "legendgroup", "")).startswith("__style")]
    assert len(exp_legend_traces) == 2  # exactly one legend entry per experiment
    groups = {t.legendgroup for t in exp_legend_traces}
    assert "EXP-0001" in groups
    assert "EXP-0002" in groups

    # Verify style key items in combined legend
    style_names = [t.name for t in legend_traces if str(getattr(t, "legendgroup", "")).startswith("__style")]
    assert "Charge" in style_names
    assert "Discharge" in style_names


def test_hover_tooltip_template():
    """Assert hover tooltip template includes display name, cycle, direction, capacity, voltage."""
    traces = _make_dummy_traces("EXP-0001", n_cycles=1)
    fig = build_profile_figure(traces, is_single_exp=True)

    t = next(tr for tr in fig.data if tr.hovertemplate is not None)
    ht = t.hovertemplate
    assert "%{customdata[0]}" in ht  # display name
    assert "%{customdata[1]}" in ht  # cycle
    assert "%{customdata[2]}" in ht  # direction
    assert "%{x:.4f}" in ht          # capacity
    assert "%{y:.4f}" in ht          # voltage


def test_vector_export_guarantees_go_scatter():
    """Verify that is_export=True strictly produces go.Scatter traces (zero WebGL Scattergl)."""
    traces = _make_dummy_traces("EXP-0001", n_cycles=2)
    # Even if use_webgl is requested, export MUST override to go.Scatter
    fig_export = build_profile_figure(traces, is_single_exp=True, use_webgl=True, is_export=True)

    for trace in fig_export.data:
        assert isinstance(trace, go.Scatter), f"Found non-vector trace: {type(trace)}"
        assert not isinstance(trace, go.Scattergl), "Export must never contain Scattergl raster traces"


def test_physical_export_size_presets():
    """Verify dimension calculations for 1 column (8.5 cm) and 2 columns (17.8 cm) at 96 DPI."""
    traces = _make_dummy_traces("EXP-0001", n_cycles=1)

    # 1 column (8.5 cm) at 96 DPI: 8.5 / 2.54 * 96 = 321 px
    fig_1col = build_profile_figure(traces, physical_width_cm=8.5, aspect_ratio=1.33, is_export=True)
    assert fig_1col.layout.width == pytest.approx(321, abs=1)
    assert fig_1col.layout.height == pytest.approx(round(321 / 1.33), abs=1)

    # 2 columns (17.8 cm) at 96 DPI: 17.8 / 2.54 * 96 = 673 px
    fig_2col = build_profile_figure(traces, physical_width_cm=17.8, aspect_ratio=1.5, is_export=True)
    assert fig_2col.layout.width == pytest.approx(673, abs=1)
    assert fig_2col.layout.height == pytest.approx(round(673 / 1.5), abs=1)

    # Fixed font point sizes at chosen physical size (12 pt axis = 16 px, 10 pt tick = 13.33 px)
    assert fig_1col.layout.xaxis.title.font.size == pytest.approx(16.0)
    assert fig_1col.layout.xaxis.tickfont.size == pytest.approx(13.33, abs=0.1)
    assert fig_2col.layout.xaxis.title.font.size == pytest.approx(16.0)
    assert fig_2col.layout.xaxis.tickfont.size == pytest.approx(13.33, abs=0.1)


def test_on_screen_figure_shape_wysiwyg():
    """Verify on-screen figures use autosize=True with width/height None (card owns size via CSS)."""
    traces = _make_dummy_traces("EXP-0001", n_cycles=1)
    fig_screen = build_profile_figure(traces, aspect_ratio=4.0 / 3.0, is_export=False)
    assert fig_screen.layout.autosize is True
    assert fig_screen.layout.width is None
    assert fig_screen.layout.height is None

    # Export figures still keep strict physical width and height
    fig_export = build_profile_figure(traces, physical_width_cm=8.5, aspect_ratio=4.0 / 3.0, is_export=True)
    assert fig_export.layout.autosize is False
    assert fig_export.layout.width is not None
    assert fig_export.layout.height is not None


def test_profiles_view_requirements_evaluation(tmp_path: Path):
    """Test ProfilesView requirements integration (BLOCKED, WARNING, INFO)."""
    db_file = tmp_path / "profiles_view_test.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    ses_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    service.import_files([ses_file])

    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp_id = exps[0]["experiment_id"]

    pv = ProfilesView(catalog=catalog)
    pv.set_comparison_experiments([exp_id])

    # 1. Nominal mode is READY / renders
    pv.set_controls(capacity_mode="nominal")
    assert pv.banner.current_check.status == "READY"
    assert pv._plot_pane.visible is True

    # 2. Specific mode with unconfirmed file mass shows WARNING
    pv.set_controls(capacity_mode="specific")
    assert pv.banner.current_check.status == "WARNING"
    assert "Mass read from file header" in pv.banner.current_check.message

    # 3. Specific mode without active mass is BLOCKED
    catalog.update_experiment(exp_id, active_mass_g=None)
    pv.set_controls(capacity_mode="specific")
    assert pv.banner.current_check.status == "BLOCKED"
    assert "Active mass not found" in pv.banner.current_check.message
    assert pv._plot_pane.visible is False

    # 4. Control cell in specific mode without reference mass is BLOCKED
    catalog.update_experiment(exp_id, cell_role="control", composite_mass_g=0.005)
    pv.set_controls(capacity_mode="specific", reference_mass_g=None)
    assert pv.banner.current_check.status == "BLOCKED"
    assert "Select reference mass" in pv.banner.current_check.message

    # 5. Control cell in specific mode WITH reference mass shows INFO
    pv.set_controls(capacity_mode="specific", reference_mass_g=0.005, reference_mass_label="Composite Mass (5.00 mg)")
    assert pv.banner.current_check.status == "INFO"
    assert "Control cell — no active material" in pv.banner.current_check.message
    assert pv._plot_pane.visible is True

    db.close()


def test_properties_sidebar_profile_controls_synchronization():
    """Test PropertiesSidebar profile controls and synchronization with ProfilesView."""
    sidebar = PropertiesSidebar(catalog=None)
    pv = ProfilesView(catalog=None)
    sidebar.set_profiles_view(pv)

    # Switch to Profiles tab
    sidebar.set_active_tab("Profiles")
    assert sidebar.active_tab == "Profiles"

    # Toggle capacity mode
    sidebar._mode_select.value = "Specific (mAh/g)"
    assert pv.capacity_mode == "specific"

    # Toggle cycle selection
    sidebar._cycle_mode_select.value = "Custom"
    sidebar._cycle_input.value = "1, 2, 5"
    assert pv.cycle_spec == "1, 2, 5"

    # Toggle gridlines
    sidebar._grid_check.value = True
    assert pv.show_grid is True

    # Figure shape preset (WYSIWYG)
    sidebar._aspect_select.value = "1:1"
    assert pv.aspect_ratio == 1.0

    sidebar._aspect_select.value = "16:9"
    assert pv.aspect_ratio == pytest.approx(16.0 / 9.0)

    sidebar._aspect_select.value = "Custom (W:H)"
    assert sidebar._custom_aspect_input.visible is True
    sidebar._custom_aspect_input.value = 2.0
    assert pv.aspect_ratio == 2.0


def test_set_mass_and_area_on_experiment_renders_specific_and_areal(tmp_path: Path):
    """UI test: Setting active mass and area on an experiment enables Specific and Areal modes."""
    db_file = tmp_path / "exp_meta_render.batdb"
    db = ProjectDatabase.create_new(db_file)
    catalog = CatalogManager(db)
    service = ImportService(db, catalog)

    ses_file = DATA_DIR / "2026_9_22_Cyc_B24_CTRL_FOR_1-1M-V2S3-Li2S_0p05C_5p00mg-Composite_XCL08__03_MB_C04.mpt"
    service.import_files([ses_file])

    exps = catalog.list_experiments()
    assert len(exps) == 1
    exp_id = exps[0]["experiment_id"]

    pv = ProfilesView(catalog=catalog)
    pv.set_comparison_experiments([exp_id])

    # 1. Clear mass and area from the experiment
    catalog.update_experiment(
        exp_id,
        active_mass_g=None,
        active_mass_confirmed=False,
        area_cm2=None,
        area_confirmed=False,
    )

    # 2. Specific mode is BLOCKED
    pv.set_controls(capacity_mode="specific")
    assert pv.banner.current_check.status == "BLOCKED"
    assert "Active mass not found" in pv.banner.current_check.message
    assert pv._plot_pane.visible is False

    # 3. Areal mode is BLOCKED
    pv.set_controls(capacity_mode="areal")
    assert pv.banner.current_check.status == "BLOCKED"
    assert "Electrode area" in pv.banner.current_check.message
    assert pv._plot_pane.visible is False

    # 4. Set active mass and area on the EXPERIMENT (Schema v2)
    catalog.update_experiment(
        exp_id,
        active_mass_g=0.00576,
        active_mass_confirmed=True,
        area_cm2=0.785,
        area_confirmed=True,
    )

    # 5. Specific mode now evaluates to READY and renders
    pv.set_controls(capacity_mode="specific")
    assert pv.banner.current_check.status == "READY"
    assert pv._plot_pane.visible is True
    assert pv._plot_pane.object is not None

    # 6. Areal mode now evaluates to READY and renders
    pv.set_controls(capacity_mode="areal")
    assert pv.banner.current_check.status == "READY"
    assert pv._plot_pane.visible is True
    assert pv._plot_pane.object is not None

    db.close()


def test_cycle_tool_modes_and_steppers_synchronization():
    """Verify cycle tool All / Single / Custom modes, slider N of M, and stepper buttons."""
    sidebar = PropertiesSidebar(catalog=None)
    pv = ProfilesView(catalog=None)
    sidebar.set_profiles_view(pv)
    sidebar.set_active_tab("Profiles")

    # 1. Mode "All"
    sidebar._cycle_mode_select.value = "All"
    assert pv.cycle_spec == "all"
    assert sidebar._single_cycle_container.visible is False
    assert sidebar._custom_cycle_container.visible is False

    # 2. Update cycle bounds to M = 20
    sidebar.update_cycle_bounds(20)
    assert sidebar._single_cycle_slider.end == 20
    assert "20" in sidebar._single_cycle_slider.name

    # 3. Mode "Single"
    sidebar._cycle_mode_select.value = "Single"
    assert sidebar._single_cycle_container.visible is True
    assert sidebar._custom_cycle_container.visible is False
    assert pv.cycle_spec == str(sidebar._single_cycle_slider.value)
    assert sidebar._single_cycle_slider.name == "Cycle 1 of 20"

    # Step forward with ▶ button
    sidebar._single_cycle_slider.value = 2
    assert sidebar._single_cycle_slider.name == "Cycle 2 of 20"
    assert pv.cycle_spec == "2"

    # Simulate ◀ button click
    sidebar._cycle_prev_btn.clicks += 1
    assert sidebar._single_cycle_slider.value == 1
    assert sidebar._single_cycle_slider.name == "Cycle 1 of 20"
    assert pv.cycle_spec == "1"

    # Simulate ▶ button click
    sidebar._cycle_next_btn.clicks += 1
    assert sidebar._single_cycle_slider.value == 2
    assert pv.cycle_spec == "2"

    # 4. Mode "Custom"
    sidebar._cycle_mode_select.value = "Custom"
    assert sidebar._single_cycle_container.visible is False
    assert sidebar._custom_cycle_container.visible is True
    sidebar._cycle_input.value = "1, 2, 5-10, every 5"
    assert pv.cycle_spec == "1, 2, 5-10, every 5"


def test_multi_experiment_cycle_missing_legend_fallback():
    """Verify multi-experiment comparison plots selected cycle for all and shows '(no cycle N)' for missing."""
    traces_exp1 = _make_dummy_traces("EXP-0001", n_cycles=1)  # Only has cycle 1
    # Exp 2 lacks cycle 1 in this comparison scenario
    comparison_info = [
        {"experiment_id": "EXP-0001", "display_name": "Cell A", "has_traces": True},
        {"experiment_id": "EXP-0002", "display_name": "Cell B", "has_traces": False},
    ]

    fig = build_profile_figure(
        traces=traces_exp1,
        is_single_exp=False,
        comparison_info=comparison_info,
        cycle_label="1",
    )

    # Both experiments must be represented in the combined legend along with style keys
    legend_traces = [t for t in fig.data if getattr(t, "showlegend", False)]
    legend_names = [t.name for t in legend_traces]
    assert "Cell A" in legend_names
    assert "Cell B (no cycle 1)" in legend_names
    assert "Charge" in legend_names or "Discharge" in legend_names

    exp_legend_traces = [t for t in legend_traces if not str(getattr(t, "legendgroup", "")).startswith("__style")]
    assert len(exp_legend_traces) == 2

    # Cell A must have color 0 (Blue) and Cell B must have color 1 (Vermillion)
    from kabal.ui.plot_style import get_dataset_color
    assert exp_legend_traces[0].line.color == get_dataset_color(0)
    assert exp_legend_traces[1].line.color == get_dataset_color(1)

