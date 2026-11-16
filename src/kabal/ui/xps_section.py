"""XPS as a technique of an experiment or of a sample entry: the Experiment view's XPS card (Phase 14a).

The card shows one region of one acquisition, on the calibrated binding-energy axis (or as measured), with the calibration controls:
reference None / C 1s (284.8 eV by default) / an internal peak (region + the value the user types) / a manual shift. The choice is
stored with the acquisition at once; the shift of one acquisition moves every region of it alike. Under the plot: the calibration line
and the sample line (state, potential with a ± button, amber while read from the name and unconfirmed, a "check sign" hint, Confirm).

The view that hosts the section decides where the card sits (a grid row of an experiment, or alone for a sample entry); this module never
knows about the app.
"""

from __future__ import annotations

import html
import logging
import math
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import panel as pn

from kabal.core.xps.calibration import DEFAULT_C1S_EV, REFERENCE_LABELS, Calibration, CalibrationResult
from kabal.core.xps.filename import CHECK_SIGN_BELOW_V, CHECK_SIGN_MAX_V
from kabal.core.xps.model import STATE_LABELS
from kabal.core.xps.samples import SampleRegion, chosen_regions, region_key
from kabal.storage.catalog import CatalogManager
from kabal.storage.xps import XpsAcquisition, XpsStore, XpsStoreError
from kabal.ui.app_style import StyledPlotly
from kabal.ui.style import CARD_CONTAINER, COMPACT_CARD_MAX_PX
from kabal.ui.xps_plots import build_region_figure
from kabal.ui.xrd_plots import message_figure

logger = logging.getLogger(__name__)

CARD_HEIGHT = 600
PLOT_HEIGHT = 340
DELETE_WORD = "yes"
CARD_STYLES = {
    "flex-direction": "column", "background": "#ffffff", "border": "1px solid #e3e1dc", "border-radius": "12px",
    "padding": "8px 12px 10px 12px", "box-sizing": "border-box", "overflow": "hidden", "height": "auto",
    "min-height": f"{CARD_HEIGHT}px", "min-width": "0", "flex-shrink": "0",
    "container-type": "inline-size", "container-name": CARD_CONTAINER,
}  # fmt: skip
AMBER_CSS = ":host input, :host select { background-color: #fef3c7 !important; border-color: #f59e0b !important; }"
AXIS_CALIBRATED = "Calibrated"
AXIS_MEASURED = "As measured"


def region_options(regions: list[SampleRegion], survey: bool = True) -> dict[str, str]:
    """``{label: region key}`` of EVERY region of a sample (every file), the survey first, then file order. A line held by more than
    one file (or measured twice) keeps every copy, told apart by its source: ``C 1s · file 120 · PE 55 eV``."""
    lines = [r.line for r in regions]
    out: dict[str, str] = {}
    for r in regions:
        if r.is_survey and not survey:
            continue
        label = r.line if lines.count(r.line) == 1 else f"{r.line} · {r.source_text}"
        if label in out:  # the same line twice in one file at the same pass energy
            label = f"{label} · region {r.region_index}"
        out[label] = r.key
    return out


def parse_ev(text: object) -> float | None:
    """A typed energy (``"284,8"`` and ``"284.8 eV"`` too) or ``None`` when the box is empty or holds no finite number."""
    s = str(text or "").strip().lower().removesuffix("ev").strip().replace(",", ".")
    if not s:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def ev_text(value: float | None) -> str:
    """The box text of an energy: ``""`` for none (the placeholder shows), never ``"nan"``."""
    return "" if value is None or not math.isfinite(value) else f"{value:g}"


def regions_line_html(acq: XpsAcquisition, members: list[XpsAcquisition], regions: list[SampleRegion]) -> str:
    """``Sample B25_035V_Dch_01 (XPS-0001) · 2 files: 120, 151 · 8 regions: Survey, Li 1s, …``."""
    lines = list(dict.fromkeys(r.line for r in regions))
    files = ", ".join(html.escape(m.file_number or m.acq_id) for m in members)
    tip = html.escape(" · ".join(m.source_filename or m.acq_id for m in members), quote=True)
    n = len(lines)
    return (
        f"<div style='font-size:12px; color:#5b5e64;' title='{tip}'>Sample {html.escape(acq.name)} ({html.escape(acq.acq_id)}) · "
        f"{len(members)} file{'s' if len(members) != 1 else ''}: {files} · {n} region{'s' if n != 1 else ''}: "
        f"{', '.join(html.escape(x) for x in lines)}</div>"
    )


class XpsSection:
    """The XPS card of one experiment, or of one sample entry (an acquisition without an experiment)."""

    def __init__(
        self,
        get_catalog: Callable[[], CatalogManager | None],
        notify: Callable[[str, str], None] = lambda _lv, _m: None,
        library_changed: Callable[[], None] = lambda: None,
        card_width: str = "half",
    ) -> None:
        self._get_catalog = get_catalog
        self._notify = notify
        self._library_changed = library_changed
        self.experiment_id: str | None = None
        self.acquisitions: list[XpsAcquisition] = []
        self.regions: list[SampleRegion] = []
        self.members: list[XpsAcquisition] = []
        self.current_acq: str | None = None
        self.current_region: str | None = None  # a region key ``XPS-0003:2``
        self.last_result: CalibrationResult | None = None
        self._presets: list[Any] = []
        self._loading = False

        self.title = pn.pane.HTML(
            "<h2 style='margin:0; font-size:17px; font-weight:600; color:#1c1d1f; white-space:nowrap; overflow:hidden; text-overflow:ellipsis;' "
            "title='X-ray photoelectron spectroscopy (XPS)'><span class='t-long'>X-ray photoelectron spectroscopy (XPS)</span>"
            "<span class='t-short'>XPS</span></h2>",
            stylesheets=[
                (
                    f".t-short {{ display: none; }} @container {CARD_CONTAINER} (max-width: {COMPACT_CARD_MAX_PX}px) "
                    "{ .t-long { display: none; } .t-short { display: inline; } }"
                )
            ],
            align="center", margin=0, css_classes=["kabal-plot-card-title", "kabal-xps-card-title"],
            styles={"min-width": "0", "flex": "1 1 auto", "overflow": "hidden"},
        )  # fmt: skip
        sel = {"margin": (0, 6, 0, 0)}
        self.acq_select = pn.widgets.Select(name="Acquisition", options={}, width=230, css_classes=["kabal-xps-acq"], **sel)
        self.region_select = pn.widgets.Select(name="Region", options={}, width=140, css_classes=["kabal-xps-region"], **sel)
        self.axis_toggle = pn.widgets.RadioButtonGroup(
            name="Axis", options=[AXIS_CALIBRATED, AXIS_MEASURED], value=AXIS_CALIBRATED, button_type="default",
            margin=(18, 6, 0, 0), css_classes=["kabal-xps-axis"],
        )  # fmt: skip
        self.ref_select = pn.widgets.Select(
            name="Calibration", options={v: k for k, v in REFERENCE_LABELS.items()}, value="none", width=200,
            css_classes=["kabal-xps-ref"], **sel,
        )  # fmt: skip
        #: a text box, not a number box: empty shows its placeholder (a number box showed "NaN" for no value; review of 2026-11-16)
        self.ref_value = pn.widgets.TextInput(
            name="Reference (eV)", value="", placeholder="BE of the peak, eV", width=130, css_classes=["kabal-xps-ref-value"], **sel
        )
        self.ref_region = pn.widgets.Select(name="Peak in region", options={}, width=140, css_classes=["kabal-xps-ref-region"], **sel)
        self.manual_shift = pn.widgets.FloatInput(
            name="Shift ΔE (eV)", value=0.0, step=0.05, width=110, css_classes=["kabal-xps-manual-shift"], **sel
        )
        # ---- calibration presets (the user's own references, each with its source; none is built in)
        self.preset_select = pn.widgets.Select(
            name="Preset", options={}, width=220, css_classes=["kabal-xps-preset"], **sel,
        )  # fmt: skip
        self.preset_name = pn.widgets.TextInput(name="Name", placeholder="Cl 2p3/2 (LPSCl)", width=170, css_classes=["kabal-xps-preset-name"], **sel)
        self.preset_line = pn.widgets.TextInput(name="Element line", placeholder="Cl 2p", width=90, css_classes=["kabal-xps-preset-line"], **sel)
        self.preset_value = pn.widgets.TextInput(
            name="Reference BE (eV)", value="", placeholder="e.g. typed from your source", width=150,
            css_classes=["kabal-xps-preset-value"], **sel,
        )  # fmt: skip
        self.preset_source = pn.widgets.TextInput(
            name="Source / citation", placeholder="paper, or own measurement …", width=260, css_classes=["kabal-xps-preset-source"], **sel
        )
        self.preset_save = pn.widgets.Button(name="Save preset", width=110, margin=(18, 6, 0, 0), css_classes=["kabal-xps-preset-save"])
        self.preset_delete_pick = pn.widgets.Select(name="Delete preset", options={}, width=200, css_classes=["kabal-xps-preset-del-pick"], **sel)
        self.preset_delete_confirm = pn.widgets.TextInput(
            name=f"Type {DELETE_WORD}", width=80, css_classes=["kabal-xps-preset-del-confirm"], **sel
        )
        self.preset_delete = pn.widgets.Button(name="Delete", width=70, margin=(18, 6, 0, 0), css_classes=["kabal-xps-preset-delete"])
        self.preset_list = pn.pane.HTML("", margin=(4, 0), css_classes=["kabal-xps-preset-list"], sizing_mode="stretch_width")
        flex0 = {"margin": 0, "align_items": "flex-end", "styles": {"flex-wrap": "wrap", "gap": "2px"}}
        self.preset_editor = pn.Card(
            self.preset_list,
            pn.FlexBox(self.preset_name, self.preset_line, self.preset_value, self.preset_source, self.preset_save, **flex0),
            pn.FlexBox(self.preset_delete_pick, self.preset_delete_confirm, self.preset_delete, **flex0),
            title="Calibration presets (project)", collapsed=True, sizing_mode="stretch_width", margin=(6, 0, 0, 0),
            css_classes=["kabal-xps-preset-editor"],
        )  # fmt: skip
        self.cal_line = pn.pane.HTML("", margin=(4, 0, 0, 0), css_classes=["kabal-xps-cal-line"], sizing_mode="stretch_width")
        #: which file is shown and every region it holds (two files can share a position name: 120 and 151 are both B25_035V_Dch_01)
        self.regions_line = pn.pane.HTML("", margin=(0, 0, 4, 0), css_classes=["kabal-xps-regions-line"], sizing_mode="stretch_width")

        self.state_select = pn.widgets.Select(
            name="State", options={lbl: s for s, lbl in STATE_LABELS.items()}, value="unknown", width=120,
            css_classes=["kabal-xps-state"], **sel,
        )  # fmt: skip
        self.pot_input = pn.widgets.FloatInput(name="Potential E (V)", value=None, step=0.01, width=110, css_classes=["kabal-xps-pot"], **sel)
        self.sign_btn = pn.widgets.Button(
            name="±", width=34, margin=(18, 4, 0, 0), css_classes=["kabal-xps-flip"],
            description="Flip the sign of the potential (a name may lack its minus: 013V for −0.13 V)",
        )  # fmt: skip
        self.confirm_btn = pn.widgets.Button(
            name="Confirm values", width=120, margin=(18, 6, 0, 0), css_classes=["kabal-xps-confirm"],
            description="Confirm the batch, state and potential read from the position / file name",
        )  # fmt: skip
        self.check_sign_below = pn.widgets.FloatInput(
            name="“check sign” below (V)", value=CHECK_SIGN_BELOW_V, start=0.01, end=CHECK_SIGN_MAX_V, step=0.05, width=140,
            css_classes=["kabal-xps-threshold"], description="A discharged sample with 0 < E < this value is marked 'check sign' (project setting)",
            **sel,
        )  # fmt: skip
        self.sample_note = pn.pane.HTML("", margin=(18, 0, 0, 4), css_classes=["kabal-xps-sample-note"])

        self.plot = StyledPlotly(
            None, style_group="experiment", style_kind="xps_region", style_label="XPS region", sizing_mode="stretch_both", margin=0,
            css_classes=["kabal-xps-card-plot"], config={"responsive": True, "scrollZoom": False, "displayModeBar": "hover", "displaylogo": False},
        )  # fmt: skip
        self.plot_box = pn.Column(
            self.plot, sizing_mode="stretch_width", height=PLOT_HEIGHT, margin=0,
            styles={"flex": "0 0 auto", "width": "100%", "overflow": "hidden"},
        )
        header = pn.Row(
            self.title, sizing_mode="stretch_width", margin=(0, 0, 4, 0), css_classes=["kabal-plot-card-header"],
            styles={"align-items": "center", "min-height": "32px", "flex": "0 0 auto"},
        )  # fmt: skip
        flex = {"margin": 0, "align_items": "flex-end", "styles": {"flex": "0 0 auto", "flex-wrap": "wrap", "gap": "2px"}}
        self.pick_row = pn.FlexBox(self.acq_select, self.region_select, self.axis_toggle, **flex)
        self.cal_row = pn.FlexBox(self.ref_select, self.preset_select, self.ref_value, self.ref_region, self.manual_shift, **flex)
        self.sample_row = pn.FlexBox(
            self.state_select, self.pot_input, self.sign_btn, self.confirm_btn, self.check_sign_below, self.sample_note, **flex
        )
        self.card = pn.Column(
            header, self.pick_row, self.regions_line, self.plot_box, self.cal_row, self.cal_line, self.sample_row, self.preset_editor,
            sizing_mode="stretch_width", css_classes=["kabal-xps-card"], visible=False, margin=0, styles=dict(CARD_STYLES),
        )  # fmt: skip
        self.set_card_width(card_width)

        self.acq_select.param.watch(self._on_acq, "value")
        self.region_select.param.watch(self._on_region, "value")
        self.axis_toggle.param.watch(lambda _e: self._safe(self._draw), "value")
        self.preset_save.on_click(lambda _e: self._safe(self._save_preset))
        self.preset_delete.on_click(lambda _e: self._safe(self._delete_preset))
        for w in (self.ref_select, self.preset_select, self.ref_value, self.ref_region, self.manual_shift):
            w.param.watch(self._on_calibration_edit, "value")
        self.state_select.param.watch(self._on_state, "value")
        self.pot_input.param.watch(self._on_potential, "value")
        self.sign_btn.on_click(lambda _e: self._flip())
        self.confirm_btn.on_click(lambda _e: self._confirm())
        self.check_sign_below.param.watch(self._on_threshold, "value")

    # ------------------------------------------------------------------------------------------------------------ plumbing

    @property
    def store(self) -> XpsStore | None:
        cat = self._get_catalog()
        return XpsStore(cat) if cat is not None else None

    def _safe(self, fn: Callable[[], None]) -> None:
        """Run a UI action; an error becomes a message to the user and a log entry (no silent failures)."""
        try:
            fn()
        except XpsStoreError as exc:
            self._notify("error", str(exc))
        except Exception as exc:
            logger.exception("XPS card action failed")
            self._notify("error", f"XPS: {exc}")

    def set_card_width(self, mode: str) -> None:
        """``half`` = beside the other cards of the grid, ``full`` = the only card of a sample entry."""
        if mode == "full":
            self.card.styles = {**CARD_STYLES, "flex": "1 1 auto", "width": "100%", "max-width": "1100px"}
        else:
            self.card.styles = {**CARD_STYLES, "flex": "0 0 calc(50% - 7px)", "width": "calc(50% - 7px)", "max-width": "calc(50% - 7px)"}

    # ------------------------------------------------------------------------------------------------------------ loading

    def set_experiment(self, experiment_id: str | None) -> bool:
        """Load the acquisitions linked to an experiment; the card is shown only when there are some. Returns whether it is shown."""
        self.experiment_id = experiment_id
        store = self.store
        acqs = store.list_acquisitions(experiment_id=experiment_id) if (store and experiment_id) else []
        return self._set_acquisitions(acqs)

    def set_acquisition(self, acq_id: str) -> bool:
        """A sample entry: the card of that one sample (a file id opens the entry the file belongs to)."""
        self.experiment_id = None
        store = self.store
        acq = store.get(acq_id) if store else None
        if acq is not None and store is not None and not acq.is_entry:
            acq = store.get(acq.entry_id)
            acq_id = acq.acq_id if acq else acq_id
        return self._set_acquisitions([acq] if acq else [], keep=acq_id)

    def _set_acquisitions(self, acqs: list[XpsAcquisition], keep: str | None = None) -> bool:
        self.acquisitions = acqs
        ids = [a.acq_id for a in acqs]
        self._loading = True
        try:
            self.acq_select.options = {f"{a.name} · {a.acq_id}": a.acq_id for a in acqs}
            self.acq_select.visible = len(acqs) > 1
            self.current_acq = keep if keep in ids else (self.current_acq if self.current_acq in ids else (ids[0] if ids else None))
            self.acq_select.value = self.current_acq
        finally:
            self._loading = False
        self.card.visible = bool(acqs)
        if acqs:
            self._safe(self._load_acquisition)
        return bool(acqs)

    @property
    def acquisition(self) -> XpsAcquisition | None:
        return next((a for a in self.acquisitions if a.acq_id == self.current_acq), None)

    def _refresh_record(self) -> None:
        store = self.store
        if store is None or self.current_acq is None:
            return
        fresh = store.require(self.current_acq)
        self.acquisitions = [fresh if a.acq_id == fresh.acq_id else a for a in self.acquisitions]

    def _load_acquisition(self) -> None:
        """Fill the region list and the calibration / sample widgets from the stored acquisition, then draw."""
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        self.members = store.members(acq.acq_id)
        self.regions = store.sample_regions(acq.acq_id)
        opts = region_options(self.regions)
        in_use = chosen_regions(self.regions, acq.region_choice)
        narrow = [r.key for r in in_use.values() if not r.is_survey]
        self._loading = True
        try:
            self.region_select.options = opts
            if self.current_region not in opts.values():
                c1s = in_use["C 1s"].key if "C 1s" in in_use else None
                self.current_region = c1s or (narrow[0] if narrow else self.regions[0].key)
            self.region_select.value = self.current_region
            # every NARROW region of every file of the sample can hold the reference peak (Cl 2p, S 2p, ...); never the survey, whose
            # coarse step and high pass energy do not locate a peak well enough (review of 2026-11-16)
            self.ref_region.options = region_options(self.regions, survey=False)
            if self.ref_region.value not in self.ref_region.options.values():
                self.ref_region.value = None
            self.regions_line.object = regions_line_html(acq, self.members, self.regions)
            cal = acq.calibration
            if cal.region_key is None and cal.region_index is not None:
                cal = replace(cal, region_key=region_key(acq.acq_id, cal.region_index))
            self._load_presets(store)
            self.ref_select.value = cal.reference
            if cal.reference == "preset" and cal.preset_id in self.preset_select.options.values():
                self.preset_select.value = cal.preset_id
            if cal.reference == "c1s":
                self.ref_value.value = ev_text(cal.reference_eV if cal.reference_eV is not None else DEFAULT_C1S_EV)
            elif cal.reference == "internal":
                self.ref_value.value = ev_text(cal.reference_eV)
            if cal.region_key is not None and cal.region_key in self.ref_region.options.values():
                self.ref_region.value = cal.region_key
            self.manual_shift.value = cal.manual_shift_eV if cal.manual_shift_eV is not None else 0.0
            self.state_select.value = acq.state or "unknown"
            self.pot_input.value = acq.potential_V
            self.check_sign_below.value = store.check_sign_threshold()
        finally:
            self._loading = False
        self._show_controls()
        self._paint_sample()
        self._draw()

    # ------------------------------------------------------------------------------------------------------------ events

    def _on_acq(self, event: Any) -> None:
        if self._loading or not event.new:
            return
        self.current_acq = event.new
        self._safe(self._load_acquisition)

    def _on_region(self, event: Any) -> None:
        if self._loading or event.new is None:
            return
        self.current_region = str(event.new)
        self._safe(self._draw)

    def _calibration_from_widgets(self) -> Calibration:
        ref = self.ref_select.value
        if ref == "c1s":
            v = parse_ev(self.ref_value.value)
            return Calibration("c1s", reference_eV=v if v is not None else DEFAULT_C1S_EV)
        if ref == "internal":
            return Calibration("internal", reference_eV=parse_ev(self.ref_value.value), region_key=self.ref_region.value)
        if ref == "manual":
            return Calibration("manual", manual_shift_eV=self.manual_shift.value)
        if ref == "preset":
            preset = next((p for p in self._presets if p.preset_id == self.preset_select.value), None)
            if preset is None:
                return Calibration("preset")  # no preset chosen: the calibration line says so
            return preset.calibration(self.ref_region.value)
        return Calibration()

    def _on_calibration_edit(self, event: Any) -> None:
        if self._loading:
            return
        if event.obj is self.ref_select:
            self._loading = True
            try:  # a new reference starts from its own default value: 284.8 eV for C 1s, nothing typed for an internal peak
                if event.new == "c1s":
                    self.ref_value.value = ev_text(DEFAULT_C1S_EV)
                elif event.new == "preset" and self.preset_select.value is None and self.preset_select.options:
                    self.preset_select.value = next(iter(self.preset_select.options.values()))
                elif event.new == "internal":
                    self.ref_value.value = ""
                    if self.ref_region.value is None and self.ref_region.options:
                        self.ref_region.value = self.current_region if self.current_region in self.ref_region.options.values() else next(iter(self.ref_region.options.values()))
            finally:
                self._loading = False
        if self.ref_select.value == "preset" and event.obj in (self.ref_select, self.preset_select):
            self._match_preset_region()
        self._show_controls()
        self._safe(self.save_calibration)

    def _match_preset_region(self) -> None:
        """Point the region selector at the first region of the preset's line (the user can change it, e.g. Ti 2p (2))."""
        from kabal.core.xps.presets import matching_region

        preset = next((p for p in self._presets if p.preset_id == self.preset_select.value), None)
        if preset is None:
            return
        acq = self.acquisition
        in_use = {r.key for r in chosen_regions(self.regions, acq.region_choice if acq else {}).values()}
        ordered = [r for r in self.regions if r.key in in_use] + [r for r in self.regions if r.key not in in_use]
        idx = matching_region(preset, [(r.key, r.name, r.atomic_number) for r in ordered])
        self._loading = True
        try:
            self.ref_region.value = idx
        finally:
            self._loading = False

    # ---- presets (project setting)

    def _load_presets(self, store: XpsStore) -> None:
        self._presets = store.list_presets()
        opts = {f"{p.name} · {p.line} {p.reference_eV:g} eV": p.preset_id for p in self._presets}
        was_loading = self._loading
        self._loading = True  # refreshing the list never writes a calibration (a deleted preset's snapshot stays stored)
        try:
            self.preset_select.options = opts
            if self.preset_select.value not in opts.values():
                self.preset_select.value = None
            self.preset_delete_pick.options = {p.name: p.preset_id for p in self._presets}
        finally:
            self._loading = was_loading
        rows = "".join(
            f"<tr><td>{html.escape(p.name)}</td><td>{html.escape(p.line)}</td><td style='text-align:right; font-family:monospace;'>"
            f"{p.reference_eV:g} eV</td><td>{html.escape(p.source)}</td></tr>"
            for p in self._presets
        )
        self.preset_list.object = (
            "<table style='font-size:12px; border-collapse:collapse;' cellpadding='3'><tr style='color:#64748b;'><th align='left'>Name</th>"
            "<th align='left'>Line</th><th>BE</th><th align='left'>Source</th></tr>" + rows + "</table>"
            if self._presets
            else "<div style='font-size:12px; color:#64748b;'>No presets yet. Add one: a name, the element line, the reference "
            "binding energy and its source. The app ships none.</div>"
        )  # fmt: skip

    def _save_preset(self) -> None:
        store = self.store
        if store is None:
            return
        value = parse_ev(self.preset_value.value)
        if value is None and (self.preset_value.value or "").strip():
            raise XpsStoreError("The reference binding energy must be a number of eV (e.g. 161.6).")
        preset = store.save_preset(self.preset_name.value, self.preset_line.value, value, self.preset_source.value)
        self._load_presets(store)
        for w in (self.preset_name, self.preset_line, self.preset_source):
            w.value = ""
        self.preset_value.value = ""
        self._notify("success", f"Preset “{preset.name}” saved.")

    def _delete_preset(self) -> None:
        store = self.store
        if store is None or not self.preset_delete_pick.value:
            return
        if (self.preset_delete_confirm.value or "").strip().casefold() != DELETE_WORD:
            self._notify("warning", f"Type '{DELETE_WORD}' to delete the preset.")
            return
        store.delete_preset(self.preset_delete_pick.value)
        self.preset_delete_confirm.value = ""
        self._load_presets(store)
        self._notify("info", "Preset deleted. Calibrations made with it keep their own copy.")

    def save_calibration(self) -> None:
        """Store the calibration of the widgets with the acquisition and redraw."""
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        store.set_calibration(acq.acq_id, self._calibration_from_widgets())
        self._refresh_record()
        self._draw()

    def _show_controls(self) -> None:
        ref = self.ref_select.value
        self.ref_value.visible = ref in ("c1s", "internal")
        self.ref_region.visible = ref in ("internal", "preset")
        self.preset_select.visible = ref == "preset"
        self.manual_shift.visible = ref == "manual"

    # ---- sample values (state, potential)

    def _on_state(self, event: Any) -> None:
        if self._loading:
            return
        self._safe(lambda: self._update(state=event.new))

    def _on_potential(self, event: Any) -> None:
        if self._loading:
            return
        self._safe(lambda: self._update(potential_V=event.new))

    def _flip(self) -> None:
        if self.pot_input.value is not None:
            self.pot_input.value = -float(self.pot_input.value)

    def _update(self, **fields: Any) -> None:
        store, acq = self.store, self.acquisition
        if store is None or acq is None:
            return
        store.update_acquisition(acq.acq_id, **fields)
        self._refresh_record()
        self._paint_sample()
        self._library_changed()

    def _confirm(self) -> None:
        def _do() -> None:
            store, acq = self.store, self.acquisition
            if store is None or acq is None:
                return
            store.confirm_filename_tokens(acq.acq_id)
            self._refresh_record()
            self._paint_sample()
            self._library_changed()

        self._safe(_do)

    def _on_threshold(self, event: Any) -> None:
        if self._loading or event.new is None:
            return

        def _do() -> None:
            store = self.store
            if store is not None:
                store.set_check_sign_threshold(event.new)
                self._paint_sample()

        self._safe(_do)

    def _paint_sample(self) -> None:
        acq, store = self.acquisition, self.store
        if acq is None or store is None:
            return
        pending = acq.unconfirmed_tokens
        self.state_select.stylesheets = [AMBER_CSS] if "state" in pending else []
        self.pot_input.stylesheets = [AMBER_CSS] if "potential" in pending else []
        self.confirm_btn.visible = bool(pending)
        kind = (
            "<span class='kabal-status-badge kabal-xps-kind' title='Surface-only = no sputtering; sputtered = a depth profile'>"
            f"{html.escape(acq.sample_kind_label)}</span>"
        )
        bits = [kind]
        if pending:
            names = ", ".join(sorted(pending))
            bits.append(
                f"<span class='kabal-status-badge kabal-badge-amber' title='Read from the position / file name: {html.escape(names)}'>"
                f"from name, unconfirmed: {html.escape(names)}</span>"
            )
        if store.needs_sign_check(acq):
            bits.append(
                "<span class='kabal-status-badge kabal-badge-amber kabal-xps-check-sign' title='A discharged sample with a positive "
                "potential near 0 V: the minus may be missing from the name. Use ± to flip the sign.'>check sign</span>"
            )
        self.sample_note.object = " ".join(bits)

    # ------------------------------------------------------------------------------------------------------------ drawing

    def _draw(self) -> None:
        store, acq = self.store, self.acquisition
        if store is None or acq is None or self.current_region is None:
            self.plot.object = message_figure("No XPS acquisition")
            return
        region = next((r for r in self.regions if r.key == self.current_region), None)
        if region is None:
            self.plot.object = message_figure("Choose a region")
            return
        result = store.calibration_result(acq.acq_id)
        self.last_result = result
        be, y = store.key_data(region.key)
        calibrated = self.axis_toggle.value == AXIS_CALIBRATED
        shift = result.shift_eV if result.ok else 0.0
        marker = None
        cal = acq.calibration
        if result.measured_eV is not None and result.reference_region == region.key:
            marker = result.measured_eV + (shift if calibrated else 0.0)
        pe = f" · pass energy {region.pass_energy_eV:g} eV" if region.pass_energy_eV else ""
        src = f" · file {region.source}" if len(self.members) > 1 else ""
        note = cal.label if (calibrated and cal.reference != "none" and result.ok) else None
        self.plot.object = build_region_figure(be, y, f"{region.line} · {acq.name}{src}{pe}", shift, calibrated, marker, note)
        color = "#15803d" if result.ok else "#b45309"
        axis_note = "" if calibrated or cal.reference == "none" else " (plot shows the axis as measured)"
        self.cal_line.object = (
            f"<div class='kabal-card-footer' style='font-size:12.5px; color:{color};'>{html.escape(result.message)}{axis_note}"
            f"<span style='color:#64748b;'> · applies to every region of {html.escape(acq.acq_id)}"
            f"{' (every file of the sample)' if len(self.members) > 1 else ''}</span></div>"
        )

    # ------------------------------------------------------------------------------------------------------------ tests

    def select_region_label(self, label: str) -> None:
        """Show the region with this label (tests and callers that know the label)."""
        self.region_select.value = self.region_select.options[label]

    def set_calibration(self, cal: Calibration) -> None:
        """Set the widgets to ``cal`` and store it (one store write)."""
        self._loading = True
        try:
            self.ref_select.value = cal.reference
            if cal.reference in ("c1s", "internal"):
                self.ref_value.value = ev_text(cal.reference_eV)
            if cal.region_key is not None:
                self.ref_region.value = cal.region_key
            if cal.manual_shift_eV is not None:
                self.manual_shift.value = cal.manual_shift_eV
            if cal.preset_id is not None:
                self.preset_select.value = cal.preset_id
        finally:
            self._loading = False
        self._show_controls()
        self._safe(self.save_calibration)


__all__ = ["AXIS_CALIBRATED", "AXIS_MEASURED", "XpsSection"]
