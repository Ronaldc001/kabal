"""Metadata Editor and Inspector for Kabal.

Per PRD Section 11.4, Phase 4 specifications, and Phase 5 UX redesign:
- Cell-level metadata belongs to the EXPERIMENT (Single physical cell = one set of cell metadata).
- Form layout in clean 2-3 column grid with sections:
  - Identification (notebook ID, batch, cell ID, channel)
  - Cell (active mass, composite mass, active fraction, area, theoretical capacity, nominal capacity, cell role)
  - Notes (user notes + read-only file header comment)
  - Files (list of member files, format evidence, duplicates, replace action)
  - Danger Zone (Delete experiment)
- Visual indicators & styling:
  - One label per field; suggestion/status as small text underneath (no duplicate labels).
  - RED: Missing and required by an analysis (active mass always RED when missing).
  - AMBER: Suggestion from file header/filename, not yet confirmed; adjacent [Confirm] button.
  - NORMAL: Confirmed or entered by user.
  - Auto-saving on Enter/blur with auto-dismissing toast notifications (3-4 s).
  - Conflict warning banner when member files disagree on metadata (with one-click adopt buttons).
  - Sample field hidden for now (batch + experiment cover it).
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn
import param

from kabal.core import reference_electrode as rel
from kabal.core.requirements import get_field_status
from kabal.storage.catalog import CatalogManager
from kabal.ui.empty_state import empty_state_html
from kabal.ui.reference_picker import ReferencePicker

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
    font-size: 14px !important;
    background-color: var(--kabal-bg) !important;
    color: var(--kabal-text) !important;
}

/* Monospace numeric values */
.kabal-mono, code, pre, .bk-input[type="number"], .kabal-numeric, .bk-root table td:nth-child(n+2) {
    font-family: var(--font-mono) !important;
}

/* Suppress ONLY the disconnect notification toast from Bokeh & Panel */
.notyf__toast.notyf__disconnect,
.notyf__disconnect {
    display: none !important;
}

/* Typography Scale */
.kabal-page-title {
    font-family: var(--font-ui);
    font-size: 18px !important;
    font-weight: 700 !important;
    color: #0f172a !important;
    margin: 0 0 12px 0 !important;
}

.kabal-section-header {
    font-family: var(--font-ui);
    font-size: 16px !important;
    font-weight: 600 !important;
    color: #1f3a5f !important;
    margin: 18px 0 10px 0 !important;
    padding-bottom: 4px;
    border-bottom: 1px solid #e4e4e7;
}

.bk-root label, .bk-input-group label {
    font-family: var(--font-ui) !important;
    font-size: 12px !important;
    font-weight: 500 !important;
    color: #71717a !important;
    text-transform: uppercase !important;
    letter-spacing: 0.04em !important;
    margin-bottom: 4px !important;
}

.kabal-field-subtext {
    font-family: var(--font-ui);
    font-size: 11px !important;
    color: #71717a;
    margin-top: 3px;
    line-height: 1.3;
}
.kabal-field-subtext-amber {
    color: #d97706 !important;
    font-weight: 500;
}
.kabal-field-subtext-red {
    color: #dc2626 !important;
    font-weight: 500;
}
.kabal-field-subtext-normal {
    color: #16a34a !important;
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

/* Toggle and Segmented Button Groups: active = ink blue with white text and checkmark, inactive = white with grey outline */
.bk-btn-group {
    display: inline-flex !important;
    width: 100% !important;
    border-radius: 6px !important;
    overflow: hidden !important;
}

.bk-btn-group .bk-btn,
.bk-btn-group button {
    background-color: #ffffff !important;
    color: #475569 !important;
    border: 1px solid #d1d5db !important;
    font-weight: 500 !important;
    font-size: 0.85rem !important;
    box-shadow: none !important;
    transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease !important;
}

.bk-btn-group .bk-btn:hover:not(.bk-active),
.bk-btn-group button:hover:not(.bk-active) {
    background-color: #f1f5f9 !important;
    color: #1e293b !important;
}

.bk-btn-group .bk-btn.bk-active,
.bk-btn-group button.bk-active {
    background-color: #1f3a5f !important;
    border-color: #1f3a5f !important;
    color: #ffffff !important;
    font-weight: 600 !important;
}

.bk-btn-group .bk-btn.bk-active::before,
.bk-btn-group button.bk-active::before {
    content: "✓ " !important;
    margin-right: 3px !important;
    font-weight: 700 !important;
    color: #ffffff !important;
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

/* Form field containers with status borders */
.kabal-field-container {
    margin-bottom: 8px;
    padding: 6px 8px;
    border-radius: 6px;
    background: #ffffff;
    border: 1px solid #e4e4e7;
    box-sizing: border-box;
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

/* Real-time saved indicator (for inline fallbacks) */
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

/* Template Modal styling */
#pn-Modal, fast-dialog#pn-Modal, .pn-modal {
    --dialog-width: min(85vw, 1100px) !important;
    --dialog-height: min(85vh, 900px) !important;
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    border-radius: 0 !important;
    z-index: 10001 !important; /* above the full-screen views (10000): the add-to-dashboard dialog opens from them */
}

/* Fast-dialog internal control is the single dialog surface */
fast-dialog#pn-Modal::part(control) {
    background: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    border-radius: 8px !important;
    box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.25) !important;
    width: min(85vw, 1100px) !important;
    height: min(85vh, 900px) !important;
    max-height: min(85vh, 900px) !important;
    min-height: 520px !important;
    display: flex !important;
    flex-direction: column !important;
    overflow: hidden !important;
    padding: 0 !important;
    box-sizing: border-box !important;
}

/* Non-webcomponent or fallback single dialog surface */
div#pn-Modal > .pn-modal-content {
    background: #ffffff !important;
    border: 1px solid #cbd5e1 !important;
    border-radius: 8px !important;
    box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.25) !important;
}

.pn-modal-content {
    display: flex !important;
    flex-direction: column !important;
    width: 100% !important;
    height: 100% !important;
    max-height: 100% !important;
    min-height: 0 !important;
    flex: 1 1 auto !important;
    overflow: hidden !important;
    padding: 0 !important;
    margin: 0 !important;
    background: transparent !important;
    border: none !important;
    box-sizing: border-box !important;
}

.pn-modal-content > .bk-root,
.pn-modal-content > .bk-root > .bk-panel-models-layout-Column {
    width: 100% !important;
    height: 100% !important;
    min-height: 0 !important;
    flex: 1 1 auto !important;
    display: flex !important;
    flex-direction: column !important;
    overflow: hidden !important;
    box-sizing: border-box !important;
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

/* DATA (Left) Panel & Experiment Rows */
.kabal-data-panel {
    min-width: 280px !important;
}

#sidebar, .bk-sidebar, .sidebar {
    min-width: 280px !important;
    max-width: 650px;
    resize: horizontal;
    overflow-x: hidden !important;
    overflow-y: auto !important;
}

.kabal-exp-row {
    font-size: 14px !important;
    padding: 4px 6px;
    border-radius: 4px;
    border: 1px solid transparent;
    transition: background 0.15s, border-color 0.15s;
    cursor: pointer;
    margin-bottom: 3px;
}

.kabal-exp-row:hover {
    background: #f1f5f9;
}

.kabal-exp-row-active {
    background: #eef4ff !important;
    border: 1px solid #bfdbfe !important;
    border-left: 4px solid #1f3a5f !important;
    font-weight: 600;
}
"""


#: The form is drawn inside Panel's shadow roots, where the page-level rules above do not reach; :func:`polish_form` attaches these
#: per-component stylesheets instead (docs/ui_style.md: 8 px grid, muted 12 px help, accent headings, amber = from the file name).
FORM_HEADING_CSS = """
.kabal-section-header { font-size: 15px; font-weight: 700; color: #1f3a5f; line-height: 1.3; letter-spacing: 0;
  margin: 16px 0 0 0; padding: 0 0 4px 0; border-bottom: 1px solid #e3e1dc; text-transform: none; }
"""
FORM_HELP_CSS = """
.kabal-field-subtext { font-size: 12px; line-height: 1.35; color: #5b5e64; font-weight: 400; margin: 0; }
.kabal-field-subtext-amber { color: #7c4a03; }
.kabal-field-subtext-red { color: #b91c1c; }
.kabal-field-subtext-normal { color: #5b5e64; }
"""
FORM_TITLE_CSS = ".kabal-page-title { font-size: 12px; color: #5b5e64; margin: 0; } .kabal-page-title code { font-size: 12px; }"
FIELD_BOX_CSS = """
:host(.kabal-field-container) { border: 1px solid #e3e1dc; border-radius: 6px; background: #ffffff; padding: 0 0 8px 0;
  box-sizing: border-box; }
:host(.kabal-field-amber) { border-color: #d9a441; background: #fffbeb; }
:host(.kabal-field-red) { border-color: #dc2626; background: #fef2f2; }
"""
#: a field's ✓ Confirm: small (S, 28 px) and outlined, so the value, not the button, draws the eye
CONFIRM_CSS = """
.bk-btn { height: 28px !important; min-height: 28px !important; padding: 0 8px !important; font-size: 12px !important;
  font-weight: 500 !important; background: #ffffff !important; color: #7c4a03 !important; border: 1px solid #8a8f98 !important;
  border-radius: 6px !important; box-shadow: none !important; }
.bk-btn:hover { background: #fef3c7 !important; }
"""
CONFIRM_ALL_CSS = """
.bk-btn { height: 32px !important; padding: 0 12px !important; font-size: 13px !important; font-weight: 600 !important;
  background: #fef3c7 !important; color: #7c4a03 !important; border: 1px solid #d9a441 !important; border-radius: 6px !important;
  box-shadow: none !important; }
.bk-btn:hover { background: #fde68a !important; }
"""
CONFIRM_LABEL = "✓ Confirm"


def polish_form(
    elements: list[Any], confirm_all: pn.widgets.Button, on_confirm_all: Callable[[list[pn.widgets.Button]], None]
) -> list[pn.widgets.Button]:
    """Style the built form and wire "Confirm all": group names become section headings, help texts sit small and muted directly
    under their own field (inside its box), each field's ✓ Confirm becomes a small outline button. ``confirm_all`` is shown when more
    than one field waits for a confirmation. Returns the pending ✓ Confirm buttons."""
    pending: list[pn.widgets.Button] = []
    seen: set[int] = set()
    for el in elements:
        for obj in el.select() if hasattr(el, "select") else [el]:
            if id(obj) in seen:
                continue
            seen.add(id(obj))
            if isinstance(obj, pn.pane.HTML):
                text = str(obj.object or "")
                if "kabal-section-header" in text:
                    obj.stylesheets = [*obj.stylesheets, FORM_HEADING_CSS]
                    obj.margin = (0, 10, 8, 10)
                    obj.sizing_mode = "stretch_width"
                elif "kabal-page-title" in text:
                    obj.stylesheets = [*obj.stylesheets, FORM_TITLE_CSS]
                    obj.margin = (0, 10, 8, 10)
                elif "kabal-field-subtext" in text:
                    obj.stylesheets = [*obj.stylesheets, FORM_HELP_CSS]
                    obj.margin = (0, 10, 0, 10)  # directly under its field
            elif isinstance(obj, pn.Column) and "kabal-field-container" in (obj.css_classes or []):
                obj.stylesheets = [*obj.stylesheets, FIELD_BOX_CSS]
                obj.margin = (0, 0, 8, 0)
                for child in obj.objects:  # a help pane that is empty now (filled later) gets the style too
                    if isinstance(child, pn.pane.HTML) and "kabal-section-header" not in str(child.object or ""):
                        child.stylesheets = [*child.stylesheets, FORM_HELP_CSS]
                        child.margin = (0, 10, 0, 10)
            elif isinstance(obj, pn.widgets.Button) and obj.name == CONFIRM_LABEL:
                obj.button_type = "default"
                obj.button_style = "outline"
                obj.width = 84
                obj.stylesheets = [*obj.stylesheets, CONFIRM_CSS]
                obj.margin = (26, 10, 0, 0)  # level with the input box (its label sits above)
                if obj.visible and not obj.disabled:
                    pending.append(obj)
    confirm_all.visible = len(pending) > 1
    confirm_all.name = f"✓ Confirm all suggestions ({len(pending)})"
    confirm_all.on_click(lambda _e: on_confirm_all(list(pending)))
    return pending


class MetadataEditor(param.Parameterized):
    """Panel component for inspecting and editing experiment-level and file metadata."""

    catalog = param.Parameter(default=None)
    selected_id = param.String(default="")
    selected_type = param.String(default="")  # "experiment" or "dataset"
    active_plot_type = param.String(default="nominal_profile")

    on_change_callback = param.Parameter(default=None)
    on_delete_experiment_callback = param.Parameter(default=None)
    on_delete_dataset_callback = param.Parameter(default=None)
    on_replace_file_callback = param.Parameter(default=None)
    on_reprocess_experiment_callback = param.Parameter(default=None)

    def __init__(self, catalog: CatalogManager | None = None, **params: Any) -> None:
        super().__init__(catalog=catalog, **params)
        # no scroll or padding of its own: it lives in the Edit Experiment Info drawer, which scrolls and pads (ui/drawer.py)
        self._panel = pn.Column(
            sizing_mode="stretch_width",
            margin=0,
            styles={"box-sizing": "border-box", "max-height": "none"},
        )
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

    def set_selection(self, item_id: str, item_type: str, focus: str | None = None) -> None:
        """Update the active inspector selection."""
        self.selected_id = item_id
        self.selected_type = item_type
        self.focus_target = focus
        self.refresh()

    def set_active_plot_type(self, plot_type: str) -> None:
        """Update active plot type to evaluate conditional required fields."""
        self.active_plot_type = plot_type
        self.refresh()

    def _show_toast(self, message: str = "Saved ✓") -> None:
        """Display an auto-dismissing toast notification (3-4 s)."""
        if getattr(self, "_bulk_confirm", False):
            return  # "Confirm all" shows one toast at the end
        if getattr(pn.state, "notifications", None) is not None:
            pn.state.notifications.success(message, duration=3500)

    def refresh(self) -> None:
        """Re-render the editor based on current selection."""
        if getattr(self, "_bulk_confirm", False):
            return  # "Confirm all" redraws once at the end
        self._panel.clear()

        if not self.catalog:
            self._panel.append(
                pn.Card(
                    pn.pane.HTML(
                        empty_state_html(
                            "folder", "No project loaded", "Create or open a .batdb project from the File menu to view and edit metadata.", height="200px"
                        ),
                    ),
                    title="Metadata Editor",
                    sizing_mode="stretch_width",
                    margin=(20, 20),
                )
            )
            return

        if not self.selected_id:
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
        if self.selected_type == "dataset":
            # Map dataset to its parent experiment (cell metadata belongs to the experiment)
            row = self.catalog.con.execute(
                "SELECT experiment_id FROM experiment_members WHERE dataset_id = ? LIMIT 1",
                [self.selected_id],
            ).fetchone()
            if row:
                exp_id = row[0]

        exp = self.catalog.get_experiment(exp_id)
        if not exp:
            self._panel.append(pn.pane.Alert(f"Experiment {exp_id} not found.", alert_type="danger"))
            return

        self._render_experiment_form(exp)

    def _render_experiment_form(self, exp: dict[str, Any]) -> None:
        """Render experiment-level metadata form in 2-3 column grid per Part B."""
        exp_id = exp["experiment_id"]

        # ---------------------------------------------------------
        # Header: Title & Display Name
        # ---------------------------------------------------------
        page_title = pn.pane.HTML(
            f"<div class='kabal-page-title'>Experiment: <code>{exp_id}</code></div>",
            margin=(0, 0, 8, 0),
        )

        from kabal.core.linking import _fields, _parts_label, display_name_override, file_read_name

        computed_label = _parts_label(_fields(exp)) or f"Experiment {exp_id}"
        current_override = display_name_override(exp)
        from_file = file_read_name(exp)  # read from a file, not confirmed: NOT a display name (the user's answer of 2026-11-19)

        name_input = pn.widgets.TextInput(
            name="Display Name",
            value=current_override,
            placeholder=computed_label,
            sizing_mode="stretch_width",
        )

        def on_name_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else ""
            self.catalog.update_experiment(
                exp_id, name=new_val, name_source="user" if new_val else "none", name_confirmed=bool(new_val)
            )
            self._show_toast("Display Name updated ✓")
            if self.on_change_callback:
                self.on_change_callback()

        name_input.param.watch(on_name_change, "value")
        name_file_row: list[Any] = []
        if from_file:
            use_btn = pn.widgets.Button(
                name="Use as display name", button_type="light", margin=(4, 0, 0, 0), css_classes=["kabal-name-from-file-use"],
                description="Confirm the name read from the file: it then labels this experiment in legends, titles and lists",
            )  # fmt: skip

            def on_use(_e: Any) -> None:
                self.catalog.update_experiment(exp_id, name=from_file, name_source="user", name_confirmed=True)
                self._show_toast("Display Name confirmed ✓")
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

            use_btn.on_click(on_use)
            # the button sits under the note (2026-11-23): side by side the row ran past the 420-px drawer (x = 549 at a 420-px window)
            name_file_row = [
                pn.Column(
                    pn.pane.HTML(
                        f"<div class='kabal-name-from-file' style='font-size:12px;color:#92400e;background:#fef3c7;border-radius:4px;"
                        f"padding:3px 8px;overflow-wrap:anywhere;'>Name read from the file: <b>{html.escape(from_file)}</b> (not used as "
                        f"the display name until you confirm it; labels show <b>{html.escape(computed_label)}</b>)</div>",
                        margin=0, sizing_mode="stretch_width",
                    ),
                    use_btn,
                    margin=(0, 0, 8, 0), sizing_mode="stretch_width", css_classes=["kabal-name-from-file-row"],
                )
            ]

        # ---------------------------------------------------------
        # Conflict Warnings Banner (Part A)
        # ---------------------------------------------------------
        conflict_elements = []
        conflicts = exp.get("conflict_warnings") or []
        if conflicts:
            conflict_items = []
            for w in conflicts:
                conflict_items.append(f"<li>{w}</li>")
            conflict_box = pn.pane.HTML(
                f"""
                <div style="background: #fffbeb; border: 1.5px solid #f59e0b; border-radius: 6px; padding: 10px 14px; margin-bottom: 12px;">
                    <div style="font-weight: 600; color: #b45309; font-size: 13px;">⚠️ Discrepancies Detected Among Member Files</div>
                    <ul style="margin: 6px 0 6px 18px; color: #78350f; font-size: 12px; line-height: 1.4;">
                        {"".join(conflict_items)}
                    </ul>
                    <div style="font-size: 11px; color: #92400e; font-style: italic;">
                        Please verify and confirm the desired values below. Confirming a value marks it as user-approved.
                    </div>
                </div>
                """,
                sizing_mode="stretch_width",
            )
            conflict_elements.append(conflict_box)

        # ---------------------------------------------------------
        # Section 1: Identification
        # ---------------------------------------------------------
        sec_ident_header = pn.pane.HTML("<div class='kabal-section-header'>Identification</div>")

        # 1.1 Lab Notebook ID
        notebook_id_val = exp.get("notebook_id") or ""
        notebook_input = pn.widgets.TextInput(
            name="Lab Notebook ID",
            value=notebook_id_val,
            placeholder="e.g. NB-2026-P42",
            css_classes=["kabal-notebook-input"],
            sizing_mode="stretch_width",
        )
        nb_warn_pane = pn.pane.HTML("", visible=False)

        focus_items = []
        if getattr(self, "focus_target", None) == "notebook_id":
            focus_items.append(
                pn.pane.HTML(
                    """
                    <script>
                    setTimeout(function() {
                        var el = document.querySelector('.kabal-notebook-input input');
                        if (el) {
                            el.focus();
                            el.scrollIntoView({behavior: 'smooth', block: 'center'});
                        }
                    }, 120);
                    </script>
                    """,
                    margin=0,
                )
            )
            self.focus_target = None
        elif getattr(self, "focus_target", None) in ("mass", "active_mass_g"):
            focus_items.append(
                pn.pane.HTML(
                    """
                    <script>
                    setTimeout(function() {
                        var el = document.querySelector('.kabal-mass-input input');
                        if (el) {
                            el.focus();
                            el.scrollIntoView({behavior: 'smooth', block: 'center'});
                        }
                    }, 120);
                    </script>
                    """,
                    margin=0,
                )
            )
            self.focus_target = None

        def on_notebook_id_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else None
            warn = self.catalog.check_notebook_id_duplicate(new_val or "", current_experiment_id=exp_id)
            if warn:
                nb_warn_pane.object = f"<div class='kabal-field-subtext kabal-field-subtext-amber'>⚠️ {warn}</div>"
                nb_warn_pane.visible = True
            else:
                nb_warn_pane.object = "<div class='kabal-field-subtext'>Project laboratory notebook reference</div>"
                nb_warn_pane.visible = True

            self.catalog.update_experiment(exp_id, notebook_id=new_val)
            self._show_toast()
            if self.on_change_callback:
                self.on_change_callback()

        notebook_input.param.watch(on_notebook_id_change, "value")
        if notebook_id_val:
            warn = self.catalog.check_notebook_id_duplicate(notebook_id_val, current_experiment_id=exp_id)
            if warn:
                nb_warn_pane.object = f"<div class='kabal-field-subtext kabal-field-subtext-amber'>⚠️ {warn}</div>"
                nb_warn_pane.visible = True
            else:
                nb_warn_pane.object = "<div class='kabal-field-subtext'>Project laboratory notebook reference</div>"
                nb_warn_pane.visible = True
        else:
            nb_warn_pane.object = "<div class='kabal-field-subtext'>Project laboratory notebook reference</div>"
            nb_warn_pane.visible = True

        nb_container = pn.Column(
            notebook_input,
            nb_warn_pane,
            *focus_items,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        # 1.2 Batch
        batch_val = exp.get("batch") or ""
        batch_confirmed = bool(exp.get("batch_confirmed"))
        batch_status, batch_desc = get_field_status("batch", exp)

        batch_input = pn.widgets.AutocompleteInput(
            name="Batch",
            value=batch_val,
            options=self.catalog.batch_names(),
            restrict=False,
            case_sensitive=False,
            min_characters=0,
            placeholder="e.g. B24 (type or pick an existing batch)",
            sizing_mode="stretch_width",
            css_classes=["kabal-batch-input"],
        )
        batch_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if batch_status == "AMBER" else "default",
            width=85,
            disabled=batch_confirmed or not batch_val,
            visible=batch_status == "AMBER",
            margin=(22, 0, 0, 5),
        )

        def on_batch_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else None
            self.catalog.update_experiment(
                exp_id,
                batch=new_val,
                batch_confirmed=bool(new_val),
                batch_source="user" if new_val else "none",
            )
            self._show_toast()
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
            self._show_toast("Batch confirmed ✓")
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        batch_confirm_btn.on_click(on_confirm_batch)
        batch_subtext = self._make_subtext(batch_status, batch_desc or "Synthesis batch identifier")
        batch_container = pn.Column(
            pn.Row(batch_input, batch_confirm_btn, sizing_mode="stretch_width"),
            batch_subtext,
            css_classes=["kabal-field-container", f"kabal-field-{batch_status.lower()}"],
            sizing_mode="stretch_width",
        )

        # 1.3 Cell ID (hardware)
        cell_val = exp.get("cell_id") or ""
        cell_confirmed = bool(exp.get("cell_id_confirmed"))
        cell_status, cell_desc = get_field_status("cell_id", exp)

        cell_input = pn.widgets.TextInput(
            name="Cell ID (hardware)",
            value=cell_val,
            placeholder="e.g. XCL08, ZQ3",
            sizing_mode="stretch_width",
        )
        cell_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if cell_status == "AMBER" else "default",
            width=85,
            disabled=cell_confirmed or not cell_val,
            visible=cell_status == "AMBER",
            margin=(22, 0, 0, 5),
        )

        def on_cell_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else None
            self.catalog.update_experiment(
                exp_id,
                cell_id=new_val,
                cell_id_confirmed=bool(new_val),
                cell_id_source="user" if new_val else "none",
            )
            self._show_toast()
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
            self._show_toast("Cell ID confirmed ✓")
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        cell_confirm_btn.on_click(on_confirm_cell)
        cell_subtext = self._make_subtext(cell_status, cell_desc or "Physical hardware cell identifier")
        cell_container = pn.Column(
            pn.Row(cell_input, cell_confirm_btn, sizing_mode="stretch_width"),
            cell_subtext,
            css_classes=["kabal-field-container", f"kabal-field-{cell_status.lower()}"],
            sizing_mode="stretch_width",
        )

        # 1.3b Composition (free text read from the file name, amber until confirmed; autocomplete from the project's compositions)
        from kabal.storage.xrd import XrdStore

        comp_val = exp.get("composition") or ""
        comp_confirmed = bool(exp.get("composition_confirmed"))
        comp_amber = bool(comp_val) and not comp_confirmed and exp.get("composition_source") == "filename"
        comp_missing = not comp_val  # nothing detected in the file name: amber "not detected" until the user types it
        comp_status = "AMBER" if (comp_amber or comp_missing) else "NORMAL"
        try:
            comp_options = XrdStore(self.catalog).composition_names()
        except Exception:
            logger.exception("Could not list the compositions")
            comp_options = []
        comp_input = pn.widgets.AutocompleteInput(
            name="Composition",
            value=comp_val,
            options=comp_options,
            restrict=False,
            min_characters=1,
            case_sensitive=False,
            placeholder="e.g. V2S3-Li2S_1-1M",
            sizing_mode="stretch_width",
            css_classes=["kabal-composition-input"],
        )
        comp_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if comp_amber else "default",
            width=85,
            visible=comp_amber,
            margin=(22, 0, 0, 5),
        )

        def on_comp_change(event: Any) -> None:
            from kabal.core.filename_tokens import match_composition

            new_val = " ".join((event.new or "").split()) or None
            if new_val:  # an existing spelling of the same composition is reused instead of making a second one
                new_val = match_composition(new_val, comp_options) or new_val
            self.catalog.update_experiment(
                exp_id,
                composition=new_val or "",
                composition_confirmed=bool(new_val),
                composition_source="user" if new_val else "none",
            )
            self._show_toast()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        comp_input.param.watch(on_comp_change, "value")

        def on_confirm_comp(_e: Any) -> None:
            self.catalog.update_experiment(
                exp_id, composition=comp_input.value.strip(), composition_confirmed=True, composition_source="user"
            )
            self._show_toast("Composition confirmed ✓")
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        comp_confirm_btn.on_click(on_confirm_comp)
        rate_note = (
            f" · C-rate in the file name: {exp['filename_c_rate']:g} C (information only)" if exp.get("filename_c_rate") else ""
        )
        comp_subtext = self._make_subtext(
            comp_status,
            (
                "Read from the file name, unconfirmed" if comp_amber
                else "Not detected in the file name: type it (e.g. 1-1M V2S3-Li2S)" if comp_missing
                else "Composition"
            ) + rate_note,
        )
        comp_container = pn.Column(
            pn.Row(comp_input, comp_confirm_btn, sizing_mode="stretch_width"),
            comp_subtext,
            css_classes=["kabal-field-container", f"kabal-field-{comp_status.lower()}"],
            sizing_mode="stretch_width",
        )

        # 1.4 Description
        desc_val = exp.get("description") or ""
        desc_input = pn.widgets.TextInput(
            name="Description",
            value=desc_val,
            placeholder="e.g. 1-1M, CTRL...",
            sizing_mode="stretch_width",
        )

        def on_desc_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else ""
            self.catalog.update_experiment(
                exp_id,
                description=new_val,
            )
            from kabal.core.linking import format_experiment_display_name, stored_custom_name

            if not stored_custom_name(exp):  # a typed or file-read name is kept; only a generated one follows the description
                new_name = format_experiment_display_name(
                    batch=exp.get("batch"),
                    cell_id=exp.get("cell_id"),
                    description=new_val,
                    notebook_id=exp.get("notebook_id"),
                    fallback=f"Experiment {exp_id}",
                )
                self.catalog.update_experiment(exp_id, name=new_name, name_source="none", name_confirmed=False)
            self._show_toast()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        desc_input.param.watch(on_desc_change, "value")
        desc_subtext = pn.pane.HTML(
            "<div class='kabal-field-subtext'>Filename experiment description (free-form)</div>"
        )
        desc_container = pn.Column(
            desc_input,
            desc_subtext,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        # 1.5 Potentiostat Channel
        channel_input = pn.widgets.TextInput(
            name="Potentiostat Channel",
            value=str(exp.get("channel") or ""),
            placeholder="e.g. 4",
            sizing_mode="stretch_width",
        )

        def on_channel_change(event: Any) -> None:
            self.catalog.update_experiment(exp_id, channel=event.new.strip() or None)
            self._show_toast()
            if self.on_change_callback:
                self.on_change_callback()

        channel_input.param.watch(on_channel_change, "value")
        chan_subtext = pn.pane.HTML("<div class='kabal-field-subtext'>Hardware channel on cycler</div>")
        channel_container = pn.Column(
            channel_input,
            chan_subtext,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        # 1.5 Start Date (Acquisition start date)
        start_date_val = exp.get("start_date") or ""
        start_date_confirmed = bool(exp.get("start_date_confirmed"))
        start_date_status, start_date_desc = get_field_status("start_date", exp)

        start_date_input = pn.widgets.TextInput(
            name="Start Date",
            value=start_date_val,
            placeholder="YYYY-MM-DD",
            sizing_mode="stretch_width",
        )
        start_date_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if start_date_status == "AMBER" else "default",
            width=85,
            disabled=start_date_confirmed or not start_date_val,
            visible=start_date_status == "AMBER",
            margin=(22, 0, 0, 5),
        )

        def on_start_date_change(event: Any) -> None:
            new_val = event.new.strip() if event.new else None
            self.catalog.update_experiment(
                exp_id,
                start_date=new_val,
                start_date_confirmed=bool(new_val),
                start_date_source="user" if new_val else "none",
            )
            self._show_toast()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        start_date_input.param.watch(on_start_date_change, "value")

        def on_confirm_start_date(_e: Any) -> None:
            if start_date_input.value:
                self.catalog.update_experiment(
                    exp_id,
                    start_date=start_date_input.value.strip(),
                    start_date_confirmed=True,
                    start_date_source="user",
                )
                self._show_toast("Start date confirmed ✓")
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

        start_date_confirm_btn.on_click(on_confirm_start_date)
        start_date_subtext = self._make_subtext(
            start_date_status, start_date_desc or "Acquisition start date (YYYY-MM-DD)"
        )
        start_date_container = pn.Column(
            pn.Row(start_date_input, start_date_confirm_btn, sizing_mode="stretch_width"),
            start_date_subtext,
            css_classes=["kabal-field-container", f"kabal-field-{start_date_status.lower()}"],
            sizing_mode="stretch_width",
        )

        # 1.6 Reference Electrode
        ref_val = rel.canonical(exp.get("reference_electrode") or "")
        batch_name = str(exp.get("batch") or "").strip()
        batch_default = self.catalog.batch_reference_electrode(batch_name)
        ref_picker = ReferencePicker(
            self.catalog,
            none_label=(
                f"Inherit from batch ({rel.choice_label(batch_default)})" if batch_default else "Not stated"
            ),
            css="kabal-ref-electrode-input",
            name="Reference Electrode",
        )
        ref_picker.set(ref_val)

        def _ref_hint(own: str, inherited: str) -> str:
            """One line: either the experiment overrides the reference, or it inherits the batch's, or none is stated."""
            if own:
                note = "" if rel.offset_vs_li(own) is not None else " · offset unknown: “vs Li+/Li” leaves its potentials as they are"
                return f"<b>Override:</b> {html.escape(rel.choice_label(own))}{note}"
            if inherited:
                return f"<b>Inherited</b> from batch “{html.escape(batch_name)}”: {html.escape(rel.choice_label(inherited))}"
            return "<b>Not stated:</b> potentials stay on their own scale."

        ref_subtext = pn.pane.HTML(
            f"<div class='kabal-field-subtext'>{_ref_hint(ref_val, batch_default)}</div>",
            css_classes=["kabal-ref-electrode-hint"],
        )
        ref_batch_btn = pn.widgets.Button(
            name=f"Use for the whole batch “{batch_name}”" if batch_name else "Use for the whole batch",
            button_type="default",
            sizing_mode="stretch_width",
            visible=bool(batch_name),
            css_classes=["kabal-ref-electrode-batch"],
        )

        def on_ref_change(new_val: str) -> None:
            self.catalog.update_experiment(
                exp_id,
                reference_electrode=new_val,
                reference_electrode_confirmed=bool(new_val),
                reference_electrode_source="user" if new_val else "none",
            )
            ref_subtext.object = f"<div class='kabal-field-subtext'>{_ref_hint(new_val, batch_default)}</div>"
            self._show_toast()
            if self.on_change_callback:
                self.on_change_callback()

        def on_ref_batch(_event: Any) -> None:
            if ref_picker.incomplete:
                return
            value = ref_picker.value
            self.catalog.set_batch_reference_electrode(batch_name, value)
            nonlocal batch_default
            batch_default = value
            ref_subtext.object = (
                f"<div class='kabal-field-subtext'>{_ref_hint(value, value)}. Every experiment of batch “{html.escape(batch_name)}” "
                "that does not state its own now uses it.</div>"
                if value
                else "<div class='kabal-field-subtext'>The batch default was cleared.</div>"
            )
            self._show_toast()
            if self.on_change_callback:
                self.on_change_callback()

        ref_picker.on_change = on_ref_change
        ref_batch_btn.on_click(on_ref_batch)
        ref_container = pn.Column(
            ref_picker.panel,
            ref_subtext,
            ref_batch_btn,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        ident_column = pn.Column(
            nb_container,
            batch_container,
            cell_container,
            comp_container,
            desc_container,
            channel_container,
            start_date_container,
            ref_container,
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )

        # ---------------------------------------------------------
        # Section 2: Cell Properties
        # ---------------------------------------------------------
        sec_cell_header = pn.pane.HTML("<div class='kabal-section-header'>Cell</div>")

        # 2.1 Active Mass (mg)
        mass_val_g = exp.get("active_mass_g")
        mass_val_mg = (mass_val_g * 1000.0) if mass_val_g is not None else None
        mass_status, mass_desc = get_field_status("active_mass_g", exp, self.active_plot_type)

        mass_input = pn.widgets.FloatInput(
            name="Active Mass (mg)",
            value=round(mass_val_mg, 4) if mass_val_mg is not None else None,
            placeholder="Active mass in mg",
            step=0.001,
            sizing_mode="stretch_width",
            css_classes=["kabal-mass-input"],
        )
        mass_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if mass_status == "AMBER" else "default",
            width=85,
            disabled=bool(exp.get("active_mass_confirmed")) or mass_val_mg is None,
            visible=mass_status == "AMBER",
            margin=(22, 0, 0, 5),
        )

        def on_mass_change(event: Any) -> None:
            new_val = event.new
            new_g = (float(new_val) * 1e-3) if new_val is not None else None
            self.catalog.update_experiment(
                exp_id,
                active_mass_g=new_g,
                active_mass_confirmed=new_g is not None,
                active_mass_source="user" if new_g is not None else "none",
            )
            self._show_toast()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        mass_input.param.watch(on_mass_change, "value")

        def on_confirm_mass(_e: Any) -> None:
            if mass_input.value is not None:
                self.catalog.update_experiment(
                    exp_id,
                    active_mass_g=mass_input.value * 1e-3,
                    active_mass_confirmed=True,
                    active_mass_source="user",
                )
                self._show_toast("Active mass confirmed ✓")
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

        mass_confirm_btn.on_click(on_confirm_mass)
        mass_subtext = self._make_subtext(mass_status, mass_desc or "Required for specific capacity (mAh/g)")

        char_mass_g = exp.get("characteristic_mass_g")
        char_mass_mg = (char_mass_g * 1000.0) if char_mass_g is not None else None
        mass_discrepancy_box = None
        if mass_val_mg is not None and char_mass_mg is not None and not exp.get("active_mass_confirmed"):
            rel_diff = abs(mass_val_mg - char_mass_mg) / max(mass_val_mg, char_mass_mg)
            if rel_diff > 0.001:
                btn_act = pn.widgets.Button(
                    name=f"Use Active ({mass_val_mg:.3f} mg)",
                    button_type="warning",
                    sizing_mode="stretch_width",
                )
                btn_char = pn.widgets.Button(
                    name=f"Use Characteristic ({char_mass_mg:.3f} mg)",
                    button_type="default",
                    sizing_mode="stretch_width",
                )

                def on_pick_active(_e: Any) -> None:
                    self.catalog.update_experiment(
                        exp_id,
                        active_mass_g=mass_val_mg * 1e-3,
                        active_mass_confirmed=True,
                        active_mass_source="user",
                    )
                    self._show_toast("Active mass confirmed ✓")
                    self.refresh()
                    if self.on_change_callback:
                        self.on_change_callback()

                def on_pick_char(_e: Any) -> None:
                    self.catalog.update_experiment(
                        exp_id,
                        active_mass_g=char_mass_mg * 1e-3,
                        active_mass_confirmed=True,
                        active_mass_source="user",
                    )
                    self._show_toast("Characteristic mass confirmed as active mass ✓")
                    self.refresh()
                    if self.on_change_callback:
                        self.on_change_callback()

                btn_act.on_click(on_pick_active)
                btn_char.on_click(on_pick_char)

                mass_discrepancy_box = pn.Column(
                    pn.pane.HTML(
                        f"<div style='color: #b45309; font-size: 12px; font-weight: 600; margin-top: 4px;'>"
                        f"⚠️ File masses differ: active {mass_val_mg:.3f} mg vs characteristic {char_mass_mg:.3f} mg</div>"
                    ),
                    pn.Row(btn_act, btn_char, sizing_mode="stretch_width"),
                    sizing_mode="stretch_width",
                )

        mass_elements = [pn.Row(mass_input, mass_confirm_btn, sizing_mode="stretch_width"), mass_subtext]
        if mass_discrepancy_box is not None:
            mass_elements.append(mass_discrepancy_box)

        mass_container = pn.Column(
            *mass_elements,
            css_classes=["kabal-field-container", f"kabal-field-{mass_status.lower()}"],
            sizing_mode="stretch_width",
        )

        # 2.2 Composite Mass (mg)
        comp_mass_g = exp.get("composite_mass_g")
        comp_mass_mg = (comp_mass_g * 1000.0) if comp_mass_g is not None else None
        comp_mass_input = pn.widgets.FloatInput(
            name="Composite Mass (mg)",
            value=round(comp_mass_mg, 4) if comp_mass_mg is not None else None,
            placeholder="Optional",
            step=0.001,
            sizing_mode="stretch_width",
        )

        def on_comp_mass_change(event: Any) -> None:
            new_val = event.new
            new_g = (float(new_val) * 1e-3) if new_val is not None else None
            self.catalog.update_experiment(
                exp_id,
                composite_mass_g=new_g,
                composite_mass_confirmed=new_g is not None,
                composite_mass_source="user" if new_g is not None else "none",
            )
            self._show_toast()
            if self.on_change_callback:
                self.on_change_callback()

        comp_mass_input.param.watch(on_comp_mass_change, "value")
        comp_src = exp.get("composite_mass_source") or "none"
        comp_note = (
            "Read from the file name, unconfirmed: CAM + solid electrolyte + additives (never used as active mass)"
            if comp_mass_g is not None and comp_src == "filename" and not exp.get("composite_mass_confirmed")
            else "Optional: CAM + solid electrolyte + additives. Never used as active mass (active mass = CAM)"
        )
        comp_subtext = pn.pane.HTML(f"<div class='kabal-field-subtext'>{comp_note}</div>")
        comp_container = pn.Column(
            comp_mass_input,
            comp_subtext,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        # 2.4 Electrode Area (cm²)
        area_val = exp.get("area_cm2")
        area_status, area_desc = get_field_status("area_cm2", exp, self.active_plot_type)

        area_input = pn.widgets.FloatInput(
            name="Electrode Area (cm²)",
            value=area_val,
            placeholder="Optional",
            step=0.01,
            sizing_mode="stretch_width",
        )
        area_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if area_status == "AMBER" else "default",
            width=85,
            disabled=area_val is None or area_status == "NORMAL",
            visible=area_status == "AMBER",
            margin=(22, 0, 0, 5),
        )

        def on_area_change(event: Any) -> None:
            self.catalog.update_experiment(
                exp_id,
                area_cm2=event.new,
                area_confirmed=event.new is not None,
                area_source="user" if event.new is not None else "none",
            )
            self._show_toast()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        area_input.param.watch(on_area_change, "value")

        def on_confirm_area(_e: Any) -> None:
            if area_input.value is not None:
                self.catalog.update_experiment(
                    exp_id,
                    area_cm2=area_input.value,
                    area_confirmed=True,
                    area_source="user",
                )
                self._show_toast("Electrode area confirmed ✓")
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

        area_confirm_btn.on_click(on_confirm_area)
        area_subtext = self._make_subtext(area_status, area_desc or "Geometric area for areal capacity")
        area_container = pn.Column(
            pn.Row(area_input, area_confirm_btn, sizing_mode="stretch_width"),
            area_subtext,
            css_classes=["kabal-field-container", f"kabal-field-{area_status.lower()}"],
            sizing_mode="stretch_width",
        )

        # 2.5 Theoretical Capacity (mAh/g). One source of truth (Phase 12, 2026-11-05): the field holds only a value typed for this
        # experiment; empty, the composition dictionary's value applies (its value is the placeholder). A value read from an EC-Lab file
        # (battery capacity ÷ mass) is shown in the note, never in the field, and cannot be confirmed into a typed value.
        theo_src = exp.get("theoretical_capacity_source") or "none"
        theo_val = exp.get("theoretical_capacity_mAh_g") if theo_src not in ("file", "none") else None
        theo_status, theo_desc = get_field_status("theoretical_capacity_mAh_g", exp, self.active_plot_type)
        eff_theo = exp.get("effective_theoretical_capacity_mAh_g")
        theo_placeholder = "Optional"
        if exp.get("effective_theoretical_capacity_source") == "composition" and eff_theo:
            detail = exp.get("effective_theoretical_capacity_detail") or "dictionary"
            theo_placeholder = f"{eff_theo:g} ({exp.get('composition')} · {detail}, per g {exp.get('effective_theoretical_capacity_basis') or 'CAM'})"

        theo_input = pn.widgets.FloatInput(
            name="Theoretical Capacity (mAh/g)",
            value=theo_val,
            placeholder=theo_placeholder,
            step=1.0,
            sizing_mode="stretch_width",
        )
        theo_confirm_btn = pn.widgets.Button(
            name="✓ Confirm",
            button_type="warning" if theo_status == "AMBER" else "default",
            width=85,
            disabled=theo_val is None or theo_status == "NORMAL",
            visible=theo_status == "AMBER",
            margin=(22, 0, 0, 5),
        )

        def on_theo_change(event: Any) -> None:
            self.catalog.update_experiment(
                exp_id,
                theoretical_capacity_mAh_g=event.new,
                theoretical_capacity_confirmed=event.new is not None,
                theoretical_capacity_source="user" if event.new is not None else "none",
            )
            self._show_toast()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        theo_input.param.watch(on_theo_change, "value")

        def on_confirm_theo(_e: Any) -> None:
            if theo_input.value is not None:
                self.catalog.update_experiment(
                    exp_id,
                    theoretical_capacity_mAh_g=theo_input.value,
                    theoretical_capacity_confirmed=True,
                    theoretical_capacity_source="user",
                )
                self._show_toast("Theoretical capacity confirmed ✓")
                self.refresh()
                if self.on_change_callback:
                    self.on_change_callback()

        theo_confirm_btn.on_click(on_confirm_theo)
        theo_subtext = self._make_subtext(theo_status, theo_desc or "Material theoretical capacity")
        theo_container = pn.Column(
            pn.Row(theo_input, theo_confirm_btn, sizing_mode="stretch_width"),
            theo_subtext,
            css_classes=["kabal-field-container", f"kabal-field-{theo_status.lower()}"],
            sizing_mode="stretch_width",
        )

        # 2.6 Nominal Capacity (mAh)
        nom_val = exp.get("nominal_capacity_mAh")
        nom_input = pn.widgets.FloatInput(
            name="Nominal Capacity (mAh)",
            value=nom_val,
            placeholder="Optional",
            step=0.1,
            sizing_mode="stretch_width",
        )

        def on_nom_change(event: Any) -> None:
            self.catalog.update_experiment(
                exp_id,
                nominal_capacity_mAh=event.new,
                nominal_capacity_confirmed=event.new is not None,
                nominal_capacity_source="user" if event.new is not None else "none",
            )
            self._show_toast()
            if self.on_change_callback:
                self.on_change_callback()

        nom_input.param.watch(on_nom_change, "value")
        nom_subtext = pn.pane.HTML("<div class='kabal-field-subtext'>Cell nominal capacity basis</div>")
        nom_container = pn.Column(
            nom_input,
            nom_subtext,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        # 2.7 Cell Role
        role_val = exp.get("cell_role") or "active"
        role_input = pn.widgets.Select(
            name="Cell Role",
            options=["active", "control"],
            value=role_val,
            sizing_mode="stretch_width",
        )

        def on_role_change(event: Any) -> None:
            self.catalog.update_experiment(
                exp_id,
                cell_role=event.new,
                cell_role_confirmed=True,
            )
            self._show_toast()
            self.refresh()
            if self.on_change_callback:
                self.on_change_callback()

        role_input.param.watch(on_role_change, "value")
        role_subtext = pn.pane.HTML(
            "<div class='kabal-field-subtext'>'active' working electrode or 'control' cell</div>"
        )
        role_container = pn.Column(
            role_input,
            role_subtext,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        formulation_container = self._build_formulation_section(exp, exp_id)

        cell_column = pn.Column(
            mass_container,
            comp_container,
            formulation_container,
            area_container,
            theo_container,
            nom_container,
            role_container,
            sizing_mode="stretch_width",
            margin=(0, 0, 8, 0),
        )

        # ---------------------------------------------------------
        # Section 3: Notes
        # ---------------------------------------------------------
        sec_notes_header = pn.pane.HTML("<div class='kabal-section-header'>Notes</div>")

        # Extract file header comments across member files (Rule 2: read-only from file header)
        members = self.catalog.get_experiment_members(exp_id)
        file_comments: list[str] = []
        for m in members:
            ds_rec = self.catalog.get_dataset(m["dataset_id"])
            if ds_rec:
                c = (ds_rec.get("header_extra") or {}).get("comment", "").strip()
                if c and c not in file_comments:
                    file_comments.append(c)

        file_comment_elements = []
        if file_comments:
            joined_comment = "\n".join(file_comments)
            file_comment_elements.append(
                pn.Column(
                    pn.pane.HTML(
                        "<div style='font-size: 11px; font-weight: 600; color: #71717a; text-transform: uppercase; margin-bottom: 3px;'>File comment (read-only from file header)</div>"
                    ),
                    pn.pane.HTML(
                        f"<div class='kabal-mono' style='background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 4px; padding: 6px 10px; font-size: 0.85rem; color: #334155; white-space: pre-wrap; margin-bottom: 8px;'>{joined_comment}</div>",
                        sizing_mode="stretch_width",
                    ),
                    sizing_mode="stretch_width",
                )
            )

        exp_notes_input = pn.widgets.TextAreaInput(
            name="Experiment Notes",
            value=exp.get("notes") or "",
            placeholder="User notes...",
            rows=3,
            sizing_mode="stretch_width",
        )

        def on_exp_notes_change(event: Any) -> None:
            self.catalog.update_experiment(exp_id, notes=event.new.strip())
            self._show_toast("Notes saved ✓")
            if self.on_change_callback:
                self.on_change_callback()

        exp_notes_input.param.watch(on_exp_notes_change, "value")
        notes_subtext = pn.pane.HTML(
            "<div class='kabal-field-subtext'>User notes (never overwritten by file headers)</div>"
        )
        notes_container = pn.Column(
            exp_notes_input,
            notes_subtext,
            css_classes=["kabal-field-container", "kabal-field-normal"],
            sizing_mode="stretch_width",
        )

        # ---------------------------------------------------------
        # Section 4: Files (Member files)
        # ---------------------------------------------------------
        sec_files_header = pn.pane.HTML("<div class='kabal-section-header'>Files</div>")

        file_rows = []
        role_of, role_select_options = self._file_role_context(exp_id, members)
        source_ctx = self._cycle_source_context(exp_id)
        for m in members:
            m_ds_id = m["dataset_id"]
            m_ds_record = self.catalog.get_dataset(m_ds_id)
            if not m_ds_record:
                continue
            is_dup = bool(m.get("is_duplicate"))
            is_undecoded = bool(
                m_ds_record.get("tags") == "undecoded"
                or (m_ds_record.get("header_extra") and m_ds_record.get("header_extra").get("status") == "undecoded")
            )
            fn = m_ds_record.get("source_filename") or m_ds_record.get("name") or m_ds_id
            tech_label = (m_ds_record.get("technique") or "unknown").upper()
            f_hash = (m_ds_record.get("file_hash") or "")[:12]

            if is_undecoded:
                if tech_label == "PEIS" or "peis" in fn.lower():
                    badge_html = "<span class='kabal-status-badge kabal-badge-amber' title='EIS/PEIS analysis not yet supported'>PEIS — not yet supported</span>"
                else:
                    badge_html = "<span class='kabal-status-badge kabal-badge-red'>Undecoded (.mpr)</span>"
            elif is_dup:
                badge_html = "<span class='kabal-status-badge kabal-badge-amber' title='Duplicate representation'>Duplicate</span>"
            else:
                badge_html = "<span class='kabal-status-badge kabal-badge-normal'>Canonical</span>"

            rep_btn = pn.widgets.Button(
                name="🔄 Replace",
                button_type="default",
                width=85,
                styles={"font-size": "0.75rem"},
            )

            def make_rep_handler(target_id: str):
                def _h(_e: Any) -> None:
                    if self.on_replace_file_callback:
                        self.on_replace_file_callback(target_id)

                return _h

            rep_btn.on_click(make_rep_handler(m_ds_id))

            f_row = pn.Column(
                pn.Row(
                    pn.pane.HTML(
                        f"<code class='kabal-mono' title='{fn}' style='font-size:0.85rem; font-weight:600; word-break:break-all;'>{fn}</code>",
                        sizing_mode="stretch_width",
                    ),
                    rep_btn,
                    sizing_mode="stretch_width",
                    styles={"align-items": "center"},
                    margin=(0, 0, 4, 0),
                ),
                pn.Row(
                    pn.pane.HTML(
                        f"<span style='font-size:0.8rem; color:#475569;'><b>{tech_label}</b> · {f_hash}...</span>",
                        margin=(0, 0, 0, 0),
                    ),
                    pn.Spacer(),
                    pn.pane.HTML(badge_html, margin=(0, 0, 0, 0)),
                    sizing_mode="stretch_width",
                    styles={"align-items": "center"},
                    margin=(0, 0, 0, 0),
                ),
                css_classes=["kabal-field-container", "kabal-field-normal"],
                sizing_mode="stretch_width",
                margin=(0, 0, 6, 0),
            )
            if m_ds_id in source_ctx:
                f_row.append(self._cycle_source_row(exp_id, m_ds_id, source_ctx[m_ds_id]))
            if m_ds_id in role_select_options:
                f_row.append(self._file_role_row(exp_id, m_ds_id, role_of.get(m_ds_id, "auto"), role_select_options[m_ds_id]))
            file_rows.append(f_row)

        reprocess_btn = pn.widgets.Button(
            name="🔄 Reprocess Experiment",
            button_type="primary",
            sizing_mode="stretch_width",
            margin=(8, 0, 4, 0),
        )

        def on_reprocess_click(_e: Any) -> None:
            if self.on_reprocess_experiment_callback:
                self.on_reprocess_experiment_callback(exp_id)

        reprocess_btn.on_click(on_reprocess_click)

        reprocess_desc = pn.pane.HTML(
            "<div style='font-size: 11px; color: #71717a; margin-bottom: 8px;'>"
            "Re-parse raw blobs, recompute half-cycle segmentation and update merged dataset while preserving user-confirmed metadata."
            "</div>",
            sizing_mode="stretch_width",
        )

        card_items: list[pn.viewable.Viewable] = (
            list(file_rows) if file_rows else [pn.pane.Markdown("*No files linked.*")]
        )
        card_items.extend(
            [
                pn.layout.Divider(margin=(10, 0, 8, 0)),
                reprocess_btn,
                reprocess_desc,
            ]
        )

        files_card = pn.Card(
            *card_items,
            title=f"Linked Files ({len(file_rows)})",
            collapsed=False,
            header_background="#f8fafc",
            header_color="#1e293b",
            sizing_mode="stretch_width",
            margin=(0, 0, 16, 0),
        )

        # ---------------------------------------------------------
        # Section 5: Danger Zone
        # ---------------------------------------------------------
        delete_exp_btn = pn.widgets.Button(
            name="🗑 Delete Experiment",
            button_type="danger",
            width=170,
            margin=(5, 0, 0, 0),
        )

        def on_delete_exp_click(_e: Any) -> None:
            if self.on_delete_experiment_callback:
                self.on_delete_experiment_callback(exp_id)

        delete_exp_btn.on_click(on_delete_exp_click)

        danger_card = pn.Card(
            pn.pane.Markdown(
                "Permanently delete this experiment and all associated metadata links. This action cannot be undone.",
                styles={"color": "#64748b", "font-size": "12px", "margin-bottom": "8px"},
            ),
            delete_exp_btn,
            title="Danger Zone",
            collapsed=True,
            header_background="#fef2f2",
            header_color="#dc2626",
            sizing_mode="stretch_width",
            margin=(20, 0, 20, 0),
        )

        # Assemble full form (single-column layout); one "Confirm all" at the top when more than one field is amber
        confirm_all = self._confirm_all_button()
        elements: list[pn.viewable.Viewable] = [
            page_title,
            confirm_all,
            name_input,
            *name_file_row,
            *conflict_elements,
            sec_ident_header,
            ident_column,
            sec_cell_header,
            cell_column,
            sec_notes_header,
            *file_comment_elements,
            notes_container,
            sec_files_header,
            files_card,
            danger_card,
        ]

        polish_form(elements, confirm_all, self._confirm_all)
        self._panel.extend(elements)

    def _confirm_all_button(self) -> pn.widgets.Button:
        btn = pn.widgets.Button(
            name="✓ Confirm all suggestions", button_type="default", button_style="outline", height=32, margin=(0, 10, 8, 10),
            visible=False, css_classes=["kabal-confirm-all"], stylesheets=[CONFIRM_ALL_CSS],
        )  # fmt: skip
        btn.description = "Confirm every value read from the file name (the amber fields) as it is shown"
        return btn

    def _confirm_all(self, buttons: list[pn.widgets.Button]) -> None:
        """Confirm every amber field at once: each field's own ✓ Confirm runs, the form is redrawn and the views told once."""
        callback = self.on_change_callback
        self._bulk_confirm = True
        n = 0
        try:
            self.on_change_callback = None
            for b in buttons:
                if b.visible and not b.disabled:
                    b.clicks += 1  # runs that field's confirm handler
                    n += 1
        except Exception:
            logger.exception("Confirm all suggestions failed after %d field(s)", n)
            if getattr(pn.state, "notifications", None) is not None:
                pn.state.notifications.error(f"Confirm all stopped after {n} field(s); see the log.", duration=6000)
        finally:
            self._bulk_confirm = False
            self.on_change_callback = callback
        logger.info("Confirmed %d suggestion(s) of %s", n, self.selected_id)
        self.refresh()
        self._show_toast(f"{n} suggestion{'s' if n != 1 else ''} confirmed ✓")
        if callback:
            callback()

    def _file_role_context(self, exp_id: str, members: list[dict[str, Any]]) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
        """2026-11-30: (the stored role of each file, ``{dataset_id: {"options": ..., "flag": html}}``) for an experiment with two or more
        cycling files. The role is never read from the file name: the suggestion comes from the files' runs (header start times)."""
        from kabal.core.analysis.rate import format_current
        from kabal.core.cycle_check import near_identical, suggest_file_roles

        if not self.catalog:
            return {}, {}
        try:
            infos = self.catalog.cycling_file_infos(exp_id)
        except Exception:  # never hide the file list; logged
            logger.exception("Could not read the cycling files of %s", exp_id)
            return {}, {}
        if len(infos) < 2:
            return {}, {}
        suggested = suggest_file_roles(infos)
        near = near_identical([f.filename for f in infos])
        try:
            currents = self.catalog.dominant_currents([f.key for f in infos])  # one query, no rows read (2026-12-01)
        except Exception:  # the files still get their role choice; logged
            logger.exception("Could not read the currents of the files of %s", exp_id)
            currents = {}
        out: dict[str, dict[str, Any]] = {}
        for f in infos:
            current = currents.get(f.key)
            rate_text = f"Rate step (current {format_current(current)})" if current else "Rate step"
            texts = {"rate": rate_text, "long": "Long cycling — source of the first current", "ignore": "Ignore"}
            options = {f"Suggested: {texts[suggested[f.key]]}": "auto", **{v: k for k, v in texts.items()}}
            flag = ""
            if f.filename in near:
                others = ", ".join(near[f.filename])
                flag = (
                    "<span class='kabal-status-badge kabal-badge-amber kabal-near-identical' "
                    f"title='{html.escape('Kept as a separate file. Near-identical name: ' + others, quote=True)}'>"
                    "Near-identical name</span>"
                )
            run = f.started.strftime("%Y-%m-%d %H:%M") if f.started else "no start time"
            out[f.key] = {"options": options, "flag": flag, "detail": f"{f.n_cycles} cycles in the file · run started {run}"}
        return self.catalog.file_roles(exp_id), out

    def _cycle_source_context(self, exp_id: str) -> dict[str, dict[str, Any]]:
        """2026-12-01: where each cycling file's cycle numbers come from, ``{dataset_id: {"options", "value", "enabled", "detail"}}``:
        EC-Lab's counter (``half cycle`` / ``cycle number``) when the file has one that counts, else Kabal's detection; the user can
        override it per file. Tiny half-cycles are flagged, never merged."""
        from kabal.core.segmentation import TINY_POINTS, TINY_SHARE

        if not self.catalog:
            return {}
        try:
            infos = self.catalog.cycling_file_infos(exp_id)
            chosen = self.catalog.cycle_sources(exp_id)
        except Exception:  # never hide the file list; logged
            logger.exception("Could not read the cycle sources of %s", exp_id)
            return {}

        def cycles(n: int | None) -> str:
            return f" ({n} cycle{'s' if n != 1 else ''})" if n is not None else ""

        out: dict[str, dict[str, Any]] = {}
        for f in infos:
            n_k = f.n_cycles_kabal if f.n_cycles_kabal is not None else (f.n_cycles if f.cycle_source == "kabal" else None)
            ec_text = "EC-Lab cycle number" + cycles(f.n_cycles_ec_lab)
            k_text = "Detected by Kabal" + cycles(n_k)
            notes: list[str] = []
            if f.n_cycles_ec_lab is not None:
                auto_text = ec_text if f.cycle_source_auto == "ec_lab" else k_text
                options = {f"Auto: {auto_text}": "auto", ec_text: "ec_lab", k_text: "kabal"}
                enabled = True
                if n_k is not None and n_k != f.n_cycles_ec_lab:
                    notes.append(
                        "<span class='kabal-status-badge kabal-badge-amber kabal-cycle-source-differs' "
                        "title='EC-Lab&#39;s counter and Kabal&#39;s detection give different cycle counts for this file.'>"
                        "EC-Lab and Kabal differ</span>"
                    )
            else:
                options = {k_text: "auto"}
                enabled = False
                if f.counter_note == "constant":
                    why = (
                        f"EC-Lab's '{f.counter_column}' column never changes in this file (one technique run in a loop), so Kabal "
                        "detects the cycles (current sign, step index, time gaps)."
                    )
                elif f.n_cycles_kabal is None:
                    why = "Imported before EC-Lab's cycle counter was read: import the file again to use it."
                else:
                    why = "This file has no EC-Lab cycle counter ('half cycle' / 'cycle number'): Kabal detects the cycles."
                notes.append(f"<span style='font-size:0.78rem; color:#64748b;'>{html.escape(why)}</span>")
            if f.tiny_half_cycles:
                tip = (
                    f"{f.tiny_half_cycles} half-cycle(s) with fewer than {TINY_POINTS} points under current or under "
                    f"{TINY_SHARE * 100:.0f} % of the file's median half-cycle charge. Kept as they are, never merged into a neighbour."
                )
                notes.append(
                    "<span class='kabal-status-badge kabal-badge-amber kabal-tiny-half-cycles' "
                    f"title='{html.escape(tip, quote=True)}'>{f.tiny_half_cycles} tiny half-cycles</span>"
                )
            value = chosen.get(f.key, "auto")
            out[f.key] = {
                "options": options, "value": value if value in options.values() else "auto", "enabled": enabled,
                "detail": " ".join(notes),
            }  # fmt: skip
        return out

    def _cycle_source_row(self, exp_id: str, ds_id: str, ctx: dict[str, Any]) -> pn.Column:
        """The "Cycle numbers" selector of one cycling file (stored with the experiment, ``RateSettings.cycle_sources``)."""
        select = pn.widgets.Select(
            name="Cycle numbers",
            options=ctx["options"],
            value=ctx["value"],
            disabled=not ctx["enabled"],
            sizing_mode="stretch_width",
            css_classes=["kabal-cycle-source"],
            margin=(4, 0, 0, 0),
        )

        def _on_source(event: Any) -> None:
            if not self.catalog:
                return
            try:
                self.catalog.set_cycle_source(exp_id, ds_id, event.new)
            except Exception as exc:  # surfaced and logged
                logger.exception("Could not store the cycle source of %s", ds_id)
                if getattr(pn.state, "notifications", None) is not None:
                    pn.state.notifications.error(f"Could not change the cycle numbers: {exc}", duration=6000)
                return
            self._show_toast("Cycle numbers saved ✓")
            if self.on_change_callback:
                self.on_change_callback()

        select.param.watch(_on_source, "value")
        parts: list[Any] = [select]
        if ctx["detail"]:
            parts.append(pn.pane.HTML(ctx["detail"], sizing_mode="stretch_width", margin=(2, 0, 0, 0)))
        return pn.Column(*parts, sizing_mode="stretch_width", margin=0)

    def _file_role_row(self, exp_id: str, ds_id: str, role: str, ctx: dict[str, Any]) -> pn.Column:
        """The role selector of one cycling file (stored with the experiment, ``RateSettings.file_roles``)."""
        select = pn.widgets.Select(
            name="Role in this experiment",
            options=ctx["options"],
            value=role if role in ctx["options"].values() else "auto",
            sizing_mode="stretch_width",
            css_classes=["kabal-file-role"],
            margin=(4, 0, 0, 0),
        )

        def _on_role(event: Any) -> None:
            if not self.catalog:
                return
            self.catalog.set_file_role(exp_id, ds_id, event.new)
            self._show_toast("File role saved ✓")
            if self.on_change_callback:
                self.on_change_callback()

        select.param.watch(_on_role, "value")
        info = pn.pane.HTML(
            f"<span style='font-size:0.78rem; color:#64748b;'>{html.escape(ctx['detail'])}</span> {ctx['flag']}",
            sizing_mode="stretch_width",
            margin=(2, 0, 0, 0),
        )
        return pn.Column(select, info, sizing_mode="stretch_width", margin=0)

    def _build_formulation_section(self, exp: dict[str, Any], exp_id: str) -> pn.Column:
        """Electrode formulation in wt% (Phase 12, v14): any number of components (name, role, wt%), the batch default or this
        experiment's override, project templates, the amber confirmation and the masses it implies.

        A derived mass (composite from CAM, or CAM from composite) is shown here and in the header; it is never stored by itself."""
        from kabal.core import formulation as fm

        batch_name = str(exp.get("batch") or "").strip()
        state: dict[str, Any] = {
            "own": fm.from_json(exp.get("formulation_json")), "batch": self.catalog.batch_formulation(batch_name), "loading": False,
        }  # fmt: skip
        rows_box = pn.Column(sizing_mode="stretch_width", margin=0, css_classes=["kabal-formulation-rows"])
        rows: list[tuple[pn.widgets.TextInput, pn.widgets.Select, pn.widgets.FloatInput, pn.Row]] = []
        hint = pn.pane.HTML("", css_classes=["kabal-formulation-hint"])
        add_btn = pn.widgets.Button(name="+ Component", width=110, css_classes=["kabal-formulation-add"])
        templates = self.catalog.formulation_templates()
        tmpl_select = pn.widgets.Select(name="Template", options=["—", *templates], value="—", sizing_mode="stretch_width",
                                        css_classes=["kabal-formulation-template"])  # fmt: skip
        apply_exp_btn = pn.widgets.Button(name="Apply to this experiment", sizing_mode="stretch_width", css_classes=["kabal-formulation-apply-exp"])
        apply_batch_btn = pn.widgets.Button(
            name=f"Apply to batch “{batch_name}”" if batch_name else "Apply to batch", sizing_mode="stretch_width", visible=bool(batch_name),
            css_classes=["kabal-formulation-apply-batch"],
        )  # fmt: skip
        tmpl_name = pn.widgets.TextInput(placeholder="Template name, e.g. LFP liquid 90/5/5", sizing_mode="stretch_width", min_width=90,
                                         css_classes=["kabal-formulation-template-name"])  # fmt: skip
        save_tmpl_btn = pn.widgets.Button(name="Save as template", width=128, css_classes=["kabal-formulation-save-template"])
        confirm_btn = pn.widgets.Button(name="Confirm formulation", button_type="warning", sizing_mode="stretch_width",
                                        css_classes=["kabal-formulation-confirm"])  # fmt: skip
        batch_btn = pn.widgets.Button(
            name=f"Use for the whole batch “{batch_name}”" if batch_name else "Use for the whole batch",
            visible=bool(batch_name), sizing_mode="stretch_width", css_classes=["kabal-formulation-batch"],
        )  # fmt: skip
        clear_btn = pn.widgets.Button(name="Back to the batch default", sizing_mode="stretch_width",
                                      css_classes=["kabal-formulation-clear"])  # fmt: skip

        def shown() -> fm.Formulation:
            o = state["own"]
            return o if not o.is_empty else state["batch"]

        def current() -> fm.Formulation:
            return fm.Formulation.of([((n.value or "").strip(), r.value, p.value) for n, r, p, _row in rows])

        def notify(message: str = "Saved ✓") -> None:
            self._show_toast(message)
            if self.on_change_callback:
                self.on_change_callback()

        def on_field(_e: Any) -> None:
            if state["loading"]:
                return
            f = current()
            self.catalog.set_experiment_formulation(exp_id, f)  # typed by the user: confirmed
            state["own"] = f
            render_hint()
            notify()

        def add_row(c: fm.Component | None = None) -> None:
            c = c or fm.Component(role=fm.OTHER)
            name = pn.widgets.TextInput(value=c.name, placeholder="name, e.g. CNF", sizing_mode="stretch_width", min_width=60, css_classes=["kabal-form-comp-name"])
            role = pn.widgets.Select(options=list(fm.ROLES), value=c.role, width=118, css_classes=["kabal-form-comp-role"])
            pct = pn.widgets.FloatInput(value=c.pct, placeholder="wt%", step=0.5, start=0.0, end=100.0, width=64,
                                        css_classes=["kabal-form-comp-pct"])  # fmt: skip
            remove = pn.widgets.Button(name="×", width=28, css_classes=["kabal-form-comp-remove"])
            row = pn.Row(name, role, pct, remove, margin=0, sizing_mode="stretch_width", css_classes=["kabal-form-comp"])
            rows.append((name, role, pct, row))
            for w in (name, role, pct):
                w.param.watch(on_field, "value")

            def on_remove(_e: Any) -> None:
                rows_box.remove(row)
                rows[:] = [r for r in rows if r[3] is not row]
                on_field(None)

            remove.on_click(on_remove)
            rows_box.append(row)

        def load_rows(f: fm.Formulation) -> None:
            state["loading"] = True
            try:
                rows.clear()
                rows_box.clear()
                for c in f.components:
                    add_row(c)
                if not f.components:
                    for c in (fm.Component(role=fm.CAM), fm.Component(role=fm.ADDITIVE)):
                        add_row(c)
            finally:
                state["loading"] = False

        def render_hint() -> None:
            o, b = state["own"], state["batch"]
            f = shown()
            if not o.is_empty:
                line = f"<b>Override</b> for this experiment: {html.escape(o.label())}"
            elif not b.is_empty:
                line = f"<b>Inherited</b> from batch “{html.escape(batch_name)}”: {html.escape(b.label())}"
            else:
                line = "<b>Not stated.</b> wt% of the composite; the CAM-role components together are the active mass used for 1C."
            if f.template:
                line += f"<br>Template: {html.escape(f.template)}"
            if not f.is_empty and not f.confirmed:
                why = f" ({html.escape(f.source)})" if f.source else ""
                line += f"<br><span style='color:#854d0e'>⚠ Suggestion{why}, not confirmed.</span>"
            probs = f.problems()
            if probs:
                line += "<br><span style='color:#854d0e'>Check: " + html.escape("; ".join(probs)) + "</span>"
            fresh = self.catalog.get_experiment(exp_id) or exp
            a, c = fresh.get("active_mass_stored_g", fresh.get("active_mass_g")), fresh.get("composite_mass_g")
            chk = fm.check_masses(a, c, f)
            if chk.derived_composite_g:
                line += f"<br>Composite from CAM: {a * 1e3:.3f} mg / {fm._pct(f.cam_pct)} % = <b>{chk.derived_composite_g * 1e3:.2f} mg</b> (derived, not stored)"
            elif chk.derived_active_g:
                line += f"<br>CAM from composite: {c * 1e3:.3f} mg × {fm._pct(f.cam_pct)} % = <b>{chk.derived_active_g * 1e3:.3f} mg</b> (derived, not stored: used as the amber active mass until you type or confirm one)"
            elif chk.disagrees:
                line += "<br><span style='color:#854d0e'>" + html.escape(fm.mismatch_message(a, c, f, chk)) + "</span>"
            hint.object = f"<div class='kabal-field-subtext'>{line}</div>"
            clear_btn.visible = not o.is_empty and not b.is_empty
            confirm_btn.visible = not f.is_empty and not f.confirmed

        def on_batch(_e: Any) -> None:
            f = current()
            self.catalog.set_batch_formulation(batch_name, f)
            self.catalog.set_experiment_formulation(exp_id, fm.Formulation())  # this experiment now follows its batch
            state["own"], state["batch"] = fm.Formulation(), f
            render_hint()
            notify("Formulation set for the batch")

        def on_clear(_e: Any) -> None:
            self.catalog.set_experiment_formulation(exp_id, fm.Formulation())
            state["own"] = fm.Formulation()
            load_rows(state["batch"])
            render_hint()
            notify()

        def on_apply(to_batch: bool) -> None:
            name = tmpl_select.value
            if not name or name == "—":
                self._show_toast("Choose a template first")
                return
            if to_batch:
                f = self.catalog.apply_formulation_template(name, batch=batch_name)
                self.catalog.set_experiment_formulation(exp_id, fm.Formulation())
                state["own"], state["batch"] = fm.Formulation(), f
            else:
                state["own"] = self.catalog.apply_formulation_template(name, experiment_id=exp_id)
            load_rows(shown())
            render_hint()
            notify(f"Template “{name}” applied")

        def on_save_template(_e: Any) -> None:
            name = " ".join((tmpl_name.value or "").split())
            try:
                self.catalog.save_formulation_template(name, current())
            except ValueError as err:
                self._show_toast(str(err))
                return
            tmpl_select.options = ["—", *self.catalog.formulation_templates()]
            tmpl_select.value = name
            tmpl_name.value = ""
            self._show_toast(f"Template “{name}” saved")

        def on_confirm(_e: Any) -> None:
            self.catalog.confirm_experiment_formulation(exp_id)
            state["own"] = fm.from_json((self.catalog.get_experiment(exp_id) or {}).get("formulation_json"))
            state["batch"] = self.catalog.batch_formulation(batch_name)
            render_hint()
            notify("Formulation confirmed ✓")

        def on_add(_e: Any) -> None:
            add_row()
            on_field(None)

        add_btn.on_click(on_add)
        batch_btn.on_click(on_batch)
        clear_btn.on_click(on_clear)
        apply_exp_btn.on_click(lambda _e: on_apply(False))
        apply_batch_btn.on_click(lambda _e: on_apply(True))
        save_tmpl_btn.on_click(on_save_template)
        confirm_btn.on_click(on_confirm)
        load_rows(shown())
        render_hint()
        return pn.Column(
            pn.pane.HTML("<div class='kabal-field-label'>Electrode formulation (wt%)</div>", margin=(0, 0, 2, 0)),
            tmpl_select,
            apply_exp_btn,
            apply_batch_btn,
            rows_box,
            add_btn,
            hint,
            confirm_btn,
            batch_btn,
            clear_btn,
            pn.Row(tmpl_name, save_tmpl_btn, margin=0, sizing_mode="stretch_width"),
            css_classes=["kabal-field-container", "kabal-field-normal", "kabal-formulation"],
            sizing_mode="stretch_width",
        )

    def _make_subtext(self, status: str, text: str) -> pn.pane.HTML:
        """Create small sub-label status text underneath input."""
        cls = f"kabal-field-subtext-{status.lower()}"
        icon = ""
        if status == "AMBER":
            icon = "❓ "
        elif status == "RED":
            icon = "⚠️ "
        elif status == "NORMAL" and "Confirmed" in text:
            icon = "✓ "
        return pn.pane.HTML(f"<div class='kabal-field-subtext {cls}'>{icon}{text}</div>")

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
