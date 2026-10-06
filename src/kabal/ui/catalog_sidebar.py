"""Catalog Sidebar component for Kabal.

Per PRD Section 11.1 and Phase 4 specifications:
- Tree grouped: Batch -> Experiment -> Datasets.
- Merged dataset shown by default; source files collapsed underneath.
- Duplicates hidden behind a toggle (default: hidden).
- ⚠ icon with hover tooltip for missing required fields.
- Fast interactive search by name, notebook_id, batch, cell_id.
- Clicking an item inspects it in the Metadata Editor.
- Checkboxes select datasets for plotting across tabs.
"""

from __future__ import annotations

import logging
from typing import Any

import panel as pn
import param

from kabal.core.requirements import get_field_status
from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)


class CatalogSidebar(param.Parameterized):
    """Sidebar tree view for managing batches, experiments, and datasets."""

    catalog = param.Parameter(default=None)
    selected_dataset_ids = param.List(default=[])
    inspector_item_id = param.String(default="")
    inspector_item_type = param.String(default="")
    show_duplicates = param.Boolean(default=False)
    search_query = param.String(default="")
    technique_filter = param.String(default="All")

    on_selection_changed = param.Parameter(default=None)
    on_inspector_changed = param.Parameter(default=None)
    on_import_requested = param.Parameter(default=None)
    on_delete_experiment_requested = param.Parameter(default=None)
    on_dataset_action_requested = param.Parameter(default=None)

    def __init__(self, catalog: CatalogManager | None = None, **params: Any) -> None:
        super().__init__(catalog=catalog, **params)
        self._panel = pn.Column(sizing_mode="stretch_width")
        self._checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        self.build_ui()

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update active catalog and rebuild sidebar tree."""
        self.catalog = catalog
        self.rebuild_tree()

    def build_ui(self) -> None:
        """Initialize the static control widgets and tree container."""
        # Search input
        self.search_input = pn.widgets.TextInput(
            placeholder="Search name, batch, cell, notebook ID...",
            sizing_mode="stretch_width",
            margin=(0, 0, 5, 0),
        )

        def on_search(event: Any) -> None:
            self.search_query = event.new.strip()
            self.rebuild_tree()

        self.search_input.param.watch(on_search, "value")

        # Technique filter pills
        self.tech_filter_group = pn.widgets.RadioButtonGroup(
            name="Technique Filter",
            options=["All", "Cycling", "PEIS", "OCV"],
            value="All",
            button_type="default",
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )

        def on_tech_filter(event: Any) -> None:
            self.technique_filter = event.new
            self.rebuild_tree()

        self.tech_filter_group.param.watch(on_tech_filter, "value")

        # Duplicate toggle
        self.dup_switch = pn.widgets.Switch(name="Show Duplicates", value=self.show_duplicates, width=40)
        dup_row = pn.Row(
            pn.pane.HTML("<small style='color: #64748b;'>Show duplicate files</small>", margin=(6, 5, 0, 0)),
            self.dup_switch,
            margin=(0, 0, 8, 0),
        )

        def on_dup_toggle(event: Any) -> None:
            self.show_duplicates = event.new
            self.rebuild_tree()

        self.dup_switch.param.watch(on_dup_toggle, "value")

        # Tree container
        self.tree_container = pn.Column(sizing_mode="stretch_width")

        self._panel.clear()
        self._panel.extend([self.search_input, self.tech_filter_group, dup_row, self.tree_container])
        self.rebuild_tree()

    def rebuild_tree(self) -> None:
        """Re-render the catalog tree from storage."""
        self.tree_container.clear()
        self._checkbox_map.clear()

        if not self.catalog:
            self.tree_container.append(
                pn.pane.Markdown(
                    "*No project loaded. Use File → New or Open Project.*",
                    styles={"color": "#64748b", "font-style": "italic", "padding": "10px"},
                )
            )
            return

        # Fetch experiments
        experiments = self.catalog.search_experiments(query=self.search_query)
        if not experiments:
            self.tree_container.append(
                pn.pane.Markdown(
                    "*No matching experiments found.*",
                    styles={"color": "#64748b", "font-style": "italic", "padding": "10px"},
                )
            )
            return

        # Group experiments by batch
        batch_groups: dict[str, list[dict[str, Any]]] = {}
        for exp in experiments:
            b = exp.get("batch") or "No Batch"
            batch_groups.setdefault(b, []).append(exp)

        # Build tree elements
        for batch_name, exps in sorted(batch_groups.items()):
            batch_card = self._render_batch_group(batch_name, exps)
            self.tree_container.append(batch_card)

    def _render_batch_group(self, batch_name: str, exps: list[dict[str, Any]]) -> pn.viewable.Viewable:
        """Render an expandable batch group containing experiments."""
        items: list[pn.viewable.Viewable] = []

        for exp in exps:
            exp_item = self._render_experiment_item(exp)
            items.append(exp_item)

        exp_count = len(exps)
        title = f"📁 <b>Batch: {batch_name}</b> ({exp_count} experiment{'s' if exp_count != 1 else ''})"
        return pn.Card(
            *items,
            title=title,
            collapsed=False,
            header_background="#f8fafc",
            header_color="#1e293b",
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )

    def _render_experiment_item(self, exp: dict[str, Any]) -> pn.viewable.Viewable:
        """Render an experiment entry with merged dataset and collapsed source files."""
        exp_id = exp["experiment_id"]
        exp_name = exp.get("name") or exp_id
        notebook_id = exp.get("notebook_id")
        merged_id = exp.get("merged_dataset_id")

        # Header click inspects experiment
        exp_title_btn = pn.widgets.Button(
            name=f"🔬 {exp_name}",
            button_type="light",
            sizing_mode="stretch_width",
            styles={"text-align": "left", "font-weight": "600", "background": "transparent", "border": "none"},
        )

        def inspect_exp(_event: Any) -> None:
            self.inspector_item_id = exp_id
            self.inspector_item_type = "experiment"
            if self.on_inspector_changed:
                self.on_inspector_changed(exp_id, "experiment")

        exp_title_btn.on_click(inspect_exp)

        del_exp_btn = pn.widgets.Button(
            name="🗑",
            button_type="light",
            width=28,
            margin=(2, 0, 0, 2),
            styles={"font-size": "0.75rem", "background": "transparent", "border": "none"},
        )

        def on_del_exp_click(_event: Any) -> None:
            if self.on_delete_experiment_requested:
                self.on_delete_experiment_requested(exp_id)

        del_exp_btn.on_click(on_del_exp_click)

        exp_header = pn.Row(
            exp_title_btn,
            pn.pane.HTML(
                f"<span class='kabal-status-badge kabal-badge-normal' title='Lab Notebook ID'>{notebook_id}</span>"
                if notebook_id else ""
            ),
            del_exp_btn,
            sizing_mode="stretch_width",
            margin=(0, 0, 4, 0),
        )

        sub_items: list[pn.viewable.Viewable] = [exp_header]

        # 1. Merged Dataset row (shown by default)
        if merged_id:
            merged_ds = self.catalog.get_dataset(merged_id)
            if merged_ds and self._matches_tech_filter("cycling"):
                merged_row = self._render_dataset_row(
                    merged_ds,
                    is_merged=True,
                    display_name="Merged Cycling (Canonical)",
                )
                sub_items.append(merged_row)

        # 2. Source Files Collapsible section
        members = exp.get("members", [])
        source_rows: list[pn.viewable.Viewable] = []

        for m in members:
            is_dup = bool(m.get("is_duplicate"))
            if is_dup and not self.show_duplicates:
                continue

            ds_id = m["dataset_id"]
            ds = self.catalog.get_dataset(ds_id)
            if not ds:
                continue

            tech = ds.get("technique") or "unknown"
            if not self._matches_tech_filter(tech):
                continue

            row = self._render_dataset_row(
                ds,
                is_merged=False,
                is_duplicate=is_dup,
                duplicate_of=m.get("duplicate_of_id"),
            )
            source_rows.append(row)

        if source_rows:
            source_card = pn.Card(
                *source_rows,
                title=f"Source Files ({len(source_rows)})",
                collapsed=True,
                header_background="#f1f5f9",
                header_color="#475569",
                sizing_mode="stretch_width",
                margin=(0, 0, 4, 15),
            )
            sub_items.append(source_card)

        return pn.Column(*sub_items, sizing_mode="stretch_width", margin=(0, 0, 6, 0))

    def _render_dataset_row(
        self,
        ds: dict[str, Any],
        is_merged: bool = False,
        is_duplicate: bool = False,
        duplicate_of: str | None = None,
        display_name: str | None = None,
    ) -> pn.Row:
        """Render a single dataset row with checkbox, technique pill, and missing warning tooltip."""
        ds_id = ds["dataset_id"]
        tech = ds.get("technique") or "unknown"
        name = display_name or ds.get("name") or ds.get("source_filename") or ds_id

        # Missing required field check for warning icon ⚠
        mass_status, mass_desc = get_field_status("active_mass_g", ds)
        has_warning = (mass_status == "RED")

        warn_html = ""
        if has_warning:
            warn_html = (
                f"<span style='color: #ef4444; font-size: 1rem; cursor: help; margin-right: 4px;' "
                f"title='⚠ Missing required field: {mass_desc}'>⚠️</span>"
            )
        elif mass_status == "AMBER":
            warn_html = (
                f"<span style='color: #f59e0b; font-size: 0.9rem; cursor: help; margin-right: 4px;' "
                f"title='❓ Unconfirmed field: {mass_desc}'>❓</span>"
            )

        # Plot selection checkbox
        cb = pn.widgets.Checkbox(
            value=(ds_id in self.selected_dataset_ids),
            width=25,
            margin=(4, 2, 0, 0),
        )
        self._checkbox_map[ds_id] = cb

        def on_toggle_cb(event: Any) -> None:
            if event.new:
                if ds_id not in self.selected_dataset_ids:
                    self.selected_dataset_ids.append(ds_id)
            else:
                if ds_id in self.selected_dataset_ids:
                    self.selected_dataset_ids.remove(ds_id)
            if self.on_selection_changed:
                self.on_selection_changed(self.selected_dataset_ids)

        cb.param.watch(on_toggle_cb, "value")

        # Clickable dataset name to inspect
        item_btn = pn.widgets.Button(
            name=name,
            button_type="light",
            sizing_mode="stretch_width",
            styles={
                "text-align": "left",
                "font-size": "0.85rem",
                "background": "transparent",
                "border": "none",
                "color": "#94a3b8" if is_duplicate else "#1e293b",
            },
        )

        def inspect_ds(_event: Any) -> None:
            self.inspector_item_id = ds_id
            self.inspector_item_type = "dataset"
            if self.on_inspector_changed:
                self.on_inspector_changed(ds_id, "dataset")

        item_btn.on_click(inspect_ds)

        # Technique pill
        tech_color = {
            "cycling": "#e0f2fe; color: #0369a1;",
            "eis": "#f3e8ff; color: #7e22ce;",
            "ocv": "#fef9c3; color: #a16207;",
            "cv": "#dcfce7; color: #15803d;",
        }.get(tech.lower(), "#f1f5f9; color: #475569;")

        tech_pill = f"<span style='background: {tech_color} font-size: 0.7rem; font-weight: 700; padding: 2px 5px; border-radius: 4px; text-transform: uppercase;'>{tech[:3]}</span>"

        dup_badge = ""
        if is_duplicate:
            dup_badge = "<span style='color: #94a3b8; font-size: 0.7rem;'>[Duplicate]</span>"

        action_btn = pn.widgets.Button(
            name="⋯",
            button_type="light",
            width=24,
            margin=(2, 0, 0, 2),
            styles={"font-size": "0.75rem", "background": "transparent", "border": "none"},
        )

        def on_action_click(_event: Any) -> None:
            if self.on_dataset_action_requested:
                self.on_dataset_action_requested(ds_id)

        action_btn.on_click(on_action_click)

        return pn.Row(
            cb,
            pn.pane.HTML(warn_html, margin=(4, 0, 0, 0)),
            item_btn,
            pn.pane.HTML(f"{dup_badge} {tech_pill}", margin=(4, 2, 0, 0)),
            action_btn,
            sizing_mode="stretch_width",
            margin=(0, 0, 2, 0),
        )

    def _matches_tech_filter(self, tech: str) -> bool:
        """Check if technique matches the active filter."""
        f = self.technique_filter.lower()
        if f == "all":
            return True
        t = tech.lower()
        if f in ["cycling", "cyc"]:
            return t in ["cycling", "mb", "gcpl"]
        if f in ["peis", "eis"]:
            return t in ["peis", "geis", "eis"]
        if f == "ocv":
            return t in ["ocv", "wait"]
        return False

    def panel(self) -> pn.Column:
        """Return the Panel view."""
        return self._panel
