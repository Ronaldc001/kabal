"""Properties Sidebar component for Kabal.

Per PRD Section 11 and Phase 5 Specifications:
- PROPERTIES (right): collapsible panel with parameters and actions for the active selection.
- Tab-aware:
  - On 'Metadata' or 'Data' tabs: shows Experiment Actions (Reprocess, Replace File).
  - On 'Profiles' tab: shows Profile Plot Controls:
    - Display Mode: Nominal (mAh), Specific (mAh/g), Areal (mAh/cm²).
    - Reference Mass: for control cells in Specific mode.
    - Cycle Selection: text input + quick buttons (All, Default, Every 5th, 1st & Last).
    - Segment Filter: Charge, Discharge.
    - Style Toggles: Show Gridlines.
    - Publication Export Card: Presets (1 column, 2 columns, Custom), aspect ratio,
      Download SVG (Vector), Download PNG (600 DPI).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import panel as pn
import param

from kabal.core.analysis.dqdv import (
    DELTA_V_RANGE_MV,
    SAVGOL_ORDER_RANGE,
    convert_smoothing_window_to_points,
)
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

TOGGLE_BUTTON_GROUP_CSS = """
.bk-btn-group {
    display: inline-flex !important;
    width: 100% !important;
    border-radius: 6px !important;
    overflow: hidden !important;
}

.bk-btn-group .bk-btn,
.bk-btn-group button {
    background-color: #ffffff !important;
    color: #475569 !important;
    border: 1px solid #d1d5db !important;
    font-weight: 500 !important;
    font-size: 0.85rem !important;
    box-shadow: none !important;
    transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease !important;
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

.bk-btn-group .bk-btn.bk-active::before,
.bk-btn-group button.bk-active::before {
    content: "✓ " !important;
    margin-right: 3px !important;
    font-weight: 700 !important;
    color: #ffffff !important;
}
"""


class PropertiesSidebar(param.Parameterized):
    """Right-side collapsible properties and actions panel."""

    catalog = param.Parameter(default=None)
    active_experiment_id = param.String(default="", allow_None=True)
    active_tab = param.String(default="Metadata")
    is_collapsed = param.Boolean(default=False)

    on_reprocess_requested = param.Parameter(default=None)
    on_replace_file_requested = param.Parameter(default=None)
    on_profile_controls_changed = param.Parameter(default=None)

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_reprocess: Callable[[str], None] | None = None,
        on_replace_file: Callable[[str], None] | None = None,
        **params: Any,
    ) -> None:
        super().__init__(
            catalog=catalog,
            on_reprocess_requested=on_reprocess,
            on_replace_file_requested=on_replace_file,
            **params,
        )
        self._profiles_view: Any = None

        # Profile controls widget state
        self._mode_select = pn.widgets.Select(
            name="Capacity Display Mode",
            options=["Nominal (mAh)", "Specific (mAh/g)", "Areal (mAh/cm²)"],
            value="Nominal (mAh)",
            sizing_mode="stretch_width",
        )
        self._ref_mass_select = pn.widgets.Select(
            name="Reference Mass (Control Cell)",
            options={},
            value=None,
            visible=False,
            sizing_mode="stretch_width",
        )
        # Cycle selection widgets: All / Single / Custom
        self._cycle_mode_select = pn.widgets.RadioButtonGroup(
            name="Cycle Mode",
            options=["All", "Single", "Custom"],
            value="All",
            sizing_mode="stretch_width",
            button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._cycle_prev_btn = pn.widgets.Button(
            name="◀",
            width=40,
            button_type="default",
            styles={"font-size": "0.85rem"},
        )
        self._cycle_next_btn = pn.widgets.Button(
            name="▶",
            width=40,
            button_type="default",
            styles={"font-size": "0.85rem"},
        )
        self._single_cycle_slider = pn.widgets.IntSlider(
            name="Cycle 1 of 1",
            start=1,
            end=1,
            value=1,
            sizing_mode="stretch_width",
        )
        self._single_cycle_container = pn.Column(
            pn.Row(
                self._cycle_prev_btn,
                self._cycle_next_btn,
                margin=(0, 0, 4, 0),
            ),
            self._single_cycle_slider,
            sizing_mode="stretch_width",
            visible=False,
        )

        self._cycle_input = pn.widgets.TextInput(
            name="Cycle Filter",
            value="default",
            placeholder="e.g. 1-10, every 5, last",
            sizing_mode="stretch_width",
        )

        # Responsive 2x2 grid for quick buttons (Rule 1)
        b_all = pn.widgets.Button(
            name="All", sizing_mode="stretch_width", button_type="default", styles={"font-size": "0.75rem"}
        )
        b_def = pn.widgets.Button(
            name="Default", sizing_mode="stretch_width", button_type="default", styles={"font-size": "0.75rem"}
        )
        b_5th = pn.widgets.Button(
            name="Every 5th", sizing_mode="stretch_width", button_type="default", styles={"font-size": "0.75rem"}
        )
        b_last = pn.widgets.Button(
            name="1st & Last", sizing_mode="stretch_width", button_type="default", styles={"font-size": "0.75rem"}
        )

        b_all.on_click(lambda _e: setattr(self._cycle_input, "value", "all"))
        b_def.on_click(lambda _e: setattr(self._cycle_input, "value", "default"))
        b_5th.on_click(lambda _e: setattr(self._cycle_input, "value", "every 5"))
        b_last.on_click(lambda _e: setattr(self._cycle_input, "value", "first, last"))

        self._custom_quick_grid = pn.Column(
            pn.Row(b_all, b_def, sizing_mode="stretch_width", margin=(0, 0, 4, 0)),
            pn.Row(b_5th, b_last, sizing_mode="stretch_width", margin=(0, 0, 4, 0)),
            sizing_mode="stretch_width",
            css_classes=["kabal-quick-cycles-grid"],
            margin=(0, 0, 8, 0),
        )
        self._custom_cycle_container = pn.Column(
            self._cycle_input,
            self._custom_quick_grid,
            sizing_mode="stretch_width",
            visible=False,
        )

        self._segments_check = pn.widgets.CheckButtonGroup(
            name="Segments",
            options=["Charge", "Discharge"],
            value=["Charge", "Discharge"],
            sizing_mode="stretch_width",
            button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._grid_check = pn.widgets.Checkbox(
            name="Show Gridlines",
            value=False,
        )

        # Export controls
        self._export_preset = pn.widgets.Select(
            name="Figure Width Preset",
            options=["1 column (8.5 cm)", "2 columns (17.8 cm)", "Custom (cm)"],
            value="1 column (8.5 cm)",
            sizing_mode="stretch_width",
        )
        self._custom_w_input = pn.widgets.FloatInput(
            name="Width (cm)",
            value=8.5,
            step=0.5,
            visible=False,
            sizing_mode="stretch_width",
        )
        self._aspect_select = pn.widgets.Select(
            name="Figure shape (width : height)",
            options=["4:3", "3:2", "1:1", "16:9", "Custom (W:H)"],
            value="4:3",
            sizing_mode="stretch_width",
        )
        self._custom_aspect_input = pn.widgets.FloatInput(
            name="Custom shape (W:H)",
            value=1.33,
            step=0.05,
            start=0.3,
            end=3.5,
            visible=False,
            sizing_mode="stretch_width",
        )

        self._svg_export_btn = pn.widgets.Button(
            name="Download SVG (Vector)",
            button_type="primary",
            sizing_mode="stretch_width",
            margin=(0, 0, 6, 0),
        )
        self._png_export_btn = pn.widgets.Button(
            name="Download PNG (600 DPI)",
            button_type="default",
            sizing_mode="stretch_width",
            margin=(0, 0, 6, 0),
        )

        # dQ/dV state and widgets
        self._dqdv_view: Any = None
        self._dqdv_settings: Any = None  # the project's shared dQ/dV settings (bind_dqdv_settings)
        self._applying_dqdv = False  # set while the inputs show the settings in force
        self._detected_resolution_V: float | None = None

        self._dqdv_delta_v_input = pn.widgets.FloatInput(
            name="Grid Step ΔV (mV)",
            value=1.0,
            step=0.5,
            start=DELTA_V_RANGE_MV[0],
            end=DELTA_V_RANGE_MV[1],
            sizing_mode="stretch_width",
        )
        self._dqdv_resolution_hint_pane = pn.pane.HTML(
            "",
            sizing_mode="stretch_width",
        )
        self._dqdv_smoothing_check = pn.widgets.Checkbox(
            name="Savitzky–Golay Smoothing",
            value=True,
        )
        self._dqdv_window_input = pn.widgets.FloatInput(
            name="Smoothing Window (mV)",
            value=10.0,
            step=1.0,
            start=1.0,
            end=100.0,
            sizing_mode="stretch_width",
        )
        self._dqdv_effective_window_pane = pn.pane.HTML(
            "<div style='font-size:11px; color:#475569; margin-top:-2px; margin-bottom:6px;'>Effective window: <b>11.0 mV</b> (11 points)</div>",
            sizing_mode="stretch_width",
        )
        self._dqdv_order_input = pn.widgets.IntInput(
            name="Polynomial Order",
            value=3,
            step=1,
            start=SAVGOL_ORDER_RANGE[0],
            end=SAVGOL_ORDER_RANGE[1],
            sizing_mode="stretch_width",
        )
        self._dqdv_raw_overlay_check = pn.widgets.Checkbox(
            name="Overlay raw (unsmoothed) dQ/dV",
            value=False,
        )
        self._dqdv_discharge_sign_select = pn.widgets.RadioButtonGroup(
            name="Discharge Sign",
            options=["Negative", "Absolute"],
            value="Negative",
            sizing_mode="stretch_width",
            button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._dqdv_trim_ir_check = pn.widgets.Checkbox(
            name="Trim Initial IR Jump",
            value=True,
        )
        self._dqdv_track_peaks_check = pn.widgets.Checkbox(
            name="Track Peaks & Show Table",
            value=True,
        )
        self._dqdv_peak_prominence_input = pn.widgets.FloatInput(
            name="Peak Prominence",
            value=None,
            step=0.01,
            placeholder="Auto (5% span)",
            sizing_mode="stretch_width",
        )

        # Efficiency state and widgets
        self._efficiency_view: Any = None
        self._eff_view_type_select = pn.widgets.Select(
            name="Plot View",
            options=["Capacity & CE", "Retention"],
            value="Capacity & CE",
            sizing_mode="stretch_width",
        )
        self._eff_retention_basis_select = pn.widgets.Select(
            name="Retention Basis",
            options=["Discharge capacity", "Charge capacity"],
            value="Discharge capacity",
            sizing_mode="stretch_width",
            visible=False,
        )
        self._eff_retention_ref_cycle_input = pn.widgets.IntInput(
            name="Retention Reference Cycle",
            value=1,
            start=1,
            end=1000,
            step=1,
            sizing_mode="stretch_width",
            visible=False,
        )
        self._eff_retention_label_pane = pn.pane.HTML(
            "<div style='font-size:12px; color:#475569; margin: 2px 0 8px 0;'>"
            "Plotting: <b>Retention vs cycle 1 (discharge)</b>"
            "</div>",
            sizing_mode="stretch_width",
            visible=False,
        )
        self._eff_ce_autoscale_check = pn.widgets.Checkbox(
            name="Autoscale CE Axis",
            value=False,
        )
        self._eff_ce_min_input = pn.widgets.FloatInput(
            name="CE Min (%)",
            value=80.0,
            step=5.0,
            sizing_mode="stretch_width",
        )
        self._eff_ce_max_input = pn.widgets.FloatInput(
            name="CE Max (%)",
            value=102.0,
            step=2.0,
            sizing_mode="stretch_width",
        )
        self._eff_ce_range_row = pn.Row(
            self._eff_ce_min_input,
            self._eff_ce_max_input,
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )
        self._eff_direction_label = pn.pane.HTML(
            "<label style='font-weight: 500; font-size: 0.85rem; color: #1e293b; margin-top: 4px; display: block;'>"
            "Plot Capacity"
            "</label>",
            sizing_mode="stretch_width",
        )
        self._eff_direction_select = pn.widgets.RadioButtonGroup(
            name="Plot Capacity",
            options=["Discharge", "Charge", "Both"],
            value="Discharge",
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )
        self._eff_show_ce_check = pn.widgets.Checkbox(
            name="Show Coulombic Efficiency",
            value=True,
        )
        self._eff_show_incomplete_check = pn.widgets.Checkbox(
            name="Show Incomplete Cycles",
            value=False,
        )
        self._eff_rate_bands_check = pn.widgets.Checkbox(
            name="Show Rate Bands",
            value=True,
        )

        self._setup_export_callbacks()
        self._setup_profile_control_watchers()
        self._setup_efficiency_control_watchers()

        self._panel = pn.Column(
            sizing_mode="stretch_height",
            width=320,
            css_classes=["kabal-properties-panel"],
            styles={
                "border-left": "1px solid #e4e4e7",
                "background-color": "#ffffff",
                "padding": "12px",
                "overflow-y": "auto",
            },
        )
        self.build_ui()

    def set_profiles_view(self, pv: Any) -> None:
        """Attach reference to active ProfilesView."""
        self._profiles_view = pv
        if pv and hasattr(pv, "on_cycle_bounds_changed"):
            pv.on_cycle_bounds_changed = self.update_cycle_bounds
        self._sync_to_profiles_view()

    def set_dqdv_view(self, dv: Any) -> None:
        """Attach reference to active DQDVView."""
        self._dqdv_view = dv
        if dv and hasattr(dv, "on_cycle_bounds_changed"):
            dv.on_cycle_bounds_changed = self.update_cycle_bounds
        if dv and hasattr(dv, "on_resolution_detected"):
            dv.on_resolution_detected = self.update_dqdv_resolution_hint
        self._sync_to_dqdv_view()

    def set_efficiency_view(self, ev: Any) -> None:
        """Attach reference to active EfficiencyView."""
        self._efficiency_view = ev
        if ev and hasattr(ev, "on_max_cycle_changed"):
            ev.on_max_cycle_changed = self._update_efficiency_cycle_bounds
        self._sync_to_efficiency_view()

    def _update_efficiency_cycle_bounds(self, max_cycle: int) -> None:
        """Update retention reference cycle bounds based on available dataset cycles."""
        max_c = max(1, max_cycle)
        self._eff_retention_ref_cycle_input.end = max_c
        self._eff_retention_ref_cycle_input.value = min(
            max(1, int(self._eff_retention_ref_cycle_input.value or 1)),
            max_c,
        )
        self._update_retention_label_display()

    def _update_retention_label_display(self) -> None:
        """Update HTML label indicating which reference cycle and basis retention is plotted against."""
        ref_c = int(self._eff_retention_ref_cycle_input.value or 1)
        basis = "discharge" if "Discharge" in str(self._eff_retention_basis_select.value) else "charge"
        self._eff_retention_label_pane.object = (
            f"<div style='font-size:12px; color:#475569; margin: 2px 0 8px 0;'>"
            f"Plotting: <b>Retention vs cycle {ref_c} ({basis})</b>"
            f"</div>"
        )

    def bind_dqdv_settings(self, settings: Any) -> None:
        """Share the project's dQ/dV settings (step, window, order) with the other views."""
        self._dqdv_settings = settings
        settings.subscribe(self._apply_dqdv_values)

    def _apply_dqdv_values(self, delta_v_mV: float, smoothing_window_mV: float, savgol_order: int) -> None:
        """Show the settings in force in the three inputs (silently) and refresh their hints."""
        self._applying_dqdv = True
        try:
            for widget, value in (
                (self._dqdv_delta_v_input, delta_v_mV),
                (self._dqdv_window_input, smoothing_window_mV),
                (self._dqdv_order_input, savgol_order),
            ):
                if widget.value != value:
                    widget.value = value
        finally:
            self._applying_dqdv = False
        self._update_dqdv_effective_window_display()
        self._refresh_resolution_hint_display()

    def update_dqdv_resolution_hint(self, res_V: float) -> None:
        """Update suggested resolution from dataset."""
        self._detected_resolution_V = res_V
        self._refresh_resolution_hint_display()

    def _refresh_resolution_hint_display(self) -> None:
        """Render resolution hint and step-finer warning."""
        if self._detected_resolution_V is None:
            self._dqdv_resolution_hint_pane.object = ""
            return
        res_mV = self._detected_resolution_V * 1000.0
        cur_delta_mV = float(self._dqdv_delta_v_input.value or 1.0)
        warning_html = ""
        if cur_delta_mV < 0.2 * res_mV:
            warning_html = (
                "<div style='font-size:11px; color:#b91c1c; margin-top:2px; font-weight:500;'>"
                "⚠️ Step is much finer than data resolution; risk of staircase artifacts."
                "</div>"
            )
        self._dqdv_resolution_hint_pane.object = (
            f"<div style='font-size:11px; color:#475569; margin-top:-2px; margin-bottom:4px;'>"
            f"Data resolution: ~<b>{res_mV:.2f} mV</b> (suggested)"
            f"{warning_html}"
            f"</div>"
        )

    def _update_dqdv_effective_window_display(self) -> None:
        """Calculate and display effective Savitzky-Golay smoothing window."""
        delta_V_V = max(1e-4, float(self._dqdv_delta_v_input.value or 1.0) / 1000.0)
        w_mV = max(1.0, float(self._dqdv_window_input.value or 10.0))
        order = int(self._dqdv_order_input.value or 3)
        pts = convert_smoothing_window_to_points(w_mV, delta_V_V=delta_V_V, polyorder=order)
        eff_mV = pts * (delta_V_V * 1000.0)
        self._dqdv_effective_window_pane.object = (
            f"<div style='font-size:11px; color:#475569; margin-top:-2px; margin-bottom:6px;'>"
            f"Effective window: <b>{eff_mV:.1f} mV</b> ({pts} points)"
            f"</div>"
        )

    def update_cycle_bounds(self, max_cycle: int) -> None:
        """Update single cycle slider bounds and label based on available dataset cycles."""
        max_c = max(1, max_cycle)
        self._single_cycle_slider.end = max_c
        self._single_cycle_slider.value = min(self._single_cycle_slider.value, max_c)
        self._single_cycle_slider.name = f"Cycle {self._single_cycle_slider.value} of {max_c}"

    def set_active_tab(self, tab_name: str) -> None:
        """Update active tab and refresh panel contents."""
        self.active_tab = tab_name
        self.build_ui()

    def set_active_experiment(self, exp_id: str | None) -> None:
        """Update active experiment and refresh properties."""
        self.active_experiment_id = exp_id or ""
        self._update_ref_mass_options()
        self.build_ui()

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update catalog and refresh properties."""
        self.catalog = catalog
        self._update_ref_mass_options()
        self.build_ui()

    def toggle_collapsed(self) -> None:
        """Toggle collapsed state."""
        self.is_collapsed = not self.is_collapsed
        self.build_ui()

    def _setup_export_callbacks(self) -> None:
        """Wire client-side browser export JS callbacks."""
        self._svg_export_btn.js_on_click(
            code="""
function findPlotEl(root) {
    if (!root) return null;
    const el = root.querySelector && (root.querySelector('.kabal-efficiency-plot .js-plotly-plot') || root.querySelector('.kabal-dqdv-plot .js-plotly-plot') || root.querySelector('.kabal-profile-plot .js-plotly-plot') || root.querySelector('.js-plotly-plot'));
    if (el) return el;
    const children = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const child of children) {
        if (child.shadowRoot) {
            const res = findPlotEl(child.shadowRoot);
            if (res) return res;
        }
    }
    return null;
}
var plotEl = findPlotEl(document.body);
if (plotEl && window.Plotly) {
    var w = Math.round(window.__kabal_export_width_px || 321);
    var h = Math.round(window.__kabal_export_height_px || 241);
    var fn = window.__kabal_export_filename || "export_vector";
    window.Plotly.downloadImage(plotEl, {
        format: 'svg',
        width: w,
        height: h,
        filename: fn
    });
}
"""
        )

        self._png_export_btn.js_on_click(
            code="""
function findPlotEl(root) {
    if (!root) return null;
    const el = root.querySelector && (root.querySelector('.kabal-efficiency-plot .js-plotly-plot') || root.querySelector('.kabal-dqdv-plot .js-plotly-plot') || root.querySelector('.kabal-profile-plot .js-plotly-plot') || root.querySelector('.js-plotly-plot'));
    if (el) return el;
    const children = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const child of children) {
        if (child.shadowRoot) {
            const res = findPlotEl(child.shadowRoot);
            if (res) return res;
        }
    }
    return null;
}
var plotEl = findPlotEl(document.body);
if (plotEl && window.Plotly) {
    var w = Math.round(window.__kabal_export_width_px || 321);
    var h = Math.round(window.__kabal_export_height_px || 241);
    var fn = window.__kabal_export_filename || "export_600dpi";
    window.Plotly.downloadImage(plotEl, {
        format: 'png',
        width: w,
        height: h,
        scale: 6.25,
        filename: fn
    });
}
"""
        )

    def _setup_profile_control_watchers(self) -> None:
        """Watch widget changes and synchronize with active view."""

        def sync_active_view(_event: Any = None) -> None:
            if self.active_tab == "Profiles":
                self._sync_to_profiles_view()
            elif self.active_tab == "dQ/dV":
                self._sync_to_dqdv_view()
            elif self.active_tab == "Efficiency":
                self._sync_to_efficiency_view()

        self._mode_select.param.watch(sync_active_view, "value")
        self._ref_mass_select.param.watch(sync_active_view, "value")
        self._cycle_input.param.watch(sync_active_view, "value")
        self._segments_check.param.watch(sync_active_view, "value")
        self._grid_check.param.watch(sync_active_view, "value")
        self._custom_w_input.param.watch(sync_active_view, "value")

        def on_aspect_change(event: Any) -> None:
            if event.new == "Custom (W:H)":
                self._custom_aspect_input.visible = True
            else:
                self._custom_aspect_input.visible = False
            sync_active_view()

        self._aspect_select.param.watch(on_aspect_change, "value")
        self._custom_aspect_input.param.watch(lambda _e: sync_active_view(), "value")

        def on_cycle_mode_change(event: Any) -> None:
            mode = event.new
            if mode == "All":
                self._single_cycle_container.visible = False
                self._custom_cycle_container.visible = False
            elif mode == "Single":
                self._single_cycle_container.visible = True
                self._custom_cycle_container.visible = False
                self._single_cycle_slider.name = (
                    f"Cycle {self._single_cycle_slider.value} of {self._single_cycle_slider.end}"
                )
            elif mode == "Custom":
                self._single_cycle_container.visible = False
                self._custom_cycle_container.visible = True
            sync_active_view()

        self._cycle_mode_select.param.watch(on_cycle_mode_change, "value")

        def on_slider_change(event: Any) -> None:
            self._single_cycle_slider.name = f"Cycle {event.new} of {self._single_cycle_slider.end}"
            if self._cycle_mode_select.value == "Single":
                sync_active_view()

        self._single_cycle_slider.param.watch(on_slider_change, "value")

        def on_prev_cycle(_event: Any) -> None:
            if self._single_cycle_slider.value > self._single_cycle_slider.start:
                self._single_cycle_slider.value -= 1

        def on_next_cycle(_event: Any) -> None:
            if self._single_cycle_slider.value < self._single_cycle_slider.end:
                self._single_cycle_slider.value += 1

        self._cycle_prev_btn.on_click(on_prev_cycle)
        self._cycle_next_btn.on_click(on_next_cycle)

        def on_preset_change(event: Any) -> None:
            if event.new == "Custom (cm)":
                self._custom_w_input.visible = True
            else:
                self._custom_w_input.visible = False
            sync_active_view()

        self._export_preset.param.watch(on_preset_change, "value")

        # dQ/dV specific watchers
        def on_dqdv_change(_event: Any = None) -> None:
            if self._applying_dqdv:
                return
            if (
                self._dqdv_settings is not None
                and _event is not None
                and _event.obj in (self._dqdv_delta_v_input, self._dqdv_window_input, self._dqdv_order_input)
            ):
                # the three numbers are the project's: saved and shown in every view; a refused value comes back through bind_dqdv_settings
                self._dqdv_settings.set(
                    float(self._dqdv_delta_v_input.value or 1.0),
                    float(self._dqdv_window_input.value or 10.0),
                    int(self._dqdv_order_input.value or 3),
                )
            self._update_dqdv_effective_window_display()
            self._refresh_resolution_hint_display()
            if self.active_tab == "dQ/dV":
                self._sync_to_dqdv_view()

        self._dqdv_delta_v_input.param.watch(on_dqdv_change, "value")
        self._dqdv_smoothing_check.param.watch(on_dqdv_change, "value")
        self._dqdv_window_input.param.watch(on_dqdv_change, "value")
        self._dqdv_order_input.param.watch(on_dqdv_change, "value")
        self._dqdv_raw_overlay_check.param.watch(on_dqdv_change, "value")
        self._dqdv_discharge_sign_select.param.watch(on_dqdv_change, "value")
        self._dqdv_trim_ir_check.param.watch(on_dqdv_change, "value")
        self._dqdv_track_peaks_check.param.watch(on_dqdv_change, "value")
        self._dqdv_peak_prominence_input.param.watch(on_dqdv_change, "value")

    def _setup_efficiency_control_watchers(self) -> None:
        """Watch efficiency widget changes and synchronize with EfficiencyView."""

        def on_view_type_change(event: Any) -> None:
            is_retention = event.new == "Retention"
            self._eff_direction_label.visible = not is_retention
            self._eff_direction_select.visible = not is_retention
            self._eff_show_ce_check.visible = not is_retention
            self._eff_retention_basis_select.visible = is_retention
            self._eff_retention_ref_cycle_input.visible = is_retention
            self._eff_retention_label_pane.visible = is_retention
            ce_visible = (not is_retention) and self._eff_show_ce_check.value
            self._eff_ce_autoscale_check.visible = ce_visible
            self._eff_ce_range_row.visible = ce_visible and (not self._eff_ce_autoscale_check.value)
            if self.active_tab == "Efficiency":
                self._sync_to_efficiency_view()

        self._eff_view_type_select.param.watch(on_view_type_change, "value")

        def on_retention_control_change(_event: Any = None) -> None:
            self._update_retention_label_display()
            if self.active_tab == "Efficiency":
                self._sync_to_efficiency_view()

        self._eff_retention_basis_select.param.watch(on_retention_control_change, "value")
        self._eff_retention_ref_cycle_input.param.watch(on_retention_control_change, "value")

        def on_autoscale_change(event: Any) -> None:
            self._eff_ce_range_row.visible = not event.new
            if self.active_tab == "Efficiency":
                self._sync_to_efficiency_view()

        self._eff_ce_autoscale_check.param.watch(on_autoscale_change, "value")

        def sync_eff(_event: Any = None) -> None:
            if self.active_tab == "Efficiency":
                self._sync_to_efficiency_view()

        def on_show_ce_change(event: Any) -> None:
            is_retention = self._eff_view_type_select.value == "Retention"
            ce_visible = (not is_retention) and event.new
            self._eff_ce_autoscale_check.visible = ce_visible
            self._eff_ce_range_row.visible = ce_visible and (not self._eff_ce_autoscale_check.value)
            sync_eff()

        self._eff_show_ce_check.param.watch(on_show_ce_change, "value")
        self._eff_direction_select.param.watch(sync_eff, "value")
        self._eff_show_incomplete_check.param.watch(sync_eff, "value")
        self._eff_ce_min_input.param.watch(sync_eff, "value")
        self._eff_ce_max_input.param.watch(sync_eff, "value")
        self._eff_rate_bands_check.param.watch(sync_eff, "value")

    def _update_ref_mass_options(self) -> None:
        """Populate reference mass choices for control cells from user-entered masses only."""
        if not self.catalog or not self.active_experiment_id:
            self._ref_mass_select.visible = False
            return

        exp = self.catalog.get_experiment(self.active_experiment_id)
        if not exp or exp.get("cell_role") != "control":
            self._ref_mass_select.visible = False
            return

        # Reference-mass options only list masses the user entered
        options: dict[str, float] = {}
        comp_mass = exp.get("composite_mass_g")
        if comp_mass is not None and comp_mass > 0:
            options[f"Composite Mass ({comp_mass * 1000.0:.2f} mg)"] = float(comp_mass)

        # Check if user entered active mass
        act_mass = exp.get("active_mass_g")
        if act_mass is not None and act_mass > 0 and exp.get("active_mass_confirmed"):
            options[f"Confirmed Mass ({act_mass * 1000.0:.2f} mg)"] = float(act_mass)

        if options:
            self._ref_mass_select.options = options
            first_key = next(iter(options))
            self._ref_mass_select.value = options[first_key]
            self._ref_mass_select.visible = self._mode_select.value.startswith("Specific")
        else:
            self._ref_mass_select.options = {}
            self._ref_mass_select.value = None
            self._ref_mass_select.visible = False

    def _sync_to_profiles_view(self) -> None:
        """Pass current widget values to the ProfilesView."""
        if not self._profiles_view:
            return

        # Mode
        mode_val = "nominal"
        if "Specific" in self._mode_select.value:
            mode_val = "specific"
        elif "Areal" in self._mode_select.value:
            mode_val = "areal"

        # Show/hide ref mass dropdown
        is_control = False
        if self.catalog and self.active_experiment_id:
            exp = self.catalog.get_experiment(self.active_experiment_id)
            is_control = bool(exp and exp.get("cell_role") == "control")
        self._ref_mass_select.visible = bool(is_control and mode_val == "specific" and self._ref_mass_select.options)

        # Segments
        segs = (
            [s.lower() for s in self._segments_check.value] if self._segments_check.value else ["charge", "discharge"]
        )

        # Dimensions
        if self._export_preset.value == "2 columns (17.8 cm)":
            w_cm = 17.8
        elif self._export_preset.value == "Custom (cm)":
            w_cm = float(self._custom_w_input.value or 8.5)
        else:
            w_cm = 8.5

        ref_val = float(self._ref_mass_select.value) if self._ref_mass_select.value else None
        ref_label = None
        if ref_val and self._ref_mass_select.options:
            for k, v in self._ref_mass_select.options.items():
                if v == ref_val:
                    ref_label = k
                    break

        # Determine cycle spec from cycle mode
        if self._cycle_mode_select.value == "All":
            cycle_spec = "all"
        elif self._cycle_mode_select.value == "Single":
            cycle_spec = str(self._single_cycle_slider.value)
        else:
            cycle_spec = self._cycle_input.value.strip() or "all"

        # Aspect ratio from figure shape preset (WYSIWYG)
        aspect_presets = {
            "4:3": 4.0 / 3.0,
            "3:2": 3.0 / 2.0,
            "1:1": 1.0,
            "16:9": 16.0 / 9.0,
        }
        if self._aspect_select.value in aspect_presets:
            aspect_val = aspect_presets[self._aspect_select.value]
        else:
            aspect_val = float(self._custom_aspect_input.value or 1.33)

        self._profiles_view.set_controls(
            capacity_mode=mode_val,
            cycle_spec=cycle_spec,
            step_types=tuple(segs),
            show_grid=self._grid_check.value,
            reference_mass_g=ref_val,
            reference_mass_label=ref_label,
            physical_width_cm=w_cm,
            aspect_ratio=aspect_val,
        )

    def _sync_to_dqdv_view(self) -> None:
        """Pass current widget values to the DQDVView."""
        if not self._dqdv_view:
            return

        mode_val = "nominal"
        if "Specific" in self._mode_select.value:
            mode_val = "specific"
        elif "Areal" in self._mode_select.value:
            mode_val = "areal"

        is_control = False
        if self.catalog and self.active_experiment_id:
            exp = self.catalog.get_experiment(self.active_experiment_id)
            is_control = bool(exp and exp.get("cell_role") == "control")
        self._ref_mass_select.visible = bool(is_control and mode_val == "specific" and self._ref_mass_select.options)

        segs = (
            [s.lower() for s in self._segments_check.value] if self._segments_check.value else ["charge", "discharge"]
        )

        if self._export_preset.value == "2 columns (17.8 cm)":
            w_cm = 17.8
        elif self._export_preset.value == "Custom (cm)":
            w_cm = float(self._custom_w_input.value or 8.5)
        else:
            w_cm = 8.5

        ref_val = float(self._ref_mass_select.value) if self._ref_mass_select.value else None
        ref_label = None
        if ref_val and self._ref_mass_select.options:
            for k, v in self._ref_mass_select.options.items():
                if v == ref_val:
                    ref_label = k
                    break

        if self._cycle_mode_select.value == "All":
            cycle_spec = "all"
        elif self._cycle_mode_select.value == "Single":
            cycle_spec = str(self._single_cycle_slider.value)
        else:
            cycle_spec = self._cycle_input.value.strip() or "all"

        aspect_presets = {
            "4:3": 4.0 / 3.0,
            "3:2": 3.0 / 2.0,
            "1:1": 1.0,
            "16:9": 16.0 / 9.0,
        }
        aspect_val = aspect_presets.get(self._aspect_select.value, float(self._custom_aspect_input.value or 1.33))

        delta_V_V = max(1e-4, float(self._dqdv_delta_v_input.value or 1.0) / 1000.0)
        smoothing_window_mV = max(1.0, float(self._dqdv_window_input.value or 10.0))
        savgol_order = int(self._dqdv_order_input.value or 3)
        discharge_neg = self._dqdv_discharge_sign_select.value == "Negative"

        self._update_dqdv_effective_window_display()
        self._refresh_resolution_hint_display()

        self._dqdv_view.set_controls(
            capacity_mode=mode_val,
            cycle_spec=cycle_spec,
            step_types=tuple(segs),
            delta_V_V=delta_V_V,
            apply_smoothing=self._dqdv_smoothing_check.value,
            smoothing_window_mV=smoothing_window_mV,
            savgol_order=savgol_order,
            show_raw_overlay=self._dqdv_raw_overlay_check.value,
            discharge_negative=discharge_neg,
            show_peaks=self._dqdv_track_peaks_check.value,
            peak_prominence=self._dqdv_peak_prominence_input.value,
            trim_ir=self._dqdv_trim_ir_check.value,
            show_grid=self._grid_check.value,
            reference_mass_g=ref_val,
            reference_mass_label=ref_label,
            physical_width_cm=w_cm,
            aspect_ratio=aspect_val,
        )

    def _sync_to_efficiency_view(self) -> None:
        """Pass current widget values to the EfficiencyView."""
        if not self._efficiency_view:
            return

        mode_val = "nominal"
        if "Specific" in self._mode_select.value:
            mode_val = "specific"
        elif "Areal" in self._mode_select.value:
            mode_val = "areal"

        is_control = False
        if self.catalog and self.active_experiment_id:
            exp = self.catalog.get_experiment(self.active_experiment_id)
            is_control = bool(exp and exp.get("cell_role") == "control")
        self._ref_mass_select.visible = bool(is_control and mode_val == "specific" and self._ref_mass_select.options)

        if self._export_preset.value == "2 columns (17.8 cm)":
            w_cm = 17.8
        elif self._export_preset.value == "Custom (cm)":
            w_cm = float(self._custom_w_input.value or 8.5)
        else:
            w_cm = 8.5

        ref_val = float(self._ref_mass_select.value) if self._ref_mass_select.value else None
        ref_label = None
        if ref_val and self._ref_mass_select.options:
            for k, v in self._ref_mass_select.options.items():
                if v == ref_val:
                    ref_label = k
                    break

        aspect_presets = {
            "4:3": 4.0 / 3.0,
            "3:2": 3.0 / 2.0,
            "1:1": 1.0,
            "16:9": 16.0 / 9.0,
        }
        aspect_val = aspect_presets.get(self._aspect_select.value, float(self._custom_aspect_input.value or 1.33))

        view_type = "capacity_ce" if self._eff_view_type_select.value == "Capacity & CE" else "retention"
        ret_basis = "discharge" if "Discharge" in str(self._eff_retention_basis_select.value) else "charge"
        ret_ref_c = int(self._eff_retention_ref_cycle_input.value or 1)

        ce_min = float(self._eff_ce_min_input.value or 80.0)
        ce_max = float(self._eff_ce_max_input.value or 102.0)
        ce_range = None if self._eff_ce_autoscale_check.value else (ce_min, ce_max)

        self._efficiency_view.set_controls(
            capacity_mode=mode_val,
            view_type=view_type,
            capacity_direction=self._eff_direction_select.value,
            show_ce=self._eff_show_ce_check.value,
            show_incomplete_cycles=self._eff_show_incomplete_check.value,
            retention_basis=ret_basis,
            retention_ref_cycle=ret_ref_c,
            ce_autoscale=self._eff_ce_autoscale_check.value,
            ce_range=ce_range,
            show_rate_bands=self._eff_rate_bands_check.value,
            show_grid=self._grid_check.value,
            reference_mass_g=ref_val,
            reference_mass_label=ref_label,
            physical_width_cm=w_cm,
            aspect_ratio=aspect_val,
        )

    def build_ui(self) -> None:
        """Render properties panel content depending on active tab."""
        self._panel.clear()

        if self.is_collapsed:
            self._panel.width = 44
            expand_btn = pn.widgets.Button(
                name="◀",
                button_type="default",
                width=32,
                styles={"font-size": "0.9rem"},
            )
            expand_btn.on_click(lambda _e: self.toggle_collapsed())
            self._panel.append(expand_btn)
            return

        self._panel.width = 320

        # Header with collapse button
        collapse_btn = pn.widgets.Button(
            name="▶",
            button_type="default",
            width=32,
            styles={"font-size": "0.8rem"},
        )
        collapse_btn.on_click(lambda _e: self.toggle_collapsed())

        if self.active_tab == "Profiles":
            header_title = "Profile Controls"
        elif self.active_tab == "dQ/dV":
            header_title = "dQ/dV Controls"
        elif self.active_tab == "Efficiency":
            header_title = "Efficiency Controls"
        else:
            header_title = "Properties"

        header_row = pn.Row(
            pn.pane.HTML(f"<h4 style='margin:0; color:#1f3a5f;'>{header_title}</h4>"),
            pn.Spacer(),
            collapse_btn,
            sizing_mode="stretch_width",
            margin=(0, 0, 10, 0),
        )

        if self.active_tab == "Profiles":
            self._render_profile_controls(header_row)
            self._sync_to_profiles_view()
        elif self.active_tab == "dQ/dV":
            self._render_dqdv_controls(header_row)
            self._sync_to_dqdv_view()
        elif self.active_tab == "Efficiency":
            self._render_efficiency_controls(header_row)
            self._sync_to_efficiency_view()
        else:
            self._render_experiment_actions(header_row)

    def _render_efficiency_controls(self, header_row: pn.Row) -> None:
        """Render controls and export options for Efficiency tab."""
        # Ensure retention and display controls visibility matches current view type
        is_retention = self._eff_view_type_select.value == "Retention"
        self._eff_direction_label.visible = not is_retention
        self._eff_direction_select.visible = not is_retention
        self._eff_show_ce_check.visible = not is_retention
        self._eff_retention_basis_select.visible = is_retention
        self._eff_retention_ref_cycle_input.visible = is_retention
        self._eff_retention_label_pane.visible = is_retention
        ce_visible = (not is_retention) and self._eff_show_ce_check.value
        self._eff_ce_autoscale_check.visible = ce_visible
        self._eff_ce_range_row.visible = ce_visible and (not self._eff_ce_autoscale_check.value)
        self._update_retention_label_display()

        # 1. Display Card
        display_card = pn.Card(
            self._mode_select,
            self._ref_mass_select,
            self._eff_view_type_select,
            self._eff_direction_label,
            self._eff_direction_select,
            self._eff_show_ce_check,
            self._eff_retention_basis_select,
            self._eff_retention_ref_cycle_input,
            self._eff_retention_label_pane,
            self._eff_ce_autoscale_check,
            self._eff_ce_range_row,
            self._eff_show_incomplete_check,
            self._eff_rate_bands_check,
            self._grid_check,
            title="Display Options",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        # 2. Publication Export Card (reused)
        export_card = pn.Card(
            self._export_preset,
            self._custom_w_input,
            self._aspect_select,
            self._custom_aspect_input,
            self._svg_export_btn,
            self._png_export_btn,
            pn.pane.HTML(
                "<div style='font-size:11px; color:#64748b; line-height:1.4; margin-top:4px;'>"
                "• SVG: 100% vector paths, no rasterization.<br>"
                "• PNG: Publication-standard 600 DPI.<br>"
                "• Fixed font point sizes (12 pt axis, 10 pt ticks)."
                "</div>"
            ),
            title="Publication Export",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        self._panel.extend([header_row, display_card, export_card])

    def _render_dqdv_controls(self, header_row: pn.Row) -> None:
        """Render controls and export options for dQ/dV tab."""
        # 1. Display & Cycles Card
        cycle_label_pane = pn.pane.HTML(
            "<label style='font-weight: 500; font-size: 0.85rem; color: #1e293b; margin-top: 4px; display: block;'>"
            "Cycle Selection"
            "</label>"
        )

        display_card = pn.Card(
            self._mode_select,
            self._ref_mass_select,
            cycle_label_pane,
            self._cycle_mode_select,
            self._single_cycle_container,
            self._custom_cycle_container,
            self._segments_check,
            self._grid_check,
            title="Display & Cycles",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        # 2. dQ/dV Parameters Card
        dqdv_params_card = pn.Card(
            self._dqdv_delta_v_input,
            self._dqdv_resolution_hint_pane,
            self._dqdv_smoothing_check,
            self._dqdv_window_input,
            self._dqdv_effective_window_pane,
            self._dqdv_order_input,
            self._dqdv_raw_overlay_check,
            pn.pane.HTML(
                "<label style='font-weight:500; font-size:0.85rem; color:#1e293b; margin-top:4px; display:block;'>"
                "Discharge Sign"
                "</label>"
            ),
            self._dqdv_discharge_sign_select,
            self._dqdv_trim_ir_check,
            self._dqdv_track_peaks_check,
            self._dqdv_peak_prominence_input,
            title="dQ/dV Parameters",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        # 3. Publication Export Card (reused)
        export_card = pn.Card(
            self._export_preset,
            self._custom_w_input,
            self._aspect_select,
            self._custom_aspect_input,
            self._svg_export_btn,
            self._png_export_btn,
            pn.pane.HTML(
                "<div style='font-size:11px; color:#64748b; line-height:1.4; margin-top:4px;'>"
                "• SVG: 100% vector paths, no rasterization.<br>"
                "• PNG: Publication-standard 600 DPI.<br>"
                "• Fixed font point sizes (12 pt axis, 10 pt ticks)."
                "</div>"
            ),
            title="Publication Export",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        self._panel.extend([header_row, display_card, dqdv_params_card, export_card])

    def _render_profile_controls(self, header_row: pn.Row) -> None:
        """Render controls and export options for Profiles tab."""
        # 1. Plot Parameters Card
        cycle_label_pane = pn.pane.HTML(
            "<label style='font-weight: 500; font-size: 0.85rem; color: #1e293b; margin-top: 4px; display: block;'>"
            "Cycle Selection"
            "</label>"
        )

        params_card = pn.Card(
            self._mode_select,
            self._ref_mass_select,
            cycle_label_pane,
            self._cycle_mode_select,
            self._single_cycle_container,
            self._custom_cycle_container,
            self._segments_check,
            self._grid_check,
            title="Profile Display",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        # 2. Publication Export Card
        export_card = pn.Card(
            self._export_preset,
            self._custom_w_input,
            self._aspect_select,
            self._custom_aspect_input,
            self._svg_export_btn,
            self._png_export_btn,
            pn.pane.HTML(
                "<div style='font-size:11px; color:#64748b; line-height:1.4; margin-top:4px;'>"
                "• SVG: 100% vector paths, no rasterization.<br>"
                "• PNG: Publication-standard 600 DPI.<br>"
                "• Fixed font point sizes (12 pt axis, 10 pt ticks)."
                "</div>"
            ),
            title="Publication Export",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        self._panel.extend([header_row, params_card, export_card])

    def _render_experiment_actions(self, header_row: pn.Row) -> None:
        """Render reprocess and replace actions for Metadata and Data tabs."""
        if not self.catalog or not self.active_experiment_id:
            placeholder = pn.pane.Markdown(
                "*Select an experiment in the Data panel to inspect its properties and actions.*",
                styles={"color": "#64748b", "font-size": "0.85rem"},
            )
            self._panel.extend([header_row, placeholder])
            return

        exp = self.catalog.get_experiment(self.active_experiment_id)
        if not exp:
            self._panel.extend([header_row, pn.pane.Markdown("*Experiment not found.*")])
            return

        members = self.catalog.get_experiment_members(self.active_experiment_id)

        reprocess_btn = pn.widgets.Button(
            name="🔄 Reprocess Experiment",
            button_type="primary",
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )

        def on_reprocess_click(_e: Any) -> None:
            if self.on_reprocess_requested:
                self.on_reprocess_requested(self.active_experiment_id)

        reprocess_btn.on_click(on_reprocess_click)

        reprocess_desc = pn.pane.HTML(
            "<div style='font-size: 11px; color: #71717a; margin-bottom: 12px;'>"
            "Re-parse raw blobs, recompute half-cycle segmentation and update merged dataset while preserving user-confirmed metadata."
            "</div>",
            sizing_mode="stretch_width",
        )

        replace_options = {}
        for m in members:
            ds_id = m["dataset_id"]
            ds = self.catalog.get_dataset(ds_id)
            if ds and not ds.get("is_merged"):
                fn = ds.get("source_filename") or ds.get("name") or ds_id
                replace_options[f"{fn} ({ds.get('technique', 'raw')})"] = ds_id

        if replace_options:
            replace_select = pn.widgets.Select(
                name="Choose file to replace",
                options=replace_options,
                sizing_mode="stretch_width",
            )
            replace_btn = pn.widgets.Button(
                name="🔄 Replace Selected File...",
                button_type="default",
                sizing_mode="stretch_width",
                margin=(0, 0, 8, 0),
            )

            def on_replace_click(_e: Any) -> None:
                if self.on_replace_file_requested and replace_select.value:
                    self.on_replace_file_requested(replace_select.value)

            replace_btn.on_click(on_replace_click)
            actions_content = [reprocess_btn, reprocess_desc, replace_select, replace_btn]
        else:
            actions_content = [reprocess_btn, reprocess_desc]

        actions_card = pn.Card(
            *actions_content,
            title="Experiment Actions",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(0, 0, 12, 0),
        )

        self._panel.extend([header_row, actions_card])

    def panel(self) -> pn.Column:
        """Return panel representation."""
        return self._panel
