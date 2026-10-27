"""XRD plot types of the Compare view (Phase 11b / 11c).

XRD is one more technique, so these types live in Compare's Plot dropdown beside Profile, dQ/dV, EIS...: they appear when the project has
XRD scans. Choosing one makes the experiment picker offer only experiments with XRD (``on_restriction``) and replaces the side panel's
cycling controls with this section.

**No processing tools here.** Each scan is drawn with its own *active processing* (set in the Experiment workspace's Processing tab);
the only per-scan choice is **Raw / Processed**. What Compare does decide is how the patterns are put on one scale (Normalise to) and the
window, which applies to all patterns at once.

Types: cascade (optional reference sticks below), overlay, ex-situ XRD at selected states of charge, heatmap vs potential (ordered by E,
normalisation required), difference vs a reference scan, reflection tracking (position / d, FWHM, area vs E) and, only when the compared
experiments have XRD scans taken during the cycling, operando (heatmap vs time).
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from typing import Any

import panel as pn

from kabal.core.plotspec import PlotSpec
from kabal.core.xrd.heatmap import LABELS as NORM_LABELS
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd_service import XrdService
from kabal.ui import debounce
from kabal.ui import xrd_render as xr
from kabal.ui.expanded_panel import FLEX_COLUMN, heading
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.xrd_widgets import AXIS_OPTIONS, WindowNavigator, section_card

logger = logging.getLogger(__name__)

#: Plot dropdown label -> PlotSpec kind (in the order of the dropdown)
XRD_PLOT_TYPES = {
    "XRD cascade": "xrd_cascade", "XRD overlay": "xrd_compare", "XRD vs state of charge": "xrd_soc",
    "XRD heatmap vs potential": "xrd_heatmap", "XRD difference": "xrd_diff", "XRD reflection tracking": "xrd_peak_track",
    "XRD operando": "xrd_operando",
}  # fmt: skip
#: Offered only when the compared experiments have scans taken during the cycling (see :meth:`XrdCompare.operando_available`)
CONDITIONAL_TYPES = ("XRD operando",)
LABEL_OF_KIND = {v: k for k, v in XRD_PLOT_TYPES.items()}
NORMALISE_CHOICES = {"Maximum": "max", "Area": "area", "None": "none", "As processed in each scan": "scan"}
HEATMAP_NORM_CHOICES = {"Area over a common 2θ range": "area", "Maximum": "max", "Internal reference peak": "peak"}
COLOR_SCALES = {"Square root": "sqrt", "Linear": "linear", "Logarithmic": "log"}
TRACK_X = {"Potential (V)": "potential", "Time (h)": "time", "Scan index": "index"}
OPERANDO_Y = {"Time (h)": "time", "Scan index": "index"}
DATA_CHOICES = {"Processed": "processed", "Raw": "raw"}
SOC_TITLE = "Ex-situ XRD at selected states of charge"

_NUMERIC = (pn.widgets.FloatInput, pn.widgets.IntInput)


class XrdCompare:
    """State, widgets and figures of the XRD plot types of one ``CompareView``."""

    def __init__(self, host: Any, on_restriction: Callable[[list[str] | None], None], badge: debounce.UpdatingBadge | None = None) -> None:
        self.host = host
        self._on_restriction = on_restriction
        self._service: XrdService | None = None
        self._silent = False
        self._offered: set[str] = set()
        self.plot_type = "XRD cascade"
        #: the small "updating…" indicator near the plot (the Compare view puts its pane above the figure)
        self.updating = badge or debounce.UpdatingBadge()
        self._deb = debounce.Debouncer(self._refresh_now, self.updating)
        w = {"margin": 0, "sizing_mode": "stretch_width"}

        self.scans = pn.widgets.MultiChoice(name="Scans", options={}, value=[], placeholder="Scans of the compared experiments", css_classes=["kabal-xrd-cmp-scans"], **w)
        #: scans drawn as measured (the others use their active processing): the per-scan Raw / Processed choice
        self.raw_scans: set[str] = set()
        self._data_rows = pn.Column(margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-data-rows"], styles=dict(FLEX_COLUMN))
        self.axis = pn.widgets.Select(name="x axis", options=AXIS_OPTIONS, value="2theta", css_classes=["kabal-xrd-axis"], **w)
        self.navigator = WindowNavigator(self._changed)
        self.norm = pn.widgets.Select(name="Normalise patterns to", options=NORMALISE_CHOICES, value="max", css_classes=["kabal-xrd-norm"], **w)
        self.offset = pn.widgets.FloatInput(name="Spacing between patterns (blank = automatic)", value=None, start=0.0, step=0.1, css_classes=["kabal-xrd-offset"], **w)
        self.log_y = pn.widgets.Checkbox(name="log y", value=False, margin=0, css_classes=["kabal-xrd-logy"])
        self.grid = pn.widgets.Checkbox(name="grid", value=False, margin=0, css_classes=["kabal-xrd-grid"])
        self.refs = pn.widgets.MultiChoice(name="Reference phases (sticks below the patterns)", options={}, value=[], css_classes=["kabal-xrd-cmp-refs"], **w)
        # state of charge
        self.prof_exp = pn.widgets.Select(name="Voltage profile of experiment", options={}, css_classes=["kabal-xrd-prof-exp"], **w)
        self.prof_cycle = pn.widgets.IntInput(name="Cycle", value=1, start=1, css_classes=["kabal-xrd-prof-cycle"], **w)
        self.prof_dir = pn.widgets.RadioButtonGroup(
            name="Direction", options={"Charge": "charge", "Discharge": "discharge"}, value="charge", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-xrd-prof-dir"], margin=0, sizing_mode="stretch_width",
        )  # fmt: skip
        # heatmap
        self.hm_norm = pn.widgets.Select(name="Heatmap normalisation (required)", options=HEATMAP_NORM_CHOICES, value="area", css_classes=["kabal-xrd-hm-norm"], **w)
        self.hm_peak = pn.widgets.FloatInput(name="Reference reflection (°2θ)", value=None, start=0.0, end=180.0, step=0.1, css_classes=["kabal-xrd-hm-peak"], **w)
        self.hm_scale = pn.widgets.Select(name="Colour scale", options=COLOR_SCALES, value="sqrt", css_classes=["kabal-xrd-hm-scale"], **w)
        self.hm_note = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-hm-note"], sizing_mode="stretch_width")
        # difference
        self.diff_ref = pn.widgets.Select(name="Reference scan (subtracted from the others)", options={}, css_classes=["kabal-xrd-diff-ref"], **w)
        # reflection tracking
        self.trk_center = pn.widgets.FloatInput(name="Reflection near (°2θ)", value=None, start=0.0, end=180.0, step=0.1, css_classes=["kabal-xrd-trk-center"], **w)
        self.trk_window = pn.widgets.FloatInput(name="Fit window (°)", value=1.0, start=0.05, end=20.0, step=0.1, css_classes=["kabal-xrd-trk-window"], **w)
        self.trk_gate = pn.widgets.FloatInput(name="Max. shift between scans (°)", value=0.3, start=0.0, end=10.0, step=0.05, css_classes=["kabal-xrd-trk-gate"], **w)
        self.trk_gap = pn.widgets.IntInput(name="Scans it may be missing", value=2, start=0, end=10, css_classes=["kabal-xrd-trk-gap"], **w)
        self.trk_x = pn.widgets.Select(name="Horizontal axis", options=TRACK_X, value="potential", css_classes=["kabal-xrd-trk-x"], **w)
        # operando
        self.op_y = pn.widgets.Select(name="Vertical axis", options=OPERANDO_Y, value="time", css_classes=["kabal-xrd-op-y"], **w)
        self.op_voltage = pn.widgets.Checkbox(name="Show the voltage profile", value=True, margin=0, css_classes=["kabal-xrd-op-voltage"])
        self.notes = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-notes"], sizing_mode="stretch_width")

        for wd in (self.scans, self.axis, self.norm, self.offset, self.log_y, self.grid, self.refs, self.prof_exp, self.prof_cycle, self.prof_dir,
                   self.hm_norm, self.hm_peak, self.hm_scale, self.diff_ref, self.trk_center, self.trk_window, self.trk_gate, self.trk_gap,
                   self.trk_x, self.op_y, self.op_voltage):  # fmt: skip
            wd.param.watch(self._widget_changed, "value")

        # D1: titled sections, one per job
        self._sec_scans = section_card("Scans", self.scans, self._data_rows, css="kabal-xrd-cmp-sec-scans",
                                       note="Each scan is drawn with its active processing (set in the Experiment's XRD workspace). Raw shows the counts as measured.")  # fmt: skip
        self._sec_axis = section_card("Axis & window", self.axis, self.navigator.row, self.grid, css="kabal-xrd-cmp-sec-axis",
                                      note="The window applies to all patterns at once.")  # fmt: skip
        self._sec_display = section_card("Display", self.norm, self.log_y, self.offset, self.refs, css="kabal-xrd-cmp-sec-display")
        self._sec_soc = section_card(SOC_TITLE + ": voltage profile", self.prof_exp, self.prof_cycle, self.prof_dir, css="kabal-xrd-cmp-sec-soc")
        self._sec_heatmap = section_card("Heatmap", self.hm_norm, self.hm_peak, self.hm_scale, self.hm_note, css="kabal-xrd-cmp-sec-heatmap")
        self._sec_diff = section_card("Difference", self.diff_ref, css="kabal-xrd-cmp-sec-diff",
                                      note="Every other scan minus the reference (for example the pristine one), on the same scale.")  # fmt: skip
        self._sec_track = section_card("Reflection tracking", self.trk_center, self.trk_window, self.trk_gate, self.trk_gap, self.trk_x,
                                       css="kabal-xrd-cmp-sec-track", note="Position (and d), FWHM and area of one reflection against the potential.")  # fmt: skip
        self._sec_operando = section_card("Operando", self.op_y, self.op_voltage, css="kabal-xrd-cmp-sec-operando")
        self.box = pn.Column(
            heading("XRD"), self._sec_scans, self._sec_axis, self._sec_display, self._sec_soc, self._sec_heatmap, self._sec_diff, self._sec_track,
            self._sec_operando, self.notes,
            sizing_mode="stretch_width", margin=0, visible=False, styles=dict(FLEX_COLUMN), css_classes=["kabal-xrd-compare-controls"],
        )  # fmt: skip
        self._sync_boxes()

    # ---------------------------------------------------------------------------------------------------- availability

    @property
    def svc(self) -> XrdService | None:
        cat = self.host.catalog
        if cat is None:
            return None
        if self._service is None or self._service.catalog is not cat:
            self._service = XrdService(cat)
        return self._service

    def experiments_with_xrd(self) -> list[str]:
        cat = self.host.catalog
        return cat.experiments_with_xrd() if cat is not None else []

    def available(self) -> bool:
        """The XRD plot types are offered when the project has XRD scans (linked to an experiment or sample-only)."""
        if self.experiments_with_xrd():
            return True
        svc = self.svc
        return svc is not None and bool(svc.store.list_scans())

    def operando_available(self) -> bool:
        """Some scan of the compared experiments was taken during the cycling (its time lies inside the cycling data)."""
        svc = self.svc
        if svc is None:
            return False
        for eid in self.host.selected_experiment_ids:
            for scan in svc.store.list_scans(experiment_id=eid):
                if svc.time_in_cycling(scan):
                    return True
        return False

    def plot_types(self) -> list[str]:
        """The XRD labels of the Plot dropdown (operando only when it makes sense for the compared experiments)."""
        return [k for k in XRD_PLOT_TYPES if k not in CONDITIONAL_TYPES or (k == "XRD operando" and self.operando_available())]

    def is_active(self) -> bool:
        return self.host.active_one_plot_type in XRD_PLOT_TYPES

    @property
    def kind(self) -> str:
        return XRD_PLOT_TYPES[self.host.active_one_plot_type]

    # ------------------------------------------------------------------------------------------------------------ sync

    def on_type_changed(self) -> None:
        """The Plot dropdown changed: restrict the experiment picker, show the matching controls and rebuild the scan list."""
        self._on_restriction(self.experiments_with_xrd() if self.is_active() else None)
        self._sync_boxes()
        if self.is_active():
            self.sync_scans()

    def _sync_boxes(self) -> None:
        active = self.is_active() if hasattr(self.host, "active_one_plot_type") else False
        self.box.visible = active
        k = XRD_PLOT_TYPES.get(getattr(self.host, "active_one_plot_type", ""), "")
        patterns = k in ("xrd_cascade", "xrd_compare", "xrd_soc", "xrd_diff")
        self._sec_axis.visible = k != "xrd_peak_track"
        self.axis.visible = patterns
        self.navigator.row.visible = k != "xrd_peak_track"
        self._sec_display.visible = patterns
        self.norm.visible = patterns
        self.log_y.visible = k == "xrd_compare"
        self.offset.visible = k in ("xrd_cascade", "xrd_diff")
        self.refs.visible = k in ("xrd_cascade", "xrd_soc")
        self._sec_soc.visible = k == "xrd_soc"
        self._sec_heatmap.visible = k == "xrd_heatmap"
        self._sec_diff.visible = k == "xrd_diff"
        self._sec_track.visible = k == "xrd_peak_track"
        self._sec_operando.visible = k == "xrd_operando"
        self.hm_peak.visible = self.hm_norm.value == "peak"
        self.hm_note.object = (
            "<div style='font-size:12px; color:#9a3412;'>Intensities in the heatmap are <b>relative</b>: every pattern is normalised before "
            "the rows are compared (" + html.escape(NORM_LABELS[self.hm_norm.value]) + "). Rows are ordered by potential; scans without one are left out.</div>"
        )  # fmt: skip

    def ensure_synced(self) -> None:
        """Rebuild the scan list when the compared experiments (or the experiments with XRD) changed since the last time."""
        key = (tuple(self.host.selected_experiment_ids), tuple(self.host.selected_scan_ids), tuple(self.experiments_with_xrd()))
        if key != getattr(self, "_key", None):
            self._key = key
            self.sync_scans()

    def sync_scans(self) -> None:
        """Scan list = scans of the compared experiments (selected) + the sample-only entries (offered; selected when ticked in the Library)."""
        svc = self.svc
        if svc is None:
            return
        exps = [e for e in self.host.selected_experiment_ids if e in set(self.experiments_with_xrd())]
        opts: dict[str, str] = {}
        default: list[str] = []
        for eid in exps:
            exp = self.host.catalog.get_experiment(eid)
            label = self.host._format_experiment_name(exp, eid)
            for s in svc.store.list_scans(experiment_id=eid):
                pot = f" · {s.potential_V:.2f} V" if s.potential_V is not None else ""
                opts[f"{label} · {s.name}{pot}"] = s.scan_id
                default.append(s.scan_id)
        ticked = set(self.host.selected_scan_ids)
        for s in svc.store.list_scans():
            if not s.experiment_id:
                opts[f"Sample · {s.name}"] = s.scan_id
                if s.scan_id in ticked:
                    default.append(s.scan_id)
        offered_before = self._offered
        self._offered = set(opts.values())
        keep = [v for v in self.scans.value if v in opts.values()]
        fresh = [v for v in default if v not in offered_before and v not in keep]  # newly offered scans join the selection
        self._silent = True
        try:
            self.scans.options = opts
            self.scans.value = keep + fresh
            # references and the profile experiment
            refs = svc.store.list_references()
            self.refs.options = {r.name: r.ref_id for r in refs}
            self.refs.value = [v for v in self.refs.value if v in {r.ref_id for r in refs}]
            exp_opts = {self.host._format_experiment_name(self.host.catalog.get_experiment(e), e): e for e in self.host.selected_experiment_ids}
            self.prof_exp.options = exp_opts
            if self.prof_exp.value not in exp_opts.values():
                self.prof_exp.value = next(iter(exp_opts.values()), None)
            self._sync_scan_dependent()
        finally:
            self._silent = False

    def _sync_scan_dependent(self) -> None:
        """Rows of the per-scan Raw / Processed list, the difference reference and the tracking start follow the chosen scans."""
        ids = list(self.scans.value)
        labels = {v: k for k, v in self.scans.options.items()}
        self.raw_scans &= set(ids)
        rows = []
        for sid in ids:
            toggle = pn.widgets.RadioButtonGroup(
                name="", options=DATA_CHOICES, value="raw" if sid in self.raw_scans else "processed", button_type="default", margin=0,
                css_classes=["kabal-xrd-cmp-data"], stylesheets=[TOGGLE_BUTTON_GROUP_CSS],
            )  # fmt: skip
            toggle.param.watch(lambda e, s=sid: self._data_changed(s, e.new), "value")
            short = self._short_label(sid, labels.get(sid, sid))
            label = pn.pane.HTML(
                f"<div style='font-size:12.5px; color:#1c1d1f; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;' title='{html.escape(labels.get(sid, sid), quote=True)}'>"
                f"{html.escape(short)}</div>", margin=0, sizing_mode="stretch_width", min_width=0,
            )  # fmt: skip
            rows.append(pn.Row(label, toggle, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-data-row"], styles={"align-items": "center", "gap": "8px"}))
        self._data_rows.objects = rows
        ref_opts = {labels[s]: s for s in ids if s in labels}
        self.diff_ref.options = ref_opts
        if self.diff_ref.value not in ref_opts.values():
            self.diff_ref.value = next(iter(ref_opts.values()), None)  # the first scan (the order of the Library: pristine first)
        svc = self.svc
        if svc is not None and ids:
            scans = [s for s in (svc.store.get_scan(i) for i in ids) if s is not None]
            if scans:
                self.navigator.set_range(min(float(s.two_theta_min or 0.0) for s in scans), max(float(s.two_theta_max or 180.0) for s in scans))
            if self.trk_center.value is None:
                self.trk_center.value = self._strongest_two_theta(ids[0])

    def _short_label(self, scan_id: str, full: str) -> str:
        """The row label of a scan: its name and potential (the experiment is in the full label, shown as the tooltip)."""
        svc = self.svc
        scan = svc.store.get_scan(scan_id) if svc else None
        if scan is None:
            return full
        pot = f" · {scan.potential_V:.2f} V" if scan.potential_V is not None else ""
        return f"{scan.name}{pot}" + ("" if scan.experiment_id else " (sample)")

    def _strongest_two_theta(self, scan_id: str) -> float | None:
        """A starting guess for the reflection to track: the highest point of the first scan (the user can type another position)."""
        svc = self.svc
        if svc is None:
            return None
        try:
            res = svc.pattern(scan_id, ProcessingParams())
            return round(float(res.two_theta[int(res.final.argmax())]), 2)
        except Exception:  # noqa: BLE001 - only a default for a field
            logger.debug("No default reflection for the tracking")
            return None

    # --------------------------------------------------------------------------------------------------------- events

    def _data_changed(self, scan_id: str, value: str) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        (self.raw_scans.add if value == "raw" else self.raw_scans.discard)(scan_id)
        self._changed()

    def _widget_changed(self, event: Any) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        if event.obj is self.scans:
            self._silent = True
            try:
                self._sync_scan_dependent()
            finally:
                self._silent = False
        if event.obj in (self.axis, self.scans):
            self.navigator.set_axis(self.axis.value, self._first_wavelength())  # the window width is shown in the unit of the x axis
        self._sync_boxes()
        if isinstance(event.obj, _NUMERIC):
            self.updating.show()
            self._deb.trigger()  # ~400 ms after the last change
            return
        self._deb.cancel()
        self._changed()

    def _first_wavelength(self) -> Any:
        svc = self.svc
        for sid in self.scans.value:
            scan = svc.store.get_scan(sid) if svc else None
            if scan is not None and scan.has_wavelength:
                return scan.wavelength
        return None

    def _changed(self) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        self._refresh_now()

    def _refresh_now(self) -> None:
        """Redraw the plot. The change is small, so the figure is redrawn in place (the full-screen busy overlay is not used)."""
        self.host.refresh()

    # ------------------------------------------------------------------------------------------------------- figures

    def selection(self, with_display_norm: bool = True) -> dict[str, ProcessingParams]:
        """Per scan: its active (stored) processing, or none for the scans set to Raw; the display normalisation on top."""
        svc = self.svc
        assert svc is not None
        return xr.scan_selection(
            svc, list(self.scans.value), None, ProcessingParams(), sorted(self.raw_scans),
            self.norm.value if with_display_norm and self.norm.visible else "scan", from_stored=True,
        )  # fmt: skip

    def profile(self) -> dict[str, Any]:
        return {"experiment_id": self.prof_exp.value, "cycle": int(self.prof_cycle.value or 1), "direction": self.prof_dir.value}

    def heatmap_norm(self) -> dict[str, Any]:
        return {"normalise": self.hm_norm.value, "ref_two_theta": self.hm_peak.value, "range": None}

    def tracking(self) -> dict[str, Any]:
        return {"center": float(self.trk_center.value or 28.0), "window_deg": float(self.trk_window.value or 1.0),
                "gate_deg": float(self.trk_gate.value if self.trk_gate.value is not None else 0.3), "max_gap": int(self.trk_gap.value or 0)}  # fmt: skip

    def figure(self) -> xr.FigureOut:
        """The figure of the active XRD type from the controls (never raises: problems come back as a message figure and notes)."""
        from kabal.ui import xrd_plots as xp

        svc = self.svc
        ids = list(self.scans.value)
        if svc is None or not ids:
            msg = "Choose experiments with XRD in the Library, then pick their scans here." if svc is not None else "Open a project first."
            return xr.FigureOut(xp.message_figure(msg), [msg])
        sel, win, grid, axis = self.selection(), self.navigator.window, bool(self.grid.value), self.axis.value
        k = self.kind
        if k == "xrd_compare":
            out = xr.figure_compare(svc, ids, sel, axis, win, bool(self.log_y.value), grid)
        elif k == "xrd_cascade":
            out = xr.figure_cascade(svc, ids, sel, axis, win, self.offset.value, grid, list(self.refs.value))
        elif k == "xrd_soc":
            out = xr.figure_soc(svc, ids, sel, axis, win, self.profile(), list(self.refs.value), grid)
        elif k == "xrd_heatmap":
            out = xr.figure_heatmap(svc, ids, sel, win, self.heatmap_norm(), self.hm_scale.value, grid)
        elif k == "xrd_diff":
            out = xr.figure_diff(svc, ids, sel, self.diff_ref.value, axis, win, self.offset.value, grid)
        elif k == "xrd_peak_track":
            t = self.tracking()
            out = xr.figure_peak_track(svc, ids, sel, t["center"], t["window_deg"], t["gate_deg"], t["max_gap"], self.trk_x.value, grid)
        else:
            out = xr.figure_operando(svc, ids, sel, win, self.op_y.value, self.hm_scale.value, bool(self.op_voltage.value), grid)
        have = set(self.experiments_with_xrd())
        lacking = [self.host._format_experiment_name(self.host.catalog.get_experiment(e), e) for e in self.host.selected_experiment_ids if e not in have]
        if lacking:
            out.notes.append("No XRD scans for: " + ", ".join(lacking) + " (not drawn).")
        self.notes.object = (
            "<ul style='margin:4px 0 0 18px; padding:0; color:#9a3412; font-size:12px;'>" + "".join(f"<li>{html.escape(n)}</li>" for n in out.notes[:8]) + "</ul>"
            if out.notes else ""
        )  # fmt: skip
        return out

    # ----------------------------------------------------------------------------------------------------------- specs

    def to_spec(self, with_provenance: bool = True) -> PlotSpec:
        """The ☆ of the chosen type: scans, the processing each scan has NOW (so the panel keeps looking the same), which are raw."""
        from kabal.ui.spec_capture import SpecCaptureError

        svc = self.svc
        ids = list(self.scans.value)
        if svc is None or not ids:
            raise SpecCaptureError("Choose at least one XRD scan first.")
        k = self.kind
        norm = self.norm.value
        display: dict[str, Any] = {"axis": self.axis.value, "window": self.navigator.window, "show_grid": bool(self.grid.value), "normalise": norm}
        extra: dict[str, Any] = {
            "raw_scans": [i for i in ids if i in self.raw_scans],
            "scan_processing": {i: xr.processing_to_dict(p) for i, p in self.selection(with_display_norm=False).items() if i not in self.raw_scans},
        }  # fmt: skip
        if k == "xrd_compare":
            display["log_y"] = bool(self.log_y.value)
        elif k == "xrd_cascade":
            display.update(offset=self.offset.value, references=list(self.refs.value))
        elif k == "xrd_soc":
            display["references"] = list(self.refs.value)
            extra["profile"] = self.profile()
        elif k == "xrd_diff":
            display["offset"] = self.offset.value
            extra["diff"] = {"reference_scan_id": self.diff_ref.value}
        elif k == "xrd_heatmap":
            display = {"window": self.navigator.window, "color_scale": self.hm_scale.value, "show_grid": bool(self.grid.value)}
            extra["heatmap"] = self.heatmap_norm()
        elif k == "xrd_peak_track":
            display = {"x_mode": self.trk_x.value, "show_grid": bool(self.grid.value)}
            extra["tracking"] = self.tracking()
        else:
            display = {"window": self.navigator.window, "y_mode": self.op_y.value, "color_scale": self.hm_scale.value,
                       "show_voltage": bool(self.op_voltage.value), "show_grid": bool(self.grid.value)}  # fmt: skip
        try:
            return xr.make_spec(svc, k, ids, ProcessingParams(), display, extra, with_provenance=with_provenance)
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc

    def apply_spec(self, spec: PlotSpec) -> list[str]:
        """Show an XRD spec in the controls (the caller selects the experiments and refreshes). Returns notes about what Compare cannot show.

        Compare has no processing tools: it draws each scan with its CURRENT active processing, so a panel made with other processing is
        reported (the panel keeps its own until it is updated)."""
        notes: list[str] = []
        d, a = spec.display, spec.analysis
        self._silent = True
        try:
            self.sync_scans()
            ids = [r.id for r in spec.experiments if self.svc and self.svc.store.get_scan(r.id)]
            opts = dict(self.scans.options)
            self.scans.value = [i for i in ids if i in opts.values()]
            self._sync_scan_dependent()
            self.raw_scans = {i for i in a.get("raw_scans", []) if i in self.scans.value}
            self._sync_scan_dependent()
            stored = {i: self.svc.store.require_scan(i).processing for i in self.scans.value if self.svc} if self.svc else {}
            changed = [
                self.svc.store.require_scan(i).name for i, mine in (a.get("scan_processing") or {}).items()
                if i in stored and xr.processing_from_dict(mine) != stored[i] and self.svc
            ]  # fmt: skip
            if changed:
                notes.append("This panel was made with other processing for: " + ", ".join(changed) + ". Compare shows each scan's current active processing.")
            norm = d.get("normalise", "scan")
            self.norm.value = norm if norm in NORMALISE_CHOICES.values() else "max"
            self.axis.value = d.get("axis", "2theta")
            self.navigator.window = list(d["window"]) if d.get("window") else None
            self.navigator.set_axis(self.axis.value, self._first_wavelength())
            self.grid.value = bool(d.get("show_grid"))
            self.log_y.value = bool(d.get("log_y"))
            self.offset.value = d.get("offset")
            self.refs.value = [r for r in d.get("references", []) if r in self.refs.options.values()]
            if spec.kind == "xrd_soc":
                p = a.get("profile") or {}
                if p.get("experiment_id") in self.prof_exp.options.values():
                    self.prof_exp.value = p["experiment_id"]
                self.prof_cycle.value = int(p.get("cycle") or 1)
                self.prof_dir.value = p.get("direction") or "charge"
            if spec.kind == "xrd_heatmap":
                h = a.get("heatmap") or {}
                self.hm_norm.value = h.get("normalise") or "area"
                self.hm_peak.value = h.get("ref_two_theta")
                self.hm_scale.value = d.get("color_scale", "sqrt")
            if spec.kind == "xrd_diff":
                ref = (a.get("diff") or {}).get("reference_scan_id")
                if ref in self.diff_ref.options.values():
                    self.diff_ref.value = ref
            if spec.kind == "xrd_peak_track":
                t = a.get("tracking") or {}
                self.trk_center.value, self.trk_window.value = t.get("center"), t.get("window_deg", 1.0)
                self.trk_gate.value, self.trk_gap.value = t.get("gate_deg", 0.3), t.get("max_gap", 2)
                self.trk_x.value = d.get("x_mode", "potential")
            if spec.kind == "xrd_operando":
                self.op_y.value = d.get("y_mode", "time")
                self.op_voltage.value = bool(d.get("show_voltage", True))
                self.hm_scale.value = d.get("color_scale", "sqrt")
            self._sync_boxes()
        finally:
            self._silent = False
        return notes


__all__ = ["CONDITIONAL_TYPES", "LABEL_OF_KIND", "SOC_TITLE", "XRD_PLOT_TYPES", "XrdCompare"]
