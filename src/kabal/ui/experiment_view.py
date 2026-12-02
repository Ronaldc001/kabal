"""Experiment mode view for Kabal UI.

Per Phase 8b specifications:
- EXPERIMENT mode:
  1. Summary card on top:
     - batch · cell, notebook ID, start date, C-rate, active mass, area, first discharge capacity
     - 'Edit experiment info' button opening the right slide-over side sheet
  2. Single shared control bar below summary card:
     - Cycle selector: All / One with ‹ › steppers / Pick…
     - Units selector: mAh, mAh/g, mAh/cm²
     - Action buttons: Create figure, View cycle table, Add to comparison
  3. 3-plot grid together:
     - Profile (voltage vs capacity)
     - dQ/dV (differential capacity)
     - Capacity & Coulombic Efficiency
     - Adapts automatically: 3 columns when they fit, otherwise 2 + 1
     - Each plot has an 'Expand' button to expand to full size with a 'Back to 3 plots' restore button
  4. Live updates when metadata is edited in the side sheet.
  5. Strictly adheres to Rule 14: never state numerical results unless computed from data.
"""

from __future__ import annotations

import html
import logging
import os
import re
from collections.abc import Callable
from typing import Any, ClassVar

import numpy as np
import pandas as pd
import panel as pn
import param

from kabal.core.analysis.dqdv import (
    DEFAULT_DELTA_V_MV,
    DEFAULT_SAVGOL_ORDER,
    DEFAULT_SMOOTHING_WINDOW_MV,
    prepare_dqdv_series,
)
from kabal.core.analysis.efficiency import compute_cycle_summary_cached
from kabal.core.analysis.eis_select import (
    DEFAULT_WINDOW_TOL_V,
    SpectrumFilter,
    card_spectra,
    card_status_text,
    filter_spectra,
    select_from_filtered,
    workspace_init_from_card,
)
from kabal.core.analysis.memo import frame_fingerprint, meta_fingerprint
from kabal.core.analysis.potential_window import window_of
from kabal.core.analysis.profiles import (
    get_default_cycle_selection,
    parse_cycle_spec,
    prepare_profile_series,
)
from kabal.core.analysis.rate import (
    NO_CAPACITY_NOTE,
    RateSelection,
    current_note,
    excluded_summary_cycles,
    format_current,
    longest_step,
    rate_summary,
    relabel_steps,
    resolve_one_c,
    selection_cycles,
    step_options,
    steps_to_blocks,
)
from kabal.core.formatting import format_sig_figs
from kabal.core.formulation import MASS_MISMATCH_TOL
from kabal.core.linking import extract_filename_metadata
from kabal.core.model import EISSpectrum
from kabal.core.plotspec import EIS_KINDS, POTENTIAL_KINDS, XRD_KINDS, PlotSpec
from kabal.core.techniques import is_cycling
from kabal.storage.catalog import CatalogManager
from kabal.storage.eis_analysis import EISAnalysisService
from kabal.ui import figure_cache, spec_capture
from kabal.ui import potential_scale as pscale
from kabal.ui.add_to_dashboard import DashboardHooks, EditHooks, StarButton
from kabal.ui.app_style import StyledPlotly
from kabal.ui.banners import RequirementsBanner
from kabal.ui.branch_look import host_branches, init_host_branches
from kabal.ui.busy import _safe_execute, get_busy_controller, run_busy
from kabal.ui.catalog_sidebar import format_experiment_row_label
from kabal.ui.cycling_render import apply_rate_selection, rate_steps_for
from kabal.ui.dqdv_settings import DqdvFields, DqdvSettings
from kabal.ui.drawer import Drawer
from kabal.ui.drt_card import DRTCard
from kabal.ui.eis_analysis_plots import build_kk_figure
from kabal.ui.eis_labels import absolute_spectrum_start_times, experiment_eis_labels
from kabal.ui.eis_prefs import load_marker_prefs
from kabal.ui.eis_workspace import EISWorkspace
from kabal.ui.empty_state import empty_state_html
from kabal.ui.expanded_panel import CyclingControls, ExpandedChrome, units_of
from kabal.ui.kk_panel import KKOptionsPanel, c0_evidence_text, kk_summary_html
from kabal.ui.lazy_part import LazyPart
from kabal.ui.plot_probe import PROBE_STYLES, PlotSizeProbe, size_probe_for
from kabal.ui.plot_style import (
    build_bode_figure,
    build_dqdv_figure,
    build_efficiency_figure,
    build_nyquist_figure,
    build_profile_figure,
    build_rate_summary_figure,
    cycle_colors_by_step,
)
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.rate_controls import CurrentControls, group_label, view_state_defaults
from kabal.ui.style import ANALYZE_CSS, CARD_CONTAINER, CARD_HEIGHT_PX, LINK_BUTTON_CSS
from kabal.ui.visibility import hide_with_visible
from kabal.ui.xps_section import XpsSection
from kabal.ui.xrd_experiment import XrdSection
from kabal.ui.xrd_view import XrdContext

#: shown next to a utilization above 100 % (informative, not an error)
UTIL_ABOVE_NOTE = (
    "Above theoretical: possible extra capacity from electrolyte decomposition (SE + carbon), or check the mass basis"
)

logger = logging.getLogger(__name__)

SKELETON_CSS = """
@keyframes kabalPulse {
    0% { transform: scale(0.96); opacity: 0.6; }
    50% { transform: scale(1.04); opacity: 1.0; }
    100% { transform: scale(0.96); opacity: 0.6; }
}
@keyframes kabalProgressiveMsg {
    0% { opacity: 0; }
    60% { opacity: 0; }
    100% { opacity: 1; }
}
"""


def create_plot_skeleton(label: str, height: int | None = None) -> pn.pane.HTML:
    """Build a pulsing skeleton loading placeholder with progressive message."""
    h_style = f"height:{height}px;" if height else "height:100%; min-height:160px;"
    html_content = f"""
    <div style="display:flex; flex-direction:column; align-items:center; justify-content:center; {h_style} width:100%; background:#f8fafc; border-radius:6px; border:1px dashed #cbd5e1; padding:20px; box-sizing:border-box;">
        <div style="width:44px; height:44px; border-radius:50%; background:linear-gradient(135deg, #cbd5e1, #e2e8f0, #94a3b8); animation:kabalPulse 1.4s infinite ease-in-out; margin-bottom:12px;"></div>
        <div style="font-weight:600; color:#1f3a5f; font-size:0.9rem; margin-bottom:6px;">{label}</div>
        <div style="font-size:0.8rem; color:#64748b; animation:kabalProgressiveMsg 2s forwards;">Processing timeseries...</div>
    </div>
    """
    return pn.pane.HTML(
        html_content,
        sizing_mode="stretch_both",
        styles={"width": "100%", "height": "100%"},
        visible=False,
        stylesheets=[SKELETON_CSS],
    )


FULLSCREEN_OVERLAY_CSS = """
:host(:not([style*="display: none"])), .kabal-fullscreen-overlay:not([style*="display: none"]) {
  position: fixed !important;
  top: 0 !important;
  left: 0 !important;
  width: 100vw !important;
  height: 100vh !important;
  z-index: 10000 !important;
  background: #ffffff !important;
  box-sizing: border-box !important;
  padding: 20px !important;
  margin: 0 !important;
  overflow: hidden !important;
  display: flex !important;
  flex-direction: row !important;
  gap: 20px !important;
}

:host([style*="display: none"]), .kabal-fullscreen-overlay[style*="display: none"] {
  display: none !important;
  pointer-events: none !important;
  position: absolute !important;
  width: 0 !important;
  height: 0 !important;
  z-index: -100 !important;
}
"""


EXPANDED_PLOT_AREA_CSS = """
:host, :host(.kabal-expanded-plot-area), .kabal-expanded-plot-area {
  flex: 1 1 auto !important;
  width: calc(100vw - 360px) !important;
  height: 100% !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
}
"""

EXPANDED_PLOT_WRAPPER_CSS = """
:host, :host(.kabal-expanded-plot-wrapper), .kabal-expanded-plot-wrapper {
  aspect-ratio: 4 / 3 !important;
  width: min(calc(100vw - 360px), calc((100vh - 40px) * 4 / 3)) !important;
  height: min(calc(100vh - 40px), calc((100vw - 360px) * 3 / 4)) !important;
  max-width: 100% !important;
  max-height: 100% !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  box-sizing: border-box !important;
  margin: auto !important;
}
"""

EXP_PLOTS_REGION_CSS = """
:host, :host(.kabal-plots-region), .kabal-plots-region {
  flex: 1 1 auto !important;
  min-width: 0 !important;
  max-width: 100% !important;
  container-type: size;
  container-name: kabal-region;
  min-height: 0 !important;
  height: 100% !important;
  max-height: 100% !important;
  overflow-y: auto !important;
  overflow-x: hidden !important;
  width: 100% !important;
  display: flex !important;
  flex-direction: column !important;
  box-sizing: border-box !important;
}
"""

EXP_MAIN_CONTAINER_CSS = """
:host, :host(.kabal-exp-main-container), .kabal-exp-main-container {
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

EXP_GRID_ROW_CSS = """
:host, :host(.kabal-exp-grid-row), .kabal-exp-grid-row {
  flex-direction: row !important;
  flex-shrink: 0 !important;
  gap: 14px !important;
  width: 100% !important;
  height: auto !important;
  min-height: 0 !important;
  overflow: visible !important;
  box-sizing: border-box !important;
}
/* a hidden row / card (visible=False) must stay hidden: display is forced only while it is shown */
:host(:not(.kabal-hidden)) {
  display: flex !important;
}
"""

EXP_PLOT_CARD_CSS = f"""
:host, :host(.kabal-plot-card), .kabal-plot-card {{
  flex: 1 1 0 !important;
  flex-shrink: 0 !important;
  width: calc(50% - 7px) !important;
  min-width: 0 !important;
  height: {CARD_HEIGHT_PX}px !important;
  min-height: {CARD_HEIGHT_PX}px !important;
  max-height: {CARD_HEIGHT_PX}px !important;
  container-type: inline-size !important;
  container-name: {CARD_CONTAINER} !important;
  flex-direction: column !important;
  background: #ffffff !important;
  border: 1px solid #e3e1dc !important;
  border-radius: 12px !important;
  padding: 8px 12px 10px 12px !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
}}
:host(:not(.kabal-hidden)) {{
  display: flex !important;
}}
"""

#: The plot area of an analysis card: no fixed aspect ratio, it takes all the height the header and the footer leave (flex: 1).
CARD_PLOT_WRAPPER_CSS = """
:host, :host(.kabal-plot-wrapper), .kabal-plot-wrapper {
  position: relative !important;
  flex: 1 1 0 !important;
  min-height: 0 !important;
  width: 100% !important;
  max-width: 100% !important;
  height: auto !important;
  max-height: none !important;
  margin: 0 !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
}
:host > *, .kabal-plot-wrapper > * {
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

#: The EIS card is half of its row (the right half is reserved for the cyclic voltammetry card): it must not stretch.
EIS_CARD_HALF_CSS = """
:host, :host(.kabal-eis-card), .kabal-eis-card {
  flex: 0 0 calc(50% - 7px) !important;
  width: calc(50% - 7px) !important;
  max-width: calc(50% - 7px) !important;
}
"""

EXP_PLOT_WRAPPER_CSS = """
:host, :host(.kabal-plot-wrapper), .kabal-plot-wrapper {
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
:host > *, .kabal-plot-wrapper > * {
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

EIS_PLOT_WRAPPER_CSS = """
:host, :host(.kabal-eis-wrapper), .kabal-eis-wrapper {
  position: relative !important;
  aspect-ratio: 1 / 1 !important;
  /* square plots: min(available width, available height); 100cqh = visible height of the plots region */
  width: max(280px, min(100%, calc(100cqh - 24px))) !important;
  max-width: 100% !important;
  height: auto !important;
  max-height: none !important;
  flex-shrink: 0 !important;
  margin: 0 auto !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
}
:host > *, .kabal-eis-wrapper > * {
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


#: Titles of the four cycling cards, by plot key (the expanded view repeats them).
_CARD_TITLES = {
    "profiles": "Voltage profile",
    "dqdv": "dQ/dV",
    "efficiency": "Capacity & efficiency",
    "retention": "Retention",  # the reference cycle of the experiment is named in the footer (2026-11-17)
    "rate": "Rate capability",
}


class ExpandBridge(pn.reactive.ReactiveHTML):
    """Client-side JS bridge to capture Esc key and trigger Python collapse action."""

    active = param.Boolean(default=False)
    close_trigger = param.Integer(default=0)

    _template = """
    <div id="kabal-expand-bridge" style="display:none;">
        <button id="esc_btn" style="display:none;" onclick="${_on_esc_click}"></button>
    </div>
    """

    _scripts: ClassVar[dict[str, str]] = {
        "active": """
            if (state.onKeyDown) {
                window.removeEventListener('keydown', state.onKeyDown);
                state.onKeyDown = null;
            }
            if (data.active) {
                state.onKeyDown = function(e) {
                    if (e.defaultPrevented) { return; }  // an Esc already used (it closed a drawer over this view)
                    if (e.key === 'Escape' || e.keyCode === 27) {
                        e.preventDefault();
                        e.stopPropagation();
                        if (esc_btn) {
                            esc_btn.click();
                        }
                        data.close_trigger = (data.close_trigger || 0) + 1;
                    }
                };
                window.addEventListener('keydown', state.onKeyDown);
            }
        """,
        "render": """
            if (state.onKeyDown) {
                window.removeEventListener('keydown', state.onKeyDown);
                state.onKeyDown = null;
            }
            if (data.active) {
                state.onKeyDown = function(e) {
                    if (e.defaultPrevented) { return; }  // an Esc already used (it closed a drawer over this view)
                    if (e.key === 'Escape' || e.keyCode === 27) {
                        e.preventDefault();
                        e.stopPropagation();
                        if (esc_btn) {
                            esc_btn.click();
                        }
                        data.close_trigger = (data.close_trigger || 0) + 1;
                    }
                };
                window.addEventListener('keydown', state.onKeyDown);
            }
        """,
    }

    def _on_esc_click(self, event: Any) -> None:
        self.close_trigger += 1


#: Build the XRD / XPS cards only when an experiment with that technique is first shown (user's request of 2026-11-18). OFF: a card
#: built at that moment, while the browser is already showing the page, was flaky in the real app (the card stayed hidden or blank
#: and the Analyze click did nothing in about half of the visual runs of test_visual_xrd / test_visual_xps), for a gain of about
#: 0.3 s at start-up. The machinery (``LazyPart``, ``.built`` guards) stays; the flag builds both cards at start-up as before.
LAZY_CARDS = False


class ExperimentView:
    """Experiment mode view component coordinating summary card, shared controls, and 3-plot grid."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_edit_experiment_requested: Callable[[], None] | None = None,
        on_view_cycle_table_requested: Callable[[pd.DataFrame, str, str | None], None]
        | Callable[[pd.DataFrame, str], None]
        | None = None,
        on_add_to_comparison: Callable[[str], None] | None = None,
        on_create_figure_requested: Callable[[], None] | None = None,
        on_view_settings_changed: Callable[[], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.on_edit_experiment_requested = on_edit_experiment_requested
        self.on_view_cycle_table_requested = on_view_cycle_table_requested
        self.on_add_to_comparison = on_add_to_comparison
        self.on_create_figure_requested = on_create_figure_requested
        self.on_view_settings_changed = on_view_settings_changed

        #: Set by the app: opens the "Add to dashboard" dialog and finds the dashboards holding a recipe (Phase 10).
        self.dashboard_hooks: DashboardHooks | None = None
        #: Set by the app while a dashboard panel is edited: the expanded view then offers Update panel / Cancel.
        self.edit_hooks: EditHooks | None = None
        #: Set by the app: toast, Library refresh and scan deletion for the XRD card / workspace (Phase 11b).
        self.xrd_notify: Callable[[str, str], None] = lambda _level, _msg: None
        self.xrd_library_changed: Callable[[], None] = lambda: None
        #: Set by the app: a CIF / peak list was added to or removed from the library here (Compare reloads its list)
        self.xrd_references_changed: Callable[[], None] = lambda: None
        self.xrd_scan_deleted: Callable[[str], None] = lambda _sid: None
        self._xrd_service: Any = None
        self._star_buttons: list[StarButton] = []
        self._card_active_lines: dict[str, pn.pane.HTML] = {}  # plot key -> the muted "Active: ..." line under the card's plot
        #: plot key -> the muted "Current: 2 µA · C/150" line under the card's plot (profiles, dQ/dV, capacity, retention; never in the plot)
        self._card_current_lines: dict[str, pn.pane.HTML] = {}
        self._current_note_text: str = ""
        #: per card kind ("profile", "dqdv"): the potential scale this card overrides the project default with (its chip)
        self.plot_scales: dict[str, str] = {}
        self._scale_chips: dict[str, pn.widgets.Button] = {}
        self.active_experiment_id: str | None = None
        self._shown_key: tuple[Any, ...] | None = None
        #: A sample-only XRD entry shown instead of an experiment (no electrochemistry): its scan id
        self.active_sample_scan_id: str | None = None
        #: A sample XPS entry (an acquisition without an experiment) shown instead of an experiment (Phase 14a): its acquisition id
        self.active_sample_xps_id: str | None = None
        self.capacity_mode: str = "nominal"  # "nominal", "specific", "areal"
        self.cycle_mode: str = "All"  # "All", "One", "Pick..."
        self.direction_mode: str = "Both"  # "Charge", "Discharge", "Both"
        self.current_single_cycle: int = 1
        self.pick_cycle_spec: str = ""
        init_host_branches(self)  # round 1123b: "Same for both" | "Separate" (Charge / Discharge picks) of the profile and dQ/dV cards
        self._branch_notes: list[str] = []
        self._empty_notes: dict[str, list[str]] = {}  # 1123c: per kind, the branches asked for that draw nothing
        self.max_available_cycle: int = 1
        self.available_cycles: list[int] = []
        self.expanded_plot_key: str | None = None  # None = 3-plot grid, "profiles", "dqdv", "efficiency", "eis"
        # Phase 12b: the Current section (ui/rate_controls.py) and the rate steps of the open experiment
        view_state_defaults(self)
        self._rate_steps: list[Any] = []
        #: Phase 12e: retention on the Rate capability card (``core.analysis.rate.RETENTION_MODES``)
        self.rate_retention_mode: str = "first_step"
        #: a rate series: the Cycles control (First / Last / One / Pick…) works within each step, the stepper counts cycles in a step
        self.cycles_within_steps: bool = False

        # EIS State
        self.eis_spectra: list[EISSpectrum] = []
        self.eis_tab: str = "Nyquist"  # last tab of the EIS workspace: "Nyquist", "Bode", "KK", "DRT"
        self.eis_spectrum_mode: str = "All"  # "All", "One", "Pick..."
        self.eis_current_single_idx: int = 1
        self.eis_pick_spec: str = ""
        # Phase 9b.3: workspace spectrum filter (saved per project); the compact card follows Cycles / Direction
        self.eis_filter: SpectrumFilter = SpectrumFilter()
        self._eis_follow_key: tuple | None = None  # Cycles / Direction state of the last EIS render
        self.eis_normalize_area: bool = False
        self.eis_freq_marker_mode: str = "None"  # "None", "Every decade", "Semicircle tops", "Custom"
        self.eis_freq_custom_list: str = "1 MHz, 100 kHz, 1 kHz, 1 Hz, 0.1 Hz"
        self.eis_freq_label_on: str = "First spectrum only"  # "First spectrum only", "All shown spectra"
        self.eis_max_z_re: float | None = None
        self.eis_equal_axes: bool = True
        self.eis_exclude_negative_z_re: bool = False
        self._eis_derived_labels: dict[str, str] = {}
        self.eis_freq_markers: str = "every decade"
        self.eis_show_markers: bool = True
        # Lin-KK / DRT (Phase 9b.1): service is created per catalog in _ensure_eis_service()
        self.eis_analysis: EISAnalysisService | None = None
        self._eis_analysis_catalog: CatalogManager | None = None
        self._kk_panel = KKOptionsPanel(on_change=self._on_kk_options_changed)
        self._kk_summary_pane = pn.pane.HTML(
            "", visible=False, margin=(0, 0, 6, 0), sizing_mode="stretch_width",
            styles={"font-size": "12px", "color": "#1c1d1f"},
        )  # fmt: skip
        self._load_eis_preferences()

        # Requirement banners for each plot
        self.profiles_banner = RequirementsBanner()
        self.dqdv_banner = RequirementsBanner()
        self.efficiency_banner = RequirementsBanner()
        self.show_grid: bool = False
        self.show_dqdv_peaks: bool = False
        self.dqdv_peak_prominence: float = 0.05
        self.dqdv_max_peaks: int = 3
        # Capacity & CE and Retention options (the same as Compare's; the defaults are what the cards always drew)
        self.show_ce: bool = True
        self.ce_autoscale: bool = False
        self.ce_range_min: float = 80.0
        self.ce_range_max: float = 102.0
        self.show_incomplete_cycles: bool = False
        self.connect_steps: bool = False  # "Connect across steps": a capacity / retention line is cut at every current step unless on
        self.show_all_cycles: bool = False  # 2026-12-01: Cycles = All draws every cycle (else at most 20)
        self._cycle_caps: dict[str, tuple[int, int]] = {}
        self._cycle_totals: dict[str, int] = {}
        self.show_earlier_cycles: bool = False  # the grey ✕ of the cycles hidden by "Treat cycle N as cycle 1" (off by default)
        self.current_format: str = "auto"  # how a current is written in the labels (core.analysis.rate.CURRENT_FORMATS)
        #: 0 = the experiment's own reference cycle (stored, or the "first full cycle" suggestion; ``ui/retention_reference``)
        self.retention_ref_cycle: int = 0
        self.retention_skip_partial: bool = True  # "Skip partial first cycle" (2026-11-17)
        self.retention_basis: str = "discharge"
        #: the reference the retention card was drawn against (its footer, and the ✓ Confirm of a suggestion)
        self.retention_ref: Any = None
        # the project's dQ/dV settings (one value per project, shared with Compare and the Properties panel)
        self.delta_v_mv: float = DEFAULT_DELTA_V_MV
        self.smoothing_window_mv: float = DEFAULT_SMOOTHING_WINDOW_MV
        self.savgol_order: int = DEFAULT_SAVGOL_ORDER
        self.dqdv_settings = DqdvSettings()  # replaced by the app's shared one (use_dqdv_settings)
        self._updating_view_controls: bool = False

        self._expand_bridge = ExpandBridge()
        self._expand_bridge.param.watch(self._on_expand_close_event, "close_trigger")

        # Missing mass placeholders (same-size placeholder in the plot area)
        self._profiles_missing_mass = self._create_missing_mass_placeholder()
        self._dqdv_missing_mass = self._create_missing_mass_placeholder()
        self._efficiency_missing_mass = self._create_missing_mass_placeholder()
        self._retention_missing_mass = self._create_missing_mass_placeholder()
        self._expanded_missing_mass = self._create_missing_mass_placeholder()
        self._rate_missing_mass = self._create_missing_mass_placeholder()

        # Plot panes (Stretch both to fill 4:3 card wrapper without max-width restriction)
        # margin=0 on every plot pane: Panel sizes a figure from its element (clientWidth/Height) but the plot container is
        # `calc(100% - margin)`; with the default margin a resize Panel ran after the app's refit left the figure 20 x 10 px larger
        # than its container (see the Compare pane)
        self._profiles_pane = StyledPlotly(
            style_group="experiment", style_kind="profile", style_label="Voltage profile",
            sizing_mode="stretch_both",
            margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._dqdv_pane = StyledPlotly(
            style_group="experiment", style_kind="dqdv", style_label="dQ/dV",
            sizing_mode="stretch_both",
            margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._efficiency_pane = StyledPlotly(
            style_group="experiment", style_kind="capacity_ce", style_label="Capacity & CE",
            sizing_mode="stretch_both",
            margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._retention_pane = StyledPlotly(
            style_group="experiment", style_kind="retention", style_label="Retention",
            sizing_mode="stretch_both",
            margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._rate_pane = StyledPlotly(
            style_group="experiment", style_kind="rate_summary", style_label="Rate capability",
            sizing_mode="stretch_both",
            margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._rate_table = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-rate-steps-table"])
        self._eis_pane = StyledPlotly(
            style_group="experiment", style_kind="nyquist", style_label="Nyquist",
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
            margin=0,
        )

        # Loading skeleton panes
        self._profiles_loading = create_plot_skeleton("Computing voltage profiles…")
        self._dqdv_loading = create_plot_skeleton("Computing dQ/dV…")
        self._efficiency_loading = create_plot_skeleton("Computing cycle summary & CE…")
        self._retention_loading = create_plot_skeleton("Computing retention…")
        self._rate_loading = create_plot_skeleton("Computing rate summary…")
        self._eis_loading = create_plot_skeleton("Computing EIS spectra…")
        self._eis_placeholder = False  # the skeleton stands in for the Nyquist plot: its probe sizes are not the plot's
        self._eis_defer_token = 0  # identifies the open whose EIS card is still to be rendered after the cycling plots

        self._init_eis_widgets()

        # Expanded view pane and title
        self._expanded_plot_pane = StyledPlotly(
            style_group="experiment", kind_fn=self._expanded_style_kind, style_label="Expanded plot",
            sizing_mode="stretch_both",
            margin=0,
            styles={"width": "100%", "height": "100%"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        #: size probes of the plot cards and of the Analyze view (the automatic tick count follows the measured plot area)
        self._size_probes: dict[str, PlotSizeProbe] = {}
        self._size_probes["expanded"] = size_probe_for(self._expanded_plot_pane, "kabal-expanded-plot-wrapper")
        self._expanded_title_pane = pn.pane.HTML("<h3>Expanded Plot</h3>")
        self._expanded_current_note = pn.pane.HTML(
            "", margin=(2, 0, 0, 0), visible=False, css_classes=["kabal-expanded-current-line"], styles={"flex": "0 0 auto"}
        )

        # Container elements
        self._summary_card_pane = pn.Column(
            sizing_mode="stretch_width",
            visible=False,
            margin=(0, 0, 16, 0),
            css_classes=["kabal-exp-summary-card", "kabal-card"],
            styles={
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "16px",
                "padding": "20px 24px",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "min-height": "160px",
                "height": "auto",
                "overflow": "visible",
            },
        )
        self._control_bar_pane = pn.Row(
            sizing_mode="stretch_width",
            visible=False,
            margin=(0, 28, 8, 28),
            css_classes=["kabal-exp-controls-bar"],
            styles={
                "flex": "0 0 auto",
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "14px",
                "padding": "10px 18px",
                "align-items": "center",
                "flex-wrap": "wrap",
                "min-width": "0",
                "row-gap": "8px",
                "column-gap": "14px",
                "box-sizing": "border-box",
                "width": "calc(100% - 56px)",
                "z-index": "10",
            },
        )
        profiles_card = self._build_plot_card(
            title="Voltage profile",
            plot_key="profiles",
            plot_pane=self._profiles_pane,
            missing_mass_pane=self._profiles_missing_mass,
            loading_pane=self._profiles_loading,
        )
        dqdv_card = self._build_plot_card(
            title="dQ/dV",
            plot_key="dqdv",
            plot_pane=self._dqdv_pane,
            missing_mass_pane=self._dqdv_missing_mass,
            loading_pane=self._dqdv_loading,
        )
        efficiency_card = self._build_plot_card(
            title="Capacity & efficiency",
            plot_key="efficiency",
            plot_pane=self._efficiency_pane,
            missing_mass_pane=self._efficiency_missing_mass,
            loading_pane=self._efficiency_loading,
        )
        retention_card = self._build_plot_card(
            title="Retention",
            plot_key="retention",
            plot_pane=self._retention_pane,
            missing_mass_pane=self._retention_missing_mass,
            loading_pane=self._retention_loading,
        )
        # Phase 12b: capacity vs rate (mean ± sd, retention vs the lowest rate, recovery / post-rate marked) and the step table
        rate_card = self._build_plot_card(
            title="Rate capability",
            plot_key="rate",
            plot_pane=self._rate_pane,
            missing_mass_pane=self._rate_missing_mass,
            loading_pane=self._rate_loading,
        )
        rate_card.css_classes = [*rate_card.css_classes, "kabal-rate-card"]
        self._rate_controls = self._build_rate_controls()
        self._rate_steps_card = pn.Column(
            pn.pane.HTML(
                "<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f;'>Rate steps</h2>", margin=(0, 0, 8, 0),
            ),
            self._rate_controls,
            self._rate_table,
            sizing_mode="stretch_width",
            css_classes=["kabal-plot-card", "kabal-rate-steps-card"],
            styles={
                "flex": "1 1 0", "width": "calc(50% - 7px)", "min-width": "0", "background": "#ffffff", "border": "1px solid #e3e1dc",
                "border-radius": "12px", "padding": "8px 12px 10px 12px", "box-sizing": "border-box", "overflow": "auto",
                "height": f"{CARD_HEIGHT_PX}px",
            },
        )  # fmt: skip
        self._eis_card = self._build_eis_card()
        self._drt_card = DRTCard(self)
        self._eis_ws = EISWorkspace(self)
        # The XRD and XPS cards are built the first time an experiment (or sample entry) that has the technique is shown, or the
        # card is otherwise needed (``ui/lazy_part.py``; 2026-11-18). Their grid rows start empty and take the card when it exists.
        self._xrd = LazyPart(
            lambda: XrdSection(
                XrdContext(
                    get_service=self._get_xrd_service, get_hooks=lambda: self.dashboard_hooks, notify=lambda lv, m: self.xrd_notify(lv, m),
                    library_changed=lambda: self.xrd_library_changed(), scan_deleted=self._on_xrd_scan_deleted,
                    references_changed=lambda: self.xrd_references_changed(),
                ),
                get_edit_hooks=lambda: self.edit_hooks, show_overlay=self._open_xrd_workspace, on_close=self.collapse_expanded_plot,
            ),
            has_data=self._experiment_has_xrd, on_build=self._xrd_built,
        )  # fmt: skip
        # XPS (Phase 14a): one card per experiment / sample entry, calibration stored with each acquisition. The edit drawer is mounted by
        # the page at start-up, so its shell exists now and the section fills it when it is built.
        #: the XPS samples ticked in the Library (the app sets it; "Apply this fit model to ticked samples")
        self.ticked_xps: Callable[[], list[str]] = list
        xps_shell_body = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-edit-form"])
        xps_shell = (Drawer("Edit XPS sample info", xps_shell_body, key="edit-xps"), xps_shell_body)
        self._xps = LazyPart(
            lambda: XpsSection(
                get_catalog=lambda: self.catalog, notify=lambda lv, m: self.xrd_notify(lv, m), library_changed=lambda: self.xrd_library_changed(),
                edit_shell=xps_shell, ticked=lambda: self.ticked_xps(),
            ),
            has_data=self._experiment_has_xps, on_build=self._xps_built, extra={"edit_drawer": xps_shell[0]},
        )  # fmt: skip
        if not LAZY_CARDS:
            self._xrd.real()
            self._xps.real()

        self._grid_row_top = pn.Row(
            profiles_card,
            dqdv_card,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={
                "flex-direction": "row",
                "gap": "14px",
                "width": "100%",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "overflow": "visible",
            },
            margin=0,
        )
        self._grid_row_bottom = pn.Row(
            efficiency_card,
            retention_card,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={
                "flex-direction": "row",
                "gap": "14px",
                "width": "100%",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "overflow": "visible",
            },
            margin=0,
        )
        self._grid_row_rate = pn.Row(
            rate_card,
            self._rate_steps_card,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row", "kabal-exp-grid-row-rate"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={
                "flex-direction": "row",
                "gap": "14px",
                "width": "100%",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "overflow": "visible",
            },
            margin=0,
            visible=False,
        )
        self._grid_row_eis = pn.Row(
            self._eis_card,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={
                "flex-direction": "row",
                "gap": "14px",
                "width": "100%",
                "min-width": "0",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "overflow": "visible",
            },
            margin=0,
            visible=False,
        )
        self._grid_row_xrd = pn.Row(
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row", "kabal-exp-grid-row-xrd"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={
                "flex-direction": "row",
                "gap": "14px",
                "width": "100%",
                "min-width": "0",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "overflow": "visible",
            },
            margin=0,
            visible=False,
        )
        self._grid_row_xps = pn.Row(
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row", "kabal-exp-grid-row-xps"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={
                "flex-direction": "row", "gap": "14px", "width": "100%", "min-width": "0", "box-sizing": "border-box",
                "flex": "0 0 auto", "flex-shrink": "0", "overflow": "visible", "max-height": "none",
            },
            margin=0,
            visible=False,
        )  # fmt: skip
        for _toggled in (
            self._grid_row_top,
            self._grid_row_bottom,
            self._grid_row_rate,
            self._grid_row_eis,
            self._grid_row_xrd,
            self._grid_row_xps,
            self._eis_card,
        ):
            hide_with_visible(_toggled)
        # a sample-only XRD entry (precursor, pristine, reference): the same card, alone in the Experiment area
        self._no_data_note = pn.pane.HTML(
            empty_state_html("bar-chart", "No data to plot yet", "This experiment has no data to plot yet.", height="320px"),
            visible=False,
            margin=0,
            css_classes=["kabal-no-data-note"],
        )
        self._sample_header = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-sample-header"])
        self._sample_pane = pn.Column(
            self._sample_header, sizing_mode="stretch_width", visible=False, margin=0, css_classes=["kabal-xrd-sample-pane"],
            styles={"gap": "12px", "padding-top": "8px", "flex-shrink": "0", "max-height": "none"},  # never capped: the XPS card grows (2026-11-21)
        )  # fmt: skip
        self._grid_flex = pn.Column(
            self._grid_row_top,
            self._grid_row_bottom,
            self._grid_row_rate,
            self._grid_row_eis,
            self._grid_row_xrd,
            self._grid_row_xps,
            self._no_data_note,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid"],
            styles={
                "flex-direction": "column",
                "gap": "14px",
                "width": "100%",
                "min-width": "0",
                "box-sizing": "border-box",
                "flex": "0 0 auto",
                "flex-shrink": "0",
                "overflow": "visible",
            },
            visible=False,
            margin=0,
        )
        self._actions_bar_pane = pn.Row(
            sizing_mode="stretch_width",
            visible=False,
            margin=0,
        )
        self._expanded_container = pn.Row(
            sizing_mode="stretch_both",
            visible=False,
            margin=(0, 0, 0, 0),
            css_classes=["kabal-expanded-container-hidden"],
            styles={
                "display": "none",
                "position": "static",
                "width": "0px",
                "height": "0px",
                "z-index": "-10000",
                "pointer-events": "none",
                "visibility": "hidden",
            },
        )

        # Empty state placeholder
        self._placeholder_pane = pn.pane.HTML(
            empty_state_html(
                "mouse-pointer", "Select an experiment in the Library",
                "Choose an experiment from the sidebar to view voltage profiles, dQ/dV, and cycling metrics.", height="360px",
            ),
            visible=True,
        )

        # Row (b): plots region (the ONLY scroll container of the main area)
        self._plots_region = pn.Column(
            self._placeholder_pane,
            self._summary_card_pane,
            self._sample_pane,
            self._grid_flex,
            self._expanded_container,
            sizing_mode="stretch_both",
            css_classes=["kabal-plots-region", "kabal-plots-scroll-container"],
            stylesheets=[EXP_PLOTS_REGION_CSS],
            styles={
                "flex": "1 1 auto",
                "min-height": "0",
                "overflow-y": "auto",
                "overflow-x": "hidden",
                "width": "100%",
                "display": "flex",
                "flex-direction": "column",
                "gap": "16px",
                "padding": "0 28px 24px 28px",
                "box-sizing": "border-box",
            },
        )

        # Main area: flex column with two rows:
        # (a) controls bar (flex: 0 0 auto, never scrolls)
        # (b) plots region (flex: 1 1 auto, min-height: 0, overflow-y: auto)
        self._main_container = pn.Column(
            self._control_bar_pane,
            self._plots_region,
            sizing_mode="stretch_both",
            css_classes=["kabal-exp-main-container"],
            stylesheets=[EXP_MAIN_CONTAINER_CSS],
            styles={
                "display": "flex",
                "flex-direction": "column",
                "height": "100%",
                "min-height": "0",
                "overflow": "hidden",
                "width": "100%",
                "box-sizing": "border-box",
                "padding": "20px 0 0 0",
                "gap": "16px",
            },
        )

        self._init_control_bar()
        self._init_actions_bar()
        self._init_expanded_container()
        self.dqdv_settings.subscribe(self.set_dqdv_values)

    def panel(self) -> pn.Column:
        """Return the top-level viewable component for Experiment mode."""
        return self._main_container

    def _on_expand_close_event(self, _event: Any) -> None:
        if self.expanded_plot_key is not None:
            self.collapse_expanded_plot()

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update the active catalog manager."""
        self.catalog = catalog
        self._load_eis_preferences()
        self.refresh()

    def _load_eis_preferences(self) -> None:
        """Frequency-marker preferences and the spectrum filter saved with the project (defaults without one).

        Called at construction and whenever the project is attached: the app builds the view first.
        """
        for attr, value in load_marker_prefs(self.catalog).items():
            setattr(self, attr, value)
        self.eis_filter = SpectrumFilter()
        if self.catalog:
            try:
                self.eis_filter = self._load_eis_filter()
            except Exception as e:  # noqa: BLE001
                logger.warning("Could not load the EIS spectrum filter: %s", e)
        ws = getattr(self, "_eis_ws", None)
        if ws is not None:  # the widgets were built from the previous state
            ws.sync_from_state()

    def set_active_experiment(self, exp_id: str | None, refresh: bool = True) -> None:
        """Set active experiment and re-render (``refresh=False``: the caller renders, e.g. after loading a plot spec)."""
        if exp_id != self.active_experiment_id:
            self.show_all_cycles = False  # 2026-12-01: each experiment opens with its default subset of cycles
        self.active_experiment_id = exp_id
        if exp_id:
            self._leave_sample_mode()
        self.current_single_cycle = 1
        if self.eis_analysis is not None:
            self.eis_analysis.invalidate()
        if refresh:
            self.refresh()

    # ------------------------------------------------------------------------------------------ dashboards (Phase 10)

    def to_plot_spec(self, kind: str, with_provenance: bool = True, source: str | None = None) -> PlotSpec:
        """The PlotSpec of one of the cycling cards, or of an EIS plot (``source``: ``"card"`` or ``"workspace"``; by default the
        workspace when it is open, else the compact card). Raises ``SpecCaptureError`` with a user message."""
        if kind in XRD_KINDS:
            spec = self._xrd.scan_view._star_spec(with_provenance)
        elif kind in EIS_KINDS:
            spec = spec_capture.experiment_eis_spec(
                self, kind, source or ("workspace" if self._ws_active() else "card"), with_provenance
            )
        else:
            with pscale.override(self.scale_for(kind)):
                spec = spec_capture.experiment_spec(self, kind, with_provenance)
        return spec_capture.with_view_colors(spec, "experiment")

    def scale_for(self, kind: str) -> str | None:
        """The potential scale the card of ``kind`` overrides the project default with (``None`` = the default)."""
        return self.plot_scales.get(kind)

    def apply_plot_spec(self, spec: PlotSpec) -> None:
        """Load a cycling spec into this view's state and controls (no rendering: call ``refresh`` afterwards)."""
        spec_capture.apply_experiment(self, spec)
        spec_capture.load_view_colors(spec, "experiment")
        if spec.kind in POTENTIAL_KINDS:
            self.plot_scales[spec.kind] = spec.potential_scale  # the panel brings its own scale

    # ------------------------------------------------------------------------------------------ dQ/dV settings (Phase 10.5b)

    def use_dqdv_settings(self, settings: DqdvSettings) -> None:
        """Share the app's project-wide dQ/dV settings (step, window, order) instead of a private copy."""
        self.dqdv_settings.unsubscribe(self.set_dqdv_values)
        self.dqdv_settings = settings
        settings.subscribe(self.set_dqdv_values)

    def set_dqdv_values(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """Show the settings in force: the state and every field that displays them (silently; nothing is rendered)."""
        self.delta_v_mv, self.smoothing_window_mv, self.savgol_order = (
            float(delta_v_mV),
            float(smoothing_window_mV),
            int(savgol_order),
        )
        for fields in (getattr(self, "_card_dqdv_fields", None), getattr(self, "_exp_dqdv_fields", None)):
            if fields is not None:
                fields.set_values(self.delta_v_mv, self.smoothing_window_mv, self.savgol_order)

    def _on_dqdv_fields_edit(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """The user changed ΔV, the window or the order on the card or in the expanded view: save, share, redraw."""
        changed = (delta_v_mV, smoothing_window_mV, savgol_order) != (
            self.delta_v_mv,
            self.smoothing_window_mv,
            self.savgol_order,
        )
        if not self.dqdv_settings.set(delta_v_mV, smoothing_window_mV, savgol_order) or not changed:
            return
        if self.on_view_settings_changed:
            self.on_view_settings_changed()
        run_busy(lambda: self._rerender_active_plots(), label="Updating dQ/dV…")

    def refresh_stars(self) -> None:
        """Update every ☆ / ★ of the plot cards."""
        for star in self._star_buttons:
            star.refresh()
        if self._xrd.built:
            self._xrd.refresh_stars()

    # ------------------------------------------------------------------------------------------ XRD (Phase 11b)

    def _get_xrd_service(self) -> Any:
        from kabal.storage.xrd_service import XrdService

        if self.catalog is None:
            return None
        if self._xrd_service is None or self._xrd_service.catalog is not self.catalog:
            self._xrd_service = XrdService(self.catalog)
        return self._xrd_service

    def _on_xrd_scan_deleted(self, scan_id: str) -> None:
        """A scan was deleted in the workspace: close it and show what is left."""
        self.xrd_scan_deleted(scan_id)
        self.collapse_expanded_quiet()
        if self.active_sample_scan_id == scan_id:
            self.active_sample_scan_id = None
        self.refresh()

    def _open_xrd_workspace(self, layout: Any) -> None:
        """Show the XRD workspace in the overlay (called by ``XrdSection.open_workspace``)."""

        def _apply() -> None:
            self.expanded_plot_key = "xrd"
            self._show_expanded_container([layout])

        _safe_execute(_apply)

    def _leave_sample_mode(self) -> None:
        if self.active_sample_xps_id is not None:
            self.active_sample_xps_id = None
            _safe_execute(self._place_xps_card)
        if self.active_sample_scan_id is None:
            return
        self.active_sample_scan_id = None
        _safe_execute(self._place_xrd_card)

    @property
    def in_sample_mode(self) -> bool:
        """A sample entry (XRD scan or XPS acquisition without an experiment) is shown instead of an experiment."""
        return bool((self.active_sample_scan_id or self.active_sample_xps_id) and not self.active_experiment_id)

    def _experiment_has_xrd(self, experiment_id: str | None) -> bool:
        """Whether an experiment has XRD scans (decides, without building the XRD card, if the card has to exist)."""
        svc = self._get_xrd_service()
        return bool(svc is not None and experiment_id and svc.store.list_scans(experiment_id=experiment_id))

    def _experiment_has_xps(self, experiment_id: str | None) -> bool:
        """Whether an experiment has XPS acquisitions (decides, without building the XPS card, if the card has to exist)."""
        from kabal.storage.xps import XpsStore

        return bool(self.catalog is not None and experiment_id and XpsStore(self.catalog).list_acquisitions(experiment_id=experiment_id))

    def _xrd_built(self, section: Any) -> None:
        """The XRD card now exists: it hides with its row like the other cards, and shows the edit box of a panel being edited."""
        hide_with_visible(section.card)
        if getattr(self, "_edit_box_html", None) is not None:
            section.chrome.show_edit_box(self._edit_box_html)

    def _xps_built(self, section: Any) -> None:
        hide_with_visible(section.card)

    def _place_xps_card(self) -> None:
        """The XPS card lives in the grid of an experiment, or alone in the sample pane of a sample entry."""
        if self.active_sample_xps_id:
            self._grid_row_xps.objects = []
            self._sample_pane.objects = [self._sample_header, self._xps.card]
            self._xps.set_card_width("full")
        elif self._xps.built:  # an unbuilt card has nothing to move; it takes its row when an experiment with XPS is shown
            if self._xps.card in self._sample_pane.objects:
                self._sample_pane.objects = [self._sample_header]
            self._grid_row_xps.objects = [self._xps.card]
            self._xps.set_card_width("half")

    def show_sample_xps(self, acq_id: str) -> None:
        """Show a sample XPS entry (an acquisition without an experiment): its card, alone in the Experiment area."""
        self.active_experiment_id = None
        if self.active_sample_scan_id is not None:
            self.active_sample_scan_id = None
            _safe_execute(self._place_xrd_card)
        self.active_sample_xps_id = acq_id
        self.refresh()

    def _refresh_sample_xps(self) -> None:
        acq_id = self.active_sample_xps_id
        store = self._xps.store
        acq = store.get(acq_id) if (store and acq_id) else None

        def _show() -> None:
            self._placeholder_pane.visible = acq is None
            self._summary_card_pane.visible = False
            self._control_bar_pane.visible = False
            self._grid_flex.visible = False
            self._actions_bar_pane.visible = False
            self._sample_pane.visible = acq is not None and not self.expanded_plot_key
            if acq is not None:
                self._place_xps_card()
                # the sample's values are chips in the card header (review of 2026-11-16): the page header only names the entry
                self._sample_header.object = (
                    f"<div style='font-size:20px; font-weight:700; color:#1c1d1f;'>{html.escape(acq.name)}</div>"
                    "<div style='font-size:13px; color:#5b5e64;'>XPS sample entry (no electrochemistry)</div>"
                )  # fmt: skip

        _safe_execute(_show)
        if acq is not None:
            self._xps.set_acquisition(acq.acq_id)

    def _place_xrd_card(self) -> None:
        """The XRD card lives in the grid of an experiment, or alone in the sample pane of a sample-only entry."""
        if self.active_sample_scan_id:
            self._grid_row_xrd.objects = []
            self._sample_pane.objects = [self._sample_header, self._xrd.card]
            self._xrd.set_card_width("full")
        elif self._xrd.built:  # an unbuilt card has nothing to move; it takes its row when an experiment with XRD is shown
            self._sample_pane.objects = [self._sample_header]
            self._grid_row_xrd.objects = [self._xrd.card]
            self._xrd.set_card_width("half")

    def edit_xrd_pattern(self, spec: PlotSpec) -> None:
        """Dashboard Edit of an XRD pattern panel (inside a busy task): the workspace opens with the panel's settings."""
        self._xrd.edit_pattern_spec(spec)

    def show_sample_scan(self, scan_id: str) -> None:
        """Show a sample-only XRD entry (a scan without an experiment): its card, and Expand for the workspace."""
        self.active_experiment_id = None
        if self.active_sample_xps_id is not None:
            self.active_sample_xps_id = None
            _safe_execute(self._place_xps_card)
        self.active_sample_scan_id = scan_id
        self.refresh()

    def _refresh_sample(self) -> None:
        scan_id = self.active_sample_scan_id
        svc = self._get_xrd_service()
        scan = svc.store.get_scan(scan_id) if (svc and scan_id) else None

        def _show() -> None:
            self._placeholder_pane.visible = scan is None
            self._summary_card_pane.visible = False
            self._control_bar_pane.visible = False
            self._grid_flex.visible = False
            self._actions_bar_pane.visible = False
            self._sample_pane.visible = scan is not None and not self.expanded_plot_key
            if scan is not None:
                self._place_xrd_card()
                bits = " · ".join(b for b in (scan.batch, scan.sample_name, scan.scan_type) if b)
                self._sample_header.object = (
                    f"<div style='font-size:20px; font-weight:700; color:#1c1d1f;'>{scan.name}</div>"
                    f"<div style='font-size:13px; color:#5b5e64;'>Sample-only entry (no electrochemistry){' · ' + bits if bits else ''} · {scan.scan_id}</div>"
                )  # fmt: skip

        _safe_execute(_show)
        if scan is not None:
            self._xrd.set_scan(scan.scan_id)

    def _view_key(self) -> tuple[Any, ...] | None:
        """What the shown view was built from: the experiment (or sample), the project's write count and the default potential scale.
        None when there is nothing to compare (no project, or a bare connection without a write count)."""
        rev = getattr(self.catalog, "revision", None) if self.catalog else None
        if rev is None:
            return None
        return (self.active_experiment_id, self.active_sample_scan_id, self.active_sample_xps_id, rev, pscale.get_default())

    def is_current(self) -> bool:
        """True when the view on screen was built from the same inputs as now (2026-11-30: a mode switch back to Experiment then
        shows it as it is instead of rebuilding it). Interactions inside the view update it themselves."""
        key = self._view_key()
        return key is not None and key == self._shown_key

    def refresh(self) -> None:
        """Recompute metrics and re-render summary card, controls, and plots."""
        self._shown_key = None
        self._refresh_impl()
        if self.catalog and self.active_experiment_id:
            self._shown_key = self._view_key()

    def _refresh_impl(self) -> None:
        if self.catalog and self.active_sample_xps_id and not self.active_experiment_id:
            self._refresh_sample_xps()
            return
        if self.catalog and self.active_sample_scan_id and not self.active_experiment_id:
            self._refresh_sample()
            return
        _safe_execute(lambda: setattr(self._sample_pane, "visible", False))
        if not self.catalog or not self.active_experiment_id:

            def _hide_empty() -> None:
                self._placeholder_pane.visible = True
                self._summary_card_pane.visible = False
                self._control_bar_pane.visible = False
                self._grid_flex.visible = False
                self._actions_bar_pane.visible = False
                self._expanded_container.visible = False

            _safe_execute(_hide_empty)
            return

        exp = self.catalog.get_experiment(self.active_experiment_id)
        if not exp:

            def _hide_not_found() -> None:
                self._placeholder_pane.visible = True
                self._summary_card_pane.visible = False
                self._control_bar_pane.visible = False
                self._grid_flex.visible = False
                self._actions_bar_pane.visible = False
                self._expanded_container.visible = False

            _safe_execute(_hide_not_found)
            return

        def _show_initial() -> None:
            self._placeholder_pane.visible = False
            self._summary_card_pane.visible = True
            self._control_bar_pane.visible = True

        _safe_execute(_show_initial)

        # 1. Fetch timeseries data
        df = self._get_timeseries(self.active_experiment_id)

        # 2. Extract cycle bounds and EIS spectra
        self._update_cycle_bounds(df)
        self.eis_spectra = self.catalog.get_experiment_eis_spectra(self.active_experiment_id) if self.catalog else []
        self._eis_follow_key = None
        self._eis_ws_init_key = None
        self._sync_eis_stepper_labels()
        # XRD scans linked to this experiment: the card exists only when there are some (Phase 11b)
        has_xrd = self._xrd.set_experiment(self.active_experiment_id)  # builds the card only for an experiment that has XRD
        if has_xrd:
            _safe_execute(self._place_xrd_card)
        _safe_execute(lambda: setattr(self._grid_row_xrd, "visible", has_xrd))
        # XPS acquisitions linked to this experiment (Phase 14a): the card exists only when there are some
        has_xps = self._xps.set_experiment(self.active_experiment_id)
        if has_xps:
            _safe_execute(self._place_xps_card)
        _safe_execute(lambda: setattr(self._grid_row_xps, "visible", has_xps))

        # 3. Compute first discharge capacity dynamically
        first_q_disp, first_q_unit, computed_c_rate, first_q_nom = self._compute_first_discharge_capacity(df, exp)
        steps = rate_steps_for(self.catalog, self.active_experiment_id, exp, df) if df is not None else []
        self._rate_steps = steps
        self.cycles_within_steps = len(steps) >= 2
        if self.cycles_within_steps:  # a rate series has no single C-rate: the header names the steps (Phase 12b)
            computed_c_rate = f"{len(steps)} rate steps"
            # One / the stepper count the cycles inside a step (the longest step bounds it)
            self.max_available_cycle = max(1, longest_step(steps))
            self.current_single_cycle = max(1, min(self.current_single_cycle, self.max_available_cycle))
            self._sync_stepper_labels()

        # 4. Render Summary Card
        has_cycling_data = df is not None and not df.empty and "voltage_V" in df.columns
        xrd_only = has_xrd and not has_cycling_data and not self.eis_spectra
        self._render_summary_card(
            exp,
            first_q_disp,
            first_q_unit,
            computed_c_rate,
            first_q_nom,
            xrd_scans=list(self._xrd.scans) if xrd_only else None,
        )

        # 5. Render Plots (a card is shown only when there is data for it: no cycling data, no cycling cards)
        self._render_all_plots(df, exp)
        has_cycling = df is not None and not df.empty and "voltage_V" in df.columns
        has_eis = bool(self.eis_spectra)

        def _cards_for_data() -> None:
            self._grid_row_top.visible = has_cycling
            self._grid_row_bottom.visible = has_cycling
            self._control_bar_pane.visible = has_cycling or has_eis
            self._no_data_note.visible = not (has_cycling or has_eis or has_xrd or has_xps)

        _safe_execute(_cards_for_data)

        # 6. Show either grid or expanded plot
        def _toggle_view() -> None:
            if self.expanded_plot_key:
                self._grid_flex.visible = False
                self._actions_bar_pane.visible = False
                self._expanded_container.visible = True
            else:
                self._grid_flex.visible = True
                self._actions_bar_pane.visible = True
                self._expanded_container.visible = False

        _safe_execute(_toggle_view)

    def _get_timeseries(self, exp_id: str) -> pd.DataFrame | None:
        """Fetch timeseries dataframe for an experiment."""
        if not self.catalog:
            return None
        exp = self.catalog.get_experiment(exp_id)
        if not exp:
            return None

        target_ds_id = exp.get("merged_dataset_id")
        if not target_ds_id:
            members = self.catalog.get_experiment_members(exp_id)
            # Prioritize canonical cycling members first
            cycling_canonical = [
                m
                for m in members
                if not m.get("is_duplicate") and is_cycling(m.get("technique"))
            ]
            if cycling_canonical:
                target_ds_id = cycling_canonical[0]["dataset_id"]
            else:
                canonical = [m for m in members if not m.get("is_duplicate")]
                if canonical:
                    target_ds_id = canonical[0]["dataset_id"]
                elif members:
                    target_ds_id = members[0]["dataset_id"]

        if not target_ds_id:
            return None

        return self.catalog.get_timeseries(target_ds_id)

    def _update_cycle_bounds(self, df: pd.DataFrame | None) -> None:
        """Determine available cycles from the dataframe."""
        if df is not None and "cycle" in df.columns and len(df) > 0:
            if "half_cycle" in df.columns:
                active_df = df[df["half_cycle"] > 0]
                cycles = [int(c) for c in active_df["cycle"].dropna().unique() if c >= 0]
            else:
                cycles = [int(c) for c in df["cycle"].dropna().unique() if c > 0]
            self.available_cycles = sorted(cycles)
            if self.available_cycles:
                self.max_available_cycle = max(self.available_cycles)
                min_c = min(self.available_cycles)
            else:
                self.max_available_cycle = 1
                min_c = 1
        else:
            self.available_cycles = []
            self.max_available_cycle = 1
            min_c = 1

        self.current_single_cycle = max(min_c, min(self.current_single_cycle, self.max_available_cycle))

        self._cycle_stepper_label.object = (
            f"<span style='font-size:0.9rem; font-weight:600; padding:4px 8px;'>"
            f"Cycle {self.current_single_cycle} of {self.max_available_cycle}{' in each step' if self.cycles_within_steps else ''}</span>"
        )

    def _compute_first_discharge_capacity(
        self, df: pd.DataFrame | None, exp: dict[str, Any]
    ) -> tuple[float | None, str, str, float | None]:
        """Dynamically compute first discharge capacity and C-rate for the summary card per Rule 14."""
        unit_str = (
            "mAh" if self.capacity_mode == "nominal" else ("mAh/g" if self.capacity_mode == "specific" else "mAh/cm²")
        )
        if df is None or df.empty or "voltage_V" not in df.columns:
            return None, unit_str, "—", None

        cell_role = exp.get("cell_role", "active")
        ref_mass = exp.get("active_mass_g") if cell_role == "control" else None
        first_hc = exp.get("first_half_cycle") or "discharge"

        try:
            _, rows = compute_cycle_summary_cached(
                df,
                first_half_cycle=first_hc,
                mode=self.capacity_mode,
                active_mass_g=exp.get("active_mass_g"),
                area_cm2=exp.get("area_cm2"),
                reference_mass_g=ref_mass,
            )
            c_rate = rows[0].c_rate_label if rows and rows[0].c_rate_label else "—"
            for r in rows:
                if r.cycle == 1 and r.q_discharge_disp is not None and not np.isnan(r.q_discharge_disp):
                    nom_mAh = (
                        float(r.q_discharge_Ah * 1000.0)
                        if r.q_discharge_Ah is not None and not np.isnan(r.q_discharge_Ah)
                        else None
                    )
                    return float(r.q_discharge_disp), unit_str, c_rate, nom_mAh
            return None, unit_str, c_rate, None
        except (ValueError, KeyError, TypeError, IndexError):
            logger.debug("Failed to dynamically compute first discharge capacity for summary card")

        return None, unit_str, "—", None

    @staticmethod
    def _xrd_summary_html(exp: dict[str, Any], scans: list[Any]) -> str:
        """Sample information of an XRD-only experiment: batch, scan type(s), number of scans, radiation and dates."""
        import html as _html

        from kabal.core.xrd.model import SCAN_TYPE_LABELS

        types = sorted(
            {SCAN_TYPE_LABELS.get(sc.scan_type, str(sc.scan_type).replace("-", " ").capitalize()) for sc in scans}
        )
        rads = sorted({str(sc.radiation) for sc in scans if sc.radiation and sc.radiation != "unknown"})
        dates = sorted(str(sc.acquired_at)[:10] for sc in scans if sc.acquired_at)
        if not dates:
            date_txt = "—"
        elif dates[0] == dates[-1]:
            date_txt = dates[0]
        else:
            date_txt = f"{dates[0]} – {dates[-1]}"
        items = [
            ("Batch", str(exp.get("batch") or "—")),
            ("Sample type", ", ".join(types) or "—"),
            ("XRD scans", str(len(scans))),
            ("Radiation", ", ".join(rads) or "—"),
            ("Scan dates", date_txt),
        ]
        cell = "display: flex; flex-direction: column; gap: 4px;"
        cells = "".join(
            f"<div style='{cell}'><span style='font-size: 13px; color: #5b5e64;'>{_html.escape(k)}</span>"
            f"<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 16px; font-weight: 500; color: #1c1d1f;\">{_html.escape(v)}</span></div>"
            for k, v in items
        )
        return f"<div class='kabal-xrd-summary-grid' style='display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 24px; min-width: 480px;'>{cells}</div>"

    def _render_summary_card(
        self,
        exp: dict[str, Any],
        first_q: float | None,
        first_q_unit: str,
        computed_c_rate: str = "—",
        first_q_nom_mAh: float | None = None,
        xrd_scans: list[Any] | None = None,
    ) -> None:
        """Render the top summary card matching Clean Laboratory mockup.

        ``xrd_scans`` is given for an experiment that has XRD scans only: the card then shows sample information instead of cycling fields.
        """
        clean_label = format_experiment_row_label(exp)
        start_date = exp.get("start_date") or "—"
        c_rate = (
            exp.get("nominal_c_rate")
            or exp.get("c_rate")
            or (computed_c_rate if computed_c_rate != "—" else None)
            or "—"
        )

        mass_g = exp.get("active_mass_g")
        mass_conf = bool(exp.get("active_mass_confirmed"))
        mass_derived = exp.get("active_mass_source") == "formulation"
        if mass_g is not None and mass_g > 0:
            if not mass_conf:
                mass_tip = (
                    "CAM mass derived from the composite mass × CAM % of the formulation (not stored); used for 1C and specific "
                    "values until you type or confirm one"
                    if mass_derived
                    else "Read from file header (unconfirmed)"
                )
                mass_cls = " kabal-mass-derived" if mass_derived else ""
                mass_html = f"<span class='kabal-status-badge kabal-badge-amber{mass_cls}' style='font-family: \"IBM Plex Mono\", monospace; font-size: 15px; font-weight: 600; background: #fef9c3; color: #854d0e; padding: 2px 6px; border-radius: 4px; display: inline-block;' title='{html.escape(mass_tip, quote=True)}'>{mass_g * 1000.0:.3f} mg{' (from formulation)' if mass_derived else ''}</span>"
            else:
                mass_html = f"<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #1c1d1f;\">{mass_g * 1000.0:.3f} mg</span>"
        else:
            mass_html = '<span style="font-size: 14px; font-weight: 600; color: #d9383a; background: #fef2f2; padding: 2px 8px; border-radius: 4px; display: inline-block;">Missing mass</span>'

        area_cm2 = exp.get("area_cm2")
        area_conf = bool(exp.get("area_confirmed"))
        if area_cm2 is not None and area_cm2 > 0:
            if not area_conf:
                area_html = f"<span class='kabal-status-badge kabal-badge-amber' style='font-family: \"IBM Plex Mono\", monospace; font-size: 15px; font-weight: 600; background: #fef9c3; color: #854d0e; padding: 2px 6px; border-radius: 4px; display: inline-block;' title='Read from file header (unconfirmed)'>{area_cm2:.3f} cm²</span>"
            else:
                area_html = f"<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #1c1d1f;\">{area_cm2:.3f} cm²</span>"
        else:
            area_html = "<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #5b5e64;\">—</span>"

        # Phase 12b: the theoretical capacity is the 1C basis (typed for this experiment, else the composition's from the dictionary);
        # the battery capacity of an EC-Lab file is shown as file information only and never used
        basis = self.catalog.one_c_basis(exp) if self.catalog else resolve_one_c(exp)
        theo_cap = basis.theoretical_mAh_g if basis else None
        theo_conf = bool(basis and (basis.source == "composition" or exp.get("theoretical_capacity_confirmed")))
        theo_note = ""
        if basis and basis.source == "composition":
            detail = f" · {basis.detail}" if basis.detail else ""
            theo_note = (
                f"<span class='kabal-theo-source' style='font-size: 12px; color: #5b5e64;'>{html.escape(str(exp.get('composition') or ''))} · "
                f"dictionary{html.escape(detail)} · per g {html.escape(basis.basis or 'CAM')}</span>"
            )
        form_label = str(exp.get("formulation_label") or "")
        if form_label:
            src = " (batch)" if exp.get("formulation_inherited") else ""
            tmpl = str(exp.get("formulation_template") or "")
            tip = "Electrode formulation, wt% of the composite" + (f"; template: {tmpl}" if tmpl else "")
            if exp.get("formulation_confirmed", True):
                style, cls = "color: #5b5e64;", ""
            else:
                style, cls = "background: #fef9c3; color: #854d0e; padding: 1px 5px; border-radius: 4px;", " kabal-formulation-unconfirmed"
                tip += "; suggestion, not confirmed (Edit → Electrode formulation → Confirm)"
            theo_note += (
                f"<span class='kabal-formulation-line{cls}' style='font-size: 12px; {style}' title='{html.escape(tip, quote=True)}'>"
                f"{html.escape(form_label)}{src}</span>"
            )
            probs = exp.get("formulation_problems") or []
            if probs:
                theo_note += (
                    "<span class='kabal-formulation-problem' style='font-size: 12px; background: #fef9c3; color: #854d0e; padding: 1px 5px; "
                    f"border-radius: 4px;'>Formulation: {html.escape('; '.join(probs))}</span>"
                )
        if exp.get("composite_mass_g"):
            theo_note += (
                f"<span class='kabal-composite-mass' style='font-size: 12px; color: #5b5e64;'>composite {exp['composite_mass_g'] * 1000.0:.3f} mg "
                "(not the active mass)</span>"
            )
        check = exp.get("formulation_mass_check") or {}
        if check.get("derived_composite_g") and not exp.get("composite_mass_g"):
            theo_note += (
                f"<span class='kabal-composite-derived' style='font-size: 12px; color: #5b5e64;' title='Active mass / CAM fraction of the "
                f"formulation; not stored'>composite {check['derived_composite_g'] * 1000.0:.2f} mg (from formulation)</span>"
            )
        mismatch = check.get("mismatch")
        if mismatch is not None and mismatch > MASS_MISMATCH_TOL and exp.get("active_mass_g") and exp.get("composite_mass_g"):
            from kabal.core import formulation as fm

            msg = fm.mismatch_message(exp["active_mass_g"], exp["composite_mass_g"], fm.from_dict(exp["effective_formulation"]),
                                      fm.MassCheck(**check))  # fmt: skip
            theo_note += (
                f"<span class='kabal-mass-mismatch kabal-status-badge kabal-badge-amber' style='font-size: 12px; background: #fef9c3; "
                f"color: #854d0e; padding: 1px 5px; border-radius: 4px;'>{html.escape(msg)}</span>"
            )
        nom_file = exp.get("nominal_capacity_mAh") if exp.get("nominal_capacity_source") == "file" else None
        if nom_file:
            theo_note += (
                f"<span class='kabal-file-capacity-info' style='font-size: 12px; color: #5b5e64;' title='EC-Lab battery capacity in the file; "
                f"not used for C-rates'>file: {format_sig_figs(float(nom_file), 3)} mAh (not used)</span>"
            )
        if theo_cap is not None and theo_cap > 0:
            if not theo_conf:
                theo_html = f"<span class='kabal-status-badge kabal-badge-amber' style='font-family: \"IBM Plex Mono\", monospace; font-size: 15px; font-weight: 600; background: #fef9c3; color: #854d0e; padding: 2px 6px; border-radius: 4px; display: inline-block;' title='Read from file header (unconfirmed)'>{theo_cap:.1f} mAh/g</span>"
            else:
                theo_html = f"<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #1c1d1f;\">{theo_cap:.1f} mAh/g</span>"
        else:
            theo_html = "<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #5b5e64;\">—</span>"

        first_q_str = f"{format_sig_figs(first_q, 4)} {first_q_unit}" if first_q is not None else "—"

        batch = exp.get("batch")
        nb_raw = exp.get("notebook_id")
        nb = str(nb_raw).strip() if (nb_raw and str(nb_raw).strip() != "—") else ""

        if nb:
            header_top = f"{batch} · notebook {nb}" if batch else f"notebook {nb}"
            eyebrow_html = f"<div style='font-size: 13px; color: #5b5e64;'>{header_top}</div>"
            eyebrow_pane = None
        else:
            add_nb_btn = pn.widgets.Button(
                name="Add notebook ID",
                button_type="default",
                styles={
                    "background": "transparent",
                    "border": "none",
                    "color": "#2e68ff",
                    "text-decoration": "underline",
                    "font-size": "13px",
                    "font-weight": "500",
                    "cursor": "pointer",
                    "padding": "0",
                    "margin": "0",
                    "height": "auto",
                },
                margin=(0, 0, 0, 0),
            )

            def _on_add_nb(_e: Any) -> None:
                if get_busy_controller().is_busy:
                    return
                if self.on_edit_experiment_requested:
                    self.on_edit_experiment_requested("notebook_id")

            add_nb_btn.on_click(_on_add_nb)
            if batch:
                eyebrow_pane = pn.Row(
                    pn.pane.HTML(f"<span style='font-size: 13px; color: #5b5e64;'>{batch} · </span>", margin=0),
                    add_nb_btn,
                    align="center",
                    margin=0,
                )
            else:
                eyebrow_pane = add_nb_btn
            eyebrow_html = None

        details_parts = []
        if exp.get("electrolyte"):
            details_parts.append(str(exp["electrolyte"]))
        if start_date != "—":
            details_parts.append(f"started {start_date}")
        if c_rate != "—":
            details_parts.append(f"{c_rate}")
        ref_elec = exp.get("effective_reference_electrode")
        if ref_elec:
            details_parts.append(str(ref_elec))
        details_line = " · ".join(details_parts)
        details_html = f"<div style='font-size: 14px; color: #5b5e64;'>{details_line}</div>" if details_line else ""

        edit_btn = pn.widgets.Button(
            name="Edit experiment info",
            button_type="default",
            width=180,
            css_classes=["kabal-btn-secondary", "kabal-edit-exp-btn"],
            margin=0,
            align="center",
            styles={"font-weight": "600"},
        )
        if self.on_edit_experiment_requested:
            edit_btn.on_click(lambda _e: not get_busy_controller().is_busy and self.on_edit_experiment_requested())

        desc = (exp.get("description") or "").strip("_-")
        desc_html = (
            f"<div style='font-size: 14px; color: #6b6e74; font-weight: 500;' title='{desc}'>{desc}</div>"
            if desc
            else ""
        )

        if eyebrow_pane is not None:
            left_col = pn.Column(
                eyebrow_pane,
                pn.pane.HTML(
                    f"<div style='display: flex; flex-direction: column; gap: 4px; min-width: 220px;'>"
                    f"<h1 style='margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.01em; color: #1c1d1f;'>{clean_label}</h1>"
                    f"{desc_html}"
                    f"{details_html}"
                    f"</div>",
                    margin=0,
                ),
                margin=0,
            )
        else:
            left_col = pn.pane.HTML(
                f"<div style='display: flex; flex-direction: column; gap: 4px; min-width: 220px;'>"
                f"{eyebrow_html}"
                f"<h1 style='margin: 0; font-size: 26px; font-weight: 700; letter-spacing: -0.01em; color: #1c1d1f;'>{clean_label}</h1>"
                f"{desc_html}"
                f"{details_html}"
                f"</div>",
                margin=0,
            )

        if first_q_nom_mAh is None and first_q is not None:
            if first_q_unit == "mAh":
                first_q_nom_mAh = first_q
            elif first_q_unit == "mAh/g" and exp.get("active_mass_g"):
                first_q_nom_mAh = first_q * exp["active_mass_g"]
            elif first_q_unit == "mAh/cm²" and exp.get("area_cm2"):
                first_q_nom_mAh = first_q * exp["area_cm2"]

        derived_parts: list[str] = []
        if first_q_nom_mAh is not None and first_q_nom_mAh > 0:
            # 1. Specific capacity (needs mass)
            if mass_g is not None and mass_g > 0:
                spec_val = first_q_nom_mAh / mass_g
                badge_class = "kabal-status-badge kabal-badge-amber" if not mass_conf else ""
                badge_style = (
                    "background: #fef9c3; color: #854d0e; padding: 1px 5px; border-radius: 4px;"
                    if not mass_conf
                    else "color: #1c1d1f;"
                )
                derived_parts.append(
                    f"<span>Specific <span class='{badge_class}' style='font-family: \"IBM Plex Mono\", monospace; font-size: 14px; font-weight: 500; {badge_style}'>{spec_val:.1f} mAh/g</span></span>"
                )

            # 2. Areal capacity (needs area)
            if area_cm2 is not None and area_cm2 > 0:
                areal_val = first_q_nom_mAh / area_cm2
                badge_class = "kabal-status-badge kabal-badge-amber" if not area_conf else ""
                badge_style = (
                    "background: #fef9c3; color: #854d0e; padding: 1px 5px; border-radius: 4px;"
                    if not area_conf
                    else "color: #1c1d1f;"
                )
                derived_parts.append(
                    f"<span>Areal <span class='{badge_class}' style='font-family: \"IBM Plex Mono\", monospace; font-size: 14px; font-weight: 500; {badge_style}'>{areal_val:.3f} mAh/cm²</span></span>"
                )

            # 3. Utilization % (needs both mass and theoretical capacity)
            if mass_g is not None and mass_g > 0 and theo_cap is not None and theo_cap > 0:
                spec_val = first_q_nom_mAh / mass_g
                util_val = (spec_val / theo_cap) * 100.0
                unconf = (not mass_conf) or (not theo_conf)
                badge_class = "kabal-status-badge kabal-badge-amber" if unconf else ""
                badge_style = (
                    "background: #fef9c3; color: #854d0e; padding: 1px 5px; border-radius: 4px;"
                    if unconf
                    else "color: #1c1d1f;"
                )
                derived_parts.append(
                    f"<span>Utilization <span class='{badge_class}' style='font-family: \"IBM Plex Mono\", monospace; font-size: 14px; font-weight: 500; {badge_style}'>{util_val:.1f}%</span></span>"
                )
                if util_val > 100.0:  # informative, not an error (Phase 12): sulfide electrolytes add redox capacity
                    derived_parts.append(
                        f"<span class='kabal-util-above-note' style='font-size: 12px; color: #1d4ed8; background: #eff6ff; padding: 1px 6px; "
                        f"border-radius: 4px;' title='{html.escape(UTIL_ABOVE_NOTE)}'>ⓘ {html.escape(UTIL_ABOVE_NOTE)}</span>"
                    )

        derived_html = (
            f"<div class='kabal-derived-capacities-row' style='display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 14px; color: #5b5e64; margin-top: 8px;'>"
            f"{' <span style="color:#94a3b8; font-weight:600;">·</span> '.join(derived_parts)}"
            f"</div>"
            if derived_parts
            else ""
        )

        metrics_col = pn.pane.HTML(
            f"<div style='display: flex; flex-direction: column; gap: 4px;'>"
            f"<div style='display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 24px; min-width: 480px;'>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>Active mass</span>{mass_html}</div>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>Area</span>{area_html}</div>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>Theor. capacity</span>{theo_html}{theo_note}</div>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>1st Disch. Q:</span><span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #1c1d1f;\">{first_q_str}</span></div>"
            f"</div>"
            f"{derived_html}"
            f"</div>",
            margin=0,
        )

        if xrd_scans is not None:
            metrics_col = pn.pane.HTML(
                self._xrd_summary_html(exp, xrd_scans), margin=0, css_classes=["kabal-xrd-summary"]
            )

        unconfirmed_updates: dict[str, Any] = {}
        if xrd_scans is None and mass_g is not None and mass_g > 0 and not mass_conf:
            unconfirmed_updates["active_mass_confirmed"] = True
        if xrd_scans is None and area_cm2 is not None and area_cm2 > 0 and not area_conf:
            unconfirmed_updates["area_confirmed"] = True
        # the theoretical capacity joins the bulk Confirm only when it is this experiment's own stored value waiting for confirmation: a
        # dictionary value is not a suggestion, and an EC-Lab file value is not used (Phase 12, one source of truth)
        if xrd_scans is None and basis is not None and basis.source == "user" and not bool(exp.get("theoretical_capacity_confirmed")):
            unconfirmed_updates["theoretical_capacity_confirmed"] = True
        nom_cap = exp.get("nominal_capacity_mAh")
        if (
            xrd_scans is None
            and nom_cap is not None
            and nom_cap > 0
            and not bool(exp.get("nominal_capacity_confirmed"))
        ):
            unconfirmed_updates["nominal_capacity_confirmed"] = True

        actions_list: list[pn.viewable.Viewable] = [edit_btn]
        if unconfirmed_updates:
            confirm_btn = pn.widgets.Button(
                name="Confirm",
                button_type="default",
                width=85,
                css_classes=["kabal-btn-secondary", "kabal-confirm-btn"],
                margin=0,
                align="center",
                styles={
                    "font-weight": "600",
                    "background": "#fef9c3",
                    "color": "#854d0e",
                    "border": "1px solid #facc15",
                    "cursor": "pointer",
                    "border-radius": "6px",
                },
            )

            def _on_confirm(_e: Any) -> None:
                if get_busy_controller().is_busy:
                    return

                def _do_confirm() -> None:
                    if not self.catalog or not self.active_experiment_id:
                        return
                    self.catalog.update_experiment(self.active_experiment_id, **unconfirmed_updates)
                    self.refresh()
                    if self.on_view_settings_changed:
                        self.on_view_settings_changed()

                run_busy(_do_confirm, label="Confirming values…")

            confirm_btn.on_click(_on_confirm)
            actions_list.append(confirm_btn)

        actions_list.extend(
            [
                self._create_fig_btn,
                self._view_table_btn,
                self._add_comp_btn,
            ]
        )

        actions_row = pn.Row(
            *actions_list,
            styles={"gap": "10px", "align-items": "center", "flex-wrap": "wrap", "min-width": "0"},
            margin=0,
        )

        warning_html = self._cycle_warning_html(exp, xrd_scans is None)

        def _apply_summary() -> None:
            self._summary_card_pane.clear()
            parts: list[Any] = [left_col, pn.Spacer(height=12), metrics_col]
            if warning_html:
                parts += [pn.Spacer(height=10), pn.pane.HTML(warning_html, sizing_mode="stretch_width", margin=0)]
            parts += [pn.Spacer(height=14), actions_row]
            self._summary_card_pane.extend(parts)

        _safe_execute(_apply_summary)

    def _cycle_warning_html(self, exp: dict[str, Any], cycling: bool) -> str:
        """2026-11-30: the warning of the summary card when the experiment's cycle count is implausible (with its reason) or when two of
        its files have identical or near-identical names; ``""`` otherwise."""
        if not cycling or not self.catalog or not exp:
            return ""
        from kabal.core.cycle_check import CAPPED_CYCLES, near_identical

        lines: list[str] = []
        try:
            check = self.catalog.cycle_check(exp["experiment_id"], self._get_timeseries(exp["experiment_id"]))
            if check.implausible:
                lines.append(
                    f"<b>Implausible number of cycles:</b> {html.escape(check.reason)}. Check each file's role in Edit → Files. "
                    f"Cycles = All draws only {CAPPED_CYCLES} of them."
                )
            names = [str(m.get("source_filename") or "") for m in exp.get("members") or [] if not m.get("is_duplicate")]
            similar = near_identical([n for n in names if n])
            if similar:
                lines.append(
                    "<b>Files with near-identical names</b> are kept as separate files: "
                    + ", ".join(f"<code>{html.escape(n)}</code>" for n in sorted(similar))
                    + ". Check their roles in Edit → Files."
                )
        except Exception:  # the warning must never hide the experiment; logged
            logger.exception("Cycle check failed for %s", exp.get("experiment_id"))
            return ""
        if not lines:
            return ""
        return (
            "<div class='kabal-cycle-warning' style='background:#fef3c7; border:1px solid #f59e0b; color:#78350f; border-radius:6px; "
            "padding:6px 10px; font-size:0.82rem; line-height:1.4;'>"
            + "<br>".join(f"⚠ {line}" for line in lines)
            + "</div>"
        )

    def _init_control_bar(self) -> None:
        """Initialize the shared control bar widgets."""
        # 1. Cycle selection widgets
        self._cycle_mode_btn = pn.widgets.RadioButtonGroup(
            name="Cycles",
            options=["All", "First", "Last", "One", "Pick..."],
            value="All",
            button_type="default",
            width=300,
            css_classes=["kabal-cycles-mode"],
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_cycle_mode_change(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.cycle_mode = event.new
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_cycle_mode_btn"):
                    self._exp_cycle_mode_btn.value = event.new
            finally:
                self._updating_view_controls = False
            self._update_cycle_stepper_visibility()
            if hasattr(self, "_exp_stepper_box"):
                self._exp_stepper_box.visible = self.cycle_mode == "One"
                self._exp_pick_input.visible = self.cycle_mode == "Pick..."
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self._rerender_active_plots(), label="Updating cycles…")

        self._cycle_mode_btn.param.watch(on_cycle_mode_change, "value")

        self._prev_cycle_btn = pn.widgets.Button(
            name="‹",
            width=44,
            height=44,
            button_type="default",
            css_classes=["kabal-stepper-btn"],
        )
        self._next_cycle_btn = pn.widgets.Button(
            name="›",
            width=44,
            height=44,
            button_type="default",
            css_classes=["kabal-stepper-btn"],
        )
        self._cycle_stepper_label = pn.pane.HTML(
            "<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 15px; font-weight: 500; padding: 0 8px; color: #1c1d1f;\">Cycle 1 of 1</span>",
            margin=(8, 0, 0, 0),
        )

        def on_prev(_e: Any) -> None:
            min_avail = self.available_cycles[0] if self.available_cycles else 1
            if self.current_single_cycle > min_avail:
                self.current_single_cycle -= 1
                self._update_cycle_stepper_label()
                self._sync_stepper_labels()
                if self.on_view_settings_changed:
                    self.on_view_settings_changed()
                run_busy(lambda: self._rerender_active_plots(), label="Updating cycle…")

        def on_next(_e: Any) -> None:
            if self.current_single_cycle < self.max_available_cycle:
                self.current_single_cycle += 1
                self._update_cycle_stepper_label()
                self._sync_stepper_labels()
                if self.on_view_settings_changed:
                    self.on_view_settings_changed()
                run_busy(lambda: self._rerender_active_plots(), label="Updating cycle…")

        self._prev_cycle_btn.on_click(on_prev)
        self._next_cycle_btn.on_click(on_next)

        self._stepper_box = pn.Row(
            self._prev_cycle_btn,
            self._cycle_stepper_label,
            self._next_cycle_btn,
            visible=False,
            styles={"align-items": "center", "gap": "6px"},
            margin=0,
        )

        self._pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2, 5 or 1-5",
            width=140,
            visible=False,
            margin=0,
        )

        def on_pick_change(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.pick_cycle_spec = event.new.strip()
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_pick_input"):
                    self._exp_pick_input.value = self.pick_cycle_spec
            finally:
                self._updating_view_controls = False
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self._rerender_active_plots(), label="Updating cycles…")

        self._pick_input.param.watch(on_pick_change, "value")

        # 2. Units selector
        self._unit_mode_btn = pn.widgets.RadioButtonGroup(
            name="Units",
            options=["mAh", "mAh/g", "mAh/cm²"],
            value="mAh",
            button_type="default",
            width=220,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_unit_change(event: Any) -> None:
            if self._updating_view_controls:
                return
            val = event.new
            if val == "mAh":
                self.capacity_mode = "nominal"
            elif val == "mAh/g":
                self.capacity_mode = "specific"
            elif val == "mAh/cm²":
                self.capacity_mode = "areal"
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_unit_mode_btn"):
                    self._exp_unit_mode_btn.value = val
            finally:
                self._updating_view_controls = False
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self.refresh(), label="Computing capacity…")

        self._unit_mode_btn.param.watch(on_unit_change, "value")

        # 3. Direction selector (Phase 8e)
        self._direction_mode_btn = pn.widgets.RadioButtonGroup(
            name="Direction",
            options=["Charge", "Discharge", "Both"],
            value="Both",
            button_type="default",
            width=220,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_direction_change(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.direction_mode = event.new
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_direction_mode_btn"):
                    self._exp_direction_mode_btn.value = event.new
            finally:
                self._updating_view_controls = False
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self._rerender_active_plots(), label="Computing dQ/dV…")

        self._direction_mode_btn.param.watch(on_direction_change, "value")

        # round 1123c: Separate branches (profile / dQ/dV) shown in the bar; a click opens the Cycles card of the expanded plot
        self._branch_chip = pn.widgets.Button(
            name="", button_type="light", visible=False, margin=0, css_classes=["kabal-branch-chip"],
            description="The voltage profile and dQ/dV draw the charge and discharge cycles picked apart. Click to open the Cycles card.",
        )  # fmt: skip
        self._branch_chip.on_click(lambda _e: self._open_branch_cycles())
        # 2026-12-01: "Showing 20 of 83 cycles · Show all" while Cycles = All draws a subset (and "Show 20" while all are shown)
        self._cycles_shown_pane = pn.pane.HTML("", margin=0, visible=False, css_classes=["kabal-cycles-shown"])
        self._show_all_btn = pn.widgets.Button(
            name="Show all", button_type="light", visible=False, margin=0, css_classes=["kabal-show-all-btn"],
            description="Draw every cycle in the voltage profile and dQ/dV (slower for long experiments).",
        )  # fmt: skip
        self._show_all_btn.on_click(lambda _e: self._toggle_show_all_cycles())
        cycles_group = pn.Row(
            group_label("Cycles"),
            self._cycle_mode_btn,
            self._stepper_box,
            self._pick_input,
            self._branch_chip,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"},
            margin=0,
        )
        direction_group = pn.Row(
            group_label("Direction"),
            self._direction_mode_btn,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"},
            margin=0,
        )
        units_group = pn.Row(
            group_label("Units"),
            self._unit_mode_btn,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"},
            margin=0,
        )
        # 4. Current (Phase 12b): rate-step chips, Colour by, Cycles per step; shown only with two or more rate steps
        self._current_bar = CurrentControls(self, self._on_current_bar_change, compact=True, css="kabal-current-bar")
        # 2026-12-01: "Showing 20 of N cycles · Show all" is its own group after Units, so it wraps to the next row instead of pushing
        # Units off the first one (Cycles, Direction and Units keep one row)
        cycles_shown_group = pn.Row(
            self._cycles_shown_pane, self._show_all_btn,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"}, margin=0, css_classes=["kabal-cycles-shown-group"],
        )  # fmt: skip
        self._control_bar_pane.extend(
            [
                cycles_group,
                direction_group,
                units_group,
                cycles_shown_group,
                self._current_bar.box,
            ]
        )

    def _toggle_show_all_cycles(self) -> None:
        """The top bar's Show all / Show 20 button (2026-12-01)."""
        self.show_all_cycles = not self.show_all_cycles
        _safe_execute(self._sync_cycle_cap_controls)
        if self.on_view_settings_changed:
            self.on_view_settings_changed()
        run_busy(lambda: self._rerender_active_plots(), label="Updating cycles…")

    def _sync_cycle_cap_controls(self) -> None:
        """The top bar's "Showing 20 of 83 cycles · Show all" and the expanded panel's Cycles box, from the last render."""
        from kabal.core.cycle_check import DEFAULT_SHOWN_CYCLES

        caps, total = self._cycle_caps, max(self._cycle_totals.values(), default=0)
        style = "font-size:0.8rem; color:#475569; white-space:nowrap;"
        if caps:
            shown, of = next(iter(caps.values()))
            self._cycles_shown_pane.object = f"<span style='{style}'>Showing {shown} of {of} cycles</span>"
            self._show_all_btn.name = "Show all"
        elif self.show_all_cycles and total > DEFAULT_SHOWN_CYCLES:
            self._cycles_shown_pane.object = f"<span style='{style}'>Showing all {total} cycles</span>"
            self._show_all_btn.name = f"Show {DEFAULT_SHOWN_CYCLES}"
        visible = bool(caps) or (self.show_all_cycles and total > DEFAULT_SHOWN_CYCLES)
        self._cycles_shown_pane.visible = visible
        self._show_all_btn.visible = visible
        cycling = getattr(self, "_cycling", None)
        if cycling is not None:
            cycling.set_cycle_caps(dict(caps), bool(self.show_all_cycles), dict(self._cycle_totals))

    def _sync_branch_chip(self) -> None:
        """Show the Separate state in the top bar (round 1123c): the chip "Cycles: separate (C 2 · D 1)", hidden for Same for both."""
        from kabal.core.analysis.branch_cycles import chip_text

        chip = getattr(self, "_branch_chip", None)
        if chip is None:
            return
        text = chip_text(host_branches(self))
        chip.name = text
        chip.visible = bool(text)

    def _open_branch_cycles(self) -> None:
        """The chip's click: the expanded dQ/dV (or the expanded profile / dQ/dV already open) with its Cycles card open."""
        c = getattr(self, "_cycling", None)
        if c is not None:
            c.cycles_section.toggle(True)
        if self.expanded_plot_key in ("profiles", "dqdv"):
            return
        self._expand_plot("dqdv", _CARD_TITLES.get("dqdv", "dQ/dV"))

    def _on_current_bar_change(self) -> None:
        """A Current control of the bar changed (the host state is set): mirror it in the side panel and redraw."""
        if self._updating_view_controls:
            return
        if hasattr(self, "_cycling"):
            self._cycling.current.sync_from_host()
            self._cycling.sync_current_visibility()
        run_busy(lambda: self._rerender_active_plots(), label="Updating currents…")

    def _series_look(self, fig: Any, kind: str, exp_id: str, name: str, steps: list[Any]) -> Any:
        """The look the Compare view and the Dashboard give the same plot (``cycling_render.series_look``): the experiment as ONE series, the
        line cut at every current step unless "Connect across steps" is on (2026-11-19: one drawing code for all four views)."""
        from kabal.ui.cycling_render import series_look

        return series_look(
            fig, kind, "experiment", {exp_id: steps} if steps else {}, order=[exp_id], names={exp_id: name}, basis=self.rate_match_by,
            connect=self.connect_steps,
        )

    def one_c_infos(self) -> list[tuple[str, Any]]:
        """``[(name, OneC)]`` of the open experiment (what the C-rate label formats need: its 1C)."""
        return [(e.name, e.one_c) for e in self.one_c_entries()]

    def one_c_entries(self) -> list[Any]:
        """The 1C of the open experiment (``cycling_render.OneCEntry``): what the "1C = … mA" field shows and edits."""
        from kabal.ui.cycling_render import one_c_entries

        return one_c_entries(self.catalog, [self.active_experiment_id] if self.active_experiment_id else [])

    def current_density_available(self) -> bool:
        """True when the open experiment has an electrode area (the current density needs it)."""
        exp = self.catalog.get_experiment(self.active_experiment_id) if (self.catalog and self.active_experiment_id) else None
        return bool(exp and exp.get("area_cm2"))

    def _sync_current_options(self, steps: list[Any]) -> None:
        """Offer the open experiment's steps in both Current sections (hidden with fewer than two steps)."""
        options = step_options([steps]) if len(steps) >= 2 else []  # (label, key, tooltip): programmed current, exact values in the tip
        self._current_bar.set_options(options)
        if hasattr(self, "_cycling"):
            # 2026-12-01: the expanded side panel is hidden until a plot is expanded; rebuilding its chips and 1C fields on every
            # experiment open cost ~0.8 s, so they are set when the panel opens (``_expand_plot_now``) or now if it is open
            self._pending_rate_options = options
            if self.expanded_plot_key is not None:
                self._flush_expanded_rate_options()

    def _flush_expanded_rate_options(self) -> None:
        """Give the expanded side panel the rate options kept for it (``_sync_current_options``)."""
        options = getattr(self, "_pending_rate_options", None)
        if options is None or not hasattr(self, "_cycling"):
            return
        self._pending_rate_options = None
        self._cycling.set_rate_options(options)
        self._cycling.current.sync_from_host()  # the chips show the host's selection (the bar's)

    # ------------------------------------------------------------------------------------ Rate capability settings (Phase 12e)

    def _read_rate_settings(self) -> Any:
        """The open experiment's rate settings (defaults without a project or when they cannot be read; logged)."""
        from kabal.core.analysis.rate import RateSettings

        if not (self.catalog and self.active_experiment_id):
            return RateSettings()
        try:
            return self.catalog.rate_settings(self.active_experiment_id)
        except Exception:
            logger.exception("Could not read the rate settings of %s", self.active_experiment_id)
            return RateSettings()

    def _build_rate_controls(self) -> pn.Column:
        """Formation suggestion (Confirm / Not formation / Undo), cycles excluded from the step means, and the Retention choice."""
        self._rate_formation_note = pn.pane.HTML("", margin=0, css_classes=["kabal-rate-formation-note"], styles={"font-size": "12px"})
        self._rate_formation_confirm = pn.widgets.Button(
            name="Confirm formation", button_type="warning", height=28, margin=(0, 4, 0, 0), css_classes=["kabal-rate-formation-confirm"],
            description="Step 1 repeats the current of step 2: keep it as a formation step (left out of the retention reference)",
        )  # fmt: skip
        self._rate_formation_reject = pn.widgets.Button(
            name="Not formation", button_type="default", height=28, margin=(0, 4, 0, 0), css_classes=["kabal-rate-formation-reject"],
            description="Treat step 1 as an ordinary rate step",
        )  # fmt: skip
        self._rate_formation_undo = pn.widgets.Button(
            name="Undo", button_type="light", height=28, margin=0, css_classes=["kabal-rate-formation-undo"],
            description="Back to Kabal's suggestion (amber)",
        )  # fmt: skip
        self._rate_formation_confirm.on_click(lambda _e: self._set_formation("confirmed"))
        self._rate_formation_reject.on_click(lambda _e: self._set_formation("rejected"))
        self._rate_formation_undo.on_click(lambda _e: self._set_formation("suggested"))
        self._rate_formation_row = pn.Row(
            self._rate_formation_note, self._rate_formation_confirm, self._rate_formation_reject, self._rate_formation_undo,
            visible=False, margin=(0, 0, 6, 0), styles={"align-items": "center", "gap": "6px", "flex-wrap": "wrap"},
            css_classes=["kabal-rate-formation-row"],
        )  # fmt: skip
        self._rate_exclude_input = pn.widgets.TextInput(
            name="", placeholder="e.g. 7, 13-14", width=140, height=31, margin=0, css_classes=["kabal-rate-exclude-input"],
            description="Cycles left out of the per-step mean ± sd and of the retention (stored with the experiment)",
        )  # fmt: skip
        self._rate_exclude_first = pn.widgets.Checkbox(
            name="first cycle of each step", value=False, margin=(6, 0, 0, 0), css_classes=["kabal-rate-exclude-first"],
        )
        self._rate_exclude_msg = pn.pane.HTML("", margin=0, styles={"font-size": "12px", "color": "#b91c1c"})
        self._rate_exclude_input.param.watch(self._on_rate_exclude, "value")
        self._rate_exclude_first.param.watch(self._on_rate_exclude, "value")
        self._rate_retention_btn = pn.widgets.RadioButtonGroup(
            name="", options=list(self.RATE_RETENTION_LABELS.values()), value=self.RATE_RETENTION_LABELS[self.rate_retention_mode],
            button_type="default", button_style="outline", height=31, margin=0, css_classes=["kabal-segmented", "kabal-rate-retention-btn"],
        )  # fmt: skip
        self._rate_retention_btn.param.watch(self._on_rate_retention, "value")
        label = "<span style='font-size:12px; font-weight:600; color:#5b5e64; line-height:31px; white-space:nowrap;'>{}</span>"
        return pn.Column(
            self._rate_formation_row,
            pn.Row(
                pn.pane.HTML(label.format("Exclude"), margin=0), self._rate_exclude_input, self._rate_exclude_first, self._rate_exclude_msg,
                margin=(0, 0, 6, 0), styles={"align-items": "center", "gap": "8px", "flex-wrap": "wrap"},
            ),
            pn.Row(
                pn.pane.HTML(label.format("Retention"), margin=0), self._rate_retention_btn,
                margin=(0, 0, 8, 0), styles={"align-items": "center", "gap": "8px", "flex-wrap": "wrap"},
            ),
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-rate-controls"],
        )  # fmt: skip

    def _sync_rate_controls(self, steps: list[Any]) -> None:
        """Show the open experiment's formation decision and exclusions (silently: the handlers do not react)."""
        from kabal.core.analysis.rate import ROLE_FORMATION, format_cycle_list

        settings = self._read_rate_settings()
        first = steps[0] if len(steps) >= 2 else None
        suggested = first is not None and first.role == ROLE_FORMATION and not first.role_confirmed
        confirmed = first is not None and first.role == ROLE_FORMATION and first.role_confirmed
        rejected = first is not None and settings.formation == "rejected" and first.role_confirmed
        self._rate_formation_row.visible = bool(suggested or confirmed or rejected)
        if suggested:
            text = ("<span style='background:#fef9c3; color:#854d0e; padding:2px 6px; border-radius:4px;'>Step 1 looks like formation "
                    "(step 2 repeats its current): suggestion</span>")  # fmt: skip
        elif confirmed:
            text = "<span style='color:#5b5e64;'>Step 1: formation (confirmed)</span>"
        else:
            text = "<span style='color:#5b5e64;'>Step 1: rate step (not formation)</span>"
        self._rate_formation_note.object = text
        self._rate_formation_confirm.visible = suggested
        self._rate_formation_reject.visible = suggested
        self._rate_formation_undo.visible = bool(confirmed or rejected)
        self._syncing_rate_controls = True
        try:
            typed = format_cycle_list(settings.shown_excluded())
            if self._rate_exclude_input.value != typed and not self._rate_exclude_msg.object:
                self._rate_exclude_input.value = typed
            if self._rate_exclude_first.value != settings.exclude_first_per_step:
                self._rate_exclude_first.value = settings.exclude_first_per_step
            label = self.RATE_RETENTION_LABELS.get(self.rate_retention_mode, self.RATE_RETENTION_LABELS["first_step"])
            if self._rate_retention_btn.value != label:
                self._rate_retention_btn.value = label
        finally:
            self._syncing_rate_controls = False

    def _save_rate_settings(self, settings: Any) -> None:
        if not (self.catalog and self.active_experiment_id):
            return
        try:
            self.catalog.set_rate_settings(self.active_experiment_id, settings)
        except Exception as exc:
            logger.exception("Could not save the rate settings of %s", self.active_experiment_id)
            self._rate_exclude_msg.object = html.escape(f"Not saved: {exc}")
            return
        self.refresh_stars()
        self._rerender_active_plots()

    def _set_formation(self, state: str) -> None:
        """Confirm / reject Kabal's formation suggestion for step 1, or go back to the suggestion."""
        from dataclasses import replace

        self._save_rate_settings(replace(self._read_rate_settings(), formation=state))

    def _on_rate_exclude(self, _event: Any) -> None:
        """The typed cycles (``7, 13-14``) and the first-cycle box: stored with the experiment; a typo is shown, nothing saved."""
        from dataclasses import replace

        from kabal.core.analysis.rate import parse_cycle_list

        if getattr(self, "_syncing_rate_controls", False) or self._updating_view_controls:
            return
        try:
            cycles = parse_cycle_list(self._rate_exclude_input.value or "")
        except ValueError as exc:
            self._rate_exclude_msg.object = html.escape(str(exc))
            return
        self._rate_exclude_msg.object = ""
        current = self._read_rate_settings()
        # typed in the shown numbering, stored in the file's; cycles hidden by the renumbering stay excluded
        hidden = tuple(c for c in current.excluded_cycles if c > 0 and c - current.shift < 1)
        stored = tuple(sorted({*hidden, *(current.file_cycle(c) for c in cycles)}))
        settings = replace(current, excluded_cycles=stored, exclude_first_per_step=bool(self._rate_exclude_first.value))
        self._save_rate_settings(settings)

    def _on_rate_retention(self, event: Any) -> None:
        """Retention vs the first step, or within each step (a view choice: the ☆ stores it in the panel)."""
        if getattr(self, "_syncing_rate_controls", False) or self._updating_view_controls:
            return
        mode = next((k for k, v in self.RATE_RETENTION_LABELS.items() if v == event.new), "first_step")
        if mode == self.rate_retention_mode:
            return
        self.rate_retention_mode = mode
        if self.on_view_settings_changed:
            self.on_view_settings_changed()
        self.refresh_stars()
        self._rerender_active_plots()

    @staticmethod
    def _rate_table_html(rows: list[Any], unit: str, retention_mode: str = "first_step") -> str:
        """The step table of the Rate capability card: step, role, current, C-rate, cycles (and those excluded), mean ± sd, retention."""
        if not rows:
            return ""
        from kabal.core.analysis.rate import LOW_CAPACITY_NOTE, format_c_rate, format_c_rate_exact, step_current_text
        from kabal.core.formatting import format_sig_figs

        muted = "<div style='font-size:11px; color:#5b5e64;'>{}</div>"

        head = "".join(
            f"<th style='text-align:left; padding:4px 8px; font-weight:600; color:#5b5e64; border-bottom:1px solid #e3e1dc; white-space:nowrap;'>{h}</th>"
            for h in ("Step", "Current", "C-rate", "Cycles", f"Mean ± sd ({unit})", "Retention")
        )
        body = []
        for r in rows:
            st = r.step
            role = {"recovery": "recovery", "post_rate": "post-rate", "formation": "formation"}.get(st.role, "")
            if st.role == "formation" and not st.role_confirmed:  # a suggestion until confirmed (Phase 12e)
                role = "<span class='kabal-formation-suggested' style='background:#fef9c3; color:#854d0e; padding:0 4px; border-radius:3px;'>formation?</span>"
            excl = muted.format("excluded " + html.escape(", ".join(str(c) for c in r.excluded))) if r.excluded else ""
            word = NO_CAPACITY_NOTE if st.no_capacity else (LOW_CAPACITY_NOTE if st.low_capacity else "")
            note = f"<div style='color:#64748b; font-style:italic;'>{html.escape(word)}</div>" if word else ""
            measured = muted.format("measured " + html.escape(format_current(st.current_A)))
            exact = muted.format(html.escape(format_c_rate_exact(st.c_rate))) if st.c_rate else ""
            mean = format_sig_figs(r.mean, 4) if r.mean is not None else "—"
            sd = f" ± {format_sig_figs(r.sd, 3)}" if r.sd is not None else ""
            ret = (
                f"{r.retention_pct:.1f} %" if r.retention_pct is not None
                else ("not used" if (st.role == "post_rate" and retention_mode == "first_step") else "—")
            )  # fmt: skip
            warn = f" <span title='{html.escape(' '.join(st.warnings))}' style='color:#b45309;'>⚠</span>" if st.warnings else ""
            body.append(
                f"<tr class='kabal-rate-step-row' data-role='{st.role}'>"
                f"<td style='padding:4px 8px;'>{st.index}{(' · <i>' + role + '</i>') if role else ''}{warn}</td>"
                f"<td style='padding:4px 8px; font-family:monospace;'>{html.escape(step_current_text(st))}{measured}</td>"
                f"<td style='padding:4px 8px; font-family:monospace;'>{html.escape(format_c_rate(st.c_rate)) if st.c_rate else '—'}{exact}</td>"
                f"<td style='padding:4px 8px;'>{st.start_cycle}–{st.end_cycle} ({st.n_cycles}){excl}</td>"
                f"<td style='padding:4px 8px; font-family:monospace;'>{mean}{sd}{note}</td>"
                f"<td style='padding:4px 8px; font-family:monospace;'>{ret}</td></tr>"
            )
        retention_note = (
            "Retention: last ÷ first included cycle of each step (the fade at each rate). Mean ± sd without the excluded cycles."
            if retention_mode == "step_first_cycle"
            else "Retention: step mean ÷ mean of the first rate step. Post-rate steps are shown separately and never used for recovery "
            "or retention. Mean ± sd without the excluded cycles."
        )
        one_c = "" if any(r.step.c_rate for r in rows) else (
            "<div style='margin-top:8px; font-size:12px; color:#854d0e;'>1C unknown: set the theoretical capacity of the composition "
            "(Project ▾ Composition dictionary) or of this experiment to show C-rates.</div>"
        )  # fmt: skip
        return (
            "<table style='border-collapse:collapse; font-size:13px; width:100%;'>"
            f"<thead><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"
            f"<div style='margin-top:6px; font-size:12px; color:#5b5e64;'>{retention_note}</div>"
            f"{one_c}"
        )

    def restore_view_settings(self, settings: dict[str, Any]) -> None:
        """Restore view settings (cycles, direction, units) from persisted session."""
        if not settings:
            return
        if "capacity_mode" in settings:
            cm = settings["capacity_mode"]
            self.capacity_mode = cm
            if cm == "nominal":
                self._unit_mode_btn.value = "mAh"
            elif cm == "specific":
                self._unit_mode_btn.value = "mAh/g"
            elif cm == "areal":
                self._unit_mode_btn.value = "mAh/cm²"

        if "direction_mode" in settings:
            dm = settings["direction_mode"]
            if dm in ["Both", "Charge", "Discharge"]:
                self.direction_mode = dm
                self._direction_mode_btn.value = dm

        if "cycle_mode" in settings:
            cy_m = settings["cycle_mode"]
            if cy_m in ["All", "First", "Last", "One", "Pick..."]:
                self.cycle_mode = cy_m
                self._cycle_mode_btn.value = cy_m
                self._update_cycle_stepper_visibility()

        if "current_single_cycle" in settings:
            self.current_single_cycle = int(settings["current_single_cycle"])
            self._update_cycle_stepper_label()

        if "pick_cycle_spec" in settings:
            self.pick_cycle_spec = str(settings["pick_cycle_spec"])
            self._pick_input.value = self.pick_cycle_spec

        if "branches" in settings:  # round 1123c: "Same for both" | "Separate" with its Charge / Discharge picks
            self.restore_branches(settings["branches"])

    def restore_branches(self, raw: Any) -> None:
        """Set the branch selection saved with the session (missing / invalid = "Same for both"), show it in the bar and the side panel,
        and redraw when it changed."""
        from kabal.core.analysis.branch_cycles import from_settings

        sel = from_settings(raw)
        before = host_branches(self)
        self.branch_mode, self.branch_charge, self.branch_discharge = sel.mode, sel.charge, sel.discharge
        if hasattr(self, "_cycling"):
            self._cycling.sync_branches()
            self._cycling.sync_cycle_visibility()
        self._sync_branch_chip()
        if sel != before and self.active_experiment_id:
            try:
                self._rerender_active_plots()
            except Exception:
                logger.exception("Could not redraw after restoring the branch selection")

    def _init_actions_bar(self) -> None:
        """Initialize experiment-level action buttons."""
        self._create_fig_btn = pn.widgets.Button(
            name="Create figure",
            button_type="primary",
            width=130,
            margin=0,
            css_classes=["kabal-btn-primary", "kabal-create-fig-btn"],
            styles={"font-weight": "600"},
        )
        self._view_table_btn = pn.widgets.Button(
            name="View cycle table",
            button_type="default",
            width=140,
            margin=0,
            css_classes=["kabal-btn-secondary", "kabal-view-table-btn"],
            styles={"font-weight": "600"},
        )
        self._add_comp_btn = pn.widgets.Button(
            name="Add to comparison",
            button_type="default",
            width=160,
            margin=0,
            css_classes=["kabal-btn-secondary", "kabal-add-comp-btn"],
            styles={"font-weight": "600"},
        )

        if self.on_create_figure_requested:
            self._create_fig_btn.on_click(lambda _e: self.on_create_figure_requested())

        self._view_table_btn.on_click(lambda _e: run_busy(self._trigger_view_cycle_table, label="Loading cycle table…"))

        def on_add_comp(_e: Any) -> None:
            if self.active_experiment_id and self.on_add_to_comparison:
                self.on_add_to_comparison(self.active_experiment_id)

        self._add_comp_btn.on_click(on_add_comp)

    def _update_cycle_stepper_visibility(self) -> None:
        """Toggle cycle stepper or picker input visibility."""
        if self.cycle_mode == "One":
            self._stepper_box.visible = True
            self._pick_input.visible = False
        elif self.cycle_mode == "Pick...":
            self._stepper_box.visible = False
            self._pick_input.visible = True
        else:
            self._stepper_box.visible = False
            self._pick_input.visible = False

    def _update_cycle_stepper_label(self) -> None:
        """Update the text label between the stepper buttons."""
        self._sync_stepper_labels()

    def _sync_stepper_labels(self) -> None:
        """Keep stepper labels in sync across main controls and expanded side panel."""
        lbl_text = (
            f"<span style='font-family: \"IBM Plex Mono\", monospace; font-size: 13px; font-weight: 500; padding: 0 4px;'>"
            f"Cycle {self.current_single_cycle} of {self.max_available_cycle}{' in each step' if self.cycles_within_steps else ''}</span>"
        )
        self._cycle_stepper_label.object = lbl_text
        if hasattr(self, "_cycling"):
            self._cycling.refresh_cycle_label()

    def _create_missing_mass_placeholder(self) -> pn.Row:
        """The hint under a plot while the active mass is missing: the plot shows the absolute capacity (mAh) and this small muted line with a
        link-style button offers to add the mass (docs/ui_style.md: a missing input never blocks the plot)."""
        hint = pn.pane.HTML(
            "<span style='font-size:12px; color:#5b5e64;'>Add active mass to show mAh/g</span>", margin=0, css_classes=["kabal-missing-mass-hint"]
        )
        add_mass_btn = pn.widgets.Button(
            name="Add mass",
            button_type="light",
            css_classes=["kabal-add-mass-btn", "kabal-link-btn"],
            stylesheets=[LINK_BUTTON_CSS],
            margin=0,
            height=22,
        )

        def _on_add_mass(_e: Any) -> None:
            if get_busy_controller().is_busy:
                return
            if self.on_edit_experiment_requested:
                self.on_edit_experiment_requested("mass")

        add_mass_btn.on_click(_on_add_mass)
        return pn.Row(
            hint, add_mass_btn, styles={"align-items": "center", "gap": "4px", "flex-wrap": "nowrap"},
            css_classes=["kabal-missing-mass-placeholder"], visible=False, margin=0,
        )  # fmt: skip

    def _init_expanded_container(self) -> None:
        """Initialize the full-screen expanded plot view with side controls panel."""
        # ☆ of the expanded plot, and the Update panel / Cancel box while a dashboard panel is edited (the app's banner is
        # hidden behind this full-screen view). The side panel is the one shared with the Compare view (ui/expanded_panel.py).
        self._expanded_star = StarButton(
            lambda with_prov: self.to_plot_spec(self._expanded_spec_kind(), with_prov), lambda: self.dashboard_hooks
        )
        self._star_buttons.append(self._expanded_star)
        self._expanded_star.with_export(lambda: self._expanded_plot_pane, lambda: self._STYLE_LABEL_OF_CARD.get(self.expanded_plot_key or "", "Plot"))
        chrome = ExpandedChrome(
            on_close=self.collapse_expanded_plot, star=self._expanded_star, get_edit_hooks=lambda: self.edit_hooks
        )
        c = CyclingControls(self, self._on_expanded_change, self._on_dqdv_fields_edit)
        self._expanded_chrome, self._cycling = chrome, c
        # the names the tests, the spec capture and the cards use
        self._expanded_close_btn, self._expanded_edit_text, self._expanded_edit_box = (
            chrome.close_btn,
            chrome.edit_text,
            chrome.edit_box,
        )
        self._expanded_update_btn, self._expanded_cancel_btn, self._expanded_title_pane = (
            chrome.update_btn,
            chrome.cancel_btn,
            chrome.title_pane,
        )
        self._exp_cycle_mode_btn, self._exp_prev_cycle_btn, self._exp_next_cycle_btn = (
            c.cycle_mode_btn,
            c.prev_btn,
            c.next_btn,
        )
        self._exp_cycle_label, self._exp_stepper_box, self._exp_pick_input = c.cycle_label, c.stepper_box, c.pick_input
        self._exp_direction_mode_btn, self._exp_unit_mode_btn, self._exp_grid_checkbox = (
            c.direction_btn,
            c.unit_btn,
            c.grid_chk,
        )
        self._exp_show_peaks_toggle, self._exp_prom_slider, self._exp_max_peaks_slider = (
            c.peaks_toggle,
            c.prom_slider,
            c.max_peaks_slider,
        )
        self._exp_peaks_table_pane, self._exp_peaks_card, self._exp_peaks_box = (
            c.peaks_table_pane,
            c.peaks_card,
            c.peaks_box,
        )
        self._exp_dqdv_fields, self._exp_dqdv_box, self._exp_cycling_box = c.dqdv_fields, c.dqdv_box, c.box

        side_panel = chrome.build(c.box, self._expand_bridge)

        # Plot wrapper and area
        self._expanded_plot_wrapper = pn.Column(
            self._expanded_plot_pane,
            self._expanded_current_note,
            self._expanded_missing_mass,
            self._size_probes["expanded"],
            css_classes=["kabal-expanded-plot-wrapper"],
            stylesheets=[EXPANDED_PLOT_WRAPPER_CSS],
            styles={
                "aspect-ratio": "4 / 3",
                "width": "min(calc(100vw - 360px), calc((100vh - 40px) * 4 / 3))",
                "height": "min(calc(100vh - 40px), calc((100vw - 360px) * 3 / 4))",
                "max-width": "100%",
                "max-height": "100%",
                "display": "flex",
                "align-items": "center",
                "justify-content": "center",
                "box-sizing": "border-box",
                "margin": "auto",
            },
            margin=0,
        )
        plot_area = pn.Column(
            self._expanded_plot_wrapper,
            css_classes=["kabal-expanded-plot-area"],
            stylesheets=[EXPANDED_PLOT_AREA_CSS],
            styles={
                "flex": "1 1 auto",
                "width": "calc(100vw - 360px)",
                "height": "100%",
                "display": "flex",
                "align-items": "center",
                "justify-content": "center",
                "overflow": "hidden",
                "box-sizing": "border-box",
            },
            sizing_mode="stretch_both",
            margin=0,
        )

        self._expanded_plot_area = plot_area
        self._generic_expanded = [side_panel, plot_area]
        self._expanded_container.clear()
        self._expanded_container.extend(self._generic_expanded)

    def _show_expanded_container(self, children: list[Any]) -> None:
        """Show the full-screen overlay with ``children`` and hide the grid (one overlay mechanism for every Expand)."""
        if list(self._expanded_container.objects) != list(children):
            self._expanded_container.clear()
            self._expanded_container.extend(children)
        self._expanded_container.styles = {
            "position": "fixed",
            "top": "0",
            "left": "0",
            "width": "100vw",
            "height": "100vh",
            "z-index": "10000",
            "background": "#ffffff",
            "box-sizing": "border-box",
            "padding": "20px",
            "margin": "0",
            "overflow": "hidden",
            "display": "flex",
            "flex-direction": "row",
            "gap": "20px",
            "pointer-events": "auto",
            "visibility": "visible",
        }
        self._expanded_container.css_classes = ["kabal-fullscreen-overlay"]
        self._grid_flex.visible = False
        self._actions_bar_pane.visible = False
        self._control_bar_pane.visible = False
        self._summary_card_pane.visible = False
        self._sample_pane.visible = False
        self._expanded_container.visible = True

    def _hide_expanded_container(self) -> None:
        self._expanded_container.visible = False
        self._expanded_container.css_classes = ["kabal-expanded-container-hidden"]
        self._expanded_container.styles = {
            "display": "none",
            "position": "static",
            "width": "0px",
            "height": "0px",
            "z-index": "-10000",
            "pointer-events": "none",
            "visibility": "hidden",
        }
        sample = self.in_sample_mode
        self._grid_flex.visible = not sample
        self._actions_bar_pane.visible = not sample
        self._control_bar_pane.visible = not sample
        self._summary_card_pane.visible = not sample
        self._sample_pane.visible = sample

    def _open_eis_workspace(self) -> None:
        """Show the EIS workspace in the overlay (called by ``EISWorkspace.open``)."""

        def _apply() -> None:
            self.expanded_plot_key = "eis"
            self._show_expanded_container([self._eis_ws.layout])

        _safe_execute(_apply)

    def _expand_plot(self, plot_key: str, title: str) -> None:
        """Switch to full screen expanded single-plot view for the chosen plot (EIS and DRT open the workspace)."""
        if plot_key in ("eis", "drt"):
            self._eis_ws.open("DRT" if plot_key == "drt" else None)
            return

        run_busy(lambda: self._expand_plot_now(plot_key, title), label="Expanding plot…")

    def _expanded_spec_kind(self) -> str:
        """The PlotSpec kind of the plot shown expanded (raises ``SpecCaptureError`` when it has no dashboard recipe)."""
        kind = {"profiles": "profile", "dqdv": "dqdv", "efficiency": "capacity_ce", "retention": "retention"}.get(
            self.expanded_plot_key or ""
        )
        if kind is None:
            raise spec_capture.SpecCaptureError("This plot cannot be added to a dashboard yet.")
        return kind

    #: the expanded card -> the PlotSpec kind whose manual curve colours it shows (Phase 8d F2)
    _STYLE_KIND_OF_CARD: ClassVar[dict[str, str]] = {
        "profiles": "profile", "dqdv": "dqdv", "efficiency": "capacity_ce", "retention": "retention", "rate": "rate_summary",
    }  # fmt: skip

    _STYLE_LABEL_OF_CARD: ClassVar[dict[str, str]] = {
        "profiles": "Voltage profile", "dqdv": "dQdV", "efficiency": "Capacity and CE", "retention": "Retention", "rate": "Rate capability",
    }  # fmt: skip

    def _expanded_style_kind(self) -> str:
        return self._STYLE_KIND_OF_CARD.get(self.expanded_plot_key or "", "")

    def range_pane(self) -> StyledPlotly:
        """The pane of the expanded plot (its Plot Options set the axis ranges of that plot kind; Phase 8d review round)."""
        return self._expanded_plot_pane

    def show_edit_box(self, text_html: str | None) -> None:
        """The Update panel / Cancel box of the expanded view (``None`` hides it); the app calls it while a panel is edited."""
        self._edit_box_html = text_html  # an XRD card built later (the Edit round trip of an XRD panel) shows it when it appears

        _safe_execute(
            lambda: [
                chrome.show_edit_box(text_html)
                for chrome in (self._expanded_chrome, self._eis_ws.chrome, *([self._xrd.chrome] if self._xrd.built else []))
            ]
        )

    # ------------------------------------------------------------------------------ shared side panel (ui/expanded_panel.py)

    #: the cards (and their Analyze views) that name the current in a muted footer note
    _CURRENT_NOTE_KEYS: ClassVar[tuple[str, ...]] = ("profiles", "dqdv", "efficiency", "retention")

    #: Phase 12e: the Retention choice of the Rate capability card <-> ``core.analysis.rate.RETENTION_MODES``
    RATE_RETENTION_LABELS: ClassVar[dict[str, str]] = {"first_step": "vs first step", "step_first_cycle": "vs each step's first cycle"}

    #: expanded_plot_key -> the plot kind the shared side panel shows the options of
    _EXPANDED_KIND: ClassVar[dict[str, str]] = {
        "profiles": "profile",
        "dqdv": "dqdv",
        "efficiency": "capacity_ce",
        "retention": "retention",
        "rate": "rate_summary",
    }

    @property
    def min_available_cycle(self) -> int:
        return self.available_cycles[0] if self.available_cycles else 1

    def controls_locked(self) -> bool:
        """True while a loaded state is shown in the controls (the side panel's handlers must not report it)."""
        return self._updating_view_controls

    def _mirror(self, widget_name: str, value: Any) -> None:
        """Show ``value`` in the card control ``widget_name`` without its handler reacting."""
        widget = getattr(self, widget_name, None)
        if widget is None or widget.value == value:
            return
        before, self._updating_view_controls = self._updating_view_controls, True
        try:
            widget.value = value
        finally:
            self._updating_view_controls = before

    def _sync_reference_controls(self) -> None:
        """The Retention box of the expanded panel shows this experiment's reference (amber while suggested / unconfirmed)."""
        cyc = getattr(self, "_cycling", None)
        if cyc is not None:
            cyc.sync_reference(self.retention_ref)

    def numbering_experiments(self) -> list[tuple[str, str]]:
        """The experiment whose cycles the "Treat cycle N as cycle 1" row numbers (the one shown)."""
        from kabal.core.linking import format_base_experiment_label

        eid = self.active_experiment_id
        exp = self.catalog.get_experiment(eid) if (eid and self.catalog is not None) else None
        return [(eid, format_base_experiment_label(exp, eid))] if (eid and exp) else []

    def set_first_cycle(self, exp_id: str, cycle: int, confirmed: bool) -> None:
        """The first cycle of ``exp_id`` was stored (``ui/cycle_numbering``): every plot is drawn again with the new numbering."""
        logger.info("Cycle numbering of %s changed: first cycle %s", exp_id, cycle)
        run_busy(lambda: self.refresh(), label="Renumbering cycles…")

    def set_experiment_reference(self, cycle: int | None, confirmed: bool) -> None:
        """Store the experiment's retention reference cycle (``None``: forget it, the suggestion applies again) and redraw."""
        from kabal.ui.retention_reference import set_stored_reference

        eid = self.active_experiment_id
        if not eid or self.catalog is None:
            return
        set_stored_reference(self.catalog, eid, cycle, confirmed)
        logger.info("Retention reference of %s: %s (%s)", eid, cycle or "suggestion", "confirmed" if confirmed else "cleared")
        self._on_expanded_change("retention")

    def _on_expanded_change(self, key: str) -> None:
        """A control of the expanded side panel changed (the panel already set the state): mirror it in the cards, redraw."""
        if key == "cycle_mode":
            self._mirror("_cycle_mode_btn", self.cycle_mode)
            self._update_cycle_stepper_visibility()
        elif key == "cycle_step":
            self._update_cycle_stepper_label()
            self._sync_stepper_labels()
        elif key == "pick":
            self._mirror("_pick_input", self.pick_cycle_spec)
        elif key == "direction":
            self._mirror("_direction_mode_btn", self.direction_mode)
        elif key == "units":
            self._mirror("_unit_mode_btn", units_of(self.capacity_mode))
        elif key == "rate":
            self._current_bar.sync_from_host()
        elif key == "branches":
            self._sync_branch_chip()
        elif key in ("peaks_toggle", "prominence", "max_peaks"):
            self._mirror("_card_dqdv_peaks_toggle", self.show_dqdv_peaks)
            self._mirror("_card_dqdv_prom_slider", self.dqdv_peak_prominence)
            self._mirror("_card_dqdv_max_peaks_slider", self.dqdv_max_peaks)
            for name in ("_card_dqdv_prom_slider", "_card_dqdv_max_peaks_slider", "_card_dqdv_params_row"):
                widget = getattr(self, name, None)
                if widget is not None:
                    widget.visible = self.show_dqdv_peaks
        if key in ("cycle_mode", "cycle_step", "pick", "direction", "units", "branches") and self.on_view_settings_changed:
            self.on_view_settings_changed()  # 1123c: the branches are saved with the session too
        labels = {
            "cycle_mode": "Updating cycles…", "cycle_step": "Updating cycle…", "pick": "Updating cycles…", "direction": "Updating direction…",
            "grid": "Updating grid…", "peaks_toggle": "Updating peaks…", "prominence": "Updating prominence…", "max_peaks": "Updating max peaks…",
            "ce": "Updating Capacity & CE…", "retention": "Updating retention…", "rate": "Updating currents…",
            "branches": "Updating branches…", "show_all_cycles": "Updating cycles…",
        }  # fmt: skip
        if key == "show_all_cycles":
            _safe_execute(self._sync_cycle_cap_controls)
        if key == "units":
            run_busy(lambda: self.refresh(), label="Computing capacity…")
        else:
            run_busy(lambda: self._rerender_active_plots(), label=labels.get(key, "Updating plot…"))

    def expand_plot_for_edit(self, plot_key: str) -> None:
        """Open the expanded view of a card (called inside a busy task by the Edit round trip of a dashboard panel)."""
        self._expand_plot_now(plot_key, _CARD_TITLES.get(plot_key, plot_key))

    def collapse_expanded_quiet(self) -> None:
        """Leave the expanded state without rendering (the app is about to show another view)."""
        self.expanded_plot_key = None
        self._expand_bridge.active = False
        if self._xrd.built:
            self._xrd.scan_view.end_spec_edit()
            self._xrd.is_open = False
            self._xrd.bridge.active = False

        def _apply() -> None:
            self._expanded_chrome.show_edit_box(None)
            if self._xrd.built:
                self._xrd.chrome.show_edit_box(None)
            self._hide_expanded_container()

        _safe_execute(_apply)

    def _expand_plot_now(self, plot_key: str, title: str) -> None:
        """The work of Expand (inside a busy task)."""

        def _do_expand() -> None:
            self.expanded_plot_key = plot_key
            self._expand_bridge.active = True

            def _apply():
                self._expanded_chrome.set_title(f"{title} (Expanded)")
                self._expanded_plot_wrapper.stylesheets = [EXPANDED_PLOT_WRAPPER_CSS]
                self._expanded_plot_area.styles = {
                    **self._expanded_plot_area.styles,
                    "flex-direction": "column",
                    "gap": "0px",
                }
                self._expanded_plot_wrapper.styles.update(
                    {
                        "aspect-ratio": "4 / 3",
                        "width": "min(calc(100vw - 360px), calc((100vh - 40px) * 4 / 3))",
                        "height": "min(calc(100vh - 40px), calc((100vw - 360px) * 3 / 4))",
                    }
                )
                self._flush_expanded_rate_options()
                self._cycling.sync_from_host()
                self._cycling.set_kind(self._EXPANDED_KIND.get(plot_key, "profile"))

                # Copy current figure
                if plot_key == "profiles":
                    fig = self._profiles_pane.object
                elif plot_key == "dqdv":
                    fig = self._dqdv_pane.object
                elif plot_key == "retention":
                    fig = self._retention_pane.object
                elif plot_key == "rate":
                    fig = self._rate_pane.object
                else:
                    fig = self._efficiency_pane.object

                if fig is not None:
                    fig.update_layout(autosize=True)
                    self._expanded_plot_pane.object = fig

                self._show_expanded_container(self._generic_expanded)
                self._expanded_star.refresh()

            _safe_execute(_apply)
            self._rerender_active_plots()

        _do_expand()

    def collapse_expanded_plot(self) -> None:
        """Collapse the full screen expanded plot or the EIS workspace back to the grid."""

        def _do_collapse() -> None:
            self.expanded_plot_key = None
            self._expand_bridge.active = False
            self._eis_ws.close()
            if self._xrd.built and self._xrd.is_open:
                self._xrd.close_workspace()

            def _apply():
                self._expanded_plot_wrapper.stylesheets = [EXPANDED_PLOT_WRAPPER_CSS]
                self._expanded_plot_area.styles = {
                    **self._expanded_plot_area.styles,
                    "flex-direction": "column",
                    "gap": "0px",
                }
                self._hide_expanded_container()

            _safe_execute(_apply)
            self._rerender_active_plots()
            self._render_eis_plot()

        run_busy(_do_collapse, label="Restoring 3 plots…")

    def _render_all_plots(self, df: pd.DataFrame | None, exp: dict[str, Any]) -> None:
        """Render the cycling plots, then the EIS card.

        Inside a busy task (a live session) the EIS card is deferred until the task ends: the overlay is gone and the
        cycling plots are visible while the card shows a lightweight placeholder and fills in right after. Without a
        session (unit tests) everything runs inline, in the same order as before.
        """
        self._rerender_active_plots(df=df, exp=exp)
        self._eis_defer_token += 1
        if not self.eis_spectra or os.environ.get("KABAL_DEFER_EIS") == "off":
            # nothing to compute (hide the card at once, no stale card of the previous experiment), or the switch that
            # restores the single-step render (diagnostics: compare with and without the deferral)
            self._render_eis_plot(exp=exp)
            return
        token = self._eis_defer_token
        exp_id = self.active_experiment_id

        def _render_later() -> None:
            if token != self._eis_defer_token or exp_id != self.active_experiment_id:
                return  # another experiment was opened meanwhile: its own render is (or will be) in charge
            self._render_eis_plot(exp=exp)

        get_busy_controller().run_after_busy(_render_later, "Loading EIS spectra…", on_defer=self._show_eis_placeholder)

    def _show_eis_placeholder(self) -> None:
        """Show the skeleton in the EIS card (when the experiment has spectra) until its plot is rendered."""
        if not self.eis_spectra:
            return

        def _apply() -> None:
            self._eis_placeholder = True
            self._eis_pane.object = None
            self._eis_loading.visible = True
            self._eis_card.visible = True
            self._grid_row_eis.visible = True

        _safe_execute(_apply)

    def _flip_scale(self, kind: str) -> None:
        """The chip of a card: switch its plot between against the reference electrode and against Li+/Li, and draw it again."""
        current = self.plot_scales.get(kind) or pscale.get_default()
        self.plot_scales[kind] = pscale.SCALE_REFERENCE if current == pscale.SCALE_LI else pscale.SCALE_LI
        run_busy(self.refresh, label="Changing the potential scale…")

    def _sync_scale_chips(self, figures: dict[str, Any]) -> None:
        """Show each chip when its figure has a potential axis, naming the scale the axis is on."""
        for kind, chip in self._scale_chips.items():
            fig = figures.get(kind)
            label = ""
            layout = getattr(fig, "layout", None)
            for axis in (getattr(layout, "yaxis", None), getattr(layout, "xaxis", None)):
                m = re.search(r"\(V vs ([^)]+)\)", getattr(getattr(axis, "title", None), "text", None) or "")
                if m:
                    label = m.group(1)
                    break
            chip.visible = bool(label)
            if label:
                overridden = kind in self.plot_scales
                chip.name = f"V vs {label} ⇄"
                chip.button_type = "primary" if overridden else "default"
                chip.description = "Potential scale of this plot: click to switch between against the reference electrode and against Li+/Li. " + (
                    "This plot overrides the project default." if overridden else "Following the project default."
                )

    def _build_plot_card(
        self,
        title: str,
        plot_key: str,
        plot_pane: pn.pane.Plotly,
        missing_mass_pane: pn.Column,
        loading_pane: pn.pane.HTML | None = None,
        is_row2: bool = False,
    ) -> pn.Column:
        """Build a responsive card for one of the three plots matching Clean Laboratory mockup."""
        # Title (left)
        title_pane = pn.pane.HTML(
            f"<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;' title='{title}'>{title}</h2>",
            align="center",
            margin=0,
            css_classes=["kabal-plot-card-title"],
            styles={"min-width": "0", "flex": "1 1 auto", "overflow": "hidden"},
        )

        expand_btn = pn.widgets.Button(
            name="⤢ Analyze",
            button_type="default",
            description="Analyze: open the expanded view with all the settings",
            css_classes=["kabal-expand-btn"],
            stylesheets=[ANALYZE_CSS],
            align="center",
            margin=0,
        )
        expand_btn.on_click(lambda _e, k=plot_key, t=title: self._expand_plot(k, t))

        spec_kind = {
            "profiles": "profile", "dqdv": "dqdv", "efficiency": "capacity_ce", "retention": "retention", "rate": "rate_summary",
        }.get(plot_key)  # fmt: skip
        star = None
        if spec_kind is not None:
            star = StarButton(
                lambda with_prov, k=spec_kind: self.to_plot_spec(k, with_prov), lambda: self.dashboard_hooks
            )
            self._star_buttons.append(star)
            star.with_export(lambda p=plot_pane: p, title)  # ⤓ Export (Phase 8d F3)

        if plot_key == "dqdv":
            self._card_dqdv_peaks_toggle = pn.widgets.Switch(
                name="",
                value=self.show_dqdv_peaks,
                width=40,
                align="center",
                margin=0,
                css_classes=["kabal-peaks-switch"],
            )
            right_controls = pn.Row(  # the Peaks switch (and every dQ/dV setting) lives in the expanded view only
                *([star.widget, star.export.widget] if star else []),
                expand_btn,
                styles={"align-items": "center", "gap": "8px", "flex": "0 0 auto"},
                align="center",
                margin=0,
            )
        else:
            right_controls = pn.Row(
                *([star.widget, star.export.widget] if star else []),
                expand_btn,
                styles={"align-items": "center", "gap": "8px", "flex": "0 0 auto"},
                align="center",
                margin=0,
            )

        if spec_kind in POTENTIAL_KINDS:
            chip = pn.widgets.Button(
                name="V vs ⇄", button_type="default", visible=False, align="center", margin=0, height=28,
                css_classes=["kabal-scale-chip"], styles={"font-size": "12px"},
            )  # fmt: skip
            chip.on_click(lambda _e, k=spec_kind: self._flip_scale(k))
            self._scale_chips[spec_kind] = chip
            right_controls.insert(0, chip)  # in the existing header row, next to ☆ and Expand

        card_header = pn.Row(
            title_pane,
            pn.Spacer(sizing_mode="stretch_width"),
            right_controls,
            sizing_mode="stretch_width",
            styles={
                "align-items": "center",
                "justify-content": "space-between",
                "gap": "8px",
                "flex-wrap": "nowrap",
                "width": "100%",
                "min-height": "36px",
                "flex": "0 0 auto",
            },
            margin=(0, 0, 8, 0),
            css_classes=["kabal-plot-card-header"],
        )

        elements: list[pn.viewable.Viewable] = [card_header]
        if plot_key == "dqdv":
            self._card_dqdv_prom_slider = pn.widgets.FloatSlider(
                name="Min prominence",
                start=0.01,
                end=0.20,
                step=0.01,
                value=self.dqdv_peak_prominence,
                width=140,
                visible=self.show_dqdv_peaks,
                margin=0,
            )
            self._card_dqdv_max_peaks_slider = pn.widgets.IntSlider(
                name="Max peaks / trace",
                start=1,
                end=10,
                step=1,
                value=self.dqdv_max_peaks,
                width=130,
                visible=self.show_dqdv_peaks,
                margin=0,
            )

            def _on_card_peaks_toggle(event: Any) -> None:
                if self._updating_view_controls:
                    return
                self.show_dqdv_peaks = bool(event.new)
                self._updating_view_controls = True
                try:
                    if hasattr(self, "_exp_show_peaks_toggle"):
                        self._exp_show_peaks_toggle.value = self.show_dqdv_peaks
                finally:
                    self._updating_view_controls = False
                self._card_dqdv_prom_slider.visible = self.show_dqdv_peaks
                self._card_dqdv_max_peaks_slider.visible = self.show_dqdv_peaks
                self._card_dqdv_params_row.visible = self.show_dqdv_peaks
                if hasattr(self, "_exp_prom_slider"):
                    self._exp_prom_slider.visible = self.show_dqdv_peaks
                if hasattr(self, "_exp_max_peaks_slider"):
                    self._exp_max_peaks_slider.visible = self.show_dqdv_peaks
                if hasattr(self, "_exp_peaks_card"):
                    self._exp_peaks_card.visible = self.show_dqdv_peaks
                run_busy(lambda: self._rerender_active_plots(), label="Updating peaks…")

            self._card_dqdv_peaks_toggle.param.watch(_on_card_peaks_toggle, "value")

            def _on_card_prom_change(event: Any) -> None:
                if self._updating_view_controls:
                    return
                self.dqdv_peak_prominence = float(event.new)
                self._updating_view_controls = True
                try:
                    if hasattr(self, "_exp_prom_slider"):
                        self._exp_prom_slider.value = self.dqdv_peak_prominence
                finally:
                    self._updating_view_controls = False
                run_busy(lambda: self._rerender_active_plots(), label="Updating prominence…")

            self._card_dqdv_prom_slider.param.watch(_on_card_prom_change, "value")

            def _on_card_max_peaks_change(event: Any) -> None:
                if self._updating_view_controls:
                    return
                self.dqdv_max_peaks = int(event.new)
                self._updating_view_controls = True
                try:
                    if hasattr(self, "_exp_max_peaks_slider"):
                        self._exp_max_peaks_slider.value = self.dqdv_max_peaks
                finally:
                    self._updating_view_controls = False
                run_busy(lambda: self._rerender_active_plots(), label="Updating max peaks…")

            self._card_dqdv_max_peaks_slider.param.watch(_on_card_max_peaks_change, "value")

            self._card_dqdv_params_row = pn.Row(
                self._card_dqdv_prom_slider,
                self._card_dqdv_max_peaks_slider,
                visible=self.show_dqdv_peaks,
                styles={"align-items": "center", "gap": "16px", "padding": "2px 0 6px 0"},
                margin=(0, 0, 8, 0),
                css_classes=["kabal-dqdv-card-params-row"],
            )
            self._card_dqdv_fields = DqdvFields(self._on_dqdv_fields_edit, css="kabal-dqdv-card-fields")
            self._card_dqdv_fields.set_values(self.delta_v_mv, self.smoothing_window_mv, self.savgol_order)
            # the card's own dQ/dV fields, peaks switch and sliders are no longer shown (they stay in sync with the expanded view's)

        # the measured plot area: the automatic tick count follows the card's real size (2026-11-19, like a Dashboard panel)
        self._size_probes[plot_key] = size_probe_for(plot_pane, "kabal-plot-wrapper")
        plot_wrapper = pn.Column(
            loading_pane,
            plot_pane,
            self._size_probes[plot_key],
            sizing_mode="stretch_both",
            css_classes=["kabal-plot-wrapper"],
            stylesheets=[CARD_PLOT_WRAPPER_CSS],
            styles={"flex": "1 1 0", "min-height": "0", "width": "100%", "position": "relative", "overflow": "hidden", "box-sizing": "border-box"},
        )
        elements.append(plot_wrapper)
        # footer: the muted summary of what the card shows, and (while the mass is missing) the hint with its link button
        active_line = pn.pane.HTML("", margin=(4, 0, 0, 0), css_classes=["kabal-card-active-line"], styles={"flex": "0 0 auto"})
        self._card_active_lines[plot_key] = active_line
        footer_lines: list[Any] = [active_line]
        if plot_key in self._CURRENT_NOTE_KEYS:
            current_line = pn.pane.HTML(
                "", margin=(0, 0, 0, 0), css_classes=["kabal-card-current-line"], styles={"flex": "0 0 auto", "min-height": "17px"}
            )  # a fixed line box: the plot does not change size when the note appears
            self._card_current_lines[plot_key] = current_line
            footer_lines.append(current_line)
        elements.append(pn.Column(*footer_lines, missing_mass_pane, margin=0, styles={"flex": "0 0 auto", "gap": "2px", "min-height": "40px"}, css_classes=["kabal-card-footer"]))

        card_styles = {
            "flex": "1 1 0",
            "flex-shrink": "0",
            "width": "calc(50% - 7px)",
            "min-width": "0",
            "flex-direction": "column",
            "background": "#ffffff",
            "border": "1px solid #e3e1dc",
            "border-radius": "12px",
            "padding": "8px 12px 10px 12px",
            "box-sizing": "border-box",
            "margin-bottom": "0px",
            "overflow": "hidden",
            "height": f"{CARD_HEIGHT_PX}px",
        }

        return pn.Column(
            *elements,
            sizing_mode="stretch_width",
            css_classes=["kabal-plot-card"],
            stylesheets=[EXP_PLOT_CARD_CSS],
            styles=card_styles,
        )

    def _init_eis_widgets(self) -> None:
        """Widgets of the normal EIS card: the status line of what is shown (it follows Cycles and Direction)."""
        self._card_eis_status = pn.pane.HTML(
            "", margin=0, css_classes=["kabal-eis-card-selection"],
            styles={"font-size": "12px", "color": "#5b5e64", "white-space": "normal"},
        )  # fmt: skip

        # one-line status: clicking KK or DRT opens the workspace on that tab
        link_style = {"font-size": "12px"}
        self._eis_kk_status_btn = pn.widgets.Button(
            name="KK: n/a", button_type="light", css_classes=["kabal-eis-status-kk"], margin=0, styles=link_style
        )
        self._eis_drt_status_btn = pn.widgets.Button(
            name="DRT: not computed",
            button_type="light",
            css_classes=["kabal-eis-status-drt"],
            margin=0,
            styles=link_style,
        )
        self._eis_kk_status_btn.on_click(lambda _e: self._eis_ws.open("KK"))
        self._eis_drt_status_btn.on_click(lambda _e: self._eis_ws.open("DRT"))
        self._kk_status_text = ""
        # measured plot-area size (px) of the Nyquist plot in the card ("card") and in the workspace ("ws"):
        # both axis ranges are computed from it, so 1:1 and the Max Z' zoom hold in the browser
        self._inner_px: dict[str, tuple[float, float]] = {}
        self._probe_card = PlotSizeProbe(
            wrapper_class="kabal-eis-wrapper", margin=0, width=0, height=0, styles=PROBE_STYLES
        )
        self._probe_card.param.watch(lambda e: self._on_plot_size("card", e.new), "size")

    # ------------------------------------------------------------------ which spectra are shown (Phase 9b.3)

    def _eis_cycles_and_direction(self) -> tuple[list[int] | None, str]:
        """The Experiment view's Cycles (None = All) and Direction, which the compact card follows."""
        return self._resolve_selected_cycles(), self.direction_mode

    def _card_eis_specs(self) -> list[EISSpectrum]:
        """Spectra of the compact card: adjacent to the selected cycles, in the selected direction."""
        cycles, direction = self._eis_cycles_and_direction()
        return card_spectra(self.eis_spectra, self._eis_derived_labels, cycles, direction)

    def _ws_filtered_specs(self) -> list[EISSpectrum]:
        """Spectra passing the workspace filter (before the All / One / Pick selection)."""
        return filter_spectra(self.eis_spectra, self._eis_derived_labels, self.eis_filter)

    def _ws_active(self) -> bool:
        ws = getattr(self, "_eis_ws", None)
        return ws is not None and ws.is_open

    def _chosen_eis_specs(self) -> list[EISSpectrum]:
        """Spectra shown by every EIS plot and the DRT.

        Workspace open: the filter first, then its All / One / Pick selection. Otherwise (compact card): the spectra
        that follow the Cycles and Direction controls.
        """
        if not self.eis_spectra:
            return []
        if not self._ws_active():
            return self._card_eis_specs()
        filtered = self._ws_filtered_specs()
        self.eis_current_single_idx = max(1, min(self.eis_current_single_idx, max(1, len(filtered))))
        return select_from_filtered(filtered, self.eis_spectrum_mode, self.eis_current_single_idx, self.eis_pick_spec)

    def _load_eis_filter(self) -> SpectrumFilter:
        """The filter saved with the project (default: All)."""
        mode = self.catalog.get_meta("eis_filter_mode") or "All"
        try:
            target = float(self.catalog.get_meta("eis_filter_target_V") or "")
        except ValueError:
            target = None
        try:
            tol = float(self.catalog.get_meta("eis_filter_tol_V") or DEFAULT_WINDOW_TOL_V)
        except ValueError:
            tol = DEFAULT_WINDOW_TOL_V
        try:
            return SpectrumFilter(mode, target, tol)
        except ValueError:
            return SpectrumFilter()

    def _save_eis_filter(self) -> None:
        if not self.catalog:
            return
        f = self.eis_filter
        try:
            self.catalog.set_meta("eis_filter_mode", f.mode)
            self.catalog.set_meta("eis_filter_target_V", "" if f.target_V is None else repr(f.target_V))
            self.catalog.set_meta("eis_filter_tol_V", repr(f.tol_V))
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not save the EIS spectrum filter: %s", e)

    def _set_eis_filter(self, flt: SpectrumFilter) -> None:
        """Filter changed in the workspace: save it per project and redraw every EIS tab."""
        if self._updating_view_controls:
            return
        self.eis_filter = flt
        self._save_eis_filter()
        self._sync_eis_selection_widgets()
        run_busy(lambda: self._render_eis_plot(), label="Filtering spectra…")

    def _init_workspace_from_card(self) -> None:
        """Opening the workspace: start from what the card shows when Cycles / Direction changed since the last open.

        The first open keeps the filter saved with the project while Cycles = All and Direction = Both (nothing to
        carry over); afterwards the workspace is re-initialised only when the card's state changed.
        """
        key = self._eis_follow_state()
        previous = getattr(self, "_eis_ws_init_key", None)
        self._eis_ws_init_key = key
        if key == previous or (previous is None and key == (None, "Both")):
            return
        cycles, direction = self._eis_cycles_and_direction()
        mode, sel, pick = workspace_init_from_card(self.eis_spectra, self._eis_derived_labels, cycles, direction)
        self.eis_filter = SpectrumFilter(mode, self.eis_filter.target_V, self.eis_filter.tol_V)
        self.eis_spectrum_mode, self.eis_pick_spec, self.eis_current_single_idx = sel, pick, 1
        self._save_eis_filter()

    def _eis_follow_state(self) -> tuple:
        cycles, direction = self._eis_cycles_and_direction()
        return (tuple(cycles) if cycles is not None else None, direction)

    def _refresh_card_selection(self) -> None:
        """Cycles / Direction changed: redraw the EIS card when it follows them and the state really changed."""
        if self._eis_follow_key is None or not self.eis_spectra or self._ws_active():
            return
        if self._eis_follow_state() != self._eis_follow_key:
            self._render_eis_plot()

    def _set_eis_mode(self, value: str) -> None:
        """Workspace spectrum mode changed: update the state and every widget, then re-render."""
        if self._updating_view_controls:
            return
        self.eis_spectrum_mode = value
        self._sync_eis_selection_widgets()
        run_busy(lambda: self._render_eis_plot(), label="Updating spectra…")

    def _set_eis_pick(self, value: str) -> None:
        if self._updating_view_controls:
            return
        self.eis_pick_spec = value.strip()
        self._sync_eis_selection_widgets()
        run_busy(lambda: self._render_eis_plot(), label="Updating spectra…")

    def _sync_eis_selection_widgets(self) -> None:
        """Show the selection state (filter, mode, pick text, stepper) in the workspace."""
        ws = getattr(self, "_eis_ws", None)
        if ws is None:
            return
        is_one = self.eis_spectrum_mode == "One"
        is_pick = self.eis_spectrum_mode == "Pick..."
        self._updating_view_controls = True
        try:
            ws.mode_btn.value = self.eis_spectrum_mode
            ws.pick_input.value = self.eis_pick_spec
            ws.sync_filter_widgets()
        finally:
            self._updating_view_controls = False
        ws.stepper_box.visible = is_one
        ws.pick_input.visible = is_pick
        self._sync_eis_stepper_labels()

    def _on_plot_size(self, kind: str, size: Any) -> None:
        """The probe measured the plot area of the Nyquist plot ("card" or "ws"): redraw with ranges for that size."""
        if kind == "ws" and not self._eis_ws.is_open_on("Nyquist"):
            return  # the workspace shows another plot: its size is not the Nyquist plot size
        if kind == "card" and self._eis_placeholder:
            return  # the skeleton is showing: the plot is drawn right after and its own size is measured then
        try:
            new = (float(size[0]), float(size[1]))
        except (TypeError, ValueError, IndexError):
            return
        if new[0] < 50 or new[1] < 50:
            return
        old = self._inner_px.get(kind)
        if old is not None and abs(old[0] - new[0]) <= 2 and abs(old[1] - new[1]) <= 2:
            return
        self._inner_px[kind] = new
        run_busy(lambda: self._render_eis_plot(), label="Fitting plot…")

    def _update_eis_status(self) -> None:
        """Refresh the one-line ``KK: N of M pass (1 %) · DRT: not computed | computed (cached)`` status."""
        kk = self._kk_status_text or "KK: n/a"
        drt = f"DRT: {self._drt_card.status_text()}" if hasattr(self, "_drt_card") else "DRT: not computed"

        def _ui() -> None:
            self._eis_kk_status_btn.name = kk
            self._eis_drt_status_btn.name = drt

        _safe_execute(_ui)

    def _on_eis_prev(self, _e: Any) -> None:
        if self.eis_current_single_idx > 1:
            self.eis_current_single_idx -= 1
            self._sync_eis_stepper_labels()
            run_busy(lambda: self._render_eis_plot(), label="Updating spectrum…")

    def _on_eis_next(self, _e: Any) -> None:
        if self.eis_current_single_idx < len(self._ws_filtered_specs()):
            self.eis_current_single_idx += 1
            self._sync_eis_stepper_labels()
            run_busy(lambda: self._render_eis_plot(), label="Updating spectrum…")

    def _on_save_markers(self, _e: Any) -> None:
        if self.catalog:
            try:
                self.catalog.set_meta("eis_freq_marker_mode", self.eis_freq_marker_mode)
                self.catalog.set_meta("eis_freq_custom_list", self.eis_freq_custom_list)
                self.catalog.set_meta("eis_freq_label_on", self.eis_freq_label_on)
                self.catalog.set_meta("eis_frequency_markers", self.eis_freq_markers)
            except Exception as e:  # noqa: BLE001
                logger.warning("Could not save eis frequency defaults: %s", e)

    def _sync_eis_stepper_labels(self) -> None:
        """Update EIS stepper label text across card and workspace."""
        shown = self._ws_filtered_specs()
        n_specs = len(shown)
        if n_specs == 0:
            lbl = "No spectra"
        else:
            idx = max(1, min(self.eis_current_single_idx, n_specs))
            s = shown[idx - 1]
            label = self._eis_derived_labels.get(s.spectrum_id)
            if not label:
                ds = self.catalog.get_dataset(s.dataset_id) if self.catalog else None
                step_str = "01"
                if ds and ds.get("source_filename"):
                    fn_meta = extract_filename_metadata(ds["source_filename"])
                    if fn_meta.get("sequence_index") is not None:
                        step_str = f"{fn_meta['sequence_index']:02d}"
                has_zero = any(sp.spectrum_index == 0 for sp in self.eis_spectra)
                disp_idx = (s.spectrum_index + 1) if has_zero else s.spectrum_index
                label = f"{step_str} · #{disp_idx}"
            lbl = f"{idx} of {n_specs}: {label}"

        html_text = f"<span style='font-family: \"IBM Plex Mono\", monospace; font-size: 13px; font-weight: 500; padding: 0 4px;'>{lbl}</span>"
        if hasattr(self, "_eis_ws"):
            self._eis_ws.stepper_label.object = html_text

    def _build_eis_card(self) -> pn.Column:
        """Build the normal EIS card: Nyquist only, what is shown (follows Cycles / Direction), Expand and the KK / DRT status."""
        title_pane = pn.pane.HTML(
            "<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;' "
            "title='Electrochemical Impedance (EIS)'>Electrochemical Impedance (EIS)</h2>",
            align="center",
            margin=0,
            css_classes=["kabal-plot-card-title"],
            styles={"min-width": "0", "flex": "1 1 auto", "overflow": "hidden"},
        )

        expand_btn = pn.widgets.Button(
            name="⤢ Analyze",
            button_type="default",
            description="Analyze: open the expanded view with all the settings",
            css_classes=["kabal-expand-btn"],
            stylesheets=[ANALYZE_CSS],
            align="center",
            margin=0,
        )
        expand_btn.on_click(lambda _e: self._eis_ws.open())
        self._eis_star = StarButton(
            lambda with_prov: self.to_plot_spec("nyquist", with_prov, source="card"), lambda: self.dashboard_hooks
        )
        self._star_buttons.append(self._eis_star)
        self._eis_star.with_export(lambda: self._eis_pane, "Nyquist")

        card_header = pn.Row(
            title_pane,
            pn.Spacer(sizing_mode="stretch_width", min_width=0),
            self._eis_star.widget,
            self._eis_star.export.widget,
            expand_btn,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap", "width": "100%", "min-height": "36px", "flex": "0 0 auto"},
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
            css_classes=["kabal-plot-card-header"],
        )
        # footer: what is shown (follows Cycles / Direction) and the KK / DRT status links, like the "Active: ..." line of the other cards
        footer = pn.Column(
            self._card_eis_status,
            pn.Row(
                self._eis_kk_status_btn,
                pn.pane.HTML("<span style='color:#5b5e64;'>·</span>", margin=(6, 0, 0, 0)),
                self._eis_drt_status_btn,
                margin=0, css_classes=["kabal-eis-status-row"], styles={"align-items": "center", "gap": "4px", "flex-wrap": "nowrap"},
            ),
            sizing_mode="stretch_width",
            styles={"gap": "0px", "min-width": "0", "flex": "0 0 auto", "min-height": "40px"},
            margin=(4, 0, 0, 0),
            css_classes=["kabal-eis-card-params-row", "kabal-card-footer"],
        )  # fmt: skip
        plot_wrapper = pn.Column(
            self._eis_loading,
            self._eis_pane,
            self._probe_card,
            sizing_mode="stretch_both",
            css_classes=["kabal-plot-wrapper", "kabal-eis-wrapper"],
            stylesheets=[CARD_PLOT_WRAPPER_CSS],
            styles={"flex": "1 1 0", "min-height": "0", "width": "100%", "position": "relative", "overflow": "hidden", "box-sizing": "border-box"},
        )

        return pn.Column(
            card_header,
            plot_wrapper,
            footer,
            sizing_mode="stretch_width",
            css_classes=["kabal-eis-card"],
            stylesheets=[EXP_PLOT_CARD_CSS, EIS_CARD_HALF_CSS],
            visible=False,
            styles={
                "flex": "0 0 calc(50% - 7px)",
                "width": "calc(50% - 7px)",
                "max-width": "calc(50% - 7px)",
                "min-width": "0",
                "flex-direction": "column",
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "12px",
                "padding": "8px 12px 10px 12px",
                "box-sizing": "border-box",
                "margin-bottom": "0px",
                "overflow": "hidden",
                "height": f"{CARD_HEIGHT_PX}px",
                "container-type": "inline-size",
                "container-name": CARD_CONTAINER,
            },
        )

    def _render_eis_plot(self, exp: dict[str, Any] | None = None) -> None:
        """Render the EIS plots: the Nyquist card, and the workspace tab when the workspace is open."""
        if not self.active_experiment_id or not self.catalog or not self.eis_spectra:

            def _hide():
                self._eis_pane.object = None
                self._eis_placeholder = False
                self._eis_loading.visible = False
                self._eis_card.visible = False
                self._grid_row_eis.visible = False

            _safe_execute(_hide)
            return

        if exp is None:
            exp = self.catalog.get_experiment(self.active_experiment_id)
        if not exp:
            return

        # Derive timeline-based spectrum labels across all experiment spectra
        self._eis_derived_labels = experiment_eis_labels(self.catalog, exp, self.eis_spectra)
        self.eis_current_single_idx = max(1, min(self.eis_current_single_idx, max(1, len(self._ws_filtered_specs()))))
        self._eis_follow_key = self._eis_follow_state()
        spectrum_start_times = absolute_spectrum_start_times(
            self.catalog,
            exp,
            self.eis_spectra,
            exp.get("members") or self.catalog.get_experiment_members(self.active_experiment_id),
        )
        self._sync_eis_stepper_labels()

        chosen_specs = self._chosen_eis_specs()
        cycles, direction = self._eis_cycles_and_direction()
        card_count = len(self._card_eis_specs())
        card_text = (
            card_status_text(card_count, cycles, direction)
            if card_count
            else ("No spectra for the selected cycles / direction")
        )

        spectra_data: list[dict[str, Any]] = []
        has_zero_idx = any(sp.spectrum_index == 0 for sp in self.eis_spectra)
        eis_svc = self._ensure_eis_service()  # reads each spectrum's points once for the plot and the Lin-KK
        datasets: dict[str, Any] = {}  # the spectra of a dataset share its row: fetched once
        for s in chosen_specs:
            df_pts = (
                eis_svc.points(s.spectrum_id) if eis_svc is not None else self.catalog.get_eis_points(s.spectrum_id)
            )
            if df_pts is None or df_pts.empty:
                continue

            if s.dataset_id not in datasets:
                datasets[s.dataset_id] = self.catalog.get_dataset(s.dataset_id)
            ds = datasets[s.dataset_id]
            step_str = ""
            if ds and ds.get("source_filename"):
                fn_meta = extract_filename_metadata(ds["source_filename"])
                if fn_meta.get("sequence_index") is not None:
                    step_str = f"{fn_meta['sequence_index']:02d}"

            disp_idx = (s.spectrum_index + 1) if has_zero_idx else s.spectrum_index
            label = self._eis_derived_labels.get(s.spectrum_id, f"Spectrum #{disp_idx}")

            spectra_data.append(
                {
                    "points_df": df_pts,
                    "label": label,
                    "step_str": step_str,
                    "spectrum_index": disp_idx,
                    "time_s": spectrum_start_times.get(s.spectrum_id, s.time_s),
                    "spectrum_id": s.spectrum_id,
                }
            )

        # Lin-KK on read: flags (hollow points) or exclusion for Nyquist/Bode, residuals for the KK tab
        kk_opts = self._kk_panel.opts
        kk_items, kk_rows, kk_evidence = self._apply_lin_kk(spectra_data, kk_opts)
        ok_rows = [r for r in kk_rows if not r.get("error")]
        if ok_rows:
            self._kk_status_text = f"KK: {sum(r['n_pass'] for r in ok_rows)} of {sum(r['n_total'] for r in ok_rows)} pass ({kk_opts.threshold_pct:g} %)"
        else:
            self._kk_status_text = "KK: unavailable" if kk_rows else "KK: n/a"

        area_cm2 = exp.get("area_cm2")
        area_confirmed = bool(exp.get("area_confirmed"))

        cycle_key = (
            f"{self.eis_spectrum_mode}:{self.eis_current_single_idx}:{self.eis_pick_spec}:"
            f"{self.eis_filter}:{self._ws_active()}:{self._eis_follow_key}:"
            f"{self.eis_freq_marker_mode}:{self.eis_freq_label_on}:{self.eis_max_z_re}:"
            f"{self.eis_equal_axes}:{self.eis_exclude_negative_z_re}:"
            f"{kk_opts.threshold_pct}:{kk_opts.exclude_flagged}:{kk_opts.exclude_mode}:{kk_opts.fit_type}:{kk_opts.c}:{kk_opts.c0_mode}"
        )
        uirevision = f"{self.active_experiment_id}|eis|{cycle_key}|{self.eis_normalize_area}"
        card_px = self._inner_px.get("card")
        ws_px = self._inner_px.get("ws")

        fig_nyq = build_nyquist_figure(
            spectra_data=spectra_data,
            area_cm2=area_cm2,
            area_confirmed=area_confirmed,
            normalize_area=self.eis_normalize_area,
            frequency_marker_mode=self.eis_freq_marker_mode,
            custom_frequency_markers=self.eis_freq_custom_list,
            frequency_label_on=self.eis_freq_label_on,
            max_z_re=self.eis_max_z_re,
            equal_axes=self.eis_equal_axes,
            exclude_negative_z_re=self.eis_exclude_negative_z_re,
            show_grid=self.show_grid,
            uirevision=f"{uirevision}|Nyquist|{card_px}",
            inner_px=card_px,
        )
        ws = self._eis_ws
        tab = ws.tab
        fig_tab = None
        if ws.is_open and tab != "DRT":
            if tab == "Nyquist":
                # its own figure: the workspace plot has another pixel size than the card plot
                fig_tab = build_nyquist_figure(
                    spectra_data=spectra_data,
                    area_cm2=area_cm2,
                    area_confirmed=area_confirmed,
                    normalize_area=self.eis_normalize_area,
                    frequency_marker_mode=self.eis_freq_marker_mode,
                    custom_frequency_markers=self.eis_freq_custom_list,
                    frequency_label_on=self.eis_freq_label_on,
                    max_z_re=self.eis_max_z_re,
                    equal_axes=self.eis_equal_axes,
                    exclude_negative_z_re=self.eis_exclude_negative_z_re,
                    show_grid=self.show_grid,
                    uirevision=f"{uirevision}|Nyquist-ws|{ws_px}",
                    inner_px=ws_px,
                )
            elif tab == "Bode":
                fig_tab = build_bode_figure(
                    spectra_data=spectra_data,
                    area_cm2=area_cm2,
                    area_confirmed=area_confirmed,
                    normalize_area=self.eis_normalize_area,
                    show_grid=self.show_grid,
                    uirevision=f"{uirevision}|Bode",
                )
            else:
                fig_tab = build_kk_figure(
                    items=kk_items,
                    threshold_pct=kk_opts.threshold_pct,
                    show_grid=self.show_grid,
                    uirevision=f"{uirevision}|KK",
                )

        def _apply():
            self._card_eis_status.object = card_text
            self._eis_pane.object = fig_nyq
            self._eis_placeholder = False
            self._eis_loading.visible = False
            self._eis_card.visible = True
            self._grid_row_eis.visible = True
            if fig_tab is not None:
                ws.pane.object = fig_tab
            self._kk_summary_pane.object = kk_summary_html(kk_rows, kk_opts.threshold_pct, kk_opts.exclude_flagged)
            self._kk_summary_pane.visible = bool(kk_rows)
            self._kk_panel.set_evidence(kk_evidence)
            self._kk_panel.set_counts(kk_rows)

        _safe_execute(_apply)
        self._update_eis_status()
        self._drt_card.refresh()
        self.refresh_stars()  # the recipe of the EIS plots (spectra, Lin-KK, options) may have changed

    def _ensure_eis_service(self) -> EISAnalysisService | None:
        """Return the Lin-KK/DRT service of the current catalog (created on catalog change)."""
        if self.catalog is None:
            self.eis_analysis = None
            self._eis_analysis_catalog = None
            return None
        if self._eis_analysis_catalog is not self.catalog or self.eis_analysis is None:
            self.eis_analysis = EISAnalysisService(self.catalog)
            self._eis_analysis_catalog = self.catalog
            self._kk_panel.attach_catalog(self.catalog)
        return self.eis_analysis

    def _on_kk_options_changed(self) -> None:
        """Lin-KK options changed: re-render EIS (and anything derived from the DRT input)."""

        self._drt_card.on_kk_changed()  # before the re-render: a DRT whose input changed is marked outdated, not recomputed

        def _task() -> None:
            self._render_eis_plot()

        run_busy(_task, label="Updating Lin-KK…")

    def _apply_lin_kk(
        self, spectra_data: list[dict[str, Any]], kk_opts: Any
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[str, str]]]:
        """Annotate/filter the spectra with Lin-KK and build the KK-view items, summary rows, evidence.

        Errors are logged and shown in the summary (never silent); that spectrum is then plotted unflagged.
        """
        svc = self._ensure_eis_service()
        kk_items: list[dict[str, Any]] = []
        kk_rows: list[dict[str, Any]] = []
        evidence: list[tuple[str, str]] = []
        if svc is None:
            return kk_items, kk_rows, evidence
        for item in spectra_data:
            sid = item.get("spectrum_id")
            label = item.get("label", sid)
            try:
                df_pts, flags, kk = svc.points_for_plot(sid, kk_opts)
            except Exception as exc:
                logger.exception("Lin-KK failed for spectrum %s", sid)
                kk_rows.append({"label": label, "error": str(exc)})
                continue
            item["points_df"] = df_pts
            if flags is not None:
                item["flag_mask"] = flags
            passed = kk.pass_mask(kk_opts.threshold_pct)
            n_excl = int(flags.sum()) if kk_opts.exclude_flagged and flags is not None else 0
            kk_rows.append(
                {"label": label, "n_pass": int(passed.sum()), "n_total": kk.n_points, "m": kk.m, "mu": kk.mu,
                 "n_excluded": n_excl}
            )  # fmt: skip
            kk_items.append(
                {"label": label, "freq": svc.arrays(sid)[0], "res_re": kk.res_re_pct, "res_im": kk.res_im_pct}
                | ({"excluded": flags} if kk_opts.exclude_flagged else {})
            )
            evidence.append((label, c0_evidence_text(kk.c0_info)))
        return kk_items, kk_rows, evidence

    def _update_card_active_lines(self, cap_mode: str) -> None:
        """The muted summary under each card's plot ("Active: ΔV 10 mV · SG 10/3 · peaks off"): the settings that live in the expanded view."""
        from kabal.ui.expanded_panel import units_of

        units = units_of(cap_mode)
        cycles = {"All": "all cycles", "One": f"cycle {self.current_single_cycle}"}.get(self.cycle_mode, f"cycles {self.pick_cycle_spec or 'default'}")
        direction = str(self.direction_mode).lower()
        texts = {
            "profiles": f"Active: {cycles} · {direction} · {units}",
            "dqdv": f"Active: ΔV {self.delta_v_mv:g} mV · SG {self.smoothing_window_mv:g}/{self.savgol_order} · peaks {'on' if self.show_dqdv_peaks else 'off'}",
            "efficiency": f"Active: {units} · {direction} · CE {'on' if self.show_ce else 'off'}",
            "retention": f"Active: {self.retention_basis}",
        }
        for key, line in self._card_active_lines.items():
            if key in texts:
                line.object = f"<div style='font-size:12px; color:#5b5e64;'>{html.escape(texts[key])}</div>"
        ref = self.retention_ref
        if "retention" in self._card_active_lines and ref is not None:
            from kabal.ui.retention_reference import notes_html

            self._card_active_lines["retention"].object = notes_html([ref]) + (
                f"<div style='font-size:12px; color:#5b5e64;'>{html.escape(texts['retention'])}</div>"
            )
        self._sync_reference_controls()
        for key, line in self._card_current_lines.items():
            line.object = self._plot_note_html(key)
        # the Analyze view of the same plots: under the plot, inside its 4:3 box (the box keeps its size, like the missing-mass hint)
        note = self._plot_note_html(self.expanded_plot_key or "")
        self._expanded_current_note.object = note
        self._expanded_current_note.visible = bool(note) and self.expanded_plot_key in (*self._CURRENT_NOTE_KEYS, "rate")

    #: card key -> PlotSpec kind (for the notes under each plot)
    _NOTE_KIND: ClassVar[dict[str, str]] = {
        "profiles": "profile", "dqdv": "dqdv", "efficiency": "capacity_ce", "retention": "retention", "rate": "rate_summary",
    }

    def _plot_note_lines(self, key: str) -> list[str]:
        """The muted lines under the plot of card ``key`` (2026-11-19: notes never go in the legend): the currents, then the potential
        window ("Capacity in 1.00–2.00 V vs Li-In"; the CE note under Capacity & CE)."""
        from kabal.ui.cycling_render import window_note_lines

        kind = self._NOTE_KIND.get(key)
        if kind is None:
            return []
        lines = [self._current_note_text] if (self._current_note_text and key in self._CURRENT_NOTE_KEYS) else []
        lines += window_note_lines(getattr(self, "_window_text", ""), kind)
        if kind in ("profile", "dqdv"):
            lines += list(getattr(self, "_branch_notes", []))  # "Cycle 51 has no discharge branch" (Separate branches)
            lines += list(getattr(self, "_empty_notes", {}).get(kind, []))  # 1123c: "Cycle 3 · charge: no points inside …"
        return lines

    def _plot_note_html(self, key: str) -> str:
        return "\n".join(
            f"<div class='kabal-current-note' style='font-size:12px; color:#5b5e64;'>{html.escape(t)}</div>" for t in self._plot_note_lines(key)
        )

    def window_scale_now(self, kind: str) -> str:
        """The scale a potential window typed now is in: the plot's own scale (its chip), else the project default."""
        return self.plot_scales.get(kind) or pscale.get_default()

    def window_scale_label(self, scale: str) -> str:
        from kabal.ui.cycling_render import window_scale_label

        return window_scale_label(self.catalog, [self.active_experiment_id] if self.active_experiment_id else [], scale)

    def _potential_window(self) -> tuple[float | None, float | None] | None:
        low, high = self.potential_window_low, self.potential_window_high
        return None if low is None and high is None else (low, high)

    def _rate_selection(self) -> RateSelection:
        """The Current chips and the Cycles control as a ``RateSelection`` (spec enumerations)."""
        mode = {"All": "all", "First": "first", "Last": "last", "One": "one", "Pick...": "pick"}.get(self.cycle_mode, "all")
        return RateSelection(tuple(self.rate_selected_keys), mode, self.pick_cycle_spec, self.rate_color_by, int(self.current_single_cycle))

    def _resolve_selected_cycles(self) -> list[int] | None:
        """Resolve current cycle filter based on cycle_mode (a rate series: within each selected step; None = every cycle)."""
        if len(self._rate_steps) >= 2:
            return selection_cycles(self._rate_steps, self._rate_selection())
        if self.cycle_mode == "All":
            return None
        if self.cycle_mode == "First":
            return self.available_cycles[:1] or None
        if self.cycle_mode == "Last":
            return self.available_cycles[-1:] or None
        elif self.cycle_mode == "One":
            return [self.current_single_cycle]
        elif self.cycle_mode == "Pick...":
            if not self.pick_cycle_spec:
                return get_default_cycle_selection(self.available_cycles)
            return parse_cycle_spec(self.pick_cycle_spec, self.available_cycles)
        return None

    def _rerender_active_plots(
        self,
        df: pd.DataFrame | None = None,
        exp: dict[str, Any] | None = None,
    ) -> None:
        """Re-render plotly traces across the three plots."""
        if not self.active_experiment_id or not self.catalog:
            return

        if exp is None:
            exp = self.catalog.get_experiment(self.active_experiment_id)
        if not exp:
            return

        if df is None:
            df = self._get_timeseries(self.active_experiment_id)

        # Phase 12b: rate steps and the Current selection (it narrows every cycling card like Direction does). Profiles and dQ/dV
        # follow the Cycles control within each selected step; capacity, CE and retention show every cycle of the selected steps.
        steps = rate_steps_for(self.catalog, self.active_experiment_id, exp, df) if df is not None else []
        steps = relabel_steps(steps, self.current_format, exp.get("area_cm2"))  # labels, bands and legends in the chosen format
        self._rate_steps = steps
        has_rates = len(steps) >= 2
        rate_sel = self._rate_selection()
        selected_cycles, rate_cycles, shown_steps = apply_rate_selection(
            steps, rate_sel, None if has_rates else self._resolve_selected_cycles(), self.available_cycles
        )
        step_colors = cycle_colors_by_step(steps) if (has_rates and self.rate_color_by == "current") else None
        self._current_note_text = current_note(shown_steps, self.current_format, exp.get("area_cm2"))  # the steps the Current chips select; programmed current when known
        # 2026-11-19: Pick... narrows Capacity & CE / Retention too (displayed numbers); the potential window, in this experiment's volts
        from kabal.core.analysis.rate import capacity_pick
        from kabal.ui.cycling_render import data_window, window_scale_label

        picked = capacity_pick(rate_sel, self.available_cycles)
        window = window_of(self._potential_window())
        exp_window = data_window(window, exp, self.potential_window_scale)
        self._window_text = window.text(window_scale_label(self.catalog, [self.active_experiment_id], self.potential_window_scale)) if window.active else ""
        rate_key = (
            tuple(self.rate_selected_keys), self.rate_color_by if has_rates else "cycle",
            tuple((st.start_cycle, st.end_cycle, st.label, st.role, st.no_capacity, st.low_capacity) for st in steps),
        )  # fmt: skip
        ref_electrode = exp.get("effective_reference_electrode") or ""
        cell_role = exp.get("cell_role", "active")
        active_ref_mass = exp.get("active_mass_g") if cell_role == "control" else None

        needs_mass = (
            self.capacity_mode == "specific"
            and not active_ref_mass
            and (exp.get("active_mass_g") is None or exp.get("active_mass_g") <= 0)
        )

        # No active mass: the plots are NOT blocked, they show the absolute capacity (mAh) and a small hint offers to add the mass
        cap_mode = "nominal" if needs_mass else self.capacity_mode
        cycle_key = f"{self.cycle_mode}:{self.current_single_cycle}:{self.pick_cycle_spec}"
        uirevision = f"{self.active_experiment_id}|{cycle_key}|{self.direction_mode}|{cap_mode}"

        req_mode = "nominal_profile"
        if cap_mode == "specific":
            req_mode = "specific_profile"
        elif cap_mode == "areal":
            req_mode = "areal_profile"

        exp_id = exp.get("experiment_id", "")
        from kabal.core.linking import format_base_experiment_label

        dname = format_base_experiment_label(exp, exp_id)
        clean_exp_meta = dict(exp)
        clean_exp_meta["name"] = dname

        dataset_tuples = [(df, clean_exp_meta)] if df is not None else []
        has_data = df is not None and not df.empty
        data_fp = frame_fingerprint(df, list(df.columns)) if has_data else ""
        meta_fp = meta_fingerprint(clean_exp_meta)

        # Determine half-cycle step types from direction selector
        if self.direction_mode == "Discharge":
            step_types: tuple[str, ...] = ("discharge",)
        elif self.direction_mode == "Charge":
            step_types = ("charge",)
        else:
            step_types = ("charge", "discharge")

        # round 1123b: Separate branches: the Charge / Discharge picks (displayed numbers, within the chosen rate steps) replace the
        # Cycles control and Direction for the profile and dQ/dV cards; both branches of every picked cycle are prepared, then only
        # the picked branch of each cycle is drawn
        branches = host_branches(self)
        by_branch: dict[str, list[int]] | None = None
        curve_cycles, curve_types = selected_cycles, step_types
        self._branch_notes = []
        if branches.separate:
            from kabal.core.analysis import branch_cycles as bc
            from kabal.ui.cycling_render import branch_selection_cycles

            by_branch = branch_selection_cycles(branches, list(self.available_cycles), steps, tuple(self.rate_selected_keys))
            curve_cycles, curve_types = bc.union(by_branch), ("charge", "discharge")
            if df is not None and not df.empty:
                self._branch_notes = bc.missing_branch_notes(by_branch, bc.branch_presence(df))

        # 2026-12-01: Cycles = All draws at most DEFAULT_SHOWN_CYCLES cycles (first, last, each step's ends, evenly spaced) unless
        # "Show all"; an implausible count is always capped (2026-11-30). The same rule as ``cycling_render.prepare_cycling_data``.
        self._cycle_caps, self._cycle_totals = {}, {}
        if by_branch is None and df is not None and not df.empty:
            from kabal.core.cycle_check import CAPPED_CYCLES, capped_cycles, default_cycle_subset
            from kabal.core.model import CYCLE_COL
            from kabal.ui.cycling_render import cycle_check_for

            own = sorted({int(c) for c in df[CYCLE_COL].dropna() if c > 0}) if CYCLE_COL in df.columns else []
            pool = list(curve_cycles) if curve_cycles is not None else own
            self._cycle_totals[exp_id] = len(pool)
            if len(pool) > CAPPED_CYCLES:
                check = cycle_check_for(self.catalog, self.active_experiment_id, df, own)
                if check.implausible:
                    curve_cycles = capped_cycles(pool)
                elif self.cycle_mode == "All" and not self.show_all_cycles:
                    curve_cycles = default_cycle_subset(pool, [(st.start_cycle, st.end_cycle) for st in shown_steps])
                if curve_cycles is not None and len(curve_cycles) < len(pool):
                    self._cycle_caps[exp_id] = (len(curve_cycles), len(pool))
        _safe_execute(self._sync_cycle_cap_controls)

        def _branches_of(traces: list[Any]) -> list[Any]:
            if by_branch is None:
                return traces
            from kabal.core.analysis.branch_cycles import select_traces

            return select_traces(traces, by_branch)

        def _branch_look(fig: Any) -> Any:
            if by_branch is None or fig is None:
                return fig
            from kabal.ui.branch_look import apply_branch_look

            return apply_branch_look(fig, single=True)

        # Everything a figure is built from (see ui/figure_cache.py): data SHA, metadata SHA, view options, uirevision
        base_key = (
            data_fp, meta_fp, cap_mode, tuple(selected_cycles) if selected_cycles is not None else None, step_types,
            active_ref_mass, self.show_grid, uirevision, ref_electrode, rate_key, exp_window.key(),
            tuple(sorted(picked)) if picked is not None else None, branches,
            tuple(curve_cycles) if curve_cycles is not None else None,  # 2026-12-01: the subset drawn (default 20 / Show all)
        )  # fmt: skip

        # 1. Profiles plot
        p_check = self.profiles_banner.update_evaluation(req_mode, dataset_tuples, reference_mass_g=active_ref_mass)
        fig_p = None
        if not (p_check.status == "BLOCKED" or df is None or df.empty):

            def _build_profile() -> Any:
                traces = _branches_of(prepare_profile_series(
                    df=df,
                    exp_metadata=clean_exp_meta,
                    mode=cap_mode,
                    cycle_filter=curve_cycles,
                    step_types=curve_types,
                    reference_mass_g=active_ref_mass,
                    potential_window=exp_window,
                ))
                with pscale.override(self.plot_scales.get("profile")):
                    return _branch_look(build_profile_figure(
                        traces=traces,
                        is_single_exp=True,
                        mode=cap_mode,
                        reference_electrode=ref_electrode,
                        show_grid=self.show_grid,
                        is_export=False,
                        uirevision=uirevision,
                        step_colors=step_colors,
                    ))

            try:
                fig_p = figure_cache.cached("profile", (*base_key, self.plot_scales.get("profile") or pscale.get_default()), _build_profile)
            except ValueError:
                fig_p = None

        # 2. dQ/dV plot
        dq_req_mode = "nominal_dqdv"
        if cap_mode == "specific":
            dq_req_mode = "specific_dqdv"
        elif cap_mode == "areal":
            dq_req_mode = "areal_dqdv"

        dq_check = self.dqdv_banner.update_evaluation(dq_req_mode, dataset_tuples, reference_mass_g=active_ref_mass)
        fig_dq = None
        dq_traces: list[Any] = []
        if not (dq_check.status == "BLOCKED" or df is None or df.empty):

            def _build_dqdv() -> Any:
                series = _branches_of(prepare_dqdv_series(
                    df=df,
                    exp_metadata=clean_exp_meta,
                    mode=cap_mode,
                    cycle_filter=curve_cycles,
                    step_types=curve_types,
                    reference_mass_g=active_ref_mass,
                    delta_V_V=self.delta_v_mv * 1e-3,
                    smoothing_window_mV=self.smoothing_window_mv,
                    savgol_order=self.savgol_order,
                    find_peaks_enabled=self.show_dqdv_peaks,
                    peak_prominence=self.dqdv_peak_prominence,
                    max_peaks_per_trace=self.dqdv_max_peaks,
                    potential_window=exp_window,
                ))
                with pscale.override(self.plot_scales.get("dqdv")):
                    figure = build_dqdv_figure(
                        traces=series,
                        is_single_exp=True,
                        mode=cap_mode,
                        reference_electrode=ref_electrode,
                        show_grid=self.show_grid,
                        show_peaks=self.show_dqdv_peaks,
                        is_export=False,
                        uirevision=uirevision,
                        step_colors=step_colors,
                    )
                return _branch_look(figure), series  # the series also fill the expanded peaks table

            try:
                fig_dq, dq_traces = figure_cache.cached(
                    "dqdv",
                    (
                        *base_key,
                        self.plot_scales.get("dqdv") or pscale.get_default(),
                        self.show_dqdv_peaks,
                        self.dqdv_peak_prominence,
                        self.dqdv_max_peaks,
                        self.delta_v_mv,
                        self.smoothing_window_mv,
                        self.savgol_order,
                    ),
                    _build_dqdv,
                )
            except ValueError:
                fig_dq = None

        # 1123c: the branches asked for that exist but draw nothing (outside the potential window; dQ/dV: too few points)
        self._empty_notes = {}
        if (by_branch is not None or exp_window.active) and df is not None and not df.empty:
            from kabal.ui.cycling_render import empty_branch_note_map

            parts = ("profile", "dqdv") if fig_dq is not None else ("profile",)
            try:
                self._empty_notes = empty_branch_note_map(
                    df, data_fp, None if by_branch is not None else curve_cycles, step_types, by_branch, exp_window,
                    getattr(self, "_window_text", ""), parts, dq_traces,
                )  # fmt: skip
            except Exception:
                logger.exception("Could not check the branches against the potential window")

        # 3. Efficiency & Retention plots
        eff_req_mode = "nominal_efficiency"
        if cap_mode == "specific":
            eff_req_mode = "specific_efficiency"
        elif cap_mode == "areal":
            eff_req_mode = "areal_efficiency"

        eff_check = self.efficiency_banner.update_evaluation(
            eff_req_mode, dataset_tuples, reference_mass_g=active_ref_mass
        )
        fig_eff = None
        self.retention_ref = None
        fig_ret = None
        fig_rate = None
        rate_rows: list[Any] = []
        if not (eff_check.status == "BLOCKED" or df is None or df.empty):
            first_hc = exp.get("first_half_cycle") or "discharge"
            rate_settings = self._read_rate_settings()

            def _build_efficiency() -> Any:
                _sum_df, eff_rows = compute_cycle_summary_cached(
                    df=df,
                    first_half_cycle=first_hc,
                    mode=cap_mode,
                    active_mass_g=exp.get("active_mass_g"),
                    area_cm2=exp.get("area_cm2"),
                    reference_mass_g=active_ref_mass,
                    potential_window=exp_window,
                )
                # Phase 12a/12b: rate steps detected from the current (labelled from the .mps protocol when imported), narrowed by
                # the Current selection; the summary uses every cycle of the chosen steps
                all_rows = eff_rows
                if rate_cycles is not None:
                    keep = set(rate_cycles)
                    eff_rows = [r for r in eff_rows if r.cycle in keep]
                step_blocks = steps_to_blocks(shown_steps) if has_rates else []
                # retention against the experiment's own reference cycle (or the plot's fixed one): the rows are copies
                from kabal.ui.retention_reference import resolve as resolve_reference

                eff_rows, ret_ref = resolve_reference(
                    self.catalog, exp_id, dname, eff_rows, self.retention_basis, self.retention_ref_cycle,
                    skip_partial=self.retention_skip_partial,
                )
                from kabal.ui.cycle_numbering import earlier_rows

                earlier = {
                    exp_id: earlier_rows(
                        self.catalog, exp_id, exp, first=rate_settings.first_cycle, mode=cap_mode, active_mass_g=exp.get("active_mass_g"), area_cm2=exp.get("area_cm2"),
                        reference_mass_g=active_ref_mass, basis=self.retention_basis, ref_cycle=ret_ref.cycle, shown_rows=eff_rows,
                        potential_window=exp_window,
                    )
                }  # fmt: skip
                if picked is not None:  # after the retention reference: picking cycles never moves the 100 %
                    eff_rows = [r for r in eff_rows if r.cycle in picked]
                summary_fig, summary_rows = None, []
                if has_rates:
                    summary_rows = rate_summary(
                        shown_steps, all_rows, direction="charge" if self.direction_mode == "Charge" else "discharge",
                        exclude=excluded_summary_cycles(steps, rate_settings), retention_mode=self.rate_retention_mode,
                    )  # fmt: skip
                    summary_fig = build_rate_summary_figure(
                        [(exp_id, dname, summary_rows)], mode=cap_mode,
                        direction="charge" if self.direction_mode == "Charge" else "discharge", show_grid=self.show_grid, uirevision=uirevision,
                        retention_mode=self.rate_retention_mode,
                    )  # fmt: skip
                capacity_ce = build_efficiency_figure(
                    datasets_summary=[(exp_id, dname, eff_rows, step_blocks)],
                    view_type="capacity_ce",
                    mode=cap_mode,
                    capacity_direction=self.direction_mode,
                    show_ce=self.show_ce,
                    ce_autoscale=self.ce_autoscale,
                    ce_range=(self.ce_range_min, self.ce_range_max),
                    show_incomplete_cycles=self.show_incomplete_cycles,
                    show_grid=self.show_grid,
                    is_export=False,
                    uirevision=uirevision,
                    earlier_rows=earlier if self.show_earlier_cycles else {},
                )
                capacity_ce = self._series_look(capacity_ce, "capacity_ce", exp_id, dname, steps)
                retention = build_efficiency_figure(
                    datasets_summary=[(exp_id, dname, eff_rows, step_blocks)],
                    earlier_rows=earlier if self.show_earlier_cycles else {},
                    view_type="retention",
                    mode=cap_mode,
                    capacity_direction=self.direction_mode,
                    reference_cycle=self.retention_ref_cycle,
                    retention_basis=self.retention_basis,
                    show_incomplete_cycles=self.show_incomplete_cycles,
                    show_grid=self.show_grid,
                    is_export=False,
                    uirevision=uirevision,
                )
                retention = self._series_look(retention, "retention", exp_id, dname, steps)
                return capacity_ce, retention, summary_fig, summary_rows, ret_ref

            try:
                from kabal.ui.retention_reference import stored_reference

                fig_eff, fig_ret, fig_rate, rate_rows, self.retention_ref = figure_cache.cached(
                    "efficiency",
                    (
                        *base_key,
                        first_hc,
                        self.direction_mode,
                        self.show_ce,
                        self.ce_autoscale,
                        self.ce_range_min,
                        self.ce_range_max,
                        self.show_incomplete_cycles,
                        self.show_earlier_cycles,
                        self.connect_steps,
                        self.current_format,
                        self.retention_ref_cycle,
                        self.retention_skip_partial,
                        self.retention_basis,
                        self.rate_retention_mode,
                        rate_settings,
                        stored_reference(self.catalog, exp_id),
                    ),
                    _build_efficiency,
                )
            except ValueError:
                fig_eff = None
                fig_ret = None
                fig_rate = None

        # "Treat cycle N as cycle 1": the tooltips say how the numbers map to the file's cycles (idempotent on cached figures)
        from kabal.ui.cycling_render import add_file_cycle_hint, file_cycle_shift

        k_shift = file_cycle_shift(df)
        if k_shift:
            for _fig in (fig_p, fig_dq, fig_eff, fig_ret):
                add_file_cycle_hint(_fig, k_shift)

        # Safely assign objects on the event loop
        rate_unit = {"nominal": "mAh", "specific": "mAh/g", "areal": "mAh/cm²"}.get(cap_mode, "mAh")

        def _apply_panes() -> None:
            self._update_card_active_lines(cap_mode)
            self._sync_current_options(steps)
            self._grid_row_rate.visible = bool(has_rates and fig_rate is not None and not self.expanded_plot_key)
            self._rate_pane.object = fig_rate
            self._rate_table.object = self._plot_note_html("rate") + self._rate_table_html(rate_rows, rate_unit, self.rate_retention_mode)
            self._sync_rate_controls(steps)
            # the hint "Add active mass to show mAh/g" sits under each plot while the mass is missing; the plots are never hidden for it
            for hint in (
                self._profiles_missing_mass, self._dqdv_missing_mass, self._efficiency_missing_mass,
                self._retention_missing_mass, self._expanded_missing_mass,
            ):
                hint.visible = bool(needs_mass)
            self._profiles_pane.visible = fig_p is not None
            self._dqdv_pane.visible = fig_dq is not None
            self._efficiency_pane.visible = fig_eff is not None
            self._retention_pane.visible = fig_ret is not None
            self._expanded_plot_pane.visible = True

            self._profiles_pane.object = fig_p
            self._dqdv_pane.object = fig_dq
            self._efficiency_pane.object = fig_eff
            self._retention_pane.object = fig_ret
            self._sync_scale_chips({"profile": fig_p, "dqdv": fig_dq})

            # Also update expanded plot if currently expanded
            if self.expanded_plot_key:
                if self.expanded_plot_key == "profiles":
                    fig_exp = fig_p
                elif self.expanded_plot_key == "dqdv":
                    fig_exp = fig_dq
                elif self.expanded_plot_key == "retention":
                    fig_exp = fig_ret
                elif self.expanded_plot_key == "rate":
                    fig_exp = fig_rate
                elif self.expanded_plot_key == "eis":
                    fig_exp = None  # the EIS workspace has its own plot area
                else:
                    fig_exp = fig_eff

                if fig_exp is not None:
                    self._expanded_plot_pane.object = fig_exp

                if self.expanded_plot_key == "dqdv":
                    self._update_expanded_peaks_table(dq_traces or [])

        _safe_execute(_apply_panes)
        self.refresh_stars()
        self._refresh_card_selection()

    def _update_expanded_peaks_table(self, traces: list[Any]) -> None:
        """Populate the Peak Tracking Table in the expanded side panel."""
        if not hasattr(self, "_exp_peaks_table_pane"):
            return
        self._exp_peaks_table_pane.clear()
        if not self.show_dqdv_peaks:
            self._exp_peaks_card.visible = False
            return

        self._exp_peaks_card.visible = True

        unique_cycles = {t.cycle for t in traces} if traces else set()
        if len(unique_cycles) != 1:
            self._exp_peaks_table_pane.append(
                pn.pane.Markdown(
                    "*Select one cycle to show peaks.*", styles={"color": "#64748b", "font-size": "0.85rem"}
                )
            )
            return

        rows = []
        for t in traces:
            for p in t.peaks:
                rows.append(
                    {
                        "Cycle": t.cycle,
                        "Direction": t.direction.capitalize(),
                        "Voltage (V)": f"{p.voltage_V:.4f}",
                        f"Height ({t.unit_str})": f"{p.height:.4f}",
                        "Prominence": f"{p.prominence:.4f}",
                    }
                )

        if not rows:
            self._exp_peaks_table_pane.append(
                pn.pane.Markdown(
                    "*No distinct peaks detected above prominence threshold.*",
                    styles={"color": "#64748b", "font-size": "0.85rem"},
                )
            )
            return

        df_peaks = pd.DataFrame(rows)
        table_pane = pn.pane.DataFrame(
            df_peaks,
            sizing_mode="stretch_width",
            max_rows=50,
            styles={"overflow-x": "auto", "font-family": "monospace", "font-size": "0.80rem"},
        )
        self._exp_peaks_table_pane.append(table_pane)

    def _trigger_view_cycle_table(self) -> None:
        """Compute cycle summary table and trigger callback for modal display."""
        if not self.active_experiment_id or not self.catalog:
            return

        df = self._get_timeseries(self.active_experiment_id)
        exp = self.catalog.get_experiment(self.active_experiment_id)
        if df is None or not exp:
            return

        first_hc = exp.get("first_half_cycle") or "discharge"
        cell_role = exp.get("cell_role", "active")
        active_ref_mass = exp.get("active_mass_g") if cell_role == "control" else None

        notice: str | None = None
        try:
            sum_df, _rows = compute_cycle_summary_cached(
                df=df,
                first_half_cycle=first_hc,
                mode=self.capacity_mode,
                active_mass_g=exp.get("active_mass_g"),
                area_cm2=exp.get("area_cm2"),
                reference_mass_g=active_ref_mass,
            )
        except ValueError:
            # Fallback to nominal mode if active mass / area is missing
            try:
                sum_df, _rows = compute_cycle_summary_cached(
                    df=df,
                    first_half_cycle=first_hc,
                    mode="nominal",
                )
                if self.capacity_mode == "specific":
                    notice = "Active mass missing — showing nominal capacity (mAh)"
                elif self.capacity_mode == "areal":
                    notice = "Electrode area missing — showing nominal capacity (mAh)"
                else:
                    notice = "Showing nominal capacity (mAh)"
            except (ValueError, KeyError, TypeError, IndexError):
                sum_df = pd.DataFrame()

        clean_label = format_experiment_row_label(exp)
        if self.on_view_cycle_table_requested:
            self.on_view_cycle_table_requested(sum_df, clean_label, notice)
