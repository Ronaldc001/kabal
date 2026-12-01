"""Canvas component for the Profiles (Charge/Discharge) analysis tab.

Per PRD Section 9.1 and Phase 5 Specifications:
- Displays voltage vs capacity profiles in Nominal (mAh), Specific (mAh/g), or Areal (mAh/cm²) mode.
- Evaluates plot requirements before rendering:
  - BLOCKED if required fields (mass, area) are missing, with direct action buttons.
  - WARNING if unconfirmed values.
  - INFO for control cells with explicitly selected reference mass.
- Overlays multiple experiments checked in DATA panel (Comparing chips).
- Uses canonical dataset for single-file experiments, merged dataset for multi-file experiments.
- Client-side Plotly vector SVG and 600 DPI PNG export.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.analysis.profiles import (
    ProfileTraceData,
    get_default_cycle_selection,
    parse_cycle_spec,
    prepare_profile_series,
)
from kabal.core.model import DatasetMetadata
from kabal.storage.catalog import CatalogManager
from kabal.ui.app_style import StyledPlotly
from kabal.ui.banners import RequirementsBanner
from kabal.ui.plot_style import build_profile_figure

logger = logging.getLogger(__name__)


class ProfilesView:
    """Canvas view controller for the Charge/Discharge Profiles tab."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_banner_action: Callable[[str | None], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.on_banner_action = on_banner_action
        self.on_cycle_bounds_changed: Callable[[int], None] | None = None

        # Active state
        self.active_experiment_ids: list[str] = []
        self.capacity_mode: str = "nominal"
        self.cycle_spec: str = "default"
        self.step_types: tuple[str, ...] = ("charge", "discharge")
        self.show_grid: bool = False
        self.reference_mass_g: float | None = None
        self.reference_mass_label: str | None = None
        self.physical_width_cm: float = 8.5
        self.aspect_ratio: float = 1.33

        # UI Panes
        self.banner = RequirementsBanner()
        self.banner.on_action_requested = self._handle_banner_action

        self._placeholder_pane = pn.pane.Markdown(
            "### Charge / Discharge Profiles\n"
            "*Select or check an experiment in the catalog to view charge/discharge curves.*",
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
            css_classes=["kabal-profile-plot"],
            config={"displayModeBar": True, "responsive": False, "scrollZoom": False},
        )
        self._plot_pane.visible = False

        # Hidden DOM hook for client-side export configuration
        self._export_hook = pn.pane.HTML(
            "<div id='kabal-export-bridge' style='display:none;'></div>",
            sizing_mode="fixed",
            width=0,
            height=0,
        )

        self._container = pn.Column(
            self.banner.panel(),
            self._placeholder_pane,
            self._plot_pane,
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
        show_grid: bool | None = None,
        reference_mass_g: float | None = None,
        reference_mass_label: str | None = None,
        physical_width_cm: float | None = None,
        aspect_ratio: float | None = None,
    ) -> None:
        """Update plot controls state and re-render."""
        if capacity_mode is not None:
            self.capacity_mode = capacity_mode.lower()
        if cycle_spec is not None:
            self.cycle_spec = cycle_spec
        if step_types is not None:
            self.step_types = step_types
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
        """Fetch timeseries dataframe, metadata, and experiment record for an experiment.

        Uses the merged cycling dataset for multi-file experiments, and canonical dataset for single-file.
        """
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

        df = self.catalog.get_timeseries(target_ds_id)
        meta = self.catalog.get_dataset_metadata(target_ds_id)
        if meta is None:
            return None

        return df, meta, exp

    def render_plot(self) -> None:
        """Evaluate requirements, compute traces, and render the Plotly figure."""
        if not self.catalog or not self.active_experiment_ids:
            self._placeholder_pane.object = (
                "### Charge / Discharge Profiles\n"
                "*Select or check an experiment in the catalog to view charge/discharge curves.*"
            )
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            self.banner.update_evaluation("nominal_profile", [])
            return

        # 1. Gather datasets and evaluate requirements
        dataset_tuples: list[tuple[Any, Any]] = []
        experiment_entries: list[tuple[Any, DatasetMetadata | dict[str, Any], dict[str, Any]]] = []

        for eid in self.active_experiment_ids:
            item = self._get_experiment_dataset(eid)
            if item:
                df, meta, exp = item
                experiment_entries.append((df, meta, exp))
                dataset_tuples.append((df, exp))

        # Map current mode to requirements plot_type
        req_type = "nominal_profile"
        if self.capacity_mode == "specific":
            req_type = "specific_profile"
        elif self.capacity_mode == "areal":
            req_type = "areal_profile"

        # Check for control cell reference mass requirement
        ref_mass = self.reference_mass_g
        check = self.banner.update_evaluation(
            req_type,
            dataset_tuples,
            reference_mass_g=ref_mass,
        )

        if check.status == "BLOCKED":
            self._placeholder_pane.object = f"### Profile Display Blocked\n**{check.message}**"
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            return

        # Determine maximum cycle across all active experiments
        max_avail_c = 1
        for df, _meta, _exp in experiment_entries:
            if "cycle" in df.columns and len(df) > 0:
                valid_cycles = [int(c) for c in df["cycle"].dropna().unique() if c > 0]
                if valid_cycles:
                    max_avail_c = max(max_avail_c, max(valid_cycles))

        if self.on_cycle_bounds_changed:
            self.on_cycle_bounds_changed(max_avail_c)

        # 2. Extract profile traces for all experiments
        all_traces: list[ProfileTraceData] = []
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

            # Determine selected cycles
            if self.cycle_spec == "default":
                selected_cycles = get_default_cycle_selection(avail_cycles)
            else:
                selected_cycles = parse_cycle_spec(self.cycle_spec, avail_cycles)

            # Cell role & reference mass
            cell_role = exp.get("cell_role", "active")
            active_ref_mass = self.reference_mass_g if cell_role == "control" else None

            exp_traces: list[ProfileTraceData] = []
            if selected_cycles:
                try:
                    exp_traces = prepare_profile_series(
                        df=df,
                        exp_metadata=exp,
                        mode=self.capacity_mode,
                        cycle_filter=selected_cycles,
                        step_types=self.step_types,
                        reference_mass_g=active_ref_mass,
                        max_points_per_trace=None,  # full data in the figure; the browser copy is thinned (2026-12-01)
                    )
                    all_traces.extend(exp_traces)
                except ValueError as e:
                    logger.warning("Error preparing profile traces for experiment %s: %s", exp_id, e)

            comparison_info.append(
                {
                    "experiment_id": exp_id,
                    "display_name": dname,
                    "has_traces": len(exp_traces) > 0,
                }
            )

        if not all_traces:
            c_msg = f"cycle {cycle_label}" if cycle_label else "the current selection"
            self._placeholder_pane.object = f"### No Profile Curves to Display\n*No matching curves found for {c_msg}.*"
            self._placeholder_pane.visible = True
            self._plot_pane.visible = False
            return

        # 3. WebGL trace selection: on screen use go.Scatter by default; use Scattergl only if > 50,000 points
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

        fig = build_profile_figure(
            traces=all_traces,
            is_single_exp=is_single_exp,
            mode=self.capacity_mode,
            show_grid=self.show_grid,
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

        # Update export parameters in client bridge
        w_px = max(280, round((self.physical_width_cm / 2.54) * 96.0))
        h_px = max(200, round(w_px / max(0.5, self.aspect_ratio)))
        fn = f"profile_{self.capacity_mode}_{len(all_traces)}traces"
        self._export_hook.object = (
            f"<script>"
            f"window.__kabal_export_width_px = {w_px};"
            f"window.__kabal_export_height_px = {h_px};"
            f"window.__kabal_export_filename = '{fn}';"
            f"</script>"
        )

    def get_export_figure(self) -> Any:
        """Construct a 100% vector (go.Scatter) figure at target physical dimensions."""
        if not self.catalog or not self.active_experiment_ids:
            return None

        experiment_entries: list[tuple[Any, DatasetMetadata | dict[str, Any], dict[str, Any]]] = []
        for eid in self.active_experiment_ids:
            item = self._get_experiment_dataset(eid)
            if item:
                experiment_entries.append(item)

        all_traces: list[ProfileTraceData] = []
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

            exp_traces: list[ProfileTraceData] = []
            if selected_cycles:
                try:
                    exp_traces = prepare_profile_series(
                        df=df,
                        exp_metadata=exp,
                        mode=self.capacity_mode,
                        cycle_filter=selected_cycles,
                        step_types=self.step_types,
                        reference_mass_g=active_ref_mass,
                        max_points_per_trace=None,
                    )
                    all_traces.extend(exp_traces)
                except ValueError:
                    pass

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

        # Build figure: is_export=True guarantees 100% go.Scatter without rasterization
        fig = build_profile_figure(
            traces=all_traces,
            is_single_exp=is_single_exp,
            mode=self.capacity_mode,
            show_grid=self.show_grid,
            use_webgl=False,
            physical_width_cm=self.physical_width_cm,
            aspect_ratio=self.aspect_ratio,
            is_export=True,
            reference_label=ref_lbl,
            reference_electrode=ref_el,
            comparison_info=comparison_info,
            cycle_label=cycle_label,
        )
        return fig
