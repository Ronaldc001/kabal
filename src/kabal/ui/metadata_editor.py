"""Metadata Inspector and Editor with PRD Section 11.4 field status indicators.

Per PRD Section 11.4 and Phase 4 specifications:
- RED: Missing and required by an analysis (active mass always RED when missing;
  area and theoretical capacity are neutral optional until a plot requiring them is selected).
- AMBER: Value read from file or filename suggestion, not yet confirmed by user.
  Adjacent [Confirm] button marks confirmed.
- NORMAL: Confirmed or entered by user.
- Notebook ID: optional free-text with real-time duplicate warning check.
- Accessible: color + icon + text badge for every status.
"""

from __future__ import annotations

import logging
from typing import Any

import panel as pn
import param

from kabal.core.requirements import get_field_status
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)

# CSS styles for visual field status indicators per PRD Section 11.4
CSS_FIELD_STYLES = """
.kabal-field-container {
    margin-bottom: 12px;
    padding: 8px 10px;
    border-radius: 6px;
    background: #ffffff;
    border: 1px solid #e2e8f0;
}
.kabal-field-red {
    border: 2px solid #ef4444 !important;
    background-color: #fef2f2 !important;
}
.kabal-field-amber {
    border: 2px solid #f59e0b !important;
    background-color: #fffbeb !important;
}
.kabal-field-normal {
    border: 1px solid #cbd5e1 !important;
}
.kabal-status-badge {
    font-size: 0.75rem;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 4px;
    display: inline-block;
    margin-left: 6px;
}
.kabal-badge-red {
    background-color: #fee2e2;
    color: #b91c1c;
}
.kabal-badge-amber {
    background-color: #fef3c7;
    color: #b45309;
}
.kabal-badge-normal {
    background-color: #f1f5f9;
    color: #475569;
}
"""


class MetadataEditor(param.Parameterized):
    """Panel component for inspecting and editing experiment and dataset metadata."""

    catalog = param.Parameter(default=None)
    selected_id = param.String(default="")
    selected_type = param.String(default="")  # "experiment" or "dataset"
    active_plot_type = param.String(default="nominal_profile")
    on_change_callback = param.Parameter(default=None)

    def __init__(self, catalog: CatalogManager | None = None, **params: Any) -> None:
        super().__init__(catalog=catalog, **params)
        self._panel = pn.Column(sizing_mode="stretch_width")
        self._cached_fields: dict[str, Any] = {}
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

        if not self.catalog or not self.selected_id:
            self._panel.append(
                pn.pane.Markdown(
                    "*Select an experiment or dataset in the catalog to view and edit metadata.*",
                    styles={"color": "#64748b", "font-style": "italic", "padding": "15px"},
                )
            )
            return

        if self.selected_type == "experiment":
            self._render_experiment_editor()
        elif self.selected_type == "dataset":
            self._render_dataset_editor()

    def _render_experiment_editor(self) -> None:
        exp = self.catalog.get_experiment(self.selected_id)
        if not exp:
            self._panel.append(pn.pane.Alert(f"Experiment {self.selected_id} not found.", alert_type="danger"))
            return

        header = pn.Row(
            pn.pane.Markdown(f"### Experiment: `{exp['experiment_id']}`", margin=(0, 0, 10, 0)),
            pn.Spacer(),
            sizing_mode="stretch_width",
        )
        self._panel.append(header)

        # 1. Editable Display Name
        name_input = pn.widgets.TextInput(
            name="Display Name",
            value=exp.get("name") or "",
            sizing_mode="stretch_width",
        )

        # 2. Lab Notebook ID with duplicate warning
        notebook_id_val = exp.get("notebook_id") or ""
        notebook_input = pn.widgets.TextInput(
            name="Lab Notebook ID",
            value=notebook_id_val,
            placeholder="e.g. NB-2026-P42",
            sizing_mode="stretch_width",
        )
        nb_warning_pane = pn.pane.Markdown("", visible=False)

        def on_notebook_id_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else ""
            warn = self.catalog.check_notebook_id_duplicate(new_val, current_experiment_id=exp["experiment_id"])
            if warn:
                nb_warning_pane.object = f"⚠️ **Warning**: {warn}"
                nb_warning_pane.visible = True
            else:
                nb_warning_pane.object = ""
                nb_warning_pane.visible = False

        notebook_input.param.watch(on_notebook_id_change, "value")
        if notebook_id_val:
            warn = self.catalog.check_notebook_id_duplicate(notebook_id_val, current_experiment_id=exp["experiment_id"])
            if warn:
                nb_warning_pane.object = f"⚠️ **Warning**: {warn}"
                nb_warning_pane.visible = True

        # 3. Batch Field with Status and Confirm button
        batch_val = exp.get("batch") or ""
        batch_confirmed = bool(exp.get("batch_confirmed"))
        batch_status, batch_desc = get_field_status("batch", exp)

        batch_input = pn.widgets.TextInput(
            name="Batch",
            value=batch_val,
            placeholder="e.g. B24",
            width=180,
        )
        batch_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if batch_status == "AMBER" else "default",
            width=90,
            disabled=batch_confirmed or not batch_val,
            margin=(24, 0, 0, 5),
        )

        def on_confirm_batch(_event: Any) -> None:
            self.catalog.update_experiment(
                exp["experiment_id"],
                batch=batch_input.value.strip(),
                batch_confirmed=True,
                batch_source="user",
            )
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

        # 4. Cell ID Field with Status and Confirm button
        cell_val = exp.get("cell_id") or ""
        cell_confirmed = bool(exp.get("cell_id_confirmed"))
        cell_status, cell_desc = get_field_status("cell_id", exp)

        cell_input = pn.widgets.TextInput(
            name="Cell ID (hardware)",
            value=cell_val,
            placeholder="e.g. XCL08, ZQ3",
            width=180,
        )
        cell_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if cell_status == "AMBER" else "default",
            width=90,
            disabled=cell_confirmed or not cell_val,
            margin=(24, 0, 0, 5),
        )

        def on_confirm_cell(_event: Any) -> None:
            self.catalog.update_experiment(
                exp["experiment_id"],
                cell_id=cell_input.value.strip(),
                cell_id_confirmed=True,
                cell_id_source="user",
            )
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

        # 5. Potentiostat Channel & Notes
        channel_input = pn.widgets.TextInput(
            name="Potentiostat Channel",
            value=str(exp.get("channel") or ""),
            placeholder="e.g. 4",
            sizing_mode="stretch_width",
        )
        notes_input = pn.widgets.TextAreaInput(
            name="Notes",
            value=exp.get("notes") or "",
            rows=3,
            sizing_mode="stretch_width",
        )

        save_btn = pn.widgets.Button(
            name="Save Experiment Details",
            button_type="primary",
            sizing_mode="stretch_width",
            margin=(15, 0, 0, 0),
        )

        def on_save_experiment(_event: Any) -> None:
            self.catalog.update_experiment(
                exp["experiment_id"],
                name=name_input.value.strip(),
                notebook_id=notebook_input.value.strip() or None,
                batch=batch_input.value.strip() or None,
                cell_id=cell_input.value.strip() or None,
                channel=channel_input.value.strip() or None,
                notes=notes_input.value.strip(),
            )
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        save_btn.on_click(on_save_experiment)

        self._panel.extend(
            [
                name_input,
                notebook_input,
                nb_warning_pane,
                batch_row,
                cell_row,
                channel_input,
                notes_input,
                save_btn,
            ]
        )

    def _render_dataset_editor(self) -> None:
        ds = self.catalog.get_dataset(self.selected_id)
        if not ds:
            self._panel.append(pn.pane.Alert(f"Dataset {self.selected_id} not found.", alert_type="danger"))
            return

        header = pn.Row(
            pn.pane.Markdown(
                f"### Dataset: `{ds['name'] or ds['source_filename']}`",
                margin=(0, 0, 10, 0),
            ),
            sizing_mode="stretch_width",
        )
        self._panel.append(header)

        # Dataset Name
        name_input = pn.widgets.TextInput(
            name="Dataset Name",
            value=ds.get("name") or "",
            sizing_mode="stretch_width",
        )

        # Technique & Instrument Info
        tech_input = pn.widgets.Select(
            name="Technique",
            options=["cycling", "eis", "ocv", "cv", "unknown"],
            value=ds.get("technique") or "cycling",
            width=180,
        )
        role_input = pn.widgets.Select(
            name="Cell Role",
            options=["active", "control"],
            value=ds.get("cell_role") or "active",
            width=180,
        )

        # Active Mass Field per PRD 11.4 (XCL08: 4.928 mg from file header)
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
            disabled=ds.get("mass_confirmed", False) or mass_val_mg is None,
            margin=(24, 0, 0, 5),
        )

        def on_confirm_mass(_event: Any) -> None:
            if mass_input.value is not None:
                new_mass_g = mass_input.value * 1e-3
                self.catalog.update_dataset_metadata(
                    ds["dataset_id"],
                    active_mass_g=new_mass_g,
                    mass_confirmed=True,
                    mass_source="user",
                )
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

        # Electrode Area Field (XCL08: 0.785 cm² from header -> AMBER)
        area_val = ds.get("area_cm2")
        area_status, area_desc = get_field_status("area_cm2", ds, self.active_plot_type)

        area_input = pn.widgets.FloatInput(
            name="Electrode Area (cm²)",
            value=area_val,
            placeholder="Optional (required for areal capacity)",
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

        def on_confirm_area(_event: Any) -> None:
            if area_input.value is not None:
                self.catalog.update_dataset_metadata(
                    ds["dataset_id"],
                    area_cm2=area_input.value,
                )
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

        # Theoretical Capacity Field
        theo_val = ds.get("theoretical_capacity_mAh_g")
        theo_status, theo_desc = get_field_status("theoretical_capacity_mAh_g", ds, self.active_plot_type)

        theo_input = pn.widgets.FloatInput(
            name="Theoretical Capacity (mAh/g)",
            value=theo_val,
            placeholder="Optional",
            step=1.0,
            width=180,
        )
        theo_badge = self._make_badge(theo_status, theo_desc)
        theo_row = pn.Column(
            pn.Row(pn.pane.HTML(f"<b>Theoretical Capacity</b> {theo_badge}"), margin=(0, 0, -10, 0)),
            theo_input,
            css_classes=[f"kabal-field-container kabal-field-{theo_status.lower()}"],
        )

        notes_input = pn.widgets.TextAreaInput(
            name="Notes",
            value=ds.get("notes") or "",
            rows=2,
            sizing_mode="stretch_width",
        )

        save_btn = pn.widgets.Button(
            name="Save Dataset Metadata",
            button_type="primary",
            sizing_mode="stretch_width",
            margin=(15, 0, 0, 0),
        )

        def on_save_dataset(_event: Any) -> None:
            new_mass_g = (mass_input.value * 1e-3) if mass_input.value is not None else None
            self.catalog.update_dataset_metadata(
                ds["dataset_id"],
                name=name_input.value.strip(),
                technique=tech_input.value,
                active_mass_g=new_mass_g,
                area_cm2=area_input.value,
                theoretical_capacity_mAh_g=theo_input.value,
                notes=notes_input.value.strip(),
            )
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        save_btn.on_click(on_save_dataset)

        self._panel.extend(
            [
                name_input,
                pn.Row(tech_input, role_input),
                mass_row,
                area_row,
                theo_row,
                notes_input,
                save_btn,
            ]
        )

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
