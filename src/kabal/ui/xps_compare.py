"""XPS in the Compare view (Phase 14f; design 10.2, 17.5): one region across sample entries (ex-situ states), overlay or stacked,
"Align spectra", and the chemical-state shares by name.

The XPS button of the Plot card opens the last XPS type. The samples are chosen in the XPS controls (a sample entry has no experiment;
the entries linked to the compared experiments are chosen first). Figures come from ``ui/xps_compare_render`` (the Dashboard uses
the same functions), and ☆ stores the settings in a PlotSpec (kinds ``xps_overlay``, ``xps_stack``, ``xps_shares``).
"""

from __future__ import annotations

import html
import logging
from types import SimpleNamespace
from typing import Any

import panel as pn

from kabal.core.plotspec import ExperimentRef, PlotSpec
from kabal.storage.xps import XpsStore
from kabal.ui import xps_compare_render as xr
from kabal.ui.style import SEGMENTED_CSS

logger = logging.getLogger(__name__)

XPS_BUTTON = "XPS"
XPS_PLOT_TYPES = xr.XPS_PLOT_TYPES
SHOW = {"Data": "data", "Data − background": "subtracted"}
NORMS = {"None (counts/s)": "none", "Maximum = 1": "max", "Area = 1": "area"}
TARGETS = {"First sample's peak": "first", "Typed energy": "typed"}
SHARES_X = {"By sample": "samples", "Vs potential": "potential"}
VIEWS = {"Overlay": "XPS overlay", "Stacked": "XPS stacked", "Chemical states": "XPS chemical states"}
HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64;'>{}</div>"
HEAD = "<div style='font-size:13px; font-weight:700; color:#1f3a5f; margin-top:8px;'>{}</div>"


def _num(text: Any) -> float | None:
    from kabal.ui.xps_section import parse_ev

    return parse_ev(text)


class XpsCompare:
    """The XPS controls and figures of the Compare view."""

    def __init__(self, host: Any) -> None:
        self.host = host
        self._silent = False
        self.plot_type = "XPS overlay"
        w = {"sizing_mode": "stretch_width", "margin": (4, 0, 0, 0)}
        #: which XPS plot: sets the Compare plot type (the XPS button opens the last one)
        self.view = pn.widgets.RadioButtonGroup(
            name="View", options=list(VIEWS), value="Overlay", stylesheets=[SEGMENTED_CSS], margin=(0, 0, 8, 0),
            css_classes=["kabal-xps-cmp-view"],
        )  # fmt: skip
        self.view.param.watch(self._on_view, "value")
        #: the chosen samples: the entries ticked in the Library (a hidden holder of the ids; the note below names them)
        self.samples = pn.widgets.MultiChoice(name="XPS samples", options={}, value=[], visible=False, css_classes=["kabal-xps-cmp-samples"], **w)
        self.samples_note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-cmp-ticked"])
        self.line = pn.widgets.Select(name="Region", options=[], css_classes=["kabal-xps-cmp-line"], **w)
        self.show = pn.widgets.RadioButtonGroup(
            name="Show", options=list(SHOW), value="Data", stylesheets=[SEGMENTED_CSS], css_classes=["kabal-xps-cmp-show"],
            margin=(8, 0, 0, 0),
        )  # fmt: skip
        self.norm = pn.widgets.Select(name="Normalise", options=list(NORMS), value="None (counts/s)", css_classes=["kabal-xps-cmp-norm"], **w)
        self.offset = pn.widgets.FloatSlider(
            name="Stack offset (× largest)", start=0.0, end=1.5, step=0.05, value=0.3, css_classes=["kabal-xps-cmp-offset"], **w
        )
        self.align_on = pn.widgets.Checkbox(name="Align spectra on a peak", value=False, margin=(8, 0, 0, 0), css_classes=["kabal-xps-cmp-align"])
        self.align_lo = pn.widgets.TextInput(name="Window from (eV)", placeholder="e.g. 160", width=110, margin=(4, 8, 0, 0),
                                             css_classes=["kabal-xps-cmp-align-lo"])  # fmt: skip
        self.align_hi = pn.widgets.TextInput(name="to (eV)", placeholder="e.g. 163", width=110, margin=(4, 0, 0, 0),
                                             css_classes=["kabal-xps-cmp-align-hi"])  # fmt: skip
        self.align_target = pn.widgets.Select(name="Target", options=list(TARGETS), value="First sample's peak",
                                              css_classes=["kabal-xps-cmp-align-target"], **w)  # fmt: skip
        self.align_eV = pn.widgets.TextInput(name="Target energy (eV)", placeholder="typed energy", width=140, margin=(4, 0, 0, 0),
                                             css_classes=["kabal-xps-cmp-align-ev"])  # fmt: skip
        self.align_box = pn.Column(
            pn.Row(self.align_lo, self.align_hi, margin=0), self.align_target, self.align_eV,
            pn.pane.HTML(HELP.format("Each spectrum's peak in the window (smoothed maximum) is moved onto the target. The shifts are "
                                     "shown in the legend; switching Align off gives back the calibrated spectra. Calibrations, fits "
                                     "and quantification never use these shifts."), margin=(4, 0, 0, 0)),
            margin=0, sizing_mode="stretch_width", visible=False,
        )  # fmt: skip
        self.shares_x = pn.widgets.RadioButtonGroup(
            name="Shares", options=list(SHARES_X), value="By sample", stylesheets=[SEGMENTED_CSS], margin=(8, 0, 0, 0),
            css_classes=["kabal-xps-cmp-shares-x"],
        )  # fmt: skip
        self.grid = pn.widgets.Checkbox(name="Grid", value=False, margin=(8, 0, 0, 0))
        self.notes = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-cmp-notes"])
        self._spectra_part = pn.Column(
            pn.pane.HTML(HEAD.format("Spectra"), margin=0), self.show, self.norm, self.offset, self.align_on, self.align_box,
            margin=0, sizing_mode="stretch_width",
        )  # fmt: skip
        self.box = pn.Column(
            self.view,
            pn.pane.HTML(HEAD.format("XPS samples and region"), margin=0),
            pn.pane.HTML(HELP.format("Tick XPS samples in the Library; each keeps its own calibration, background and fit. "
                                     "Dashed curves are sputtered depth profiles."), margin=(2, 0, 0, 0)),
            self.samples_note, self.samples, self.line, self._spectra_part, self.shares_x, self.grid, self.notes,
            margin=(8, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-compare-box"],
        )  # fmt: skip
        for wd in (self.samples, self.line, self.show, self.norm, self.offset, self.align_on, self.align_lo, self.align_hi,
                   self.align_target, self.align_eV, self.shares_x, self.grid):  # fmt: skip
            wd.param.watch(self._changed, "value")
        self._synced_for: tuple | None = None

    # ------------------------------------------------------------------------------------------------------------ host contract

    @property
    def store(self) -> XpsStore | None:
        cat = getattr(self.host, "catalog", None)
        return XpsStore(cat) if cat is not None else None

    def available(self) -> bool:
        store = self.store
        try:
            return bool(store and store.list_acquisitions())
        except Exception:
            logger.exception("Could not list the XPS samples")
            return False

    def plot_types(self) -> list[str]:
        return list(XPS_PLOT_TYPES)

    @property
    def last_type(self) -> str:
        return self.plot_type if self.plot_type in XPS_PLOT_TYPES else "XPS overlay"

    def is_active(self) -> bool:
        return getattr(self.host, "active_one_plot_type", "") in XPS_PLOT_TYPES

    @property
    def kind(self) -> str:
        return XPS_PLOT_TYPES[self.host.active_one_plot_type]

    def on_type_changed(self) -> None:
        if self.is_active():
            self.plot_type = self.host.active_one_plot_type
            self.ensure_synced()
        self._sync_boxes()

    def _on_view(self, event: Any) -> None:
        if self._silent or not self.is_active():
            return
        target = VIEWS[event.new]
        sel = getattr(self.host, "_one_plot_selector", None)
        if sel is not None and sel.value != target:
            if target not in list(sel.options):
                sel.options = [*sel.options, target]
            sel.value = target  # the Compare view's handler draws it

    def _sync_boxes(self) -> None:
        active = self.is_active()
        self.box.visible = active
        if not active:
            return
        k = self.kind
        short = next(v for v, full in VIEWS.items() if full == self.host.active_one_plot_type)
        if self.view.value != short:
            was, self._silent = self._silent, True
            try:
                self.view.value = short
            finally:
                self._silent = was
        self._spectra_part.visible = k != "xps_shares"
        self.shares_x.visible = k == "xps_shares"
        self.offset.visible = k == "xps_stack"
        self.align_box.visible = bool(self.align_on.value) and k != "xps_shares"
        self.align_eV.visible = self.align_target.value == "Typed energy"

    def ensure_synced(self) -> None:
        """Fill the sample list (every XPS entry of the project, in reaction-path order) and choose the entries linked to the compared
        experiments, else those of their batches, the first time."""
        store = self.store
        if store is None:
            return
        entries = xr.ordered_entries(store, [a.acq_id for a in store.list_acquisitions()])
        opts = {xr.sample_label(store, e, store.main_scope(e.acq_id) == "profile") + f" ({e.acq_id})": e.acq_id for e in entries}
        exps = tuple(getattr(self.host, "selected_experiment_ids", []) or [])
        ticked = [x for x in (getattr(self.host, "selected_xps_ids", []) or []) if x in opts.values()]
        key = (tuple(opts.values()), exps, tuple(ticked))
        if key == self._synced_for:
            return
        self._silent = True
        try:
            self.samples.options = opts
            keep = list(ticked)
            if not keep:  # nothing ticked: the entries linked to the compared experiments, else those of their batches
                linked = [e.acq_id for e in entries if e.experiment_id and e.experiment_id in exps]
                if not linked and exps and getattr(self.host, "catalog", None) is not None:
                    batches = {(self.host.catalog.get_experiment(x) or {}).get("batch") for x in exps}
                    linked = [e.acq_id for e in entries if e.batch and e.batch in batches]
                keep = linked
            self.samples.value = keep
            self.samples_note.object = self._ticked_note(keep, opts, bool(ticked))
            self._fill_lines()
        finally:
            self._silent = False
        self._synced_for = key

    @staticmethod
    def _ticked_note(keep: list[str], opts: dict[str, str], from_ticks: bool) -> str:
        """Which samples are plotted (names), and where they come from."""
        if not keep:
            return "<div class='kabal-xps-cmp-ticked-text' style='font-size:12px; color:#92400e;'>No XPS sample ticked: tick some in the Library.</div>"
        names = {v: k.rsplit(" (", 1)[0] for k, v in opts.items()}
        src = "ticked in the Library" if from_ticks else "linked to the compared experiments (nothing ticked)"
        return (
            f"<div class='kabal-xps-cmp-ticked-text' style='font-size:12px; color:#475569;'>{len(keep)} sample{'s' if len(keep) != 1 else ''} "
            f"{src}: {html.escape(', '.join(names.get(k, k) for k in keep))}</div>"
        )

    def _fill_lines(self) -> None:
        store = self.store
        if store is None:
            return
        lines = xr.line_options(store, list(self.samples.value))
        cur = self.line.value
        self.line.options = lines
        self.line.value = cur if cur in lines else (next((x for x in ("S 2p", "C 1s") if x in lines), lines[0] if lines else None))

    def _changed(self, event: Any) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        if event.obj is self.samples:
            self._silent = True
            try:
                self._fill_lines()
            finally:
                self._silent = False
        self._sync_boxes()
        self.host.refresh()

    # ------------------------------------------------------------------------------------------------------------ settings

    def analysis(self) -> dict[str, Any]:
        lo, hi = _num(self.align_lo.value), _num(self.align_hi.value)
        align = {"mode": "off", "window": None, "target": TARGETS[self.align_target.value], "target_eV": _num(self.align_eV.value)}
        if self.align_on.value and lo is not None and hi is not None and lo != hi:
            align.update(mode="peak", window=[min(lo, hi), max(lo, hi)])
        if self.is_active() and self.kind == "xps_shares":
            return {"samples": list(self.samples.value), "line": self.line.value or "", "x_mode": SHARES_X[self.shares_x.value]}
        return {
            "samples": list(self.samples.value), "line": self.line.value or "", "show": SHOW[self.show.value],
            "normalise": NORMS[self.norm.value], "align": align,
        }  # fmt: skip

    def display(self) -> dict[str, Any]:
        d: dict[str, Any] = {"show_grid": bool(self.grid.value)}
        if self.is_active() and self.kind == "xps_stack":
            d["offset"] = float(self.offset.value)
        return d

    def figure(self) -> Any:
        store = self.store
        if store is None:
            return SimpleNamespace(figure=xr._message("Open a project first."))
        self.ensure_synced()
        a = self.analysis()
        if self.align_on.value and a.get("align", {}).get("mode") != "peak" and self.kind != "xps_shares":
            extra = ["Align: type the window (from / to, eV) to align."]
        else:
            extra = []
        fig, notes = xr.build(store, self.kind, a, self.display())
        all_notes = extra + notes
        self.notes.object = (
            "<div style='font-size:12px; line-height:1.4; color:#92400e;'>" + "<br>".join(html.escape(n) for n in all_notes) + "</div>"
            if all_notes else ""
        )  # fmt: skip
        return SimpleNamespace(figure=fig)

    def to_spec(self, with_provenance: bool = True) -> PlotSpec:
        from kabal.ui.spec_capture import SpecCaptureError

        store = self.store
        ids = list(self.samples.value)
        if store is None or not ids:
            raise SpecCaptureError("Choose at least one XPS sample first.")
        if not self.line.value:
            raise SpecCaptureError("Choose a region first.")
        refs = tuple(ExperimentRef(e.acq_id, e.name) for e in xr.ordered_entries(store, ids))
        analysis = self.analysis()
        analysis["snapshot"] = xr.capture_snapshot(store, self.kind, analysis)  # the panel renders as saved, not as the fits are later
        return PlotSpec(kind=self.kind, experiments=refs, analysis=analysis, display=self.display())

    def apply_spec(self, spec: PlotSpec) -> list[str]:
        """Show an XPS spec: its samples, region and settings (samples that no longer exist are noted)."""
        store = self.store
        notes = []
        present = [r.id for r in spec.experiments if store is not None and store.get(r.id) is not None]
        self.host.selected_xps_ids = list(present)  # the plot's samples are the spec's (as if ticked)
        self._synced_for = None
        self.ensure_synced()
        a, d = spec.analysis, spec.display
        notes += [f"XPS sample {r.id} no longer exists" for r in spec.experiments if r.id not in present]
        self._silent = True
        try:
            self.samples.value = present
            self.host.selected_xps_ids = list(present)
            self.samples_note.object = self._ticked_note(present, {f"{r.name or r.id} ({r.id})": r.id for r in spec.experiments}, True)
            self._fill_lines()
            if a.get("line") in self.line.options:
                self.line.value = a["line"]
            inv = {v: k for k, v in SHOW.items()}
            self.show.value = inv.get(a.get("show", "data"), "Data")
            self.norm.value = {v: k for k, v in NORMS.items()}.get(a.get("normalise", "none"), "None (counts/s)")
            al = a.get("align") or {}
            self.align_on.value = al.get("mode") == "peak"
            win = al.get("window") or [None, None]
            self.align_lo.value = "" if win[0] is None else f"{win[0]:g}"
            self.align_hi.value = "" if win[1] is None else f"{win[1]:g}"
            self.align_target.value = {v: k for k, v in TARGETS.items()}.get(al.get("target", "first"), "First sample's peak")
            self.align_eV.value = "" if al.get("target_eV") is None else f"{al['target_eV']:g}"
            self.shares_x.value = {v: k for k, v in SHARES_X.items()}.get(a.get("x_mode", "samples"), "By sample")
            self.offset.value = float(d.get("offset", 0.3))
            self.grid.value = bool(d.get("show_grid"))
        finally:
            self._silent = False
        self.plot_type = xr.XPS_KIND_LABELS[spec.kind]
        return notes


__all__ = ["XPS_BUTTON", "XPS_PLOT_TYPES", "XpsCompare"]
