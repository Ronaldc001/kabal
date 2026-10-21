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

import logging
from collections.abc import Callable
from typing import Any, ClassVar

import numpy as np
import pandas as pd
import panel as pn
import param

from kabal.core.analysis.dqdv import prepare_dqdv_series
from kabal.core.analysis.efficiency import compute_cycle_summary
from kabal.core.analysis.eis import derive_eis_spectrum_labels, half_cycle_end_times
from kabal.core.analysis.profiles import (
    get_default_cycle_selection,
    parse_cycle_spec,
    prepare_profile_series,
)
from kabal.core.formatting import format_sig_figs
from kabal.core.linking import extract_filename_metadata
from kabal.core.model import EISSpectrum
from kabal.storage.catalog import CatalogManager
from kabal.storage.eis_analysis import EISAnalysisService
from kabal.ui.banners import RequirementsBanner
from kabal.ui.busy import _safe_execute, get_busy_controller, run_busy
from kabal.ui.catalog_sidebar import format_experiment_row_label
from kabal.ui.drt_card import DRTCard
from kabal.ui.eis_analysis_plots import build_kk_figure
from kabal.ui.kk_panel import KKOptionsPanel, c0_evidence_text, kk_summary_html
from kabal.ui.plot_style import (
    build_bode_figure,
    build_dqdv_figure,
    build_efficiency_figure,
    build_nyquist_figure,
    build_profile_figure,
)
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS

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

EXPANDED_SIDE_PANEL_CSS = """
:host, :host(.kabal-expanded-side-panel), .kabal-expanded-side-panel {
  flex: 0 0 300px !important;
  min-width: 280px !important;
  max-width: 320px !important;
  width: 300px !important;
  height: 100% !important;
  display: flex !important;
  flex-direction: column !important;
  border-right: 1px solid #e3e1dc !important;
  padding-right: 16px !important;
  box-sizing: border-box !important;
  overflow-y: auto !important;
  overflow-x: hidden !important;
  gap: 12px !important;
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

EXPANDED_DRT_WRAPPER_CSS = """
:host, :host(.kabal-expanded-plot-wrapper), .kabal-expanded-plot-wrapper, .kabal-drt-kk-wrapper {
  aspect-ratio: 1 / 1 !important;
  width: min(calc((100vw - 400px) / 2), calc(100vh - 40px)) !important;
  height: min(calc((100vw - 400px) / 2), calc(100vh - 40px)) !important;
  max-width: 100% !important;
  max-height: 100% !important;
  flex: 0 0 auto !important;
  display: flex !important;
  align-items: center !important;
  justify-content: center !important;
  box-sizing: border-box !important;
  margin: 0 !important;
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
  display: flex !important;
  flex-direction: row !important;
  flex-shrink: 0 !important;
  gap: 14px !important;
  width: 100% !important;
  height: auto !important;
  min-height: 0 !important;
  overflow: visible !important;
  box-sizing: border-box !important;
}
"""

EXP_PLOT_CARD_CSS = """
:host, :host(.kabal-plot-card), .kabal-plot-card {
  flex: 1 1 0 !important;
  flex-shrink: 0 !important;
  width: calc(50% - 7px) !important;
  min-width: 0 !important;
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



class ExperimentView:
    """Experiment mode view component coordinating summary card, shared controls, and 3-plot grid."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_edit_experiment_requested: Callable[[], None] | None = None,
        on_view_cycle_table_requested: Callable[[pd.DataFrame, str, str | None], None] | Callable[[pd.DataFrame, str], None] | None = None,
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

        self.active_experiment_id: str | None = None
        self.capacity_mode: str = "nominal"  # "nominal", "specific", "areal"
        self.cycle_mode: str = "All"         # "All", "One", "Pick..."
        self.direction_mode: str = "Both"    # "Charge", "Discharge", "Both"
        self.current_single_cycle: int = 1
        self.pick_cycle_spec: str = ""
        self.max_available_cycle: int = 1
        self.available_cycles: list[int] = []
        self.expanded_plot_key: str | None = None  # None = 3-plot grid, "profiles", "dqdv", "efficiency", "eis"

        # EIS State
        self.eis_spectra: list[EISSpectrum] = []
        self.eis_plot_type: str = "Nyquist"  # "Nyquist", "Bode"
        self.eis_spectrum_mode: str = "All"  # "All", "One", "Pick..."
        self.eis_current_single_idx: int = 1
        self.eis_pick_spec: str = ""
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
        if self.catalog:
            try:
                saved_mode = self.catalog.get_meta("eis_freq_marker_mode")
                if saved_mode:
                    self.eis_freq_marker_mode = str(saved_mode)
                saved_custom = self.catalog.get_meta("eis_freq_custom_list")
                if saved_custom:
                    self.eis_freq_custom_list = str(saved_custom)
                saved_on = self.catalog.get_meta("eis_freq_label_on")
                if saved_on:
                    self.eis_freq_label_on = str(saved_on)
                saved_m = self.catalog.get_meta("eis_frequency_markers")
                if saved_m:
                    self.eis_freq_markers = str(saved_m)
            except Exception as e:  # noqa: BLE001
                logger.debug("Could not load eis preferences: %s", e)

        # Requirement banners for each plot
        self.profiles_banner = RequirementsBanner()
        self.dqdv_banner = RequirementsBanner()
        self.efficiency_banner = RequirementsBanner()
        self.show_grid: bool = False
        self.show_dqdv_peaks: bool = False
        self.dqdv_peak_prominence: float = 0.05
        self.dqdv_max_peaks: int = 3
        self._updating_view_controls: bool = False

        self._expand_bridge = ExpandBridge()
        self._expand_bridge.param.watch(self._on_expand_close_event, "close_trigger")

        # Missing mass placeholders (same-size placeholder in the plot area)
        self._profiles_missing_mass = self._create_missing_mass_placeholder()
        self._dqdv_missing_mass = self._create_missing_mass_placeholder()
        self._efficiency_missing_mass = self._create_missing_mass_placeholder()
        self._retention_missing_mass = self._create_missing_mass_placeholder()
        self._expanded_missing_mass = self._create_missing_mass_placeholder()

        # Plot panes (Stretch both to fill 4:3 card wrapper without max-width restriction)
        self._profiles_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._dqdv_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._efficiency_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._retention_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._eis_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )

        # Loading skeleton panes
        self._profiles_loading = create_plot_skeleton("Computing voltage profiles…")
        self._dqdv_loading = create_plot_skeleton("Computing dQ/dV…")
        self._efficiency_loading = create_plot_skeleton("Computing cycle summary & CE…")
        self._retention_loading = create_plot_skeleton("Computing retention…")
        self._eis_loading = create_plot_skeleton("Computing EIS spectra…")

        self._init_eis_widgets()

        # Expanded view pane and title
        self._expanded_plot_pane = pn.pane.Plotly(
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )
        self._expanded_title_pane = pn.pane.HTML("<h3>Expanded Plot</h3>")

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
                "flex-wrap": "wrap", "min-width": "0",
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
            title="Retention vs cycle 1",
            plot_key="retention",
            plot_pane=self._retention_pane,
            missing_mass_pane=self._retention_missing_mass,
            loading_pane=self._retention_loading,
        )
        self._eis_card = self._build_eis_card()
        self._drt_card = DRTCard(self, EXP_PLOT_CARD_CSS, EIS_PLOT_WRAPPER_CSS)

        self._grid_row_top = pn.Row(
            profiles_card,
            dqdv_card,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={"display": "flex", "flex-direction": "row", "gap": "14px", "width": "100%", "box-sizing": "border-box", "flex": "0 0 auto", "flex-shrink": "0", "overflow": "visible"},
            margin=0,
        )
        self._grid_row_bottom = pn.Row(
            efficiency_card,
            retention_card,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={"display": "flex", "flex-direction": "row", "gap": "14px", "width": "100%", "box-sizing": "border-box", "flex": "0 0 auto", "flex-shrink": "0", "overflow": "visible"},
            margin=0,
        )
        self._grid_row_eis = pn.Row(
            self._eis_card,
            self._drt_card.card,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid-row"],
            stylesheets=[EXP_GRID_ROW_CSS],
            styles={"display": "flex", "flex-direction": "row", "gap": "14px", "width": "100%", "min-width": "0", "box-sizing": "border-box", "flex": "0 0 auto", "flex-shrink": "0", "overflow": "visible"},
            margin=0,
            visible=False,
        )
        self._grid_flex = pn.Column(
            self._grid_row_top,
            self._grid_row_bottom,
            self._grid_row_eis,
            sizing_mode="stretch_width",
            css_classes=["kabal-exp-grid"],
            styles={"display": "flex", "flex-direction": "column", "gap": "14px", "width": "100%", "min-width": "0", "box-sizing": "border-box", "flex": "0 0 auto", "flex-shrink": "0", "overflow": "visible"},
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
            "<div style='display: flex; flex-direction: column; align-items: center; justify-content: center; height: 360px; color: #5b5e64; text-align: center; gap: 10px;'>"
            "<div style='font-size: 20px; font-weight: 600; color: #1c1d1f;'>Select an experiment in the Library</div>"
            "<div style='font-size: 14px;'>Choose an experiment from the sidebar to view voltage profiles, dQ/dV, and cycling metrics.</div>"
            "</div>",
            visible=True,
        )

        # Row (b): plots region (the ONLY scroll container of the main area)
        self._plots_region = pn.Column(
            self._placeholder_pane,
            self._summary_card_pane,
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

    def panel(self) -> pn.Column:
        """Return the top-level viewable component for Experiment mode."""
        return self._main_container

    def _on_expand_close_event(self, _event: Any) -> None:
        if self.expanded_plot_key is not None:
            self.collapse_expanded_plot()

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update the active catalog manager."""
        self.catalog = catalog
        self.refresh()

    def set_active_experiment(self, exp_id: str | None) -> None:
        """Set active experiment and re-render."""
        self.active_experiment_id = exp_id
        self.current_single_cycle = 1
        if self.eis_analysis is not None:
            self.eis_analysis.invalidate()
        self.refresh()

    def refresh(self) -> None:
        """Recompute metrics and re-render summary card, controls, and plots."""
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
        self.eis_spectra = (
            self.catalog.get_experiment_eis_spectra(self.active_experiment_id)
            if self.catalog
            else []
        )
        self._sync_eis_stepper_labels()

        # 3. Compute first discharge capacity dynamically
        first_q_disp, first_q_unit, computed_c_rate, first_q_nom = self._compute_first_discharge_capacity(df, exp)

        # 4. Render Summary Card
        self._render_summary_card(exp, first_q_disp, first_q_unit, computed_c_rate, first_q_nom)

        # 5. Render Plots
        self._render_all_plots(df, exp)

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
                m for m in members
                if not m.get("is_duplicate") and (m.get("technique") or "").lower() in ("cycling", "mb", "gcpl", "cyc")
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
            f"Cycle {self.current_single_cycle} of {self.max_available_cycle}</span>"
        )

    def _compute_first_discharge_capacity(
        self, df: pd.DataFrame | None, exp: dict[str, Any]
    ) -> tuple[float | None, str, str, float | None]:
        """Dynamically compute first discharge capacity and C-rate for the summary card per Rule 14."""
        unit_str = "mAh" if self.capacity_mode == "nominal" else ("mAh/g" if self.capacity_mode == "specific" else "mAh/cm²")
        if df is None or df.empty or "voltage_V" not in df.columns:
            return None, unit_str, "—", None

        cell_role = exp.get("cell_role", "active")
        ref_mass = exp.get("active_mass_g") if cell_role == "control" else None
        first_hc = exp.get("first_half_cycle") or "discharge"

        try:
            _, rows = compute_cycle_summary(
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
                    nom_mAh = float(r.q_discharge_Ah * 1000.0) if r.q_discharge_Ah is not None and not np.isnan(r.q_discharge_Ah) else None
                    return float(r.q_discharge_disp), unit_str, c_rate, nom_mAh
            return None, unit_str, c_rate, None
        except (ValueError, KeyError, TypeError, IndexError):
            logger.debug("Failed to dynamically compute first discharge capacity for summary card")

        return None, unit_str, "—", None

    def _render_summary_card(
        self,
        exp: dict[str, Any],
        first_q: float | None,
        first_q_unit: str,
        computed_c_rate: str = "—",
        first_q_nom_mAh: float | None = None,
    ) -> None:
        """Render the top summary card matching Clean Laboratory mockup."""
        clean_label = format_experiment_row_label(exp)
        start_date = exp.get("start_date") or "—"
        c_rate = exp.get("nominal_c_rate") or exp.get("c_rate") or (computed_c_rate if computed_c_rate != "—" else None) or "—"

        mass_g = exp.get("active_mass_g")
        mass_conf = bool(exp.get("active_mass_confirmed"))
        if mass_g is not None and mass_g > 0:
            if not mass_conf:
                mass_html = f"<span class='kabal-status-badge kabal-badge-amber' style='font-family: \"IBM Plex Mono\", monospace; font-size: 15px; font-weight: 600; background: #fef9c3; color: #854d0e; padding: 2px 6px; border-radius: 4px; display: inline-block;' title='Read from file header (unconfirmed)'>{mass_g * 1000.0:.3f} mg</span>"
            else:
                mass_html = f"<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #1c1d1f;\">{mass_g * 1000.0:.3f} mg</span>"
        else:
            mass_html = "<span style=\"font-size: 14px; font-weight: 600; color: #d9383a; background: #fef2f2; padding: 2px 8px; border-radius: 4px; display: inline-block;\">Missing mass</span>"

        area_cm2 = exp.get("area_cm2")
        area_conf = bool(exp.get("area_confirmed"))
        if area_cm2 is not None and area_cm2 > 0:
            if not area_conf:
                area_html = f"<span class='kabal-status-badge kabal-badge-amber' style='font-family: \"IBM Plex Mono\", monospace; font-size: 15px; font-weight: 600; background: #fef9c3; color: #854d0e; padding: 2px 6px; border-radius: 4px; display: inline-block;' title='Read from file header (unconfirmed)'>{area_cm2:.3f} cm²</span>"
            else:
                area_html = f"<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #1c1d1f;\">{area_cm2:.3f} cm²</span>"
        else:
            area_html = "<span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #5b5e64;\">—</span>"

        theo_cap = exp.get("theoretical_capacity_mAh_g")
        theo_conf = bool(exp.get("theoretical_capacity_confirmed"))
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
        ref_elec = exp.get("reference_electrode")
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
        desc_html = f"<div style='font-size: 14px; color: #6b6e74; font-weight: 500;' title='{desc}'>{desc}</div>" if desc else ""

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
                badge_style = "background: #fef9c3; color: #854d0e; padding: 1px 5px; border-radius: 4px;" if not mass_conf else "color: #1c1d1f;"
                derived_parts.append(
                    f"<span>Specific <span class='{badge_class}' style='font-family: \"IBM Plex Mono\", monospace; font-size: 14px; font-weight: 500; {badge_style}'>{spec_val:.1f} mAh/g</span></span>"
                )

            # 2. Areal capacity (needs area)
            if area_cm2 is not None and area_cm2 > 0:
                areal_val = first_q_nom_mAh / area_cm2
                badge_class = "kabal-status-badge kabal-badge-amber" if not area_conf else ""
                badge_style = "background: #fef9c3; color: #854d0e; padding: 1px 5px; border-radius: 4px;" if not area_conf else "color: #1c1d1f;"
                derived_parts.append(
                    f"<span>Areal <span class='{badge_class}' style='font-family: \"IBM Plex Mono\", monospace; font-size: 14px; font-weight: 500; {badge_style}'>{areal_val:.3f} mAh/cm²</span></span>"
                )

            # 3. Utilization % (needs both mass and theoretical capacity)
            if mass_g is not None and mass_g > 0 and theo_cap is not None and theo_cap > 0:
                spec_val = first_q_nom_mAh / mass_g
                util_val = (spec_val / theo_cap) * 100.0
                unconf = (not mass_conf) or (not theo_conf)
                badge_class = "kabal-status-badge kabal-badge-amber" if unconf else ""
                badge_style = "background: #fef9c3; color: #854d0e; padding: 1px 5px; border-radius: 4px;" if unconf else "color: #1c1d1f;"
                derived_parts.append(
                    f"<span>Utilization <span class='{badge_class}' style='font-family: \"IBM Plex Mono\", monospace; font-size: 14px; font-weight: 500; {badge_style}'>{util_val:.1f}%</span></span>"
                )

        derived_html = (
            f"<div class='kabal-derived-capacities-row' style='display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 14px; color: #5b5e64; margin-top: 8px;'>"
            f"{' <span style=\"color:#94a3b8; font-weight:600;\">·</span> '.join(derived_parts)}"
            f"</div>"
            if derived_parts
            else ""
        )

        metrics_col = pn.pane.HTML(
            f"<div style='display: flex; flex-direction: column; gap: 4px;'>"
            f"<div style='display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 24px; min-width: 480px;'>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>Active mass</span>{mass_html}</div>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>Area</span>{area_html}</div>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>Theor. capacity</span>{theo_html}</div>"
            f"<div style='display: flex; flex-direction: column; gap: 4px;'><span style='font-size: 13px; color: #5b5e64;'>1st Disch. Q:</span><span style=\"font-family: 'IBM Plex Mono', monospace; font-size: 18px; font-weight: 500; color: #1c1d1f;\">{first_q_str}</span></div>"
            f"</div>"
            f"{derived_html}"
            f"</div>",
            margin=0,
        )

        unconfirmed_updates: dict[str, Any] = {}
        if mass_g is not None and mass_g > 0 and not mass_conf:
            unconfirmed_updates["active_mass_confirmed"] = True
        if area_cm2 is not None and area_cm2 > 0 and not area_conf:
            unconfirmed_updates["area_confirmed"] = True
        if theo_cap is not None and theo_cap > 0 and not theo_conf:
            unconfirmed_updates["theoretical_capacity_confirmed"] = True
        nom_cap = exp.get("nominal_capacity_mAh")
        if nom_cap is not None and nom_cap > 0 and not bool(exp.get("nominal_capacity_confirmed")):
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

        actions_list.extend([
            self._create_fig_btn,
            self._view_table_btn,
            self._add_comp_btn,
        ])

        actions_row = pn.Row(
            *actions_list,
            styles={"gap": "10px", "align-items": "center", "flex-wrap": "wrap", "min-width": "0"},
            margin=0,
        )

        def _apply_summary() -> None:
            self._summary_card_pane.clear()
            self._summary_card_pane.extend([
                left_col,
                pn.Spacer(height=12),
                metrics_col,
                pn.Spacer(height=14),
                actions_row,
            ])

        _safe_execute(_apply_summary)

    def _init_control_bar(self) -> None:
        """Initialize the shared control bar widgets."""
        # 1. Cycle selection widgets
        self._cycle_mode_btn = pn.widgets.RadioButtonGroup(
            name="Cycles",
            options=["All", "One", "Pick..."],
            value="All",
            button_type="default",
            width=180,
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
                self._exp_stepper_box.visible = (self.cycle_mode == "One")
                self._exp_pick_input.visible = (self.cycle_mode == "Pick...")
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

        cycles_group = pn.Row(
            pn.pane.HTML("<span style='font-size: 14px; font-weight: 600; color: #1c1d1f; white-space: nowrap;'>Cycles</span>", margin=(6, 4, 0, 0)),
            self._cycle_mode_btn,
            self._stepper_box,
            self._pick_input,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"},
            margin=0,
        )
        direction_group = pn.Row(
            pn.pane.HTML("<span style='font-size: 14px; font-weight: 600; color: #1c1d1f; white-space: nowrap;'>Direction</span>", margin=(6, 4, 0, 0)),
            self._direction_mode_btn,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"},
            margin=0,
        )
        units_group = pn.Row(
            pn.pane.HTML("<span style='font-size: 14px; font-weight: 600; color: #1c1d1f; white-space: nowrap;'>Units</span>", margin=(6, 4, 0, 0)),
            self._unit_mode_btn,
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "nowrap"},
            margin=0,
        )
        self._control_bar_pane.extend([
            cycles_group,
            direction_group,
            units_group,
        ])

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
            if cy_m in ["All", "One", "Pick..."]:
                self.cycle_mode = cy_m
                self._cycle_mode_btn.value = cy_m
                self._update_cycle_stepper_visibility()

        if "current_single_cycle" in settings:
            self.current_single_cycle = int(settings["current_single_cycle"])
            self._update_cycle_stepper_label()

        if "pick_cycle_spec" in settings:
            self.pick_cycle_spec = str(settings["pick_cycle_spec"])
            self._pick_input.value = self.pick_cycle_spec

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
            f"Cycle {self.current_single_cycle} of {self.max_available_cycle}</span>"
        )
        self._cycle_stepper_label.object = lbl_text
        if hasattr(self, "_exp_cycle_label"):
            self._exp_cycle_label.object = lbl_text

    def _create_missing_mass_placeholder(self) -> pn.Column:
        """Create same-size placeholder when specific capacity is selected without active mass."""
        msg_html = (
            "<div style='text-align: center; padding: 16px;'>"
            "<div style='font-size: 32px; margin-bottom: 8px;'>⚖️</div>"
            "<div style='font-size: 16px; font-weight: 600; color: #1c1d1f; margin-bottom: 4px;'>Needs active mass</div>"
            "<div style='font-size: 13px; color: #64748b; max-width: 260px; margin: 0 auto 12px auto;'>"
            "Specific capacity (mAh/g) requires active mass."
            "</div>"
            "</div>"
        )
        add_mass_btn = pn.widgets.Button(
            name="Add mass",
            button_type="primary",
            width=110,
            css_classes=["kabal-btn-primary", "kabal-add-mass-btn"],
            styles={"font-weight": "600"},
            margin=0,
        )

        def _on_add_mass(_e: Any) -> None:
            if get_busy_controller().is_busy:
                return
            if self.on_edit_experiment_requested:
                self.on_edit_experiment_requested("mass")

        add_mass_btn.on_click(_on_add_mass)

        return pn.Column(
            pn.pane.HTML(msg_html, margin=0),
            add_mass_btn,
            sizing_mode="stretch_both",
            styles={"width": "100%", "height": "100%", "align-items": "center", "justify-content": "center"},
            align="center",
            css_classes=["kabal-missing-mass-placeholder"],
            visible=False,
            margin=0,
        )

    def _init_expanded_container(self) -> None:
        """Initialize the full-screen expanded plot view with side controls panel."""
        self._expanded_close_btn = pn.widgets.Button(
            name="✕ Close",
            button_type="default",
            sizing_mode="stretch_width",
            height=36,
            css_classes=["kabal-expanded-close-btn", "kabal-btn-secondary"],
            styles={"font-weight": "600", "width": "100%"},
        )
        self._expanded_close_btn.on_click(lambda _e: self.collapse_expanded_plot())

        self._expanded_title_pane = pn.pane.HTML(
            "<h3 style='margin:4px 0 0 0; font-size:16px; font-weight:700; color:#1c1d1f; word-break:break-word;'>Expanded Plot</h3>",
            sizing_mode="stretch_width",
            margin=0,
        )

        divider = pn.pane.HTML("<hr style='border:none; border-top:1px solid #e3e1dc; margin:6px 0;'>", margin=0, sizing_mode="stretch_width")

        # 1. Expanded cycles controls
        self._exp_cycle_mode_btn = pn.widgets.RadioButtonGroup(
            name="Cycles",
            options=["All", "One", "Pick..."],
            value=self.cycle_mode,
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._exp_prev_cycle_btn = pn.widgets.Button(name="‹", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"])
        self._exp_next_cycle_btn = pn.widgets.Button(name="›", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"])
        self._exp_cycle_label = pn.pane.HTML(
            f"<span style='font-family: \"IBM Plex Mono\", monospace; font-size: 13px; font-weight: 500; padding: 0 4px;'>Cycle {self.current_single_cycle} of {self.max_available_cycle}</span>",
            margin=(6, 0, 0, 0),
        )
        self._exp_stepper_box = pn.Row(
            self._exp_prev_cycle_btn,
            self._exp_cycle_label,
            self._exp_next_cycle_btn,
            visible=(self.cycle_mode == "One"),
            sizing_mode="stretch_width",
            styles={"align-items": "center", "justify-content": "space-between"},
            margin=0,
        )
        self._exp_pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2, 5 or 1-5",
            value=self.pick_cycle_spec,
            sizing_mode="stretch_width",
            visible=(self.cycle_mode == "Pick..."),
            margin=0,
        )

        def _on_exp_cycle_mode(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.cycle_mode = event.new
            self._updating_view_controls = True
            try:
                self._cycle_mode_btn.value = event.new
            finally:
                self._updating_view_controls = False
            self._update_cycle_stepper_visibility()
            self._exp_stepper_box.visible = (self.cycle_mode == "One")
            self._exp_pick_input.visible = (self.cycle_mode == "Pick...")
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self._rerender_active_plots(), label="Updating cycles…")

        self._exp_cycle_mode_btn.param.watch(_on_exp_cycle_mode, "value")

        def _on_exp_prev(_e: Any) -> None:
            min_avail = self.available_cycles[0] if self.available_cycles else 1
            if self.current_single_cycle > min_avail:
                self.current_single_cycle -= 1
                self._update_cycle_stepper_label()
                self._sync_stepper_labels()
                if self.on_view_settings_changed:
                    self.on_view_settings_changed()
                run_busy(lambda: self._rerender_active_plots(), label="Updating cycle…")

        def _on_exp_next(_e: Any) -> None:
            if self.current_single_cycle < self.max_available_cycle:
                self.current_single_cycle += 1
                self._update_cycle_stepper_label()
                self._sync_stepper_labels()
                if self.on_view_settings_changed:
                    self.on_view_settings_changed()
                run_busy(lambda: self._rerender_active_plots(), label="Updating cycle…")

        self._exp_prev_cycle_btn.on_click(_on_exp_prev)
        self._exp_next_cycle_btn.on_click(_on_exp_next)

        def _on_exp_pick(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.pick_cycle_spec = event.new.strip()
            self._updating_view_controls = True
            try:
                self._pick_input.value = self.pick_cycle_spec
            finally:
                self._updating_view_controls = False
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self._rerender_active_plots(), label="Updating cycles…")

        self._exp_pick_input.param.watch(_on_exp_pick, "value")

        # 2. Expanded direction controls
        self._exp_direction_mode_btn = pn.widgets.RadioButtonGroup(
            name="Direction",
            options=["Charge", "Discharge", "Both"],
            value=self.direction_mode,
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def _on_exp_direction(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.direction_mode = event.new
            self._updating_view_controls = True
            try:
                self._direction_mode_btn.value = event.new
            finally:
                self._updating_view_controls = False
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self._rerender_active_plots(), label="Updating direction…")

        self._exp_direction_mode_btn.param.watch(_on_exp_direction, "value")

        # 3. Expanded units controls
        unit_val = "mAh" if self.capacity_mode == "nominal" else ("mAh/g" if self.capacity_mode == "specific" else "mAh/cm²")
        self._exp_unit_mode_btn = pn.widgets.RadioButtonGroup(
            name="Units",
            options=["mAh", "mAh/g", "mAh/cm²"],
            value=unit_val,
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def _on_exp_unit(event: Any) -> None:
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
                self._unit_mode_btn.value = val
            finally:
                self._updating_view_controls = False
            if self.on_view_settings_changed:
                self.on_view_settings_changed()
            run_busy(lambda: self.refresh(), label="Computing capacity…")

        self._exp_unit_mode_btn.param.watch(_on_exp_unit, "value")

        # 4. Plot options (Show grid)
        self._exp_grid_checkbox = pn.widgets.Checkbox(name="Show grid", value=self.show_grid)

        def _on_exp_grid(event: Any) -> None:
            self.show_grid = event.new
            run_busy(lambda: self._rerender_active_plots(), label="Updating grid…")

        self._exp_grid_checkbox.param.watch(_on_exp_grid, "value")

        # 5. Peak controls
        self._exp_show_peaks_toggle = pn.widgets.Switch(
            name="Peaks",
            value=self.show_dqdv_peaks,
            width=40,
            align="center",
            margin=0,
            css_classes=["kabal-peaks-switch"],
        )
        exp_peaks_label = pn.pane.HTML(
            "<label style='font-size:13px; font-weight:600; color:#1c1d1f; cursor:pointer; user-select:none; margin:0;'>Peaks</label>",
            align="center",
            margin=0,
        )
        exp_peaks_toggle_row = pn.Row(
            exp_peaks_label,
            self._exp_show_peaks_toggle,
            styles={"align-items": "center", "gap": "8px", "cursor": "pointer"},
            align="center",
            margin=(0, 0, 8, 0),
            css_classes=["kabal-peaks-toggle-box"],
        )
        self._exp_prom_slider = pn.widgets.FloatSlider(
            name="Min prominence",
            start=0.01,
            end=0.20,
            step=0.01,
            value=self.dqdv_peak_prominence,
            sizing_mode="stretch_width",
            visible=self.show_dqdv_peaks,
            margin=(0, 0, 4, 0),
        )
        self._exp_max_peaks_slider = pn.widgets.IntSlider(
            name="Max peaks / trace",
            start=1,
            end=10,
            step=1,
            value=self.dqdv_max_peaks,
            sizing_mode="stretch_width",
            visible=self.show_dqdv_peaks,
            margin=(0, 0, 4, 0),
        )
        self._exp_peaks_table_pane = pn.Column(sizing_mode="stretch_width")
        self._exp_peaks_card = pn.Card(
            self._exp_peaks_table_pane,
            title="Peak tracking",
            collapsed=False,
            sizing_mode="stretch_width",
            visible=self.show_dqdv_peaks,
            margin=(0, 0, 8, 0),
        )

        def _on_exp_peaks_toggle(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.show_dqdv_peaks = bool(event.new)
            self._updating_view_controls = True
            try:
                if hasattr(self, "_card_dqdv_peaks_toggle"):
                    self._card_dqdv_peaks_toggle.value = self.show_dqdv_peaks
            finally:
                self._updating_view_controls = False
            self._exp_prom_slider.visible = self.show_dqdv_peaks
            self._exp_max_peaks_slider.visible = self.show_dqdv_peaks
            self._exp_peaks_card.visible = self.show_dqdv_peaks
            if hasattr(self, "_card_dqdv_prom_slider"):
                self._card_dqdv_prom_slider.visible = self.show_dqdv_peaks
            if hasattr(self, "_card_dqdv_max_peaks_slider"):
                self._card_dqdv_max_peaks_slider.visible = self.show_dqdv_peaks
            if hasattr(self, "_card_dqdv_params_row"):
                self._card_dqdv_params_row.visible = self.show_dqdv_peaks
            run_busy(lambda: self._rerender_active_plots(), label="Updating peaks…")

        self._exp_show_peaks_toggle.param.watch(_on_exp_peaks_toggle, "value")

        def _on_exp_prom_change(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.dqdv_peak_prominence = float(event.new)
            self._updating_view_controls = True
            try:
                if hasattr(self, "_card_dqdv_prom_slider"):
                    self._card_dqdv_prom_slider.value = self.dqdv_peak_prominence
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._rerender_active_plots(), label="Updating prominence…")

        self._exp_prom_slider.param.watch(_on_exp_prom_change, "value")

        def _on_exp_max_peaks_change(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.dqdv_max_peaks = int(event.new)
            self._updating_view_controls = True
            try:
                if hasattr(self, "_card_dqdv_max_peaks_slider"):
                    self._card_dqdv_max_peaks_slider.value = self.dqdv_max_peaks
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._rerender_active_plots(), label="Updating max peaks…")

        self._exp_max_peaks_slider.param.watch(_on_exp_max_peaks_change, "value")

        self._exp_peaks_box = pn.Column(
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f; margin-bottom:4px;'>Peak Detection</div>", margin=0),
            exp_peaks_toggle_row,
            self._exp_prom_slider,
            self._exp_max_peaks_slider,
            self._exp_peaks_card,
            sizing_mode="stretch_width",
            visible=False,
            margin=0,
        )

        self._exp_cycling_box = pn.Column(
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f; margin-bottom:4px;'>Cycles</div>", margin=0),
            self._exp_cycle_mode_btn,
            self._exp_stepper_box,
            self._exp_pick_input,
            pn.Spacer(height=8),
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f; margin-bottom:4px;'>Direction</div>", margin=0),
            self._exp_direction_mode_btn,
            pn.Spacer(height=8),
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f; margin-bottom:4px;'>Units</div>", margin=0),
            self._exp_unit_mode_btn,
            pn.Spacer(height=8),
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f; margin-bottom:4px;'>Plot Options</div>", margin=0),
            self._exp_grid_checkbox,
            self._exp_peaks_box,
            sizing_mode="stretch_width",
            styles={"display": "flex", "flex-direction": "column", "gap": "10px"},
            margin=0,
        )

        # EIS Controls for expanded side panel
        self._exp_eis_type_btn = pn.widgets.RadioButtonGroup(
            name="Plot Type",
            options=["Nyquist", "Bode", "KK"],
            value=self.eis_plot_type,
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._exp_eis_mode_btn = pn.widgets.RadioButtonGroup(
            name="Spectra",
            options=["All", "One", "Pick..."],
            value=self.eis_spectrum_mode,
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._exp_eis_prev_btn = pn.widgets.Button(name="‹", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"])
        self._exp_eis_next_btn = pn.widgets.Button(name="›", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"])
        self._exp_eis_stepper_label = pn.pane.HTML("<span style='font-family: \"IBM Plex Mono\", monospace; font-size: 13px; font-weight: 500; padding: 0 4px;'>#1</span>", margin=(6, 0, 0, 0))
        self._exp_eis_prev_btn.on_click(self._on_eis_prev)
        self._exp_eis_next_btn.on_click(self._on_eis_next)
        self._exp_eis_stepper_box = pn.Row(
            self._exp_eis_prev_btn,
            self._exp_eis_stepper_label,
            self._exp_eis_next_btn,
            visible=(self.eis_spectrum_mode == "One"),
            sizing_mode="stretch_width",
            styles={"align-items": "center", "justify-content": "space-between"},
            margin=0,
        )
        self._exp_eis_pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2 or 1-3",
            value=self.eis_pick_spec,
            sizing_mode="stretch_width",
            visible=(self.eis_spectrum_mode == "Pick..."),
            margin=0,
        )
        self._exp_eis_area_checkbox = pn.widgets.Checkbox(
            name="Normalize by area (Ω·cm²)",
            value=self.eis_normalize_area,
            margin=0,
        )
        self._exp_eis_equal_axes_chk = pn.widgets.Checkbox(
            name="Equal axes (1:1)",
            value=self.eis_equal_axes,
            margin=0,
            css_classes=["kabal-eis-equal-axes-chk"],
        )
        self._exp_eis_exclude_neg_chk = pn.widgets.Checkbox(
            name="Exclude Z′ < 0 points",
            value=self.eis_exclude_negative_z_re,
            margin=0,
            css_classes=["kabal-eis-exclude-neg-chk"],
        )
        self._exp_eis_max_z_input = pn.widgets.TextInput(
            name="Max Z′ (Ω)",
            value="" if self.eis_max_z_re is None else f"{self.eis_max_z_re:.3g}",
            placeholder="Auto (Full Range)",
            sizing_mode="stretch_width",
            margin=0,
        )
        self._exp_eis_freq_mode_sel = pn.widgets.Select(
            name="Frequency labels",
            options=["None", "Every decade", "Semicircle tops", "Custom"],
            value=self.eis_freq_marker_mode,
            sizing_mode="stretch_width",
            margin=0,
        )
        self._exp_eis_custom_freq_input = pn.widgets.TextInput(
            name="Custom frequencies",
            placeholder="e.g. 1 MHz, 1 kHz, 1 Hz, 0.1 Hz",
            value=self.eis_freq_custom_list,
            sizing_mode="stretch_width",
            visible=(self.eis_freq_marker_mode == "Custom"),
            margin=0,
        )
        self._exp_eis_freq_label_on_sel = pn.widgets.Select(
            name="Label on",
            options=["First spectrum only", "All shown spectra"],
            value=self.eis_freq_label_on,
            sizing_mode="stretch_width",
            margin=0,
        )
        self._exp_eis_save_markers_btn = pn.widgets.Button(
            name="Save defaults",
            button_type="default",
            sizing_mode="stretch_width",
            css_classes=["kabal-btn-secondary"],
            margin=0,
        )
        self._exp_eis_save_markers_btn.on_click(self._on_save_markers)

        def _on_exp_eis_type_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_plot_type = e.new
            self._updating_view_controls = True
            try:
                self._card_eis_type_btn.value = e.new
            finally:
                self._updating_view_controls = False
            self._sync_eis_freq_visibility()
            run_busy(lambda: self._render_eis_plot(), label=f"Rendering {e.new} plot…")

        def _on_exp_eis_mode_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_spectrum_mode = e.new
            self._updating_view_controls = True
            try:
                self._card_eis_mode_btn.value = e.new
            finally:
                self._updating_view_controls = False
            is_one = (self.eis_spectrum_mode == "One")
            is_pick = (self.eis_spectrum_mode == "Pick...")
            self._card_eis_stepper_box.visible = is_one
            self._card_eis_pick_input.visible = is_pick
            self._exp_eis_stepper_box.visible = is_one
            self._exp_eis_pick_input.visible = is_pick
            self._sync_eis_stepper_labels()
            run_busy(lambda: self._render_eis_plot(), label="Updating spectra…")

        def _on_exp_eis_pick_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_pick_spec = e.new.strip()
            self._updating_view_controls = True
            try:
                self._card_eis_pick_input.value = self.eis_pick_spec
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating spectra…")

        def _on_exp_eis_area_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_normalize_area = bool(e.new)
            self._updating_view_controls = True
            try:
                self._card_eis_area_checkbox.value = self.eis_normalize_area
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating area normalization…")

        def _on_exp_eis_max_z_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            raw_str = (e.new or "").strip()
            try:
                val = float(raw_str) if raw_str else None
                self.eis_max_z_re = val if (val is not None and val > 0) else None
            except ValueError:
                self.eis_max_z_re = None
            self._updating_view_controls = True
            try:
                if hasattr(self, "_card_eis_max_z_input"):
                    self._card_eis_max_z_input.value = raw_str
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating Zoom…")

        def _on_exp_eis_freq_mode_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_freq_marker_mode = e.new
            self._updating_view_controls = True
            try:
                self._card_eis_freq_mode_sel.value = e.new
            finally:
                self._updating_view_controls = False
            self._sync_eis_freq_visibility()
            run_busy(lambda: self._render_eis_plot(), label="Updating frequency markers…")

        def _on_exp_eis_custom_freq_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_freq_custom_list = e.new.strip()
            self._updating_view_controls = True
            try:
                self._card_eis_custom_freq_input.value = self.eis_freq_custom_list
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating frequency markers…")

        def _on_exp_eis_freq_label_on_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_freq_label_on = e.new
            self._updating_view_controls = True
            try:
                self._card_eis_freq_label_on_sel.value = e.new
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating frequency markers…")

        def _on_exp_eis_equal_axes_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_equal_axes = bool(e.new)
            self._updating_view_controls = True
            try:
                self._card_eis_equal_axes_chk.value = self.eis_equal_axes
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating axis scaling…")

        def _on_exp_eis_exclude_neg_val(e: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_exclude_negative_z_re = bool(e.new)
            self._updating_view_controls = True
            try:
                self._card_eis_exclude_neg_chk.value = self.eis_exclude_negative_z_re
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating range filtering…")

        self._exp_eis_type_btn.param.watch(_on_exp_eis_type_val, "value")
        self._exp_eis_mode_btn.param.watch(_on_exp_eis_mode_val, "value")
        self._exp_eis_pick_input.param.watch(_on_exp_eis_pick_val, "value")
        self._exp_eis_area_checkbox.param.watch(_on_exp_eis_area_val, "value")
        self._exp_eis_equal_axes_chk.param.watch(_on_exp_eis_equal_axes_val, "value")
        self._exp_eis_exclude_neg_chk.param.watch(_on_exp_eis_exclude_neg_val, "value")
        self._exp_eis_max_z_input.param.watch(_on_exp_eis_max_z_val, "value")
        self._exp_eis_freq_mode_sel.param.watch(_on_exp_eis_freq_mode_val, "value")
        self._exp_eis_custom_freq_input.param.watch(_on_exp_eis_custom_freq_val, "value")
        self._exp_eis_freq_label_on_sel.param.watch(_on_exp_eis_freq_label_on_val, "value")

        self._exp_real_size_toggle = pn.widgets.Checkbox(
            name="Real-size (8.5 cm)",
            value=False,
            css_classes=["kabal-real-size-toggle"],
            margin=0,
        )
        real_size_row = pn.Row(
            self._exp_real_size_toggle,
            styles={"align-items": "center"},
            sizing_mode="stretch_width",
            margin=0,
        )

        def _on_real_size(event: Any) -> None:
            if event.new:
                self._expanded_plot_wrapper.styles = {
                    "width": "321px",
                    "height": "321px",
                    "aspect-ratio": "1 / 1",
                    "max-width": "100%",
                    "max-height": "100%",
                    "display": "flex",
                    "align-items": "center",
                    "justify-content": "center",
                    "box-sizing": "border-box",
                    "margin": "auto",
                }
            else:
                is_eis_exp = (self.expanded_plot_key == "eis")
                ratio = "1 / 1" if is_eis_exp else "4 / 3"
                if is_eis_exp:
                    w_str = "min(calc(100vw - 360px), calc(100vh - 40px))"
                    h_str = "min(calc(100vh - 40px), calc(100vw - 360px))"
                else:
                    w_str = "min(calc(100vw - 360px), calc((100vh - 40px) * 4 / 3))"
                    h_str = "min(calc(100vh - 40px), calc((100vw - 360px) * 3 / 4))"
                self._expanded_plot_wrapper.styles = {
                    "aspect-ratio": ratio,
                    "width": w_str,
                    "height": h_str,
                    "max-width": "100%",
                    "max-height": "100%",
                    "display": "flex",
                    "align-items": "center",
                    "justify-content": "center",
                    "box-sizing": "border-box",
                    "margin": "auto",
                }
            if self.expanded_plot_key == "eis":
                run_busy(lambda: self._render_eis_plot(), label="Updating layout…")
            else:
                run_busy(lambda: self._rerender_active_plots(), label="Updating layout…")

        self._exp_real_size_toggle.param.watch(_on_real_size, "value")

        self._exp_eis_box = pn.Column(
            pn.pane.HTML("<div style='font-size:13px; font-weight:600; color:#1c1d1f; margin-bottom:4px;'>EIS Options</div>"),
            self._exp_eis_type_btn,
            self._exp_eis_mode_btn,
            self._exp_eis_stepper_box,
            self._exp_eis_pick_input,
            self._exp_eis_area_checkbox,
            self._exp_eis_equal_axes_chk,
            self._exp_eis_exclude_neg_chk,
            self._exp_eis_max_z_input,
            self._exp_eis_freq_mode_sel,
            self._exp_eis_custom_freq_input,
            self._exp_eis_freq_label_on_sel,
            self._exp_eis_save_markers_btn,
            pn.pane.HTML("<hr style='border:none; border-top:1px solid #e3e1dc; margin:6px 0;'>", margin=0, sizing_mode="stretch_width"),
            real_size_row,
            visible=False,
            sizing_mode="stretch_width",
            styles={"display": "flex", "flex-direction": "column", "gap": "10px"},
        )

        side_panel = pn.Column(
            self._expanded_close_btn,
            self._expanded_title_pane,
            divider,
            self._exp_cycling_box,
            self._exp_eis_box,
            self._drt_card.exp_box,
            self._expand_bridge,
            css_classes=["kabal-expanded-side-panel"],
            stylesheets=[EXPANDED_SIDE_PANEL_CSS],
            styles={
                "flex": "0 0 300px",
                "min-width": "280px",
                "max-width": "320px",
                "width": "300px",
                "height": "100%",
                "display": "flex",
                "flex-direction": "column",
                "border-right": "1px solid #e3e1dc",
                "padding-right": "16px",
                "box-sizing": "border-box",
                "overflow-y": "auto",
                "overflow-x": "hidden",
                "gap": "12px",
            },
            margin=0,
        )

        # Plot wrapper and area
        self._expanded_plot_wrapper = pn.Column(
            self._expanded_plot_pane,
            self._expanded_missing_mass,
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
            self._drt_card.exp_kk_wrapper,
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
        self._expanded_container.clear()
        self._expanded_container.extend([
            side_panel,
            plot_area,
        ])

    def _expand_plot(self, plot_key: str, title: str) -> None:
        """Switch to full screen expanded single-plot view for the chosen plot."""
        def _do_expand() -> None:
            self.expanded_plot_key = plot_key
            self._expand_bridge.active = True

            def _apply():
                self._expanded_title_pane.object = f"<h3 style='margin:4px 0 0 0; font-size:16px; font-weight:700; color:#1c1d1f; word-break:break-word;'>{title} (Expanded)</h3>"
                is_eis = (plot_key == "eis")
                is_drt = (plot_key == "drt")
                # these boxes set an inline display:flex, which would override visible=False
                for box, show in (
                    (self._exp_cycling_box, not (is_eis or is_drt)),
                    (self._exp_eis_box, is_eis),
                    (self._drt_card.exp_box, is_drt),
                ):
                    box.visible = show
                    box.styles = {**box.styles, "display": "flex" if show else "none"}

                if is_eis:
                    self._expanded_plot_wrapper.stylesheets = [EXPANDED_PLOT_WRAPPER_CSS]
                    self._drt_card.exp_kk_wrapper.visible = False
                    self._drt_card.exp_kk_wrapper.styles = {**self._drt_card.exp_kk_wrapper.styles, "display": "none"}
                    self._expanded_plot_area.styles = {**self._expanded_plot_area.styles, "flex-direction": "column", "gap": "0px"}
                    self._updating_view_controls = True
                    try:
                        self._exp_eis_type_btn.value = self.eis_plot_type
                        self._exp_eis_mode_btn.value = self.eis_spectrum_mode
                        self._exp_eis_pick_input.value = self.eis_pick_spec
                        self._exp_eis_area_checkbox.value = self.eis_normalize_area
                        self._exp_eis_equal_axes_chk.value = self.eis_equal_axes
                        self._exp_eis_exclude_neg_chk.value = self.eis_exclude_negative_z_re
                        self._exp_eis_max_z_input.value = "" if self.eis_max_z_re is None else f"{self.eis_max_z_re:.3g}"
                        self._exp_eis_freq_mode_sel.value = self.eis_freq_marker_mode
                        self._exp_eis_custom_freq_input.value = self.eis_freq_custom_list
                        self._exp_eis_freq_label_on_sel.value = self.eis_freq_label_on
                    finally:
                        self._updating_view_controls = False
                    self._exp_eis_stepper_box.visible = (self.eis_spectrum_mode == "One")
                    self._exp_eis_pick_input.visible = (self.eis_spectrum_mode == "Pick...")
                    self._sync_eis_freq_visibility()
                    self._sync_eis_stepper_labels()
                    self._expanded_plot_wrapper.styles.update({
                        "aspect-ratio": "1 / 1",
                        "width": "min(calc(100vw - 360px), calc(100vh - 40px))",
                        "height": "min(calc(100vh - 40px), calc(100vw - 360px))",
                    })
                elif is_drt:
                    # DRT plot and Lin-KK residual plot side by side, both square
                    self._expanded_plot_wrapper.stylesheets = [EXPANDED_DRT_WRAPPER_CSS]
                    self._drt_card.exp_kk_wrapper.stylesheets = [EXPANDED_DRT_WRAPPER_CSS]
                    self._drt_card.exp_kk_wrapper.visible = True
                    self._drt_card.exp_kk_wrapper.styles = {**self._drt_card.exp_kk_wrapper.styles, "display": "flex"}
                    self._expanded_plot_area.styles = {**self._expanded_plot_area.styles, "flex-direction": "row", "gap": "16px"}
                    self._drt_card.fill_expanded()
                else:
                    self._expanded_plot_wrapper.stylesheets = [EXPANDED_PLOT_WRAPPER_CSS]
                    self._drt_card.exp_kk_wrapper.visible = False
                    self._drt_card.exp_kk_wrapper.styles = {**self._drt_card.exp_kk_wrapper.styles, "display": "none"}
                    self._expanded_plot_area.styles = {**self._expanded_plot_area.styles, "flex-direction": "column", "gap": "0px"}
                    self._expanded_plot_wrapper.styles.update({
                        "aspect-ratio": "4 / 3",
                        "width": "min(calc(100vw - 360px), calc((100vh - 40px) * 4 / 3))",
                        "height": "min(calc(100vh - 40px), calc((100vw - 360px) * 3 / 4))",
                    })
                    self._updating_view_controls = True
                    try:
                        self._exp_cycle_mode_btn.value = self.cycle_mode
                        self._exp_direction_mode_btn.value = self.direction_mode
                        unit_val = "mAh" if self.capacity_mode == "nominal" else ("mAh/g" if self.capacity_mode == "specific" else "mAh/cm²")
                        self._exp_unit_mode_btn.value = unit_val
                        self._exp_pick_input.value = self.pick_cycle_spec
                        self._exp_show_peaks_toggle.value = self.show_dqdv_peaks
                        self._exp_prom_slider.value = self.dqdv_peak_prominence
                        self._exp_max_peaks_slider.value = self.dqdv_max_peaks
                    finally:
                        self._updating_view_controls = False

                    self._exp_stepper_box.visible = (self.cycle_mode == "One")
                    self._exp_pick_input.visible = (self.cycle_mode == "Pick...")
                    self._sync_stepper_labels()
                    self._exp_grid_checkbox.value = self.show_grid

                    self._exp_peaks_box.visible = (plot_key == "dqdv")
                    self._exp_prom_slider.visible = self.show_dqdv_peaks
                    self._exp_max_peaks_slider.visible = self.show_dqdv_peaks
                    self._exp_peaks_card.visible = self.show_dqdv_peaks

                # Copy current figure
                if plot_key == "profiles":
                    fig = self._profiles_pane.object
                elif plot_key == "dqdv":
                    fig = self._dqdv_pane.object
                elif plot_key == "retention":
                    fig = self._retention_pane.object
                elif plot_key == "eis":
                    fig = self._eis_pane.object
                elif plot_key == "drt":
                    fig = self._drt_card.pane.object
                else:
                    fig = self._efficiency_pane.object

                if fig is not None:
                    fig.update_layout(autosize=True)
                    self._expanded_plot_pane.object = fig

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
                self._expanded_container.visible = True

            _safe_execute(_apply)
            self._rerender_active_plots()

        run_busy(_do_expand, label="Expanding plot…")

    def collapse_expanded_plot(self) -> None:
        """Collapse full screen expanded plot back to 3-plot grid."""
        def _do_collapse() -> None:
            self.expanded_plot_key = None
            self._expand_bridge.active = False

            def _apply():
                self._drt_card.exp_kk_wrapper.visible = False
                self._drt_card.exp_kk_wrapper.styles = {**self._drt_card.exp_kk_wrapper.styles, "display": "none"}
                self._expanded_plot_wrapper.stylesheets = [EXPANDED_PLOT_WRAPPER_CSS]
                self._expanded_plot_area.styles = {**self._expanded_plot_area.styles, "flex-direction": "column", "gap": "0px"}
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
                self._grid_flex.visible = True
                self._actions_bar_pane.visible = True
                self._control_bar_pane.visible = True
                self._summary_card_pane.visible = True

            _safe_execute(_apply)
            self._rerender_active_plots()
            self._render_eis_plot()

        run_busy(_do_collapse, label="Restoring 3 plots…")

    def _render_all_plots(self, df: pd.DataFrame | None, exp: dict[str, Any]) -> None:
        """Compute and render all three plots."""
        self._rerender_active_plots(df=df, exp=exp)
        self._render_eis_plot(exp=exp)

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
            f"<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap;'>{title}</h2>",
            align="center",
            margin=0,
            css_classes=["kabal-plot-card-title"],
        )

        expand_btn = pn.widgets.Button(
            name="⤢ Expand",
            button_type="default",
            width=85,
            css_classes=["kabal-expand-btn"],
            styles={
                "font-size": "14px",
                "font-weight": "500",
                "color": "#1f3a5f",
                "background": "transparent",
                "border": "none",
                "cursor": "pointer",
                "padding": "4px 8px",
            },
            align="center",
            margin=0,
        )
        expand_btn.on_click(lambda _e, k=plot_key, t=title: self._expand_plot(k, t))

        if plot_key == "dqdv":
            self._card_dqdv_peaks_toggle = pn.widgets.Switch(
                name="",
                value=self.show_dqdv_peaks,
                width=40,
                align="center",
                margin=0,
                css_classes=["kabal-peaks-switch"],
            )
            peaks_label = pn.pane.HTML(
                "<label style='font-size:13px; font-weight:600; color:#1c1d1f; cursor:pointer; user-select:none; margin:0;'>Peaks</label>",
                align="center",
                margin=0,
            )
            peaks_toggle_box = pn.Row(
                peaks_label,
                self._card_dqdv_peaks_toggle,
                styles={"align-items": "center", "gap": "6px", "cursor": "pointer"},
                align="center",
                margin=0,
                css_classes=["kabal-peaks-toggle-box"],
            )
            right_controls = pn.Row(
                peaks_toggle_box,
                expand_btn,
                styles={"align-items": "center", "gap": "14px"},
                align="center",
                margin=0,
            )
        else:
            right_controls = pn.Row(
                expand_btn,
                styles={"align-items": "center"},
                align="center",
                margin=0,
            )

        card_header = pn.Row(
            title_pane,
            pn.Spacer(sizing_mode="stretch_width"),
            right_controls,
            sizing_mode="stretch_width",
            styles={
                "align-items": "center",
                "justify-content": "space-between",
                "gap": "16px",
                "width": "100%",
                "min-height": "36px",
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
            elements.append(self._card_dqdv_params_row)

        plot_wrapper = pn.Column(
            loading_pane,
            missing_mass_pane,
            plot_pane,
            sizing_mode="stretch_width",
            css_classes=["kabal-plot-wrapper"],
            stylesheets=[EXP_PLOT_WRAPPER_CSS],
            styles={
                "aspect-ratio": "4 / 3",
                "width": "100%",
                "max-width": "100%",
                "margin": "0 auto",
                "position": "relative",
                "overflow": "hidden",
                "box-sizing": "border-box",
                "flex-shrink": "0",
            },
        )
        elements.append(plot_wrapper)

        card_styles = {
            "flex": "1 1 0",
            "flex-shrink": "0",
            "width": "calc(50% - 7px)",
            "min-width": "0",
            "display": "flex",
            "flex-direction": "column",
            "background": "#ffffff",
            "border": "1px solid #e3e1dc",
            "border-radius": "12px",
            "padding": "8px 12px 10px 12px",
            "box-sizing": "border-box",
            "margin-bottom": "0px",
            "overflow": "visible",
            "height": "auto",
        }

        return pn.Column(
            *elements,
            sizing_mode="stretch_width",
            css_classes=["kabal-plot-card"],
            stylesheets=[EXP_PLOT_CARD_CSS],
            styles=card_styles,
        )

    def _init_eis_widgets(self) -> None:
        """Initialize widgets for the EIS plot card and controls."""
        self._card_eis_type_btn = pn.widgets.RadioButtonGroup(
            name="EIS View",
            options=["Nyquist", "Bode", "KK"],
            value=self.eis_plot_type,
            button_type="default",
            width=190,
            margin=0,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._card_eis_options_btn = pn.widgets.Toggle(
            name="⚙ Options",
            value=False,
            button_type="default",
            width=90,
            css_classes=["kabal-btn-secondary", "kabal-kk-options-btn"],
            margin=0,
        )

        def _on_eis_options_toggle(event: Any) -> None:
            self._eis_options_box.visible = bool(event.new)

        self._card_eis_options_btn.param.watch(_on_eis_options_toggle, "value")

        def _on_eis_type(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_plot_type = event.new
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_type_btn"):
                    self._exp_eis_type_btn.value = event.new
            finally:
                self._updating_view_controls = False
            self._sync_eis_freq_visibility()
            run_busy(lambda: self._render_eis_plot(), label=f"Rendering {event.new} plot…")

        self._card_eis_type_btn.param.watch(_on_eis_type, "value")

        self._card_eis_mode_btn = pn.widgets.RadioButtonGroup(
            name="Spectra",
            options=["All", "One", "Pick..."],
            value=self.eis_spectrum_mode,
            button_type="default",
            width=150,
            margin=0,
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def _on_eis_mode(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_spectrum_mode = event.new
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_mode_btn"):
                    self._exp_eis_mode_btn.value = event.new
            finally:
                self._updating_view_controls = False
            is_one = (self.eis_spectrum_mode == "One")
            is_pick = (self.eis_spectrum_mode == "Pick...")
            self._card_eis_stepper_box.visible = is_one
            self._card_eis_pick_input.visible = is_pick
            if hasattr(self, "_exp_eis_stepper_box"):
                self._exp_eis_stepper_box.visible = is_one
                self._exp_eis_pick_input.visible = is_pick
            run_busy(lambda: self._render_eis_plot(), label="Updating spectra…")

        self._card_eis_mode_btn.param.watch(_on_eis_mode, "value")

        self._card_eis_prev_btn = pn.widgets.Button(
            name="‹", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"]
        )
        self._card_eis_next_btn = pn.widgets.Button(
            name="›", width=36, height=36, button_type="default", css_classes=["kabal-stepper-btn"]
        )
        self._card_eis_stepper_label = pn.pane.HTML(
            "<span style='font-family: \"IBM Plex Mono\", monospace; font-size: 13px; font-weight: 500; padding: 0 4px;'>#1</span>",
            margin=(6, 0, 0, 0),
        )

        self._card_eis_prev_btn.on_click(self._on_eis_prev)
        self._card_eis_next_btn.on_click(self._on_eis_next)

        self._card_eis_stepper_box = pn.Row(
            self._card_eis_prev_btn,
            self._card_eis_stepper_label,
            self._card_eis_next_btn,
            visible=False,
            styles={"align-items": "center", "gap": "6px"},
            margin=0,
        )

        self._card_eis_pick_input = pn.widgets.TextInput(
            placeholder="e.g. 1, 2 or 1-3",
            value=self.eis_pick_spec,
            width=120,
            visible=False,
            margin=0,
        )

        def _on_eis_pick(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_pick_spec = event.new.strip()
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_pick_input"):
                    self._exp_eis_pick_input.value = self.eis_pick_spec
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating spectra…")

        self._card_eis_pick_input.param.watch(_on_eis_pick, "value")

        self._card_eis_area_checkbox = pn.widgets.Checkbox(
            name="Area (Ω·cm²)",
            value=self.eis_normalize_area,
            margin=(4, 0, 0, 0),
        )

        def _on_eis_area(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_normalize_area = bool(event.new)
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_area_checkbox"):
                    self._exp_eis_area_checkbox.value = self.eis_normalize_area
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating area normalization…")

        self._card_eis_area_checkbox.param.watch(_on_eis_area, "value")

        self._card_eis_equal_axes_chk = pn.widgets.Checkbox(
            name="Equal axes",
            value=self.eis_equal_axes,
            margin=(4, 0, 0, 0),
            css_classes=["kabal-eis-equal-axes-chk"],
        )

        def _on_eis_equal_axes(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_equal_axes = bool(event.new)
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_equal_axes_chk"):
                    self._exp_eis_equal_axes_chk.value = self.eis_equal_axes
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating axis scaling…")

        self._card_eis_equal_axes_chk.param.watch(_on_eis_equal_axes, "value")

        self._card_eis_exclude_neg_chk = pn.widgets.Checkbox(
            name="Exclude Z′ < 0",
            value=self.eis_exclude_negative_z_re,
            margin=(4, 0, 0, 0),
            css_classes=["kabal-eis-exclude-neg-chk"],
        )

        def _on_eis_exclude_neg(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_exclude_negative_z_re = bool(event.new)
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_exclude_neg_chk"):
                    self._exp_eis_exclude_neg_chk.value = self.eis_exclude_negative_z_re
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating range filtering…")

        self._card_eis_exclude_neg_chk.param.watch(_on_eis_exclude_neg, "value")

        self._card_eis_max_z_input = pn.widgets.TextInput(
            name="Max Z′ (Ω)",
            value="" if self.eis_max_z_re is None else f"{self.eis_max_z_re:.3g}",
            placeholder="Auto",
            width=90,
            margin=0,
        )

        def _on_card_eis_max_z(event: Any) -> None:
            if self._updating_view_controls:
                return
            val_str = (event.new or "").strip()
            try:
                val = float(val_str) if val_str else None
                self.eis_max_z_re = val if (val is not None and val > 0) else None
            except ValueError:
                self.eis_max_z_re = None
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_max_z_input"):
                    self._exp_eis_max_z_input.value = val_str
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating Zoom…")

        self._card_eis_max_z_input.param.watch(_on_card_eis_max_z, "value")

        self._card_eis_freq_mode_sel = pn.widgets.Select(
            name="Markers",
            options=["None", "Every decade", "Semicircle tops", "Custom"],
            value=self.eis_freq_marker_mode,
            width=125,
            margin=0,
        )

        def _on_eis_freq_mode(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_freq_marker_mode = event.new
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_freq_mode_sel"):
                    self._exp_eis_freq_mode_sel.value = event.new
            finally:
                self._updating_view_controls = False
            self._sync_eis_freq_visibility()
            run_busy(lambda: self._render_eis_plot(), label="Updating frequency markers…")

        self._card_eis_freq_mode_sel.param.watch(_on_eis_freq_mode, "value")

        self._card_eis_custom_freq_input = pn.widgets.TextInput(
            placeholder="e.g. 1 MHz, 1 kHz, 1 Hz, 0.1 Hz",
            value=self.eis_freq_custom_list,
            width=155,
            visible=(self.eis_freq_marker_mode == "Custom"),
            margin=0,
        )

        def _on_eis_custom_freq(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_freq_custom_list = event.new.strip()
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_custom_freq_input"):
                    self._exp_eis_custom_freq_input.value = self.eis_freq_custom_list
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating frequency markers…")

        self._card_eis_custom_freq_input.param.watch(_on_eis_custom_freq, "value")

        self._card_eis_freq_label_on_sel = pn.widgets.Select(
            name="Label on",
            options=["First spectrum only", "All shown spectra"],
            value=self.eis_freq_label_on,
            width=135,
            margin=0,
        )

        def _on_eis_freq_label_on(event: Any) -> None:
            if self._updating_view_controls:
                return
            self.eis_freq_label_on = event.new
            self._updating_view_controls = True
            try:
                if hasattr(self, "_exp_eis_freq_label_on_sel"):
                    self._exp_eis_freq_label_on_sel.value = event.new
            finally:
                self._updating_view_controls = False
            run_busy(lambda: self._render_eis_plot(), label="Updating frequency markers…")

        self._card_eis_freq_label_on_sel.param.watch(_on_eis_freq_label_on, "value")

        self._card_eis_save_markers_btn = pn.widgets.Button(
            name="Save defaults",
            button_type="default",
            width=95,
            css_classes=["kabal-btn-secondary"],
            margin=(18, 0, 0, 0),
        )
        self._card_eis_save_markers_btn.on_click(self._on_save_markers)

    def _sync_eis_freq_visibility(self) -> None:
        """Sync visibility of frequency marker controls based on plot type and mode."""
        is_nyquist = (self.eis_plot_type == "Nyquist")
        is_custom = (self.eis_freq_marker_mode == "Custom")
        has_markers = (self.eis_freq_marker_mode != "None")

        if hasattr(self, "_card_eis_freq_mode_sel"):
            self._card_eis_equal_axes_chk.visible = is_nyquist
            self._card_eis_exclude_neg_chk.visible = is_nyquist
            self._card_eis_max_z_input.visible = is_nyquist
            self._card_eis_freq_mode_sel.visible = is_nyquist
            self._card_eis_custom_freq_input.visible = is_nyquist and is_custom
            self._card_eis_freq_label_on_sel.visible = is_nyquist and has_markers
            self._card_eis_save_markers_btn.visible = is_nyquist

        if hasattr(self, "_exp_eis_freq_mode_sel"):
            self._exp_eis_equal_axes_chk.visible = is_nyquist
            self._exp_eis_exclude_neg_chk.visible = is_nyquist
            self._exp_eis_freq_mode_sel.visible = is_nyquist
            self._exp_eis_custom_freq_input.visible = is_nyquist and is_custom
            self._exp_eis_freq_label_on_sel.visible = is_nyquist and has_markers
            self._exp_eis_save_markers_btn.visible = is_nyquist
            self._exp_eis_max_z_input.visible = is_nyquist

    def _on_eis_prev(self, _e: Any) -> None:
        if self.eis_current_single_idx > 1:
            self.eis_current_single_idx -= 1
            self._sync_eis_stepper_labels()
            run_busy(lambda: self._render_eis_plot(), label="Updating spectrum…")

    def _on_eis_next(self, _e: Any) -> None:
        if self.eis_current_single_idx < len(self.eis_spectra):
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
        """Update EIS stepper label text across card and expanded view."""
        n_specs = len(self.eis_spectra)
        if n_specs == 0:
            lbl = "No spectra"
        else:
            idx = max(1, min(self.eis_current_single_idx, n_specs))
            s = self.eis_spectra[idx - 1]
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
        if hasattr(self, "_card_eis_stepper_label"):
            self._card_eis_stepper_label.object = html_text
        if hasattr(self, "_exp_eis_stepper_label"):
            self._exp_eis_stepper_label.object = html_text

    def _build_eis_card(self) -> pn.Column:
        """Build the Electrochemical Impedance (EIS) plot card."""
        title_pane = pn.pane.HTML(
            "<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap;'>Electrochemical Impedance (EIS)</h2>",
            align="center",
            margin=0,
            css_classes=["kabal-plot-card-title"],
        )

        expand_btn = pn.widgets.Button(
            name="⤢ Expand",
            button_type="default",
            width=85,
            css_classes=["kabal-expand-btn"],
            styles={
                "font-size": "14px",
                "font-weight": "500",
                "color": "#1f3a5f",
                "background": "transparent",
                "border": "none",
                "cursor": "pointer",
                "padding": "4px 8px",
            },
            align="center",
            margin=0,
        )
        expand_btn.on_click(lambda _e: self._expand_plot("eis", "Electrochemical Impedance (EIS)"))

        card_header = pn.Row(
            title_pane,
            styles={"align-items": "center", "gap": "16px", "width": "100%", "min-height": "36px"},
            sizing_mode="stretch_width",
            margin=(0, 0, 4, 0),
            css_classes=["kabal-plot-card-header"],
        )

        # One wrapping row: plot type, spectra, markers, options, Expand
        params_row = pn.Row(
            self._card_eis_type_btn,
            self._card_eis_mode_btn,
            self._card_eis_stepper_box,
            self._card_eis_pick_input,
            self._card_eis_freq_mode_sel,
            self._card_eis_custom_freq_input,
            self._card_eis_options_btn,
            pn.Spacer(sizing_mode="stretch_width", min_width=0),
            expand_btn,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "10px", "flex-wrap": "wrap", "min-width": "0", "padding": "2px 0 6px 0"},
            margin=(0, 0, 4, 0),
            css_classes=["kabal-eis-card-params-row"],
        )

        # ⚙ Options: display options of the Nyquist view, then the Lin-KK options
        self._kk_panel.box.visible = True
        self._eis_options_box = pn.Column(
            pn.Row(
                self._card_eis_area_checkbox,
                self._card_eis_equal_axes_chk,
                self._card_eis_exclude_neg_chk,
                self._card_eis_max_z_input,
                self._card_eis_freq_label_on_sel,
                self._card_eis_save_markers_btn,
                styles={"align-items": "center", "gap": "10px", "flex-wrap": "wrap", "min-width": "0"},
                margin=0,
            ),
            self._kk_panel.box,
            visible=False,
            sizing_mode="stretch_width",
            css_classes=["kabal-eis-options"],
            styles={"gap": "8px", "padding": "8px 10px", "border": "1px solid #e3e1dc", "border-radius": "8px", "background": "#fafaf8"},
            margin=(0, 0, 8, 0),
        )
        plot_wrapper = pn.Column(
            self._eis_loading,
            self._eis_pane,
            sizing_mode="stretch_width",
            css_classes=["kabal-plot-wrapper", "kabal-eis-wrapper"],
            stylesheets=[EIS_PLOT_WRAPPER_CSS],
            styles={
                "aspect-ratio": "1 / 1",
                "width": "100%",
                "max-width": "100%",
                "margin": "0 auto",
                "position": "relative",
                "overflow": "hidden",
                "box-sizing": "border-box",
                "flex-shrink": "0",
            },
        )

        return pn.Column(
            card_header,
            params_row,
            self._eis_options_box,
            self._kk_summary_pane,
            plot_wrapper,
            sizing_mode="stretch_width",
            css_classes=["kabal-eis-card"],
            stylesheets=[EXP_PLOT_CARD_CSS],
            visible=False,
            styles={
                "flex": "1 1 0",
                "flex-shrink": "0",
                "width": "calc(50% - 7px)",
                "min-width": "0",
                "display": "flex",
                "flex-direction": "column",
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "12px",
                "padding": "8px 12px 10px 12px",
                "box-sizing": "border-box",
                "margin-bottom": "0px",
                "overflow": "visible",
                "height": "auto",
            },
        )

    def _render_eis_plot(self, exp: dict[str, Any] | None = None) -> None:
        """Render Electrochemical Impedance Spectroscopy (EIS) plot."""
        if not self.active_experiment_id or not self.catalog or not self.eis_spectra:
            def _hide():
                self._eis_pane.object = None
                self._eis_card.visible = False
                self._drt_card.card.visible = False
                self._grid_row_eis.visible = False
            _safe_execute(_hide)
            return

        if exp is None:
            exp = self.catalog.get_experiment(self.active_experiment_id)
        if not exp:
            return

        n_specs = len(self.eis_spectra)
        self.eis_current_single_idx = max(1, min(self.eis_current_single_idx, n_specs))

        # Derive timeline-based spectrum labels across all experiment spectra
        members = exp.get("members") or (self.catalog.get_experiment_members(self.active_experiment_id) if self.catalog else [])
        time_offsets = {m["dataset_id"]: float(m.get("time_offset_s") or 0.0) for m in members}
        dataset_seqs = {m["dataset_id"]: int(m.get("sequence_order") or 0) for m in members}

        cycle_end_times: dict[int, float] = {}
        if self.catalog:
            ts_df = self.catalog.get_experiment_timeseries(self.active_experiment_id)
            if ts_df is not None and not ts_df.empty and "cycle" in ts_df.columns and "time_s" in ts_df.columns:
                for c_num, grp in ts_df.groupby("cycle"):
                    if c_num > 0:
                        active = grp[grp["current_A"].abs() > 1e-6] if "current_A" in grp.columns else grp
                        if not active.empty:
                            if "half_cycle" in active.columns and len(active["half_cycle"].unique()) > 1:
                                first_hc = active["half_cycle"].iloc[0]
                                first_step_end = float(active[active["half_cycle"] == first_hc]["time_s"].max())
                                cycle_end_times[int(c_num)] = first_step_end
                            else:
                                cycle_end_times[int(c_num)] = float(active["time_s"].max())
                        else:
                            cycle_end_times[int(c_num)] = float(grp["time_s"].max())

        spectrum_start_times = {}
        for s in self.eis_spectra:
            offset = time_offsets.get(s.dataset_id, 0.0)
            if offset == 0.0 and self.catalog:
                ds = self.catalog.get_dataset(s.dataset_id)
                if ds and ds.get("header_extra"):
                    m_dt_str = ds["header_extra"].get("started") or ds["header_extra"].get("acquisition_started_on") or ds["header_extra"].get("timestamp")
                    exp_dt_str = exp.get("start_date") or exp.get("acquisition_started_on")
                    if m_dt_str and exp_dt_str:
                        from kabal.core.linking import parse_datetime_flexible

                        m_dt = parse_datetime_flexible(m_dt_str)
                        exp_dt = parse_datetime_flexible(exp_dt_str)
                        if m_dt and exp_dt and m_dt > exp_dt and float(s.time_s or 0.0) < 1000.0:
                            offset = (m_dt - exp_dt).total_seconds()
            spectrum_start_times[s.spectrum_id] = offset + float(s.time_s or 0.0)

        self._eis_derived_labels = derive_eis_spectrum_labels(
            spectra=self.eis_spectra,
            cycle_end_times=cycle_end_times if cycle_end_times else None,
            spectrum_start_times=spectrum_start_times,
            dataset_sequences=dataset_seqs,
            half_cycle_ends=half_cycle_end_times(ts_df),
        )
        self._sync_eis_stepper_labels()

        # Select spectra to plot
        if self.eis_spectrum_mode == "All":
            chosen_specs = self.eis_spectra
        elif self.eis_spectrum_mode == "One":
            chosen_specs = [self.eis_spectra[self.eis_current_single_idx - 1]]
        else:  # "Pick..."
            if not self.eis_pick_spec:
                chosen_specs = self.eis_spectra[:min(5, n_specs)]
            else:
                indices = parse_cycle_spec(self.eis_pick_spec, list(range(1, n_specs + 1)))
                chosen_specs = [self.eis_spectra[i - 1] for i in indices if 1 <= i <= n_specs]
                if not chosen_specs:
                    chosen_specs = self.eis_spectra[:1]

        spectra_data: list[dict[str, Any]] = []
        has_zero_idx = any(sp.spectrum_index == 0 for sp in self.eis_spectra)
        for s in chosen_specs:
            df_pts = self.catalog.get_eis_points(s.spectrum_id)
            if df_pts is None or df_pts.empty:
                continue

            ds = self.catalog.get_dataset(s.dataset_id)
            step_str = ""
            if ds and ds.get("source_filename"):
                fn_meta = extract_filename_metadata(ds["source_filename"])
                if fn_meta.get("sequence_index") is not None:
                    step_str = f"{fn_meta['sequence_index']:02d}"

            disp_idx = (s.spectrum_index + 1) if has_zero_idx else s.spectrum_index
            label = self._eis_derived_labels.get(s.spectrum_id, f"Spectrum #{disp_idx}")

            spectra_data.append({
                "points_df": df_pts,
                "label": label,
                "step_str": step_str,
                "spectrum_index": disp_idx,
                "time_s": spectrum_start_times.get(s.spectrum_id, s.time_s),
                "spectrum_id": s.spectrum_id,
            })

        # Lin-KK on read: flags (hollow points) or exclusion for Nyquist/Bode, residuals for the KK view
        kk_opts = self._kk_panel.opts
        kk_items, kk_rows, kk_evidence = self._apply_lin_kk(spectra_data, kk_opts)

        area_cm2 = exp.get("area_cm2")
        area_confirmed = bool(exp.get("area_confirmed"))

        cycle_key = (
            f"{self.eis_spectrum_mode}:{self.eis_current_single_idx}:{self.eis_pick_spec}:"
            f"{self.eis_freq_marker_mode}:{self.eis_freq_label_on}:{self.eis_max_z_re}:"
            f"{self.eis_equal_axes}:{self.eis_exclude_negative_z_re}:"
            f"{kk_opts.threshold_pct}:{kk_opts.exclude_flagged}:{kk_opts.fit_type}:{kk_opts.c}:{kk_opts.c0_mode}"
        )
        uirevision = f"{self.active_experiment_id}|eis|{self.eis_plot_type}|{cycle_key}|{self.eis_normalize_area}"

        if self.eis_plot_type == "KK":
            fig = build_kk_figure(
                items=kk_items,
                threshold_pct=kk_opts.threshold_pct,
                show_grid=self.show_grid,
                uirevision=uirevision,
            )
        elif self.eis_plot_type == "Nyquist":
            fig = build_nyquist_figure(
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
                uirevision=uirevision,
            )
        else:
            fig = build_bode_figure(
                spectra_data=spectra_data,
                area_cm2=area_cm2,
                area_confirmed=area_confirmed,
                normalize_area=self.eis_normalize_area,
                show_grid=self.show_grid,
                uirevision=uirevision,
            )

        def _apply():
            self._eis_pane.object = fig
            self._eis_card.visible = True
            self._grid_row_eis.visible = True
            if self.expanded_plot_key == "eis":
                self._expanded_plot_pane.object = fig
            show_kk = self.eis_plot_type == "KK"
            self._kk_summary_pane.object = kk_summary_html(kk_rows, kk_opts.threshold_pct, kk_opts.exclude_flagged)
            self._kk_summary_pane.visible = show_kk and bool(kk_rows)
            self._kk_panel.set_evidence(kk_evidence)
        _safe_execute(_apply)
        self._drt_card.refresh()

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
        def _task() -> None:
            self._render_eis_plot()
            self._drt_card.on_kk_changed()  # the DRT input changed: recompute (cached per input hash)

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
            kk_rows.append(
                {"label": label, "n_pass": int(passed.sum()), "n_total": kk.n_points, "m": kk.m, "mu": kk.mu}
            )
            kk_items.append(
                {"label": label, "freq": svc.arrays(sid)[0], "res_re": kk.res_re_pct, "res_im": kk.res_im_pct}
            )
            evidence.append((label, c0_evidence_text(kk.c0_info)))
        return kk_items, kk_rows, evidence

    def _resolve_selected_cycles(self) -> list[int] | None:
        """Resolve current cycle filter based on cycle_mode."""
        if self.cycle_mode == "All":
            return None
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

        selected_cycles = self._resolve_selected_cycles()
        ref_electrode = exp.get("reference_electrode") or ""
        cell_role = exp.get("cell_role", "active")
        active_ref_mass = exp.get("active_mass_g") if cell_role == "control" else None

        needs_mass = (
            self.capacity_mode == "specific"
            and not active_ref_mass
            and (exp.get("active_mass_g") is None or exp.get("active_mass_g") <= 0)
        )

        cycle_key = f"{self.cycle_mode}:{self.current_single_cycle}:{self.pick_cycle_spec}"
        uirevision = f"{self.active_experiment_id}|{cycle_key}|{self.direction_mode}|{self.capacity_mode}"

        req_mode = "nominal_profile"
        if self.capacity_mode == "specific":
            req_mode = "specific_profile"
        elif self.capacity_mode == "areal":
            req_mode = "areal_profile"

        exp_id = exp.get("experiment_id", "")
        from kabal.core.linking import format_base_experiment_label
        dname = format_base_experiment_label(exp, exp_id)
        clean_exp_meta = dict(exp)
        clean_exp_meta["name"] = dname

        dataset_tuples = [(df, clean_exp_meta)] if df is not None else []

        # Determine half-cycle step types from direction selector
        if self.direction_mode == "Discharge":
            step_types: tuple[str, ...] = ("discharge",)
        elif self.direction_mode == "Charge":
            step_types = ("charge",)
        else:
            step_types = ("charge", "discharge")

        # 1. Profiles plot
        p_check = self.profiles_banner.update_evaluation(
            req_mode, dataset_tuples, reference_mass_g=active_ref_mass
        )
        fig_p = None
        if not (needs_mass or p_check.status == "BLOCKED" or df is None or df.empty):
            try:
                traces = prepare_profile_series(
                    df=df,
                    exp_metadata=clean_exp_meta,
                    mode=self.capacity_mode,
                    cycle_filter=selected_cycles,
                    step_types=step_types,
                    reference_mass_g=active_ref_mass,
                )
                fig_p = build_profile_figure(
                    traces=traces,
                    is_single_exp=True,
                    mode=self.capacity_mode,
                    reference_electrode=ref_electrode,
                    show_grid=self.show_grid,
                    is_export=False,
                    uirevision=uirevision,
                )
            except ValueError:
                fig_p = None

        # 2. dQ/dV plot
        dq_req_mode = "nominal_dqdv"
        if self.capacity_mode == "specific":
            dq_req_mode = "specific_dqdv"
        elif self.capacity_mode == "areal":
            dq_req_mode = "areal_dqdv"

        dq_check = self.dqdv_banner.update_evaluation(
            dq_req_mode, dataset_tuples, reference_mass_g=active_ref_mass
        )
        fig_dq = None
        if not (needs_mass or dq_check.status == "BLOCKED" or df is None or df.empty):
            try:
                dq_traces = prepare_dqdv_series(
                    df=df,
                    exp_metadata=clean_exp_meta,
                    mode=self.capacity_mode,
                    cycle_filter=selected_cycles,
                    step_types=step_types,
                    reference_mass_g=active_ref_mass,
                    find_peaks_enabled=self.show_dqdv_peaks,
                    peak_prominence=self.dqdv_peak_prominence,
                    max_peaks_per_trace=self.dqdv_max_peaks,
                )
                fig_dq = build_dqdv_figure(
                    traces=dq_traces,
                    is_single_exp=True,
                    mode=self.capacity_mode,
                    reference_electrode=ref_electrode,
                    show_grid=self.show_grid,
                    show_peaks=self.show_dqdv_peaks,
                    is_export=False,
                    uirevision=uirevision,
                )
            except ValueError:
                fig_dq = None

        # 3. Efficiency & Retention plots
        eff_req_mode = "nominal_efficiency"
        if self.capacity_mode == "specific":
            eff_req_mode = "specific_efficiency"
        elif self.capacity_mode == "areal":
            eff_req_mode = "areal_efficiency"

        eff_check = self.efficiency_banner.update_evaluation(
            eff_req_mode, dataset_tuples, reference_mass_g=active_ref_mass
        )
        fig_eff = None
        fig_ret = None
        if not (needs_mass or eff_check.status == "BLOCKED" or df is None or df.empty):
            try:
                first_hc = exp.get("first_half_cycle") or "discharge"
                _sum_df, eff_rows = compute_cycle_summary(
                    df=df,
                    first_half_cycle=first_hc,
                    mode=self.capacity_mode,
                    active_mass_g=exp.get("active_mass_g"),
                    area_cm2=exp.get("area_cm2"),
                    reference_mass_g=active_ref_mass,
                )
                fig_eff = build_efficiency_figure(
                    datasets_summary=[(exp_id, dname, eff_rows, [])],
                    view_type="capacity_ce",
                    mode=self.capacity_mode,
                    capacity_direction=self.direction_mode,
                    show_ce=True,
                    show_incomplete_cycles=False,
                    show_grid=self.show_grid,
                    is_export=False,
                    uirevision=uirevision,
                )
                fig_ret = build_efficiency_figure(
                    datasets_summary=[(exp_id, dname, eff_rows, [])],
                    view_type="retention",
                    mode=self.capacity_mode,
                    capacity_direction=self.direction_mode,
                    reference_cycle=1,
                    retention_basis="discharge",
                    show_incomplete_cycles=False,
                    show_grid=self.show_grid,
                    is_export=False,
                    uirevision=uirevision,
                )
            except ValueError:
                fig_eff = None
                fig_ret = None

        # Safely assign objects on the event loop
        def _apply_panes() -> None:
            if needs_mass:
                self._profiles_missing_mass.visible = True
                self._profiles_pane.visible = False
                self._dqdv_missing_mass.visible = True
                self._dqdv_pane.visible = False
                self._efficiency_missing_mass.visible = True
                self._efficiency_pane.visible = False
                self._retention_missing_mass.visible = True
                self._retention_pane.visible = False
                self._expanded_missing_mass.visible = True
                self._expanded_plot_pane.visible = False
            else:
                self._profiles_missing_mass.visible = False
                self._profiles_pane.visible = (fig_p is not None)
                self._dqdv_missing_mass.visible = False
                self._dqdv_pane.visible = (fig_dq is not None)
                self._efficiency_missing_mass.visible = False
                self._efficiency_pane.visible = (fig_eff is not None)
                self._retention_missing_mass.visible = False
                self._retention_pane.visible = (fig_ret is not None)
                self._expanded_missing_mass.visible = False
                self._expanded_plot_pane.visible = True

            self._profiles_pane.object = fig_p
            self._dqdv_pane.object = fig_dq
            self._efficiency_pane.object = fig_eff
            self._retention_pane.object = fig_ret

            # Also update expanded plot if currently expanded
            if self.expanded_plot_key:
                if self.expanded_plot_key == "profiles":
                    fig_exp = fig_p
                elif self.expanded_plot_key == "dqdv":
                    fig_exp = fig_dq
                elif self.expanded_plot_key == "retention":
                    fig_exp = fig_ret
                elif self.expanded_plot_key == "eis":
                    fig_exp = self._eis_pane.object
                elif self.expanded_plot_key == "drt":
                    fig_exp = self._drt_card.pane.object
                else:
                    fig_exp = fig_eff

                if fig_exp is not None:
                    self._expanded_plot_pane.object = fig_exp

                if self.expanded_plot_key == "dqdv":
                    self._update_expanded_peaks_table(dq_traces or [])

        _safe_execute(_apply_panes)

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
                pn.pane.Markdown("*Select one cycle to show peaks.*", styles={"color": "#64748b", "font-size": "0.85rem"})
            )
            return

        rows = []
        for t in traces:
            for p in t.peaks:
                rows.append({
                    "Cycle": t.cycle,
                    "Direction": t.direction.capitalize(),
                    "Voltage (V)": f"{p.voltage_V:.4f}",
                    f"Height ({t.unit_str})": f"{p.height:.4f}",
                    "Prominence": f"{p.prominence:.4f}",
                })

        if not rows:
            self._exp_peaks_table_pane.append(
                pn.pane.Markdown("*No distinct peaks detected above prominence threshold.*", styles={"color": "#64748b", "font-size": "0.85rem"})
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
            sum_df, _rows = compute_cycle_summary(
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
                sum_df, _rows = compute_cycle_summary(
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
