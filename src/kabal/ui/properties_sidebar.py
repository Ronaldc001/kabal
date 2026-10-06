"""Properties Sidebar component for Kabal.

Per PRD Section 11 and UX redesign:
- PROPERTIES (right): collapsible panel with parameters and actions for the active selection.
- Scope for Metadata/Data tabs:
  - Active experiment overview / stats (ID, Notebook, Batch, Cell, Start Date, Linked Files, etc.)
  - Actions:
    - 'Reprocess Experiment' (rebuild merged dataset cache, re-verify segmentation).
    - 'Replace File...' (choose new file for a member dataset, reprocess, preserve confirmed fields).
  - Explicitly NO export features yet (Phase 5).
"""

from __future__ import annotations

import logging
from typing import Any

import panel as pn
import param

from kabal.storage.catalog import CatalogManager

logger = logging.getLogger(__name__)


class PropertiesSidebar(param.Parameterized):
    """Right-side collapsible properties and actions panel."""

    catalog = param.Parameter(default=None)
    active_experiment_id = param.String(default="")
    is_collapsed = param.Boolean(default=False)

    on_reprocess_requested = param.Parameter(default=None)
    on_replace_file_requested = param.Parameter(default=None)

    def __init__(self, catalog: CatalogManager | None = None, **params: Any) -> None:
        super().__init__(catalog=catalog, **params)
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

    def set_active_experiment(self, exp_id: str) -> None:
        """Update active experiment and refresh properties."""
        self.active_experiment_id = exp_id
        self.build_ui()

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update catalog and refresh properties."""
        self.catalog = catalog
        self.build_ui()

    def toggle_collapsed(self) -> None:
        """Toggle collapsed state."""
        self.is_collapsed = not self.is_collapsed
        self.build_ui()

    def build_ui(self) -> None:
        """Render properties panel content."""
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

        header_row = pn.Row(
            pn.pane.HTML("<h4 style='margin:0; color:#1f3a5f;'>Properties</h4>"),
            pn.Spacer(),
            collapse_btn,
            sizing_mode="stretch_width",
            margin=(0, 0, 10, 0),
        )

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

        # Actions Card: Reprocess and Replace File only (PRD scope)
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

        # Replace file select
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
