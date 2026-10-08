"""Compare mode view for Kabal UI.

Per Phase 8c specifications:
- COMPARE mode:
  1. Top comparison bar:
     - Chips select experiments (each with its Okabe-Ito color swatch, display name, and '✕' remove button).
     - 'Clear all' button when multiple experiments are selected.
     - Clear placeholder when no experiments are selected.
  2. Layout switch:
     - 'Dashboard' (all 4 plots together in a responsive grid).
     - 'One plot' (plot type selector + large plot + collapsible Advanced settings).
  3. Shared controls bar:
     - Cycles selector: All / One (with ‹ › steppers) / Pick…
     - Direction selector: Discharge / Charge / Both (default: Discharge).
     - Units selector: mAh / mAh/g / mAh/cm² (with filled accent + ✓ active indicators).
  4. Dashboard layout:
     - 4-plot responsive grid:
       * Row 1: Voltage Profiles (V vs Q) and Differential Capacity dQ/dV side by side.
       * Row 2: Capacity & Coulombic Efficiency and Capacity Retention side by side.
     - Equal heights, autosizing to card width, fixed card height (no overflow or scrollbars).
     - Each plot card has a '⤢ Focus' button switching layout to One plot with that plot active.
     - Pulsing skeleton loading states while timeseries are processing.
  5. One plot layout:
     - Plot type selector: Profile / dQ/dV / Capacity & CE / Retention.
     - Large full-width plot card (height ~560 px).
     - '⤡ Dashboard' button to return to 4-plot dashboard.
     - Collapsible 'Advanced settings' card:
       * Smoothing method, window length, polynomial order, Gaussian sigma.
       * Voltage grid step ΔV (mV), peak prominence threshold.
       * CE axis range (min/max, autoscale toggle), show incomplete cycles toggle.
       * Retention reference cycle, retention basis (discharge/charge).
       * Export buttons (SVG, PNG, CSV).
  6. Color consistency & Integrity:
     - Stable Okabe-Ito palette (exp index 0 is always Blue, 1 Vermillion, etc.) across ALL 4 plots and top chips.
     - Excluded experiments (e.g. missing active mass in specific mode) are never plotted with 0 capacity on specific axis; listed in warning banner.
     - Rule 14: Never invent numerical values.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Callable
from typing import Any

import pandas as pd
import panel as pn

from kabal.core.analysis.dqdv import DQDVTraceData, prepare_dqdv_series
from kabal.core.analysis.efficiency import (
    CRateBlock,
    CycleSummaryRow,
    compute_cycle_summary,
    detect_c_rate_blocks,
)
from kabal.core.analysis.profiles import (
    ProfileTraceData,
    parse_cycle_spec,
    prepare_profile_series,
)
from kabal.core.model import CYCLE_COL
from kabal.storage.catalog import CatalogManager
from kabal.ui.catalog_sidebar import format_experiment_row_label
from kabal.ui.experiment_view import create_plot_skeleton
from kabal.ui.plot_style import (
    OKABE_ITO_PALETTE,
    build_dqdv_figure,
    build_efficiency_figure,
    build_profile_figure,
)
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

logger = logging.getLogger(__name__)


class CompareView:
    """Compare mode view coordinating experiment chips, shared controls, 4-plot dashboard, and One-plot mode."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_comparison_changed: Callable[[list[str]], None] | None = None,
        on_create_figure_requested: Callable[[], None] | None = None,
        on_view_cycle_table_requested: Callable[[pd.DataFrame, str, str | None], None] | Callable[[pd.DataFrame, str], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.on_comparison_changed = on_comparison_changed
        self.on_create_figure_requested = on_create_figure_requested
        self.on_view_cycle_table_requested = on_view_cycle_table_requested

        # State
        self.selected_experiment_ids: list[str] = []
        self.layout_mode: str = "Dashboard"  # "Dashboard" or "One plot"
        self.active_one_plot_type: str = "Profile"  # "Profile", "dQ/dV", "Capacity & CE", "Retention"
        self.capacity_mode: str = "nominal"  # "nominal", "specific", "areal"
        self.cycle_mode: str = "All"  # "All", "One", "Pick…"
        self.direction_mode: str = "Discharge"  # "Discharge", "Charge", "Both"
        self.current_single_cycle: int = 1
        self.max_available_cycle: int = 1
        self.pick_cycle_spec: str = ""

        # Advanced settings state (Savitzky-Golay smoothing only)
        self.smoothing_window_mv: float = 10.0
        self.savgol_order: int = 3
        self.delta_v_mv: float = 2.0
        self.peak_prominence: float = 0.05
        self.ce_autoscale: bool = False
        self.ce_range_min: float = 80.0
        self.ce_range_max: float = 102.0
        self.show_ce: bool = True
        self.show_incomplete_cycles: bool = False
        self.retention_basis: str = "discharge"
        self.retention_ref_cycle: int = 1
        self.show_grid: bool = False

        # Cache of cycle summaries for CSV export
        self._last_cycle_summaries: list[tuple[str, pd.DataFrame]] = []
        self._last_excluded_experiments: list[str] = []

        # UI Containers
        self._chips_bar = pn.FlexBox(
            sizing_mode="stretch_width",
            styles={
                "align-items": "center",
                "gap": "8px",
                "background": "#f8fafc",
                "border": "1px solid #e2e8f0",
                "border-radius": "8px",
                "padding": "8px 14px",
                "min-height": "48px",
            },
            margin=(0, 0, 10, 0),
        )

        self._shared_controls_bar = pn.Row(
            sizing_mode="stretch_width",
            styles={
                "background": "#ffffff",
                "border": "1px solid #e2e8f0",
                "border-radius": "8px",
                "padding": "8px 14px",
                "align-items": "center",
                "flex-wrap": "wrap",
                "gap": "10px",
            },
            margin=(0, 0, 12, 0),
        )

        # Warning banner for excluded experiments
        self._exclusion_banner = pn.pane.HTML(
            "",
            sizing_mode="stretch_width",
            visible=False,
            margin=(0, 0, 8, 0),
        )

        # Dashboard 4-plot grid
        self._dashboard_container = pn.FlexBox(
            sizing_mode="stretch_width",
            styles={"gap": "16px", "justify-content": "stretch", "flex-wrap": "wrap"},
        )

        # One-plot container
        self._one_plot_container = pn.Column(
            sizing_mode="stretch_width",
            visible=False,
        )

        # Main view container
        self._main_column = pn.Column(
            self._chips_bar,
            self._shared_controls_bar,
            self._exclusion_banner,
            self._dashboard_container,
            self._one_plot_container,
            sizing_mode="stretch_both",
        )

        # Plot Panes & Loading Skeletons
        # Dashboard:
        self._dash_profile_pane = pn.pane.Plotly(sizing_mode="stretch_width", height=330, config={"responsive": True})
        self._dash_profile_loading = create_plot_skeleton("Loading Voltage Profiles...", height=330)

        self._dash_dqdv_pane = pn.pane.Plotly(sizing_mode="stretch_width", height=330, config={"responsive": True})
        self._dash_dqdv_loading = create_plot_skeleton("Computing dQ/dV...", height=330)

        self._dash_efficiency_pane = pn.pane.Plotly(sizing_mode="stretch_width", height=330, config={"responsive": True})
        self._dash_efficiency_loading = create_plot_skeleton("Processing Capacity & CE...", height=330)

        self._dash_retention_pane = pn.pane.Plotly(sizing_mode="stretch_width", height=330, config={"responsive": True})
        self._dash_retention_loading = create_plot_skeleton("Computing Retention...", height=330)

        # One plot:
        self._one_plot_pane = pn.pane.Plotly(css_classes=["kabal-one-plot"], sizing_mode="stretch_width", height=540, config={"responsive": True})
        self._one_plot_loading = create_plot_skeleton("Rendering Plot...", height=540)

        # Build subcomponents
        self._init_shared_controls()
        self._init_dashboard_grid()
        self._init_one_plot_view()
        self._update_chips_bar()

    def panel(self) -> pn.Column:
        """Return root panel layout."""
        return self._main_column

    def set_selected_experiments(self, experiment_ids: list[str]) -> None:
        """Update selected comparison experiments and re-render."""
        if set(self.selected_experiment_ids) == set(experiment_ids) and len(self.selected_experiment_ids) == len(experiment_ids):
            # Same experiments in same order, no-op
            return
        self.selected_experiment_ids = list(experiment_ids)
        self._update_chips_bar()
        self._detect_max_available_cycle()
        self.refresh()

    def remove_experiment(self, exp_id: str) -> None:
        """Remove an experiment from comparison."""
        if exp_id in self.selected_experiment_ids:
            new_list = [eid for eid in self.selected_experiment_ids if eid != exp_id]
            self.selected_experiment_ids = new_list
            self._update_chips_bar()
            self._detect_max_available_cycle()
            if self.on_comparison_changed:
                self.on_comparison_changed(new_list)
            self.refresh()

    def clear_all(self) -> None:
        """Clear all selected comparison experiments."""
        self.selected_experiment_ids = []
        self._update_chips_bar()
        if self.on_comparison_changed:
            self.on_comparison_changed([])
        self.refresh()

    def _format_experiment_name(self, exp: dict[str, Any] | None, exp_id: str) -> str:
        """Format display label for an experiment, preferring name when label is generic."""
        if not exp:
            return exp_id
        lbl = format_experiment_row_label(exp)
        if lbl.startswith("Exp ") and exp.get("name"):
            return str(exp["name"])
        return lbl

    def set_layout_mode(self, mode: str) -> None:
        """Set layout mode ('Dashboard' or 'One plot') and sync widget."""
        self.layout_mode = mode
        if hasattr(self, "_layout_mode_btn") and self._layout_mode_btn.value != mode:
            self._layout_mode_btn.value = mode
        self.refresh()

    def refresh(self) -> None:
        """Re-render active comparison view (Dashboard or One plot)."""
        self._update_chips_bar()
        if not self.selected_experiment_ids:
            self._clear_all_plots()
            return

        if self.layout_mode == "Dashboard":
            self._dashboard_container.visible = True
            self._one_plot_container.visible = False
            self._render_dashboard()
        else:
            self._dashboard_container.visible = False
            self._one_plot_container.visible = True
            self._render_one_plot()

    # =========================================================================
    # Chips Bar
    # =========================================================================

    def _update_chips_bar(self) -> None:
        """Rebuild top chips bar with Okabe-Ito colors and removal buttons."""
        self._chips_bar.clear()

        if not self.selected_experiment_ids:
            placeholder = pn.pane.HTML(
                "<span style='color: #64748b; font-size: 0.88rem; font-style: italic;'>"
                "No experiments selected for comparison. Select experiments using the checkboxes in the Library on the left."
                "</span>",
                margin=(4, 0, 0, 0),
            )
            self._chips_bar.append(placeholder)
            return

        label_pane = pn.pane.HTML(
            f"<b style='font-size: 0.88rem; color: #1f3a5f; margin-right: 6px;'>Comparing ({len(self.selected_experiment_ids)}):</b>",
            margin=(5, 0, 0, 0),
        )
        self._chips_bar.append(label_pane)

        for idx, exp_id in enumerate(self.selected_experiment_ids):
            color = OKABE_ITO_PALETTE[idx % len(OKABE_ITO_PALETTE)]
            exp = self.catalog.get_experiment(exp_id) if self.catalog else None
            exp_label = self._format_experiment_name(exp, exp_id)

            chip_html = (
                f"<div style='display:inline-flex; align-items:center; background:#ffffff; "
                f"border:1px solid #cbd5e1; border-radius:16px; padding:3px 10px; font-size:0.82rem; "
                f"box-shadow:0 1px 2px rgba(0,0,0,0.04);'>"
                f"<span style='display:inline-block; width:10px; height:10px; border-radius:50%; "
                f"background-color:{color}; margin-right:6px;'></span>"
                f"<span style='font-weight:600; color:#1e293b; margin-right:6px;'>{exp_label}</span>"
                f"</div>"
            )
            chip_pane = pn.pane.HTML(chip_html, margin=(2, 0, 0, 0))

            remove_btn = pn.widgets.Button(
                name="✕",
                button_type="default",
                width=26,
                height=26,
                styles={
                    "font-size": "0.75rem",
                    "padding": "0",
                    "min-width": "26px",
                    "border-radius": "13px",
                    "border": "1px solid #cbd5e1",
                    "background": "#ffffff",
                    "color": "#64748b",
                    "line-height": "1",
                },
                margin=(2, 8, 0, -4),
            )

            def make_remove_cb(target_eid: str):
                def _cb(_e: Any) -> None:
                    self.remove_experiment(target_eid)
                return _cb

            remove_btn.on_click(make_remove_cb(exp_id))
            self._chips_bar.extend([chip_pane, remove_btn])

        if len(self.selected_experiment_ids) > 1:
            clear_btn = pn.widgets.Button(
                name="Clear all",
                button_type="default",
                width=80,
                styles={"font-size": "0.78rem", "color": "#64748b"},
                margin=(2, 0, 0, 6),
            )
            clear_btn.on_click(lambda _e: self.clear_all())
            self._chips_bar.append(clear_btn)

    # =========================================================================
    # Shared Controls Bar
    # =========================================================================

    def _init_shared_controls(self) -> None:
        """Initialize the shared controls bar."""
        # 1. Layout Mode Switch
        self._layout_mode_btn = pn.widgets.RadioButtonGroup(
            name="Layout",
            options=["Dashboard", "One plot"],
            value="Dashboard",
            button_type="default",
            width=180,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_layout_change(event: Any) -> None:
            self.set_layout_mode(event.new)

        self._layout_mode_btn.param.watch(on_layout_change, "value")

        # 2. Cycles Selector
        self._cycle_mode_btn = pn.widgets.RadioButtonGroup(
            name="Cycles",
            options=["All", "One", "Pick…"],
            value="All",
            button_type="default",
            width=200,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_cycle_mode_change(event: Any) -> None:
            self.cycle_mode = event.new
            self._update_cycle_stepper_visibility()
            self.refresh()

        self._cycle_mode_btn.param.watch(on_cycle_mode_change, "value")

        self._prev_cycle_btn = pn.widgets.Button(name="‹", button_type="default", width=32, margin=(0, 2))
        self._next_cycle_btn = pn.widgets.Button(name="›", button_type="default", width=32, margin=(0, 2))
        self._cycle_stepper_label = pn.pane.HTML(
            "<span style='font-size:0.85rem; font-weight:600; padding:4px 6px;'>Cycle 1</span>",
            margin=(0, 2),
        )

        def on_prev(_e: Any) -> None:
            if self.current_single_cycle > 1:
                self.current_single_cycle -= 1
                self._update_cycle_stepper_label()
                self.refresh()

        def on_next(_e: Any) -> None:
            if self.current_single_cycle < self.max_available_cycle:
                self.current_single_cycle += 1
                self._update_cycle_stepper_label()
                self.refresh()

        self._prev_cycle_btn.on_click(on_prev)
        self._next_cycle_btn.on_click(on_next)

        self._stepper_box = pn.Row(
            self._prev_cycle_btn,
            self._cycle_stepper_label,
            self._next_cycle_btn,
            visible=False,
            styles={"align-items": "center"},
            margin=(0, 0, 0, 4),
        )

        self._pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2, 5 or 1-5",
            width=130,
            visible=False,
            margin=(0, 0, 0, 4),
        )

        def on_pick_change(event: Any) -> None:
            self.pick_cycle_spec = event.new.strip()
            self.refresh()

        self._pick_input.param.watch(on_pick_change, "value")

        # 3. Direction Selector
        self._direction_mode_btn = pn.widgets.RadioButtonGroup(
            name="Direction",
            options=["Discharge", "Charge", "Both"],
            value="Discharge",
            button_type="default",
            width=220,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_direction_change(event: Any) -> None:
            self.direction_mode = event.new
            self.refresh()

        self._direction_mode_btn.param.watch(on_direction_change, "value")

        # 4. Units Selector
        self._unit_mode_btn = pn.widgets.RadioButtonGroup(
            name="Units",
            options=["mAh", "mAh/g", "mAh/cm²"],
            value="mAh",
            button_type="default",
            width=210,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_unit_change(event: Any) -> None:
            val = event.new
            if val == "mAh":
                self.capacity_mode = "nominal"
            elif val == "mAh/g":
                self.capacity_mode = "specific"
            elif val == "mAh/cm²":
                self.capacity_mode = "areal"
            self.refresh()

        self._unit_mode_btn.param.watch(on_unit_change, "value")

        # 5. Action Buttons
        create_fig_btn = pn.widgets.Button(name="Create figure", button_type="default", width=110)
        if self.on_create_figure_requested:
            create_fig_btn.on_click(lambda _e: self.on_create_figure_requested())

        self._shared_controls_bar.extend([
            pn.pane.HTML("<b style='color:#334155; font-size:0.85rem; margin-right:4px;'>Layout:</b>", margin=(6, 0, 0, 0)),
            self._layout_mode_btn,
            pn.pane.HTML("<span style='border-left:1px solid #cbd5e1; height:24px; margin:0 8px;'></span>", margin=(4, 0, 0, 0)),
            pn.pane.HTML("<b style='color:#334155; font-size:0.85rem; margin-right:4px;'>Cycles:</b>", margin=(6, 0, 0, 0)),
            self._cycle_mode_btn,
            self._stepper_box,
            self._pick_input,
            pn.pane.HTML("<span style='border-left:1px solid #cbd5e1; height:24px; margin:0 8px;'></span>", margin=(4, 0, 0, 0)),
            pn.pane.HTML("<b style='color:#334155; font-size:0.85rem; margin-right:4px;'>Direction:</b>", margin=(6, 0, 0, 0)),
            self._direction_mode_btn,
            pn.pane.HTML("<span style='border-left:1px solid #cbd5e1; height:24px; margin:0 8px;'></span>", margin=(4, 0, 0, 0)),
            pn.pane.HTML("<b style='color:#334155; font-size:0.85rem; margin-right:4px;'>Units:</b>", margin=(6, 0, 0, 0)),
            self._unit_mode_btn,
            pn.Spacer(),
            create_fig_btn,
        ])

    def _update_cycle_stepper_visibility(self) -> None:
        """Toggle cycle stepper or picker input visibility."""
        if self.cycle_mode == "One":
            self._stepper_box.visible = True
            self._pick_input.visible = False
        elif self.cycle_mode == "Pick…":
            self._stepper_box.visible = False
            self._pick_input.visible = True
        else:
            self._stepper_box.visible = False
            self._pick_input.visible = False

    def _update_cycle_stepper_label(self) -> None:
        """Update cycle stepper text label."""
        self._cycle_stepper_label.object = (
            f"<span style='font-size:0.85rem; font-weight:600; padding:4px 6px;'>"
            f"Cycle {self.current_single_cycle} of {self.max_available_cycle}</span>"
        )

    def _detect_max_available_cycle(self) -> None:
        """Detect highest cycle number among selected experiments."""
        if not self.selected_experiment_ids or not self.catalog:
            self.max_available_cycle = 1
            return

        max_c = 1
        for eid in self.selected_experiment_ids:
            df = self._get_timeseries(eid)
            if df is not None and not df.empty and CYCLE_COL in df.columns:
                c_series = df[CYCLE_COL].dropna()
                if not c_series.empty:
                    max_c = max(max_c, int(c_series.max()))

        self.max_available_cycle = max(1, max_c)
        self.current_single_cycle = min(self.current_single_cycle, self.max_available_cycle)
        self._update_cycle_stepper_label()

    # =========================================================================
    # Dashboard Grid (4 Plots)
    # =========================================================================

    def _init_dashboard_grid(self) -> None:
        """Initialize the 4-plot responsive dashboard grid."""
        self._dashboard_container.clear()

        card_profiles = self._build_dashboard_plot_card(
            title="📈 Voltage Profiles",
            subtitle="Voltage vs Capacity",
            plot_pane=self._dash_profile_pane,
            loading_pane=self._dash_profile_loading,
            focus_target="Profile",
        )

        card_dqdv = self._build_dashboard_plot_card(
            title="📊 Differential Capacity",
            subtitle="dQ/dV vs Voltage",
            plot_pane=self._dash_dqdv_pane,
            loading_pane=self._dash_dqdv_loading,
            focus_target="dQ/dV",
        )

        card_efficiency = self._build_dashboard_plot_card(
            title="📉 Capacity & Coulombic Efficiency",
            subtitle="Capacity & CE vs Cycle",
            plot_pane=self._dash_efficiency_pane,
            loading_pane=self._dash_efficiency_loading,
            focus_target="Capacity & CE",
        )

        card_retention = self._build_dashboard_plot_card(
            title="🔄 Capacity Retention",
            subtitle="Retention % vs Cycle",
            plot_pane=self._dash_retention_pane,
            loading_pane=self._dash_retention_loading,
            focus_target="Retention",
        )

        self._dashboard_container.extend([
            card_profiles,
            card_dqdv,
            card_efficiency,
            card_retention,
        ])

    def _build_dashboard_plot_card(
        self,
        title: str,
        subtitle: str,
        plot_pane: pn.pane.Plotly,
        loading_pane: pn.pane.HTML,
        focus_target: str,
    ) -> pn.Column:
        """Build an individual responsive card for the 4-plot dashboard."""
        focus_btn = pn.widgets.Button(
            name="⤢ Focus",
            button_type="default",
            width=80,
            styles={"font-size": "0.8rem", "padding": "2px 8px"},
        )

        def on_focus_click(_e: Any) -> None:
            self.active_one_plot_type = focus_target
            self._one_plot_selector.value = focus_target
            self.set_layout_mode("One plot")

        focus_btn.on_click(on_focus_click)

        header_row = pn.Row(
            pn.Column(
                pn.pane.HTML(f"<b style='color:#1f3a5f; font-size:0.95rem;'>{title}</b>", margin=(0, 0, 0, 0)),
                pn.pane.HTML(f"<span style='color:#64748b; font-size:0.78rem;'>{subtitle}</span>", margin=(0, 0, 0, 0)),
                margin=(0, 0, 0, 0),
            ),
            pn.Spacer(),
            focus_btn,
            sizing_mode="stretch_width",
            styles={"align-items": "center"},
            margin=(0, 0, 6, 0),
        )

        card = pn.Column(
            header_row,
            loading_pane,
            plot_pane,
            height=420,
            sizing_mode="stretch_width",
            styles={
                "flex": "1 1 520px",
                "min-width": "460px",
                "box-sizing": "border-box",
                "background": "#ffffff",
                "border": "1px solid #e2e8f0",
                "border-radius": "8px",
                "padding": "12px",
                "box-shadow": "0 1px 3px rgba(0,0,0,0.05)",
                "overflow": "hidden",
            },
            margin=(0, 0, 16, 0),
        )
        return card

    # =========================================================================
    # One Plot View with Advanced Settings
    # =========================================================================

    def _init_one_plot_view(self) -> None:
        """Initialize the One-plot view with large plot and Advanced settings card."""
        self._one_plot_container.clear()

        # Selector Bar
        self._one_plot_selector = pn.widgets.RadioButtonGroup(
            name="Plot Type",
            options=["Profile", "dQ/dV", "Capacity & CE", "Retention"],
            value=self.active_one_plot_type,
            button_type="default",
            width=360,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_one_plot_select(event: Any) -> None:
            self.active_one_plot_type = event.new
            self._update_advanced_settings_visibility()
            self._render_one_plot()

        self._one_plot_selector.param.watch(on_one_plot_select, "value")

        back_to_dash_btn = pn.widgets.Button(
            name="⤡ Dashboard (4 plots)",
            button_type="primary",
            width=160,
            styles={"font-size": "0.85rem"},
        )

        def on_back_to_dash(_e: Any) -> None:
            self.set_layout_mode("Dashboard")

        back_to_dash_btn.on_click(on_back_to_dash)

        top_row = pn.Row(
            pn.pane.HTML("<b style='color:#1f3a5f; font-size:1.0rem; margin-right:8px;'>Plot Type:</b>", margin=(6, 0, 0, 0)),
            self._one_plot_selector,
            pn.Spacer(),
            back_to_dash_btn,
            sizing_mode="stretch_width",
            styles={"align-items": "center"},
            margin=(0, 0, 10, 0),
        )

        # Plot Card
        plot_card = pn.Column(
            self._one_plot_loading,
            self._one_plot_pane,
            sizing_mode="stretch_width",
            styles={
                "background": "#ffffff",
                "border": "1px solid #e2e8f0",
                "border-radius": "8px",
                "padding": "12px",
                "box-shadow": "0 1px 3px rgba(0,0,0,0.05)",
                "overflow": "hidden",
            },
            margin=(0, 0, 16, 0),
        )

        # Advanced Settings Section
        advanced_card = self._build_advanced_settings_card()

        self._one_plot_container.extend([
            top_row,
            plot_card,
            advanced_card,
        ])

    def _build_advanced_settings_card(self) -> pn.Card:
        """Build collapsible Advanced settings card for tuning parameters and exporting."""
        # Profile & dQ/dV Settings (Savitzky-Golay only)
        self._adv_window_input = pn.widgets.FloatInput(
            name="Window length (mV)",
            value=self.smoothing_window_mv,
            start=1.0,
            step=1.0,
            width=150,
        )
        self._adv_order_input = pn.widgets.IntInput(
            name="Polynomial order",
            value=self.savgol_order,
            start=1,
            end=5,
            width=130,
        )
        self._adv_delta_v_input = pn.widgets.FloatInput(
            name="ΔV step (mV)",
            value=self.delta_v_mv,
            start=0.1,
            step=0.5,
            width=120,
        )
        self._adv_peak_prom_input = pn.widgets.FloatInput(
            name="Peak prominence",
            value=self.peak_prominence,
            start=0.001,
            step=0.01,
            width=130,
        )

        # Capacity & CE Settings
        self._adv_show_ce_check = pn.widgets.Checkbox(
            name="Show Coulombic Efficiency (◆)",
            value=self.show_ce,
            width=230,
        )
        self._adv_ce_autoscale_check = pn.widgets.Checkbox(
            name="Autoscale CE axis",
            value=self.ce_autoscale,
            width=150,
        )
        self._adv_ce_min_input = pn.widgets.FloatInput(
            name="CE min (%)",
            value=self.ce_range_min,
            step=5.0,
            width=110,
        )
        self._adv_ce_max_input = pn.widgets.FloatInput(
            name="CE max (%)",
            value=self.ce_range_max,
            step=5.0,
            width=110,
        )
        self._adv_show_incomplete_check = pn.widgets.Checkbox(
            name="Show incomplete cycles (✕)",
            value=self.show_incomplete_cycles,
            width=210,
        )

        # Retention Settings
        self._adv_ret_ref_input = pn.widgets.IntInput(
            name="Retention reference cycle",
            value=self.retention_ref_cycle,
            start=1,
            width=160,
        )
        self._adv_ret_basis_select = pn.widgets.Select(
            name="Retention basis",
            options=["discharge", "charge"],
            value=self.retention_basis,
            width=140,
        )

        # Common
        self._adv_show_grid_check = pn.widgets.Checkbox(
            name="Show gridlines",
            value=self.show_grid,
            width=130,
        )

        # Watch for changes to trigger refresh
        def on_param_change(_event: Any) -> None:
            self.smoothing_window_mv = float(self._adv_window_input.value or 15.0)
            self.savgol_order = int(self._adv_order_input.value or 2)
            self.delta_v_mv = float(self._adv_delta_v_input.value or 2.0)
            self.peak_prominence = float(self._adv_peak_prom_input.value or 0.05)
            self.show_ce = self._adv_show_ce_check.value
            self.ce_autoscale = self._adv_ce_autoscale_check.value
            self.ce_range_min = float(self._adv_ce_min_input.value or 80.0)
            self.ce_range_max = float(self._adv_ce_max_input.value or 102.0)
            self.show_incomplete_cycles = self._adv_show_incomplete_check.value
            self.retention_ref_cycle = int(self._adv_ret_ref_input.value or 1)
            self.retention_basis = self._adv_ret_basis_select.value
            self.show_grid = self._adv_show_grid_check.value
            self._update_advanced_settings_visibility()
            self.refresh()

        self._adv_window_input.param.watch(on_param_change, "value")
        self._adv_order_input.param.watch(on_param_change, "value")
        self._adv_delta_v_input.param.watch(on_param_change, "value")
        self._adv_peak_prom_input.param.watch(on_param_change, "value")
        self._adv_show_ce_check.param.watch(on_param_change, "value")
        self._adv_ce_autoscale_check.param.watch(on_param_change, "value")
        self._adv_ce_min_input.param.watch(on_param_change, "value")
        self._adv_ce_max_input.param.watch(on_param_change, "value")
        self._adv_show_incomplete_check.param.watch(on_param_change, "value")
        self._adv_ret_ref_input.param.watch(on_param_change, "value")
        self._adv_ret_basis_select.param.watch(on_param_change, "value")
        self._adv_show_grid_check.param.watch(on_param_change, "value")

        # Export row
        self._export_csv_download = pn.widgets.FileDownload(
            label="⬇️ Download CSV",
            button_type="default",
            width=140,
            filename="comparison_data.csv",
            callback=self._generate_csv_download_data,
        )

        export_svg_btn = pn.widgets.Button(name="⬇️ Download SVG", button_type="default", width=140)
        export_svg_btn.js_on_click(
            code="""
            function findVisiblePlotEl(root) {
                if (!root) return null;
                const plots = root.querySelectorAll ? Array.from(root.querySelectorAll('.kabal-one-plot .js-plotly-plot, .js-plotly-plot')) : [];
                for (const p of plots) {
                    if (p.offsetWidth > 0 && p.offsetHeight > 0) return p;
                }
                const children = root.querySelectorAll ? root.querySelectorAll('*') : [];
                for (const child of children) {
                    if (child.shadowRoot) {
                        const res = findVisiblePlotEl(child.shadowRoot);
                        if (res) return res;
                    }
                }
                return null;
            }
            var el = findVisiblePlotEl(document.body);
            if (el && window.Plotly) {
                window.Plotly.downloadImage(el, {format: 'svg', filename: 'kabal_compare_vector'});
            }
            """
        )

        export_png_btn = pn.widgets.Button(name="⬇️ Download PNG (600 DPI)", button_type="default", width=180)
        export_png_btn.js_on_click(
            code="""
            function findVisiblePlotEl(root) {
                if (!root) return null;
                const plots = root.querySelectorAll ? Array.from(root.querySelectorAll('.kabal-one-plot .js-plotly-plot, .js-plotly-plot')) : [];
                for (const p of plots) {
                    if (p.offsetWidth > 0 && p.offsetHeight > 0) return p;
                }
                const children = root.querySelectorAll ? root.querySelectorAll('*') : [];
                for (const child of children) {
                    if (child.shadowRoot) {
                        const res = findVisiblePlotEl(child.shadowRoot);
                        if (res) return res;
                    }
                }
                return null;
            }
            var el = findVisiblePlotEl(document.body);
            if (el && window.Plotly) {
                window.Plotly.downloadImage(el, {format: 'png', scale: 6.25, filename: 'kabal_compare_600dpi'});
            }
            """
        )

        # Group rows
        self._adv_profile_row = pn.Row(
            self._adv_window_input,
            self._adv_order_input,
            self._adv_delta_v_input,
            self._adv_peak_prom_input,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "8px"},
            margin=(0, 0, 8, 0),
        )

        self._adv_efficiency_row = pn.Row(
            self._adv_show_ce_check,
            self._adv_ce_autoscale_check,
            self._adv_ce_min_input,
            self._adv_ce_max_input,
            self._adv_show_incomplete_check,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "8px"},
            margin=(0, 0, 8, 0),
        )

        self._adv_retention_row = pn.Row(
            self._adv_ret_ref_input,
            self._adv_ret_basis_select,
            self._adv_show_incomplete_check,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "8px"},
            margin=(0, 0, 8, 0),
        )

        export_row = pn.Row(
            pn.pane.HTML("<b style='color:#334155; font-size:0.88rem; margin-right:8px;'>Export:</b>", margin=(6, 0, 0, 0)),
            export_svg_btn,
            export_png_btn,
            self._export_csv_download,
            self._adv_show_grid_check,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "8px"},
            margin=(8, 0, 0, 0),
        )

        self._update_advanced_settings_visibility()

        advanced_card = pn.Card(
            self._adv_profile_row,
            self._adv_efficiency_row,
            self._adv_retention_row,
            export_row,
            title="⚙️ Advanced Settings & Export",
            collapsed=True,
            header_background="#f8fafc",
            header_color="#1f3a5f",
            sizing_mode="stretch_width",
            styles={
                "border": "1px solid #e2e8f0",
                "border-radius": "8px",
                "margin-top": "8px",
            },
        )
        return advanced_card

    def _update_advanced_settings_visibility(self) -> None:
        """Show only relevant advanced settings for current active one-plot type."""
        is_profile_or_dq = self.active_one_plot_type in ("Profile", "dQ/dV")
        is_eff = self.active_one_plot_type == "Capacity & CE"
        is_ret = self.active_one_plot_type == "Retention"

        self._adv_profile_row.visible = is_profile_or_dq
        self._adv_efficiency_row.visible = is_eff
        self._adv_retention_row.visible = is_ret

    def _generate_csv_download_data(self) -> io.BytesIO:
        """Produce CSV stream containing summary data of compared experiments."""
        bio = io.BytesIO()
        if not self._last_cycle_summaries:
            bio.write(b"No data available for export.\n")
            bio.seek(0)
            return bio

        dfs = []
        for exp_name, df_sum in self._last_cycle_summaries:
            if df_sum is not None and not df_sum.empty:
                df_tagged = df_sum.copy()
                df_tagged.insert(0, "experiment", exp_name)
                dfs.append(df_tagged)

        if dfs:
            combined = pd.concat(dfs, ignore_index=True)
            combined.to_csv(bio, index=False)
        else:
            bio.write(b"No cycle summary available.\n")

        bio.seek(0)
        return bio

    # =========================================================================
    # Data Processing & Rendering
    # =========================================================================

    def _resolve_selected_cycles(self) -> list[int] | None:
        """Resolve current cycle filter from shared controls."""
        if self.cycle_mode == "All":
            return None
        elif self.cycle_mode == "One":
            return [self.current_single_cycle]
        elif self.cycle_mode == "Pick…":
            if not self.pick_cycle_spec:
                return None
            return parse_cycle_spec(self.pick_cycle_spec, list(range(1, self.max_available_cycle + 1)))
        return None

    def _get_timeseries(self, exp_id: str) -> pd.DataFrame | None:
        """Fetch timeseries dataframe for an experiment."""
        if not self.catalog:
            return None
        exp = self.catalog.get_experiment(exp_id)
        if not exp:
            return None
        merged_id = exp.get("merged_dataset_id")
        if merged_id:
            return self.catalog.get_timeseries(merged_id)
        members = self.catalog.get_experiment_members(exp_id)
        for m in members:
            ds_id = m.get("dataset_id")
            if ds_id:
                df = self.catalog.get_timeseries(ds_id)
                if df is not None and not df.empty:
                    return df
        return None

    def _clear_all_plots(self) -> None:
        """Clear all plot panes when no experiments are selected."""
        self._exclusion_banner.visible = False
        self._dash_profile_pane.object = None
        self._dash_dqdv_pane.object = None
        self._dash_efficiency_pane.object = None
        self._dash_retention_pane.object = None
        self._one_plot_pane.object = None

    def _prepare_experiment_data(self) -> tuple[
        list[dict[str, Any]],
        list[ProfileTraceData],
        list[DQDVTraceData],
        list[tuple[str, str, list[CycleSummaryRow], list[CRateBlock]]],
        list[str],
    ]:
        """Process timeseries into canonical traces across all compared experiments."""
        comparison_info: list[dict[str, Any]] = []
        all_profile_traces: list[ProfileTraceData] = []
        all_dqdv_traces: list[DQDVTraceData] = []
        datasets_summary: list[tuple[str, str, list[CycleSummaryRow], list[CRateBlock]]] = []
        excluded_names: list[str] = []
        self._last_cycle_summaries = []

        selected_cycles = self._resolve_selected_cycles()

        # Step types for profile & dQ/dV
        if self.direction_mode == "Discharge":
            step_types = ("discharge",)
        elif self.direction_mode == "Charge":
            step_types = ("charge",)
        else:
            step_types = ("charge", "discharge")

        for exp_id in self.selected_experiment_ids:
            exp = self.catalog.get_experiment(exp_id) if self.catalog else None
            if not exp:
                continue

            exp_name = self._format_experiment_name(exp, exp_id)
            df = self._get_timeseries(exp_id)
            if df is None or df.empty:
                comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
                continue

            cell_role = exp.get("cell_role", "active")
            active_m = exp.get("active_mass_g")
            area_cm2 = exp.get("area_cm2")
            ref_m = exp.get("active_mass_g") if cell_role == "control" else None

            # Check eligibility for current capacity mode
            # Rule 1: Exclude experiments that cannot satisfy specific or areal mode
            if self.capacity_mode == "specific" and not active_m and not ref_m:
                excluded_names.append(f"{exp_name} (missing active mass)")
                comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
                continue
            if self.capacity_mode == "areal" and not area_cm2:
                excluded_names.append(f"{exp_name} (missing area)")
                comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
                continue

            # 1. Profiles traces
            try:
                p_traces = prepare_profile_series(
                    df=df,
                    exp_metadata=exp,
                    mode=self.capacity_mode,
                    cycle_filter=selected_cycles,
                    step_types=step_types,
                    reference_mass_g=ref_m,
                )
                all_profile_traces.extend(p_traces)
            except (ValueError, KeyError, RuntimeError, TypeError) as e:
                logger.warning("Error preparing profiles for %s: %s", exp_id, e)
                p_traces = []

            # 2. dQ/dV traces
            try:
                dq_traces = prepare_dqdv_series(
                    df=df,
                    exp_metadata=exp,
                    mode=self.capacity_mode,
                    cycle_filter=selected_cycles,
                    step_types=step_types,
                    delta_V_V=self.delta_v_mv * 1e-3,
                    apply_smoothing=True,
                    smoothing_window_mV=self.smoothing_window_mv,
                    savgol_order=self.savgol_order,
                    find_peaks_enabled=True,
                    peak_prominence=self.peak_prominence,
                    reference_mass_g=ref_m,
                )
                all_dqdv_traces.extend(dq_traces)
            except (ValueError, KeyError, RuntimeError, TypeError) as e:
                logger.warning("Error preparing dQ/dV for %s: %s", exp_id, e)
                dq_traces = []

            # 3. Efficiency & Retention summary
            try:
                first_dir = str(exp.get("first_half_cycle") or "discharge")
                sum_df, rows = compute_cycle_summary(
                    df=df,
                    first_half_cycle=first_dir,
                    mode=self.capacity_mode,
                    active_mass_g=active_m,
                    area_cm2=area_cm2,
                    reference_mass_g=ref_m,
                    reference_cycle=self.retention_ref_cycle,
                    retention_basis=self.retention_basis,
                )
                blocks = detect_c_rate_blocks(rows)
                datasets_summary.append((exp_id, exp_name, rows, blocks))
                self._last_cycle_summaries.append((exp_name, sum_df))
            except (ValueError, KeyError, RuntimeError, TypeError) as e:
                logger.warning("Error computing cycle summary for %s: %s", exp_id, e)

            comparison_info.append({
                "experiment_id": exp_id,
                "display_name": exp_name,
                "has_traces": bool(p_traces or dq_traces),
            })

        return comparison_info, all_profile_traces, all_dqdv_traces, datasets_summary, excluded_names

    def _update_exclusion_banner(self, excluded_names: list[str]) -> None:
        """Update exclusion banner warning when experiments are skipped."""
        if not excluded_names:
            self._exclusion_banner.visible = False
            return

        names_str = ", ".join(f"<b>{name}</b>" for name in excluded_names)
        self._exclusion_banner.object = (
            f"<div style='background:#fffbeb; border:1px solid #fde68a; border-radius:6px; "
            f"padding:8px 12px; color:#92400e; font-size:0.85rem;'>"
            f"⚠️ <b>Excluded from {self.capacity_mode} display:</b> {names_str}."
            f"</div>"
        )
        self._exclusion_banner.visible = True

    def _get_common_reference_electrode(self) -> str:
        """Return reference electrode string if all compared experiments share the same one."""
        if not self.catalog:
            return ""
        refs = {
            str(exp["reference_electrode"]).strip()
            for eid in self.selected_experiment_ids
            if (exp := self.catalog.get_experiment(eid)) and exp.get("reference_electrode")
        }
        refs.discard("")
        return next(iter(refs)) if len(refs) == 1 else ""

    def _render_dashboard(self) -> None:
        """Render all four plots together in the dashboard."""
        (
            comp_info,
            profile_traces,
            dqdv_traces,
            eff_summaries,
            excluded,
        ) = self._prepare_experiment_data()

        self._update_exclusion_banner(excluded)
        ref_el = self._get_common_reference_electrode()

        # 1. Profiles
        fig_p = build_profile_figure(
            traces=profile_traces,
            is_single_exp=False,
            mode=self.capacity_mode,
            comparison_info=comp_info,
            show_grid=self.show_grid,
            reference_electrode=ref_el,
            is_export=False,
        )
        fig_p.update_layout(height=330, autosize=True, width=None)
        self._dash_profile_pane.object = fig_p

        # 2. dQ/dV
        fig_dq = build_dqdv_figure(
            traces=dqdv_traces,
            is_single_exp=False,
            mode=self.capacity_mode,
            comparison_info=comp_info,
            show_grid=self.show_grid,
            reference_electrode=ref_el,
            is_export=False,
        )
        fig_dq.update_layout(height=330, autosize=True, width=None)
        self._dash_dqdv_pane.object = fig_dq

        # 3. Capacity & CE
        fig_eff = build_efficiency_figure(
            datasets_summary=eff_summaries,
            view_type="capacity_ce",
            mode=self.capacity_mode,
            capacity_direction=self.direction_mode,
            show_ce=self.show_ce,
            show_incomplete_cycles=self.show_incomplete_cycles,
            show_grid=self.show_grid,
            ce_autoscale=self.ce_autoscale,
            ce_range=(self.ce_range_min, self.ce_range_max),
            is_export=False,
        )
        fig_eff.update_layout(height=330, autosize=True, width=None)
        self._dash_efficiency_pane.object = fig_eff

        # 4. Retention
        fig_ret = build_efficiency_figure(
            datasets_summary=eff_summaries,
            view_type="retention",
            mode=self.capacity_mode,
            reference_cycle=self.retention_ref_cycle,
            retention_basis=self.retention_basis,
            show_incomplete_cycles=self.show_incomplete_cycles,
            show_grid=self.show_grid,
            is_export=False,
        )
        fig_ret.update_layout(height=330, autosize=True, width=None)
        self._dash_retention_pane.object = fig_ret

    def _render_one_plot(self) -> None:
        """Render selected plot in large full-width One-plot mode."""
        (
            comp_info,
            profile_traces,
            dqdv_traces,
            eff_summaries,
            excluded,
        ) = self._prepare_experiment_data()

        self._update_exclusion_banner(excluded)
        ref_el = self._get_common_reference_electrode()

        if self.active_one_plot_type == "Profile":
            fig = build_profile_figure(
                traces=profile_traces,
                is_single_exp=False,
                mode=self.capacity_mode,
                comparison_info=comp_info,
                show_grid=self.show_grid,
                reference_electrode=ref_el,
                is_export=False,
            )
        elif self.active_one_plot_type == "dQ/dV":
            fig = build_dqdv_figure(
                traces=dqdv_traces,
                is_single_exp=False,
                mode=self.capacity_mode,
                comparison_info=comp_info,
                show_grid=self.show_grid,
                reference_electrode=ref_el,
                is_export=False,
            )
        elif self.active_one_plot_type == "Capacity & CE":
            fig = build_efficiency_figure(
                datasets_summary=eff_summaries,
                view_type="capacity_ce",
                mode=self.capacity_mode,
                capacity_direction=self.direction_mode,
                show_ce=self.show_ce,
                show_incomplete_cycles=self.show_incomplete_cycles,
                show_grid=self.show_grid,
                ce_autoscale=self.ce_autoscale,
                ce_range=(self.ce_range_min, self.ce_range_max),
                is_export=False,
            )
        else:  # Retention
            fig = build_efficiency_figure(
                datasets_summary=eff_summaries,
                view_type="retention",
                mode=self.capacity_mode,
                reference_cycle=self.retention_ref_cycle,
                retention_basis=self.retention_basis,
                show_incomplete_cycles=self.show_incomplete_cycles,
                show_grid=self.show_grid,
                is_export=False,
            )

        fig.update_layout(height=540, autosize=True, width=None)
        self._one_plot_pane.object = fig
