"""DATA (Left) Panel: Catalog Sidebar component for Kabal.

Per PRD Section 11.1 and UX redesign:
- DATA (left): collapsible, resizable (min ~280 px, default ~360 px).
- Search box: searches notebook ID, batch, cell, start date.
- 'Group by' selector: Batch (default), Cell, Composition, Formulation, Date, None.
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

import html
import logging
from typing import Any, ClassVar

import panel as pn
import param

from kabal.core.filename_tokens import composition_key
from kabal.core.techniques import filter_options, passes_filter, tag_labels
from kabal.core.xps.samples import region_chips
from kabal.core.xrd.filename import batch_key
from kabal.storage.catalog import CatalogManager
from kabal.storage.xps import XpsStore
from kabal.storage.xrd import XrdStore
from kabal.ui.busy import get_busy_controller, run_busy
from kabal.ui.delete_dialog import trash_button
from kabal.ui.library_actions import LibraryActionBar
from kabal.ui.tick_all_box import ALL, TickAllBox, state_of

#: the Formulation group / filter entry of experiments without a formulation (own or batch)
NO_FORMULATION = "No formulation"

logger = logging.getLogger(__name__)

#: Width of the expanded Library panel: ``--kabal-lib-w`` is set on the document by the drag handle (see ``app.py``) and remembered
#: in the browser; the panel never gets narrower than 220 px nor wider than half the window.
#: Height of the expanded Library: the window minus the header bar.
LIBRARY_HEIGHT = "calc(100vh - 67px)"
LIBRARY_WIDTH_STYLES = {
    "width": "var(--kabal-lib-w, 340px)",
    "min-width": "220px",
    "max-width": "50vw",
    "flex": "0 0 auto",
}

#: Lucide icons (ISC licence) drawn in ``currentColor``: the header's "Select to delete" (trash-2, 2026-11-20) and collapse / expand
SELECT_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18"/>'
    '<path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/>'
    '<line x1="10" x2="10" y1="11" y2="17"/><line x1="14" x2="14" y1="11" y2="17"/></svg>'
)
COLLAPSE_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m15 18-6-6 6-6"/></svg>'
)
EXPAND_ICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>'
)

#: the header's icon buttons (Select, collapse / expand): 32 x 32, no frame at rest, a hairline and a tint on hover, an accent
#: ring on keyboard focus; ``kabal-on`` (Select while selection mode is on) is a pale accent fill with an accent icon
HEADER_ICON_BTN_CSS = """
:host { width: 32px !important; height: 32px !important; }
.bk-btn {
    width: 32px !important; height: 32px !important; min-height: 32px !important; padding: 0 !important; margin: 0 !important;
    display: inline-flex !important; align-items: center !important; justify-content: center !important;
    background: transparent !important; border: 1px solid transparent !important; border-radius: 6px !important;
    box-shadow: none !important; color: #5b5e64 !important; cursor: pointer !important;
}
.bk-btn:hover { background: #f1f0ed !important; border-color: #e3e1dc !important; color: #1c1d1f !important; }
.bk-btn:focus-visible { outline: 2px solid #1f3a5f !important; outline-offset: 1px !important; }
.bk-btn svg { display: block; }
/* "Select to delete" while selection mode is on: a soft red (2026-11-20; the selection ticks stay the accent colour) */
:host(.kabal-on) .bk-btn { background: #fdecec !important; border-color: #f5c2c2 !important; color: #b91c1c !important; }
"""

#: an experiment row: its trash icon shows only while the pointer is on the row or the keyboard focus is in it (it stays in the tab
#: order, so Tab reaches it and makes it visible); touch screens, which have no hover, always show it
ROW_HOVER_CSS = """
.kabal-delete-exp-btn { opacity: 0; transition: opacity 120ms ease-out; }
:host(:hover) .kabal-delete-exp-btn, :host(:focus-within) .kabal-delete-exp-btn, .kabal-delete-exp-btn:focus-within { opacity: 1; }
@media (hover: none) { .kabal-delete-exp-btn { opacity: 1; } }
"""

#: the floating action bar of selection mode slides up from the bottom of the Library (the bar is a child of the Library column,
#: so its animation is declared in that column's stylesheet)
LIBRARY_PANEL_CSS = """
@keyframes kabal-bar-in { from { transform: translateY(16px); opacity: 0; } to { transform: none; opacity: 1; } }
.kabal-selection-bar { animation: kabal-bar-in 180ms ease-out; }
@media (prefers-reduced-motion: reduce) { .kabal-selection-bar { animation: none; } }
"""

#: the bar's buttons: Delete is the only red thing (red text, a pale red fill on hover; grey while nothing is selected), Cancel is quiet
SELECTION_DELETE_CSS = """
.bk-btn { height: 32px !important; padding: 0 14px !important; font-size: 14px !important; font-weight: 600 !important;
          background: #ffffff !important; color: #b91c1c !important; border: 1px solid #fca5a5 !important; border-radius: 6px !important;
          box-shadow: none !important; }
.bk-btn:hover:not(:disabled) { background: #fef2f2 !important; border-color: #f87171 !important; }
.bk-btn:focus-visible { outline: 2px solid #b91c1c !important; outline-offset: 1px !important; }
.bk-btn:disabled { color: #9ca3af !important; border-color: #e3e1dc !important; background: #ffffff !important; cursor: default !important;
                   opacity: 1 !important; }
"""
SELECTION_CANCEL_CSS = """
.bk-btn { height: 32px !important; padding: 0 12px !important; font-size: 14px !important; font-weight: 500 !important;
          background: transparent !important; color: #5b5e64 !important; border: 1px solid transparent !important; border-radius: 6px !important;
          box-shadow: none !important; }
.bk-btn:hover { background: #f1f0ed !important; color: #1c1d1f !important; }
.bk-btn:focus-visible { outline: 2px solid #1f3a5f !important; outline-offset: 1px !important; }
"""

#: the Library's labelled fields (Group by, Technique): a 12 px muted label above a 32 px box, the same border and radius for both
LIBRARY_FIELD_CSS = """
:host { min-width: 0 !important; }
.bk-input-group > label, label.bk-input-label {
    font-size: 12px !important; font-weight: 500 !important; color: #5b5e64 !important; line-height: 16px !important; margin: 0 0 4px 0 !important;
}
select.bk-input {
    height: 32px !important; min-height: 32px !important; font-size: 14px !important; border: 1px solid #c9ccd1 !important;
    border-radius: 6px !important; background-color: #ffffff !important; padding: 0 24px 0 10px !important; box-sizing: border-box !important;
}
.choices { margin-bottom: 0 !important; }
.choices__inner {
    min-height: 32px !important; padding: 2px 6px !important; font-size: 14px !important; border: 1px solid #c9ccd1 !important;
    border-radius: 6px !important; background: #ffffff !important; box-sizing: border-box !important;
}
.choices__input { font-size: 14px !important; background: transparent !important; margin: 0 !important; padding: 3px 4px !important; }
.choices__list--multiple .choices__item {
    font-size: 12px !important; padding: 1px 6px !important; margin: 2px 4px 2px 0 !important; border-radius: 4px !important;
    background: #1f3a5f !important; border-color: #1f3a5f !important;
}
"""

#: the search box: the 32 px height, border and radius of the fields under it
SEARCH_INPUT_CSS = """
:host { height: 32px !important; }
.bk-input-group { height: 32px !important; }
input.bk-input { height: 32px !important; min-height: 32px !important; box-sizing: border-box !important; font-size: 14px !important;
    padding: 0 10px !important; border: 1px solid #c9ccd1 !important; border-radius: 6px !important; background: #ffffff !important; }
input.bk-input:focus { border-color: #1f3a5f !important; outline: none !important; box-shadow: 0 0 0 3px rgba(31, 58, 95, 0.12) !important; }
"""

#: Filters: a collapsible box of the same height, border and radius as the fields above it
FILTERS_CARD_CSS = """
:host { border: 1px solid #e3e1dc !important; border-radius: 6px !important; box-shadow: none !important; background: #ffffff !important; }
.card-header { min-height: 32px !important; padding: 0 10px !important; background: #ffffff !important; border-radius: 6px !important;
               display: flex !important; align-items: center !important; }
.card-button { font-size: 12px !important; color: #5b5e64 !important; padding: 0 6px 0 0 !important; }
.card-title, .card-title h3 { font-size: 14px !important; font-weight: 600 !important; color: #1c1d1f !important; margin: 0 !important; }
"""


class SelectionKeys(pn.reactive.ReactiveHTML):
    """Invisible; while ``active`` (Library selection mode), Esc adds one to ``esc_count``. It listens in the bubble phase and ignores
    an Esc another handler already used (an open drawer closes first) or one pressed while a dialog is open."""

    active = param.Boolean(default=False)
    esc_count = param.Integer(default=0)

    _template = """<div id="kabal-selection-keys" style="display:none;"></div>"""

    _scripts: ClassVar[dict[str, str]] = {
        "render": """
            if (state.k) document.removeEventListener('keydown', state.k);
            state.k = (ev) => {
                if (!data.active || ev.defaultPrevented) return;
                if (ev.key !== 'Escape' && ev.keyCode !== 27) return;
                const modal = document.getElementById('pn-Modal');
                if (modal && getComputedStyle(modal).display !== 'none') return;
                ev.preventDefault();
                data.esc_count = data.esc_count + 1;
            };
            document.addEventListener('keydown', state.k);
        """,
        "remove": """
            if (state.k) { document.removeEventListener('keydown', state.k); state.k = null; }
        """,
    }

EXP_ROW_LABEL_CSS = """
:host, .bk-btn, .bk-btn-label {
    text-align: left !important;
    display: block !important;
    line-height: 1.4 !important;
    width: 100% !important;
    font-size: 14px !important;
    font-weight: 600 !important;
    color: #1c1d1f !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    white-space: nowrap !important;
}
.bk-btn {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
    margin: 0 !important;
    min-height: unset !important;
    height: auto !important;
}
"""

#: the region chips of an XPS Library row: small grey outline pills on one wrapping line (review of 2026-11-16)
XPS_CHIPS_CSS = """
.kabal-xps-chips { display: flex; flex-wrap: wrap; gap: 4px; }
.kabal-xps-chip {
    font-size: 11px; line-height: 16px; font-weight: 600; color: #3f4247; background: #ffffff;
    border: 1px solid #c9ccd1; border-radius: 9px; padding: 0 6px;
}
"""

EXP_ROW_DESC_CSS = """
:host, .bk-btn, .bk-btn-label {
    text-align: left !important;
    display: block !important;
    line-height: 1.3 !important;
    width: 100% !important;
    font-size: 13px !important;
    font-weight: 400 !important;
    color: #6b6e74 !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    white-space: nowrap !important;
}
.bk-btn {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    padding: 0 !important;
    margin: 0 !important;
    min-height: unset !important;
    height: auto !important;
}
"""

BATCH_HEADER_BTN_CSS = """
:host, .bk-btn, button {
    background: #e8edf3 !important;
    background-color: #e8edf3 !important;
    border: none !important;
    box-shadow: none !important;
    outline: none !important;
    text-align: left !important;
    justify-content: flex-start !important;
    align-items: center !important;
    color: #1f3a5f !important;
    font-size: 13px !important;
    font-weight: 600 !important;
    padding: 8px 12px !important;
    margin: 0 !important;
    width: 100% !important;
    cursor: pointer !important;
    border-radius: 0 !important;
    box-sizing: border-box !important;
}
.bk-btn .bk-btn-label {
    text-align: left !important;
    color: #1f3a5f !important;
    font-size: 13px !important;
    font-weight: 600 !important;
    width: 100% !important;
    display: flex !important;
    align-items: center !important;
}
:host:hover, .bk-btn:hover, button:hover {
    background-color: #dde5ed !important;
    color: #1f3a5f !important;
}
"""


def format_experiment_row_label(
    exp: dict[str, Any],
    all_experiments: list[dict[str, Any]] | None = None,
) -> str:
    """Format clean base row label: 'B22 · ZQ6' (or with notebook_id if present)."""
    from kabal.core.linking import format_base_experiment_label

    return format_base_experiment_label(exp)


_TAG_COLORS = {
    "GCPL": ("#1e3a8a", "#dbeafe"),
    "EIS": ("#065f46", "#d1fae5"),
    "CV": ("#92400e", "#fef3c7"),
    "OCV": ("#475569", "#e2e8f0"),
    "XRD": ("#5b21b6", "#ede9fe"),
}


def _tags_html(tags: list[str]) -> str:
    """Small coloured technique tags (GCPL, EIS, CV, OCV, XRD) of a Library row."""
    chips = "".join(
        f"<span class='kabal-tech-tag kabal-tech-{t.lower()}' style='display:inline-block; font-size:10px; font-weight:700; letter-spacing:0.04em; "
        f"color:{_TAG_COLORS.get(t, ('#475569', '#e2e8f0'))[0]}; background:{_TAG_COLORS.get(t, ('#475569', '#e2e8f0'))[1]}; border-radius:4px; "
        f"padding:1px 5px; margin-right:4px;'>{t}</span>"
        for t in tags
    )
    return f"<div style='margin-top:2px;'>{chips}</div>"


def scan_batch_state(scan: Any, existing: Any = ()) -> tuple[str, str]:
    """``(batch, state)`` an XRD scan is listed under: its stored batch (``manual`` once typed, assigned or confirmed), else what its file
    name gives (``filename`` = a B<number> token, ``suggested`` = the material text; both amber until confirmed)."""
    from kabal.core.xrd.filename import batch_state

    token = (getattr(scan, "meta", {}) or {}).get("filename_tokens", {}).get("batch")
    return batch_state(scan.batch, token, scan.source_filename, existing)


def scan_batch(scan: Any, existing: Any = ()) -> str:
    """The batch an XRD scan is listed under (see :func:`scan_batch_state`)."""
    return scan_batch_state(scan, existing)[0]


class CatalogSidebar(param.Parameterized):
    """Left DATA panel for searching, grouping, and selecting experiments."""

    catalog = param.Parameter(default=None)
    selected_dataset_ids = param.List(default=[])
    compared_experiment_ids = param.List(default=[])
    active_experiment_id = param.String(default="", allow_None=True)
    inspector_item_id = param.String(default="", allow_None=True)
    inspector_item_type = param.String(default="", allow_None=True)
    show_duplicates = param.Boolean(default=False)
    search_query = param.String(default="")
    group_by = param.String(default="Batch")
    #: selected technique keys of the Library's Technique dropdown (``cycling`` / ``eis`` / ``cv`` / ``xrd``); empty = All
    technique_filter = param.List(default=[])
    cell_role_filter = param.String(default="All")
    #: compositions ticked in Filters (spellings that differ only in case, "-" and "_" count as one); empty = all
    composition_filter = param.List(default=[])
    #: electrode formulations ticked in Filters (labels such as "CAM 30 % · CNF 10 % · LPSCl 60 %"; "No formulation"); empty = all
    formulation_filter = param.List(default=[])
    is_collapsed = param.Boolean(default=False)
    checkboxes_visible = param.Boolean(default=False)
    #: selection mode (the header's Select; Phase 10g, redesigned in the review of 2026-11-14): selection ticks replace the Compare
    #: ticks, which are kept as they are and come back when it ends; a floating bar "N selected · Delete · Cancel" acts on them
    select_mode = param.Boolean(default=False)
    #: experiments ticked in selection mode (cleared when it ends)
    delete_selected_ids = param.List(default=[])
    #: selection mode also ticks sample-only XRD scans and XPS sample entries (2026-11-20: every Library row is tickable)
    delete_selected_scans = param.List(default=[])
    delete_selected_xps = param.List(default=[])
    on_delete_items_requested = param.Parameter(default=None, doc="called with (experiment ids, XRD scan ids, XPS entry ids)")
    #: called with the experiment ids of the floating bar's Delete (the app shows the typed-"yes" confirmation)
    on_delete_experiments_requested = param.Parameter(default=None)

    on_selection_changed = param.Parameter(default=None)
    on_inspector_changed = param.Parameter(default=None)
    on_import_requested = param.Parameter(default=None)
    on_delete_experiment_requested = param.Parameter(default=None)
    on_delete_batch_requested = param.Parameter(default=None)
    on_dataset_action_requested = param.Parameter(default=None)
    on_collapse_toggled = param.Parameter(default=None)
    on_xrd_scan_selected = param.Parameter(default=None)
    active_xrd_scan_id = param.String(default="", allow_None=True)
    #: XPS sample entries (acquisitions without an experiment, Phase 14a): click callback and the highlighted row
    on_xps_selected = param.Parameter(default=None)
    active_xps_id = param.String(default="", allow_None=True)
    #: Sample-only XRD entries ticked for Compare (experiments with XRD are compared through their experiment)
    compared_scan_ids = param.List(default=[])
    #: XPS sample entries ticked in the Library for Compare (user's request of 2026-11-17: like every other technique)
    compared_xps_ids = param.List(default=[])
    on_xps_comparison_changed = param.Parameter(default=None)
    on_scan_comparison_changed = param.Parameter(default=None)
    #: 2026-11-19: a Compare load runs without the overlay; a tick aborts it (``abort_compare_load()``), and while it runs
    #: ``compare_loading()`` is True so the select-all boxes still work (the busy task is that load, not a user action)
    abort_compare_load = param.Parameter(default=None)
    compare_loading = param.Parameter(default=None)
    #: Called with a message after the action bar changed items (batch, reference electrode, state): the app refreshes the views
    on_library_edited = param.Parameter(default=None)

    def __init__(self, catalog: CatalogManager | None = None, **params: Any) -> None:
        super().__init__(catalog=catalog, **params)
        self._panel = pn.Column(
            sizing_mode="stretch_height",
            styles={
                **LIBRARY_WIDTH_STYLES,
                "font-size": "15px",
                "background-color": "#ffffff",
                "border-right": "1px solid #e3e1dc",
                "padding": "16px 12px",
                "overflow-x": "hidden",
                "overflow-y": "auto",
                "box-sizing": "border-box",
            },
            css_classes=["kabal-data-panel"],
            stylesheets=[LIBRARY_PANEL_CSS],
        )
        self._checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        self._row_trash: dict[str, pn.widgets.Button] = {}  # experiment id -> its trash button (Phase 10f)
        self._scan_checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        self._xps_checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        self._regroup_confirming = False
        self._delete_checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        self._delete_scan_checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        self._delete_xps_checkbox_map: dict[str, pn.widgets.Checkbox] = {}
        #: the groups drawn by the last rebuild: their ids, their rows box (collapsed or not) and their select-all box
        self._groups: list[dict[str, Any]] = []
        self._technique_options: dict[str, str] = {}  # label -> key, derived from the project's data
        self._batch_states: dict[str, str] = {}  # scan id -> manual | filename | none (amber marker of a scan row)
        self._updating_technique_options = False
        self._updating_composition_options = False
        self._formulations: dict[str, str] = {}
        self.selection_keys = SelectionKeys(width=0, height=0, margin=0)
        self.selection_keys.param.watch(lambda _e: self.set_select_mode(False), "esc_count")
        self.build_ui()

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Update active catalog and rebuild sidebar tree."""
        self.catalog = catalog
        self.rebuild_tree()

    def set_collapsed(self, collapsed: bool) -> None:
        """Collapse or expand the library programmatically (no busy check: used by the mode switch)."""
        if collapsed == self.is_collapsed:
            return
        self.is_collapsed = collapsed
        self.build_ui()
        if self.on_collapse_toggled:
            self.on_collapse_toggled(self.is_collapsed)

    def toggle_collapsed(self) -> None:
        """Toggle collapsed state between thin 44px strip and full library width."""
        if get_busy_controller().is_busy:
            return
        self.is_collapsed = not self.is_collapsed
        self.build_ui()
        if self.on_collapse_toggled:
            self.on_collapse_toggled(self.is_collapsed)

    def build_ui(self) -> None:
        """Initialize search, grouping, filters, and experiments tree."""
        self._panel.clear()

        self._panel.css_classes = (
            ["kabal-data-panel"] if self.is_collapsed else ["kabal-data-panel", "kabal-lib-expanded"]
        )
        if self.is_collapsed:
            self._panel.width = 44
            self._panel.styles = {
                "min-width": "44px",
                "max-width": "44px",
                "width": "44px",
                "background-color": "#ffffff",
                "border-right": "1px solid #e3e1dc",
                "padding": "12px 4px",
                "align-items": "center",
                "overflow": "hidden",
                "min-height": "calc(100vh - 67px)",
                "height": "100%",
            }
            expand_btn = pn.widgets.Button(
                name="",
                icon=EXPAND_ICON_SVG,
                icon_size="18px",
                description="Expand library",
                button_type="light",
                width=32,
                height=32,
                margin=0,
                stylesheets=[HEADER_ICON_BTN_CSS],
                css_classes=["kabal-library-expand-btn", "kabal-lib-icon-btn"],
            )
            expand_btn.on_click(lambda _e: self.toggle_collapsed())

            vertical_label = pn.pane.HTML(
                "<div style='writing-mode: vertical-rl; transform: rotate(180deg); color: #6b6e74; "
                "font-weight: 700; font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; "
                "margin-top: 18px; user-select: none;'>Library</div>"
            )
            self._panel.extend([expand_btn, vertical_label, self.selection_keys])
            return

        # A flex column of the window's height: the controls on top are fixed, the list below fills what is left and scrolls on its own
        # (nothing overlays the list: opening Filters pushes the list down).
        self._panel.width = None
        self._panel.styles = {
            **LIBRARY_WIDTH_STYLES,
            "font-size": "15px",
            "background-color": "#ffffff",
            "border-right": "1px solid #e3e1dc",
            "padding": "16px 12px 0 12px",
            "overflow": "hidden",
            "box-sizing": "border-box",
            "display": "flex",
            "flex-direction": "column",
            "position": "relative",  # the floating selection bar is placed against the Library
            "height": LIBRARY_HEIGHT,
            "max-height": LIBRARY_HEIGHT,
        }

        # Header: LIBRARY … [Select] [collapse], one line, two icon buttons of one size with tooltips
        collapse_btn = pn.widgets.Button(
            name="",
            icon=COLLAPSE_ICON_SVG,
            icon_size="18px",
            description="Collapse library",
            button_type="light",
            width=32,
            height=32,
            margin=0,
            stylesheets=[HEADER_ICON_BTN_CSS],
            css_classes=["kabal-library-collapse-btn", "kabal-lib-icon-btn"],
        )
        collapse_btn.on_click(lambda _e: self.toggle_collapsed())

        self.select_btn = pn.widgets.Button(
            name="",
            icon=SELECT_ICON_SVG,  # a trash can (2026-11-20): this button starts selecting rows to delete
            icon_size="18px",
            description="Select to delete (Esc to cancel)",
            button_type="light",
            width=32,
            height=32,
            margin=0,
            stylesheets=[HEADER_ICON_BTN_CSS],
            css_classes=self._select_btn_classes(),
        )
        self.select_btn.on_click(lambda _e: self.set_select_mode(not self.select_mode))

        # select all / none of the rows shown (Compare ticks in Compare mode, the delete ticks in selection mode)
        self.tick_all = TickAllBox(lambda state: self._tick_all_clicked(None, state), "kabal-tick-all-library", margin=(0, 0, 0, 4))
        header_row = pn.Row(
            pn.pane.HTML(
                "<div style='font-size: 13px; font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; color: #6b6e74; "
                "line-height: 32px;'>Library</div>",
                margin=0,
            ),
            self.tick_all.button,
            pn.layout.HSpacer(),
            self.select_btn,
            collapse_btn,
            sizing_mode="stretch_width",
            styles={"align-items": "center", "gap": "8px", "height": "32px"},
            margin=(0, 0, 8, 0),
            css_classes=["kabal-library-header"],
        )

        # 1. Search Box
        self.search_input = pn.widgets.TextInput(
            placeholder="Search batch, cell, notebook ID…",
            sizing_mode="stretch_width",
            css_classes=["kabal-search-input"],
            stylesheets=[SEARCH_INPUT_CSS],
            margin=(0, 0, 8, 0),
        )

        def on_search(event: Any) -> None:
            if get_busy_controller().is_busy:
                return
            self.search_query = event.new.strip()
            self.rebuild_tree()

        self.search_input.param.watch(on_search, "value")

        # 2. Group By Selector
        self.group_by_select = pn.widgets.Select(
            name="Group by",
            options=["Batch", "Cell", "Composition", "Formulation", "Date", "None"],
            value=self.group_by,
            sizing_mode="stretch_width",
            margin=0,
            css_classes=["kabal-group-by-select"],
            stylesheets=[LIBRARY_FIELD_CSS],
            styles={"flex": "1 1 0", "min-width": "0"},
        )

        def on_group_by_change(event: Any) -> None:
            if get_busy_controller().is_busy:
                return
            self.group_by = event.new
            self.rebuild_tree()

        self.group_by_select.param.watch(on_group_by_change, "value")

        # 2b. Technique filter (multi-select dropdown; nothing selected = All), next to Group by
        self.technique_select = pn.widgets.MultiChoice(
            name="Technique",
            options=[],
            value=[],
            placeholder="All",
            sizing_mode="stretch_width",
            margin=0,
            css_classes=["kabal-technique-select"],
            stylesheets=[LIBRARY_FIELD_CSS],
            styles={"flex": "1.4 1 0", "min-width": "0"},
        )

        def on_technique_change(event: Any) -> None:
            if get_busy_controller().is_busy or self._updating_technique_options:
                return
            self.technique_filter = [
                self._technique_options[label] for label in event.new if label in self._technique_options
            ]
            self.rebuild_tree()

        self.technique_select.param.watch(on_technique_change, "value")

        # 3. Experiments Tree / List Container: takes the height that is left under the controls and scrolls on its own
        self.tree_container = pn.Column(
            sizing_mode="stretch_width",
            margin=(0, 0, 0, 0),
            css_classes=["kabal-library-list"],
            styles={
                "flex": "1 1 0",
                "min-height": "0",
                "overflow-y": "auto",
                "overflow-x": "hidden",
                "padding-bottom": "72px" if self.select_mode else "16px",  # room under the last row for the floating bar
            },
        )

        # 4. Filters Section (Below)
        self.role_filter_select = pn.widgets.Select(
            name="Cell Role",
            options=["All", "active", "control"],
            value=self.cell_role_filter,
            sizing_mode="stretch_width",
        )

        def on_role_filter(event: Any) -> None:
            if get_busy_controller().is_busy:
                return
            self.cell_role_filter = event.new
            self.rebuild_tree()

        self.role_filter_select.param.watch(on_role_filter, "value")

        self.composition_select = pn.widgets.MultiChoice(
            name="Composition",
            options=[],
            value=[],
            placeholder="All",
            sizing_mode="stretch_width",
            css_classes=["kabal-composition-filter"],
        )

        def on_composition_filter(event: Any) -> None:
            if get_busy_controller().is_busy or self._updating_composition_options:
                return
            self.composition_filter = list(event.new)
            self.rebuild_tree()

        self.composition_select.param.watch(on_composition_filter, "value")

        self.formulation_select = pn.widgets.MultiChoice(
            name="Formulation",
            options=[],
            value=[],
            placeholder="All",
            sizing_mode="stretch_width",
            css_classes=["kabal-formulation-filter"],
        )
        self._updating_formulation_options = False

        def on_formulation_filter(event: Any) -> None:
            if get_busy_controller().is_busy or self._updating_formulation_options:
                return
            self.formulation_filter = list(event.new)
            self.rebuild_tree()

        self.formulation_select.param.watch(on_formulation_filter, "value")

        self.dup_switch = pn.widgets.Switch(
            name="Show Duplicates",
            value=self.show_duplicates,
            width=40,
        )

        def on_dup_toggle(event: Any) -> None:
            if get_busy_controller().is_busy:
                return
            self.show_duplicates = event.new
            self.rebuild_tree()

        self.dup_switch.param.watch(on_dup_toggle, "value")

        filters_card = pn.Card(
            self.role_filter_select,
            self.composition_select,
            self.formulation_select,
            pn.Row(
                pn.pane.HTML(
                    "<small style='color: #64748b; font-size: 0.8rem;'>Include duplicate files</small>",
                    margin=(4, 5, 0, 0),
                ),
                self.dup_switch,
                margin=(5, 0, 0, 0),
            ),
            title="Filters",
            collapsed=True,
            sizing_mode="stretch_width",
            header_background="#ffffff",
            header_color="#1c1d1f",
            margin=(0, 0, 8, 0),
            css_classes=["kabal-library-filters-card"],
            stylesheets=[FILTERS_CARD_CSS],
            styles={"flex": "0 0 auto"},
        )

        self.action_bar = LibraryActionBar(
            lambda: self.catalog,
            self._action_selection,
            self._library_edited,
        )
        # selection mode: a floating bar at the bottom of the Library, "N selected · Delete · Cancel" (red only on Delete)
        self.selection_count = pn.pane.HTML(
            "", margin=0, css_classes=["kabal-selection-count"], styles={"flex": "1 1 auto", "min-width": "0"}
        )
        self.selection_delete_btn = pn.widgets.Button(
            name="Delete",
            description="Delete the selected experiments (asks for confirmation)",
            button_type="light",
            disabled=True,
            height=32,
            margin=0,
            stylesheets=[SELECTION_DELETE_CSS],
            css_classes=["kabal-selection-delete"],
        )
        self.selection_delete_btn.on_click(lambda _e: self._request_delete_selected())
        self.selection_cancel_btn = pn.widgets.Button(
            name="Cancel",
            description="Leave selection mode (Esc)",
            button_type="light",
            height=32,
            margin=0,
            stylesheets=[SELECTION_CANCEL_CSS],
            css_classes=["kabal-selection-cancel"],
        )
        self.selection_cancel_btn.on_click(lambda _e: self.set_select_mode(False))
        self.selection_bar = pn.Row(
            self.selection_count,
            self.selection_delete_btn,
            self.selection_cancel_btn,
            visible=self.select_mode,
            margin=0,
            css_classes=["kabal-selection-bar"],
            styles={
                "position": "absolute",
                "left": "12px",
                "bottom": "12px",
                "width": "calc(100% - 24px)",
                "z-index": "20",
                "align-items": "center",
                "gap": "8px",
                "padding": "8px 8px 8px 14px",
                "box-sizing": "border-box",
                "background": "#ffffff",
                "border": "1px solid #e3e1dc",
                "border-radius": "10px",
                "box-shadow": "0 8px 24px rgba(15, 23, 42, 0.14), 0 1px 3px rgba(15, 23, 42, 0.08)",
            },
        )
        self._refresh_selection_bar()
        # "Regroup XPS entries" (user's request of 2026-11-17): shown only while entries share a batch and name; two steps (the plan, then Yes)
        self.xps_regroup_note = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-regroup-note"])
        self.xps_regroup_btn = pn.widgets.Button(
            name="Regroup XPS entries", button_type="default", height=28, margin=(4, 6, 0, 0), css_classes=["kabal-xps-regroup"],
            description="Merge XPS entries that share a batch and name (a depth profile and the surface spectra imported separately)",
        )  # fmt: skip
        self.xps_regroup_cancel = pn.widgets.Button(
            name="Cancel", button_type="default", height=28, margin=(4, 0, 0, 0), visible=False, css_classes=["kabal-xps-regroup-cancel"]
        )  # fmt: skip
        self.xps_regroup_btn.on_click(lambda _e: self._on_regroup_clicked())
        self.xps_regroup_cancel.on_click(lambda _e: self._cancel_regroup())
        self.xps_regroup_box = pn.Column(
            self.xps_regroup_note, pn.Row(self.xps_regroup_btn, self.xps_regroup_cancel, margin=0),
            sizing_mode="stretch_width", visible=False, margin=(0, 0, 8, 0), css_classes=["kabal-xps-regroup-box"],
            styles={"background": "#fffbeb", "border": "1px solid #fde68a", "border-radius": "6px", "padding": "6px 8px"},
        )  # fmt: skip
        controls = pn.Column(
            header_row,
            self.search_input,
            pn.Row(
                self.group_by_select, self.technique_select, margin=(0, 0, 8, 0), sizing_mode="stretch_width",
                styles={"gap": "8px", "align-items": "flex-start"}, css_classes=["kabal-library-fields"],
            ),
            filters_card,
            self.xps_regroup_box,
            self.action_bar.panel,
            margin=0,
            sizing_mode="stretch_width",
            css_classes=["kabal-library-controls"],
            styles={"flex": "0 0 auto"},
        )
        self._panel.extend([controls, self.tree_container, self.selection_bar, self.selection_keys])
        self.action_bar.refresh()
        self.rebuild_tree()

    def _library_edited(self, message: str) -> None:
        """The action bar changed some items: regroup the list and let the app refresh the views."""
        self.rebuild_tree()
        if self.on_library_edited:
            self.on_library_edited(message)

    def _refresh_action_bar(self) -> None:
        bar = getattr(self, "action_bar", None)
        if bar is not None:
            bar.refresh()
        self._refresh_tick_boxes()

    # ------------------------------------------------------------------------------- select all / none (2026-11-18)

    def _tick_scope(self) -> str | None:
        """Which ticks the select-all boxes act on: ``delete`` in selection mode, ``compare`` while the Compare ticks are shown,
        else ``None`` (the boxes are hidden: Experiment mode outside selection mode)."""
        if self.is_collapsed:
            return None
        if self.select_mode:
            return "delete"
        return "compare" if self._compare_ticks_shown() else None

    def _rendered_items(self, scope: str) -> dict[str, list[str]]:
        """The rows on screen that carry a tick of ``scope``, by kind (selection mode ticks experiments only)."""
        if scope == "delete":
            return {"exp": list(self._delete_checkbox_map), "scan": list(self._delete_scan_checkbox_map), "xps": list(self._delete_xps_checkbox_map)}
        return {"exp": list(self._checkbox_map), "scan": list(self._scan_checkbox_map), "xps": list(self._xps_checkbox_map)}

    def _ticked_items(self, scope: str) -> dict[str, set[str]]:
        if scope == "delete":
            return {"exp": set(self.delete_selected_ids), "scan": set(self.delete_selected_scans), "xps": set(self.delete_selected_xps)}
        return {"exp": set(self.compared_experiment_ids), "scan": set(self.compared_scan_ids), "xps": set(self.compared_xps_ids)}

    def _scope_items(self, scope: str, group: dict[str, Any] | None) -> dict[str, list[str]]:
        """The rows a box acts on: its group's rows, or for the Library box every row that is shown. Rows hidden by the search or
        the filters are not drawn at all; rows of a collapsed group are not shown, so the Library box leaves them alone."""
        rendered = self._rendered_items(scope)
        if group is not None:
            return {k: [i for i in group[k] if i in rendered[k]] for k in rendered}
        if not self._groups:  # a flat list
            return rendered
        out: dict[str, list[str]] = {"exp": [], "scan": [], "xps": []}
        for g in self._groups:
            if g["rows_box"].visible:
                for k, bucket in out.items():
                    bucket.extend(i for i in g[k] if i in rendered[k])
        return out

    def _state_for(self, scope: str, group: dict[str, Any] | None) -> str:
        items, ticked = self._scope_items(scope, group), self._ticked_items(scope)
        total = sum(len(v) for v in items.values())
        return state_of(sum(1 for k, v in items.items() for i in v if i in ticked[k]), total)

    def _refresh_tick_boxes(self) -> None:
        """Show or hide the select-all boxes and set their state from the ticks."""
        scope = self._tick_scope()
        boxes = [(getattr(self, "tick_all", None), None)] + [(g["box"], g) for g in self._groups]
        for box, group in boxes:
            if box is None:
                continue
            box.visible = scope is not None
            if scope is not None:
                box.set_state(self._state_for(scope, group))

    def _tick_all_clicked(self, group: dict[str, Any] | None, state: str) -> None:
        """Empty or partial: tick every row of the box; ticked: untick them. Done in one step (one refresh of the views)."""
        scope = self._tick_scope()
        if scope is None or (get_busy_controller().is_busy and not self._loading_compare()):
            return
        if scope != "delete":
            self._abort_compare_load()
        items = self._scope_items(scope, group)
        want = state != ALL
        if not any(items.values()):
            return
        if scope == "delete":
            for kind, attr, cmap in (
                ("exp", "delete_selected_ids", self._delete_checkbox_map), ("scan", "delete_selected_scans", self._delete_scan_checkbox_map),
                ("xps", "delete_selected_xps", self._delete_xps_checkbox_map),
            ):  # fmt: skip
                curr = [i for i in getattr(self, attr) if i not in items[kind]]
                setattr(self, attr, curr + (list(items[kind]) if want else []))
                for i in items[kind]:
                    chk = cmap.get(i)
                    if chk is not None and chk.value != want:
                        chk.value = want  # its watcher finds the list already right
            self._refresh_selection_bar()
            self._refresh_tick_boxes()
            return

        def _apply() -> None:
            def merged(current: list[str], ids: list[str]) -> list[str]:
                rest = [i for i in current if i not in ids]
                return rest + (list(ids) if want else [])

            before = (list(self.compared_experiment_ids), list(self.compared_scan_ids), list(self.compared_xps_ids))
            self.compared_experiment_ids = merged(before[0], items["exp"])
            self.compared_scan_ids = merged(before[1], items["scan"])
            self.compared_xps_ids = merged(before[2], items["xps"])
            for kind, cmap in (("exp", self._checkbox_map), ("scan", self._scan_checkbox_map), ("xps", self._xps_checkbox_map)):
                for i in items[kind]:
                    chk = cmap.get(i)
                    if chk is not None and chk.value != want:
                        chk.value = want
            if self.compared_experiment_ids != before[0]:
                self._update_selected_dataset_ids()
            if self.compared_scan_ids != before[1] and self.on_scan_comparison_changed:
                self.on_scan_comparison_changed(list(self.compared_scan_ids))
            if self.compared_xps_ids != before[2] and self.on_xps_comparison_changed:
                self.on_xps_comparison_changed(list(self.compared_xps_ids))
            self._refresh_action_bar()

        run_busy(_apply, label="Selecting all…" if want else "Clearing the selection…")

    def _loading_compare(self) -> bool:
        fn = self.compare_loading
        return bool(fn()) if callable(fn) else False

    def _abort_compare_load(self) -> None:
        """A tick is about to change the Compare selection: a running load of the old one stops at once."""
        if callable(self.abort_compare_load):
            self.abort_compare_load()

    def refresh_technique_options(self) -> None:
        """The Technique dropdown offers the techniques the project has (GCPL/MB, PEIS, CV, OCV, XRD ...), not a fixed list. A selected
        technique that no longer exists is dropped from the filter."""
        try:
            inventory = self.catalog.technique_inventory() if self.catalog else {}
        except Exception:
            logger.exception("Could not derive the technique options")
            inventory = {}
        opts = filter_options(inventory)
        if opts == self._technique_options:
            return
        self._technique_options = opts
        keep = [label for label in self.technique_select.value if label in opts]
        self._updating_technique_options = (
            True  # the tree is being rebuilt by the caller: no nested rebuild from the dropdown
        )
        try:
            self.technique_select.options = list(opts)
            self.technique_select.value = keep
        finally:
            self._updating_technique_options = False
        wanted = [opts[label] for label in keep]
        if wanted != self.technique_filter:
            self.technique_filter = wanted

    def refresh_composition_options(self, compositions: list[str]) -> None:
        """The Composition filter offers the compositions of the project (one entry per spelling-insensitive key). A ticked composition
        that no longer exists is dropped."""
        seen = self._canonical_spellings(compositions)
        options = sorted(seen.values(), key=str.casefold)
        if options == list(self.composition_select.options):
            return
        keep = [c for c in self.composition_select.value if composition_key(c) in seen]
        keep = [seen[composition_key(c)] for c in keep]
        self._updating_composition_options = True
        try:
            self.composition_select.options = options
            self.composition_select.value = keep
        finally:
            self._updating_composition_options = False
        self.composition_filter = keep

    @staticmethod
    def _canonical_spellings(compositions: list[str]) -> dict[str, str]:
        """``composition_key -> the spelling shown`` (the first in plain string order, so the choice is the same on every run)."""
        seen: dict[str, str] = {}
        for c in sorted(c.strip() for c in compositions if c and c.strip()):
            seen.setdefault(composition_key(c), c)
        return seen

    def refresh_formulation_options(self, labels: list[str]) -> None:
        """The Formulation filter offers every formulation in use (own or inherited from the batch) and "No formulation"."""
        options = sorted({lbl or NO_FORMULATION for lbl in labels}, key=lambda x: (x == NO_FORMULATION, x.casefold()))
        if options == list(self.formulation_select.options):
            return
        keep = [v for v in self.formulation_select.value if v in options]
        self._updating_formulation_options = True
        try:
            self.formulation_select.options = options
            self.formulation_select.value = keep
        finally:
            self._updating_formulation_options = False
        self.formulation_filter = keep

    def _passes_formulation(self, experiment_id: str) -> bool:
        if not self.formulation_filter:
            return True
        return (self._formulations.get(experiment_id) or NO_FORMULATION) in self.formulation_filter

    def _passes_composition(self, composition: str | None) -> bool:
        if not self.composition_filter:
            return True
        return composition_key(composition) in {composition_key(c) for c in self.composition_filter}

    def set_active_xrd_scan(self, scan_id: str | None) -> None:
        """Highlight an XRD scan row (the experiment highlight is left as it is)."""
        self.active_xrd_scan_id = scan_id or ""
        self.rebuild_tree()

    def set_active_xps(self, acq_id: str | None) -> None:
        """Highlight an XPS sample row (the experiment highlight is left as it is)."""
        self.active_xps_id = acq_id or ""
        self.rebuild_tree()

    def _visible_xps(self) -> list[Any]:
        """XPS sample entries (acquisitions without an experiment) that pass the search box, the Technique and the Composition filters."""
        if not self.catalog or not passes_filter(["xps"], self.technique_filter):
            return []
        try:
            acqs = XpsStore(self.catalog).list_acquisitions()
        except Exception:
            logger.exception("Could not list the XPS acquisitions")
            return []
        acqs = [a for a in acqs if not a.experiment_id and self._passes_composition(a.composition)]
        q = (self.search_query or "").casefold()
        if not q:
            return acqs
        return [
            a for a in acqs
            if q in " ".join(filter(None, [a.name, a.batch, a.composition, a.state, a.acq_id, a.source_filename])).casefold()
        ]  # fmt: skip

    def _visible_xrd_scans(self) -> list[Any]:
        """Sample-only XRD entries (scans without an experiment) that pass the search box and the Technique dropdown.

        Scans linked to an experiment are not listed: they live on that experiment's XRD card. The cell-role filter does not apply."""
        if not self.catalog or not passes_filter(["xrd"], self.technique_filter):
            return []
        try:
            scans = XrdStore(self.catalog).list_scans()
        except Exception:
            logger.exception("Could not list the XRD scans")
            return []
        scans = [s for s in scans if not s.experiment_id and self._passes_composition(s.composition)]
        q = (self.search_query or "").casefold()
        if not q:
            return scans
        return [
            s
            for s in scans
            if q in " ".join(filter(None, [s.name, s.batch, s.sample_name, s.composition, s.scan_type, s.scan_id])).casefold()
        ]

    def set_active_experiment(self, exp_id: str | None) -> None:
        """Mark an experiment as actively inspected and highlight its row."""
        self.active_experiment_id = exp_id or ""
        self.inspector_item_id = exp_id or ""
        self.inspector_item_type = "experiment" if exp_id else ""
        self.rebuild_tree()

    def toggle_comparison(self, exp_id: str, is_compared: bool) -> None:
        """Add or remove an experiment from the comparison set."""
        curr = list(self.compared_experiment_ids)
        if is_compared and exp_id not in curr:
            curr.append(exp_id)
        elif not is_compared and exp_id in curr:
            curr.remove(exp_id)
        self.compared_experiment_ids = curr
        chk = self._checkbox_map.get(exp_id)
        if chk is not None and chk.value != is_compared:
            chk.value = is_compared
        self._update_selected_dataset_ids()
        self._refresh_action_bar()

    def _sync_comparison(self) -> None:
        """Tell the views the current comparison list (the Library ticks; it reads the list when it runs, so one call covers
        every tick made meanwhile)."""
        self._update_selected_dataset_ids()
        self._refresh_action_bar()

    @property
    def selected_comparison_experiment_ids(self) -> list[str]:
        """List of experiment IDs currently selected for comparison."""
        return list(self.compared_experiment_ids)

    def set_checkboxes_visible(self, visible: bool) -> None:
        """Show or hide comparison checkboxes in the library."""
        self.checkboxes_visible = visible
        shown = self._compare_ticks_shown()
        for chk in self._checkbox_map.values():
            chk.visible = shown
        for chk in self._scan_checkbox_map.values():
            chk.visible = shown
        for chk in self._xps_checkbox_map.values():
            chk.visible = shown
        self._refresh_action_bar()

    def _compare_ticks_shown(self) -> bool:
        """The Compare ticks are on screen (Compare mode, not in selection mode)."""
        return self.checkboxes_visible and not self.select_mode

    # ------------------------------------------------------------------------------------------- selection mode (10g)

    def _select_btn_classes(self) -> list[str]:
        return ["kabal-library-select-btn", "kabal-lib-icon-btn"] + (["kabal-on"] if self.select_mode else [])

    def set_select_mode(self, on: bool) -> None:
        """Enter or leave selection mode. Leaving clears the selection ticks; the Compare ticks were never touched and show again."""
        on = bool(on)
        if on == self.select_mode:
            return
        if on and get_busy_controller().is_busy:
            return
        self.select_mode = on
        self.delete_selected_ids = []
        self.delete_selected_scans = []
        self.delete_selected_xps = []
        self.selection_keys.active = on
        btn = getattr(self, "select_btn", None)
        if btn is not None:
            btn.css_classes = self._select_btn_classes()
        bar = getattr(self, "action_bar", None)
        if bar is not None and bar._open:
            bar._toggle(None)
        tree = getattr(self, "tree_container", None)
        if tree is not None:  # room under the last row, so the floating bar never covers it
            tree.styles = {**tree.styles, "padding-bottom": "72px" if on else "16px"}
        self.rebuild_tree()
        self._refresh_selection_bar()
        self._refresh_action_bar()

    def toggle_delete_selection(self, exp_id: str, ticked: bool) -> None:
        """Tick or untick an experiment in selection mode."""
        curr = list(self.delete_selected_ids)
        if ticked and exp_id not in curr:
            curr.append(exp_id)
        elif not ticked and exp_id in curr:
            curr.remove(exp_id)
        else:
            return
        self.delete_selected_ids = curr
        chk = self._delete_checkbox_map.get(exp_id)
        if chk is not None and chk.value != ticked:
            chk.value = ticked
        self._refresh_selection_bar()

    def toggle_delete_item(self, kind: str, item_id: str, ticked: bool) -> None:
        """Tick or untick a sample-only XRD scan (`scan`) or an XPS sample entry (`xps`) in selection mode."""
        attr, cmap = ("delete_selected_scans", self._delete_scan_checkbox_map) if kind == "scan" else ("delete_selected_xps", self._delete_xps_checkbox_map)
        curr = list(getattr(self, attr))
        if ticked and item_id not in curr:
            curr.append(item_id)
        elif not ticked and item_id in curr:
            curr.remove(item_id)
        else:
            return
        setattr(self, attr, curr)
        chk = cmap.get(item_id)
        if chk is not None and chk.value != ticked:
            chk.value = ticked
        self._refresh_selection_bar()

    def delete_selection_count(self) -> int:
        return len(self.delete_selected_ids) + len(self.delete_selected_scans) + len(self.delete_selected_xps)

    def _refresh_selection_bar(self) -> None:
        bar = getattr(self, "selection_bar", None)
        if bar is None:
            return
        n = self.delete_selection_count()
        bar.visible = self.select_mode and not self.is_collapsed
        self.selection_count.object = (
            f"<div style='font-size:14px; font-weight:600; color:#1c1d1f; white-space:nowrap; line-height:32px;'>{n} selected</div>"
        )
        self.selection_delete_btn.disabled = n == 0
        self._refresh_tick_boxes()

    def _request_delete_selected(self) -> None:
        if get_busy_controller().is_busy or not self.delete_selection_count():
            return
        if self.on_delete_items_requested:
            self.on_delete_items_requested(list(self.delete_selected_ids), list(self.delete_selected_scans), list(self.delete_selected_xps))
            return
        if self.on_delete_experiments_requested:
            self.on_delete_experiments_requested(list(self.delete_selected_ids))

    def _action_selection(self) -> tuple[list[str], list[str]]:
        """The ticks the action bar applies to: the Compare ticks while they are shown. The selection is kept in Experiment and
        Dashboard mode (Phase 10e), but there it is not on screen, so the bar does not act on it."""
        if not self._compare_ticks_shown():
            return [], []
        return list(self.compared_experiment_ids), list(self.compared_scan_ids)

    # ------------------------------------------------------------------------------------------ regroup XPS entries

    def refresh_xps_regroup(self) -> None:
        """Show the Regroup box while two XPS entries share a batch and name (or such a group is held back by contradicting values)."""
        self._regroup_confirming = False
        self.xps_regroup_cancel.visible = False
        self.xps_regroup_btn.name = "Regroup XPS entries"
        plan = None
        if self.catalog:
            try:
                plan = XpsStore(self.catalog).regroup_plan()
            except Exception:
                logger.exception("Could not check the XPS entries for regrouping")
        if plan is None or not (plan.steps or plan.skipped):
            self.xps_regroup_box.visible = False
            return
        parts = []
        if plan.steps:
            n = plan.n_merged
            parts.append(f"{n} XPS entr{'y' if n == 1 else 'ies'} share a batch and name with another one (a profile and surface spectra "
                         "imported separately?).")  # fmt: skip
        if plan.skipped:
            parts.append(f"{len(plan.skipped)} group{'s' if len(plan.skipped) != 1 else ''} cannot be merged: their values differ.")
        self.xps_regroup_note.object = (
            "<div style='font-size:12px; color:#92400e; line-height:1.4;'>" + html.escape(" ".join(parts)) + "</div>"
        )
        self.xps_regroup_btn.visible = bool(plan.steps)
        self.xps_regroup_box.visible = True

    def _on_regroup_clicked(self) -> None:
        if not self.catalog:
            return
        store = XpsStore(self.catalog)
        plan = store.regroup_plan()
        if not plan.steps:
            self.refresh_xps_regroup()
            return
        if not self._regroup_confirming:  # step 1: say exactly what will be merged
            self._regroup_confirming = True
            self.xps_regroup_note.object = (
                "<div style='font-size:12px; color:#92400e; line-height:1.4;'>"
                + "<br>".join(html.escape(ln) for ln in plan.summary().splitlines())
                + "<br>The files and spectra are kept; the first entry keeps its own settings. Merge?</div>"
            )
            self.xps_regroup_btn.name = f"Yes, merge {plan.n_merged}"
            self.xps_regroup_cancel.visible = True
            return
        try:  # step 2
            done = store.regroup_entries(plan)
        except Exception as exc:
            logger.exception("Regroup XPS entries failed")
            self.xps_regroup_note.object = f"<div style='font-size:12px; color:#b91c1c;'>Regroup failed: {html.escape(str(exc))}</div>"
            return
        self.rebuild_tree()
        if self.on_library_edited:
            n = done.n_merged
            self.on_library_edited(f"{n} XPS entr{'y' if n == 1 else 'ies'} merged into {len(done.steps)}")

    def _cancel_regroup(self) -> None:
        self.refresh_xps_regroup()

    def prune_missing(self) -> bool:
        """Drop deleted experiments / scans from the Compare ticks, silently (no callback). True when any was dropped."""
        if not self.catalog:
            return False
        exps = [e for e in self.compared_experiment_ids if self.catalog.get_experiment(e)]
        scans = list(self.compared_scan_ids)
        if scans:
            try:
                store = XrdStore(self.catalog)
                scans = [s for s in scans if (sc := store.get_scan(s)) is not None and not sc.experiment_id]
            except Exception:
                logger.exception("Could not check the ticked XRD scans")
        xps = list(self.compared_xps_ids)
        if xps:
            try:
                store_x = XpsStore(self.catalog)
                xps = [x for x in xps if (a := store_x.get(x)) is not None and a.is_entry]
            except Exception:
                logger.exception("Could not check the ticked XPS samples")
        dels = [e for e in self.delete_selected_ids if self.catalog.get_experiment(e)]
        changed = exps != list(self.compared_experiment_ids) or scans != list(self.compared_scan_ids) or xps != list(self.compared_xps_ids)
        if changed:
            self.compared_experiment_ids = exps
            self.compared_scan_ids = scans
            self.compared_xps_ids = xps
            self._update_selected_dataset_ids(notify=False)
        if dels != list(self.delete_selected_ids):
            self.delete_selected_ids = dels
            self._refresh_selection_bar()
        try:  # deleted scans / XPS entries leave the selection-mode ticks silently too
            dscan = [s for s in self.delete_selected_scans if (sc := XrdStore(self.catalog).get_scan(s)) is not None and not sc.experiment_id]
            dxps = [x for x in self.delete_selected_xps if (a := XpsStore(self.catalog).get(x)) is not None and a.is_entry]
        except Exception:
            logger.exception("Could not check the selected XRD / XPS entries")
            dscan, dxps = list(self.delete_selected_scans), list(self.delete_selected_xps)
        if dscan != list(self.delete_selected_scans) or dxps != list(self.delete_selected_xps):
            self.delete_selected_scans, self.delete_selected_xps = dscan, dxps
            self._refresh_selection_bar()
        return changed

    def restore_comparison(self, exp_ids: list[str], scan_ids: list[str], xps_ids: list[str] | None = None) -> None:
        """Set the Compare ticks from a stored selection without calling back (startup / project open); missing ids are dropped.
        ``xps_ids`` ``None`` keeps the XPS ticks as they are."""
        self.compared_experiment_ids = list(dict.fromkeys(exp_ids))
        self.compared_scan_ids = list(dict.fromkeys(scan_ids))
        if xps_ids is not None:
            self.compared_xps_ids = list(dict.fromkeys(xps_ids))
        self.prune_missing()
        self._update_selected_dataset_ids(notify=False)
        self.rebuild_tree()
        self._refresh_action_bar()

    @property
    def selected_comparison_scan_ids(self) -> list[str]:
        """Sample-only XRD entries currently ticked for the comparison."""
        return list(self.compared_scan_ids)

    def toggle_scan_comparison(self, scan_id: str, is_compared: bool) -> None:
        """Add or remove a sample-only XRD entry from the comparison."""
        curr = list(self.compared_scan_ids)
        if is_compared and scan_id not in curr:
            curr.append(scan_id)
        elif not is_compared and scan_id in curr:
            curr.remove(scan_id)
        else:
            return
        self.compared_scan_ids = curr
        chk = self._scan_checkbox_map.get(scan_id)
        if chk is not None and chk.value != is_compared:
            chk.value = is_compared
        self._refresh_action_bar()
        if self.on_scan_comparison_changed:
            self.on_scan_comparison_changed(list(curr))

    @property
    def selected_comparison_xps_ids(self) -> list[str]:
        """XPS sample entries currently ticked for the comparison."""
        return list(self.compared_xps_ids)

    def toggle_xps_comparison(self, acq_id: str, is_compared: bool) -> None:
        """Add or remove an XPS sample entry from the comparison."""
        curr = list(self.compared_xps_ids)
        if is_compared and acq_id not in curr:
            curr.append(acq_id)
        elif not is_compared and acq_id in curr:
            curr.remove(acq_id)
        else:
            return
        self.compared_xps_ids = curr
        chk = self._xps_checkbox_map.get(acq_id)
        if chk is not None and chk.value != is_compared:
            chk.value = is_compared
        self._refresh_action_bar()
        if self.on_xps_comparison_changed:
            self.on_xps_comparison_changed(list(curr))

    def set_scan_comparison(self, scan_ids: list[str]) -> None:
        """Set the ticked sample-only XRD entries directly (no callback)."""
        self.compared_scan_ids = list(scan_ids)
        for sid, chk in self._scan_checkbox_map.items():
            chk.value = sid in self.compared_scan_ids
        self._refresh_action_bar()

    def set_comparison(self, exp_ids: list[str]) -> None:
        """Set comparison set directly to a specific list of experiment IDs."""
        self.compared_experiment_ids = list(exp_ids)
        for eid, chk in self._checkbox_map.items():
            chk.value = eid in self.compared_experiment_ids
        self._update_selected_dataset_ids()
        self._refresh_action_bar()

    def clear_comparison(self) -> None:
        """Clear all experiments (and sample-only XRD entries) from comparison."""
        self.compared_experiment_ids = []
        self.compared_scan_ids = []
        self.compared_xps_ids = []
        for chk in self._checkbox_map.values():
            chk.value = False
        for chk in self._scan_checkbox_map.values():
            chk.value = False
        for chk in self._xps_checkbox_map.values():
            chk.value = False
        self._update_selected_dataset_ids()
        self._refresh_action_bar()

    def _update_selected_dataset_ids(self, notify: bool = True) -> None:
        """Derive selected_dataset_ids from compared_experiment_ids and notify listeners (unless ``notify`` is False)."""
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
        if notify and self.on_selection_changed:
            self.on_selection_changed(self.selected_dataset_ids)

    def rebuild_tree(self) -> None:
        """Re-render experiment rows grouped according to user preference."""
        self._groups = []
        try:
            self._rebuild_tree_body()
        finally:
            self._refresh_tick_boxes()

    def _rebuild_tree_body(self) -> None:
        self.tree_container.clear()
        self._checkbox_map.clear()
        self._scan_checkbox_map.clear()
        self._xps_checkbox_map.clear()
        self._delete_checkbox_map.clear()
        self._delete_scan_checkbox_map.clear()
        self._delete_xps_checkbox_map.clear()
        self.prune_missing()  # a deleted experiment leaves the Compare selection silently (Phase 10e)
        self.refresh_xps_regroup()
        self._row_trash.clear()
        self.refresh_technique_options()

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
        try:
            self.refresh_composition_options(XrdStore(self.catalog).composition_names())
        except Exception:
            logger.exception("Could not list the compositions")

        try:
            self._formulations = self.catalog.formulation_labels()
            self.refresh_formulation_options(list(self._formulations.values()))
        except Exception:
            logger.exception("Could not list the formulations")
            self._formulations = {}

        # Apply technique and cell role filters (technique keys come from each experiment's data, one query for the project)
        try:
            self._technique_keys = self.catalog.experiment_technique_keys()
        except Exception:
            logger.exception("Could not derive the technique tags")
            self._technique_keys = {}
        filtered_experiments = []
        for exp in all_experiments:
            role = (exp.get("cell_role") or "active").lower()
            role_ok = (self.cell_role_filter == "All") or (role == self.cell_role_filter.lower())
            keys = self._technique_keys.get(exp["experiment_id"], [])
            if (
                role_ok
                and passes_filter(keys, self.technique_filter)
                and self._passes_composition(exp.get("composition"))
                and self._passes_formulation(exp["experiment_id"])
            ):
                filtered_experiments.append(exp)

        scans = self._visible_xrd_scans()
        xps_items = self._visible_xps()
        # the files of one sample are one entry (120 and 151 are both B25_035V_Dch_01); two entries of different batches can still
        # share a name: those rows also show their XPS id
        names = [a.name for a in xps_items]
        self._xps_dup_names = {n for n in names if names.count(n) > 1}
        self._xps_summaries: dict[str, Any] = {}
        if xps_items and self.catalog:
            try:
                self._xps_summaries = XpsStore(self.catalog).entry_summaries()
            except Exception:
                logger.exception("Could not read the XPS file summaries")
        batch_names = self.catalog.batch_names() if (self.catalog and scans) else []
        self._batch_states = {s.scan_id: scan_batch_state(s, batch_names)[1] for s in scans}  # amber marker of the rows

        if not filtered_experiments and not scans and not xps_items:
            self.tree_container.append(
                pn.pane.Markdown(
                    "*No matching experiments found.*",
                    styles={"color": "#64748b", "font-style": "italic", "padding": "10px"},
                )
            )
            return

        from kabal.core.linking import disambiguate_experiment_labels

        self._label_map = disambiguate_experiment_labels(filtered_experiments)

        # Grouping
        if self.group_by == "Batch":
            groups: dict[str, list[dict[str, Any]]] = {}
            for exp in filtered_experiments:
                raw_b = exp.get("batch")
                b = raw_b.strip() if isinstance(raw_b, str) and raw_b.strip() else "No batch"
                groups.setdefault(b, []).append(exp)

            scans_by_batch: dict[str, list[Any]] = {}
            by_fold = {batch_key(name): name for name in groups}
            for scan in scans:
                b = scan_batch(scan, batch_names) or "No batch"
                b = by_fold.setdefault(batch_key(b), b)  # "b21" joins "B21"; "V2S3LI2S-1-1M" joins "V2S3-Li2S_1-1M" (case, "-" and "_" ignored)
                scans_by_batch.setdefault(b, []).append(scan)
                groups.setdefault(b, [])
            xps_by_batch: dict[str, list[Any]] = {}
            for acq in xps_items:
                b = by_fold.setdefault(batch_key(acq.batch or "No batch"), acq.batch or "No batch")
                xps_by_batch.setdefault(b, []).append(acq)
                groups.setdefault(b, [])

            # Render batch groups (experiments, then the XRD scans of the same batch)
            for group_name in sorted(groups.keys(), key=lambda x: (x == "No batch", x)):
                exps = groups[group_name]
                section = self._render_group_section(
                    f"Batch: {group_name}", exps, scans_by_batch.get(group_name, []), xps_by_batch.get(group_name, [])
                )
                self.tree_container.append(section)

        elif self.group_by == "Cell":
            groups: dict[str, list[dict[str, Any]]] = {}
            for exp in filtered_experiments:
                c = exp.get("cell_id") or "No cell"
                groups.setdefault(c, []).append(exp)

            for group_name in sorted(groups.keys(), key=lambda x: (x == "No cell", x)):
                exps = groups[group_name]
                section = self._render_group_section(f"Cell: {group_name}", exps)
                self.tree_container.append(section)
            if scans:
                self.tree_container.append(self._render_group_section("Samples (XRD only)", [], scans))
            if xps_items:
                self.tree_container.append(self._render_group_section("Samples (XPS only)", [], [], xps_items))

        elif self.group_by == "Composition":
            # one group per composition key: "V2S3Li2S_1-1M" and "V2S3-LI2S_1-1M" are one group, shown with the first spelling met
            comp_groups: dict[str, tuple[str, list[dict[str, Any]], list[Any]]] = {}
            names = [str(e.get("composition") or "") for e in filtered_experiments] + [s.composition or "" for s in scans]
            spelling = self._canonical_spellings(names)
            for exp in filtered_experiments:
                key = composition_key(exp.get("composition"))
                comp_groups.setdefault(key, (spelling.get(key, "No composition"), [], []))[1].append(exp)
            for scan in scans:
                key = composition_key(scan.composition)
                comp_groups.setdefault(key, (spelling.get(key, "No composition"), [], []))[2].append(scan)
            xps_by_comp: dict[str, list[Any]] = {}
            for acq in xps_items:
                key = composition_key(acq.composition)
                comp_groups.setdefault(key, (spelling.get(key, acq.composition or "No composition"), [], []))
                xps_by_comp.setdefault(key, []).append(acq)
            for key in sorted(comp_groups, key=lambda k: (k == "", comp_groups[k][0].casefold())):
                label, exps, group_scans = comp_groups[key]
                self.tree_container.append(
                    self._render_group_section(f"Composition: {label}", exps, group_scans, xps_by_comp.get(key, []))
                )

        elif self.group_by == "Formulation":
            # one group per electrode formulation (the experiment's own, else its batch's); XRD scans have none
            form_groups: dict[str, list[dict[str, Any]]] = {}
            for exp in filtered_experiments:
                form_groups.setdefault(self._formulations.get(exp["experiment_id"]) or NO_FORMULATION, []).append(exp)
            for label in sorted(form_groups, key=lambda x: (x == NO_FORMULATION, x.casefold())):
                self.tree_container.append(self._render_group_section(f"Formulation: {label}", form_groups[label]))
            if scans:
                self.tree_container.append(self._render_group_section("Samples (XRD only)", [], scans))
            if xps_items:
                self.tree_container.append(self._render_group_section("Samples (XPS only)", [], [], xps_items))

        elif self.group_by == "Date":
            groups: dict[str, list[dict[str, Any]]] = {}
            for exp in filtered_experiments:
                d = exp.get("start_date") or "No date"  # Rule 4: experiment start date
                groups.setdefault(d, []).append(exp)

            for group_name in sorted(groups.keys(), key=lambda x: (x == "No date", x)):
                exps = groups[group_name]
                section = self._render_group_section(f"Date: {group_name}", exps)
                self.tree_container.append(section)
            if scans:
                self.tree_container.append(self._render_group_section("Samples (XRD only)", [], scans))
            if xps_items:
                self.tree_container.append(self._render_group_section("Samples (XPS only)", [], [], xps_items))

        else:  # None: flat list
            flat_rows = [self._render_experiment_row(exp) for exp in filtered_experiments]
            flat_rows += [self._render_scan_row(scan) for scan in scans]
            flat_rows += [self._render_xps_row(acq) for acq in xps_items]
            self.tree_container.extend(flat_rows)

    def _render_group_section(
        self, label: str, exps: list[dict[str, Any]], scans: list[Any] | None = None, xps: list[Any] | None = None
    ) -> pn.Column:
        """Render a collapsible group section with highlighted header (#e8edf3) and divided experiment rows (then XRD scan rows)."""
        rows = [self._render_experiment_row(exp) for exp in exps]
        rows += [self._render_scan_row(scan) for scan in scans or []]
        rows += [self._render_xps_row(acq) for acq in xps or []]
        rows_box = pn.Column(
            *rows,
            sizing_mode="stretch_width",
            css_classes=["kabal-group-rows"],
            styles={"gap": "0px", "width": "100%", "background": "#f3f6f9", "flex-shrink": "0", "max-height": "none"},
            margin=0,
        )

        arrow_icon = "▾"
        count_str = f"({len(exps) + len(scans or []) + len(xps or [])})"
        header_btn = pn.widgets.Button(
            name=f"{arrow_icon}  {label}  {count_str}",
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[BATCH_HEADER_BTN_CSS],
            styles={
                "width": "100%",
                "box-sizing": "border-box",
                "background": "#e8edf3",
                "border": "none",
                "padding": "0",
                "margin": "0",
            },
        )

        def toggle_group(_e: Any) -> None:
            if get_busy_controller().is_busy:
                return
            rows_box.visible = not rows_box.visible
            arrow = "▾" if rows_box.visible else "▸"
            header_btn.name = f"{arrow}  {label}  {count_str}"

        group = {
            "exp": [e["experiment_id"] for e in exps], "scan": [sc.scan_id for sc in scans or []], "xps": [a.acq_id for a in xps or []],
            "rows_box": rows_box,
        }  # fmt: skip
        group["box"] = TickAllBox(lambda state, g=group: self._tick_all_clicked(g, state), "kabal-tick-all-group", margin=(0, 0, 0, 8))
        self._groups.append(group)
        tick_btn = group["box"].button

        def _toggle_and_refresh(e: Any) -> None:
            toggle_group(e)
            self._refresh_tick_boxes()  # the Library box leaves the rows of a collapsed group alone

        header_btn.on_click(_toggle_and_refresh)

        if label.startswith("Batch: "):
            batch_name = label[len("Batch: ") :].strip()
            if batch_name != "No batch" and self.on_delete_batch_requested:
                del_btn = trash_button("Delete batch", "kabal-delete-batch-btn")
                del_btn.margin = (0, 6, 0, 0)

                def _on_del_batch(_e: Any, b=batch_name) -> None:
                    if get_busy_controller().is_busy:
                        return
                    if self.on_delete_batch_requested:
                        self.on_delete_batch_requested(b)

                del_btn.on_click(_on_del_batch)
                header_row = pn.Row(
                    tick_btn,
                    header_btn,
                    del_btn,
                    sizing_mode="stretch_width",
                    styles={"background": "#e8edf3", "align-items": "center"},
                    margin=0,
                )
            else:
                header_row = pn.Row(
                    tick_btn, header_btn, sizing_mode="stretch_width", styles={"background": "#e8edf3", "align-items": "center"}, margin=0
                )
        else:
            header_row = pn.Row(
                tick_btn, header_btn, sizing_mode="stretch_width", styles={"background": "#e8edf3", "align-items": "center"}, margin=0
            )

        col = pn.Column(
            header_row,
            rows_box,
            sizing_mode="stretch_width",
            styles={
                "width": "100%",
                "border-radius": "10px",
                "overflow": "hidden",
                "margin-bottom": "8px",
                "background": "#f3f6f9",
                "flex-shrink": "0",  # a group never shrinks below its rows when the list is short: the list scrolls instead
                "max-height": "none",  # Panel's default max-height: 100% of a parent with no height squeezed the rows over each other
            },
            margin=0,
        )
        col.title = f"{label} {count_str}"
        return col

    def _render_experiment_row(self, exp: dict[str, Any]) -> pn.Row:
        """Render a single EXPERIMENT row with two lines (Rule 6).

        Components:
        - Checkbox inside row (toggle comparison)
        - Line 1: strictly notebook_id · cell or batch · cell
        - Line 2: start date (experiment start date) + status icons (⚠ missing mass, 📄 N files)
        - Whole row clickable = inspect in Metadata (kabal-exp-row-active highlight)
        """
        exp_id = exp["experiment_id"]
        is_active = exp_id == self.active_experiment_id
        is_compared = exp_id in self.compared_experiment_ids

        clean_label = format_experiment_row_label(exp)
        desc = (exp.get("description") or "").strip("_-")

        # Comparison Checkbox inside row
        chk = pn.widgets.Checkbox(
            value=is_compared,
            width=20,
            margin=(0, 8, 0, 0),
            visible=self._compare_ticks_shown(),
            css_classes=["kabal-exp-checkbox"],
        )
        self._checkbox_map[exp_id] = chk

        del_chk = pn.widgets.Checkbox(
            value=exp_id in self.delete_selected_ids,
            width=20,
            margin=(0, 8, 0, 0),
            visible=self.select_mode,
            css_classes=["kabal-select-checkbox"],
        )
        self._delete_checkbox_map[exp_id] = del_chk
        del_chk.param.watch(lambda e, eid=exp_id: self.toggle_delete_selection(eid, bool(e.new)), "value")

        trash = trash_button("Delete experiment", "kabal-delete-exp-btn")
        trash.visible = not self.select_mode  # selection mode deletes through its ticks and the floating bar

        def _on_trash(_e: Any, eid=exp_id) -> None:
            if get_busy_controller().is_busy:
                return
            if self.on_delete_experiment_requested:
                self.on_delete_experiment_requested(eid)

        trash.on_click(_on_trash)
        self._row_trash[exp_id] = trash

        def on_chk_change(event: Any, eid=exp_id) -> None:
            val = event.new
            if (eid in self.compared_experiment_ids) == val:
                return
            lbl = "Adding to comparison…" if val else "Removing from comparison…"
            if self._loading_compare():
                self._abort_compare_load()  # a Compare load runs (no overlay): stop it
            # The tick goes into the list now, and ONE notification that reads the list when it runs waits in the busy controller's
            # run-when-idle slot (2026-11-23). Before, a tick that arrived while the previous one was still being applied was queued as
            # a plain busy task, and the Compare load started by the previous tick replaced it ("latest wins"): the box stayed ticked
            # (or unticked) while Compare showed the other state.
            self.compared_experiment_ids = [i for i in self.compared_experiment_ids if i != eid] + ([eid] if val else [])
            get_busy_controller().run_when_idle("library-compare-ticks", self._sync_comparison, lbl)

        chk.param.watch(on_chk_change, "value")

        def on_exp_click(_event: Any, eid=exp_id) -> None:
            def _open() -> None:
                self.set_active_experiment(eid)
                if self.on_inspector_changed:
                    self.on_inspector_changed(eid, "experiment")

            run_busy(_open, label="Opening experiment…")

        # Line 1: bold label (14 px, 600, #1c1d1f)
        label_btn = pn.widgets.Button(
            name=clean_label,
            description=clean_label,
            button_type="default",
            sizing_mode="stretch_width",
            stylesheets=[EXP_ROW_LABEL_CSS],
            styles={
                "text-align": "left",
                "background": "transparent",
                "border": "none",
                "padding": "0",
                "margin": "0",
                "overflow": "hidden",
            },
        )
        label_btn.on_click(on_exp_click)

        content_items: list[Any] = [label_btn]
        tags = tag_labels(getattr(self, "_technique_keys", {}).get(exp_id, []))
        if tags:
            content_items.append(pn.pane.HTML(_tags_html(tags), margin=0, css_classes=["kabal-technique-tags"]))
        # Line 2: description in muted grey (13 px, 400, #6b6e74, ellipsis)
        if desc:
            desc_btn = pn.widgets.Button(
                name=desc,
                description=desc,
                button_type="default",
                sizing_mode="stretch_width",
                stylesheets=[EXP_ROW_DESC_CSS],
                styles={
                    "text-align": "left",
                    "background": "transparent",
                    "border": "none",
                    "padding": "0",
                    "margin": "0",
                    "overflow": "hidden",
                },
            )
            desc_btn.on_click(on_exp_click)
            content_items.append(desc_btn)

        content_col = pn.Column(
            *content_items,
            sizing_mode="stretch_width",
            margin=0,
            styles={"gap": "1px", "overflow": "hidden"},
        )

        row_classes = ["kabal-exp-row"]
        if is_active:
            row_classes.append("kabal-exp-row-active")

        # the rows are rebuilt when selection mode changes: its tick is only in the page in selection mode, the trash only outside it
        # (a hidden extra checkbox in every row would still be found by "the row's checkbox" selectors)
        row = pn.Row(
            chk,
            *([del_chk] if self.select_mode else []),
            content_col,
            *([] if self.select_mode else [trash]),
            sizing_mode="stretch_width",
            css_classes=row_classes,
            stylesheets=[ROW_HOVER_CSS],
            styles={
                "align-items": "center",
                "cursor": "pointer",
                "background": "#e5ecf4" if is_active else "#f3f6f9",
                "border": "none",
                "border-bottom": "1px solid #e3e1dc",
                "border-left": "3px solid #1f3a5f" if is_active else "3px solid transparent",
                "border-radius": "0px",
                "padding": "10px 14px",
                "min-height": "48px",
                "flex-shrink": "0",
                "width": "100%",
                "box-sizing": "border-box",
                "overflow": "hidden",
            },
            margin=0,
        )
        return row

    def _row_delete_tick(self, kind: str, item_id: str) -> pn.widgets.Checkbox | None:
        """The selection-mode tick of a sample-only XRD scan or an XPS entry (only in the page in selection mode, as for experiments)."""
        if not self.select_mode:
            return None
        selected = self.delete_selected_scans if kind == "scan" else self.delete_selected_xps
        chk = pn.widgets.Checkbox(
            value=item_id in selected, width=20, margin=(0, 8, 0, 0), css_classes=["kabal-select-checkbox", f"kabal-select-{kind}"],
        )  # fmt: skip
        (self._delete_scan_checkbox_map if kind == "scan" else self._delete_xps_checkbox_map)[item_id] = chk
        chk.param.watch(lambda e, i=item_id: self.toggle_delete_item(kind, i, bool(e.new)), "value")
        return chk

    def _render_scan_row(self, scan: Any) -> pn.Row:
        """One XRD scan: an "XRD" tag, the name and a muted line (type, date, radiation). A click opens it in the XRD view."""
        is_active = scan.scan_id == self.active_xrd_scan_id
        wl = scan.wavelength
        rad = f"{wl.radiation} Kα" if wl.known else "no wavelength"
        date = (scan.acquired_at or "")[:10]
        sub = " · ".join(b for b in (scan.scan_type, date, rad) if b)

        def on_click(_event: Any, sid=scan.scan_id) -> None:
            def _open() -> None:
                self.set_active_xrd_scan(sid)
                if self.on_xrd_scan_selected:
                    self.on_xrd_scan_selected(sid)

            run_busy(_open, label="Opening XRD scan…")

        label_btn = pn.widgets.Button(
            name=scan.name, description=f"{scan.name} ({scan.scan_id})", button_type="default", sizing_mode="stretch_width",
            stylesheets=[EXP_ROW_LABEL_CSS],
            styles={"text-align": "left", "background": "transparent", "border": "none", "padding": "0", "margin": "0", "overflow": "hidden"},
        )  # fmt: skip
        sub_btn = pn.widgets.Button(
            name=sub, description=sub, button_type="default", sizing_mode="stretch_width", stylesheets=[EXP_ROW_DESC_CSS],
            styles={"text-align": "left", "background": "transparent", "border": "none", "padding": "0", "margin": "0", "overflow": "hidden"},
        )  # fmt: skip
        label_btn.on_click(on_click)
        sub_btn.on_click(on_click)
        tag = pn.pane.HTML(
            "<span style='display:inline-block; font-size:10px; font-weight:700; letter-spacing:0.04em; color:#5b21b6; background:#ede9fe; "
            "border-radius:4px; padding:2px 5px;'>XRD</span>",
            margin=(0, 8, 0, 0), width=40, css_classes=["kabal-xrd-tag"],
        )  # fmt: skip
        state = self._batch_states.get(scan.scan_id, "manual")
        amber = []
        if state == "filename":
            amber = [
                pn.pane.HTML(
                    "<span title='Batch read from the file name: confirm it in the scan view or with Confirm batches from file names' "
                    "style='font-size:10.5px; color:#92400e; background:#fef3c7; border-radius:4px; padding:1px 5px;'>"
                    "batch from name</span>",
                    margin=0, css_classes=["kabal-xrd-batch-amber"],
                )
            ]
        content = pn.Column(
            label_btn, sub_btn, *amber, sizing_mode="stretch_width", margin=0, styles={"gap": "1px", "overflow": "hidden"}
        )
        chk = pn.widgets.Checkbox(
            value=scan.scan_id in self.compared_scan_ids, width=20, margin=(0, 8, 0, 0), visible=self._compare_ticks_shown(),
            css_classes=["kabal-exp-checkbox", "kabal-xrd-checkbox"],
        )  # fmt: skip
        self._scan_checkbox_map[scan.scan_id] = chk

        def on_chk(event: Any, sid=scan.scan_id) -> None:
            if (sid in self.compared_scan_ids) == event.new:
                return
            run_busy(lambda: self.toggle_scan_comparison(sid, event.new), label="Updating the comparison…")

        chk.param.watch(on_chk, "value")
        del_chk = self._row_delete_tick("scan", scan.scan_id)
        return pn.Row(
            chk, *([del_chk] if del_chk is not None else []), tag, content, sizing_mode="stretch_width",
            css_classes=["kabal-exp-row", "kabal-xrd-row"] + (["kabal-exp-row-active"] if is_active else []),
            styles={
                "align-items": "center", "cursor": "pointer", "background": "#ede9fe" if is_active else "#f3f6f9", "border": "none",
                "border-bottom": "1px solid #e3e1dc", "border-left": "3px solid #5b21b6" if is_active else "3px solid transparent",
                "border-radius": "0px", "padding": "10px 14px", "min-height": "48px", "flex-shrink": "0", "width": "100%", "box-sizing": "border-box", "overflow": "hidden",
            },
            margin=0,
        )  # fmt: skip

    def _xps_tooltip(self, acq: Any) -> str:
        """``B25_035V_Dch_01 (XPS-0001) · 2 files: 120, 151`` with the file names."""
        summary = (getattr(self, "_xps_summaries", None) or {}).get(acq.acq_id) or {}
        names = summary.get("filenames") or [acq.source_filename or "?"]
        n = len(names)
        return f"{acq.name} ({acq.acq_id}) · {n} file{'s' if n != 1 else ''}: " + ", ".join(names)

    def _xps_chips_html(self, acq: Any) -> str:
        """The entry's regions at a glance: ``Survey · C · O · S · P · Cl · V · Ti · Li`` (user's order; others alphabetically after)."""
        summary = (getattr(self, "_xps_summaries", None) or {}).get(acq.acq_id) or {}
        chips = region_chips(summary.get("regions") or [])
        if not chips:
            return ""
        spans = "".join(
            f"<span class='kabal-xps-chip' title='{'Survey scan' if c == 'Survey' else c + ' region'}'>{html.escape(c)}</span>" for c in chips
        )
        return f"<div class='kabal-xps-chips'>{spans}</div>"

    def _render_xps_row(self, acq: Any) -> pn.Row:
        """One XPS sample entry: an "XPS" tag, the name and a muted line (state, potential, date); amber while values read from the
        name are unconfirmed. A click shows its card in the Experiment area."""
        is_active = acq.acq_id == self.active_xps_id
        pot = f"{acq.potential_V:+.2f} V" if acq.potential_V is not None else ""
        kind = ((getattr(self, "_xps_summaries", None) or {}).get(acq.acq_id) or {}).get("kind_label") or acq.sample_kind_label
        sub = " · ".join(b for b in (kind, acq.state_label if acq.state else "", pot, acq.acquired_date or "") if b)

        def on_click(_event: Any, aid=acq.acq_id) -> None:
            def _open() -> None:
                self.set_active_xps(aid)
                if self.on_xps_selected:
                    self.on_xps_selected(aid)

            run_busy(_open, label="Opening XPS acquisition…")

        btn_styles = {"text-align": "left", "background": "transparent", "border": "none", "padding": "0", "margin": "0", "overflow": "hidden"}
        label_btn = pn.widgets.Button(
            name=f"{acq.name} · {acq.acq_id}" if acq.name in getattr(self, "_xps_dup_names", set()) else acq.name,
            description=self._xps_tooltip(acq), button_type="default", sizing_mode="stretch_width",
            stylesheets=[EXP_ROW_LABEL_CSS], styles=dict(btn_styles), css_classes=["kabal-xps-row-label"],
        )  # fmt: skip
        sub_btn = pn.widgets.Button(
            name=sub, description=sub, button_type="default", sizing_mode="stretch_width", stylesheets=[EXP_ROW_DESC_CSS],
            styles=dict(btn_styles),
        )  # fmt: skip
        label_btn.on_click(on_click)
        sub_btn.on_click(on_click)
        tag = pn.pane.HTML(
            "<span style='display:inline-block; font-size:10px; font-weight:700; letter-spacing:0.04em; color:#155e75; background:#cffafe; "
            "border-radius:4px; padding:2px 5px;'>XPS</span>",
            margin=(0, 8, 0, 0), width=40, css_classes=["kabal-xps-tag"],
        )  # fmt: skip
        amber = []
        if acq.unconfirmed_tokens:
            amber = [
                pn.pane.HTML(
                    "<span title='Values read from the position / file name: confirm them in the XPS card' "
                    "style='font-size:10.5px; color:#92400e; background:#fef3c7; border-radius:4px; padding:1px 5px;'>from name, unconfirmed</span>",
                    margin=0, css_classes=["kabal-xps-amber"],
                )
            ]  # fmt: skip
        chips_html = self._xps_chips_html(acq)
        chips = (
            [pn.pane.HTML(chips_html, margin=(2, 0, 0, 0), stylesheets=[XPS_CHIPS_CSS], css_classes=["kabal-xps-row-chips"], sizing_mode="stretch_width")]
            if chips_html
            else []
        )
        content = pn.Column(
            label_btn, sub_btn, *chips, *amber, sizing_mode="stretch_width", margin=0, styles={"gap": "1px", "overflow": "hidden"}
        )
        chk = pn.widgets.Checkbox(
            value=acq.acq_id in self.compared_xps_ids, width=20, margin=(0, 8, 0, 0), visible=self._compare_ticks_shown(),
            css_classes=["kabal-exp-checkbox", "kabal-xps-checkbox"],
        )  # fmt: skip
        self._xps_checkbox_map[acq.acq_id] = chk

        def on_chk(event: Any, aid=acq.acq_id) -> None:
            if (aid in self.compared_xps_ids) == event.new:
                return
            run_busy(lambda: self.toggle_xps_comparison(aid, event.new), label="Updating the comparison…")

        chk.param.watch(on_chk, "value")
        del_chk = self._row_delete_tick("xps", acq.acq_id)
        return pn.Row(
            chk, *([del_chk] if del_chk is not None else []), tag, content, sizing_mode="stretch_width",
            css_classes=["kabal-exp-row", "kabal-xps-row"] + (["kabal-exp-row-active"] if is_active else []),
            styles={
                "align-items": "center", "cursor": "pointer", "background": "#ecfeff" if is_active else "#f3f6f9", "border": "none",
                "border-bottom": "1px solid #e3e1dc", "border-left": "3px solid #155e75" if is_active else "3px solid transparent",
                "border-radius": "0px", "padding": "10px 14px", "min-height": "48px", "flex-shrink": "0", "width": "100%", "box-sizing": "border-box", "overflow": "hidden",
            },
            margin=0,
        )  # fmt: skip

    def panel(self) -> pn.Column:
        """Return Panel representation."""
        return self._panel
