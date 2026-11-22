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

from kabal.core import plot_text as ptx
from kabal.core.plotspec import ExperimentRef, PlotSpec
from kabal.core.xps import analyses as an
from kabal.core.xps.calibrate_many import (
    C1S_SOURCE_ID,
    INTERNAL_SOURCE_ID,
    CalibrationSource,
    PlanRow,
    c1s_source,
    internal_source,
    preset_source,
)
from kabal.core.xps.calibration import DEFAULT_C1S_EV
from kabal.core.xps.compare import default_window
from kabal.storage.xps import XpsStore, XpsStoreError
from kabal.ui import xps_compare_render as xr
from kabal.ui.style import SEGMENTED_CSS
from kabal.ui.xps_calibration_check import CalibrationCheck
from kabal.ui.xps_fit_templates import FitTemplateBox
from kabal.ui.xps_fit_transfer import FitTransferBox

logger = logging.getLogger(__name__)

XPS_BUTTON = "XPS"
XPS_PLOT_TYPES = xr.XPS_PLOT_TYPES
SHOW = {"Data": "data", "Data − background": "subtracted"}
NORMS = {"None (counts/s)": "none", "Maximum = 1": "max", "Area = 1": "area"}
TARGETS = {"First sample's peak": "first", "Typed energy": "typed"}
X_ORDERS = xr.X_ORDERS
PATH_DIRECTIONS = xr.PATH_DIRECTIONS
Y_MODES = xr.Y_MODES
VIEWS = {"Overlay": "XPS overlay", "Stacked": "XPS stacked", "Chemical states": "XPS chemical states"}
SELECT_HELPER = "align-select-helper"
HELP = "<div style='font-size:12px; line-height:1.35; color:#5b5e64;'>{}</div>"
OUTLINE = """
.bk-btn { height: 32px !important; padding: 0 12px !important; font-size: 13px !important; font-weight: 600 !important; background: #ffffff !important;
  color: #1f3a5f !important; border: 1px solid #8a8f98 !important; border-radius: 6px !important; box-shadow: none !important; }
.bk-btn:hover { background: #f1f5f9 !important; }
"""
PRIMARY = """
.bk-btn { height: 32px !important; padding: 0 12px !important; font-size: 13px !important; font-weight: 700 !important; background: #1f3a5f !important;
  color: #ffffff !important; border: 1px solid #1f3a5f !important; border-radius: 6px !important; box-shadow: none !important; }
.bk-btn:hover { background: #2a4a75 !important; }
"""
HEAD = "<div style='font-size:13px; font-weight:700; color:#1f3a5f; margin-top:8px;'>{}</div>"
PRIMARY_LABEL = "★ Primary analysis of each sample"
#: the chart of "Chemical states" (2026-11-21, third round; PlotSpec display ``chart``)
CHARTS = {"Bars": "bars", "Lines": "lines"}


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
        #: 2026-11-22: only spectra at one pass energy are drawn (each sample's copy at that PE, whatever the sample view uses)
        self.pe = pn.widgets.Select(name="Pass energy", options={}, css_classes=["kabal-xps-cmp-pe"], **w)
        self.pe_banner = pn.pane.HTML("", margin=(6, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-cmp-pe-banner"])
        #: named analyses (2026-11-21): the ★ primary analysis of each sample, or the analysis of one name in every sample
        self.analysis_sel = pn.widgets.Select(name="Analysis", options={PRIMARY_LABEL: ""}, value="", css_classes=["kabal-xps-cmp-analysis"],
                                              description="Which analysis of each sample is drawn (and calibrated by Calibrate all)", **w)  # fmt: skip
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
            pn.pane.HTML(HELP.format("Each spectrum's peak in the window (smoothed maximum) is moved onto the target. The window starts "
                                     "around the strongest peak of the spectra (± 2 eV); type it in any order, or drag a window on the "
                                     "plot. The shifts are shown in the legend; switching Align off gives back the calibrated spectra. "
                                     "Align only changes this plot: for a real calibration use Calibrate all ticked samples."), margin=(4, 0, 0, 0)),
            margin=0, sizing_mode="stretch_width", visible=False,
        )  # fmt: skip
        # ---- Calibrate all ticked samples: a real, stored calibration (preview first, then apply)
        self.cal_source = pn.widgets.Select(name="Reference", options={}, css_classes=["kabal-xps-cmp-cal-source"], **w)
        self.cal_c1s_ev = pn.widgets.TextInput(name="C 1s reference (eV)", value=f"{DEFAULT_C1S_EV:g}", width=140, margin=(4, 0, 0, 0),
                                               css_classes=["kabal-xps-cmp-cal-c1s"])  # fmt: skip
        # "Internal peak" (2026-11-21): a region present in the ticked samples and the binding energy typed for its peak
        self.cal_internal_line = pn.widgets.Select(name="Peak in region", options={}, css_classes=["kabal-xps-cmp-cal-int-line"], **w)
        self.cal_internal_ev = pn.widgets.TextInput(name="Reference (eV)", value="", placeholder="BE of the peak, eV", width=140,
                                                    margin=(4, 0, 0, 0), css_classes=["kabal-xps-cmp-cal-int-ev"])  # fmt: skip
        self.cal_presets_note = pn.pane.HTML("", margin=(2, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-cmp-cal-presets-note"])
        self.cal_preview_btn = pn.widgets.Button(name="Preview…", margin=(8, 8, 0, 0), stylesheets=[OUTLINE], css_classes=["kabal-xps-cmp-cal-preview"])
        self.cal_apply_btn = pn.widgets.Button(name="Apply", margin=(8, 8, 0, 0), visible=False, stylesheets=[PRIMARY],
                                               css_classes=["kabal-xps-cmp-cal-apply"])  # fmt: skip
        self.cal_cancel_btn = pn.widgets.Button(name="Cancel", margin=(8, 0, 0, 0), visible=False, stylesheets=[OUTLINE],
                                                css_classes=["kabal-xps-cmp-cal-cancel"])  # fmt: skip
        self.cal_table = pn.pane.HTML("", margin=(8, 0, 0, 0), sizing_mode="stretch_width", css_classes=["kabal-xps-cmp-cal-table"])
        self.cal_box = pn.Column(
            pn.pane.HTML(HEAD.format("Calibrate all ticked samples"), margin=0),
            pn.pane.HTML(HELP.format("A real calibration of each ticked sample (it changes backgrounds, fits and quantification), unlike "
                                     "Align spectra. Each sample's own peak of the reference line is moved to the reference energy. "
                                     "Undo a sample from its calibration chip (Experiment view ▸ XPS ▸ Undo last calibration)."),
                         margin=(2, 0, 0, 0)),
            self.cal_source, self.cal_presets_note, self.cal_c1s_ev, self.cal_internal_line, self.cal_internal_ev, pn.FlexBox(self.cal_preview_btn, self.cal_apply_btn, self.cal_cancel_btn, margin=0, flex_wrap="wrap"), self.cal_table,
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-cmp-cal-box"],
        )  # fmt: skip
        #: 2026-11-22: one row per ticked sample (method, reference line, shift, calibrated position, FWHM, PE, file), amber flags
        self.cal_check = CalibrationCheck(lambda: self.store.calibration_check(list(self.samples.value)) if self.store else ([], {}),
                                          css="kabal-xps-cmp-calcheck")  # fmt: skip
        self._plan: list[PlanRow] = []
        self._plan_source: CalibrationSource | None = None
        self.cal_preview_btn.on_click(lambda _e: self._preview_calibration())
        self.cal_apply_btn.on_click(lambda _e: self._apply_calibration())
        self.cal_cancel_btn.on_click(lambda _e: self._clear_plan())
        self.cal_source.param.watch(lambda _e: self._clear_plan(), "value")
        self.cal_source.param.watch(lambda _e: self._sync_boxes(), "value")
        for wd in (self.cal_internal_line, self.cal_internal_ev, self.cal_c1s_ev):
            wd.param.watch(lambda _e: self._clear_plan(), "value")
        # ---- 2026-11-21 (third round): Apply this fit model to ticked samples (the region chosen above, the model of one sample)
        self.fit_src = pn.widgets.Select(name="Model from", options={}, css_classes=["kabal-xps-cmp-transfer-src"], **w)
        self.transfer = FitTransferBox(self._transfer_ctx, after=lambda: self.host.refresh(), source_text="the sample chosen in Model from",
                                       css="kabal-xps-cmp-transfer")  # fmt: skip
        self.transfer.panel.insert(2, self.fit_src)
        self.fit_src.param.watch(lambda _e: self._refresh_transfer(), "value")
        self.line.param.watch(lambda _e: self._refresh_transfer(), "value")
        self.pe.param.watch(lambda _e: self._refresh_transfer(), "value")
        # ---- round 1122c: fit templates of the region chosen above, applied to the ticked samples
        self.templates = FitTemplateBox(self._template_ctx, after=lambda: self.host.refresh(), can_save=False, css="kabal-xps-cmp-templates")
        self.line.param.watch(lambda _e: self.templates.refresh(), "value")
        # ---- "Chemical states" (2026-11-21): the x order of the samples, the y quantity, the sample labels
        self.x_order = pn.widgets.Select(name="X order", options=list(X_ORDERS), value="Reaction path", css_classes=["kabal-xps-cmp-x-order"], **w)
        self.reverse = pn.widgets.Checkbox(name="Reverse axis", value=False, margin=(4, 0, 0, 0), css_classes=["kabal-xps-cmp-reverse"])
        self.path_dir = pn.widgets.Select(name="Reaction path", options=list(PATH_DIRECTIONS), value="Pristine → Discharge → Charge",
                                          css_classes=["kabal-xps-cmp-path-dir"], **w)  # fmt: skip
        self.y_mode = pn.widgets.Select(name="Y", options=list(Y_MODES), value="% of region", css_classes=["kabal-xps-cmp-y-mode"],
                                        description="% of region: each state's share of the fitted region. Relative: each state's area ÷ "
                                        "the area of a component of the region or of another line (±1σ)", **w)  # fmt: skip
        self.y_ref = pn.widgets.Select(name="Reference", options={}, css_classes=["kabal-xps-cmp-y-ref"], **w)
        #: the sample labels of the x axis: part of the plot's look (Style ▸ Titles & labels holds the same setting and the typed labels)
        self.chart = pn.widgets.RadioButtonGroup(
            name="Chart", options=list(CHARTS), value="Bars", stylesheets=[SEGMENTED_CSS], margin=(8, 0, 0, 0),
            css_classes=["kabal-xps-cmp-chart"],
        )  # fmt: skip
        # round 1122c: how a state missing from a fitted sample is drawn, its upper bound, and one model for the series
        self.missing = pn.widgets.RadioButtonGroup(
            name="Missing values", options=list(xr.MISSING_MODES), value="n.d.", stylesheets=[SEGMENTED_CSS], margin=(8, 0, 0, 0),
            css_classes=["kabal-xps-cmp-missing"],
            description="A state not in a fitted sample's final fit: n.d. = drawn at 0, hollow, no error bar (its upper bound on hover "
            "when a fit template dropped it); Gap = nothing drawn; Connect over gaps = a dashed segment across the gap. A sample whose "
            "region is missing or not fitted is never drawn.",
        )  # fmt: skip
        self.show_bound = pn.widgets.Checkbox(name="Show upper bound", value=False, margin=(4, 0, 0, 0), css_classes=["kabal-xps-cmp-show-bound"])
        self.models_btn = pn.widgets.Button(name="Apply a template to all", button_type="light", margin=(4, 0, 0, 0), visible=False,
                                            css_classes=["kabal-xps-cmp-models-btn"])  # fmt: skip
        self.models_btn.on_click(lambda _e: self._apply_template_to_all())
        self.label_mode = pn.widgets.Select(name="Sample labels", options=ptx.LABEL_MODE_LABELS, value=ptx.DEFAULT_LABEL_MODE,
                                            css_classes=["kabal-xps-cmp-label-mode"], **w)  # fmt: skip
        self.label_mode.param.watch(lambda e: None if self._silent else self._label_mode_changed(e.new), "value")
        self.shares_part = pn.Column(
            pn.pane.HTML(HEAD.format("Chemical states"), margin=0), self.chart,
            pn.pane.HTML("<b style='font-size:12.5px;'>Missing values</b>", margin=(6, 0, 0, 0)), self.missing, self.show_bound,
            self.models_btn, self.x_order, self.reverse, self.path_dir, self.y_mode,
            self.y_ref,
            self.label_mode, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xps-cmp-shares"],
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
            self.samples_note, self.samples, pn.Row(self.line, self.pe, margin=0, sizing_mode="stretch_width"), self.pe_banner,
            self.analysis_sel, self._spectra_part, self.shares_part, self.cal_box, self.cal_check.panel,
            self.templates.panel, self.transfer.panel, self.grid, self.notes,
            margin=(8, 0, 0, 0), sizing_mode="stretch_width", visible=False, css_classes=["kabal-xps-compare-box"],
        )  # fmt: skip
        for wd in (self.samples, self.line, self.pe, self.analysis_sel, self.show, self.norm, self.offset, self.align_on, self.align_lo, self.align_hi,
                   self.align_target, self.align_eV, self.x_order, self.reverse, self.path_dir, self.y_mode, self.y_ref, self.grid,
                   self.chart, self.missing, self.show_bound):  # fmt: skip
            wd.param.watch(self._changed, "value")
        self._synced_for: tuple | None = None
        #: True while the Align window is the one suggested from the spectra (not typed or dragged by the user)
        self._auto_window = True
        self._watched_pane: Any = None

    # ------------------------------------------------------------------------------------------------------------ host contract

    @property
    def store(self) -> XpsStore | None:
        """The samples as the chosen analysis shows them (the ★ primary of each sample unless an analysis name is chosen)."""
        cat = getattr(self.host, "catalog", None)
        return XpsStore(cat, analysis=(self.analysis_sel.value or an.PRIMARY)) if cat is not None else None

    def _fill_analyses(self, store: XpsStore) -> None:
        """★ primary, then every analysis name found in the chosen samples (with how many have it)."""
        ids = list(self.samples.value)
        counts: dict[str, tuple[str, int]] = {}
        for e in xr.ordered_entries(store, ids):
            for info in store.list_analyses(e.acq_id):
                key = info.name.casefold()
                name, n = counts.get(key, (info.name, 0))
                counts[key] = (name, n + 1)
        n_all = len(xr.ordered_entries(store, ids))
        opts = {PRIMARY_LABEL: ""}
        for name, n in counts.values():
            opts[f"{name} ({'all' if n == n_all else f'{n} of {n_all}'})"] = name
        cur = self.analysis_sel.value
        if cur and cur not in opts.values():
            opts[f"{cur} (not in these samples)"] = cur
        was, self._silent = self._silent, True
        try:
            self.analysis_sel.options = opts
            self.analysis_sel.value = cur if cur in opts.values() else ""
        finally:
            self._silent = was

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
        self.shares_part.visible = k == "xps_shares"
        self.reverse.visible = self.x_order.value == "Potential"
        self.path_dir.visible = self.x_order.value == "Reaction path"
        self.y_ref.visible = self.y_mode.value != "% of region"
        self._show_label_mode()
        self.offset.visible = k == "xps_stack"
        self.align_box.visible = bool(self.align_on.value) and k != "xps_shares"
        self.align_eV.visible = self.align_target.value == "Typed energy"
        self.cal_box.visible = True
        self.cal_c1s_ev.visible = self.cal_source.value == C1S_SOURCE_ID
        self.cal_internal_line.visible = self.cal_internal_ev.visible = self.cal_source.value == INTERNAL_SOURCE_ID

    def ensure_synced(self) -> None:
        """Fill the sample list (every XPS entry of the project, in reaction-path order) and choose the entries linked to the compared
        experiments, else those of their batches, the first time."""
        store = self.store
        if store is None:
            return
        self._fill_cal_sources(store)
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
        self._fill_analyses(store)
        lines = xr.line_options(store, list(self.samples.value))
        cur = self.line.value
        self.line.options = lines
        self.line.value = cur if cur in lines else (next((x for x in ("S 2p", "C 1s") if x in lines), lines[0] if lines else None))
        self._fill_internal_lines(store)
        self._fill_pes(store)
        self._fill_references(store)
        self._fill_transfer_sources()
        self.templates.refresh()
        self._refresh_transfer()

    def _fill_transfer_sources(self) -> None:
        """"Model from": the samples shown (the first one by default)."""
        names = {v: k.rsplit(" (", 1)[0] for k, v in dict(self.samples.options).items()}
        opts = {f"{names.get(x, x)} ({x})": x for x in self.samples.value}
        cur = self.fit_src.value
        self.fit_src.options = opts
        self.fit_src.value = cur if cur in opts.values() else (next(iter(opts.values())) if opts else None)

    def _refresh_transfer(self) -> None:
        """A new source (sample, region or PE): the preview is dropped and the target checklist refilled (round 1122e)."""
        self.transfer.clear()
        if self.store is not None:
            self.transfer.refresh()

    def _apply_template_to_all(self) -> None:
        """"Apply a template to all" (the sample models differ): the Fit templates box below, previewed for every ticked sample."""
        self.templates.refresh()
        self.templates.preview()

    def _template_ctx(self) -> tuple[XpsStore, None, None, str, list[str]]:
        store = self.store
        if store is None:
            raise XpsStoreError("No project open.")
        return store, None, None, self.line.value or "", list(self.samples.value)

    def _transfer_ctx(self) -> tuple[XpsStore, str, str, list[str]]:
        store = self.store
        if store is None:
            raise XpsStoreError("No project open.")
        src, line = self.fit_src.value, self.line.value
        if not src or not line:
            raise XpsStoreError("Choose the region and the sample whose model is applied (Model from).")
        region, why = xr.region_for(store, store.require_entry(src), line, self.pe.value)  # the source copy at the PE shown
        if region is None:
            raise XpsStoreError(f"{store.require_entry(src).name}: {why}.")
        return store, src, region.key, list(self.samples.value)

    def _fill_pes(self, store: XpsStore, want: float | None = None) -> None:
        """"Pass energy": the PEs at which the chosen samples measured the region (how many samples each); the current one is kept,
        else the one most samples have (the lowest on a tie)."""
        line = self.line.value or ""
        opts = xr.pe_options(store, list(self.samples.value), line) if line else []
        n = len(xr.ordered_entries(store, list(self.samples.value)))
        labels = {f"{pe:g} eV ({k} of {n} sample{'s' if n != 1 else ''})": pe for pe, k in opts}
        cur = want if want is not None else self.pe.value
        if cur is not None and not any(abs(cur - v) < 1e-3 for v in labels.values()):
            labels[f"{cur:g} eV (none of these samples)"] = cur
        was, self._silent = self._silent, True
        try:
            self.pe.options = labels
            keep = next((v for v in labels.values() if cur is not None and abs(cur - v) < 1e-3), None)
            self.pe.value = keep if keep is not None else xr.default_pe(opts)
        finally:
            self._silent = was

    def _fill_references(self, store: XpsStore) -> None:
        """"Relative to a component or line": the chemical states of the region's fits and the other lines (``xr.reference_options``)."""
        opts = xr.reference_options(store, list(self.samples.value), self.line.value or "", self.pe.value) if self.line.value else {}
        cur = self.y_ref.value
        if cur and cur not in opts.values():
            opts[f"{cur.split(':', 1)[-1]} (not in these samples)"] = cur
        was, self._silent = self._silent, True
        try:
            self.y_ref.options = opts
            self.y_ref.value = cur if cur in opts.values() else (next(iter(opts.values())) if opts else None)
        finally:
            self._silent = was

    # ---- the sample labels (part of the plot's look: shared with Style ▸ Titles & labels)

    def _look(self) -> Any:
        from kabal.ui import app_style

        return app_style.view_look("compare", "xps_shares")

    def _show_label_mode(self) -> None:
        mode = self._look().text.get("label_mode") or ptx.DEFAULT_LABEL_MODE
        if self.label_mode.value != mode:
            was, self._silent = self._silent, True
            try:
                self.label_mode.value = mode
            finally:
                self._silent = was

    def _label_mode_changed(self, mode: str) -> None:
        from kabal.ui import app_style

        look = self._look()
        app_style.set_view_look("compare", "xps_shares", look.replace(text={**dict(look.text), "label_mode": mode}))

    def _fill_internal_lines(self, store: XpsStore) -> None:
        """The regions of the ticked samples for "Internal peak", with how many samples have each (the others are skipped)."""
        ids = list(self.samples.value)
        counts = xr.line_counts(store, ids)
        n = len(xr.ordered_entries(store, ids))
        opts = {(f"{ln} (all {c} samples)" if c == n else f"{ln} ({c} of {n} samples)"): ln for ln, c in counts}
        cur = self.cal_internal_line.value
        was, self._silent = self._silent, True
        try:
            self.cal_internal_line.options = opts
            self.cal_internal_line.value = cur if cur in opts.values() else (next(iter(opts.values())) if opts else None)
        finally:
            self._silent = was

    def _changed(self, event: Any) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        if event.obj is self.samples:
            self._silent = True
            try:
                self._fill_lines()
            finally:
                self._silent = False
        if event.obj in (self.samples, self.line, self.analysis_sel):
            self._clear_plan()  # a preview belongs to the samples it was made for
        if event.obj in (self.line, self.pe, self.analysis_sel) and self.store is not None:
            self._silent = True
            try:
                if event.obj is self.line:
                    self._fill_pes(self.store)
                self._fill_references(self.store)
            finally:
                self._silent = False
        if event.obj in (self.align_lo, self.align_hi):
            self._auto_window = False  # typed by the user: keep it
            self._order_window()
        if self.align_on.value and (
            (event.obj is self.align_on and not self._window_typed())
            or (self._auto_window and event.obj in (self.samples, self.line, self.show))
        ):
            self._suggest_window()
        self._sync_boxes()
        self.host.refresh()

    # ------------------------------------------------------------------------------------------------------------ align window

    def _window_typed(self) -> bool:
        return _num(self.align_lo.value) is not None and _num(self.align_hi.value) is not None

    def _order_window(self) -> None:
        """From / to may be typed in any order: show them low to high."""
        lo, hi = _num(self.align_lo.value), _num(self.align_hi.value)
        if lo is not None and hi is not None and lo > hi:
            self._silent = True
            try:
                self.align_lo.value, self.align_hi.value = self.align_hi.value, self.align_lo.value
            finally:
                self._silent = False

    def _suggest_window(self) -> None:
        """Start the Align window around the strongest peak of the chosen spectra (lowest to highest, +-2 eV)."""
        store = self.store
        if store is None or not self.line.value or not self.samples.value:
            return
        items, _notes = xr.spectra(store, list(self.samples.value), self.line.value, SHOW[self.show.value])
        w = default_window([(s.x, s.y) for s in items])
        if w is None:
            return
        self._silent = True
        try:
            self.align_lo.value, self.align_hi.value = f"{w[0]:.1f}", f"{w[1]:.1f}"
        finally:
            self._silent = False
        self._auto_window = True

    def _on_selected(self, event: Any) -> None:
        """A window dragged on the plot (box select, horizontal) becomes the Align window."""
        if not (self.is_active() and self.align_on.value and self.kind != "xps_shares"):
            return
        rng = ((event.new or {}).get("range") or {}).get("x") if isinstance(event.new, dict) else None
        if not rng or len(rng) != 2:
            return
        lo, hi = sorted(float(v) for v in rng)
        if hi - lo < 0.05:
            return
        self._silent = True
        try:
            self.align_lo.value, self.align_hi.value = f"{lo:.2f}", f"{hi:.2f}"
        finally:
            self._silent = False
        self._auto_window = False
        self.host.refresh()

    def _add_select_helper(self, fig: Any) -> None:
        """Make the plot accept a dragged window: box selection only reports a range when there are points to select, and the spectra
        are lines, so an invisible row of markers along the bottom of the data is added (``meta = SELECT_HELPER``; never in a legend)."""
        import numpy as np
        import plotly.graph_objects as go

        xs = [np.asarray(t.x, dtype=float) for t in fig.data if t.x is not None and len(t.x)]
        ys = [np.asarray(t.y, dtype=float) for t in fig.data if t.y is not None and len(t.y)]
        if not xs:
            return
        lo, hi = min(float(a.min()) for a in xs), max(float(a.max()) for a in xs)
        floor = min(float(np.nanmin(a)) for a in ys)
        grid = np.linspace(lo, hi, 240)
        helper = go.Scatter(
            x=grid, y=np.full(grid.shape, floor), mode="markers", marker={"size": 6, "opacity": 0}, showlegend=False,
            hoverinfo="skip", name="", meta=SELECT_HELPER,
        )
        fig.add_trace(helper)
        fig.update_layout(dragmode="select", selectdirection="h")  # drag a window on the plot to set the Align window

    def _watch_pane(self) -> None:
        pane = getattr(self.host, "_one_plot_pane", None)
        if pane is not None and pane is not self._watched_pane:
            pane.param.watch(self._on_selected, "selected_data")
            self._watched_pane = pane

    # ------------------------------------------------------------------------------------------------------------ calibrate all

    def _fill_cal_sources(self, store: XpsStore) -> None:
        """The same choices as the Experiment calibration: C 1s, every saved preset, an internal peak (2026-11-21). Filled again at
        every sync and preview, so a preset saved in the Experiment view is offered here at once."""
        presets = store.list_presets()
        opts = {"C 1s (adventitious carbon)": C1S_SOURCE_ID}
        for p in presets:
            opts[f"{p.name} · {p.line} {p.reference_eV:g} eV"] = p.preset_id
        opts["Internal peak"] = INTERNAL_SOURCE_ID
        self.cal_presets_note.object = (
            "" if presets else HELP.format("No calibration preset saved yet: add them in the Experiment view ▸ XPS ▸ calibration chip ▸ "
                                           "Calibration presets; they are listed here.")
        )  # fmt: skip
        if opts == dict(self.cal_source.options):
            return
        cur = self.cal_source.value
        was, self._silent = self._silent, True
        try:
            self.cal_source.options = opts
            self.cal_source.value = cur if cur in opts.values() else C1S_SOURCE_ID
        finally:
            self._silent = was

    def _source(self, store: XpsStore) -> CalibrationSource:
        if self.cal_source.value == C1S_SOURCE_ID:
            ev = _num(self.cal_c1s_ev.value)
            if ev is None:
                raise XpsStoreError("Type the binding energy of C 1s in eV (e.g. 284.8).")
            return c1s_source(ev)
        if self.cal_source.value == INTERNAL_SOURCE_ID:
            line = self.cal_internal_line.value
            if not line:
                raise XpsStoreError("Choose the region that holds the reference peak (Peak in region).")
            ev = _num(self.cal_internal_ev.value)
            if ev is None:
                raise XpsStoreError(f"Type the binding energy of the {line} reference peak in eV.")
            return internal_source(line, ev)
        preset = next((p for p in store.list_presets() if p.preset_id == self.cal_source.value), None)
        if preset is None:
            raise XpsStoreError("Choose a reference (add presets under Calibration presets in the Experiment view).")
        return preset_source(preset)

    def _clear_plan(self) -> None:
        self._plan, self._plan_source = [], None
        self.cal_apply_btn.visible = self.cal_cancel_btn.visible = False
        self.cal_table.object = ""

    def _preview_calibration(self) -> None:
        store = self.store
        if store is None:
            return
        try:
            ids = list(self.samples.value)
            if not ids:
                raise XpsStoreError("Tick XPS samples in the Library first.")
            self._fill_cal_sources(store)
            src = self._source(store)
            rows = store.plan_calibration(ids, src)
        except XpsStoreError as exc:
            self.cal_table.object = f"<div style='font-size:12px; color:#b91c1c;'>{html.escape(str(exc))}</div>"
            return
        except Exception as exc:
            logger.exception("Calibrate all: preview failed")
            self.cal_table.object = f"<div style='font-size:12px; color:#b91c1c;'>Could not measure the peaks: {html.escape(str(exc))}</div>"
            return
        self._plan, self._plan_source = rows, src
        ok = [r for r in rows if r.ok]
        skipped = [r for r in rows if not r.ok]
        body = "".join(
            f"<tr><td>{html.escape(r.name)}</td><td style='text-align:right; font-family:monospace;'>{r.measured_eV:.2f}</td>"
            f"<td style='text-align:right; font-family:monospace;'>{r.shift_eV:+.2f}</td><td style='color:#5b5e64;'>{html.escape(r.current)}</td></tr>"
            for r in ok
        )
        table = (
            f"<table class='kabal-xps-cmp-cal-rows' style='font-size:12px; border-collapse:collapse; width:100%;' cellpadding='3'>"
            f"<tr style='color:#5b5e64; text-align:left;'><th>Sample</th><th>Peak eV</th><th>Shift eV</th><th>Now</th></tr>{body}</table>"
            if ok else ""
        )
        skip = (
            "<div class='kabal-xps-cmp-cal-skipped' style='font-size:12px; color:#92400e; margin-top:6px;'>Skipped: "
            + "; ".join(f"{html.escape(r.name)} ({html.escape(r.reason)})" for r in skipped) + "</div>"
            if skipped else ""
        )
        head = f"<div style='font-size:12px; color:#475569; margin-bottom:4px;'>Peak of {html.escape(src.line)} to {src.reference_eV:g} eV:</div>"
        self.cal_table.object = (
            head + table + skip if ok else head + skip + "<div style='font-size:12px; color:#92400e;'>Nothing to apply.</div>"
        )
        self.cal_apply_btn.name = f"Apply to {len(ok)} sample{'s' if len(ok) != 1 else ''}"
        self.cal_apply_btn.visible = bool(ok)
        self.cal_cancel_btn.visible = True

    def _apply_calibration(self) -> None:
        store, rows, src = self.store, self._plan, self._plan_source
        if store is None or not rows or src is None:
            return
        try:
            done = store.apply_calibration_plan(rows)
        except Exception as exc:
            logger.exception("Calibrate all: apply failed")
            self.cal_table.object = f"<div style='font-size:12px; color:#b91c1c;'>Could not store the calibration: {html.escape(str(exc))}</div>"
            return
        skipped = [r.name for r in rows if not r.ok]
        self._clear_plan()
        self.cal_table.object = (
            f"<div class='kabal-xps-cmp-cal-done' style='font-size:12px; color:#15803d;'>✓ Calibrated {len(done)} sample"
            f"{'s' if len(done) != 1 else ''} with {html.escape(src.label)}."
            + (f" <span style='color:#92400e;'>Not changed: {html.escape(', '.join(skipped))}.</span>" if skipped else "")
            + "</div>"
        )
        self.host.refresh()

    # ------------------------------------------------------------------------------------------------------------ settings

    def analysis(self) -> dict[str, Any]:
        lo, hi = _num(self.align_lo.value), _num(self.align_hi.value)
        align = {"mode": "off", "window": None, "target": TARGETS[self.align_target.value], "target_eV": _num(self.align_eV.value)}
        if self.align_on.value and lo is not None and hi is not None and lo != hi:
            align.update(mode="peak", window=[min(lo, hi), max(lo, hi)])
        which = {"xps_analysis": self.analysis_sel.value} if self.analysis_sel.value else {}
        if self.is_active() and self.kind == "xps_shares":
            order = X_ORDERS[self.x_order.value]
            return {
                "samples": list(self.samples.value), "line": self.line.value or "", "x_mode": "potential" if order == "potential" else "samples",
                "x_order": order, "reverse": bool(self.reverse.value), "path_direction": PATH_DIRECTIONS[self.path_dir.value],
                "y_mode": Y_MODES[self.y_mode.value], "y_ref": (self.y_ref.value or "") if Y_MODES[self.y_mode.value] == "relative" else "",
                "pass_energy": self.pe.value, **which,
            }  # fmt: skip
        return {
            "samples": list(self.samples.value), "line": self.line.value or "", "show": SHOW[self.show.value],
            "normalise": NORMS[self.norm.value], "align": align, "pass_energy": self.pe.value, **which,
        }  # fmt: skip

    def display(self) -> dict[str, Any]:
        d: dict[str, Any] = {"show_grid": bool(self.grid.value)}
        if self.is_active() and self.kind == "xps_stack":
            d["offset"] = float(self.offset.value)
        if self.is_active() and self.kind == "xps_shares":
            d["chart"] = CHARTS[self.chart.value]
            d["missing"] = xr.MISSING_MODES[self.missing.value]
            d["show_bound"] = bool(self.show_bound.value)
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
        self.models_btn.visible = self.kind == "xps_shares" and any(n.startswith(xr.MODELS_DIFFER) for n in notes)
        notes = notes + xr.analysis_notes(store, list(self.samples.value), self.analysis_sel.value or "")
        if self.align_on.value and self.kind != "xps_shares":
            self._add_select_helper(fig)
            self._watch_pane()
        mixed = next((n for n in notes if n.startswith("Mixed pass energies")), None)
        self.pe_banner.visible = mixed is not None
        self.pe_banner.object = (
            "<div style='font-size:12.5px; font-weight:600; color:#7c2d12; background:#fef3c7; border:1px solid #f59e0b; "
            f"border-radius:6px; padding:6px 8px;'>⚠ {html.escape(mixed)}</div>" if mixed else ""
        )
        all_notes = extra + notes
        self.cal_check.refresh()  # the ticked samples or their calibrations may have changed (only rebuilt while open)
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
            self.analysis_sel.value = ""
            self._fill_lines()
            want = str(a.get("xps_analysis") or "")
            if want and want not in self.analysis_sel.options.values():
                self.analysis_sel.options = {**self.analysis_sel.options, f"{want} (not in these samples)": want}
            self.analysis_sel.value = want
            if a.get("line") in self.line.options:
                self.line.value = a["line"]
            self._fill_pes(store, xr.analysis_pe(a))  # type: ignore[arg-type]
            if xr.analysis_pe(a) is None:  # a plot saved before 2026-11-22: each sample's copy in use, as it was drawn then
                self.pe.options = {"Each sample's copy in use (saved plot)": None, **dict(self.pe.options)}
                self.pe.value = None
            inv = {v: k for k, v in SHOW.items()}
            self.show.value = inv.get(a.get("show", "data"), "Data")
            self.norm.value = {v: k for k, v in NORMS.items()}.get(a.get("normalise", "none"), "None (counts/s)")
            al = a.get("align") or {}
            self.align_on.value = al.get("mode") == "peak"
            win = al.get("window") or [None, None]
            self._auto_window = win[0] is None
            self.align_lo.value = "" if win[0] is None else f"{win[0]:g}"
            self.align_hi.value = "" if win[1] is None else f"{win[1]:g}"
            self.align_target.value = {v: k for k, v in TARGETS.items()}.get(al.get("target", "first"), "First sample's peak")
            self.align_eV.value = "" if al.get("target_eV") is None else f"{al['target_eV']:g}"
            self.x_order.value = {v: k for k, v in X_ORDERS.items()}[xr.x_order(a)]
            self.reverse.value = bool(a.get("reverse"))
            self.path_dir.value = {v: k for k, v in PATH_DIRECTIONS.items()}.get(a.get("path_direction", "discharge_first"), "Pristine → Discharge → Charge")
            self.y_mode.value = {v: k for k, v in Y_MODES.items()}.get(a.get("y_mode", "share"), "% of region")
            want_ref = str(a.get("y_ref") or "")
            if want_ref and want_ref not in self.y_ref.options.values():
                self.y_ref.options = {**self.y_ref.options, f"{want_ref.split(':', 1)[-1]} (not in these samples)": want_ref}
            if want_ref:
                self.y_ref.value = want_ref
            self.offset.value = float(d.get("offset", 0.3))
            self.chart.value = {v: k for k, v in CHARTS.items()}.get(d.get("chart", "bars"), "Bars")
            self.missing.value = {v: k for k, v in xr.MISSING_MODES.items()}.get(d.get("missing", "nd"), "n.d.")
            self.show_bound.value = bool(d.get("show_bound"))
            self.grid.value = bool(d.get("show_grid"))
        finally:
            self._silent = False
        self.plot_type = xr.XPS_KIND_LABELS[spec.kind]
        return notes


__all__ = ["XPS_BUTTON", "XPS_PLOT_TYPES", "XpsCompare"]
