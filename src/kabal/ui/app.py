"""Main application shell and layout for Kabal.

Per PRD Section 11.1 and Phase 4 specifications:
- Layout:
  - Header: New / Open / Save Copy / Download project actions + Active project badge.
  - Left Sidebar: Catalog tree (Batch -> Experiment -> Datasets) + Import buttons.
  - Main Area: Requirements banners wired to core/requirements.py + Tabs (Profiles, dQ/dV, Efficiency, Data).
  - Right Sidebar: Metadata Editor with RED / AMBER / Normal visual indicators per PRD 11.4.
  - Modal: Import dialog with 7-cue breakdown and background ingestion.
- Codespaces support: FileInput fallback and Download .batdb button.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pandas as pd
import panel as pn

from kabal.core.model import DatasetMetadata
from kabal.logging import get_log_dir, open_log_folder, setup_logging
from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase, StorageError
from kabal.storage.service import ImportResult, ImportService
from kabal.ui.banners import RequirementsBanner
from kabal.ui.catalog_sidebar import CatalogSidebar, format_experiment_row_label
from kabal.ui.dialogs import (
    DialogError,
    ask_import_files,
    ask_import_folder,
    ask_new_project_file,
    ask_open_project_file,
    ask_save_project_copy,
    can_use_native_dialogs,
    is_codespaces,
)
from kabal.ui.dqdv_view import DQDVView
from kabal.ui.import_dialog import ImportDialog
from kabal.ui.metadata_editor import CSS_FIELD_STYLES, MetadataEditor
from kabal.ui.profiles_view import ProfilesView
from kabal.ui.properties_sidebar import PropertiesSidebar

pn.extension("plotly", notifications=True)
setup_logging()

logger = logging.getLogger(__name__)


class KabalApp:
    """Manages the full UI lifecycle, active project database, and component interactions."""

    def __init__(self, initial_db_path: str | Path | None = None) -> None:
        self.db: ProjectDatabase | None = None
        self.catalog: CatalogManager | None = None
        self.import_service: ImportService | None = None
        self.active_project_path: Path | None = None

        # Components
        self.sidebar = CatalogSidebar(catalog=None)
        self.editor = MetadataEditor(catalog=None)
        self.properties_sidebar = PropertiesSidebar(catalog=None)
        self.banner = RequirementsBanner()
        self.import_dialog = ImportDialog(catalog=None, import_service=None)
        self.profiles_view = ProfilesView(
            catalog=None,
            on_banner_action=self._on_banner_action_requested,
        )
        self.dqdv_view = DQDVView(
            catalog=None,
            on_banner_action=self._on_banner_action_requested,
        )
        self.properties_sidebar.set_profiles_view(self.profiles_view)
        self.properties_sidebar.set_dqdv_view(self.dqdv_view)

        # Wire callbacks
        self.sidebar.on_selection_changed = self._on_dataset_selection_changed
        self.sidebar.on_inspector_changed = self._on_item_inspected
        self.sidebar.on_delete_experiment_requested = self._confirm_delete_experiment
        self.sidebar.on_dataset_action_requested = self._show_dataset_action_dialog
        self.editor.on_change_callback = self._on_metadata_edited
        self.editor.on_delete_experiment_callback = self._confirm_delete_experiment
        self.editor.on_delete_dataset_callback = self._confirm_delete_dataset
        self.editor.on_replace_file_callback = self._trigger_replace_dataset_file
        self.properties_sidebar.on_reprocess_requested = self._on_reprocess_requested
        self.properties_sidebar.on_replace_file_requested = self._trigger_replace_dataset_file
        self.banner.on_action_requested = self._on_banner_action_requested
        self.import_dialog.on_import_finished = self._on_import_finished

        # UI state
        self._action_modal = pn.Column(sizing_mode="stretch_width", visible=False)
        self._status_alert = pn.pane.Alert("", alert_type="info", visible=False, sizing_mode="stretch_width")
        self._project_title_pane = pn.pane.HTML(
            "<span style='display: inline-flex; align-items: center; "
            "background: rgba(255, 255, 255, 0.08); border: 1px solid rgba(255, 255, 255, 0.2); "
            "border-radius: 4px; padding: 4px 10px; color: #cbd5e1; font-size: 13px;'>"
            "No Project Loaded</span>",
            margin=(5, 10, 0, 0),
        )

        self._comparison_bar = pn.Row(
            pn.pane.HTML(
                "<span style='color: #64748b; font-size: 0.85rem; font-style: italic;'>"
                "Comparing: Select experiments with checkboxes in the Data panel to compare."
                "</span>"
            ),
            sizing_mode="stretch_width",
            styles={
                "background": "#f8fafc",
                "border-bottom": "1px solid #e2e8f0",
                "padding": "6px 12px",
                "align-items": "center",
                "min-height": "40px",
            },
            margin=(0, 0, 8, 0),
        )
        self._download_btn = pn.widgets.FileDownload(
            filename="project.batdb",
            button_type="light",
            label="Download .batdb",
            visible=is_codespaces(),
            width=140,
            margin=(5, 5, 0, 0),
        )

        if initial_db_path:
            p_init = Path(initial_db_path)
            if p_init.is_file():
                self.open_project(p_init)
            else:
                self.create_new_project(p_init)

        self._build_tabs()
        self._build_template()
        self.import_dialog.template = self.template

    def notify_info(self, message: str) -> None:
        """Show informational notification, log, and update on-screen message."""
        logger.info(message)
        if getattr(pn.state, "notifications", None) is not None:
            pn.state.notifications.info(message)
        self._set_on_screen_message("INFO", message)

    def notify_warning(self, message: str) -> None:
        """Show warning notification, log, and update on-screen message."""
        logger.warning(message)
        if getattr(pn.state, "notifications", None) is not None:
            pn.state.notifications.warning(message)
        self._set_on_screen_message("WARNING", message)

    def notify_error(self, message: str) -> None:
        """Show error notification, log traceback, and update on-screen message."""
        logger.error(message)
        if getattr(pn.state, "notifications", None) is not None:
            pn.state.notifications.error(message)
        self._set_on_screen_message("ERROR", message)

    def notify_success(self, message: str) -> None:
        """Show success notification as auto-dismissing toast (Rule 3)."""
        logger.info("Success: %s", message)
        if getattr(pn.state, "notifications", None) is not None:
            pn.state.notifications.success(message, duration=3500)
        # Rule 3: Do not leave persistent banner for success
        self._status_alert.alert_type = "success"
        self._status_alert.object = f"**SUCCESS**: {message}"
        self._status_alert.visible = False

    def _set_on_screen_message(self, level: str, message: str) -> None:
        """Render on-screen notification alert even if notifications widget is unavailable."""
        alert_map = {
            "INFO": "info",
            "WARNING": "warning",
            "ERROR": "danger",
            "SUCCESS": "success",
        }
        self._status_alert.alert_type = alert_map.get(level, "info")
        self._status_alert.object = f"**{level}**: {message}"
        self._status_alert.visible = True

    def create_new_project(self, target_path: str | Path | None = None) -> None:
        """Create and open a new .batdb project."""
        try:
            p = target_path or ask_new_project_file()
            if not p:
                return

            if self.db:
                self.db.close()

            self.db = ProjectDatabase.create_new(p, overwrite=True)
            self._init_project_state(p)
            self.notify_success(f"Created new project: {Path(p).name}")
        except DialogError as e:
            logger.exception("Dialog error creating project")
            self.notify_error(f"Failed to create project: {e}")
        except Exception as e:
            logger.exception("Failed to create new project")
            self.notify_error(f"Could not create project: {e}")

    def open_project(self, file_path: str | Path | None = None) -> None:
        """Open an existing .batdb project."""
        try:
            p = file_path or ask_open_project_file()
            if not p:
                return

            if self.db:
                self.db.close()

            self.db = ProjectDatabase.open(p)
            self._init_project_state(p)
            self.notify_success(f"Opened project: {Path(p).name}")
        except StorageError as e:
            logger.exception("Storage error opening project")
            self.notify_error(str(e))
        except DialogError as e:
            logger.exception("Dialog error opening project")
            self.notify_error(f"Failed to open project: {e}")
        except Exception as e:
            logger.exception("Unexpected error opening project")
            self.notify_error(f"Failed to open project: {e}")

    def save_project_copy(self, target_path: str | Path | None = None) -> None:
        """Save a clean copy of the database to another location."""
        try:
            if not self.db:
                self.notify_warning("No active project to save.")
                return

            p = target_path or ask_save_project_copy()
            if not p:
                return

            self.db.save_copy_as(p)
            self.notify_success(f"Project copy saved to {Path(p).name}")
        except DialogError as e:
            logger.exception("Dialog error saving project copy")
            self.notify_error(f"Could not save copy: {e}")
        except Exception as e:
            logger.exception("Error saving project copy")
            self.notify_error(f"Could not save copy: {e}")

    def _init_project_state(self, path: Path) -> None:
        """Initialize state after opening/creating a project database."""
        self.active_project_path = Path(path).resolve()
        self.catalog = CatalogManager(self.db)
        self.import_service = ImportService(self.db, self.catalog)

        # Update components
        self.sidebar.set_catalog(self.catalog)
        self.editor.catalog = self.catalog
        self.properties_sidebar.set_catalog(self.catalog)
        self.profiles_view.set_catalog(self.catalog)
        self.dqdv_view.set_catalog(self.catalog)
        self.import_dialog.catalog = self.catalog
        self.import_dialog.import_service = self.import_service

        # Auto-select first experiment if present
        exps = self.catalog.list_experiments()
        if exps:
            first_eid = exps[0]["experiment_id"]
            self.sidebar.set_active_experiment(first_eid)
            self.editor.set_selection(first_eid, "experiment")
            self.properties_sidebar.set_active_experiment(first_eid)
            self.profiles_view.set_comparison_experiments([first_eid])
            self.dqdv_view.set_comparison_experiments([first_eid])

        # Update header with high-contrast active project title (Rule 7)
        self._project_title_pane.object = (
            f"<span style='display: inline-flex; align-items: center; "
            f"background: rgba(255, 255, 255, 0.15); border: 1px solid rgba(255, 255, 255, 0.35); "
            f"border-radius: 4px; padding: 4px 12px; color: #ffffff; font-size: 13px; font-weight: 500;'>"
            f"📁 Project:&nbsp;<b style='color: #ffffff; font-weight: 700;'>{self.active_project_path.name}</b>"
            f"</span>"
        )

        if self._download_btn:
            self._download_btn.file = str(self.active_project_path)
            self._download_btn.filename = self.active_project_path.name
            self._download_btn.visible = True

        if self.db.recovery_message:
            self.notify_warning(self.db.recovery_message)

        # Auto-select the first experiment if available
        experiments = self.catalog.search_experiments()
        if experiments:
            first_exp_id = experiments[0]["experiment_id"]
            self.editor.set_selection(first_exp_id, "experiment")
            merged_id = experiments[0].get("merged_dataset_id")
            if merged_id:
                self.sidebar.selected_dataset_ids = [merged_id]
                self._update_data_tab(merged_id)
        else:
            self.editor.set_selection("", "")

    def open_import_dialog_for_files(self, files: list[Path]) -> None:
        """Open review dialog for files and ensure UI update runs on the Bokeh event loop."""
        def _show() -> None:
            logger.info("Opening review dialog for %d file(s)", len(files))
            self.import_dialog.modal.visible = True
            self._action_modal.visible = False
            self.import_dialog.open_for_files(files)
            if self.template is not None and hasattr(self.template, "open_modal"):
                self.template.open_modal()
            logger.info("Review dialog opened successfully")

        pn.state.execute(_show)

    def _trigger_import_files(self) -> None:
        """Handle Import Files action."""
        try:
            if not self.db:
                self.notify_warning("Please open or create a project first.")
                return

            if can_use_native_dialogs():
                logger.info("Triggered Import Files (native dialog)")
                files = ask_import_files()
                if files is None:
                    # Cancelled by user
                    return
                if len(files) == 0:
                    self.notify_warning("No files selected.")
                    return
                self.open_import_dialog_for_files(files)
            else:
                self.import_dialog.modal.visible = True
                self._action_modal.visible = False
                self.import_dialog.open_browser_upload()
                if self.template is not None and hasattr(self.template, "open_modal"):
                    self.template.open_modal()
        except DialogError as e:
            logger.exception("Dialog error during file selection")
            self.notify_error(f"Failed to select files: {e}")
        except Exception as e:
            logger.exception("Error triggering file import")
            self.notify_error(f"Error opening files: {e}")

    def _trigger_import_folder(self) -> None:
        """Handle Import Folder action."""
        try:
            if not self.db:
                self.notify_warning("Please open or create a project first.")
                return

            if can_use_native_dialogs():
                logger.info("Triggered Import Folder (native dialog)")
                files = ask_import_folder()
                if files is None:
                    # Cancelled by user
                    return
                if len(files) == 0:
                    self.notify_warning(
                        "No supported battery data files (.mpt, .mpr, .txt, .csv) found in selected folder."
                    )
                    return
                self.open_import_dialog_for_files(files)
            else:
                self.import_dialog.open_browser_upload()
                if self.template is not None and hasattr(self.template, "open_modal"):
                    self.template.open_modal()
        except DialogError as e:
            logger.exception("Dialog error during folder selection")
            self.notify_error(f"Failed to open folder: {e}")
        except Exception as e:
            logger.exception("Error triggering folder import")
            self.notify_error(f"Error opening folder: {e}")

    def _update_comparison_bar(self) -> None:
        """Update top comparison bar chips."""
        self._comparison_bar.clear()
        compared = self.sidebar.compared_experiment_ids
        if not compared:
            self._comparison_bar.append(
                pn.pane.HTML(
                    "<span style='color: #64748b; font-size: 0.85rem; font-style: italic;'>"
                    "Comparing: Select experiments with checkboxes in the Data panel to compare."
                    "</span>"
                )
            )
            return

        chips: list[pn.viewable.Viewable] = [
            pn.pane.HTML(
                f"<b style='font-size: 0.85rem; color: #1f3a5f; margin-right: 8px;'>Comparing ({len(compared)}):</b>"
            )
        ]
        for exp_id in compared:
            exp = self.catalog.get_experiment(exp_id) if self.catalog else None
            lbl = format_experiment_row_label(exp) if exp else exp_id
            chip_btn = pn.widgets.Button(
                name=f"🔬 {lbl} ✕",
                button_type="default",
                width=140,
                styles={"font-size": "0.8rem", "border-radius": "12px", "border": "1px solid #cbd5e1"},
            )

            def make_remove_cb(target_eid: str):
                def _h(_e: Any) -> None:
                    self.sidebar.toggle_comparison(target_eid, False)
                    self._update_comparison_bar()
                return _h

            chip_btn.on_click(make_remove_cb(exp_id))
            chips.append(chip_btn)

        clear_btn = pn.widgets.Button(
            name="Clear All",
            button_type="default",
            width=80,
            styles={"font-size": "0.8rem"},
        )
        clear_btn.on_click(lambda _e: (self.sidebar.clear_comparison(), self._update_comparison_bar()))
        chips.extend([pn.Spacer(), clear_btn])

        self._comparison_bar.extend(chips)

    def _on_reprocess_requested(self, exp_id: str) -> None:
        """Reprocess merged cycling dataset for an experiment."""
        try:
            if not self.catalog:
                return
            self.catalog.rebuild_merged_cycling_dataset(exp_id)
            self.sidebar.rebuild_tree()
            self.editor.refresh()
            self.properties_sidebar.build_ui()
            self.notify_success(f"Reprocessed experiment {exp_id} successfully.")
        except Exception as e:
            logger.exception("Error reprocessing experiment %s", exp_id)
            self.notify_error(f"Error reprocessing experiment: {e}")

    def _on_dataset_selection_changed(self, selected_ids: list[str]) -> None:
        """Evaluate requirements and update banners when plot selections change."""
        try:
            self._update_comparison_bar()
            if not self.catalog:
                return

            datasets: list[tuple[pd.DataFrame, DatasetMetadata]] = []
            for sid in selected_ids:
                meta = self.catalog.get_dataset_metadata(sid)
                df = self.catalog.get_timeseries(sid)
                if meta is not None:
                    datasets.append((df, meta))

            active_tab_type = self._get_active_tab_plot_type()
            self.banner.update_evaluation(active_tab_type, datasets)
            self._update_data_tab(selected_ids[0] if selected_ids else None)

            # Update comparison experiments in Profiles and dQ/dV tabs
            comp_eids = self.sidebar.selected_comparison_experiment_ids
            if not comp_eids and self.editor.selected_id:
                comp_eids = [self.editor.selected_id]
            self.profiles_view.set_comparison_experiments(comp_eids)
            self.dqdv_view.set_comparison_experiments(comp_eids)
        except Exception as e:
            logger.exception("Error updating dataset selection")
            self.notify_error(f"Selection update error: {e}")

    def _on_item_inspected(self, item_id: str, item_type: str) -> None:
        """Focus selected item in the Metadata Editor and Properties panel."""
        try:
            self.editor.set_selection(item_id, item_type)
            if item_type == "experiment":
                self.properties_sidebar.set_active_experiment(item_id)
                comp_eids = self.sidebar.selected_comparison_experiment_ids
                if not comp_eids:
                    self.profiles_view.set_comparison_experiments([item_id])
                    self.dqdv_view.set_comparison_experiments([item_id])
                exp = self.catalog.get_experiment(item_id) if self.catalog else None
                if exp and exp.get("merged_dataset_id"):
                    self._update_data_tab(exp["merged_dataset_id"])
                else:
                    members = self.catalog.get_experiment_members(item_id) if self.catalog else []
                    if members:
                        self._update_data_tab(members[0]["dataset_id"])
            elif item_type == "dataset":
                self._update_data_tab(item_id)
        except Exception as e:
            logger.exception("Error inspecting item %s", item_id)
            self.notify_error(f"Inspection error: {e}")

    def _on_metadata_edited(self) -> None:
        """Handle updates from the Metadata Editor."""
        try:
            self.sidebar.rebuild_tree()
            self._on_dataset_selection_changed(self.sidebar.selected_dataset_ids)
        except Exception as e:
            logger.exception("Error applying metadata edits")
            self.notify_error(f"Error saving metadata: {e}")

    def _on_banner_action_requested(self, action_type: str | None) -> None:
        """Focus the corresponding field in the metadata editor when banner button clicked."""
        try:
            self.main_tabs.active = 0
            target_eid = self.properties_sidebar.active_experiment_id or (
                self.sidebar.selected_comparison_experiment_ids[0]
                if self.sidebar.selected_comparison_experiment_ids
                else None
            )
            if target_eid:
                self.editor.set_selection(target_eid, "experiment")
            elif self.sidebar.selected_dataset_ids:
                first_id = self.sidebar.selected_dataset_ids[0]
                self.editor.set_selection(first_id, "dataset")
        except Exception as e:
            logger.exception("Error handling banner action %s", action_type)
            self.notify_error(f"Action error: {e}")

    def _on_import_finished(self, import_res: Any) -> None:
        """Refresh sidebar tree and notify user with honest summary."""
        try:
            self.sidebar.rebuild_tree()
            if self.catalog and not self.editor.selected_id:
                experiments = self.catalog.search_experiments()
                if experiments:
                    first_exp_id = experiments[0]["experiment_id"]
                    self.editor.set_selection(first_exp_id, "experiment")
                    merged_id = experiments[0].get("merged_dataset_id")
                    if merged_id:
                        self.sidebar.selected_dataset_ids = [merged_id]
                        self._update_data_tab(merged_id)
            if not isinstance(import_res, ImportResult):
                self.notify_info("Import process complete.")
                return

            report = import_res.full_report()
            if import_res.failed_files:
                self.notify_error(report)
            elif import_res.warnings:
                self.notify_warning(report)
            else:
                self.notify_success(report)
        except Exception as e:
            logger.exception("Error finishing import refresh")
            self.notify_error(f"Error updating after import: {e}")

    def _get_active_tab_plot_type(self) -> str:
        """Map active tab index to plot requirement type."""
        idx = self.main_tabs.active
        if idx == 0:  # Metadata
            return "nominal_profile"
        elif idx == 1:  # Profiles
            mode = getattr(self.profiles_view, "capacity_mode", "nominal")
            if mode == "specific":
                return "specific_profile"
            elif mode == "areal":
                return "areal_profile"
            return "nominal_profile"
        elif idx == 2:  # dQ/dV
            mode = getattr(self.dqdv_view, "capacity_mode", "nominal")
            if mode == "specific":
                return "dq_dv_specific"
            elif mode == "areal":
                return "dq_dv_areal"
            return "dq_dv_nominal"
        elif idx == 3:  # Efficiency
            return "coulombic_efficiency"
        return "nominal_profile"

    def _build_tabs(self) -> None:
        """Build main analysis tabs with Metadata tab as the first tab."""
        metadata_content = self.editor.panel()
        profiles_content = self.profiles_view.panel()
        dqdv_content = self.dqdv_view.panel()
        efficiency_content = pn.Column(
            pn.pane.Markdown("### Efficiency & Cycle Summary\n*Plots will arrive in Phase 7.*"),
            sizing_mode="stretch_both",
        )
        self._data_raw_table_pane = pn.Column(
            pn.pane.Markdown("### Raw Data Table Preview\n*Select a dataset from the catalog sidebar to view raw data and cycle summary.*"),
            sizing_mode="stretch_width",
            margin=(0, 0, 15, 0),
        )
        self._data_summary_pane = pn.Column(
            sizing_mode="stretch_width",
            margin=(0, 0, 15, 0),
        )
        data_preview_content = pn.Column(
            self._data_raw_table_pane,
            self._data_summary_pane,
            scroll=True,
            sizing_mode="stretch_both",
            styles={"overflow-y": "auto", "padding": "15px"},
        )

        self.main_tabs = pn.Tabs(
            ("Metadata", metadata_content),
            ("Profiles", profiles_content),
            ("dQ/dV", dqdv_content),
            ("Efficiency", efficiency_content),
            ("Data", data_preview_content),
            dynamic=True,
            sizing_mode="stretch_both",
        )

        def on_tab_switch(event: Any) -> None:
            active_idx = event.new
            tab_names = ["Metadata", "Profiles", "dQ/dV", "Efficiency", "Data"]
            current_tab = tab_names[active_idx] if 0 <= active_idx < len(tab_names) else "Metadata"
            self.properties_sidebar.set_active_tab(current_tab)

            active_type = self._get_active_tab_plot_type()
            self.editor.set_active_plot_type(active_type)
            self._on_dataset_selection_changed(self.sidebar.selected_dataset_ids)

            if current_tab in ("Profiles", "dQ/dV"):
                comp_eids = self.sidebar.selected_comparison_experiment_ids
                if not comp_eids and self.editor.selected_id:
                    comp_eids = [self.editor.selected_id]
                if current_tab == "Profiles":
                    self.profiles_view.set_comparison_experiments(comp_eids)
                else:
                    self.dqdv_view.set_comparison_experiments(comp_eids)

        self.main_tabs.param.watch(on_tab_switch, "active")

    def _update_data_tab(self, dataset_id: str | None) -> None:
        """Render raw data preview and cycle summary table in Data tab."""
        try:
            self._data_raw_table_pane.clear()
            self._data_summary_pane.clear()
            if not dataset_id or not self.catalog:
                self._data_raw_table_pane.append(
                    pn.pane.Markdown("### Raw Data Table Preview\n*Select a dataset from the catalog sidebar to view raw data and cycle summary.*")
                )
                return

            meta = self.catalog.get_dataset_metadata(dataset_id)
            df = self.catalog.get_timeseries(dataset_id)
            if df.empty:
                self._data_raw_table_pane.append(
                    pn.pane.Markdown(f"### Raw Data Table: `{meta.name if meta else dataset_id}`\n*(0 timeseries rows)*")
                )
                return

            preview_df = df.head(100)
            raw_card = pn.Card(
                pn.pane.DataFrame(preview_df, sizing_mode="stretch_width", max_rows=100, styles={"overflow-x": "auto"}),
                title=f"Raw Data Table: {meta.name if meta else dataset_id} ({len(df)} total rows)",
                collapsed=False,
                header_background="#f1f5f9",
                header_color="#0f172a",
                sizing_mode="stretch_width",
                margin=(0, 0, 20, 0),
            )
            self._data_raw_table_pane.append(raw_card)

            if "half_cycle" in df.columns:
                summary_rows = []
                for hc, group in df.groupby("half_cycle"):
                    t_start = float(group["time_s"].iloc[0]) if "time_s" in group.columns else 0.0
                    t_end = float(group["time_s"].iloc[-1]) if "time_s" in group.columns else 0.0
                    v_min = float(group["voltage_V"].min()) if "voltage_V" in group.columns else 0.0
                    v_max = float(group["voltage_V"].max()) if "voltage_V" in group.columns else 0.0
                    cap_mAh = float(group["capacity_Ah"].iloc[-1] * 1000.0) if "capacity_Ah" in group.columns else 0.0
                    is_chg = (group["current_A"] > 0).sum() >= (group["current_A"] < 0).sum() if "current_A" in group.columns else True
                    summary_rows.append({
                        "Half-Cycle": hc,
                        "Type": "Charge" if is_chg else "Discharge",
                        "Duration (s)": round(t_end - t_start, 2),
                        "Capacity (mAh)": round(cap_mAh, 4),
                        "Min V": round(v_min, 4),
                        "Max V": round(v_max, 4),
                    })
                if summary_rows:
                    sum_df = pd.DataFrame(summary_rows)
                    summary_card = pn.Card(
                        pn.pane.DataFrame(sum_df, sizing_mode="stretch_width", styles={"overflow-x": "auto"}),
                        title="Cycle / Half-Cycle Summary",
                        collapsed=False,
                        header_background="#f1f5f9",
                        header_color="#0f172a",
                        sizing_mode="stretch_width",
                        margin=(0, 0, 20, 0),
                    )
                    self._data_summary_pane.append(summary_card)
        except Exception as e:
            logger.exception("Error rendering Data tab preview")
            self.notify_error(f"Error previewing dataset: {e}")

    # =========================================================================
    # Dataset & Experiment Actions (Delete, Replace File)
    # =========================================================================

    def _open_action_modal(self) -> None:
        """Display the action dialog modal."""
        self.import_dialog.modal.visible = False
        self._action_modal.visible = True
        if self.template is not None and hasattr(self.template, "open_modal"):
            self.template.open_modal()

    def _close_action_modal(self) -> None:
        """Dismiss the action dialog modal."""
        self._action_modal.visible = False
        if self.template is not None and hasattr(self.template, "close_modal"):
            self.template.close_modal()

    def _confirm_delete_experiment(self, experiment_id: str) -> None:
        """Show confirmation dialog to delete an experiment."""
        exp = self.catalog.get_experiment(experiment_id) if self.catalog else None
        exp_name = exp.get("name") if exp else experiment_id

        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)
        delete_btn = pn.widgets.Button(name="Delete Experiment", button_type="danger", width=160)

        def on_confirm_delete(_e: Any) -> None:
            try:
                if self.catalog:
                    self.catalog.delete_experiment(experiment_id, confirm=True)
                self._close_action_modal()
                self.sidebar.rebuild_tree()
                self.editor.set_selection("", "")
                self.notify_success(f"Deleted experiment: {exp_name}")
            except Exception as e:
                logger.exception("Error deleting experiment %s", experiment_id)
                self.notify_error(f"Could not delete experiment: {e}")

        cancel_btn.on_click(lambda _e: self._close_action_modal())
        delete_btn.on_click(on_confirm_delete)

        self._action_modal.clear()
        self._action_modal.extend([
            pn.pane.Markdown(f"### Confirm Deletion: `{exp_name}`"),
            pn.pane.Markdown(
                f"Are you sure you want to delete experiment **{exp_name}** (`{experiment_id}`)?\n\n"
                "This will permanently delete the experiment and its membership links."
            ),
            pn.Row(pn.Spacer(), cancel_btn, delete_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
        ])
        self._open_action_modal()

    def _confirm_delete_dataset(self, dataset_id: str) -> None:
        """Show confirmation dialog to delete a dataset."""
        ds = self.catalog.get_dataset(dataset_id) if self.catalog else None
        ds_name = ds.get("name") if ds else dataset_id

        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)
        delete_btn = pn.widgets.Button(name="Delete Dataset", button_type="danger", width=140)

        def on_confirm_delete(_e: Any) -> None:
            try:
                if self.catalog:
                    self.catalog.delete_dataset(dataset_id, confirm=True)
                self._close_action_modal()
                self.sidebar.rebuild_tree()
                self.editor.refresh()
                self._update_data_tab(None)
                self.notify_success(f"Deleted dataset: {ds_name}")
            except Exception as e:
                logger.exception("Error deleting dataset %s", dataset_id)
                self.notify_error(f"Could not delete dataset: {e}")

        cancel_btn.on_click(lambda _e: self._close_action_modal())
        delete_btn.on_click(on_confirm_delete)

        self._action_modal.clear()
        self._action_modal.extend([
            pn.pane.Markdown(f"### Confirm Deletion: `{ds_name}`"),
            pn.pane.Markdown(
                f"Are you sure you want to delete dataset **{ds_name}** (`{dataset_id}`)?\n\n"
                "This will permanently delete the dataset and its timeseries data."
            ),
            pn.Row(pn.Spacer(), cancel_btn, delete_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
        ])
        self._open_action_modal()

    def _show_dataset_action_dialog(self, dataset_id: str) -> None:
        """Display action choice dialog for a dataset from the sidebar."""
        ds = self.catalog.get_dataset(dataset_id) if self.catalog else None
        ds_name = ds.get("name") if ds else dataset_id

        replace_btn = pn.widgets.Button(name="🔄 Replace File...", button_type="default", width=150)
        delete_btn = pn.widgets.Button(name="🗑 Delete Dataset...", button_type="danger", width=150)
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)

        def on_rep(_e: Any) -> None:
            self._close_action_modal()
            self._trigger_replace_dataset_file(dataset_id)

        def on_del(_e: Any) -> None:
            self._close_action_modal()
            self._confirm_delete_dataset(dataset_id)

        replace_btn.on_click(on_rep)
        delete_btn.on_click(on_del)
        cancel_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend([
            pn.pane.Markdown(f"### Actions: `{ds_name}`"),
            pn.pane.Markdown("Choose an action to perform on this dataset:"),
            pn.Row(replace_btn, delete_btn, margin=(10, 0, 10, 0)),
            pn.Row(pn.Spacer(), cancel_btn, sizing_mode="stretch_width"),
        ])
        self._open_action_modal()

    def _trigger_replace_dataset_file(self, dataset_id: str) -> None:
        """Handle replace file request for a dataset."""
        if not self.import_service:
            self.notify_warning("No active project loaded.")
            return

        if can_use_native_dialogs():
            files = ask_import_files()
            if not files:
                return
            self._perform_file_replacement(dataset_id, files[0])
        else:
            self._show_browser_replace_dialog(dataset_id)

    def _show_browser_replace_dialog(self, dataset_id: str) -> None:
        """Show browser upload dialog for replacing a dataset file (Codespaces mode)."""
        ds = self.catalog.get_dataset(dataset_id) if self.catalog else None
        ds_name = ds.get("name") or dataset_id if ds else dataset_id

        file_input = pn.widgets.FileInput(accept=".mpt,.mpr,.txt,.csv", sizing_mode="stretch_width")
        replace_btn = pn.widgets.Button(name="Upload & Replace", button_type="primary", disabled=True)
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)

        def on_file_selected(event: Any) -> None:
            replace_btn.disabled = not bool(event.new)

        file_input.param.watch(on_file_selected, "value")

        def on_replace_click(_e: Any) -> None:
            if not file_input.value:
                return
            import tempfile
            fname = file_input.filename or "replacement_file.txt"
            suffix = Path(fname).suffix
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(file_input.value)
                tmp_path = Path(tmp.name)
            self._close_action_modal()
            self._perform_file_replacement(dataset_id, tmp_path)

        replace_btn.on_click(on_replace_click)
        cancel_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend([
            pn.pane.Markdown(f"### Replace File for Dataset: `{ds_name}`"),
            pn.pane.Markdown("Select a new data file from your computer. User-confirmed metadata (active mass, notes, etc.) will be preserved."),
            file_input,
            pn.Row(pn.Spacer(), cancel_btn, replace_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
        ])
        self._open_action_modal()

    def _perform_file_replacement(self, dataset_id: str, new_path: Path) -> None:
        """Execute file replacement and display what changed."""
        try:
            if not self.import_service:
                return
            res = self.import_service.replace_dataset_file(dataset_id, new_path)
            self.sidebar.rebuild_tree()
            self.editor.refresh()
            self._update_data_tab(dataset_id)
            self._show_replacement_summary_dialog(res)
            self.notify_success(f"Replaced file with {new_path.name}")
        except Exception as e:
            logger.exception("Error replacing file for dataset %s", dataset_id)
            self.notify_error(f"Error replacing file: {e}")

    def _show_replacement_summary_dialog(self, res: dict[str, Any]) -> None:
        """Display 'What Changed' summary modal after replacing a file."""
        preserved = res.get("preserved_fields", {})
        preserved_items = []
        if "active_mass_g" in preserved:
            val_mg = (preserved["active_mass_g"] * 1000.0) if preserved["active_mass_g"] is not None else 0
            preserved_items.append(f"• **Active mass**: {val_mg:.4f} mg (confirmed)")
        if "area_cm2" in preserved:
            preserved_items.append(f"• **Electrode area**: {preserved['area_cm2']} cm²")
        if "theoretical_capacity_mAh_g" in preserved:
            preserved_items.append(f"• **Theoretical capacity**: {preserved['theoretical_capacity_mAh_g']} mAh/g")
        if "notes" in preserved:
            preserved_items.append(f"• **Notes**: '{preserved['notes']}'")

        preserved_text = "\n".join(preserved_items) if preserved_items else "• *No custom fields were set*"
        warnings = res.get("warnings", [])
        warn_text = f"\n\n**Warnings ({len(warnings)}):**\n" + "\n".join(f"• {w}" for w in warnings) if warnings else ""

        body = (
            f"### File Replaced Successfully ✓\n\n"
            f"- **Dataset ID**: `{res['dataset_id']}`\n"
            f"- **Old file**: `{res['old_filename']}` ({res['old_rows']} rows)\n"
            f"- **New file**: `{res['new_filename']}` ({res['new_rows']} rows)\n\n"
            f"**Preserved User Metadata:**\n{preserved_text}"
            f"{warn_text}"
        )

        ok_btn = pn.widgets.Button(name="Done", button_type="primary", width=100)
        ok_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend([
            pn.pane.Markdown(body),
            pn.Row(pn.Spacer(), ok_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
        ])
        self._open_action_modal()

    def _build_template(self) -> None:
        """Construct the FastListTemplate layout."""
        # Top toolbar action buttons
        new_btn = pn.widgets.Button(name="New Project", button_type="default", width=100)
        open_btn = pn.widgets.Button(name="Open Project", button_type="default", width=100)
        save_btn = pn.widgets.Button(name="Save Copy...", button_type="default", width=110)
        show_log_btn = pn.widgets.Button(name="Show Log", button_type="default", width=95)

        new_btn.on_click(lambda _e: self.create_new_project())
        open_btn.on_click(lambda _e: self.open_project())
        save_btn.on_click(lambda _e: self.save_project_copy())

        def on_show_log(_e: Any) -> None:
            try:
                opened = open_log_folder()
                if opened:
                    self.notify_info(f"Opened log directory: {get_log_dir()}")
                else:
                    self.notify_info(f"Log directory: {get_log_dir()}")
            except Exception as e:
                logger.exception("Error opening log directory")
                self.notify_error(f"Could not open log folder: {e}")

        show_log_btn.on_click(on_show_log)

        header_row = pn.Row(
            pn.Row(new_btn, open_btn, save_btn, show_log_btn, margin=(5, 10, 0, 0)),
            self._project_title_pane,
            pn.Spacer(),
            self._download_btn,
            sizing_mode="stretch_width",
        )

        # Import action buttons in sidebar
        import_files_btn = pn.widgets.Button(name="Import Files...", button_type="primary", sizing_mode="stretch_width")
        import_folder_btn = pn.widgets.Button(name="Import Folder...", button_type="default", sizing_mode="stretch_width")

        import_files_btn.on_click(lambda _e: self._trigger_import_files())
        import_folder_btn.on_click(lambda _e: self._trigger_import_folder())

        sidebar_layout = pn.Column(
            pn.Row(import_files_btn, import_folder_btn, sizing_mode="stretch_width", margin=(0, 0, 10, 0)),
            self.sidebar.panel(),
            sizing_mode="stretch_width",
        )

        # Center canvas: comparison chips bar on top, status alert, requirements banner, tabs
        canvas_layout = pn.Column(
            self._comparison_bar,
            self._status_alert,
            self.banner.panel(),
            self.main_tabs,
            sizing_mode="stretch_both",
        )

        # Main area: Center Canvas + Right Properties panel
        main_layout = pn.Row(
            canvas_layout,
            self.properties_sidebar.panel(),
            sizing_mode="stretch_both",
        )

        # Modal container holding import dialog modal and action modal
        modal_helper = pn.pane.HTML(
            """
            <script>
            (function() {
                function setupModalObserver() {
                    const modal = document.getElementById('pn-Modal');
                    if (!modal) return;
                    const observer = new MutationObserver(function() {
                        if (modal.style.display === 'block' || modal.style.display === 'flex' || !modal.hasAttribute('hidden')) {
                            if (modal.hasAttribute('hidden')) {
                                modal.removeAttribute('hidden');
                            }
                            window.dispatchEvent(new Event('resize'));
                        }
                    });
                    observer.observe(modal, { attributes: true, attributeFilter: ['style', 'hidden'] });
                }
                if (document.readyState === 'loading') {
                    document.addEventListener('DOMContentLoaded', setupModalObserver);
                } else {
                    setupModalObserver();
                }
            })();
            </script>
            """,
            width=0,
            height=0,
            margin=0,
        )

        self._modal_container = pn.Column(
            modal_helper,
            self.import_dialog.modal,
            self._action_modal,
            sizing_mode="stretch_width",
            min_height=520,
            styles={
                "min-height": "520px",
                "max-height": "82vh",
                "overflow-y": "auto",
                "width": "100%",
            },
        )

        # Template
        self.template = pn.template.FastListTemplate(
            title="Kabal — Straight to the insight",
            sidebar=[sidebar_layout],
            main=[main_layout],
            header=[header_row],
            header_background="#1f3a5f",
            theme_toggle=False,
            sidebar_width=360,
            raw_css=[CSS_FIELD_STYLES],
            modal=[self._modal_container],
        )


def create_app(initial_db_path: str | Path | None = None) -> pn.template.FastListTemplate:
    """Build and return the complete Kabal Panel application."""
    app_instance = KabalApp(initial_db_path=initial_db_path)
    return app_instance.template


def serve_app(
    port: int = 5006,
    show: bool = True,
    allow_websocket_origin: list[str] | None = None,
    **kwargs: Any,
) -> None:
    """Serve the Kabal application."""
    origins = allow_websocket_origin or []
    if is_codespaces():
        # Allow forwarded GitHub domain for Codespaces
        origins.extend(["*.app.github.dev", f"localhost:{port}", f"127.0.0.1:{port}"])
        show = False

    pn.serve(
        create_app,
        port=port,
        show=show,
        allow_websocket_origin=origins if origins else None,
        websocket_max_message_size=100 * 1024 * 1024,  # 100 MB max message size for browser upload
        **kwargs,
    )
