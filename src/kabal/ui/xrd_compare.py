"""XRD plot types of the Compare view (Phase 11b / 11c).

XRD is one more technique, so these types live in Compare's Plot dropdown beside Profile, dQ/dV, EIS...: they appear when the project has
XRD scans. Choosing one replaces the side panel's cycling controls with this section. The experiment picker is not restricted: any technique
can be checked, in any mix (experiments without XRD are named in a note under the plot).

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
from typing import Any

import panel as pn

from kabal.core.plot_text import LABEL_MODES
from kabal.core.plotspec import PlotSpec
from kabal.core.xrd.heatmap import LABELS as NORM_LABELS
from kabal.core.xrd.path import LABEL_TEXT_LABELS, PATH_DIRECTION_LABELS, SCAN_ORDER_LABELS, Y_LABEL_LABELS
from kabal.core.xrd.processing import ProcessingParams
from kabal.storage.xrd import XrdStoreError
from kabal.storage.xrd_service import MEASURED_PREFIX, XrdService
from kabal.ui import debounce
from kabal.ui import xrd_render as xr
from kabal.ui.axis_range_controls import AxisRangeControls
from kabal.ui.expanded_panel import FLEX_COLUMN, heading
from kabal.ui.properties_sidebar import TOGGLE_BUTTON_GROUP_CSS
from kabal.ui.search_combo import SearchCombo
from kabal.ui.section_card import NO_SHRINK
from kabal.ui.style import GRID, TOOLBAR_CHECK_CSS, TOOLBAR_FIELD_CSS
from kabal.ui.xrd_identify import IdentifyControls
from kabal.ui.xrd_reference_peak import NORM_TIP
from kabal.ui.xrd_semiquant import SemiQuantCard, SqColumn
from kabal.ui.xrd_widgets import (
    AXIS_OPTIONS,
    REFERENCE_ACCEPT,
    RefPicker,
    WindowNavigator,
    chosen_structure,
    offer_structures,
    reference_upload_html,
    section_card,
    structure_picker,
    uploaded_files,
)

logger = logging.getLogger(__name__)

#: Plot dropdown label -> PlotSpec kind (in the order of the dropdown)
XRD_PLOT_TYPES = {
    "XRD cascade": "xrd_cascade", "XRD overlay": "xrd_compare", "XRD vs state of charge": "xrd_soc",
    "XRD heatmap vs potential": "xrd_heatmap", "XRD difference": "xrd_diff", "XRD phase evolution": "xrd_phase_evol",
    "XRD operando": "xrd_operando", "XRD reflection tracking": "xrd_peak_track", "XRD peak windows": "xrd_window_track",
}  # fmt: skip
#: Offered only when the compared experiments have scans taken during the cycling (see :meth:`XrdCompare.operando_available`)
CONDITIONAL_TYPES = ("XRD operando",)
#: Only for panels made before Phase 11d (replaced by the phase evolution): they still open, but the view selector does not offer them
LEGACY_TYPES = ("XRD reflection tracking",)
#: The compact view selector inside the XRD controls: label -> plot type
VIEW_LABELS = {
    "Cascade": "XRD cascade",
    "Overlay": "XRD overlay",
    "vs state of charge": "XRD vs state of charge",
    "Heatmap vs potential": "XRD heatmap vs potential",
    "Difference": "XRD difference",
    "Phase evolution": "XRD phase evolution",
    "Peak windows": "XRD peak windows",
    "Operando": "XRD operando",
}
EVOL_NORMS = {"Relative to the largest area": "max", "Relative to the first scan": "first", "Integrated area": "none"}
RAW_CHOICE, ACTIVE_CHOICE = "raw", "active"
VERSION_PREFIX = "v:"  # a saved processed pattern chosen by NAME (a name can exist on several scans of an experiment)
LABEL_OF_KIND = {v: k for k, v in XRD_PLOT_TYPES.items()}
NORMALISE_CHOICES = xr.NORMALISE_CHOICES
COMPARE_NORM_TIP = NORM_TIP
HEATMAP_NORM_CHOICES = {
    "Area over a common 2θ range": "area", "Maximum": "max", "Internal reference peak": "peak", "Reference peak (area)": "ref_area",
}  # fmt: skip
COLOR_SCALES = {"Square root": "sqrt", "Linear": "linear", "Logarithmic": "log"}
HEATMAP_MODES = {"Intensity": "intensity", "Difference to a reference scan": "difference"}
CLIP_TIP = (
    "The colour scale runs from the (100 − p)-th to the p-th percentile of the values shown, so one hot pixel does not wash out "
    "the weak peaks. 100 = the full range. The scale follows the 2θ window shown."
)
NOISE_TIP = (
    "√ and logarithmic scales stretch small values, and with them the noise. Values below k × the noise level of the patterns "
    "(estimated from the point-to-point scatter) are drawn black. k = 0 turns the gate off."
)
COLUMN_TIP = (
    "Every 2θ column is divided by its own maximum over the scans, so a weak and a strong reflection are equally bright and the "
    "colour shows how each one changes with potential. Columns whose maximum is below the noise gate are black. "
    "Use baseline-subtracted patterns: a pedestal under the peaks counts as signal in every column. "
    "Not available with 'Difference to a reference scan'."
)
TRACK_X = {"Potential (V)": "potential", "Reaction path": "path", "Time (h)": "time", "Scan index": "index"}
OPERANDO_Y = {"Time (h)": "time", "Scan index": "index"}
DATA_CHOICES = {"Processed": "processed", "Raw": "raw"}
SOC_TITLE = "Ex-situ XRD at selected states of charge"
SOC_HELP = "Draw the voltage profile of a cycling experiment next to the patterns and mark where each ex-situ sample was taken"
#: the plot kinds with "Identify peaks" (Part 4, 2026-11-19)
IDENTIFY_KINDS = ("xrd_cascade", "xrd_soc")

_NUMERIC = (pn.widgets.FloatInput, pn.widgets.IntInput, pn.widgets.TextAreaInput, pn.widgets.FloatSlider)  # debounced (a slider drag too)


def heatmap_top_note(saturating: bool, saturate_pct: float, clip_pct: float) -> str:
    """The note under the saturation slider: what it does, and which of the two tops of the colour scale is in effect (review of
    2026-11-20: the clip percentile is greyed out while the slider is below 100 %)."""
    if saturating:
        effect = (f"<b>In effect: saturation at {saturate_pct:g} % of the maximum</b> (the clip percentile is not used while the slider "
                  f"is below 100 %).")  # fmt: skip
    else:
        effect = f"<b>In effect: the clip percentile ({clip_pct:g})</b>. Move the slider below 100 % to saturate by hand."
    return (
        "<div style='font-size:11px;color:#64748b;'>Every value above this share of the maximum shown takes the top colour (marked "
        f"\"≥ x %\" on the colour bar), so weaker peaks get the colour range. {effect}</div>"
    )


class XrdCompare:
    """State, widgets and figures of the XRD plot types of one ``CompareView``."""

    def __init__(self, host: Any, badge: debounce.UpdatingBadge | None = None) -> None:
        self.host = host
        self._service: XrdService | None = None
        self._silent = False
        self._offered: set[str] = set()
        self._ticked_before: set[str] = set()  # sample-only entries that were ticked in the Library at the last sync
        self.plot_type = "XRD cascade"
        #: the small "updating…" indicator near the plot (the Compare view puts its pane above the figure)
        self.updating = badge or debounce.UpdatingBadge()
        self._deb = debounce.Debouncer(self._refresh_now, self.updating)
        w = {"margin": 0, "sizing_mode": "stretch_width"}

        #: the scans drawn: every scan of the experiments chosen in the Library (+ the ticked sample entries). Not shown: the Library is the picker.
        self.scans = pn.widgets.MultiChoice(
            name="Scans", options={}, value=[], css_classes=["kabal-xrd-cmp-scans"], **w
        )
        #: scans drawn as measured (the others use their active processing or a saved version): derived from the pattern choice of each row
        self.raw_scans: set[str] = set()
        #: per experiment (or sample entry): which pattern to use: ``active``, ``raw`` or ``v:<name of a saved processed pattern>``
        self.pattern_choice: dict[str, str] = {}
        self._pattern_rows = pn.Column(
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-pattern-rows"], styles=dict(FLEX_COLUMN)
        )
        self.view = pn.widgets.Select(
            name="View",
            options=[k for k in VIEW_LABELS if k != "Operando"],
            value="Cascade",
            css_classes=["kabal-xrd-view-select"],
            **w,
        )
        # round 1128: the view controls are a toolbar attached to the top of the plot card (``toolbar``), as in the workspace
        self.axis = pn.widgets.Select(
            name="x axis", options=AXIS_OPTIONS, value="2theta", width=84, height=32, margin=0, css_classes=["kabal-xrd-axis"],
            stylesheets=[TOOLBAR_FIELD_CSS], description="x axis: 2θ, or d / Q (each scan converts with its own wavelength)",
        )  # fmt: skip
        self.navigator = WindowNavigator(self._changed)
        self.norm = pn.widgets.Select(
            name="Normalise patterns to", options=NORMALISE_CHOICES, value="max", css_classes=["kabal-xrd-norm"], **w
        )
        self.offset = pn.widgets.FloatInput(
            name="Spacing between patterns (blank = automatic)",
            value=None,
            start=0.0,
            step=0.1,
            css_classes=["kabal-xrd-offset"],
            **w,
        )
        # 1123c: one vertical scale for every trace of the stack (after normalisation, before the offsets: the spacing stays)
        self.y_scale = pn.widgets.FloatInput(
            name="Vertical scale ×", value=1.0, start=1.0, end=20.0, step=0.5, css_classes=["kabal-xrd-yscale"], **w
        )
        self.clip_next = pn.widgets.Checkbox(name="Clip at the next trace", value=False, margin=0, css_classes=["kabal-xrd-clip-next"])
        # 1123i: the factor is no part of a production figure: shown (appended to the y-axis title) only when asked for
        self.show_scale = pn.widgets.Checkbox(name="Show vertical scale factor", value=False, margin=0, css_classes=["kabal-xrd-show-scale"])
        self.log_y = pn.widgets.Checkbox(name="log y", value=False, height=32, margin=0, css_classes=["kabal-xrd-logy"], stylesheets=[TOOLBAR_CHECK_CSS])
        self.grid = pn.widgets.Checkbox(name="grid", value=False, height=32, margin=0, css_classes=["kabal-xrd-grid"], stylesheets=[TOOLBAR_CHECK_CSS])
        self.ref_picker = RefPicker(title="Reference phases (CIF)")
        self.refs = self.ref_picker.choice  # options / value: the ticked phase ids, in the order they were ticked
        # add a CIF / peak list to the project's library right here (the same library as the Experiment Phases tab)
        self.ref_file = pn.widgets.FileInput(
            accept=REFERENCE_ACCEPT,
            multiple=True,  # several CIF files at once (2026-11-19)
            margin=0,
            css_classes=["kabal-xrd-cmp-ref-file"],
            sizing_mode="stretch_width",
        )
        self.ref_name = pn.widgets.TextInput(
            name="",
            placeholder="Name (optional; one file only)",
            margin=0,
            css_classes=["kabal-xrd-cmp-ref-name"],
            sizing_mode="stretch_width",
        )
        self.ref_add = pn.widgets.Button(
            name="Add to library",
            button_type="default",
            margin=0,
            css_classes=["kabal-xrd-cmp-ref-add"],
            sizing_mode="stretch_width",
        )
        self.ref_add.on_click(lambda _e: self._add_reference())
        self.ref_block = structure_picker("kabal-xrd-cmp-ref-block")  # round 1128: one CIF, several structures
        self.ref_file.param.watch(lambda _e: setattr(self.ref_block, "visible", False), "value")
        # Part 4 (2026-11-19): Identify peaks against every checked reference (cascade and vs state of charge)
        self.identify = IdentifyControls(lambda: self._identify_changed(), lambda: self._estimate_zero_shift(), css="kabal-xrd-id",
                                         results_apart=True, on_add_phase=self._open_library)  # fmt: skip
        #: round 1128: "+ Add phase" opens the side panel's Reference phases section and brings it into view (a script, run once per click)
        self._jump = pn.pane.HTML("", margin=0, width=0, height=0, css_classes=["kabal-xrd-jump"])
        self.ref_msg = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-cmp-ref-msg"], sizing_mode="stretch_width")
        # a measured reference: any scan of the project (a pristine reagent, a precursor, an earlier cycle), drawn like a CIF phase
        self.measured: list[str] = []  # scan ids, in the order they were chosen
        self._meas_labels: dict[str, str] = {}  # label -> scan id (every scan of the project)
        self.meas_combo = SearchCombo(
            options=[],
            placeholder="Search the project's scans…",
            css_classes=["kabal-xrd-meas-combo"],
            margin=0,
            sizing_mode="stretch_width",
        )
        self.meas_combo.param.watch(self._measured_chosen, "committed")
        self.meas_mode = pn.widgets.RadioButtonGroup(
            name="Draw as", options={"Sticks": "sticks", "Draw as profile": "pattern"}, value="sticks", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-xrd-meas-mode"], margin=0, sizing_mode="stretch_width",
        )  # fmt: skip
        # 1123e: "Reference sticks: Show | Hide": the reference lanes under the patterns (the identification symbols stay)
        self.show_sticks = pn.widgets.RadioButtonGroup(
            name="Reference sticks", options={"Show": True, "Hide": False}, value=True, button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-xrd-sticks"], margin=0, sizing_mode="stretch_width",
        )  # fmt: skip
        from kabal.ui.xrd_ref_display import RefDisplayControls

        self.refdisp = RefDisplayControls(lambda: self._changed())  # 1123i: stick height / scale / minimum / panel / guide lines
        self._sticks_head = pn.pane.HTML("<div style='font-size:12px; font-weight:600; color:#475569;'>Reference sticks</div>", margin=0)
        self.meas_list = pn.Column(
            margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-meas-list"], styles=dict(FLEX_COLUMN)
        )
        # state of charge
        self.prof_exp = pn.widgets.Select(
            name="Voltage profile of experiment", options={}, css_classes=["kabal-xrd-prof-exp"], **w
        )
        self.prof_cycle = pn.widgets.IntInput(name="Cycle", value=1, start=1, css_classes=["kabal-xrd-prof-cycle"], **w)
        self.prof_dir = pn.widgets.RadioButtonGroup(
            name="Direction", options={"Charge": "charge", "Discharge": "discharge"}, value="charge", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-xrd-prof-dir"], margin=0, sizing_mode="stretch_width",
        )  # fmt: skip
        # heatmap
        self.hm_norm = pn.widgets.Select(
            name="Heatmap normalisation (required)",
            options=HEATMAP_NORM_CHOICES,
            value="area",
            css_classes=["kabal-xrd-hm-norm"],
            **w,
        )
        self.hm_peak = pn.widgets.FloatInput(
            name="Reference reflection (°2θ)",
            value=None,
            start=0.0,
            end=180.0,
            step=0.1,
            css_classes=["kabal-xrd-hm-peak"],
            **w,
        )
        self.hm_scale = pn.widgets.Select(
            name="Colour scale", options=COLOR_SCALES, value="sqrt", css_classes=["kabal-xrd-hm-scale"], **w
        )
        self.hm_note = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-hm-note"], sizing_mode="stretch_width")
        self.hm_mode = pn.widgets.RadioButtonGroup(
            name="Heatmap shows", options=HEATMAP_MODES, value="intensity", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-xrd-hm-mode"], margin=0, sizing_mode="stretch_width",
        )  # fmt: skip
        self.hm_ref = pn.widgets.Select(
            name="Reference scan (subtracted from every row)", options={}, css_classes=["kabal-xrd-hm-ref"], **w
        )
        self.hm_clip = pn.widgets.FloatInput(
            name="Colour clip percentile", value=99.0, start=50.0, end=100.0, step=0.5, description=CLIP_TIP,
            css_classes=["kabal-xrd-hm-clip"], **w,
        )  # fmt: skip
        self.hm_noise_k = pn.widgets.FloatInput(
            name="Noise gate k (√ / log scales)", value=3.0, start=0.0, end=100.0, step=0.5, description=NOISE_TIP,
            css_classes=["kabal-xrd-hm-noisek"], **w,
        )  # fmt: skip
        self.hm_column = pn.widgets.Checkbox(
            name="Normalise each 2θ column", value=False, margin=0, css_classes=["kabal-xrd-hm-column"]
        )
        # 2026-11-19: the order of the scans in "vs state of charge", the cascade and the heatmap (stored in the PlotSpec's display)
        self.scan_order = pn.widgets.Select(  # a dropdown: three buttons do not fit the side panel at 1280 px
            name="Order scans by", options=SCAN_ORDER_LABELS, value="path", css_classes=["kabal-xrd-scan-order"],
            description="Reaction path (default): from the top down, pristine, then discharge (potential falling), then charge (rising), per "
                        "cycle; amber when a scan has no state (placed last). Potential: by the scans' potential, lowest at the bottom. "
                        "Acquisition order: by the scans' acquisition time, first at the top.",
            **w,
        )  # fmt: skip
        # 2026-11-20: the y-axis labels of the cascade, the ordered "vs state of charge" and the heatmap rows (stored in the PlotSpec)
        self.y_labels = pn.widgets.Select(
            name="Y-axis labels", options=Y_LABEL_LABELS, value="potential", css_classes=["kabal-xrd-y-labels"],
            description="Potential labels: one tick per scan at its baseline (Pristine, D 0.50 V, C 1.65 V), no numeric scale. Relative "
                        "intensity: the intensity scale, with the order label in front of each name on the right. Sample name: the scan "
                        "names as the ticks.",
            **w,
        )  # fmt: skip
        # 2026-11-20 (second round): what the labels say, and the names right of the plot with "Potential labels" (off: full width)
        self.label_text = pn.widgets.Select(
            name="Label text", options=LABEL_TEXT_LABELS, value="state_potential", css_classes=["kabal-xrd-label-text"],
            description="State + potential: Pristine, D −0.40 V, C 1.65 V. Potential only: −0.40 V. Display name: the scan's name. Full "
                        "name: the file name it was read from. Long labels are cut with … (the full text is in the hover).",
            **w,
        )  # fmt: skip
        self.side_names = pn.widgets.Checkbox(
            name="Also show names on the right", value=False, margin=(4, 8, 4, 8), css_classes=["kabal-xrd-side-names"]
        )
        # 2026-11-20: the direction of the reaction path (Auto = from the linked cycling data's first half-cycle, else discharge first)
        self.path_dir = pn.widgets.Select(
            name="Reaction path direction", options=PATH_DIRECTION_LABELS, value="auto", css_classes=["kabal-xrd-path-dir"],
            description="Auto: the direction of the first half-cycle of the cycling experiment the scans are linked to; without one, discharge "
                        "first (said in amber). Charge first: charge scans by increasing potential, then discharge scans by decreasing potential.",
            **w,
        )  # fmt: skip
        self.path_dir_note = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-path-dir-note"], sizing_mode="stretch_width")
        # 2026-11-19: manual saturation and the two-scale colour bar (stored in the PlotSpec's heatmap settings)
        self.hm_saturate = pn.widgets.FloatSlider(
            name="Saturate above (% of max)", value=100.0, start=5.0, end=100.0, step=1.0, format="0", css_classes=["kabal-xrd-hm-saturate"],
            margin=(4, 8, 4, 8), sizing_mode="stretch_width",
        )  # fmt: skip
        self.hm_saturate_tip = pn.pane.HTML(
            heatmap_top_note(False, 100.0, 99.0), margin=(0, 8, 4, 8), sizing_mode="stretch_width", css_classes=["kabal-xrd-hm-top-note"],
        )  # fmt: skip
        self.hm_colour_mode = pn.widgets.RadioButtonGroup(
            name="Colour bar", options={"One scale": "single", "Two scales": "two_scale"}, value="single", button_type="default",
            stylesheets=[TOGGLE_BUTTON_GROUP_CSS], css_classes=["kabal-xrd-hm-colour-mode"], margin=(4, 8, 4, 8), sizing_mode="stretch_width",
        )  # fmt: skip
        self.hm_split = pn.widgets.FloatInput(
            name="Split at (% of max)", value=20.0, start=0.1, end=99.9, step=1.0, css_classes=["kabal-xrd-hm-split"],
            description="Below this share of the maximum the Viridis map, above it a red map with its own gradient, so strong peaks still "
                        "show relative differences. The split is marked on the colour bar.",
            **w,
        )  # fmt: skip
        # the reference peak of "Reference peak (area)": a project setting shared by Display, the heatmap and peak windows
        #: the reference window and the peak windows are stored in Q (Å⁻¹); these controls show them in the axis chosen next
        self.ref_axis = pn.widgets.Select(
            name="Type the windows in", options=AXIS_OPTIONS, value="2theta", css_classes=["kabal-xrd-ref-axis"], **w
        )
        self.ref_lo = pn.widgets.FloatInput(
            name="Reference peak from (°2θ)", value=None, start=0.0, end=180.0, step=0.1, css_classes=["kabal-xrd-ref-lo"], **w
        )
        self.ref_hi = pn.widgets.FloatInput(
            name="Reference peak to (°2θ)", value=None, start=0.0, end=180.0, step=0.1, css_classes=["kabal-xrd-ref-hi"], **w
        )
        self.ref_win_msg = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-ref-msg"], sizing_mode="stretch_width")
        # peak windows (no CIF needed)
        self.win_text = pn.widgets.TextAreaInput(
            name="Peak windows (one per line: name: from–to)", value="", rows=4, placeholder="LPSCl (220): 29.5–30.5\nV2S3: 15.0–16.0",
            description="Typed in the axis chosen below (2θ in degrees, Q in Å⁻¹, d in Å); stored in Q and converted for each scan with its own wavelength.",
            css_classes=["kabal-xrd-win-text"], **w,
        )  # fmt: skip
        self.win_rel = pn.widgets.Checkbox(
            name="Areas relative to the reference peak", value=True, margin=0, css_classes=["kabal-xrd-win-rel"]
        )
        self.win_x = pn.widgets.Select(
            name="Horizontal axis", options=TRACK_X, value="potential", css_classes=["kabal-xrd-win-x"], **w
        )
        #: the unit of the windows, the centre and the FWHM (each scan converted with its own wavelength); the same choice as
        #: ``ref_axis`` (the two selectors are kept equal: the setting appears in two cards)
        self.wt_axis = pn.widgets.Select(
            name="Windows, centre and FWHM in", options=AXIS_OPTIONS, value="2theta", css_classes=["kabal-xrd-wt-axis"], **w
        )
        self._typed_key: tuple[str, float] | None = None  # (axis, wavelength) the typed windows are shown in
        # difference
        self.diff_ref = pn.widgets.Select(
            name="Reference scan (subtracted from the others)", options={}, css_classes=["kabal-xrd-diff-ref"], **w
        )
        self.diff_align = pn.widgets.Checkbox(
            name="Align each scan in 2θ to the reference first",
            value=False,
            margin=0,
            css_classes=["kabal-xrd-diff-align"],
        )
        self.diff_smooth = pn.widgets.IntInput(
            name="Noise filter on the difference (points, 0 = off)",
            value=0,
            start=0,
            end=201,
            step=2,
            css_classes=["kabal-xrd-diff-smooth"],
            **w,
        )
        # reflection tracking
        self.trk_center = pn.widgets.FloatInput(
            name="Reflection near (°2θ)",
            value=None,
            start=0.0,
            end=180.0,
            step=0.1,
            css_classes=["kabal-xrd-trk-center"],
            **w,
        )
        self.trk_window = pn.widgets.FloatInput(
            name="Fit window (°)", value=1.0, start=0.05, end=20.0, step=0.1, css_classes=["kabal-xrd-trk-window"], **w
        )
        self.trk_gate = pn.widgets.FloatInput(
            name="Max. shift between scans (°)",
            value=0.3,
            start=0.0,
            end=10.0,
            step=0.05,
            css_classes=["kabal-xrd-trk-gate"],
            **w,
        )
        self.trk_gap = pn.widgets.IntInput(
            name="Scans it may be missing", value=2, start=0, end=10, css_classes=["kabal-xrd-trk-gap"], **w
        )
        self.trk_x = pn.widgets.Select(
            name="Horizontal axis", options=TRACK_X, value="potential", css_classes=["kabal-xrd-trk-x"], **w
        )
        # operando
        self.op_y = pn.widgets.Select(
            name="Vertical axis", options=OPERANDO_Y, value="time", css_classes=["kabal-xrd-op-y"], **w
        )
        self.op_voltage = pn.widgets.Checkbox(
            name="Show the voltage profile", value=True, margin=0, css_classes=["kabal-xrd-op-voltage"]
        )
        # phase evolution
        self.evol_window = pn.widgets.FloatInput(
            name="Integration window (° 2θ)",
            value=1.0,
            start=0.1,
            end=20.0,
            step=0.1,
            css_classes=["kabal-xrd-evol-window"],
            **w,
        )
        self.evol_norm = pn.widgets.Select(
            name="Normalise areas", options=EVOL_NORMS, value="max", css_classes=["kabal-xrd-evol-norm"], **w
        )
        self.evol_x = pn.widgets.Select(
            name="Horizontal axis", options=TRACK_X, value="potential", css_classes=["kabal-xrd-evol-x"], **w
        )
        self.notes = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-notes"], sizing_mode="stretch_width")

        for wd in (self.view, self.scans, self.axis, self.norm, self.offset, self.y_scale, self.clip_next, self.show_scale, self.show_sticks, self.log_y, self.grid, self.refs, self.meas_mode, self.prof_exp, self.prof_cycle, self.prof_dir,
                   self.scan_order, self.path_dir, self.y_labels, self.label_text, self.side_names,
                   self.hm_mode, self.hm_ref, self.hm_clip, self.hm_noise_k, self.hm_column, self.hm_saturate, self.hm_colour_mode,
                   self.hm_split, self.ref_axis, self.ref_lo, self.ref_hi, self.win_text,
                   self.win_rel, self.win_x, self.wt_axis, self.hm_norm, self.hm_peak, self.hm_scale, self.diff_ref, self.diff_align, self.diff_smooth, self.trk_center, self.trk_window, self.trk_gate, self.trk_gap,
                   self.trk_x, self.op_y, self.op_voltage, self.evol_window, self.evol_norm, self.evol_x):  # fmt: skip
            wd.param.watch(self._widget_changed, "value")

        # D1: titled sections, one per job
        self._sec_view = section_card("View", self.view, self.scan_order, self.path_dir, self.path_dir_note, self.y_labels,
                                      self.label_text, self.side_names, css="kabal-xrd-cmp-sec-view", open=True)  # fmt: skip
        self._sec_scans = section_card("Patterns", self._pattern_rows, css="kabal-xrd-cmp-sec-scans", open=True,
                                       note="One row per selected experiment: choose the pattern to use (the active processing, the counts as measured, or a processed "
                                            "pattern saved in its XRD workspace).")  # fmt: skip
        # Phase 8d review round: fixed axis ranges of the plot shown (its look; stored with the ☆ panel)
        self.ranges = AxisRangeControls(lambda: getattr(self.host, "_one_plot_pane", None))
        self._sec_axis = section_card("Axis ranges", self.ranges.box, css="kabal-xrd-cmp-sec-axis",
                                      note="The x axis, log y, grid and the window are in the toolbar above the plot.")  # fmt: skip
        self._sec_display = section_card("Display", self.norm, self.offset, self.y_scale, self.clip_next, self.show_scale,
                                         css="kabal-xrd-cmp-sec-display")  # fmt: skip
        self.toolbar = self._build_toolbar()
        self._sec_refs = section_card(
            "Reference phases",
            self.ref_picker.box,
            self._sticks_head, self.show_sticks, self.refdisp.box,
            pn.pane.HTML("<div style='font-size:12px; font-weight:600; color:#475569;'>Add a CIF or peak list to the library</div>", margin=0),
            self.ref_file, self.ref_name, self.ref_block, self.ref_add, self.ref_msg,
            pn.pane.HTML("<div style='font-size:12px; font-weight:600; color:#475569; margin-top:4px;'>Measured reference</div>", margin=0),
            self.meas_combo, self.meas_list, self.meas_mode,
            css="kabal-xrd-cmp-sec-refs", open=True,
            note="Stick lines (or a scaled pattern, for a measured reference) are drawn below the patterns, one colour and label per phase. "
                 "The library is the same as in the Phases tab of the XRD workspace.",
        )  # fmt: skip
        # round 1128: Identify peaks lives under the plot (``below``): the Phases card, the peaks line and table, Settings ⚙
        # 2026-11-20: semi-quantification from the identified phases (never wt%), shown again from the last figure when its controls change
        self.sq = SemiQuantCard(lambda: self._show_semiquant())
        self._last_out: xr.FigureOut | None = None
        #: full width under the plot (the Compare view puts it after the plot card)
        self.below = pn.Column(
            self.identify.panel, self.sq.card, self._jump, sizing_mode="stretch_width", margin=0, visible=False,
            css_classes=["kabal-xrd-cmp-below"],
            # round 1128: the plot container grows into any spare height of the plots region (flex-grow 1); this block takes it instead
            # (its cards stay at its top), so the Phases card follows the plot card directly
            styles={**FLEX_COLUMN, **NO_SHRINK, "gap": f"{GRID}px", "flex": "1000 0 auto", "justify-content": "flex-start"},
        )  # fmt: skip
        self.prof_note = pn.pane.HTML("", margin=0, css_classes=["kabal-xrd-prof-note"], sizing_mode="stretch_width")
        self._sec_soc = section_card(
            SOC_TITLE + ": voltage profile", self.prof_exp, self.prof_note, self.prof_cycle, self.prof_dir, css="kabal-xrd-cmp-sec-soc",
            note=SOC_HELP, open=True,
        )  # fmt: skip
        self._sec_ref = section_card(
            "Reference peak", self.ref_axis, self.ref_lo, self.ref_hi, self.ref_win_msg, css="kabal-xrd-cmp-sec-ref", open=True,
            note="An internal standard (for example an isolated LPSCl reflection): every pattern is divided by the area of this window above "
                 "a straight local baseline. The window is a project setting stored in Q (Å⁻¹), so it means the same reflection for every "
                 "radiation: type it in 2θ, Q or d (each scan converts it with its own wavelength); it is shaded on the plot.",
        )  # fmt: skip
        self._sec_heatmap = section_card(
            "Heatmap", self.hm_mode, self.hm_ref, self.hm_norm, self.hm_peak, self.hm_scale, self.hm_column, self.hm_clip, self.hm_noise_k,
            self.hm_saturate, self.hm_saturate_tip, self.hm_colour_mode, self.hm_split,
            self.hm_note, css="kabal-xrd-cmp-sec-heatmap", open=True,
        )  # fmt: skip
        self._sec_wtrack = section_card(
            "Peak windows", self.win_text, self.win_rel, self.win_x, self.wt_axis, css="kabal-xrd-cmp-sec-wtrack", open=True,
            note="Area, centre and FWHM of each window (±1σ) across the scans, without a CIF. Area = integral above a straight line through "
                 "the window ends; centre and FWHM from a pseudo-Voigt fit; 1σ of the area from the counts. Windows are saved with the project.",
        )  # fmt: skip
        self._sec_diff = section_card("Difference", self.diff_ref, self.diff_align, self.diff_smooth, css="kabal-xrd-cmp-sec-diff",
                                      note="One pair per scan: the scan and the reference overlaid (same scale), and their difference below with a zero line. "
                                           "Aligning shifts the scan in 2θ by the cross-correlation with the reference (the shift is shown in the label).")  # fmt: skip
        self._sec_track = section_card("Reflection tracking", self.trk_center, self.trk_window, self.trk_gate, self.trk_gap, self.trk_x,
                                       css="kabal-xrd-cmp-sec-track", note="Position (and d), FWHM and area of one reflection against the potential.")  # fmt: skip
        self._sec_operando = section_card("Operando", self.op_y, self.op_voltage, css="kabal-xrd-cmp-sec-operando")
        self._sec_evol = section_card("Phase evolution", self.evol_window, self.evol_norm, self.evol_x, css="kabal-xrd-cmp-sec-evol",
                                      note="Area of each chosen phase's strongest reflection (window around its calculated position) against the potential, one line per phase. Each scan's state (▲ charged, ▼ discharged, ■ pristine, ? unknown) is set in the Experiment view.")  # fmt: skip
        self.box = pn.Column(
            heading("XRD"), self._sec_view, self._sec_scans, self._sec_axis, self._sec_display, self._sec_ref, self._sec_refs,
            self._sec_soc, self._sec_heatmap, self._sec_diff,
            self._sec_wtrack, self._sec_track, self._sec_evol, self._sec_operando, self.notes,
            sizing_mode="stretch_width", margin=0, visible=False, styles={**FLEX_COLUMN, **NO_SHRINK}, css_classes=["kabal-xrd-compare-controls"],
        )  # fmt: skip
        self._sync_boxes()

    def _build_toolbar(self) -> pn.FlexBox:
        """Round 1128: View [2θ ▾] [log y] [grid] │ Window [◀] n [▶] [Full], one row attached to the top of the plot card (the
        workspace's toolbar style: 8 px inside a group, a divider and 16 px between groups)."""

        def label(text: str | pn.pane.HTML) -> pn.pane.HTML:
            if isinstance(text, pn.pane.HTML):
                return text
            return pn.pane.HTML(
                f"<span style='font-size:14px;font-weight:400;color:#5b5e64;line-height:32px;'>{html.escape(text)}</span>", margin=0, height=32
            )

        def group(css: str, *objs: Any) -> pn.Row:
            return pn.Row(*objs, margin=0, css_classes=[css], styles={"align-items": "center", "flex-wrap": "nowrap", "gap": f"{GRID}px"})

        def divider() -> pn.pane.HTML:
            return pn.pane.HTML("<div style='width:1px;height:32px;background:#d6d3cc;'></div>", margin=(0, GRID, 0, GRID), height=32,
                                css_classes=["kabal-xrd-tb-divider"])  # fmt: skip

        view = group("kabal-xrd-tb-view", label("View"), self.axis, self.log_y, self.grid)
        self._tb_window = group("kabal-xrd-tb-window", label(self.navigator.label), self.navigator.row)
        self._tb_window_div = divider()
        return pn.FlexBox(
            view, self._tb_window_div, self._tb_window, margin=(0, 0, GRID, 0), align_items="center", sizing_mode="stretch_width",
            css_classes=["kabal-xrd-toolbar", "kabal-xrd-cmp-toolbar"], visible=False, styles={"row-gap": f"{GRID}px", "column-gap": "0"},
        )  # fmt: skip

    def _open_library(self) -> None:
        """"+ Add phase": open the Reference phases section of the side panel and bring it into view."""
        self._sec_refs.toggle(True)
        self._jump_n = getattr(self, "_jump_n", 0) + 1
        self._jump.object = (
            f"<script>/* {self._jump_n} */(function(){{const deep=(r,s)=>{{const w=document.createTreeWalker(r,NodeFilter.SHOW_ELEMENT);"
            "for(let n=w.currentNode;n;n=w.nextNode()){if(n.matches&&n.matches(s))return n;if(n.shadowRoot){const f=deep(n.shadowRoot,s);if(f)return f;}}"
            "return null;};setTimeout(()=>{const el=deep(document,'.kabal-xrd-cmp-sec-refs');if(el)el.scrollIntoView({behavior:'smooth',block:'start'});"
            "const i=deep(document,'.kabal-xrd-cmp-ref-search input');if(i)i.focus({preventScroll:true});},150);})();</script>"
        )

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
        return [
            k
            for k in XRD_PLOT_TYPES
            if k not in LEGACY_TYPES
            and (k not in CONDITIONAL_TYPES or (k == "XRD operando" and self.operando_available()))
        ]

    @property
    def last_type(self) -> str:
        """The XRD plot type the XRD button opens: the one used last, else the cascade."""
        return self.plot_type if self.plot_type in XRD_PLOT_TYPES else "XRD cascade"

    def is_active(self) -> bool:
        return self.host.active_one_plot_type in XRD_PLOT_TYPES

    @property
    def kind(self) -> str:
        return XRD_PLOT_TYPES[self.host.active_one_plot_type]

    # ------------------------------------------------------------------------------------------------------------ sync

    def on_type_changed(self) -> None:
        """The plot type changed: show the matching controls and rebuild the scan list. The picker is never restricted."""
        if self.is_active():
            self.plot_type = self.host.active_one_plot_type
        self._sync_boxes()
        if self.is_active():
            self.sync_scans()

    def _sync_boxes(self) -> None:
        active = self.is_active() if hasattr(self.host, "active_one_plot_type") else False
        self.box.visible = active
        k = XRD_PLOT_TYPES.get(getattr(self.host, "active_one_plot_type", ""), "")
        patterns = k in ("xrd_cascade", "xrd_compare", "xrd_soc", "xrd_diff")
        series_only = k in ("xrd_peak_track", "xrd_phase_evol", "xrd_window_track")
        self._sec_axis.visible = not series_only
        self.axis.visible = patterns or k == "xrd_heatmap"  # the heatmap's x axis: 2θ / Q / d (each scan's own wavelength)
        self.navigator.row.visible = not series_only
        self.toolbar.visible = active  # round 1128: the toolbar above the plot (grid is offered for every XRD view)
        self._tb_window.visible = self._tb_window_div.visible = not series_only
        self._sec_evol.visible = k == "xrd_phase_evol"
        self._sec_refs.visible = k in ("xrd_compare", "xrd_cascade", "xrd_soc", "xrd_phase_evol")
        # round 1128: the Phases card (with the Identify peaks switch) is under the plot of the cascade and "vs state of charge"
        self.below.visible = active and k in IDENTIFY_KINDS
        self.sq.card.visible = bool(self.identify.enabled.value)
        label = LABEL_OF_KIND.get(k, "")
        short = next((s for s, full in VIEW_LABELS.items() if full == label), None)
        if short is not None and short in list(self.view.options):
            self._set_view_silently(short)
        ordered = k in ("xrd_cascade", "xrd_soc", "xrd_heatmap")  # 2026-11-19: Potential | Reaction path | Acquisition order
        self._sec_display.visible = patterns
        self.scan_order.visible = ordered
        on_path = (ordered and self.scan_order.value == "path") or (k == "xrd_phase_evol" and self.evol_x.value == "path")
        self.path_dir.visible = self.path_dir_note.visible = on_path
        # the y labels: the cascade in any order; "vs state of charge" and the heatmap only when stacked (path / acquisition order)
        self.y_labels.visible = k == "xrd_cascade" or (ordered and self.scan_order.value != "potential")
        self.label_text.visible = self.y_labels.visible and self.y_labels.value != "intensity"
        self.side_names.visible = self.y_labels.visible and self.y_labels.value == "potential" and k in ("xrd_cascade", "xrd_soc")
        self.norm.visible = patterns
        self.log_y.visible = k == "xrd_compare"
        self.offset.visible = k == "xrd_cascade"
        self.show_sticks.visible = self._sticks_head.visible = k in ("xrd_compare", "xrd_cascade", "xrd_soc")  # 1123e
        self.refdisp.box.visible = self.show_sticks.visible  # 1123i
        # 1123c: the stacks only (the cascade; "vs state of charge" in path / acquisition order)
        self.y_scale.visible = self.clip_next.visible = k == "xrd_cascade" or (k == "xrd_soc" and self.scan_order.value != "potential")
        self.show_scale.visible = self.y_scale.visible
        self._sec_soc.visible = k == "xrd_soc"
        self._sec_heatmap.visible = k == "xrd_heatmap"
        self._sec_diff.visible = k == "xrd_diff"
        self._sec_track.visible = k == "xrd_peak_track"
        self._sec_operando.visible = k == "xrd_operando"
        self.hm_peak.visible = self.hm_norm.value == "peak"
        diff_mode = self.hm_mode.value == "difference"
        self.hm_ref.visible = diff_mode
        self.hm_column.disabled = diff_mode
        self.hm_noise_k.visible = diff_mode is False and (self.hm_column.value or self.hm_scale.value in ("sqrt", "log"))
        for wd in (self.hm_saturate, self.hm_saturate_tip, self.hm_colour_mode):  # intensity only: the difference map is diverging
            wd.visible = not diff_mode
        self.hm_split.visible = not diff_mode and self.hm_colour_mode.value == "two_scale"
        # review of 2026-11-20: one top of the colour scale is in effect at a time; the other control is greyed out and the note says which
        sat = float(self.hm_saturate.value if self.hm_saturate.value is not None else 100.0)
        saturating = not diff_mode and sat < 100.0
        self.hm_clip.disabled = saturating
        self.hm_saturate_tip.object = heatmap_top_note(saturating, sat, float(self.hm_clip.value or 99.0))
        self._sec_wtrack.visible = k == "xrd_window_track"
        need_ref = (
            (patterns and self.norm.value == "ref_area")
            or (k == "xrd_heatmap" and self.hm_norm.value == "ref_area")
            or (k == "xrd_window_track" and bool(self.win_rel.value))
        )
        self._sec_ref.visible = need_ref
        self.hm_note.object = (
            "<div style='font-size:12px; color:#9a3412;'>Intensities in the heatmap are <b>relative</b>: every pattern is normalised before "
            "the rows are compared (" + html.escape(NORM_LABELS[self.hm_norm.value]) + "). Rows are ordered by potential; scans without one are left out.</div>"
            + (f"<div style='font-size:12px; color:#475569; margin-top:4px;'>{html.escape(COLUMN_TIP)}</div>" if k == "xrd_heatmap" and self.hm_column.value else "")
        )  # fmt: skip

    def _set_view_silently(self, short: str) -> None:
        if self.view.value == short:
            return
        was, self._silent = self._silent, True
        try:
            self.view.value = short
        finally:
            self._silent = was

    def ensure_synced(self) -> None:
        """Rebuild the scan list when the compared experiments (or the experiments with XRD) changed since the last time."""
        key = (
            tuple(self.host.selected_experiment_ids),
            tuple(self.host.selected_scan_ids),
            tuple(self.experiments_with_xrd()),
        )
        if key != getattr(self, "_key", None):
            self._key = key
            self.sync_scans()

    # ----------------------------------------------------------------------------------------------- references

    def _show_path_direction(self, svc: XrdService, ids: list[str]) -> None:
        """The note under "Reaction path direction": what Auto found (amber when it fell back to discharge first)."""
        if not self.path_dir.visible:
            self.path_dir_note.object = ""
            return
        try:
            scans = [s for s in (svc.store.get_scan(i) for i in ids) if s is not None]
            way, fallback, note = xr.path_direction(svc, scans, self.path_dir.value)
        except Exception:  # never break the figure for the note; logged
            logger.exception("Could not resolve the reaction path direction")
            way, fallback, note = "discharge_first", True, "Auto: the direction could not be read; discharge first is assumed."
        label = next((k for k, v in PATH_DIRECTION_LABELS.items() if v == way), way)
        text = note or f"Using {label}."
        style = "color:#92400e;background:#fef3c7;border-radius:4px;padding:2px 6px;" if fallback else "color:#475569;"
        self.path_dir_note.object = f"<div class='kabal-xrd-path-dir-msg' style='font-size:11.5px;{style}'>{html.escape(text)}</div>"

    def _sync_identify_phases(self) -> None:
        """The checked references (library phases and measured scans) are the choices of Identify peaks' "Known present" / "Always show"."""
        names = {v: k for k, v in dict(self.refs.options).items()}
        svc = self.svc
        opts: dict[str, str] = {}
        for rid in self.all_refs():
            label = names.get(rid)
            if label is None and svc is not None and rid.startswith(MEASURED_PREFIX):
                scan = svc.store.get_scan(rid[len(MEASURED_PREFIX) :])
                label = f"{scan.name} (measured)" if scan is not None else rid
            opts[label or rid] = rid
        every: dict[str, str] = {}  # every reference of the library (to name a marked phase that is not ticked)
        try:
            every = {r.ref_id: r.name for r in svc.store.list_references()} if svc is not None else {}
        except Exception:  # only names; logged
            logger.exception("Could not list the reference library")
        styles = xr.stable_phase_styles(svc, list(opts.values())) if svc is not None else None  # 1123h: each phase's stored style
        self.identify.set_phases(opts, {**every, **{v: k for k, v in opts.items()}}, styles)
        self.refdisp.set_phases(opts)  # 1123i: the guide-line choices

    def _not_loaded_warnings(self, svc: XrdService) -> list[str]:
        """2026-11-20: "Load a CIF for <phase> to explain its peaks first" for each phase marked known present or internal standard that
        is not loaded (not ticked under Reference phases, or gone from the library), shown next to the controls and in the notes."""
        available = set()
        for rid in self.all_refs():
            try:
                if svc.reference_exists(rid):
                    available.add(rid)
            except Exception:  # a broken entry counts as not loaded; logged
                logger.exception("Could not check the reference %s", rid)
        return self.identify.show_not_loaded(self.identify.not_loaded(available) if self.identify.enabled.value else [])

    def _show_semiquant(self) -> None:
        """Draw the semi-quantification card from the last figure's identifications, the scans in reaction-path order."""
        svc, out = self.svc, self._last_out
        if svc is None or out is None or not self.identify.enabled.value or self.kind not in IDENTIFY_KINDS:
            return
        ids = [s for s in self.scans.value if svc.store.get_scan(s) is not None]
        try:
            seq = xr.ordered_scans(svc, ids, "path", self.path_dir.value)
            scans = [svc.store.require_scan(s) for s in seq.ids]
            pots, pot_label = xr.scaled_potentials([svc.potential(s) for s in scans])
            labels = seq.pot_labels or [s.name for s in scans]
            modes = {m: seq.texts(m) for m in LABEL_MODES}  # 2026-11-21: every sample-label mode (Style ▸ Titles & labels)
            amber = list(seq.state_amber) or [False] * len(scans)
        except Exception:  # never break the comparison for the card; logged and said
            logger.exception("Could not order the scans for the semi-quantification")
            seq, scans, pots, pot_label, labels = None, [svc.store.require_scan(s) for s in ids], [None] * len(ids), "Potential (V)", ids
            modes, amber = {}, [False] * len(ids)
        columns = [
            SqColumn(s.scan_id, labels[k], pots[k], out.semiquant.get(s.scan_id), {m: t[k] for m, t in modes.items()} or None, amber[k])
            for k, s in enumerate(scans)
        ]
        std = self.identify.standard.value or None
        std_name = next((k for k, v in dict(self.identify.standard.options).items() if v == std), None) if std else None
        self.sq.show(columns, out.phase_styles, std, std_name, self._not_loaded_warnings(svc), potential_title=pot_label)

    def _estimate_zero_shift(self) -> float | None:
        """"Estimate from known phases": the first scan drawn, its peaks against the phases marked known present."""
        svc = self.svc
        ids = list(self.scans.value)
        if svc is None or not ids:
            return None
        scan = svc.store.require_scan(ids[0])
        return xr.estimate_scan_zero_shift(svc, scan, xr.pick(self.selection(), scan.scan_id), self.all_refs(), self.identify.settings())

    def _identify_changed(self) -> None:
        self._sync_boxes()  # the results under the plot follow the Identify toggle
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        self._changed()

    def all_refs(self) -> list[str]:
        """The references to draw: the ticked library phases, then the measured scans (``scan:<id>``), in the order they were chosen."""
        return [*self.refs.value, *(MEASURED_PREFIX + s for s in self.measured)]

    def reload_references(self) -> None:
        """The library changed somewhere else (or here): list it again and draw."""
        svc = self.svc
        if svc is not None:
            self.ref_picker.set_references(svc.store.list_references())
        self._changed()

    def _apply_references(self, ids: list[str]) -> None:
        """Show the references of a spec: the library phases that still exist are ticked, the measured scans listed."""
        self.refs.value = [r for r in ids if r in self.refs.options.values()]
        self.measured = [
            r[len(MEASURED_PREFIX) :]
            for r in ids
            if r.startswith(MEASURED_PREFIX) and r[len(MEASURED_PREFIX) :] in self._meas_labels.values()
        ]
        self._build_measured_list()

    def _add_reference(self) -> None:
        svc = self.svc
        if svc is None:
            return
        files = uploaded_files(self.ref_file)
        if not files:
            self.ref_msg.object = (
                "<span style='color:#9a3412; font-size:12px;'>Choose one or more CIF or peak-list files first.</span>"
            )
            return
        typed = self.ref_name.value or ""
        added, errors = svc.add_reference_files(files, typed, chosen_structure(self.ref_block))
        extra = ""
        if svc.pending_blocks:
            errors = [(f, m) for f, m in errors if f not in svc.pending_blocks]
            extra = f"<br><span style='color:#9a3412;'>{html.escape(offer_structures(self.ref_block, svc.pending_blocks))}</span>"
        else:
            self.ref_block.visible = False
        self.ref_msg.object = reference_upload_html(added, errors, len(files) > 1, typed) + extra
        if added:
            self.ref_name.value = ""
            self.reload_references()
            self.host.on_xrd_references_changed()

    def _refresh_measured_options(self, scans: list[Any]) -> None:
        """The searchable list of the project's scans (sample-only references such as pristine reagents included)."""
        labels: dict[str, str] = {}
        for s in scans:
            base = f"{s.name}" + (f" · {s.batch}" if s.batch else "") + ("" if s.experiment_id else " · sample")
            for cand in (base, f"{base} · {s.scan_id}"):
                if cand not in labels:
                    labels[cand] = s.scan_id
                    break
        self._meas_labels = labels
        self.measured = [m for m in self.measured if m in labels.values()]
        self.meas_combo.options = list(labels)
        self._build_measured_list()

    def _measured_chosen(self, event: Any) -> None:
        label = event.new[1] if event.new else ""
        sid = self._meas_labels.get(label)
        if sid is None or sid in self.measured:
            return
        self.measured = [*self.measured, sid]
        self._build_measured_list()
        self._changed()

    def _remove_measured(self, sid: str) -> None:
        self.measured = [m for m in self.measured if m != sid]
        self._build_measured_list()
        self._changed()

    def _build_measured_list(self) -> None:
        """The chosen measured references: a colour swatch, the name and a ✕ each (the colour follows the position among all references)."""
        from kabal.ui.xrd_plots import REFERENCE_COLORS

        names = {v: k for k, v in self._meas_labels.items()}
        n_lib = len(self.refs.value)
        rows = []
        for i, sid in enumerate(self.measured):
            color = REFERENCE_COLORS[(n_lib + i) % len(REFERENCE_COLORS)]
            label = pn.pane.HTML(
                f"<span style='display:inline-flex; align-items:center; gap:6px; font-size:12px; color:#334155;'><span style='width:10px; height:10px; "
                f"border-radius:2px; background:{color};'></span>{html.escape(names.get(sid, sid))}</span>", margin=0, sizing_mode="stretch_width",
                css_classes=["kabal-xrd-meas-chip-label"],
            )  # fmt: skip
            rm = pn.widgets.Button(
                name="✕", button_type="light", width=30, height=26, margin=0, css_classes=["kabal-xrd-meas-chip-remove"]
            )
            rm.on_click(lambda _e, s=sid: self._remove_measured(s))
            rows.append(
                pn.Row(
                    label,
                    rm,
                    margin=0,
                    sizing_mode="stretch_width",
                    css_classes=["kabal-xrd-meas-chip"],
                    styles={"align-items": "center", "gap": "4px"},
                )
            )
        self.meas_list.objects = rows

    def sync_scans(self) -> None:
        """Scan list = scans of the compared experiments (selected) + the sample-only entries (offered; selected when ticked in the Library)."""
        svc = self.svc
        if svc is None:
            return
        exps = [e for e in self.host.selected_experiment_ids if e in set(self.experiments_with_xrd())]
        opts: dict[str, str] = {}
        default: list[str] = []

        def add(label: str, scan: Any) -> None:
            """Option labels are the dict keys: two scans with the same name must not collapse into one (batch, then id, tell them apart)."""
            for candidate in (
                label,
                f"{label} · {scan.batch or 'no batch'}",
                f"{label} · {scan.batch or 'no batch'} · {scan.scan_id}",
            ):
                if candidate not in opts:
                    opts[candidate] = scan.scan_id
                    return

        for eid in exps:
            exp = self.host.catalog.get_experiment(eid)
            label = self.host._format_experiment_name(exp, eid)
            for s in svc.store.list_scans(experiment_id=eid):
                pot = f" · {s.potential_V:.2f} V" if s.potential_V is not None else ""
                add(f"{label} · {s.name}{pot}", s)
                default.append(s.scan_id)
        ticked = set(self.host.selected_scan_ids)
        for s in svc.store.list_scans():
            if not s.experiment_id:
                add(f"Sample · {s.name}", s)
                if s.scan_id in ticked:
                    default.append(s.scan_id)
        newly_ticked, unticked = ticked - self._ticked_before, self._ticked_before - ticked
        self._ticked_before = ticked
        offered_before = self._offered
        self._offered = set(opts.values())
        keep = [
            v for v in self.scans.value if v in opts.values() and v not in unticked
        ]  # unticking in the Library removes the entry
        fresh = [
            v for v in default if (v not in offered_before or v in newly_ticked) and v not in keep
        ]  # newly offered / ticked scans join
        self._silent = True
        try:
            self.scans.options = opts
            self.scans.value = keep + fresh
            # references and the profile experiment
            self.ref_picker.set_references(svc.store.list_references())
            self._refresh_measured_options(svc.store.list_scans())
            offered = self.plot_types()
            self.view.options = [short for short, full in VIEW_LABELS.items() if full in offered]
            self._sync_scan_dependent()  # also offers the cycling experiments and pre-selects the linked one (_sync_profile_choice)
        finally:
            self._silent = False

    def _sync_scan_dependent(self) -> None:
        """Rows of the per-scan Raw / Processed list, the difference reference and the tracking start follow the chosen scans."""
        ids = list(self.scans.value)
        labels = {v: k for k, v in self.scans.options.items()}
        self.raw_scans &= set(ids)
        self._build_pattern_rows(ids)
        self._sync_profile_choice(ids)
        ref_opts = {labels[s]: s for s in ids if s in labels}
        self.diff_ref.options = ref_opts
        if self.diff_ref.value not in ref_opts.values():
            self.diff_ref.value = next(
                iter(ref_opts.values()), None
            )  # the first scan (the order of the Library: pristine first)
        self.hm_ref.options = ref_opts
        if self.hm_ref.value not in ref_opts.values():
            self.hm_ref.value = next(iter(ref_opts.values()), None)
        svc = self.svc
        if svc is not None:
            self._show_stored_windows(svc, force=not self.win_text.value)
        if svc is not None and ids:
            scans = [s for s in (svc.store.get_scan(i) for i in ids) if s is not None]
            if scans:
                self.navigator.set_range(
                    min(float(s.two_theta_min or 0.0) for s in scans),
                    max(float(s.two_theta_max or 180.0) for s in scans),
                )
            if self.trk_center.value is None:
                self.trk_center.value = self._strongest_two_theta(ids[0])

    def _linked_cycling(self, ids: list[str]) -> tuple[list[str], set[str]]:
        """``(experiments the chosen scans are linked to that hold cycling data, every experiment of the project with cycling data)``."""
        svc, cat = self.svc, self.host.catalog
        if svc is None or cat is None:
            return [], set()
        try:
            keys = cat.experiment_technique_keys()
        except Exception:  # never break the controls for this; logged
            logger.exception("Could not read the techniques of the experiments")
            keys = {}
        cycling = {e for e, k in keys.items() if "cycling" in (k or [])}
        linked: list[str] = []
        for sid in ids:
            scan = svc.store.get_scan(sid)
            if scan is not None and scan.experiment_id in cycling and scan.experiment_id not in linked:
                linked.append(scan.experiment_id)
        return linked, cycling

    def _sync_profile_choice(self, ids: list[str]) -> None:
        """2026-11-20: "Voltage profile of experiment" offers the cycling experiments (the ones the scans are linked to first, then the
        other compared experiments with cycling data) and pre-selects the linked one; the note says what was chosen, or that no scan is
        linked to a cycling experiment. A choice the user made is kept while it is still offered."""
        linked, cycling = self._linked_cycling(ids)
        cat = self.host.catalog
        order = [*linked, *(e for e in self.host.selected_experiment_ids if e in cycling and e not in linked)]
        name = {e: self.host._format_experiment_name(cat.get_experiment(e), e) for e in order} if cat is not None else {}
        opts = {(f"{name[e]} (linked to the scans)" if e in linked else name[e]): e for e in order}
        was = self.prof_exp.value
        auto = getattr(self, "_prof_auto", None)
        self.prof_exp.options = opts
        if was in opts.values() and was != auto:
            value = was  # the user's own choice
        else:
            value = linked[0] if linked else next(iter(opts.values()), None)
            self._prof_auto = value  # only an automatic choice is remembered as such
        self.prof_exp.value = value
        if linked and value in linked:
            text, warn = f"Pre-selected: {name[value]}, the cycling experiment the scans are linked to.", False
        elif linked:
            text, warn = f"The scans are linked to {', '.join(name[e] for e in linked)}.", False
        elif opts:
            text, warn = "None of the scans is linked to a cycling experiment: choose the experiment whose voltage profile to draw.", True
        else:
            text, warn = ("None of the scans is linked to a cycling experiment, and no compared experiment has cycling data: tick one in "
                          "the Library to draw its voltage profile."), True  # fmt: skip
        style = "color:#92400e;background:#fef3c7;border-radius:4px;padding:2px 6px;" if warn else "color:#475569;"
        self.prof_note.object = f"<div class='kabal-xrd-prof-msg' style='font-size:11.5px;{style}'>{html.escape(text)}</div>"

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

    def _groups(self, ids: list[str]) -> dict[str, list[str]]:
        """The chosen scans grouped by experiment (a sample-only scan is its own group), in the order they were chosen."""
        svc = self.svc
        out: dict[str, list[str]] = {}
        for sid in ids:
            scan = svc.store.get_scan(sid) if svc else None
            out.setdefault((scan.experiment_id if scan is not None and scan.experiment_id else sid), []).append(sid)
        return out

    def _group_label(self, key: str, members: list[str]) -> tuple[str, str]:
        """``(short label, tooltip)`` of one pattern row: the experiment (or the sample scan) and how many scans it has."""
        svc = self.svc
        if key.startswith("EXP") or (svc is not None and svc.store.get_scan(key) is None):
            exp = self.host.catalog.get_experiment(key) if self.host.catalog else None
            name = self.host._format_experiment_name(exp, key)
            return f"{name} · {len(members)} scan{'s' if len(members) != 1 else ''}", ", ".join(
                self._short_label(m, m) for m in members
            )
        return self._short_label(key, key), "Sample entry (no experiment)"

    def _version_names(self, members: list[str]) -> dict[str, str]:
        """``{casefolded name: name}`` of the processed patterns saved on any scan of the group."""
        svc = self.svc
        out: dict[str, str] = {}
        for sid in members:
            for v in svc.store.list_versions(sid) if svc else []:
                out.setdefault(v.name.casefold(), v.name)
        return out

    def _build_pattern_rows(self, ids: list[str]) -> None:
        """One tidy row per selected experiment (label + a dropdown: active processing, raw, or a saved processed pattern)."""
        rows = []
        self._row_selects: dict[str, pn.widgets.Select] = {}
        for key, members in self._groups(ids).items():
            names = self._version_names(members)
            opts = {"Active processing": ACTIVE_CHOICE, "Raw (as measured)": RAW_CHOICE} | {
                f"{n} (saved)": VERSION_PREFIX + cf for cf, n in names.items()
            }
            raws = [m for m in members if m in self.raw_scans]
            if raws and len(raws) < len(members):
                opts = {"Mixed (as in the panel)": "mixed", **opts}
            cur = (
                "mixed"
                if (raws and len(raws) < len(members))
                else (RAW_CHOICE if raws else self.pattern_choice.get(key, ACTIVE_CHOICE))
            )
            if cur not in opts.values():
                cur = ACTIVE_CHOICE
            self.pattern_choice[key] = cur
            sel = pn.widgets.Select(
                name="",
                options=opts,
                value=cur,
                sizing_mode="stretch_width",
                margin=0,
                css_classes=["kabal-xrd-cmp-pattern-select"],
            )
            sel.param.watch(lambda e, k=key, m=tuple(members): self._pattern_changed(k, list(m), e.new), "value")
            self._row_selects[key] = sel
            text, tip = self._group_label(key, members)
            label = pn.pane.HTML(
                f"<div style='font-size:13px; font-weight:600; color:#1c1d1f; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;' title='{html.escape(tip, quote=True)}'>"
                f"{html.escape(text)}</div>", margin=0, sizing_mode="stretch_width", min_width=0, css_classes=["kabal-xrd-cmp-pattern-label"],
            )  # fmt: skip
            # the label on its own line (never cut by the dropdown), the dropdown full width under it: every row has the same shape
            rows.append(pn.Column(label, sel, margin=0, sizing_mode="stretch_width", css_classes=["kabal-xrd-cmp-pattern-row"],
                                  styles={"gap": "3px", "padding": "4px 0 6px 0", "border-bottom": "1px solid #eef2f6"}))  # fmt: skip
        self._pattern_rows.objects = rows or [
            pn.pane.HTML(
                "<div style='font-size:12px; color:#64748b;'>Choose experiments with XRD in the Library.</div>",
                margin=0,
            )
        ]

    def _pattern_changed(self, key: str, members: list[str], value: str) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        self.pattern_choice[key] = value
        if value == "mixed":
            return
        if value == RAW_CHOICE:
            self.raw_scans |= set(members)
        else:
            self.raw_scans -= set(members)
        self._changed()

    def version_map(self) -> tuple[dict[str, str], list[str]]:
        """``({scan_id: version_id}, notes)``: which saved pattern each scan uses (a scan lacking the chosen name uses its active processing)."""
        svc = self.svc
        out: dict[str, str] = {}
        notes: list[str] = []
        if svc is None:
            return out, notes
        for key, members in self._groups(list(self.scans.value)).items():
            choice = self.pattern_choice.get(key, ACTIVE_CHOICE)
            if not choice.startswith(VERSION_PREFIX):
                continue
            want = choice[len(VERSION_PREFIX) :]
            lacking = []
            for sid in members:
                v = next((v for v in svc.store.list_versions(sid) if v.name.casefold() == want), None)
                if v is None:
                    lacking.append(self._short_label(sid, sid))
                else:
                    out[sid] = v.version_id
            if lacking:
                notes.append(f"No saved pattern “{want}” for {', '.join(lacking)}: their active processing is used.")
        return out, notes

    def pattern_labels(self) -> list[str]:
        """``SCAN|raw`` / ``SCAN|active`` / ``SCAN|V1|name`` per chosen scan (stored in a panel, shown by its ⓘ)."""
        vmap, _notes = self.version_map()
        svc = self.svc
        out = []
        for sid in self.scans.value:
            if sid in self.raw_scans:
                out.append(f"{sid}|raw")
            elif sid in vmap and svc is not None:
                v = svc.store.get_version(sid, vmap[sid])
                out.append(f"{sid}|{vmap[sid]}|{v.name if v else ''}")
            else:
                out.append(f"{sid}|active")
        return out

    # ------------------------------------------------------------------ windows: stored in Q, typed in the chosen axis

    def _window_unit(self) -> tuple[str, float]:
        """The axis the windows are typed in and the wavelength (Å) that converts them: the first selected scan with one, else Cu Kα1."""
        from kabal.core.xrd.geometry import DEFAULT_WAVELENGTH_A

        wl = self._first_wavelength()
        lam = float(wl.ka1) if (wl is not None and getattr(wl, "ka1", None)) else DEFAULT_WAVELENGTH_A
        return str(self.wt_axis.value), lam

    def _apply_unit_labels(self) -> None:
        axis, _lam = self._window_unit()
        unit, step = {"2theta": ("°2θ", 0.1), "Q": ("Å⁻¹", 0.01), "d": ("Å", 0.01)}[axis]
        self.ref_lo.name, self.ref_hi.name = f"Reference peak from ({unit})", f"Reference peak to ({unit})"
        self.ref_lo.step = self.ref_hi.step = step
        self.ref_lo.end = self.ref_hi.end = 180.0 if axis == "2theta" else 100.0

    def _show_stored_windows(self, svc: XrdService, force: bool = True) -> None:
        """Show the project's reference and peak windows (stored in Q) in the chosen axis. ``force`` False keeps the typed peak text
        (a line being typed) unless the axis or the wavelength changed."""
        from kabal.core.xrd.geometry import window_from_q
        from kabal.core.xrd.windows import parse_windows, windows_from_q, windows_text

        axis, lam = self._window_unit()
        changed = self._typed_key != (axis, lam)
        self._typed_key = (axis, lam)
        self._apply_unit_labels()
        was = self._silent
        self._silent = True
        try:
            q = svc.store.reference_window_q()
            got = window_from_q(q[0], q[1], axis, lam) if q else None
            if got is not None or changed or (self.ref_lo.value is None and self.ref_hi.value is None):
                self.ref_lo.value, self.ref_hi.value = (round(got[0], 4), round(got[1], 4)) if got else (None, None)
            # else: nothing saved yet and the user is typing the first end: keep what they typed
            if force or changed:
                self.win_text.value = windows_text(windows_from_q(parse_windows(svc.store.peak_windows_q_text()), axis, lam))
        finally:
            self._silent = was

    def reference_window_q(self) -> tuple[float, float] | None:
        """The reference-peak window typed in the controls (both ends, from < to) as Q (Å⁻¹), else ``None``."""
        from kabal.core.xrd.geometry import window_to_q

        lo, hi = self.ref_lo.value, self.ref_hi.value
        if lo is None or hi is None or not hi > lo:
            return None
        axis, lam = self._window_unit()
        try:
            return window_to_q(float(lo), float(hi), axis, lam)
        except ValueError:
            return None

    def _reference_window_axis(self, axis: str) -> tuple[float, float] | None:
        """The reference window on ``axis`` (for the first selected scan's wavelength), for the shading of a plot."""
        from kabal.core.xrd.geometry import window_from_q

        q = self.reference_window_q()
        return window_from_q(q[0], q[1], axis, self._window_unit()[1]) if q else None

    def _store_reference_window(self) -> None:
        svc = self.svc
        lo, hi = self.ref_lo.value, self.ref_hi.value
        if lo is None and hi is None:
            self.ref_win_msg.object = ""
        elif lo is None or hi is None or not hi > lo:
            self.ref_win_msg.object = "<div style='font-size:12px; color:#b91c1c;'>Enter both ends, with from &lt; to.</div>"
            return
        if svc is None:
            return
        try:
            q = self.reference_window_q()
            if lo is not None and hi is not None and q is None:
                raise XrdStoreError("That window does not exist for this radiation.")
            win = svc.store.set_reference_window_q(*q) if q else svc.store.set_reference_window_q(None, None)
            self.ref_win_msg.object = (
                f"<div style='font-size:12px; color:#475569;'>Saved: {lo:g}–{hi:g} {self._unit_text()} (= {win[0]:.4g}–{win[1]:.4g} Å⁻¹ in Q).</div>"
                if win else ""
            )
        except XrdStoreError as exc:
            logger.warning("Reference window rejected: %s", exc)
            self.ref_win_msg.object = f"<div style='font-size:12px; color:#b91c1c;'>{html.escape(str(exc))}</div>"

    def _unit_text(self) -> str:
        return {"2theta": "° 2θ", "Q": "Å⁻¹", "d": "Å"}[self._window_unit()[0]]

    def _watch_pane(self) -> None:
        pane = getattr(self.host, "_one_plot_pane", None)
        if pane is not None and pane is not getattr(self, "_watched_pane", None):
            pane.param.watch(self._on_selected, "selected_data")
            self._watched_pane = pane

    def _on_selected(self, event: Any) -> None:
        """A window dragged on a pattern becomes the reference-peak window (a project setting, stored like a typed one)."""
        from kabal.core.xrd.geometry import window_from_q, window_to_q
        from kabal.ui import window_drag

        if not self.is_active() or self.kind not in ("xrd_cascade", "xrd_compare", "xrd_soc", "xrd_diff"):
            return
        if self.norm.value != "ref_area":
            return
        rng = window_drag.dragged_range(event.new, window_drag.MIN_WIDTH if self.axis.value == "2theta" else 0.005)
        if rng is None:
            return
        typed_axis, lam = self._window_unit()
        try:
            q = window_to_q(rng[0], rng[1], self.axis.value, lam)  # dragged on the plot's axis, kept in Q
        except ValueError:
            return
        got = window_from_q(q[0], q[1], typed_axis, lam)
        if got is None:
            return
        self._silent = True
        try:
            self.ref_lo.value, self.ref_hi.value = round(got[0], 4), round(got[1], 4)
        finally:
            self._silent = False
        self._store_reference_window()
        self._sync_boxes()
        self._changed()

    def _store_windows_text(self) -> None:
        svc = self.svc
        if svc is None:
            return
        try:
            wins, err = self._windows()
            if err:
                raise XrdStoreError(err)
            from kabal.core.xrd.windows import windows_text

            svc.store.set_peak_windows_q_text(windows_text(wins))
        except XrdStoreError as exc:  # shown with the figure's notes (figure() parses the same text)
            logger.info("Peak windows not saved: %s", exc)

    def _widget_changed(self, event: Any) -> None:
        if self._silent or getattr(self.host, "_applying_spec", False):
            return
        if event.obj is self.refs:
            self._build_measured_list()  # the colour of a measured reference follows its position after the ticked phases
        if event.obj is self.view:
            target = VIEW_LABELS.get(self.view.value)
            if target and self.host.active_one_plot_type != target:
                self.host._one_plot_selector.value = (
                    target  # the host re-renders (busy overlay and all) like for any plot type
                )
            return
        if event.obj is self.scans:
            self._silent = True
            try:
                self._sync_scan_dependent()
            finally:
                self._silent = False
        if event.obj in (self.axis, self.scans):
            self.navigator.set_axis(
                self.axis.value, self._first_wavelength()
            )  # the window width is shown in the unit of the x axis
        if event.obj in (self.ref_axis, self.wt_axis) and not self._syncing_axis:
            self._syncing_axis = True
            try:
                other = self.wt_axis if event.obj is self.ref_axis else self.ref_axis
                if other.value != event.new:
                    self._silent = True
                    try:
                        other.value = event.new
                    finally:
                        self._silent = False
            finally:
                self._syncing_axis = False
            self._convert_typed(event.old)
        if event.obj in (self.ref_lo, self.ref_hi):
            self._store_reference_window()
        if event.obj is self.win_text:
            self._store_windows_text()
        self._sync_boxes()
        if isinstance(event.obj, _NUMERIC):
            self.updating.show()
            self._deb.trigger()  # ~400 ms after the last change
            return
        self._deb.cancel()
        self._changed()

    _syncing_axis = False

    def _convert_typed(self, old_axis: str) -> None:
        """The windows typed in ``old_axis`` are shown in the new one (through Q, so nothing is lost)."""
        from kabal.core.xrd.geometry import window_from_q, window_to_q
        from kabal.core.xrd.windows import parse_windows, windows_from_q, windows_text, windows_to_q

        svc = self.svc
        axis, lam = self._window_unit()
        self._typed_key = (axis, lam)
        self._apply_unit_labels()
        self._silent = True
        try:
            lo, hi = self.ref_lo.value, self.ref_hi.value
            if lo is not None and hi is not None and hi > lo:
                try:
                    q = window_to_q(float(lo), float(hi), old_axis, lam)
                    got = window_from_q(q[0], q[1], axis, lam)
                except ValueError:
                    got = None
                self.ref_lo.value, self.ref_hi.value = (round(got[0], 4), round(got[1], 4)) if got else (None, None)
            try:
                self.win_text.value = windows_text(
                    windows_from_q(windows_to_q(parse_windows(self.win_text.value or ""), old_axis, lam), axis, lam)
                )
            except ValueError:
                if svc is not None:  # a line that cannot be read: show the saved windows instead
                    self.win_text.value = windows_text(windows_from_q(parse_windows(svc.store.peak_windows_q_text()), axis, lam))
        finally:
            self._silent = False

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
        vmap, _notes = self.version_map()
        xr.set_cps_availability(self.norm, svc, list(self.scans.value), COMPARE_NORM_TIP)
        norm = self.norm.value if with_display_norm and self.norm.visible else "scan"
        if norm == "ref_area" and self.reference_window_q() is None:
            norm = "none"  # no window yet: draw the counts as measured so a window can be dragged on them (the note says so)
        return xr.scan_selection(
            svc, list(self.scans.value), None, ProcessingParams(), sorted(self.raw_scans), norm, from_stored=True, versions=vmap,
            norm_window_q=self.reference_window_q(),
        )  # fmt: skip

    def profile(self) -> dict[str, Any]:
        return {
            "experiment_id": self.prof_exp.value,
            "cycle": int(self.prof_cycle.value or 1),
            "direction": self.prof_dir.value,
        }

    def heatmap_norm(self) -> dict[str, Any]:
        return {
            "normalise": self.hm_norm.value, "ref_two_theta": self.hm_peak.value, "range": None,
            "ref_window_q": list(self.reference_window_q()) if (self.hm_norm.value == "ref_area" and self.reference_window_q()) else None,
            "clip_pct": float(self.hm_clip.value if self.hm_clip.value is not None else 99.0),
            "mode": self.hm_mode.value, "ref_scan_id": self.hm_ref.value if self.hm_mode.value == "difference" else None,
            "column_norm": bool(self.hm_column.value) and self.hm_mode.value != "difference",
            "noise_k": float(self.hm_noise_k.value if self.hm_noise_k.value is not None else 3.0),
            "saturate_pct": float(self.hm_saturate.value if self.hm_saturate.value is not None else 100.0),
            "colour_mode": self.hm_colour_mode.value or "single",
            "split_pct": float(self.hm_split.value if self.hm_split.value is not None else 20.0),
        }  # fmt: skip

    def tracking(self) -> dict[str, Any]:
        return {"center": float(self.trk_center.value or 28.0), "window_deg": float(self.trk_window.value or 1.0),
                "gate_deg": float(self.trk_gate.value if self.trk_gate.value is not None else 0.3), "max_gap": int(self.trk_gap.value or 0)}  # fmt: skip

    def vertical_scale(self) -> float:
        """The "Vertical scale ×" factor in [1, 20] (a blank field = ×1)."""
        from kabal.core.xrd.stack_scale import clean_scale

        return clean_scale(self.y_scale.value)

    def figure(self) -> xr.FigureOut:
        """The figure of the active XRD type from the controls (never raises: problems come back as a message figure and notes)."""
        from kabal.ui import xrd_plots as xp

        svc = self.svc
        ids = list(self.scans.value)
        if svc is None or not ids:
            msg = (
                "Choose experiments with XRD in the Library, then pick their scans here."
                if svc is not None
                else "Open a project first."
            )
            return xr.FigureOut(xp.message_figure(msg), [msg])
        sel, win, grid, axis = self.selection(), self.navigator.window, bool(self.grid.value), self.axis.value
        k = self.kind
        if k in IDENTIFY_KINDS:
            self._sync_identify_phases()
        if k == "xrd_compare":
            out = xr.figure_compare(
                svc, ids, sel, axis, win, bool(self.log_y.value), grid, "auto", self.all_refs(), self.meas_mode.value,
                show_sticks=bool(self.show_sticks.value), ref_display=self.refdisp.settings(),
            )
        elif k == "xrd_cascade":
            out = xr.figure_cascade(
                svc, ids, sel, axis, win, self.offset.value, grid, self.all_refs(), self.meas_mode.value, order=self.scan_order.value,
                identify=self.identify.settings(), direction=self.path_dir.value, y_labels=self.y_labels.value,
                label_text=self.label_text.value, side_names=bool(self.side_names.value), y_scale=self.vertical_scale(),
                clip_next=bool(self.clip_next.value), show_sticks=bool(self.show_sticks.value), show_scale=bool(self.show_scale.value),
                ref_display=self.refdisp.settings(),
            )
        elif k == "xrd_soc":
            out = xr.figure_soc(svc, ids, sel, axis, win, self.profile(), self.all_refs(), grid, self.meas_mode.value, order=self.scan_order.value,
                                identify=self.identify.settings(), direction=self.path_dir.value, y_labels=self.y_labels.value,
                                label_text=self.label_text.value, side_names=bool(self.side_names.value), y_scale=self.vertical_scale(),
                                clip_next=bool(self.clip_next.value), show_sticks=bool(self.show_sticks.value),
                                show_scale=bool(self.show_scale.value), ref_display=self.refdisp.settings())
        elif k == "xrd_heatmap":
            out = xr.figure_heatmap(svc, ids, sel, win, self.heatmap_norm(), self.hm_scale.value, grid, axis, order=self.scan_order.value,
                                    direction=self.path_dir.value, y_labels=self.y_labels.value, label_text=self.label_text.value)
        elif k == "xrd_diff":
            out = xr.figure_diff(
                svc,
                ids,
                sel,
                self.diff_ref.value,
                axis,
                win,
                None,
                grid,
                bool(self.diff_align.value),
                int(self.diff_smooth.value or 0),
            )
        elif k == "xrd_peak_track":
            t = self.tracking()
            out = xr.figure_peak_track(
                svc, ids, sel, t["center"], t["window_deg"], t["gate_deg"], t["max_gap"], self.trk_x.value, grid
            )
        elif k == "xrd_window_track":
            out = self._figure_window_track(svc, ids, sel, grid)
        elif k == "xrd_phase_evol":
            out = xr.figure_phase_evolution(
                svc,
                ids,
                sel,
                self.all_refs(),
                float(self.evol_window.value or 1.0),
                self.evol_norm.value,
                self.evol_x.value,
                grid,
                self.path_dir.value,
            )
        else:
            out = xr.figure_operando(
                svc, ids, sel, win, self.op_y.value, self.hm_scale.value, bool(self.op_voltage.value), grid
            )
        self._show_path_direction(svc, ids)
        if k in IDENTIFY_KINDS:  # Part 4 (2026-11-19): the ranked list and the table of the scans drawn
            self.identify.show_results(out.identifications, out.phase_styles)
            # 2026-11-20: a marked phase without a loaded CIF is warned about; the semi-quantification follows the figure
            out.notes.extend(self._not_loaded_warnings(svc))
            self._last_out = out
            self._show_semiquant()
        out.notes.extend(self.version_map()[1])
        self._reference_peak_notes(svc, ids, sel, k, out)
        have = set(self.experiments_with_xrd())
        lacking = [
            self.host._format_experiment_name(self.host.catalog.get_experiment(e), e)
            for e in self.host.selected_experiment_ids
            if e not in have
        ]
        if lacking:
            out.notes.append("No XRD scans for: " + ", ".join(lacking) + " (not drawn).")
        self.notes.object = (
            "<ul style='margin:4px 0 0 18px; padding:0; color:#9a3412; font-size:12px;'>" + "".join(f"<li>{html.escape(n)}</li>" for n in out.notes[:8]) + "</ul>"
            if out.notes else ""
        )  # fmt: skip
        return out

    def _windows(self) -> tuple[list[Any], str | None]:
        """The typed peak windows as windows in Q (Å⁻¹), or ``([], message)`` when a line cannot be read."""
        from kabal.core.xrd.windows import parse_windows, windows_to_q

        axis, lam = self._window_unit()
        try:
            return windows_to_q(parse_windows(self.win_text.value or ""), axis, lam), None
        except ValueError as exc:
            return [], str(exc)

    def _figure_window_track(self, svc: XrdService, ids: list[str], sel: Any, grid: bool) -> xr.FigureOut:
        wins, err = self._windows()
        out = xr.figure_window_track(
            svc, ids, sel, wins, self.reference_window_q(), bool(self.win_rel.value), self.win_x.value, grid, self.wt_axis.value
        )
        if err:
            out.notes.insert(0, err)
        return out

    def _reference_peak_notes(self, svc: XrdService, ids: list[str], sel: Any, kind: str, out: xr.FigureOut) -> None:
        """Shade the reference window on the patterns and warn when the reference peak is missing, shifted or broadened."""
        from kabal.ui import xrd_reference_peak as rp

        using = (
            (kind in ("xrd_cascade", "xrd_compare", "xrd_soc", "xrd_diff") and self.norm.value == "ref_area")
            or (kind == "xrd_heatmap" and self.hm_norm.value == "ref_area")
            or (kind == "xrd_window_track" and bool(self.win_rel.value))
        )
        win = self.reference_window_q()
        if not using:
            return
        if kind in ("xrd_cascade", "xrd_compare", "xrd_soc", "xrd_diff"):
            from kabal.ui import window_drag

            if window_drag.make_draggable(out.figure):  # drag a window on the pattern to set the reference peak
                self._watch_pane()
                out.notes.append("Drag a window on the pattern to set the reference peak (use the modebar's zoom to zoom).")
        if win is None:
            out.notes.append("Reference peak: enter its window (Reference peak card) or drag it on the pattern.")
            return
        if kind in ("xrd_cascade", "xrd_compare", "xrd_soc", "xrd_diff"):
            rp.decorate(out.figure, self._reference_window_axis(self.axis.value), self.axis.value)
        out.notes.extend(rp.checks(svc, ids, sel, win))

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
        display: dict[str, Any] = {
            "axis": self.axis.value,
            "window": self.navigator.window,
            "show_grid": bool(self.grid.value),
            "normalise": norm,
            "norm_window_q": list(self.reference_window_q()) if (norm == "ref_area" and self.reference_window_q()) else None,
        }
        extra: dict[str, Any] = {
            "raw_scans": [i for i in ids if i in self.raw_scans],
            "patterns": self.pattern_labels(),
            "scan_processing": {i: xr.processing_to_dict(p) for i, p in self.selection(with_display_norm=False).items() if i not in self.raw_scans},
        }  # fmt: skip
        if k == "xrd_compare":
            display.update(log_y=bool(self.log_y.value), references=self.all_refs(), measured_mode=self.meas_mode.value,
                           show_sticks=bool(self.show_sticks.value), **self.refdisp.settings())
        elif k == "xrd_cascade":
            display.update(offset=self.offset.value, references=self.all_refs(), measured_mode=self.meas_mode.value, order=self.scan_order.value,
                           path_direction=self.path_dir.value, y_labels=self.y_labels.value, label_text=self.label_text.value,
                           side_names=bool(self.side_names.value), y_scale=self.vertical_scale(), clip_next=bool(self.clip_next.value),
                           show_sticks=bool(self.show_sticks.value), show_scale=bool(self.show_scale.value), **self.refdisp.settings())
            extra["identify"] = {**self.identify.settings(), **self.sq.settings()}
        elif k == "xrd_soc":
            display.update(references=self.all_refs(), measured_mode=self.meas_mode.value, order=self.scan_order.value,
                           path_direction=self.path_dir.value, y_labels=self.y_labels.value, label_text=self.label_text.value,
                           side_names=bool(self.side_names.value), y_scale=self.vertical_scale(), clip_next=bool(self.clip_next.value),
                           show_sticks=bool(self.show_sticks.value), show_scale=bool(self.show_scale.value), **self.refdisp.settings())
            extra["profile"] = self.profile()
            extra["identify"] = {**self.identify.settings(), **self.sq.settings()}
        elif k == "xrd_diff":
            extra["diff"] = {
                "reference_scan_id": self.diff_ref.value,
                "align": bool(self.diff_align.value),
                "smooth": int(self.diff_smooth.value or 0),
            }
        elif k == "xrd_heatmap":
            display = {
                "window": self.navigator.window,
                "color_scale": self.hm_scale.value,
                "show_grid": bool(self.grid.value),
                "axis": self.axis.value,
                "order": self.scan_order.value,
                "path_direction": self.path_dir.value,
                "y_labels": self.y_labels.value,
                "label_text": self.label_text.value,
            }
            extra["heatmap"] = self.heatmap_norm()
        elif k == "xrd_peak_track":
            display = {"x_mode": self.trk_x.value, "show_grid": bool(self.grid.value)}
            extra["tracking"] = self.tracking()
        elif k == "xrd_window_track":
            wins, err = self._windows()
            if err or not wins:
                raise SpecCaptureError(err or "Type at least one peak window (name: from–to) first.")
            display = {"x_mode": self.win_x.value, "show_grid": bool(self.grid.value), "axis": self.wt_axis.value}
            extra.update(
                windows_q=[w.to_text() for w in wins], ref_window_q=list(self.reference_window_q()) if self.reference_window_q() else None,
                relative_to_ref=bool(self.win_rel.value),
            )  # fmt: skip
        elif k == "xrd_phase_evol":
            display = {"x_mode": self.evol_x.value, "references": self.all_refs(), "show_grid": bool(self.grid.value),
                       "path_direction": self.path_dir.value}
            extra["evolution"] = {"window_deg": float(self.evol_window.value or 1.0), "normalise": self.evol_norm.value}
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
            self.raw_scans = {i for i in a.get("raw_scans", []) if i in self.scans.value}
            self.pattern_choice = {}
            for entry in a.get("patterns", []):
                parts = str(entry).split("|", 2)
                if len(parts) == 3 and parts[0] in self.scans.value:  # a saved processed pattern, chosen by name
                    scan = self.svc.store.get_scan(parts[0]) if self.svc else None
                    self.pattern_choice[scan.experiment_id if scan is not None and scan.experiment_id else parts[0]] = (
                        VERSION_PREFIX + parts[2].casefold()
                    )
            self._sync_scan_dependent()
            stored = (
                {i: self.svc.store.require_scan(i).processing for i in self.scans.value if self.svc} if self.svc else {}
            )
            changed = [
                self.svc.store.require_scan(i).name for i, mine in (a.get("scan_processing") or {}).items()
                if i in stored and xr.processing_from_dict(mine) != stored[i] and self.svc
            ]  # fmt: skip
            if changed:
                notes.append(
                    "This panel was made with other processing for: "
                    + ", ".join(changed)
                    + ". Compare shows each scan's current active processing."
                )
            norm = d.get("normalise", "scan")
            self.norm.value = norm if norm in NORMALISE_CHOICES.values() else "max"
            self.axis.value = d.get("axis", "2theta")
            self.navigator.window = list(d["window"]) if d.get("window") else None
            self.navigator.set_axis(self.axis.value, self._first_wavelength())
            self.grid.value = bool(d.get("show_grid"))
            self.log_y.value = bool(d.get("log_y"))
            self.offset.value = d.get("offset")
            self.y_scale.value = float(d.get("y_scale") or 1.0)  # 1123c; older panels: ×1
            self.clip_next.value = bool(d.get("clip_next"))
            self.show_scale.value = bool(d.get("show_scale"))  # 1123i; older panels: off
            self.refdisp.apply(d)  # 1123i: the reference panel's look
            self.show_sticks.value = bool(d.get("show_sticks", True))  # 1123e; older panels: Show
            self.scan_order.value = d.get("order") or "potential"
            self.path_dir.value = d.get("path_direction") or "auto"
            self.y_labels.value = d.get("y_labels") or "intensity"  # a panel saved before 2026-11-20: the look it was saved with
            self.label_text.value = d.get("label_text") or "state_potential"
            self.side_names.value = bool(d.get("side_names"))
            self._apply_references(d.get("references", []))
            self._sync_identify_phases()
            self.identify.apply(a.get("identify"))
            self.meas_mode.value = d.get("measured_mode", "sticks")
            if spec.kind == "xrd_soc":
                p = a.get("profile") or {}
                if p.get("experiment_id") in self.prof_exp.options.values():
                    self.prof_exp.value = p["experiment_id"]
                self.prof_cycle.value = int(p.get("cycle") or 1)
                self.prof_dir.value = p.get("direction") or "charge"
            if spec.kind == "xrd_window_track":
                self.wt_axis.value = self.ref_axis.value = d.get("axis", "2theta")
            self._typed_key = None
            axis, lam = self._window_unit()
            from kabal.core.xrd.geometry import window_from_q, window_to_q

            rq = d.get("norm_window_q") or (a.get("heatmap") or {}).get("ref_window_q") or a.get("ref_window_q")
            if not rq:  # a panel saved before 2026-11-18 holds the window in degrees 2θ (the same for every scan)
                old = d.get("norm_window") or (a.get("heatmap") or {}).get("ref_window") or a.get("ref_window")
                rq = window_to_q(float(old[0]), float(old[1]), "2theta", lam) if old else None
            if rq:  # a panel's own reference window is shown in the controls (the project's stored window is not changed)
                got = window_from_q(float(rq[0]), float(rq[1]), axis, lam)
                if got:
                    self.ref_lo.value, self.ref_hi.value = round(got[0], 4), round(got[1], 4)
            if spec.kind == "xrd_heatmap":
                h = a.get("heatmap") or {}
                self.hm_norm.value = h.get("normalise") or "area"
                self.hm_peak.value = h.get("ref_two_theta")
                self.hm_scale.value = d.get("color_scale", "sqrt")
                self.hm_mode.value = h.get("mode") or "intensity"
                if h.get("ref_scan_id") in self.hm_ref.options.values():
                    self.hm_ref.value = h["ref_scan_id"]
                self.hm_clip.value = float(h.get("clip_pct") or 99.0)
                self.hm_column.value = bool(h.get("column_norm"))
                self.hm_noise_k.value = float(h.get("noise_k") if h.get("noise_k") is not None else 3.0)
                self.hm_saturate.value = float(h.get("saturate_pct") or 100.0)
                self.hm_colour_mode.value = h.get("colour_mode") or "single"
                self.hm_split.value = float(h.get("split_pct") or 20.0)
            if spec.kind == "xrd_window_track":
                from kabal.core.xrd.windows import parse_windows, windows_from_q, windows_text, windows_to_q

                try:
                    if a.get("windows_q"):
                        wq = parse_windows("\n".join(a["windows_q"]))
                    else:  # a panel saved before 2026-11-18: degrees 2θ
                        wq = windows_to_q(parse_windows("\n".join(a.get("windows") or [])), "2theta", lam)
                    self.win_text.value = windows_text(windows_from_q(wq, axis, lam))
                except ValueError:
                    self.win_text.value = ""
                self.win_rel.value = bool(a.get("relative_to_ref", True))
                self.win_x.value = d.get("x_mode", "potential")
            if spec.kind == "xrd_diff":
                dd = a.get("diff") or {}
                ref = dd.get("reference_scan_id")
                if ref in self.diff_ref.options.values():
                    self.diff_ref.value = ref
                self.diff_align.value, self.diff_smooth.value = bool(dd.get("align")), int(dd.get("smooth") or 0)
            if spec.kind == "xrd_phase_evol":
                e = a.get("evolution") or {}
                self.evol_window.value, self.evol_norm.value = e.get("window_deg", 1.0), e.get("normalise", "max")
                self.evol_x.value = d.get("x_mode", "potential")
                self.path_dir.value = d.get("path_direction") or "auto"
                self._apply_references(d.get("references", []))
            self._sync_identify_phases()
            self.identify.apply(a.get("identify"))
            self.sq.apply(a.get("identify"))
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
