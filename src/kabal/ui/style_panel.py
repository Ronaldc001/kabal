"""The right-side Style panel of Experiment, Compare and Dashboard (Phase 8d, F2).

A non-modal overlay drawer (``ui/drawer.py``): it slides over the right edge of the page and never resizes a plot under it. A narrow
fixed **STYLE** tab on the right edge opens and closes it. Everything it changes goes through the one :class:`StyleController`, so the
three views show the same state:

* **Template**: a template to try on the plots (they restyle at once; nothing is stored) and **Set as project default** to keep it.
* **Palette**: a named categorical palette instead of the template's own (a working change).
* **Font size  − / +**: every text size of every plot, in 0.5 pt steps (a working change).
* **Same colour for an experiment in every plot** (stored in the project).
* **Curves: colours & lines…**: for a plot coloured by cycle (voltage profile, dQ/dV, ...) a **gradient** (a preset map or start -> end
  colour; the cycles shown are spread evenly along it) with **Customise individual curves…** to override single curves on top of it; for
  any other plot one colour per curve. Curves are listed under their display names (``B21 · T01``; the id only in the tooltip) and, for
  Compare's experiment × current colours, grouped by experiment then by current, so every (experiment, current) colour can be set by
  hand. The list is the one series table of the "Series…" editor too (``ui/series_table.py``, review of 2026-11-15). **Lines & markers**: mode (line / markers / both), dash, discharge dash, marker symbol and size,
  line width, for the whole plot, an experiment or one curve (the most specific wins). In Experiment and Compare this look is kept for
  the session and travels with the plot into a dashboard panel (its PlotSpec); on the Dashboard it is stored in the panel's PlotSpec at once.
* **Axis ticks…**: per plot and per axis (X, Y) the tick step (Auto / Every n), where the ticks start, minor ticks (as the template / on / off)
  and the number format (``ui/tick_controls.py``, ``core/ticks.py``); kept like the line styles and saved in the plot's PlotSpec.
* **Titles & labels…** (2026-11-21, ``ui/plot_text_controls.py``): per plot, Show plot title (off by default), X / Y title, and for a
  sample axis the label selector and one editable label per sample; kept like the ticks and saved in the plot's PlotSpec (``plot_text``).
* **Edit templates…** (the template editor as a large overlay over the view; ✕ / Esc return), **Save as new template** (the working
  changes become a project template and the default), **Discard changes**.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import panel as pn
import plotly.graph_objects as go

from kabal.core import figure_template as ft
from kabal.core import plot_look as pl
from kabal.core.figure_template import TemplateError
from kabal.ui import app_style
from kabal.ui import series_table as st
from kabal.ui.app_style import PlotLook, StyledPlotly
from kabal.ui.drawer import DRAWER_TAG, Drawer
from kabal.ui.plot_text_controls import PlotTextControls
from kabal.ui.style_controller import StyleController
from kabal.ui.tick_controls import TickControls

logger = logging.getLogger(__name__)

STYLE_DRAWER_WIDTH_PX = 320
TEMPLATE_OWN_PALETTE = "Template's own"
GROUP_TITLES = {"experiment": "Experiment", "compare": "Compare", "dashboard": "Dashboard"}

#: the PlotSpec kinds of the Experiment / Compare plots -> how the curve list names them
KIND_LABELS = {
    "profile": "Voltage profile", "dqdv": "dQ/dV", "capacity_ce": "Capacity & CE", "retention": "Retention",
    "rate_summary": "Rate capability", "nyquist": "Nyquist", "bode": "Bode", "kk": "KK residuals", "drt_overlay": "DRT",
    "xrd_pattern": "XRD pattern", "drt_cascade": "DRT cascade", "drt_heatmap": "DRT heatmap", "drt_tracking": "DRT peak tracking",
    "xrd_processing": "XRD processing", "xrd_peaks": "XRD peaks", "xrd_phases": "XRD phases", "xrd_compare": "XRD comparison",
    "xrd_cascade": "XRD cascade", "xrd_diff": "XRD difference", "xrd_semiquant": "XRD semi-quantification",
    "xrd_heatmap": "XRD heatmap vs potential", "xrd_soc": "XRD vs state of charge",
    "xps_overlay": "XPS overlay", "xps_stack": "XPS stacked", "xps_shares": "XPS chemical states",
}  # fmt: skip

#: the fixed tab on the right edge (a root of its own, mounted in the drawer slot of kabal.html: out of the layout flow)
TAB_CSS = """
:host { position: fixed !important; right: 0 !important; top: 45% !important; left: auto !important; z-index: 940 !important;
        width: 28px !important; height: 76px !important; max-height: 76px !important; bottom: auto !important; margin: 0 !important; }
"""
#: the button of the tab (its own shadow root: the Column's stylesheet does not reach it)
TAB_BUTTON_CSS = """
:host { width: 28px !important; height: 76px !important; }
.bk-btn { height: 76px !important; writing-mode: vertical-rl !important; text-orientation: mixed !important; padding: 10px 4px !important; font-size: 11px !important;
          font-weight: 700 !important; letter-spacing: 0.12em !important; border-radius: 6px 0 0 6px !important; border-right: none !important;
          background: #ffffff !important; color: #1f3a5f !important; box-shadow: -2px 0 8px rgba(15, 23, 42, 0.12) !important; }
.bk-btn:hover { background: #eef2f7 !important; }
"""
#: the gradient choices: "as built" (no gradient: the app's own cycle colours), the preset maps, a start -> end gradient
GRADIENT_AS_BUILT = "As built (viridis by cycle number)"
GRADIENT_CUSTOM = "Start → end colour"
GRADIENT_CHOICES = {GRADIENT_AS_BUILT: "", **{m.capitalize(): m for m in pl.GRADIENT_MAPS}, GRADIENT_CUSTOM: "custom"}
DEFAULT_GRADIENT_START, DEFAULT_GRADIENT_END = "#1F3A93", "#E8A33D"
#: the line-style editor's choices ("" = as built / as the template says)
AS_BUILT = "As built"
MODE_CHOICES = {AS_BUILT: "", "Line": "lines", "Markers": "markers", "Line + markers": "lines+markers"}
DASH_CHOICES = {AS_BUILT: "", "Solid": "solid", "Dash": "dash", "Dot": "dot", "Dash-dot": "dashdot"}
SYMBOL_CHOICES = {AS_BUILT: "", **{sym.replace("-", " ").capitalize(): sym for sym in pl.MARKER_SYMBOLS}}
WHOLE_PLOT = "Whole plot"
#: the most curves (or groups) listed with a colour picker
MAX_CURVE_ROWS = 40

SECTION_CSS = """
:host { border-top: 1px solid #e3e1dc; padding-top: 8px !important; margin-top: 4px !important; }
"""


@dataclass
class PlotEntry:
    """One plot the curve-colour editor can change."""

    key: str  #: the PlotSpec kind (Experiment / Compare) or the panel id (Dashboard)
    label: str
    pane: StyledPlotly


def _label(text: str) -> pn.pane.HTML:
    return pn.pane.HTML(f"<div style='font-size:12px; font-weight:600; color:#334155;'>{html.escape(text)}</div>", margin=(4, 0, 0, 0))


class StylePanel:
    """The Style drawer and its STYLE tab (one per app page)."""

    def __init__(
        self,
        controller: StyleController,
        dashboard_plots: Callable[[], list[PlotEntry]] | None = None,
        set_dashboard_look: Callable[[str, PlotLook], None] | None = None,
        on_edit_template: Callable[[str], None] | None = None,
    ) -> None:
        self.controller = controller
        self._dashboard_plots = dashboard_plots
        self._set_dashboard_look = set_dashboard_look
        self._on_edit_template = on_edit_template
        self.group: str | None = "experiment"
        self._syncing = False
        self._plots: list[PlotEntry] = []
        self._listed: dict[int, Any] = {}  # id(pane) -> the figure it held when the list was built

        self.template_select = pn.widgets.Select(name="", options={}, sizing_mode="stretch_width", margin=(2, 0, 6, 0))
        self.template_select.param.watch(self._template_chosen, "value")
        self.default_btn = pn.widgets.Button(
            name="★ Set as project default", button_type="primary", sizing_mode="stretch_width", margin=(0, 0, 6, 0), visible=False,
            css_classes=["kabal-style-set-default"],
        )  # fmt: skip
        self.default_btn.on_click(lambda _e: self._guard(self._set_default))
        self.palette_select = pn.widgets.Select(
            name="", options=[TEMPLATE_OWN_PALETTE, *ft.NAMED_PALETTES], value=TEMPLATE_OWN_PALETTE, sizing_mode="stretch_width", margin=(2, 0, 6, 0)
        )
        self.palette_select.param.watch(self._palette_chosen, "value")
        self.font_minus = pn.widgets.Button(name="−", width=36, margin=0, css_classes=["kabal-style-font-minus"])
        self.font_plus = pn.widgets.Button(name="+", width=36, margin=0, css_classes=["kabal-style-font-plus"])
        self.font_minus.description, self.font_plus.description = "Smaller text in every plot", "Larger text in every plot"
        self.font_minus.on_click(lambda _e: self._guard(lambda: self.controller.step_font(-1)))
        self.font_plus.on_click(lambda _e: self._guard(lambda: self.controller.step_font(+1)))
        self.font_value = pn.pane.HTML("", margin=(0, 8), css_classes=["kabal-style-font-value"])
        font_row = pn.Row(self.font_minus, self.font_value, self.font_plus, margin=(2, 0, 6, 0), styles={"align-items": "center"})
        self.consistent = pn.widgets.Checkbox(name="Same colour for an experiment in every plot", margin=(4, 0, 6, 0))
        self.consistent.param.watch(self._consistent_changed, "value")

        self.curves_btn = pn.widgets.Button(
            name="Curves: colours & lines…", sizing_mode="stretch_width", margin=(4, 0, 4, 0), css_classes=["kabal-style-curves-btn"]
        )
        self.curves_btn.on_click(lambda _e: self._toggle_curves())
        self.plot_select = pn.widgets.Select(name="", options={}, sizing_mode="stretch_width", margin=(2, 0, 4, 0))
        self.plot_select.param.watch(lambda _e: None if self._syncing else self._build_curve_rows(), "value")
        # the gradient of a plot coloured by cycle
        self.gradient_select = pn.widgets.Select(
            name="", options=list(GRADIENT_CHOICES), value=GRADIENT_AS_BUILT, sizing_mode="stretch_width", margin=(2, 0, 4, 0),
            css_classes=["kabal-style-gradient-select"],
        )  # fmt: skip
        self.gradient_select.param.watch(self._gradient_chosen, "value")
        self.gradient_start = pn.widgets.ColorPicker(name="Start (first cycle)", value=DEFAULT_GRADIENT_START, margin=(0, 4, 4, 0), width=130)
        self.gradient_end = pn.widgets.ColorPicker(name="End (last cycle)", value=DEFAULT_GRADIENT_END, margin=(0, 0, 4, 0), width=130)
        for w in (self.gradient_start, self.gradient_end):
            w.param.watch(lambda _e: None if self._syncing else self._guard(self._custom_gradient_changed), "value")
        self.gradient_ends = pn.Row(self.gradient_start, self.gradient_end, margin=0, visible=False, css_classes=["kabal-style-gradient-ends"])
        self.gradient_bar = pn.pane.HTML("", margin=(0, 0, 4, 0), sizing_mode="stretch_width", css_classes=["kabal-style-gradient-bar"])
        self.customise_btn = pn.widgets.Button(
            name="Customise individual curves…", sizing_mode="stretch_width", margin=(4, 0, 4, 0), css_classes=["kabal-style-customise-btn"],
        )  # fmt: skip
        self.customise_btn.on_click(lambda _e: self._toggle_customise())
        self._customise_open = False
        self.gradient_box = pn.Column(
            _label("Gradient"), self.gradient_select, self.gradient_ends, self.gradient_bar, self.customise_btn,
            margin=0, sizing_mode="stretch_width", visible=False, css_classes=["kabal-style-gradient"],
        )  # fmt: skip
        # review of 2026-11-15: the curve list is the one series table of the Style panel and the "Series…" editor
        self.table = st.SeriesTable(
            lambda k, c: self._curve_changed(k, c), lambda k, line, marker: self._guard(lambda: self._row_style_changed(k, line, marker)),
            lambda on: self._guard(lambda: self._shade_changed(on)), lambda: self._guard(self._reset_plot),
        )  # fmt: skip
        self.curve_rows = self.table.panel
        # a plot coloured by a gradient with its curve list folded: the table is hidden, its reset stays
        self.curves_reset = pn.widgets.Button(
            name="Reset this plot", button_type="light", height=32, margin=(8, 0, 0, 0), stylesheets=[st.RESET_CSS], visible=False,
            css_classes=["kabal-style-reset-plot"],
        )  # fmt: skip
        self.curves_reset.on_click(lambda _e: self._guard(self._reset_plot))
        self.curves_note = pn.pane.HTML("", margin=(4, 0, 0, 0))
        self._build_line_editor()
        self.curves_section = pn.Column(
            _label("Plot"), self.plot_select, self.gradient_box, self.curve_rows, self.curves_reset, self.curves_note, self.lines_box,
            visible=False, margin=0, sizing_mode="stretch_width", css_classes=["kabal-style-curves"],
        )  # fmt: skip

        # 2026-11-19: tick step / start / minor ticks / number format per plot and axis (ui/tick_controls.py)
        self.ticks = TickControls(self._read_ticks, self._write_ticks)
        self.ticks_btn = pn.widgets.Button(
            name="Axis ticks…", sizing_mode="stretch_width", margin=(4, 0, 4, 0), css_classes=["kabal-style-ticks-btn"]
        )
        self.ticks_btn.on_click(lambda _e: self._toggle_ticks())
        # 2026-11-21: plot title (off by default), axis titles and sample-axis labels per plot (ui/plot_text_controls.py)
        self.texts = PlotTextControls(self._read_text, self._write_text, self._plot_figure)
        self.texts_btn = pn.widgets.Button(
            name="Titles & labels…", sizing_mode="stretch_width", margin=(4, 0, 4, 0), css_classes=["kabal-style-text-btn"]
        )
        self.texts_btn.on_click(lambda _e: self._toggle_texts())

        self.edit_btn = pn.widgets.Button(
            name="Edit templates…", sizing_mode="stretch_width", margin=(4, 0, 4, 0), css_classes=["kabal-style-edit-templates"]
        )
        self.edit_btn.description = "Open the template editor (palette, fonts, sizes, lines, export size) over this view"
        self.edit_btn.on_click(lambda _e: self._edit_templates())
        self.save_name = pn.widgets.TextInput(name="", placeholder="Name of the new template", sizing_mode="stretch_width", margin=(2, 0, 4, 0))
        self.save_btn = pn.widgets.Button(name="Save as new template", button_type="primary", sizing_mode="stretch_width", margin=(0, 0, 4, 0))
        self.save_btn.on_click(lambda _e: self._guard(self._save_as_new))
        self.discard_btn = pn.widgets.Button(name="Discard changes", sizing_mode="stretch_width", margin=(0, 0, 4, 0))
        self.discard_btn.on_click(lambda _e: self._guard(self.controller.reset_working_changes))
        self.status = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-style-status"])

        body = pn.Column(
            _label("Template"), self.template_select, self.default_btn,
            _label("Palette"), self.palette_select,
            _label("Font size"), font_row,
            self.consistent,
            pn.Column(self.curves_btn, self.curves_section, margin=0, sizing_mode="stretch_width", stylesheets=[SECTION_CSS]),
            pn.Column(self.ticks_btn, self.ticks.box, margin=0, sizing_mode="stretch_width", stylesheets=[SECTION_CSS]),
            pn.Column(self.texts_btn, self.texts.box, margin=0, sizing_mode="stretch_width", stylesheets=[SECTION_CSS]),
            pn.Column(self.edit_btn, self.save_name, self.save_btn, self.discard_btn, margin=0, sizing_mode="stretch_width", stylesheets=[SECTION_CSS]),
            self.status,
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-style-panel"],
        )  # fmt: skip
        self.drawer = Drawer("Style", body, key="style", modal=False, width_px=STYLE_DRAWER_WIDTH_PX)
        self.tab_btn = pn.widgets.Button(name="STYLE", margin=0, width=28, height=76, css_classes=["kabal-style-tab-btn"], stylesheets=[TAB_BUTTON_CSS])
        self.tab_btn.description = "Style of the plots: template, palette, font size, curve colours"
        self.tab_btn.on_click(lambda _e: self.toggle())
        self.tab = pn.Column(self.tab_btn, margin=0, css_classes=["kabal-style-tab"], stylesheets=[TAB_CSS], tags=[DRAWER_TAG])
        controller.add_listener(self.sync)
        app_style.add_figure_listener(self._pane_got_figure)
        self.set_group("experiment")  # the app opens on Experiment; the mode switch changes it
        self.sync()

    def _build_line_editor(self) -> None:
        """Lines & markers: the style of the whole plot, of an experiment or of one curve (stored in the plot's look)."""
        self.line_target = pn.widgets.Select(name="", options={WHOLE_PLOT: pl.ALL_CURVES}, sizing_mode="stretch_width", margin=(2, 0, 4, 0), css_classes=["kabal-style-line-target"])
        self.line_target.param.watch(lambda _e: None if self._syncing else self._show_line_style(), "value")
        sel = {"sizing_mode": "stretch_width", "margin": (0, 4, 4, 0)}
        self.line_mode = pn.widgets.Select(name="Draw as", options=list(MODE_CHOICES), value=AS_BUILT, css_classes=["kabal-style-line-mode"], **sel)
        self.line_dash = pn.widgets.Select(name="Dash", options=list(DASH_CHOICES), value=AS_BUILT, css_classes=["kabal-style-line-dash"], **sel)
        self.line_dash_dis = pn.widgets.Select(name="Discharge dash", options=list(DASH_CHOICES), value=AS_BUILT, css_classes=["kabal-style-line-dash-dis"], **sel)
        self.line_symbol = pn.widgets.Select(name="Marker", options=list(SYMBOL_CHOICES), value=AS_BUILT, css_classes=["kabal-style-line-symbol"], **sel)
        num = {"value": None, "step": 0.25, "placeholder": "as built", "sizing_mode": "stretch_width", "margin": (0, 4, 4, 0)}
        self.line_width = pn.widgets.FloatInput(name="Line width (pt)", css_classes=["kabal-style-line-width"], **num)
        self.line_marker = pn.widgets.FloatInput(name="Marker size (pt)", css_classes=["kabal-style-line-marker"], **num)
        for w in (self.line_mode, self.line_dash, self.line_dash_dis, self.line_symbol, self.line_width, self.line_marker):
            w.param.watch(lambda _e: None if self._syncing else self._guard(self._line_style_changed), "value")
        self.line_summary = pn.pane.HTML("", margin=(0, 0, 2, 0), sizing_mode="stretch_width", css_classes=["kabal-style-line-summary"])
        self.lines_reset = pn.widgets.Button(name="Reset lines of this plot", sizing_mode="stretch_width", margin=(4, 0, 0, 0))
        self.lines_reset.on_click(lambda _e: self._guard(lambda: self._write_look(styles={})))
        grid = pn.GridBox(self.line_mode, self.line_symbol, self.line_dash, self.line_dash_dis, self.line_width, self.line_marker, ncols=2, margin=0, sizing_mode="stretch_width")
        self.lines_box = pn.Column(
            _label("Lines & markers"), self.line_target, grid, self.line_summary, self.lines_reset,
            margin=(6, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-style-lines"], stylesheets=[SECTION_CSS],
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------------------ open / close

    def set_group(self, group: str | None) -> None:
        """The view the page shows: ``experiment``, ``compare``, ``dashboard``, or None (another view: tab hidden, drawer closed)."""
        self.group = group if group in GROUP_TITLES else None
        self.tab.visible = self.group is not None
        self._say("")
        if self.group is None:
            self.drawer.close()
            return
        self.drawer.set_subtitle(f"Plots of {GROUP_TITLES[self.group]}")
        if self.drawer.is_open:
            self.refresh_plots()

    def _pane_got_figure(self, pane: StyledPlotly) -> None:
        """A plot of the current view was drawn: while the curve editor is open, its list follows (a dashboard draws its panels late)."""
        if pane.style_group != self.group or not self.drawer.is_open or not self.curves_section.visible:
            return
        if self._listed.get(id(pane)) is pane.object:
            return  # the same figure drawn again (a colour or template change): the list is still right
        self.refresh_plots()

    def toggle(self) -> None:
        if self.drawer.is_open:
            self.drawer.close()
        else:
            self.open()

    def open(self) -> None:
        if self.group is None:
            return
        self.sync()
        self.refresh_plots()
        self.drawer.open()

    # ------------------------------------------------------------------------------------------------------ state -> widgets

    def sync(self) -> None:
        """Show the controller's state in the widgets (called after every change, from any view)."""
        c = self.controller
        self._syncing = True
        try:
            choices = c.template_choices()
            self.template_select.options = choices
            default_id = c.store.default_id() if c.store is not None else ft.DEFAULT_TEMPLATE_ID
            shown = c.preview.id if c.preview is not None else default_id
            self.template_select.value = shown if shown in choices.values() else next(iter(choices.values()))
            self.default_btn.visible = c.is_previewing
            self.palette_select.value = c.palette_name or TEMPLATE_OWN_PALETTE
            self.font_value.object = (
                f"<span style='font-size:13px; color:#1c1d1f; min-width:64px; display:inline-block; text-align:center;'>"
                f"{'+' if c.font_delta_pt >= 0 else '−'}{abs(c.font_delta_pt):.1f} pt</span>"
            )
            self.font_minus.disabled = c.font_delta_pt <= app_style.FONT_DELTA_MIN + 1e-9
            self.font_plus.disabled = c.font_delta_pt >= app_style.FONT_DELTA_MAX - 1e-9
            self.consistent.value = c.consistent_colors
            no_project = c.store is None
            for w in (self.template_select, self.consistent, self.save_btn, self.save_name, self.edit_btn):
                w.disabled = no_project
            self.save_btn.disabled = no_project or not c.is_modified
            self.discard_btn.disabled = not c.is_modified
        finally:
            self._syncing = False
        if self.curves_section.visible:
            self._build_curve_rows()
        if self.ticks.box.visible:
            self.ticks.sync()
        if self.texts.box.visible:
            self.texts.sync()

    def _say(self, text: str, kind: str = "info") -> None:
        colour = {"info": "#475569", "ok": "#166534", "error": "#b91c1c"}.get(kind, "#475569")
        self.status.object = f"<div style='font-size:12px; color:{colour};'>{html.escape(text)}</div>" if text else ""
        if kind == "error":
            logger.warning("Style panel: %s", text)

    def _guard(self, action: Callable[[], Any]) -> None:
        """Run a panel action; a failure is shown in the panel and logged, never silent."""
        try:
            action()
        except TemplateError as exc:
            self._say(str(exc), "error")
        except Exception as exc:
            logger.exception("Style panel action failed")
            self._say(f"That did not work: {exc}", "error")

    # ------------------------------------------------------------------------------------------------------ widgets -> state

    def _template_chosen(self, event: Any) -> None:
        if self._syncing or not event.new:
            return
        self._guard(lambda: self.controller.preview_template(str(event.new)))
        if self.controller.is_previewing:
            self._say("Previewing this template on the plots. Set it as the project default to keep it.", "info")
        else:
            self._say("")

    def _set_default(self) -> None:
        name = self.controller.preview.name if self.controller.preview is not None else ""
        self.controller.set_preview_as_default()
        self._say(f"'{name}' is now the project default.", "ok")

    def _palette_chosen(self, event: Any) -> None:
        if self._syncing:
            return
        name = None if event.new == TEMPLATE_OWN_PALETTE else str(event.new)
        self._guard(lambda: self.controller.set_palette(name))

    def _consistent_changed(self, event: Any) -> None:
        if self._syncing:
            return
        self._guard(lambda: self.controller.set_consistent_colors(bool(event.new)))

    def _save_as_new(self) -> None:
        name = (self.save_name.value or "").strip()
        if not name:
            self._say("Type a name for the new template first.", "error")
            return
        tpl = self.controller.save_as_new(name)
        self.save_name.value = ""
        self._say(f"Saved as '{tpl.name}', now the project default.", "ok")

    def _edit_templates(self) -> None:
        """Open the template editor on the template shown in the picker (the previewed one, else the project default)."""
        if self._on_edit_template is None or self.controller.store is None:
            return
        shown = self.controller.preview.id if self.controller.preview is not None else self.controller.store.default_id()
        self._on_edit_template(shown)

    # ------------------------------------------------------------------------------------------------------ curve colours

    def _toggle_curves(self) -> None:
        self.curves_section.visible = not self.curves_section.visible
        if self.curves_section.visible:
            self.refresh_plots()

    def plots(self) -> list[PlotEntry]:
        """The plots of the current view that hold a figure (one entry per plot kind; on the Dashboard one per panel)."""
        if self.group == "dashboard":
            return list(self._dashboard_plots()) if self._dashboard_plots is not None else []
        if self.group is None:
            return []
        seen: dict[str, PlotEntry] = {}
        for pane in app_style.live_panes(self.group):
            kind = pane.effective_kind
            if kind and kind not in seen:
                seen[kind] = PlotEntry(kind, KIND_LABELS.get(kind, pane.style_label or kind), pane)
            elif kind:
                seen[kind] = PlotEntry(kind, seen[kind].label, pane)  # the newest pane of a kind holds the newest figure
        return list(seen.values())

    def refresh_plots(self) -> None:
        """Re-read which plots the current view shows (the list of the curve-colour editor)."""
        self._plots = self.plots()
        self._listed = {id(p.pane): p.pane.object for p in self._plots}
        options = {p.label: p.key for p in self._plots}
        self._syncing = True
        try:
            keep = self.plot_select.value
            self.plot_select.options = options
            self.plot_select.value = keep if keep in options.values() else (next(iter(options.values())) if options else None)
        finally:
            self._syncing = False
        self._build_curve_rows()
        self.ticks.set_plots(options)
        self.texts.set_plots(options)

    def _entry(self) -> PlotEntry | None:
        return next((p for p in self._plots if p.key == self.plot_select.value), None)

    def _current_overrides(self, entry: PlotEntry) -> dict[str, str]:
        return entry.pane.overrides()

    def _figure(self, entry: PlotEntry) -> go.Figure:
        return entry.pane.object if isinstance(entry.pane.object, go.Figure) else go.Figure(entry.pane.object)

    def _show_gradient(self, look: PlotLook) -> None:
        g = dict(look.gradient)
        self._syncing = True
        try:
            if g.get("map"):
                self.gradient_select.value = g["map"].capitalize()
            elif g.get("start"):
                self.gradient_select.value = GRADIENT_CUSTOM
                self.gradient_start.value, self.gradient_end.value = g["start"], g["end"]
            else:
                self.gradient_select.value = GRADIENT_AS_BUILT
        finally:
            self._syncing = False
        self.gradient_ends.visible = self.gradient_select.value == GRADIENT_CUSTOM
        shown = g or {"map": "viridis"}
        stops = ", ".join(app_style.gradient_color(shown, k / 10) for k in range(11))
        self.gradient_bar.object = (
            "<div title='First cycle on the left, last cycle on the right' style='height:12px; border-radius:3px; "
            f"border:1px solid #cbd5e1; background:linear-gradient(to right, {stops});'></div>"
        )

    def _build_curve_rows(self) -> None:
        entry = self._entry()
        if entry is None or entry.pane.object is None:
            self.table.set_model(st.TableModel([]))
            self.curve_rows.visible = False
            self.gradient_box.visible = False
            self.curves_reset.visible = False
            self.lines_box.visible = False
            self.curves_note.object = "<div style='font-size:12px; color:#5b5e64;'>No plot with curves is shown in this view.</div>"
            return
        fig = self._figure(entry)
        look = entry.pane.look()
        by_cycle = app_style.is_cycle_colored(fig)
        self.gradient_box.visible = by_cycle
        if by_cycle:
            self._show_gradient(look)
            self.customise_btn.name = ("▾ " if self._customise_open else "▸ ") + "Customise individual curves…"
        entries = app_style.curve_entries(fig)
        listed = bool(entries) and (not by_cycle or self._customise_open)
        self.table.set_model(st.build_model(fig, look, entries, app_style.active_style()) if listed else st.TableModel([]))
        self.curve_rows.visible = listed
        self.curves_reset.visible = not listed and bool(entries)
        self.curves_reset.disabled = look.is_empty()
        where = "kept for this session and saved with the plot when you ☆ it" if self.group != "dashboard" else "saved in this panel"
        spread = " The cycles shown are spread evenly along the gradient; a single curve set below wins." if by_cycle else ""
        self.curves_note.object = (
            f"<div style='font-size:12px; color:#5b5e64;'>{'No curves.' if not entries else f'Changes are {where}.'}{spread}</div>"
        )
        self._fill_line_targets(entries)

    def _row_style_changed(self, key: str, line: str, marker: str) -> None:
        """A row's Line / Marker: the curve's own style (its other fields, e.g. a width, are kept)."""
        entry = self._entry()
        if entry is None:
            return
        styles = {k: dict(v) for k, v in entry.pane.look().styles.items()}
        style = st.merged_style(styles.get(key), line, marker)
        if style:
            styles[key] = style
        else:
            styles.pop(key, None)
        self._write_look(rebuild=False, styles=styles)
        self._show_line_style()

    def _shade_changed(self, on: bool) -> None:
        entry = self._entry()
        if entry is not None:
            self._write_look(rebuild=False, styles=st.with_shade(entry.pane.look().styles, on))

    def _reset_plot(self) -> None:
        """Reset this plot: colours, gradient, lines and markers back to the plot's own (its axis ranges stay)."""
        self._write_look(colors={}, gradient={}, styles={})

    # ------------------------------------------------------------------------------------------------------ lines & markers

    def _fill_line_targets(self, entries: list[app_style.CurveEntry]) -> None:
        """The line-style editor's targets: the whole plot, each experiment group, each curve (by display name)."""
        options: dict[str, str] = {WHOLE_PLOT: pl.ALL_CURVES}
        for e in entries:
            if e.group and f"{e.group_label or e.group} (all)" not in options:
                options[f"{e.group_label or e.group} (all)"] = e.group
            label = f"{e.group_label or e.group} → {e.label}" if e.group else e.label
            while label in options:  # two curves with one name: keep both
                label += " ·"
            options[label] = e.key
            if len(options) > MAX_CURVE_ROWS + 1:
                break
        self._syncing = True
        try:
            keep = self.line_target.value
            self.line_target.options = options
            self.line_target.value = keep if keep in options.values() else pl.ALL_CURVES
        finally:
            self._syncing = False
        self.lines_box.visible = bool(entries)
        self._show_line_style()

    def _show_line_style(self) -> None:
        entry = self._entry()
        styles = dict(entry.pane.look().styles) if entry is not None else {}
        own = styles.get(self.line_target.value, {})

        def inv(choices: dict[str, str], v: Any) -> str:
            return next((k for k, val in choices.items() if val == (v or "")), AS_BUILT)

        self._syncing = True
        try:
            self.line_mode.value = inv(MODE_CHOICES, own.get("mode"))
            self.line_dash.value = inv(DASH_CHOICES, own.get("dash"))
            self.line_dash_dis.value = inv(DASH_CHOICES, own.get("dash_discharge"))
            self.line_symbol.value = inv(SYMBOL_CHOICES, own.get("symbol"))
            self.line_width.value = own.get("width_pt")
            self.line_marker.value = own.get("marker_pt")
        finally:
            self._syncing = False
        target = next((k for k, v in self.line_target.options.items() if v == self.line_target.value), WHOLE_PLOT)
        self.line_summary.object = (
            f"<div style='font-size:12px; color:#64748b;'>{html.escape(target)}: {html.escape(pl.line_style_text(own))}. "
            "Empty = as built (charge solid, discharge dashed unless the template says otherwise).</div>"
        )
        self.lines_reset.disabled = not styles

    def _line_style_changed(self) -> None:
        entry = self._entry()
        if entry is None:
            return
        raw = {
            "mode": MODE_CHOICES.get(self.line_mode.value, ""), "dash": DASH_CHOICES.get(self.line_dash.value, ""),
            "dash_discharge": DASH_CHOICES.get(self.line_dash_dis.value, ""), "symbol": SYMBOL_CHOICES.get(self.line_symbol.value, ""),
            "width_pt": self.line_width.value, "marker_pt": self.line_marker.value,
        }  # fmt: skip
        style = pl.clean_line_style(raw)
        styles = {k: dict(v) for k, v in entry.pane.look().styles.items()}
        if style:
            styles[self.line_target.value] = style
        else:
            styles.pop(self.line_target.value, None)
        self._write_look(rebuild=False, styles=styles)
        self._show_line_style()

    def _toggle_customise(self) -> None:
        self._customise_open = not self._customise_open
        self._build_curve_rows()

    def _gradient_chosen(self, event: Any) -> None:
        if self._syncing:
            return
        choice = GRADIENT_CHOICES.get(str(event.new), "")
        self.gradient_ends.visible = choice == "custom"
        if choice == "custom":
            gradient = {"start": self.gradient_start.value, "end": self.gradient_end.value}
        else:
            gradient = {"map": choice} if choice else {}
        self._guard(lambda: self._write_look(gradient=gradient))

    def _custom_gradient_changed(self) -> None:
        if self.gradient_select.value != GRADIENT_CUSTOM:
            return
        self._write_look(gradient={"start": self.gradient_start.value, "end": self.gradient_end.value})

    def _curve_changed(self, key: str, colour: str) -> None:
        entry = self._entry()
        if entry is None or self._syncing:
            return
        parsed = ft.parse_color(str(colour))
        if not parsed:
            self._say(f"'{colour}' is not a colour.", "error")
            return
        hook = getattr(entry.pane, "on_curve_color", None)
        if hook is not None and hook(key, parsed):  # round 1122g: e.g. an XPS chemical state's project colour
            return
        colors = {**self._current_overrides(entry), key: parsed}
        # an experiment's colour re-shades its series: the list is rebuilt so their swatches follow
        self._guard(lambda: self._write_colors(colors, rebuild=key in self.table.swatches))

    def _write_colors(self, colors: dict[str, str], rebuild: bool = True) -> None:
        self._write_look(rebuild=rebuild, colors=colors)

    def _store_look(self, entry: PlotEntry, look: PlotLook) -> None:
        """Store ``look`` where ``entry``'s plot keeps it: the view's session store, or the dashboard panel's PlotSpec."""
        if self.group == "dashboard":
            if self._set_dashboard_look is not None:
                self._set_dashboard_look(entry.key, look)
        elif self.group is not None:
            app_style.set_view_look(self.group, entry.key, look)

    def _plot_entry(self, key: str) -> PlotEntry | None:
        return next((p for p in self._plots if p.key == key), None)

    def _read_ticks(self, key: str) -> dict[str, dict[str, Any]]:
        entry = self._plot_entry(key)
        return {a: dict(v) for a, v in entry.pane.look().ticks.items()} if entry is not None else {}

    def _write_ticks(self, key: str, ticks: dict[str, dict[str, Any]]) -> None:
        """The manual axis ticks of one plot (the Axis ticks section); a failure is shown in the panel, never silent."""
        entry = self._plot_entry(key)
        if entry is not None:
            self._guard(lambda: self._store_look(entry, entry.pane.look().replace(ticks=ticks)))

    def _read_text(self, key: str) -> dict[str, Any]:
        entry = self._plot_entry(key)
        return dict(entry.pane.look().text) if entry is not None else {}

    def _write_text(self, key: str, text: dict[str, Any]) -> None:
        """The titles and labels of one plot (the Titles & labels section); a failure is shown in the panel, never silent."""
        entry = self._plot_entry(key)
        if entry is not None:
            self._guard(lambda: self._store_look(entry, entry.pane.look().replace(text=text)))

    def _plot_figure(self, key: str) -> go.Figure | None:
        entry = self._plot_entry(key)
        return self._figure(entry) if entry is not None and entry.pane.object is not None else None

    def _toggle_texts(self) -> None:
        self.texts.box.visible = not self.texts.box.visible
        self.texts_btn.name = ("▾ " if self.texts.box.visible else "") + "Titles & labels…"
        if self.texts.box.visible:
            self.refresh_plots()
            self.texts.sync()

    def _toggle_ticks(self) -> None:
        self.ticks.box.visible = not self.ticks.box.visible
        self.ticks_btn.name = ("▾ " if self.ticks.box.visible else "") + "Axis ticks…"
        if self.ticks.box.visible:
            self.refresh_plots()

    def _write_look(self, rebuild: bool = True, **changes: Any) -> None:
        """Change part of the selected plot's look (``colors`` / ``gradient``) and store it where that plot keeps it."""
        entry = self._entry()
        if entry is None:
            return
        look = entry.pane.look().replace(**changes)
        self._store_look(entry, look)
        if rebuild:
            self._build_curve_rows()
        self.curves_reset.disabled = look.is_empty()
        self.table.reset.disabled = look.is_empty()
