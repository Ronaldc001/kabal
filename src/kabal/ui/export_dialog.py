"""The Export dialog of a plot (Phase 8d, step F3) and the ⤓ button every plot card and dashboard panel shows next to its ☆.

The dialog exports the plot shown in the card's pane: SVG, PDF, PNG and TIFF files (with the dpi tag), "Copy as picture (PNG)" (the
browser's clipboard), the source-data CSV (wide by default, long as an option) and the recipe alone (``.kabal.json``). It uses the
active style template (the one the app's plots are drawn with now, chosen in the Style panel) and a size preset; both can be changed in
the dialog. Files are downloads of the browser (like the template ``.json`` export of the Figures view).

2026-11-19: the files are rendered on the server by kaleido with Chrome → Edge → another Chromium (``ui/export_browser``). Without one
(e.g. GitHub Codespaces before the browser is installed) PNG and SVG are made in the user's browser (``Plotly.toImage`` at the template
size and dpi) and downloaded directly; TIFF and PDF need the server path. The dialog says which path each file took.
"""

from __future__ import annotations

import base64
import html
import io
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import panel as pn
import plotly.graph_objects as go

from kabal.core import figure_recipe as fr
from kabal.core import figure_template as ft
from kabal.core.figure_template import FigureTemplate
from kabal.ui import export_browser as eb
from kabal.ui import plot_export as pe
from kabal.ui.app_style import StyledPlotly
from kabal.ui.figure_style import figure_size_px

logger = logging.getLogger(__name__)

EXPORT_LABEL = "⤓"
EXPORT_CSS = """
.bk-btn { font-size: 15px !important; padding: 2px 9px !important; min-height: 28px !important; color: #1f3a5f !important; }
"""

#: the script of "Copy as picture". The browser allows a clipboard write only during the click, so the write starts at once with a
#: *promise* of the PNG: the click asks Python for the picture (a token in a hidden input), Python renders it and answers in a hidden text
#: area (``token|base64``), the promise resolves with it. The outcome goes back to Python through a third hidden input.
_COPY_JS = """
const token = String(Date.now());
const picture = new Promise((resolve, reject) => {
  const t0 = Date.now();
  const poll = () => {
    const v = src.value || "";
    if (v.startsWith(token + "|")) {
      const bin = atob(v.slice(token.length + 1));
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) { bytes[i] = bin.charCodeAt(i); }
      resolve(new Blob([bytes], {type: "image/png"}));
    } else if (v.startsWith(token + "!")) {
      reject(new Error(v.slice(token.length + 1)));
    } else if (Date.now() - t0 > 30000) {
      reject(new Error("the picture took too long to render"));
    } else {
      setTimeout(poll, 100);
    }
  };
  poll();
});
req.value = token;
try {
  navigator.clipboard.write([new ClipboardItem({"image/png": picture})])
    .then(() => { result.value = "ok|" + Date.now(); })
    .catch((e) => { result.value = "error:" + String(e && e.message || e) + "|" + Date.now(); });
} catch (e) {
  result.value = "error:" + String(e && e.message || e) + "|" + Date.now();
}
"""


FILES_SERVER = "Files (the recipe is embedded in each)"
FILES_BROWSER = "Files (made in your browser: no recipe or dpi tag embedded)"
#: the formats the user's browser can make (Plotly.toImage) when there is no browser on the server; the others need the server
BROWSER_FORMATS = ("png", "svg")
SERVER_ONLY_FORMATS = ("pdf", "tiff")
NO_SERVER_BROWSER = (
    "No Chrome, Edge or Chromium on the machine Kabal runs on: PNG and SVG are made by your browser at the template's size and dpi; "
    "TIFF, PDF and Copy as picture need a browser there (GitHub Codespaces: rebuild the container, see .devcontainer)."
)


@dataclass
class ExportRequest:
    """What a ⤓ button hands the app: the plot's pane, how to capture its spec (for the recipe; optional) and a title."""

    pane: Callable[[], StyledPlotly | None]
    factory: Callable[[bool], Any] | None = None
    title: str = ""


def safe_filename(text: str) -> str:
    name = re.sub(r"[^\w\-.]+", "_", text, flags=re.UNICODE)
    return re.sub(r"_+", "_", name).strip("._")[:80] or "kabal_plot"


class ExportButton:
    """⤓ next to a plot's ☆: opens the Export dialog for that plot (``hooks()`` is read at click time; its ``export`` does the opening)."""

    def __init__(self, pane: Callable[[], StyledPlotly | None], hooks: Callable[[], Any], factory: Callable[[bool], Any] | None = None, title: str | Callable[[], str] = "") -> None:
        self._pane = pane
        self._hooks = hooks
        self._factory = factory
        self._title = title
        self.widget = pn.widgets.Button(
            name=EXPORT_LABEL, button_type="default", description="Export: SVG, PDF, PNG, TIFF, copy as picture, source data",
            css_classes=["kabal-export-btn"], stylesheets=[EXPORT_CSS], align="center", margin=0,
        )  # fmt: skip
        self.widget.on_click(lambda _e: self.click())

    def click(self) -> None:
        hooks = self._hooks()
        fn = getattr(hooks, "export", None) if hooks is not None else None
        if fn is None:
            return
        title = self._title() if callable(self._title) else self._title
        fn(ExportRequest(self._pane, self._factory, title))


class ExportDialog:
    """The dialog body (shown in the app's action modal)."""

    def __init__(self, template_choices: Callable[[], dict[str, FigureTemplate]], active_template: Callable[[], FigureTemplate], on_close: Callable[[], None]) -> None:
        self._choices = template_choices
        self._active = active_template
        self._on_close = on_close
        self._request: ExportRequest | None = None
        self._fig: go.Figure | None = None
        self._look: Any = None
        self._spec: Any = None
        self._title = ""
        self._templates: dict[str, FigureTemplate] = {}
        self._build()

    # ------------------------------------------------------------------------------------------------------ build

    def _build(self) -> None:
        self.heading = pn.pane.HTML("<h3 style='margin:0;'>Export plot</h3>", margin=0)
        self.what = pn.pane.HTML("", margin=(0, 0, 6, 0), css_classes=["kabal-export-what"])
        self.template_select = pn.widgets.Select(name="Style template", options=[], width=300, margin=(0, 0, 4, 0), css_classes=["kabal-export-template"])
        self.size_select = pn.widgets.Select(
            name="Size", options=[pe.TEMPLATE_SIZE, *(label for label, _w, _a in ft.SIZE_CHOICES)], value=pe.TEMPLATE_SIZE, width=190,
            margin=(0, 8, 4, 0), css_classes=["kabal-export-size"],
        )  # fmt: skip
        self.dpi_select = pn.widgets.Select(name="PNG / TIFF dpi", options=[str(d) for d in ft.DPI_CHOICES], value="600", width=100, margin=(0, 0, 4, 0), css_classes=["kabal-export-dpi"])
        self.size_note = pn.pane.HTML("", margin=(0, 0, 6, 0), css_classes=["kabal-export-size-note"])
        for w in (self.template_select, self.size_select, self.dpi_select):
            w.param.watch(lambda _e: self._options_changed(), "value")

        self.downloads: dict[str, pn.widgets.FileDownload] = {}
        for fmt in pe.FORMATS:
            self.downloads[fmt] = pn.widgets.FileDownload(
                callback=lambda f=fmt: self._file(f), filename=f"plot.{fmt}", label=fmt.upper(), button_type="primary", width=78,
                margin=(0, 6, 6, 0), css_classes=[f"kabal-export-{fmt}"],
            )  # fmt: skip
        # the browser-side path (no browser on the server): PNG / SVG made by Plotly.toImage in the user's browser
        self._bx_req = pn.widgets.TextInput(value="", visible=False, css_classes=["kabal-export-bx-req"])
        self._bx_src = pn.widgets.TextAreaInput(value="", visible=False, css_classes=["kabal-export-bx-src"])
        self._bx_result = pn.widgets.TextInput(value="", visible=False, css_classes=["kabal-export-bx-result"])
        self.browser_buttons: dict[str, pn.widgets.Button] = {}
        for fmt in BROWSER_FORMATS:
            btn = pn.widgets.Button(
                name=fmt.upper(), button_type="primary", width=78, margin=(0, 6, 6, 0), visible=False,
                css_classes=[f"kabal-export-browser-{fmt}"],
            )  # fmt: skip
            btn.js_on_click(
                args={"req": self._bx_req, "src": self._bx_src, "result": self._bx_result}, code=f"const fmt = '{fmt}';\n" + eb.BROWSER_EXPORT_JS,
            )
            self.browser_buttons[fmt] = btn
        self._bx_req.param.watch(lambda e: self.answer_browser_export(str(e.new or "")), "value")
        self._bx_result.param.watch(self._browser_exported, "value")
        self.path_note = pn.pane.HTML("", margin=(0, 0, 4, 0), sizing_mode="stretch_width", css_classes=["kabal-export-path"])
        self._server: eb.ServerBrowser | None = None
        self.copy_btn = pn.widgets.Button(name="Copy as picture (PNG)", width=200, margin=(0, 6, 6, 0), css_classes=["kabal-export-copy"])
        self._copy_req = pn.widgets.TextInput(value="", visible=False, css_classes=["kabal-export-copy-req"])
        self._copy_src = pn.widgets.TextAreaInput(value="", visible=False, css_classes=["kabal-export-copy-src"])
        self._copy_result = pn.widgets.TextInput(value="", visible=False, css_classes=["kabal-export-copy-result"])
        self.copy_btn.js_on_click(args={"req": self._copy_req, "src": self._copy_src, "result": self._copy_result}, code=_COPY_JS)
        self._copy_req.param.watch(lambda e: self.answer_copy(str(e.new or "")), "value")
        self._copy_result.param.watch(self._copied, "value")
        self.copy_note = pn.pane.HTML("", margin=(0, 0, 6, 0), css_classes=["kabal-export-copy-note"])

        self.csv_layout = pn.widgets.RadioButtonGroup(
            name="CSV layout", options={"Wide (x, y per curve)": "wide", "Long (one row per point)": "long"}, value="wide",
            button_type="default", margin=(0, 6, 6, 0), css_classes=["kabal-export-csv-layout"],
        )  # fmt: skip
        self.csv_btn = pn.widgets.FileDownload(
            callback=self._csv, filename="plot_data.csv", label="Source data (CSV)", button_type="default", width=170, margin=(0, 6, 6, 0),
            css_classes=["kabal-export-csv"],
        )  # fmt: skip
        self.recipe_btn = pn.widgets.FileDownload(
            callback=self._recipe, filename="plot.kabal.json", label="Recipe (.kabal.json)", button_type="default", width=170, margin=(0, 6, 6, 0),
            css_classes=["kabal-export-recipe"],
        )  # fmt: skip
        self.status = pn.pane.HTML("", margin=(4, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-export-status"])
        self.close_btn = pn.widgets.Button(name="Close", width=90, css_classes=["kabal-export-close"])
        self.close_btn.on_click(lambda _e: self._on_close())

        def label(text: str) -> pn.pane.HTML:
            return pn.pane.HTML(f"<div style='font-size:12px;font-weight:600;color:#334155;margin-top:6px'>{text}</div>", margin=0)

        self.files_label = label(FILES_SERVER)
        self.content = pn.Column(
            self.heading, self.what, self.template_select, pn.Row(self.size_select, self.dpi_select, margin=0), self.size_note,
            self.files_label, pn.Row(*self.downloads.values(), *self.browser_buttons.values(), margin=0),
            self.path_note,
            label("Clipboard"), pn.Row(self.copy_btn, margin=0), self.copy_note,
            label("Data"), self.csv_layout, pn.Row(self.csv_btn, self.recipe_btn, margin=0),
            self.status, pn.Row(self.close_btn, margin=(8, 0, 0, 0), styles={"justify-content": "flex-end"}),
            self._copy_req, self._copy_src, self._copy_result, self._bx_req, self._bx_src, self._bx_result,
            css_classes=["kabal-export-dialog"], styles={"min-width": "420px", "max-width": "460px", "padding": "18px 24px 22px 24px", "gap": "2px"},
            margin=0,
        )  # fmt: skip

    # ------------------------------------------------------------------------------------------------------ open

    def open_for(self, request: ExportRequest) -> pn.Column:
        """Prepare the dialog for the plot of ``request`` and return its content."""
        self._request = request
        pane = request.pane()
        obj = pane.object if pane is not None else None
        self._fig = obj if isinstance(obj, go.Figure) else (go.Figure(obj) if obj is not None else None)
        self._look = pane.look() if pane is not None else None
        self._spec = None
        if request.factory is not None:
            try:
                self._spec = request.factory(False)
            except Exception as exc:  # noqa: BLE001  (the spec is only the recipe: an export works without it; logged)
                logger.info("Export: no recipe spec for this plot (%s)", exc)
        self._title = request.title or (pane.style_label if pane is not None else "") or "plot"
        self._templates = self._choices()
        active = self._active()
        labels = list(self._templates)
        self.template_select.options = labels
        current = next((lbl for lbl, t in self._templates.items() if t.id == active.id), labels[0] if labels else None)
        if current is not None:
            self._templates[current] = active if self._templates[current].id == active.id else self._templates[current]
        self.template_select.value = current
        self.dpi_select.value = str(active.export.dpi) if active.export.dpi in ft.DPI_CHOICES else "600"
        self.size_select.value = pe.TEMPLATE_SIZE
        self.status.object = ""
        self.copy_note.object = ""
        if self._fig is None:
            self.what.object = "<div style='font-size:13px;color:#b91c1c'>This plot has nothing drawn yet.</div>"
        else:
            spec_line = "" if self._spec is not None else "<br><span style='color:#92400e'>Its recipe cannot be captured; the files hold the template only.</span>"
            self.what.object = f"<div style='font-size:13px;color:#475569'>Exporting <b>{html.escape(self._title)}</b>{spec_line}</div>"
        for w in (*self.downloads.values(), self.csv_btn, self.recipe_btn, self.copy_btn, *self.browser_buttons.values()):
            w.disabled = self._fig is None
        self._set_path(eb.server_browser())
        self._options_changed()
        return self.content

    def _set_path(self, server: eb.ServerBrowser | None) -> None:
        """Server path (kaleido with the browser found) or browser path (PNG / SVG in the user's browser; TIFF / PDF unavailable)."""
        self._server = server
        browser_side = server is None
        for fmt, w in self.downloads.items():
            w.visible = not (browser_side and fmt in BROWSER_FORMATS)
            if fmt in SERVER_ONLY_FORMATS:
                w.disabled = self._fig is None or browser_side
                w.description = NO_SERVER_BROWSER if browser_side else ""
        for btn in self.browser_buttons.values():
            btn.visible = browser_side
        self.files_label.object = self.files_label.object.replace(FILES_BROWSER if not browser_side else FILES_SERVER, FILES_BROWSER if browser_side else FILES_SERVER)
        self.copy_btn.disabled = self._fig is None or browser_side
        if browser_side:
            self.path_note.object = f"<div style='font-size:12px;color:#92400e'>{html.escape(NO_SERVER_BROWSER)}</div>"
        else:
            self.path_note.object = (
                f"<div style='font-size:12px;color:#5b5e64'>Rendered on the server by kaleido with {html.escape(server.name)}.</div>"
            )

    # ------------------------------------------------------------------------------------------------------ state

    def settings(self) -> pe.ExportSettings:
        tpl = self._templates.get(self.template_select.value) or self._active()
        return pe.ExportSettings(tpl, str(self.size_select.value), int(self.dpi_select.value), str(self.csv_layout.value))

    def _options_changed(self) -> None:
        if self._request is None:
            return
        s = self.settings()
        tpl = pe.sized_template(s)
        px = ft.export_pixels(tpl.figure.width_cm, tpl.export.dpi)
        w_css, h_css = figure_size_px(tpl, 1.0)
        h_px = int(h_css * px / w_css)  # the renderer's height: the CSS-px figure scaled to the dpi width, rounded down (as measured)
        self.size_note.object = (
            f"<div style='font-size:12px;color:#5b5e64'>{tpl.figure.width_cm:.2f} × {tpl.figure.width_cm / ft.aspect_ratio(tpl.figure.aspect):.2f} cm "
            f"({tpl.figure.aspect}) · PNG / TIFF {px} × {h_px} px at {tpl.export.dpi} dpi</div>"
        )
        stem = safe_filename(self._title)
        for fmt, w in self.downloads.items():
            w.filename = f"{stem}.{fmt}"
        self.csv_btn.filename = f"{stem}_data.csv"
        self.recipe_btn.filename = f"{stem}.kabal.json"
        target = ft.export_pixels(tpl.figure.width_cm, tpl.export.dpi)
        capped = target > pe.CLIPBOARD_MAX_PX
        self.copy_note.object = (
            f"<div style='font-size:12px;color:#5b5e64'>A PNG at {tpl.export.dpi} dpi"
            + (f", lowered to stay under {pe.CLIPBOARD_MAX_PX} px wide" if capped else "")
            + "; paste it in PowerPoint or Word.</div>"
        )

    def answer_copy(self, token: str) -> None:
        """The browser asked for the clipboard picture (``token``): render it and hand it back (``token|base64`` or ``token!error``)."""
        if not token or self._fig is None:
            return
        try:
            png, dpi = pe.clipboard_png(self._fig, self.settings(), look=self._look, spec=self._spec, title=self._title)
        except Exception as exc:
            logger.exception("Export: the clipboard picture could not be rendered")
            self._copy_src.value = f"{token}!{exc}"
            return
        self._copy_src.value = f"{token}|{base64.b64encode(png).decode('ascii')}"
        logger.info("Clipboard picture of %s: %d bytes at %d dpi", self._title, len(png), dpi)

    def _say(self, text: str, kind: str = "ok") -> None:
        colour = {"ok": "#166534", "error": "#b91c1c", "info": "#475569"}[kind]
        self.status.object = f"<div style='font-size:12px;color:{colour}'>{html.escape(text)}</div>"
        if kind == "error":
            logger.warning("Export: %s", text)

    def _copied(self, event: Any) -> None:
        value = str(event.new or "")
        if value.startswith("ok|"):
            self._say("Copied to the clipboard as a picture (PNG).")
        elif value.startswith("error:"):
            self._say(f"The picture could not be copied: {value[6:].rsplit('|', 1)[0]}", "error")

    # ------------------------------------------------------------------------------------------------------ files

    def _file(self, fmt: str) -> io.BytesIO | None:
        if self._fig is None:
            return None
        try:
            data = pe.render(self._fig, fmt, self.settings(), look=self._look, spec=self._spec, title=self._title)
        except Exception as exc:
            logger.exception("Export to %s failed", fmt)
            self._say(f"The {fmt.upper()} export failed: {exc}", "error")
            return None
        self._say(f"{fmt.upper()} written on the server by kaleido with {self._server.name if self._server else 'its browser'} ({len(data) / 1024:.0f} kB).")
        logger.info("Exported %s as %s (%d bytes)", self._title, fmt, len(data))
        return io.BytesIO(data)

    def browser_job(self, fmt: str) -> dict[str, Any]:
        """What the browser renders for a browser-side export: the export figure (styled with the template at its size), the size in
        CSS px, the scale that gives the template's dpi (1 for SVG), the file name and the pixel size it will have."""
        if fmt not in BROWSER_FORMATS or self._fig is None:
            raise ValueError(f"No browser-side export for {fmt!r}")
        s = self.settings()
        tpl = pe.sized_template(s)
        out = pe.export_figure(self._fig, s, self._look)
        w, h = figure_size_px(tpl, 1.0)
        scale = 1.0 if fmt == "svg" else ft.export_pixels(tpl.figure.width_cm, tpl.export.dpi) / w
        target = ft.export_pixels(tpl.figure.width_cm, tpl.export.dpi)
        pixels = f"{target} × {int(h * target / w)} px" if fmt == "png" else f"{tpl.figure.width_cm:.2f} cm wide"
        return {
            "figure": json.loads(out.to_json()), "format": fmt, "width": w, "height": h, "scale": scale,
            "filename": f"{safe_filename(self._title)}.{fmt}", "pixels": pixels,
        }

    def answer_browser_export(self, request: str) -> None:
        """The browser asked for an export figure (``fmt:token``): hand it the job (``token|json``) or the error (``token!text``)."""
        fmt, _, token = request.partition(":")
        if not token:
            return
        try:
            job = self.browser_job(fmt)
        except Exception as exc:
            logger.exception("Export: the %s for the browser could not be prepared", fmt)
            self._bx_src.value = f"{token}!{exc}"
            return
        self._bx_src.value = f"{token}|{json.dumps(job)}"

    def _browser_exported(self, event: Any) -> None:
        value = str(event.new or "").rsplit("|", 1)[0]
        if value.startswith("ok:"):
            _ok, fmt, pixels = value.split(":", 2)
            self._say(
                f"{fmt.upper()} made in your browser ({pixels}): no Chrome, Edge or Chromium on the server. "
                "The recipe and the dpi tag are not embedded on this path.", "info",
            )  # fmt: skip
            logger.info("Exported %s as %s in the user's browser (%s)", self._title, fmt, pixels)
        elif value.startswith("error:"):
            self._say(f"The export in your browser failed: {value[6:]}", "error")

    def _csv(self) -> io.BytesIO | None:
        if self._fig is None:
            return None
        try:
            data = pe.source_csv(self._fig, str(self.csv_layout.value), look=self._look, spec=self._spec, title=self._title)
        except Exception as exc:
            logger.exception("Source-data export failed")
            self._say(f"The source data could not be written: {exc}", "error")
            return None
        self._say(f"Source data written ({self.csv_layout.value} layout).")
        return io.BytesIO(data)

    def _recipe(self) -> io.BytesIO | None:
        recipe = pe.make_recipe(self._spec, self.settings(), self._title, "json")
        return io.BytesIO(fr.recipe_text(recipe).encode("utf-8"))
