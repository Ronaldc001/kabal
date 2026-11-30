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

import contextlib
import html
import json
import logging
import os
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pandas as pd
import panel as pn

from kabal.core import figure_template as ft
from kabal.core import plotspec as ps
from kabal.core.analysis.efficiency import compute_cycle_summary_cached
from kabal.core.analysis.rate import format_capacity_table, parse_capacity_table
from kabal.core.formatting import format_sig_figs
from kabal.core.model import DatasetMetadata
from kabal.core.reference_electrode import SCALE_LABELS, SCALE_LI, SCALE_REFERENCE
from kabal.logging import get_log_dir, open_log_folder, setup_logging, start_ioloop_heartbeat
from kabal.platform import disable_windows_quick_edit
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import DashboardError, DashboardStore
from kabal.storage.database import ProjectDatabase, StorageError
from kabal.storage.service import ImportResult, ImportService
from kabal.storage.session import load_session_state, save_session_state
from kabal.ui import app_style, delete_dialog, panel_render, spec_capture
from kabal.ui import busy as busy_module
from kabal.ui import potential_scale as pscale
from kabal.ui.add_to_dashboard import AddToDashboardDialog, DashboardHooks, EditHooks
from kabal.ui.banners import RequirementsBanner
from kabal.ui.busy import (
    BusyController,
    _safe_execute,
    get_busy_controller,
    run_busy,
    set_busy_controller,
)
from kabal.ui.catalog_sidebar import CatalogSidebar, format_experiment_row_label
from kabal.ui.clean_plots import SESSION_KEY as CLEAN_PLOTS_KEY
from kabal.ui.clean_plots import CleanPlots
from kabal.ui.clean_plots import is_menu_item as is_clean_plots_item
from kabal.ui.compare_view import CompareView
from kabal.ui.dashboard_view import DashboardView
from kabal.ui.dialogs import (
    DialogError,
    ask_import_files,
    ask_import_folder,
    ask_new_project_file,
    ask_open_project_file,
    ask_save_project_copy,
    can_use_native_dialogs,
    dialog_is_open,
    get_projects_dir,
    is_codespaces,
)
from kabal.ui.dqdv_settings import DqdvSettings
from kabal.ui.dqdv_view import DQDVView
from kabal.ui.drawer import Drawer
from kabal.ui.drawer import link as link_drawers
from kabal.ui.efficiency_view import EfficiencyView
from kabal.ui.experiment_view import ExperimentView
from kabal.ui.export_dialog import ExportDialog
from kabal.ui.figures_view import FiguresView
from kabal.ui.import_dialog import ImportDialog
from kabal.ui.legend_mode import LegendModeBridge
from kabal.ui.metadata_editor import CSS_FIELD_STYLES, MetadataEditor
from kabal.ui.profiles_view import ProfilesView
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS, PropertiesSidebar
from kabal.ui.style_controller import StyleController
from kabal.ui.style_panel import PlotEntry, StylePanel
from kabal.ui.template import KabalTemplate

pn.extension("plotly", "tabulator", notifications=True)
pn.config.disconnect_notification = "Kabal disconnected after inactivity. Your data is saved."
pn.config.reconnect = False
pn.config.respect_explicit_sizing = True
setup_logging()
logger = logging.getLogger(__name__)

#: ``app_meta`` key of the Compare selection kept in the project (Phase 10e): JSON ``{"experiments": [...], "scans": [...]}``
COMPARE_SELECTION_META_KEY = "compare_selection"

_UNSET: Any = object()  # "no request" marker (None is a real request: clear the Data tab)

#: width of the style-template editor overlay (at most 90 % of the window, ``ui/drawer.py``)
TEMPLATES_OVERLAY_PX = 1180

CANVAS_CONTAINER_CSS = """
:host, :host(.kabal-canvas-container), .kabal-canvas-container {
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

MAIN_ROW_CSS = """
:host, :host(.kabal-main-row), .kabal-main-row {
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


#: The Experiment card (plot key) that shows each cycling kind.
_CARD_OF_KIND = {"profile": "profiles", "dqdv": "dqdv", "capacity_ce": "efficiency", "retention": "retention", "rate_summary": "rate"}


@dataclass
class _EditSession:
    """A dashboard panel being edited in Experiment / Compare (Edit -> Update panel)."""

    panel_id: str
    dashboard_id: str
    dashboard_name: str
    title: str
    kind: str
    target: str  # "Experiment" or "Compare"
    #: the manual curve colours the target view had for this kind before the panel's were loaded (given back when the edit ends)
    look_before: Any = None  #: the view's look of this plot kind before the edit (app_style.PlotLook), given back when it ends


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
        self.efficiency_view = EfficiencyView(
            catalog=None,
            on_banner_action=self._on_banner_action_requested,
        )
        self.properties_sidebar.set_profiles_view(self.profiles_view)
        self.properties_sidebar.set_dqdv_view(self.dqdv_view)
        self.properties_sidebar.set_efficiency_view(self.efficiency_view)
        self.experiment_view = ExperimentView(
            catalog=None,
            on_edit_experiment_requested=self._open_edit_side_sheet,
            on_view_cycle_table_requested=self._show_cycle_summary_modal,
            on_add_to_comparison=self._on_add_experiment_to_comparison,
            on_create_figure_requested=self._open_create_figure_dialog,
            on_view_settings_changed=self._save_current_session,
        )
        # 2026-11-21 (third round): the XPS samples ticked in the Library ("Apply this fit model to ticked samples")
        self.experiment_view.ticked_xps = lambda: list(self.sidebar.compared_xps_ids)
        self.compare_view = CompareView(
            catalog=None,
            on_comparison_changed=self._on_comparison_changed_from_chips,
            on_add_requested=self._open_add_to_comparison_modal,
            on_create_figure_requested=self._open_create_figure_dialog,
            on_view_cycle_table_requested=self._show_cycle_summary_modal,
        )
        # 2026-11-19: a Library tick aborts a running Compare load at once; the select-all boxes still work during one
        self.sidebar.abort_compare_load = self.compare_view.abort_loading
        self.sidebar.compare_loading = lambda: self.compare_view.is_loading

        # the dQ/dV step, window and order: one value per project, shown and edited in Experiment, Compare and Properties
        self.dqdv_settings = DqdvSettings(on_error=lambda msg: self.notify_warning(msg))
        self.experiment_view.use_dqdv_settings(self.dqdv_settings)
        self.compare_view.use_dqdv_settings(self.dqdv_settings)
        self.properties_sidebar.bind_dqdv_settings(self.dqdv_settings)

        self.dashboard_view = DashboardView(
            catalog=None, on_dashboard_changed=self._on_dashboards_changed, on_edit_panel=self._begin_edit_panel
        )
        # Phase 8d: the style-template editor; since the review of 2026-11-10 a large overlay opened from the Style panel ("Edit
        # templates…"), no longer a top-level view (the figure composer, F4, will open from the Dashboard)
        self.figures_view = FiguresView()
        self.style = StyleController()  # Phase 8d F2: the active look of every plot; the Style panels talk to it
        self.figures_view.on_style_changed = self.style.reload
        self.style_panel = StylePanel(
            self.style, dashboard_plots=self._dashboard_style_plots,
            set_dashboard_look=self.dashboard_view.set_panel_look, on_edit_template=self.open_template_editor,
        )  # fmt: skip
        self._dashboard_hooks = DashboardHooks(
            add=self._open_add_to_dashboard, names_with=self._dashboards_with_recipe, export=self._open_export
        )
        self.dashboard_view.export_hook = self._open_export
        self._export_dialog = ExportDialog(self._export_templates, self._export_active_template, self._close_action_modal,
                                           save_template=self._export_save_template)  # fmt: skip
        self.experiment_view.dashboard_hooks = self._dashboard_hooks
        self.compare_view.dashboard_hooks = self._dashboard_hooks
        self.experiment_view.edit_hooks = EditHooks(update=self._update_edited_panel, cancel=self._cancel_edit_panel)
        self.compare_view.edit_hooks = self.experiment_view.edit_hooks
        # XRD is one more technique of an experiment / sample (Phase 11b): the Experiment view hosts its card and workspace
        self.experiment_view.xrd_notify = self._xrd_notify
        self.experiment_view.xrd_library_changed = self._xrd_library_changed
        self.experiment_view.xrd_references_changed = lambda: self._xrd_references_changed("experiment")
        self.compare_view.on_xrd_references_changed = lambda: self._xrd_references_changed("compare")
        self.experiment_view.xrd_scan_deleted = self._on_xrd_scan_deleted
        self._add_dialog = AddToDashboardDialog(
            catalog_getter=lambda: self.catalog,
            on_close=self._close_action_modal,
            on_open_dashboard=self._open_dashboard_from_dialog,
            on_added=self._on_dashboards_changed,
        )
        self._edit_session: _EditSession | None = None

        # Wire callbacks
        self.sidebar.on_selection_changed = self._on_dataset_selection_changed
        self.sidebar.on_scan_comparison_changed = self._on_scan_comparison_changed
        self.sidebar.on_xps_comparison_changed = self._on_xps_comparison_changed
        self.sidebar.on_library_edited = self._on_library_edited
        self.sidebar.on_inspector_changed = self._on_item_inspected
        self.sidebar.on_delete_experiment_requested = self._confirm_delete_experiment
        self.sidebar.on_delete_batch_requested = self._confirm_delete_batch
        self.sidebar.on_delete_experiments_requested = self._confirm_delete_experiments  # the selection bar (Phase 10g)
        self.sidebar.on_delete_items_requested = self._confirm_delete_items  # ... with XRD scans and XPS entries (2026-11-20)
        self.sidebar.on_dataset_action_requested = self._show_dataset_action_dialog
        self.sidebar.on_collapse_toggled = self._on_sidebar_collapse_toggled
        self.sidebar.on_xrd_scan_selected = self._open_xrd_scan
        self.sidebar.on_xps_selected = self._open_xps
        self.editor.on_change_callback = self._on_metadata_edited
        self.editor.on_delete_experiment_callback = self._confirm_delete_experiment
        self.editor.on_delete_dataset_callback = self._confirm_delete_dataset
        self.editor.on_replace_file_callback = self._trigger_replace_dataset_file
        self.editor.on_reprocess_experiment_callback = self._on_reprocess_requested
        self.properties_sidebar.on_reprocess_requested = self._on_reprocess_requested
        self.properties_sidebar.on_replace_file_requested = self._trigger_replace_dataset_file
        self.banner.on_action_requested = self._on_banner_action_requested
        self.import_dialog.on_import_finished = self._on_import_finished

        # Busy indicator & input blocking controller
        self.busy = BusyController()
        #: the "✎ Edit legend" toggle next to every plot's legend (the user's answer of 2026-11-19)
        self.legend_mode = LegendModeBridge()
        # 1123f: "Clean plots" (no editing chrome on any plot): a user preference remembered with the session, suspended while a legend is
        # being edited
        try:
            clean_pref = bool(load_session_state().get(CLEAN_PLOTS_KEY))
        except Exception:  # a broken session file never stops the app; logged
            logger.exception("Could not read the Clean plots preference")
            clean_pref = False
        self.clean_plots = CleanPlots(clean_pref, on_change=lambda _on: self._clean_plots_changed(), end_editing=self._end_legend_edits)
        self.legend_mode.on_editing = self._legend_editing_changed
        self.busy.on_error_notification = self.notify_error
        set_busy_controller(self.busy)

        # UI state
        self._action_modal = pn.Column(sizing_mode="stretch_width", visible=False)
        self._status_alert = pn.pane.Alert(
            "",
            alert_type="info",
            visible=False,
            css_classes=["kabal-status-toast"],
            styles={
                "position": "fixed",
                "top": "75px",
                "right": "24px",
                "z-index": "99999",
                "width": "360px",
                "max-width": "calc(100vw - 48px)",
                "box-shadow": "0 4px 16px rgba(0, 0, 0, 0.15)",
            },
        )
        self._status_timer = None
        self._project_title_pane = pn.pane.HTML(
            "<div style='font-size: 14px; color: #5b5e64; display: flex; align-items: center; gap: 4px;'>"
            "Project <span style=\"font-family: 'IBM Plex Mono', monospace; color: #1c1d1f;\">—</span>"
            "</div>",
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

        session_data: dict[str, Any] = {}
        target_db_path = initial_db_path
        if target_db_path is None:
            session_data = load_session_state()
            last_proj = session_data.get("last_project_path")
            if last_proj and Path(last_proj).is_file():
                target_db_path = Path(last_proj)

        if target_db_path:
            p_init = Path(target_db_path)
            if p_init.is_file():
                self.open_project(p_init, sync=True)
            else:
                self.create_new_project(p_init, sync=True)

        self._build_tabs()
        self._build_template()
        self.import_dialog.template = self.template

        if self.db and session_data:
            self._restore_session_state(session_data)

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
        """Render on-screen notification alert as a corner toast (auto-dismiss)."""
        alert_map = {
            "INFO": "info",
            "WARNING": "warning",
            "ERROR": "danger",
            "SUCCESS": "success",
        }
        self._status_alert.alert_type = alert_map.get(level, "info")
        self._status_alert.object = f"**{level}**: {message}"
        self._status_alert.visible = True

        if hasattr(self, "_status_timer") and self._status_timer:
            try:
                self._status_timer.cancel()
            except (AttributeError, RuntimeError):
                pass

        def _dismiss() -> None:
            self._status_alert.visible = False

        self._status_timer = threading.Timer(4.5, _dismiss)
        self._status_timer.daemon = True
        self._status_timer.start()

    def create_new_project(self, target_path: str | Path | None = None, sync: bool = False) -> None:
        """Create and open a new .batdb project."""
        try:
            if target_path is None:
                if not can_use_native_dialogs():
                    logger.info("New Project clicked (headless mode)")
                    self._show_headless_new_project_dialog()
                    return
                logger.info("New Project clicked (native dialog mode)")
                # the same path as Open Project: the dialog in a worker thread, "Creating…" on the button, never two dialogs
                self._ask_then(ask_new_project_file, lambda p: self.create_new_project(p, sync=sync) if p else None, "Creating…")
                return
            else:
                p = target_path
            if not p:
                return

            def _do_create() -> None:
                try:
                    if self.db:
                        self.db.close()

                    self.db = ProjectDatabase.create_new(p, overwrite=True)
                    self._init_project_state(p)
                    self.notify_success(f"Created new project: {Path(p).name}")
                except Exception as e:
                    logger.exception("Failed to create new project")
                    self.notify_error(f"Could not create project: {e}")

            if sync:
                _do_create()
            else:
                run_busy(_do_create, label="Creating project…")
        except DialogError as e:
            logger.exception("Dialog error creating project")
            self.notify_error(f"Failed to create project: {e}")
        except Exception as e:
            logger.exception("Failed to create new project")
            self.notify_error(f"Could not create project: {e}")

    def _set_project_menu_waiting(self, label: str | None) -> None:
        """Immediate feedback on the Project ▾ button while a file dialog is open (``label``, e.g. "Opening…"), or back to normal."""
        menu = getattr(self, "_project_menu", None)
        if menu is None:
            return
        menu.name = label or "Project ▾"
        menu.disabled = label is not None
        menu.description = (
            "A file dialog is open. If you do not see it, it may be behind the browser window." if label else ""
        )

    def _set_import_waiting(self, label: str | None) -> None:
        """Immediate feedback on the Import button while its file dialog is open (``label``, e.g. "Choosing files…"), or back to normal."""
        btn = getattr(self, "_import_btn", None)
        if btn is None:
            return
        btn.name = label or "Import data"
        btn.disabled = label is not None
        btn.description = "A file dialog is open. If you do not see it, it may be behind the browser window." if label else ""

    def _notify_busy(self, action: str) -> bool:
        """True (and say so) when a busy task runs: a click is never dropped without a word."""
        if not self.busy.is_busy:
            return False
        label = self.busy.current_label or "a task"
        logger.info("'%s' ignored: busy with '%s'", action, label)
        self.notify_info(f"Kabal is busy ({label.rstrip('…')}). Try “{action}” again when it is done.")
        return True

    def _ask_then(
        self, ask: Callable[[], Any], then: Callable[[Any], None], label: str, waiting: Callable[[str | None], None] | None = None
    ) -> None:
        """Run the native dialog ``ask`` without freezing the app, then ``then(result)`` on the session's loop.

        The Project button says ``label`` at once (the click is visibly received) and stays disabled while the dialog is open, so a
        second dialog is never stacked behind the first. Every error is logged and shown. In a session the dialog runs in a worker
        thread (the server keeps answering and the "Opening…" label is really sent to the browser); without one (tests) it runs inline.
        ``waiting`` shows the label (default: on the Project ▾ button; the Import dialogs put it on the Import button)."""
        waiting = waiting or self._set_project_menu_waiting
        if dialog_is_open():
            self.notify_warning("A file dialog is already open. It may be behind the browser window: finish or close it first.")
            return
        waiting(label)
        doc = getattr(pn.state, "curdoc", None)

        def finish(result: Any, error: BaseException | None) -> None:
            waiting(None)
            if error is not None:
                logger.error("File dialog failed: %s", error)
                self.notify_error(f"The file dialog failed: {error}")
                return
            try:
                then(result)
            except Exception as exc:
                logger.exception("Project action after the dialog failed")
                self.notify_error(f"Could not complete the action: {exc}")

        if doc is None or getattr(doc, "session_context", None) is None:
            try:
                res = ask()
            except Exception as exc:  # noqa: BLE001 - shown to the user in finish
                finish(None, exc)
                return
            finish(res, None)
            return

        def worker() -> None:
            result: Any = None
            error: BaseException | None = None
            try:
                result = ask()
            except BaseException as exc:  # noqa: BLE001 - shown to the user in finish
                error = exc

            def on_loop() -> None:
                from panel.io.state import set_curdoc

                with set_curdoc(doc):
                    finish(result, error)

            try:
                doc.add_next_tick_callback(on_loop)
            except Exception:  # noqa: BLE001 - the browser tab was closed meanwhile
                logger.warning("The session closed while the file dialog was open; result dropped")

        threading.Thread(target=worker, name="kabal-file-dialog", daemon=True).start()

    def open_project(self, file_path: str | Path | None = None, sync: bool = False) -> None:
        """Open an existing .batdb project."""
        try:
            if file_path is None:
                if not can_use_native_dialogs():
                    logger.info("Open Project clicked (headless mode)")
                    self._show_headless_open_project_dialog()
                    return
                logger.info("Open Project clicked (native dialog mode)")
                self._ask_then(ask_open_project_file, lambda p: self.open_project(p) if p else None, "Opening…")
                return
            p = file_path

            def _do_open() -> None:
                previous = self.active_project_path if self.db else None
                try:
                    if self.db:
                        self.db.close()  # CHECKPOINT and release the file before the other one is opened
                        self.db = None
                    self.db = ProjectDatabase.open(p)
                    self._init_project_state(p)
                    self.notify_success(f"Opened project: {Path(p).name}")
                    return
                except StorageError as e:
                    logger.exception("Storage error opening project")
                    self.notify_error(str(e))
                except Exception as e:
                    logger.exception("Unexpected error opening project")
                    self.notify_error(f"Failed to open project: {e}")
                # the new project could not be opened: go back to the previous one instead of leaving a closed connection
                if self.db is None and previous is not None and Path(previous).is_file():
                    try:
                        self.db = ProjectDatabase.open(previous)
                        self._init_project_state(previous)
                        logger.info("Reopened the previous project %s", Path(previous).name)
                    except Exception:
                        logger.exception("Could not reopen the previous project %s", previous)
                        self.notify_error(f"Could not reopen the previous project {Path(previous).name}.")

            if sync:
                _do_open()
            else:
                run_busy(_do_open, label="Opening project…")
        except DialogError as e:
            logger.exception("Dialog error opening project")
            self.notify_error(f"Failed to open project: {e}")
        except Exception as e:
            logger.exception("Unexpected error opening project")
            self.notify_error(f"Failed to open project: {e}")

    def save_project_copy(self, target_path: str | Path | None = None) -> None:
        """Save a clean copy of the database to another location."""
        try:
            if target_path is None:
                if not can_use_native_dialogs():
                    logger.info("Save Copy clicked (headless mode)")
                    if not self.db:
                        self.notify_warning("No active project to save.")
                        return
                    self._show_headless_save_copy_dialog()
                    return
                logger.info("Save Copy clicked (native dialog mode)")
                if not self.db:
                    self.notify_warning("No active project to save.")
                    return
                self._ask_then(ask_save_project_copy, lambda p: self.save_project_copy(p) if p else None, "Saving…")
                return
            else:
                if not self.db:
                    self.notify_warning("No active project to save.")
                    return
                p = target_path
            if not p:
                return

            def _do_save() -> None:
                try:
                    self.db.save_copy_as(p)
                    if self._download_btn:
                        self._download_btn.file = str(Path(p).resolve())
                        self._download_btn.filename = Path(p).name
                        self._download_btn.visible = True
                    self.notify_success(f"Project copy saved to {Path(p).name}")
                except Exception as e:
                    logger.exception("Error saving project copy")
                    self.notify_error(f"Could not save copy: {e}")

            run_busy(_do_save, label="Saving project copy…")
        except DialogError as e:
            logger.exception("Dialog error saving project copy")
            self.notify_error(f"Could not save copy: {e}")
        except Exception as e:
            logger.exception("Error saving project copy")
            self.notify_error(f"Could not save copy: {e}")

    def show_log(self) -> None:
        """Display the application log (native folder explorer or headless modal viewer)."""
        if self.busy.is_busy:
            return
        if not can_use_native_dialogs():
            logger.info("Show Log clicked (headless mode)")
            self._show_headless_log_dialog()
            return

        logger.info("Show Log clicked (native mode)")
        try:
            opened = open_log_folder()
            if opened:
                self.notify_info(f"Opened log directory: {get_log_dir()}")
            else:
                logger.info("Could not launch native file explorer for logs; falling back to modal viewer")
                self._show_headless_log_dialog()
        except Exception:
            logger.exception("Error opening log directory")
            self._show_headless_log_dialog()

    def _reset_profile_default_once(self) -> None:
        """1123j: the profile default of 1123i is withdrawn: today's saved XRD panels go back to sticks (once per project)."""
        from kabal.storage.dashboards import reset_profile_default

        flag = "xrd_profile_default_reset_1123j"
        try:
            if self.catalog is None or self.catalog.get_meta(flag):
                return
            n = reset_profile_default(DashboardStore(self.catalog))
            self.catalog.set_meta(flag, "1")
            if n:
                logger.info("Reset %d XRD panel(s) to sticks (measured references)", n)
        except Exception:  # a one-time tidy-up never stops a project from opening; logged
            logger.exception("Could not reset the measured-reference default of saved panels")

    def _init_project_state(self, path: Path) -> None:
        """Initialize state after opening/creating a project database."""
        self.active_project_path = Path(path).resolve()
        self.catalog = CatalogManager(self.db)
        self.catalog.load_reference_offsets()
        stored_scale = self.catalog.get_meta(pscale.META_KEY, pscale.SCALE_REFERENCE)
        pscale.set_default(stored_scale if stored_scale in (SCALE_REFERENCE, SCALE_LI) else SCALE_REFERENCE)
        if hasattr(self, "_project_menu"):
            self._project_menu.items = self._project_menu_items()
        self._reset_profile_default_once()
        self.import_service = ImportService(self.db, self.catalog)
        self.dqdv_settings.attach(self.catalog)

        # Update components
        self.sidebar.set_catalog(self.catalog)
        self.editor.catalog = self.catalog
        self.properties_sidebar.set_catalog(self.catalog)
        self.profiles_view.set_catalog(self.catalog)
        self.dqdv_view.set_catalog(self.catalog)
        self.efficiency_view.set_catalog(self.catalog)
        self.experiment_view.set_catalog(self.catalog)
        self.import_dialog.catalog = self.catalog
        self.import_dialog.import_service = self.import_service

        # Remember last viewed experiment per project (app_meta)
        last_eid = self.db.get_meta("last_viewed_experiment_id") if self.db else None
        target_eid = last_eid if (last_eid and self.catalog.get_experiment(last_eid)) else None

        if target_eid:
            self.sidebar.set_active_experiment(target_eid)
            self.editor.set_selection(target_eid, "experiment")
            self.properties_sidebar.set_active_experiment(target_eid)
            self._legacy_update(compare_eids=[target_eid])
            self.experiment_view.set_active_experiment(target_eid)
        else:
            # Do NOT auto-select the first experiment; keep unselected for empty state
            self.sidebar.set_active_experiment(None)
            self.editor.set_selection("", "")
            self.properties_sidebar.set_active_experiment(None)
            self.experiment_view.set_active_experiment(None)

        self.compare_view.catalog = self.catalog
        self.compare_view.load_eis_preferences()
        self._compare_selection_from_project = self._load_compare_selection()
        self._push_comparison_to_compare_view()
        self.dashboard_view.set_catalog(self.catalog)
        self.figures_view.set_catalog(self.catalog)
        self.style.set_catalog(self.catalog)
        self._on_dashboards_changed()

        # Update header project title matching mockup 1 & 2
        self._project_title_pane.object = (
            f"<div style='font-size: 14px; color: #5b5e64; display: flex; align-items: center; gap: 4px;'>"
            f"Project <span style=\"font-family: 'IBM Plex Mono', monospace; color: #1c1d1f; font-weight: 500;\">{self.active_project_path.name}</span>"
            f"</div>"
        )

        if self._download_btn:
            self._download_btn.file = str(self.active_project_path)
            self._download_btn.filename = self.active_project_path.name
            self._download_btn.visible = True

        if self.db.recovery_message:
            self.notify_warning(self.db.recovery_message)
        if getattr(self.db, "repair_message", None):
            self.notify_info(self.db.repair_message)
        if getattr(self.db, "repair_warning", None):
            self.notify_warning(self.db.repair_warning)

        if target_eid:
            target_exp = self.catalog.get_experiment(target_eid)
            merged_id = target_exp.get("merged_dataset_id") if target_exp else None
            if merged_id:
                self.sidebar.selected_dataset_ids = [merged_id]
                self._legacy_update(data_dataset_id=merged_id)
        else:
            self.editor.set_selection("", "")

        self._save_current_session()

    def open_import_dialog_for_files(self, files: list[Path]) -> None:
        """Open review dialog for files and ensure UI update runs on the Bokeh event loop."""

        def _show() -> None:
            logger.info("Opening review dialog for %d file(s)", len(files))
            self._action_modal.clear()
            self._action_modal.visible = False
            self.import_dialog.modal.visible = True
            self._modal_container.objects = [self._modal_helper, self.import_dialog.modal]
            # reading the files runs under the busy indicator; the dialog opens itself when it is ready (ImportDialog._show_review)
            self.import_dialog.open_for_files(files)

        pn.state.execute(_show)

    def _after_import_files(self, files: list[Path] | None) -> None:
        """The Import Files dialog returned: open the review dialog, or say that nothing was chosen."""
        if not files:
            logger.info("Import Files: nothing chosen")
            self.notify_warning("No files selected.")
            return
        self.open_import_dialog_for_files(files)

    def _after_import_folder(self, files: list[Path] | None) -> None:
        """The Import Folder dialog returned: ``None`` = cancelled, ``[]`` = a folder without supported files."""
        if files is None:
            logger.info("Import Folder: cancelled")
            return
        if not files:
            self.notify_warning(
                "No supported data files (.mpt, .mpr, .txt, .csv, .raw, .xy, .dat, .xye, .xrdml, .spe, .pro) found in selected folder."
            )
            return
        self.open_import_dialog_for_files(files)

    def _trigger_import_files(self) -> None:
        """Handle Import Files action."""
        if self._notify_busy("Import Files"):
            return
        try:
            if not can_use_native_dialogs():
                logger.info("Import Files clicked (headless mode)")
            else:
                logger.info("Import Files clicked (native dialog mode)")

            if not self.db:
                self.notify_warning("Please open or create a project first.")
                return

            if can_use_native_dialogs():
                # the same path as Open Project: the dialog in a worker thread, "Choosing files…" on the Import button
                self._close_action_modal()
                self._ask_then(ask_import_files, self._after_import_files, "Choosing files…", waiting=self._set_import_waiting)
            else:
                self._action_modal.clear()
                self._action_modal.visible = False
                self.import_dialog.modal.visible = True
                self._modal_container.objects = [self._modal_helper, self.import_dialog.modal]
                self.import_dialog.open_browser_upload()
                if self.template is not None and hasattr(self.template, "open_modal"):
                    self.template.open_modal()
        except DialogError as e:
            self._close_action_modal()
            logger.exception("Dialog error during file selection")
            self.notify_error(f"Failed to select files: {e}")
        except Exception as e:
            self._close_action_modal()
            logger.exception("Error triggering file import")
            self.notify_error(f"Error opening files: {e}")

    def _trigger_import_folder(self) -> None:
        """Handle Import Folder action."""
        if self._notify_busy("Import Folder"):
            return
        try:
            if not can_use_native_dialogs():
                logger.info("Import Folder clicked (headless mode)")
            else:
                logger.info("Import Folder clicked (native dialog mode)")

            if not self.db:
                self.notify_warning("Please open or create a project first.")
                return

            if can_use_native_dialogs():
                self._close_action_modal()
                self._ask_then(ask_import_folder, self._after_import_folder, "Choosing folder…", waiting=self._set_import_waiting)
            else:
                self._action_modal.clear()
                self._action_modal.visible = False
                self.import_dialog.modal.visible = True
                self._modal_container.objects = [self._modal_helper, self.import_dialog.modal]
                self.import_dialog.open_browser_upload()
                if self.template is not None and hasattr(self.template, "open_modal"):
                    self.template.open_modal()
        except DialogError as e:
            logger.exception("Dialog error during folder selection")
            self.notify_error(f"Failed to open folder: {e}")
        except Exception as e:
            logger.exception("Error triggering folder import")
            self.notify_error(f"Error opening folder: {e}")

    def _on_sidebar_collapse_toggled(self, collapsed: bool) -> None:
        """Handle library panel collapse/expand and let resize observer update plots."""
        logger.info("Library panel collapsed: %s", collapsed)

    def _in_compare_mode(self) -> bool:
        switch = getattr(self, "mode_switch", None)
        return switch is not None and switch.value == "Compare"

    def _push_comparison_to_compare_view(self) -> None:
        """Compare follows the Library's Compare selection; while another mode is shown it is updated when Compare opens."""
        if not self._in_compare_mode():
            return
        self.compare_view.set_selected_experiments(self.sidebar.selected_comparison_experiment_ids)
        self.compare_view.set_selected_scans(self.sidebar.selected_comparison_scan_ids)
        self.compare_view.set_selected_xps(self.sidebar.selected_comparison_xps_ids)

    def _store_compare_selection(self) -> None:
        """Keep the Compare selection in the project (``app_meta``), so it survives a restart and a project switch (Phase 10e)."""
        if not self.catalog:
            return
        value = json.dumps(
            {
                "experiments": list(self.sidebar.compared_experiment_ids),
                "scans": list(self.sidebar.compared_scan_ids),
                "xps": list(self.sidebar.compared_xps_ids),
            }
        )
        if value == getattr(self, "_stored_compare_selection", None):
            return
        try:
            self.catalog.set_meta(COMPARE_SELECTION_META_KEY, value)
            self._stored_compare_selection = value
        except Exception:
            logger.exception("Could not store the Compare selection")

    def _load_compare_selection(self) -> bool:
        """Tick the project's stored Compare selection (deleted entries are dropped). False when the project has none stored."""
        raw = self.catalog.get_meta(COMPARE_SELECTION_META_KEY) if self.catalog else None
        self._stored_compare_selection = raw
        if not raw:
            self.sidebar.restore_comparison([], [])
            return False
        try:
            data = json.loads(raw)
            exps = [str(x) for x in data.get("experiments") or []]
            scans = [str(x) for x in data.get("scans") or []]
            xps = [str(x) for x in data.get("xps") or []]
        except (ValueError, AttributeError, TypeError):
            logger.warning("Stored Compare selection is not readable: %r", raw)
            self.sidebar.restore_comparison([], [])
            return False
        self.sidebar.restore_comparison(exps, scans, xps)
        return True

    def _on_xps_comparison_changed(self, ids: list[str]) -> None:
        """An XPS sample entry was ticked / unticked in the Library: Compare follows and the session keeps the ticks."""
        if self._in_compare_mode():
            self.compare_view.set_selected_xps(ids)
        self._store_compare_selection()
        self._save_current_session()

    def _on_scan_comparison_changed(self, ids: list[str]) -> None:
        """A sample-only XRD entry was ticked / unticked in the Library: Compare follows and the session keeps the ticks."""
        if self._in_compare_mode():
            self.compare_view.set_selected_scans(ids)
        self._save_current_session()

    def _dashboard_style_plots(self) -> list[PlotEntry]:
        """The panels of the dashboard shown that hold a figure (the Style panel's curve-colour list, Phase 8d F2)."""
        return [
            PlotEntry(pid, card.plot.style_label or pid, card.plot)
            for pid, card in self.dashboard_view.cards.items()
            if card.plot.object is not None
        ]

    def open_template_editor(self, template_id: str | None = None) -> None:
        """The Style panel's "Edit templates…": the template editor opens as a large overlay over the current view, on ``template_id``
        (the project default when None). ✕ or Esc closes it and the view under it is as it was (the Style panel opens again)."""
        if self.catalog is None:
            self.notify_warning("Open or create a project to edit style templates.")
            return
        self._style_panel_was_open = self.style_panel.drawer.is_open
        default_id = self.style.store.default_id() if self.style.store is not None else ft.DEFAULT_TEMPLATE_ID
        self.figures_view.show_template(template_id or default_id)
        self.figures_view.refresh()
        self.templates_overlay.open()

    def _template_editor_closed(self) -> None:
        """Back from the template editor: the Style panel (if it was open) shows the stored templates again."""
        self.style.reload()
        if getattr(self, "_style_panel_was_open", False) and self.style_panel.group is not None:
            self.style_panel.open()

    def _on_mode_switched(self, new_mode: str) -> None:
        """Handle switching between Experiment and Compare modes."""
        logger.info("Switched to mode: %s", new_mode)
        self.style_panel.set_group(new_mode.lower())
        self.templates_overlay.close()
        if new_mode != "Compare":
            self.compare_view.series_editor.drawer.close()  # it styles the Compare plot only
        self._leave_dashboard_mode(new_mode)
        if new_mode == "Compare" and self.compare_view._xrd.is_active():
            self.compare_view._xrd.on_type_changed()
        if new_mode == "Experiment":
            # the Compare selection is kept (Phase 10e): only its ticks are hidden; Compare shows it again when it comes back
            self.sidebar.set_checkboxes_visible(False)
            self.properties_sidebar.panel().visible = False
            self._show_in_canvas(self.experiment_view.panel())
            if not self.experiment_view.is_current():  # 2026-11-30: a view whose inputs did not change is shown as it is
                self.experiment_view.refresh()
        elif new_mode == "Compare":
            self.sidebar.set_checkboxes_visible(True)
            self.properties_sidebar.panel().visible = False
            self._show_in_canvas(self.compare_view.panel())
            self.compare_view.set_selected_scans(self.sidebar.selected_comparison_scan_ids)
            self.compare_view.set_selected_xps(self.sidebar.selected_comparison_xps_ids)
            # a changed selection is loaded once by set_selected_experiments; an unchanged one is redrawn only when its inputs changed
            changed = self.compare_view.set_selected_experiments(self.sidebar.selected_comparison_experiment_ids)
            if not changed and not self.compare_view.is_current():
                self.compare_view.refresh()
        elif new_mode == "Dashboard":
            # The panels carry their own experiments: the comparison checkboxes and the Properties panel are not used here,
            # and the library is collapsed to give the grid the width (it comes back when leaving the Dashboard).
            self.sidebar.set_checkboxes_visible(False)
            self.properties_sidebar.panel().visible = False
            if not self.sidebar.is_collapsed:
                self._library_collapsed_for_dashboard = True
                _safe_execute(lambda: self.sidebar.set_collapsed(True))
            self._end_edit_session()  # leaving for the Dashboard by the mode switch ends an edit
            self._show_in_canvas(self.dashboard_view.panel())
            self.dashboard_view.refresh()
        if self.style_panel.drawer.is_open:
            self.style_panel.refresh_plots()  # the view has drawn its plots now: the curve-colour list follows them
        self._save_current_session()
        # the new view is in place: the browser's render guard may drop the overlay once its plots have drawn (review 2026-11-14)
        _safe_execute(lambda: setattr(self.busy.bridge, "render_done", self.busy.bridge.render_done + 1))

    def _project_menu_items(self) -> list[Any]:
        """The Project ▾ menu: the project actions, then the project default potential scale (the current one is ticked)."""
        scale_items = [
            f"{'✓ ' if pscale.get_default() == k else ''}Potential scale: {SCALE_LABELS[k]}"
            for k in (SCALE_REFERENCE, SCALE_LI)
        ]
        clean = self.clean_plots.menu_item() if hasattr(self, "clean_plots") else None  # 1123f: next to New / Open project
        return [
            "New Project", "Open Project", *([clean] if clean else []), "Save Copy...", "Download .batdb", "Compact Project", "Show Log",
            "Composition dictionary…", None, *scale_items,
        ]  # fmt: skip

    def _legend_editing_changed(self, editing: bool) -> None:
        """A plot entered / left "✎ Edit legend" (1123h): Clean plots reads off while a legend is edited; the menu tick follows."""
        self.clean_plots.set_editing(editing)
        if hasattr(self, "_project_menu"):
            self._project_menu.items = self._project_menu_items()

    def _end_legend_edits(self) -> None:
        """Leave "✎ Edit legend" on every plot (Clean plots turned on: no edit control may show with it)."""
        for pane in app_style.panes_in_legend_edit():
            pane.legend_edit = False
        self.legend_mode.sync()

    def _clean_plots_changed(self) -> None:
        """The Clean plots preference changed (menu, top-bar toggle or Ctrl+Shift+L): tick the menu item and remember it."""
        if hasattr(self, "_project_menu"):
            self._project_menu.items = self._project_menu_items()
        self._save_current_session()

    def _set_project_scale(self, mode: str) -> None:
        """The project default potential scale (Project ▾ menu): stored in the project, applied to every plot that does not override
        it and to the open view, which is drawn again."""
        if mode == pscale.get_default():
            return
        pscale.set_default(mode)
        if self.catalog is not None:
            self.catalog.set_meta(pscale.META_KEY, mode)
        self._project_menu.items = self._project_menu_items()

        def _redraw() -> None:
            mode = self.mode_switch.value
            if mode == "Experiment":
                self.experiment_view.refresh()
            elif mode == "Compare":
                self.compare_view.refresh()
            elif mode == "Dashboard":
                self.dashboard_view.refresh()

        if self.busy.is_busy:
            _redraw()
        else:
            run_busy(_redraw, label="Changing the potential scale…")

    def _show_in_canvas(self, view_panel: Any) -> None:
        """The edit banner (hidden unless a panel is being edited) above the view of the current mode."""
        self._canvas_container.objects = [self._edit_banner, view_panel]

    # ------------------------------------------------------------------------------------------ dashboards (Phase 10)

    def _open_add_to_dashboard(self, factory: Any) -> None:
        """The ☆ of a plot card: show the "Add to dashboard" dialog for the plot ``factory`` captures."""
        if not self.catalog:
            self.notify_info("Open a project first.")
            return
        if self.busy.is_busy:
            return
        content = self._add_dialog.open_for(factory)
        self._action_modal.clear()
        self._action_modal.extend([content])
        self._open_action_modal()

    def _open_export(self, request: Any) -> None:
        """The ⤓ of a plot: the Export dialog (SVG, PDF, PNG, TIFF, picture, source data) for the plot ``request`` names (Phase 8d F3)."""
        if self.busy.is_busy:
            return
        content = self._export_dialog.open_for(request)
        self._action_modal.clear()
        self._action_modal.extend([content])
        self._open_action_modal()

    def _export_templates(self) -> dict[str, Any]:
        """``{label: template}`` the Export dialog offers: the plots' current look first, then the project's templates."""
        out: dict[str, Any] = {}
        current = self._export_active_template()
        out[f"Current look ({current.name})"] = current
        store = self.style.store
        if store is not None:
            default_id = store.default_id()
            for t in store.all_templates():
                out[("★ " if t.id == default_id else "") + t.name] = t
        return out

    def _export_save_template(self, name: str, template: Any) -> Any:
        """The Export dialog's "Save as template" (2026-11-20): a new project template from the adjusted look; the Style panel lists it."""
        store = self.style.store
        if store is None:
            raise RuntimeError("Open a project first: templates are stored in the project.")
        saved = store.create(name, base=template)
        try:
            self.style_panel.sync()  # the Style panel's template list shows the new one
        except Exception:  # the template is saved; a stale list is only cosmetic (logged)
            logger.exception("Style panel could not be refreshed after saving a template from the Export dialog")
        return saved

    def _export_active_template(self) -> Any:
        """The template the app's plots are drawn with now: the Style panel's template, palette and font step."""
        from dataclasses import replace as _replace

        return _replace(self.style.working_template, sizes=self.style.style().sizes)

    def _dashboards_with_recipe(self, spec: Any) -> list[str]:
        """Names of the dashboards that already hold a panel plotting what ``spec`` plots (for the ★)."""
        if not self.catalog:
            return []
        store = DashboardStore(self.catalog)
        return sorted({dash.name for dash, _panel in store.find_panels_with_recipe(spec)})

    def _on_dashboards_changed(self) -> None:
        """A dashboard or panel changed: refresh the stars of the plot cards."""
        self.experiment_view.refresh_stars()
        self.compare_view.refresh_stars()

    def _open_dashboard_from_dialog(self, dashboard_id: str) -> None:
        self._close_action_modal()
        self.dashboard_view.active_id = dashboard_id
        self.mode_switch.value = "Dashboard"

    # Edit -> Update panel round trip -----------------------------------------------------------------------------------

    def _begin_edit_panel(self, panel_id: str) -> None:
        """Dashboard panel "Edit": open Experiment (when it can show the plot exactly) or Compare One plot with its spec."""
        if not self.catalog or self.busy.is_busy:
            return
        store = DashboardStore(self.catalog)
        record = store.get_panel(panel_id)
        if record is None:
            self.notify_error("This panel no longer exists.")
            return
        parsed = record.load_spec()
        if parsed.spec is None:
            self.notify_error(
                "This panel cannot be edited: "
                + (parsed.issues[0].message if parsed.issues else "its recipe is unreadable.")
            )
            return
        spec = parsed.spec
        if spec.kind in ps.XRD_KINDS:
            self._begin_edit_xrd_panel(record, spec, store)
            return
        if spec.kind in ps.XPS_KINDS:
            self._begin_edit_xps_panel(record, spec, store)
            return
        if spec.kind not in ps.CYCLING_KINDS and spec.kind not in ps.RATE_KINDS:
            self.notify_info("Editing is available for the cycling plots; the other kinds follow in a later step.")
            return
        if spec.kind in ps.RATE_KINDS and len(spec.experiments) != 1:
            self.notify_info("A Rate capability panel of several experiments cannot be edited yet (there is no Compare view of it).")
            return
        present = [e.id for e in spec.experiments if self.catalog.get_experiment(e.id)]
        if not present:
            self.notify_error("The experiments of this panel no longer exist.")
            return
        spec = replace(spec, experiments=tuple(e for e in spec.experiments if e.id in present))
        problem = spec_capture.experiment_edit_problem(spec)
        target = "Experiment" if problem is None else "Compare"
        dashboard = store.get_dashboard(record.dashboard_id)
        session = _EditSession(
            panel_id,
            record.dashboard_id,
            dashboard.name if dashboard else "",
            record.title or panel_render.auto_title(spec, self.catalog),
            spec.kind,
            target,
        )

        def _do_edit() -> None:
            self._edit_session = session
            session.look_before = app_style.view_look(session.target.lower(), session.kind)
            notes: list[str] = []
            self.dqdv_settings.begin_session()  # the panel's step / window / order show in the views but never replace the project's
            if spec.kind == "dqdv":
                a = spec.analysis
                mine = (a.get("delta_v_mV"), a.get("smoothing_window_mV"), a.get("savgol_order"))
                if self.dqdv_settings.differs_from_project(*mine):
                    d, w, o = self.dqdv_settings.project_values
                    notes.append(
                        f"This panel uses ΔV {mine[0]:g} mV, window {mine[1]:g} mV, order {mine[2]}; the project's are ΔV {d:g} mV, "
                        f"window {w:g} mV, order {o}. Changes made here apply to this panel only."
                    )
            if target == "Experiment":
                eid = present[0]
                self.sidebar.set_active_experiment(eid)
                self.editor.set_selection(eid, "experiment")
                self.properties_sidebar.set_active_experiment(eid)
                self.experiment_view.set_active_experiment(eid, refresh=False)
                self.experiment_view.apply_plot_spec(spec)
            else:
                self._stash_compare_selection()
                self.sidebar.set_comparison(present)
                notes += self.compare_view.apply_plot_spec(spec)
            self._show_edit_banner(session, problem, notes)
            if self.mode_switch.value == target:
                self._on_mode_switched(target)
            else:
                self.mode_switch.value = (
                    target  # inside this busy task: the switch runs at once, rendering the loaded state
                )
            if target == "Experiment":
                # the plot opens in the expanded view of its card (side panel with its own controls), not on the cards page
                self.experiment_view.expand_plot_for_edit(_CARD_OF_KIND[spec.kind])

        run_busy(_do_edit, label="Opening the plot to edit…")

    def _begin_edit_xps_panel(self, record: Any, spec: Any, store: Any) -> None:
        """Edit an XPS panel (Phase 14f): Compare shows its samples, region and settings; Update panel stores the new recipe."""
        from kabal.storage.xps import XpsStore

        xs = XpsStore(self.catalog)
        present = [e for e in spec.experiments if xs.get(e.id) is not None]
        if not present:
            self.notify_error("The XPS samples of this panel no longer exist.")
            return
        spec = replace(spec, experiments=tuple(present))
        dashboard = store.get_dashboard(record.dashboard_id)
        session = _EditSession(
            record.panel_id, record.dashboard_id, dashboard.name if dashboard else "",
            record.title or panel_render.auto_title(spec, self.catalog), spec.kind, "Compare",
        )  # fmt: skip

        def _do_edit() -> None:
            self._edit_session = session
            session.look_before = app_style.view_look("compare", session.kind)
            notes = self.compare_view.apply_plot_spec(spec)
            self._show_edit_banner(session, None, notes)
            if self.mode_switch.value == "Compare":
                self._on_mode_switched("Compare")
            else:
                self.mode_switch.value = "Compare"

        run_busy(_do_edit, label="Opening the plot to edit…")

    def _begin_edit_xrd_panel(self, record: Any, spec: Any, store: Any) -> None:
        """Edit an XRD panel: a pattern opens the XRD workspace of its experiment / sample, the series kinds open Compare."""
        from kabal.storage.xrd import XrdStore

        xs = XrdStore(self.catalog)
        present = [e for e in spec.experiments if xs.get_scan(e.id) is not None]
        if not present:
            self.notify_error("The scans of this panel no longer exist.")
            return
        spec = replace(spec, experiments=tuple(present))
        target = "Experiment" if spec.kind == "xrd_pattern" else "Compare"
        dashboard = store.get_dashboard(record.dashboard_id)
        session = _EditSession(
            record.panel_id,
            record.dashboard_id,
            dashboard.name if dashboard else "",
            record.title or panel_render.auto_title(spec, self.catalog),
            spec.kind,
            target,
        )

        def _do_edit() -> None:
            self._edit_session = session
            session.look_before = app_style.view_look(session.target.lower(), session.kind)
            notes: list[str] = []
            if target == "Experiment":
                scan = xs.require_scan(present[0].id)
                if scan.experiment_id:
                    eid = scan.experiment_id
                    self.sidebar.set_active_experiment(eid)
                    self.editor.set_selection(eid, "experiment")
                    self.properties_sidebar.set_active_experiment(eid)
                    self.experiment_view.set_active_experiment(eid, refresh=False)
                else:
                    self.sidebar.set_active_xrd_scan(scan.scan_id)
                    self.experiment_view.active_experiment_id = None
                    self.experiment_view.active_sample_scan_id = scan.scan_id
            else:
                scans = [xs.require_scan(e.id) for e in present]
                exps = [s.experiment_id for s in scans if s.experiment_id]
                self._stash_compare_selection()
                self.sidebar.set_scan_comparison(
                    [s.scan_id for s in scans if not s.experiment_id]
                )  # sample-only entries of the panel
                self.sidebar.set_comparison(list(dict.fromkeys(exps)))
                notes += self.compare_view.apply_plot_spec(spec)
            self._show_edit_banner(session, None, notes)
            if self.mode_switch.value == target:
                self._on_mode_switched(target)
            else:
                self.mode_switch.value = target
            if target == "Experiment":
                self.experiment_view.edit_xrd_pattern(spec)

        run_busy(_do_edit, label="Opening the plot to edit…")

    def _show_edit_banner(self, session: _EditSession, problem: str | None, notes: list[str]) -> None:
        """Tell the user a panel is being edited: the Update panel / Cancel box in the side panel of the view that opened it.

        Experiment and Compare show the same box in the same place (it is part of their shared side panel); the app's top
        banner stays hidden, its text is kept for the record.
        """
        reason = ""
        if problem is not None:
            reason = f"<div class='kabal-edit-note' style='font-size:12px; color:#475569;'>Opened in Compare: {html.escape(problem)}.</div>"
        notes_html = "".join(
            f"<div class='kabal-edit-note' style='font-size:12px; color:#92400e;'>{html.escape(n)}</div>" for n in notes
        )
        head = (
            f"<div class='kabal-edit-banner-text' style='font-size:13px; color:#1c1d1f;'>Editing panel <b>“{html.escape(session.title)}”</b> "
            f"of <b>“{html.escape(session.dashboard_name)}”</b>. Change the plot, then press <b>Update panel</b>.</div>"
        )
        self._edit_banner_text.object = head + reason + notes_html
        self._edit_banner.visible = False
        view = self.experiment_view if session.target == "Experiment" else self.compare_view
        view.show_edit_box(head + reason + notes_html)

    def _stash_compare_selection(self) -> None:
        """Editing a Compare panel ticks the panel's experiments: keep the user's own selection to give it back afterwards."""
        if getattr(self, "_compare_selection_before_edit", None) is None:
            self._compare_selection_before_edit = (
                list(self.sidebar.compared_experiment_ids),
                list(self.sidebar.compared_scan_ids),
            )

    def _end_edit_session(self) -> None:
        stashed = getattr(self, "_compare_selection_before_edit", None)
        if stashed is not None:
            self._compare_selection_before_edit = None
            self.sidebar.restore_comparison(*stashed)
            self._update_comparison_bar()
            self._push_comparison_to_compare_view()
            self._store_compare_selection()
        was_editing = self._edit_session is not None
        ended = self._edit_session
        self._edit_session = None
        if ended is not None:  # the view shows its own manual colours again (Update panel already stored the panel's)
            app_style.set_view_look(ended.target.lower(), ended.kind, ended.look_before or app_style.PlotLook())
        self._edit_banner.visible = False
        if was_editing:
            self.dqdv_settings.end_session()  # the project's dQ/dV values come back
            self.experiment_view.show_edit_box(None)
            self.compare_view.show_edit_box(None)
            if self.experiment_view.expanded_plot_key is not None:
                self.experiment_view.collapse_expanded_quiet()  # the expanded view opened for the edit ends with it

    def _update_edited_panel(self) -> None:
        """Write the plot as it is now back into the panel being edited, then show the dashboard."""
        session = self._edit_session
        if session is None or not self.catalog or self.busy.is_busy:
            return
        view = self.experiment_view if self.mode_switch.value == "Experiment" else self.compare_view
        try:
            spec = view.to_plot_spec(session.kind)
            DashboardStore(self.catalog).update_panel(session.panel_id, spec=spec)
        except (spec_capture.SpecCaptureError, DashboardError) as exc:
            self.notify_error(str(exc))
            return
        self._end_edit_session()
        self.dashboard_view.active_id = session.dashboard_id
        self.notify_info("Panel updated.")
        self.mode_switch.value = "Dashboard"
        self._on_dashboards_changed()

    def _cancel_edit_panel(self) -> None:
        if self._edit_session is None or self.busy.is_busy:
            return
        dashboard_id = self._edit_session.dashboard_id
        self._end_edit_session()
        self.dashboard_view.active_id = dashboard_id
        self.mode_switch.value = "Dashboard"

    def _leave_dashboard_mode(self, new_mode: str) -> None:
        """Give the library back its width when the Dashboard collapsed it."""
        if new_mode != "Dashboard" and getattr(self, "_library_collapsed_for_dashboard", False):
            self._library_collapsed_for_dashboard = False
            if self.sidebar.is_collapsed:
                _safe_execute(lambda: self.sidebar.set_collapsed(False))

    # ------------------------------------------------------------------------------------------------ XRD (Phase 11)

    def _xrd_notify(self, level: str, message: str) -> None:
        {
            "info": self.notify_info,
            "warning": self.notify_warning,
            "error": self.notify_error,
            "success": self.notify_success,
        }.get(level, self.notify_info)(message)

    def _xrd_references_changed(self, origin: str) -> None:
        """The reference library (CIFs, peak lists) changed in the Experiment XRD tab or in Compare: the other one lists it again."""
        try:
            if origin != "experiment" and self.experiment_view._xrd.built:  # an unbuilt card loads the references when it is built
                self.experiment_view._xrd.scan_view._load_references()
            if origin != "compare":
                self.compare_view._xrd.reload_references()
        except Exception:
            logger.exception("Could not refresh the reference phases")

    def _xrd_library_changed(self) -> None:
        """A scan was edited: its row in the Library follows."""
        self.sidebar.rebuild_tree()

    def _on_xrd_scan_deleted(self, scan_id: str) -> None:
        if self.sidebar.active_xrd_scan_id == scan_id:
            self.sidebar.active_xrd_scan_id = ""
        self.sidebar.rebuild_tree()
        self._save_current_session()

    def _open_xps(self, acq_id: str) -> None:
        """An XPS sample entry of the Library was clicked: show its XPS card in the Experiment area (Phase 14a). The id of a file that
        joined another sample entry opens that entry."""
        if self.catalog:
            from kabal.storage.xps import XpsStore

            acq = XpsStore(self.catalog).get(acq_id)
            if acq is not None:
                acq_id = acq.entry_id
        self.sidebar.active_experiment_id = ""
        self.sidebar.active_xrd_scan_id = ""
        self.sidebar.set_active_xps(acq_id)
        self.experiment_view.show_sample_xps(acq_id)
        if self.mode_switch.value != "Experiment":
            self.mode_switch.value = "Experiment"
        else:
            self._save_current_session()

    def _open_first_xps(self, acq_ids: list[str]) -> None:
        """After an import with XPS files only: show the first acquisition stored (its experiment, or the sample entry)."""
        if not acq_ids or not self.catalog:
            return
        from kabal.storage.xps import XpsStore

        store = XpsStore(self.catalog)
        acq = store.get(acq_ids[0])
        if acq is None:
            return
        acq = store.get(acq.entry_id) or acq  # a file that joined a sample: its entry
        if acq.experiment_id:
            self.sidebar.set_active_experiment(acq.experiment_id)
            self.experiment_view.set_active_experiment(acq.experiment_id)
            if self.mode_switch.value != "Experiment":
                self.mode_switch.value = "Experiment"
        else:
            self._open_xps(acq.acq_id)

    def _open_xrd_scan(self, scan_id: str) -> None:
        """A sample-only entry of the Library was clicked: show its XRD card in the Experiment area."""
        self.sidebar.active_experiment_id = ""
        self.sidebar.active_xps_id = ""
        self.sidebar.set_active_xrd_scan(scan_id)
        self.experiment_view.show_sample_scan(scan_id)
        if self.mode_switch.value != "Experiment":
            self.mode_switch.value = "Experiment"
        else:
            self._save_current_session()

    def _open_first_xrd_scan(self, scan_ids: list[str]) -> None:
        """After an import: show the first XRD scan stored (its experiment's card, or the sample-only entry)."""
        if not scan_ids or not self.catalog:
            return
        from kabal.storage.xrd import XrdStore

        scan = XrdStore(self.catalog).get_scan(scan_ids[0])
        if scan is None:
            return
        if scan.experiment_id:
            self.sidebar.set_active_experiment(scan.experiment_id)
            self.experiment_view.set_active_experiment(scan.experiment_id)
            if self.mode_switch.value != "Experiment":
                self.mode_switch.value = "Experiment"
        else:
            self._open_xrd_scan(scan.scan_id)

    def _save_current_session(self) -> None:
        """Persist current UI session state."""
        try:
            db_path_str = (
                str(self.active_project_path)
                if self.active_project_path and self.active_project_path.exists()
                else None
            )
            mode_val = getattr(getattr(self, "mode_switch", None), "value", "Experiment")
            state = {
                "last_project_path": db_path_str,
                "active_experiment_id": self.sidebar.active_experiment_id or None,
                "compared_experiment_ids": list(self.sidebar.compared_experiment_ids),
                "compared_scan_ids": list(self.sidebar.compared_scan_ids),
                "compared_xps_ids": list(self.sidebar.compared_xps_ids),
                "active_xrd_scan_id": self.experiment_view.active_sample_scan_id,
                "active_xps_id": self.experiment_view.active_sample_xps_id,
                "mode": str(mode_val).lower(),
                CLEAN_PLOTS_KEY: bool(self.clean_plots.on) if hasattr(self, "clean_plots") else False,  # 1123f
                "view_settings": {
                    "cycle_mode": getattr(self.experiment_view, "cycle_mode", "All"),
                    "current_single_cycle": getattr(self.experiment_view, "current_single_cycle", 1),
                    "pick_cycle_spec": getattr(self.experiment_view, "pick_cycle_spec", ""),
                    "direction_mode": getattr(self.experiment_view, "direction_mode", "Both"),
                    "capacity_mode": getattr(self.experiment_view, "capacity_mode", "nominal"),
                    # round 1123c: "Same for both" | "Separate" and the Charge / Discharge picks of the profile and dQ/dV
                    "branches": {
                        "mode": getattr(self.experiment_view, "branch_mode", "same"),
                        "charge": getattr(self.experiment_view, "branch_charge", ""),
                        "discharge": getattr(self.experiment_view, "branch_discharge", ""),
                    },
                },
            }
            save_session_state(state)
        except Exception as e:  # noqa: BLE001
            logger.debug("Could not save session state: %s", e)
        self._store_compare_selection()

    def _restore_session_state(self, state: dict[str, Any]) -> None:
        """Restore UI session state from persisted state."""
        try:
            # 1. Restore active experiment
            act_id = state.get("active_experiment_id")
            if act_id and self.catalog:
                all_exps = self.catalog.search_experiments()
                if any(e.get("experiment_id") == act_id for e in all_exps):
                    self.sidebar.set_active_experiment(act_id)
                    self._on_item_inspected(act_id, "experiment")

            # 2. Restore view settings
            if "view_settings" in state and isinstance(state["view_settings"], dict):
                self.experiment_view.restore_view_settings(state["view_settings"])

            # 2b. A sample-only XRD entry that was open (sessions saved with the removed XRD mode open Experiment)
            sample_id = state.get("active_xrd_scan_id")
            if sample_id and self.catalog:
                from kabal.storage.xrd import XrdStore

                scan = XrdStore(self.catalog).get_scan(sample_id)
                if scan is not None and not scan.experiment_id and not act_id:
                    self.sidebar.set_active_xrd_scan(sample_id)
                    self.experiment_view.show_sample_scan(sample_id)
            # 2c. An XPS sample entry that was open (Phase 14a)
            xps_id = state.get("active_xps_id")
            if xps_id and self.catalog and not act_id:
                from kabal.storage.xps import XpsStore

                acq = XpsStore(self.catalog).get(xps_id)
                if acq is not None and not acq.experiment_id:
                    self.sidebar.set_active_xps(xps_id)
                    self.experiment_view.show_sample_xps(xps_id)

            # 3. Restore mode and comparison
            mode = state.get("mode", "experiment")
            is_compare_mode = str(mode).lower() == "compare"
            is_dashboard_mode = str(mode).lower() == "dashboard"

            # The Compare selection comes back in every mode (Phase 10e). The project's own stored selection wins; a project that
            # has none yet (opened before 10e) takes the one of the last session. Deleted entries are dropped silently.
            if not getattr(self, "_compare_selection_from_project", False):
                self.sidebar.restore_comparison(
                    [str(x) for x in state.get("compared_experiment_ids") or []],
                    [str(x) for x in state.get("compared_scan_ids") or []],
                    [str(x) for x in state.get("compared_xps_ids") or []],
                )
            if is_compare_mode:
                self.sidebar.set_checkboxes_visible(True)
                self.mode_switch.value = "Compare"
            elif is_dashboard_mode:
                self.sidebar.set_checkboxes_visible(False)
                self.mode_switch.value = "Dashboard"
            else:
                self.sidebar.set_checkboxes_visible(False)
                self.mode_switch.value = "Experiment"
        except Exception as e:  # noqa: BLE001
            logger.warning("Could not restore session state: %s", e)

    def _open_edit_side_sheet(self, focus: str | None = None) -> None:
        """Open the Edit Experiment Info drawer over the page (the plots under it keep their size)."""
        logger.info("Opening Edit experiment info side sheet (focus=%s)", focus)
        if self.sidebar.active_experiment_id:
            self.editor.set_selection(self.sidebar.active_experiment_id, "experiment", focus=focus)
        self._side_sheet.open()

    def _close_edit_side_sheet(self) -> None:
        """Close the Edit Experiment Info drawer (✕, Esc and a click on the backdrop close it too)."""
        logger.info("Closing Edit experiment info side sheet")
        self._side_sheet.close()

    def _show_cycle_summary_modal(self, sum_df: pd.DataFrame, exp_name: str, notice: str | None = None) -> None:
        """Show full cycle summary table modal with CSV download."""
        import io

        close_btn = pn.widgets.Button(name="Close", button_type="default", width=90)
        close_btn.on_click(lambda _e: self._close_action_modal())

        if sum_df is None or sum_df.empty:
            empty_msg = pn.pane.Markdown(
                "*No cycle summary data available for this experiment.*",
                styles={"color": "#64748b", "padding": "20px"},
            )
            modal_items: list[Any] = [
                pn.pane.HTML(f"<h3 style='margin:0 0 10px 0; color:#1f3a5f;'>Cycle Summary — {exp_name}</h3>"),
            ]
            if notice:
                modal_items.append(
                    pn.pane.Alert(notice, alert_type="warning", styles={"margin": "0 0 12px 0", "font-weight": "600"})
                )
            modal_items.extend(
                [
                    empty_msg,
                    pn.Row(pn.Spacer(), close_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
                ]
            )
            self._action_modal.clear()
            self._action_modal.extend(modal_items)
            self._open_action_modal()
            return

        # Ensure unit correctness when fallback occurred
        if notice:
            sum_df = sum_df.rename(
                columns={c: c.replace("mAh/g", "mAh").replace("mAh/cm²", "mAh") for c in sum_df.columns}
            )

        csv_buf = io.BytesIO()
        sum_df.to_csv(csv_buf, index=False)
        csv_bytes = csv_buf.getvalue()

        clean_slug = exp_name.replace(" ", "_").replace("·", "_").replace("/", "_")
        dl_widget = pn.widgets.FileDownload(
            file=io.BytesIO(csv_bytes),
            filename=f"cycle_summary_{clean_slug}.csv",
            button_type="primary",
            label="Download CSV",
            width=140,
        )

        disp_df = sum_df.copy()
        for col in ["coulombic_efficiency_pct", "energy_efficiency_pct", "retention_pct"]:
            if col in disp_df.columns:
                disp_df[col] = disp_df[col].apply(lambda x: f"{x:.2f} %" if pd.notnull(x) else "—")

        # 4 significant figures for capacity values in display table
        for col in disp_df.columns:
            if "Q_" in col:
                disp_df[col] = disp_df[col].apply(
                    lambda x: (
                        format_sig_figs(x, 4)
                        if pd.notnull(x) and not (isinstance(x, str) and x == "NaN")
                        else ("—" if pd.isnull(x) else x)
                    )
                )

        tbl = pn.widgets.Tabulator(
            disp_df,
            pagination="local",
            page_size=15,
            height=380,
            theme="simple",
            sizing_mode="stretch_width",
            show_index=False,
            disabled=True,
            css_classes=["kabal-cycle-summary-table"],
        )

        modal_items = [
            pn.pane.HTML(f"<h3 style='margin:0 0 10px 0; color:#1f3a5f;'>Cycle Summary — {exp_name}</h3>"),
        ]
        if notice:
            modal_items.append(
                pn.pane.Alert(notice, alert_type="warning", styles={"margin": "0 0 12px 0", "font-weight": "600"})
            )
        modal_items.extend(
            [
                tbl,
                pn.Row(pn.Spacer(), dl_widget, close_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )

        self._action_modal.clear()
        self._action_modal.extend(modal_items)
        self._open_action_modal()

    def _on_comparison_changed_from_chips(self, new_eids: list[str]) -> None:
        """Handle chip removal or clear in CompareView."""

        def _do_update() -> None:
            logger.info("Comparison changed from chips: %s", new_eids)
            self.sidebar.set_comparison(new_eids)
            self._update_comparison_bar()
            self._save_current_session()

        if get_busy_controller().is_busy:
            _do_update()
        else:
            lbl = "Clearing comparison…" if not new_eids else "Updating comparison…"
            run_busy(_do_update, label=lbl)

    def _on_add_experiment_to_comparison(self, exp_id: str) -> None:
        """Add active experiment to comparison set, switch to Compare mode with exactly that experiment checked."""

        def _do_add() -> None:
            self.sidebar.set_comparison([exp_id])
            self.sidebar.set_checkboxes_visible(True)
            self.compare_view.set_selected_experiments([exp_id])
            self._update_comparison_bar()
            if self.mode_switch.value != "Compare":
                self.mode_switch.value = "Compare"
            else:
                self._on_mode_switched("Compare")
            self._save_current_session()
            exp = self.catalog.get_experiment(exp_id) if self.catalog else None
            lbl = format_experiment_row_label(exp) if exp else exp_id
            self.notify_success(f"Added {lbl} to comparison")

        run_busy(_do_add, label="Adding to comparison…")

    def _open_add_to_comparison_modal(self) -> None:
        """Show dialog to pick experiments to add to comparison."""
        if not self.catalog:
            self.notify_info("No experiments available to compare.")
            return
        all_exps = self.catalog.get_all_experiments()
        current_set = set(self.sidebar.selected_comparison_experiment_ids)
        available = [e for e in all_exps if e["experiment_id"] not in current_set]
        if not available:
            self.notify_info("All experiments in the library are already in the comparison.")
            return

        options = {format_experiment_row_label(e): e["experiment_id"] for e in available}
        picker = pn.widgets.CheckBoxGroup(
            name="Available experiments",
            options=options,
            value=[next(iter(options.values()))],
        )
        add_btn = pn.widgets.Button(name="Add Selected", button_type="primary", width=120)
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)

        def on_add(_e: Any) -> None:
            chosen = list(picker.value)
            self._close_action_modal()
            if not chosen:
                return

            def _apply() -> None:
                for eid in chosen:
                    self.sidebar.toggle_comparison(eid, True)
                    if eid in self.sidebar._checkbox_map:
                        self.sidebar._checkbox_map[eid].value = True
                self.compare_view.set_selected_experiments(self.sidebar.selected_comparison_experiment_ids)
                self._update_comparison_bar()
                self._save_current_session()

            run_busy(_apply, label="Adding experiments…")

        def on_cancel(_e: Any) -> None:
            self._close_action_modal()

        add_btn.on_click(on_add)
        cancel_btn.on_click(on_cancel)

        self._action_modal.clear()
        self._action_modal.extend(
            [
                pn.pane.Markdown("### Add Experiments to Comparison"),
                pn.pane.Markdown("Select experiments to compare:"),
                picker,
                pn.Row(pn.Spacer(), cancel_btn, add_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )
        self._open_action_modal()

    def _open_create_figure_dialog(self) -> None:
        """Open figure export notification or dialog."""
        self.notify_info("Create figure: Use Export controls in Properties or Create Figure studio (Phase 8d).")

    def _trigger_download_project(self) -> None:
        """Provide download modal for active project database."""
        if self.busy.is_busy:
            return
        logger.info("Download .batdb requested")
        if not self.active_project_path or not self.active_project_path.is_file():
            self.notify_warning("No active project database to download.")
            return

        dl_widget = pn.widgets.FileDownload(
            file=str(self.active_project_path.resolve()),
            filename=self.active_project_path.name,
            button_type="primary",
            label=f"Download {self.active_project_path.name}",
            sizing_mode="stretch_width",
        )
        close_btn = pn.widgets.Button(name="Close", button_type="default", width=100)
        close_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend(
            [
                pn.pane.Markdown(f"### Download Project: `{self.active_project_path.name}`"),
                pn.pane.Markdown("Click the button below to download your `.batdb` database file to your computer:"),
                dl_widget,
                pn.Row(pn.Spacer(), close_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )
        self._open_action_modal()

    def _trigger_unified_import(self) -> None:
        """Handle single Import button: dialog to select files or folder."""
        if self._notify_busy("Import data"):
            return
        logger.info("Import clicked")
        if not self.db:
            self.notify_warning("Please open or create a project first.")
            return

        if not can_use_native_dialogs():
            self._action_modal.clear()
            self._action_modal.visible = False
            self.import_dialog.modal.visible = True
            self._modal_container.objects = [self._modal_helper, self.import_dialog.modal]
            self.import_dialog.open_browser_upload()
            if self.template is not None and hasattr(self.template, "open_modal"):
                self.template.open_modal()
            return

        files_btn = pn.widgets.Button(name="Import Files...", button_type="primary", width=160)
        folder_btn = pn.widgets.Button(name="Import Folder...", button_type="default", width=160)
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)

        def on_files(_e: Any) -> None:
            self._trigger_import_files()

        def on_folder(_e: Any) -> None:
            self._trigger_import_folder()

        files_btn.on_click(on_files)
        folder_btn.on_click(on_folder)
        cancel_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend(
            [
                pn.pane.Markdown("### Import data"),
                pn.pane.Markdown(
                    "Choose whether to import individual files or an entire folder. Electrochemistry (.mpt, .mpr, .txt, .csv), XRD patterns "
                    "(.raw, .xy, .dat, .xye, .xrdml) and XPS (.spe) go in together: what a file is is decided by its content."
                ),
                pn.Row(files_btn, folder_btn, margin=(10, 0, 10, 0)),
                pn.Row(pn.Spacer(), cancel_btn, sizing_mode="stretch_width"),
            ]
        )
        self._open_action_modal()

    def _update_comparison_bar(self) -> None:
        """Update top comparison bar chips."""

        def _apply() -> None:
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
            compared_exps = [self.catalog.get_experiment(eid) for eid in compared if self.catalog.get_experiment(eid)]
            from kabal.core.linking import disambiguate_experiment_labels

            label_map = disambiguate_experiment_labels(compared_exps)

            for exp_id in compared:
                exp = self.catalog.get_experiment(exp_id) if self.catalog else None
                lbl = label_map.get(exp_id) or (format_experiment_row_label(exp) if exp else exp_id)
                chip_btn = pn.widgets.Button(
                    name=f"🔬 {lbl} ✕",
                    description=lbl,
                    button_type="default",
                    width=160,
                    styles={
                        "font-size": "0.8rem",
                        "border-radius": "12px",
                        "border": "1px solid #cbd5e1",
                        "overflow": "hidden",
                        "text-overflow": "ellipsis",
                        "white-space": "nowrap",
                    },
                )

                def make_remove_cb(target_eid: str):
                    def _h(_e: Any) -> None:
                        run_busy(
                            lambda: (self.sidebar.toggle_comparison(target_eid, False), self._update_comparison_bar()),
                            label="Removing from comparison…",
                        )

                    return _h

                chip_btn.on_click(make_remove_cb(exp_id))
                chips.append(chip_btn)

            clear_btn = pn.widgets.Button(
                name="Clear All",
                button_type="default",
                width=80,
                styles={"font-size": "0.8rem"},
            )
            clear_btn.on_click(
                lambda _e: run_busy(
                    lambda: (self.sidebar.clear_comparison(), self._update_comparison_bar()),
                    label="Clearing comparison…",
                )
            )
            chips.extend([pn.Spacer(), clear_btn])

            self._comparison_bar.extend(chips)

        _safe_execute(_apply)

    def _on_reprocess_requested(self, exp_id: str) -> None:
        """Reprocess merged cycling dataset for an experiment."""

        def _do_reprocess() -> None:
            try:
                if not self.catalog:
                    return
                self.catalog.rebuild_merged_cycling_dataset(exp_id)

                def _apply_ui() -> None:
                    self.sidebar.rebuild_tree()
                    self.editor.refresh()
                    self.properties_sidebar.build_ui()
                    self.experiment_view.refresh()
                    self.notify_success(f"Reprocessed experiment {exp_id} successfully.")

                _safe_execute(_apply_ui)
            except Exception as e:
                err_msg = str(e)
                logger.exception("Error reprocessing experiment %s", exp_id)
                _safe_execute(lambda: self.notify_error(f"Error reprocessing experiment: {err_msg}"))

        run_busy(_do_reprocess, label="Reprocessing experiment…")

    def _on_dataset_selection_changed(self, selected_ids: list[str]) -> None:
        """Evaluate requirements and update banners when plot selections change."""
        try:
            self._update_comparison_bar()
            if not self.catalog:
                return

            datasets: list[tuple[pd.DataFrame, DatasetMetadata]] = []
            for sid in selected_ids:
                meta = self.catalog.get_dataset_metadata(sid)
                df = self.catalog.get_timeseries(sid, apply_origin=False)
                if meta is not None:
                    datasets.append((df, meta))

            active_tab_type = self._get_active_tab_plot_type()
            self.banner.update_evaluation(active_tab_type, datasets)
            # Data, Profiles, dQ/dV and Efficiency tabs: built when they are shown (see _legacy_update)
            comp_eids = self.sidebar.selected_comparison_experiment_ids
            legacy_eids = comp_eids if comp_eids else ([self.editor.selected_id] if self.editor.selected_id else [])
            self._legacy_update(data_dataset_id=selected_ids[0] if selected_ids else None, compare_eids=legacy_eids)
            self._push_comparison_to_compare_view()
            self._save_current_session()
        except Exception as e:
            logger.exception("Error updating dataset selection")
            self.notify_error(f"Selection update error: {e}")

    def _on_item_inspected(self, item_id: str, item_type: str) -> None:
        """Focus selected item in the Metadata Editor and Properties panel."""
        try:
            self.editor.set_selection(item_id, item_type)
            if item_type == "experiment":
                if self.db and item_id:
                    self.db.set_meta("last_viewed_experiment_id", item_id)
                self.properties_sidebar.set_active_experiment(item_id)
                self.experiment_view.set_active_experiment(item_id)
                comp_eids = self.sidebar.selected_comparison_experiment_ids
                if not comp_eids:
                    self._legacy_update(compare_eids=[item_id])
                exp = self.catalog.get_experiment(item_id) if self.catalog else None
                if exp and exp.get("merged_dataset_id"):
                    self._legacy_update(data_dataset_id=exp["merged_dataset_id"])
                else:
                    members = self.catalog.get_experiment_members(item_id) if self.catalog else []
                    if members:
                        self._legacy_update(data_dataset_id=members[0]["dataset_id"])
                self._save_current_session()
            elif item_type == "dataset":
                self._legacy_update(data_dataset_id=item_id)
                self._save_current_session()
        except Exception as e:
            logger.exception("Error inspecting item %s", item_id)
            self.notify_error(f"Inspection error: {e}")

    def _on_library_edited(self, message: str) -> None:
        """The Library action bar changed batch / reference electrode / state of the checked items: refresh what shows them."""
        try:
            self._on_dataset_selection_changed(self.sidebar.selected_dataset_ids)
            self.experiment_view.refresh()
            xrd = getattr(self.experiment_view, "_xrd", None)
            sv = getattr(xrd, "scan_view", None) if xrd is not None else None
            if sv is not None and hasattr(sv, "reload_state"):  # an open scan's state chips and form show the new state
                sv.reload_state()
            self.compare_view.refresh()
            self.notify_success(message)
        except Exception:
            logger.exception("Error refreshing the views after a Library edit")
            self.notify_error("The change was saved, but the views could not be refreshed. See the log.")

    def _on_metadata_edited(self) -> None:
        """Handle updates from the Metadata Editor."""
        try:
            self.sidebar.rebuild_tree()
            self._on_dataset_selection_changed(self.sidebar.selected_dataset_ids)
            self.experiment_view.refresh()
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

    def _on_import_finished(self, import_res: Any, summary_msg: str | None = None) -> None:
        """Refresh sidebar tree and notify user with summary toast."""

        def _ui_update() -> None:
            try:
                self.sidebar.rebuild_tree()
                xrd_ids = list(getattr(self.import_dialog, "last_xrd_scan_ids", []) or [])
                if xrd_ids and not getattr(import_res, "imported_files", None):
                    self._open_first_xrd_scan(xrd_ids)
                xps_ids = list(getattr(self.import_dialog, "last_xps_ids", []) or [])
                if xps_ids and not xrd_ids and not getattr(import_res, "imported_files", None):
                    self._open_first_xps(xps_ids)
                if self.catalog and not self.editor.selected_id:
                    experiments = self.catalog.search_experiments()
                    if experiments:
                        first_exp_id = experiments[0]["experiment_id"]
                        self.editor.set_selection(first_exp_id, "experiment")
                        merged_id = experiments[0].get("merged_dataset_id")
                        if merged_id:
                            self.sidebar.selected_dataset_ids = [merged_id]
                            self._legacy_update(data_dataset_id=merged_id)

                if summary_msg:
                    if getattr(import_res, "failed_files", None):
                        err_details = "\n".join(f"{f}: {err}" for f, err in import_res.failed_files)
                        self.notify_error(f"{summary_msg} ({len(import_res.failed_files)} failed)\n{err_details}")
                    else:
                        self.notify_success(summary_msg)
                elif isinstance(import_res, ImportResult):
                    report = import_res.full_report()
                    if import_res.failed_files:
                        self.notify_error(report)
                    elif import_res.warnings:
                        self.notify_warning(report)
                    else:
                        self.notify_success(report)
                else:
                    self.notify_info("Import process complete.")
            except Exception as e:
                logger.exception("Error finishing import refresh")
                self.notify_error(f"Error updating after import: {e}")

        pn.state.execute(_ui_update)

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
            mode = getattr(self.efficiency_view, "capacity_mode", "nominal")
            is_ret = getattr(self.efficiency_view, "view_type", "capacity_ce") == "retention"
            if is_ret:
                if mode == "specific":
                    return "retention_specific"
                elif mode == "areal":
                    return "retention_areal"
                return "retention_nominal"
            else:
                if mode == "specific":
                    return "efficiency_specific"
                elif mode == "areal":
                    return "efficiency_areal"
                return "efficiency_nominal"
        return "nominal_profile"

    def _build_tabs(self) -> None:
        """Build main analysis tabs with Metadata tab as the first tab."""
        metadata_content = self.editor.panel()
        profiles_content = self.profiles_view.panel()
        dqdv_content = self.dqdv_view.panel()
        efficiency_content = self.efficiency_view.panel()
        self._data_raw_table_pane = pn.Column(
            pn.pane.Markdown(
                "### Raw Data Table Preview\n*Select a dataset from the catalog sidebar to view raw data and cycle summary.*"
            ),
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

            if current_tab in ("Profiles", "dQ/dV", "Efficiency"):
                comp_eids = self.sidebar.selected_comparison_experiment_ids
                if not comp_eids and self.editor.selected_id:
                    comp_eids = [self.editor.selected_id]
                if current_tab == "Profiles":
                    self.profiles_view.set_comparison_experiments(comp_eids)
                elif current_tab == "dQ/dV":
                    self.dqdv_view.set_comparison_experiments(comp_eids)
                elif current_tab == "Efficiency":
                    self.efficiency_view.set_comparison_experiments(comp_eids)
            self._flush_legacy()

        self.main_tabs.param.watch(on_tab_switch, "active")

    # ------------------------------------------------------------------ legacy analysis tabs (Phase 9d.1)

    def _legacy_tabs_shown(self) -> bool:
        """True when the legacy tabs (Metadata, Profiles, dQ/dV, Efficiency, Data) are part of the canvas.

        The canvas shows the Experiment or the Compare view; the legacy tabs are built but not placed in it, so
        rebuilding their figures and tables on every open or tick was wasted work (about a quarter of an open).
        """
        canvas = getattr(self, "_canvas_container", None)
        return canvas is not None and any(o is self.main_tabs for o in canvas.objects)

    def _legacy_update(self, data_dataset_id: Any = _UNSET, compare_eids: list[str] | None = None) -> None:
        """Update the Data tab and the legacy views now when shown, else remember the latest request until a tab is shown."""
        if data_dataset_id is not _UNSET:
            self._legacy_pending_data = data_dataset_id
            self._legacy_has_data = True
        if compare_eids is not None:
            self._legacy_pending_eids = list(compare_eids)
        if self._legacy_tabs_shown():
            self._flush_legacy()

    def _flush_legacy(self) -> None:
        """Apply the pending Data tab / legacy view updates (called when a legacy tab is shown, and by tests)."""
        eids = getattr(self, "_legacy_pending_eids", None)
        if eids is not None:
            self._legacy_pending_eids = None
            self.profiles_view.set_comparison_experiments(eids)
            self.dqdv_view.set_comparison_experiments(eids)
            self.efficiency_view.set_comparison_experiments(eids)
        if getattr(self, "_legacy_has_data", False):
            self._legacy_has_data = False
            ds, self._legacy_pending_data = getattr(self, "_legacy_pending_data", None), None
            self._update_data_tab(ds)

    def _update_data_tab(self, dataset_id: str | None) -> None:
        """Render raw data preview and cycle summary table in Data tab."""
        if not hasattr(self, "_data_raw_table_pane") or not hasattr(self, "_data_summary_pane"):
            return
        try:
            self._data_raw_table_pane.clear()
            self._data_summary_pane.clear()
            if not dataset_id or not self.catalog:
                self._data_raw_table_pane.append(
                    pn.pane.Markdown(
                        "### Raw Data Table Preview\n*Select a dataset from the catalog sidebar to view raw data and cycle summary.*"
                    )
                )
                return

            meta = self.catalog.get_dataset_metadata(dataset_id)
            df = self.catalog.get_timeseries(dataset_id, apply_origin=False)
            if df.empty:
                self._data_raw_table_pane.append(
                    pn.pane.Markdown(
                        f"### Raw Data Table: `{meta.name if meta else dataset_id}`\n*(0 timeseries rows)*"
                    )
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

            if "cycle" in df.columns:
                first_hc = meta.first_half_cycle if meta else None
                act_mass = None
                area = None
                if self.catalog:
                    exp = self.catalog.get_experiment_for_dataset(dataset_id)
                    if exp:
                        act_mass = exp.get("active_mass_g")
                        area = exp.get("area_cm2")

                sum_df, _rows = compute_cycle_summary_cached(
                    df,
                    first_half_cycle=first_hc,
                    capacity_mode="nominal",
                    active_mass_g=act_mass,
                    area_cm2=area,
                )
                if not sum_df.empty:
                    summary_card = pn.Card(
                        pn.pane.DataFrame(sum_df, sizing_mode="stretch_width", styles={"overflow-x": "auto"}),
                        title=f"Cycle / Half-Cycle Summary ({len(sum_df)} cycles)",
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
        self._modal_container.objects = [self._modal_helper, self._action_modal]
        if self.template is not None and hasattr(self.template, "open_modal"):
            self.template.open_modal()

    def _show_composition_dictionary(self) -> None:
        """Project ▾ Composition dictionary…: the abbreviations and learned terms the file-name parser recognises (one per line, editable)."""
        if self.catalog is None:
            self.notify_error("Open or create a project first.")
            return
        terms = self.catalog.composition_terms()
        self.composition_terms_input = pn.widgets.TextAreaInput(
            name="Known terms (one per line)", value="\n".join(terms), height=220, width=360, css_classes=["kabal-composition-terms"],
        )
        note = pn.pane.HTML(
            "<div style='font-size:12px; color:#5b5e64; max-width:360px;'>Chemical formulas (V2S3, Li2S, Li6PS5Cl ...) are recognised from the element "
            "symbols; this list adds abbreviations such as LFP or LPSCl. A composition you confirm or type teaches the parts it does not know yet.</div>",
            margin=(0, 0, 8, 0),
        )
        # Phase 12b: theoretical capacity per composition (1C = this capacity × active mass); 12d: the molar-ratio helper (reference only)
        caps = self.catalog.composition_capacities()
        self.composition_capacities_input = pn.widgets.TextAreaInput(
            name="Theoretical capacities (composition = mAh/g | per gram of | source, one per line)",
            value=format_capacity_table(caps), placeholder="V2S3 only = 750.63 | CAM | group spreadsheet", height=140, width=360,
            css_classes=["kabal-composition-capacities"],
        )  # fmt: skip
        cap_note = pn.pane.HTML(
            "<div style='font-size:12px; color:#5b5e64; max-width:360px;'>1C of an experiment = the theoretical capacity of its composition × its "
            "active mass (per gram of CAM: the active mixture without solid electrolyte or additives), unless the experiment has its own "
            "value. C-rates and utilization read the same value. The battery capacity stored in an EC-Lab file is never used, and a formula "
            "helper only shows reference values: it never changes these lines.</div>",
            margin=(0, 0, 8, 0),
        )
        from kabal.ui.molar_helper import MolarHelper

        self._molar_helper = MolarHelper(self.catalog.composition_capacities)  # reference values only: it never writes the dictionary
        save_btn = pn.widgets.Button(name="Save", button_type="primary", width=90, css_classes=["kabal-composition-terms-save"])
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=90)

        def _save(_e: Any) -> None:
            entries, bad = parse_capacity_table(self.composition_capacities_input.value)
            if bad:
                self.notify_error("Not saved. Write one 'composition = mAh/g | CAM | source' per line; these lines are not: " + "; ".join(bad))
                return
            stored = self.catalog.set_composition_terms(self.composition_terms_input.value.splitlines())
            stored_caps = self.catalog.set_composition_capacities(entries)
            self._close_action_modal()
            self.notify_success(f"Composition dictionary saved ({len(stored)} terms, {len(stored_caps)} capacities).")
            if self.experiment_view.active_experiment_id:
                run_busy(lambda: self.experiment_view.refresh(), label="Updating C-rates…")

        save_btn.on_click(_save)
        cancel_btn.on_click(lambda _e: self._close_action_modal())
        self._action_modal.clear()
        self._action_modal.extend([
            pn.pane.HTML("<h3 style='margin:0 0 8px 0;'>Composition dictionary</h3>", margin=0), note, self.composition_terms_input,
            cap_note, self.composition_capacities_input, self._molar_helper.panel(),
            pn.Row(cancel_btn, save_btn, margin=(8, 0, 0, 0), styles={"gap": "8px", "justify-content": "flex-end"}),
        ])  # fmt: skip
        self._open_action_modal()

    def _close_action_modal(self) -> None:
        """Dismiss the action dialog modal."""
        self._action_modal.clear()
        self._action_modal.visible = False
        self._modal_container.objects = [self._modal_helper]
        if self.template is not None and hasattr(self.template, "close_modal"):
            self.template.close_modal()

    def _show_delete_dialog(self, title: str, body_html: str, do_delete: Callable[[], str], busy_label: str, label: str) -> None:
        """The one delete confirmation (Phase 10f): what goes, "cannot be undone", raw files on disk are kept, typed "yes".

        ``do_delete`` runs in a busy task and returns the success message; an error is shown and logged, never swallowed."""

        def _go() -> None:
            def _run() -> None:
                try:
                    message = do_delete()
                except Exception as e:
                    logger.exception("Delete failed: %s", title)
                    self.notify_error(f"Could not delete: {e}")
                    return
                finally:
                    self._close_action_modal()
                self.notify_success(message)

            run_busy(_run, label=busy_label)

        dialog = delete_dialog.build_delete_dialog(title, body_html, _go, self._close_action_modal, delete_label=label)
        self._delete_dialog = dialog  # the tests type into it
        self._action_modal.clear()
        self._action_modal.append(dialog)
        self._open_action_modal()

    def _confirm_delete_experiment(self, experiment_id: str) -> None:
        """The trash icon of a Library row (or the editor's Delete): confirm, then delete the experiment."""
        self._confirm_delete_experiments([experiment_id])

    def _confirm_delete_experiments(self, experiment_ids: list[str]) -> None:
        """Confirm and delete one or more experiments (the trash icon, the editor, the Library selection bar's Delete)."""
        if not self.catalog:
            return
        ids = [e for e in dict.fromkeys(experiment_ids) if self.catalog.get_experiment(e)]
        if not ids:
            self.notify_warning("The experiment no longer exists.")
            self.sidebar.rebuild_tree()
            return
        summary = delete_dialog.summarize_experiments(self.catalog, ids)
        n = len(ids)
        title = f"Delete experiment “{summary.names[0]}”?" if n == 1 else f"Delete {n} experiments?"

        def _do() -> str:
            for eid in ids:
                self.catalog.delete_experiment(eid, confirm=True)
            self._after_experiments_deleted(ids)
            return f"Deleted experiment: {summary.names[0]}" if n == 1 else f"Deleted {n} experiments."

        self._show_delete_dialog(
            title,
            delete_dialog.summary_html(summary),
            _do,
            "Deleting experiment…" if n == 1 else f"Deleting {n} experiments…",
            "Delete experiment" if n == 1 else f"Delete {n} experiments",
        )

    def _confirm_delete_items(self, experiment_ids: list[str], scan_ids: list[str], xps_ids: list[str]) -> None:
        """The Library selection bar's Delete (2026-11-20): experiments, sample-only XRD scans and XPS sample entries, in one dialog that
        lists all of them. Without scans or XPS entries it is the experiments' dialog."""
        if not self.catalog:
            return
        from kabal.storage.xps import XpsStore
        from kabal.storage.xrd import XrdStore

        xrd, xps_store = XrdStore(self.catalog), XpsStore(self.catalog)
        scans = [s for s in (xrd.get_scan(i) for i in dict.fromkeys(scan_ids)) if s is not None]
        entries = [a for a in (xps_store.get(i) for i in dict.fromkeys(xps_ids)) if a is not None]
        if not scans and not entries:
            self._confirm_delete_experiments(experiment_ids)
            return
        exp_ids = [e for e in dict.fromkeys(experiment_ids) if self.catalog.get_experiment(e)]
        summary = delete_dialog.summarize_experiments(self.catalog, exp_ids) if exp_ids else None
        n_xps_files = sum(len(xps_store.members(a.acq_id)) if a.is_entry else 1 for a in entries)
        body = delete_dialog.items_html(
            summary, [s.name for s in scans], [a.name for a in entries], n_xps_files,
        )  # fmt: skip
        total = len(exp_ids) + len(scans) + len(entries)
        title = f"Delete {total} item{'s' if total != 1 else ''}?"

        def _do() -> str:
            for eid in exp_ids:
                self.catalog.delete_experiment(eid, confirm=True)
            for s in scans:
                xrd.delete_scan(s.scan_id)
            for a in entries:
                xps_store.delete_acquisition(a.acq_id)
            shown_gone = self.sidebar.active_xrd_scan_id in {s.scan_id for s in scans} or self.sidebar.active_xps_id in {
                a.acq_id for a in entries
            }
            if self.sidebar.active_xrd_scan_id in {s.scan_id for s in scans}:
                self.sidebar.set_active_xrd_scan(None)
            if self.sidebar.active_xps_id in {a.acq_id for a in entries}:
                self.sidebar.set_active_xps(None)
            if shown_gone:  # the sample card that was open in the Experiment area is gone
                self.experiment_view.set_active_experiment(None)
            self._after_experiments_deleted(exp_ids)
            return f"Deleted {total} item{'s' if total != 1 else ''}."

        self._show_delete_dialog(title, body, _do, f"Deleting {total} items…", f"Delete {total} item{'s' if total != 1 else ''}")

    def _after_experiments_deleted(self, experiment_ids: list[str]) -> None:
        """The deleted experiments leave every view: the open experiment, the Library and the Compare selection (silently)."""
        gone = set(experiment_ids)
        self.sidebar.set_select_mode(False)  # a delete from the selection bar ends selection mode (the Compare ticks come back)
        if self.sidebar.active_experiment_id in gone or self.experiment_view.active_experiment_id in gone:
            self.sidebar.set_active_experiment(None)
            self.properties_sidebar.set_active_experiment(None)
            self.experiment_view.set_active_experiment(None)
        if self.editor.selected_id in gone:
            self.editor.set_selection("", "")
        self._update_data_tab(None)
        self.sidebar.rebuild_tree()  # drops them from the Compare selection without asking
        self._on_dataset_selection_changed(self.sidebar.selected_dataset_ids)

    def _confirm_delete_dataset(self, dataset_id: str) -> None:
        """Confirm and delete one dataset (one imported file) of an experiment."""
        ds = self.catalog.get_dataset(dataset_id) if self.catalog else None
        ds_name = (ds.get("name") if ds else None) or dataset_id
        src_file = (ds.get("source_filename") if ds else None) or "unknown"
        body = (
            "<p style='margin:0 0 6px 0;'><b>1 dataset</b> will be deleted from this Kabal project:</p>"
            f"<ul style='margin:0 0 6px 18px; padding:0;'><li>{html.escape(ds_name)}</li></ul>"
            f"<p style='margin:6px 0;'>Imported file: {html.escape(src_file)}</p>"
        )

        def _do() -> str:
            self.catalog.delete_dataset(dataset_id, confirm=True)
            self.sidebar.rebuild_tree()
            self.editor.refresh()
            self._update_data_tab(None)
            self._on_dataset_selection_changed(self.sidebar.selected_dataset_ids)
            return f"Deleted dataset: {ds_name}"

        self._show_delete_dialog(f"Delete dataset “{ds_name}”?", body, _do, "Deleting dataset…", "Delete dataset")

    def _confirm_delete_batch(self, batch_name: str) -> None:
        """Confirm and delete a whole batch with its experiments."""
        exps = [e for e in self.catalog.list_experiments() if e.get("batch") == batch_name] if self.catalog else []
        ids = [e["experiment_id"] for e in exps]
        summary = delete_dialog.summarize_experiments(self.catalog, ids) if self.catalog else delete_dialog.DeleteSummary()
        extra = (
            f"<p style='margin:0 0 6px 0;'>The batch <b>{html.escape(batch_name)}</b> and everything in it will be deleted.</p>"
        )

        def _do() -> str:
            self.catalog.delete_batch(batch_name, confirm=True)
            self._after_experiments_deleted(ids)
            return f"Deleted batch: {batch_name}"

        self._show_delete_dialog(
            f"Delete batch “{batch_name}”?",
            delete_dialog.summary_html(summary, extra=extra),
            _do,
            "Deleting batch…",
            "Delete batch",
        )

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
        self._action_modal.extend(
            [
                pn.pane.Markdown(f"### Actions: `{ds_name}`"),
                pn.pane.Markdown("Choose an action to perform on this dataset:"),
                pn.Row(replace_btn, delete_btn, margin=(10, 0, 10, 0)),
                pn.Row(pn.Spacer(), cancel_btn, sizing_mode="stretch_width"),
            ]
        )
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
        self._action_modal.extend(
            [
                pn.pane.Markdown(f"### Replace File for Dataset: `{ds_name}`"),
                pn.pane.Markdown(
                    "Select a new data file from your computer. User-confirmed metadata (active mass, notes, etc.) will be preserved."
                ),
                file_input,
                pn.Row(pn.Spacer(), cancel_btn, replace_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )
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
        self._action_modal.extend(
            [
                pn.pane.Markdown(body),
                pn.Row(pn.Spacer(), ok_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )
        self._open_action_modal()

    # =========================================================================
    # Headless / Codespaces Browser Fallback Dialogs
    # =========================================================================

    def _show_headless_new_project_dialog(self) -> None:
        """Display modal dialog to create a new project in headless/Codespaces mode."""
        projects_dir = get_projects_dir()
        name_input = pn.widgets.TextInput(
            name="Project Name",
            placeholder="e.g. my_battery_project",
            value="",
            sizing_mode="stretch_width",
        )
        error_pane = pn.pane.Markdown("", visible=False, styles={"color": "#dc2626", "font-size": "13px"})
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)
        create_btn = pn.widgets.Button(name="Create Project", button_type="primary", width=130)

        def on_create(_e: Any) -> None:
            raw_name = name_input.value.strip()
            if not raw_name:
                error_pane.object = "⚠️ Please enter a project name."
                error_pane.visible = True
                return
            clean_name = raw_name[:-6] if raw_name.lower().endswith(".batdb") else raw_name
            clean_name = "".join(c for c in clean_name if c.isalnum() or c in ("-", "_", " ")).strip()
            if not clean_name:
                error_pane.object = "⚠️ Invalid project name. Use alphanumeric characters, dashes, or underscores."
                error_pane.visible = True
                return

            target = projects_dir / f"{clean_name}.batdb"
            self._close_action_modal()
            self.create_new_project(target)

        create_btn.on_click(on_create)
        cancel_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend(
            [
                pn.pane.Markdown("### Create New Project"),
                pn.pane.Markdown(
                    "Enter a project name. The database file will be created in the `projects/` folder inside your workspace."
                ),
                name_input,
                error_pane,
                pn.Row(pn.Spacer(), cancel_btn, create_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )
        self._open_action_modal()

    def _show_headless_open_project_dialog(self) -> None:
        """Display modal dialog to open a project from workspace projects/ or upload from PC."""
        projects_dir = get_projects_dir()
        existing_files = sorted(
            [p for p in projects_dir.glob("*.batdb") if not p.name.endswith(".bak.batdb")],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )

        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)

        modal_items: list[pn.viewable.Viewable] = [
            pn.pane.Markdown("### Open Project"),
        ]

        if existing_files:
            file_options = {f"{p.name} ({p.stat().st_size / 1024:.1f} KB)": p for p in existing_files}
            project_select = pn.widgets.Select(
                name="Existing Projects in workspace `projects/` folder:",
                options=file_options,
                sizing_mode="stretch_width",
            )
            open_btn = pn.widgets.Button(name="Open Project", button_type="primary", width=130)

            def on_open_selected(_e: Any) -> None:
                selected_path = project_select.value
                if selected_path and Path(selected_path).is_file():
                    self._close_action_modal()
                    self.open_project(selected_path)

            open_btn.on_click(on_open_selected)
            modal_items.extend(
                [
                    project_select,
                    pn.Row(open_btn, margin=(5, 0, 15, 0)),
                    pn.layout.Divider(),
                ]
            )
        else:
            modal_items.extend(
                [
                    pn.pane.Markdown(
                        "*No existing projects found in `projects/` folder.*",
                        styles={"color": "#64748b", "font-style": "italic"},
                    ),
                    pn.layout.Divider(),
                ]
            )

        file_input = pn.widgets.FileInput(accept=".batdb", sizing_mode="stretch_width")
        upload_btn = pn.widgets.Button(name="Upload & Open", button_type="primary", disabled=True, width=140)

        def on_file_selected(event: Any) -> None:
            upload_btn.disabled = not bool(event.new)

        file_input.param.watch(on_file_selected, "value")

        def on_upload_open(_e: Any) -> None:
            if not file_input.value:
                return
            fname = file_input.filename or "uploaded_project.batdb"
            target_path = projects_dir / fname
            try:
                target_path.write_bytes(file_input.value)
                logger.info("Saved uploaded project to %s", target_path)
                self._close_action_modal()
                self.open_project(target_path)
            except Exception as e:
                logger.exception("Failed to write uploaded .batdb file")
                self.notify_error(f"Failed to upload project: {e}")

        upload_btn.on_click(on_upload_open)

        modal_items.extend(
            [
                pn.pane.Markdown("#### Or Upload a Project from your PC"),
                pn.pane.Markdown("Select a `.batdb` file from your computer to upload to `projects/` and open."),
                file_input,
                pn.Row(upload_btn, margin=(5, 0, 10, 0)),
                pn.Row(pn.Spacer(), cancel_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )

        cancel_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend(modal_items)
        self._open_action_modal()

    def _show_headless_save_copy_dialog(self) -> None:
        """Display modal dialog to save a project copy in headless/Codespaces mode."""
        if not self.db:
            self.notify_warning("No active project to save.")
            return

        projects_dir = get_projects_dir()
        cur_name = self.active_project_path.stem if self.active_project_path else "project"
        name_input = pn.widgets.TextInput(
            name="Copy Name",
            value=f"{cur_name}_copy",
            sizing_mode="stretch_width",
        )
        error_pane = pn.pane.Markdown("", visible=False, styles={"color": "#dc2626", "font-size": "13px"})
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)
        save_btn = pn.widgets.Button(name="Save Copy", button_type="primary", width=120)

        def on_save(_e: Any) -> None:
            raw_name = name_input.value.strip()
            if not raw_name:
                error_pane.object = "⚠️ Please enter a copy name."
                error_pane.visible = True
                return
            clean_name = raw_name[:-6] if raw_name.lower().endswith(".batdb") else raw_name
            clean_name = "".join(c for c in clean_name if c.isalnum() or c in ("-", "_", " ")).strip()
            if not clean_name:
                error_pane.object = "⚠️ Invalid copy name."
                error_pane.visible = True
                return

            target = projects_dir / f"{clean_name}.batdb"
            try:
                self.save_project_copy(target)
                copy_download = pn.widgets.FileDownload(
                    file=str(target.resolve()),
                    filename=target.name,
                    button_type="primary",
                    label=f"Download {target.name}",
                    sizing_mode="stretch_width",
                )
                done_btn = pn.widgets.Button(name="Done", button_type="default", width=100)
                done_btn.on_click(lambda _ev: self._close_action_modal())

                self._action_modal.clear()
                self._action_modal.extend(
                    [
                        pn.pane.Markdown("### Project Copy Saved ✓"),
                        pn.pane.Markdown(
                            f"Saved copy to `{target.name}` in workspace `projects/` folder.\n\n"
                            "Click below to download it to your computer:"
                        ),
                        copy_download,
                        pn.Row(pn.Spacer(), done_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
                    ]
                )
            except Exception as exc:
                logger.exception("Failed saving copy in headless dialog")
                error_pane.object = f"⚠️ Failed to save copy: {exc}"
                error_pane.visible = True

        save_btn.on_click(on_save)
        cancel_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend(
            [
                pn.pane.Markdown("### Save Project Copy"),
                pn.pane.Markdown(
                    "Save a copy of the current project to the `projects/` folder in your workspace. "
                    "You can also download it to your PC using the **Download .batdb** button."
                ),
                name_input,
                error_pane,
                pn.Row(pn.Spacer(), cancel_btn, save_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )
        self._open_action_modal()

    def compact_project(self) -> None:
        """Compact project database on disk with busy overlay."""
        if not self.db:
            self.notify_warning("No active project to compact.")
            return

        def _do_compact() -> None:
            try:
                before, after = self.db.compact()
                saved_mb = (before - after) / (1024 * 1024)
                pct = ((before - after) / before * 100) if before > 0 else 0
                msg = (
                    f"Project compacted: {before / 1024 / 1024:.1f} MB → {after / 1024 / 1024:.1f} MB "
                    f"(saved {saved_mb:.1f} MB, {pct:.1f}%)."
                )
                logger.info(msg)
                if self.catalog:
                    self.catalog.clear_timeseries_cache()
                self.notify_success(msg)
            except Exception as e:
                logger.exception("Compaction failed")
                self.notify_error(f"Project compaction failed: {e}")

        self.busy.run_busy(_do_compact, label="Compacting project…")

    def _show_headless_log_dialog(self) -> None:
        """Display last ~500 lines of application log in a modal viewer with download option."""
        log_dir = get_log_dir()
        log_file = log_dir / "kabal.log"

        if log_file.is_file():
            try:
                with open(log_file, "r", encoding="utf-8", errors="replace") as f:
                    lines = f.readlines()
                tail_lines = lines[-500:] if len(lines) > 500 else lines
                log_text = "".join(tail_lines)
            except OSError as e:
                log_text = f"Error reading log file: {e}"
        else:
            log_text = f"No log file found at {log_file}"

        log_pane = pn.pane.HTML(
            f"<pre style='background: #0f172a; color: #f8fafc; padding: 12px; border-radius: 6px; "
            f"max-height: 380px; overflow-y: auto; font-size: 11px; font-family: monospace; white-space: pre-wrap;'>"
            f"{html.escape(log_text)}</pre>",
            sizing_mode="stretch_width",
        )

        download_btn = pn.widgets.FileDownload(
            file=str(log_file) if log_file.is_file() else None,
            filename="kabal.log",
            button_type="primary",
            label="Download Log",
            width=130,
            visible=log_file.is_file(),
        )
        close_btn = pn.widgets.Button(name="Close", button_type="default", width=100)
        close_btn.on_click(lambda _e: self._close_action_modal())

        self._action_modal.clear()
        self._action_modal.extend(
            [
                pn.pane.Markdown("### Application Log (Last 500 lines)"),
                pn.pane.Markdown(
                    f"`{log_file}`", styles={"color": "#64748b", "font-size": "12px", "margin-top": "-8px"}
                ),
                log_pane,
                pn.Row(pn.Spacer(), download_btn, close_btn, sizing_mode="stretch_width", margin=(15, 0, 0, 0)),
            ]
        )
        self._open_action_modal()

    def _build_template(self) -> None:
        """Construct the FastListTemplate layout."""
        # Mode switch: segmented control (Experiment / Compare / Dashboard); the style templates open from the Style panel
        self.mode_switch = pn.widgets.RadioButtonGroup(
            name="Mode",
            options=["Experiment", "Compare", "Dashboard"],
            value="Experiment",
            button_type="default",
            width=405,
            css_classes=["kabal-mode-switcher"],
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
        )

        def on_mode_change(event: Any) -> None:
            if self.busy.is_busy:
                self._on_mode_switched(event.new)
            else:
                run_busy(lambda: self._on_mode_switched(event.new), label=f"Switching to {event.new}…")

        self.mode_switch.param.watch(on_mode_change, "value")

        # Project ▾ menu button
        project_menu = pn.widgets.MenuButton(
            name="Project ▾",
            items=self._project_menu_items(),
            button_type="default",
            width=120,
        )
        self._project_menu = project_menu

        def on_project_menu(event: Any) -> None:
            try:
                handle_project_menu(event)
            except Exception as exc:
                logger.exception("Project menu action failed")
                self.notify_error(f"The Project menu action failed: {exc}")

        def handle_project_menu(event: Any) -> None:
            action = getattr(event, "new", None) or str(event)
            if is_clean_plots_item(action):  # 1123f: a display preference, never blocked by a busy task
                self.clean_plots.set(not self.clean_plots.active)
                return
            if self._notify_busy(action):  # never a silent no-op: the click was received, say why nothing happens
                return
            if action == "New Project":
                self.create_new_project()
            elif action == "Open Project":
                self.open_project()
            elif action == "Save Copy...":
                self.save_project_copy()
            elif action == "Download .batdb":
                self._trigger_download_project()
            elif action == "Compact Project":
                self.compact_project()
            elif action == "Show Log":
                self.show_log()
            elif action == "Composition dictionary…":
                self._show_composition_dictionary()
            elif action.endswith(tuple(f"Potential scale: {lbl}" for lbl in SCALE_LABELS.values())):
                self._set_project_scale(next(k for k, lbl in SCALE_LABELS.items() if action.endswith(f"scale: {lbl}")))

        # onlychanged=False: MenuButton sets ``clicked`` to the item name, so choosing the SAME item twice in a row (Open Project after
        # Open Project) does not change the value and a plain watch never fired: the second click did nothing at all, without a log
        project_menu.param.watch(on_project_menu, "clicked", onlychanged=False)

        # Single Import button
        import_btn = pn.widgets.Button(
            name="Import data",
            button_type="primary",
            width=120,
            css_classes=["kabal-btn-primary"],
        )
        import_btn.on_click(lambda _e: self._trigger_unified_import())  # a busy click is answered there, never dropped
        self._import_btn = import_btn

        header_row = pn.Row(
            self.mode_switch,
            pn.Spacer(),
            self._project_title_pane,
            self.clean_plots.toggle,
            project_menu,
            import_btn,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "16px"},
            margin=(0, 0, 0, 0),
        )

        # Edit banner (Phase 10): shown above the Experiment / Compare view while a dashboard panel is being edited
        self._edit_banner_text = pn.pane.HTML("", margin=0, sizing_mode="stretch_width")
        self._edit_update_btn = pn.widgets.Button(
            name="☆ Update panel", button_type="primary", width=140, css_classes=["kabal-edit-update"]
        )
        self._edit_cancel_btn = pn.widgets.Button(
            name="Cancel", button_type="default", width=90, css_classes=["kabal-edit-cancel"]
        )
        self._edit_update_btn.on_click(lambda _e: self._update_edited_panel())
        self._edit_cancel_btn.on_click(lambda _e: self._cancel_edit_panel())
        self._edit_banner = pn.Row(
            self._edit_banner_text, self._edit_update_btn, self._edit_cancel_btn,
            visible=False, sizing_mode="stretch_width", css_classes=["kabal-edit-banner"],
            styles={"align-items": "center", "gap": "10px", "background": "#fffbeb", "border": "1px solid #fde68a", "border-radius": "8px", "padding": "8px 14px", "margin": "0 0 8px 0"},
        )  # fmt: skip

        # Center canvas: holds ExperimentView in Experiment mode, CompareView in Compare mode, DashboardView in Dashboard mode
        self._canvas_container = pn.Column(
            self._edit_banner,
            self.experiment_view.panel(),
            sizing_mode="stretch_both",
            css_classes=["kabal-canvas-container"],
            stylesheets=[CANVAS_CONTAINER_CSS],
            styles={"min-width": "0", "flex": "1 1 auto", "overflow": "hidden"},
        )

        # Edit Experiment Info: an overlay drawer (a root of its own, position: fixed), so opening it never resizes a plot
        self._side_sheet = Drawer("Edit Experiment Info", self.editor.panel(), key="edit-experiment")
        self._side_sheet.sheet.css_classes = [*self._side_sheet.sheet.css_classes, "kabal-edit-side-sheet"]
        # the style-template editor (Phase 8d review 2026-11-10): a large modal overlay over the current view
        self.templates_overlay = Drawer(
            "Style templates", self.figures_view.panel(), key="templates", on_close=self._template_editor_closed, width_px=TEMPLATES_OVERLAY_PX
        )
        self.templates_overlay.set_subtitle("Palette, fonts, sizes, lines and export size of the plots. ✕ or Esc returns to the view.")
        link_drawers(
            self._side_sheet, self.sidebar.action_bar.drawer, self.style_panel.drawer, self.templates_overlay, self.compare_view.series_editor.drawer,
            self.experiment_view._xps.edit_drawer,
        )

        # Main area: Left Library panel + Center Canvas + Right Properties panel (the editor drawers float over it)
        self.main_layout = pn.Row(
            self.sidebar.panel(),
            self._canvas_container,
            self.properties_sidebar.panel(),
            sizing_mode="stretch_both",
            css_classes=["kabal-main-row"],
            stylesheets=[MAIN_ROW_CSS],
        )
        self.properties_sidebar.panel().visible = False

        # Modal container holding import dialog modal, action modal, and disconnect banner
        modal_helper = pn.pane.HTML(
            """
            <script>
            (function() {
                function showDisconnectBanner() {
                    const banner = document.getElementById('kabal-disconnect-banner');
                    if (banner) {
                        banner.style.display = 'flex';
                    }
                }
                const origWS = window.WebSocket;
                if (origWS && !origWS._kabal_hooked) {
                    window.WebSocket = function(...args) {
                        const ws = new origWS(...args);
                        ws.addEventListener('close', function() {
                            showDisconnectBanner();
                        });
                        return ws;
                    };
                    window.WebSocket.prototype = origWS.prototype;
                    window.WebSocket._kabal_hooked = true;
                }

                function interceptDisconnectNotifications() {
                    if (window.Notyf && window.Notyf.prototype && !window.Notyf._kabal_intercepted) {
                        const origOpen = window.Notyf.prototype.open;
                        window.Notyf.prototype.open = function(options) {
                            if (options && (
                                (typeof options.className === 'string' && options.className.includes('notyf__disconnect')) ||
                                (options.type === 'error' && typeof options.message === 'string' && options.message.toLowerCase().includes('connection lost'))
                            )) {
                                showDisconnectBanner();
                                return null;
                            }
                            return origOpen.call(this, options);
                        };
                        window.Notyf._kabal_intercepted = true;
                    }
                }
                interceptDisconnectNotifications();
                setTimeout(interceptDisconnectNotifications, 1000);
                setTimeout(interceptDisconnectNotifications, 3000);

                function hookBokehEvents() {
                    if (window.Bokeh && window.Bokeh.documents) {
                        window.Bokeh.documents.forEach(function(doc) {
                            if (doc.config) {
                                doc.config.notify_connection_status = false;
                            }
                            if (doc.on_event) {
                                doc.on_event('connection_lost', showDisconnectBanner);
                            }
                        });
                    }
                }
                hookBokehEvents();
                setTimeout(hookBokehEvents, 1000);
                setTimeout(hookBokehEvents, 3000);

                function queryDeep(sel, root = document) {
                    if (!root) return null;
                    if (root.querySelector) {
                        try {
                            const el = root.querySelector(sel);
                            if (el) return el;
                        } catch (e) {}
                    }
                    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, null, false);
                    while (walker.nextNode()) {
                        const node = walker.currentNode;
                        if (node.shadowRoot) {
                            const el = queryDeep(sel, node.shadowRoot);
                            if (el) return el;
                        }
                    }
                    return null;
                }

                function queryAllDeep(sel, root = document) {
                    if (!root) return [];
                    let results = [];
                    if (root.querySelectorAll) {
                        try {
                            results.push(...root.querySelectorAll(sel));
                        } catch (e) {}
                    }
                    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT, null, false);
                    while (walker.nextNode()) {
                        const node = walker.currentNode;
                        if (node.shadowRoot) {
                            results.push(...queryAllDeep(sel, node.shadowRoot));
                        }
                    }
                    return results;
                }

                function recomputeCompareLayout() {
                    const plotCard = queryDeep('.kabal-one-plot-card');
                    const mainArea = queryDeep('.kabal-plots-region') || queryDeep('.kabal-canvas-container');
                    if (!mainArea) return;

                    let topY = 0;
                    if (plotCard && plotCard.offsetParent !== null) {
                        const cardRect = plotCard.getBoundingClientRect();
                        if (cardRect && cardRect.top > 0) {
                            topY = cardRect.top;
                        }
                    }
                    if (topY <= 0) {
                        const areaRect = mainArea.getBoundingClientRect();
                        if (areaRect && areaRect.top > 0) {
                            topY = areaRect.top;
                        }
                    }
                    if (topY <= 0) topY = 120;

                    const availW = Math.max(300, Math.floor(mainArea.getBoundingClientRect().width - 56));
                    const availH = Math.max(200, Math.floor(window.innerHeight - topY - 20));

                    const isOneOne = !!queryDeep('.kabal-one-plot-wrapper.kabal-shape-1-1');
                    const shapeRatio = isOneOne ? 1.0 : (4.0 / 3.0);

                    // One plot target plot height fits viewport if possible, with minimum 360px
                    let targetPlotH = Math.max(360, availH - 90);
                    let targetPlotW = Math.floor(targetPlotH * shapeRatio);
                    if (targetPlotW > availW - 30) {
                        targetPlotW = availW - 30;
                        targetPlotH = Math.floor(targetPlotW / shapeRatio);
                    }
                    const onePlotCardW = targetPlotW + 28;

                    const docEl = document.documentElement;
                    docEl.style.setProperty('--kabal-one-plot-card-w', onePlotCardW + 'px');
                }

                let resizeTimeout = null;
                function triggerPlotResize() {
                    if (resizeTimeout) clearTimeout(resizeTimeout);
                    resizeTimeout = setTimeout(function() {
                        requestAnimationFrame(function() {
                            recomputeCompareLayout();
                            requestAnimationFrame(function() {
                                const plots = queryAllDeep('.js-plotly-plot');
                                plots.forEach(function(el) {
                                    if (el.offsetParent !== null && window.Plotly && window.Plotly.Plots) {
                                        try {
                                            // Round 1128: Plots.resize() ends in a relayout (autosize) that redraws the plot and wipes its
                                            // hover label. A plot whose drawn size is already its element's size has nothing to resize.
                                            const fl = el._fullLayout, box = el.getBoundingClientRect();
                                            if (fl && el.layout && el.layout.autosize !== false && Math.abs(fl.width - box.width) <= 1 && Math.abs(fl.height - box.height) <= 1) return;
                                            // Panel's own resize_layout() gives the figure an explicit pixel size (the size its element had when
                                            // the window changed). Plots.resize() returns at once for a figure with an explicit width AND height,
                                            // so the figure would keep that size when the layout settled a moment later: clear it first.
                                            if (el.layout && !el.layout.autosize) { delete el.layout.width; delete el.layout.height; }
                                            window.Plotly.Plots.resize(el);
                                        } catch (err) {}
                                    }
                                });
                            });
                        });
                    }, 50);
                }

                function setupCanvasObserver() {
                    const observer = new MutationObserver(function(mutations) {
                        let shouldResize = false;
                        for (const m of mutations) {
                            const target = m.target;
                            const el = (target && target.nodeType === 1) ? target : (target ? target.parentElement : null);
                            if (!el) continue;
                            if (el.closest && el.closest('.js-plotly-plot')) {
                                continue;
                            }
                            // Panel's loading spinner toggling its class (it does so on every plot hover event) is not a layout change
                            if (m.type === 'attributes' && m.attributeName === 'class' && el.classList.contains('loader')) {
                                continue;
                            }
                            shouldResize = true;
                            break;
                        }
                        if (shouldResize) {
                            if (window._observeResizeTargets) window._observeResizeTargets();
                            triggerPlotResize();
                        }
                    });
                    observer.observe(document.body, {
                        childList: true,
                        subtree: true,
                        attributes: true,
                        attributeFilter: ['style', 'hidden', 'class']
                    });
                }

                let resizeObs = null;
                function setupResizeObserver() {
                    if (window.ResizeObserver) {
                        resizeObs = new ResizeObserver(function(entries) {
                            triggerPlotResize();
                        });
                        function observeTargets() {
                            const targets = queryAllDeep('.kabal-canvas-container, .kabal-plots-region, .kabal-exp-main-container, .kabal-compare-main-container, .kabal-plot-card, .kabal-dashboard-card, .kabal-one-plot-card');
                            targets.forEach(function(t) {
                                try { resizeObs.observe(t); } catch (e) {}
                            });
                        }
                        observeTargets();
                        const mainRow = document.querySelector('.kabal-main-row') || document.body;
                        if (mainRow) resizeObs.observe(mainRow);
                        window._observeResizeTargets = observeTargets;
                    }
                }

                function setupModalObserver() {
                    const modal = document.getElementById('pn-Modal');
                    if (!modal) return;
                    let wasVisible = false;
                    const observer = new MutationObserver(function() {
                        const isVisible = (modal.style.display === 'block' || modal.style.display === 'flex') && !modal.hasAttribute('hidden');
                        if (isVisible && !wasVisible) {
                            wasVisible = true;
                            setTimeout(triggerPlotResize, 100);
                        } else if (!isVisible && wasVisible) {
                            wasVisible = false;
                        }
                    });
                    observer.observe(modal, { attributes: true, attributeFilter: ['style', 'hidden'] });
                }
                // Draggable right border of the Library panel (220 px .. half the window); the width is remembered in this browser.
                function setupLibraryResizer() {
                    if (document.querySelector('.kabal-lib-resizer')) return;
                    const KEY = 'kabal.libraryWidth', MIN_W = 220;
                    const root = document.documentElement;
                    try {
                        const saved = parseInt(window.localStorage.getItem(KEY), 10);
                        if (saved >= MIN_W) root.style.setProperty('--kabal-lib-w', saved + 'px');
                    } catch (e) {}
                    const handle = document.createElement('div');
                    handle.className = 'kabal-lib-resizer';
                    handle.title = 'Drag to resize the library';
                    handle.style.cssText = 'position:fixed;width:10px;cursor:col-resize;z-index:1000;display:none;touch-action:none;background:transparent;';
                    document.body.appendChild(handle);
                    function panel() { return queryDeep('.kabal-lib-expanded'); }
                    function place() {
                        const p = panel();
                        const r = p ? p.getBoundingClientRect() : null;
                        if (!r || r.width < 100 || r.height < 50) { handle.style.display = 'none'; return; }
                        handle.style.display = 'block';
                        handle.style.left = Math.round(r.right - 5) + 'px';
                        handle.style.top = Math.round(r.top) + 'px';
                        handle.style.height = Math.round(r.height) + 'px';
                    }
                    let dragging = false;
                    function widthFor(clientX) {
                        const p = panel();
                        const left = p ? p.getBoundingClientRect().left : 0;
                        return Math.round(Math.min(Math.max(clientX - left, MIN_W), window.innerWidth * 0.5));
                    }
                    handle.addEventListener('pointerdown', function(e) {
                        dragging = true;
                        try { handle.setPointerCapture(e.pointerId); } catch (err) {}
                        handle.style.background = 'rgba(31,58,95,0.25)';
                        e.preventDefault();
                    });
                    handle.addEventListener('pointermove', function(e) {
                        if (!dragging) return;
                        root.style.setProperty('--kabal-lib-w', widthFor(e.clientX) + 'px');
                        place();
                    });
                    function endDrag(e) {
                        if (!dragging) return;
                        dragging = false;
                        handle.style.background = 'transparent';
                        const w = widthFor(e.clientX);
                        root.style.setProperty('--kabal-lib-w', w + 'px');
                        try { window.localStorage.setItem(KEY, String(w)); } catch (err) {}
                        place();
                        [0, 150, 400].forEach(function(d) { setTimeout(function() { place(); triggerPlotResize(); }, d); });
                    }
                    handle.addEventListener('pointerup', endDrag);
                    handle.addEventListener('pointercancel', endDrag);
                    handle.addEventListener('mouseenter', function() { if (!dragging) handle.style.background = 'rgba(31,58,95,0.15)'; });
                    handle.addEventListener('mouseleave', function() { if (!dragging) handle.style.background = 'transparent'; });
                    window.addEventListener('resize', place);
                    setInterval(function() { if (!dragging) place(); }, 400);
                    place();
                }
                window.recomputeCompareLayout = recomputeCompareLayout;
                window.triggerPlotResize = triggerPlotResize;
                window.queryAllDeep = queryAllDeep;

                document.addEventListener('click', function(e) {
                    const target = e.target;
                    if (target && target.closest && (
                        target.closest('.kabal-library-panel') ||
                        target.closest('.kabal-exp-row') ||
                        target.closest('.kabal-library-collapse-btn') ||
                        target.closest('.kabal-library-expand-btn') ||
                        target.closest('.kabal-mode-switcher') ||
                        target.closest('.kabal-layout-mode-btn') ||
                        target.closest('.kabal-compare-controls-card')
                    )) {
                        [50, 150, 300, 500, 800].forEach(function(d) {
                            setTimeout(triggerPlotResize, d);
                        });
                    }
                });

                window.addEventListener('resize', triggerPlotResize);

                document.addEventListener('wheel', function(e) {
                    const path = e.composedPath ? e.composedPath() : [e.target];
                    let insidePlot = false;
                    for (const el of path) {
                        if (el && el.classList && (
                            el.classList.contains('js-plotly-plot') ||
                            el.classList.contains('kabal-plot-wrapper') ||
                            el.classList.contains('kabal-dashboard-plot-wrapper') ||
                            el.classList.contains('kabal-one-plot-wrapper')
                        )) {
                            insidePlot = true;
                            break;
                        }
                    }
                    if (insidePlot) {
                        const scrollContainer = queryDeep('.kabal-plots-region') || document.querySelector('.kabal-plots-region');
                        if (scrollContainer && e.deltaY) {
                            scrollContainer.scrollTop += e.deltaY;
                        }
                    }
                }, { capture: true, passive: true });
                if (document.readyState === 'loading') {
                    document.addEventListener('DOMContentLoaded', function() {
                        setupModalObserver();
                        setupCanvasObserver();
                        setupResizeObserver();
                        setupLibraryResizer();
                    });
                } else {
                    setupModalObserver();
                    setupCanvasObserver();
                    setupResizeObserver();
                    setupLibraryResizer();
                }
            })();
            </script>
            """,
            width=0,
            height=0,
        )
        self._modal_helper = modal_helper
        self._modal_container = pn.Column(
            self._modal_helper,
            sizing_mode="stretch_both",
            min_height=520,
            styles={
                "width": "100%",
                "height": "100%",
                "min-height": "520px",
                "display": "flex",
                "flex-direction": "column",
                "flex": "1 1 auto",
                "overflow": "hidden",
                "padding": "0px",
            },
        )

        # Template
        self.template = KabalTemplate(
            title="Kabal — Straight to the insight",
            header=[header_row, self._status_alert],
            main=[
                self.main_layout, self._side_sheet.layer, self.sidebar.action_bar.drawer.layer,
                self.style_panel.drawer.layer, self.style_panel.tab, self.templates_overlay.layer, self.compare_view.series_editor.layer,
                self.experiment_view._xps.edit_drawer.layer,
            ],
            raw_css=[CSS_FIELD_STYLES],
            modal=[self._modal_container],
            sidebar=[self.busy.bridge, self.legend_mode, self.clean_plots.bridge],
        )

    def dispose(self) -> None:
        """Release everything this app holds or is held by outside itself (2026-11-23): its page (or test) is gone.

        Stops the status timer and the busy controller (its timers, queued tasks and the error callback; the module-level controller is
        cleared when it is this app's), closes the project database and empties the plot panes, so nothing global keeps the app and its
        figures alive. Safe to call twice; the app is not usable afterwards."""
        if getattr(self, "_disposed", False):
            return
        self._disposed = True
        timer = getattr(self, "_status_timer", None)
        if timer is not None:
            with contextlib.suppress(Exception):
                timer.cancel()
        self._status_timer = None
        busy = getattr(self, "busy", None)
        if busy is not None:
            busy.dispose()
            if busy_module._GLOBAL_CONTROLLER is busy:
                set_busy_controller(None)
        owned = self._viewables()
        for obj in owned:
            if isinstance(obj, pn.pane.Plotly):
                with contextlib.suppress(Exception):
                    obj.object = None
        # Panel's link registry (``js_on_click``, ``jslink``) is a WeakKeyDictionary whose values point back at their key (the
        # callback's ``_source``): an entry never dies by itself, and its args reached this app (found by a referrer probe, 2026-11-23)
        from panel.links import Callback

        ids = {id(o) for o in owned}
        for key in [k for k in list(Callback.registry.keys()) if id(k) in ids]:
            Callback.registry.pop(key, None)
        if self.db is not None:
            with contextlib.suppress(Exception):
                self.db.close()
        logger.info("KabalApp disposed")

    def _viewables(self) -> list[Any]:
        """Every Panel object of this app: those under the page's roots (template areas, mounted drawers) and those held by its Kabal
        components but not shown yet (a dialog's widgets before it opens), found by walking the components' attributes."""
        from panel.viewable import Viewable

        found: dict[int, Any] = {}

        def add(obj: Any) -> None:
            with contextlib.suppress(Exception):
                for v in obj.select():
                    found.setdefault(id(v), v)

        template = getattr(self, "template", None)
        if template is not None:
            for root in (*template.main, *template.header, *template.modal, *template.sidebar):
                add(root)
        seen: set[int] = {id(self)}
        frontier: list[Any] = [self]
        for _depth in range(6):  # components hold components (view → section → step → dialog)
            nxt: list[Any] = []
            for comp in frontier:
                for value in list(getattr(comp, "__dict__", {}).values()):
                    items = list(value.values()) if isinstance(value, dict) else list(value) if isinstance(value, (list, tuple)) else [value]
                    for item in items:
                        if id(item) in seen:
                            continue
                        seen.add(id(item))
                        if isinstance(item, Viewable):
                            if id(item) not in found:
                                add(item)
                        elif type(item).__module__.startswith("kabal.ui"):
                            nxt.append(item)
            frontier = nxt
        return list(found.values())


def create_app(initial_db_path: str | Path | None = None) -> KabalTemplate:
    """Build and return the complete Kabal Panel application."""
    app_instance = KabalApp(initial_db_path=initial_db_path)
    return app_instance.template


def find_app_browser() -> str | None:
    """Find Microsoft Edge or Google Chrome binary on Windows."""
    if sys.platform != "win32":
        return None
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


def open_browser_window(url: str, use_app_window: bool = True) -> None:
    """Open Kabal in a browser app window or fallback to default browser."""
    if is_codespaces() or not can_use_native_dialogs():
        return

    if use_app_window and sys.platform == "win32":
        browser_exe = find_app_browser()
        if browser_exe:
            try:
                subprocess.Popen([browser_exe, f"--app={url}"])
                return
            except (OSError, subprocess.SubprocessError) as e:
                logger.warning("Failed to launch app window via %s: %s", browser_exe, e)

    webbrowser.open(url)


def serve_app(
    port: int = 5006,
    show: bool = True,
    use_app_window: bool = True,
    allow_websocket_origin: list[str] | None = None,
    **kwargs: Any,
) -> None:
    """Serve the Kabal application."""
    disable_windows_quick_edit()
    start_ioloop_heartbeat()
    origins = allow_websocket_origin or []
    if is_codespaces():
        # Allow forwarded GitHub domain for Codespaces
        origins.extend(["*.app.github.dev", f"localhost:{port}", f"127.0.0.1:{port}"])
        show = False

    if show and not is_codespaces():
        url = f"http://localhost:{port}"
        import threading

        timer = threading.Timer(0.8, open_browser_window, args=(url, use_app_window))
        timer.daemon = True
        timer.start()

    pn.serve(
        create_app,
        port=port,
        show=False,
        allow_websocket_origin=origins if origins else None,
        websocket_max_message_size=100 * 1024 * 1024,  # 100 MB max message size for browser upload
        **kwargs,
    )
