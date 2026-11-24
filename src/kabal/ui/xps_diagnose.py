"""Step ③ "Diagnose residual" (round 1124 night; ``core/xps/diagnose.py``, design ``docs/xps_model_search_design.md`` section 1).

Advisory: the button beside the Fit quality card looks for a structured residual in the current fit and fits candidate fixes on
copies of the model. The ranked list lives in the step's side panel (never text inside a plot): what each fix does, ΔBIC, χ²/dof,
Abbe, whether the structure is gone, the "equally supported" flag, a mini residual preview (weighted residual with the ±2σ band, no
text) and **Apply**. Nothing changes until Apply; Undo (the toast, and a button that stays in the panel) puts the previous fit and
background back.
"""

from __future__ import annotations

import html
import math
from typing import TYPE_CHECKING, Any

import panel as pn

from kabal.core.xps.diagnose import EQUAL_DBIC, Diagnosis, Option
from kabal.storage.xps import XpsStoreError
from kabal.ui.busy import run_busy
from kabal.ui.xps_fit_widgets import ACCENT, CARD, GROUP_LABEL, MUTED, OUTLINE_CSS, QUIET_CSS

if TYPE_CHECKING:
    from kabal.ui.xps_fit_step import FitStep

HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64; margin:0;'>{}</div>"
BUTTON_HELP = (
    "Diagnose residual: looks for structure the noise cannot explain in the residual of the current fit (a bump, an S or a W shape), "
    "fits possible fixes on copies of the model (a component from your chemical-state library, a free FWHM, the asymmetric LA shape, "
    "a wider centre window, another background) and ranks them by ΔBIC. Nothing changes until you press Apply on one."
)
LIST_HELP = (
    f"Ranked by ΔBIC against the current fit (lower = better supported; options within ΔBIC {EQUAL_DBIC:g} of the best are equally "
    "supported by the data). χ²/dof ≈ 1 and Abbe ≈ 1 mean residuals at the noise level; ✓ = the structured residual is gone. The "
    "small plot is each option's residual in units of the noise σ, with the ±2σ band. Background options change the data, so they "
    "are not ranked by ΔBIC. Apply replaces the fit (Undo puts it back)."
)
#: the mini residual preview (px) and the |z| it shows
PREVIEW_W, PREVIEW_H, PREVIEW_Z = 150, 40, 6.0
#: the preview's colours: the ±2σ band (as the residual strip's band), the zero line, the residual
BAND_FILL, ZERO_LINE, TRACE = "#dbe4ee", "#94a3b8", "#1f3a5f"


def preview_svg(x: list[float], z: list[float]) -> str:
    """A small SVG of a weighted residual: the ±2σ band, the zero line and the residual (x reversed: high binding energy on the left,
    as the plots). No text."""
    w, h, top = PREVIEW_W, PREVIEW_H, PREVIEW_Z
    if len(x) < 2:
        return f"<svg width='{w}' height='{h}' xmlns='http://www.w3.org/2000/svg'></svg>"
    lo, hi = min(x), max(x)
    span = (hi - lo) or 1.0

    def px(v: float) -> float:
        return (hi - v) / span * (w - 2) + 1  # reversed axis

    def py(v: float) -> float:
        v = max(-top, min(top, v)) if math.isfinite(v) else 0.0
        return h / 2 - v / top * (h / 2 - 1)

    pts = " ".join(f"{px(a):.1f},{py(b):.1f}" for a, b in zip(x, z, strict=True))
    band_y, band_h = py(2.0), py(-2.0) - py(2.0)
    return (
        f"<svg width='{w}' height='{h}' viewBox='0 0 {w} {h}' xmlns='http://www.w3.org/2000/svg' style='display:block;'>"
        f"<rect x='0' y='{band_y:.1f}' width='{w}' height='{band_h:.1f}' fill='{BAND_FILL}'/>"
        f"<line x1='0' x2='{w}' y1='{h / 2:.1f}' y2='{h / 2:.1f}' stroke='{ZERO_LINE}' stroke-width='0.75'/>"
        f"<polyline points='{pts}' fill='none' stroke='{TRACE}' stroke-width='1.1'/></svg>"
    )


def _num(v: float | None, digits: int) -> str:
    return "–" if v is None or not math.isfinite(v) else f"{v:.{digits}f}"


def option_line(o: Option) -> str:
    """``"ΔBIC −312.4 · χ²/dof 1.04 · Abbe 0.97 · ✓ structure gone"`` (background options: no ΔBIC)."""
    bits = [] if o.dbic is None else [f"ΔBIC {o.dbic:+.1f}".replace("-", "−")]
    bits += [f"χ²/dof {_num(o.chi2_red, 2)}", f"Abbe {_num(o.abbe, 2)}", "✓ structure gone" if o.cleared else "structure remains"]
    return " · ".join(bits)


class DiagnosePanel:
    """The button and the side-panel list of "Diagnose residual"; ``fit`` is step ③ (store, region, axis, redraw, notes)."""

    def __init__(self, fit: FitStep) -> None:
        self.f = fit
        self.diag: Diagnosis | None = None
        self.ctx: tuple[str, str] | None = None  # (sample, region) of the shown diagnosis
        self._snapshot: dict[str, Any] | None = None  # what Undo puts back (the last Apply)
        self._applied: tuple[str, str, str] | None = None  # (sample, region, digest of the applied model)
        self.button = pn.widgets.Button(name="Diagnose residual", margin=0, stylesheets=[OUTLINE_CSS], css_classes=["kabal-xps-fit-diagnose"],
                                        description=BUTTON_HELP)  # fmt: skip
        self.elements = pn.widgets.CheckButtonGroup(name="Library states of", options=[], value=[], margin=0, button_type="default",
                                                    css_classes=["kabal-xps-diag-elements"])  # fmt: skip
        self.again = pn.widgets.Button(name="Diagnose again", margin=0, stylesheets=[QUIET_CSS], css_classes=["kabal-xps-diag-again"])
        self.close = pn.widgets.Button(name="Close", margin=0, stylesheets=[QUIET_CSS], css_classes=["kabal-xps-diag-close"])
        self.title = pn.pane.HTML(f"<div style='font-size:14px; font-weight:700; color:{ACCENT};'>Diagnose residual</div>", margin=0)
        self.features = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-diag-features"])
        self.now = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-diag-now"])
        self.list = pn.Column(margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-diag-list"])
        self.left_out = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-diag-left-out"])
        self.help = pn.pane.HTML(HELP.format(html.escape(LIST_HELP)), margin=(8, 0, 0, 0), sizing_mode="stretch_width",
                                 css_classes=["kabal-xps-diag-help", "kabal-help"], styles={"max-width": "72ch"})  # fmt: skip
        self.applied_text = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-diag-applied-text"])
        self.undo_btn = pn.widgets.Button(name="Undo", margin=0, stylesheets=[OUTLINE_CSS], css_classes=["kabal-xps-diag-undo"])
        self.applied = pn.Row(self.applied_text, self.undo_btn, margin=(8, 0, 0, 0), visible=False, sizing_mode="stretch_width",
                              css_classes=["kabal-xps-diag-applied"], styles={"align-items": "center", "gap": "12px"})  # fmt: skip
        self.box = pn.Column(
            pn.Row(self.title, pn.layout.HSpacer(), self.close, margin=0, sizing_mode="stretch_width", styles={"align-items": "center"}),
            pn.FlexBox(pn.pane.HTML(GROUP_LABEL.format("Library states of"), margin=0), self.elements, self.again, margin=(8, 0, 0, 0),
                       align_items="center", gap="8px", flex_wrap="wrap"),
            self.features, self.now, self.list, self.left_out, self.help,
            margin=(16, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-diag-box"], styles=CARD,
        )  # fmt: skip
        self.panel = pn.Column(self.applied, self.box, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-diag"])
        self._apply_buttons: list[pn.widgets.Button] = []
        self.button.on_click(lambda _e: self.f.s._safe(self.run))
        self.again.on_click(lambda _e: self.f.s._safe(self.run))
        self.close.on_click(lambda _e: self.hide())
        self.undo_btn.on_click(lambda _e: self.f.s._safe(self.undo))

    # ------------------------------------------------------------------------------------------------------------ state

    def hide(self) -> None:
        self.box.visible = False
        self.diag = None
        self.ctx = None

    def sync(self, aid: str | None, key: str | None, digest: str, current: bool) -> None:
        """After every redraw of step ③: the list belongs to the fit it was made for, so it goes away when the region or the fit
        changes; the button needs a current fit; the "Applied … Undo" line stays while the applied fit is the one shown."""
        self.button.disabled = not current
        if self.diag is not None and (self.ctx != (aid, key) or self.diag.model_digest != digest):
            self.hide()
        if self._applied is not None and self._applied != (aid, key, digest):
            self._applied = None
            self._snapshot = None
        self.applied.visible = self._applied is not None

    def _fill_elements(self, store: Any, aid: str, key: str) -> None:
        if self.ctx == (aid, key) and self.elements.options:
            return  # the user's ticks stay while the same region is diagnosed again
        opts = store.region_elements(aid, key)
        default = [e for e in store.model_elements(aid, key) if e in opts]
        self.elements.options = opts
        self.elements.value = default

    # ------------------------------------------------------------------------------------------------------------ actions

    def run(self) -> None:
        """Diagnose the current fit (off the event loop with the busy overlay; in tests, at once)."""
        store, aid, key = self.f._ctx
        self._fill_elements(store, aid, key)
        elements = list(self.elements.value)

        def task() -> Any:
            try:
                return store.diagnose_residual(aid, key, elements)
            except XpsStoreError as exc:
                return exc

        def done(out: Any) -> None:
            if isinstance(out, Exception):
                self.f.s._notify("error", str(out))
                return
            self.show(out, aid, key)

        run_busy(task, on_done=lambda out: self.f.s._safe(lambda: done(out)), label="Diagnosing the residual…")

    def show(self, diag: Diagnosis, aid: str, key: str) -> None:
        """Fill the list from a diagnosis of region ``key`` of sample ``aid``."""
        self.diag, self.ctx = diag, (aid, key)
        shift = self.f._shift()
        if not diag.ok:
            self.features.object = f"<div style='font-size:12.5px; color:#b45309;'>{html.escape(diag.message)}</div>"
            self.now.object, self.list.objects, self.left_out.object = "", [], ""
            self.box.visible = True
            return
        if diag.features:
            items = "".join(f"<li>{html.escape(f.describe(shift))}</li>" for f in diag.features)
            self.features.object = (f"<div style='font-size:12.5px; line-height:1.45; color:#3f4247;'><b>Structured residual</b> (beyond "
                                    f"±2σ of the noise over at least the smallest FWHM):<ul style='margin:4px 0 0 18px; padding:0;'>{items}"
                                    "</ul></div>")  # fmt: skip
        else:
            self.features.object = f"<div style='font-size:12.5px; color:#166534;'>{html.escape(diag.message)}</div>"
        base = diag.base
        if base is not None:
            m = base.metrics
            self.now.object = (
                "<div style='display:flex; gap:12px; align-items:center; font-size:12.5px; color:#3f4247;'>"
                f"<div style='width:{PREVIEW_W}px;'>{preview_svg(*diag.base_preview)}</div>"
                f"<div><b>Now</b> · χ²/dof {_num(m.get('chi2_red'), 2)} · Abbe {_num(m.get('abbe'), 2)}</div></div>"
            )
        self._apply_buttons = []
        rows = []
        for rank, o in enumerate(diag.options, start=1):
            btn = pn.widgets.Button(name="Apply", margin=0, stylesheets=[OUTLINE_CSS], css_classes=["kabal-xps-diag-apply"])
            btn.on_click(lambda _e, opt=o: self.f.s._safe(lambda: self.apply(opt)))
            self._apply_buttons.append(btn)
            flag = (" <span style='font-size:11px; font-weight:600; color:#92400e; background:#fef3c7; border-radius:4px; "
                    "padding:1px 6px;'>equally supported by the data</span>") if o.equal else ""  # fmt: skip
            kind = " <span style='color:#64748b;'>(background: other data, not ranked by ΔBIC)</span>" if o.kind == "background" else ""
            text = pn.pane.HTML(
                f"<div style='font-size:12.5px; line-height:1.4; color:#3f4247;'><b>{rank}. {html.escape(o.label)}</b>{kind}{flag}"
                f"<div style='color:{MUTED};'>{html.escape(option_line(o))}</div></div>",
                margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-diag-option-text"],
            )  # fmt: skip
            rows.append(pn.Row(
                text, pn.pane.HTML(preview_svg(*o.preview), margin=0, width=PREVIEW_W, css_classes=["kabal-xps-diag-preview"]), btn,
                margin=(0, 0, 8, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-diag-option"],
                styles={"align-items": "center", "gap": "12px", "border-top": "1px solid #eeece8", "padding-top": "8px"},
            ))  # fmt: skip
        if not rows and diag.features:
            rows.append(pn.pane.HTML(HELP.format(html.escape(diag.message)), margin=0, sizing_mode="stretch_width"))
        self.list.objects = rows
        if diag.left_out:
            items = "".join(f"<li>{html.escape(o.label)}: {html.escape(o.rejected)}</li>" for o in diag.left_out)
            self.left_out.object = (f"<details style='font-size:12px; color:{MUTED};'><summary>{len(diag.left_out)} option"
                                    f"{'s' if len(diag.left_out) != 1 else ''} left out</summary><ul style='margin:4px 0 0 18px; padding:0;'>"
                                    f"{items}</ul></details>")  # fmt: skip
        else:
            self.left_out.object = ""
        self.box.visible = True

    def apply(self, option: Option) -> None:
        """Replace the fit (and, for a background option, the background) with the option's; Undo puts both back."""
        if self.ctx is None:
            raise XpsStoreError("The diagnosis is no longer current: press Diagnose residual again.")
        aid, key = self.ctx
        store = self.f._ctx[0]
        snapshot = store.diagnosis_snapshot(aid, key)
        res = store.apply_diagnosis(aid, key, option)
        self._snapshot = snapshot
        self._applied = (aid, key, res.model.digest())
        self.applied_text.object = (f"<div style='font-size:12.5px; color:#166534;'>Applied: {html.escape(option.label)}. Undo puts the "
                                    "previous fit back.</div>")  # fmt: skip
        self.hide()
        self.f.selected = None
        self.f.s._notify("success", f"Applied: {option.label}.")
        self.f.undo.show(f"Applied: {option.label}.", lambda: self.f.s._safe(self.undo))
        self.f.s._draw()

    def undo(self) -> None:
        if self._snapshot is None or self._applied is None:
            raise XpsStoreError("Nothing to undo.")
        aid, key, _digest = self._applied
        store = self.f._ctx[0]
        store.restore_diagnosis(aid, key, self._snapshot)
        self._snapshot = None
        self._applied = None
        self.applied.visible = False
        self.f.undo.hide()
        self.f.s._notify("info", "Undone: the previous fit is back.")
        self.f.s._draw()


__all__ = ["BUTTON_HELP", "DiagnosePanel", "option_line", "preview_svg"]
