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

import html
import logging
import re
from collections.abc import Callable
from typing import Any, ClassVar

import pandas as pd
import panel as pn
import plotly.graph_objects as go

from kabal.core.analysis.dqdv import (
    DEFAULT_DELTA_V_MV,
    DEFAULT_SAVGOL_ORDER,
    DEFAULT_SMOOTHING_WINDOW_MV,
    DQDVTraceData,
)
from kabal.core.analysis.efficiency import (
    CRateBlock,
    CycleSummaryRow,
)
from kabal.core.analysis.eis_select import SpectrumFilter, filter_spectra
from kabal.core.analysis.profiles import (
    ProfileTraceData,
    parse_cycle_spec,
)
from kabal.core.analysis.rate import match_basis, step_options
from kabal.core.linking import extract_filename_metadata
from kabal.core.model import CYCLE_COL
from kabal.core.plotspec import POTENTIAL_KINDS, XPS_KINDS, XRD_KINDS, PlotSpec
from kabal.storage.catalog import CatalogManager
from kabal.ui import compare_colors, debounce, figure_cache, spec_capture
from kabal.ui import potential_scale as pscale
from kabal.ui.add_to_dashboard import DashboardHooks, EditHooks, StarButton
from kabal.ui.app_style import StyledPlotly
from kabal.ui.axis_range_controls import AxisRangeControls
from kabal.ui.branch_look import host_branches, init_host_branches
from kabal.ui.busy import _safe_execute, get_busy_controller, run_busy
from kabal.ui.catalog_sidebar import format_experiment_row_label
from kabal.ui.compare_drt import CompareDRTCard
from kabal.ui.cycling_render import (
    CyclingData,
    CyclingDisplay,
    CyclingInputs,
    build_cycling_figure,
    current_note_lines,
    experiment_references,
    prepare_cycling_data,
    rate_steps_for,
)
from kabal.ui.dqdv_settings import DqdvSettings
from kabal.ui.eis_labels import absolute_spectrum_start_times, experiment_eis_labels
from kabal.ui.eis_prefs import load_marker_prefs, save_marker_prefs
from kabal.ui.expanded_panel import (
    EIS_KINDS,
    FLEX_COLUMN,
    NARROW_SEGMENTS_CSS,
    CyclingControls,
    EisOptions,
    ExpandedChrome,
    SpectraFilterControls,
    heading,
)
from kabal.ui.experiment_view import create_plot_skeleton
from kabal.ui.plot_click_bridge import PlotClickBridge
from kabal.ui.plot_probe import PROBE_STYLES, PlotSizeProbe, quantised
from kabal.ui.plot_style import (
    OKABE_ITO_PALETTE,
    build_bode_figure,
    build_nyquist_figure,
)
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.rate_controls import view_state_defaults
from kabal.ui.section_card import section_card
from kabal.ui.series_editor import SERIES_BTN_CSS, SeriesEditor
from kabal.ui.xps_compare import XPS_BUTTON, XPS_PLOT_TYPES, XpsCompare
from kabal.ui.xrd_compare import XRD_PLOT_TYPES, XrdCompare

logger = logging.getLogger(__name__)

#: EIS plot types offered in One-plot mode (KK stays per experiment, in the Experiment view only).
EIS_ONE_PLOT_TYPES = ["Nyquist", "Bode", "DRT"]
CYCLING_ONE_PLOT_TYPES = ["Profile", "dQ/dV", "Capacity & CE", "Retention"]
XRD_BUTTON = "XRD"  # one button for the whole XRD group: the view inside it is chosen in the XRD controls
#: the plot buttons wrap onto a second line instead of overflowing the side panel
PLOT_BUTTONS_CSS = """
:host { height: auto !important; }
.bk-btn-group { display: flex !important; flex-direction: column !important; flex-wrap: nowrap !important; width: 100% !important; height: auto !important; gap: 4px !important; overflow: visible !important; }
.bk-btn-group .bk-btn, .bk-btn-group button { width: 100% !important; flex: 0 0 auto !important; min-height: 32px !important; border-radius: 6px !important; padding: 5px 8px !important; }
"""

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
  padding: 12px 28px 16px 28px !important;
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
  flex-direction: row !important;
  box-sizing: border-box !important;
}
"""

COMPARE_CONTROLS_CARD_CSS = """
:host, :host(.kabal-compare-controls-card), .kabal-compare-controls-card {
  width: 300px !important;
  min-width: 280px !important;
  max-width: 320px !important;
  box-sizing: border-box !important;
  overflow-x: hidden !important;
  overflow-y: auto !important;
}
:host(.kabal-compare-top-bar), .kabal-compare-top-bar {
  display: flex !important;
  flex-direction: row !important;
  width: 100% !important;
  box-sizing: border-box !important;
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
        on_view_cycle_table_requested: Callable[[pd.DataFrame, str, str | None], None]
        | Callable[[pd.DataFrame, str], None]
        | None = None,
    ) -> None:
        self.catalog = catalog
        self.on_comparison_changed = on_comparison_changed
        self.on_add_requested = on_add_requested
        self.on_create_figure_requested = on_create_figure_requested
        self.on_view_cycle_table_requested = on_view_cycle_table_requested

        # State
        #: Set by the app: opens the "Add to dashboard" dialog and finds the dashboards holding a recipe (Phase 10).
        self.dashboard_hooks: DashboardHooks | None = None
        #: Set by the app while a dashboard panel is edited: the side panel then offers Update panel / Cancel.
        self.edit_hooks: EditHooks | None = None
        self._star_buttons: list[StarButton] = []
        self.selected_experiment_ids: list[str] = []
        self._shown_key: tuple[Any, ...] | None = None
        #: sample-only XRD entries ticked in the Library (they have no experiment): drawn by the XRD plot types only
        self.selected_scan_ids: list[str] = []
        #: the XPS sample entries ticked in the Library (the XPS plots take their samples from these)
        self.selected_xps_ids: list[str] = []
        self.layout_mode: str = (
            "One plot"  # Compare is one plot area; the attribute stays for the code that asks (figure keys, DRT)
        )
        self.active_one_plot_type: str = "Profile"  # "Profile", "dQ/dV", "Capacity & CE", "Retention"
        #: per plot type: the potential scale this plot overrides the project default with (chip next to its axis title); absent = default
        self.plot_scales: dict[str, str] = {}
        self.capacity_mode: str = "nominal"  # "nominal", "specific", "areal"
        self.cycle_mode: str = "All"  # "All", "One", "Pick..."
        self.eis_filter: SpectrumFilter = (
            SpectrumFilter()
        )  # the EIS spectra filter (every compared experiment), then Cycles selects
        self.direction_mode: str = "Discharge"  # "Discharge", "Charge", "Both"
        view_state_defaults(self)  # Phase 12b: the Current section (rate steps; union over the selected experiments)
        self.current_single_cycle: int = 1
        self.max_available_cycle: int = 1
        self.min_available_cycle: int = 1
        self.pick_cycle_spec: str = ""
        init_host_branches(self)  # round 1123b: "Same for both" | "Separate" (Charge / Discharge picks) of the profile and dQ/dV plots
        self._branch_notes: list[str] = []
        self.figure_shape: str = "4:3"
        self.aspect_ratio: float = 4.0 / 3.0
        #: Phase 8d review rounds: the colours of each cycling plot (ui/compare_colors.py): experiment | current | experiment_current,
        #: one choice per plot kind (``compare_color_by`` is the one of the plot shown)
        self._color_by_kind: dict[str, str] = {}
        self._last_rate_steps: dict[str, Any] = {}
        self._last_earlier_rows: dict[str, Any] = {}  # cycles hidden by "Treat cycle N as cycle 1" (grey ✕ in capacity / retention)

        # Advanced settings state (Savitzky-Golay smoothing only)
        # the project's dQ/dV settings (PRD 9.2: step default 1 mV; one value per project, shared with Experiment and Properties)
        self.smoothing_window_mv: float = DEFAULT_SMOOTHING_WINDOW_MV
        self.savgol_order: int = DEFAULT_SAVGOL_ORDER
        self.delta_v_mv: float = DEFAULT_DELTA_V_MV
        self.dqdv_settings = DqdvSettings()  # replaced by the app's shared one (use_dqdv_settings)
        self._applying_spec = (
            False  # set while a spec / the settings are shown in the controls: their handlers must not render
        )
        self.peak_prominence: float = 0.05
        self.show_dqdv_peaks: bool = False
        self.dqdv_max_peaks: int = 3
        self.ce_autoscale: bool = False
        self.ce_range_min: float = 80.0
        self.ce_range_max: float = 102.0
        self.show_ce: bool = True
        self.show_incomplete_cycles: bool = False
        self.connect_steps: bool = False  # "Connect across steps": a capacity / retention line is cut at every current step unless on
        self.show_all_cycles: bool = False  # 2026-12-01: Cycles = All draws every cycle (else at most 20 per experiment)
        self.show_earlier_cycles: bool = False  # the grey ✕ of the cycles hidden by "Treat cycle N as cycle 1" (off by default)
        self.current_format: str = "auto"  # how a current is written in the labels (core.analysis.rate.CURRENT_FORMATS)
        self.retention_basis: str = "discharge"
        #: 0 = each experiment's own reference cycle (``ui/retention_reference``); a number = that cycle for every experiment
        self.retention_ref_cycle: int = 0
        self.retention_skip_partial: bool = True  # "Skip partial first cycle" (2026-11-17)
        self._retention_refs: list[Any] = []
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
        # Chips Bar (contains individual chip badges and actions)
        self._chips_bar = pn.FlexBox(
            styles={
                "align-items": "center",
                "flex-wrap": "wrap",
                "gap": "6px 8px",
                "flex": "1 1 auto",
                "min-width": "0",
            },
            margin=0,
        )

        # Top bar card hosting chips and persistent layout switcher (Row 1)
        self._top_bar = pn.FlexBox(
            self._chips_bar,
            css_classes=["kabal-compare-top-bar"],
            styles={
                "display": "flex",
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

        # Warning banner for excluded experiments
        self._exclusion_banner = pn.pane.HTML(
            "",
            sizing_mode="stretch_width",
            visible=False,
            margin=(0, 0, 8, 0),
        )
        # the muted "Current: 2 µA · C/150" lines under the One plot (one per cell; never inside the plot)
        self._current_note_lines: list[str] = []
        self._current_note_pane = pn.pane.HTML(
            "", margin=(4, 0, 0, 0), visible=False, css_classes=["kabal-card-current-line", "kabal-compare-current-note"],
            styles={"flex": "0 0 auto"},
        )
        # the small "updating…" indicator of the XRD plot types (a number was typed; the plot follows ~400 ms after the last change)
        self._updating = debounce.UpdatingBadge()
        # loading the selection (2026-11-19): one recompute per change, cancellable, a question above the threshold
        from kabal.ui.compare_load import CompareLoader

        self._loader = CompareLoader(self)
        # Summary line for unconfirmed mass in compare mode
        self._unconfirmed_mass_summary = pn.pane.HTML(
            "",
            sizing_mode="stretch_width",
            visible=False,
            margin=(0, 0, 8, 0),
        )
        self.unconfirmed_mass_experiments: list[tuple[str, str, float]] = []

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
        )

        # Row (b): plots region (fits remaining height without page scroll)
        self._plots_region = pn.Column(
            self._updating.pane,
            self._loader.status_row,
            self._loader.ask_box,
            self._exclusion_banner,
            self._unconfirmed_mass_summary,
            self._one_plot_container,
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
                "padding": "12px 28px 16px 28px",
                "box-sizing": "border-box",
            },
        )

        # Main view: flex column with two rows:
        # (a) controls card (flex: 0 0 auto, never scrolls)
        # (b) plots region (flex: 1 1 auto, min-height: 0, fits remaining viewport)
        self._main_column = pn.Row(
            self._plots_region,
            sizing_mode="stretch_both",
            css_classes=["kabal-compare-main-container"],
            stylesheets=[COMPARE_MAIN_CONTAINER_CSS],
            styles={
                "display": "flex",
                "flex-direction": "row",
                "height": "100%",
                "min-height": "0",
                "overflow": "hidden",
                "width": "100%",
                "box-sizing": "border-box",
                "padding": "20px",
                "gap": "20px",
            },
        )

        # Plot pane & loading skeleton
        # One plot:
        # margin=0: Panel sizes the figure from the element (el.clientWidth/Height) but the plot container is `calc(100% - margin)`;
        # with Panel's default margin a late resize left the figure 20 x 10 px larger than its container (it depended on the order
        # of the app's resize and Panel's own resize_layout)
        self._one_plot_pane = StyledPlotly(
            kind_fn=self._one_plot_kind,  # Phase 8d F2: its manual curve colours are those of the plot type shown
            style_group="compare",
            css_classes=["kabal-one-plot"],
            sizing_mode="stretch_both",
            margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._one_plot_loading = create_plot_skeleton("Rendering Plot...")
        # measured width of the plot domain: the multi-panel DRT views choose their panel spacing from it
        self._one_plot_probe = PlotSizeProbe(
            wrapper_class="kabal-one-plot-wrapper", margin=0, width=0, height=0, styles=PROBE_STYLES
        )
        self._one_plot_probe.param.watch(lambda e: self._on_one_plot_size(e.new), "size")

        # Build subcomponents
        #: Set by the app: a CIF / peak list was added here (the Experiment XRD tab lists the library again)
        self.on_xrd_references_changed: Callable[[], None] = lambda: None
        self._xrd = XrdCompare(self, self._updating)
        # 2026-11-20: the XRD results (Identify peaks, semi-quantification) full width under the plot, in the scrolling plots region
        self._plots_region.append(self._xrd.below)
        self._xps = XpsCompare(self)  # Phase 14f
        self._init_shared_controls()
        self._drt_cmp = CompareDRTCard(self, DASHBOARD_CARD_CSS, DASHBOARD_PLOT_WRAPPER_CSS)
        self._init_one_plot_view()
        self._build_side_panel()
        self._update_chips_bar()
        self.dqdv_settings.subscribe(self.set_dqdv_values)

    def panel(self) -> pn.Column:
        """Return root panel layout."""
        return self._main_column

    def _on_one_plot_size(self, size: Any) -> None:
        """The probe measured the One-plot figure: its automatic tick count follows the size (2026-11-19), and the DRT card is told
        (it redraws Cascade / Heatmap when the width changed)."""
        hint = quantised(size)
        if min(hint) >= 40 and hint != list(self._one_plot_pane.size_hint):  # a size measured while hidden is not used
            self._one_plot_pane.size_hint = hint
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
        opts = getattr(self, "_eis_opts", None)
        if opts is not None:
            opts.sync_from_host()

    def set_selected_experiments(self, experiment_ids: list[str]) -> bool:
        """Update selected comparison experiments and re-render (one load, ``ui/compare_load``). False when nothing changed."""
        if set(self.selected_experiment_ids) == set(experiment_ids) and len(self.selected_experiment_ids) == len(
            experiment_ids
        ):
            # Same experiments in same order, no-op
            return False
        self.selected_experiment_ids = list(experiment_ids)
        self._update_chips_bar()
        self._loader.request()  # one cancellable load per change; none = instant; a question above the threshold
        return True

    def abort_loading(self) -> None:
        """Stop a running or pending load of the selection (a Library tick is about to change it)."""
        self._loader.abort("a Library tick")

    @property
    def is_loading(self) -> bool:
        """True while the selection is being loaded (a busy task without the overlay)."""
        return self._loader.running

    def set_selected_scans(self, scan_ids: list[str]) -> None:
        """The sample-only XRD entries ticked in the Library. When nothing else is ticked they are shown as the XRD cascade."""
        ids = list(scan_ids)
        if ids == self.selected_scan_ids:
            return
        self.selected_scan_ids = ids
        if ids and not self.selected_experiment_ids and not self._xrd.is_active() and self._xrd.available():
            label = "XRD cascade"
            opts = list(self._one_plot_selector.options)
            if label not in opts:
                self._one_plot_selector.options = opts + [k for k in self._xrd.plot_types() if k not in opts]
            self.active_one_plot_type = label
            before, self._applying_spec = self._applying_spec, True
            try:
                self._one_plot_selector.value = label
            finally:
                self._applying_spec = before
            self._xrd.on_type_changed()
            self._update_advanced_settings_visibility()
        self._update_chips_bar()
        self.refresh()

    def set_selected_xps(self, xps_ids: list[str]) -> None:
        """The XPS sample entries ticked in the Library. With nothing else ticked they are shown as the XPS overlay."""
        ids = list(xps_ids)
        if ids == self.selected_xps_ids:
            return
        self.selected_xps_ids = ids
        if ids and not self.selected_experiment_ids and not self.selected_scan_ids and not self._xps.is_active() and self._xps.available():
            label = self._xps.last_type
            opts = list(self._one_plot_selector.options)
            if label not in opts:
                self._one_plot_selector.options = opts + [k for k in self._xps.plot_types() if k not in opts]
            self.active_one_plot_type = label
            before, self._applying_spec = self._applying_spec, True
            try:
                self._one_plot_selector.value = label
            finally:
                self._applying_spec = before
            self._xps.on_type_changed()
            self._update_advanced_settings_visibility()
        self._update_chips_bar()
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

    # ------------------------------------------------------------------------------------------ dashboards (Phase 10)

    def to_plot_spec(self, kind: str, with_provenance: bool = True) -> PlotSpec:
        """The PlotSpec of one of the cycling plots (raises ``SpecCaptureError`` with a user message)."""
        with pscale.override(self.plot_scale):  # the spec states the scale this plot is drawn on
            if kind in XPS_KINDS:
                spec = self._xps.to_spec(with_provenance)
            else:
                spec = self._xrd.to_spec(with_provenance) if kind in XRD_KINDS else spec_capture.compare_spec(self, kind, with_provenance)
        return spec_capture.with_view_colors(spec, "compare")

    def _one_plot_kind(self) -> str:
        """The PlotSpec kind of the One plot shown (the key of its manual curve colours, Phase 8d F2)."""
        label = self.active_one_plot_type
        if label == "DRT":
            from kabal.ui.drt_evolution import KIND_OF_VIEW

            return KIND_OF_VIEW.get(self._drt_cmp.evo.view_sel.value, "drt_overlay") if hasattr(self, "_drt_cmp") else "drt_overlay"
        return spec_capture.KIND_OF_ONE_PLOT.get(label) or XRD_PLOT_TYPES.get(label) or XPS_PLOT_TYPES.get(label) or label.lower().replace(" ", "_")

    def range_pane(self) -> StyledPlotly:
        """The One plot's pane (its options set the axis ranges of the plot type shown; Phase 8d review round)."""
        return self._one_plot_pane

    @property
    def plot_scale(self) -> str | None:
        """The potential scale the current plot overrides the project default with (``None`` = the project default)."""
        return self.plot_scales.get(self.active_one_plot_type)

    def scale_for(self, kind: str) -> str | None:
        """Same as :attr:`plot_scale` for a plot kind (the spec capture asks per kind)."""
        label = spec_capture.ONE_PLOT_LABEL.get(kind) or next((k for k, v in XRD_PLOT_TYPES.items() if v == kind), "")
        return self.plot_scales.get(label)

    def _remember_spec_scale(self, spec: PlotSpec, label: str) -> None:
        """A spec shown here (Edit of a dashboard panel) brings its own scale."""
        if spec.kind in POTENTIAL_KINDS:
            self.plot_scales[label] = spec.potential_scale
        else:
            self.plot_scales.pop(label, None)

    def apply_plot_spec(self, spec: PlotSpec) -> list[str]:
        """Show a cycling spec as the One plot: experiments, state, controls, plot type (the caller refreshes once).

        Returns notes about what Compare cannot show of the spec.
        """
        spec_capture.load_view_colors(spec, "compare")
        if spec.kind in XRD_KINDS:
            return self._apply_xrd_spec(spec)
        if spec.kind in XPS_KINDS:
            return self._apply_xps_spec(spec)
        self.selected_experiment_ids = [
            e.id for e in spec.experiments if self.catalog and self.catalog.get_experiment(e.id)
        ]
        self._update_chips_bar()
        self._detect_max_available_cycle()
        notes = spec_capture.apply_compare(self, spec)
        label = spec_capture.ONE_PLOT_LABEL[spec.kind]
        self._remember_spec_scale(spec, label)
        self.active_one_plot_type = label
        self._applying_spec = True
        try:
            spec_capture._silent(self._one_plot_selector, label)
        finally:
            self._applying_spec = False
        return notes

    def _apply_xps_spec(self, spec: PlotSpec) -> list[str]:
        """Show an XPS spec as the One plot: its samples, region and settings in the XPS controls (Phase 14f)."""
        label = next(k for k, v in XPS_PLOT_TYPES.items() if v == spec.kind)
        self._applying_spec = True
        try:
            notes = self._xps.apply_spec(spec)
            self.active_one_plot_type = label
            if label not in list(self._one_plot_selector.options):
                self._one_plot_selector.options = [*self._one_plot_selector.options, label]
            self._one_plot_selector.value = label
        finally:
            self._applying_spec = False
        self._xps.on_type_changed()
        self._update_advanced_settings_visibility()
        return notes

    def _apply_xrd_spec(self, spec: PlotSpec) -> list[str]:
        """Show an XRD spec as the One plot: the experiments of its scans are compared, the XRD controls take its settings."""
        from kabal.storage.xrd import XrdStore

        store = XrdStore(self.catalog) if self.catalog else None
        exps: list[str] = []
        samples: list[str] = []
        for r in spec.experiments:
            scan = store.get_scan(r.id) if store else None
            if scan is not None and scan.experiment_id and scan.experiment_id not in exps:
                exps.append(scan.experiment_id)
            elif scan is not None and not scan.experiment_id:
                samples.append(scan.scan_id)  # a sample-only entry: ticked in the Library, drawn by the XRD types
        self.selected_scan_ids = samples
        if spec.kind == "xrd_soc":
            pe = (spec.analysis.get("profile") or {}).get("experiment_id")
            if pe and pe not in exps and self.catalog and self.catalog.get_experiment(pe):
                exps.append(pe)
        self.selected_experiment_ids = exps
        self._update_chips_bar()
        label = next(k for k, v in XRD_PLOT_TYPES.items() if v == spec.kind)
        self._remember_spec_scale(spec, label)
        self.active_one_plot_type = label
        self._applying_spec = True
        try:
            spec_capture._silent(self._one_plot_selector, label) if label in self._one_plot_selector.options else None
            self._xrd._key = None
            notes = self._xrd.apply_spec(spec)
            self._xrd.on_type_changed()
            self._update_advanced_settings_visibility()
        finally:
            self._applying_spec = False
        return notes

    # ------------------------------------------------------------------------------------------ dQ/dV settings (Phase 10.5b)

    def use_dqdv_settings(self, settings: DqdvSettings) -> None:
        """Share the app's project-wide dQ/dV settings (step, window, order) instead of a private copy."""
        self.dqdv_settings.unsubscribe(self.set_dqdv_values)
        self.dqdv_settings = settings
        settings.subscribe(self.set_dqdv_values)

    def _on_dqdv_fields_edit(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """The user changed ΔV, the window or the order in the side panel: save, share, redraw."""
        changed = (delta_v_mV, smoothing_window_mV, savgol_order) != (
            self.delta_v_mv,
            self.smoothing_window_mv,
            self.savgol_order,
        )
        if self.dqdv_settings.set(delta_v_mV, smoothing_window_mV, savgol_order) and changed:
            run_busy(lambda: self.refresh(), label="Updating dQ/dV…")

    def set_dqdv_values(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """Show the settings in force: the state and every input that displays them (nothing is rendered)."""
        self.delta_v_mv, self.smoothing_window_mv, self.savgol_order = (
            float(delta_v_mV),
            float(smoothing_window_mV),
            int(savgol_order),
        )
        fields = getattr(self, "_dqdv_fields", None)
        if fields is not None:
            fields.set_values(self.delta_v_mv, self.smoothing_window_mv, self.savgol_order)
        before, self._applying_spec = self._applying_spec, True
        try:
            for name, value in (
                ("_adv_delta_v_input", self.delta_v_mv),
                ("_adv_window_input", self.smoothing_window_mv),
                ("_adv_order_input", self.savgol_order),
            ):
                spec_capture._silent(getattr(self, name, None), value)
        finally:
            self._applying_spec = before

    def refresh_stars(self) -> None:
        """Update the ☆ / ★ of the plot (hidden for the plot types that have no dashboard recipe yet)."""
        one = getattr(self, "_one_star", None)
        if one is not None:
            shown = (
                self.active_one_plot_type in spec_capture.KIND_OF_ONE_PLOT
                or self.active_one_plot_type in XRD_PLOT_TYPES
                or self.active_one_plot_type in XPS_PLOT_TYPES
            )
            one.set_visible(shown)
            if shown or not self.selected_experiment_ids:
                one.refresh()
        for star in self._star_buttons:
            star.refresh()

    def _view_key(self) -> tuple[Any, ...] | None:
        """What the shown comparison was built from (selection, plot, project write count, default potential scale); None without one."""
        rev = getattr(self.catalog, "revision", None) if self.catalog else None
        if rev is None:
            return None
        from kabal.ui import potential_scale as pscale

        return (
            tuple(self.selected_experiment_ids), tuple(self.selected_scan_ids), tuple(self.selected_xps_ids),
            self.active_one_plot_type, rev, pscale.get_default(),
        )  # fmt: skip

    def is_current(self) -> bool:
        """True when the comparison on screen was built from the same inputs as now (2026-11-30: a mode switch back to Compare then
        shows it as it is)."""
        key = self._view_key()
        return key is not None and key == self._shown_key

    def refresh(self) -> None:
        """Re-render the plot of the comparison."""
        self._shown_key = None
        self._refresh_impl()
        self.refresh_stars()
        self._shown_key = self._view_key()

    def _refresh_impl(self) -> None:
        self._update_chips_bar()
        if hasattr(self, "_cycling"):
            self._update_advanced_settings_visibility()

        has_eis = self._has_eis_spectra()
        target_opts = ["Profile", "dQ/dV", "Capacity & CE", "Retention"]
        if has_eis:
            target_opts.extend(EIS_ONE_PLOT_TYPES)
        has_xrd = self._xrd.available()
        if has_xrd:
            target_opts.extend(self._xrd.plot_types())
        has_xps = self._xps.available()
        if has_xps:
            target_opts.extend(self._xps.plot_types())
        if hasattr(self, "_one_plot_selector") and list(self._one_plot_selector.options) != target_opts:
            self._one_plot_selector.options = target_opts
            if not has_eis and self.active_one_plot_type in EIS_ONE_PLOT_TYPES:
                self.active_one_plot_type = "Profile"
                self._one_plot_selector.value = "Profile"
            if not has_xps and self.active_one_plot_type in XPS_PLOT_TYPES:
                self.active_one_plot_type = "Profile"
                self._one_plot_selector.value = "Profile"
                self._xps.on_type_changed()
            if not has_xrd and self.active_one_plot_type in XRD_PLOT_TYPES:
                self.active_one_plot_type = "Profile"
                self._one_plot_selector.value = "Profile"
                self._xrd.on_type_changed()
            elif (
                has_xrd and self.active_one_plot_type in XRD_PLOT_TYPES and self.active_one_plot_type not in target_opts
            ):
                # the type is no longer offered (operando needs scans taken during the cycling): back to the cascade
                self.active_one_plot_type = "XRD cascade"
                self._applying_spec = True
                try:
                    self._one_plot_selector.value = "XRD cascade"
                finally:
                    self._applying_spec = False
                self._xrd.on_type_changed()
        self._attach_drt()
        self._sync_plot_buttons()

        if self._xrd.is_active():
            self._xrd.ensure_synced()
            self._render_one_plot()
            return
        if self._xps.is_active():
            self._xps.ensure_synced()
            self._render_one_plot()
            return
        if not self.selected_experiment_ids or self._loader.asking:
            self._clear_all_plots()  # nothing selected, or "Load N experiments?" is waiting for an answer
            return
        self._render_one_plot()

    # =========================================================================
    # Chips Bar
    # =========================================================================

    def _update_experiments_toggle(self) -> None:
        """The label of the collapsible experiments row: the number of compared experiments and the open / closed arrow."""
        card = getattr(self, "_experiments_card", None)
        if card is not None:
            card.set_title(f"Experiments ({len(self.selected_experiment_ids)})")

    def _experiments_summary(self) -> str:
        """The names of the compared experiments (the collapsed experiments card shows them in one line)."""
        names = [
            self._format_experiment_name(self.catalog.get_experiment(e) if self.catalog else None, e)
            for e in self.selected_experiment_ids
        ]
        return ", ".join(names) if names else "None selected"

    def _update_plot_card_title(self) -> None:
        """``Plot: dQ/dV``: the collapsed plot card tells which plot is shown."""
        card = getattr(self, "_plot_card", None)
        if card is not None:
            card.set_title(f"Plot: {self._button_of(self.active_one_plot_type)}")

    def _update_chips_bar(self) -> None:
        """Rebuild top chips bar with Okabe-Ito colors and removal buttons matching mockup 2b."""
        self._update_experiments_toggle()
        new_objects: list[Any] = []

        label_pane = pn.pane.HTML(
            "<b style='font-size: 14px; font-weight: 600; color: #1c1d1f; margin-right: 6px;'>Comparing:</b>",
            margin=(6, 0, 0, 0),
        )
        new_objects.append(label_pane)

        if not self.selected_experiment_ids:
            n_scans = len(self.selected_scan_ids)
            n_xps = len(self.selected_xps_ids)
            none_text = (
                f"{n_scans} XRD sample entr{'y' if n_scans == 1 else 'ies'} (no experiment)."
                if n_scans
                else (f"{n_xps} XPS sample entr{'y' if n_xps == 1 else 'ies'} (no experiment)." if n_xps else "No experiments selected.")
            )
            placeholder = pn.pane.HTML(
                "<span style='color: #64748b; font-size: 14px; font-style: italic; margin-right: 6px;'>"
                f"{none_text}"
                "</span>",
                margin=(6, 0, 0, 0),
            )
            new_objects.append(placeholder)
            self._chips_bar.objects = new_objects
            return

        compared_exps = (
            [
                self.catalog.get_experiment(eid)
                for eid in self.selected_experiment_ids
                if self.catalog.get_experiment(eid)
            ]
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
                f"<span style='display:inline-flex; align-items:center; gap:8px; font-size:14px; max-width:180px;' title='{exp_label}'>"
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
                styles={
                    "font-size": "13px",
                    "color": "#5b5e64",
                    "background": "transparent",
                    "border": "none",
                    "cursor": "pointer",
                },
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
        """Build the controls of the side panel: the shared cycling and EIS controls, and the Compare-only section."""
        # the shared controls (ui/expanded_panel.py): the same widgets, order and wording as the Experiment expand
        c = CyclingControls(self, self._on_shared_change, self._on_dqdv_fields_edit)
        c.peaks_card_allowed = (
            False  # the peak tracking table lists the peaks of ONE experiment (its rows carry no experiment)
        )
        self._cycling = c
        c.current.color_allowed = False  # Compare colours by experiment; Colour by Current is an Experiment-view option
        c.current.match_row.visible = True  # Match by: C-rate | Current (Compare only)
        o = EisOptions(
            self,
            lambda _attr, label: run_busy(lambda: self._render_one_plot(), label=label),
            self._on_save_markers,
            open_options=False,
        )
        self._eis_opts = o
        self._spectra_filter = SpectraFilterControls(
            lambda: self.eis_filter, self._set_eis_filter, self._count_filtered_spectra, self.controls_locked
        )
        self._eis_area_box = pn.Column(
            o.area_chk, sizing_mode="stretch_width", margin=0, visible=False, css_classes=["kabal-eis-area-box"]
        )

        # the names the spec capture, the tests and the dQ/dV settings use
        self._cycle_mode_btn = self._one_cycle_mode_btn = c.cycle_mode_btn
        self._prev_cycle_btn = self._one_prev_cycle_btn = c.prev_btn
        self._next_cycle_btn = self._one_next_cycle_btn = c.next_btn
        self._cycle_stepper_label = self._one_cycle_stepper_label = c.cycle_label
        self._stepper_box = self._one_stepper_box = c.stepper_box
        self._pick_input = self._one_pick_input = c.pick_input
        self._direction_mode_btn = self._one_direction_mode_btn = self._one_cap_direction_btn = c.direction_btn
        self._unit_mode_btn = self._one_unit_mode_btn = self._one_cap_unit_btn = c.unit_btn
        self._dqdv_fields, self._dqdv_box = c.dqdv_fields, c.dqdv_box
        self._adv_delta_v_input, self._adv_window_input, self._adv_order_input = (
            c.dqdv_fields.delta,
            c.dqdv_fields.window,
            c.dqdv_fields.order,
        )
        self._adv_show_peaks_check, self._adv_peak_prom_input, self._adv_max_peaks_input = (
            c.peaks_toggle,
            c.prom_slider,
            c.max_peaks_slider,
        )
        self._adv_show_ce_check, self._adv_ce_autoscale_check = c.show_ce_chk, c.ce_autoscale_chk
        self._adv_ce_min_input, self._adv_ce_max_input = c.ce_min_input, c.ce_max_input
        self._adv_show_incomplete_check, self._adv_ret_incomplete_check = c.incomplete_chk, c.ret_incomplete_chk
        self._adv_show_earlier_check, self._adv_ret_earlier_check = c.earlier_chk, c.ret_earlier_chk
        self._adv_ret_ref_input, self._adv_ret_basis_select, self._adv_show_grid_check = (
            c.ret_ref_input,
            c.ret_basis_select,
            c.grid_chk,
        )
        self._compare_eis_area_checkbox, self._compare_eis_equal_axes_chk, self._compare_eis_exclude_neg_chk = (
            o.area_chk,
            o.equal_axes_chk,
            o.exclude_neg_chk,
        )
        self._compare_eis_max_z_input = o.max_z_input

        # Compare-only: which plot is shown (there is no card to expand it from) and its shape
        #: the state of the chosen plot (a Select with every type of the project); the user picks it with the buttons below
        self._one_plot_selector = pn.widgets.Select(
            name="Plot",
            options=["Profile", "dQ/dV", "Capacity & CE", "Retention"],
            value=self.active_one_plot_type,
            sizing_mode="stretch_width",
            margin=0,
            css_classes=["kabal-compare-plot-select"],
        )
        self._buttons_syncing = False
        self._plot_buttons = pn.widgets.RadioButtonGroup(
            name="Plot", options=list(CYCLING_ONE_PLOT_TYPES), value=self.active_one_plot_type, button_type="default", orientation="vertical", sizing_mode="stretch_width", margin=(0, 0, 8, 0),
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS, PLOT_BUTTONS_CSS], css_classes=["kabal-compare-plot-buttons"],
        )  # fmt: skip
        self._plot_buttons.param.watch(self._on_plot_button, "value")
        # the experiments card: collapsed to "Experiments (N)" + the names, so the shared controls start near the top of the panel
        # (the bar has an inline / class ``display: flex``, which would defeat ``visible``: the box around it is what hides)
        self._experiments_box = pn.Column(self._top_bar, margin=0, sizing_mode="stretch_width")
        self._experiments_card = section_card(
            "Experiments (0)",
            self._experiments_box,
            css="kabal-compare-experiments-toggle",
            summary=self._experiments_summary,
        )
        self._experiments_toggle = self._experiments_card.head
        self._update_experiments_toggle()

        def on_one_plot_select(event: Any) -> None:
            if self._applying_spec:
                return

            def _do_select():
                self.active_one_plot_type = event.new
                self._xrd.on_type_changed()
                self._xps.on_type_changed()
                self._attach_drt()
                self._update_advanced_settings_visibility()
                self._render_one_plot()
                self._sync_plot_buttons()

            run_busy(_do_select, label=f"Rendering {event.new} plot…")

        self._one_plot_selector.param.watch(on_one_plot_select, "value")

        self._shape_mode_btn = pn.widgets.RadioButtonGroup(
            name="Shape", options=["4:3", "1:1"], value=self.figure_shape, button_type="default", sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )  # fmt: skip

        def on_sync_shape(event: Any) -> None:
            if self._applying_spec:
                return
            val = str(event.new)
            if self.figure_shape != val:
                self.figure_shape = val
                self.aspect_ratio = 1.0 if val == "1:1" else 4.0 / 3.0
            ratio_css = "1 / 1" if val == "1:1" else "4 / 3"
            if hasattr(self, "_one_plot_wrapper"):
                self._one_plot_wrapper.styles["aspect-ratio"] = ratio_css
            self._one_plot_pane.aspect_ratio = self.aspect_ratio
            run_busy(lambda: self.refresh(), label="Updating shape…")

        self._shape_mode_btn.param.watch(on_sync_shape, "value")

        # Colour by (the four cycling plots): one colour per experiment, per current, or a hue per experiment with a shade per current.
        # Since the review of 2026-11-10 it is in the plot's own Plot Options (the shared side panel) and is kept per plot kind.
        self._color_by_btn = pn.widgets.RadioButtonGroup(
            name="Colour by", options=list(compare_colors.MODE_LABELS.values()), value=compare_colors.MODE_LABELS[self.compare_color_by],
            button_type="default", sizing_mode="stretch_width", stylesheets=[TOGGLE_BUTTON_GROUP_CSS, NARROW_SEGMENTS_CSS], css_classes=["kabal-compare-color-by"],
        )  # fmt: skip
        self._color_by_btn.description = (
            "Experiment: one colour per cell. Current: one colour per current (lowest first). Exp. × current: a hue per cell, "
            "light (lowest current) to dark (highest). Post-rate steps stay dashed."
        )

        def on_color_by(event: Any) -> None:
            if self._applying_spec:
                return
            mode = {v: k for k, v in compare_colors.MODE_LABELS.items()}.get(str(event.new), "experiment")
            if mode != self.compare_color_by:
                self.compare_color_by = mode
                run_busy(self._render_one_plot, label="Recolouring…")

        self._color_by_btn.param.watch(on_color_by, "value")
        # Series… (review of 2026-11-14): base colour, line and marker per series (experiment × current), also opened by the ✎ icon
        # next to the legend title (the legend itself keeps Plotly's click-to-toggle)
        self.series_editor = SeriesEditor(
            lambda: self._one_plot_pane.object, self._one_plot_kind, group="compare", legend_pane=lambda: self._one_plot_pane,
        )
        self._series_btn = pn.widgets.Button(
            name="Series…", description="Colour, line and marker of each series (also ✎ next to the legend)", button_type="light",
            sizing_mode="stretch_width", height=32, margin=(8, 0, 0, 0), css_classes=["kabal-series-btn"], stylesheets=[SERIES_BTN_CSS],
        )  # fmt: skip
        self._series_btn.on_click(lambda _e: None if get_busy_controller().is_busy else self.series_editor.open())
        # 2026-11-21 (second round): no ✎ icon beside the legend any more (it duplicated "✎ Edit legend"); "Series…" opens the editor
        self._color_by_box = pn.Column(
            heading("Colour by"), self._color_by_btn, self._series_btn, margin=0, sizing_mode="stretch_width",
            css_classes=["kabal-compare-color-by-box"],
        )  # fmt: skip
        options = self._cycling.options_section
        options.body.objects = [self._color_by_box, *options.body.objects]
        plain_summary = options._summary_fn
        options._summary_fn = lambda: " · ".join(
            t for t in (
                f"Colour by {compare_colors.MODE_LABELS[self.compare_color_by].lower()}" if self._color_by_box.visible else "",
                plain_summary() if plain_summary is not None else "",
            ) if t
        )  # fmt: skip

        # export icon and multi-panel button (hidden until Phase 8d)
        self._export_icon_btn = pn.widgets.Button(
            name="⤓", button_type="default", width=32, height=32, visible=False, css_classes=["kabal-export-icon-btn"],
        )  # fmt: skip
        self._create_fig_btn = pn.widgets.Button(
            name="Export as multi-panel figure", button_type="primary", width=220, visible=False, css_classes=["kabal-btn-primary"],
        )  # fmt: skip
        if self.on_create_figure_requested:
            self._create_fig_btn.on_click(
                lambda _e: not get_busy_controller().is_busy and self.on_create_figure_requested()
            )

        self._one_star = StarButton(
            # the kind of the One plot shown (an XPS type too: the XPS plots raised a KeyError here, so their ☆ never captured)
            lambda with_prov: self.to_plot_spec(
                XRD_PLOT_TYPES.get(self.active_one_plot_type)
                or XPS_PLOT_TYPES.get(self.active_one_plot_type)
                or spec_capture.KIND_OF_ONE_PLOT[self.active_one_plot_type],
                with_prov,
            ),
            lambda: self.dashboard_hooks,
        )
        self._one_star.set_visible(False)
        self._one_star.with_export(lambda: self._one_plot_pane, lambda: f"Compare {self.active_one_plot_type}")
        # Close is not offered (Compare is a mode, not an overlay); the star, the edit box and the title are the shared ones
        self._expanded_chrome = ExpandedChrome(
            on_close=None,
            star=self._one_star,
            get_edit_hooks=lambda: self.edit_hooks,
            title=f"{self.active_one_plot_type} (Expanded)",
        )
        # the plot-type column and the shape are one card: "Plot: dQ/dV" when collapsed, and it collapses after a choice
        self._plot_card = section_card(
            "Plot", self._plot_buttons, heading("Shape"), self._shape_mode_btn, css="kabal-compare-plot-card", open=True,
            summary=lambda: f"Shape {self.figure_shape}",
        )  # fmt: skip
        # clicking the plot button that is already selected changes no value: the browser reports it, and the card folds like after any choice
        self._plot_click = PlotClickBridge(margin=0, width=0, height=0)
        self._plot_click.param.watch(lambda _e: self._plot_card.toggle(False), "same_click")
        self._compare_section = pn.Column(
            self._experiments_card, self._plot_card, self._plot_click,
            sizing_mode="stretch_width", margin=0, styles=dict(FLEX_COLUMN), css_classes=["kabal-compare-only-section"],
        )  # fmt: skip
        self._update_plot_card_title()

    def _build_side_panel(self) -> None:
        """Assemble the side panel (after the DRT controls exist) and put it before the plots."""
        self._controls_card = self._expanded_chrome.build(
            self._spectra_filter.box, self._cycling.box, self._eis_area_box, self._eis_opts.nyquist_box, self._eis_opts.bode_box, self._one_drt_card,
            self._xrd.box, self._xps.box,
            compare_section=self._compare_section, extra_css=["kabal-compare-controls-card"],
        )  # fmt: skip
        self._main_column.insert(0, self._controls_card)
        self._update_advanced_settings_visibility()

    # ---- the contract of the shared controls (ui/expanded_panel.py)

    def controls_locked(self) -> bool:
        """True while a spec or the settings are shown in the controls (their handlers must not render)."""
        return self._applying_spec

    @property
    def dqdv_peak_prominence(self) -> float:
        return self.peak_prominence

    @dqdv_peak_prominence.setter
    def dqdv_peak_prominence(self, value: float) -> None:
        self.peak_prominence = float(value)

    def numbering_experiments(self) -> list[tuple[str, str]]:
        """The compared experiments, for the "Treat cycle N as cycle 1" rows of the side panel."""
        out: list[tuple[str, str]] = []
        for eid in self.selected_experiment_ids:
            exp = self.catalog.get_experiment(eid) if self.catalog is not None else None
            if exp:
                out.append((eid, self._format_experiment_name(exp, eid)))
        return out

    def set_first_cycle(self, exp_id: str, cycle: int, confirmed: bool) -> None:
        """The first cycle of ``exp_id`` was stored (``ui/cycle_numbering``): cycle range and every plot follow."""
        logger.info("Cycle numbering of %s changed: first cycle %s", exp_id, cycle)
        self._detect_max_available_cycle()
        run_busy(lambda: self.refresh(), label="Renumbering cycles…")

    def _on_shared_change(self, key: str) -> None:
        """A control of the side panel changed (the panel already set the state): redraw."""
        labels = {
            "cycle_mode": "Updating cycles…", "cycle_step": "Updating cycle…", "pick": "Updating cycles…", "direction": "Updating direction…",
            "units": "Computing capacity…", "grid": "Updating grid…", "peaks_toggle": "Updating peaks…", "prominence": "Updating prominence…",
            "max_peaks": "Updating max peaks…", "ce": "Updating Capacity & CE…", "retention": "Updating retention…",
            "rate": "Updating currents…", "show_all_cycles": "Updating cycles…",
        }  # fmt: skip
        run_busy(lambda: self.refresh(), label=labels.get(key, "Updating plot…"))

    def _on_save_markers(self, _e: Any) -> None:
        save_marker_prefs(self.catalog, self)

    def show_edit_box(self, text_html: str | None) -> None:
        """The Update panel / Cancel box of the side panel (``None`` hides it); the app calls it while a panel is edited."""
        _safe_execute(lambda: self._expanded_chrome.show_edit_box(text_html))

    def _update_cycle_stepper_visibility(self) -> None:
        """Toggle cycle stepper or picker input visibility."""
        self._cycling.sync_cycle_visibility()

    def _update_cycle_stepper_label(self) -> None:
        """Update the cycle stepper text."""
        self._cycling.refresh_cycle_label()

    def _detect_max_available_cycle(self) -> None:
        """Detect highest cycle number among selected experiments."""
        if not self.selected_experiment_ids or not self.catalog:
            self.max_available_cycle = 1
            self.min_available_cycle = 1
            return

        max_c = 1
        min_c = 1
        check = self._loader.checkpoint
        for k, eid in enumerate(self.selected_experiment_ids):
            if check is not None:
                check(k, len(self.selected_experiment_ids))
            df = self._get_timeseries(eid)
            if df is not None and not df.empty and CYCLE_COL in df.columns:
                c_series = df[CYCLE_COL].dropna()
                if not c_series.empty:
                    max_c = max(max_c, int(c_series.max()))
                    min_c = min(min_c, int(c_series.min()))

        self.max_available_cycle = max(1, max_c)
        self.min_available_cycle = min(1, min_c)
        self.current_single_cycle = max(
            self.min_available_cycle, min(self.current_single_cycle, self.max_available_cycle)
        )
        self._update_cycle_stepper_label()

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
            kept = filter_spectra(specs, derived, self.eis_filter)
            if selected_cycles is not None:
                chosen = [
                    s for s in kept if (s.cycle in selected_cycles) or ((s.spectrum_index + 1) in selected_cycles)
                ]
                if not chosen:
                    chosen = kept[:1]
            else:
                chosen = kept
            has_zero_idx = any(sp.spectrum_index == 0 for sp in specs)
            for s in chosen:
                disp_idx = (s.spectrum_index + 1) if has_zero_idx else s.spectrum_index
                spec_desc = derived.get(s.spectrum_id, f"Spectrum #{disp_idx}")
                label = f"{clean_name}: {spec_desc}" if len(self.selected_experiment_ids) > 1 else spec_desc
                entries.append(
                    {
                        "spectrum_id": s.spectrum_id,
                        "label": label,
                        "color": color,
                        "dataset_id": s.dataset_id,
                        "experiment_id": eid,
                        "experiment_name": clean_name,
                        "spec_desc": spec_desc,
                        "time_s": float(derived_times.get(s.spectrum_id, s.time_s)),
                        "e_dc_V": s.e_dc_V,
                        "spectrum_index": s.spectrum_index,
                    }
                )
        return entries

    # ---- the plot buttons (Profile · dQ/dV · Capacity & CE · Retention · Nyquist · Bode · DRT · XRD)

    def _available_plot_buttons(self) -> list[str]:
        """Only the plots that at least one selected experiment has data for (with nothing selected: the cycling plots, and XRD when the project has some)."""
        sel = self.selected_experiment_ids
        keys: dict[str, list[str]] = {}
        if self.catalog and sel:
            try:
                keys = self.catalog.experiment_technique_keys()
            except Exception:
                logger.exception("Could not derive the technique keys")

        def has(k: str) -> bool:
            return any(k in keys.get(e, []) for e in sel)

        out: list[str] = []
        if not sel or has("cycling") or not keys:
            out += CYCLING_ONE_PLOT_TYPES
        if sel and (has("eis") or self._has_eis_spectra()):
            out += EIS_ONE_PLOT_TYPES
        if (sel and has("xrd")) or self.selected_scan_ids or (not sel and self._xrd.available()):
            out.append(XRD_BUTTON)
        if self._xps.available():  # Phase 14f: XPS sample entries are chosen in the XPS controls
            out.append(XPS_BUTTON)
        return out

    def _button_of(self, plot_type: str) -> str:
        if plot_type in XPS_PLOT_TYPES:
            return XPS_BUTTON
        return XRD_BUTTON if plot_type in XRD_PLOT_TYPES else plot_type

    def _sync_plot_buttons(self) -> None:
        """Show the buttons for the data at hand and highlight the active plot (the selector holds the state)."""
        if not hasattr(self, "_plot_buttons"):
            return
        opts = self._available_plot_buttons()
        active = self._button_of(self.active_one_plot_type)
        if opts and active not in opts and not self._applying_spec:
            # the chosen plot has no data in this selection (for example the cycling plots for an XRD-only experiment): the first plot that has
            target = self._xrd.last_type if opts[0] == XRD_BUTTON else (self._xps.last_type if opts[0] == XPS_BUTTON else opts[0])
            if target in list(self._one_plot_selector.options) or opts[0] in (XRD_BUTTON, XPS_BUTTON):
                self.active_one_plot_type = target
                self._applying_spec = True
                try:
                    if target in list(self._one_plot_selector.options):
                        self._one_plot_selector.value = target
                finally:
                    self._applying_spec = False
                active = self._button_of(target)
                self._xrd.on_type_changed()  # what the selector's handler does besides drawing (the refresh in progress draws)
                self._xps.on_type_changed()
                self._attach_drt()
                self._update_advanced_settings_visibility()
        self._update_plot_card_title()
        self._buttons_syncing = True
        try:
            if list(self._plot_buttons.options) != opts:
                # the browser highlights by the position of the value: with the same value at a new position (the XRD button was the
                # only one, then cycling buttons were added in front of it) nothing would be resent and the first button stayed lit
                self._plot_buttons.value = None
                self._plot_buttons.options = opts or list(CYCLING_ONE_PLOT_TYPES)
            if active in opts:
                self._plot_buttons.value = active
        finally:
            self._buttons_syncing = False

    def _on_plot_button(self, event: Any) -> None:
        if self._buttons_syncing or not event.new:
            return
        target = self._xrd.last_type if event.new == XRD_BUTTON else (self._xps.last_type if event.new == XPS_BUTTON else event.new)
        if target not in list(self._one_plot_selector.options):
            self._one_plot_selector.options = [*self._one_plot_selector.options, target]
        if self._one_plot_selector.value != target:
            self._one_plot_selector.value = target  # the selector's handler renders it
        self._plot_card.toggle(
            False
        )  # a choice was made: the card folds up and the shared controls come back near the top

    def _has_eis_spectra(self) -> bool:
        """Check if any currently selected experiment has EIS spectra."""
        if not self.catalog or not self.selected_experiment_ids:
            return False
        for eid in self.selected_experiment_ids:
            specs = self.catalog.get_experiment_eis_spectra(eid)
            if specs:
                return True
        return False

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

        self._scale_chip = pn.widgets.Button(
            name="V vs ⇄", button_type="default", visible=False, align="center", margin=0, height=28,
            css_classes=["kabal-scale-chip"], styles={"font-size": "12px"},
        )  # fmt: skip
        self._scale_chip.on_click(self._on_scale_chip)
        self._one_plot_pane.param.watch(self._sync_scale_chip, "object")
        self._expanded_chrome.action_row.append(self._scale_chip)  # in the existing Close / ☆ row: no extra row above the plot
        self._one_plot_card = pn.Column(
            self._xrd.toolbar,  # round 1128: the XRD view controls, attached to the top of the plot (hidden for the other plots)
            self._one_plot_wrapper,
            self._current_note_pane,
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

        # DRT overlay controls (shown when the plot type is DRT): a section of the side panel, like the DRT section of the
        # Experiment EIS workspace
        self._one_drt_ranges = AxisRangeControls(lambda: self._one_plot_pane)  # Phase 8d review round
        self._one_drt_card = section_card(
            "DRT", self._drt_cmp.one_controls_slot, self._one_drt_ranges.box, self._drt_cmp.one_exports_slot, css="kabal-one-drt-card",
            classes=["kabal-eis-ws-drt"], open=True,
            summary=lambda: f"{self._drt_cmp.method_sel.value} · λ {self._drt_cmp.lambda_sel.value}",
        )  # fmt: skip
        self._one_drt_card.visible = False

        # the plot's exports are the ⤓ next to its ☆ (Phase 8d F3): the old SVG / PNG / CSV bar below the plot is gone (review 2026-11-10)
        self._one_plot_container.append(self._one_plot_card)

    #: plot-type label of the selector -> the plot kind the shared side panel shows the options of
    _KIND_OF_LABEL: ClassVar[dict[str, str]] = {
        "Profile": "profile", "dQ/dV": "dqdv", "Capacity & CE": "capacity_ce", "Retention": "retention",
        "Nyquist": "nyquist", "Bode": "bode", "DRT": "drt",
    }  # fmt: skip

    @property
    def compare_color_by(self) -> str:
        """The colour mode of the cycling plot shown (``experiment`` | ``current`` | ``experiment_current``)."""
        return self._color_by_kind.get(self._KIND_OF_LABEL.get(self.active_one_plot_type, "profile"), "experiment")

    @compare_color_by.setter
    def compare_color_by(self, mode: str) -> None:
        kind = self._KIND_OF_LABEL.get(self.active_one_plot_type, "profile")
        self._color_by_kind[kind] = mode if mode in compare_colors.MODES else "experiment"

    def _sync_color_by(self) -> None:
        """Show the colour mode of the plot kind now shown (each kind keeps its own)."""
        label = compare_colors.MODE_LABELS[self.compare_color_by]
        if self._color_by_btn.value != label:
            was, self._applying_spec = self._applying_spec, True
            try:
                self._color_by_btn.value = label
            finally:
                self._applying_spec = was
        self._cycling.options_section.refresh_summary()

    def _update_advanced_settings_visibility(self) -> None:
        """Show only the boxes of the active plot type in the side panel (the same boxes the Experiment expand shows)."""
        label = self.active_one_plot_type
        xrd_on = label in XRD_PLOT_TYPES or label in XPS_PLOT_TYPES
        self._cycling.box.visible = not xrd_on
        self._xrd._sync_boxes()
        self._xps._sync_boxes()
        if xrd_on:
            self._color_by_box.visible = False
            self._eis_area_box.visible = False
            self._spectra_filter.box.visible = False
            self._eis_opts.nyquist_box.visible = False
            self._eis_opts.bode_box.visible = False
            if hasattr(self, "_one_drt_card"):
                self._one_drt_card.visible = False
            self._expanded_chrome.set_title(f"{label} (Expanded)")
            return
        kind = self._KIND_OF_LABEL.get(label, "profile")
        self._cycling.set_kind(kind)
        self._color_by_box.visible = kind in compare_colors.CYCLING_KINDS
        if kind not in compare_colors.CYCLING_KINDS:
            self.series_editor.drawer.close()
        self._sync_color_by()
        self._eis_area_box.visible = kind in ("nyquist", "bode")
        self._spectra_filter.box.visible = kind in EIS_KINDS
        if kind in EIS_KINDS:
            self._spectra_filter.sync_from_host()
        self._eis_opts.nyquist_box.visible = kind == "nyquist"
        self._eis_opts.bode_box.visible = kind == "bode"
        if hasattr(self, "_one_drt_card"):
            self._one_drt_card.visible = kind == "drt" and self.layout_mode == "One plot"
        self._expanded_chrome.set_title(f"{label} (Expanded)")

    # =========================================================================
    # Data Processing & Rendering
    # =========================================================================

    def _resolve_selected_cycles(self) -> list[int] | None:
        """Resolve current cycle filter from shared controls."""
        if self.cycle_mode == "All":
            return None
        elif self.cycle_mode == "One":
            return [self.current_single_cycle]
        elif self.cycle_mode == "Pick...":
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
        """Clear the plot when no experiments are selected."""
        self._exclusion_banner.visible = False
        self._one_plot_pane.object = None

    def _prepare_experiment_data(
        self,
    ) -> tuple[
        list[dict[str, Any]],
        list[ProfileTraceData],
        list[DQDVTraceData],
        list[tuple[str, str, list[CycleSummaryRow], list[CRateBlock]]],
        list[str],
    ]:
        """Process timeseries into canonical traces across all compared experiments."""
        data = prepare_cycling_data(
            self.catalog, self.selected_experiment_ids, self._cycling_inputs(), get_timeseries=self._get_timeseries,
            checkpoint=self._loader.checkpoint,
        )
        self._label_map = data.label_map
        self._last_rate_steps = dict(data.rate_steps)
        self._last_earlier_rows = dict(data.earlier_rows)
        self._current_note_lines = current_note_lines(data)
        # the other lines under the plot (2026-11-19: never in the legend): matched steps, the potential window
        self._matched_note = data.matched_note
        self._window_text = data.window_text
        self._branch_notes = list(data.branch_notes)  # "Cycle 51 has no discharge branch" (Separate branches)
        self._empty_notes = {k: list(v) for k, v in data.empty_notes.items()}  # 1123c: branches that draw nothing
        caps, totals = dict(data.cycle_caps), dict(data.cycle_totals)
        _safe_execute(lambda: self._cycling.set_cycle_caps(caps, bool(self.show_all_cycles), totals))  # "Showing 20 of 83 cycles"
        self._retention_refs = list(data.retention_refs)
        self._last_cycle_summaries = data.cycle_summaries
        self._bundle_keys = data.bundle_keys
        # Phase 12b: the Current chips list the union of the rate steps of the selected experiments (those with two or more steps),
        # matched by C-rate when every cell has 1C (and the user did not ask for current), else by current
        series = [st for st in data.rate_steps.values() if len(st) >= 2]
        basis = match_basis(series, self.rate_match_by)
        options = step_options(series, match=basis) if series else []
        _safe_execute(lambda: self._cycling.set_rate_options(options, basis=basis))
        return data.comparison_info, data.profile_traces, data.dqdv_traces, data.datasets_summary, data.excluded_names

    def _cycling_inputs(self) -> CyclingInputs:
        """The options of the shared controls that the data preparation reads."""
        selected = self._resolve_selected_cycles()
        return CyclingInputs(
            capacity_mode=self.capacity_mode,
            direction=self.direction_mode,
            cycle_filter=tuple(selected) if selected is not None else None,
            delta_v_mV=self.delta_v_mv,
            smoothing_window_mV=self.smoothing_window_mv,
            savgol_order=self.savgol_order,
            show_peaks=self.show_dqdv_peaks,
            peak_prominence=self.peak_prominence,
            max_peaks=self.dqdv_max_peaks,
            reference_cycle=self.retention_ref_cycle,
            skip_partial_first=self.retention_skip_partial,
            retention_basis=self.retention_basis,
            rate_keys=tuple(self.rate_selected_keys),
            rate_match_by=self._rate_basis(),
            current_format=self.current_format,
            cycle_mode={"All": "all", "First": "first", "Last": "last", "One": "one", "Pick...": "pick"}.get(self.cycle_mode, "all"),
            cycle_one=int(self.current_single_cycle),
            cycle_pick=self.pick_cycle_spec,
            potential_window=self._potential_window(),
            potential_window_scale=self.potential_window_scale,
            branches=host_branches(self),
            show_all_cycles=bool(self.show_all_cycles),
        )

    def _potential_window(self) -> tuple[float | None, float | None] | None:
        """The potential window of the side panel (None = every point)."""
        low, high = self.potential_window_low, self.potential_window_high
        return None if low is None and high is None else (low, high)

    def window_scale_now(self, kind: str) -> str:
        """The scale a window typed now is in: the plot's own scale (chip), else the project default."""
        label = next((lbl for lbl, k in spec_capture.KIND_OF_ONE_PLOT.items() if k == kind), None)
        return (self.plot_scales.get(label) if label else None) or pscale.get_default()

    def window_scale_label(self, scale: str) -> str:
        from kabal.ui.cycling_render import window_scale_label

        return window_scale_label(self.catalog, list(self.selected_experiment_ids), scale)

    def _rate_basis(self) -> str:
        """How the Current chips match steps across the selected cells (``c_rate`` when asked and every cell has 1C, else ``current``)."""
        if not self.catalog:
            return "current"
        series = []
        for eid in self.selected_experiment_ids:
            exp = self.catalog.get_experiment(eid)
            steps = rate_steps_for(self.catalog, eid, exp, self._get_timeseries(eid)) if exp else []
            if len(steps) >= 2:
                series.append(steps)
        return match_basis(series, self.rate_match_by)

    def _cycling_display(self) -> CyclingDisplay:
        """The display options of the cycling figures."""
        return CyclingDisplay(
            show_grid=self.show_grid,
            show_ce=self.show_ce,
            show_incomplete_cycles=self.show_incomplete_cycles,
            show_earlier_cycles=self.show_earlier_cycles,
            connect_steps=self.connect_steps,
            ce_autoscale=self.ce_autoscale,
            ce_range=(self.ce_range_min, self.ce_range_max),
            compare_color=self.compare_color_by,
        )

    def one_c_infos(self) -> list[tuple[str, Any]]:
        """``[(name, OneC)]`` of every compared experiment (what the C-rate label formats need: their 1C)."""
        return [(e.name, e.one_c) for e in self.one_c_entries()]

    def one_c_entries(self) -> list[Any]:
        """The 1C of every compared experiment (``cycling_render.OneCEntry``): the rows of "1C per experiment"."""
        from kabal.ui.cycling_render import one_c_entries

        return one_c_entries(self.catalog, list(self.selected_experiment_ids))

    def current_density_available(self) -> bool:
        """True when every compared experiment has an electrode area (the current density needs it)."""
        if not self.catalog:
            return False
        exps = [self.catalog.get_experiment(e) for e in self.selected_experiment_ids]
        return bool(exps) and all(e and e.get("area_cm2") for e in exps)

    def _cycling_figure(
        self,
        kind: str,
        data_args: Any,
        cache_kind: str,
        *,
        ref_el: str,
        cycle_lbl: str | None,
        uirevision: str,
        is_dashboard: bool,
    ) -> go.Figure:
        """One of the four cycling figures through the shared builder (cache context: the view's ``_fig_ctx``)."""
        comp_info, profile_traces, dqdv_traces, eff_summaries = data_args
        data = CyclingData(
            comparison_info=comp_info,
            profile_traces=profile_traces,
            dqdv_traces=dqdv_traces,
            datasets_summary=eff_summaries,
            rate_steps=dict(self._last_rate_steps),
            earlier_rows=dict(self._last_earlier_rows),
        )
        return build_cycling_figure(
            kind, data, self._cycling_inputs(), self._cycling_display(),
            reference_electrode=ref_el, cycle_label=cycle_lbl, uirevision=uirevision, is_dashboard=is_dashboard,
            cache_kind=cache_kind, cache_ctx=self._fig_ctx,
            experiment_references=experiment_references(self.catalog, self.selected_experiment_ids),
        )  # fmt: skip

    def _without_data(self) -> list[str]:
        """Names of the compared experiments that have no data for the chosen plot (cycling, or EIS spectra): they are not drawn."""
        if not self.catalog or not self.selected_experiment_ids:
            return []
        need = "eis" if self.active_one_plot_type in EIS_ONE_PLOT_TYPES else "cycling"
        try:
            keys = self.catalog.experiment_technique_keys()
        except Exception:
            logger.exception("Could not derive the technique keys")
            return []
        return [
            self._format_experiment_name(self.catalog.get_experiment(e), e)
            for e in self.selected_experiment_ids
            if need not in keys.get(e, [])
        ]

    def _update_current_note(self) -> None:
        """The current(s) of the plotted cells as muted lines under the One plot: the cycling plots only, one line per cell."""
        kind = spec_capture.KIND_OF_ONE_PLOT.get(self.active_one_plot_type)
        lines = list(self._current_note_lines) if kind else []
        if kind:
            from kabal.ui.cycling_render import window_note_lines

            lines += ([self._matched_note] if getattr(self, "_matched_note", "") else []) + window_note_lines(getattr(self, "_window_text", ""), kind)
            if kind in ("profile", "dqdv"):
                lines += list(getattr(self, "_branch_notes", []))
                lines += list(getattr(self, "_empty_notes", {}).get(kind, []))
        refs = self._retention_refs if self.active_one_plot_type == "Retention" else []
        from kabal.ui.retention_reference import notes_html

        self._current_note_pane.object = "".join(
            f"<div class='kabal-current-note' style='font-size:12px; color:#5b5e64;'>{html.escape(line)}</div>" for line in lines
        ) + (f"<div class='kabal-retention-refs'>{notes_html(refs)}</div>" if refs else "")
        self._current_note_pane.visible = bool(lines or refs)

    def _update_exclusion_banner(self, excluded_names: list[str], no_data: list[str] | None = None) -> None:
        """Update exclusion banner warning when experiments are skipped (no mass for the display, or no data for the plot)."""
        parts = []
        if excluded_names:
            names_str = ", ".join(f"<b>{name}</b>" for name in excluded_names)
            parts.append(f"⚠️ <b>Excluded from {self.capacity_mode} display:</b> {names_str}.")
        if no_data:
            what = "EIS" if self.active_one_plot_type in EIS_ONE_PLOT_TYPES else "cycling"
            parts.append(
                f"ℹ️ <b>No {what} data, not plotted:</b> " + ", ".join(f"<b>{name}</b>" for name in no_data) + "."
            )
        if not parts:
            self._exclusion_banner.visible = False
            return
        self._exclusion_banner.object = (
            "<div style='background:#fffbeb; border:1px solid #fde68a; border-radius:6px; padding:8px 12px; color:#92400e; font-size:0.85rem;'>"
            + "<br>".join(parts)
            + "</div>"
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
            str(exp["effective_reference_electrode"]).strip()
            for eid in self.selected_experiment_ids
            if (exp := self.catalog.get_experiment(eid)) and exp.get("effective_reference_electrode")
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
            self.show_dqdv_peaks, self.show_ce, self.show_incomplete_cycles, self.show_earlier_cycles, self.connect_steps, self.current_format, self.ce_autoscale, self.ce_range_min, self.ce_range_max,
            self.retention_ref_cycle, self.retention_skip_partial, self.retention_basis, self.figure_shape, self.layout_mode, pscale.get_scale(),
            tuple(sorted(experiment_references(self.catalog, self.selected_experiment_ids).items())),
            self._potential_window(), self.potential_window_scale, self.pick_cycle_spec, host_branches(self),
        )  # fmt: skip

    def _cached_figure(self, kind: str, build: Any) -> Any:
        """The figure of ``kind`` for the current context from the figure cache, built by ``build`` on the first request."""
        return figure_cache.cached(kind, self._fig_ctx, build)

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

    def _count_filtered_spectra(self, flt: SpectrumFilter) -> int | None:
        """How many spectra of the compared experiments ``flt`` keeps (None: no experiment has spectra)."""
        if not self.catalog:
            return None
        total, any_spectra = 0, False
        for eid in self.selected_experiment_ids:
            exp_meta = self.catalog.get_experiment(eid)
            specs = self.catalog.get_experiment_eis_spectra(eid)
            if not exp_meta or not specs:
                continue
            any_spectra = True
            total += len(filter_spectra(specs, experiment_eis_labels(self.catalog, exp_meta, specs), flt))
        return total if any_spectra else None

    def _set_eis_filter(self, flt: SpectrumFilter) -> None:
        """The spectra filter of the side panel changed: redraw the EIS plot."""
        self.eis_filter = flt
        self._spectra_filter.sync_from_host()
        run_busy(lambda: self._render_one_plot(), label="Filtering spectra…")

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

            kept = filter_spectra(specs, derived_labels, self.eis_filter)
            if selected_cycles is not None:
                filtered_specs = [
                    s for s in kept if (s.cycle in selected_cycles) or ((s.spectrum_index + 1) in selected_cycles)
                ]
                if not filtered_specs:
                    filtered_specs = kept[:1]
            else:
                filtered_specs = kept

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

                    eis_spectra_data.append(
                        {
                            "points_df": df_pts,
                            "label": label,
                            "color": color,
                            "area_cm2": area,
                            "area_confirmed": area_conf,
                            "show_legend": True,
                            "step_str": step_str,
                            "spectrum_index": disp_idx,
                            "time_s": spectrum_start_times.get(s.spectrum_id, s.time_s),
                            "spectrum_id": s.spectrum_id,
                        }
                    )
        # 2026-12-02: with the DRT card's "Exclude KK-flagged points" on, the excluded points are drawn hollow
        drt = getattr(self, "_drt_cmp", None)
        masks = drt.excluded_masks([it["spectrum_id"] for it in eis_spectra_data]) if drt is not None else {}
        for it in eis_spectra_data:
            mask = masks.get(it["spectrum_id"])
            if mask is not None and len(mask) == len(it["points_df"]):
                it["flag_mask"] = mask
        return eis_spectra_data

    def _on_kk_exclusion_changed(self) -> None:
        """The DRT card's KK exclusion changed: the One-plot Nyquist / Bode redraw their hollow (excluded) points."""
        if self.layout_mode == "One plot" and self.active_one_plot_type in ("Nyquist", "Bode"):
            self._render_one_plot()

    def _render_one_plot(self) -> None:
        """Render the selected plot on the potential scale of this plot (its chip), else the project default."""
        with pscale.override(self.plot_scale):
            self._render_one_plot_impl()

    def _sync_scale_chip(self, *_events: Any) -> None:
        """The chip next to the axis title: shown when the plot has a potential axis, names the scale it is on, flips it on click."""
        fig = self._one_plot_pane.object
        label = ""
        if fig is not None:
            layout = getattr(fig, "layout", None)
            for axis in (getattr(layout, "yaxis", None), getattr(layout, "xaxis", None)):
                text = getattr(getattr(axis, "title", None), "text", None) or ""
                m = re.search(r"\(V vs ([^)]+)\)", text)
                if m:
                    label = m.group(1)
                    break
        self._scale_chip.visible = bool(label)
        if label:
            overridden = self.plot_scale is not None
            self._scale_chip.name = f"V vs {label} ⇄"
            self._scale_chip.description = (
                "Potential scale of this plot: click to switch between against the reference electrode and against Li+/Li. "
                + ("This plot overrides the project default." if overridden else "Following the project default.")
            )
            self._scale_chip.button_type = "primary" if overridden else "default"

    def _on_scale_chip(self, _event: Any) -> None:
        """Flip this plot's scale (against the reference <-> against Li+/Li) and draw it again."""
        current = self.plot_scale or pscale.get_default()
        self.plot_scales[self.active_one_plot_type] = pscale.SCALE_REFERENCE if current == pscale.SCALE_LI else pscale.SCALE_LI
        run_busy(self._render_one_plot, label="Changing the potential scale…")

    def _render_one_plot_impl(self) -> None:
        """Render selected plot in large One-plot mode respecting figure shape and aspect ratio."""
        if self.active_one_plot_type in XRD_PLOT_TYPES or self.active_one_plot_type in XPS_PLOT_TYPES:
            self._exclusion_banner.visible = False
            self._unconfirmed_mass_summary.visible = False
            self._current_note_pane.visible = False
            out = self._xps.figure() if self.active_one_plot_type in XPS_PLOT_TYPES else self._xrd.figure()
            _safe_execute(lambda: setattr(self._one_plot_pane, "object", out.figure))
            return
        (
            comp_info,
            profile_traces,
            dqdv_traces,
            eff_summaries,
            excluded,
        ) = self._prepare_experiment_data()

        self._update_exclusion_banner(excluded, self._without_data())
        self._update_unconfirmed_mass_summary()
        self._update_current_note()
        ref_el = self._get_common_reference_electrode()

        exp_key = ",".join(sorted(self.selected_experiment_ids))
        cycle_key = f"{self.cycle_mode}:{self.current_single_cycle}:{self.pick_cycle_spec}"
        uirevision = f"{exp_key}|{cycle_key}|{self.direction_mode}|{self.capacity_mode}"
        cycle_lbl = (
            str(self.current_single_cycle)
            if self.cycle_mode == "One"
            else (self.pick_cycle_spec if self.cycle_mode == "Pick..." else None)
        )

        self._fig_ctx = self._figure_context(ref_el, cycle_lbl, uirevision)
        if self.active_one_plot_type == "Profile":
            fig = self._cycling_figure(
                "profile", (comp_info, profile_traces, dqdv_traces, eff_summaries), "compare-one-build_profile_figure",
                ref_el=ref_el, cycle_lbl=cycle_lbl, uirevision=uirevision, is_dashboard=False,
            )  # fmt: skip
        elif self.active_one_plot_type == "dQ/dV":
            fig = self._cycling_figure(
                "dqdv", (comp_info, profile_traces, dqdv_traces, eff_summaries), "compare-one-build_dqdv_figure",
                ref_el=ref_el, cycle_lbl=cycle_lbl, uirevision=uirevision, is_dashboard=False,
            )  # fmt: skip
        elif self.active_one_plot_type == "Capacity & CE":
            fig = self._cycling_figure(
                "capacity_ce", (comp_info, profile_traces, dqdv_traces, eff_summaries), "compare-one-build_efficiency_figure-capacity_ce",
                ref_el=ref_el, cycle_lbl=cycle_lbl, uirevision=uirevision, is_dashboard=False,
            )  # fmt: skip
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
                    template="simple_white",
                    xaxis={"visible": False},
                    yaxis={"visible": False},
                    annotations=[{"text": msg, "showarrow": False, "font": {"size": 15, "color": "#5b5e64"}}],
                )
        else:  # Retention
            fig = self._cycling_figure(
                "retention", (comp_info, profile_traces, dqdv_traces, eff_summaries), "compare-one-build_efficiency_figure-retention",
                ref_el=ref_el, cycle_lbl=cycle_lbl, uirevision=uirevision, is_dashboard=False,
            )  # fmt: skip

        def _apply_one_pane() -> None:
            self._one_plot_pane.object = fig
            if self.series_editor.drawer.is_open:
                self.series_editor.refresh()  # the rows follow the series of the plot now shown

        _safe_execute(_apply_one_pane)

