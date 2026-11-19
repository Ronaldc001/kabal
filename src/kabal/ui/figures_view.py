"""The style-template editor (Phase 8d, step F1; an overlay since the review of 2026-11-10).

It was the fourth top-level view ``Figures``; it now opens as a large overlay from the Style panel ("Edit templates…", ``ui/app.py``),
over the view the user is in, and ✕ / Esc return to it. The figure composer (F4) will open from the Dashboard. It holds the list of style templates (the five built-ins, read-only, and the project's own), an editor for the
selected template (palette, text, lines and frame, legend and export size), a live preview of four sample plots drawn with it, and
the project default. Every edit of a project template is validated (``core/figure_template.check_value``) and saved at once; an
invalid value is refused with a message and the editor goes back to the stored one.

The preview draws synthetic sample plots (``ui/figure_samples.py``) through ``figure_style.apply_template`` at the template's real
physical size ("Real size") or scaled to fit the preview column ("Fit"; the caption says the percentage).
"""

from __future__ import annotations

import html
import io
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

import panel as pn

from kabal.core import color_vision as cv
from kabal.core import figure_template as ft
from kabal.core import ticks as tk
from kabal.core.figure_template import FigureTemplate, TemplateError
from kabal.storage.catalog import CatalogManager
from kabal.storage.figure_templates import FigureTemplateStore
from kabal.ui import figure_my_data, figure_samples, installed_fonts
from kabal.ui.figure_style import (
    apply_template,
    figure_size_px,
    sequential_color,
    simulate_colour_vision,
    style_app_figure,
)

logger = logging.getLogger(__name__)

#: width (px) the preview plots are scaled to in "Fit" mode (two plots per row next to the list and the editor at 1280 px)
FIT_WIDTH_PX = 270
#: figures wider than this at real size (a slide) are shown one per row at ``FIT_WIDE_PX``, so that their text stays readable
WIDE_FIGURE_PX = 700
FIT_WIDE_PX = 560
ZOOM_OPTIONS = {"Fit": "fit", "Real size (100 %)": "real"}

_FRAME_LABELS = {"Full box": "box", "Left and bottom": "left_bottom"}
_TICK_LABELS = {"Inward": "in", "Outward": "out"}
_DASH_LABELS = {"Dashed": "dash", "Solid": "solid", "Dotted": "dot", "Dash-dot": "dashdot"}
_CURVE_MODE_LABELS = {"As built": "as_built", "Line": "lines", "Markers": "markers", "Line + markers": "lines+markers"}
_SYMBOL_LABELS = {"As built": "as_built", **{sym.replace("-", " ").capitalize(): sym for sym in ft.MARKER_SYMBOLS}}
_LEGEND_LABELS = {
    "Automatic (top right)": "auto", "Inside, top right": "inside_top_right", "Inside, top left": "inside_top_left",
    "Inside, bottom right": "inside_bottom_right", "Inside, bottom left": "inside_bottom_left", "Outside, right": "outside_right",
    "Below the plot": "below",
}  # fmt: skip
_SEQ_LABELS = {name.capitalize(): name for name in ft.SEQUENTIAL_CHOICES}
_DPI_LABELS = {f"{d} dpi": d for d in ft.DPI_CHOICES}
_ASPECT_LABELS = {a: a for a in ft.ASPECT_CHOICES}
_SIZE_OPTIONS = {f"{label} — {w:g} cm": label for label, w, _a in ft.SIZE_CHOICES} | {"Custom": "Custom"}

_NOTICE_COLORS = {"info": ("#eef6ff", "#1f3a5f"), "ok": ("#ecfdf3", "#166534"), "warn": ("#fff7ed", "#9a3412"), "error": ("#fef2f2", "#991b1b")}


@dataclass(frozen=True)
class _Field:
    """One editor widget bound to one template setting."""

    group: str
    name: str
    label: str
    kind: str  # float | bool | choice | color
    step: float = 0.5
    options: Any = None


def _float(group: str, name: str, label: str, step: float = 0.5) -> _Field:
    return _Field(group, name, label, "float", step)


def _choice(group: str, name: str, label: str, options: dict[str, Any]) -> _Field:
    return _Field(group, name, label, "choice", options=options)


_SIZE_FIELDS = (
    _float("sizes", "axis_title", "Axis title (pt)"), _float("sizes", "tick", "Tick labels (pt)"),
    _float("sizes", "legend", "Legend (pt)"), _float("sizes", "panel_label", "Panel letter (pt)"),
    _float("sizes", "annotation", "Annotations (pt)"), _float("sizes", "title", "Title (pt)"),
)  # fmt: skip
_LINE_FIELDS = (
    _float("lines", "width_pt", "Line width (pt)", 0.25), _float("lines", "marker_size_pt", "Marker size (pt)"),
    _float("lines", "marker_edge_pt", "Marker edge (pt)", 0.25), _choice("lines", "curve_mode", "Draw curves as", _CURVE_MODE_LABELS),
    _choice("lines", "dash_charge", "Charge line", _DASH_LABELS), _choice("lines", "dash_discharge", "Discharge line", _DASH_LABELS),
    _choice("lines", "marker_symbol", "Marker symbol", _SYMBOL_LABELS),
)  # fmt: skip
_FRAME_FIELDS = (
    _choice("frame", "mode", "Frame", _FRAME_LABELS), _float("frame", "line_pt", "Frame line (pt)", 0.25),
    _choice("ticks", "direction", "Ticks", _TICK_LABELS), _float("ticks", "major_len_pt", "Major tick length (pt)"),
    _Field("ticks", "minor", "Minor ticks", "bool"), _float("ticks", "minor_len_pt", "Minor tick length (pt)"),
    _float("ticks", "line_pt", "Tick line (pt)", 0.25),
    _choice("ticks", "number_format", "Tick number format", {label: key for key, label in tk.FORMAT_LABELS.items()}),
)  # fmt: skip
_GRID_FIELDS = (
    _Field("grid", "show", "Grid lines", "bool"), _Field("grid", "colour", "Grid colour", "color"),
    _float("grid", "line_pt", "Grid line (pt)", 0.25),
)  # fmt: skip
_LEGEND_FIELDS = (
    _choice("legend", "position", "Legend position", _LEGEND_LABELS), _Field("legend", "frame", "Legend frame", "bool"),
)  # fmt: skip
_FIGURE_FIELDS = (
    _float("figure", "width_cm", "Width (cm)", 0.5), _choice("figure", "aspect", "Shape", _ASPECT_LABELS),
    _Field("figure", "background", "Background", "color"), _choice("export", "dpi", "Raster resolution", _DPI_LABELS),
    _choice("export", "camera_format", "Camera button saves", {"PNG (template size and dpi)": "png", "SVG (vector)": "svg"}),
)  # fmt: skip


def _make_widget(spec: _Field, width: int = 150) -> Any:
    if spec.kind == "float":  # no start / end here: an out-of-range value must reach the server so that the user is told why it was refused
        return pn.widgets.FloatInput(name=spec.label, value=1.0, step=spec.step, width=width, margin=(4, 8, 4, 0))
    if spec.kind == "bool":
        return pn.widgets.Checkbox(name=spec.label, value=False, width=width, margin=(10, 8, 4, 0))
    if spec.kind == "color":
        return pn.widgets.ColorPicker(name=spec.label, value="#000000", width=width, margin=(4, 8, 4, 0))
    return pn.widgets.Select(name=spec.label, options=dict(spec.options), width=width, margin=(4, 8, 4, 0))


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "template"


def _swatches_html(colours: Sequence[str]) -> str:
    return "".join(
        f"<span title='{c}' style='display:inline-block;width:18px;height:18px;margin:0 3px 3px 0;border:1px solid #888;background:{c}'></span>"
        for c in colours
    )


class FiguresView:
    """The Figures view (Styles area). ``set_catalog`` attaches the project; ``refresh`` rebuilds the list and the preview."""

    def __init__(self) -> None:
        self.catalog: CatalogManager | None = None
        self.store: FigureTemplateStore | None = None
        self.templates: list[FigureTemplate] = []
        self.current: FigureTemplate | None = None
        self._loading = False
        self._delete_armed = False
        #: called after a stored change (save, default, delete, import) so the app restyles its own plots (Phase 8d F2)
        self.on_style_changed: Callable[[], None] | None = None
        self._show_next: str | None = None  # a template to select on the next refresh
        self._fields: list[tuple[_Field, Any]] = []
        self._build()

    # ------------------------------------------------------------------------------------------------------ building

    def _build(self) -> None:
        self.notice = pn.pane.HTML("", margin=(0, 0, 8, 0), sizing_mode="stretch_width")
        self.no_project = pn.pane.HTML(
            "<div style='padding:24px;color:#5b5e64'>Open or create a project to manage figure style templates.</div>", margin=0
        )
        # the overlay's own header names it ("Style templates"): one line of help here
        self.header = pn.pane.HTML(
            "<div style='font-size:13px;color:#5b5e64'>A template is the look of every plot and of the exports. Built-in templates are "
            "read-only: Duplicate one to edit it. The project default (★) styles the app's plots.</div>",
            margin=(0, 0, 10, 0), sizing_mode="stretch_width",
        )  # fmt: skip

        # --- left: the list and its actions
        self.list_select = pn.widgets.Select(name="Style templates", options={}, size=11, width=250, margin=(0, 0, 8, 0), css_classes=["kabal-figures-list"])
        self.list_select.param.watch(self._on_select, "value")
        self.new_btn = self._button("New", self._on_new)
        self.dup_btn = self._button("Duplicate", self._on_duplicate)
        self.delete_btn = self._button("Delete", self._on_delete)
        self.default_btn = self._button("★ Set as project default", self._on_default, width=250, button_type="primary")
        self.import_label = pn.pane.HTML("<div style='font-size:12px;color:#5b5e64;margin-top:6px'>Import templates from a .json file</div>", width=250, margin=0)
        self.import_input = pn.widgets.FileInput(accept=".json", multiple=False, width=250, margin=(8, 0, 0, 0), css_classes=["kabal-figures-import"])
        self.import_input.param.watch(self._on_import, "value")
        self.export_btn = pn.widgets.FileDownload(
            callback=self._export_selected, filename="template.json", label="Export selected .json", button_type="default",
            width=250, margin=(4, 0, 0, 0), css_classes=["kabal-figures-export"],
        )  # fmt: skip
        self.export_all_btn = pn.widgets.FileDownload(
            callback=self._export_all, filename="kabal_figure_templates.json", label="Export all project templates", button_type="default",
            width=250, margin=(4, 0, 0, 0), css_classes=["kabal-figures-export-all"],
        )  # fmt: skip
        self.default_note = pn.pane.HTML(
            "<div style='font-size:12px;color:#5b5e64'>The project default is stored with the project: the app's plots and the exports "
            "use it.</div>", width=250, margin=(6, 0, 0, 0),
        )  # fmt: skip
        left = pn.Column(
            self.list_select, pn.Row(self.new_btn, self.dup_btn, self.delete_btn, margin=0), self.default_btn,
            self.import_label, self.import_input, self.export_btn, self.export_all_btn, self.default_note, width=262, margin=(0, 8, 0, 0),
        )  # fmt: skip

        # --- middle: the editor
        self.name_input = pn.widgets.TextInput(name="Name", width=330, margin=(0, 0, 4, 0), css_classes=["kabal-figures-name"])
        self.name_input.param.watch(self._on_rename, "value")
        self.state_pane = pn.pane.HTML("", width=330, margin=(0, 0, 6, 0))
        self._build_palette_tab()
        self._build_text_tab()
        self._build_lines_tab()
        self._build_size_tab()
        self.tabs = pn.Tabs(
            ("Palette", self.palette_tab), ("Text", self.text_tab), ("Lines & frame", self.lines_tab), ("Legend & size", self.size_tab),
            width=340, dynamic=False, css_classes=["kabal-figures-tabs"],
        )  # fmt: skip
        middle = pn.Column(self.name_input, self.state_pane, self.tabs, width=352, margin=(0, 8, 0, 0))

        # --- right: the preview
        self.zoom = pn.widgets.RadioButtonGroup(name="Preview size", options=ZOOM_OPTIONS, value="fit", button_type="default", width=260, margin=0)
        self.zoom.param.watch(lambda _e: self._render_preview(), "value")
        # Phase 8d review round: the preview drawn from the project's own plots, and how it looks with a colour-vision deficiency
        self.my_data = pn.widgets.Checkbox(name="Use my data", value=False, margin=(8, 12, 0, 0), css_classes=["kabal-figures-my-data"])
        self.my_data.param.watch(lambda _e: self._my_data_toggled(), "value")
        self.vision = pn.widgets.Select(
            name="", options={label: key for key, label in cv.MODES.items()}, value="none", width=210, margin=(2, 0, 0, 0),
            css_classes=["kabal-figures-vision"],
        )  # fmt: skip
        self.vision.param.watch(lambda _e: self._render_preview(), "value")
        self.vision_note = pn.pane.HTML("", margin=(0, 0, 4, 0), sizing_mode="stretch_width", css_classes=["kabal-figures-vision-note"])
        self._my_figures: dict[str, figure_my_data.MyFigure] | None = None
        self.caption = pn.pane.HTML("", margin=(6, 0, 8, 0), sizing_mode="stretch_width")
        self.cards: list[tuple[pn.pane.HTML, pn.pane.Plotly]] = []
        self._card_cols: list[pn.Column] = []
        card_objs = []
        for _key, title, _builder in figure_samples.SAMPLES:
            head = pn.pane.HTML(f"<div style='font-size:12px;font-weight:600;color:#5b5e64;margin-bottom:2px'>{html.escape(title)}</div>", margin=0)
            pane = self._new_pane(FIT_WIDTH_PX, 200)
            self.cards.append((head, pane))
            col = pn.Column(head, pane, margin=(0, 14, 14, 0), css_classes=["kabal-figures-card"])
            self._card_cols.append(col)
            card_objs.append(col)
        self.preview_flex = pn.FlexBox(*card_objs, flex_wrap="wrap", justify_content="flex-start", align_items="flex-start", margin=0)
        right = pn.Column(
            pn.Row(pn.pane.HTML("<b>Preview</b>", margin=(8, 12, 0, 0)), self.zoom, margin=0),
            pn.Row(self.my_data, pn.pane.HTML("<span style='font-size:12px;color:#5b5e64'>Colour vision</span>", margin=(10, 6, 0, 0)), self.vision, margin=0),
            self.vision_note, self.caption, self.preview_flex,
            sizing_mode="stretch_width", margin=0,
        )  # fmt: skip

        self.body = pn.Row(left, middle, right, sizing_mode="stretch_width", margin=0, css_classes=["kabal-figures-body"])
        self._root = pn.Column(
            self.header, self.notice, self.no_project, self.body,
            sizing_mode="stretch_width", css_classes=["kabal-figures-view"], styles={"min-width": "0"}, margin=0,
        )  # fmt: skip
        self.body.visible = False

    @staticmethod
    def _new_pane(w: int, h: int) -> pn.pane.Plotly:
        """A static (no toolbar) Plotly pane of a fixed size. The pane takes the size of its container when it is first drawn and does
        not follow a later change of ``width`` / ``height``, so a preview of another size gets a new pane."""
        return pn.pane.Plotly(
            None, config={"staticPlot": True, "displayModeBar": False}, margin=0, sizing_mode="fixed", width=w, height=h,
            css_classes=["kabal-figures-sample"],
        )  # fmt: skip

    @staticmethod
    def _button(label: str, callback: Any, width: int = 80, button_type: str = "default") -> pn.widgets.Button:
        btn = pn.widgets.Button(name=label, button_type=button_type, width=width, margin=(0, 6, 6, 0))
        btn.on_click(lambda _e: callback())
        return btn

    def _bind(self, spec: _Field) -> Any:
        widget = _make_widget(spec)
        widget.param.watch(lambda e, s=spec: self._apply_edit(s.group, s.name, e.new, s.label), "value")
        self._fields.append((spec, widget))
        return widget

    def _grid(self, specs: Sequence[_Field]) -> pn.GridBox:
        return pn.GridBox(*[self._bind(s) for s in specs], ncols=2, margin=0)

    def _build_palette_tab(self) -> None:
        self.palette_strip = pn.pane.HTML("", width=320, margin=0)
        self.picker_row = pn.FlexBox(flex_wrap="wrap", margin=(4, 0, 4, 0), width=320, sizing_mode="fixed")
        self.add_color_btn = self._button("+ colour", self._on_add_color, width=90)
        self.remove_color_btn = self._button("− colour", self._on_remove_color, width=90)
        self.palette_choice = pn.widgets.Select(name="Load a named palette", options=["—", *ft.NAMED_PALETTES], value="—", width=200, margin=(4, 8, 4, 0))
        self.palette_choice.param.watch(self._on_named_palette, "value")
        self.paste_input = pn.widgets.TextAreaInput(
            name="Paste a colour list", placeholder="#0072B2, #D55E00, 009E73 …", rows=2, width=320, margin=(4, 0, 0, 0)
        )
        self.paste_btn = self._button("Apply list", self._on_paste, width=100)
        self.seq_select = self._bind(_choice("palette", "sequential", "Sequential (cycles, scans)", _SEQ_LABELS))
        self.seq_range = pn.widgets.RangeSlider(name="Use this part of the ramp", start=0.0, end=1.0, step=0.05, value=(0.0, 0.9), width=300, margin=(4, 0, 4, 0))
        self.seq_range.param.watch(self._on_seq_range, "value_throttled")
        self.seq_reverse = self._bind(_Field("palette", "seq_reverse", "Reverse the ramp", "bool"))
        self.seq_strip = pn.pane.HTML("", width=320, margin=0)
        self.palette_tab = pn.Column(
            pn.pane.HTML("<b>Series colours</b> (one per experiment)", margin=(8, 0, 0, 0)), self.picker_row,
            pn.Row(self.add_color_btn, self.remove_color_btn, margin=0), self.palette_choice, self.paste_input, self.paste_btn,
            pn.pane.HTML("<b>Series preview</b>", margin=(6, 0, 0, 0)), self.palette_strip,
            self.seq_select, self.seq_range, self.seq_reverse, self.seq_strip, width=332, margin=0,
        )  # fmt: skip
        self._pickers: list[pn.widgets.ColorPicker] = []

    def _build_text_tab(self) -> None:
        families, source = installed_fonts.installed_families()
        self._families = families
        self.font_select = pn.widgets.Select(name="Font", options=list(families), value=families[0], width=320, margin=(4, 0, 4, 0), css_classes=["kabal-figures-font"])
        self.font_select.param.watch(self._on_font_select, "value")
        self.font_custom = pn.widgets.TextInput(name="Or type a font name", placeholder="Font family", width=320, margin=(4, 0, 4, 0))
        self.font_custom.param.watch(self._on_font_custom, "value")
        self.fallback_input = pn.widgets.TextInput(name="Fallback fonts", width=320, margin=(4, 0, 4, 0))
        self.fallback_input.param.watch(lambda e: self._apply_edit("font", "fallback", e.new, "Fallback fonts"), "value")
        self.font_note = pn.pane.HTML("", width=320, margin=0)
        self.font_source = pn.pane.HTML(f"<div style='font-size:12px;color:#5b5e64'>{html.escape(source)}</div>", width=320, margin=0)
        self.text_tab = pn.Column(
            self.font_select, self.font_custom, self.fallback_input, self.font_note, self.font_source,
            pn.pane.HTML("<b>Text sizes</b> (real sizes at the figure width)", margin=(8, 0, 0, 0)), self._grid(_SIZE_FIELDS),
            width=332, margin=0,
        )  # fmt: skip

    def _build_lines_tab(self) -> None:
        self.lines_tab = pn.Column(
            pn.pane.HTML("<b>Data lines and markers</b>", margin=(8, 0, 0, 0)), self._grid(_LINE_FIELDS),
            pn.pane.HTML("<b>Frame and ticks</b>", margin=(8, 0, 0, 0)), self._grid(_FRAME_FIELDS),
            pn.pane.HTML("<b>Grid</b>", margin=(8, 0, 0, 0)), self._grid(_GRID_FIELDS), width=332, margin=0,
        )  # fmt: skip

    def _build_size_tab(self) -> None:
        self.size_select = pn.widgets.Select(name="Figure size", options=_SIZE_OPTIONS, value="Single column", width=320, margin=(4, 0, 4, 0), css_classes=["kabal-figures-size"])
        self.size_select.param.watch(self._on_size_choice, "value")
        self.readout = pn.pane.HTML("", width=320, margin=(0, 0, 4, 0))
        self.size_tab = pn.Column(
            pn.pane.HTML("<b>Legend</b>", margin=(8, 0, 0, 0)), self._grid(_LEGEND_FIELDS),
            pn.pane.HTML("<b>Export size</b>", margin=(8, 0, 0, 0)), self.size_select, self._grid(_FIGURE_FIELDS), self.readout,
            width=332, margin=0,
        )  # fmt: skip

    # ---------------------------------------------------------------------------------------------------------- public

    def panel(self) -> pn.Column:
        return self._root

    def set_catalog(self, catalog: CatalogManager | None) -> None:
        """Attach the project's catalog (None when no project is open)."""
        self.catalog = catalog
        self.store = FigureTemplateStore(catalog) if catalog else None
        self.templates = []
        self.current = None
        self._delete_armed = False
        self._my_figures = None  # another project: its own plots

    def refresh(self) -> None:
        """Re-read the templates of the project and redraw the list, the editor and the preview."""
        if self.store is None:
            self.body.visible = False
            self.no_project.visible = True
            self._clear_notice()
            return
        self.no_project.visible = False
        self.body.visible = True
        keep = self._show_next or (self.current.id if self.current else None)
        self._show_next = None
        self._reload_list(select=keep or self.store.default_id())
        if self.store.problems:
            self._notice("Some stored templates had problems: " + "; ".join(self.store.problems[:3]), "warn")
        else:
            self._clear_notice()

    def show_template(self, template_id: str) -> None:
        """Select ``template_id`` the next time the editor is shown (the Style panel's "Edit templates…")."""
        self._show_next = template_id

    def _style_changed(self) -> None:
        if self.on_style_changed is not None:
            try:
                self.on_style_changed()
            except Exception:
                logger.exception("The app could not restyle its plots")

    # ---------------------------------------------------------------------------------------------------------- notices

    def _notice(self, text: str, kind: str = "info") -> None:
        bg, fg = _NOTICE_COLORS.get(kind, _NOTICE_COLORS["info"])
        self.notice.object = (
            f"<div role='status' class='kabal-figures-notice' style='background:{bg};color:{fg};border-left:4px solid {fg};padding:6px 10px;"
            f"border-radius:4px;font-size:13px'>{html.escape(text)}</div>"
        )
        if kind == "error":
            logger.warning("Figures: %s", text)

    def _clear_notice(self) -> None:
        self.notice.object = ""

    # ---------------------------------------------------------------------------------------------------------- the list

    def _reload_list(self, select: str | None = None) -> None:
        assert self.store is not None
        self.templates = self.store.all_templates()
        default_id = self.store.default_id()

        def label(t: FigureTemplate) -> str:
            # a list box cannot show group headings, so the kind is part of the label: built-ins end with "· built in"
            text = f"{t.name}  · built in" if t.is_builtin else t.name
            return f"★ {text}" if t.id == default_id else text

        options = {label(t): t.id for t in self.templates}  # built-ins first, then the project's own, oldest first
        ids = {t.id for t in self.templates}
        target = select if select in ids else ft.DEFAULT_TEMPLATE_ID
        self._loading = True
        try:
            self.list_select.options = options
            self.list_select.value = target
        finally:
            self._loading = False
        self._select(target)

    def _select(self, template_id: str) -> None:
        self.current = next((t for t in self.templates if t.id == template_id), None)
        self._delete_armed = False
        self._sync_buttons()
        if self.current is not None:
            self._load_editor(self.current)
            self._render_preview()

    def _on_select(self, event: Any) -> None:
        if self._loading or self.store is None:
            return
        self._select(str(event.new))

    def _sync_buttons(self) -> None:
        tpl = self.current
        builtin = tpl is None or tpl.is_builtin
        self.delete_btn.disabled = builtin
        self.delete_btn.name = "Confirm delete" if self._delete_armed else "Delete"
        self.delete_btn.button_type = "danger" if self._delete_armed else "default"
        self.dup_btn.disabled = tpl is None
        if tpl is not None:
            self.export_btn.filename = f"{_slug(tpl.name)}.kabal-template.json"

    # --------------------------------------------------------------------------------------------- list actions

    def _guarded(self, action: Any) -> None:
        if self.store is None:
            return
        try:
            action(self.store)
            self._style_changed()
        except TemplateError as exc:
            self._notice(str(exc), "error")
        except Exception as exc:
            logger.exception("Figure template action failed")
            self._notice(f"The action failed: {exc}", "error")

    def _on_new(self) -> None:
        def run(store: FigureTemplateStore) -> None:
            tpl = store.create("New template")
            self._reload_list(select=tpl.id)
            self._notice(f"Created '{tpl.name}' from Kabal (screen). Edit it on the right; changes are saved at once.", "ok")

        self._guarded(run)

    def _on_duplicate(self) -> None:
        def run(store: FigureTemplateStore) -> None:
            if self.current is None:
                return
            tpl = store.duplicate(self.current.id)
            self._reload_list(select=tpl.id)
            self._notice(f"Created '{tpl.name}', an editable copy.", "ok")

        self._guarded(run)

    def _on_delete(self) -> None:
        def run(store: FigureTemplateStore) -> None:
            tpl = self.current
            if tpl is None or tpl.is_builtin:
                return
            if not self._delete_armed:
                self._delete_armed = True
                self._sync_buttons()
                self._notice(f"Press Confirm delete to remove '{tpl.name}' from this project.", "warn")
                return
            was_default = store.default_id() == tpl.id
            store.delete(tpl.id)
            self.current = None
            self._reload_list(select=ft.DEFAULT_TEMPLATE_ID)
            self._notice(f"Deleted '{tpl.name}'." + (" The project default is Kabal (screen) again." if was_default else ""), "ok")

        self._guarded(run)

    def _on_default(self) -> None:
        def run(store: FigureTemplateStore) -> None:
            if self.current is None:
                return
            store.set_default(self.current.id)
            keep = self.current.id
            self._reload_list(select=keep)
            self._notice(f"'{self.current.name if self.current else ''}' is now the project default.", "ok")

        self._guarded(run)

    def _on_rename(self, event: Any) -> None:
        if self._loading or self.store is None or self.current is None or self.current.is_builtin:
            return
        new_name = str(event.new or "").strip()
        if new_name == self.current.name:
            return

        def run(store: FigureTemplateStore) -> None:
            assert self.current is not None
            try:
                saved = store.rename(self.current.id, new_name)
            except TemplateError:
                self._loading = True
                try:
                    self.name_input.value = self.current.name
                finally:
                    self._loading = False
                raise
            self._reload_list(select=saved.id)
            self._notice(f"Renamed to '{saved.name}'.", "ok")

        self._guarded(run)

    def _export_selected(self) -> io.BytesIO:
        try:
            if self.store is None or self.current is None:
                raise TemplateError("Select a template first.")
            return io.BytesIO(self.store.export_text([self.current.id]).encode("utf-8"))
        except TemplateError as exc:
            self._notice(str(exc), "error")
            return io.BytesIO(b"")

    def _export_all(self) -> io.BytesIO:
        try:
            if self.store is None:
                raise TemplateError("Open a project first.")
            ids = [t.id for t in self.store.project_templates()]
            if not ids:
                raise TemplateError("The project has no templates of its own to export. Duplicate or create one first.")
            return io.BytesIO(self.store.export_text(ids).encode("utf-8"))
        except TemplateError as exc:
            self._notice(str(exc), "error")
            return io.BytesIO(b"")

    def _on_import(self, event: Any) -> None:
        data = event.new
        if not data:
            return

        def run(store: FigureTemplateStore) -> None:
            try:
                text = bytes(data).decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise TemplateError(f"The file is not UTF-8 text ({exc}).") from exc
            result = store.import_text(text)
            self._reload_list(select=result.added[0].id)
            names = ", ".join(f"'{t.name}'" for t in result.added)
            extra = f" {len(result.warnings)} note(s): " + "; ".join(result.warnings[:3]) if result.warnings else ""
            self._notice(f"Imported {len(result.added)} template(s): {names}.{extra}", "warn" if result.warnings else "ok")

        self._guarded(run)

    # ------------------------------------------------------------------------------------------------------- editing

    def _apply_edit(self, group: str, name: str, value: Any, label: str) -> None:
        """A widget changed: validate, save the template and redraw the preview; refuse and restore the editor when invalid."""
        if self._loading or self.store is None or self.current is None or self.current.is_builtin or value is None:
            return
        norm, problem = ft.check_value(group, name, value)
        if problem:
            self._notice(f"{label}: {problem}. The value was not changed.", "error")
            self._load_editor(self.current)
            return
        cur_group = getattr(self.current, group)
        if getattr(cur_group, name) == norm:
            return
        self._save(replace(self.current, **{group: replace(cur_group, **{name: norm})}))

    def _save(self, new: FigureTemplate) -> None:
        assert self.store is not None
        try:
            saved = self.store.save(new)
        except TemplateError as exc:
            self._notice(str(exc), "error")
            if self.current is not None:
                self._load_editor(self.current)
            return
        self.current = saved
        self.templates = [saved if t.id == saved.id else t for t in self.templates]
        self._clear_notice()
        self._style_changed()
        self._update_derived(saved)
        self._render_preview()

    # --- palette handlers

    def _set_palette(self, colours: Sequence[str]) -> None:
        self._apply_edit("palette", "categorical", list(colours), "Series colours")
        if self.current is not None:
            self._load_editor(self.current)

    def _on_add_color(self) -> None:
        if self.current is None or self.current.is_builtin:
            return
        self._set_palette([*self.current.palette.categorical, "#808080"])

    def _on_remove_color(self) -> None:
        if self.current is None or self.current.is_builtin or len(self.current.palette.categorical) <= 1:
            return
        self._set_palette(self.current.palette.categorical[:-1])

    def _on_named_palette(self, event: Any) -> None:
        if self._loading or self.current is None or self.current.is_builtin or event.new == "—":
            return
        colours = ft.NAMED_PALETTES[str(event.new)]
        self._set_palette(colours)

    def _on_paste(self) -> None:
        if self.current is None or self.current.is_builtin:
            return
        good, bad = ft.parse_color_list(self.paste_input.value or "")
        if bad:
            self._notice("Not a colour: " + ", ".join(bad[:5]) + ". The list was not applied.", "error")
            return
        if not good:
            self._notice("Paste at least one colour, for example #0072B2, #D55E00.", "error")
            return
        self._set_palette(good)
        self.paste_input.value = ""

    def _on_picker(self, _event: Any) -> None:
        if self._loading or self.current is None or self.current.is_builtin:
            return
        self._apply_edit("palette", "categorical", [p.value for p in self._pickers], "Series colours")
        if self.current is not None:
            self._update_derived(self.current)

    def _on_seq_range(self, event: Any) -> None:
        if self._loading or self.current is None or self.current.is_builtin:
            return
        lo, hi = (float(x) for x in event.new)
        if lo >= hi:
            self._notice("The part of the ramp needs a start below its end. The range was not changed.", "error")
            self._load_editor(self.current)
            return
        self._apply_edit("palette", "seq_lo", lo, "Ramp start")
        if self.current is not None and not self._loading:
            self._apply_edit("palette", "seq_hi", hi, "Ramp end")

    # --- font handlers

    def _on_font_select(self, event: Any) -> None:
        self._apply_edit("font", "family", event.new, "Font")

    def _on_font_custom(self, event: Any) -> None:
        text = str(event.new or "").strip()
        if not text or self._loading:
            return
        self._apply_edit("font", "family", text, "Font")
        if self.current is not None:
            self._load_editor(self.current)

    # --- size handler

    def _on_size_choice(self, event: Any) -> None:
        if self._loading or self.current is None or self.current.is_builtin or event.new == "Custom":
            return
        for label, w, a in ft.SIZE_CHOICES:
            if label == event.new:
                new_fig = replace(self.current.figure, width_cm=w, aspect=a)
                self._save(replace(self.current, figure=new_fig))
                self._load_editor(self.current)
                return

    # --------------------------------------------------------------------------------------------------- loading the editor

    def _load_editor(self, tpl: FigureTemplate) -> None:
        """Show ``tpl`` in the editor widgets (all read-only for a built-in)."""
        ro = tpl.is_builtin
        self._loading = True
        try:
            self.name_input.value = tpl.name
            self.name_input.disabled = ro
            for spec, widget in self._fields:
                widget.value = getattr(getattr(tpl, spec.group), spec.name)
                widget.disabled = ro
            families = list(self._families)
            if tpl.font.family not in families:
                families.insert(0, tpl.font.family)
            self.font_select.options = families
            self.font_select.value = tpl.font.family
            self.font_select.disabled = ro
            self.font_custom.value = ""
            self.font_custom.disabled = ro
            self.fallback_input.value = tpl.font.fallback
            self.fallback_input.disabled = ro
            self._rebuild_pickers(tpl, ro)
            self.seq_range.value = (tpl.palette.seq_lo, tpl.palette.seq_hi)
            self.seq_range.disabled = ro
            self.palette_choice.value = "—"
            self.palette_choice.disabled = ro
            self.paste_input.disabled = ro
            for b in (self.paste_btn, self.add_color_btn, self.remove_color_btn):
                b.disabled = ro
            self.size_select.value = tpl.size_label
            self.size_select.disabled = ro
        finally:
            self._loading = False
        self._update_derived(tpl)

    def _rebuild_pickers(self, tpl: FigureTemplate, read_only: bool) -> None:
        self._pickers = []
        for i, colour in enumerate(tpl.palette.categorical):
            p = pn.widgets.ColorPicker(name="", value=colour, width=44, margin=(2, 4, 2, 0), disabled=read_only, css_classes=["kabal-figures-swatch"])
            p.description = f"Series {i + 1}"
            p.param.watch(self._on_picker, "value")
            self._pickers.append(p)
        self.picker_row.objects = list(self._pickers)

    def _update_derived(self, tpl: FigureTemplate) -> None:
        """The parts of the editor computed from the template: state line, palette strips, font note, size readout."""
        if tpl.is_builtin:
            self.state_pane.object = "<div style='font-size:12px;color:#5b5e64'><b>Built-in template, read-only.</b> Duplicate it to make an editable copy.</div>"
        else:
            self.state_pane.object = "<div style='font-size:12px;color:#5b5e64'>Project template. Changes are saved at once.</div>"
        if self.store is not None and self.store.default_id() == tpl.id:
            self.state_pane.object += "<div style='font-size:12px;color:#1f3a5f;margin-top:2px'>★ Project default</div>"
        self.palette_strip.object = _swatches_html(tpl.palette.categorical)
        ramp = ", ".join(sequential_color(tpl, i / 10) for i in range(11))
        self.seq_strip.object = f"<div title='sequential ramp' style='height:14px;border:1px solid #888;background:linear-gradient(to right, {ramp})'></div>"
        if tpl.font.family not in self._families:
            self.font_note.object = (
                f"<div style='font-size:12px;color:#9a3412'>{html.escape(tpl.font.family)} is not installed on this PC; "
                "figures here fall back to the next font in the list.</div>"
            )
        else:
            self.font_note.object = ""
        if self.size_select.value != tpl.size_label:  # the width or shape was typed: the named size becomes "Custom" (or matches another)
            was_loading, self._loading = self._loading, True
            try:
                self.size_select.value = tpl.size_label
            finally:
                self._loading = was_loading
        w_cm = tpl.figure.width_cm
        h_cm = ft.height_cm(w_cm, tpl.figure.aspect)
        px_w = ft.export_pixels(w_cm, tpl.export.dpi)
        px_h = ft.export_pixels(h_cm, tpl.export.dpi)
        mp = px_w * px_h / 1e6
        warn = ""
        if mp > ft.PNG_WARN_MEGAPIXELS:
            suggestion = f" Use {ft.PNG_SUGGESTED_DPI} dpi." if tpl.export.dpi > ft.PNG_SUGGESTED_DPI else ""
            warn = (
                f"<div class='kabal-figures-size-warning' style='font-size:12px;color:#9a3412;margin-top:2px'>"
                f"A PNG export would be {mp:.0f} megapixels (over {ft.PNG_WARN_MEGAPIXELS:.0f}): slow and very large.{suggestion}</div>"
            )
        self.readout.object = (
            f"<div class='kabal-figures-readout' style='font-size:13px'>{w_cm:.2f} × {h_cm:.2f} cm · {px_w} × {px_h} px at {tpl.export.dpi} dpi</div>{warn}"
        )

    # ---------------------------------------------------------------------------------------------------------- preview

    def _render_preview(self) -> None:
        tpl = self.current
        if tpl is None:
            return
        base_w = ft.cm_to_px(tpl.figure.width_cm)
        fit_px = FIT_WIDE_PX if base_w > WIDE_FIGURE_PX else FIT_WIDTH_PX
        scale = 1.0 if self.zoom.value == "real" else fit_px / base_w
        w, h = figure_size_px(tpl, scale)
        mine = self._my_figures if self.my_data.value else None
        used: list[str] = []
        kept: list[str] = []
        for i, (key, title, builder) in enumerate(figure_samples.SAMPLES):
            try:
                if mine is not None and key in mine:
                    fig = style_app_figure(mine[key].figure, tpl, scale, mine[key].look)
                    used.append(mine[key].source)
                else:
                    fig = apply_template(builder(), tpl, scale)
                    if mine is not None:
                        kept.append(title)
                simulate_colour_vision(fig, self.vision.value)
            except Exception as exc:
                logger.exception("Preview of a sample plot failed")
                self._notice(f"The preview could not be drawn: {exc}", "error")
                return
            head, pane = self.cards[i]
            if (pane.width, pane.height) != (w, h):
                pane = self._new_pane(w, h)
                self.cards[i] = (head, pane)
                self._card_cols[i].objects = [head, pane]
            pane.object = fig
        sources = ""
        if mine is not None:
            sources = "<br>Your data: " + (html.escape("; ".join(used)) if used else "none found")
            if kept:
                sources += " · synthetic sample kept for: " + html.escape(", ".join(kept)) + " (no such plot in this project)"
        self.caption.object = (
            f"<div class='kabal-figures-caption' style='font-size:12px;color:#5b5e64'>{html.escape(tpl.name)} · "
            f"{tpl.figure.width_cm:.2f} cm wide, {tpl.figure.aspect} · shown at {scale * 100:.0f} % of real size{sources}</div>"
        )
        self._update_vision_note(tpl)

    def _my_data_toggled(self) -> None:
        if self.my_data.value and self._my_figures is None:
            try:
                self._my_figures = figure_my_data.my_figures(self.catalog)
            except Exception as exc:
                logger.exception("Use my data failed")
                self._notice(f"Your plots could not be read: {exc}", "error")
                self._my_figures = {}
        self._render_preview()

    def _update_vision_note(self, tpl: FigureTemplate) -> None:
        """Under a simulation: which series colours of the template look alike (ΔE below the threshold), or that they stay distinct."""
        mode = self.vision.value
        if mode == "none":
            self.vision_note.object = ""
            return
        pairs = cv.similar_pairs(tpl.palette.categorical, mode)
        label = html.escape(cv.MODES[mode])
        if not pairs:
            text = f"{label}: the {len(tpl.palette.categorical)} series colours stay distinct (ΔE ≥ {cv.SIMILAR_DELTA_E:.0f})."
            colour = "#166534"
        else:
            shown = ", ".join(f"{i + 1} and {j + 1} (ΔE {d:.0f})" for i, j, d in pairs[:4])
            more = f" and {len(pairs) - 4} more" if len(pairs) > 4 else ""
            text = f"{label}: series colours {shown}{more} look alike."
            colour = "#92400e"
        self.vision_note.object = f"<div class='kabal-figures-vision-text' style='font-size:12px;color:{colour}'>{text}</div>"
