"""Metadata Editor and Inspector for Kabal.

Per PRD Section 11.4 and Phase 4 specifications:
- NEW 'Metadata' tab displays selected experiment and its member datasets.
- Fields:
  - Experiment: Display Name, notebook_id, batch, cell_id, channel, notes.
  - Datasets: name, technique, cell_role, sample, active mass, area, theoretical capacity,
    notes, parser warnings, source file details.
- Visual status indicators:
  - RED: Missing and required by an analysis (active mass always RED when missing).
  - AMBER: Value read from file or filename suggestion, not yet confirmed by user.
    Adjacent [Confirm] button marks confirmed.
  - NORMAL: Confirmed or entered by user.
- Auto-save:
  - All fields auto-save on Enter or blur (no separate 'Save Changes' step).
  - Instant 'Saved ✓' confirmation display on update.
- Actions:
  - Delete experiment (confirmation dialog).
  - Delete dataset (confirmation dialog).
  - Replace file (store raw, reprocess, preserve confirmed fields).
"""

from __future__ import annotations

import logging
from typing import Any

import panel as pn
import param

from kabal.core.requirements import get_field_status
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

CSS_FIELD_STYLES = """
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:ital,wght@0,400;0,500;0,600;1,400&family=IBM+Plex+Sans:ital,wght@0,400;0,500;0,600;0,700;1,400&display=swap');

:root {
    --kabal-bg: #fbfbfc;
    --kabal-surface: #ffffff;
    --kabal-border: #e4e4e7;
    --kabal-accent: #1f3a5f;
    --kabal-accent-hover: #152740;
    --kabal-text: #0f172a;
    --kabal-text-muted: #71717a;
    --font-ui: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    --font-mono: 'IBM Plex Mono', 'SF Mono', Menlo, Consolas, monospace;
}

body, html, .bk-root {
    font-family: var(--font-ui) !important;
    background-color: var(--kabal-bg) !important;
    color: var(--kabal-text) !important;
}

/* Monospace numeric values */
.kabal-mono, code, pre, .bk-input[type="number"], .kabal-numeric, .bk-root table td:nth-child(n+2) {
    font-family: var(--font-mono) !important;
}

/* Header toolbar: Ink blue restrained accent */
.header-bar, #header {
    background-color: #1f3a5f !important;
    color: #ffffff !important;
}

/* Primary buttons and Active Tabs with ink blue accent */
.bk-btn-primary, .btn-primary {
    background-color: #1f3a5f !important;
    border-color: #1f3a5f !important;
    color: #ffffff !important;
    border-radius: 6px !important;
}

.bk-btn-primary:hover, .btn-primary:hover {
    background-color: #152740 !important;
    border-color: #152740 !important;
}

/* Active Tab indicator */
.bk-tab.bk-active {
    border-bottom: 3px solid #1f3a5f !important;
    color: #1f3a5f !important;
    font-weight: 600 !important;
}

/* Flat Cards with 1px borders and small radius */
.bk-card, .card {
    background-color: #ffffff !important;
    border: 1px solid #e4e4e7 !important;
    border-radius: 6px !important;
    box-shadow: none !important;
}

.bk-card-header, .card-header {
    background-color: #fafafa !important;
    border-bottom: 1px solid #e4e4e7 !important;
    font-family: var(--font-ui) !important;
    font-weight: 600 !important;
    color: #1f3a5f !important;
}

/* Tables with right-aligned monospace numbers and sticky headers */
.bk-root table {
    width: 100%;
    border-collapse: collapse;
}

.bk-root table th {
    position: sticky;
    top: 0;
    background: #f4f4f5 !important;
    color: #3f3f46 !important;
    font-family: var(--font-ui) !important;
    font-size: 0.8rem !important;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    padding: 8px 12px !important;
    border-bottom: 1px solid #e4e4e7 !important;
    z-index: 2;
}

.bk-root table td {
    padding: 8px 12px !important;
    border-bottom: 1px solid #f4f4f5 !important;
}

.bk-root table td:nth-child(n+3) {
    font-family: var(--font-mono) !important;
    text-align: right !important;
}

/* Form fields container */
.kabal-field-container {
    margin-bottom: 12px;
    padding: 8px 10px;
    border-radius: 6px;
    background: #ffffff;
    border: 1px solid #e4e4e7;
}
.kabal-field-red {
    border: 1.5px solid #dc2626 !important;
    background-color: #fef2f2 !important;
}
.kabal-field-amber {
    border: 1.5px solid #d97706 !important;
    background-color: #fffbeb !important;
}
.kabal-field-normal {
    border: 1px solid #e4e4e7 !important;
}

/* Status badges with font-mono */
.kabal-status-badge {
    font-family: var(--font-mono);
    font-size: 0.75rem;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 4px;
    display: inline-block;
    margin-left: 6px;
}
.kabal-badge-red {
    background-color: #fee2e2;
    color: #dc2626;
    border: 1px solid #fecaca;
}
.kabal-badge-amber {
    background-color: #fef3c7;
    color: #d97706;
    border: 1px solid #fde68a;
}
.kabal-badge-normal {
    background-color: #f4f4f5;
    color: #52525b;
    border: 1px solid #e4e4e7;
}

/* Real-time saved indicator */
.kabal-saved-indicator {
    font-family: var(--font-ui);
    color: #16a34a;
    font-weight: 600;
    font-size: 0.8rem;
    padding: 2px 6px;
    background: #f0fdf4;
    border-radius: 4px;
    border: 1px solid #bbf7d0;
    display: inline-block;
    margin-left: 8px;
}

/* Template Modal (Import Dialog & Action Modals) styling: ensure real dimensions and internal scrolling */
#pn-Modal, fast-dialog#pn-Modal, .pn-modal {
    --dialog-width: 85vw !important;
    --dialog-height: 85vh !important;
    width: 85vw !important;
    min-width: 650px !important;
    max-width: 1200px !important;
    height: 85vh !important;
    min-height: 520px !important;
    max-height: 88vh !important;
    background: #ffffff !important;
    border-radius: 8px !important;
    border: 1px solid #e4e4e7 !important;
    box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.25) !important;
    z-index: 1000 !important;
}

#pn-Modal[style*="display: block"] {
    display: flex !important;
    flex-direction: column !important;
}

.pn-modal-content {
    display: flex !important;
    flex-direction: column !important;
    width: 100% !important;
    height: calc(85vh - 35px) !important;
    min-height: 480px !important;
    max-height: calc(85vh - 35px) !important;
    overflow-y: auto !important;
    overflow-x: hidden !important;
    padding: 15px 20px !important;
    box-sizing: border-box !important;
}

.pn-modal-content > .bk-root {
    width: 100% !important;
    min-height: 450px !important;
    height: auto !important;
}

.pn-modal-close, #pn-closeModal {
    position: absolute !important;
    top: 14px !important;
    right: 18px !important;
    font-size: 1.5rem !important;
    color: #475569 !important;
    cursor: pointer !important;
    z-index: 1001 !important;
    background: transparent !important;
    border: none !important;
}

.pn-modal-close:hover, #pn-closeModal:hover {
    color: #0f172a !important;
}
"""


class MetadataEditor(param.Parameterized):
    """Panel component for inspecting and editing experiment and dataset metadata."""

    catalog = param.Parameter(default=None)
    selected_id = param.String(default="")
    selected_type = param.String(default="")  # "experiment" or "dataset"
    active_plot_type = param.String(default="nominal_profile")

    on_change_callback = param.Parameter(default=None)
    on_delete_experiment_callback = param.Parameter(default=None)
    on_delete_dataset_callback = param.Parameter(default=None)
    on_replace_file_callback = param.Parameter(default=None)

    def __init__(self, catalog: CatalogManager | None = None, **params: Any) -> None:
        super().__init__(catalog=catalog, **params)
        self._panel = pn.Column(scroll=True, sizing_mode="stretch_both", styles={"overflow-y": "auto", "padding": "15px"})
        if not self.selected_id and self.catalog:
            exps = self.catalog.search_experiments()
            if exps:
                self.selected_id = exps[0]["experiment_id"]
                self.selected_type = "experiment"
        self.refresh()

    @param.depends("catalog", watch=True)
    def _on_catalog_updated(self) -> None:
        """Automatically refresh view and select initial experiment when catalog changes."""
        if not self.selected_id and self.catalog:
            exps = self.catalog.search_experiments()
            if exps:
                self.selected_id = exps[0]["experiment_id"]
                self.selected_type = "experiment"
        self.refresh()

    def set_selection(self, item_id: str, item_type: str) -> None:
        """Update the active inspector selection."""
        self.selected_id = item_id
        self.selected_type = item_type
        self.refresh()

    def set_active_plot_type(self, plot_type: str) -> None:
        """Update active plot type to evaluate conditional required fields."""
        self.active_plot_type = plot_type
        self.refresh()

    def refresh(self) -> None:
        """Re-render the editor based on current selection."""
        self._panel.clear()

        if not self.catalog:
            self._panel.append(
                pn.Card(
                    pn.pane.Markdown(
                        "### 📁 No Project Loaded\n\n*Create or open a `.batdb` project from the File menu to view and edit metadata.*",
                        styles={"color": "#64748b", "padding": "15px"},
                    ),
                    title="Metadata Editor",
                    sizing_mode="stretch_width",
                    margin=(20, 20),
                )
            )
            return

        if not self.selected_id:
            # Auto-select the first experiment if available in catalog
            experiments = self.catalog.search_experiments()
            if experiments:
                self.selected_id = experiments[0]["experiment_id"]
                self.selected_type = "experiment"
            else:
                self._panel.append(
                    pn.Card(
                        pn.pane.Markdown(
                            "### ℹ️ Select an experiment in the catalog to view and edit its metadata.\n\n"
                            "*Import battery data files or click an experiment in the left catalog to inspect and edit its properties.*",
                            styles={"color": "#334155", "padding": "15px"},
                        ),
                        title="No Experiment Selected",
                        header_background="#f8fafc",
                        header_color="#1e293b",
                        sizing_mode="stretch_width",
                        margin=(20, 20),
                    )
                )
                return

        exp_id = self.selected_id
        focus_dataset_id: str | None = None

        if self.selected_type == "dataset":
            focus_dataset_id = self.selected_id
            # Locate parent experiment
            row = self.catalog.con.execute(
                "SELECT experiment_id FROM experiment_members WHERE dataset_id = ?",
                [self.selected_id],
            ).fetchone()
            if row:
                exp_id = row[0]
            else:
                # Standalone dataset without experiment
                self._render_standalone_dataset(self.selected_id)
                return

        exp = self.catalog.get_experiment(exp_id)
        if not exp:
            self._panel.append(pn.pane.Alert(f"Experiment {exp_id} not found.", alert_type="danger"))
            return

        self._render_experiment_and_datasets(exp, focus_dataset_id=focus_dataset_id)

    def _render_experiment_and_datasets(self, exp: dict[str, Any], focus_dataset_id: str | None = None) -> None:
        """Render selected experiment and all its datasets."""
        exp_id = exp["experiment_id"]

        # ---------------------------------------------------------
        # 1. Experiment Details Section
        # ---------------------------------------------------------
        exp_saved_pane = pn.pane.HTML("", visible=False)

        def flash_exp_saved(msg: str = "Saved ✓") -> None:
            exp_saved_pane.object = f"<span class='kabal-saved-indicator'>{msg}</span>"
            exp_saved_pane.visible = True

        delete_exp_btn = pn.widgets.Button(
            name="🗑 Delete Experiment",
            button_type="danger",
            width=160,
            margin=(0, 0, 0, 10),
        )

        def on_delete_exp_click(_e: Any) -> None:
            if self.on_delete_experiment_callback:
                self.on_delete_experiment_callback(exp_id)

        delete_exp_btn.on_click(on_delete_exp_click)

        exp_header = pn.Row(
            pn.pane.Markdown(f"### Experiment: `{exp_id}`", margin=(0, 0, 0, 0)),
            exp_saved_pane,
            pn.Spacer(),
            delete_exp_btn,
            sizing_mode="stretch_width",
            margin=(0, 0, 10, 0),
        )

        # Name
        name_input = pn.widgets.TextInput(
            name="Display Name",
            value=exp.get("name") or "",
            sizing_mode="stretch_width",
        )

        def on_name_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else exp_id
            self.catalog.update_experiment(exp_id, name=new_val)
            flash_exp_saved()
            if self.on_change_callback:
                self.on_change_callback()

        name_input.param.watch(on_name_change, "value")

        # Lab Notebook ID (Auto-saves on Enter or blur)
        notebook_id_val = exp.get("notebook_id") or ""
        notebook_input = pn.widgets.TextInput(
            name="Lab Notebook ID",
            value=notebook_id_val,
            placeholder="e.g. NB-2026-P42",
            sizing_mode="stretch_width",
        )
        nb_warning_pane = pn.pane.Markdown("", visible=False)

        def on_notebook_id_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else None
            warn = self.catalog.check_notebook_id_duplicate(new_val or "", current_experiment_id=exp_id)
            if warn:
                nb_warning_pane.object = f"⚠️ **Warning**: {warn}"
                nb_warning_pane.visible = True
            else:
                nb_warning_pane.object = ""
                nb_warning_pane.visible = False

            self.catalog.update_experiment(exp_id, notebook_id=new_val)
            flash_exp_saved()
            if self.on_change_callback:
                self.on_change_callback()

        notebook_input.param.watch(on_notebook_id_change, "value")
        if notebook_id_val:
            warn = self.catalog.check_notebook_id_duplicate(notebook_id_val, current_experiment_id=exp_id)
            if warn:
                nb_warning_pane.object = f"⚠️ **Warning**: {warn}"
                nb_warning_pane.visible = True

        # Batch
        batch_val = exp.get("batch") or ""
        batch_confirmed = bool(exp.get("batch_confirmed"))
        batch_status, batch_desc = get_field_status("batch", exp)

        batch_input = pn.widgets.TextInput(
            name="Batch",
            value=batch_val,
            placeholder="e.g. B24",
            width=200,
        )
        batch_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if batch_status == "AMBER" else "default",
            width=90,
            disabled=batch_confirmed or not batch_val,
            margin=(24, 0, 0, 5),
        )

        def on_batch_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else None
            self.catalog.update_experiment(
                exp_id,
                batch=new_val,
                batch_confirmed=bool(new_val),
                batch_source="user" if new_val else "none",
            )
            flash_exp_saved()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        batch_input.param.watch(on_batch_change, "value")

        def on_confirm_batch(_e: Any) -> None:
            self.catalog.update_experiment(
                exp_id,
                batch=batch_input.value.strip(),
                batch_confirmed=True,
                batch_source="user",
            )
            flash_exp_saved()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        batch_confirm_btn.on_click(on_confirm_batch)
        batch_badge = self._make_badge(batch_status, batch_desc)
        batch_row = pn.Column(
            pn.Row(pn.pane.HTML(f"<b>Batch</b> {batch_badge}"), margin=(0, 0, -10, 0)),
            pn.Row(batch_input, batch_confirm_btn),
            css_classes=[f"kabal-field-container kabal-field-{batch_status.lower()}"],
        )

        # Cell ID
        cell_val = exp.get("cell_id") or ""
        cell_confirmed = bool(exp.get("cell_id_confirmed"))
        cell_status, cell_desc = get_field_status("cell_id", exp)

        cell_input = pn.widgets.TextInput(
            name="Cell ID (hardware)",
            value=cell_val,
            placeholder="e.g. XCL08, ZQ3",
            width=200,
        )
        cell_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if cell_status == "AMBER" else "default",
            width=90,
            disabled=cell_confirmed or not cell_val,
            margin=(24, 0, 0, 5),
        )

        def on_cell_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else None
            self.catalog.update_experiment(
                exp_id,
                cell_id=new_val,
                cell_id_confirmed=bool(new_val),
                cell_id_source="user" if new_val else "none",
            )
            flash_exp_saved()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        cell_input.param.watch(on_cell_change, "value")

        def on_confirm_cell(_e: Any) -> None:
            self.catalog.update_experiment(
                exp_id,
                cell_id=cell_input.value.strip(),
                cell_id_confirmed=True,
                cell_id_source="user",
            )
            flash_exp_saved()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        cell_confirm_btn.on_click(on_confirm_cell)
        cell_badge = self._make_badge(cell_status, cell_desc)
        cell_row = pn.Column(
            pn.Row(pn.pane.HTML(f"<b>Cell ID</b> {cell_badge}"), margin=(0, 0, -10, 0)),
            pn.Row(cell_input, cell_confirm_btn),
            css_classes=[f"kabal-field-container kabal-field-{cell_status.lower()}"],
        )

        # Channel & Notes
        channel_input = pn.widgets.TextInput(
            name="Potentiostat Channel",
            value=str(exp.get("channel") or ""),
            placeholder="e.g. 4",
            width=200,
        )

        def on_channel_change(event: Any) -> None:
            self.catalog.update_experiment(exp_id, channel=event.new.strip() or None)
            flash_exp_saved()
            if self.on_change_callback:
                self.on_change_callback()

        channel_input.param.watch(on_channel_change, "value")

        notes_input = pn.widgets.TextAreaInput(
            name="Experiment Notes",
            value=exp.get("notes") or "",
            rows=2,
            sizing_mode="stretch_width",
        )

        def on_notes_change(event: Any) -> None:
            self.catalog.update_experiment(exp_id, notes=event.new.strip())
            flash_exp_saved()
            if self.on_change_callback:
                self.on_change_callback()

        notes_input.param.watch(on_notes_change, "value")

        exp_card = pn.Card(
            exp_header,
            pn.Row(name_input, sizing_mode="stretch_width"),
            pn.Row(notebook_input, sizing_mode="stretch_width"),
            nb_warning_pane,
            pn.Row(batch_row, cell_row, channel_input),
            notes_input,
            title=f"Experiment Overview: {exp.get('name') or exp_id}",
            header_background="#0f172a",
            header_color="#ffffff",
            sizing_mode="stretch_width",
            margin=(0, 0, 20, 0),
        )

        # ---------------------------------------------------------
        # 2. Member Datasets Section
        # ---------------------------------------------------------
        members = self.catalog.get_experiment_members(exp_id)
        merged_id = exp.get("merged_dataset_id")

        datasets_to_render: list[tuple[dict[str, Any], bool, bool]] = []

        # Add merged dataset if present
        if merged_id:
            merged_ds = self.catalog.get_dataset(merged_id)
            if merged_ds:
                datasets_to_render.append((merged_ds, True, False))

        # Add source file datasets
        for m in members:
            ds_id = m["dataset_id"]
            if merged_id and ds_id == merged_id:
                continue
            ds_record = self.catalog.get_dataset(ds_id)
            if ds_record:
                is_dup = bool(m.get("is_duplicate"))
                datasets_to_render.append((ds_record, False, is_dup))

        # Re-order so focused dataset is first if specified
        if focus_dataset_id:
            datasets_to_render.sort(key=lambda t: 0 if t[0]["dataset_id"] == focus_dataset_id else 1)

        dataset_cards: list[pn.viewable.Viewable] = []
        for ds, is_merged, is_dup in datasets_to_render:
            card = self._render_dataset_card(ds, is_merged=is_merged, is_duplicate=is_dup)
            dataset_cards.append(card)

        datasets_container = pn.Column(
            pn.pane.Markdown(f"### Datasets ({len(datasets_to_render)})", margin=(5, 0, 10, 0)),
            *dataset_cards,
            sizing_mode="stretch_width",
        )

        self._panel.extend([exp_card, datasets_container])

    def _render_dataset_card(
        self,
        ds: dict[str, Any],
        is_merged: bool = False,
        is_duplicate: bool = False,
    ) -> pn.Card:
        """Render an individual editable card for a dataset."""
        ds_id = ds["dataset_id"]
        ds_saved_pane = pn.pane.HTML("", visible=False)

        def flash_ds_saved(msg: str = "Saved ✓") -> None:
            ds_saved_pane.object = f"<span class='kabal-saved-indicator'>{msg}</span>"
            ds_saved_pane.visible = True

        # Header action buttons: Replace File, Delete Dataset
        replace_btn = pn.widgets.Button(
            name="🔄 Replace File...",
            button_type="default",
            width=135,
            disabled=is_merged,  # Merged is derived
        )
        delete_btn = pn.widgets.Button(
            name="🗑 Delete",
            button_type="danger",
            width=85,
        )

        def on_replace_click(_e: Any) -> None:
            if self.on_replace_file_callback:
                self.on_replace_file_callback(ds_id)

        def on_delete_click(_e: Any) -> None:
            if self.on_delete_dataset_callback:
                self.on_delete_dataset_callback(ds_id)

        replace_btn.on_click(on_replace_click)
        delete_btn.on_click(on_delete_click)

        tech = ds.get("technique") or "unknown"
        tag_label = "Merged Cycling" if is_merged else ("Duplicate" if is_duplicate else "Canonical")
        title_text = f"Dataset: {ds.get('name') or ds.get('source_filename') or ds_id} [{tag_label}]"

        header_row = pn.Row(
            pn.pane.Markdown(f"#### `{ds.get('name') or ds_id}`", margin=(0, 0, 0, 0)),
            pn.pane.HTML(
                f"<span class='kabal-status-badge kabal-badge-normal'>{tech.upper()}</span> "
                f"<span class='kabal-status-badge kabal-badge-normal'>{tag_label}</span>"
            ),
            ds_saved_pane,
            pn.Spacer(),
            replace_btn,
            delete_btn,
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )

        # 1. Dataset Name
        ds_name_input = pn.widgets.TextInput(
            name="Dataset Name",
            value=ds.get("name") or "",
            sizing_mode="stretch_width",
        )

        def on_name_change(event: Any) -> None:
            self.catalog.update_dataset_metadata(ds_id, name=event.new.strip())
            flash_ds_saved()
            if self.on_change_callback:
                self.on_change_callback()

        ds_name_input.param.watch(on_name_change, "value")

        # 2. Technique, Cell Role & Sample
        tech_input = pn.widgets.Select(
            name="Technique",
            options=["cycling", "eis", "ocv", "cv", "unknown"],
            value=ds.get("technique") or "cycling",
            width=150,
        )

        def on_tech_change(event: Any) -> None:
            self.catalog.update_dataset_metadata(ds_id, technique=event.new)
            flash_ds_saved()
            if self.on_change_callback:
                self.on_change_callback()

        tech_input.param.watch(on_tech_change, "value")

        role_input = pn.widgets.Select(
            name="Cell Role",
            options=["active", "control"],
            value=ds.get("cell_role") or "active",
            width=150,
        )

        def on_role_change(event: Any) -> None:
            self.catalog.update_dataset_metadata(ds_id, cell_role=event.new)
            flash_ds_saved()
            if self.on_change_callback:
                self.on_change_callback()

        role_input.param.watch(on_role_change, "value")

        sample_input = pn.widgets.TextInput(
            name="Sample",
            value=ds.get("sample_id") or "",
            placeholder="e.g. CTRL",
            width=180,
        )

        def on_sample_change(event: Any) -> None:
            self.catalog.update_dataset_metadata(ds_id, sample_id=event.new.strip() or None)
            flash_ds_saved()
            if self.on_change_callback:
                self.on_change_callback()

        sample_input.param.watch(on_sample_change, "value")

        # 3. Active Mass
        mass_val_g = ds.get("active_mass_g")
        mass_val_mg = (mass_val_g * 1000.0) if mass_val_g is not None else None
        mass_status, mass_desc = get_field_status("active_mass_g", ds, self.active_plot_type)

        mass_input = pn.widgets.FloatInput(
            name="Active Mass (mg)",
            value=round(mass_val_mg, 4) if mass_val_mg is not None else None,
            placeholder="Enter active mass in mg",
            step=0.001,
            width=180,
        )
        mass_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if mass_status == "AMBER" else "default",
            width=90,
            disabled=bool(ds.get("mass_confirmed")) or mass_val_mg is None,
            margin=(24, 0, 0, 5),
        )

        def on_mass_change(event: Any) -> None:
            new_val = event.new
            new_g = (float(new_val) * 1e-3) if new_val is not None else None
            self.catalog.update_dataset_metadata(
                ds_id,
                active_mass_g=new_g,
                mass_confirmed=new_g is not None,
                mass_source="user" if new_g is not None else "none",
            )
            flash_ds_saved()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        mass_input.param.watch(on_mass_change, "value")

        def on_confirm_mass(_e: Any) -> None:
            if mass_input.value is not None:
                self.catalog.update_dataset_metadata(
                    ds_id,
                    active_mass_g=mass_input.value * 1e-3,
                    mass_confirmed=True,
                    mass_source="user",
                )
                flash_ds_saved()
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

        mass_confirm_btn.on_click(on_confirm_mass)
        mass_badge = self._make_badge(mass_status, mass_desc)
        mass_row = pn.Column(
            pn.Row(pn.pane.HTML(f"<b>Active Mass</b> {mass_badge}"), margin=(0, 0, -10, 0)),
            pn.Row(mass_input, mass_confirm_btn),
            css_classes=[f"kabal-field-container kabal-field-{mass_status.lower()}"],
        )

        # 4. Electrode Area
        area_val = ds.get("area_cm2")
        area_status, area_desc = get_field_status("area_cm2", ds, self.active_plot_type)

        area_input = pn.widgets.FloatInput(
            name="Electrode Area (cm²)",
            value=area_val,
            placeholder="Optional",
            step=0.01,
            width=180,
        )
        area_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if area_status == "AMBER" else "default",
            width=90,
            disabled=area_val is None or area_status == "NORMAL",
            margin=(24, 0, 0, 5),
        )

        def on_area_change(event: Any) -> None:
            self.catalog.update_dataset_metadata(ds_id, area_cm2=event.new)
            flash_ds_saved()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        area_input.param.watch(on_area_change, "value")

        def on_confirm_area(_e: Any) -> None:
            if area_input.value is not None:
                self.catalog.update_dataset_metadata(ds_id, area_cm2=area_input.value)
                flash_ds_saved()
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

        area_confirm_btn.on_click(on_confirm_area)
        area_badge = self._make_badge(area_status, area_desc)
        area_row = pn.Column(
            pn.Row(pn.pane.HTML(f"<b>Electrode Area</b> {area_badge}"), margin=(0, 0, -10, 0)),
            pn.Row(area_input, area_confirm_btn),
            css_classes=[f"kabal-field-container kabal-field-{area_status.lower()}"],
        )

        # 5. Theoretical Capacity
        theo_val = ds.get("theoretical_capacity_mAh_g")
        theo_status, theo_desc = get_field_status("theoretical_capacity_mAh_g", ds, self.active_plot_type)

        theo_input = pn.widgets.FloatInput(
            name="Theoretical Capacity (mAh/g)",
            value=theo_val,
            placeholder="Optional",
            step=1.0,
            width=180,
        )
        theo_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if theo_status == "AMBER" else "default",
            width=90,
            disabled=theo_val is None or theo_status == "NORMAL",
            margin=(24, 0, 0, 5),
        )

        def on_theo_change(event: Any) -> None:
            self.catalog.update_dataset_metadata(
                ds_id,
                theoretical_capacity_mAh_g=event.new,
                theoretical_capacity_confirmed=event.new is not None,
                theoretical_capacity_source="user" if event.new is not None else "none",
            )
            flash_ds_saved()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        theo_input.param.watch(on_theo_change, "value")

        def on_confirm_theo(_e: Any) -> None:
            if theo_input.value is not None:
                self.catalog.update_dataset_metadata(
                    ds_id,
                    theoretical_capacity_mAh_g=theo_input.value,
                    theoretical_capacity_confirmed=True,
                    theoretical_capacity_source="user",
                )
                flash_ds_saved()
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

        theo_confirm_btn.on_click(on_confirm_theo)
        theo_badge = self._make_badge(theo_status, theo_desc)
        theo_row = pn.Column(
            pn.Row(pn.pane.HTML(f"<b>Theoretical Capacity</b> {theo_badge}"), margin=(0, 0, -10, 0)),
            pn.Row(theo_input, theo_confirm_btn),
            css_classes=[f"kabal-field-container kabal-field-{theo_status.lower()}"],
        )

        # 6. Notes
        ds_notes_input = pn.widgets.TextAreaInput(
            name="Dataset Notes",
            value=ds.get("notes") or "",
            rows=2,
            sizing_mode="stretch_width",
        )

        def on_ds_notes_change(event: Any) -> None:
            self.catalog.update_dataset_metadata(ds_id, notes=event.new.strip())
            flash_ds_saved()
            if self.on_change_callback:
                self.on_change_callback()

        ds_notes_input.param.watch(on_ds_notes_change, "value")

        # 7. Parser Warnings
        warns = ds.get("parser_warnings") or []
        if warns:
            warn_items = "".join(f"<li>{w}</li>" for w in warns)
            warn_pane = pn.pane.HTML(
                f"<div style='background: #fffbeb; border: 1px solid #fef3c7; border-left: 4px solid #f59e0b; padding: 8px 12px; border-radius: 4px; margin-bottom: 10px;'>"
                f"<b style='color: #b45309;'>⚠️ Parser Warnings ({len(warns)}):</b>"
                f"<ul style='margin: 4px 0 0 16px; color: #78350f; font-size: 0.85rem;'>{warn_items}</ul>"
                f"</div>",
                sizing_mode="stretch_width",
            )
        else:
            warn_pane = pn.pane.HTML(
                "<div style='color: #10b981; font-size: 0.85rem; margin-bottom: 8px;'>✓ No parser warnings</div>",
                sizing_mode="stretch_width",
            )

        # 8. Source File Info
        src_fn = ds.get("source_filename") or "None"
        file_hash = ds.get("file_hash") or "N/A"
        inst = ds.get("instrument") or "N/A"
        source_info_pane = pn.pane.HTML(
            f"<div style='font-size: 0.85rem; color: #64748b; background: #f8fafc; padding: 8px 10px; border-radius: 4px; border: 1px solid #e2e8f0;'>"
            f"<b>Source File:</b> <code>{src_fn}</code> &nbsp;|&nbsp; "
            f"<b>Instrument:</b> {inst} &nbsp;|&nbsp; "
            f"<b>SHA-256:</b> <code>{file_hash[:12]}...</code> &nbsp;|&nbsp; "
            f"<b>Raw Blob:</b> Stored in raw_files ✓"
            f"</div>",
            sizing_mode="stretch_width",
        )

        return pn.Card(
            header_row,
            ds_name_input,
            pn.Row(tech_input, role_input, sample_input),
            pn.Row(mass_row, area_row, theo_row),
            ds_notes_input,
            warn_pane,
            source_info_pane,
            title=title_text,
            collapsed=False,
            header_background="#f8fafc",
            header_color="#1e293b",
            sizing_mode="stretch_width",
            margin=(0, 0, 15, 0),
        )

    def _render_standalone_dataset(self, dataset_id: str) -> None:
        """Render a standalone dataset when not part of an experiment."""
        ds = self.catalog.get_dataset(dataset_id)
        if not ds:
            self._panel.append(pn.pane.Alert(f"Dataset {dataset_id} not found.", alert_type="danger"))
            return
        card = self._render_dataset_card(ds)
        self._panel.append(card)

    def _make_badge(self, status: str, description: str) -> str:
        """Create HTML badge matching PRD Section 11.4 status."""
        if status == "RED":
            label = "Missing (Required)" if not description else f"⚠️ {description}"
            cls = "kabal-badge-red"
        elif status == "AMBER":
            label = "Unconfirmed" if not description else f"❓ {description}"
            cls = "kabal-badge-amber"
        else:
            label = "Confirmed" if not description else f"✓ {description}"
            cls = "kabal-badge-normal"

        return f'<span class="kabal-status-badge {cls}" title="{description}">{label}</span>'

    def panel(self) -> pn.Column:
        """Return the Panel view for embedding."""
        return self._panel
