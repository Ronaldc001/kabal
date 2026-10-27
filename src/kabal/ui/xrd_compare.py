"""XRD plot types of the Compare view (Phase 11b): overlay, cascade, ex-situ XRD at selected states of charge, heatmap vs potential.

XRD is one more technique, so these types live in Compare's Plot dropdown beside Profile, dQ/dV, EIS...: they appear when the project has
experiments with XRD. Choosing one makes the experiment picker offer only experiments with XRD (``on_restriction``) and replaces the
side panel's cycling controls with this section. Defaults give a usable figure without clicks: patterns normalised to the maximum, an
automatic SNIP baseline (a check box to turn it off), a 10° window. Advanced settings are under ⚙ Options.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import panel as pn

from kabal.core.plotspec import PlotSpec
from kabal.core.xrd.heatmap import LABELS as NORM_LABELS
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd_service import XrdService
from kabal.ui import xrd_render as xr
from kabal.ui.expanded_panel import FLEX_COLUMN, heading
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.xrd_widgets import AXIS_OPTIONS, ProcessingControls, WindowNavigator

logger = logging.getLogger(__name__)

#: Plot dropdown label -> PlotSpec kind
XRD_PLOT_TYPES = {
    "XRD overlay": "xrd_compare", "XRD cascade": "xrd_cascade", "XRD vs state of charge": "xrd_soc", "XRD heatmap vs potential": "xrd_heatmap",
}  # fmt: skip
LABEL_OF_KIND = {v: k for k, v in XRD_PLOT_TYPES.items()}
NORMALISE_CHOICES = {"Maximum": "max", "Area": "area", "None": "none"}
HEATMAP_NORM_CHOICES = {"Area over a common 2θ range": "area", "Maximum": "max", "Internal reference peak": "peak"}
COLOR_SCALES = {"Square root": "sqrt", "Linear": "linear", "Logarithmic": "log"}
SOC_TITLE = "Ex-situ XRD at selected states of charge"


class XrdCompare:
    """State, widgets and figures of the XRD plot types of one ``CompareView``."""

    def __init__(self, host: Any, on_restriction: Callable[[list[str] | None], None]) -> None:
        self.host = host
        self._on_restriction = on_restriction
        self._service: XrdService | None = None
        self._silent = False
        self.plot_type = "XRD cascade"
        w = {"margin": 0, "sizing_mode": "stretch_width"}

        self.scans = pn.widgets.MultiChoice(name="Scans", options={}, value=[], placeholder="Scans of the compared experiments", css_classes=["kabal-xrd-cmp-scans"], **w)
        self.axis = pn.widgets.Select(name="x axis", options=AXIS_OPTIONS, value="2theta", css_classes=["kabal-xrd-axis"], **w)
        self.navigator = WindowNavigator(self._changed)
        self.norm = pn.widgets.Select(name="Normalise patterns to", options=NORMALISE_CHOICES, value="max", css_classes=["kabal-xrd-norm"], **w)
        self.auto_baseline = pn.widgets.Checkbox(name="Auto baseline (SNIP)", value=True, margin=0, css_classes=["kabal-xrd-autobaseline"])
        self.offset = pn.widgets.FloatInput(name="Cascade offset (blank = automatic)", value=None, start=0.0, step=0.1, css_classes=["kabal-xrd-offset"], **w)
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
        self.notes = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-notes"], sizing_mode="stretch_width")
        # advanced
        self.proc = ProcessingControls(self._changed_proc, with_background=False)
        for hidden in (self.proc.baseline, self.proc.normalise, self.proc.norm_peak):
            hidden.visible = False  # the quick controls above own the baseline and the normalisation
        self.options = pn.Card(self.proc.box, title="⚙ Options (processing of every scan)", collapsed=True, sizing_mode="stretch_width", margin=0, css_classes=["kabal-xrd-options-card"])

        for wd in (self.scans, self.axis, self.norm, self.auto_baseline, self.offset, self.log_y, self.grid, self.refs, self.prof_exp, self.prof_cycle,
                   self.prof_dir, self.hm_norm, self.hm_peak, self.hm_scale):  # fmt: skip
            wd.param.watch(self._widget_changed, "value")
        self._cascade_box = pn.Column(self.offset, self.refs, margin=0, sizing_mode="stretch_width", styles=dict(FLEX_COLUMN))
        self._overlay_box = pn.Column(self.log_y, margin=0, sizing_mode="stretch_width")
        self._soc_box = pn.Column(heading(SOC_TITLE + ": voltage profile"), self.prof_exp, self.prof_cycle, self.prof_dir,
                                  margin=0, sizing_mode="stretch_width", styles=dict(FLEX_COLUMN))  # fmt: skip
        self._heatmap_box = pn.Column(heading("Heatmap"), self.hm_norm, self.hm_peak, self.hm_scale, self.hm_note, margin=0, sizing_mode="stretch_width", styles=dict(FLEX_COLUMN))
        self.box = pn.Column(
            heading("XRD"), self.scans, self.axis, pn.Row(self.auto_baseline, self.grid, margin=0), self.norm, self.navigator.row,
            self._overlay_box, self._cascade_box, self._soc_box, self._heatmap_box, self.options, self.notes,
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
        self._overlay_box.visible = k == "xrd_compare"
        self._cascade_box.visible = k in ("xrd_cascade", "xrd_soc")
        self.offset.visible = k == "xrd_cascade"
        self._soc_box.visible = k == "xrd_soc"
        self._heatmap_box.visible = k == "xrd_heatmap"
        self.norm.visible = k != "xrd_heatmap"  # the heatmap has its own, required, normalisation
        self.hm_peak.visible = self.hm_norm.value == "peak"
        self.hm_note.object = (
            "<div style='font-size:12px; color:#9a3412;'>Intensities in the heatmap are <b>relative</b>: every pattern is normalised before "
            "the rows are compared (" + html.escape(NORM_LABELS[self.hm_norm.value]) + ").</div>"
        )  # fmt: skip

    def ensure_synced(self) -> None:
        """Rebuild the scan list when the compared experiments (or the experiments with XRD) changed since the last time."""
        key = (tuple(self.host.selected_experiment_ids), tuple(self.host.selected_scan_ids), tuple(self.experiments_with_xrd()))
        if key != getattr(self, "_key", None):
            self._key = key
            self.sync_scans()

    def sync_scans(self) -> None:
        """Scan list = scans of the compared experiments (selected) + the sample-only entries (offered, not selected)."""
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
        offered_before = getattr(self, "_offered", set())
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
        finally:
            self._silent = False

    # --------------------------------------------------------------------------------------------------------- events

    def _first_wavelength(self) -> Any:
        svc = self.svc
        for sid in self.scans.value:
            scan = svc.store.get_scan(sid) if svc else None
            if scan is not None and scan.has_wavelength:
                return scan.wavelength
        return None

    def _widget_changed(self, _event: Any) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        self.navigator.set_axis(self.axis.value, self._first_wavelength())  # the window width is shown in the unit of the x axis
        self._sync_boxes()
        self._changed()

    def _changed_proc(self, _params: ProcessingParams) -> None:
        self._changed()

    def _changed(self) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        from kabal.ui.busy import run_busy

        run_busy(lambda: self.host.refresh(), label="Updating the XRD plot…")

    # ------------------------------------------------------------------------------------------------------- figures

    def processing(self) -> ProcessingParams:
        """What is applied to every scan: the quick controls (baseline, normalisation) over the ⚙ Options."""
        base = self.proc.read()
        return replace(base, baseline="snip" if self.auto_baseline.value else base.baseline, normalise=self.norm.value, norm_peak_two_theta=None)

    def profile(self) -> dict[str, Any]:
        return {"experiment_id": self.prof_exp.value, "cycle": int(self.prof_cycle.value or 1), "direction": self.prof_dir.value}

    def heatmap_norm(self) -> dict[str, Any]:
        return {"normalise": self.hm_norm.value, "ref_two_theta": self.hm_peak.value, "range": None}

    def figure(self) -> xr.FigureOut:
        """The figure of the active XRD type from the controls (never raises: problems come back as a message figure and notes)."""
        from kabal.ui import xrd_plots as xp

        svc = self.svc
        ids = list(self.scans.value)
        if svc is None or not ids:
            msg = "Choose experiments with XRD in the Library, then pick their scans here." if svc is not None else "Open a project first."
            return xr.FigureOut(xp.message_figure(msg), [msg])
        prm, win, grid, axis = self.processing(), self.navigator.window, bool(self.grid.value), self.axis.value
        k = self.kind
        if k == "xrd_compare":
            out = xr.figure_compare(svc, ids, prm, axis, win, bool(self.log_y.value), grid)
        elif k == "xrd_cascade":
            out = xr.figure_cascade(svc, ids, prm, axis, win, self.offset.value, grid, list(self.refs.value))
        elif k == "xrd_soc":
            out = xr.figure_soc(svc, ids, prm, axis, win, self.profile(), list(self.refs.value), grid)
        else:
            out = xr.figure_heatmap(svc, ids, prm, win, self.heatmap_norm(), self.hm_scale.value, grid)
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
        from kabal.ui.spec_capture import SpecCaptureError

        svc = self.svc
        ids = list(self.scans.value)
        if svc is None or not ids:
            raise SpecCaptureError("Choose at least one XRD scan first.")
        k = self.kind
        display: dict[str, Any] = {"axis": self.axis.value, "window": self.navigator.window, "show_grid": bool(self.grid.value)}
        extra: dict[str, Any] = {}
        if k == "xrd_compare":
            display["log_y"] = bool(self.log_y.value)
        elif k == "xrd_cascade":
            display.update(offset=self.offset.value, references=list(self.refs.value))
        elif k == "xrd_soc":
            display["references"] = list(self.refs.value)
            extra["profile"] = self.profile()
        else:
            display = {"window": self.navigator.window, "color_scale": self.hm_scale.value, "show_grid": bool(self.grid.value)}
            extra["heatmap"] = self.heatmap_norm()
        try:
            return xr.make_spec(svc, k, ids, self.processing(), display, extra, with_provenance=with_provenance)
        except ValueError as exc:
            raise SpecCaptureError(str(exc)) from exc

    def apply_spec(self, spec: PlotSpec) -> list[str]:
        """Show an XRD spec in the controls (the caller selects the experiments and refreshes). Returns notes about what Compare cannot show."""
        notes: list[str] = []
        d, a = spec.display, spec.analysis
        prm = xr.processing_from_dict(a.get("processing"))
        self._silent = True
        try:
            self.sync_scans()
            ids = [r.id for r in spec.experiments if self.svc and self.svc.store.get_scan(r.id)]
            opts = dict(self.scans.options)
            self.scans.value = [i for i in ids if i in opts.values()]
            self.proc.set_params(replace(prm, baseline="none" if prm.baseline == "snip" else prm.baseline, normalise="none"))
            self.auto_baseline.value = prm.baseline == "snip"
            if prm.normalise in NORMALISE_CHOICES.values():
                self.norm.value = prm.normalise
            elif prm.normalise == "peak":
                self.norm.value = "max"
                notes.append("This panel normalises to a reference peak; Compare shows the maximum instead.")
            self.axis.value = d.get("axis", "2theta")
            self.navigator.window = list(d["window"]) if d.get("window") else None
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
            self._sync_boxes()
        finally:
            self._silent = False
        return notes


__all__ = ["LABEL_OF_KIND", "SOC_TITLE", "XRD_PLOT_TYPES", "XrdCompare"]
