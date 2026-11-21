"""Dashboard view: the third top-level view ``[Experiment | Compare | Dashboard]`` (Phase 10, step 10.4).

A project holds several dashboards; a dashboard is a flow grid of panels, each holding a PlotSpec recipe that is
recomputed on open (``ui/panel_render.py``). This module is the shell: the picker (create / rename / duplicate / delete),
the grid with panel sizes (1×1, 2×1, 2×2, and 3 wide on a 3-column dashboard), the panel cards (title, selection line,
badges, notes, plot or message) and the empty states. Panels are added from the plot cards (step 10.5) and edited through
the source views (steps 10.5 / 10.8); here a card offers its size only.

Rendering follows the performance plan of ``docs/phase_10_dashboard_design.md`` section 6: the panels of the first screen
render inside the current busy task, the rest as an overlay-free deferred follow-up (``BusyController.run_after_busy``), and
a token drops a render that a newer one replaced.
"""

from __future__ import annotations

import dataclasses
import html
import json
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core import plotspec as ps
from kabal.core.curve_colors import clean_overrides
from kabal.storage.catalog import CatalogManager
from kabal.storage.dashboards import (
    COLUMN_CHOICES,
    SOFT_PANEL_LIMIT,
    DashboardError,
    DashboardInfo,
    DashboardStore,
    PanelRecord,
)
from kabal.ui import eis_render, panel_render
from kabal.ui.app_style import PlotLook, StyledPlotly
from kabal.ui.busy import _safe_execute, get_busy_controller, run_busy
from kabal.ui.dashboard_present import PanelOverlay, PresentBridge
from kabal.ui.dashboard_sizes import SIZE_LABELS, size_options
from kabal.ui.experiment_view import create_plot_skeleton
from kabal.ui.plot_probe import size_probe_for

logger = logging.getLogger(__name__)

#: Panels whose cells add up to this many are rendered inside the busy task (the first screen at 1903 × 960 with 2 columns);
#: the rest are deferred. A starting value to be tuned with the Step 10.9 measurements.
FIRST_SCREEN_CELLS = 4

_SIZE_OF_LABEL = {v: k for k, v in SIZE_LABELS.items()}


def _grid_css(columns: int) -> str:
    """Stylesheet of the grid container (the Panel wrappers between the grid and the cards are flattened, as in Compare)."""
    return f"""
:host([style*="display: none"]), :host([hidden]) {{ display: none !important; }}
:host(:not([hidden]):not([style*="display: none"])) {{
  display: grid !important;
  grid-template-columns: repeat({columns}, minmax(0, 1fr)) !important;
  gap: 14px !important;
  width: 100% !important;
  max-width: 100% !important;
  height: auto !important;
  overflow: visible !important;
  box-sizing: border-box !important;
  align-items: start !important;
  position: static !important;
}}
:host > div, :host div {{ display: contents !important; }}
"""


_CARD_CSS = """
:host, :host(.kabal-dash-panel) {
  min-width: 0 !important;
  max-width: 100% !important;
  height: auto !important;
  display: flex !important;
  flex-direction: column !important;
  background: #ffffff !important;
  border: 1px solid #e3e1dc !important;
  border-radius: 12px !important;
  padding: 8px 12px 10px 12px !important;
  overflow: visible !important;
  box-sizing: border-box !important;
}
"""

_PLOT_WRAPPER_CSS = """
:host, :host(.kabal-dash-plot-wrapper) {
  position: relative !important;
  width: 100% !important;
  max-width: 100% !important;
  height: auto !important;
  margin: 0 auto !important;
  overflow: hidden !important;
  box-sizing: border-box !important;
}
:host > * { position: absolute !important; top: 0 !important; left: 0 !important; width: 100% !important; height: 100% !important; margin: 0 !important; box-sizing: border-box !important; }
:host .js-plotly-plot, :host .plot-container { width: 100% !important; height: 100% !important; overflow: visible !important; }
"""

_BADGE_STYLE = (
    "display:inline-block; font-size:11px; font-weight:600; padding:1px 7px; border-radius:10px; margin-right:6px;"
)


def _badge_html(badges: list[ps.Badge]) -> str:
    return "".join(
        f"<span class='kabal-dash-badge' style='{_BADGE_STYLE} background:#fff7ed; color:#9a3412; border:1px solid #fed7aa;' "
        f"title='{html.escape(b.detail, quote=True)}'>⚠ {html.escape(b.text)}</span>"
        for b in badges
    )


def _footnotes_html(lines: list[str]) -> str:
    """The muted lines under a panel's figure (what it shows: the current(s) of the plotted cells), after the warnings."""
    return "".join(
        f"<div class='kabal-dash-footnote' style='font-size:12px; color:#5b5e64;'>{html.escape(n)}</div>" for n in lines
    )


def record_look(record: PanelRecord) -> PlotLook:
    """The look stored in a panel's PlotSpec: manual curve colours, cycle gradient, axis ranges (empty when none or unreadable)."""
    try:
        raw = json.loads(record.spec_json or "{}")
    except ValueError:
        return PlotLook()
    if not isinstance(raw, dict):
        return PlotLook()
    return PlotLook.from_fields(raw)


def record_curve_colors(record: PanelRecord) -> dict[str, str]:
    """The manual curve colours stored in a panel's PlotSpec (``{}`` when none or unreadable; Phase 8d F2)."""
    return dict(record_look(record).colors)


class PanelCard:
    """One panel of the grid: header (title, size), selection line, plot or message, footer (badges, notes)."""

    def __init__(
        self,
        record: PanelRecord,
        columns: int,
        on_resize: Callable[[str, int, int], None],
        on_edit: Callable[[str], None] | None = None,
        on_expand: Callable[[str], None] | None = None,
        on_compute: Callable[[str], None] | None = None,
        on_export: Callable[[str], None] | None = None,
        on_refresh_snapshot: Callable[[str], None] | None = None,
    ) -> None:
        self.record = record
        self.columns = columns
        self._on_resize = on_resize
        self._on_edit = on_edit
        self._on_expand = on_expand
        self._on_compute = on_compute
        self.compute_request: panel_render.ComputeRequest | None = None
        self._suspend = False

        self.title_pane = pn.pane.HTML(
            "", margin=0, sizing_mode="stretch_width", css_classes=["kabal-dash-panel-title"]
        )
        self.size_sel = pn.widgets.Select(
            name="", options=size_options(columns), value=SIZE_LABELS.get((record.w, record.h), "1×1"),
            width=72, margin=0, css_classes=["kabal-dash-size"],
        )  # fmt: skip
        self.size_sel.param.watch(self._size_changed, "value")
        self.edit_btn = pn.widgets.Button(
            name="✎ Edit", button_type="default", width=70, margin=0, css_classes=["kabal-dash-edit"],
            description="Open this plot in Experiment or Compare, change it, then press Update panel",
            disabled=record.kind not in ps.CYCLING_KINDS,
        )  # fmt: skip
        if self.edit_btn.disabled:
            self.edit_btn.description = (
                "Editing is available for the cycling plots; the other kinds follow in a later step"
            )
        self.edit_btn.on_click(lambda _e: self._on_edit(self.record.panel_id) if self._on_edit else None)
        self.expand_btn = pn.widgets.Button(
            name="⛶ Full screen", button_type="default", width=110, margin=0, css_classes=["kabal-dash-expand"],
            description="Show this panel full screen (Esc closes)",
        )  # fmt: skip
        self.expand_btn.on_click(lambda _e: self._on_expand(self.record.panel_id) if self._on_expand else None)
        #: ⓘ: how this figure was computed (methods, values, pattern version, engine / parser versions); only panels that come from a computation
        self.info_btn = pn.widgets.Button(
            name="ⓘ", button_type="default", width=40, margin=0, visible=False, css_classes=["kabal-dash-info"],
            description="Show how this plot was computed (recipe)",
        )  # fmt: skip
        self.recipe_pane = pn.pane.HTML(
            "", visible=False, margin=(0, 0, 4, 0), sizing_mode="stretch_width", css_classes=["kabal-dash-recipe-pane"]
        )
        self.info_btn.on_click(lambda _e: setattr(self.recipe_pane, "visible", not self.recipe_pane.visible))
        # ⤓ Export (Phase 8d F3): SVG, PDF, PNG, TIFF, picture, source data of this panel's plot
        self.export_btn = pn.widgets.Button(
            name="⤓", button_type="default", width=36, margin=0, css_classes=["kabal-dash-export", "kabal-export-btn"],
            description="Export: SVG, PDF, PNG, TIFF, copy as picture, source data", visible=on_export is not None,
        )  # fmt: skip
        self.export_btn.on_click(lambda _e: on_export(self.record.panel_id) if on_export else None)
        header = pn.Row(
            self.title_pane, self.info_btn, self.export_btn, self.expand_btn, self.edit_btn, self.size_sel,
            sizing_mode="stretch_width", css_classes=["kabal-dash-panel-header"], margin=0,
            styles={"align-items": "center", "gap": "8px", "min-height": "32px"},
        )  # fmt: skip
        self.subtitle_pane = pn.pane.HTML(
            "", margin=(0, 0, 4, 0), sizing_mode="stretch_width", css_classes=["kabal-dash-subtitle"]
        )
        self.skeleton = create_plot_skeleton("Rendering…")
        self.skeleton.visible = True
        self.plot = StyledPlotly(
            style_group="dashboard", style_kind=record.panel_id, style_label=record.title or "", **record_look(record).spec_fields(),
            sizing_mode="stretch_both", visible=False, margin=0,
            styles={"width": "100%", "height": "100%", "margin": "0 auto"},
            config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover"},
        )  # fmt: skip
        self.message = pn.pane.HTML(
            "", visible=False, margin=0, sizing_mode="stretch_both", css_classes=["kabal-dash-message"]
        )
        # the measured plot area: the automatic tick count of a small panel follows it (core.ticks; 2026-11-19)
        self.size_probe = size_probe_for(self.plot, "kabal-dash-plot-wrapper")  # a size measured while hidden is not used
        self.wrapper = pn.Column(
            self.skeleton, self.plot, self.message, self.size_probe,
            sizing_mode="stretch_width", css_classes=["kabal-dash-plot-wrapper"], stylesheets=[_PLOT_WRAPPER_CSS],
            styles={"aspect-ratio": self._aspect(), "width": "100%", "position": "relative", "overflow": "hidden"}, margin=0,
        )  # fmt: skip
        # the DRT panels never compute on open: this button runs the computation (its estimate comes from the project's timings)
        self.compute_btn = pn.widgets.Button(
            name="Compute", button_type="primary", visible=False, width=170, margin=(6, 0, 0, 0), css_classes=["kabal-dash-compute"],
            description="Compute the DRT of the spectra of this panel (results are cached; Cancel keeps what was finished)",
        )  # fmt: skip
        self.compute_btn.on_click(lambda _e: self._on_compute(self.record.panel_id) if self._on_compute else None)
        self.footer = pn.pane.HTML(
            "", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-dash-footer"]
        )
        # an XPS panel draws the fit it was saved with: when the samples' fit changed since, Refresh takes the current one
        self.refresh_fit_btn = pn.widgets.Button(
            name="Refresh", button_type="default", visible=False, width=80, height=28, margin=(2, 0, 0, 0),
            css_classes=["kabal-dash-refresh-fit"],
            description="Take the samples' current calibration, background and fit for this panel (the panel is then saved with them)",
        )  # fmt: skip
        self.refresh_fit_btn.on_click(lambda _e: on_refresh_snapshot(self.record.panel_id) if on_refresh_snapshot else None)
        self.card = pn.Column(
            header, self.subtitle_pane, self.recipe_pane, self.wrapper, self.compute_btn, self.footer, self.refresh_fit_btn,
            sizing_mode="stretch_width", css_classes=["kabal-dash-panel", "kabal-plot-card", f"kabal-dash-kind-{record.kind}"],
            stylesheets=[_CARD_CSS], styles=self._card_styles(), margin=0,
        )  # fmt: skip
        self.set_title(record.title or "")

    # layout -----------------------------------------------------------------------------------------------------------

    def _aspect(self) -> str:
        """Plot aspect for the size: a cell is 4:3, so w×h cells are (4w):(3h)."""
        return f"{4 * self.record.w} / {3 * self.record.h}"

    def _card_styles(self) -> dict[str, str]:
        return {"grid-column": f"span {self.record.w}", "grid-row": f"span {1}", "min-width": "0"}

    def apply_size(self, w: int, h: int) -> None:
        """Show the new size (the grid reflows; the figure follows the wrapper through Plotly's autosize)."""
        self.record = PanelRecord(**{**self.record.__dict__, "w": w, "h": h})
        self._suspend = True
        try:
            self.size_sel.value = SIZE_LABELS.get((w, h), self.size_sel.value)
        finally:
            self._suspend = False
        self.card.styles = self._card_styles()
        self.wrapper.styles = {**self.wrapper.styles, "aspect-ratio": self._aspect()}

    def _size_changed(self, event: Any) -> None:
        if self._suspend:
            return
        w, h = _SIZE_OF_LABEL[event.new]
        self._on_resize(self.record.panel_id, w, h)

    # content ----------------------------------------------------------------------------------------------------------

    def set_title(self, title: str, kind_label: str = "") -> None:
        kind = (
            f"<span style='color:#6b6e74; font-weight:500; font-size:12px; margin-left:8px;'>{html.escape(kind_label)}</span>"
            if kind_label
            else ""
        )
        self.title_pane.object = (
            f"<h3 style='margin:0; font-size:14px; font-weight:600; color:#1c1d1f; line-height:30px; overflow:hidden; "
            f"text-overflow:ellipsis; white-space:nowrap;' title='{html.escape(title, quote=True)}'>{html.escape(title)}{kind}</h3>"
        )

    def show_skeleton(self) -> None:
        self.skeleton.visible, self.plot.visible, self.message.visible = True, False, False

    def show_result(self, result: panel_render.RenderResult) -> None:
        """Display a render result: the figure, or a message card; badges and notes in the footer."""
        self.set_title(self.record.title or result.title or panel_render.KIND_LABELS.get(result.kind, result.kind))
        self.subtitle_pane.object = (
            f"<div style='font-size:12px; color:#5b5e64;'>{html.escape(result.subtitle)}</div>"
            if result.subtitle
            else ""
        )
        if result.figure is not None:
            self.plot.style_label = self.record.title or result.title or panel_render.KIND_LABELS.get(result.kind, result.kind)
            self.plot.object = result.figure
            self.skeleton.visible, self.message.visible, self.plot.visible = False, False, True
        else:
            text = html.escape(result.message or "Nothing to show.")
            self.message.object = (
                "<div class='kabal-dash-message-text' style='display:flex; align-items:center; justify-content:center; height:100%; "
                "background:#f8fafc; border:1px dashed #cbd5e1; border-radius:6px; padding:16px; box-sizing:border-box; "
                f"color:#475569; font-size:13px; text-align:center;'>{text}</div>"
            )
            self.skeleton.visible, self.plot.visible, self.message.visible = False, False, True
        self.recipe_pane.object = result.recipe
        self.info_btn.visible = bool(result.recipe)
        if not result.recipe:
            self.recipe_pane.visible = False
        notes = "".join(
            f"<div class='kabal-dash-note' style='font-size:12px; color:#92400e;'>{html.escape(n)}</div>"
            for n in result.notes
        )
        self.footer.object = _badge_html(result.badges) + notes + _footnotes_html(result.footnotes)
        self.refresh_fit_btn.visible = bool(getattr(result, "snapshot_stale", False))
        self.compute_request = result.compute
        self.compute_btn.visible = result.compute is not None
        if result.compute is not None:
            self.compute_btn.name = result.compute.button_label

    def show_note(self, text: str, color: str = "#92400e") -> None:
        """A line in the footer (what a cancelled or failed computation left)."""
        self.footer.object = (
            f"<div class='kabal-dash-note' style='font-size:12px; color:{color};'>{html.escape(text)}</div>"
        )


class DashboardView:
    """The Dashboard view: toolbar with the picker, the grid of panel cards, dialogs and empty states."""

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        on_dashboard_changed: Callable[[], None] | None = None,
        on_edit_panel: Callable[[str], None] | None = None,
    ) -> None:
        self.catalog = catalog
        self.store: DashboardStore | None = DashboardStore(catalog) if catalog else None
        self.on_dashboard_changed = on_dashboard_changed
        self.on_edit_panel = on_edit_panel
        #: Phase 8d F3: opens the Export dialog (``export_dialog.ExportRequest``); set by the app (None: panels show no ⤓)
        self.export_hook: Callable[[Any], None] | None = None
        self.active_id: str | None = None
        self.cards: dict[str, PanelCard] = {}
        self._render_token = 0
        self._suspend = False
        self._dialog_mode: str | None = None
        self._build()

    # ------------------------------------------------------------------------------------------------------------ build

    def _build(self) -> None:
        btn = {"button_type": "default", "margin": 0}
        self.picker = pn.widgets.Select(name="", options={}, width=240, margin=0, css_classes=["kabal-dash-picker"])
        self.picker.param.watch(self._picker_changed, "value")
        self.new_btn = pn.widgets.Button(name="+ New", css_classes=["kabal-dash-new"], **btn)
        self.rename_btn = pn.widgets.Button(name="✎ Rename", css_classes=["kabal-dash-rename"], **btn)
        self.duplicate_btn = pn.widgets.Button(name="⧉ Duplicate", css_classes=["kabal-dash-duplicate"], **btn)
        self.delete_btn = pn.widgets.Button(name="🗑 Delete", css_classes=["kabal-dash-delete"], **btn)
        self.columns_btn = pn.widgets.RadioButtonGroup(
            name="Columns", options=[str(c) for c in COLUMN_CHOICES], value="2", button_type="default",
            css_classes=["kabal-dash-columns"], margin=0,
        )  # fmt: skip
        self.columns_btn.param.watch(self._columns_changed, "value")
        self.refresh_btn = pn.widgets.Button(name="⟳ Refresh", css_classes=["kabal-dash-refresh"], **btn)
        self.new_btn.on_click(lambda _e: self._open_dialog("new"))
        self.rename_btn.on_click(lambda _e: self._open_dialog("rename"))
        self.duplicate_btn.on_click(lambda _e: self._duplicate())
        self.delete_btn.on_click(lambda _e: self._open_dialog("delete"))
        self.refresh_btn.on_click(lambda _e: self.refresh_in_busy())

        # full-screen view of one panel (Expand) and slide-show (Present)
        self.bridge = PresentBridge(margin=0, disabled=True)
        self.bridge.param.watch(self._present_clicked, "present_clicks")
        self.bridge.param.watch(self._key_pressed, "key_event")
        self.bridge.param.watch(self._fullscreen_left, "fullscreen_exits")
        self.overlay = PanelOverlay(self.bridge, self._close_overlay, self._step_overlay)
        self._overlay_mode: str | None = None
        self._overlay_ids: list[str] = []
        self._overlay_index = 0

        self.toolbar = pn.Row(
            pn.pane.HTML("<span style='font-weight:600; color:#1c1d1f;'>Dashboard:</span>", margin=(6, 4, 0, 0)),
            self.picker, self.new_btn, self.rename_btn, self.duplicate_btn, self.delete_btn,
            pn.Spacer(sizing_mode="stretch_width"),
            pn.pane.HTML("<span style='color:#5b5e64; font-size:13px;'>Columns</span>", margin=(6, 4, 0, 0)),
            self.columns_btn, self.refresh_btn, self.bridge,
            sizing_mode="stretch_width", css_classes=["kabal-dash-toolbar"],
            styles={"align-items": "center", "gap": "8px", "flex-wrap": "wrap"}, margin=0,
        )  # fmt: skip
        self.summary = pn.pane.HTML(
            "", margin=(2, 0, 6, 0), css_classes=["kabal-dash-summary"], sizing_mode="stretch_width"
        )

        # inline dialog (create / rename / delete)
        self.dialog_title = pn.pane.HTML("", margin=0)
        self.dialog_input = pn.widgets.TextInput(
            name="Name", value="", width=280, margin=(4, 0), css_classes=["kabal-dash-name"]
        )
        self.dialog_columns = pn.widgets.RadioButtonGroup(
            name="Columns", options=[str(c) for c in COLUMN_CHOICES], value="2", button_type="default", margin=(4, 0),
        )  # fmt: skip
        self.dialog_error = pn.pane.HTML("", margin=0, css_classes=["kabal-dash-dialog-error"])
        self.dialog_ok = pn.widgets.Button(
            name="OK", button_type="primary", width=90, css_classes=["kabal-dash-dialog-ok"]
        )
        self.dialog_cancel = pn.widgets.Button(
            name="Cancel", button_type="default", width=90, css_classes=["kabal-dash-dialog-cancel"]
        )
        self.dialog_ok.on_click(lambda _e: self._dialog_confirm())
        self.dialog_cancel.on_click(lambda _e: self._close_dialog())
        self.dialog = pn.Column(
            self.dialog_title, self.dialog_input, self.dialog_columns, self.dialog_error,
            pn.Row(self.dialog_cancel, self.dialog_ok, margin=0, styles={"gap": "8px"}),
            visible=False, css_classes=["kabal-dash-dialog"],
            styles={"background": "#ffffff", "border": "1px solid #cbd5e1", "border-radius": "10px", "padding": "12px 16px", "max-width": "420px"},
            margin=(0, 0, 8, 0),
        )  # fmt: skip

        self.empty_pane = pn.pane.HTML(
            "", visible=False, margin=0, sizing_mode="stretch_width", css_classes=["kabal-dash-empty"]
        )
        self.empty_new_btn = pn.widgets.Button(
            name="+ New dashboard",
            button_type="primary",
            width=160,
            visible=False,
            align="center",
            css_classes=["kabal-dash-empty-new"],
        )
        self.empty_new_btn.on_click(lambda _e: self._open_dialog("new"))

        self.grid = pn.FlexBox(
            sizing_mode="stretch_width",
            css_classes=["kabal-dash-grid"],
            stylesheets=[_grid_css(2)],
            styles={"width": "100%"},
        )
        self._root = pn.Column(
            self.toolbar, self.summary, self.dialog, self.empty_pane, self.empty_new_btn, self.grid, self.overlay.layout,
            sizing_mode="stretch_both", css_classes=["kabal-dashboard-view"],
            styles={"padding": "12px 16px", "overflow-y": "auto", "min-width": "0", "flex": "1 1 auto"}, margin=0,
        )  # fmt: skip

    def panel(self) -> pn.Column:
        return self._root

    # ------------------------------------------------------------------------------------------------------------ catalog

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Attach the project's catalog (None when no project is open) and forget the shown dashboard."""
        self.catalog = catalog
        self.store = DashboardStore(catalog) if catalog else None
        self.active_id = None
        self.cards = {}
        self._render_token += 1

    # ------------------------------------------------------------------------------------------------------------ refresh

    def refresh(self) -> None:
        """Rebuild the toolbar and the grid from the project and render the panels (call from a busy task)."""
        if self.store is None:
            self._show_no_project()
            return
        try:
            dashboards = self.store.list_dashboards()
        except Exception as exc:
            logger.exception("Could not read the dashboards")
            self._set_error(f"Could not read the dashboards: {exc}")
            return
        ids = [d.dashboard_id for d in dashboards]
        if self.active_id not in ids:
            last = self.store.get_last_dashboard_id()
            self.active_id = last if last in ids else (ids[0] if ids else None)
        active = next((d for d in dashboards if d.dashboard_id == self.active_id), None)
        self._render_token += 1
        token = self._render_token
        panels = self.store.list_panels(active.dashboard_id) if active else []
        self.cards = {}
        self._hide_overlay()
        cards = [
            PanelCard(
                p,
                active.columns if active else 2,
                self._resize_panel,
                self.on_edit_panel,
                self._expand_panel,
                self._compute_panel,
                self._export_panel if self.export_hook is not None else None,
                self._refresh_snapshot,
            )
            for p in panels
        ]
        self.cards = {c.record.panel_id: c for c in cards}
        for c in cards:  # the legend dragged / renamed on a panel's plot is stored in the panel's PlotSpec (2026-11-19)
            c.plot.on_look_edited = lambda look, pid=c.record.panel_id: self._panel_look_edited(pid, look)

        def _layout() -> None:
            self._suspend = True
            try:
                self.picker.options = {d.name: d.dashboard_id for d in dashboards}
                if active:
                    self.picker.value = active.dashboard_id
                self.columns_btn.value = str(active.columns) if active else "2"
            finally:
                self._suspend = False
            for w in (
                self.picker,
                self.rename_btn,
                self.duplicate_btn,
                self.delete_btn,
                self.columns_btn,
                self.refresh_btn,
            ):
                w.disabled = active is None
            self.bridge.disabled = not cards
            self.grid.stylesheets = [_grid_css(active.columns if active else 2)]
            self.grid.objects = [c.card for c in cards]
            self.grid.visible = bool(cards)
            self._set_summary(active, len(cards))
            if not dashboards:
                self._set_empty(
                    "No dashboards yet",
                    "Add panels with ☆ in Experiment or Compare, or create an empty dashboard first.",
                    show_new=True,
                )
            elif not cards:
                self._set_empty(
                    f"“{html.escape(active.name)}” is empty" if active else "",
                    "Add panels with ☆ in Experiment or Compare.",
                    show_new=False,
                )
            else:
                self.empty_pane.visible = False
                self.empty_new_btn.visible = False

        _safe_execute(_layout)
        if active:
            self.store.set_last_dashboard_id(active.dashboard_id)
        if cards:
            self._render_panels(cards, token)

    def refresh_in_busy(self) -> None:
        """Refresh as its own busy task (picker, columns and the Refresh button; the mode switch is already one)."""
        if get_busy_controller().is_busy:
            return
        run_busy(self.refresh, label="Rendering dashboard…")

    def _render_panels(self, cards: list[PanelCard], token: int) -> None:
        """Render the first screen now (current task) and the rest as a deferred follow-up."""
        now: list[PanelCard] = []
        later: list[PanelCard] = []
        used = 0
        for card in cards:
            if used < FIRST_SCREEN_CELLS:
                now.append(card)
                used += card.record.w * card.record.h
            else:
                later.append(card)
        for card in now:
            self._render_card(card, token)
        if later:

            def _rest() -> None:
                for card in later:
                    if token != self._render_token:
                        return  # a newer refresh replaced this dashboard
                    self._render_card(card, token)

            get_busy_controller().run_after_busy(_rest, "Rendering dashboard…")

    def _render_card(self, card: PanelCard, token: int) -> None:
        if token != self._render_token or self.catalog is None:
            return
        rec = card.record
        result = panel_render.render_record(rec.spec_json, self.catalog, title=rec.title)
        _safe_execute(lambda: card.show_result(result))

    def _refresh_snapshot(self, panel_id: str) -> None:
        """Refresh of an XPS panel: its snapshot is taken again from the samples' current fit, saved with the panel, and it is redrawn."""
        card = self.cards.get(panel_id)
        if card is None or self.catalog is None or self.store is None or get_busy_controller().is_busy:
            return
        from kabal.storage.xps import XpsStore
        from kabal.ui.xps_compare_render import with_fresh_snapshot

        parsed = ps.parse(card.record.spec_json)
        if not parsed.ok or parsed.spec is None or parsed.spec.kind not in ps.XPS_KINDS:
            return
        try:
            fresh = with_fresh_snapshot(parsed.spec, XpsStore(self.catalog))
            card.record = self.store.update_panel(panel_id, spec=fresh)
        except Exception as exc:
            logger.exception("Could not refresh the XPS panel %s", panel_id)
            card.show_note(f"Could not refresh this panel: {exc}", "#b91c1c")
            return
        self._render_card(card, self._render_token)
        self._changed()

    # ------------------------------------------------------------------------------------------------ DRT computation

    def _compute_panel(self, panel_id: str) -> None:
        """The *Compute* button of a DRT panel: a cancellable busy task with progress; the panel is drawn when it finishes."""
        card = self.cards.get(panel_id)
        if card is None or card.compute_request is None or self.catalog is None or get_busy_controller().is_busy:
            return
        request, catalog, token = card.compute_request, self.catalog, self._render_token

        def _task() -> tuple[str, Any]:
            return eis_render.compute_drt_for_panel(catalog, request)

        def _done(outcome: tuple[str, Any]) -> None:
            kind, payload = outcome
            if token != self._render_token:
                return  # another dashboard was shown meanwhile
            if kind == "ok":
                self._render_card(card, token)  # the results are cached now: this draws the panel
                self._changed()
            elif kind == "cancelled":
                card.show_note(
                    f"Cancelled after {payload.done} of {payload.total} spectra. Finished spectra are kept: press Compute to continue."
                )
            else:
                card.show_note(f"The DRT computation failed: {payload}", "#b91c1c")

        run_busy(_task, on_done=_done, label="Computing DRT…", cancellable=True)

    # ------------------------------------------------------------------------------------------- Expand and Present

    def _expand_panel(self, panel_id: str) -> None:
        """Expand: this panel full screen (Esc closes; ‹ / › or the arrow keys move to the neighbours)."""
        self._open_overlay("expand", panel_id)

    def _present_clicked(self, _event: Any) -> None:
        """Present: the browser went full screen (the button's own script asked for it); show the first panel."""
        if not self.cards:
            return
        self.bridge.fullscreen = True
        self._open_overlay("present", next(iter(self.cards)))

    def _open_overlay(self, mode: str, panel_id: str) -> None:
        if get_busy_controller().is_busy or panel_id not in self.cards:
            return
        self._overlay_mode = mode
        self._overlay_ids = list(self.cards)
        self._overlay_index = self._overlay_ids.index(panel_id)
        self._show_overlay_panel()

    def _step_overlay(self, delta: int) -> None:
        if self._overlay_mode is None or not self._overlay_ids or get_busy_controller().is_busy:
            return
        self._overlay_index = (self._overlay_index + delta) % len(self._overlay_ids)
        self._show_overlay_panel()

    def _show_overlay_panel(self) -> None:
        """Render the panel at ``_overlay_index`` at full size (the One-plot look of the figure, not the card's)."""
        if self.catalog is None:
            return
        panel_id = self._overlay_ids[self._overlay_index]
        card = self.cards.get(panel_id)
        if card is None:
            return
        catalog, total, position = self.catalog, len(self._overlay_ids), self._overlay_index + 1

        def _render() -> None:
            rec = card.record
            result = panel_render.render_record(rec.spec_json, catalog, title=rec.title, is_dashboard=False)
            title = rec.title or result.title or panel_render.KIND_LABELS.get(result.kind, result.kind)
            notes = "".join(f"<div style='font-size:12px; color:#92400e;'>{html.escape(n)}</div>" for n in result.notes)
            footer = _badge_html(result.badges) + notes + _footnotes_html(result.footnotes)
            if result.compute is not None:
                footer += "<div style='font-size:12px; color:#475569;'>Not computed yet: close this view and press Compute on the panel.</div>"
            def _show() -> None:
                self.overlay.plot.set_look(record_look(rec))  # the panel's colours, gradient and ranges (Phase 8d F2)
                # "✎ Edit legend" in the expanded / presented panel (2026-11-21): the edit is stored in that panel's PlotSpec
                self.overlay.plot.on_look_edited = lambda look, pid=panel_id: self._panel_look_edited(pid, look)
                self.overlay.show(title, result.subtitle, result.figure, result.message, position, total, footer)

            _safe_execute(_show)

        run_busy(_render, label="Opening the panel…")

    def _close_overlay(self) -> None:
        if self._overlay_mode is None:
            return
        self._hide_overlay()

    def _hide_overlay(self) -> None:
        """Close the full-screen view and leave browser full screen when Present had entered it."""
        present = self._overlay_mode == "present"
        self._overlay_mode = None
        self.overlay.hide()
        if present:
            self.bridge.fullscreen = False  # the page's script leaves full screen on this change

    def _key_pressed(self, event: Any) -> None:
        key = str(event.new).split(":", 1)[0]
        if self._overlay_mode is None:
            return
        if key == "Escape":
            self._close_overlay()
        elif key == "ArrowLeft":
            self._step_overlay(-1)
        elif key == "ArrowRight":
            self._step_overlay(1)

    def _fullscreen_left(self, _event: Any) -> None:
        """The browser left full screen (Esc there): Present ends with it."""
        if self._overlay_mode == "present":
            self._hide_overlay()

    # ----------------------------------------------------------------------------------------------------------- display

    def _set_summary(self, active: DashboardInfo | None, n_panels: int) -> None:
        if active is None:
            self.summary.object = ""
            return
        warn = (
            f" <span class='kabal-dash-warning' style='color:#9a3412;'>· more than {SOFT_PANEL_LIMIT} panels: rendering gets slower</span>"
            if n_panels > SOFT_PANEL_LIMIT
            else ""
        )
        plural = "panel" if n_panels == 1 else "panels"
        self.summary.object = (
            f"<span style='color:#5b5e64; font-size:13px;'>{n_panels} {plural} · {active.columns} columns</span>{warn}"
        )

    def _set_empty(self, title: str, text: str, *, show_new: bool) -> None:
        self.empty_pane.object = (
            "<div style='text-align:center; padding:48px 16px; color:#475569;'>"
            f"<div style='font-size:28px; margin-bottom:8px;'>▣</div><div style='font-size:16px; font-weight:600; color:#1c1d1f;'>{title}</div>"
            f"<div style='font-size:13px; margin-top:6px;'>{html.escape(text)}</div></div>"
        )
        self.empty_pane.visible = True
        self.empty_new_btn.visible = show_new

    def _show_no_project(self) -> None:
        def _ui() -> None:
            self.grid.objects = []
            self.grid.visible = False
            self.summary.object = ""
            self.picker.options = {}
            for w in (
                self.picker,
                self.rename_btn,
                self.duplicate_btn,
                self.delete_btn,
                self.columns_btn,
                self.refresh_btn,
                self.new_btn,
            ):
                w.disabled = True
            self._set_empty("No project open", "Open or create a project to use dashboards.", show_new=False)

        _safe_execute(_ui)

    def _set_error(self, message: str) -> None:
        _safe_execute(
            lambda: setattr(self.summary, "object", f"<span style='color:#b91c1c;'>{html.escape(message)}</span>")
        )

    # ------------------------------------------------------------------------------------------------------------ actions

    def _changed(self) -> None:
        if self.on_dashboard_changed:
            self.on_dashboard_changed()

    def _picker_changed(self, event: Any) -> None:
        if self._suspend or not event.new or event.new == self.active_id:
            return
        self.active_id = event.new
        self.refresh_in_busy()

    def _columns_changed(self, event: Any) -> None:
        if self._suspend or self.store is None or self.active_id is None:
            return
        try:
            self.store.set_columns(self.active_id, int(event.new))
        except DashboardError as exc:
            self._set_error(str(exc))
            return
        self.refresh_in_busy()

    def _export_panel(self, panel_id: str) -> None:
        """⤓ of a panel: the app's Export dialog for the plot it shows, with the panel's spec as the recipe."""
        card = self.cards.get(panel_id)
        if card is None or self.export_hook is None:
            return
        from kabal.ui.export_dialog import ExportRequest

        def factory(_with_prov: bool) -> Any:
            spec = card.record.load_spec().spec
            if spec is None:
                raise DashboardError("The recipe of this panel cannot be read.")
            return spec

        self.export_hook(ExportRequest(lambda: card.plot, factory, card.record.title or card.plot.style_label or "panel"))

    def set_panel_curve_colors(self, panel_id: str, colors: dict[str, str]) -> None:
        """Store manual curve colours in a panel's PlotSpec (Phase 8d F2) and redraw it; raises ``DashboardError`` with a user message."""
        self.set_panel_look(panel_id, self.panel_look(panel_id).replace(colors=clean_overrides(colors)))

    def panel_look(self, panel_id: str) -> PlotLook:
        card = self.cards.get(panel_id)
        if card is not None:
            return record_look(card.record)
        record = DashboardStore(self.catalog).get_panel(panel_id) if self.catalog is not None else None
        return record_look(record) if record is not None else PlotLook()

    def _panel_look_edited(self, panel_id: str, look: PlotLook) -> None:
        """A panel's legend was dragged or renamed on its plot: store the look in the panel (never raises; a failure is logged)."""
        try:
            self.set_panel_look(panel_id, look)
        except Exception:
            logger.exception("The legend edited on panel %s could not be stored", panel_id)

    def set_panel_look(self, panel_id: str, look: PlotLook) -> None:
        """Store a panel's look (colours, cycle gradient, axis ranges) in its PlotSpec and redraw it; ``DashboardError`` with a user message."""
        if self.catalog is None:
            raise DashboardError("Open a project first.")
        store = DashboardStore(self.catalog)
        record = store.get_panel(panel_id)
        if record is None:
            raise DashboardError("This panel no longer exists.")
        parsed = record.load_spec()
        if parsed.spec is None:
            raise DashboardError("The recipe of this panel cannot be read, so its look cannot be saved.")
        look = PlotLook.of(look.colors, look.gradient, look.ranges, look.styles, look.legends, look.ticks, look.legend_layout)
        spec = dataclasses.replace(parsed.spec, **look.spec_fields())
        updated = store.update_panel(panel_id, spec=spec)
        card = self.cards.get(panel_id)
        if card is not None:
            card.record = updated
            card.plot.set_look(look)
        ids = getattr(self, "_overlay_ids", None) or []
        if self.overlay.layout.visible and 0 <= getattr(self, "_overlay_index", -1) < len(ids) and ids[self._overlay_index] == panel_id:
            self.overlay.plot.set_look(look)  # the full-screen view of this panel follows the Style panel (review 2026-11-10)
        logger.info(
            "Panel %s: %d curve colours, gradient %s, ranges %s, %d line styles",
            panel_id, len(look.colors), dict(look.gradient) or "none", dict(look.ranges) or "auto", len(look.styles),
        )  # fmt: skip

    def _resize_panel(self, panel_id: str, w: int, h: int) -> None:
        if self.store is None:
            return
        try:
            self.store.update_panel(panel_id, w=w, h=h)
        except DashboardError as exc:
            self._set_error(str(exc))
            return
        card = self.cards.get(panel_id)
        if card is not None:
            card.apply_size(w, h)  # layout only: the figure is not rebuilt

    def _duplicate(self) -> None:
        if self.store is None or self.active_id is None:
            return
        try:
            new = self.store.duplicate_dashboard(self.active_id)
        except DashboardError as exc:
            self._set_error(str(exc))
            return
        self.active_id = new.dashboard_id
        self._changed()
        self.refresh_in_busy()

    # ------------------------------------------------------------------------------------------------------------ dialogs

    def _open_dialog(self, mode: str) -> None:
        if self.store is None:
            return
        active = self.store.get_dashboard(self.active_id) if self.active_id else None
        self._dialog_mode = mode
        self.dialog_error.object = ""
        self.dialog_input.visible = mode in ("new", "rename")
        self.dialog_columns.visible = mode == "new"
        if mode == "new":
            self.dialog_title.object = "<b>New dashboard</b>"
            self.dialog_input.value = ""
            self.dialog_ok.name = "Create"
        elif mode == "rename" and active:
            self.dialog_title.object = f"<b>Rename “{html.escape(active.name)}”</b>"
            self.dialog_input.value = active.name
            self.dialog_ok.name = "Rename"
        elif mode == "delete" and active:
            self.dialog_title.object = (
                f"<b>Delete “{html.escape(active.name)}”?</b><div style='font-size:13px; color:#475569; margin-top:4px;'>"
                f"Its {active.panel_count} panel(s) are removed. Experiments and data are not affected.</div>"
            )
            self.dialog_ok.name = "Delete"
        else:
            return
        self.dialog.visible = True

    def _close_dialog(self) -> None:
        self.dialog.visible = False
        self._dialog_mode = None

    def _dialog_confirm(self) -> None:
        if self.store is None or self._dialog_mode is None:
            return
        mode = self._dialog_mode
        try:
            if mode == "new":
                info = self.store.create_dashboard(self.dialog_input.value, columns=int(self.dialog_columns.value))
                self.active_id = info.dashboard_id
            elif mode == "rename" and self.active_id:
                self.store.rename_dashboard(self.active_id, self.dialog_input.value)
            elif mode == "delete" and self.active_id:
                self.store.delete_dashboard(self.active_id)
                self.active_id = None
        except DashboardError as exc:
            self.dialog_error.object = f"<span class='kabal-dash-error-text' style='color:#b91c1c; font-size:13px;'>{html.escape(str(exc))}</span>"
            return
        self._close_dialog()
        self._changed()
        self.refresh_in_busy()
