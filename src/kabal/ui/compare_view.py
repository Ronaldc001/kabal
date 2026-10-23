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
import plotly.graph_objects as go

from kabal.core.analysis.dqdv import DQDVTraceData, prepare_dqdv_series
from kabal.core.analysis.efficiency import (
    CRateBlock,
    CycleSummaryRow,
    compute_cycle_summary_cached,
    detect_c_rate_blocks,
)
from kabal.core.analysis.memo import frame_fingerprint, meta_fingerprint
from kabal.core.analysis.profiles import (
    ProfileTraceData,
    parse_cycle_spec,
    prepare_profile_series,
)
from kabal.core.linking import extract_filename_metadata
from kabal.core.model import CYCLE_COL
from kabal.storage.catalog import CatalogManager
from kabal.ui import figure_cache
from kabal.ui.busy import _safe_execute, get_busy_controller, run_busy
from kabal.ui.catalog_sidebar import format_experiment_row_label
from kabal.ui.compare_drt import CompareDRTCard
from kabal.ui.eis_labels import absolute_spectrum_start_times, experiment_eis_labels
from kabal.ui.eis_prefs import load_marker_prefs
from kabal.ui.experiment_view import create_plot_skeleton
from kabal.ui.plot_probe import PROBE_STYLES, PlotSizeProbe
from kabal.ui.plot_style import (
    OKABE_ITO_PALETTE,
    build_bode_figure,
    build_dqdv_figure,
    build_efficiency_figure,
    build_nyquist_figure,
    build_profile_figure,
)

logger = logging.getLogger(__name__)

#: EIS plot types offered in One-plot mode (KK stays per experiment, in the Experiment view only).
EIS_ONE_PLOT_TYPES = ["Nyquist", "Bode", "DRT"]

SEGMENTED_LAYOUT_SWITCH_CSS = """
:host {
    background: #efeee9 !important;
    border-radius: 8px !important;
    padding: 2px !important;
    height: 32px !important;
    flex-shrink: 0 !important;
    box-sizing: border-box !important;
}
.bk-btn-group {
    display: inline-flex !important;
    background: #efeee9 !important;
    border-radius: 8px !important;
    padding: 0 !important;
    gap: 2px !important;
    border: none !important;
    height: 32px !important;
    min-height: 32px !important;
    box-sizing: border-box !important;
}
.bk-btn-group .bk-btn,
.bk-btn-group button {
    background: transparent !important;
    border: none !important;
    border-radius: 6px !important;
    color: #45474c !important;
    font-family: 'IBM Plex Sans', system-ui, sans-serif !important;
    font-size: 13px !important;
    font-weight: 500 !important;
    min-height: 28px !important;
    height: 28px !important;
    padding: 2px 12px !important;
    box-shadow: none !important;
    cursor: pointer !important;
}
.bk-btn-group .bk-btn:hover:not(.bk-active),
.bk-btn-group button:hover:not(.bk-active) {
    background: rgba(0, 0, 0, 0.04) !important;
    color: #1c1d1f !important;
}
.bk-btn-group .bk-btn.bk-active,
.bk-btn-group button.bk-active {
    background: #ffffff !important;
    color: #1c1d1f !important;
    font-weight: 600 !important;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.08) !important;
    border: none !important;
}
.bk-btn-group .bk-btn.bk-active::before,
.bk-btn-group button.bk-active::before {
    content: none !important;
    display: none !important;
}
"""

COMPACT_TOGGLE_GROUP_CSS = """
.bk-btn-group {
    display: inline-flex !important;
    border-radius: 6px !important;
    overflow: hidden !important;
    height: 32px !important;
    min-height: 32px !important;
}
.bk-btn-group .bk-btn,
.bk-btn-group button {
    background-color: #ffffff !important;
    color: #475569 !important;
    border: 1px solid #d1d5db !important;
    font-weight: 500 !important;
    font-size: 13px !important;
    min-height: 32px !important;
    height: 32px !important;
    padding: 2px 10px !important;
    box-shadow: none !important;
    line-height: 26px !important;
    cursor: pointer !important;
}
.bk-btn-group .bk-btn:hover:not(.bk-active),
.bk-btn-group button:hover:not(.bk-active) {
    background-color: #f1f5f9 !important;
    color: #1e293b !important;
}
.bk-btn-group .bk-btn.bk-active,
.bk-btn-group button.bk-active {
    background-color: #1f3a5f !important;
    border-color: #1f3a5f !important;
    color: #ffffff !important;
    font-weight: 600 !important;
}
"""


CHIP_REMOVE_BTN_CSS = """
:host, .bk-btn, button {
    background: transparent !important;
    background-color: transparent !important;
    border: none !important;
    box-shadow: none !important;
    outline: none !important;
    padding: 0 !important;
    margin: 0 !important;
    display: inline-flex !important;
    align-items: center !important;
    justify-content: center !important;
    width: 20px !important;
    height: 20px !important;
    min-width: 20px !important;
    min-height: 20px !important;
    border-radius: 50% !important;
    color: #5b5e64 !important;
    font-size: 11px !important;
    font-weight: 600 !important;
    line-height: 1 !important;
    cursor: pointer !important;
    transition: background-color 0.15s ease, color 0.15s ease !important;
}
:host:hover, .bk-btn:hover, button:hover {
    background-color: #e8edf3 !important;
    color: #1f3a5f !important;
}
"""

DASHBOARD_CONTAINER_CSS = """
:host([style*="display: none"]), :host([hidden]),
.kabal-dashboard-container[style*="display: none"], .kabal-dashboard-container[hidden] {
  display: none !important;
}
:host(:not([hidden]):not([style*="display: none"])),
:host(.kabal-dashboard-container:not([hidden]):not([style*="display: none"])),
.kabal-dashboard-container:not([hidden]):not([style*="display: none"]) {
  display: grid !important;
  grid-template-columns: repeat(2, minmax(0, 1fr)) !important;
  gap: 14px !important;
  width: 100% !important;
  max-width: 100% !important;
  height: auto !important;
  min-height: 0 !important;
  max-height: none !important;
  overflow: visible !important;
  box-sizing: border-box !important;
  flex: 0 0 auto !important;
  flex-shrink: 0 !important;
  position: static !important;
  transform: none !important;
}
:host > div, :host div,
.kabal-dashboard-container > div,
.kabal-dashboard-grid > div {
  display: contents !important;
}
"""

DASHBOARD_CARD_CSS = """
:host, :host(.kabal-dashboard-card), .kabal-dashboard-card {
  width: 100% !important;
  min-width: 0 !important;
  max-width: 100% !important;
  height: auto !important;
  min-height: 0 !important;
  max-height: none !important;
  display: flex !important;
  flex-direction: column !important;
  background: #ffffff !important;
  border: 1px solid #e3e1dc !important;
  border-radius: 12px !important;
  padding: 8px 12px 10px 12px !important;
  overflow: visible !important;
  box-sizing: border-box !important;
  flex: 0 0 auto !important;
  flex-shrink: 0 !important;
  position: static !important;
  transform: none !important;
}
"""

DASHBOARD_PLOT_WRAPPER_CSS = """
:host, :host(.kabal-dashboard-plot-wrapper), .kabal-dashboard-plot-wrapper {
  position: relative !important;
  aspect-ratio: 4 / 3 !important;
  width: 100% !important;
  max-width: 100% !important;
  height: auto !important;
  max-height: none !important;
  flex-shrink: 0 !important;
  margin: 0 auto !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
}
:host > *, .kabal-dashboard-plot-wrapper > * {
  position: absolute !important;
  top: 0 !important;
  left: 0 !important;
  width: 100% !important;
  height: 100% !important;
  margin: 0 !important;
  box-sizing: border-box !important;
}
:host .bk-panel-models-plotly-Plotly, :host .bk-panel-models-plotly-PlotlyPlot, :host .js-plotly-plot, :host .plot-container,
.bk-panel-models-plotly-Plotly, .bk-panel-models-plotly-PlotlyPlot, .js-plotly-plot, .plot-container {
  width: 100% !important;
  height: 100% !important;
  overflow: visible !important;
}
"""

ONE_PLOT_CONTAINER_CSS = """
:host([style*="display: none"]), :host([hidden]),
.kabal-one-plot-container[style*="display: none"], .kabal-one-plot-container[hidden] {
  display: none !important;
}
:host(:not([hidden]):not([style*="display: none"])),
:host(.kabal-one-plot-container:not([hidden]):not([style*="display: none"])),
.kabal-one-plot-container:not([hidden]):not([style*="display: none"]) {
  width: 100% !important;
  height: auto !important;
  min-height: 0 !important;
  max-height: none !important;
  display: flex !important;
  flex-direction: column !important;
  align-items: center !important;
  justify-content: flex-start !important;
  gap: 14px !important;
  overflow: visible !important;
  box-sizing: border-box !important;
  flex-shrink: 0 !important;
}
"""

ONE_PLOT_CARD_CSS = """
:host, :host(.kabal-one-plot-card), .kabal-one-plot-card {
  width: var(--kabal-one-plot-card-w, min(calc((100vh - 280px) * 4 / 3 + 28px), 100%)) !important;
  max-width: 100% !important;
  height: auto !important;
  min-height: 0 !important;
  max-height: none !important;
  display: block !important;
  position: relative !important;
  background: #ffffff !important;
  border: 1px solid #e3e1dc !important;
  border-radius: 12px !important;
  padding: 10px 14px !important;
  overflow: visible !important;
  box-sizing: border-box !important;
  flex-shrink: 0 !important;
  margin: 0 auto !important;
}
"""

ONE_PLOT_WRAPPER_CSS = """
:host, :host(.kabal-one-plot-wrapper), .kabal-one-plot-wrapper {
  position: relative !important;
  aspect-ratio: 4 / 3 !important;
  width: 100% !important;
  max-width: 100% !important;
  height: auto !important;
  max-height: none !important;
  margin: 0 auto !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
  flex-shrink: 0 !important;
}
:host(.kabal-shape-1-1), .kabal-one-plot-wrapper.kabal-shape-1-1 {
  aspect-ratio: 1 / 1 !important;
}
:host(.kabal-shape-4-3), .kabal-one-plot-wrapper.kabal-shape-4-3 {
  aspect-ratio: 4 / 3 !important;
}
:host > .scroll-button, .scroll-button {
  display: none !important;
  width: 0 !important;
  height: 0 !important;
}
:host > *, .kabal-one-plot-wrapper > * {
  position: absolute !important;
  top: 0 !important;
  left: 0 !important;
  width: 100% !important;
  height: 100% !important;
  margin: 0 !important;
  box-sizing: border-box !important;
}
:host .bk-panel-models-plotly-Plotly, :host .bk-panel-models-plotly-PlotlyPlot,
:host .js-plotly-plot, :host .plot-container,
.bk-panel-models-plotly-Plotly, .bk-panel-models-plotly-PlotlyPlot,
.js-plotly-plot, .plot-container {
  width: 100% !important;
  height: 100% !important;
  overflow: visible !important;
}
"""

PLOTS_REGION_CSS = """
:host, :host(.kabal-plots-region), .kabal-plots-region {
  flex: 1 1 auto !important;
  min-width: 0 !important;
  max-width: 100% !important;
  min-height: 0 !important;
  height: 100% !important;
  max-height: 100% !important;
  overflow-y: auto !important;
  overflow-x: hidden !important;
  width: 100% !important;
  display: flex !important;
  flex-direction: column !important;
  gap: 14px !important;
  padding: 0 28px 16px 28px !important;
  box-sizing: border-box !important;
}
"""

COMPARE_MAIN_CONTAINER_CSS = """
:host, :host(.kabal-compare-main-container), .kabal-compare-main-container {
  flex: 1 1 auto !important;
  min-width: 0 !important;
  min-height: 0 !important;
  height: 100% !important;
  max-height: 100% !important;
  overflow: hidden !important;
  display: flex !important;
  flex-direction: column !important;
  box-sizing: border-box !important;
}
"""

COMPARE_CONTROLS_CARD_CSS = """
:host, :host(.kabal-compare-controls-card), .kabal-compare-controls-card {
  width: calc(100% - 56px) !important;
  max-width: calc(100% - 56px) !important;
  box-sizing: border-box !important;
  overflow: hidden !important;
}
:host(.kabal-compare-top-bar), .kabal-compare-top-bar {
  display: flex !important;
  flex-direction: row !important;
  justify-content: space-between !important;
  align-items: center !important;
  width: 100% !important;
  box-sizing: border-box !important;
}
:host(.kabal-layout-mode-btn), .kabal-layout-mode-btn {
  margin-left: auto !important;
  flex-shrink: 0 !important;
}
"""


class CompareChip(pn.Row):
    """Interactive chip badge containing experiment label, color dot, and nested remove button."""

    def __init__(self, chip_html: str, on_remove: Any, **params: Any) -> None:
        self.label_pane = pn.pane.HTML(chip_html, margin=0)
        self.remove_btn = pn.widgets.Button(
            name="✕",
            button_type="default",
            width=20,
            height=20,
            stylesheets=[CHIP_REMOVE_BTN_CSS],
            margin=0,
            css_classes=["kabal-chip-remove-btn"],
        )
        self.remove_btn.on_click(on_remove)
        super().__init__(
            self.label_pane,
            self.remove_btn,
            styles={
                "display": "inline-flex",
                "align-items": "center",
                "gap": "6px",
                "padding": "2px 8px 2px 10px",
                "border-radius": "999px",
                "border": "1px solid #d6d3cc",
                "background": "#ffffff",
                "box-sizing": "border-box",
            },
            css_classes=["kabal-compare-chip"],
            margin=(2, 0, 0, 0),
            **params,
        )

    @property
    def object(self) -> str:
        return getattr(self.label_pane, "object", "")


class CompareView:
    """Compare mode view coordinating experiment chips, shared controls, 4-plot dashboard, and One-plot mode."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_comparison_changed: Callable[[list[str]], None] | None = None,
        on_add_requested: Callable[[], None] | None = None,
        on_create_figure_requested: Callable[[], None] | None = None,
        on_view_cycle_table_requested: Callable[[pd.DataFrame, str, str | None], None] | Callable[[pd.DataFrame, str], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.on_comparison_changed = on_comparison_changed
        self.on_add_requested = on_add_requested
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
        self.figure_shape: str = "4:3"
        self.aspect_ratio: float = 4.0 / 3.0

        # Advanced settings state (Savitzky-Golay smoothing only)
        self.smoothing_window_mv: float = 10.0
        self.savgol_order: int = 3
        self.delta_v_mv: float = 2.0
        self.peak_prominence: float = 0.05
        self.show_dqdv_peaks: bool = False
        self.dqdv_max_peaks: int = 3
        self.ce_autoscale: bool = False
        self.ce_range_min: float = 80.0
        self.ce_range_max: float = 102.0
        self.show_ce: bool = True
        self.show_incomplete_cycles: bool = False
        self.retention_basis: str = "discharge"
        self.retention_ref_cycle: int = 1
        self.show_grid: bool = False

        # EIS State
        self.eis_normalize_area: bool = False
        self.eis_equal_axes: bool = True
        self.eis_exclude_negative_z_re: bool = False
        self.eis_max_z_re: float | None = None
        self.load_eis_preferences()

        # Cache of cycle summaries for CSV export
        self._last_cycle_summaries: list[tuple[str, pd.DataFrame]] = []
        self._last_excluded_experiments: list[str] = []

        # UI Containers
        self._layout_mode_btn = pn.widgets.RadioButtonGroup(
            name="Layout",
            options=["One plot", "Dashboard"],
            value="Dashboard",
            button_type="default",
            width=180,
            stylesheets=[SEGMENTED_LAYOUT_SWITCH_CSS],
            css_classes=["kabal-layout-mode-btn"],
        )

        def on_layout_change(event: Any) -> None:
            run_busy(lambda: self.set_layout_mode(event.new), label=f"Switching to {event.new}…")

        self._layout_mode_btn.param.watch(on_layout_change, "value")

        # Chips Bar (contains individual chip badges and actions)
        self._chips_bar = pn.FlexBox(
            styles={
                "align-items": "center",
                "gap": "8px",
                "flex": "1 1 auto",
                "min-width": "0",
            },
            margin=0,
        )

        # Top bar card hosting chips and persistent layout switcher (Row 1)
        self._top_bar = pn.FlexBox(
            self._chips_bar,
            self._layout_mode_btn,
            css_classes=["kabal-compare-top-bar"],
            styles={
                "display": "flex",
                "justify-content": "space-between",
                "align-items": "center",
                "background": "transparent",
                "border": "none",
                "padding": "0",
                "min-height": "32px",
                "box-sizing": "border-box",
                "width": "100%",
            },
            margin=(0, 0, 4, 0),
        )

        # Shared controls bar (Row 2: cycles | direction | units | plot type | shape | export icon)
        self._shared_controls_bar = pn.FlexBox(
            css_classes=["kabal-compare-controls-bar"],
            styles={
                "background": "transparent",
                "border": "none",
                "border-top": "1px solid #f1f0eb",
                "padding-top": "6px",
                "align-items": "center",
                "flex-wrap": "wrap",
                "gap": "10px",
                "box-sizing": "border-box",
                "width": "100%",
                "min-height": "32px",
            },
            margin=0,
        )

        # Single card surface containing chips + shared controls (never scrolls, max 2 low rows ~32px)
        self._controls_card = pn.Column(
            self._top_bar,
            self._shared_controls_bar,
            sizing_mode="stretch_width",
            margin=(0, 28, 0, 28),
            css_classes=["kabal-compare-controls-card"],
            stylesheets=[COMPARE_CONTROLS_CARD_CSS],
            styles={
                "flex": "0 0 auto",
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "12px",
                "padding": "6px 14px",
                "box-sizing": "border-box",
                "width": "calc(100% - 56px)",
                "gap": "4px",
            },
        )

        # Warning banner for excluded experiments
        self._exclusion_banner = pn.pane.HTML(
            "",
            sizing_mode="stretch_width",
            visible=False,
            margin=(0, 0, 8, 0),
        )
        # Summary line for unconfirmed mass in compare mode
        self._unconfirmed_mass_summary = pn.pane.HTML(
            "",
            sizing_mode="stretch_width",
            visible=False,
            margin=(0, 0, 8, 0),
        )
        self.unconfirmed_mass_experiments: list[tuple[str, str, float]] = []

        # Dashboard 4-plot 2x2 grid container (browser-native CSS grid layout)
        self._dashboard_container = pn.FlexBox(
            sizing_mode="stretch_width",
            css_classes=["kabal-dashboard-container", "kabal-dashboard-grid"],
            stylesheets=[DASHBOARD_CONTAINER_CSS],
            styles={
                "width": "100%",
                "height": "auto",
                "min-height": "0",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "overflow": "visible",
            },
        )

        # One-plot container
        self._one_plot_container = pn.Column(
            sizing_mode="stretch_width",
            stylesheets=[ONE_PLOT_CONTAINER_CSS],
            styles={
                "flex": "1 1 auto",
                "min-width": "0",
                "width": "100%",
                "display": "flex",
                "flex-direction": "column",
                "align-items": "center",
                "justify-content": "center",
                "box-sizing": "border-box",
            },
            css_classes=["kabal-one-plot", "kabal-one-plot-container"],
            visible=False,
        )

        # Row (b): plots region (fits remaining height without page scroll)
        self._plots_region = pn.Column(
            self._exclusion_banner,
            self._unconfirmed_mass_summary,
            self._dashboard_container,
            sizing_mode="stretch_both",
            css_classes=["kabal-plots-region", "kabal-plots-scroll-container"],
            stylesheets=[PLOTS_REGION_CSS],
            styles={
                "flex": "1 1 auto",
                "min-height": "0",
                "overflow-y": "auto",
                "overflow-x": "hidden",
                "width": "100%",
                "display": "flex",
                "flex-direction": "column",
                "gap": "10px",
                "padding": "0 28px 16px 28px",
                "box-sizing": "border-box",
            },
        )

        # Main view: flex column with two rows:
        # (a) controls card (flex: 0 0 auto, never scrolls)
        # (b) plots region (flex: 1 1 auto, min-height: 0, fits remaining viewport)
        self._main_column = pn.Column(
            self._controls_card,
            self._plots_region,
            sizing_mode="stretch_both",
            css_classes=["kabal-compare-main-container"],
            stylesheets=[COMPARE_MAIN_CONTAINER_CSS],
            styles={
                "display": "flex",
                "flex-direction": "column",
                "height": "100%",
                "min-height": "0",
                "overflow": "hidden",
                "width": "100%",
                "box-sizing": "border-box",
                "padding": "12px 0 0 0",
                "gap": "10px",
            },
        )

        # Plot Panes & Loading Skeletons
        # Dashboard:
        self._dash_profile_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._dash_profile_loading = create_plot_skeleton("Loading Voltage Profiles...")

        self._dash_dqdv_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._dash_dqdv_loading = create_plot_skeleton("Computing dQ/dV...")

        self._dash_efficiency_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._dash_efficiency_loading = create_plot_skeleton("Processing Capacity & CE...")

        self._dash_retention_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._dash_retention_loading = create_plot_skeleton("Computing Retention...")

        self._dash_eis_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._dash_eis_loading = create_plot_skeleton("Computing EIS spectra…")

        # One plot:
        self._one_plot_pane = pn.pane.Plotly(
            css_classes=["kabal-one-plot"],
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._one_plot_loading = create_plot_skeleton("Rendering Plot...")
        # measured width of the plot domain: the multi-panel DRT views choose their panel spacing from it
        self._one_plot_probe = PlotSizeProbe(wrapper_class="kabal-one-plot-wrapper", margin=0, width=0, height=0, styles=PROBE_STYLES)
        self._one_plot_probe.param.watch(lambda e: self._on_one_plot_size(e.new), "size")

        # Build subcomponents
        self._init_shared_controls()
        self._init_dashboard_grid()
        self._init_one_plot_view()
        self._update_chips_bar()

    def panel(self) -> pn.Column:
        """Return root panel layout."""
        return self._main_column

    def _on_one_plot_size(self, size: Any) -> None:
        """The probe measured the One-plot figure: tell the DRT card (it redraws Cascade / Heatmap when the width changed)."""
        try:
            width = float(size[0])
        except (TypeError, ValueError, IndexError):
            return
        drt = getattr(self, "_drt_cmp", None)
        if width >= 150 and drt is not None:
            run_busy(lambda: drt.set_plot_width(width), label="Fitting plot…")

    def load_eis_preferences(self) -> None:
        """Frequency-marker preferences saved with the project (defaults without one); call when the project is attached."""
        for attr, value in load_marker_prefs(self.catalog).items():
            setattr(self, attr, value)
        box = getattr(self, "_compare_eis_freq_input", None)
        if box is not None and box.value != self.eis_freq_markers:
            box.value = self.eis_freq_markers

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
        """Format display label for an experiment."""
        if not exp:
            return exp_id
        if hasattr(self, "_label_map") and exp_id in self._label_map:
            return self._label_map[exp_id]
        from kabal.core.linking import format_base_experiment_label
        return format_base_experiment_label(exp, exp_id)

    def set_layout_mode(self, mode: str) -> None:
        """Set layout mode ('Dashboard' or 'One plot') and sync widget."""
        self.layout_mode = mode
        if hasattr(self, "_layout_mode_btn") and self._layout_mode_btn.value != mode:
            self._layout_mode_btn.value = mode
        if hasattr(self, "_one_plot_selector"):
            self._one_plot_selector.visible = (mode == "One plot")
        self.refresh()

    def refresh(self) -> None:
        """Re-render active comparison view (Dashboard or One plot)."""
        self._update_chips_bar()
        self._shared_controls_bar.visible = True

        has_eis = self._has_eis_spectra()
        target_opts = ["Profile", "dQ/dV", "Capacity & CE", "Retention"]
        if has_eis:
            target_opts.extend(EIS_ONE_PLOT_TYPES)
        if hasattr(self, "_one_plot_selector") and list(self._one_plot_selector.options) != target_opts:
            self._one_plot_selector.options = target_opts
            if not has_eis and self.active_one_plot_type in EIS_ONE_PLOT_TYPES:
                self.active_one_plot_type = "Profile"
                self._one_plot_selector.value = "Profile"
        self._attach_drt()

        if hasattr(self, "_one_plot_selector"):
            self._one_plot_selector.visible = (self.layout_mode == "One plot")

        if self.layout_mode == "Dashboard":
            self._dashboard_container.visible = True
            self._one_plot_container.visible = False
            self._plots_region.objects = [
                self._exclusion_banner,
                self._unconfirmed_mass_summary,
                self._dashboard_container,
            ]
            if not self.selected_experiment_ids:
                self._clear_all_plots()
                return
            self._render_dashboard()
        else:
            self._dashboard_container.visible = False
            self._one_plot_container.visible = True
            self._plots_region.objects = [
                self._exclusion_banner,
                self._unconfirmed_mass_summary,
                self._one_plot_container,
            ]
            if not self.selected_experiment_ids:
                self._clear_all_plots()
                return
            self._render_one_plot()

    # =========================================================================
    # Chips Bar
    # =========================================================================

    def _update_chips_bar(self) -> None:
        """Rebuild top chips bar with Okabe-Ito colors and removal buttons matching mockup 2b."""
        new_objects: list[Any] = []

        label_pane = pn.pane.HTML(
            "<b style='font-size: 14px; font-weight: 600; color: #1c1d1f; margin-right: 6px;'>Comparing:</b>",
            margin=(6, 0, 0, 0),
        )
        new_objects.append(label_pane)

        if not self.selected_experiment_ids:
            placeholder = pn.pane.HTML(
                "<span style='color: #64748b; font-size: 14px; font-style: italic; margin-right: 6px;'>"
                "No experiments selected."
                "</span>",
                margin=(6, 0, 0, 0),
            )
            new_objects.append(placeholder)
            self._chips_bar.objects = new_objects
            return

        compared_exps = (
            [self.catalog.get_experiment(eid) for eid in self.selected_experiment_ids if self.catalog.get_experiment(eid)]
            if self.catalog
            else []
        )
        from kabal.core.linking import disambiguate_experiment_labels
        self._label_map = disambiguate_experiment_labels(compared_exps)

        for idx, exp_id in enumerate(self.selected_experiment_ids):
            color = OKABE_ITO_PALETTE[idx % len(OKABE_ITO_PALETTE)]
            exp = self.catalog.get_experiment(exp_id) if self.catalog else None
            exp_label = self._format_experiment_name(exp, exp_id)

            chip_html = (
                f"<span style='display:inline-flex; align-items:center; gap:8px; font-size:14px; max-width:260px;' title='{exp_label}'>"
                f"<span style='width:10px; height:10px; border-radius:50%; background-color:{color}; flex-shrink:0;'></span>"
                f"<span style='font-weight:500; color:#1c1d1f; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;'>{exp_label}</span>"
                f"</span>"
            )

            def make_remove_cb(target_eid: str):
                def _cb(_e: Any) -> None:
                    run_busy(lambda: self.remove_experiment(target_eid), label="Removing from comparison…")
                return _cb

            chip = CompareChip(chip_html, make_remove_cb(exp_id))
            new_objects.append(chip)

        if len(self.selected_experiment_ids) > 1:
            clear_btn = pn.widgets.Button(
                name="Clear all",
                button_type="default",
                width=80,
                styles={"font-size": "13px", "color": "#5b5e64", "background": "transparent", "border": "none", "cursor": "pointer"},
                margin=(2, 0, 0, 6),
            )
            def on_clear_click(_e: Any) -> None:
                run_busy(self.clear_all, label="Clearing comparison…")

            clear_btn.on_click(on_clear_click)
            new_objects.append(clear_btn)

        self._chips_bar.objects = new_objects

    # =========================================================================
    # Shared Controls Bar & Synchronization
    # =========================================================================

    def _init_shared_controls(self) -> None:
        """Initialize the shared controls bar and synchronize with one-plot controls."""
        # 1. Cycles Selector
        self._cycle_mode_btn = pn.widgets.RadioButtonGroup(
            name="Cycles",
            options=["All", "One", "Pick…"],
            value=self.cycle_mode,
            button_type="default",
            width=180,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )

        self._prev_cycle_btn = pn.widgets.Button(
            name="‹",
            button_type="default",
            width=30,
            height=30,
            css_classes=["kabal-stepper-btn"],
            margin=0,
        )
        self._next_cycle_btn = pn.widgets.Button(
            name="›",
            button_type="default",
            width=30,
            height=30,
            css_classes=["kabal-stepper-btn"],
            margin=0,
        )
        self._cycle_stepper_label = pn.pane.HTML(
            "<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 13px; font-weight: 500; color: #1c1d1f; padding: 0 4px; line-height: 30px;\">Cycle 1</span>",
            margin=0,
        )

        self._stepper_box = pn.Row(
            self._prev_cycle_btn,
            self._cycle_stepper_label,
            self._next_cycle_btn,
            visible=False,
            styles={"align-items": "center", "gap": "4px", "height": "32px"},
            margin=0,
        )

        self._pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2, 5 or 1-5",
            width=130,
            height=30,
            visible=False,
            margin=0,
        )

        # One-plot specific controls for synchronization
        self._one_cycle_mode_btn = pn.widgets.RadioButtonGroup(
            name="Cycles",
            options=["All", "One", "Pick…"],
            value=self.cycle_mode,
            button_type="default",
            width=180,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )
        self._one_prev_cycle_btn = pn.widgets.Button(
            name="‹",
            button_type="default",
            width=30,
            height=30,
            css_classes=["kabal-stepper-btn"],
            margin=0,
        )
        self._one_next_cycle_btn = pn.widgets.Button(
            name="›",
            button_type="default",
            width=30,
            height=30,
            css_classes=["kabal-stepper-btn"],
            margin=0,
        )
        self._one_cycle_stepper_label = pn.pane.HTML(
            "<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 13px; font-weight: 500; color: #1c1d1f; padding: 0 4px; line-height: 30px;\">Cycle 1</span>",
            margin=0,
        )
        self._one_stepper_box = pn.Row(
            self._one_prev_cycle_btn,
            self._one_cycle_stepper_label,
            self._one_next_cycle_btn,
            visible=False,
            styles={"align-items": "center", "gap": "4px", "height": "32px"},
            margin=0,
        )
        self._one_pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2, 5 or 1-5",
            width=130,
            height=30,
            visible=False,
            margin=0,
        )

        # 2. Direction Selectors
        self._direction_mode_btn = pn.widgets.RadioButtonGroup(
            name="Direction",
            options=["Discharge", "Charge", "Both"],
            value=self.direction_mode,
            button_type="default",
            width=200,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )
        self._one_direction_mode_btn = pn.widgets.RadioButtonGroup(
            name="Direction",
            options=["Discharge", "Charge", "Both"],
            value=self.direction_mode,
            button_type="default",
            width=200,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )
        self._one_cap_direction_btn = pn.widgets.RadioButtonGroup(
            name="Direction",
            options=["Discharge", "Charge", "Both"],
            value=self.direction_mode,
            button_type="default",
            width=200,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )

        # 3. Units Selectors
        self._unit_mode_btn = pn.widgets.RadioButtonGroup(
            name="Units",
            options=["mAh", "mAh/g", "mAh/cm²"],
            value="mAh",
            button_type="default",
            width=190,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )
        self._one_unit_mode_btn = pn.widgets.RadioButtonGroup(
            name="Units",
            options=["mAh", "mAh/g", "mAh/cm²"],
            value="mAh",
            button_type="default",
            width=190,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )
        self._one_cap_unit_btn = pn.widgets.RadioButtonGroup(
            name="Units",
            options=["mAh", "mAh/g", "mAh/cm²"],
            value="mAh",
            button_type="default",
            width=190,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )

        # 4. Plot Type Selector (visible only when layout_mode == 'One plot')
        self._one_plot_selector = pn.widgets.RadioButtonGroup(
            name="Plot Type",
            options=["Profile", "dQ/dV", "Capacity & CE", "Retention"],
            value=self.active_one_plot_type,
            button_type="default",
            width=470,
            height=32,
            visible=(self.layout_mode == "One plot"),
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )

        def on_one_plot_select(event: Any) -> None:
            def _do_select():
                self.active_one_plot_type = event.new
                self._attach_drt()
                self._update_advanced_settings_visibility()
                self._render_one_plot()
            run_busy(_do_select, label=f"Rendering {event.new} plot…")

        self._one_plot_selector.param.watch(on_one_plot_select, "value")

        # 5. Shape Selectors
        self._shape_mode_btn = pn.widgets.RadioButtonGroup(
            name="Shape",
            options=["4:3", "1:1"],
            value=self.figure_shape,
            button_type="default",
            width=100,
            height=32,
            stylesheets=[COMPACT_TOGGLE_GROUP_CSS],
        )
        self._dash_shape_mode_btn = self._shape_mode_btn

        # 6. Export icon (hidden until Phase 8d)
        self._export_icon_btn = pn.widgets.Button(
            name="⤓",
            button_type="default",
            width=32,
            height=32,
            visible=False,
            css_classes=["kabal-export-icon-btn"],
        )

        # Synchronize handlers
        def on_sync_direction(event: Any) -> None:
            val = str(event.new)
            if self.direction_mode != val:
                self.direction_mode = val
            for b in [self._direction_mode_btn, self._one_direction_mode_btn, self._one_cap_direction_btn]:
                if b.value != val:
                    b.value = val
            run_busy(lambda: self.refresh(), label="Updating direction…")

        def on_sync_unit(event: Any) -> None:
            val = str(event.new)
            new_mode = "nominal" if val == "mAh" else ("specific" if val == "mAh/g" else "areal")
            if self.capacity_mode != new_mode:
                self.capacity_mode = new_mode
            for b in [self._unit_mode_btn, self._one_unit_mode_btn, self._one_cap_unit_btn]:
                if b.value != val:
                    b.value = val
            run_busy(lambda: self.refresh(), label="Computing capacity…")

        def on_sync_cycle_mode(event: Any) -> None:
            val = str(event.new)
            if self.cycle_mode != val:
                self.cycle_mode = val
            for b in [self._cycle_mode_btn, self._one_cycle_mode_btn]:
                if b.value != val:
                    b.value = val
            self._update_cycle_stepper_visibility()
            run_busy(lambda: self.refresh(), label="Updating cycles…")

        def on_sync_pick(event: Any) -> None:
            s = str(event.new).strip()
            if self.pick_cycle_spec != s:
                self.pick_cycle_spec = s
            for inp in [self._pick_input, self._one_pick_input]:
                if inp.value != s:
                    inp.value = s
            run_busy(lambda: self.refresh(), label="Updating cycles…")

        def on_sync_shape(event: Any) -> None:
            val = str(event.new)
            if self.figure_shape != val:
                self.figure_shape = val
                self.aspect_ratio = 1.0 if val == "1:1" else 4.0 / 3.0
            ratio_css = "1 / 1" if val == "1:1" else "4 / 3"
            if hasattr(self, "_one_plot_wrapper"):
                self._one_plot_wrapper.styles["aspect-ratio"] = ratio_css
            for pane in [
                self._dash_profile_pane,
                self._dash_dqdv_pane,
                self._dash_efficiency_pane,
                self._dash_retention_pane,
                self._one_plot_pane,
            ]:
                pane.aspect_ratio = self.aspect_ratio
            run_busy(lambda: self.refresh(), label="Updating shape…")

        self._direction_mode_btn.param.watch(on_sync_direction, "value")
        self._one_direction_mode_btn.param.watch(on_sync_direction, "value")
        self._one_cap_direction_btn.param.watch(on_sync_direction, "value")

        self._unit_mode_btn.param.watch(on_sync_unit, "value")
        self._one_unit_mode_btn.param.watch(on_sync_unit, "value")
        self._one_cap_unit_btn.param.watch(on_sync_unit, "value")

        self._cycle_mode_btn.param.watch(on_sync_cycle_mode, "value")
        self._one_cycle_mode_btn.param.watch(on_sync_cycle_mode, "value")

        self._pick_input.param.watch(on_sync_pick, "value")
        self._one_pick_input.param.watch(on_sync_pick, "value")

        self._shape_mode_btn.param.watch(on_sync_shape, "value")

        def on_prev(_e: Any) -> None:
            min_c = getattr(self, "min_available_cycle", 1)
            if self.current_single_cycle > min_c:
                self.current_single_cycle -= 1
                self._update_cycle_stepper_label()
                run_busy(lambda: self.refresh(), label="Updating cycle…")

        def on_next(_e: Any) -> None:
            if self.current_single_cycle < self.max_available_cycle:
                self.current_single_cycle += 1
                self._update_cycle_stepper_label()
                run_busy(lambda: self.refresh(), label="Updating cycle…")

        self._prev_cycle_btn.on_click(on_prev)
        self._next_cycle_btn.on_click(on_next)
        self._one_prev_cycle_btn.on_click(on_prev)
        self._one_next_cycle_btn.on_click(on_next)

        # Hidden export action button
        self._create_fig_btn = pn.widgets.Button(
            name="Export as multi-panel figure",
            button_type="primary",
            width=220,
            visible=False,
            css_classes=["kabal-btn-primary"],
        )
        if self.on_create_figure_requested:
            self._create_fig_btn.on_click(lambda _e: not get_busy_controller().is_busy and self.on_create_figure_requested())

        self._shared_controls_bar.clear()
        self._shared_controls_bar.extend([
            self._cycle_mode_btn,
            self._stepper_box,
            self._pick_input,
            self._direction_mode_btn,
            self._unit_mode_btn,
            self._one_plot_selector,
            self._shape_mode_btn,
            self._export_icon_btn,
        ])

    def _update_cycle_stepper_visibility(self) -> None:
        """Toggle cycle stepper or picker input visibility across dashboard and one-plot."""
        is_one = (self.cycle_mode == "One")
        is_pick = (self.cycle_mode == "Pick…")

        self._stepper_box.visible = is_one
        self._pick_input.visible = is_pick
        if hasattr(self, "_one_stepper_box"):
            self._one_stepper_box.visible = is_one
        if hasattr(self, "_one_pick_input"):
            self._one_pick_input.visible = is_pick

    def _update_cycle_stepper_label(self) -> None:
        """Update cycle stepper text label across dashboard and one-plot."""
        lbl_html = (
            f"<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 15px; font-weight: 500; color: #1c1d1f; padding: 0 8px;\">"
            f"Cycle {self.current_single_cycle} of {self.max_available_cycle}</span>"
        )
        self._cycle_stepper_label.object = lbl_html
        if hasattr(self, "_one_cycle_stepper_label"):
            self._one_cycle_stepper_label.object = lbl_html

    def _detect_max_available_cycle(self) -> None:
        """Detect highest cycle number among selected experiments."""
        if not self.selected_experiment_ids or not self.catalog:
            self.max_available_cycle = 1
            self.min_available_cycle = 1
            return

        max_c = 1
        min_c = 1
        for eid in self.selected_experiment_ids:
            df = self._get_timeseries(eid)
            if df is not None and not df.empty and CYCLE_COL in df.columns:
                c_series = df[CYCLE_COL].dropna()
                if not c_series.empty:
                    max_c = max(max_c, int(c_series.max()))
                    min_c = min(min_c, int(c_series.min()))

        self.max_available_cycle = max(1, max_c)
        self.min_available_cycle = min(1, min_c)
        self.current_single_cycle = max(self.min_available_cycle, min(self.current_single_cycle, self.max_available_cycle))
        self._update_cycle_stepper_label()

    # =========================================================================
    # Dashboard Grid (4 Plots)
    # =========================================================================

    def _init_dashboard_grid(self) -> None:
        """Initialize the 4-plot 2x2 dashboard grid using browser-native grid layout."""
        self._dashboard_container.clear()

        card_profiles = self._build_dashboard_plot_card(
            title="Voltage profile",
            plot_pane=self._dash_profile_pane,
            loading_pane=self._dash_profile_loading,
            focus_target="Profile",
        )

        card_dqdv = self._build_dashboard_plot_card(
            title="dQ/dV",
            plot_pane=self._dash_dqdv_pane,
            loading_pane=self._dash_dqdv_loading,
            focus_target="dQ/dV",
        )

        card_efficiency = self._build_dashboard_plot_card(
            title="Discharge capacity & CE",
            plot_pane=self._dash_efficiency_pane,
            loading_pane=self._dash_efficiency_loading,
            focus_target="Capacity & CE",
        )

        card_retention = self._build_dashboard_plot_card(
            title="Retention vs cycle 1",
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
        self._card_eis = self._build_dashboard_plot_card(
            title="Electrochemical Impedance (EIS)",
            plot_pane=self._dash_eis_pane,
            loading_pane=self._dash_eis_loading,
            focus_target="Nyquist",
        )
        self._card_eis.visible = False
        self._drt_cmp = CompareDRTCard(self, DASHBOARD_CARD_CSS, DASHBOARD_PLOT_WRAPPER_CSS)
        self._card_drt = self._drt_cmp.card

    def _eis_overlay_entries(self) -> list[dict[str, Any]]:
        """Spectra shown in the DRT overlay: same rule and labels as the Compare Nyquist plot.

        One entry per spectrum: ``spectrum_id``, ``label`` and the experiment ``color``.
        """
        entries: list[dict[str, Any]] = []
        if not self.catalog:
            return entries
        selected_cycles = self._resolve_selected_cycles()
        for idx, eid in enumerate(self.selected_experiment_ids):
            exp_meta = self.catalog.get_experiment(eid)
            specs = self.catalog.get_experiment_eis_spectra(eid)
            if not exp_meta or not specs:
                continue
            clean_name = format_experiment_row_label(exp_meta)
            color = OKABE_ITO_PALETTE[idx % len(OKABE_ITO_PALETTE)]
            derived = experiment_eis_labels(self.catalog, exp_meta, specs)
            derived_times = absolute_spectrum_start_times(
                self.catalog, exp_meta, specs, exp_meta.get("members") or self.catalog.get_experiment_members(eid)
            )
            if selected_cycles is not None:
                chosen = [s for s in specs if (s.cycle in selected_cycles) or ((s.spectrum_index + 1) in selected_cycles)]
                if not chosen:
                    chosen = [specs[0]]
            else:
                chosen = specs
            has_zero_idx = any(sp.spectrum_index == 0 for sp in specs)
            for s in chosen:
                disp_idx = (s.spectrum_index + 1) if has_zero_idx else s.spectrum_index
                spec_desc = derived.get(s.spectrum_id, f"Spectrum #{disp_idx}")
                label = f"{clean_name}: {spec_desc}" if len(self.selected_experiment_ids) > 1 else spec_desc
                entries.append(
                    {
                        "spectrum_id": s.spectrum_id, "label": label, "color": color, "dataset_id": s.dataset_id,
                        "experiment_id": eid, "experiment_name": clean_name, "spec_desc": spec_desc,
                        "time_s": float(derived_times.get(s.spectrum_id, s.time_s)),
                        "e_dc_V": s.e_dc_V, "spectrum_index": s.spectrum_index,
                    }
                )
        return entries

    def _has_eis_spectra(self) -> bool:
        """Check if any currently selected experiment has EIS spectra."""
        if not self.catalog or not self.selected_experiment_ids:
            return False
        for eid in self.selected_experiment_ids:
            specs = self.catalog.get_experiment_eis_spectra(eid)
            if specs:
                return True
        return False

    def _build_dashboard_plot_card(
        self,
        title: str,
        plot_pane: pn.pane.Plotly,
        loading_pane: pn.pane.HTML,
        focus_target: str,
    ) -> pn.Column:
        """Build an individual responsive card for the 4-plot 2x2 dashboard."""
        expand_btn = pn.widgets.Button(
            name="⤢ Expand",
            button_type="default",
            width=85,
            height=30,
            styles={
                "font-size": "13px",
                "font-weight": "500",
                "color": "#1f3a5f",
                "background": "transparent",
                "border": "none",
                "cursor": "pointer",
                "padding": "2px 6px",
            },
        )

        def on_expand_click(_e: Any) -> None:
            def _do_expand():
                self.active_one_plot_type = focus_target
                self._one_plot_selector.value = focus_target
                self.set_layout_mode("One plot")
            run_busy(_do_expand, label="Expanding plot…")

        expand_btn.on_click(on_expand_click)

        header_row = pn.Row(
            pn.pane.HTML(f"<h3 style='margin:0; font-size:14px; font-weight:600; color:#1c1d1f; line-height:30px;'>{title}</h3>"),
            pn.Spacer(),
            expand_btn,
            sizing_mode="stretch_width",
            css_classes=["kabal-dashboard-card-header"],
            styles={"align-items": "center", "height": "32px", "min-height": "32px"},
            margin=0,
        )

        aspect_ratio_str = "1 / 1" if focus_target == "Nyquist" else "4 / 3"
        plot_wrapper = pn.Column(
            loading_pane,
            plot_pane,
            sizing_mode="stretch_width",
            css_classes=["kabal-dashboard-plot-wrapper"],
            stylesheets=[DASHBOARD_PLOT_WRAPPER_CSS],
            styles={
                "aspect-ratio": aspect_ratio_str,
                "width": "100%",
                "max-width": "100%",
                "height": "auto",
                "margin": "0 auto",
                "position": "relative",
                "overflow": "hidden",
                "box-sizing": "border-box",
                "flex-shrink": "0",
            },
            margin=0,
        )

        card = pn.Column(
            header_row,
            plot_wrapper,
            sizing_mode="stretch_width",
            css_classes=["kabal-dashboard-card", "kabal-plot-card"],
            stylesheets=[DASHBOARD_CARD_CSS],
            styles={
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "width": "100%",
                "min-width": "0",
                "box-sizing": "border-box",
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "12px",
                "padding": "8px 12px 10px 12px",
                "overflow": "visible",
                "height": "auto",
                "display": "flex",
                "flex-direction": "column",
            },
            margin=0,
        )
        return card

    # =========================================================================
    # One Plot View with Full Available Space
    # =========================================================================

    def _init_one_plot_view(self) -> None:
        """Initialize One-plot view utilizing all remaining height at 4:3."""
        self._one_plot_container.clear()

        shape_cls = "kabal-shape-1-1" if self.figure_shape == "1:1" else "kabal-shape-4-3"
        self._one_plot_wrapper = pn.Column(
            self._one_plot_pane,
            self._one_plot_probe,
            sizing_mode="stretch_width",
            css_classes=["kabal-one-plot-wrapper", shape_cls],
            stylesheets=[ONE_PLOT_WRAPPER_CSS],
            styles={
                "aspect-ratio": "1 / 1" if self.figure_shape == "1:1" else "4 / 3",
                "width": "100%",
                "height": "auto",
                "max-width": "100%",
                "margin": "0 auto",
                "display": "block",
                "overflow": "visible",
                "flex-shrink": "0",
            },
            margin=0,
        )

        self._one_plot_card = pn.Column(
            self._one_plot_wrapper,
            sizing_mode="stretch_width",
            css_classes=["kabal-plot-card", "kabal-one-plot-card"],
            stylesheets=[ONE_PLOT_CARD_CSS],
            styles={
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "12px",
                "padding": "10px 14px",
                "box-sizing": "border-box",
                "width": "100%",
                "height": "auto",
                "min-height": "0",
                "display": "block",
                "overflow": "visible",
                "flex-shrink": "0",
            },
            margin=0,
        )

        settings_card, export_card = self._build_advanced_settings_card()
        settings_card.visible = False
        export_card.visible = True

        # DRT overlay controls (shown when the plot type is DRT; the controls move here from the Dashboard card)
        self._one_drt_card = pn.Column(
            pn.pane.HTML("<div style='font-size:14px; font-weight:600; color:#1c1d1f; margin-bottom:6px;'>DRT overlay</div>"),
            self._drt_cmp.one_controls_slot,
            self._drt_cmp.one_exports_slot,
            sizing_mode="stretch_width",
            css_classes=["kabal-one-drt-card"],
            visible=False,
            styles={"background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "16px", "padding": "14px 20px", "box-sizing": "border-box"},
            margin=(0, 0, 16, 0),
        )

        self._one_plot_container.extend([
            self._one_plot_card,
            self._one_drt_card,
            settings_card,
            export_card,
        ])

    def _build_advanced_settings_card(self) -> tuple[pn.Column, pn.Row]:
        """Build context-sensitive settings card and always-visible export card."""
        # Advanced numerical inputs
        self._adv_window_input = pn.widgets.FloatInput(
            name="Smoothing window (mV)",
            value=self.smoothing_window_mv,
            start=1.0,
            step=1.0,
            width=160,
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
        self._adv_show_peaks_check = pn.widgets.Switch(
            name="Peaks",
            value=self.show_dqdv_peaks,
            width=40,
            align="center",
            margin=0,
            css_classes=["kabal-peaks-switch"],
        )
        adv_peaks_label = pn.pane.HTML(
            "<label style='font-size:13px; font-weight:600; color:#1c1d1f; cursor:pointer; user-select:none; margin:0;'>Peaks</label>",
            align="center",
            margin=0,
        )
        self._adv_peaks_toggle_row = pn.Row(
            adv_peaks_label,
            self._adv_show_peaks_check,
            styles={"align-items": "center", "gap": "6px", "cursor": "pointer"},
            align="center",
            margin=(0, 8, 0, 0),
            css_classes=["kabal-peaks-toggle-box"],
        )
        self._adv_peak_prom_input = pn.widgets.FloatInput(
            name="Peak prominence",
            value=self.peak_prominence,
            start=0.001,
            step=0.01,
            width=130,
        )
        self._adv_max_peaks_input = pn.widgets.IntInput(
            name="Max peaks / trace",
            value=self.dqdv_max_peaks,
            start=1,
            end=10,
            width=130,
        )

        self._adv_show_ce_check = pn.widgets.Checkbox(
            name="Show CE (◆)",
            value=self.show_ce,
            width=120,
            margin=(12, 8, 0, 0),
        )
        self._adv_ce_autoscale_check = pn.widgets.Checkbox(
            name="Autoscale CE",
            value=self.ce_autoscale,
            width=130,
            margin=(12, 8, 0, 0),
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
            margin=(12, 8, 0, 0),
        )

        self._adv_ret_ref_input = pn.widgets.IntInput(
            name="Reference cycle",
            value=self.retention_ref_cycle,
            start=1,
            width=140,
        )
        self._adv_ret_basis_select = pn.widgets.Select(
            name="Retention basis",
            options=["discharge", "charge"],
            value=self.retention_basis,
            width=140,
        )
        self._adv_ret_incomplete_check = pn.widgets.Checkbox(
            name="Show incomplete cycles (✕)",
            value=self.show_incomplete_cycles,
            width=210,
            margin=(24, 8, 0, 0),
        )

        self._adv_show_grid_check = pn.widgets.Checkbox(
            name="Show gridlines",
            value=self.show_grid,
            width=130,
            margin=(8, 8, 0, 0),
        )

        # Watch handlers for advanced inputs
        def on_adv_param_change(_event: Any) -> None:
            self.smoothing_window_mv = float(self._adv_window_input.value or 10.0)
            self.savgol_order = int(self._adv_order_input.value or 3)
            self.delta_v_mv = float(self._adv_delta_v_input.value or 2.0)
            self.peak_prominence = float(self._adv_peak_prom_input.value or 0.05)
            self.show_dqdv_peaks = bool(self._adv_show_peaks_check.value)
            self.dqdv_max_peaks = int(self._adv_max_peaks_input.value or 3)
            self.show_ce = self._adv_show_ce_check.value
            self.ce_autoscale = self._adv_ce_autoscale_check.value
            self.ce_range_min = float(self._adv_ce_min_input.value or 80.0)
            self.ce_range_max = float(self._adv_ce_max_input.value or 102.0)
            self.retention_ref_cycle = int(self._adv_ret_ref_input.value or 1)
            self.retention_basis = self._adv_ret_basis_select.value
            self.show_grid = self._adv_show_grid_check.value
            self.refresh()

        for widget in [
            self._adv_window_input,
            self._adv_order_input,
            self._adv_delta_v_input,
            self._adv_show_peaks_check,
            self._adv_peak_prom_input,
            self._adv_max_peaks_input,
            self._adv_show_ce_check,
            self._adv_ce_autoscale_check,
            self._adv_ce_min_input,
            self._adv_ce_max_input,
            self._adv_ret_ref_input,
            self._adv_ret_basis_select,
            self._adv_show_grid_check,
        ]:
            widget.param.watch(on_adv_param_change, "value")

        def on_incomplete_change(event: Any) -> None:
            val = bool(event.new)
            self.show_incomplete_cycles = val
            for chk in [self._adv_show_incomplete_check, self._adv_ret_incomplete_check]:
                if chk.value != val:
                    chk.value = val
            self.refresh()

        self._adv_show_incomplete_check.param.watch(on_incomplete_change, "value")
        self._adv_ret_incomplete_check.param.watch(on_incomplete_change, "value")

        # 1. Profile controls row: cycles, direction, units
        self._one_profile_row = pn.Row(
            pn.pane.HTML("<span style='font-size:13px; font-weight:600; color:#475569;'>Cycles:</span>", margin=(8, 4, 0, 0)),
            self._one_cycle_mode_btn,
            self._one_stepper_box,
            self._one_pick_input,
            pn.pane.HTML("<span style='font-size:13px; font-weight:600; color:#475569; margin-left:12px;'>Direction:</span>", margin=(8, 4, 0, 0)),
            self._one_direction_mode_btn,
            pn.pane.HTML("<span style='font-size:13px; font-weight:600; color:#475569; margin-left:12px;'>Units:</span>", margin=(8, 4, 0, 0)),
            self._one_unit_mode_btn,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "10px"},
            margin=(0, 0, 8, 0),
        )

        # 2. dQ/dV tuning parameters: smoothing window, polynomial order, ΔV, peak prominence, show peaks
        self._one_dqdv_params_row = pn.Row(
            self._adv_peaks_toggle_row,
            self._adv_peak_prom_input,
            self._adv_max_peaks_input,
            self._adv_window_input,
            self._adv_order_input,
            self._adv_delta_v_input,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "12px"},
            margin=(0, 0, 8, 0),
        )

        # 3. Capacity & CE controls: direction, units, CE axis range, incomplete cycles
        self._one_cap_ce_row = pn.Row(
            pn.pane.HTML("<span style='font-size:13px; font-weight:600; color:#475569;'>Direction:</span>", margin=(8, 4, 0, 0)),
            self._one_cap_direction_btn,
            pn.pane.HTML("<span style='font-size:13px; font-weight:600; color:#475569; margin-left:12px;'>Units:</span>", margin=(8, 4, 0, 0)),
            self._one_cap_unit_btn,
            self._adv_show_ce_check,
            self._adv_ce_autoscale_check,
            self._adv_ce_min_input,
            self._adv_ce_max_input,
            self._adv_show_incomplete_check,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "10px"},
            margin=(0, 0, 8, 0),
        )

        # 4. Retention controls: reference cycle and basis, incomplete cycles
        self._one_ret_row = pn.Row(
            self._adv_ret_ref_input,
            self._adv_ret_basis_select,
            self._adv_ret_incomplete_check,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "12px"},
            margin=(0, 0, 8, 0),
        )

        # 5. EIS controls: area normalization, freq markers
        self._compare_eis_area_checkbox = pn.widgets.Checkbox(
            name="Normalize by area (Ω·cm²)",
            value=self.eis_normalize_area,
            margin=0,
        )

        def _on_cmp_area(event: Any) -> None:
            self.eis_normalize_area = bool(event.new)
            run_busy(lambda: self._render_one_plot(), label="Updating area normalization…")

        self._compare_eis_area_checkbox.param.watch(_on_cmp_area, "value")

        self._compare_eis_equal_axes_chk = pn.widgets.Checkbox(
            name="Equal axes",
            value=self.eis_equal_axes,
            margin=0,
            css_classes=["kabal-eis-equal-axes-chk"],
        )

        def _on_cmp_equal_axes(event: Any) -> None:
            self.eis_equal_axes = bool(event.new)
            run_busy(lambda: self._render_one_plot(), label="Updating axis scaling…")

        self._compare_eis_equal_axes_chk.param.watch(_on_cmp_equal_axes, "value")

        self._compare_eis_exclude_neg_chk = pn.widgets.Checkbox(
            name="Exclude Z′ < 0",
            value=self.eis_exclude_negative_z_re,
            margin=0,
            css_classes=["kabal-eis-exclude-neg-chk"],
        )

        def _on_cmp_exclude_neg(event: Any) -> None:
            self.eis_exclude_negative_z_re = bool(event.new)
            run_busy(lambda: self._render_one_plot(), label="Updating range filtering…")

        self._compare_eis_exclude_neg_chk.param.watch(_on_cmp_exclude_neg, "value")

        self._compare_eis_max_z_input = pn.widgets.TextInput(
            name="Max Z′ (Ω)",
            value="" if self.eis_max_z_re is None else f"{self.eis_max_z_re:.3g}",
            placeholder="Auto",
            width=90,
            margin=0,
        )

        def _on_cmp_max_z(event: Any) -> None:
            val_str = (event.new or "").strip()
            try:
                val = float(val_str) if val_str else None
                self.eis_max_z_re = val if (val is not None and val > 0) else None
            except ValueError:
                self.eis_max_z_re = None
            run_busy(lambda: self._render_one_plot(), label="Updating Zoom…")

        self._compare_eis_max_z_input.param.watch(_on_cmp_max_z, "value")

        self._compare_eis_freq_input = pn.widgets.TextInput(
            name="Frequency markers",
            value=self.eis_freq_markers,
            placeholder="every decade",
            width=180,
            margin=0,
        )

        def _on_cmp_freq(event: Any) -> None:
            self.eis_freq_markers = event.new.strip()
            run_busy(lambda: self._render_one_plot(), label="Updating frequency markers…")

        self._compare_eis_freq_input.param.watch(_on_cmp_freq, "value")

        self._one_nyquist_row = pn.Row(
            self._compare_eis_area_checkbox,
            self._compare_eis_equal_axes_chk,
            self._compare_eis_exclude_neg_chk,
            self._compare_eis_max_z_input,
            self._compare_eis_freq_input,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "flex-wrap": "wrap", "gap": "16px"},
            margin=(0, 0, 8, 0),
            visible=False,
        )

        self._update_advanced_settings_visibility()

        settings_card = pn.Column(
            pn.pane.HTML("<div style='font-size:14px; font-weight:600; color:#1c1d1f; margin-bottom:6px;'>Plot settings</div>"),
            self._one_profile_row,
            self._one_dqdv_params_row,
            self._one_cap_ce_row,
            self._one_ret_row,
            self._one_nyquist_row,
            sizing_mode="stretch_width",
            styles={
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "16px",
                "padding": "16px 20px",
                "box-sizing": "border-box",
            },
            margin=(0, 0, 16, 0),
        )

        # Export section: always visible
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
                    const rect = p.getBoundingClientRect ? p.getBoundingClientRect() : { width: p.offsetWidth || 0 };
                    if ((p.offsetWidth > 0 || rect.width > 0) && p.data) return p;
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
                    const rect = p.getBoundingClientRect ? p.getBoundingClientRect() : { width: p.offsetWidth || 0 };
                    if ((p.offsetWidth > 0 || rect.width > 0) && p.data) return p;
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

        export_card = pn.Row(
            pn.pane.HTML("<span style='font-size: 14px; font-weight: 600; color: #1c1d1f; white-space: nowrap;'>Export</span>", margin=(6, 4, 0, 0)),
            export_svg_btn,
            export_png_btn,
            self._export_csv_download,
            self._adv_show_grid_check,
            sizing_mode="stretch_width",
            css_classes=["kabal-one-plot-export-bar"],
            styles={
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "16px",
                "padding": "12px 20px",
                "align-items": "center",
                "flex-wrap": "wrap",
                "gap": "12px",
                "box-sizing": "border-box",
                "width": "100%",
                "position": "relative",
            },
            margin=(14, 0, 16, 0),
        )

        return settings_card, export_card

    def _update_advanced_settings_visibility(self) -> None:
        """Show only relevant advanced settings for current active one-plot type."""
        is_profile = self.active_one_plot_type == "Profile"
        is_dqdv = self.active_one_plot_type == "dQ/dV"
        is_eff = self.active_one_plot_type == "Capacity & CE"
        is_ret = self.active_one_plot_type == "Retention"
        is_nyquist = self.active_one_plot_type == "Nyquist"
        is_bode = self.active_one_plot_type == "Bode"
        is_drt = self.active_one_plot_type == "DRT"

        self._one_profile_row.visible = (is_profile or is_dqdv)
        self._one_dqdv_params_row.visible = is_dqdv
        self._one_cap_ce_row.visible = is_eff
        self._one_ret_row.visible = is_ret
        if hasattr(self, "_one_nyquist_row"):
            self._one_nyquist_row.visible = is_nyquist or is_bode
            for w in (self._compare_eis_equal_axes_chk, self._compare_eis_exclude_neg_chk, self._compare_eis_max_z_input, self._compare_eis_freq_input):
                w.visible = is_nyquist  # Nyquist-only options; the area normalisation applies to Nyquist and Bode
        if hasattr(self, "_one_drt_card"):
            self._one_drt_card.visible = is_drt and self.layout_mode == "One plot"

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
        self._dash_eis_pane.object = None
        if hasattr(self, "_card_eis") and self._card_eis in self._dashboard_container.objects:
            self._dashboard_container.remove(self._card_eis)
        if hasattr(self, "_card_eis"):
            self._card_eis.visible = False
        if hasattr(self, "_card_drt"):
            if self._card_drt in self._dashboard_container.objects:
                self._dashboard_container.remove(self._card_drt)
            self._card_drt.visible = False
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
        self._bundle_keys: list[Any] = []

        selected_cycles = self._resolve_selected_cycles()

        # Step types for profile & dQ/dV
        if self.direction_mode == "Discharge":
            step_types = ("discharge",)
        elif self.direction_mode == "Charge":
            step_types = ("charge",)
        else:
            step_types = ("charge", "discharge")

        compared_exps = (
            [self.catalog.get_experiment(eid) for eid in self.selected_experiment_ids if self.catalog.get_experiment(eid)]
            if self.catalog
            else []
        )
        from kabal.core.linking import disambiguate_experiment_labels
        self._label_map = disambiguate_experiment_labels(compared_exps)

        for exp_id in self.selected_experiment_ids:
            exp = self.catalog.get_experiment(exp_id) if self.catalog else None
            if not exp:
                continue

            exp_name = self._format_experiment_name(exp, exp_id)
            df = self._get_timeseries(exp_id)
            if df is None or df.empty:
                comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
                self._bundle_keys.append(("no-data", exp_id, exp_name))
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
                self._bundle_keys.append(("excluded-mass", exp_id, exp_name))
                continue
            if self.capacity_mode == "areal" and not area_cm2:
                excluded_names.append(f"{exp_name} (missing area)")
                comparison_info.append({"experiment_id": exp_id, "display_name": exp_name, "has_traces": False})
                self._bundle_keys.append(("excluded-area", exp_id, exp_name))
                continue

            # One cached bundle per experiment: its profile and dQ/dV traces and its cycle summary. A tick that adds or removes
            # an experiment prepares only that one; the others come from the cache (key: data SHA, metadata SHA, every option read).
            first_dir = str(exp.get("first_half_cycle") or "discharge")
            bundle_key = (
                frame_fingerprint(df, list(df.columns)), meta_fingerprint(exp), exp_name, self.capacity_mode,
                tuple(selected_cycles) if selected_cycles is not None else None, step_types, ref_m, self.delta_v_mv,
                self.smoothing_window_mv, self.savgol_order, self.show_dqdv_peaks, self.peak_prominence, self.dqdv_max_peaks,
                self.retention_ref_cycle, self.retention_basis, first_dir,
            )  # fmt: skip

            def _build_bundle(df=df, exp=exp, exp_id=exp_id, ref_m=ref_m, active_m=active_m, area_cm2=area_cm2, first_dir=first_dir) -> dict[str, Any]:
                try:
                    p_traces = prepare_profile_series(
                        df=df,
                        exp_metadata=exp,
                        mode=self.capacity_mode,
                        cycle_filter=selected_cycles,
                        step_types=step_types,
                        reference_mass_g=ref_m,
                    )
                except (ValueError, KeyError, RuntimeError, TypeError) as e:
                    logger.warning("Error preparing profiles for %s: %s", exp_id, e)
                    p_traces = []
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
                        find_peaks_enabled=self.show_dqdv_peaks,
                        peak_prominence=self.peak_prominence,
                        max_peaks_per_trace=self.dqdv_max_peaks,
                        reference_mass_g=ref_m,
                    )
                except (ValueError, KeyError, RuntimeError, TypeError) as e:
                    logger.warning("Error preparing dQ/dV for %s: %s", exp_id, e)
                    dq_traces = []
                summary = None
                try:
                    sum_df, rows = compute_cycle_summary_cached(
                        df=df,
                        first_half_cycle=first_dir,
                        mode=self.capacity_mode,
                        active_mass_g=active_m,
                        area_cm2=area_cm2,
                        reference_mass_g=ref_m,
                        reference_cycle=self.retention_ref_cycle,
                        retention_basis=self.retention_basis,
                    )
                    summary = (sum_df, rows, detect_c_rate_blocks(rows))
                except (ValueError, KeyError, RuntimeError, TypeError) as e:
                    logger.warning("Error computing cycle summary for %s: %s", exp_id, e)
                return {"p": p_traces, "dq": dq_traces, "summary": summary}

            bundle = figure_cache.cached("compare-bundle", bundle_key, _build_bundle)
            p_traces, dq_traces = bundle["p"], bundle["dq"]
            all_profile_traces.extend(p_traces)
            all_dqdv_traces.extend(dq_traces)
            if bundle["summary"] is not None:
                sum_df, rows, blocks = bundle["summary"]
                datasets_summary.append((exp_id, exp_name, rows, blocks))
                self._last_cycle_summaries.append((exp_name, sum_df.copy()))
            self._bundle_keys.append(bundle_key)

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

    def _update_unconfirmed_mass_summary(self) -> None:
        """Render summary line above all plots if any compared experiments use unconfirmed mass."""
        if not self.catalog or not self.selected_experiment_ids:
            self._unconfirmed_mass_summary.visible = False
            self.unconfirmed_mass_experiments = []
            return

        unconfirmed = []
        for eid in self.selected_experiment_ids:
            exp = self.catalog.get_experiment(eid)
            if not exp:
                continue
            mass_g = exp.get("active_mass_g")
            mass_conf = bool(exp.get("active_mass_confirmed"))
            if mass_g is not None and mass_g > 0 and not mass_conf:
                name = self._format_experiment_name(exp, eid)
                unconfirmed.append((eid, name, mass_g))

        self.unconfirmed_mass_experiments = unconfirmed
        if not unconfirmed:
            self._unconfirmed_mass_summary.visible = False
            return

        count = len(unconfirmed)
        exp_word = "experiment" if count == 1 else "experiments"
        use_word = "uses" if count == 1 else "use"
        header_text = f"{count} {exp_word} {use_word} unconfirmed mass"

        names_html = "".join(f"<li><b>{name}</b> ({mass * 1000.0:.3f} mg)</li>" for _, name, mass in unconfirmed)
        self._unconfirmed_mass_summary.object = (
            f"<details class='kabal-unconfirmed-mass-summary' style='background:#fef9c3; border:1px solid #fde047; "
            f"border-radius:8px; padding:8px 14px; font-size:13px; color:#854d0e; margin-bottom:8px; cursor:pointer;'>"
            f"<summary style='font-weight:600; cursor:pointer; outline:none;'>"
            f"⚠️ {header_text} (click to view)"
            f"</summary>"
            f"<ul style='margin:8px 0 2px 0; padding-left:20px; color:#713f12;'>"
            f"{names_html}"
            f"</ul>"
            f"</details>"
        )
        self._unconfirmed_mass_summary.visible = True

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

    def _figure_context(self, ref_el: str, cycle_lbl: str | None, uirevision: str) -> tuple[Any, ...]:
        """Everything the plain figures (profile, dQ/dV, capacity & CE, retention) are built from, besides their data.

        The data side is ``self._bundle_keys`` (one SHA-carrying key per compared experiment, in order); the rest is every
        view option and display value handed to the builders.
        """
        return (
            tuple(self._bundle_keys), ref_el, cycle_lbl, uirevision, self.capacity_mode, self.direction_mode, self.show_grid,
            self.show_dqdv_peaks, self.show_ce, self.show_incomplete_cycles, self.ce_autoscale, self.ce_range_min, self.ce_range_max,
            self.retention_ref_cycle, self.retention_basis, self.figure_shape, self.layout_mode,
        )  # fmt: skip

    def _cached_figure(self, kind: str, build: Any) -> Any:
        """The figure of ``kind`` for the current context from the figure cache, built by ``build`` on the first request."""
        return figure_cache.cached(kind, self._fig_ctx, build)

    def _render_dashboard(self) -> None:
        """Render all four plots together in the dashboard respecting figure shape and aspect ratio."""
        (
            comp_info,
            profile_traces,
            dqdv_traces,
            eff_summaries,
            excluded,
        ) = self._prepare_experiment_data()

        self._update_exclusion_banner(excluded)
        self._update_unconfirmed_mass_summary()
        ref_el = self._get_common_reference_electrode()

        exp_key = ",".join(sorted(self.selected_experiment_ids))
        cycle_key = f"{self.cycle_mode}:{self.current_single_cycle}:{self.pick_cycle_spec}"
        uirevision = f"{exp_key}|{cycle_key}|{self.direction_mode}|{self.capacity_mode}"
        cycle_lbl = str(self.current_single_cycle) if self.cycle_mode == "One" else (self.pick_cycle_spec if self.cycle_mode == "Pick…" else None)

        self._fig_ctx = self._figure_context(ref_el, cycle_lbl, uirevision)
        # 1. Profiles
        fig_p = self._cached_figure("compare-dash-build_profile_figure", lambda: build_profile_figure(
            traces=profile_traces,
            is_single_exp=False,
            mode=self.capacity_mode,
            comparison_info=comp_info,
            show_grid=self.show_grid,
            reference_electrode=ref_el,
            is_export=False,
            cycle_label=cycle_lbl,
            uirevision=uirevision,
            is_dashboard=True,
        ))

        # 2. dQ/dV
        fig_dq = self._cached_figure("compare-dash-build_dqdv_figure", lambda: build_dqdv_figure(
            traces=dqdv_traces,
            is_single_exp=False,
            mode=self.capacity_mode,
            comparison_info=comp_info,
            show_grid=self.show_grid,
            show_peaks=self.show_dqdv_peaks,
            reference_electrode=ref_el,
            is_export=False,
            cycle_label=cycle_lbl,
            uirevision=uirevision,
            is_dashboard=True,
        ))

        # 3. Capacity & CE
        fig_eff = self._cached_figure("compare-dash-build_efficiency_figure-capacity_ce", lambda: build_efficiency_figure(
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
            uirevision=uirevision,
            is_dashboard=True,
        ))

        # 4. Retention
        fig_ret = self._cached_figure("compare-dash-build_efficiency_figure-retention", lambda: build_efficiency_figure(
            datasets_summary=eff_summaries,
            view_type="retention",
            mode=self.capacity_mode,
            reference_cycle=self.retention_ref_cycle,
            retention_basis=self.retention_basis,
            show_incomplete_cycles=self.show_incomplete_cycles,
            show_grid=self.show_grid,
            is_export=False,
            uirevision=uirevision,
            is_dashboard=True,
        ))

        # 5. EIS Nyquist (if any selected experiment has EIS spectra)
        has_eis = self._has_eis_spectra()
        fig_eis = None
        if has_eis:
            selected_cycles = self._resolve_selected_cycles()
            eis_spectra_data = []
            for idx, eid in enumerate(self.selected_experiment_ids):
                exp_meta = self.catalog.get_experiment(eid) if self.catalog else None
                if not exp_meta:
                    continue
                specs = self.catalog.get_experiment_eis_spectra(eid) if self.catalog else []
                if not specs:
                    continue
                clean_name = format_experiment_row_label(exp_meta)
                color = OKABE_ITO_PALETTE[idx % len(OKABE_ITO_PALETTE)]
                area = exp_meta.get("area_cm2")
                area_conf = bool(exp_meta.get("area_confirmed"))

                # Derive timeline-based labels for this experiment's spectra
                derived_labels = experiment_eis_labels(self.catalog, exp_meta, specs)
                spectrum_start_times = absolute_spectrum_start_times(
                    self.catalog, exp_meta, specs, exp_meta.get("members") or self.catalog.get_experiment_members(eid)
                )

                if selected_cycles is not None:
                    filtered_specs = [
                        s for s in specs
                        if (s.cycle in selected_cycles) or ((s.spectrum_index + 1) in selected_cycles)
                    ]
                    if not filtered_specs and specs:
                        filtered_specs = [specs[0]]
                else:
                    filtered_specs = specs

                has_zero_idx = any(sp.spectrum_index == 0 for sp in specs)
                for s in filtered_specs:
                    df_pts = self.catalog.get_eis_points(s.spectrum_id)
                    if df_pts is not None and not df_pts.empty:
                        ds = self.catalog.get_dataset(s.dataset_id)
                        step_str = ""
                        if ds and ds.get("source_filename"):
                            fn_meta = extract_filename_metadata(ds["source_filename"])
                            if fn_meta.get("sequence_index") is not None:
                                step_str = f"{fn_meta['sequence_index']:02d}"

                        disp_idx = (s.spectrum_index + 1) if has_zero_idx else s.spectrum_index
                        spec_desc = derived_labels.get(s.spectrum_id, f"Spectrum #{disp_idx}")
                        label = f"{clean_name}: {spec_desc}" if len(self.selected_experiment_ids) > 1 else spec_desc

                        eis_spectra_data.append({
                            "points_df": df_pts,
                            "label": label,
                            "color": color,
                            "area_cm2": area,
                            "area_confirmed": area_conf,
                            "show_legend": True,
                            "step_str": step_str,
                            "spectrum_index": disp_idx,
                            "time_s": spectrum_start_times.get(s.spectrum_id, s.time_s),
                        })

            if eis_spectra_data:
                fig_eis = build_nyquist_figure(
                    spectra_data=eis_spectra_data,
                    normalize_area=self.eis_normalize_area,
                    frequency_marker_mode=self.eis_freq_marker_mode,
                    custom_frequency_markers=self.eis_freq_custom_list,
                    frequency_label_on=self.eis_freq_label_on,
                    max_z_re=self.eis_max_z_re,
                    equal_axes=self.eis_equal_axes,
                    exclude_negative_z_re=self.eis_exclude_negative_z_re,
                    show_markers=False,
                    show_grid=self.show_grid,
                    uirevision=f"{uirevision}|eis",
                    is_dashboard=True,
                )

        def _apply_dash_panes() -> None:
            self._dash_profile_pane.object = fig_p
            self._dash_dqdv_pane.object = fig_dq
            self._dash_efficiency_pane.object = fig_eff
            self._dash_retention_pane.object = fig_ret
            if has_eis and fig_eis is not None:
                if self._card_eis not in self._dashboard_container.objects:
                    self._dashboard_container.append(self._card_eis)
                self._card_eis.visible = True
                self._dash_eis_pane.object = fig_eis
                if self._card_drt not in self._dashboard_container.objects:
                    self._dashboard_container.append(self._card_drt)
            else:
                if self._card_eis in self._dashboard_container.objects:
                    self._dashboard_container.remove(self._card_eis)
                self._card_eis.visible = False
                self._dash_eis_pane.object = None
                if self._card_drt in self._dashboard_container.objects:
                    self._dashboard_container.remove(self._card_drt)
                self._card_drt.visible = False

        _safe_execute(_apply_dash_panes)
        if has_eis and fig_eis is not None:
            self._drt_cmp.refresh()

    def _attach_drt(self) -> None:
        """Show the DRT controls where they belong: the One-plot DRT card, else the Dashboard card."""
        if not hasattr(self, "_drt_cmp"):
            return
        one = self.layout_mode == "One plot" and self.active_one_plot_type == "DRT"
        _safe_execute(lambda: self._drt_cmp.attach("one" if one else "dash"))
        if hasattr(self, "_one_drt_card"):
            _safe_execute(lambda: setattr(self._one_drt_card, "visible", one))

    def _show_one_plot_figure(self, fig: Any) -> None:
        """Put an already built figure into the One-plot pane (only when the One-plot DRT is what is shown)."""
        if self.layout_mode != "One plot" or self.active_one_plot_type != "DRT":
            return

        def _apply() -> None:
            # applied on the event loop, possibly after the user switched view: never put a stale figure over a newer one
            if self._drt_cmp.one_plot_figure() is fig:
                self._one_plot_pane.object = fig

        _safe_execute(_apply)

    def _on_drt_changed(self) -> None:
        """The DRT overlay changed (computed, cache read, options): redraw the One-plot DRT."""
        if self.layout_mode == "One plot" and self.active_one_plot_type == "DRT":
            self._render_one_plot()

    def _eis_one_plot_spectra(self) -> list[dict[str, Any]]:
        """Spectra of the compared experiments for the One-plot Nyquist and Bode (same rule as the DRT overlay)."""
        selected_cycles = self._resolve_selected_cycles()
        eis_spectra_data: list[dict[str, Any]] = []
        for idx, eid in enumerate(self.selected_experiment_ids):
            exp_meta = self.catalog.get_experiment(eid) if self.catalog else None
            if not exp_meta:
                continue
            specs = self.catalog.get_experiment_eis_spectra(eid) if self.catalog else []
            if not specs:
                continue
            clean_name = format_experiment_row_label(exp_meta)
            color = OKABE_ITO_PALETTE[idx % len(OKABE_ITO_PALETTE)]
            area = exp_meta.get("area_cm2")
            area_conf = bool(exp_meta.get("area_confirmed"))

            # Derive timeline-based labels for this experiment's spectra
            derived_labels = experiment_eis_labels(self.catalog, exp_meta, specs)
            spectrum_start_times = absolute_spectrum_start_times(
                self.catalog, exp_meta, specs, exp_meta.get("members") or self.catalog.get_experiment_members(eid)
            )

            if selected_cycles is not None:
                filtered_specs = [
                    s for s in specs
                    if (s.cycle in selected_cycles) or ((s.spectrum_index + 1) in selected_cycles)
                ]
                if not filtered_specs and specs:
                    filtered_specs = [specs[0]]
            else:
                filtered_specs = specs

            has_zero_idx = any(sp.spectrum_index == 0 for sp in specs)
            for s in filtered_specs:
                df_pts = self.catalog.get_eis_points(s.spectrum_id)
                if df_pts is not None and not df_pts.empty:
                    ds = self.catalog.get_dataset(s.dataset_id)
                    step_str = ""
                    if ds and ds.get("source_filename"):
                        fn_meta = extract_filename_metadata(ds["source_filename"])
                        if fn_meta.get("sequence_index") is not None:
                            step_str = f"{fn_meta['sequence_index']:02d}"

                    disp_idx = (s.spectrum_index + 1) if has_zero_idx else s.spectrum_index
                    spec_desc = derived_labels.get(s.spectrum_id, f"Spectrum #{disp_idx}")
                    label = f"{clean_name}: {spec_desc}" if len(self.selected_experiment_ids) > 1 else spec_desc

                    eis_spectra_data.append({
                        "points_df": df_pts,
                        "label": label,
                        "color": color,
                        "area_cm2": area,
                        "area_confirmed": area_conf,
                        "show_legend": True,
                        "step_str": step_str,
                        "spectrum_index": disp_idx,
                        "time_s": spectrum_start_times.get(s.spectrum_id, s.time_s),
                    })
        return eis_spectra_data

    def _render_one_plot(self) -> None:
        """Render selected plot in large One-plot mode respecting figure shape and aspect ratio."""
        (
            comp_info,
            profile_traces,
            dqdv_traces,
            eff_summaries,
            excluded,
        ) = self._prepare_experiment_data()

        self._update_exclusion_banner(excluded)
        self._update_unconfirmed_mass_summary()
        ref_el = self._get_common_reference_electrode()

        exp_key = ",".join(sorted(self.selected_experiment_ids))
        cycle_key = f"{self.cycle_mode}:{self.current_single_cycle}:{self.pick_cycle_spec}"
        uirevision = f"{exp_key}|{cycle_key}|{self.direction_mode}|{self.capacity_mode}"
        cycle_lbl = str(self.current_single_cycle) if self.cycle_mode == "One" else (self.pick_cycle_spec if self.cycle_mode == "Pick…" else None)

        self._fig_ctx = self._figure_context(ref_el, cycle_lbl, uirevision)
        if self.active_one_plot_type == "Profile":
            fig = self._cached_figure("compare-one-build_profile_figure", lambda: build_profile_figure(
                traces=profile_traces,
                is_single_exp=False,
                mode=self.capacity_mode,
                comparison_info=comp_info,
                show_grid=self.show_grid,
                reference_electrode=ref_el,
                is_export=False,
                cycle_label=cycle_lbl,
                uirevision=uirevision,
            ))
        elif self.active_one_plot_type == "dQ/dV":
            fig = self._cached_figure("compare-one-build_dqdv_figure", lambda: build_dqdv_figure(
                traces=dqdv_traces,
                is_single_exp=False,
                mode=self.capacity_mode,
                comparison_info=comp_info,
                show_grid=self.show_grid,
                show_peaks=self.show_dqdv_peaks,
                reference_electrode=ref_el,
                is_export=False,
                cycle_label=cycle_lbl,
                uirevision=uirevision,
            ))
        elif self.active_one_plot_type == "Capacity & CE":
            fig = self._cached_figure("compare-one-build_efficiency_figure-capacity_ce", lambda: build_efficiency_figure(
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
                uirevision=uirevision,
            ))
        elif self.active_one_plot_type in ("Nyquist", "Bode"):
            eis_spectra_data = self._eis_one_plot_spectra()
            if not eis_spectra_data:
                fig = None
            elif self.active_one_plot_type == "Nyquist":
                fig = build_nyquist_figure(
                    spectra_data=eis_spectra_data,
                    normalize_area=self.eis_normalize_area,
                    frequency_marker_mode=self.eis_freq_marker_mode,
                    custom_frequency_markers=self.eis_freq_custom_list,
                    frequency_label_on=self.eis_freq_label_on,
                    max_z_re=self.eis_max_z_re,
                    equal_axes=self.eis_equal_axes,
                    exclude_negative_z_re=self.eis_exclude_negative_z_re,
                    show_markers=True,
                    show_grid=self.show_grid,
                    uirevision=f"{uirevision}|eis",
                    is_dashboard=False,
                )
            else:
                fig = build_bode_figure(
                    spectra_data=eis_spectra_data,
                    normalize_area=self.eis_normalize_area,
                    show_grid=self.show_grid,
                    uirevision=f"{uirevision}|bode",
                    is_dashboard=False,
                )
        elif self.active_one_plot_type == "DRT":
            self._drt_cmp.refresh(notify=False)  # selection + cached results (the plot is drawn below)
            fig = self._drt_cmp.one_plot_figure()
            if fig is None:
                msg = "Select spectra and click Compute DRT" if self._drt_cmp.selection else "No EIS spectra selected"
                fig = go.Figure()
                fig.update_layout(
                    template="simple_white", xaxis={"visible": False}, yaxis={"visible": False},
                    annotations=[{"text": msg, "showarrow": False, "font": {"size": 15, "color": "#5b5e64"}}],
                )
        else:  # Retention
            fig = self._cached_figure("compare-one-build_efficiency_figure-retention", lambda: build_efficiency_figure(
                datasets_summary=eff_summaries,
                view_type="retention",
                mode=self.capacity_mode,
                reference_cycle=self.retention_ref_cycle,
                retention_basis=self.retention_basis,
                show_incomplete_cycles=self.show_incomplete_cycles,
                show_grid=self.show_grid,
                is_export=False,
                uirevision=uirevision,
            ))

        def _apply_one_pane() -> None:
            self._one_plot_pane.object = fig

        _safe_execute(_apply_one_pane)
