"""Small reusable XRD controls: the window navigator, the processing controls and the scan picker (Phase 11)."""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.xrd.geometry import d_to_two_theta, q_to_two_theta
from kabal.core.xrd.model import Wavelength
from kabal.core.xrd.processing import BASELINE_METHODS, ProcessingParams
from kabal.storage.xrd import XrdScan

logger = logging.getLogger(__name__)

DEFAULT_WINDOW_WIDTH = 10.0
BASELINE_LABELS = {"None": "none", "Polynomial": "poly", "SNIP": "snip", "arPLS": "arpls"}
NORMALISE_LABELS = {"None": "none", "Maximum": "max", "Area": "area", "Chosen peak": "peak"}
AXIS_OPTIONS = {"2θ": "2theta", "d (Å)": "d", "Q (Å⁻¹)": "Q"}


class WindowNavigator:
    """Window of ``width`` degrees 2θ with ◀ ▶ stepping, an editable width and a Full range button.

    The window is always in degrees 2θ (whatever the x axis shows), ``None`` = the whole pattern. ``on_change`` is called after
    the user changes it with a button or the width field; :meth:`set_from_axis` takes a zoom done in the plot (no callback,
    the plot already shows it).
    """

    def __init__(self, on_change: Callable[[], None], width: float = DEFAULT_WINDOW_WIDTH) -> None:
        self._on_change = on_change
        self._silent = False
        self.window: list[float] | None = None
        self.data_range: tuple[float, float] = (0.0, 180.0)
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
        self.width_input.param.watch(self._width_changed, "value")
        self.row = pn.Row(
            self.prev_btn, self.width_input, self.next_btn, self.full_btn, self.label,
            align="end", margin=0, css_classes=["kabal-xrd-win-nav"],
        )  # fmt: skip
        self._update_label()

    @property
    def width(self) -> float:
        return float(self.width_input.value or DEFAULT_WINDOW_WIDTH)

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

    def _set(self, window: list[float] | None, notify: bool) -> None:
        self.window = window
        if window is not None:
            self._clamp()
            self._silent = True
            try:
                self.width_input.value = round(self.window[1] - self.window[0], 3)  # type: ignore[index]
            finally:
                self._silent = False
        self._update_label()
        if notify:
            self._on_change()

    def _step(self, direction: int) -> None:
        lo, hi = self.data_range
        w = self.width
        if self.window is None:
            start = lo if direction > 0 else hi - w
            self._set([start, start + w], notify=True)
            return
        cur_w = self.window[1] - self.window[0]
        step = max(cur_w, 0.01)
        start = self.window[0] + direction * step
        self._set([start, start + cur_w], notify=True)

    def _width_changed(self, event: Any) -> None:
        if self._silent or event.new is None:
            return
        w = max(float(event.new), 0.1)
        lo, _hi = self.data_range
        start = self.window[0] if self.window is not None else lo
        self._set([start, start + w], notify=True)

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
            self.width_input.value = round(hi - lo, 3)
        finally:
            self._silent = False
        self._update_label()

    def reset(self) -> None:
        self.window = None
        self._update_label()

    def _update_label(self) -> None:
        lo, hi = self.data_range
        text = f"{self.window[0]:.2f} – {self.window[1]:.2f}°" if self.window is not None else f"full range {lo:.1f} – {hi:.1f}°"
        self.label.object = f"<span>{html.escape(text)}</span>"


class ProcessingControls:
    """Holder background, Kα2 stripping, baseline, smoothing and normalisation as widgets over one :class:`ProcessingParams`."""

    def __init__(self, on_change: Callable[[ProcessingParams], None], with_background: bool = True) -> None:
        self._on_change = on_change
        self._silent = False
        self._params = ProcessingParams()
        self._with_background = with_background
        w = {"margin": (2, 6), "css_classes": ["kabal-xrd-proc"]}
        self.background = pn.widgets.Select(name="Holder / capillary background", options={"None": ""}, value="", sizing_mode="stretch_width", **w)
        self.bg_scale = pn.widgets.FloatInput(name="Background scale", value=1.0, start=0.0, step=0.05, width=116, **w)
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
        self.box = pn.Column(
            *([self.background, self.bg_scale] if with_background else []),
            self.strip, self.ka2_ratio, self.baseline,
            pn.Row(self.poly_order, self.snip_iter, margin=0), pn.Row(self.arpls_lambda, self.arpls_ratio, margin=0),
            self.smooth, pn.Row(self.smooth_window, self.smooth_order, margin=0), self.normalise, self.norm_peak, self.message,
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-proc-box"],
        )  # fmt: skip
        self._sync_visibility()

    @property
    def params(self) -> ProcessingParams:
        return self._params

    def set_background_options(self, scans: list[XrdScan]) -> None:
        """The scans that can serve as holder background (names), keeping the current choice when still available."""
        cur = self.background.value
        opts = {"None": ""} | {f"{s.name} ({s.scan_id})": s.scan_id for s in scans}
        self._silent = True
        try:
            self.background.options = opts
            self.background.value = cur if cur in opts.values() else ""
        finally:
            self._silent = False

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

    def _changed(self, _event: Any) -> None:
        self._sync_visibility()
        if self._silent:
            return
        p = self.read()
        try:
            p.validate()
        except ValueError as exc:
            self.message.object = html.escape(str(exc))
            return
        self.message.object = ""
        self._params = p
        self._on_change(p)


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


__all__ = ["AXIS_OPTIONS", "BASELINE_METHODS", "ProcessingControls", "ScanPicker", "WindowNavigator"]
