"""XRD Compare (overlay / cascade of several scans) and Operando (heatmap + voltage profile, reflection tracking) views (Phase 11.7, 11.8)."""

from __future__ import annotations

import logging
from typing import Any

import panel as pn

from kabal.core.xrd.operando import DEFAULT_GATE_DEG, DEFAULT_MAX_GAP, DEFAULT_TRACK_WINDOW_DEG
from kabal.core.xrd.processing import ProcessingParams
from kabal.ui import xrd_render as xr
from kabal.ui.add_to_dashboard import StarButton
from kabal.ui.busy import run_busy
from kabal.ui.xrd_view import XrdContext, notes_html, plot_pane
from kabal.ui.xrd_widgets import AXIS_OPTIONS, ProcessingControls, ScanPicker, WindowNavigator

logger = logging.getLogger(__name__)

COMPARE_MODES = {"Overlay": "overlay", "Cascade": "cascade"}
COLOR_SCALES = {"Linear": "linear", "Square root": "sqrt", "Logarithmic": "log"}
TRACK_X = {"Potential (V)": "potential", "Time (h)": "time", "Scan index": "index"}
Y_MODES = {"Time": "time", "Scan index": "index"}


class XrdCompareView:
    """Several scans overlaid or in a cascade (offset, optional normalisation, labels outside the plot area)."""

    def __init__(self, ctx: XrdContext) -> None:
        self.ctx = ctx
        self._loading = False
        self.processing = ProcessingParams()
        self.picker = ScanPicker(self._selection_changed, "Scans to compare")
        self.mode = pn.widgets.RadioButtonGroup(name="Display", options=list(COMPARE_MODES), value="Overlay", button_type="default", margin=(2, 6), css_classes=["kabal-xrd-cmp-mode"])
        self.axis = pn.widgets.Select(name="x axis", options=AXIS_OPTIONS, value="2theta", width=130, margin=(2, 6), css_classes=["kabal-xrd-axis"])
        self.offset = pn.widgets.FloatInput(name="Cascade offset (blank = automatic)", value=None, start=0.0, step=0.1, width=250, margin=(2, 6), css_classes=["kabal-xrd-offset"])
        self.log_y = pn.widgets.Checkbox(name="log y", value=False, margin=(8, 6), css_classes=["kabal-xrd-logy"])
        self.grid = pn.widgets.Checkbox(name="grid", value=False, margin=(8, 6), css_classes=["kabal-xrd-grid"])
        self.navigator = WindowNavigator(self._render)
        self.proc = ProcessingControls(self._processing_changed, with_background=False)
        for w in (self.mode, self.axis, self.offset, self.log_y, self.grid):
            w.param.watch(self._display_changed, "value")
        self.star = StarButton(self._star_spec, self.ctx.get_hooks)
        self.star.widget.margin = (18, 6, 0, 6)
        self.plot = plot_pane(620)
        self.plot.param.watch(self._relayout, "relayout_data")
        self.notes = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-notes"])
        self.empty = pn.pane.HTML(
            "<div style='color:#64748b; font-size:13px; padding:8px 0;'>Choose two or more scans on the left. Scans measured with different radiation "
            "are drawn against d.</div>", margin=0,
        )  # fmt: skip
        side = pn.Column(
            self.picker.box, self.mode, self.axis, self.offset, pn.Row(self.log_y, self.grid, margin=0),
            pn.Card(self.proc.box, title="Processing (applied to every scan)", collapsed=True, width=340, margin=(6, 0)),
            width=350, margin=(0, 12, 0, 0),
        )  # fmt: skip
        main = pn.Column(
            pn.FlexBox(self.navigator.row, self.star.widget, margin=(0, 0, 4, 0), align_items="flex-end"), self.empty, self.plot, self.notes,
            sizing_mode="stretch_width", margin=0
        )
        self._panel = pn.Row(side, main, sizing_mode="stretch_width", margin=(8, 12), css_classes=["kabal-xrd-compare-view"])

    def panel(self) -> pn.Row:
        return self._panel

    @property
    def svc(self) -> Any:
        return self.ctx.get_service()

    def refresh(self) -> None:
        svc = self.svc
        if svc is None:
            return
        self._loading = True
        try:
            self.picker.set_scans(svc.store.list_scans())
        finally:
            self._loading = False
        self._render()

    def select(self, ids: list[str]) -> None:
        self.picker.set_selected(ids)
        self._render()

    def _selection_changed(self, _ids: list[str]) -> None:
        self._render()

    def _processing_changed(self, params: ProcessingParams) -> None:
        self.processing = params
        self._render()

    def _display_changed(self, _event: Any) -> None:
        self._render()

    def _relayout(self, event: Any) -> None:
        data = event.new or {}
        if any(k.startswith("xaxis") and k.endswith(".autorange") and data[k] for k in data):
            self.navigator.reset()
            return
        keys = [k for k in data if k.startswith("xaxis") and k.endswith(".range[0]")]
        if not keys:
            return
        base = keys[0][: -len("[0]")]
        lo, hi = data.get(f"{base}[0]"), data.get(f"{base}[1]")
        scans = [self.svc.store.get_scan(i) for i in self.picker.selected] if self.svc else []
        if lo is not None and hi is not None and scans and scans[0] is not None:
            self.navigator.set_from_axis(lo, hi, self._axis_used, scans[0].wavelength)

    _axis_used = "2theta"

    def _render(self) -> None:
        svc = self.svc
        ids = self.picker.selected
        if svc is None or self._loading:
            return
        self.empty.visible = len(ids) < 1
        self.plot.visible = len(ids) >= 1
        self.star.refresh()
        if not ids:
            self.notes.object = ""
            return
        try:
            scans = [svc.store.require_scan(i) for i in ids]
            lo = min(float(svc.store.get_scan(s.scan_id).two_theta_min) for s in scans)  # type: ignore[union-attr,arg-type]
            hi = max(float(svc.store.get_scan(s.scan_id).two_theta_max) for s in scans)  # type: ignore[union-attr,arg-type]
            self.navigator.set_range(lo, hi)
            if self.mode.value == "Cascade":
                out = xr.figure_cascade(svc, ids, self.processing, self.axis.value, self.navigator.window, self.offset.value, bool(self.grid.value))
            else:
                out = xr.figure_compare(svc, ids, self.processing, self.axis.value, self.navigator.window, bool(self.log_y.value), bool(self.grid.value))
            self._axis_used = out.axis
            self.plot.object = out.figure
            self.notes.object = notes_html(out.notes)
        except Exception as exc:
            logger.exception("Could not draw the XRD comparison")
            self.ctx.notify("error", f"Could not draw the comparison: {exc}")

    def _star_spec(self, with_provenance: bool) -> Any:
        from kabal.ui.spec_capture import SpecCaptureError

        if self.svc is None or not self.picker.selected:
            raise SpecCaptureError("Choose at least one scan first.")
        kind = "xrd_cascade" if self.mode.value == "Cascade" else "xrd_compare"
        display: dict[str, Any] = {
            "axis": self.axis.value, "window": self.navigator.window, "log_y": bool(self.log_y.value), "show_grid": bool(self.grid.value),
            "offset": self.offset.value,
        }  # fmt: skip
        try:
            return xr.make_spec(self.svc, kind, self.picker.selected, self.processing, display, with_provenance=with_provenance)
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc


class XrdOperandoView:
    """Operando: heatmap (2θ x time / scan index) beside the voltage profile; tracking of one reflection through the series."""

    def __init__(self, ctx: XrdContext) -> None:
        self.ctx = ctx
        self._loading = False
        self.processing = ProcessingParams()
        self.picker = ScanPicker(self._selection_changed, "Scans of the series (in time order)")
        self.y_mode = pn.widgets.Select(name="Vertical axis", options=Y_MODES, value="time", width=150, margin=(2, 6), css_classes=["kabal-xrd-ymode"])
        self.scale = pn.widgets.Select(name="Colour scale", options=COLOR_SCALES, value="sqrt", width=150, margin=(2, 6), css_classes=["kabal-xrd-scale"])
        self.show_v = pn.widgets.Checkbox(name="Voltage profile / potentials", value=True, margin=(8, 6), css_classes=["kabal-xrd-showv"])
        self.grid = pn.widgets.Checkbox(name="grid", value=False, margin=(8, 6))
        self.navigator = WindowNavigator(self._render_map)
        self.proc = ProcessingControls(self._processing_changed, with_background=False)
        self.star_map = StarButton(self._map_spec, self.ctx.get_hooks)
        self.star_map.widget.margin = (18, 6, 0, 6)
        self.map_plot = plot_pane(560)
        self.map_notes = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-notes"])
        # tracking
        self.center = pn.widgets.FloatInput(name="Reflection near 2θ (°)", value=None, start=0.0, end=180.0, step=0.1, width=170, margin=(2, 6), css_classes=["kabal-xrd-track-center"])
        self.t_window = pn.widgets.FloatInput(name="Fit window (°)", value=DEFAULT_TRACK_WINDOW_DEG, start=0.1, end=20.0, step=0.1, width=110, margin=(2, 6))
        self.t_gate = pn.widgets.FloatInput(name="Max. shift between scans (°)", value=DEFAULT_GATE_DEG, start=0.01, end=10.0, step=0.05, width=190, margin=(2, 6))
        self.t_gap = pn.widgets.IntInput(name="Max. missed scans", value=DEFAULT_MAX_GAP, start=0, end=10, width=140, margin=(2, 6))
        self.t_x = pn.widgets.Select(name="Plot against", options=TRACK_X, value="potential", width=150, margin=(2, 6), css_classes=["kabal-xrd-track-x"])
        self.t_btn = pn.widgets.Button(name="Track", button_type="primary", width=90, margin=(18, 6, 0, 6), css_classes=["kabal-xrd-track-btn"])
        self.star_track = StarButton(self._track_spec, self.ctx.get_hooks)
        self.star_track.widget.margin = (18, 6, 0, 6)
        self.track_plot = plot_pane(640)
        self.track_notes = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-notes"])
        for w in (self.y_mode, self.scale, self.show_v, self.grid):
            w.param.watch(lambda _e: self._render_map(), "value")
        self.t_btn.on_click(lambda _e: self._render_track())
        self.t_x.param.watch(lambda _e: self._render_track() if self.track_plot.object is not None else None, "value")
        self.map_empty = pn.pane.HTML(
            "<div style='color:#64748b; font-size:13px;'>Choose the scans of an operando series (two or more). Use “Select all of batch” for a whole series.</div>", margin=0
        )  # fmt: skip
        side = pn.Column(
            self.picker.box, pn.Row(self.y_mode, self.scale, margin=0), pn.Row(self.show_v, self.grid, margin=0),
            pn.Card(self.proc.box, title="Processing (applied to every scan)", collapsed=True, width=340, margin=(6, 0)),
            width=350, margin=(0, 12, 0, 0),
        )  # fmt: skip
        main = pn.Column(
            pn.FlexBox(self.navigator.row, self.star_map.widget, margin=(0, 0, 4, 0), align_items="flex-end"), self.map_empty, self.map_plot, self.map_notes,
            pn.pane.HTML("<div style='font-weight:600; color:#1f3a5f; margin-top:14px;'>Reflection tracking</div>", margin=0),
            pn.FlexBox(self.center, self.t_window, self.t_gate, self.t_gap, self.t_x, self.t_btn, self.star_track.widget, margin=0, align_items="flex-end"),
            self.track_plot, self.track_notes, sizing_mode="stretch_width", margin=0,
        )  # fmt: skip
        self._panel = pn.Row(side, main, sizing_mode="stretch_width", margin=(8, 12), css_classes=["kabal-xrd-operando-view"])

    def panel(self) -> pn.Row:
        return self._panel

    @property
    def svc(self) -> Any:
        return self.ctx.get_service()

    def refresh(self) -> None:
        svc = self.svc
        if svc is None:
            return
        self._loading = True
        try:
            self.picker.set_scans(svc.store.list_scans())
        finally:
            self._loading = False
        self._render_map()

    def select(self, ids: list[str]) -> None:
        self.picker.set_selected(ids)
        self._render_map()

    def _selection_changed(self, ids: list[str]) -> None:
        # keep the scans in time order (the picker keeps the click order, which is not what a series is)
        svc = self.svc
        if svc is not None and len(ids) > 1:
            by_time = sorted(ids, key=lambda i: (svc.store.require_scan(i).acquired_at or "", i))
            if by_time != ids:
                self.picker.set_selected(by_time)
        self._render_map()

    def _processing_changed(self, params: ProcessingParams) -> None:
        self.processing = params
        self._render_map()

    def _render_map(self) -> None:
        svc, ids = self.svc, self.picker.selected
        if svc is None or self._loading:
            return
        self.map_empty.visible = len(ids) < 2
        self.map_plot.visible = len(ids) >= 2
        self.star_map.refresh()
        self.star_track.refresh()
        if len(ids) < 2:
            self.map_notes.object = ""
            return
        scans = [svc.store.require_scan(i) for i in ids]
        self.navigator.set_range(min(float(s.two_theta_min or 0) for s in scans), max(float(s.two_theta_max or 180) for s in scans))
        proc, win, y_mode, scale, show_v, grid = self.processing, self.navigator.window, self.y_mode.value, self.scale.value, bool(self.show_v.value), bool(self.grid.value)

        def _task() -> Any:
            return xr.figure_operando(svc, ids, proc, win, y_mode, scale, show_v, grid)

        def _done(out: Any) -> None:
            self.map_plot.object = out.figure
            self.map_notes.object = notes_html(out.notes)

        if len(ids) > 12:
            run_busy(_task, on_done=_done, label="Building the operando map…")
        else:
            _done(_task())

    def _render_track(self) -> None:
        svc, ids = self.svc, self.picker.selected
        if svc is None:
            return
        if len(ids) < 2:
            self.track_notes.object = notes_html(["Choose at least two scans first."])
            return
        if self.center.value is None:
            self.track_notes.object = notes_html(["Enter the 2θ of the reflection to follow (see the map or the Peaks tab of a scan)."])
            return
        proc = self.processing
        args = (float(self.center.value), float(self.t_window.value or 1.0), float(self.t_gate.value or 0.3), int(self.t_gap.value or 0), self.t_x.value, bool(self.grid.value))

        def _task() -> Any:
            return xr.figure_peak_track(svc, ids, proc, *args)

        def _done(out: Any) -> None:
            self.track_plot.object = out.figure
            self.track_notes.object = notes_html(out.notes)
            self.star_track.refresh()

        run_busy(_task, on_done=_done, label="Tracking the reflection…")

    def _map_spec(self, with_provenance: bool) -> Any:
        from kabal.ui.spec_capture import SpecCaptureError

        if self.svc is None or len(self.picker.selected) < 2:
            raise SpecCaptureError("Choose at least two scans first.")
        display = {"window": self.navigator.window, "y_mode": self.y_mode.value, "color_scale": self.scale.value, "show_voltage": bool(self.show_v.value), "show_grid": bool(self.grid.value)}
        try:
            return xr.make_spec(self.svc, "xrd_operando", self.picker.selected, self.processing, display, with_provenance=with_provenance)
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc

    def _track_spec(self, with_provenance: bool) -> Any:
        from kabal.ui.spec_capture import SpecCaptureError

        if self.svc is None or len(self.picker.selected) < 2:
            raise SpecCaptureError("Choose at least two scans first.")
        if self.center.value is None:
            raise SpecCaptureError("Enter the 2θ of the reflection to track first.")
        tracking = {"center": float(self.center.value), "window_deg": float(self.t_window.value or 1.0), "gate_deg": float(self.t_gate.value or 0.3), "max_gap": int(self.t_gap.value or 0)}
        try:
            return xr.make_spec(self.svc, "xrd_peak_track", self.picker.selected, self.processing, {"x_mode": self.t_x.value, "show_grid": bool(self.grid.value)},
                                {"tracking": tracking}, with_provenance=with_provenance)  # fmt: skip
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc


__all__ = ["XrdCompareView", "XrdOperandoView"]
