"""Small reusable XRD controls: the window navigator, the processing controls and the scan picker (Phase 11)."""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from typing import Any

import panel as pn
import param

from kabal.core.xrd.geometry import d_to_two_theta, q_to_two_theta, two_theta_to_d, two_theta_to_q
from kabal.core.xrd.model import Wavelength
from kabal.core.xrd.processing import BASELINE_METHODS, ProcessingParams
from kabal.storage.xrd import XrdScan
from kabal.ui import debounce
from kabal.ui.section_card import (  # noqa: F401  (re-exported)
    _SECTION_OPEN,
    SECTION_STYLES,
    SectionCard,
    _describe,
    section_card,
    set_section_title,
)
from kabal.ui.style import TAB_BAR_CSS, TOOLBAR_BUTTON_CSS, TOOLBAR_FIELD_CSS

logger = logging.getLogger(__name__)

#: the reference-phase upload of Compare and of the workspace's Phases tab: several CIF / peak-list files at once (2026-11-19)
REFERENCE_ACCEPT = ".cif,.csv,.txt,.dat,.xy"


def uploaded_files(widget: Any) -> list[tuple[str, bytes]]:
    """``[(file name, bytes)]`` of a ``FileInput``, whether it holds one file or several (``multiple=True`` gives lists)."""
    value, names = widget.value, widget.filename
    if not value:
        return []
    if isinstance(value, list):
        names = list(names or [])
        return [(str(names[i]) if i < len(names) and names[i] else "reference", bytes(v)) for i, v in enumerate(value) if v]
    return [(str(names or "reference"), bytes(value))]


def structure_picker(css: str) -> pn.widgets.Select:
    """The "CIF structure" selector shown only when an uploaded CIF holds several structures (round 1128): the user picks one, then
    presses "Add to library" again."""
    return pn.widgets.Select(name="CIF structure", options={}, visible=False, width=260, margin=(0, 6), css_classes=[css])


def offer_structures(picker: Any, pending: dict[str, list[tuple[str, str]]]) -> str:
    """Fill and show ``picker`` for the one file whose CIF has several structures; the text to tell the user. With several such files
    the picker stays hidden (a choice is per file): the text says to add them one at a time."""
    if len(pending) != 1:
        return "Several files hold more than one structure each: add them one at a time and choose the structure for each."
    (fname, choices), = pending.items()
    picker.options = {label: name for name, label in choices}
    picker.value = choices[0][0]
    picker.visible = True
    return f"{fname} holds {len(choices)} structures: choose one in 'CIF structure' and press Add to library again."


def chosen_structure(picker: Any) -> str | None:
    """The block the user picked while the picker is shown, else ``None``."""
    return str(picker.value) if picker.visible and picker.value else None


def reference_upload_html(added: list[str], errors: list[tuple[str, str]], several: bool, typed_name: str) -> str:
    """The message after "Add to library": what was added, each file that failed and why, and that a typed name applies to one file only."""
    parts: list[str] = []
    if added:
        names = ", ".join(f"'{html.escape(n)}'" for n in added)
        parts.append(f"<span style='color:#15803d;'>Added {len(added)} reference{'s' if len(added) != 1 else ''} to the library: {names}.</span>")
    for fname, msg in errors:
        parts.append(f"<span style='color:#b91c1c;'>{html.escape(fname)}: {html.escape(msg)}</span>")
    if several and typed_name.strip():
        parts.append("<span style='color:#64748b;'>Several files: each is named after its file (the typed name is for one file).</span>")
    return "<div style='font-size:12px; line-height:1.45;'>" + "<br>".join(parts) + "</div>"

DEFAULT_WINDOW_WIDTH = 10.0
BASELINE_LABELS = {"None": "none", "Polynomial": "poly", "SNIP": "snip", "arPLS": "arpls"}
NORMALISE_LABELS = {"None": "none", "Maximum": "max", "Area": "area", "Chosen peak": "peak", "Counts per second": "cps"}
PROC_NORM_TIP = (
    "Normalise the pattern at the END of this processing (after background, Kα2, baseline and smoothing). Maximum: divided by the highest "
    "point. Area: divided by the trapezoid integral ∫I d2θ over the WHOLE measured 2θ range of this scan (not the window shown). "
    "Peak: divided by the height of the reflection you name. Counts per second: divided by the scan's counting time."
)
AXIS_OPTIONS = {"2θ": "2theta", "d (Å)": "d", "Q (Å⁻¹)": "Q"}
#: the Savitzky–Golay fields: the window takes odd values from 5 to 301 (its arrows step by 2), the order 1 to min(window − 2, 9)
SMOOTH_WINDOW_MIN, SMOOTH_WINDOW_MAX = 5, 301
SMOOTH_ORDER_MIN, SMOOTH_ORDER_MAX = 1, 9
SMOOTH_WINDOW_DEFAULT = 11


def valid_smoothing(window: float | None, order: float | None) -> tuple[int, int]:
    """The nearest usable ``(window, order)``: the window rounded to the nearest odd integer (a tie goes up: 12 → 13) and clamped to
    [5, 301]; the order rounded and clamped to [1, min(window − 2, 9)]. ``None`` gives the default window 11 / order 3."""
    if window is None or not math.isfinite(float(window)):
        w = SMOOTH_WINDOW_DEFAULT
    else:
        w = 2 * math.floor(float(window) / 2) + 1  # the nearest odd: 12 → 13, 11 → 11, 10.2 → 11, 9.6 → 9
        w = min(max(w, SMOOTH_WINDOW_MIN), SMOOTH_WINDOW_MAX)
    o = 3 if order is None or not math.isfinite(float(order)) else round(float(order))
    return w, min(max(o, SMOOTH_ORDER_MIN), smoothing_order_end(w))


def smoothing_order_end(window: int) -> int:
    """The highest order the order field allows for ``window``: window − 2, at most 9."""
    return max(SMOOTH_ORDER_MIN, min(int(window) - 2, SMOOTH_ORDER_MAX))


def _num(v: float) -> str:
    """A field value for a hint: whole numbers plain, others in the shortest form (``1e-06``, ``0.5``)."""
    return str(int(v)) if float(v).is_integer() and abs(v) < 1e15 else f"{v:g}"
#: unit of the window width for each x axis (the window itself is always stored in degrees 2θ)
AXIS_UNITS = {"2theta": "°2θ", "d": "Å", "Q": "Å⁻¹"}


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
    return f"{prefix}: {processing_parts(p)}"


def processing_parts(p: ProcessingParams) -> str:
    """The stages of ``p`` joined by " · " (``no baseline · Kα2 off · smoothing 11/3``), without a prefix."""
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
        parts.append(
            f"normalised to the peak at {p.norm_peak_two_theta:g}°" if p.norm_peak_two_theta else "normalised to a peak"
        )
    elif p.normalise != "none":
        parts.append(f"normalised to {'the maximum' if p.normalise == 'max' else 'the area'}")
    return " · ".join(parts)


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
        self.prev_btn = pn.widgets.Button(name="◀", width=36, height=32, margin=0, css_classes=["kabal-xrd-win-prev"], stylesheets=[TOOLBAR_BUTTON_CSS])
        self.next_btn = pn.widgets.Button(name="▶", width=36, height=32, margin=0, css_classes=["kabal-xrd-win-next"], stylesheets=[TOOLBAR_BUTTON_CSS])
        self.width_input = pn.widgets.FloatInput(
            name="Window width (°2θ)",
            value=width,
            start=0.1,
            end=180.0,
            step=1.0,
            width=64,
            height=32,
            margin=0,
            css_classes=["kabal-xrd-win-width"],
            stylesheets=[TOOLBAR_FIELD_CSS],  # the group label "Window" names it; the unit and the range are in the tooltip
        )
        self.full_btn = pn.widgets.Button(name="Full", width=48, height=32, margin=0, css_classes=["kabal-xrd-win-full"], stylesheets=[TOOLBAR_BUTTON_CSS])
        self.full_btn.description = "Show the whole pattern"
        self.label = pn.pane.HTML("", margin=0, height=32, css_classes=["kabal-xrd-win-label"])
        self.prev_btn.on_click(lambda _e: self._step(-1))
        self.next_btn.on_click(lambda _e: self._step(+1))
        self.full_btn.on_click(lambda _e: self._set(None, notify=True))
        self._width_debounce = debounce.Debouncer(self._apply_width)
        self.width_input.param.watch(self._width_changed, "value")
        self.row = pn.Row(
            self.prev_btn, self.width_input, self.next_btn, self.full_btn,
            align="center", margin=0, css_classes=["kabal-xrd-win-nav"], styles={"flex-wrap": "nowrap", "min-width": "0", "align-items": "center", "gap": "8px"},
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
        wl = (
            wavelength.ka1
            if isinstance(wavelength, Wavelength) and wavelength.known
            else (wavelength if isinstance(wavelength, float) else None)
        )
        if axis != "2theta" and not wl:
            axis = "2theta"
        self.axis, self.wavelength = axis, wl
        self.width_input.name = f"Window width ({AXIS_UNITS[axis]})"
        lo, hi = (
            self.window
            if self.window is not None
            else (self.data_range[0], min(self.data_range[0] + DEFAULT_WINDOW_WIDTH, self.data_range[1]))
        )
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
        return (
            abs(self._x(self.window[1]) - self._x(self.window[0]))
            if self.axis != "2theta"
            else self.window[1] - self.window[0]
        )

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
        a, b = (
            (self._x(lo), self._x(hi)) if self.axis != "2theta" else (lo, hi)
        )  # left to right on the plot (d reads high to low)
        what = "" if self.window is not None else "full range "
        text = (
            f"{what}{a:.2f} – {b:.2f} {AXIS_UNITS[self.axis]}" if self.axis != "2theta" else f"{what}{a:.2f} – {b:.2f}°"
        )
        full_lo, full_hi = self.data_range
        full = (
            f"{self._x(full_lo):.2f} – {self._x(full_hi):.2f} {AXIS_UNITS[self.axis]}"
            if self.axis != "2theta" else f"{full_lo:.2f} – {full_hi:.2f}°"
        )  # fmt: skip
        tip = f"Window width ({AXIS_UNITS[self.axis]}). Showing {text}; full range of the data {full}. ◀ ▶ step by one width."
        self.width_input.description = tip
        # the toolbar shows this pane as the group label "Window"; the range is in its tooltip (not as text beside the buttons)
        self.label.object = f"<span title='{html.escape(tip, quote=True)}' style='font-size:14px; font-weight:400; color:#5b5e64; line-height:32px; cursor:help;'>Window</span>"


#: Hides the field label of a widget whose name a group label already says (the name stays on the widget for assistive tools and tests).
HIDE_FIELD_LABEL_CSS = ".bk-input-group > label, label.bk-input-label { display: none !important; }"


class TabBar(param.Parameterized):
    """A tab bar that is only the bar: the content is shown in ``content`` wherever the layout wants it (below the toolbar, for the XRD view).

    Same ``active`` index as ``pn.Tabs``; the labels are bold, the active one has an accent underline and a hairline separates the bar from the
    content (``style.TAB_BAR_CSS``). Only the active tab's content is in the layout."""

    active = param.Integer(default=0)

    def __init__(self, tabs: list[tuple[str, Any]], css: str = "kabal-xrd-tabs", **params: Any) -> None:
        super().__init__(**params)
        self._names = [name for name, _obj in tabs]
        self._objects = [obj for _name, obj in tabs]
        self.bar = pn.widgets.RadioButtonGroup(
            options=self._names, value=self._names[0], button_type="default", sizing_mode="stretch_width", margin=0,
            stylesheets=[TAB_BAR_CSS], css_classes=[css],
        )  # fmt: skip
        self.content = pn.Column(self._objects[0], sizing_mode="stretch_width", margin=0)
        self.bar.param.watch(lambda e: setattr(self, "active", self._names.index(e.new)), "value")
        self.param.watch(self._show, "active")

    def _show(self, event: Any) -> None:
        idx = int(event.new or 0)
        if self.bar.value != self._names[idx]:
            self.bar.value = self._names[idx]
        self.content.objects = [self._objects[idx]]


class ProcessingControls:
    """Holder background, Kα2 stripping, baseline, smoothing and normalisation as widgets over one :class:`ProcessingParams`."""

    def __init__(
        self,
        on_change: Callable[[ProcessingParams], None],
        with_background: bool = True,
        badge: debounce.UpdatingBadge | None = None,
        on_background_file: Callable[[str, bytes], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self._on_change = on_change
        self._on_background_file = on_background_file
        #: told when a change cannot be applied (the previous processing stays active): the view shows it as a notification
        self._on_error = on_error
        #: the Savitzky–Golay order the user asked for (the order used may be lower while the window is small)
        self._order_wanted = 3
        self._silent = False
        self._debounce = debounce.Debouncer(
            self._apply, badge
        )  # numeric inputs: one recompute ~400 ms after the last change
        self._params = ProcessingParams()
        self._with_background = with_background
        w = {"margin": (2, 6), "css_classes": ["kabal-xrd-proc"]}
        self.background = pn.widgets.Select(
            name="Holder / capillary background", options={"None": ""}, value="", sizing_mode="stretch_width", **w
        )
        self.bg_scale = pn.widgets.FloatInput(name="Background scale", value=1.0, start=0.0, step=0.05, width=116, **w)
        #: a file dropped here is stored as a scan tagged "Background (holder/capillary)" and chosen as the background
        self.bg_upload = pn.widgets.FileInput(name="", accept=".xy,.dat,.xye,.txt,.csv,.raw,.xrdml", multiple=False, sizing_mode="stretch_width", margin=(2, 6),
                                              css_classes=["kabal-xrd-bg-upload"])  # fmt: skip
        self.bg_note = pn.pane.HTML("", margin=(0, 6), styles={"font-size": "12px"}, css_classes=["kabal-xrd-bg-note"])
        self.bg_upload.param.watch(self._background_uploaded, "value")
        self.strip = pn.widgets.Checkbox(name="Remove Kα2 (Rachinger)", value=False, **w)
        self.ka2_ratio = pn.widgets.FloatInput(
            name="Kα2/Kα1 ratio (blank = scan value)",
            value=None,
            start=0.0,
            end=1.0,
            step=0.05,
            sizing_mode="stretch_width",
            **w,
        )
        self.baseline = pn.widgets.Select(
            name="Baseline", options=BASELINE_LABELS, value="none", sizing_mode="stretch_width", **w
        )
        self.poly_order = pn.widgets.IntInput(name="Polynomial order", value=3, start=0, end=10, width=116, **w)
        self.snip_iter = pn.widgets.IntInput(name="SNIP iterations", value=60, start=1, end=2000, width=116, **w)
        self.arpls_lambda = pn.widgets.FloatInput(name="arPLS λ", value=1e5, start=1e-6, width=116, **w)
        self.arpls_ratio = pn.widgets.FloatInput(
            name="arPLS ratio", value=1e-3, start=1e-9, end=0.5, step=1e-3, width=116, **w
        )
        self.smooth = pn.widgets.Checkbox(name="Smooth (Savitzky–Golay)", value=False, **w)
        # the arrows step the window by 2 through odd values only; the order's arrows stop at window − 2
        self.smooth_window = pn.widgets.IntInput(
            name="Window (points, odd)", value=11, start=SMOOTH_WINDOW_MIN, end=SMOOTH_WINDOW_MAX, step=2, width=116, **w
        )
        self.smooth_order = pn.widgets.IntInput(
            name="Order", value=3, start=SMOOTH_ORDER_MIN, end=smoothing_order_end(11), width=116, **w
        )
        self.normalise = pn.widgets.Select(
            name="Normalise to", options=NORMALISE_LABELS, value="none", sizing_mode="stretch_width", **w
        )
        self.norm_peak = pn.widgets.FloatInput(
            name="Peak position (°2θ)", value=None, start=0.0, end=180.0, step=0.1, sizing_mode="stretch_width", **w
        )
        self.message = pn.pane.HTML(
            "", margin=(2, 6), styles={"color": "#b91c1c", "font-size": "12px"}, css_classes=["kabal-xrd-proc-msg"]
        )
        #: one small muted note per section, under its fields: what was corrected to a usable value (hidden when nothing was)
        self.hints = {
            key: pn.pane.HTML("", margin=(0, 6), styles={"font-size": "12px", "color": "#5b5e64"}, css_classes=[f"kabal-xrd-{key}-hint"], visible=False)
            for key in ("instrument", "baseline", "norm")
        }  # fmt: skip
        for wd in (self.background, self.bg_scale, self.strip, self.ka2_ratio, self.baseline, self.poly_order, self.snip_iter,
                   self.arpls_lambda, self.arpls_ratio, self.smooth, self.smooth_window, self.smooth_order, self.normalise, self.norm_peak):  # fmt: skip
            wd.param.watch(self._changed, "value")
        # the stages as titled sections: the Processing tab places them (the baseline one beside its comparison plot)
        self.sec_instrument = section_card(
            "Instrument & background", *([self.background, self.bg_scale, self.bg_note, pn.pane.HTML("<div style='font-size:12px; color:#64748b;'>Or add a background file (stored as “Background (holder/capillary)”):</div>", margin=(0, 6)), self.bg_upload] if with_background else []), self.strip, self.ka2_ratio, self.hints["instrument"], css="kabal-xrd-sec-instrument"
        )  # fmt: skip
        self.sec_baseline = section_card(
            "Baseline", self.baseline, pn.Row(self.poly_order, self.snip_iter, margin=0), pn.Row(self.arpls_lambda, self.arpls_ratio, margin=0),
            self.hints["baseline"], css="kabal-xrd-sec-baseline", open=True,
        )  # fmt: skip
        self.smooth_hint = pn.pane.HTML(
            "",
            margin=(0, 6),
            styles={"font-size": "12px", "color": "#5b5e64"},
            css_classes=["kabal-xrd-smooth-hint"],
            visible=False,
        )
        self.sec_smooth = section_card(
            "Smoothing",
            self.smooth,
            pn.Row(self.smooth_window, self.smooth_order, margin=0),
            self.smooth_hint,
            css="kabal-xrd-sec-smooth",
            summary=lambda: (
                f"Savitzky–Golay, window {self.smooth_window.value}, order {self.smooth_order.value}"
                if self.smooth.value
                else "Off"
            ),
        )
        self.sec_norm = section_card("Normalisation", self.normalise, self.norm_peak, self.hints["norm"], css="kabal-xrd-sec-norm")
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

    def set_count_time(self, seconds: float | None) -> None:
        """"Counts per second" is offered only when the scan has a counting time (the tooltip says why it is disabled)."""
        self.normalise.disabled_options = [] if seconds else ["cps"]
        self.normalise.description = PROC_NORM_TIP if seconds else f"{PROC_NORM_TIP} — set the counting time (s per point) in the scan's properties"

    def set_params(self, p: ProcessingParams) -> None:
        """Show ``p`` in the controls (no callback)."""
        self._silent = True
        try:
            if self._with_background:
                self.background.value = (
                    p.background_scan_id or ""
                    if (p.background_scan_id or "") in self.background.options.values()
                    else ""
                )
            self.bg_scale.value = p.background_scale
            self.strip.value = p.strip_ka2
            self.ka2_ratio.value = p.ka2_ratio
            self.baseline.value = p.baseline
            self.poly_order.value = p.poly_order
            self.snip_iter.value = p.snip_iterations
            self.arpls_lambda.value = p.arpls_lambda
            self.arpls_ratio.value = p.arpls_ratio
            self.smooth.value = p.smooth
            self._order_wanted = p.smooth_order
            shown_w, shown_o = valid_smoothing(p.smooth_window, p.smooth_order)
            self.smooth_order.end = smoothing_order_end(shown_w)
            self.smooth_window.value = shown_w
            self.smooth_order.value = shown_o
            self.normalise.value = p.normalise
            self.norm_peak.value = p.norm_peak_two_theta
        finally:
            self._silent = False
        self._params = p
        self.message.object = ""
        # a recipe stored before the window minimum of 5 (window 3) is shown as the nearest usable pair and said so
        legacy = (
            f"The stored smoothing {p.smooth_window}/{p.smooth_order} is below the allowed range: the fields show "
            f"{shown_w}/{shown_o}, used from your next change."
            if p.smooth and (shown_w, shown_o) != (p.smooth_window, p.smooth_order) else ""
        )  # fmt: skip
        self.smooth_hint.object, self.smooth_hint.visible = legacy, bool(legacy)
        for pane in self.hints.values():
            pane.object, pane.visible = "", False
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
        """The processing the controls describe, every field brought to a usable value (see :meth:`_coerced`)."""
        return self._coerced()[0]

    def _coerced(self) -> tuple[ProcessingParams, dict[str, list[str]]]:
        """``(params, notes)``: the fields as :class:`ProcessingParams`, each one clamped or rounded to the nearest usable value
        instead of rejecting the whole change. ``notes`` maps a section (``instrument``, ``baseline``, ``smooth``, ``norm``) to what
        was corrected in it, for the small hint under its fields."""
        notes: dict[str, list[str]] = {"instrument": [], "baseline": [], "smooth": [], "norm": []}

        def clamp(value: float | None, lo: float, hi: float, default: float, label: str, section: str, as_int: bool = False) -> Any:
            if value is None or not math.isfinite(float(value)):
                return int(default) if as_int else float(default)
            v = round(float(value)) if as_int else float(value)
            got = min(max(v, lo), hi)
            got = int(got) if as_int else float(got)
            if got != v:
                notes[section].append(f"{label} {_num(v)} → {_num(got)}")
            return got

        bg_scale = clamp(self.bg_scale.value, 0.0, math.inf, 1.0, "background scale", "instrument")
        ka2 = None if self.ka2_ratio.value is None else clamp(self.ka2_ratio.value, 0.0, 1.0, 0.5, "Kα2/Kα1 ratio", "instrument")
        poly = clamp(self.poly_order.value, 0, 10, 3, "polynomial order", "baseline", as_int=True)
        snip = clamp(self.snip_iter.value, 1, 2000, 60, "SNIP iterations", "baseline", as_int=True)
        lam = clamp(self.arpls_lambda.value, 1e-6, math.inf, 1e5, "arPLS λ", "baseline")
        ratio = clamp(self.arpls_ratio.value, 1e-9, 0.5, 1e-3, "arPLS ratio", "baseline")
        w, o, smooth_note = self._smoothing_values()
        if smooth_note:
            notes["smooth"].append(smooth_note)
        peak = self.norm_peak.value
        if peak is not None:
            peak = clamp(peak, 0.0, 180.0, 0.0, "peak position", "norm")
        normalise = self.normalise.value
        if normalise == "peak" and peak is None:
            normalise = "none"  # the rest of the recipe still applies
            notes["norm"].append("Enter the peak's 2θ to normalise to it; until then the pattern is not normalised.")
        params = ProcessingParams(
            background_scan_id=(self.background.value or None) if self._with_background else None,
            background_scale=bg_scale,
            strip_ka2=bool(self.strip.value),
            ka2_ratio=ka2,
            baseline=self.baseline.value,
            poly_order=poly,
            snip_iterations=snip,
            arpls_lambda=lam,
            arpls_ratio=ratio,
            smooth=bool(self.smooth.value),
            smooth_window=w,
            smooth_order=o,
            normalise=normalise,
            norm_peak_two_theta=peak,
        )
        return params, notes

    def _smoothing_values(self) -> tuple[int, int, str]:
        """``(window, order, note)`` that Savitzky–Golay will use (:func:`valid_smoothing`): the window rounded to the nearest odd
        value from 5 to 301, the order from 1 to window − 2. The order the user typed is remembered, so it comes back when the window
        grows again. The note says what was corrected (empty when nothing was)."""
        typed_w = self.smooth_window.value
        w, o = valid_smoothing(typed_w, self._order_wanted)
        notes = []
        if typed_w is not None and w != typed_w:
            notes.append(f"window {typed_w} → {w} (odd, {SMOOTH_WINDOW_MIN} to {SMOOTH_WINDOW_MAX})")
        if o != self._order_wanted:
            notes.append(f"order limited to {o} (at most window − 2)")
        return w, o, ("Smoothing uses " + "; ".join(notes) + ".") if notes else ""

    def _show_coerced(self, params: ProcessingParams, notes: dict[str, list[str]]) -> None:
        """Write the values really used back into their fields (no callback), stop the order's arrows at window − 2, and say under
        each section what was corrected."""
        self._silent = True
        try:
            self.smooth_order.end = smoothing_order_end(params.smooth_window)
            for widget, value in (
                (self.smooth_window, params.smooth_window), (self.smooth_order, params.smooth_order),
                (self.bg_scale, params.background_scale), (self.ka2_ratio, params.ka2_ratio), (self.poly_order, params.poly_order),
                (self.snip_iter, params.snip_iterations), (self.arpls_lambda, params.arpls_lambda), (self.arpls_ratio, params.arpls_ratio),
                (self.norm_peak, params.norm_peak_two_theta),
            ):  # fmt: skip
                if widget.value != value:
                    widget.value = value
        finally:
            self._silent = False
        self.smooth_hint.object = " ".join(notes["smooth"])
        self.smooth_hint.visible = bool(notes["smooth"])
        for key, pane in self.hints.items():
            if key == "norm":
                text = " ".join(notes[key])
            else:
                text = f"Using {'; '.join(notes[key])}." if notes[key] else ""
            pane.object = html.escape(text, quote=False)
            pane.visible = bool(text)

    def _sync_smoothing_widgets(self) -> None:
        """Show the corrected values in the fields at once (before the debounced recompute)."""
        self._show_coerced(*self._coerced())

    def _changed(self, event: Any) -> None:
        self._sync_visibility()
        if self._silent:
            return
        if event.obj is self.smooth_order and event.new is not None:
            self._order_wanted = max(int(event.new), SMOOTH_ORDER_MIN)
        self._sync_smoothing_widgets()
        if isinstance(event.obj, (pn.widgets.FloatInput, pn.widgets.IntInput)):
            self._debounce.trigger()
            return
        self._debounce.cancel()
        self._apply()

    def _apply(self) -> None:
        """Apply the controls: every field is first brought to a usable value, so one bad field never blocks the others."""
        p, notes = self._coerced()
        if any(notes.values()):  # else the hints of the last edit stay (the fields already show the corrected values)
            self._show_coerced(p, notes)
        try:
            p.validate()  # a guard only: the coerced values always pass
        except ValueError as exc:
            msg = f"{exc} The previous processing stays active."
            self.message.object = html.escape(msg)
            logger.error("XRD processing not applied although its fields were coerced: %s (%s)", exc, p)
            if self._on_error is not None:
                self._on_error(msg)
            return
        if any(notes.values()):
            logger.info("XRD processing applied with corrected fields: %s", {k: v for k, v in notes.items() if v})
        self.message.object = ""
        self._params = p
        self._on_change(p)


class RefPicker:
    """Reference phases to draw (CIF / peak list of the project's library): a search box and a scrolling list of check boxes.

    ``choice`` holds the ticked phase ids (``options`` = the listed phases); ticked phases stay listed while searching. Each ticked
    phase gets a colour (in the order of the list) and the legend under the list shows it with the phase name.
    """

    def __init__(
        self, on_change: Callable[[list[str]], None] | None = None, title: str = "Reference phases (CIF)"
    ) -> None:
        from kabal.ui.xrd_plots import REFERENCE_COLORS

        self._on_change = on_change
        self._colors = REFERENCE_COLORS
        self._silent = False
        self._all: dict[str, str] = {}  # label -> id (the whole library)
        self.search = pn.widgets.TextInput(
            name=title,
            placeholder="Search phases…",
            sizing_mode="stretch_width",
            margin=0,
            css_classes=["kabal-xrd-cmp-ref-search"],
        )
        self.choice = pn.widgets.CheckBoxGroup(
            name="", options={}, value=[], margin=(4, 0), css_classes=["kabal-xrd-cmp-ref-checks"]
        )
        self.legend = pn.pane.HTML("", margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-ref-legend"])
        self.list = pn.Column(
            self.choice, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-ref-list"],
            styles={"max-height": "230px", "overflow-y": "auto", "border": "1px solid #e3e1dc", "border-radius": "6px", "padding": "2px 8px", "background": "#ffffff"},
        )  # fmt: skip
        self.search.param.watch(lambda _e: self._filter(), "value_input")
        self.choice.param.watch(self._ticked, "value")
        self.box = pn.Column(
            self.search,
            self.list,
            self.legend,
            margin=0,
            sizing_mode="stretch_width",
            css_classes=["kabal-xrd-cmp-refs"],
        )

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
        self.choice = pn.widgets.MultiChoice(
            name=title, options={}, value=[], width=300, margin=(2, 6), css_classes=["kabal-xrd-picker"]
        )
        self.batch = pn.widgets.Select(
            name="Select all of batch",
            options=["—"],
            value="—",
            width=300,
            margin=(2, 6),
            css_classes=["kabal-xrd-batch"],
        )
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
        ids = [
            s.scan_id
            for s in sorted(self._scans, key=lambda s: (s.acquired_at or "", s.name))
            if (s.batch or "") == want
        ]
        self._silent = True
        try:
            self.batch.value = "—"
            self.choice.value = ids
        finally:
            self._silent = False
        self._on_change(ids)


__all__ = ["AXIS_OPTIONS", "BASELINE_METHODS", "ProcessingControls", "RefPicker", "ScanPicker", "ScanStateChips", "TabBar", "WindowNavigator"]


#: Labels of the electrochemical state of an ex-situ scan, in the order of the dropdown (a scan without a branch word stays unknown).
STATE_DROPDOWN = {"Unknown": "unknown", "Pristine": "pristine", "Discharged": "discharged", "Charged": "charged"}


#: a MenuButton drawn as one chip of the scan's metadata line (same size, radius and colours as the HTML chips)
CHIP_MENU_CSS = """
:host { margin: 0 6px 4px 0 !important; }
.bk-btn-group, .bk-btn-group > .bk-btn, .bk-btn { height: 20px !important; min-height: 20px !important; }
.bk-btn { font-size: 12px !important; line-height: 20px !important; padding: 0 8px !important; border-radius: 10px !important;
  border: none !important; background: #edf1f6 !important; color: #1f3a5f !important; box-shadow: none !important; white-space: nowrap; }
.bk-btn:hover { background: #dfe6ee !important; }
.bk-btn .bk-caret, .bk-btn::after { transform: scale(0.75); }
"""
CHIP_MENU_AMBER_CSS = """
.bk-btn { background: #fef3c7 !important; color: #7c4a03 !important; }
.bk-btn:hover { background: #fde68a !important; }
"""
#: the cycle chip's menu; "Other…" shows a small number field for higher cycles
CYCLE_MENU_ITEMS = [f"C{i}" for i in range(1, 11)] + ["Other…"]


class ScanStateChips:
    """The state and the cycle of the open scan as two chips at the end of its metadata line ("· Pristine · C1").

    A chip is amber while its value is unknown or was read from the file name and not confirmed yet. Clicking a chip opens a small
    menu; picking a value stores it at once (``on_state`` / ``on_cycle``) and confirms it, also when it is the value already shown.
    This is the only place where the state and the cycle of one scan are edited."""

    def __init__(self, on_state: Callable[[str], None], on_cycle: Callable[[int], None]) -> None:
        self._on_state, self._on_cycle = on_state, on_cycle
        labels = {v: k for k, v in STATE_DROPDOWN.items()}
        self._state_labels = labels
        self.state_menu = pn.widgets.MenuButton(
            name="Unknown", items=list(STATE_DROPDOWN), button_type="light", margin=0, css_classes=["kabal-xrd-chip-menu", "kabal-xrd-state-chip"],
            stylesheets=[CHIP_MENU_CSS],
        )  # fmt: skip
        self.cycle_menu = pn.widgets.MenuButton(
            name="C1", items=CYCLE_MENU_ITEMS, button_type="light", margin=0, css_classes=["kabal-xrd-chip-menu", "kabal-xrd-cycle-chip"],
            stylesheets=[CHIP_MENU_CSS],
        )  # fmt: skip
        self.cycle_other = pn.widgets.IntInput(
            name="Cycle", value=None, start=1, step=1, width=64, height=24, margin=(0, 6, 4, 0), visible=False,
            css_classes=["kabal-xrd-cycle-other"], stylesheets=[HIDE_FIELD_LABEL_CSS],
        )  # fmt: skip
        self.cycle_other.description = "Cycle (1 = first): type it and press Enter"
        # onlychanged=False: picking the value already shown fires too (it confirms an amber suggestion)
        self.state_menu.param.watch(self._state_clicked, "clicked", onlychanged=False)
        self.cycle_menu.param.watch(self._cycle_clicked, "clicked", onlychanged=False)
        self.cycle_other.param.watch(self._other_typed, "value")
        self._silent = False

    @property
    def objects(self) -> list[Any]:
        return [self.state_menu, self.cycle_menu, self.cycle_other]

    def set(self, state: str, cycle: int, state_pending: bool, cycle_pending: bool) -> None:
        """Show ``state`` / ``cycle`` (amber when unknown or unconfirmed), without calling back."""
        st = state if state in self._state_labels else "unknown"
        self.state_menu.name = self._state_labels[st]
        self.state_menu.stylesheets = [CHIP_MENU_CSS, *([CHIP_MENU_AMBER_CSS] if st == "unknown" or state_pending else [])]
        self.state_menu.description = (
            "State not known yet: click to choose it" if st == "unknown"
            else "State read from the file name, not confirmed: click to change or confirm it" if state_pending
            else "Electrochemical state of the sample: click to change it"
        )  # fmt: skip
        c = max(1, int(cycle or 1))
        self.cycle_menu.name = f"C{c}"
        self.cycle_menu.stylesheets = [CHIP_MENU_CSS, *([CHIP_MENU_AMBER_CSS] if cycle_pending else [])]
        self.cycle_menu.description = (
            "Cycle read from the file name, not confirmed: click to change or confirm it" if cycle_pending
            else "Cycle the scan was taken in (C1 = first): click to change it"
        )  # fmt: skip
        self._silent = True
        try:
            self.cycle_other.value = None
        finally:
            self._silent = False
        self.cycle_other.visible = False

    def _state_clicked(self, event: Any) -> None:
        label = str(event.new or "")
        if label in STATE_DROPDOWN:
            self._on_state(STATE_DROPDOWN[label])

    def _cycle_clicked(self, event: Any) -> None:
        item = str(event.new or "")
        if item == "Other…":
            self.cycle_other.visible = True
            return
        if item.startswith("C") and item[1:].isdigit():
            self.cycle_other.visible = False
            self._on_cycle(int(item[1:]))

    def _other_typed(self, event: Any) -> None:
        if self._silent or not event.new:
            return
        self.cycle_other.visible = False
        self._on_cycle(max(1, int(event.new)))


