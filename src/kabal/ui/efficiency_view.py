"""Efficiency and cycle summary interactive analysis view.

Per PRD Section 9.3 and Phase 7 Specifications:
- Displays Capacity & Coulombic Efficiency vs Cycle (View A, dual-axis).
- Displays Capacity Retention vs Cycle (View B) with selectable reference cycle and basis.
- Evaluates requirements with RequirementsBanner (Nominal, Specific, Areal, control cells).
- Supports rate capability shaded bands when C-rate changes between cycle blocks.
- Interactive Per-Cycle Summary Table below the plot with CSV export.
- Reuses publication-style figure layout, WYSIWYG shape, and 100% vector export.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Callable
from typing import Any

import pandas as pd
import panel as pn

from kabal.core.analysis.efficiency import (
    CRateBlock,
    CycleSummaryRow,
    compute_cycle_summary_cached,
)
from kabal.core.model import DatasetMetadata
from kabal.core.requirements import evaluate_dataset_for_plot
from kabal.storage.catalog import CatalogManager
from kabal.ui.app_style import StyledPlotly
from kabal.ui.banners import RequirementsBanner
from kabal.ui.cycling_render import rate_blocks_for
from kabal.ui.plot_style import build_efficiency_figure

logger = logging.getLogger(__name__)


class EfficiencyView:
    """Main view component for Efficiency & Cycle Summary analysis."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_banner_action: Callable[[str | None], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.on_banner_action = on_banner_action
        self.active_experiment_ids: list[str] = []

        # Display and analysis parameters
        self.capacity_mode: str = "nominal"
        self.view_type: str = "capacity_ce"  # "capacity_ce" or "retention"
        self.capacity_direction: str = "Discharge"  # "Discharge", "Charge", "Both"
        self.show_ce: bool = True
        self.show_incomplete_cycles: bool = False
        self.retention_basis: str = "discharge"  # "discharge" or "charge"
        self.reference_cycle: int = 1
        self.ce_autoscale: bool = False
        self.ce_range: tuple[float, float] = (80.0, 102.0)
        self.show_rate_bands: bool = True
        self.show_grid: bool = False

        self.reference_mass_g: float | None = None
        self.reference_mass_label: str | None = None

        # Publication export & figure shape parameters
        self.physical_width_cm: float = 8.5
        self.aspect_ratio: float = 4.0 / 3.0

        self.on_cycle_bounds_changed: Callable[[int], None] | None = None

        # UI panes
        self.banner = RequirementsBanner()
        self.banner.on_action_requested = self._handle_banner_action

        self._placeholder_pane = pn.pane.Markdown(
            "### Efficiency & Cycle Summary\n"
            "*Select or check an experiment in the catalog to view cycle summaries and efficiency plots.*",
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
            css_classes=["kabal-efficiency-plot"],
            config={"displayModeBar": True, "responsive": False, "scrollZoom": False},
        )
        self._plot_pane.visible = False

        # Cycle summary table pane & CSV download
        self._csv_download_btn = pn.widgets.FileDownload(
            filename="cycle_summary.csv",
            button_type="default",
            label="Download CSV",
            width=130,
            margin=(0, 0, 10, 0),
        )
        self._table_content_pane = pn.Column(
            sizing_mode="stretch_width",
        )
        self._table_card = pn.Card(
            pn.Row(pn.Spacer(), self._csv_download_btn, sizing_mode="stretch_width", margin=(0, 0, 5, 0)),
            self._table_content_pane,
            title="Cycle Summary Table",
            collapsed=False,
            sizing_mode="stretch_width",
            margin=(15, 0, 15, 0),
            visible=False,
        )

        # Hidden DOM hook for client-side export configuration
        self._export_hook = pn.pane.HTML(
            "<div id='kabal-efficiency-export-bridge' style='display:none;'></div>",
            sizing_mode="fixed",
            width=0,
            height=0,
        )

    def _handle_banner_action(self, action_type: str | None) -> None:
        if self.on_banner_action:
            self.on_banner_action(action_type)

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        self.catalog = catalog
        self.refresh()

    def set_active_experiment(self, experiment_id: str) -> None:
        if experiment_id:
            self.active_experiment_ids = [experiment_id]
        else:
            self.active_experiment_ids = []
        self.refresh()

    def set_comparison_experiments(self, experiment_ids: list[str]) -> None:
        self.active_experiment_ids = list(experiment_ids)
        self.refresh()

    def set_controls(
        self,
        capacity_mode: str | None = None,
        view_type: str | None = None,
        capacity_direction: str | None = None,
        show_ce: bool | None = None,
        show_incomplete_cycles: bool | None = None,
        retention_basis: str | None = None,
        reference_cycle: int | None = None,
        retention_ref_cycle: int | None = None,
        ce_autoscale: bool | None = None,
        ce_range: tuple[float, float] | None = None,
        show_rate_bands: bool | None = None,
        show_grid: bool | None = None,
        reference_mass_g: float | None = None,
        reference_mass_label: str | None = None,
        physical_width_cm: float | None = None,
        aspect_ratio: float | None = None,
    ) -> None:
        """Update view parameters and trigger refresh."""
        changed = False

        ref_cyc = retention_ref_cycle if retention_ref_cycle is not None else reference_cycle

        if capacity_mode is not None and capacity_mode != self.capacity_mode:
            self.capacity_mode = capacity_mode
            changed = True
        if view_type is not None and view_type != self.view_type:
            self.view_type = view_type
            changed = True
        if capacity_direction is not None and capacity_direction != self.capacity_direction:
            self.capacity_direction = capacity_direction
            changed = True
        if show_ce is not None and show_ce != self.show_ce:
            self.show_ce = show_ce
            changed = True
        if show_incomplete_cycles is not None and show_incomplete_cycles != self.show_incomplete_cycles:
            self.show_incomplete_cycles = show_incomplete_cycles
            changed = True
        if retention_basis is not None and retention_basis != self.retention_basis:
            self.retention_basis = retention_basis
            changed = True
        if ref_cyc is not None and ref_cyc != self.reference_cycle:
            self.reference_cycle = ref_cyc
            changed = True
        if ce_autoscale is not None and ce_autoscale != self.ce_autoscale:
            self.ce_autoscale = ce_autoscale
            changed = True
        if ce_range is not None and ce_range != self.ce_range:
            self.ce_range = ce_range
            changed = True
        if show_rate_bands is not None and show_rate_bands != self.show_rate_bands:
            self.show_rate_bands = show_rate_bands
            changed = True
        if show_grid is not None and show_grid != self.show_grid:
            self.show_grid = show_grid
            changed = True
        if reference_mass_g != self.reference_mass_g:
            self.reference_mass_g = reference_mass_g
            changed = True
        if reference_mass_label != self.reference_mass_label:
            self.reference_mass_label = reference_mass_label
            changed = True
        if physical_width_cm is not None and physical_width_cm != self.physical_width_cm:
            self.physical_width_cm = physical_width_cm
            changed = True
        if aspect_ratio is not None and aspect_ratio != self.aspect_ratio:
            self.aspect_ratio = aspect_ratio
            changed = True

        if changed:
            self.refresh()

    def _get_experiment_dataset(
        self, experiment_id: str
    ) -> tuple[pd.DataFrame, DatasetMetadata, dict[str, Any]] | None:
        """Retrieve the primary dataset (merged if present) and experiment metadata."""
        if not self.catalog:
            return None
        exp = self.catalog.get_experiment(experiment_id)
        if not exp:
            return None

        merged_id = exp.get("merged_dataset_id")
        if merged_id:
            df = self.catalog.get_timeseries(merged_id)
            meta = self.catalog.get_dataset_metadata(merged_id)
            if not df.empty and meta is not None:
                return df, meta, exp

        members = self.catalog.get_experiment_members(experiment_id)
        for m in members:
            ds_id = m["dataset_id"]
            meta = self.catalog.get_dataset_metadata(ds_id)
            if meta and meta.technique.lower() == "cycling":
                df = self.catalog.get_timeseries(ds_id)
                if not df.empty:
                    return df, meta, exp

        for m in members:
            ds_id = m["dataset_id"]
            df = self.catalog.get_timeseries(ds_id)
            meta = self.catalog.get_dataset_metadata(ds_id)
            if not df.empty and meta is not None:
                return df, meta, exp

        return None

    def refresh(self) -> None:
        """Evaluate requirements and re-render efficiency plot and summary table."""
        if not self.catalog or not self.active_experiment_ids:
            self.banner.update_evaluation("coulombic_efficiency", [])
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._table_card.visible = False
            return

        # 1. Fetch experiment datasets
        experiment_entries: list[tuple[pd.DataFrame, DatasetMetadata, dict[str, Any]]] = []
        req_eval_datasets: list[tuple[pd.DataFrame, dict[str, Any]]] = []

        for eid in self.active_experiment_ids:
            item = self._get_experiment_dataset(eid)
            if item:
                df, _meta, exp = item
                experiment_entries.append(item)
                req_eval_datasets.append((df, exp))

        if not experiment_entries:
            self.banner.update_evaluation("coulombic_efficiency", [])
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._table_card.visible = False
            return

        # 2. Check requirements
        plot_type = (
            f"retention_{self.capacity_mode}" if self.view_type == "retention" else f"efficiency_{self.capacity_mode}"
        )
        req_check = self.banner.update_evaluation(
            plot_type=plot_type,
            datasets=req_eval_datasets,
            reference_mass_g=self.reference_mass_g,
        )

        if req_check.status == "BLOCKED":
            self._placeholder_pane.object = f"### Efficiency Display Blocked\n**{req_check.message}**"
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._table_card.visible = False
            return

        self._placeholder_pane.visible = False

        # 3. Compute summaries for each experiment (filtering out any excluded experiments)
        summary_payloads: list[tuple[str, str, list[CycleSummaryRow], list[CRateBlock]]] = []
        table_dfs: list[tuple[str, pd.DataFrame]] = []
        max_seen_cycle = 1

        all_exps = [exp for _, _, exp in experiment_entries]
        from kabal.core.linking import disambiguate_experiment_labels, format_base_experiment_label

        label_map = disambiguate_experiment_labels(all_exps)

        for df, meta, exp in experiment_entries:
            exp_id = exp.get("experiment_id", "")
            exp_name = label_map.get(exp_id) or format_base_experiment_label(exp)
            first_dir = str(meta.first_half_cycle or exp.get("first_half_cycle") or "discharge")
            active_m = exp.get("active_mass_g")
            area_cm2 = exp.get("area_cm2")
            cell_role = exp.get("cell_role", "active")
            ref_m = self.reference_mass_g if cell_role == "control" else None

            # Verify individual experiment eligibility for current mode (exclude entirely if BLOCKED)
            indiv_check = evaluate_dataset_for_plot(
                plot_type=plot_type,
                df=df,
                meta=exp,
                reference_mass_g=ref_m,
            )
            if indiv_check.status == "BLOCKED":
                logger.info(
                    "Excluding experiment %s (%s) from efficiency display in %s mode: %s",
                    exp_id,
                    exp_name,
                    self.capacity_mode,
                    indiv_check.message,
                )
                continue

            try:
                sum_df, rows = compute_cycle_summary_cached(
                    df=df,
                    first_half_cycle=first_dir,
                    mode=self.capacity_mode,
                    active_mass_g=active_m,
                    area_cm2=area_cm2,
                    reference_mass_g=ref_m,
                    reference_cycle=self.reference_cycle,
                    retention_basis=self.retention_basis,
                )
            except ValueError as e:
                logger.warning("Could not compute cycle summary for %s: %s", exp_id, e)
                continue

            blocks = rate_blocks_for(self.catalog, exp_id, exp, df)
            summary_payloads.append((exp_id, exp_name, rows, blocks))
            table_dfs.append((exp_name, sum_df))

            if rows:
                max_seen_cycle = max(max_seen_cycle, max(r.cycle for r in rows))

        if not summary_payloads:
            self._placeholder_pane.object = f"### Efficiency Display Blocked\n**{req_check.message}**"
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self._table_card.visible = False
            return

        if self.on_cycle_bounds_changed:
            self.on_cycle_bounds_changed(max_seen_cycle)

        exp_key = ",".join(sorted(self.active_experiment_ids))
        uirevision = f"{exp_key}|{self.view_type}|{self.capacity_direction}|{self.capacity_mode}"

        # 4. Build and display Figure
        fig = build_efficiency_figure(
            datasets_summary=summary_payloads,
            view_type=self.view_type,
            mode=self.capacity_mode,
            capacity_direction=self.capacity_direction,
            show_ce=self.show_ce,
            show_incomplete_cycles=self.show_incomplete_cycles,
            show_grid=self.show_grid,
            show_rate_bands=self.show_rate_bands,
            ce_autoscale=self.ce_autoscale,
            ce_range=self.ce_range,
            reference_cycle=self.reference_cycle,
            retention_basis=self.retention_basis,
            reference_label=self.reference_mass_label,
            physical_width_cm=self.physical_width_cm,
            aspect_ratio=self.aspect_ratio,
            is_export=False,
            uirevision=uirevision,
        )

        target_h = 520
        self._plot_pane.sizing_mode = "stretch_width"
        self._plot_pane.width = None
        self._plot_pane.height = target_h
        self._plot_pane.object = fig
        self._plot_pane.visible = True

        # 5. Populate Cycle Summary Table
        self._update_table(table_dfs)

        # 6. Update export parameters in client bridge
        w_px = max(280, round((self.physical_width_cm / 2.54) * 96.0))
        h_px = max(200, round(w_px / max(0.5, self.aspect_ratio)))
        fn = f"efficiency_{self.capacity_mode}_{self.view_type}"
        self._export_hook.object = (
            f"<script>"
            f"window.__kabal_export_width_px = {w_px};"
            f"window.__kabal_export_height_px = {h_px};"
            f"window.__kabal_export_filename = '{fn}';"
            f"</script>"
        )

    def _update_table(self, table_dfs: list[tuple[str, pd.DataFrame]]) -> None:
        """Update the Cycle Summary Table and CSV download button."""
        self._table_content_pane.clear()
        if not table_dfs:
            self._table_card.visible = False
            return

        combined_csv_buffer = io.StringIO()

        if len(table_dfs) == 1:
            name, df = table_dfs[0]
            self._table_content_pane.append(
                pn.pane.DataFrame(
                    df,
                    sizing_mode="stretch_width",
                    max_rows=100,
                    styles={"overflow-x": "auto", "font-family": "monospace", "font-size": "0.85rem"},
                )
            )
            df.to_csv(combined_csv_buffer, index=False)
            fname = f"cycle_summary_{name.replace(' ', '_')}.csv"
        else:
            tabs = []
            for name, df in table_dfs:
                tabs.append(
                    (
                        name,
                        pn.pane.DataFrame(
                            df,
                            sizing_mode="stretch_width",
                            max_rows=100,
                            styles={"overflow-x": "auto", "font-family": "monospace", "font-size": "0.85rem"},
                        ),
                    )
                )
                combined_csv_buffer.write(f"# Experiment: {name}\n")
                df.to_csv(combined_csv_buffer, index=False)
                combined_csv_buffer.write("\n")

            self._table_content_pane.append(pn.Tabs(*tabs, sizing_mode="stretch_width"))
            fname = "cycle_summary_comparison.csv"

        combined_csv_buffer.seek(0)
        self._csv_download_btn.file = io.BytesIO(combined_csv_buffer.getvalue().encode("utf-8"))
        self._csv_download_btn.filename = fname
        self._table_card.visible = True

    def get_export_figure(self) -> Any:
        """Construct a 100% vector (go.Scatter) figure at target physical dimensions."""
        if not self.catalog or not self.active_experiment_ids:
            return None

        experiment_entries = []
        for eid in self.active_experiment_ids:
            item = self._get_experiment_dataset(eid)
            if item:
                experiment_entries.append(item)

        plot_type = (
            f"retention_{self.capacity_mode}" if self.view_type == "retention" else f"efficiency_{self.capacity_mode}"
        )
        all_exps = [exp for _, _, exp in experiment_entries]
        from kabal.core.linking import disambiguate_experiment_labels, format_base_experiment_label

        label_map = disambiguate_experiment_labels(all_exps)

        summary_payloads = []
        for df, meta, exp in experiment_entries:
            exp_id = exp.get("experiment_id", "")
            exp_name = label_map.get(exp_id) or format_base_experiment_label(exp)
            first_dir = str(meta.first_half_cycle or exp.get("first_half_cycle") or "discharge")
            active_m = exp.get("active_mass_g")
            area_cm2 = exp.get("area_cm2")
            cell_role = exp.get("cell_role", "active")
            ref_m = self.reference_mass_g if cell_role == "control" else None

            # Verify individual experiment eligibility
            indiv_check = evaluate_dataset_for_plot(
                plot_type=plot_type,
                df=df,
                meta=exp,
                reference_mass_g=ref_m,
            )
            if indiv_check.status == "BLOCKED":
                continue

            try:
                _sum_df, rows = compute_cycle_summary_cached(
                    df=df,
                    first_half_cycle=first_dir,
                    mode=self.capacity_mode,
                    active_mass_g=active_m,
                    area_cm2=area_cm2,
                    reference_mass_g=ref_m,
                    reference_cycle=self.reference_cycle,
                    retention_basis=self.retention_basis,
                )
            except ValueError:
                continue

            blocks = rate_blocks_for(self.catalog, exp_id, exp, df)
            summary_payloads.append((exp_id, exp_name, rows, blocks))

        if not summary_payloads:
            return None

        return build_efficiency_figure(
            datasets_summary=summary_payloads,
            view_type=self.view_type,
            mode=self.capacity_mode,
            capacity_direction=self.capacity_direction,
            show_ce=self.show_ce,
            show_incomplete_cycles=self.show_incomplete_cycles,
            show_grid=self.show_grid,
            show_rate_bands=self.show_rate_bands,
            ce_autoscale=self.ce_autoscale,
            ce_range=self.ce_range,
            reference_cycle=self.reference_cycle,
            retention_basis=self.retention_basis,
            reference_label=self.reference_mass_label,
            physical_width_cm=self.physical_width_cm,
            aspect_ratio=self.aspect_ratio,
            is_export=True,
        )

    def panel(self) -> pn.Column:
        """Return the layout column for the Efficiency tab."""
        return pn.Column(
            self.banner.panel(),
            self._placeholder_pane,
            self._plot_pane,
            self._table_card,
            self._export_hook,
            sizing_mode="stretch_both",
        )
