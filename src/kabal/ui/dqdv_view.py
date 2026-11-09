"""Differential capacity (dQ/dV) interactive analysis view.

Per PRD Section 9.2 and Phase 6 Specifications:
- Displays dQ/dV vs Voltage with publication styling and mirrored axes.
- Supports Nominal (mAh/V), Specific (mAh·g⁻¹·V⁻¹), and Areal (mAh·cm⁻²·V⁻¹) modes.
- Evaluates requirements with RequirementsBanner.
- Displays raw unsmoothed dQ/dV overlay in light grey when enabled.
- Displays detected peaks as diamond markers and in an expandable peak tracking table.
- WYSIWYG figure shape and vector SVG / 600 DPI PNG export.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import pandas as pd
import panel as pn

from kabal.core.analysis.dqdv import (
    DQDVTraceData,
    estimate_voltage_resolution,
    prepare_dqdv_series,
)
from kabal.core.analysis.profiles import (
    get_default_cycle_selection,
    parse_cycle_spec,
)
from kabal.core.model import DatasetMetadata
from kabal.storage.catalog import CatalogManager
from kabal.ui.app_style import StyledPlotly
from kabal.ui.banners import RequirementsBanner
from kabal.ui.plot_style import build_dqdv_figure

logger = logging.getLogger(__name__)


class DQDVView:
    """Main view component for Differential Capacity (dQ/dV) analysis."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_banner_action: Callable[[str | None], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.on_banner_action = on_banner_action
        self.active_experiment_ids: list[str] = []

        # Analysis & display controls
        self.capacity_mode: str = "nominal"
        self.cycle_spec: str = "default"
        self.step_types: tuple[str, ...] = ("charge", "discharge")
        self.delta_V_V: float = 0.001  # 1.0 mV default
        self.apply_smoothing: bool = True
        self.smoothing_window_mV: float = 10.0  # 10 mV default
        self.savgol_order: int = 3
        self.show_raw_overlay: bool = False
        self.discharge_negative: bool = True
        self.show_peaks: bool = True
        self.peak_prominence: float | None = None
        self.max_peaks_per_trace: int = 3
        self.trim_ir: bool = True
        self.show_grid: bool = False

        self.reference_mass_g: float | None = None
        self.reference_mass_label: str | None = None

        # Publication export & figure shape parameters
        self.physical_width_cm: float = 8.5
        self.aspect_ratio: float = 4.0 / 3.0  # 4:3 default

        self.on_cycle_bounds_changed: Callable[[int], None] | None = None
        self.on_resolution_detected: Callable[[float], None] | None = None

        # UI panes
        self.banner = RequirementsBanner()
        self.banner.on_action_requested = self._handle_banner_action

        self._placeholder_pane = pn.pane.Markdown(
            "### Differential Capacity (dQ/dV)\n*Select or check an experiment in the catalog to view dQ/dV curves.*",
            sizing_mode="stretch_both",
            styles={"padding": "40px 20px", "text-align": "center", "color": "#64748b"},
        )

        self._plot_pane = StyledPlotly(
            None,
            sizing_mode="fixed",
            width=round(520 * (4.0 / 3.0)),
            height=520,
            align="center",
            margin=10,
            styles={"margin": "10px auto"},
            css_classes=["kabal-dqdv-plot"],
            config={"displayModeBar": True, "responsive": False, "scrollZoom": False},
        )
        self._plot_pane.visible = False

        # Peak tracking table pane
        self._peaks_table_pane = pn.Column(
            sizing_mode="stretch_width",
            margin=(10, 0, 0, 0),
        )
        self._peaks_card = pn.Card(
            self._peaks_table_pane,
            title="Peak Tracking Table",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(15, 0, 15, 0),
            visible=False,
        )

        # Hidden DOM hook for client-side export configuration
        self._export_hook = pn.pane.HTML(
            "<div id='kabal-dqdv-export-bridge' style='display:none;'></div>",
            sizing_mode="fixed",
            width=0,
            height=0,
        )

        self._container = pn.Column(
            self.banner.panel(),
            self._placeholder_pane,
            self._plot_pane,
            self._peaks_card,
            self._export_hook,
            sizing_mode="stretch_both",
            styles={"position": "relative", "width": "100%", "height": "100%", "padding": "10px", "overflow": "auto"},
        )

    def panel(self) -> pn.Column:
        """Return the main Panel container."""
        return self._container

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update active catalog reference."""
        self.catalog = catalog

    def set_comparison_experiments(self, experiment_ids: list[str]) -> None:
        """Set the list of experiment IDs to display / overlay."""
        self.active_experiment_ids = [eid for eid in experiment_ids if eid]
        self.render_plot()

    def set_controls(
        self,
        capacity_mode: str | None = None,
        cycle_spec: str | None = None,
        step_types: tuple[str, ...] | None = None,
        delta_V_V: float | None = None,
        apply_smoothing: bool | None = None,
        smoothing_window_mV: float | None = None,
        savgol_order: int | None = None,
        show_raw_overlay: bool | None = None,
        discharge_negative: bool | None = None,
        show_peaks: bool | None = None,
        peak_prominence: float | None = None,
        trim_ir: bool | None = None,
        show_grid: bool | None = None,
        reference_mass_g: float | None = None,
        reference_mass_label: str | None = None,
        physical_width_cm: float | None = None,
        aspect_ratio: float | None = None,
    ) -> None:
        """Update analysis controls state and re-render."""
        if capacity_mode is not None:
            self.capacity_mode = capacity_mode.lower()
        if cycle_spec is not None:
            self.cycle_spec = cycle_spec
        if step_types is not None:
            self.step_types = step_types
        if delta_V_V is not None:
            self.delta_V_V = delta_V_V
        if apply_smoothing is not None:
            self.apply_smoothing = apply_smoothing
        if smoothing_window_mV is not None:
            self.smoothing_window_mV = smoothing_window_mV
        if savgol_order is not None:
            self.savgol_order = savgol_order
        if show_raw_overlay is not None:
            self.show_raw_overlay = show_raw_overlay
        if discharge_negative is not None:
            self.discharge_negative = discharge_negative
        if show_peaks is not None:
            self.show_peaks = show_peaks
        if peak_prominence is not None:
            self.peak_prominence = peak_prominence
        if trim_ir is not None:
            self.trim_ir = trim_ir
        if show_grid is not None:
            self.show_grid = show_grid
        if reference_mass_g is not None:
            self.reference_mass_g = reference_mass_g
        if reference_mass_label is not None:
            self.reference_mass_label = reference_mass_label
        if physical_width_cm is not None:
            self.physical_width_cm = physical_width_cm
        if aspect_ratio is not None:
            self.aspect_ratio = aspect_ratio

        self.render_plot()

    def _handle_banner_action(self, action_type: str | None) -> None:
        """Forward requirement banner action clicks to the app controller."""
        if self.on_banner_action:
            self.on_banner_action(action_type)

    def _get_experiment_dataset(
        self, exp_id: str
    ) -> tuple[Any, DatasetMetadata | dict[str, Any], dict[str, Any]] | None:
        """Fetch timeseries dataframe, metadata, and experiment record for an experiment."""
        if not self.catalog:
            return None
        exp = self.catalog.get_experiment(exp_id)
        if not exp:
            return None

        target_ds_id = exp.get("merged_dataset_id")
        if not target_ds_id:
            members = self.catalog.get_experiment_members(exp_id)
            canonical = [m for m in members if not m.get("is_duplicate")]
            if canonical:
                target_ds_id = canonical[0]["dataset_id"]
            elif members:
                target_ds_id = members[0]["dataset_id"]

        if not target_ds_id:
            return None

        meta = self.catalog.get_dataset_metadata(target_ds_id)
        df = self.catalog.get_timeseries(target_ds_id)
        return df, meta or {}, exp

    def render_plot(self) -> None:
        """Evaluate requirements, compute dQ/dV curves and render figure."""
        if not self.catalog or not self.active_experiment_ids:
            self.banner.update_evaluation("dq_dv_nominal", [])
            self._placeholder_pane.object = (
                "### Differential Capacity (dQ/dV)\n"
                "*Select or check an experiment in the catalog to view dQ/dV curves.*"
            )
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._peaks_card.visible = False
            return

        experiment_entries: list[tuple[Any, DatasetMetadata | dict[str, Any], dict[str, Any]]] = []
        for eid in self.active_experiment_ids:
            item = self._get_experiment_dataset(eid)
            if item:
                experiment_entries.append(item)

        if not experiment_entries:
            self.banner.update_evaluation("dq_dv_nominal", [])
            self._placeholder_pane.object = (
                "### No Dataset Found\n*The selected experiment has no linked cycling datasets.*"
            )
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._peaks_card.visible = False
            return

        # 1. Requirements evaluation
        dataset_tuples: list[tuple[Any, Any]] = [(df, exp) for df, _meta, exp in experiment_entries]
        req_type = "dq_dv_nominal"
        if self.capacity_mode == "specific":
            req_type = "dq_dv_specific"
        elif self.capacity_mode == "areal":
            req_type = "dq_dv_areal"

        check = self.banner.update_evaluation(
            plot_type=req_type,
            datasets=dataset_tuples,
            reference_mass_g=self.reference_mass_g,
        )

        if check.status == "BLOCKED":
            self._placeholder_pane.object = f"### Cannot Display dQ/dV\n**{check.message}**"
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._peaks_card.visible = False
            return

        primary_df, _primary_meta, _primary_exp = experiment_entries[0]

        # Detect resolution on primary dataset
        if "voltage_V" in primary_df.columns:
            res_v = estimate_voltage_resolution(primary_df["voltage_V"].to_numpy())
            if self.on_resolution_detected:
                self.on_resolution_detected(res_v)

        # 2. Cycle bounds & selection
        max_cycle_in_all = 1
        for df, _meta, _exp in experiment_entries:
            if "cycle" in df.columns:
                unique_c = [int(c) for c in df["cycle"].dropna().unique() if c > 0]
                if unique_c:
                    max_cycle_in_all = max(max_cycle_in_all, max(unique_c))

        if self.on_cycle_bounds_changed:
            self.on_cycle_bounds_changed(max_cycle_in_all)

        all_traces: list[DQDVTraceData] = []
        is_single_exp = len(experiment_entries) == 1
        comparison_info: list[dict[str, Any]] = []

        all_exps = [exp for _, _, exp in experiment_entries]
        from kabal.core.linking import disambiguate_experiment_labels, format_base_experiment_label

        label_map = disambiguate_experiment_labels(all_exps)

        cycle_label = (
            self.cycle_spec
            if (
                self.cycle_spec.isdigit()
                or (
                    self.cycle_spec not in ("all", "default")
                    and "," not in self.cycle_spec
                    and "-" not in self.cycle_spec
                )
            )
            else None
        )

        for df, _meta, exp in experiment_entries:
            exp_id = exp.get("experiment_id", "")
            dname = label_map.get(exp_id) or format_base_experiment_label(exp)
            avail_cycles = [int(c) for c in df["cycle"].dropna().unique() if c > 0] if "cycle" in df.columns else [1]
            if not avail_cycles:
                comparison_info.append({"experiment_id": exp_id, "display_name": dname, "has_traces": False})
                continue

            if self.cycle_spec == "default":
                selected_cycles = get_default_cycle_selection(avail_cycles)
            else:
                selected_cycles = parse_cycle_spec(self.cycle_spec, avail_cycles)

            cell_role = exp.get("cell_role", "active")
            active_ref_mass = self.reference_mass_g if cell_role == "control" else None

            exp_traces: list[DQDVTraceData] = []
            if selected_cycles:
                try:
                    exp_traces = prepare_dqdv_series(
                        df=df,
                        exp_metadata=exp,
                        mode=self.capacity_mode,
                        cycle_filter=selected_cycles,
                        step_types=self.step_types,
                        delta_V_V=self.delta_V_V,
                        apply_smoothing=self.apply_smoothing,
                        smoothing_window_mV=self.smoothing_window_mV,
                        savgol_order=self.savgol_order,
                        discharge_negative=self.discharge_negative,
                        trim_ir=self.trim_ir,
                        find_peaks_enabled=self.show_peaks,
                        peak_prominence=self.peak_prominence,
                        max_peaks_per_trace=self.max_peaks_per_trace,
                        reference_mass_g=active_ref_mass,
                    )
                    all_traces.extend(exp_traces)
                except ValueError as e:
                    logger.warning("Error preparing dQ/dV traces for experiment %s: %s", exp_id, e)

            comparison_info.append(
                {
                    "experiment_id": exp_id,
                    "display_name": dname,
                    "has_traces": len(exp_traces) > 0,
                }
            )

        if not all_traces:
            c_msg = f"cycle {cycle_label}" if cycle_label else "the current selection"
            self._placeholder_pane.object = (
                f"### No dQ/dV Curves to Display\n*No matching constant-current curves found for {c_msg}.*"
            )
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._plot_pane.object = None
            self._peaks_card.visible = False
            self._peaks_table_pane.clear()
            return

        total_visible_pts = sum(len(t.voltage_V) for t in all_traces)
        use_webgl = total_visible_pts > 50000
        ref_lbl = (
            self.reference_mass_label if any(e[2].get("cell_role") == "control" for e in experiment_entries) else None
        )
        ref_electrodes = {
            str(e[2].get("effective_reference_electrode", "")).strip()
            for e in experiment_entries
            if e[2].get("effective_reference_electrode") and str(e[2].get("effective_reference_electrode", "")).strip()
        }
        ref_el = ref_electrodes.pop() if len(ref_electrodes) == 1 else ""

        exp_key = ",".join(sorted(self.active_experiment_ids))
        dir_key = ",".join(self.step_types)
        uirevision = f"{exp_key}|{self.cycle_spec}|{dir_key}|{self.capacity_mode}"

        fig = build_dqdv_figure(
            traces=all_traces,
            is_single_exp=is_single_exp,
            mode=self.capacity_mode,
            show_grid=self.show_grid,
            show_raw_overlay=self.show_raw_overlay,
            show_peaks=self.show_peaks,
            discharge_negative=self.discharge_negative,
            use_webgl=use_webgl,
            physical_width_cm=self.physical_width_cm,
            aspect_ratio=self.aspect_ratio,
            is_export=False,
            reference_label=ref_lbl,
            reference_electrode=ref_el,
            comparison_info=comparison_info,
            cycle_label=cycle_label,
            uirevision=uirevision,
        )

        self._placeholder_pane.visible = False
        on_screen_h = 520
        self._plot_pane.sizing_mode = "stretch_width"
        self._plot_pane.width = None
        self._plot_pane.height = on_screen_h
        self._plot_pane.object = fig
        self._plot_pane.visible = True

        # Render Peak Tracking Table
        self._update_peaks_table(all_traces)

        # Update export parameters in client bridge
        w_px = max(280, round((self.physical_width_cm / 2.54) * 96.0))
        h_px = max(200, round(w_px / max(0.5, self.aspect_ratio)))
        fn = f"dqdv_{self.capacity_mode}_{len(all_traces)}traces"
        self._export_hook.object = (
            f"<script>"
            f"window.__kabal_export_width_px = {w_px};"
            f"window.__kabal_export_height_px = {h_px};"
            f"window.__kabal_export_filename = '{fn}';"
            f"</script>"
        )

    def _update_peaks_table(self, traces: list[DQDVTraceData]) -> None:
        """Populate the Peak Tracking Table below the plot with detected peaks."""
        self._peaks_table_pane.clear()
        if not self.show_peaks:
            self._peaks_card.visible = False
            return

        rows = []
        for t in traces:
            for p in t.peaks:
                rows.append(
                    {
                        "Experiment": t.display_name,
                        "Cycle": t.cycle,
                        "Direction": t.direction.capitalize(),
                        "Voltage (V)": f"{p.voltage_V:.4f}",
                        f"Peak Height ({t.unit_str})": f"{p.height:.4f}",
                        "Prominence": f"{p.prominence:.4f}",
                    }
                )

        if not rows:
            self._peaks_table_pane.append(
                pn.pane.Markdown(
                    "*No distinct peaks detected above prominence threshold.*",
                    styles={"color": "#64748b", "font-size": "0.85rem"},
                )
            )
            self._peaks_card.visible = True
            return

        df_peaks = pd.DataFrame(rows)
        table_pane = pn.pane.DataFrame(
            df_peaks,
            sizing_mode="stretch_width",
            max_rows=100,
            styles={"overflow-x": "auto", "font-family": "monospace", "font-size": "0.85rem"},
        )
        self._peaks_table_pane.append(table_pane)
        self._peaks_card.visible = True

    def get_export_figure(self) -> Any:
        """Construct a 100% vector (go.Scatter) figure at target physical dimensions."""
        if not self.catalog or not self.active_experiment_ids:
            return None

        experiment_entries = []
        for eid in self.active_experiment_ids:
            item = self._get_experiment_dataset(eid)
            if item:
                experiment_entries.append(item)

        all_traces: list[DQDVTraceData] = []
        is_single_exp = len(experiment_entries) == 1
        comparison_info = []

        all_exps = [exp for _, _, exp in experiment_entries]
        from kabal.core.linking import disambiguate_experiment_labels, format_base_experiment_label

        label_map = disambiguate_experiment_labels(all_exps)

        cycle_label = (
            self.cycle_spec
            if (
                self.cycle_spec.isdigit()
                or (
                    self.cycle_spec not in ("all", "default")
                    and "," not in self.cycle_spec
                    and "-" not in self.cycle_spec
                )
            )
            else None
        )

        for df, _meta, exp in experiment_entries:
            exp_id = exp.get("experiment_id", "")
            dname = label_map.get(exp_id) or format_base_experiment_label(exp)
            avail_cycles = [int(c) for c in df["cycle"].dropna().unique() if c > 0] if "cycle" in df.columns else [1]
            if not avail_cycles:
                comparison_info.append({"experiment_id": exp_id, "display_name": dname, "has_traces": False})
                continue

            if self.cycle_spec == "default":
                selected_cycles = get_default_cycle_selection(avail_cycles)
            else:
                selected_cycles = parse_cycle_spec(self.cycle_spec, avail_cycles)

            cell_role = exp.get("cell_role", "active")
            active_ref_mass = self.reference_mass_g if cell_role == "control" else None

            exp_traces = []
            if selected_cycles:
                try:
                    exp_traces = prepare_dqdv_series(
                        df=df,
                        exp_metadata=exp,
                        mode=self.capacity_mode,
                        cycle_filter=selected_cycles,
                        step_types=self.step_types,
                        delta_V_V=self.delta_V_V,
                        apply_smoothing=self.apply_smoothing,
                        smoothing_window_mV=self.smoothing_window_mV,
                        savgol_order=self.savgol_order,
                        discharge_negative=self.discharge_negative,
                        trim_ir=self.trim_ir,
                        find_peaks_enabled=self.show_peaks,
                        peak_prominence=self.peak_prominence,
                        max_peaks_per_trace=self.max_peaks_per_trace,
                        reference_mass_g=active_ref_mass,
                    )
                    all_traces.extend(exp_traces)
                except ValueError as e:
                    logger.warning("Export error preparing dQ/dV traces: %s", e)

            comparison_info.append(
                {
                    "experiment_id": exp_id,
                    "display_name": dname,
                    "has_traces": len(exp_traces) > 0,
                }
            )

        ref_lbl = (
            self.reference_mass_label if any(e[2].get("cell_role") == "control" for e in experiment_entries) else None
        )
        ref_electrodes = {
            str(e[2].get("effective_reference_electrode", "")).strip()
            for e in experiment_entries
            if e[2].get("effective_reference_electrode") and str(e[2].get("effective_reference_electrode", "")).strip()
        }
        ref_el = ref_electrodes.pop() if len(ref_electrodes) == 1 else ""

        return build_dqdv_figure(
            traces=all_traces,
            is_single_exp=is_single_exp,
            mode=self.capacity_mode,
            show_grid=self.show_grid,
            show_raw_overlay=self.show_raw_overlay,
            show_peaks=self.show_peaks,
            discharge_negative=self.discharge_negative,
            use_webgl=False,
            physical_width_cm=self.physical_width_cm,
            aspect_ratio=self.aspect_ratio,
            is_export=True,
            reference_label=ref_lbl,
            reference_electrode=ref_el,
            comparison_info=comparison_info,
            cycle_label=cycle_label,
        )
