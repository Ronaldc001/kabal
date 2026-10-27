"""Small reusable XRD controls: the window navigator, the processing controls and the scan picker (Phase 11)."""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xrd.geometry import d_to_two_theta, q_to_two_theta, two_theta_to_d, two_theta_to_q
from kabal.core.xrd.model import Wavelength
from kabal.core.xrd.processing import BASELINE_METHODS, ProcessingParams
from kabal.storage.xrd import XrdScan
from kabal.ui import debounce

logger = logging.getLogger(__name__)

DEFAULT_WINDOW_WIDTH = 10.0
BASELINE_LABELS = {"None": "none", "Polynomial": "poly", "SNIP": "snip", "arPLS": "arpls"}
NORMALISE_LABELS = {"None": "none", "Maximum": "max", "Area": "area", "Chosen peak": "peak"}
AXIS_OPTIONS = {"2θ": "2theta", "d (Å)": "d", "Q (Å⁻¹)": "Q"}
#: unit of the window width for each x axis (the window itself is always stored in degrees 2θ)
AXIS_UNITS = {"2theta": "°2θ", "d": "Å", "Q": "Å⁻¹"}


SECTION_STYLES = {
    "background": "#f8fafc", "border": "1px solid #e3e8ef", "border-left": "3px solid transparent", "border-radius": "8px",
    "padding": "8px 12px", "gap": "8px", "min-width": "0", "box-sizing": "border-box",
}  # fmt: skip

#: open / closed state of each section for the session (keyed by the section's css class, else its title)
_SECTION_OPEN: dict[str, bool] = {}

SECTION_TOGGLE_CSS = """
:host { width: 100% !important; margin: 0 !important; }
.bk-btn { background: transparent !important; border: none !important; box-shadow: none !important; padding: 4px 0 !important;
  text-align: left !important; justify-content: flex-start !important; font-size: 12px !important; font-weight: 700 !important;
  letter-spacing: 0.04em !important; text-transform: uppercase !important; color: #475569 !important; min-height: 28px !important; }
.bk-btn:hover { color: #1f3a5f !important; }
"""


def _describe(w: Any) -> str | None:
    """``label: value`` of a plain input widget (for the one-line summary of a collapsed section), None when it has nothing to say."""
    if not w.visible or not hasattr(w, "value") or isinstance(w, (pn.widgets.Button, pn.widgets.FileInput, pn.widgets.TextAreaInput)):
        return None
    label = (getattr(w, "name", "") or "").strip()
    v = w.value
    if isinstance(w, pn.widgets.Checkbox):
        return f"{label} ✓" if v else None
    opts = getattr(w, "options", None)
    if isinstance(opts, dict) and any(val == v for val in opts.values()):
        v = next(k for k, val in opts.items() if val == v)
    elif v is None or v == "" or v == []:
        return None
    if isinstance(v, list):
        v = ", ".join(str(x) for x in v)
    if isinstance(v, float):
        v = f"{v:g}"
    return f"{label}: {v}" if label else str(v)


class SectionCard(pn.Column):
    """A collapsible group of controls: a ▸ / ▾ title, a one-line summary of the current values while collapsed, and an accent border
    while open. The open / closed state is remembered per section for the session. ``append`` / ``extend`` add to the body."""

    def __init__(self, title: str, *objects: Any, css: str | None = None, note: str | None = None, open: bool = False,
                 collapsible: bool = True, summary: Callable[[], str] | None = None) -> None:  # fmt: skip
        self._key = css or title
        self._title = title
        self._collapsible = collapsible
        self._summary_fn = summary
        self._open = _SECTION_OPEN.get(self._key, open) if collapsible else True
        self.head = pn.widgets.Button(name="", stylesheets=[SECTION_TOGGLE_CSS], sizing_mode="stretch_width", margin=0, button_type="light",
                                      css_classes=["kabal-xrd-section-title", "kabal-xrd-section-toggle"], disabled=not collapsible)  # fmt: skip
        self.summary_pane = pn.pane.HTML("", margin=(0, 0, 0, 16), sizing_mode="stretch_width", css_classes=["kabal-xrd-section-summary"],
                                         styles={"font-size": "12px", "color": "#64748b", "line-height": "16px"})  # fmt: skip
        kids: list[Any] = []
        if note:
            kids.append(pn.pane.HTML(f"<div style='font-size:12px; color:#64748b;'>{note}</div>", margin=0, sizing_mode="stretch_width"))
        kids.extend(objects)
        self.body = pn.Column(*kids, margin=0, sizing_mode="stretch_width", styles={"gap": "8px", "min-width": "0"}, css_classes=["kabal-xrd-section-body"])
        super().__init__(self.head, self.summary_pane, self.body, margin=(0, 0, 8, 0), sizing_mode="stretch_width", styles=dict(SECTION_STYLES),
                         css_classes=["kabal-xrd-section", *([css] if css else [])])  # fmt: skip
        self.head.on_click(lambda _e: self.toggle())
        for w in self.body.select(pn.widgets.Widget):
            if "value" in w.param:
                w.param.watch(lambda _e: self.refresh_summary(), "value")
        self._sync()

    @property
    def is_open(self) -> bool:
        return self._open

    def toggle(self, open: bool | None = None) -> None:
        self._open = (not self._open) if open is None else bool(open)
        _SECTION_OPEN[self._key] = self._open
        self._sync()

    def set_title(self, title: str) -> None:
        self._title = title
        self._sync()

    def refresh_summary(self) -> None:
        if self._open:
            return
        if self._summary_fn is not None:
            text = self._summary_fn()
        else:
            text = " · ".join(d for d in (_describe(w) for w in self.body.select(pn.widgets.Widget)) if d)
        if len(text) > 120:
            text = text[:117] + "…"
        self.summary_pane.object = html.escape(text)
        self.summary_pane.visible = bool(text)

    def _sync(self) -> None:
        arrow = "▾" if self._open else "▸"
        self.head.name = f"{arrow}  {self._title}" if self._collapsible else self._title
        self.body.visible = self._open
        self.styles = {**SECTION_STYLES, "border-left": f"3px solid {'#1f3a5f' if self._open and self._collapsible else 'transparent'}"}
        self.summary_pane.visible = False
        self.refresh_summary()

    def append(self, obj: Any) -> None:  # type: ignore[override]
        self.body.append(obj)

    def extend(self, objs: Any) -> None:  # type: ignore[override]
        self.body.extend(objs)


def section_card(title: str, *objects: Any, css: str | None = None, note: str | None = None, open: bool = False, collapsible: bool = True,
                 summary: Callable[[], str] | None = None) -> SectionCard:  # fmt: skip
    """A titled, collapsible group of controls (see :class:`SectionCard`). ``open`` is the default state; ``collapsible=False`` keeps a
    plain titled card (for sections that hold a plot)."""
    return SectionCard(title, *objects, css=css, note=note, open=open, collapsible=collapsible, summary=summary)


def set_section_title(card: SectionCard, title: str) -> None:
    """Change the title of a :func:`section_card` (for example to show a count)."""
    card.set_title(title)


def recipe_html(v: Any) -> str:
    """The recipe of a saved processed pattern (methods, values, date, versions) as a small HTML list (the ⓘ of panels and the saved list)."""
    from kabal.core.xrd.versions import recipe_lines

    items = "".join(f"<li>{html.escape(ln)}</li>" for ln in recipe_lines(v.processing, v.background_name))
    meta = f"Saved {html.escape(v.created_at[:19].replace('T', ' '))} · engine {html.escape(v.engine_version or '?')} · parser {html.escape(v.parser_version or '?')} · Kabal {html.escape(v.kabal_version or '?')}"
    return f"<div class='kabal-xrd-recipe' style='font-size:12px; color:#334155;'><ul style='margin:2px 0 2px 16px; padding:0;'>{items}</ul><div style='color:#64748b;'>{meta}</div></div>"


def active_processing_line(p: ProcessingParams, prefix: str = "Active") -> str:
    """The one-line summary of a scan's active processing: ``Active: SNIP 60 it. · Kα2 off``.

    Always names the baseline and Kα2; the other stages appear only when they are on.
    """
    if p.baseline == "snip":
        base = f"SNIP {p.snip_iterations} it."
    elif p.baseline == "poly":
        base = f"polynomial order {p.poly_order}"
    elif p.baseline == "arpls":
        base = f"arPLS λ {p.arpls_lambda:g}"
    else:
        base = "no baseline"
    parts = [base, "Kα2 on" if p.strip_ka2 else "Kα2 off"]
    if p.background_scan_id:
        parts.append(f"holder background ×{p.background_scale:g}")
    if p.smooth:
        parts.append(f"smoothing {p.smooth_window}/{p.smooth_order}")
    if p.normalise == "peak":
        parts.append(f"normalised to the peak at {p.norm_peak_two_theta:g}°" if p.norm_peak_two_theta else "normalised to a peak")
    elif p.normalise != "none":
        parts.append(f"normalised to {'the maximum' if p.normalise == 'max' else 'the area'}")
    return f"{prefix}: " + " · ".join(parts)


class WindowNavigator:
    """Window with ◀ ▶ stepping, an editable width and a Full range button.

    The window is stored in degrees 2θ (the spec and the figure functions use that), ``None`` = the whole pattern, but the width is
    shown and typed in the unit of the x axis (°2θ, Å or Å⁻¹; :meth:`set_axis`): ◀ ▶ move by one width measured on that axis, and
    ▶ always moves right on the plot (towards higher 2θ). ``on_change`` is called after the user changes it with a button or the width
    field; :meth:`set_from_axis` takes a zoom done in the plot (no callback, the plot already shows it).
    """

    def __init__(self, on_change: Callable[[], None], width: float = DEFAULT_WINDOW_WIDTH) -> None:
        self._on_change = on_change
        self._silent = False
        self.window: list[float] | None = None
        self.data_range: tuple[float, float] = (0.0, 180.0)
        self.axis = "2theta"
        self.wavelength: float | None = None  # Kα1 in Å, needed for the d and Q axes
        self.prev_btn = pn.widgets.Button(name="◀", width=38, margin=(0, 2), css_classes=["kabal-xrd-win-prev"])
        self.next_btn = pn.widgets.Button(name="▶", width=38, margin=(0, 2), css_classes=["kabal-xrd-win-next"])
        self.width_input = pn.widgets.FloatInput(
            name="Window width (°2θ)", value=width, start=0.1, end=180.0, step=1.0, width=130, margin=(0, 6), css_classes=["kabal-xrd-win-width"]
        )
        self.full_btn = pn.widgets.Button(name="Full range", width=90, margin=(0, 2), css_classes=["kabal-xrd-win-full"])
        self.label = pn.pane.HTML("", margin=(6, 6), css_classes=["kabal-xrd-win-label"], styles={"font-size": "13px", "color": "#475569"})
        self.prev_btn.on_click(lambda _e: self._step(-1))
        self.next_btn.on_click(lambda _e: self._step(+1))
        self.full_btn.on_click(lambda _e: self._set(None, notify=True))
        self._width_debounce = debounce.Debouncer(self._apply_width)
        self.width_input.param.watch(self._width_changed, "value")
        self.row = pn.Row(
            self.prev_btn, self.width_input, self.next_btn, self.full_btn, self.label,
            align="end", margin=0, css_classes=["kabal-xrd-win-nav"], styles={"flex-wrap": "wrap", "row-gap": "6px", "max-width": "100%", "min-width": "0"},
        )  # fmt: skip
        self._update_label()

    @property
    def width(self) -> float:
        """The typed width, in the unit of the x axis."""
        return float(self.width_input.value or DEFAULT_WINDOW_WIDTH)

    # ---- axis conversion (the window itself stays in degrees 2θ)

    def _x(self, tt: float) -> float:
        tt = max(float(tt), 1e-6)
        if self.axis == "2theta" or not self.wavelength:
            return tt
        fn = two_theta_to_d if self.axis == "d" else two_theta_to_q
        return float(fn(tt, self.wavelength))

    def _tt(self, x: float) -> float:
        if self.axis == "2theta" or not self.wavelength:
            return float(x)
        fn = d_to_two_theta if self.axis == "d" else q_to_two_theta
        return float(fn(float(x), self.wavelength))

    def _advance(self, tt: float, width: float, direction: int) -> float:
        """The 2θ reached by moving ``width`` (axis units) from ``tt`` towards higher (+1) or lower (-1) 2θ, kept inside the data range."""
        lo, hi = self.data_range
        if self.axis == "2theta" or not self.wavelength:
            return tt + direction * width
        sign = -1.0 if self.axis == "d" else 1.0  # d falls as 2θ rises, Q rises with it
        x = self._x(tt) + sign * direction * width
        out = self._tt(x) if x > 0 else math.nan
        if math.isnan(out):  # beyond the sphere of reflection: stop at the end of the data
            return hi if direction > 0 else lo
        return min(max(out, lo), hi)

    def set_axis(self, axis: str, wavelength: Wavelength | float | None) -> None:
        """The x axis changed (or a scan with another wavelength was opened): width and label are shown in its unit."""
        wl = wavelength.ka1 if isinstance(wavelength, Wavelength) and wavelength.known else (wavelength if isinstance(wavelength, float) else None)
        if axis != "2theta" and not wl:
            axis = "2theta"
        self.axis, self.wavelength = axis, wl
        self.width_input.name = f"Window width ({AXIS_UNITS[axis]})"
        lo, hi = self.window if self.window is not None else (self.data_range[0], min(self.data_range[0] + DEFAULT_WINDOW_WIDTH, self.data_range[1]))
        shown = abs(self._x(hi) - self._x(lo)) if axis != "2theta" else hi - lo
        self._silent = True
        try:
            self.width_input.value = round(shown if shown > 0 else DEFAULT_WINDOW_WIDTH, 3)
            self.width_input.step = 1.0 if axis == "2theta" else 0.1
        finally:
            self._silent = False
        self._update_label()

    def set_range(self, lo: float, hi: float) -> None:
        """The 2θ extent of the data (steps stay inside it)."""
        self.data_range = (float(lo), float(hi))
        if self.window is not None:
            self._clamp()
        self._update_label()

    def _clamp(self) -> None:
        assert self.window is not None
        lo, hi = self.data_range
        w = min(self.window[1] - self.window[0], hi - lo)
        a = min(max(self.window[0], lo), hi - w)
        self.window = [a, a + w]

    def _axis_width(self) -> float:
        assert self.window is not None
        return abs(self._x(self.window[1]) - self._x(self.window[0])) if self.axis != "2theta" else self.window[1] - self.window[0]

    def _set(self, window: list[float] | None, notify: bool) -> None:
        self.window = window
        if window is not None:
            self._clamp()
            self._silent = True
            try:
                self.width_input.value = round(self._axis_width(), 3)
            finally:
                self._silent = False
        self._update_label()
        if notify:
            self._on_change()

    def _step(self, direction: int) -> None:
        lo, hi = self.data_range
        w = self.width
        if self.window is None:
            if direction > 0:
                self._set([lo, self._advance(lo, w, +1)], notify=True)
            else:
                self._set([self._advance(hi, w, -1), hi], notify=True)
            return
        a, b = self.window
        if direction > 0:
            self._set([b, self._advance(b, self._axis_width(), +1)], notify=True)
        else:
            self._set([self._advance(a, self._axis_width(), -1), a], notify=True)

    def _width_changed(self, event: Any) -> None:
        if self._silent or event.new is None:
            return
        self._width_debounce.trigger()  # ~400 ms after the last keystroke / step

    def _apply_width(self) -> None:
        if self.width_input.value is None:
            return
        w = max(float(self.width_input.value), 1e-3)
        lo, _hi = self.data_range
        start = self.window[0] if self.window is not None else lo
        self._set([start, self._advance(start, w, +1)], notify=True)

    def set_from_axis(self, x_lo: float, x_hi: float, axis: str, wavelength: Wavelength | None) -> None:
        """A zoom done in the plot, given in axis units: convert to 2θ and remember it (no re-render)."""
        a, b = sorted((float(x_lo), float(x_hi)))
        if axis == "2theta":
            lo, hi = a, b
        else:
            if wavelength is None or not wavelength.known:
                return
            conv = d_to_two_theta if axis == "d" else q_to_two_theta
            vals = [float(conv(v, float(wavelength.ka1))) for v in (a, b)]  # type: ignore[arg-type]
            if any(math.isnan(v) for v in vals):  # outside the sphere of reflection
                return
            lo, hi = sorted(vals)
        self.window = [lo, hi]
        self._silent = True
        try:
            self.width_input.value = round(self._axis_width(), 3)
        finally:
            self._silent = False
        self._update_label()

    def reset(self) -> None:
        self.window = None
        self._update_label()

    def _update_label(self) -> None:
        lo, hi = self.window if self.window is not None else self.data_range
        a, b = (self._x(lo), self._x(hi)) if self.axis != "2theta" else (lo, hi)  # left to right on the plot (d reads high to low)
        what = "" if self.window is not None else "full range "
        text = f"{what}{a:.2f} – {b:.2f} {AXIS_UNITS[self.axis]}" if self.axis != "2theta" else f"{what}{a:.2f} – {b:.2f}°"
        self.label.object = f"<span>{html.escape(text)}</span>"


class ProcessingControls:
    """Holder background, Kα2 stripping, baseline, smoothing and normalisation as widgets over one :class:`ProcessingParams`."""

    def __init__(
        self, on_change: Callable[[ProcessingParams], None], with_background: bool = True, badge: debounce.UpdatingBadge | None = None,
        on_background_file: Callable[[str, bytes], None] | None = None,
    ) -> None:
        self._on_change = on_change
        self._on_background_file = on_background_file
        self._silent = False
        self._debounce = debounce.Debouncer(self._apply, badge)  # numeric inputs: one recompute ~400 ms after the last change
        self._params = ProcessingParams()
        self._with_background = with_background
        w = {"margin": (2, 6), "css_classes": ["kabal-xrd-proc"]}
        self.background = pn.widgets.Select(name="Holder / capillary background", options={"None": ""}, value="", sizing_mode="stretch_width", **w)
        self.bg_scale = pn.widgets.FloatInput(name="Background scale", value=1.0, start=0.0, step=0.05, width=116, **w)
        #: a file dropped here is stored as a scan tagged "Background (holder/capillary)" and chosen as the background
        self.bg_upload = pn.widgets.FileInput(name="", accept=".xy,.dat,.xye,.txt,.csv,.raw,.xrdml", multiple=False, sizing_mode="stretch_width", margin=(2, 6),
                                              css_classes=["kabal-xrd-bg-upload"])  # fmt: skip
        self.bg_note = pn.pane.HTML("", margin=(0, 6), styles={"font-size": "12px"}, css_classes=["kabal-xrd-bg-note"])
        self.bg_upload.param.watch(self._background_uploaded, "value")
        self.strip = pn.widgets.Checkbox(name="Remove Kα2 (Rachinger)", value=False, **w)
        self.ka2_ratio = pn.widgets.FloatInput(name="Kα2/Kα1 ratio (blank = scan value)", value=None, start=0.0, end=1.0, step=0.05, sizing_mode="stretch_width", **w)
        self.baseline = pn.widgets.Select(name="Baseline", options=BASELINE_LABELS, value="none", sizing_mode="stretch_width", **w)
        self.poly_order = pn.widgets.IntInput(name="Polynomial order", value=3, start=0, end=10, width=116, **w)
        self.snip_iter = pn.widgets.IntInput(name="SNIP iterations", value=60, start=1, end=2000, width=116, **w)
        self.arpls_lambda = pn.widgets.FloatInput(name="arPLS λ", value=1e5, start=1e-6, width=116, **w)
        self.arpls_ratio = pn.widgets.FloatInput(name="arPLS ratio", value=1e-3, start=1e-9, end=0.5, step=1e-3, width=116, **w)
        self.smooth = pn.widgets.Checkbox(name="Smooth (Savitzky–Golay)", value=False, **w)
        self.smooth_window = pn.widgets.IntInput(name="Window (points, odd)", value=11, start=3, end=301, step=2, width=116, **w)
        self.smooth_order = pn.widgets.IntInput(name="Order", value=3, start=1, end=9, width=116, **w)
        self.normalise = pn.widgets.Select(name="Normalise to", options=NORMALISE_LABELS, value="none", sizing_mode="stretch_width", **w)
        self.norm_peak = pn.widgets.FloatInput(name="Peak position (°2θ)", value=None, start=0.0, end=180.0, step=0.1, sizing_mode="stretch_width", **w)
        self.message = pn.pane.HTML("", margin=(2, 6), styles={"color": "#b91c1c", "font-size": "12px"}, css_classes=["kabal-xrd-proc-msg"])
        for wd in (self.background, self.bg_scale, self.strip, self.ka2_ratio, self.baseline, self.poly_order, self.snip_iter,
                   self.arpls_lambda, self.arpls_ratio, self.smooth, self.smooth_window, self.smooth_order, self.normalise, self.norm_peak):  # fmt: skip
            wd.param.watch(self._changed, "value")
        # the stages as titled sections: the Processing tab places them (the baseline one beside its comparison plot)
        self.sec_instrument = section_card(
            "Instrument & background", *([self.background, self.bg_scale, self.bg_note, pn.pane.HTML("<div style='font-size:12px; color:#64748b;'>Or add a background file (stored as “Background (holder/capillary)”):</div>", margin=(0, 6)), self.bg_upload] if with_background else []), self.strip, self.ka2_ratio, css="kabal-xrd-sec-instrument"
        )  # fmt: skip
        self.sec_baseline = section_card(
            "Baseline", self.baseline, pn.Row(self.poly_order, self.snip_iter, margin=0), pn.Row(self.arpls_lambda, self.arpls_ratio, margin=0),
            css="kabal-xrd-sec-baseline", open=True,
        )  # fmt: skip
        self.smooth_hint = pn.pane.HTML("", margin=(0, 6), styles={"font-size": "12px", "color": "#9a3412"}, css_classes=["kabal-xrd-smooth-hint"], visible=False)
        self.sec_smooth = section_card("Smoothing", self.smooth, pn.Row(self.smooth_window, self.smooth_order, margin=0), self.smooth_hint, css="kabal-xrd-sec-smooth",
                                       summary=lambda: f"Savitzky–Golay, window {self.smooth_window.value}, order {self.smooth_order.value}" if self.smooth.value else "Off")
        self.sec_norm = section_card("Normalisation", self.normalise, self.norm_peak, css="kabal-xrd-sec-norm")
        self.box = pn.Column(
            self.sec_instrument, self.sec_baseline, self.sec_smooth, self.sec_norm, self.message,
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-proc-box"],
        )  # fmt: skip
        self._sync_visibility()

    @property
    def params(self) -> ProcessingParams:
        return self._params

    def set_background_options(self, scans: list[XrdScan], current: str | None = None) -> None:
        """The scans that can serve as holder background: only those tagged "Background (holder/capillary)". A chosen scan that is not
        tagged (a project made before the tag) stays selectable but is flagged. Keeps the current choice when still available."""
        from kabal.core.xrd.model import BACKGROUND_TYPE

        cur = self.background.value or current or ""
        opts = {"None": ""} | {f"{s.name} ({s.scan_id})": s.scan_id for s in scans if s.scan_type == BACKGROUND_TYPE}
        untagged = next((s for s in scans if s.scan_id == cur and s.scan_type != BACKGROUND_TYPE), None)
        if untagged is not None:
            opts[f"{untagged.name} ({untagged.scan_id}) — not tagged as background"] = untagged.scan_id
        self._silent = True
        try:
            self.background.options = opts
            self.background.value = cur if cur in opts.values() else ""
        finally:
            self._silent = False
        self.bg_note.object = (
            "<div style='color:#9a3412;'>This scan is not tagged “Background (holder/capillary)”: check that it really is an empty holder or capillary "
            "(set its scan type in its properties).</div>" if untagged is not None else
            ("" if len(opts) > 1 else "<div style='color:#64748b;'>No scan is tagged “Background (holder/capillary)” yet.</div>")
        )  # fmt: skip

    def _background_uploaded(self, event: Any) -> None:
        if self._silent or not event.new or self._on_background_file is None:
            return
        name = self.bg_upload.filename or "background"
        data = bytes(event.new)
        self._silent = True
        try:
            self.bg_upload.value = b""
        finally:
            self._silent = False
        self._on_background_file(name, data)

    def set_params(self, p: ProcessingParams) -> None:
        """Show ``p`` in the controls (no callback)."""
        self._silent = True
        try:
            if self._with_background:
                self.background.value = p.background_scan_id or "" if (p.background_scan_id or "") in self.background.options.values() else ""
            self.bg_scale.value = p.background_scale
            self.strip.value = p.strip_ka2
            self.ka2_ratio.value = p.ka2_ratio
            self.baseline.value = p.baseline
            self.poly_order.value = p.poly_order
            self.snip_iter.value = p.snip_iterations
            self.arpls_lambda.value = p.arpls_lambda
            self.arpls_ratio.value = p.arpls_ratio
            self.smooth.value = p.smooth
            self.smooth_window.value = p.smooth_window
            self.smooth_order.value = p.smooth_order
            self.normalise.value = p.normalise
            self.norm_peak.value = p.norm_peak_two_theta
        finally:
            self._silent = False
        self._params = p
        self.message.object = ""
        self._sync_visibility()

    def _sync_visibility(self) -> None:
        b = self.baseline.value
        self.poly_order.visible = b == "poly"
        self.snip_iter.visible = b == "snip"
        self.arpls_lambda.visible = self.arpls_ratio.visible = b == "arpls"
        self.smooth_window.visible = self.smooth_order.visible = bool(self.smooth.value)
        self.norm_peak.visible = self.normalise.value == "peak"
        self.bg_scale.visible = self._with_background and bool(self.background.value)

    def read(self) -> ProcessingParams:
        return ProcessingParams(
            background_scan_id=(self.background.value or None) if self._with_background else None,
            background_scale=float(self.bg_scale.value if self.bg_scale.value is not None else 1.0),
            strip_ka2=bool(self.strip.value),
            ka2_ratio=self.ka2_ratio.value,
            baseline=self.baseline.value,
            poly_order=int(self.poly_order.value or 0),
            snip_iterations=int(self.snip_iter.value or 1),
            arpls_lambda=float(self.arpls_lambda.value or 1e5),
            arpls_ratio=float(self.arpls_ratio.value or 1e-3),
            smooth=bool(self.smooth.value),
            smooth_window=int(self.smooth_window.value or 11),
            smooth_order=int(self.smooth_order.value or 3),
            normalise=self.normalise.value,
            norm_peak_two_theta=self.norm_peak.value,
        )

    def _clamp_smooth_order(self) -> None:
        """Savitzky–Golay with an order close to the window barely smooths: keep order <= window - 2 and say so."""
        w, o = int(self.smooth_window.value or 11), int(self.smooth_order.value or 3)
        limit = max(w - 2, 1)
        if o > limit:
            self._silent = True
            try:
                self.smooth_order.value = limit
            finally:
                self._silent = False
            self.smooth_hint.object = f"Order limited to {limit} (at most window − 2; a higher order barely smooths)."
        else:
            self.smooth_hint.object = ""
        self.smooth_hint.visible = bool(self.smooth_hint.object)

    def _changed(self, event: Any) -> None:
        self._sync_visibility()
        if self._silent:
            return
        if event.obj in (self.smooth_window, self.smooth_order):
            self._clamp_smooth_order()
        if isinstance(event.obj, (pn.widgets.FloatInput, pn.widgets.IntInput)):
            self._debounce.trigger()
            return
        self._debounce.cancel()
        self._apply()

    def _apply(self) -> None:
        p = self.read()
        try:
            p.validate()
        except ValueError as exc:
            self.message.object = html.escape(str(exc))
            return
        self.message.object = ""
        self._params = p
        self._on_change(p)


class RefPicker:
    """Reference phases to draw (CIF / peak list of the project's library): a search box and a scrolling list of check boxes.

    ``choice`` holds the ticked phase ids (``options`` = the listed phases); ticked phases stay listed while searching. Each ticked
    phase gets a colour (in the order of the list) and the legend under the list shows it with the phase name.
    """

    def __init__(self, on_change: Callable[[list[str]], None] | None = None, title: str = "Reference phases (CIF)") -> None:
        from kabal.ui.xrd_plots import REFERENCE_COLORS

        self._on_change = on_change
        self._colors = REFERENCE_COLORS
        self._silent = False
        self._all: dict[str, str] = {}  # label -> id (the whole library)
        self.search = pn.widgets.TextInput(name=title, placeholder="Search phases…", sizing_mode="stretch_width", margin=0, css_classes=["kabal-xrd-cmp-ref-search"])
        self.choice = pn.widgets.CheckBoxGroup(name="", options={}, value=[], margin=(4, 0), css_classes=["kabal-xrd-cmp-ref-checks"])
        self.legend = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-ref-legend"])
        self.list = pn.Column(
            self.choice, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-ref-list"],
            styles={"max-height": "230px", "overflow-y": "auto", "border": "1px solid #e3e1dc", "border-radius": "6px", "padding": "2px 8px", "background": "#ffffff"},
        )  # fmt: skip
        self.search.param.watch(lambda _e: self._filter(), "value_input")
        self.choice.param.watch(self._ticked, "value")
        self.box = pn.Column(self.search, self.list, self.legend, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-refs"])

    def set_references(self, refs: list[Any]) -> None:
        """The library (``XrdReference`` rows); the ticked phases that still exist stay ticked."""
        self._all = {f"{r.name} ({'CIF' if r.source == 'cif' else 'peak list'})": r.ref_id for r in refs}
        self._filter()

    def _filter(self) -> None:
        needle = (self.search.value_input or "").strip().casefold()
        keep = [v for v in self.choice.value if v in self._all.values()]
        opts = {k: v for k, v in self._all.items() if not needle or needle in k.casefold() or v in keep}
        self._silent = True
        try:
            self.choice.options = opts
            self.choice.value = keep
        finally:
            self._silent = False
        self._legend()

    def _legend(self) -> None:
        names = {v: k for k, v in self._all.items()}
        rows = "".join(
            f"<span style='display:inline-flex; align-items:center; gap:4px; margin-right:10px;'><span style='width:10px; height:10px; border-radius:2px; "
            f"background:{self._colors[i % len(self._colors)]};'></span>{html.escape(names.get(v, v).rsplit(' (', 1)[0])}</span>"
            for i, v in enumerate(self.choice.value)
        )
        self.legend.object = f"<div style='font-size:12px; color:#334155;'>{rows}</div>" if rows else (
            "<div style='font-size:12px; color:#64748b;'>No phases in the library yet: add a CIF in the Phases tab of an XRD workspace.</div>" if not self._all else ""
        )  # fmt: skip

    def _ticked(self, _event: Any) -> None:
        if self._silent:
            return
        self._legend()
        if self._on_change is not None:
            self._on_change(list(self.choice.value))


class ScanPicker:
    """Multi-selection of project scans (selection order is kept: it is the colour / cascade / time order) plus batch shortcuts."""

    def __init__(self, on_change: Callable[[list[str]], None], title: str = "Scans") -> None:
        self._on_change = on_change
        self._silent = False
        self._scans: list[XrdScan] = []
        self.choice = pn.widgets.MultiChoice(name=title, options={}, value=[], width=300, margin=(2, 6), css_classes=["kabal-xrd-picker"])
        self.batch = pn.widgets.Select(name="Select all of batch", options=["—"], value="—", width=300, margin=(2, 6), css_classes=["kabal-xrd-batch"])
        self.choice.param.watch(self._changed, "value")
        self.batch.param.watch(self._batch_chosen, "value")
        self.box = pn.Column(self.choice, self.batch, margin=0, width=320)

    @property
    def selected(self) -> list[str]:
        return list(self.choice.value)

    def set_scans(self, scans: list[XrdScan]) -> None:
        self._scans = scans
        opts = {f"{s.name} · {s.scan_id}": s.scan_id for s in scans}
        keep = [v for v in self.choice.value if v in opts.values()]
        batches = sorted({s.batch or "" for s in scans}, key=lambda b: (b == "", b))
        self._silent = True
        try:
            self.choice.options = opts
            self.choice.value = keep
            self.batch.options = ["—"] + [b or "(no batch)" for b in batches]
            self.batch.value = "—"
        finally:
            self._silent = False

    def set_selected(self, ids: list[str]) -> None:
        self._silent = True
        try:
            self.choice.value = [i for i in ids if i in self.choice.options.values()]
        finally:
            self._silent = False

    def _changed(self, _event: Any) -> None:
        if not self._silent:
            self._on_change(self.selected)

    def _batch_chosen(self, event: Any) -> None:
        if self._silent or event.new in (None, "—"):
            return
        want = "" if event.new == "(no batch)" else event.new
        ids = [s.scan_id for s in sorted(self._scans, key=lambda s: (s.acquired_at or "", s.name)) if (s.batch or "") == want]
        self._silent = True
        try:
            self.batch.value = "—"
            self.choice.value = ids
        finally:
            self._silent = False
        self._on_change(ids)


__all__ = ["AXIS_OPTIONS", "BASELINE_METHODS", "ProcessingControls", "RefPicker", "ScanPicker", "WindowNavigator"]
