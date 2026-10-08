"""DATA (Left) Panel: Catalog Sidebar component for Kabal.

Per PRD Section 11.1 and UX redesign:
- DATA (left): collapsible, resizable (min ~280 px, default ~360 px).
- Search box: searches notebook ID, batch, cell, start date.
- 'Group by' selector: Batch (default), Cell, Date, None.
- Collapsible groups: Experiments without batch grouped under "No batch".
- ONE ROW PER EXPERIMENT (not per file):
  - Checkbox (add to comparison)
  - Display label: strictly notebook_id · cell or batch · cell (NEVER filename tokens)
  - Start date: experiment start date (not import date)
  - Status icons: ⚠ missing mass, 📄 N linked files
  - Click row = inspect in Metadata tab (visibly highlighted: kabal-exp-row-active)
  - Hover = full tooltip with metadata
- Filters section below (technique, cell role, duplicates toggle).
"""

from __future__ import annotations

import logging
from typing import Any

import panel as pn
import param

from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)


def format_experiment_row_label(exp: dict[str, Any]) -> str:
    """Format clean row label: strictly {notebook_id} · {cell} or {batch} · {cell}.

    Data Rule 1: Display names and rows NEVER contain values from filenames
    other than batch and cell_id.
    """
    nb = exp.get("notebook_id")
    batch = exp.get("batch")
    cell = exp.get("cell_id")
    exp_id = exp.get("experiment_id", "")

    if nb and cell:
        return f"{nb} · {cell}"
    if nb:
        return nb
    if batch and cell:
        return f"{batch} · {cell}"
    if cell:
        return cell
    if batch:
        return batch
    return f"Exp {exp_id}"


class CatalogSidebar(param.Parameterized):
    """Left DATA panel for searching, grouping, and selecting experiments."""

    catalog = param.Parameter(default=None)
    selected_dataset_ids = param.List(default=[])
    compared_experiment_ids = param.List(default=[])
    active_experiment_id = param.String(default="")
    inspector_item_id = param.String(default="")
    inspector_item_type = param.String(default="")
    show_duplicates = param.Boolean(default=False)
    search_query = param.String(default="")
    group_by = param.String(default="Batch")
    technique_filter = param.String(default="All")
    cell_role_filter = param.String(default="All")
    is_collapsed = param.Boolean(default=False)

    on_selection_changed = param.Parameter(default=None)
    on_inspector_changed = param.Parameter(default=None)
    on_import_requested = param.Parameter(default=None)
    on_delete_experiment_requested = param.Parameter(default=None)
    on_dataset_action_requested = param.Parameter(default=None)
    on_collapse_toggled = param.Parameter(default=None)

    def __init__(self, catalog: CatalogManager | None = None, **params: Any) -> None:
        super().__init__(catalog=catalog, **params)
        self._panel = pn.Column(
            sizing_mode="stretch_height",
            width=320,
            styles={
                "min-width": "320px",
                "max-width": "320px",
                "width": "320px",
                "font-size": "14px",
                "background-color": "#ffffff",
                "border-right": "1px solid #e4e4e7",
                "padding": "12px",
                "overflow-y": "auto",
            },
            css_classes=["kabal-data-panel"],
        )
        self._checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        self.build_ui()

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update active catalog and rebuild sidebar tree."""
        self.catalog = catalog
        self.rebuild_tree()

    def toggle_collapsed(self) -> None:
        """Toggle collapsed state between thin 44px strip and full library width."""
        self.is_collapsed = not self.is_collapsed
        self.build_ui()
        if self.on_collapse_toggled:
            self.on_collapse_toggled(self.is_collapsed)

    def build_ui(self) -> None:
        """Initialize search, grouping, filters, and experiments tree."""
        self._panel.clear()

        if self.is_collapsed:
            self._panel.width = 44
            self._panel.styles = {
                "min-width": "44px",
                "max-width": "44px",
                "width": "44px",
                "background-color": "#f8fafc",
                "border-right": "1px solid #e4e4e7",
                "padding": "10px 4px",
                "align-items": "center",
                "overflow": "hidden",
            }
            expand_btn = pn.widgets.Button(
                name="▶",
                button_type="default",
                width=32,
                styles={"font-size": "0.85rem"},
                css_classes=["kabal-library-expand-btn"],
            )
            expand_btn.on_click(lambda _e: self.toggle_collapsed())

            vertical_label = pn.pane.HTML(
                "<div style='writing-mode: vertical-rl; transform: rotate(180deg); color: #64748b; "
                "font-weight: 700; font-size: 11px; text-transform: uppercase; letter-spacing: 1px; "
                "margin-top: 18px; user-select: none;'>Library</div>"
            )
            self._panel.extend([expand_btn, vertical_label])
            return

        self._panel.width = 320
        self._panel.styles = {
            "min-width": "320px",
            "max-width": "320px",
            "width": "320px",
            "font-size": "14px",
            "background-color": "#ffffff",
            "border-right": "1px solid #e4e4e7",
            "padding": "12px",
            "overflow-y": "auto",
        }

        # Header with Library title and collapse button
        collapse_btn = pn.widgets.Button(
            name="◀",
            button_type="default",
            width=32,
            styles={"font-size": "0.85rem"},
            css_classes=["kabal-library-collapse-btn"],
        )
        collapse_btn.on_click(lambda _e: self.toggle_collapsed())

        header_row = pn.Row(
            pn.pane.HTML("<h4 style='margin:0; color:#1f3a5f; font-weight: 700; font-size: 15px;'>Library</h4>"),
            pn.Spacer(),
            collapse_btn,
            sizing_mode="stretch_width",
            margin=(0, 0, 10, 0),
        )

        # 1. Search Box
        self.search_input = pn.widgets.TextInput(
            placeholder="Search notebook, batch, cell, date...",
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )

        def on_search(event: Any) -> None:
            self.search_query = event.new.strip()
            self.rebuild_tree()

        self.search_input.param.watch(on_search, "value")

        # 2. Group By Selector
        self.group_by_select = pn.widgets.Select(
            name="Group by",
            options=["Batch", "Cell", "Date", "None"],
            value=self.group_by,
            sizing_mode="stretch_width",
            margin=(0, 0, 10, 0),
        )

        def on_group_by_change(event: Any) -> None:
            self.group_by = event.new
            self.rebuild_tree()

        self.group_by_select.param.watch(on_group_by_change, "value")

        # 3. Experiments Tree / List Container
        self.tree_container = pn.Column(
            sizing_mode="stretch_width",
            margin=(0, 0, 10, 0),
        )

        # 4. Filters Section (Below)
        self.tech_filter_select = pn.widgets.Select(
            name="Technique",
            options=["All", "cycling", "eis", "cv", "ocv"],
            value=self.technique_filter,
            sizing_mode="stretch_width",
        )

        def on_tech_filter(event: Any) -> None:
            self.technique_filter = event.new
            self.rebuild_tree()

        self.tech_filter_select.param.watch(on_tech_filter, "value")

        self.role_filter_select = pn.widgets.Select(
            name="Cell Role",
            options=["All", "active", "control"],
            value=self.cell_role_filter,
            sizing_mode="stretch_width",
        )

        def on_role_filter(event: Any) -> None:
            self.cell_role_filter = event.new
            self.rebuild_tree()

        self.role_filter_select.param.watch(on_role_filter, "value")

        self.dup_switch = pn.widgets.Switch(
            name="Show Duplicates",
            value=self.show_duplicates,
            width=40,
        )

        def on_dup_toggle(event: Any) -> None:
            self.show_duplicates = event.new
            self.rebuild_tree()

        self.dup_switch.param.watch(on_dup_toggle, "value")

        filters_card = pn.Card(
            self.tech_filter_select,
            self.role_filter_select,
            pn.Row(
                pn.pane.HTML("<small style='color: #64748b; font-size: 0.8rem;'>Include duplicate files</small>", margin=(4, 5, 0, 0)),
                self.dup_switch,
                margin=(5, 0, 0, 0),
            ),
            title="Filters",
            collapsed=True,
            sizing_mode="stretch_width",
            header_background="#f8fafc",
            header_color="#334155",
            margin=(0, 0, 10, 0),
        )

        self._panel.extend([
            header_row,
            self.search_input,
            self.group_by_select,
            self.tree_container,
            filters_card,
        ])
        self.rebuild_tree()

    def set_active_experiment(self, exp_id: str) -> None:
        """Mark an experiment as actively inspected and highlight its row."""
        self.active_experiment_id = exp_id
        self.inspector_item_id = exp_id
        self.inspector_item_type = "experiment"
        self.rebuild_tree()

    def toggle_comparison(self, exp_id: str, is_compared: bool) -> None:
        """Add or remove an experiment from the comparison set."""
        curr = list(self.compared_experiment_ids)
        if is_compared and exp_id not in curr:
            curr.append(exp_id)
        elif not is_compared and exp_id in curr:
            curr.remove(exp_id)
        self.compared_experiment_ids = curr
        self._update_selected_dataset_ids()

    @property
    def selected_comparison_experiment_ids(self) -> list[str]:
        """List of experiment IDs currently selected for comparison."""
        return list(self.compared_experiment_ids)

    def clear_comparison(self) -> None:
        """Clear all experiments from comparison."""
        self.compared_experiment_ids = []
        for chk in self._checkbox_map.values():
            chk.value = False
        self._update_selected_dataset_ids()

    def _update_selected_dataset_ids(self) -> None:
        """Derive selected_dataset_ids from compared_experiment_ids and notify listeners."""
        if not self.catalog:
            self.selected_dataset_ids = []
            return

        ds_ids = []
        for exp_id in self.compared_experiment_ids:
            exp = self.catalog.get_experiment(exp_id)
            if not exp:
                continue
            if exp.get("merged_dataset_id"):
                ds_ids.append(exp["merged_dataset_id"])
            else:
                members = self.catalog.get_experiment_members(exp_id)
                for m in members:
                    if not m.get("is_duplicate"):
                        ds_ids.append(m["dataset_id"])

        self.selected_dataset_ids = ds_ids
        if self.on_selection_changed:
            self.on_selection_changed(self.selected_dataset_ids)

    def rebuild_tree(self) -> None:
        """Re-render experiment rows grouped according to user preference."""
        self.tree_container.clear()
        self._checkbox_map.clear()

        if not self.catalog:
            self.tree_container.append(
                pn.pane.Markdown(
                    "*No project loaded. Use New Project or Open Project.*",
                    styles={"color": "#64748b", "font-style": "italic", "padding": "10px"},
                )
            )
            return

        # Fetch experiments matching search
        all_experiments = self.catalog.search_experiments(query=self.search_query)

        # Apply technique and cell role filters
        filtered_experiments = []
        for exp in all_experiments:
            exp_id = exp["experiment_id"]
            members = self.catalog.get_experiment_members(exp_id)

            role = (exp.get("cell_role") or "active").lower()
            role_ok = (self.cell_role_filter == "All") or (role == self.cell_role_filter.lower())

            for m in members:
                ds = self.catalog.get_dataset(m["dataset_id"])
                if not ds:
                    continue
                tech = (ds.get("technique") or "unknown").lower()
                tech_ok = (self.technique_filter == "All") or (tech == self.technique_filter.lower())
                if tech_ok and role_ok:
                    matches_filter = True
                    break

            if matches_filter or (not members and self.technique_filter == "All" and self.cell_role_filter == "All"):
                filtered_experiments.append(exp)

        if not filtered_experiments:
            self.tree_container.append(
                pn.pane.Markdown(
                    "*No matching experiments found.*",
                    styles={"color": "#64748b", "font-style": "italic", "padding": "10px"},
                )
            )
            return

        # Auto-select first experiment if none active
        if not self.active_experiment_id and filtered_experiments:
            self.active_experiment_id = filtered_experiments[0]["experiment_id"]
            self.inspector_item_id = self.active_experiment_id
            self.inspector_item_type = "experiment"

        # Grouping
        if self.group_by == "Batch":
            groups: dict[str, list[dict[str, Any]]] = {}
            for exp in filtered_experiments:
                raw_b = exp.get("batch")
                b = raw_b.strip() if isinstance(raw_b, str) and raw_b.strip() else "No batch"
                groups.setdefault(b, []).append(exp)

            # Render batch groups
            for group_name in sorted(groups.keys(), key=lambda x: (x == "No batch", x)):
                exps = groups[group_name]
                card = self._render_group_card(f"📁 Batch: {group_name}", exps)
                self.tree_container.append(card)

        elif self.group_by == "Cell":
            groups: dict[str, list[dict[str, Any]]] = {}
            for exp in filtered_experiments:
                c = exp.get("cell_id") or "No cell"
                groups.setdefault(c, []).append(exp)

            for group_name in sorted(groups.keys(), key=lambda x: (x == "No cell", x)):
                exps = groups[group_name]
                card = self._render_group_card(f"🔬 Cell: {group_name}", exps)
                self.tree_container.append(card)

        elif self.group_by == "Date":
            groups: dict[str, list[dict[str, Any]]] = {}
            for exp in filtered_experiments:
                d = exp.get("start_date") or "No date"  # Rule 4: experiment start date
                groups.setdefault(d, []).append(exp)

            for group_name in sorted(groups.keys(), key=lambda x: (x == "No date", x)):
                exps = groups[group_name]
                card = self._render_group_card(f"📅 Date: {group_name}", exps)
                self.tree_container.append(card)

        else:  # None: flat list
            flat_rows = [self._render_experiment_row(exp) for exp in filtered_experiments]
            self.tree_container.extend(flat_rows)

    def _render_group_card(self, title: str, exps: list[dict[str, Any]]) -> pn.Card:
        """Render a collapsible group card containing experiment rows."""
        rows = [self._render_experiment_row(exp) for exp in exps]
        card_title = f"{title} ({len(exps)})"
        return pn.Card(
            *rows,
            title=card_title,
            collapsed=False,
            header_background="#f8fafc",
            header_color="#1e293b",
            sizing_mode="stretch_width",
            margin=(0, 0, 6, 0),
        )

    def _render_experiment_row(self, exp: dict[str, Any]) -> pn.Row:
        """Render a single EXPERIMENT row with two lines (Rule 6).

        Components:
        - Checkbox inside row (toggle comparison)
        - Line 1: strictly notebook_id · cell or batch · cell
        - Line 2: start date (experiment start date) + status icons (⚠ missing mass, 📄 N files)
        - Whole row clickable = inspect in Metadata (kabal-exp-row-active highlight)
        """
        exp_id = exp["experiment_id"]
        is_active = (exp_id == self.active_experiment_id)
        is_compared = (exp_id in self.compared_experiment_ids)

        clean_label = format_experiment_row_label(exp)
        start_date = exp.get("start_date") or "—"  # Rule 4: start date

        members = self.catalog.get_experiment_members(exp_id) if self.catalog else []
        file_count = len(members)

        # Check for missing mass on the experiment (Part A)
        is_control = (exp.get("cell_role") or "active") == "control"
        active_mass = exp.get("active_mass_g")
        has_missing_mass = (not is_control) and (active_mass is None or active_mass <= 0)

        # Status text for line 2
        status_parts = [start_date]
        if has_missing_mass:
            status_parts.append("⚠ Missing mass")
        status_parts.append(f"📄 {file_count}")
        line2_str = " · ".join(status_parts)

        # Comparison Checkbox inside row
        chk = pn.widgets.Checkbox(
            value=is_compared,
            width=22,
            margin=(6, 6, 0, 2),
        )
        self._checkbox_map[exp_id] = chk

        def on_chk_change(event: Any, eid=exp_id) -> None:
            self.toggle_comparison(eid, event.new)

        chk.param.watch(on_chk_change, "value")

        # Two-line clickable button covering the row
        exp_btn = pn.widgets.Button(
            name=f"{clean_label}\n{line2_str}",
            button_type="default",
            sizing_mode="stretch_width",
            styles={
                "text-align": "left",
                "font-size": "13px",
                "font-weight": "600" if is_active else "400",
                "background": "transparent",
                "border": "none",
                "padding": "3px 6px",
                "white-space": "pre-line",
                "line-height": "1.35",
                "height": "auto",
                "color": "#1f3a5f" if is_active else "#0f172a",
            },
        )

        def on_exp_click(_event: Any, eid=exp_id) -> None:
            self.set_active_experiment(eid)
            if self.on_inspector_changed:
                self.on_inspector_changed(eid, "experiment")

        exp_btn.on_click(on_exp_click)

        row_classes = ["kabal-exp-row"]
        if is_active:
            row_classes.append("kabal-exp-row-active")

        row = pn.Row(
            chk,
            exp_btn,
            sizing_mode="stretch_width",
            css_classes=row_classes,
            styles={
                "align-items": "flex-start",
                "cursor": "pointer",
            },
            margin=(0, 0, 3, 0),
        )
        return row


    def panel(self) -> pn.Column:
        """Return Panel representation."""
        return self._panel
